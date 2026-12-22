"""Bring in past data (0.41.0; docs/data-integration.md, Bring in past data).

A sync source sends what is new. The years it holds from before Plenum are
the other half, and until now they reached Plenum only when somebody ran the
sender by hand on the source's side for a span of dates and then asked
Plenum to copy what had landed (`ops.history`). Here a person asks once, on
the source, and the two do the rest between them:

    a person         Plenum                      the sender               the store
    asks: a site, -> holds the request,     <-   asks what is wanted
    back to a        a month at a time,          (`past` in the answer)
    month            newest first           ->   is handed a month and
                                                 the ids to send       -> landing table
                     copies that month      <-   says the month is in
                     to the points
                     (`history.copy_history`)                          -> point data

Which points: the ones that **know where their past data comes from**. A
published point claims a source id by its historian id, and binding a sync
source's point fills that in, so a bound point needs nothing more. A point
that is read from a device and carries the source's id for it counts the
same. Only those ids are handed to the sender, so nothing is read at the
source that no point would take.

The sender writes to the landing table itself, with its own account in the
store: years of samples do not pass through Plenum's web service. Any sender
can honour a request; nothing here knows which system it is. One that does
not look for `past` never picks a request up, and the request says it waits.

What is kept between requests is how far back each of the source's points
has been sent (`history_sent`), so a later ask sends only what is new:
points bound since, or months further back.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import history
from plenum.ops import sync as sync_ops
from plenum.ops.credentials import Denied
from plenum.ops.results import Result
from plenum.publish.clickhouse import Store, StoreError

_LOCK = 0x706C6E70  # one worker copies what senders have sent ("plnp")
DEFAULT_MONTHS = 24  # how far back an ask goes when it does not say
MAX_YEARS = 30
MAX_ERROR = 500
SHOWN_REQUESTS = 50

# The points of one group that a published point claims by its historian id.
_CLAIMED = """
    with h as (
        select distinct btrim(row ->> 'historian_id') as id from point_stream
        where removed_at is null and nullif(btrim(row ->> 'historian_id'), '') is not null
    )
    select cp.id::text, cp.external_id, s.sent_from
    from connection_point cp
    join h on h.id = cp.external_id
    left join history_sent s on s.connection_point_id = cp.id
    where cp.connection_id = %s and cp.missing_since is null
    order by cp.external_id
"""


# --- results ------------------------------------------------------------------


@dataclass
class PastSite:
    id: str  # the group's connection id (a site in `sync_tree`)
    name: str
    points: int  # points the source lists in it
    bound: int  # of them, bound into the model
    ready: int  # points that take past data from it: published, claiming one of its ids
    sent_from: str | None = None  # the earliest month sent for every ready point; None: not all
    asked: bool = False  # a request for it is open


@dataclass
class PastMonth:
    month: str  # 2025-03
    state: str  # waiting | sending | sent | copied | skipped | failed
    points: int | None = None
    sent_rows: int | None = None
    samples: int | None = None
    note: str | None = None
    error: str | None = None
    sent_at: dt.datetime | None = None
    copied_at: dt.datetime | None = None


@dataclass
class PastRequest:
    id: str
    source: str
    site: str
    site_id: str
    since: str  # the first month wanted
    until: str  # the last
    again: bool
    # waiting (the sender has not picked it up) | sending | done | stopped | cancelled
    state: str
    error: str | None
    asked_by: str | None
    asked_at: dt.datetime
    ended_at: dt.datetime | None
    months_all: int = 0
    months_done: int = 0  # copied, or with nothing to send
    sent_rows: int = 0
    samples: int = 0
    months: list[PastMonth] = field(default_factory=list)


@dataclass
class PastStatus(Result):
    action: str = "past_data"
    source: str | None = None
    label: str | None = None
    # whether the source's sender has called since a request was made: None with no source
    sender: str | None = None
    seen_at: dt.datetime | None = None
    sites: list[PastSite] = field(default_factory=list)
    requests: list[PastRequest] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class PastAsk(Result):
    action: str = "bring_in_past_data"
    source: str = ""
    since: str = ""
    until: str = ""
    again: bool = False
    # one line a site that would be (or was) asked: {"site", "site_id", "points", "months",
    #  "request": its id once made}
    sites: list[dict[str, Any]] = field(default_factory=list)
    points: int = 0
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class PastChange(Result):
    action: str = "cancel_past_data"
    request: str = ""
    site: str = ""
    state: str = ""
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- months -------------------------------------------------------------------


def _ym(d: dt.date) -> str:
    return d.strftime("%Y-%m")


def _next(d: dt.date) -> dt.date:
    return dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def _span(since: dt.date, until: dt.date) -> list[dt.date]:
    out, d = [], since
    while d <= until:
        out.append(d)
        d = _next(d)
    return out


def _back(d: dt.date, months: int) -> dt.date:
    k = d.year * 12 + d.month - 1 - months
    return dt.date(k // 12, k % 12 + 1, 1)


def _today(cur: psycopg.Cursor) -> dt.date:
    cur.execute("select (now() at time zone 'UTC')::date")
    return cur.fetchone()[0]


# --- a person's side ------------------------------------------------------------


def _sites(cur: psycopg.Cursor, nid: str) -> list[PastSite]:
    cur.execute(
        """
        with h as (
            select distinct btrim(row ->> 'historian_id') as id from point_stream
            where removed_at is null and nullif(btrim(row ->> 'historian_id'), '') is not null
        )
        select c.id::text, c.label, count(cp.id), count(p.id), count(h.id),
               case when count(h.id) > 0 and count(h.id) = count(s.sent_from)
                    then max(s.sent_from) end,
               exists (select 1 from history_request r
                        where r.connection_id = c.id and r.state = 'open')
        from connection c
        left join connection_point cp on cp.connection_id = c.id and cp.missing_since is null
        left join point p on p.connection_point_id = cp.id
        left join h on h.id = cp.external_id
        left join history_sent s on s.connection_point_id = cp.id and h.id is not null
        where c.node_id = %s
        group by c.id
        order by c.label
        """,
        (nid,),
    )
    return [
        PastSite(i, name, pts, bound, ready, _ym(sent) if sent else None, asked)
        for i, name, pts, bound, ready, sent, asked in cur.fetchall()
    ]


def _requests(
    cur: psycopg.Cursor, where: str, args: tuple, months: bool = True
) -> list[PastRequest]:
    cur.execute(
        f"""
        select r.id::text, n.code, c.label, c.id::text, r.since, r.until, r.again, r.state,
               r.error, r.asked_by, r.asked_at, r.ended_at
        from history_request r
        join acquisition_node n on n.id = r.node_id
        join connection c on c.id = r.connection_id
        where {where}
        order by (r.state = 'open') desc, r.asked_at desc, c.label
        limit {SHOWN_REQUESTS}
        """,  # noqa: S608 - `where` is a constant of this module
        args,
    )
    out = [
        PastRequest(r[0], r[1], r[2], r[3], _ym(r[4]), _ym(r[5]), *r[6:]) for r in cur.fetchall()
    ]
    by_id = {r.id: r for r in out}
    if not out:
        return out
    cur.execute(
        "select request_id::text, month, state, points, sent_rows, samples, note, error, "
        "sent_at, copied_at from history_request_month where request_id = any(%s::uuid[]) "
        "order by month desc",
        (list(by_id),),
    )
    for rid, month, *rest in cur.fetchall():
        r = by_id[rid]
        m = PastMonth(_ym(month), *rest)
        r.months_all += 1
        r.months_done += m.state == "copied" or (m.state == "skipped" and m.note != "cancelled")
        r.sent_rows += m.sent_rows or 0
        r.samples += m.samples or 0
        if months:
            r.months.append(m)
    for r in out:
        if r.state == "open":
            going = any(m.state != "waiting" for m in r.months) if months else r.months_done > 0
            r.state = "sending" if going else "waiting"
    return out


def past_data(conn: psycopg.Connection, source: str | None = None) -> PastStatus:
    """Where bringing in past data stands. For one sync source (`source`,
    its code): its sites, each with how many points take past data from it
    (`ready`: published points that claim one of its ids by their historian
    id, which binding fills in) and how far back they have been sent; and
    its requests, newest first, each with its months. With no source: the
    requests of every source. A request is `waiting` until the source's
    sender picks it up at its next call, then `sending` a month at a time,
    newest first; each month is copied to the points as soon as it is in."""
    out = PastStatus()
    with conn.cursor() as cur:
        if source is None:
            out.requests = _requests(cur, "true", ())
        else:
            try:
                nid, out.source, out.label = sync_ops._source_row(cur, source)
            except LookupError as exc:
                out.problems.append(str(exc))
                conn.rollback()
                return out
            cur.execute("select sender, seen_at from sync_contact where node_id = %s", (nid,))
            out.sender, out.seen_at = cur.fetchone() or (None, None)
            out.sites = _sites(cur, nid)
            out.requests = _requests(cur, "r.node_id = %s", (nid,))
    conn.rollback()
    return out


def _month(text: str | None, default: dt.date) -> dt.date:
    return history.parse_month(text) if text and text.strip() else default


def ask_past(
    conn: psycopg.Connection,
    source: str,
    site: str | None = None,
    since: str | None = None,
    again: bool = False,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> PastAsk:
    """Ask a sync source for its past data: one site (`site`: its name or
    its id in `past_data`), or every site that has points ready, back to the
    month `since` ('2024-01'; two years when not said). Plenum holds the
    request; the source's sender picks it up at its next call, sends a month
    at a time, newest first, to the landing table in the store, and Plenum
    copies each month to the points as it comes in. Only the points that
    know where their past data comes from are asked for: published, with a
    historian id that is one of the source's ids (binding fills it in). A
    point that was sent before is sent only for months further back, unless
    `again`. A dry run (the default) says which sites, how many points and
    how many months."""
    out = PastAsk(source=source, again=bool(again))
    with conn.cursor() as cur:
        try:
            nid, out.source, _label = sync_ops._source_row(cur, source)
            cur.execute(
                "select (select 1 from mqtt_source where node_id = %s), "
                "(select 1 from haystack_source where node_id = %s)",
                (nid, nid),
            )
            mqtt, haystack = cur.fetchone()
            if mqtt or haystack:
                raise LookupError(
                    f"{out.source} is {'an MQTT' if mqtt else 'a Haystack'} source: Plenum reads "
                    "it itself, and past data is asked of a source that has a sender"
                )
            today = _today(cur)
            until = today.replace(day=1)
            first = _month(since, _back(until, DEFAULT_MONTHS))
        except (LookupError, ValueError) as exc:
            out.problems.append(str(exc))
            conn.rollback()
            return out
        out.since, out.until = _ym(first), _ym(until)
        if first > until:
            out.problems.append(f"{out.since} has not come yet: past data ends this month")
        elif first.year < until.year - MAX_YEARS:
            out.problems.append(f"past data goes back at most {MAX_YEARS} years")
        sites = _sites(cur, nid)
        if site is not None and site.strip():
            want = site.strip()
            sites = [s for s in sites if want in (s.id, s.name)]
            if not sites:
                out.problems.append(f"{out.source} has no site {want!r}")
        if out.problems:
            conn.rollback()
            return out
        months = _span(first, until)
        asked = [s.name for s in sites if s.asked and s.ready]
        take = [s for s in sites if s.ready and not s.asked]
        if not take:
            if asked:
                out.problems.append(
                    f"past data is already being brought in for {', '.join(asked[:5])}: "
                    "wait for it to end, or cancel it"
                )
            else:
                bound = sum(s.bound for s in sites)
                out.problems.append(
                    "no point takes past data from "
                    + (sites[0].name if len(sites) == 1 else out.source)
                    + ": a point takes it once it is bound to one of the source's points (or "
                    "carries the source's id as its historian id) and its building is "
                    "published and streaming"
                    + (f". {bound:,} points are bound: publish their building" if bound else "")
                )
            conn.rollback()
            return out
        out.sites = [
            {"site": s.name, "site_id": s.id, "points": s.ready, "months": len(months)}
            for s in take
        ]
        out.points = sum(s.ready for s in take)
        if asked:
            out.note = f"Already being brought in, and left as they are: {', '.join(asked[:5])}. "
    conn.rollback()
    # The sender writes to the landing table, so it has to be there before the
    # sender is told: Plenum makes it (and so finds a store that is not set up
    # now, not after the source has read a month).
    try:
        opened, mine = history._open(conn, store, by or "past data")
        try:
            history._ready(opened)
        finally:
            if mine is not None:
                mine.close()
    except StoreError as exc:
        out.problems.append(f"past data lands in the data foundation: {exc}")
    conn.rollback()
    if out.problems or not commit:
        return out
    with conn.cursor() as cur:
        for line in out.sites:
            cur.execute(
                "insert into history_request (node_id, connection_id, since, until, again, "
                "asked_by) values (%s, %s, %s, %s, %s, %s) returning id::text",
                (nid, line["site_id"], first, until, bool(again), by),
            )
            line["request"] = cur.fetchone()[0]
            cur.execute(
                "insert into history_request_month (request_id, month) "
                "select %s, m from unnest(%s::date[]) as m",
                (line["request"], months),
            )
    conn.commit()
    out.committed = True
    out.note += (
        "The source's sender picks this up at its next call and sends a month at a time, "
        "newest first. Plenum copies each month to the points as it comes in."
    )
    return out


def _request(cur: psycopg.Cursor, request: str, out: PastChange) -> tuple | None:
    cur.execute(
        "select r.id::text, c.label, r.state from history_request r "
        "join connection c on c.id = r.connection_id where r.id::text = %s for update of r",
        (request.strip(),),
    )
    row = cur.fetchone()
    if row is None:
        out.problems.append(f"no request for past data {request!r}")
        return None
    out.request, out.site, out.state = row
    return row


def cancel_past(
    conn: psycopg.Connection, request: str, by: str | None = None, commit: bool = False
) -> PastChange:
    """Stop a request for past data (`request`: its id in `past_data`). The
    months not yet sent are not sent; what was copied into point data stays,
    and a month the sender is in the middle of is still copied when it ends.
    Dry run unless `commit`."""
    out = PastChange()
    with conn.cursor() as cur:
        row = _request(cur, request, out)
        if row and row[2] not in ("open", "stopped"):
            out.problems.append(f"the request for {out.site} has ended ({row[2]})")
        if out.problems or not commit:
            conn.rollback()
            return out
        cur.execute(
            "update history_request set state = 'cancelled', ended_at = now(), "
            "error = coalesce(error, %s) where id = %s",
            (f"cancelled by {by}" if by else "cancelled", out.request),
        )
        cur.execute(
            "update history_request_month set state = 'skipped', note = 'cancelled' "
            "where request_id = %s and state in ('waiting', 'failed')",
            (out.request,),
        )
    conn.commit()
    out.state, out.committed = "cancelled", True
    out.note = "What was copied into point data stays."
    return out


def retry_past(
    conn: psycopg.Connection, request: str, by: str | None = None, commit: bool = False
) -> PastChange:
    """Take up a request for past data that stopped on an error: the month
    that failed is sent, or copied, again, and the rest follows. Dry run
    unless `commit`."""
    out = PastChange(action="retry_past_data")
    with conn.cursor() as cur:
        row = _request(cur, request, out)
        if row and row[2] != "stopped":
            out.problems.append(
                f"the request for {out.site} is {row[2]}: only one that stopped is tried again"
            )
        if out.problems or not commit:
            conn.rollback()
            return out
        cur.execute(
            "select 1 from history_request where connection_id = (select connection_id from "
            "history_request where id = %s) and state = 'open'",
            (out.request,),
        )
        if cur.fetchone():
            out.problems.append(f"another request for {out.site} is open: cancel one of them")
            conn.rollback()
            return out
        cur.execute(
            "update history_request set state = 'open', error = null, ended_at = null "
            "where id = %s",
            (out.request,),
        )
        cur.execute(
            "update history_request_month set error = null, "
            "state = case when sent_at is not null then 'sent' else 'waiting' end "
            "where request_id = %s and state = 'failed'",
            (out.request,),
        )
    conn.commit()
    out.state, out.committed = "open", True
    return out


# --- the sender's side ----------------------------------------------------------


def pending(cur: psycopg.Cursor, nid: str) -> dict[str, Any] | None:
    """What `wanted` tells a sender about past data: that a month waits for
    it, or nothing. A light look: the ids come with `past_next`."""
    cur.execute(
        """
        select r.id::text, coalesce(c.driver_config ->> 'sync_group', ''), max(m.month)
        from history_request r
        join connection c on c.id = r.connection_id
        join history_request_month m on m.request_id = r.id
        where r.node_id = %s and r.state = 'open' and c.enabled
          and m.state in ('waiting', 'sending')
        group by r.id, c.id
        order by min(r.asked_at), r.id
        limit 1
        """,
        (nid,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return {"request": row[0], "group": row[1], "month": _ym(row[2])}


def _iso(d: dt.datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def past_next(
    conn: psycopg.Connection, token: str, peer: str | None = None, scope: str | None = None
) -> dict[str, Any]:
    """The next month of past data a sender should send, with what to send.

        {"request": "...", "group": "North Site", "month": "2026-10",
         "from": "2026-10-01T00:00:00Z", "until": "2026-11-01T00:00:00Z",
         "ids": ["p:1", "p:2"], "table": "history_landing"}

    The sender writes each of those points' samples with `from` <= time <
    `until` to the landing table in the store, as a source id (the id given
    here), a time and a value, and then says so (`past_report`). The same
    month is handed out again until it is reported, so a sender that was
    stopped part way simply sends it again: of two rows for one id and time
    the store keeps one. `{"request": null}` when nothing waits.

    Raises `Denied` for a token that is not a sync source's."""
    with conn.cursor() as cur:
        try:
            nid, code = sync_ops._sender(cur, token)
        except Denied:
            sync_ops._refused(conn, peer, "past")
            raise
        sync_ops._check_scope(conn, cur, nid, scope)
        sync_ops._seen(cur, nid, None)
        while True:
            brief = pending(cur, nid)
            if brief is None:
                conn.commit()
                return {"source": code, "request": None}
            rid = brief["request"]
            cur.execute(
                "select r.connection_id::text, r.again from history_request r where r.id = %s "
                "for update",
                (rid,),
            )
            cid, again = cur.fetchone()
            cur.execute(
                "select month from history_request_month where request_id = %s "
                "and state in ('waiting', 'sending') "
                "order by (state = 'sending') desc, month desc limit 1",
                (rid,),
            )
            (month,) = cur.fetchone()
            cur.execute(_CLAIMED, (cid,))
            take = [
                (cp, ext)
                for cp, ext, sent in cur.fetchall()
                if again or sent is None or sent > month
            ]
            if take:
                break
            # nothing of this month is new: every point was sent it before
            cur.execute(
                "update history_request_month set state = 'skipped', points = 0, "
                "note = 'already sent for every point' where request_id = %s and month = %s",
                (rid, month),
            )
            _close(cur, rid)
        cur.execute("select now() at time zone 'UTC'")
        now = cur.fetchone()[0]
        start = dt.datetime(month.year, month.month, 1)  # noqa: DTZ001  UTC, as the store keeps it
        end = min(dt.datetime.combine(_next(month), dt.time()), now.replace(microsecond=0))
        cur.execute(
            "update history_request_month set state = 'sending', handed_at = now(), "
            "points = %s, handed = %s::uuid[], error = null where request_id = %s and month = %s",
            (len(take), [cp for cp, _ in take], rid, month),
        )
    conn.commit()
    return {
        "source": code,
        "request": rid,
        "group": brief["group"],
        "month": _ym(month),
        "from": _iso(start),
        "until": _iso(end),
        "ids": [ext for _, ext in take],
        "table": "history_landing",
    }


def _close(cur: psycopg.Cursor, rid: str) -> None:
    """A request with every month copied (or with nothing to send) is done."""
    cur.execute(
        "update history_request r set state = 'done', ended_at = now() where r.id = %s "
        "and r.state = 'open' and not exists (select 1 from history_request_month m "
        "where m.request_id = r.id and m.state not in ('copied', 'skipped'))",
        (rid,),
    )


def past_report(
    conn: psycopg.Connection,
    token: str,
    body: Any,
    peer: str | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """A sender says a month of past data is in the landing table.

        {"request": "...", "month": "2026-10", "rows": 1234567,
         "errors": ["p:9: no such point"], "earliest": "2024-04-10T00:00:00Z"}

    `rows` is how many it wrote. `errors` are points it could not read (the
    month still counts). `error` instead, a text, says the month could not
    be sent at all (the store refused, it has no store settings): the
    request then stops until a person tries it again. `earliest`, where the
    sender knows it, is the time of the oldest sample the source holds for
    these points: months before it are not asked for. The answer's `more`
    says whether another month waits.

    Raises `Denied` for a token that is not a sync source's, `ValueError`
    for a body that is not this shape or a month that was not handed out."""
    if not isinstance(body, dict) or not isinstance(body.get("request"), str):
        raise ValueError('a report is {"request": "...", "month": "2026-10", "rows": 0}')
    try:
        month = history.parse_month(str(body.get("month")))
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    rows = body.get("rows")
    rows = int(rows) if isinstance(rows, (int, float)) and not isinstance(rows, bool) else 0
    errors = [str(e)[:200] for e in body["errors"]] if isinstance(body.get("errors"), list) else []
    fatal = sync_ops._text(body.get("error"), MAX_ERROR)
    earliest = sync_ops._when(body.get("earliest"))
    with conn.cursor() as cur:
        try:
            nid, code = sync_ops._sender(cur, token)
        except Denied:
            sync_ops._refused(conn, peer, "past")
            raise
        sync_ops._check_scope(conn, cur, nid, scope)
        sync_ops._seen(cur, nid, body.get("sender"))
        cur.execute(
            "select m.handed::text[], r.state from history_request_month m "
            "join history_request r on r.id = m.request_id "
            "where r.id::text = %s and r.node_id = %s and m.month = %s and m.state = 'sending' "
            "for update of m, r",
            (body["request"], nid, month),
        )
        row = cur.fetchone()
        if row is None:
            conn.commit()
            raise ValueError(f"{_ym(month)} of that request was not handed to this sender")
        handed, state = row
        rid = body["request"]
        if fatal:
            cur.execute(
                "update history_request_month set state = 'failed', error = %s "
                "where request_id = %s and month = %s",
                (fatal, rid, month),
            )
            cur.execute(
                "update history_request set state = 'stopped', ended_at = now(), error = %s "
                "where id = %s and state = 'open'",
                (f"{_ym(month)}: the sender could not send it: {fatal}"[:MAX_ERROR], rid),
            )
            conn.commit()
            return {"source": code, "taken": False, "more": False}
        note = None
        if errors:
            note = (
                f"{len(errors):,} {'point' if len(errors) == 1 else 'points'} could not be "
                f"read at the source: {'; '.join(errors[:3])}"
            )[:MAX_ERROR]
        cur.execute(
            "update history_request_month set state = 'sent', sent_rows = %s, sent_at = now(), "
            "note = %s where request_id = %s and month = %s",
            (rows, note, rid, month),
        )
        # every month from this one on has now been sent for these points
        cur.execute(
            "insert into history_sent (connection_point_id, sent_from) "
            "select x, %s from unnest(%s::uuid[]) as x "
            "where exists (select 1 from connection_point cp where cp.id = x) "
            "on conflict (connection_point_id) do update set "
            "sent_from = least(history_sent.sent_from, excluded.sent_from), sent_at = now()",
            (month, handed or []),
        )
        if earliest is not None:
            first = earliest.date().replace(day=1)
            cur.execute(
                "update history_request_month set state = 'skipped', points = 0, "
                "note = 'the source holds nothing this far back' "
                "where request_id = %s and state = 'waiting' and month < %s",
                (rid, first),
            )
        if state == "cancelled":
            more = False
        else:
            cur.execute(
                "select 1 from history_request_month where request_id = %s and state = 'waiting'",
                (rid,),
            )
            more = cur.fetchone() is not None
    conn.commit()
    return {"source": code, "taken": True, "more": more or _more(conn, nid)}


def _more(conn: psycopg.Connection, nid: str) -> bool:
    with conn.cursor() as cur:
        got = pending(cur, nid) is not None
    conn.rollback()
    return got


# --- the copy -------------------------------------------------------------------


def work(conn: psycopg.Connection, store: Store | None = None) -> int:
    """Copy the months senders have sent: for each, every building that has
    a point claiming one of the month's ids gets that month copied from the
    landing table (`history.copy_history`). Called every little while by the
    web app (and by `plenum sync past --work`); one worker at a time. Returns
    how many months it finished."""
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (_LOCK,))
        got = cur.fetchone()[0]
    conn.commit()
    if not got:
        return 0
    done = 0
    try:
        while True:
            with conn.cursor() as cur:
                cur.execute(
                    "select m.request_id::text, m.month, r.asked_by, m.note "
                    "from history_request_month m join history_request r on r.id = m.request_id "
                    "where m.state = 'sent' order by m.sent_at, m.month desc limit 1"
                )
                row = cur.fetchone()
            conn.rollback()
            if row is None or not _copy(conn, store, *row):
                return done
            done += 1
    finally:
        try:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute("select pg_advisory_unlock(%s)", (_LOCK,))
            conn.commit()
        except psycopg.Error:
            pass  # the lock goes with the connection


def _copy(
    conn: psycopg.Connection,
    store: Store | None,
    rid: str,
    month: dt.date,
    asked_by: str | None,
    note: str | None,
) -> bool:
    """Copy one sent month. False when it has to wait (another copy runs)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select distinct ps.building_id::text
            from history_request_month m
            join connection_point cp on cp.id = any(m.handed)
            join point_stream ps on ps.removed_at is null
                 and btrim(ps.row ->> 'historian_id') = cp.external_id
            where m.request_id = %s and m.month = %s
            """,
            (rid, month),
        )
        buildings = [r[0] for r in cur.fetchall()]
    conn.rollback()
    samples, notes, failed = 0, [note] if note else [], None
    by = f"{asked_by} (past data)" if asked_by else "past data"
    for b in buildings:
        r = history.copy_history(conn, b, month=_ym(month), by=by, commit=True, store=store)
        if any("another history copy is running" in p for p in r.problems):
            return False
        samples += r.samples
        if r.left_out:
            n = len(r.left_out)
            notes.append(
                f"{n:,} {'point was' if n == 1 else 'points were'} left out "
                f"({r.left_out[0].point}: {r.left_out[0].why})"
            )
        # "nothing of that month is there" is a building the month held nothing for;
        # "no point can take" is said by `left_out`. Anything else is a copy that failed.
        hard = [
            p
            for p in r.problems
            if not (p.startswith(("nothing of", "nothing is in")) or "holds no rows" in p)
            and not p.startswith("no point can take")
        ]
        if hard:
            failed = "; ".join(hard)
    with conn.cursor() as cur:
        if failed:
            cur.execute(
                "update history_request_month set state = 'failed', error = %s "
                "where request_id = %s and month = %s",
                (failed[:MAX_ERROR], rid, month),
            )
            cur.execute(
                "update history_request set state = 'stopped', ended_at = now(), error = %s "
                "where id = %s and state = 'open'",
                (f"{_ym(month)}: the copy failed: {failed}"[:MAX_ERROR], rid),
            )
        else:
            cur.execute(
                "update history_request_month set state = 'copied', samples = %s, "
                "copied_at = now(), handed = null, note = %s where request_id = %s and month = %s",
                (samples, "; ".join(notes)[:MAX_ERROR] or None, rid, month),
            )
            _close(cur, rid)
    conn.commit()
    return True
