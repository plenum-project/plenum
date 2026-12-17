"""Source onboarding: inspect a file, propose a mapping, decide, build.

The first proposals Plenum makes are about a source mapping: what each
column is (`column_role`), what each room-type value means (`room_type`: the
REC class and the ASHRAE 170 space type, one decision), and whether a known
preset fits (`mapping_preset`). Plenum
proposes what it can — learned aliases first, then the shipped vocabulary,
then value shape, then preset fingerprints — and returns what it could not
classify so an agent can propose the rest with `propose(..., method="agent")`.
A person decides, in groups; `build_mapping` turns the decisions into the
TOML the mapped CSV adapter already reads and saves it by name.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import psycopg
import tomli_w

from plenum.ops.results import Count, Result
from plenum.vocab import spatial as vocab

# --- inspect ---------------------------------------------------------------


@dataclass
class ColumnInfo:
    name: str
    index: int
    non_empty: int
    distinct: int
    type: str  # number | text | empty
    unique: bool
    samples: list[str] = field(default_factory=list)


@dataclass
class PresetMatch:
    name: str
    source: str  # package | saved
    columns_used: int


@dataclass
class SourceInspection(Result):
    file: str = ""
    encoding: str = "utf-8"
    delimiter: str = ","
    skip_rows: int = 0
    rows: int = 0
    columns: list[ColumnInfo] = field(default_factory=list)
    presets: list[PresetMatch] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    body: list[list[str]] = field(default_factory=list, repr=False)

    def unique_together(self, names: list[str]) -> bool:
        """Whether the given columns, taken together, never repeat across rows
        (a room code repeats across floors; building+floor+room does not)."""
        index = {c.name: c.index for c in self.columns}
        idx = [index[n] for n in names if n in index]
        if not idx:
            return False
        seen: set[tuple[str, ...]] = set()
        for r in self.body:
            key = tuple(r[i].strip() if i < len(r) else "" for i in idx)
            if key in seen:
                return False
            seen.add(key)
        return True

    def to_dict(self):  # the body is working data, not output
        d = super().to_dict()
        d.pop("body", None)
        return d


_NUMBER = re.compile(r"^-?\d[\d,]*(\.\d+)?$")


def _read_rows(path: Path) -> tuple[str, str, list[list[str]]]:
    raw = path.read_bytes()
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    text = raw.decode(encoding, errors="replace")
    sample = text[:8192]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    return encoding, delimiter, rows


def _header_row(rows: list[list[str]]) -> int:
    """The first row that is mostly filled: title rows and blank rows before it
    are the export's decoration."""
    head = rows[:25]
    if not head:
        return 0
    widths = [sum(1 for c in r if c.strip()) for r in head]
    best = max(widths)
    for i, w in enumerate(widths):
        if w >= max(2, 0.6 * best):
            return i
    return 0


def inspect_source(file: str | Path, conn: psycopg.Connection | None = None) -> SourceInspection:
    """Sniff a CSV export: where the header is, what each column holds, which
    presets fit. Reads the whole file; never writes."""
    path = Path(file)
    encoding, delimiter, rows = _read_rows(path)
    if not rows:
        raise ValueError(f"{path.name}: empty file")
    h = _header_row(rows)
    header = [c.strip() for c in rows[h]]
    body = [r for r in rows[h + 1 :] if any(c.strip() for c in r)]
    result = SourceInspection(
        file=str(path),
        encoding=encoding,
        delimiter=delimiter,
        skip_rows=h,
        rows=len(body),
        header=header,
        body=body,
    )
    for i, name in enumerate(header):
        if not name:
            continue
        values = [r[i].strip() for r in body if i < len(r)]
        non_empty = [v for v in values if v]
        counts = Counter(non_empty)
        numeric = sum(1 for v in non_empty if _NUMBER.match(v))
        if not non_empty:
            ctype = "empty"
        elif numeric >= 0.95 * len(non_empty):
            ctype = "number"
        else:
            ctype = "text"
        result.columns.append(
            ColumnInfo(
                name=name,
                index=i,
                non_empty=len(non_empty),
                distinct=len(counts),
                type=ctype,
                unique=bool(non_empty) and len(counts) == len(non_empty),
                samples=[v for v, _ in counts.most_common(5)],
            )
        )
    result.presets = _matching_presets(set(header), conn)
    return result


# --- presets ---------------------------------------------------------------


def _package_presets() -> dict[str, str]:
    out = {}
    for entry in resources.files("plenum.presets").iterdir():
        if entry.name.endswith(".toml"):
            out[entry.name[:-5]] = entry.read_text(encoding="utf-8")
    return out


def mapping_columns(toml_text: str) -> set[str]:
    """Every column a mapping reads: `{Column}` templates and `column = "..."`."""
    cols: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "column" and isinstance(v, str):
                    cols.add(v)
                elif k == "exclude" and isinstance(v, dict):
                    cols.update(v.keys())
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif isinstance(node, str):
            cols.update(re.findall(r"\{([^{}]+)\}", node))

    walk(tomllib.loads(toml_text))
    return cols


def preset_structure(toml_text: str) -> set[str]:
    """The columns a mapping cannot do without: ids, names, the class and
    membership columns. Attribute columns are read when present."""
    cols: set[str] = set()
    doc = tomllib.loads(toml_text)
    for lvl in doc.get("level", []):
        for key in ("id", "name", "member"):
            cols.update(re.findall(r"\{([^{}]+)\}", str(lvl.get(key, ""))))
        for key in ("class", "when"):
            spec = lvl.get(key)
            if isinstance(spec, dict) and isinstance(spec.get("column"), str):
                cols.add(spec["column"])
    return cols


def trim_preset(toml_text: str, header: set[str]) -> str:
    """The mapping with the attribute columns the file lacks dropped, so a
    preset fits an export that carries fewer columns than the one it was
    written against. Structure is not touched."""
    doc = tomllib.loads(toml_text)
    changed = False
    src = doc.get("source", {})
    if isinstance(src.get("ignore"), list):
        kept = [c for c in src["ignore"] if c in header]
        changed |= kept != src["ignore"]
        src["ignore"] = kept
    for lvl in doc.get("level", []):
        st = lvl.get("space_type")
        if isinstance(st, dict) and st.get("column") not in header:
            del lvl["space_type"]
            changed = True
        attrs = lvl.get("attributes")
        if isinstance(attrs, dict):
            for key, spec in list(attrs.items()):
                cols = (
                    {spec["column"]}
                    if isinstance(spec, dict) and "column" in spec
                    else set(re.findall(r"\{([^{}]+)\}", str(spec)))
                )
                if not cols <= header:
                    del attrs[key]
                    changed = True
    return tomli_w.dumps(doc) if changed else toml_text


_TIER_ROLES = {
    "rec:Site": ("site_code", "site_name"),
    "rec:Building": ("building_code", "building_name"),
    "rec:Level": ("level", "level"),
    "rec:Room": ("room_code", "room_name"),
}


def preset_columns(toml_text: str) -> dict[str, str]:
    """Column → role, read off a mapping's TOML: the id columns of each
    hierarchy level are that tier's code, name columns its name, the class
    column is the room type, attribute columns are kept as facts."""
    doc = tomllib.loads(toml_text)
    roles: dict[str, str] = {}
    used: set[str] = set()
    levels = doc.get("level", [])
    for i, lvl in enumerate(levels):
        cls = lvl.get("class")
        if isinstance(cls, dict):  # a class *map* (room types): this tier is rooms
            cls = cls.get("default", "rec:Room")
        cls = cls or ("rec:Room" if i == len(levels) - 1 else "rec:Level")
        code_role, name_role = _TIER_ROLES.get(cls, ("room_code", "room_name"))
        for col in re.findall(r"\{([^{}]+)\}", str(lvl.get("id", ""))):
            if col not in used:
                roles[col] = code_role
                used.add(col)
        for col in re.findall(r"\{([^{}]+)\}", str(lvl.get("name", ""))):
            if col not in used:
                roles[col] = name_role
                used.add(col)
        cm = lvl.get("class")
        if isinstance(cm, dict) and cm.get("column"):
            roles[cm["column"]] = "room_type"
            used.add(cm["column"])
        for spec in (lvl.get("attributes") or {}).values():
            col = spec.get("column") if isinstance(spec, dict) else None
            if col is None and isinstance(spec, str):
                found = re.findall(r"\{([^{}]+)\}", spec)
                col = found[0] if found else None
            if col and col not in used:
                roles[col] = "attribute"
                used.add(col)
    for col in mapping_columns(toml_text):
        roles.setdefault(col, "attribute")
    return roles


def _matching_presets(header: set[str], conn: psycopg.Connection | None) -> list[PresetMatch]:
    matches = []
    for name, text in _package_presets().items():
        structure = preset_structure(text)
        if structure and structure <= header:
            matches.append(PresetMatch(name, "package", len(mapping_columns(text) & header)))
    if conn is not None:
        with conn.cursor() as cur:
            # a mapping a scoped load saved under its own scope name is working
            # state, not a preset; one saved by name (build-mapping --name) is
            cur.execute(
                "select name, fingerprint from source_mapping where kind = 'locations' "
                "and (built_from is null or built_from <> name)"
            )
            for name, fp in cur.fetchall():
                if fp and set(fp) <= header:
                    matches.append(PresetMatch(name, "saved", len(fp)))
        conn.rollback()
    matches.sort(key=lambda m: -m.columns_used)
    return matches


def _preset_text(name: str, conn: psycopg.Connection) -> str | None:
    text = _package_presets().get(name)
    if text is not None:
        return text
    with conn.cursor() as cur:
        cur.execute("select toml from source_mapping where name = %s", (name,))
        row = cur.fetchone()
    return row[0] if row else None


# --- proposals -------------------------------------------------------------


@dataclass
class ProposalGroup:
    group_key: str
    kind: str
    method: str
    proposed: Any
    count: int
    confidence: float
    ids: list[int] = field(default_factory=list)
    subjects: list[Any] = field(default_factory=list)  # first few
    evidence: Any = None


@dataclass
class ProposeMappingResult(Result):
    scope: str = ""
    file: str = ""
    source_system: str = ""
    columns: Count = field(default_factory=lambda: Count(0, 0))  # classified, of all
    values: Count = field(default_factory=lambda: Count(0, 0))  # room-type values classified
    groups: list[ProposalGroup] = field(default_factory=list)
    unclassified_columns: list[ColumnInfo] = field(default_factory=list)
    unclassified_values: list[dict[str, Any]] = field(default_factory=list)
    presets: list[PresetMatch] = field(default_factory=list)


def _group_key(kind: str, method: str, proposed: Any) -> str:
    h = hashlib.sha1(
        json.dumps(proposed, sort_keys=True).encode(), usedforsecurity=False
    ).hexdigest()[:8]
    return f"{kind}:{method}:{h}"


def _insert(
    cur: psycopg.Cursor,
    scope: str,
    kind: str,
    subject: dict,
    proposed: dict,
    method: str,
    evidence: Any,
    confidence: float,
) -> int:
    cur.execute(
        "update proposal set status = 'superseded' "
        "where scope = %s and kind = %s and subject = %s::jsonb and status = 'pending'",
        (scope, kind, json.dumps(subject)),
    )
    cur.execute(
        """
        insert into proposal
            (scope, kind, subject, proposed, method, evidence, group_key, confidence)
        values (%s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb, %s, %s) returning id
        """,
        (
            scope,
            kind,
            json.dumps(subject),
            json.dumps(proposed),
            method,
            json.dumps(evidence),
            _group_key(kind, method, proposed),
            confidence,
        ),
    )
    return cur.fetchone()[0]


def _alias(
    cur: psycopg.Cursor, kind: str, scopes: list[str], token: str
) -> tuple[Any, float] | None:
    """The learned answer for a token, most specific scope first."""
    for scope in scopes:
        cur.execute(
            "select canonical, confirmations, rejections from alias "
            "where kind = %s and scope = %s and token = %s",
            (kind, scope, token),
        )
        row = cur.fetchone()
        if row and row[1] > row[2]:
            canonical, yes, no = row
            return canonical, min(0.99, 0.7 + 0.1 * (yes - no))
    return None


def propose_mapping(
    conn: psycopg.Connection, file: str | Path, scope: str, source_system: str = "csv"
) -> ProposeMappingResult:
    """Inspect a file and write proposals for its mapping under `scope`.

    Rerunning supersedes the scope's pending proposals; decisions stand.
    """
    insp = inspect_source(file, conn)
    result = ProposeMappingResult(
        scope=scope, file=str(file), source_system=source_system, presets=insp.presets
    )
    with conn.cursor() as cur:
        for preset in insp.presets:
            _insert(
                cur,
                scope,
                "mapping_preset",
                {"preset": preset.name},
                {"preset": preset.name},
                "preset",
                {"columns_used": preset.columns_used, "source": preset.source},
                0.95,
            )

        cur.execute(
            "select subject->>'column' from proposal where scope = %s and kind = 'column_role' "
            "and status in ('accepted', 'corrected')",
            (scope,),
        )
        already = {r[0] for r in cur.fetchall()}
        guesses = {c.name: vocab.guess_role(c.name) for c in insp.columns}
        above = [
            next((c for c, g in guesses.items() if g and g[0] == role), None)
            for role in ("building_code", "level")
        ]
        above = [c for c in above if c]

        roles: dict[str, str] = {}
        classified = 0
        for col in insp.columns:
            if col.name in already:
                continue  # the operator has said what this column is; that stands
            token = vocab.normalize(col.name)
            learned = _alias(cur, "column_role", [source_system, ""], token)
            if learned:
                proposed, confidence, method, evidence = (
                    learned[0],
                    learned[1],
                    "alias_exact",
                    {"token": token},
                )
            else:
                guess = vocab.guess_role(col.name)
                if guess is None and col.type == "empty":
                    guess = ("ignore", "empty column")
                if guess is None:
                    result.unclassified_columns.append(col)
                    continue
                role, pattern = guess
                confidence, method = 0.8, "vocabulary"
                evidence = {"token": token, "pattern": pattern, "type": col.type}
                if pattern == "empty column":
                    confidence, method = 0.7, "shape"
                # value shape: confirm or demote
                if role == "area" and col.type != "number":
                    role, confidence, method = "attribute", 0.5, "shape"
                if role == "room_code" and not col.unique:
                    # a room code repeats across floors (101 on every floor);
                    # it is unique within building and floor
                    if not insp.unique_together([*above, col.name]):
                        confidence = 0.6
                        evidence["note"] = (
                            "values repeat even within a floor; a room code should not"
                        )
                proposed = {"role": role}
            roles[col.name] = proposed["role"]
            classified += 1
            _insert(
                cur,
                scope,
                "column_role",
                {"column": col.name},
                proposed,
                method,
                evidence,
                confidence,
            )
        result.columns = Count(have=classified, population=len(insp.columns))

        type_cols = [c for c in insp.columns if roles.get(c.name) == "room_type"]
        values_seen = values_classified = 0
        if type_cols:
            _, _, rows = _read_rows(Path(file))
            body = rows[insp.skip_rows + 1 :]

            def distinct(c: ColumnInfo) -> Counter:
                return Counter(
                    r[c.index].strip() for r in body if c.index < len(r) and r[c.index].strip()
                )

            if len(type_cols) > 1:
                # several columns look like a type: the one the vocabulary recognizes
                # best is the room type, the others become attributes
                scored = sorted(
                    type_cols,
                    key=lambda c: (
                        -sum(
                            1
                            for v in distinct(c)
                            if vocab.guess_room_class(v) or vocab.guess_space_type(v)
                        )
                    ),
                )
                for loser in scored[1:]:
                    roles[loser.name] = "attribute"
                    _insert(
                        cur,
                        scope,
                        "column_role",
                        {"column": loser.name},
                        {"role": "attribute"},
                        "shape",
                        {"note": f"{scored[0].name!r} matched the room-type vocabulary better"},
                        0.6,
                    )
                type_cols = scored[:1]
            col = type_cols[0]
            counts = distinct(col)
            for value, n in counts.most_common():
                values_seen += 1
                token = vocab.normalize(value)
                learned = _alias(cur, "room_type", [source_system, ""], token)
                if learned:
                    proposed, confidence, method = learned[0], learned[1], "alias_exact"
                else:
                    cls = vocab.guess_room_class(value)
                    st = vocab.guess_space_type(value)
                    if cls is None and st is None:
                        result.unclassified_values.append(
                            {"column": col.name, "value": value, "rows": n}
                        )
                        continue
                    # one decision per value: the REC class and the ASHRAE 170 space
                    # type together; rec:Room when only a space type is known
                    proposed = {
                        "class": cls[0] if cls else "rec:Room",
                        "space_type": st[0] if st else None,
                    }
                    confidence = 0.8
                    method = (cls or st)[1]
                values_classified += 1
                _insert(
                    cur,
                    scope,
                    "room_type",
                    {"column": col.name, "value": value},
                    proposed,
                    method,
                    {"token": token, "rows": n},
                    confidence,
                )
        result.values = Count(have=values_classified, population=values_seen)
    conn.commit()
    result.groups = proposals(conn, scope).groups
    return result


def propose(
    conn: psycopg.Connection,
    scope: str,
    kind: str,
    subject: dict,
    proposed: dict,
    method: str = "agent",
    evidence: Any = None,
    confidence: float = 0.75,
) -> dict[str, Any]:
    """Write one proposal (the agent's path). Supersedes a pending one for the
    same subject. Returns the id and group key."""
    if confidence >= 0.95:
        confidence = 0.94  # nothing proposed this way auto-applies
    with conn.cursor() as cur:
        pid = _insert(cur, scope, kind, subject, proposed, method, evidence, confidence)
    conn.commit()
    return {"id": pid, "group_key": _group_key(kind, method, proposed), "status": "pending"}


@dataclass
class ProposalsResult(Result):
    scope: str = ""
    status: str = "pending"
    groups: list[ProposalGroup] = field(default_factory=list)
    total: int = 0


def proposals(
    conn: psycopg.Connection, scope: str, status: str = "pending", kind: str | None = None
) -> ProposalsResult:
    """Proposals in `scope`, collapsed into review groups."""
    result = ProposalsResult(scope=scope, status=status)
    with conn.cursor() as cur:
        cur.execute(
            """
            select group_key, kind, method, proposed, count(*), max(confidence),
                   array_agg(id order by id), (array_agg(subject order by id))[1:5],
                   (array_agg(evidence order by id))[1]
            from proposal
            where scope = %s and status = %s and (%s::text is null or kind = %s)
            group by group_key, kind, method, proposed
            order by kind, count(*) desc, group_key
            """,
            (scope, status, kind, kind),
        )
        for gk, k, m, proposed, n, conf, ids, subjects, ev in cur.fetchall():
            result.groups.append(
                ProposalGroup(gk, k, m, proposed, n, conf, list(ids), list(subjects), ev)
            )
            result.total += n
    conn.rollback()
    return result


# The proposals a load raises about the model itself: the source now says
# something else than an operator's edit (loader). Those wait on a person.
# Every other kind belongs to a mapping draft: questions about one file's
# columns and values, which nothing in the model waits on.
RELOAD_KINDS = ("source_name", "source_parent")


@dataclass
class PendingScope:
    scope: str
    pending: int  # all that is pending in the scope
    draft: int  # of those, a mapping draft's questions about a file
    disagreements: int  # of those, a source disagreeing with an operator's edit
    last: str | None = None


@dataclass
class PendingScopesResult(Result):
    scopes: list[PendingScope] = field(default_factory=list)
    draft: int = 0
    disagreements: int = 0


def pending_scopes(conn: psycopg.Connection) -> PendingScopesResult:
    """Every scope with something pending, newest first: which are mapping
    drafts left open and which hold a source's disagreement to decide."""
    result = PendingScopesResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select scope, count(*), count(*) filter (where kind = any(%s)), max(created_at)
            from proposal where status = 'pending'
            group by scope order by max(created_at) desc
            """,
            (list(RELOAD_KINDS),),
        )
        for scope, n, reload, last in cur.fetchall():
            result.scopes.append(PendingScope(scope, n, n - reload, reload, str(last)))
            result.draft += n - reload
            result.disagreements += reload
    conn.rollback()
    return result


@dataclass
class DiscardDraftResult(Result):
    scope: str = ""
    discarded: int = 0  # a draft's pending proposals closed (or that would be)
    kept: int = 0  # a source's disagreements in the scope: decide those, they are not a draft's
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def close_draft(cur: psycopg.Cursor, scope: str, by: str | None, why: str) -> int:
    """Mark what a mapping draft still has pending as superseded. Not a
    rejection: nothing is learned from it, so a class Plenum proposed
    rightly is proposed again for the next file."""
    cur.execute(
        "update proposal set status = 'superseded', decided_by = %s, decided_at = now(), "
        "note = %s where scope = %s and status = 'pending' and not (kind = any(%s))",
        (by, why, scope, list(RELOAD_KINDS)),
    )
    return cur.rowcount


def discard_draft(
    conn: psycopg.Connection, scope: str, by: str | None = None, commit: bool = False
) -> DiscardDraftResult:
    """Close a mapping draft that will not be built: its pending proposals
    are superseded, its decisions and any mapping saved from it stay. A
    source's disagreements in the same scope are left to be decided."""
    result = DiscardDraftResult(scope=scope)
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) filter (where not (kind = any(%(k)s))), "
            "count(*) filter (where kind = any(%(k)s)) "
            "from proposal where scope = %(s)s and status = 'pending'",
            {"k": list(RELOAD_KINDS), "s": scope},
        )
        result.discarded, result.kept = cur.fetchone()
        if not result.discarded:
            cur.execute("select 1 from proposal where scope = %s limit 1", (scope,))
            result.problems.append(
                f"nothing of a draft is pending in {scope!r}"
                if cur.fetchone()
                else f"no scope named {scope!r}: proposals with no scope lists them"
            )
            conn.rollback()
            return result
        if commit:
            from plenum.ops.edit import ACTOR

            who = (ACTOR.get() or by) if by in (None, "agent") else by
            close_draft(cur, scope, who, "draft discarded")
            conn.commit()
            result.committed = True
        else:
            conn.rollback()
    return result


@dataclass
class DecideResult(Result):
    decision: str = ""
    decided: int = 0
    aliases_learned: int = 0
    ids: list[int] = field(default_factory=list)


_TOKEN_OF = {
    "column_role": lambda s: vocab.normalize(s["column"]),
    "room_type": lambda s: vocab.normalize(s["value"]),
}


def decide(
    conn: psycopg.Connection,
    decision: str,
    group_key: str | None = None,
    ids: list[int] | None = None,
    value: dict | None = None,
    scope: str | None = None,
    by: str | None = None,
    note: str | None = None,
) -> DecideResult:
    """Accept, correct (with `value`) or reject a group or a list of ids. The
    decision is the record; accepted and corrected values teach the alias
    dictionary in the proposal's source scope and globally."""
    if decision not in ("accept", "correct", "reject"):
        raise ValueError("decision must be accept, correct or reject")
    if decision == "correct" and not value:
        raise ValueError("correct needs a value")
    if not group_key and not ids:
        raise ValueError("give a group_key or ids")
    status = {"accept": "accepted", "correct": "corrected", "reject": "rejected"}[decision]
    result = DecideResult(decision=decision)
    with conn.cursor() as cur:
        cur.execute(
            """
            update proposal set status = %s, decided = %s::jsonb, decided_by = %s,
                   decided_at = now(), note = %s
            where status = 'pending'
              and (%s::text is null or group_key = %s)
              and (%s::bigint[] is null or id = any(%s::bigint[]))
              and (%s::text is null or scope = %s)
            returning id, kind, subject, proposed, scope
            """,
            (
                status,
                json.dumps(value) if value else None,
                by,
                note,
                group_key,
                group_key,
                ids,
                ids,
                scope,
                scope,
            ),
        )
        rows = cur.fetchall()
        for pid, kind, subject, proposed, _scope in rows:
            result.ids.append(pid)
            if kind in ("source_name", "source_parent"):
                _apply_reload_decision(cur, pid, kind, _scope, decision, proposed, value, by)
                continue
            token_of = _TOKEN_OF.get(kind)
            if token_of is None:
                continue
            token = token_of(subject)
            canonical = value if decision == "correct" else proposed
            # aliases learn in the global scope ('') for now; per-source scopes
            # come with the first connector, where vendor matters
            if decision == "reject":
                cur.execute(
                    """
                    insert into alias (kind, scope, token, canonical, rejections)
                    values (%s, '', %s, %s::jsonb, 1)
                    on conflict (kind, scope, token) do update set rejections = alias.rejections + 1
                    """,
                    (kind, token, json.dumps(proposed)),
                )
            else:
                cur.execute(
                    """
                    insert into alias (kind, scope, token, canonical, confirmations, learned_from,
                                       last_confirmed_at)
                    values (%s, '', %s, %s::jsonb, 1, %s, now())
                    on conflict (kind, scope, token) do update set
                        canonical = excluded.canonical,
                        confirmations = case when alias.canonical = excluded.canonical
                                             then alias.confirmations + 1 else 1 end,
                        rejections = case when alias.canonical = excluded.canonical
                                          then alias.rejections else 0 end,
                        learned_from = excluded.learned_from, last_confirmed_at = now()
                    """,
                    (kind, token, json.dumps(canonical), pid),
                )
            result.aliases_learned += 1
        result.decided = len(rows)
    conn.commit()
    return result


def _apply_reload_decision(
    cur: psycopg.Cursor,
    pid: int,
    kind: str,
    scope: str,
    decision: str,
    proposed: dict,
    value: dict | None,
    by: str | None,
) -> None:
    """A reload proposal is a disagreement between the source and an operator
    edit. Accept takes the source's value and hands the field back to the
    source (origin `source`, so later reloads apply it directly); reject
    keeps the operator's; correct sets a third value, as the operator's."""
    if decision == "reject":
        return
    cur.execute("select subject_id from proposal where id = %s", (pid,))
    entity_id = cur.fetchone()[0]
    if entity_id is None:
        return
    chosen = value if decision == "correct" else proposed
    origin = "operator" if decision == "correct" else "source"
    note = f"proposal {pid}: {decision}"
    if kind == "source_name":
        name = chosen.get("name")
        if not name:
            raise ValueError("a source_name decision needs a name")
        cur.execute("select name from entity where id = %s", (entity_id,))
        before = {"name": cur.fetchone()[0]}
        cur.execute(
            "update entity set name = %s, name_origin = %s where id = %s", (name, origin, entity_id)
        )
        cur.execute(
            "insert into operator_edit (entity_id, action, before, after, edited_by, note) "
            "values (%s, 'rename', %s::jsonb, %s::jsonb, %s, %s)",
            (entity_id, json.dumps(before), json.dumps({"name": name}), by, note),
        )
    else:
        parent_ref = chosen.get("parent")  # the source's external id, or an id/name on correct
        if parent_ref is None:
            parent_id = None
        else:
            cur.execute(
                "select entity_id from identifier where source_system = %s and external_id = %s",
                (scope, parent_ref),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "select id from entity where id::text = %(s)s or name = %(s)s",
                    {"s": parent_ref},
                )
                row = cur.fetchone()
            if row is None:
                raise ValueError(f"no location matches parent {parent_ref!r}")
            parent_id = row[0]
        cur.execute("select parent_id::text from location where id = %s", (entity_id,))
        before = {"parent_id": cur.fetchone()[0]}
        cur.execute(
            "update location set parent_id = %s, parent_origin = %s where id = %s",
            (parent_id, origin, entity_id),
        )
        cur.execute(
            "insert into operator_edit (entity_id, action, before, after, edited_by, note) "
            "values (%s, 'move', %s::jsonb, %s::jsonb, %s, %s)",
            (
                entity_id,
                json.dumps(before),
                json.dumps({"parent_id": str(parent_id) if parent_id else None}),
                by,
                note,
            ),
        )


# --- build -----------------------------------------------------------------


@dataclass
class BuildMappingResult(Result):
    scope: str = ""
    name: str | None = None
    saved: bool = False
    toml: str = ""
    columns_used: list[str] = field(default_factory=list)
    pending: int = 0
    problems: list[str] = field(default_factory=list)  # stop the save
    notes: list[str] = field(default_factory=list)  # worth knowing, not blocking
    hierarchy: list[str] = field(default_factory=list)


def _decided(cur: psycopg.Cursor, scope: str) -> list[tuple[str, dict, dict]]:
    cur.execute(
        """
        select kind, subject, case when status = 'corrected' then decided else proposed end
        from proposal where scope = %s and status in ('accepted', 'corrected', 'auto_applied')
        order by id
        """,
        (scope,),
    )
    return cur.fetchall()


def build_mapping(
    conn: psycopg.Connection,
    scope: str,
    name: str | None = None,
    source_system: str = "csv",
    file: str | Path | None = None,
    commit: bool = False,
) -> BuildMappingResult:
    """Assemble a locations mapping from the scope's decisions. With `commit`
    and a `name`, save it as a source mapping usable by name in loads.
    An accepted preset short-circuits: the preset's TOML becomes the mapping."""
    result = BuildMappingResult(scope=scope, name=name)
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from proposal where scope = %s and status = 'pending'", (scope,)
        )
        result.pending = cur.fetchone()[0]
        decided = _decided(cur, scope)
        preset = next((v["preset"] for k, _, v in decided if k == "mapping_preset"), None)
        if preset:
            text = _preset_text(preset, conn)
            if text is None:
                raise ValueError(f"preset {preset!r} not found")
            if file is not None:
                insp = inspect_source(file)
                text = trim_preset(text, set(insp.header))
                text = _extend_preset(text, decided, file, insp, result)
            result.toml = text
            result.hierarchy = [
                lvl.get("class", "?") for lvl in tomllib.loads(text).get("level", [])
            ]
        else:
            result.toml = _assemble(decided, source_system, file, result)
        result.columns_used = sorted(mapping_columns(result.toml)) if result.toml else []
        if result.pending:
            result.problems.append(f"{result.pending} proposal(s) still pending in {scope!r}")
        if commit and name and result.toml and not result.problems:
            cur.execute(
                """
                insert into source_mapping
                    (name, source_system, kind, toml, fingerprint, built_from)
                values (%s, %s, 'locations', %s, %s, %s)
                on conflict (name) do update set toml = excluded.toml,
                    fingerprint = excluded.fingerprint, source_system = excluded.source_system,
                    built_from = excluded.built_from, updated_at = now()
                """,
                (name, source_system, result.toml, result.columns_used, scope),
            )
            conn.commit()
            result.saved = True
        else:
            conn.rollback()
    return result


def _extend_preset(
    text: str,
    decided: list[tuple[str, dict, dict]],
    file: str | Path,
    insp: SourceInspection,
    result: BuildMappingResult,
) -> str:
    """Columns the operator decided to keep as facts that the preset does not
    read are added to it, each on the level its value is constant within."""
    known = mapping_columns(text)
    extra: dict[str, str] = {}  # column -> key
    for kind, subject, value in decided:
        if kind == "column_role" and value.get("role") == "attribute":
            col = subject["column"]
            if col not in known and col in insp.header:
                extra[col] = value.get("key") or re.sub(r"\W+", "_", vocab.normalize(col)).strip(
                    "_"
                )
    if not extra:
        return text
    doc = tomllib.loads(text)
    levels = doc.get("level", [])
    by_role: dict[str, list[str]] = {"attribute": list(extra)}
    for col, role in preset_columns(text).items():
        if role in ("site_code", "building_code", "level"):
            by_role.setdefault(role, []).append(col)
    placement = _attribute_placement(file, insp, by_role)
    tier_of = {"rec:Site": "site", "rec:Building": "building", "rec:Level": "level"}
    for col, key in extra.items():
        where = placement.get(col, "room")
        target = None
        for lvl in levels:
            cls = lvl.get("class")
            cls = cls.get("default", "rec:Room") if isinstance(cls, dict) else cls
            if tier_of.get(cls or "rec:Room", "room") == where:
                target = lvl
                break
        target = target or levels[-1]
        target.setdefault("attributes", {})[key] = f"{{{col}}}"
        result.notes.append(f"{where}: {col!r} kept as {key}")
    return tomli_w.dumps(doc)


_ROLE_ORDER = ("site_code", "building_code", "level", "room_code")
_LEVEL_OF_ROLE = {"site_code": "site", "building_code": "building", "level": "level"}


def _attribute_placement(
    file: str | Path, insp: SourceInspection, by_role: dict[str, list[str]]
) -> dict[str, str]:
    """For each attribute column, the highest level whose key it is constant
    within: an address that never varies inside a building code belongs on
    the building, not on every room. Rows with an empty value are ignored."""
    attrs = by_role.get("attribute", [])
    if not attrs:
        return {}
    index = {c.name: c.index for c in insp.columns}
    _, _, rows = _read_rows(Path(file))
    body = [r for r in rows[insp.skip_rows + 1 :] if any(x.strip() for x in r)]

    def cell(r: list[str], name: str) -> str:
        i = index.get(name)
        return r[i].strip() if i is not None and i < len(r) else ""

    hierarchy = [r for r in ("site_code", "building_code", "level") if by_role.get(r)]
    key_cols = [by_role[r][0] for r in hierarchy]
    out: dict[str, str] = {}
    for col in attrs:
        placed = "room"
        filled = sum(1 for r in body if cell(r, col))
        if filled * 2 < len(body):
            out[col] = placed  # sparse: constancy would be a weak signal; keep on the room
            continue
        for depth, role in enumerate(hierarchy, start=1):
            # the key at this level is the tuple of keys down to it
            seen: dict[tuple, str] = {}
            ok = True
            for r in body:
                v = cell(r, col)
                if not v:
                    continue
                k = tuple(cell(r, kc) for kc in key_cols[:depth])
                if k in seen and seen[k] != v:
                    ok = False
                    break
                seen[k] = v
            if ok and seen:
                placed = _LEVEL_OF_ROLE[role]
                break
        out[col] = placed
    return out


def _assemble(
    decided: list[tuple[str, dict, dict]],
    source_system: str,
    file: str | Path | None,
    result: BuildMappingResult,
) -> str:
    roles: dict[str, str] = {}
    keys: dict[str, str] = {}  # attribute column -> the key the operator gave it
    class_map: dict[str, str] = {}
    space_map: dict[str, str] = {}
    type_column: str | None = None
    for kind, subject, value in decided:
        if kind == "column_role":
            roles[subject["column"]] = value["role"]
            if value.get("key"):
                keys[subject["column"]] = value["key"]
        elif kind == "room_type":
            type_column = subject["column"]
            if value.get("class") and value["class"] != "rec:Room":
                class_map[subject["value"]] = value["class"]
            if value.get("space_type"):
                space_map[subject["value"]] = value["space_type"]
    by_role: dict[str, list[str]] = {}
    for col, role in roles.items():
        by_role.setdefault(role, []).append(col)
    if "room_code" not in by_role and "building_code" not in by_role:
        result.problems.append("no column decided as room_code or building_code; nothing to load")
        return ""

    def one(role: str) -> str | None:
        cols = by_role.get(role, [])
        if len(cols) > 1:
            result.problems.append(
                f"{len(cols)} columns decided as {role}: {cols}; using {cols[0]}"
            )
        return cols[0] if cols else None

    source: dict[str, Any] = {"system": source_system}
    placement: dict[str, str] = {}  # attribute column -> the level key it is constant within
    if file is not None:
        insp = inspect_source(file)
        source["skip_rows"] = insp.skip_rows
        source["encoding"] = insp.encoding
        placement = _attribute_placement(file, insp, by_role)
    ignored = by_role.get("ignore", [])
    if ignored:
        source["ignore"] = ignored

    levels: list[dict[str, Any]] = []
    id_parts: list[str] = []
    site, bldg, lvl, room = (one(r) for r in _ROLE_ORDER)
    if site:
        id_parts.append(f"{{{site}}}")
        name_col = one("site_name") or site
        levels.append({"id": "-".join(id_parts), "name": f"{{{name_col}}}", "class": "rec:Site"})

    def attrs_for(level_key: str | None) -> dict[str, Any]:
        """Attribute columns whose value is constant within this level's key."""
        out: dict[str, Any] = {}
        for col in by_role.get("attribute", []):
            if placement.get(col, "room") == level_key:
                key = keys.get(col) or re.sub(r"\W+", "_", vocab.normalize(col)).strip("_")
                out[key] = f"{{{col}}}"
        return out

    if site:
        levels[-1]["attributes"] = {**levels[-1].get("attributes", {}), **attrs_for("site")}
    if bldg:
        id_parts.append(f"{{{bldg}}}")
        name_col = one("building_name") or bldg
        levels.append(
            {
                "id": "-".join(id_parts),
                "name": f"{{{name_col}}}",
                "class": "rec:Building",
                "attributes": {"building_code": f"{{{bldg}}}", **attrs_for("building")},
            }
        )
        if name_col != bldg:
            levels[-1]["name_fallback"] = f"{{{bldg}}}"  # a blank name: the building code
    if lvl:
        if not bldg:
            result.problems.append("a level column without a building column cannot be placed")
        id_parts.append(f"{{{lvl}}}")
        levels.append(
            {
                "id": "-".join(id_parts),
                "name": f"Level {{{lvl}}}",
                "class": "rec:Level",
                "attributes": {"level_number": f"{{{lvl}}}", **attrs_for("level")},
            }
        )
    if room:
        if not lvl:
            result.problems.append(
                "rooms need a level column above them (Site > Building > Level > Room)"
            )
        id_parts.append(f"{{{room}}}")
        name_col = one("room_name") or room
        entry: dict[str, Any] = {"id": "-".join(id_parts), "name": f"{{{name_col}}}"}
        if name_col != room:
            # a room with a blank name is called by its number, as people call it,
            # not by the key the load makes (building-level-room)
            entry["name_fallback"] = f"{{{room}}}"
        attrs: dict[str, Any] = {}
        if type_column and class_map:
            entry["class"] = {"column": type_column, "default": "rec:Room", "map": class_map}
        else:
            entry["class"] = "rec:Room"
        if type_column and space_map:
            entry["space_type"] = {"column": type_column, "map": space_map}
        if type_column:
            attrs["room_type"] = f"{{{type_column}}}"
        for i, col in enumerate(by_role.get("area", [])):
            # the first area column is the room's area; the rest keep their own names
            key = "area" if i == 0 else re.sub(r"\W+", "_", vocab.normalize(col)).strip("_")
            key = re.sub(r"_(ft2|m2|sqft|sqm|sf)$", "", key)
            attrs[key] = {"column": col, "unit": vocab.area_unit(col) or "ft2", "type": "number"}
            if vocab.area_unit(col) is None:
                result.notes.append(f"area column {col!r} names no unit; assumed ft2")
            if i == 1:
                result.notes.append(
                    f"{by_role['area'][0]!r} is the room area; other area columns are attributes"
                )
        attrs.update(attrs_for("room"))
        if attrs:
            entry["attributes"] = attrs
        levels.append(entry)
    placed_up = [(c, lv) for c, lv in placement.items() if lv != "room"]
    if placed_up:
        result.notes.append(
            "placed on the "
            + "; ".join(f"{lv}: {c!r}" for c, lv in placed_up)
            + " (same value for every row of that "
            + ", ".join(sorted({lv for _, lv in placed_up}))
            + ")"
        )
    result.hierarchy = [
        lv["class"] if isinstance(lv["class"], str) else "rec:Room+" for lv in levels
    ]
    return tomli_w.dumps({"source": source, "level": levels})


# --- saved mappings --------------------------------------------------------


@dataclass
class MappingInfo:
    name: str
    source_system: str
    kind: str
    columns: list[str]
    built_from: str | None
    updated_at: Any
    origin: str = "saved"  # saved | package


@dataclass
class MappingsResult(Result):
    mappings: list[MappingInfo] = field(default_factory=list)


def mappings(conn: psycopg.Connection) -> MappingsResult:
    """Saved mappings and the package presets, by name."""
    result = MappingsResult()
    for name, text in _package_presets().items():
        src = tomllib.loads(text).get("source", {}).get("system", "csv")
        result.mappings.append(
            MappingInfo(
                name, src, "locations", sorted(mapping_columns(text)), None, None, "package"
            )
        )
    with conn.cursor() as cur:
        cur.execute(
            "select name, source_system, kind, fingerprint, built_from, updated_at "
            "from source_mapping order by name"
        )
        for name, src, kind, fp, built, upd in cur.fetchall():
            result.mappings.append(MappingInfo(name, src, kind, list(fp), built, upd))
    conn.rollback()
    return result


def resolve_mapping(conn: psycopg.Connection, mapping: str | Path) -> Path:
    """A mapping argument is a file path if one exists, else a saved or package
    mapping name; names are materialized to a temp file for the adapter."""
    p = Path(mapping)
    if p.exists():
        return p
    text = _preset_text(str(mapping), conn)
    if text is None:
        raise FileNotFoundError(f"no mapping file or saved mapping named {mapping!r}")
    import tempfile

    tmp = Path(tempfile.gettempdir()) / f"plenum-mapping-{str(mapping)}.toml"
    tmp.write_text(text, encoding="utf-8")
    return tmp


# --- vocabulary ------------------------------------------------------------


@dataclass
class VocabularyResult(Result):
    column_roles: list[str] = field(default_factory=list)
    space_types: list[dict[str, str]] = field(default_factory=list)
    location_classes: list[dict[str, str]] = field(default_factory=list)
    proposal_kinds: list[str] = field(default_factory=list)


def vocabulary(conn: psycopg.Connection) -> VocabularyResult:
    """The values a proposal may use: column roles, ASHRAE 170 space-type
    codes, and the non-deprecated REC location classes the model knows."""
    result = VocabularyResult(
        column_roles=list(vocab.ROLES),
        proposal_kinds=["column_role", "room_type", "mapping_preset"],
    )
    with conn.cursor() as cur:
        cur.execute("select code, label, coalesce(standard, '') from space_type order by code")
        result.space_types = [
            {"code": c, "label": lbl, "standard": s} for c, lbl, s in cur.fetchall()
        ]
        cur.execute(
            "select curie, label from brick_class "
            "where kind = 'Location' and not deprecated and curie like 'rec:%%' order by curie"
        )
        result.location_classes = [{"curie": c, "label": lbl} for c, lbl in cur.fetchall()]
    conn.rollback()
    return result
