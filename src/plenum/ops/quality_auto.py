"""Automatic cleaning (0.33.0): Plenum commits its own suggested fill on a
small finding, by a fixed rule an owner turned on. No model decides anything
here; the fill is the one the Data quality page would have preselected
(`quality_fix._suggest`), and it is a correction like a person's: the
measured samples are kept, the new ones are marked estimated, and it is
undone the same way.

**When a finding is cleaned.** Every line must be true:

    the master switch and the switch for that kind of finding are on
    the point is not critical (see below)
    the point has a class of its own (not the bare `brick:Point`)
    the point is established: its samples have meant the same thing for
        `established_days` (its published setup has not changed)
    the finding is over, and lasted no longer than the limit for the
        point's age: `short_minutes`, or `long_minutes` from `long_days`
    Plenum has a suggestion for it
    Plenum has not already cleaned `per_day` findings of the point in the
        last 24 hours (a point that keeps failing wants repair)
    Plenum has not cleaned this finding before (a person undid it)

**Critical points.** A line of `quality_critical` is a point class (and
every class under it), what the point is on (a class of equipment, meter,
loop or system, and every class under it), or both. One point can be said
critical, or not critical, by itself; that wins. A critical point is never
cleaned by Plenum, and its findings are listed first.

**Established.** `quality_trust` keeps, a point, since when its published
setup (`point_stream.setup_hash`: its unit, adjustment, what it is bound
to) has been what it is. A point seen for the first time counts from its
first sample in the store. A setup that changes starts the count again.

The run is part of the data quality job (`quality.run`), after the checks.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

import psycopg

from plenum.ops import quality, quality_fix
from plenum.ops.results import Result
from plenum.publish.clickhouse import Store, StoreError

KINDS = ("missing", "spike", "range", "counter")  # stuck values are never cleaned
BY = "Plenum, by rule"
UNCLASSED = ("", "brick:Point")
_PER_RUN = 200  # findings cleaned in one building in one run of the job
_NUMBERS = {
    "established_days": (1, 3650),
    "long_days": (1, 3650),
    "short_minutes": (1, 120),
    "long_minutes": (1, 120),
    "per_day": (1, 100),
}


@dataclass
class Auto:
    on: bool = False
    missing: bool = False
    spike: bool = False
    range: bool = False
    counter: bool = False
    established_days: int = 30
    long_days: int = 90
    short_minutes: int = 15
    long_minutes: int = 60
    per_day: int = 3
    set_by: str | None = None
    set_at: dt.datetime | None = None

    @property
    def kinds(self) -> list[str]:
        return [k for k in KINDS if getattr(self, k)]

    def limit(self, days: float) -> dt.timedelta | None:
        """The longest finding cleaned on a point this many days old."""
        if days < self.established_days:
            return None
        return dt.timedelta(
            minutes=self.long_minutes if days >= self.long_days else self.short_minutes
        )


_AUTO_COLS = (
    "is_on, missing, spike, range, counter, established_days, long_days, short_minutes, "
    "long_minutes, per_day, set_by, set_at"
)


def load(cur: psycopg.Cursor) -> Auto:
    cur.execute(f"select {_AUTO_COLS} from quality_auto")  # noqa: S608 - a constant
    row = cur.fetchone()
    return Auto(*row) if row else Auto()


# --- critical points -------------------------------------------------------------


@dataclass
class Critical:
    id: str
    group: str | None  # a point class; None: every point
    group_words: str
    on: str | None  # the class of what the point is on; None: anywhere
    on_words: str
    point_id: str | None = None
    critical: bool = True
    origin: str = "owner"  # plenum: a line Plenum came with
    words: str = ""
    points: int = 0  # points in the store it covers now
    set_by: str | None = None
    set_at: dt.datetime | None = None
    problem: str | None = None


def _plain(curie: str) -> str:
    return curie.split(":", 1)[-1].replace("_", " ")


def load_critical(cur: psycopg.Cursor) -> list[Critical]:
    cur.execute(
        """
        select c.id::text, c.class_curie, c.on_curie, c.point_id::text, c.critical, c.origin,
               c.set_by, c.set_at,
               coalesce(b.label, replace(b.local_name, '_', ' ')), b.iri,
               coalesce(o.label, replace(o.local_name, '_', ' ')), o.iri,
               ps.row ->> 'point_name', ps.row ->> 'owner_name'
        from quality_critical c
        left join brick_class b on b.curie = c.class_curie
        left join brick_class o on o.curie = c.on_curie
        left join point_stream ps on ps.point_id = c.point_id
        order by (c.point_id is not null), (c.on_curie is distinct from 'brick:Meter'),
                 o.local_name nulls first, b.local_name nulls first, c.set_at
        """
    )
    out = []
    for (
        cid,
        cls,
        on,
        pid,
        crit,
        origin,
        by,
        at,
        label,
        iri,
        on_label,
        on_iri,
        pn,
        own,
    ) in cur.fetchall():
        one = Critical(
            id=cid,
            group=cls,
            group_words=(label or _plain(cls)) if cls else "Every point",
            on=on,
            on_words=(on_label or _plain(on)) if on else "",
            point_id=pid,
            critical=crit,
            origin=origin,
            set_by=by,
            set_at=at,
        )
        if pid:
            words = " ".join(x for x in (own, pn) if x)
            one.group_words = words or "a point no longer in the store"
            one.words = one.group_words + (": critical" if crit else ": not critical")
        else:
            one.words = one.group_words + (f" on any {one.on_words}" if on else ", anywhere")
            if (cls and iri is None) or (on and on_iri is None):
                missing = cls if (cls and iri is None) else on
                one.problem = (
                    f"{missing} is not a class in the Brick that is loaded: it decides nothing"
                )
        out.append(one)
    return out


def _owner_classes(cur: psycopg.Cursor, owners: set[str]) -> dict[str, str]:
    """What each owner (equipment, meter, loop, system, room) is: its class."""
    ids = []
    for o in owners:
        try:
            ids.append(str(uuid.UUID(o)))
        except (ValueError, TypeError):
            continue
    if not ids:
        return {}
    cur.execute(
        "select e.id::text, b.curie from entity e join brick_class b on b.iri = e.brick_class "
        "where e.id = any(%s::uuid[])",
        (ids,),
    )
    return dict(cur.fetchall())


def _stream_points(cur: psycopg.Cursor, building: str | None = None) -> list[tuple]:
    """(point id, its class, its owner's id) of the points in the store."""
    cur.execute(
        "select point_id::text, coalesce(row ->> 'class_id', ''), row ->> 'owner_id' "
        "from point_stream where removed_at is null "
        "and (%(b)s::uuid is null or building_id = %(b)s::uuid)",
        {"b": building},
    )
    return cur.fetchall()


class _Decider:
    """Says which points are critical, for the lines given."""

    def __init__(self, cur: psycopg.Cursor, lines: list[Critical], points: list[tuple]):
        self.lines = [x for x in lines if not x.problem]
        owners = _owner_classes(cur, {o for _, _, o in points if o})
        self.cls = {pid: cls for pid, cls, _ in points}
        self.on = {pid: owners.get(o or "", "") for pid, _, o in points}
        self.above = quality._above(cur, {c for c in (*self.cls.values(), *self.on.values()) if c})

    def covers(self, line: Critical, pid: str) -> bool:
        if line.point_id:
            return line.point_id == pid
        if line.group and line.group not in self.above.get(self.cls.get(pid, ""), {}):
            return False
        return not line.on or line.on in self.above.get(self.on.get(pid, ""), {})

    def critical(self, pid: str) -> bool:
        said = [x.critical for x in self.lines if x.point_id == pid]
        if said:
            return said[0]
        return any(self.covers(x, pid) for x in self.lines if not x.point_id)


def critical_points(cur: psycopg.Cursor, building: str | None = None) -> set[str]:
    """The critical points of a building (or of every building)."""
    points = _stream_points(cur, building)
    d = _Decider(cur, load_critical(cur), points)
    return {pid for pid, _, _ in points if d.critical(pid)}


@dataclass
class CriticalResult(Result):
    lines: list[Critical] = field(default_factory=list)
    points: int = 0  # critical points in the store now, all lines together
    # what a line can be for, of the points in the store: {group, words, points}
    groups: list[dict[str, Any]] = field(default_factory=list)
    # what a point can be on: {on, words, points}
    on: list[dict[str, Any]] = field(default_factory=list)


def critical(conn: psycopg.Connection) -> CriticalResult:
    """The lines that say which points are critical, with how many points in
    the store each covers, and what a new line can be for."""
    result = CriticalResult()
    with conn.cursor() as cur:
        points = _stream_points(cur)
        result.lines = load_critical(cur)
        d = _Decider(cur, result.lines, points)
        for line in result.lines:
            line.points = sum(d.covers(line, pid) for pid, _, _ in points)
        result.points = sum(d.critical(pid) for pid, _, _ in points)
        cur.execute(
            """
            select b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')), count(*)
            from point_stream ps join brick_class b on b.curie = ps.row ->> 'class_id'
            where ps.removed_at is null group by 1, 2 order by 3 desc, 2
            """
        )
        result.groups = [{"group": c, "words": w, "points": n} for c, w, n in cur.fetchall()]
        cur.execute(
            """
            select b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')), count(*)
            from point_stream ps
            join entity e on e.id::text = ps.row ->> 'owner_id'
            join brick_class b on b.iri = e.brick_class
            where ps.removed_at is null group by 1, 2 order by 3 desc, 2
            """
        )
        result.on = [{"on": c, "words": w, "points": n} for c, w, n in cur.fetchall()]
    conn.rollback()
    return result


@dataclass
class CriticalSetResult(Result):
    action: str = "set_critical_points"
    line: Critical | None = None
    removed: bool = False
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _class(cur: psycopg.Cursor, said: str | None, what: str) -> str | None:
    s = (said or "").strip()
    if not s or s.lower() in ("any", "anywhere", "every point", "all"):
        return None
    cur.execute("select resolve_brick_class(%s)", (s,))
    iri = cur.fetchone()[0]
    if iri is None and ":" not in s:
        cur.execute(
            "select iri from brick_class where not deprecated and "
            "(lower(local_name) = %s or lower(label) = %s) limit 1",
            ("_".join(s.lower().split()), s.lower()),
        )
        row = cur.fetchone()
        iri = row[0] if row else None
    if iri is None:
        raise ValueError(f"{said!r} is not a class in the Brick that is loaded ({what})")
    cur.execute("select curie from brick_class where iri = %s", (iri,))
    return cur.fetchone()[0]


def _point(cur: psycopg.Cursor, said: str) -> str:
    ref = said.strip()
    ref = ref[6:].strip() if ref.lower().startswith("point:") else ref
    try:
        return str(uuid.UUID(ref))
    except ValueError:
        raise ValueError("a point is named by its id, as data_quality gives it") from None


_CRIT_NOTE = (
    "A critical point is never cleaned by Plenum itself, and what is found on it is listed "
    "first. It is used from the next run of the checks."
)


def set_critical(
    conn: psycopg.Connection,
    group: str | None = None,
    on: str | None = None,
    point: str | None = None,
    critical: bool = True,
    remove: bool = False,
    by: str | None = None,
    commit: bool = False,
) -> CriticalSetResult:
    """Add a line to the critical points, or take one away (`remove`).
    `group` is a Brick point class by name (the classes under it are
    covered); `on` is the class of what the point is on (`AHU`, `Meter`,
    `Chiller`: equipment, a loop or a system); give either or both. Or give
    `point`, one point by its id, with `critical` false to say it is not
    critical whatever the lines say. Dry run unless `commit`."""
    result = CriticalSetResult()
    with conn.cursor() as cur:
        try:
            if point:
                if group or on:
                    raise ValueError("give a point, or a class and what it is on, not both")
                pid, cls, where = _point(cur, point), None, None
            else:
                pid = None
                cls, where = _class(cur, group, "group"), _class(cur, on, "on")
                if cls is None and where is None:
                    raise ValueError("say which points: a class, what they are on, or one point")
                if not critical:
                    raise ValueError("only one point can be said not to be critical")
        except ValueError as exc:
            result.problems.append(str(exc))
            conn.rollback()
            return result
        key = (cls or "", where or "", pid or "")
        had = next(
            (x for x in load_critical(cur) if (x.group or "", x.on or "", x.point_id or "") == key),
            None,
        )
        if remove:
            if had is None:
                result.problems.append("there is no such line in the critical points")
                conn.rollback()
                return result
            cur.execute("delete from quality_critical where id = %s", (had.id,))
            result.line, result.removed = had, True
        else:
            if had:
                cur.execute(
                    "update quality_critical set critical = %s, set_by = %s, set_at = now() "
                    "where id = %s",
                    (critical, by, had.id),
                )
            else:
                cur.execute(
                    "insert into quality_critical (class_curie, on_curie, point_id, critical, "
                    "set_by) values (%s, %s, %s, %s, %s)",
                    (cls, where, pid, critical, by),
                )
            result.line = next(
                x
                for x in load_critical(cur)
                if (x.group or "", x.on or "", x.point_id or "") == key
            )
        points = _stream_points(cur)
        d = _Decider(cur, [result.line], points)
        result.line.points = sum(d.covers(result.line, p) for p, _, _ in points)
        result.note = _CRIT_NOTE
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- the switches ----------------------------------------------------------------


@dataclass
class Would:
    """What a run would clean now, or cleaned."""

    findings: int = 0
    points: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    # why the others were left: reason -> how many findings
    left: dict[str, int] = field(default_factory=dict)
    more: bool = False  # the run stopped at its limit: the next goes on
    # the same, as the list shows it: devices of a node that went quiet together
    # are one outage, a line of one device is one event (`quality.events`)
    outages: int = 0  # outages with a finding it would clean
    events: int = 0  # other events with one
    left_outages: int = 0  # outages with a finding left for a person
    left_events: int = 0
    left_points: int = 0
    # why they were left: reason -> {findings, outages, events, points}
    left_in: dict[str, dict[str, int]] = field(default_factory=dict)
    words: str = ""  # all of it as a sentence: outages and events first, points second


@dataclass
class AutoResult(Result):
    action: str = "data_quality_auto"
    auto: Auto = field(default_factory=Auto)
    kinds: list[str] = field(default_factory=list)  # the kinds switched on
    cleaning: bool = False  # the master switch and at least one kind are on
    would: Would | None = None  # what the next run would clean (None: the store was not read)
    cleaned_7d: int = 0  # corrections Plenum made in the last 7 days, not undone
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _would(
    conn: psycopg.Connection,
    a: Auto,
    store: Store | None,
    result: AutoResult,
    now: dt.datetime | None = None,
) -> None:
    """Count what a run with these switches would clean, over every building."""
    if not (a.on and a.kinds):
        result.would = Would()
        return
    opened = None
    try:
        if store is None:
            store = opened = quality_fix._open(conn, None)[0]
        with conn.cursor() as cur:
            cur.execute("select building_id::text from point_stream_building where streaming")
            buildings = [r[0] for r in cur.fetchall()]
        conn.rollback()
        total = Would()
        for b in buildings:
            one = run_building(conn, store, b, auto=a, dry=True, now=now)
            total.findings += one.findings
            total.points += one.points
            total.more = total.more or one.more
            for k in ("outages", "events", "left_outages", "left_events", "left_points"):
                setattr(total, k, getattr(total, k) + getattr(one, k))
            for k, n in one.by_kind.items():
                total.by_kind[k] = total.by_kind.get(k, 0) + n
            for k, n in one.left.items():
                total.left[k] = total.left.get(k, 0) + n
            for k, d in one.left_in.items():
                mine = total.left_in.setdefault(k, {})
                for x, n in d.items():
                    mine[x] = mine.get(x, 0) + n
        total.words = would_words(total)
        result.would = total
    except StoreError as exc:
        result.note = f"What it would clean was not counted: {exc}"
    finally:
        if opened is not None:
            opened.close()


def auto(
    conn: psycopg.Connection,
    count: bool = True,
    store: Store | None = None,
    now: dt.datetime | None = None,
) -> AutoResult:
    """The switches and limits of automatic cleaning, and (`count`) what the
    next run would clean with them."""
    result = AutoResult()
    with conn.cursor() as cur:
        a = result.auto = load(cur)
        cur.execute(
            "select count(*) from quality_correction where auto is not null and state = 'done' "
            "and made_at > now() - interval '7 days'"
        )
        result.cleaned_7d = cur.fetchone()[0]
    conn.rollback()
    result.kinds, result.cleaning = a.kinds, a.on and bool(a.kinds)
    if count:
        _would(conn, a, store, result, now)
    return result


def set_auto(
    conn: psycopg.Connection,
    on: bool | None = None,
    missing: bool | None = None,
    spike: bool | None = None,
    range: bool | None = None,  # noqa: A002 - the check's name
    counter: bool | None = None,
    established_days: int | None = None,
    long_days: int | None = None,
    short_minutes: int | None = None,
    long_minutes: int | None = None,
    per_day: int | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    now: dt.datetime | None = None,
) -> AutoResult:
    """Change the switches and limits of automatic cleaning; what is not
    given stays. `on` is the master switch; `missing`, `spike`, `range` and
    `counter` are the kinds of finding Plenum may clean. A point is
    established after `established_days` of unchanged setup, and findings up
    to `short_minutes` long are cleaned on it; from `long_days`, up to
    `long_minutes`. After `per_day` cleaned on one point in a day the rest
    wait for a person. The dry run counts what the next run would clean.
    Dry run unless `commit`."""
    result = AutoResult(action="set_data_quality_auto")
    given = {
        k: v
        for k, v in (
            ("is_on", on),
            ("missing", missing),
            ("spike", spike),
            ("range", range),
            ("counter", counter),
            ("established_days", established_days),
            ("long_days", long_days),
            ("short_minutes", short_minutes),
            ("long_minutes", long_minutes),
            ("per_day", per_day),
        )
        if v is not None
    }
    for k, (lo, hi) in _NUMBERS.items():
        if k in given and not (isinstance(given[k], int) and lo <= given[k] <= hi):
            result.problems.append(f"{k} is a whole number from {lo} to {hi}")
    with conn.cursor() as cur:
        a = load(cur)
        for k, v in given.items():
            setattr(a, "on" if k == "is_on" else k, v)
        if a.long_days < a.established_days:
            result.problems.append("long_days is not less than established_days")
        if a.long_minutes < a.short_minutes:
            result.problems.append("long_minutes is not less than short_minutes")
        if not given:
            result.problems.append("say what to change: a switch or a limit")
        if result.problems:
            conn.rollback()
            return result
        sets = ", ".join(f"{k} = %s" for k in given)
        cur.execute(
            f"update quality_auto set {sets}, set_by = %s, set_at = now()",  # noqa: S608
            (*given.values(), by),
        )
        result.auto = load(cur)
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    result.kinds, result.cleaning = a.kinds, a.on and bool(a.kinds)
    _would(conn, a, store, result, now)
    if not result.note:
        result.note = (
            "Used from the next run of the checks. Turning it off stops new cleaning; what "
            "was cleaned stays until it is undone."
        )
    return result


def _n(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


def _events(outages: int, events: int) -> str:
    """ "4 outages and 5 smaller events", whichever there are."""
    said = [_n(outages, "outage")] if outages else []
    if events:
        said.append(_n(events, "smaller event" if outages else "event"))
    return " and ".join(said)


# why a finding was left, as it reads after "4 outages ..."
LEFT_WORDS = {
    "the point is not established yet": "on points that are too new",
    "a critical point": "on critical points",
    "the point has no class": "on points Plenum cannot classify",
    "longer than the limit": "longer than the limit",
    "Plenum has no suggestion for it": "with no fix Plenum is sure of",
    "a person undid Plenum's fix": "that someone undid before",
    "the point reached its fixes for the day": "on points that keep failing",
    "not a number point in the store": "on points that are not numbers",
    "the fill was refused": "where the fill was refused",
}


def would_words(w: Would) -> str:
    """What a run would clean and what it would leave, in outages and
    events first and points second, the way the list shows them."""
    if w.findings:
        said = (
            f"The next check would clean {_events(w.outages, w.events)}: "
            f"{_n(w.findings, 'problem')} on {_n(w.points, 'point')}"
            + (", and more after that." if w.more else ".")
        )
    else:
        said = "The next check would clean nothing."
    if w.left:
        parts = []
        for why, n in sorted(w.left.items(), key=lambda x: -x[1]):
            d = w.left_in.get(why, {})
            what = _events(d.get("outages", 0), d.get("events", 0)) or _n(n, "problem")
            parts.append(
                f"{what} {LEFT_WORDS.get(why, why)} "
                f"({_n(n, 'problem')} on {_n(d.get('points', 0), 'point')})"
            )
        said += (
            f" Left for you: {_events(w.left_outages, w.left_events)}, "
            f"on {_n(w.left_points, 'point')}. That is " + "; ".join(parts) + "."
        )
    return said


# --- the run ---------------------------------------------------------------------

_T = "toDateTime64({%s:String}, 3, 'UTC')"
_IDS = 400  # point ids in one question to the store


def _trust(
    cur: psycopg.Cursor, store: Store, building: str, now: dt.datetime, write: bool
) -> dict[str, dt.datetime]:
    """Since when each of a building's points has been what it is."""
    cur.execute(
        "select ps.point_id::text, ps.setup_hash, t.setup_hash, t.since "
        "from point_stream ps left join quality_trust t on t.point_id = ps.point_id "
        "where ps.building_id = %s and ps.removed_at is null",
        (building,),
    )
    rows = cur.fetchall()
    out: dict[str, dt.datetime] = {}
    new = [pid for pid, _, had, _ in rows if had is None]
    first: dict[str, dt.datetime] = {}
    # a few hundred ids a question: the store refuses one that names a whole
    # building's points (its limit on the length of one value)
    for at in range(0, len(new), _IDS):
        got = store.query(
            "SELECT toString(point_id), min(ts) FROM {db}.point_data "  # noqa: S608
            "WHERE point_id IN {ids:Array(UUID)} GROUP BY point_id",
            {"ids": new[at : at + _IDS]},
        )
        first.update({pid: quality._naive(t) for pid, t in got})
    for pid, setup, had, since in rows:
        if had is None:
            since = min(first.get(pid, now), now)
        elif had != setup:
            since = now
        else:
            out[pid] = since
            continue
        out[pid] = since
        if write:
            cur.execute(
                "insert into quality_trust (point_id, setup_hash, since) values (%s, %s, %s) "
                "on conflict (point_id) do update set setup_hash = excluded.setup_hash, "
                "since = excluded.since",
                (pid, setup, since),
            )
    return out


def _acting(conn: psycopg.Connection, who: str | None) -> None:
    """Whose changes Activity keeps on this connection (None: nobody's)."""
    with conn.cursor() as cur:
        cur.execute(
            "select set_config('plenum.actor', %s, false), set_config('plenum.via', %s, false)",
            (who or "", "rule" if who else ""),
        )
    conn.commit()


def run_building(
    conn: psycopg.Connection,
    store: Store,
    building: str,
    auto: Auto | None = None,
    dry: bool = False,
    now: dt.datetime | None = None,
) -> Would:
    """Clean what the rule allows in one building (`dry`: only count it)."""
    out = Would()
    now = quality._naive(now or dt.datetime.now(dt.UTC))
    with conn.cursor() as cur:
        a = auto or load(cur)
        if not (a.on and a.kinds):
            conn.rollback()
            return out
        cur.execute(
            """
            select f.id::text, f.point_id::text, f.kind, f.started_at, f.ended_at,
                   exists (select 1 from quality_correction c
                           where c.finding_id = f.id and c.auto is not null)
            from quality_finding f
            where f.building_id = %s and f.outcome is null and f.ended_at is not null
              and f.kind = any(%s)
            order by f.started_at
            """,
            (building, a.kinds),
        )
        waiting = cur.fetchall()
        if not waiting:
            conn.rollback()
            return out
        points = {p.id: p for p in quality._points(cur, building)}
        crit = critical_points(cur, building)
        since = _trust(cur, store, building, now, write=not dry)
        cur.execute(
            "select point_id::text, count(*) from quality_correction "
            "where building_id = %s and auto is not null and made_at > now() - interval '1 day' "
            "group by 1",
            (building,),
        )
        today = dict(cur.fetchall())
    if dry:
        conn.rollback()
    else:
        conn.commit()

    fate: dict[str, str | None] = {}  # finding -> why it was left (None: cleaned)
    at: list[str] = []  # the finding the loop is at

    def leave(why: str) -> None:
        out.left[why] = out.left.get(why, 0) + 1
        fate[at[-1]] = why

    cleaned: set[str] = set()
    if not dry:
        _acting(conn, BY)
    try:
        for fid, pid, kind, start, end, before in waiting:
            at.append(fid)
            p = points.get(pid)
            if before:
                leave("a person undid Plenum's fix")
            elif p is None or p.kind != "number":
                leave("not a number point in the store")
            elif pid in crit:
                leave("a critical point")
            elif p.cls in UNCLASSED:
                leave("the point has no class")
            else:
                days = (now - since.get(pid, now)).total_seconds() / 86400
                limit = a.limit(days)
                if limit is None:
                    leave("the point is not established yet")
                elif end - start > limit:
                    leave("longer than the limit")
                elif today.get(pid, 0) >= a.per_day:
                    leave("the point reached its fixes for the day")
                elif out.findings >= _PER_RUN:
                    out.more = True
                else:
                    seen = quality_fix.preview(conn, fid, store=store, basic=True)
                    if not seen.ok or not seen.suggested:
                        leave("Plenum has no suggestion for it")
                        continue
                    if not dry:
                        did = quality_fix.fill(
                            conn, fid, seen.suggested, by=BY, commit=True, store=store
                        )
                        if not did.committed:
                            leave("the fill was refused")
                            continue
                        rule = {
                            "kind": kind,
                            "days": round(days, 1),
                            "limit_minutes": int(limit.total_seconds() // 60),
                            "method": seen.suggested,
                            **{k: v for k, v in asdict(a).items() if k in _NUMBERS},
                        }
                        with conn.cursor() as cur:
                            cur.execute(
                                "update quality_correction set auto = %s where id = %s",
                                (json.dumps(rule), did.correction),
                            )
                        conn.commit()
                    today[pid] = today.get(pid, 0) + 1
                    out.findings += 1
                    out.by_kind[kind] = out.by_kind.get(kind, 0) + 1
                    cleaned.add(pid)
                    fate[fid] = None
    finally:
        if not dry:
            _acting(conn, None)
    out.points = len(cleaned)
    if dry and fate:
        _count_events(conn, out, fate, {w[0]: w[1] for w in waiting})
    return out


def _count_events(
    conn: psycopg.Connection, out: Would, fate: dict[str, str | None], point: dict[str, str]
) -> None:
    """Say the count in outages and events too (`quality.events`)."""
    with conn.cursor() as cur:
        part = quality.events(cur, list(fate))
    conn.rollback()
    done: set[tuple[str, str]] = set()
    left: set[tuple[str, str]] = set()
    left_points: set[str] = set()
    by: dict[str, tuple[set, set]] = {}
    for fid, why in fate.items():
        ev = part.get(fid)
        if ev is None:
            continue
        if why is None:
            done.add(ev)
            continue
        left.add(ev)
        left_points.add(point[fid])
        evs, pts = by.setdefault(why, (set(), set()))
        evs.add(ev)
        pts.add(point[fid])
    out.outages = sum(k == "outage" for k, _ in done)
    out.events = len(done) - out.outages
    out.left_outages = sum(k == "outage" for k, _ in left)
    out.left_events = len(left) - out.left_outages
    out.left_points = len(left_points)
    for why, (evs, pts) in by.items():
        n = sum(k == "outage" for k, _ in evs)
        out.left_in[why] = {
            "findings": out.left.get(why, 0),
            "outages": n,
            "events": len(evs) - n,
            "points": len(pts),
        }
