"""Activity (0.26.0, docs/activity.md): who changed what, and when.

The database keeps it (migration 0064): a trigger on each table of the model
and the setup adds to `activity` whenever a connection that says who it is
working for adds, changes or removes rows. This module only reads: it puts
the rows of one transaction together as one entry and says it in words.
Sign-ins come from `auth_event`, which the sign-in code has always written.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import psycopg

from plenum.ops.results import Result

KEEP_DAYS = 400
PAGE = 50
MAX_PAGE = 200

# (table, entity kind) -> the name a person knows it by. A table that is a
# second half of an entity (location, equipment, point) counts under the
# entity's name, and only its changes: the entity's own row says added and
# removed.
_ENTITY = {
    "location": "Spaces",
    "equipment": "Equipment",
    "point": "Points",
    "meter": "Meters",
    "collection": "Loops and collections",
}
_HALF = {"location": "Spaces", "equipment": "Equipment", "point": "Points"}
_TABLE = {
    "relationship": "Links",
    "loop_supply": "Links",
    "collection": None,  # the entity row says it
    "attribute": "Attributes",
    "tag": "Attributes",
    "alt_name": "Attributes",
    "attribute_def": "Attribute definitions",
    "attribute_choice": "Attribute definitions",
    "alias": "Mappings",
    "source_mapping": "Mappings",
    "load_run": "Loads",
    "missing_review": "Missing-item reviews",
    "acquisition_node": "Nodes",
    "connection": "Devices",
    "connection_point": "Learned points",
    "tuning_profile": "Tuning profiles",
    "modbus_template": "Modbus templates",
    "unit_alias": "Units",
    "node_token": "Node tokens",
    "sync_setting": "Sync sources",
    "mqtt_source": "MQTT sources",
    "haystack_source": "Haystack sources",
    "mqtt_broker": "MQTT broker",
    "mqtt_broker_login": "MQTT broker logins",
    "credential": "Credentials",
    "virtual_point": "Virtual points",
    "virtual_template": "Virtual point templates",
    "point_value_setting": "Point adjustments",
    "point_history_correction": "History corrections",
    "quality_rule": "Data quality rules",
    "quality_check": "Custom checks",
    "quality_critical": "Critical points",
    "quality_auto": "Automatic cleaning",
    "quality_finding": "Data quality decisions",
    "quality_correction": "Fills and exclusions",
    "sampling_rule": "Sampling rules",
    "point_stream_building": "Streaming",
    "history_load": "History import",
    "history_copy": "History import",
    "history_start": "History import",
    "history_removal": "History import",
    "history_request": "Past data",
    "wiki_page": "Wiki",
    "publish": "Publish",
    "brick_deviation": "Brick deviations",
    "brick_release": "Brick release",
    "s223_release": "ASHRAE 223 release",
    "brick_s223_own": "Brick to 223 classes",
    "s223_import": "ASHRAE 223 files read in",
    "setting": "Settings",
    "app_user": "Users",
    "access_token": "Access tokens",
}
# Not a table: rows Plenum writes itself, for what a person did that changes
# no table (plenum.ops.ask.record): a question asked on the Ask page, or a
# query run against the store for someone (0.46.0). Never what came back.
RECORDED = {"ask": "Ask"}
_RECORDED_WORDS = {"question": "asked", "query": "ran a query"}
# what only an admin is shown: the setup, and who signed in
ADMIN_TABLES = frozenset({"setting", "app_user", "access_token", "credential", "node_token"})
SIGN_IN = "Sign-in"
KEPT_TABLES = frozenset(_TABLE) | frozenset(_HALF) | {"entity"}
# Every other table, and why its changes are not kept. A test holds the two
# lists against the schema, so a table added later has to be put in one.
NOT_KEPT = {
    "activity": "this table",
    "model_change": "a count of changes, not a change (migration 0066)",
    "schema_migration": "written by plenum migrate",
    "alert": "written by Plenum itself (alerts)",
    "diag_sample": "written by Plenum itself (diagnostics)",
    "diag_week": "written by Plenum itself (diagnostics)",
    "job_run": "written by Plenum itself (diagnostics)",
    "page_time": "written by Plenum itself (diagnostics)",
    "node_report": "written by a node",
    "node_service": "written by a node",
    "node_event": "written by Plenum itself (diagnostics)",
    "node_watch": "written by Plenum itself (diagnostics)",
    "device_poll": "written by Plenum itself (diagnostics)",
    "sync_mark": "written with every batch of samples a sync source sends",
    "sync_contact": "written with every call of a sync source",
    "mqtt_status": "written by the MQTT listener, every few seconds",
    "haystack_status": "written by the Haystack reader, every few seconds",
    "haystack_cursor": "written by the Haystack reader, with every request",
    "mqtt_broker_status": "written by the part of Plenum that runs its broker, every few seconds",
    "sync_list": "a point list that is still arriving",
    "history_request_month": "a past data request's months, written as it goes; "
    "`history_request` is kept",
    "history_sent": "how far back each source point has been sent, written with every month",
    "quality_building": "written by the data quality job",
    "quality_point": "written by the data quality job",
    "quality_trust": "written by the data quality job",
    "quality_point_day": "written by the data quality job",
    "point_stream": "written by the send to the store",
    "point_stream_batch": "written by the send to the store",
    "published_row": "a copy of what was published; `publish` is kept",
    "proposal": "a draft: what was decided shows as the change it made",
    "import_plan": "a draft",
    "brick_release_pending": "a draft",
    "brick_class": "Brick's own classes; `brick_release` is kept",
    "brick_subclass": "Brick's own classes; `brick_release` is kept",
    "s223_class": "the standard's own classes; `s223_release` is kept",
    "s223_subclass": "the standard's own classes; `s223_release` is kept",
    "brick_s223": "Plenum's own table, reloaded with the release; `brick_s223_own` is kept",
    "s223_check": "a result worked out from the model, replaced by the next check",
    "s223_import_rest": "the rest of a file read in; `s223_import` is kept",
    "s223_thing": "written by reading a 223 file in; `s223_import` is kept",
    "s223_link": "written by reading a 223 file in; the link itself is kept (`relationship`)",
    "s223_node": "written by reading a 223 file in; `s223_import` is kept",
    "s223_connection": "written by reading a 223 file in; `s223_import` is kept",
    "s223_port": "written by reading a 223 file in; `s223_import` is kept",
    "s223_point": "written by reading a 223 file in; `s223_import` is kept",
    "virtual_point_formula": "a formula's history; `virtual_point` is kept",
    "point_check_left": "a check a person left as it is; each answer is in the point's "
    "edit log (leave_check, ask_again)",
    "wiki_revision": "a page's history; `wiki_page` is kept",
    "modbus_template_point": "a template's rows; `modbus_template` is kept",
    "operator_edit": "an earlier trail of the same edits, kept as it was",
    "auth_event": "the sign-in trail, shown on the page from where it is",
    "credential_event": "the credential store's own trail",
    "credential_kek": "the master key's record",
    "user_session": "sessions come and go with every sign-in",
    "identifier": "a source's ids for an entity; the entity is kept",
    "diagram_position": "where a box sits on a diagram",
    "source_system": "fixed list",
    "space_type": "fixed list",
    "unit": "fixed list; `unit_alias` is kept",
}

VIA = {
    "web": "the web app",
    "agent": "the agent in Plenum",
    "assistant": "an AI assistant",
    "cli": "the command line",
    "rule": "the owner's rule",
}
_EVENT = {
    "login": "signed in",
    "logout": "signed out",
    "login-failed": "a sign-in failed",
    "login-throttled": "sign-in was paused after too many wrong passwords",
    "password-change": "changed their password",
    "password-reset": "had their password reset",
    "sessions-revoked": "was signed out everywhere",
    "token-refused": "an access token was refused",
}


def area_of(tbl: str, kind: str) -> str | None:
    if tbl == "entity":
        return _ENTITY.get(kind, "Model")
    if tbl in _HALF:
        return _HALF[tbl]
    if tbl in RECORDED:
        return RECORDED[tbl]
    return _TABLE.get(tbl)


def areas(admin: bool) -> list[str]:
    out = {a for t, a in _TABLE.items() if a and (admin or t not in ADMIN_TABLES)}
    out |= set(_ENTITY.values()) | set(RECORDED.values())
    if admin:
        out.add(SIGN_IN)
    return sorted(out)


def _pairs(area: str) -> list[tuple[str, str | None]]:
    """The (table, kind) pairs an area is made of; kind None is any."""
    out: list[tuple[str, str | None]] = [(t, None) for t, a in _TABLE.items() if a == area]
    out += [(t, None) for t, a in _HALF.items() if a == area]
    out += [(t, None) for t, a in RECORDED.items() if a == area]
    out += [("entity", k) for k, a in _ENTITY.items() if a == area]
    return out


@dataclass
class Line:
    area: str
    text: str  # "3 added: AHU-1, AHU-2, AHU-3"


@dataclass
class Entry:
    at: dt.datetime
    who: str
    via: str  # in words
    lines: list[Line] = field(default_factory=list)


@dataclass
class Activity(Result):
    action: str = "activity"
    entries: list[Entry] = field(default_factory=list)
    older: str | None = None  # pass as `before` for the next page; None at the end
    people: list[str] = field(default_factory=list)
    areas: list[str] = field(default_factory=list)
    kept_since: dt.datetime | None = None


def _person(actor: str) -> str:
    return actor[4:] if actor.startswith("cli:") else actor


def _count_words(n: int, what: str, names: list[str]) -> str:
    text = f"{n:,} {what}"
    if names:
        shown = ", ".join(names[:5])
        more = n - len(names[:5])
        text += f": {shown}" + (f" and {more:,} more" if more > 0 else "")
    return text


def _lines(rows: list[tuple]) -> list[Line]:
    """One transaction's rows, as a line an area."""
    by_area: dict[str, dict[str, tuple[int, list[str]]]] = {}
    said: list[Line] = []
    for tbl, kind, op, n, labels in rows:
        if tbl in RECORDED:
            words = _RECORDED_WORDS.get(kind, kind)
            said += [Line(RECORDED[tbl], f"{words}: {x}") for x in (labels or [])]
            continue
        if tbl in _HALF and op != "U":
            continue
        area = area_of(tbl, kind)
        if area is None:
            continue
        ops = by_area.setdefault(area, {})
        have_n, have_names = ops.get(op, (0, []))
        names = have_names + [x for x in (labels or []) if x not in have_names]
        # an entity and its second half changed together are the same things
        merged = max(have_n, n) if (tbl in _HALF or tbl == "entity") and op == "U" else have_n + n
        ops[op] = (merged, names)
    out = []
    for area in sorted(by_area):
        # what was added and then filled in within the same change was added
        if "I" in by_area[area] and "U" in by_area[area]:
            added_n, added = by_area[area]["I"]
            n, names = by_area[area]["U"]
            left = n - added_n
            if left <= 0:
                del by_area[area]["U"]
            else:
                by_area[area]["U"] = (left, [x for x in names if x not in added])
        parts = [
            _count_words(*by_area[area][op][:1], word, by_area[area][op][1])
            for op, word in (("I", "added"), ("U", "changed"), ("D", "removed"))
            if op in by_area[area]
        ]
        out.append(Line(area, "; ".join(parts)))
    return out + said


def activity(
    conn: psycopg.Connection,
    admin: bool = False,
    before: str | None = None,
    who: str | None = None,
    area: str | None = None,
    q: str | None = None,
    limit: int = PAGE,
) -> Activity:
    """The newest changes first, a page at a time. `before` is the `older` of
    the page before. `who`, `area` and `q` (part of a name) narrow it. Only
    an admin is shown the setup (users, tokens, credentials, settings), and
    sign-ins when `area` is "Sign-in"."""
    limit = max(1, min(int(limit), MAX_PAGE))
    try:
        cut = dt.datetime.fromisoformat(before) if before else None
    except ValueError as exc:
        raise ValueError("before is the `older` value of an earlier page") from exc
    who = (who or "").strip() or None
    q = (q or "").strip() or None
    area = (area or "").strip() or None
    if area and area not in areas(admin):
        raise ValueError(f"no area {area!r}: there is {', '.join(areas(admin))}")
    result = Activity(areas=areas(admin))

    where, args = ["true"], []
    if not admin:
        where.append("tbl <> all(%s)")
        args.append(sorted(ADMIN_TABLES))
    if cut:
        where.append("at < %s")
        args.append(cut)
    if who:
        where.append("(actor = %s or actor = %s)")
        args += [who, f"cli:{who}"]
    if q:
        where.append("labels::text ilike %s")
        args.append(f"%{q}%")
    if area and area != SIGN_IN:
        ors = []
        for tbl, kind in _pairs(area):
            if kind is None:
                ors.append("tbl = %s")
                args.append(tbl)
            else:
                ors.append("(tbl = %s and kind = %s)")
                args += [tbl, kind]
        where.append("(" + " or ".join(ors) + ")")
    entries: list[Entry] = []
    with conn.cursor() as cur:
        if area != SIGN_IN:
            cur.execute(
                "select txid, at, actor, via from activity where "  # noqa: S608 - fixed fragments
                + " and ".join(where)
                + " group by txid, at, actor, via order by at desc, txid desc limit %s",
                (*args, limit + 1),
            )
            heads = cur.fetchall()
            if heads:
                cur.execute(
                    "select txid, at, tbl, kind, op, n, labels from activity "  # noqa: S608
                    "where (txid, at) in (select * from unnest(%s::bigint[], %s::timestamptz[])) "
                    + ("" if admin else "and tbl <> all(%s) ")
                    + "order by id",
                    ([h[0] for h in heads], [h[1] for h in heads])
                    + (() if admin else (sorted(ADMIN_TABLES),)),
                )
                rows: dict[tuple, list[tuple]] = {}
                for txid, at, *rest in cur.fetchall():
                    rows.setdefault((txid, at), []).append(tuple(rest))
                for txid, at, actor, via in heads:
                    lines = _lines(rows.get((txid, at), []))
                    if lines:
                        entries.append(Entry(at, _person(actor), VIA.get(via, via), lines))
        if admin and area == SIGN_IN:  # only when asked for: they would bury the rest
            ev_where, ev_args = ["action = any(%s)"], [sorted(_EVENT)]
            if cut:
                ev_where.append("at < %s")
                ev_args.append(cut)
            if who:
                ev_where.append("(username = %s or actor = %s)")
                ev_args += [who, who]
            if q:
                ev_where.append("(username ilike %s or detail ilike %s)")
                ev_args += [f"%{q}%", f"%{q}%"]
            cur.execute(
                "select at, action, username, actor, ip, detail from auth_event where "  # noqa: S608
                + " and ".join(ev_where)
                + " order by at desc, id desc limit %s",
                (*ev_args, limit + 1),
            )
            for at, action, username, actor, ip, detail in cur.fetchall():
                text = _EVENT[action]
                if action in ("login-failed", "login-throttled", "token-refused") and username:
                    text += f" for {username}"
                if detail and action in ("login-failed", "token-refused"):
                    text += f" ({detail})"
                if ip:
                    text += f", from {ip}"
                by = _person(actor) if actor else (username or "someone")
                if action in ("password-reset", "sessions-revoked") and username:
                    text = f"{username} {text}"
                entries.append(
                    Entry(at, by, VIA["web"] if not actor else "", [Line(SIGN_IN, text)])
                )
        entries.sort(key=lambda e: e.at, reverse=True)
        if len(entries) > limit:
            entries = entries[:limit]
            result.older = entries[-1].at.isoformat()
        result.entries = entries
        cur.execute(
            "select distinct actor from activity where at > now() - interval '90 days' "
            "order by 1 limit 100"
        )
        result.people = sorted({_person(r[0]) for r in cur.fetchall()})
        cur.execute("select min(at) from activity")
        result.kept_since = cur.fetchone()[0]
    conn.rollback()
    return result


def prune(conn: psycopg.Connection, now: dt.datetime | None = None) -> int:
    """Drop what is older than the keeping. plenum-web calls it once an hour."""
    now = now or dt.datetime.now(dt.UTC)
    with conn.cursor() as cur:
        cur.execute("delete from activity where at < %s", (now - dt.timedelta(days=KEEP_DAYS),))
        gone = cur.rowcount
    conn.commit()
    return gone
