"""Data quality, custom checks (0.20.6; docs/data-quality.md, What Plenum
misses).

The five checks are for what is wrong with any building's data. What is
wrong with one owner's is theirs to say:

    a saved check   a name, a group of points, and a condition written in
                    the formula language (`plenum.formula`). It runs with
                    the five after every send, and what it finds is a
                    finding like any other: listed, decided, filled.
    a look          the same condition run once over a range a person
                    asks for (`look`). Nothing is saved.

A group is what a sensitivity rule's is: a kind of value, a Brick class
with its subclasses (in one unit, or whatever the unit), or one point.

A condition is about one sample of one point. `[A name]` in it is another
point of the same equipment, meter or room, by its name or its Brick
class, read as it was at that moment (its last sample at or before). A
point whose equipment has no such point, or more than one, is not checked,
and setting a check says how many are.

`minutes`: the condition must hold that long, sample after sample, to be a
finding. Nothing: any one sample is.

`hour` and `weekday` in a condition (0.35.0) are read in the check's
`time_zone`, which is asked for when a condition names either: Plenum
keeps no time zone for a building. `average(n)` is over the samples of
the n minutes up to each one; a run reads that much further back so the
first samples it checks have their whole average.

A check may instead be one of the three that learn what is usual for a
point (0.37.0, `plenum.ops.quality_learn`): it has a `method` and a
`level` and no condition, and is otherwise a check like any other.

A check is used from the next run, on new samples, as a sensitivity rule
is. One turned off or removed stops finding; what it found stays, and a
finding still going on ends there.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
import zoneinfo
from dataclasses import dataclass, field

import psycopg

from plenum import formula
from plenum.ops import publish as core
from plenum.ops import quality, quality_learn, sampling
from plenum.ops import quality_rules as rules_ops
from plenum.ops.results import Result
from plenum.publish.clickhouse import Given, Store, StoreError

MAX_MINUTES = 7 * 24 * 60  # a run reads this far back for the longest check
MAX_LOOK_DAYS = 31
MAX_FOUND = 500  # a look lists at most this many
_BEHIND = dt.timedelta(days=1)  # how far before the window another point's value is looked for

_VALUE = (
    "if(isNull(d.val_num), toFloat64OrNull(toString(toUInt8(d.val_bool))), "
    f"if(abs(d.val_num) < {quality._TINY}, 0, d.val_num))"
)
_T = quality._T
# `<value>`, `<keys>`, `<i>`, `<q>` and `<cond>` are put in by `_sql`, from here only
_ROWS = (
    "SELECT d.point_id AS point_id, d.ts AS ts, <value> AS v, "  # noqa: S608 - constants
    "if(row_number() OVER w = 1, NULL, lagInFrame(v, 1, v) OVER w) AS pv, "
    "dateDiff('second', lagInFrame(d.ts, 1, d.ts) OVER w, d.ts) AS dts<more><keys> "
    "FROM {db}.point_data AS d INNER JOIN p ON p.point_id = d.point_id "
    "WHERE d.point_id IN (SELECT point_id FROM p) "
    f"AND d.ts > {_T % 'w'} AND d.ts <= {_T % 't'} "
    "AND d.quality IS NULL AND <value> IS NOT NULL "
    "WINDOW w AS (PARTITION BY d.point_id ORDER BY d.ts "
    "ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)"
)
# another point's value as it was: its last sample at or before
_WITH = (
    "SELECT a.*, b.rv AS r<i> FROM (<q>) AS a ASOF LEFT JOIN ("  # noqa: S608 - constants
    "SELECT d.point_id AS k, d.ts AS rts, toNullable(<value>) AS rv "
    "FROM {db}.point_data AS d WHERE d.point_id IN (SELECT k<i> FROM p) "
    f"AND d.ts > {_T % 'b'} AND d.ts <= {_T % 't'} AND d.quality IS NULL"
    ") AS b ON a.k<i> = b.k AND a.ts >= b.rts"
)
_RUNS = (
    "SELECT toString(point_id), min(ts), max(ts), count(), min(v), max(v) FROM ("  # noqa: S608
    "SELECT point_id, ts, v, bad, sum(NOT bad) OVER (PARTITION BY point_id "
    "ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS g FROM ("
    f"SELECT point_id, ts, v, (ifNull(<cond>, 0) AND ts > {_T % 'a'}) AS bad FROM (<q>))) "
    "WHERE bad GROUP BY point_id, g"
)
# the average of the value over the seconds up to each sample
_AVERAGE = (
    ", avg(v) OVER (PARTITION BY d.point_id ORDER BY toUnixTimestamp(d.ts) "
    "RANGE BETWEEN <s> PRECEDING AND CURRENT ROW) AS av<i>"
)
_ZONE = re.compile(r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*")


@dataclass
class Check:
    id: str
    name: str
    target: str  # kind | class | point
    class_curie: str | None = None
    value_kind: str | None = None
    point_id: str | None = None
    unit: str | None = None
    condition: str = ""
    minutes: float = 0
    off: bool = False
    set_by: str | None = None
    set_at: dt.datetime | None = None
    time_zone: str | None = None  # where its hour and weekday are read
    method: str | None = None  # a check that learns (`quality_learn.METHODS`): no condition
    level: str | None = None  # low | normal | high: how readily it flags
    least: float | None = None  # a check that learns: less than this outside usual is nothing
    group: str = ""  # as it is asked for
    group_words: str = ""
    words: str = ""  # the condition, and how long, as a sentence
    points: int = 0  # points in the store its group has
    checked: int = 0  # of them, how many it can check (each [name] found once)
    problem: str | None = None  # the condition no longer reads

    @property
    def for_s(self) -> int:
        return int(self.minutes * 60)


def _span(minutes: float) -> str:
    if minutes >= 60 and minutes % 60 == 0:
        h = int(minutes // 60)
        return f"{h} hour{'' if h == 1 else 's'}"
    return f"{minutes:g} minute{'' if minutes == 1 else 's'}"


def check_words(c: Check) -> str:
    if c.method:
        return quality_learn.words(c.method, c.level or "normal", c.minutes, c.least)
    return (
        c.condition
        + (f", for {_span(c.minutes)} or more" if c.minutes else "")
        + (f" (hours and days in {c.time_zone})" if c.time_zone else "")
    )


def zone(name: str | None) -> str | None:
    """A time zone as it is kept: an IANA name Plenum knows. Raises
    ValueError in words."""
    name = (name or "").strip()
    if not name:
        return None
    try:
        if not _ZONE.fullmatch(name):
            raise ValueError(name)
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(
            f"{name!r} is not a time zone Plenum knows: give one such as America/Chicago"
        ) from exc
    return name


_COLUMNS = (
    "id::text, name, target, class_curie, value_kind, point_id::text, unit, condition, "
    "for_s, off, set_by, set_at, time_zone, method, level, least"
)


def _group_words(cur: psycopg.Cursor, c: Check) -> tuple[str, str]:
    """A check's group as it is asked for, and in words (as a rule's is)."""
    if c.target == "kind":
        group, words = f"kind:{c.value_kind}", sampling._KIND_WORDS[c.value_kind]
    elif c.target == "class":
        cur.execute(
            "select coalesce(label, replace(local_name, '_', ' ')) from brick_class "
            "where curie = %s",
            (c.class_curie,),
        )
        row = cur.fetchone()
        group, words = c.class_curie, (row[0] if row else c.class_curie)
    else:
        cur.execute(
            "select row ->> 'owner_name', row ->> 'point_name' from point_stream "
            "where point_id = %s",
            (c.point_id,),
        )
        row = cur.fetchone() or ()
        group = f"point:{c.point_id}"
        words = " ".join(x for x in row if x) or "a point no longer in the store"
    return group, words + (f" in {c.unit}" if c.unit else "")


def _check(cur: psycopg.Cursor, row: tuple) -> Check:
    c = Check(*row[:8], minutes=row[8] / 60, off=row[9], set_by=row[10], set_at=row[11])
    c.time_zone, c.method, c.level, c.least = row[12], row[13], row[14], row[15]
    c.group, c.group_words = _group_words(cur, c)
    c.words = check_words(c)
    if c.method:
        return c
    try:
        formula.parse(c.condition)
    except formula.FormulaError as exc:
        c.problem = str(exc)
    return c


def load(cur: psycopg.Cursor) -> list[Check]:
    cur.execute(f"select {_COLUMNS} from quality_check order by lower(name)")  # noqa: S608
    return [_check(cur, row) for row in cur.fetchall()]


# --- which points a check is for, and the other points it names -------------------


@dataclass
class _Member:
    point: str
    partners: list[str]


def _in_group(c: Check, p: quality._Point, above: dict[str, int]) -> bool:
    if c.target == "point":
        return c.point_id == p.id
    if c.unit is not None and c.unit != p.unit:
        return False
    if c.target == "kind":
        return c.value_kind == p.kind
    return c.class_curie in above


def _fold(text: str | None) -> str:
    """A name as a [..] in a formula reads it: spaces folded, case ignored."""
    return " ".join((text or "").split()).lower()


def _named(cur: psycopg.Cursor, name: str) -> str | None:
    """A [name] as a Brick point class, when it is one."""
    try:
        target, curie, _kind = sampling._target(cur, name)
    except ValueError:
        return None
    return curie if target == "class" else None


def members(
    cur: psycopg.Cursor,
    c: Check,
    f: formula.Formula,
    points: list[quality._Point],
    above: dict[str, dict[str, int]],
) -> tuple[list[_Member], int]:
    """The points of `points` a check runs on, each with the point every
    [name] stands for; and how many are in its group at all."""
    group = [
        p for p in points if p.kind in ("number", "bool") and _in_group(c, p, above.get(p.cls, {}))
    ]
    if not f.refs:
        return [_Member(p.id, []) for p in group], len(group)
    classes = [_named(cur, name) for name in f.refs]
    by_owner: dict[str, list[quality._Point]] = {}
    for p in points:
        if p.owner_id and p.kind in ("number", "bool"):
            by_owner.setdefault(p.owner_id, []).append(p)
    out = []
    for p in group:
        partners = []
        for name, curie in zip(f.refs, classes, strict=True):
            near = [q for q in by_owner.get(p.owner_id or "", []) if q.id != p.id]
            # its name first: a person who typed a point's name means that point.
            # Spaces folded: the parser folds them inside [..] (0.46.0)
            got = [q for q in near if _fold(q.name) == _fold(name)]
            if not got and curie:
                got = [q for q in near if curie in above.get(q.cls, {})]
            if len(got) != 1:
                break
            partners.append(got[0].id)
        else:
            out.append(_Member(p.id, partners))
    return out, len(group)


def learners(c: Check, points: list[quality._Point], above: dict[str, dict[str, int]]) -> list[str]:
    """The points of `points` a check that learns runs on."""
    return [
        p.id for p in points if quality_learn.checks(p) and _in_group(c, p, above.get(p.cls, {}))
    ]


def _sql(f: formula.Formula, time_zone: str | None = None) -> str:
    n = len(f.refs)
    keys = "".join(f", p.k{i} AS k{i}" for i in range(n))
    spans = formula.averages(f.tree)
    more = "".join(
        _AVERAGE.replace("<s>", str(int(m * 60))).replace("<i>", str(i))
        for i, m in enumerate(spans)
    )
    q = _ROWS.replace("<more>", more).replace("<value>", _VALUE).replace("<keys>", keys)
    for i in range(n):
        q = _WITH.replace("<q>", q).replace("<i>", str(i)).replace("<value>", _VALUE)
    columns = {"value": "v", "previous": "pv", "change": "(v - pv)", "seconds": "dts"}
    for i, m in enumerate(spans):
        columns[f"average({formula._g(m)})"] = f"av{i}"
    # the name was checked when the check was saved (`zone`), and is checked again here
    local = f"toTimeZone(ts, '{zone(time_zone) or 'UTC'}')"
    columns["hour"] = f"(toHour({local}) + toMinute({local}) / 60)"
    columns["weekday"] = f"toDayOfWeek({local})"
    cond = formula.store_sql(f.tree, columns, [f"r{i}" for i in range(n)])
    return _RUNS.replace("<cond>", cond).replace("<q>", q)


def found(
    store: Store,
    c: Check,
    f: formula.Formula,
    who: list[_Member],
    scan_from: dt.datetime,
    to: dt.datetime,
) -> list[tuple[str, dt.datetime, dt.datetime, int, float | None, float | None]]:
    """Where a check's condition held in (scan_from, to]: (point, first,
    last, samples, lowest, highest), one for each unbroken run that lasted
    as long as the check asks, a point's runs in order."""
    if not who:
        return []
    n = len(f.refs)
    given = Given(
        "p",
        (("point_id", "UUID"), *((f"k{i}", "UUID") for i in range(n))),
        [(m.point, *m.partners) for m in who],
    )
    # an average needs the samples before the first one checked
    warm = dt.timedelta(minutes=max(formula.averages(f.tree), default=0))
    span = {
        "a": quality._text(scan_from),
        "w": quality._text(scan_from - warm),
        "t": quality._text(to),
        "b": quality._text(scan_from - warm - _BEHIND),
    }
    out = []
    for pid, s, e, count, low, high in store.query(_sql(f, c.time_zone), span, given):
        s, e = quality._naive(s), quality._naive(e)
        if (e - s).total_seconds() >= c.for_s:
            out.append((pid, s, e, int(count), quality._num(low), quality._num(high)))
    return sorted(out, key=lambda r: (r[0], r[1]))


def detect(
    cur: psycopg.Cursor,
    store: Store,
    points: list[quality._Point],
    scan_from: dt.datetime,
    to: dt.datetime,
    newest: dict[str, dt.datetime] | None,
    since: dt.datetime | None = None,
) -> list[quality._Found]:
    """What the saved checks find in a window, as the five checks' findings
    are given. `newest`: each point's newest sample when the window reaches
    them, so what holds there is still going on. `since`: where the samples
    not yet checked begin (a run reads further back than that, to join what
    it finds to what came before); a check that learns looks only when an
    hour, or a day, has ended since then."""
    checks = [c for c in load(cur) if not c.off and not c.problem]
    if not checks:
        return []
    above = quality._above(cur, {p.cls for p in points})
    out: list[quality._Found] = []
    for c in checks:
        if c.method:
            out += _learned(store, c, learners(c, points, above), since or scan_from, to)
            continue
        f = formula.parse(c.condition)
        who, _ = members(cur, c, f, points, above)
        runs: dict[str, list[quality._Found]] = {}
        for pid, s, e, n, low, high in found(store, c, f, who, scan_from, to):
            detail = {"check": c.id, "name": c.name, "min": low, "max": high}
            one = quality._Found(pid, "custom", s, e, n, detail, check=c.id)
            last = runs.setdefault(pid, [])
            if last and one.start - last[-1].end <= quality._AGAIN:
                # a point that keeps meeting the condition is one finding
                was = last[-1]
                was.end, was.samples = one.end, was.samples + n
                lows = [v for v in (was.detail["min"], low) if v is not None]
                highs = [v for v in (was.detail["max"], high) if v is not None]
                was.detail["min"] = min(lows) if lows else None
                was.detail["max"] = max(highs) if highs else None
            else:
                last.append(one)
        for pid, fs in runs.items():
            for one in fs:
                if newest and pid in newest and newest[pid] - one.end <= quality._AGAIN:
                    one.end = None
                out.append(one)
    return out


def _learned(
    store: Store, c: Check, who: list[str], since: dt.datetime, to: dt.datetime
) -> list[quality._Found]:
    """What a check that learns finds in the hours (days) that ended in
    (since, to]. It reads the hours before as well, so a stretch that has
    only now lasted long enough is seen whole."""
    if not who or not quality_learn.steps(c.method, since, to):
        return []
    back = dt.timedelta(seconds=c.for_s + 2 * quality_learn._STEP[c.method])
    out = []
    runs = quality_learn.found(store, c.method, c.level, who, since - back, to, c.for_s, c.least)
    for r in runs:
        if r.end <= since:
            continue  # all of it was looked at before
        detail = {
            "check": c.id,
            "name": c.name,
            "min": r.low,
            "max": r.high,
            "method": c.method,
            "usual_low": r.usual_low,
            "usual_high": r.usual_high,
        }
        out.append(quality._Found(r.point, "custom", r.start, r.end, r.samples, detail, check=c.id))
    return out


def longest(cur: psycopg.Cursor) -> dt.timedelta:
    """The longest `minutes` of a check in force: a run must see that far back."""
    cur.execute("select coalesce(max(for_s), 0) from quality_check where not off")
    return dt.timedelta(seconds=cur.fetchone()[0])


# --- listing, setting and removing -----------------------------------------------


@dataclass
class ChecksResult(Result):
    checks: list[Check] = field(default_factory=list)


def _covered(cur: psycopg.Cursor, checks: list[Check]) -> None:
    """How many points in the store each check's group has, and can check."""
    if not checks:
        return
    cur.execute("select distinct building_id::text from point_stream where removed_at is null")
    points = [p for (b,) in cur.fetchall() for p in quality._points(cur, b)]
    above = quality._above(cur, {p.cls for p in points})
    for c in checks:
        if c.problem:
            continue
        if c.method:
            c.points = c.checked = len(learners(c, points, above))
            continue
        who, c.points = members(cur, c, formula.parse(c.condition), points, above)
        c.checked = len(who)


def quality_checks(conn: psycopg.Connection) -> ChecksResult:
    """The saved custom checks, with what each looks for, its group, and how
    many points in the store it checks."""
    with conn.cursor() as cur:
        checks = load(cur)
        _covered(cur, checks)
    conn.rollback()
    return ChecksResult(checks)


@dataclass
class Name:
    """What a condition can put in [square brackets] for a group of points."""

    name: str  # as it is typed between the brackets
    kind: str  # class: a Brick class | point: a point's own name
    points: int = 0  # of the group's points, how many have exactly one on their equipment


@dataclass
class NamesResult(Result):
    group_words: str = ""
    points: int = 0  # points in the store the group has
    names: list[Name] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


MAX_NAMES = 60


def names(conn: psycopg.Connection, group: str, unit: str | None = None) -> NamesResult:
    """The other points a condition for this group can name: the Brick
    classes and the point names found on the same equipment, meter or room
    as the group's points, each with how many of the group's points have
    exactly one (a point with none, or several, is not checked). The most
    widely had first. What the page's Insert a point offers."""
    result = NamesResult()
    with conn.cursor() as cur:
        c, _ = _draft(cur, "names", group, "value = value", None, unit, result.problems)
        if c is None:
            conn.rollback()
            return result
        _, result.group_words = _group_words(cur, c)
        cur.execute("select distinct building_id::text from point_stream where removed_at is null")
        points = [p for (b,) in cur.fetchall() for p in quality._points(cur, b)]
        above = quality._above(cur, {p.cls for p in points})
        by_owner: dict[str, list[quality._Point]] = {}
        for p in points:
            if p.owner_id and p.kind in ("number", "bool"):
                by_owner.setdefault(p.owner_id, []).append(p)
        had: dict[tuple[str, str], int] = {}
        for p in points:
            if p.kind not in ("number", "bool") or not _in_group(c, p, above.get(p.cls, {})):
                continue
            result.points += 1
            seen: dict[tuple[str, str], int] = {}
            for q in by_owner.get(p.owner_id or "", []):
                if q.id == p.id:
                    continue
                for key in (("point", q.name), ("class", q.cls)):
                    if key[1]:
                        seen[key] = seen.get(key, 0) + 1
            for key, n in seen.items():
                if n == 1:
                    had[key] = had.get(key, 0) + 1
        curies = [k[1] for k in had if k[0] == "class"]
        cur.execute(
            "select curie, replace(local_name, '_', ' ') from brick_class where curie = any(%s)",
            (curies,),
        )
        said = dict(cur.fetchall())
    conn.rollback()
    out: dict[str, Name] = {}
    for (kind, name), n in had.items():
        words = said.get(name) if kind == "class" else name
        if not words or "[" in words or "]" in words:
            continue
        was = out.get(words.lower())
        if was is None or n > was.points:
            out[words.lower()] = Name(words, kind, n)
    result.names = sorted(out.values(), key=lambda x: (-x.points, x.name.lower()))[:MAX_NAMES]
    return result


@dataclass
class CheckResult(Result):
    action: str = "set_data_quality_check"
    check: Check | None = None
    before: str | None = None  # what the check of this name looked for, when there was one
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


_NOTE = (
    "Used from the next run of the checks, on new samples. To see what it would have "
    "found in samples already checked, look with it over a range first."
)


_NOTE_LEARNED = (
    "Used from the next hour that ends (the next day, for a shift), on new samples. A "
    "point is left alone until it has enough history to say what is usual. To see what "
    "it would have found in samples already checked, look with it over a range first."
)


def _draft(
    cur: psycopg.Cursor,
    name: str,
    group: str,
    condition: str,
    minutes: float | None,
    unit: str | None,
    problems: list[str],
    time_zone: str | None = None,
    method: str | None = None,
    level: str | None = None,
    least: float | None = None,
) -> tuple[Check | None, formula.Formula | None]:
    """A check as asked for, not saved; what is wrong with it goes on `problems`."""
    if (method or "").strip():
        return _draft_learned(
            cur, name, group, condition, minutes, unit, problems, method, level, least
        )
    if least is not None:
        problems.append("least is for a check that learns (a method), not for a condition")
    f = None
    try:
        f = formula.parse(condition)
    except formula.FormulaError as exc:
        problems.append(f"the condition: {exc}")
    tz = None
    if f is not None and any(formula.uses(f.tree, name) for name in formula.CLOCK):
        try:
            tz = zone(time_zone)
        except ValueError as exc:
            problems.append(str(exc))
        else:
            if tz is None:
                problems.append(
                    "the condition names hour or weekday: say the time zone they are read in, "
                    "such as America/Chicago"
                )
    minutes = float(minutes or 0)
    if not 0 <= minutes <= MAX_MINUTES:
        problems.append(f"minutes is from 0 to {MAX_MINUTES:,} (a week)")
    try:
        target, curie, kind, pid = rules_ops._group(cur, group)
    except ValueError as exc:
        problems.append(str(exc))
        return None, f
    if target == "kind" and kind not in ("number", "bool"):
        problems.append("a condition is about numbers and on/off values")
    if target == "point" and unit:
        problems.append("a check for one point takes no unit")
    if problems:
        return None, f
    c = Check("", name, target, curie, kind, pid, (unit or "").strip() or None, f.text, minutes)
    c.time_zone = tz
    return c, f


def _draft_learned(
    cur: psycopg.Cursor,
    name: str,
    group: str,
    condition: str,
    minutes: float | None,
    unit: str | None,
    problems: list[str],
    method: str,
    level: str | None,
    least: float | None = None,
) -> tuple[Check | None, None]:
    """A check that learns, as asked for."""
    method, level = method.strip().lower(), (level or "normal").strip().lower()
    if method not in quality_learn.METHODS:
        problems.append("method is one of " + ", ".join(quality_learn.METHODS))
        return None, None
    if level not in quality_learn.LEVELS:
        problems.append("level is one of " + ", ".join(quality_learn.LEVELS))
    if least is not None and not 0 <= float(least) < 1e12:
        problems.append("least is a difference in the point's own unit: 0 or more")
    if (condition or "").strip():
        problems.append("a check that learns takes no condition: give a method or a condition")
    if method == "shift":
        minutes = 0  # it is always of two days
    elif minutes is None:
        minutes = quality_learn.DEFAULT_MINUTES[method]
    minutes = float(minutes)
    if not 0 <= minutes <= MAX_MINUTES or minutes % 60:
        problems.append(f"minutes is whole hours here, from 0 to {MAX_MINUTES:,} (a week)")
    try:
        target, curie, kind, pid = rules_ops._group(cur, group)
    except ValueError as exc:
        problems.append(str(exc))
        return None, None
    if target == "kind":
        problems.append(
            "a check that learns is for a Brick point class or one point: reading every "
            "number in the building's history each hour is more than it is worth"
        )
    if target == "point" and unit:
        problems.append("a check for one point takes no unit")
    if problems:
        return None, None
    c = Check("", name, target, curie, kind, pid, (unit or "").strip() or None, "", minutes)
    c.method, c.level, c.least = method, level, float(least) if least else None
    return c, None


def set_quality_check(
    conn: psycopg.Connection,
    name: str,
    group: str,
    condition: str,
    minutes: float | None = None,
    unit: str | None = None,
    off: bool = False,
    by: str | None = None,
    commit: bool = False,
    time_zone: str | None = None,
    method: str | None = None,
    level: str | None = None,
    least: float | None = None,
) -> CheckResult:
    """Save a custom check, or change the one of that name. `group` is a
    kind of value (`number`, `bool`), a Brick point class (its points and
    those of every class under it) or `point:<id>`; `unit` narrows a class
    or kind to points in that unit. `condition` is a formula that is true
    of a bad sample (`plenum.formula`); `minutes` is how long it must hold.
    `time_zone` (an IANA name) is needed when the condition names `hour`
    or `weekday`. `off=True` keeps the check and stops it finding. The dry run says how
    many points it would check. Dry run unless `commit`.

    A check that learns what is usual for each point has no condition:
    give `method` (`unusual`, `pattern` or `shift`; `quality_learn`) and
    `level` (`low`, `normal`, `high`: how readily it flags) and leave
    `condition` empty. Its group is a Brick point class or one point, and
    its `minutes` are whole hours (two hours when not said). `least` is
    how far outside the usual range a reading must be to be a finding,
    from the range's nearest edge (0.46.0), in the point's own unit (2:
    two degrees); without it Plenum's own floor decides."""
    result = CheckResult()
    name = " ".join((name or "").split())
    if not 1 <= len(name) <= 80:
        result.problems.append("give the check a name, of at most 80 characters")
    with conn.cursor() as cur:
        c, f = _draft(
            cur,
            name,
            group,
            condition,
            minutes,
            unit,
            result.problems,
            time_zone,
            method,
            level,
            least,
        )
        if c is None:
            conn.rollback()
            return result
        cur.execute(f"select {_COLUMNS} from quality_check where lower(name) = lower(%s)", (name,))  # noqa: S608
        row = cur.fetchone()
        if row:
            was = _check(cur, row)
            result.before = f"{was.group_words}: {was.words}" + (" (off)" if was.off else "")
            cur.execute(
                "update quality_check set name = %s, target = %s, class_curie = %s, "
                "value_kind = %s, point_id = %s, unit = %s, condition = %s, for_s = %s, "
                "off = %s, set_by = %s, set_at = now(), time_zone = %s, method = %s, level = %s, "
                "least = %s "
                "where id = %s",
                (
                    name,
                    c.target,
                    c.class_curie,
                    c.value_kind,
                    c.point_id,
                    c.unit,
                    c.condition,
                    c.for_s,
                    off,
                    by,
                    c.time_zone,
                    c.method,
                    c.level,
                    c.least,
                    was.id,
                ),
            )
            cid = was.id
        else:
            cid = str(uuid.uuid4())
            cur.execute(
                "insert into quality_check (id, name, target, class_curie, value_kind, "
                "point_id, unit, condition, for_s, off, set_by, time_zone, method, level, least) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    cid,
                    name,
                    c.target,
                    c.class_curie,
                    c.value_kind,
                    c.point_id,
                    c.unit,
                    c.condition,
                    c.for_s,
                    off,
                    by,
                    c.time_zone,
                    c.method,
                    c.level,
                    c.least,
                ),
            )
        cur.execute(f"select {_COLUMNS} from quality_check where id = %s", (cid,))  # noqa: S608
        result.check = _check(cur, cur.fetchone())
        _covered(cur, [result.check])
        k = result.check
        if not k.points:
            result.problems.append(f"no point in the store is in the group {k.group_words}")
        elif not k.checked and k.method:
            result.problems.append(
                f"none of the {k.points} points in {k.group_words} is a number that "
                "is not a counter"
            )
        elif not k.checked:
            result.problems.append(
                f"none of the {k.points} points in {k.group_words} has exactly one "
                + " and one ".join(f"[{r}]" for r in f.refs)
                + " on the same equipment"
            )
        if result.problems:
            conn.rollback()
            return result
        result.note = _NOTE_LEARNED if k.method else _NOTE
        if k.checked < k.points:
            result.note = (
                f"{k.points - k.checked} of the {k.points} points in the group are not "
                "checked: their equipment has no such point, or more than one. " + _NOTE
            )
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


def remove_quality_check(
    conn: psycopg.Connection, name: str, by: str | None = None, commit: bool = False
) -> CheckResult:
    """Take a saved check away, by its name. What it found stays; a finding
    of it still going on ends at the next run. Dry run unless `commit`."""
    result = CheckResult(action="remove_data_quality_check")
    with conn.cursor() as cur:
        cur.execute(
            f"select {_COLUMNS} from quality_check where lower(name) = lower(%s)",  # noqa: S608
            (" ".join((name or "").split()),),
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            result.problems.append(f"there is no check named {name!r}")
            return result
        result.check = _check(cur, row)
        result.before = f"{result.check.group_words}: {result.check.words}"
        cur.execute("delete from quality_check where id = %s", (result.check.id,))
        result.note = "What it found stays listed. A finding of it still going on ends."
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- a look: the condition once over a range, nothing saved ------------------------


@dataclass
class Seen:
    point_id: str
    point: str
    owner: str
    unit: str | None
    started_at: dt.datetime
    ended_at: dt.datetime
    samples: int
    low: float | None
    high: float | None
    usual_low: float | None = None  # a check that learns: what was usual as it began
    usual_high: float | None = None


@dataclass
class LookResult(Result):
    condition: str = ""
    group_words: str = ""
    points: int = 0  # in the group, in this building
    checked: int = 0
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    total: int = 0
    found: list[Seen] = field(default_factory=list)
    truncated: bool = False
    note: str = ""
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def look(
    conn: psycopg.Connection,
    building: str,
    group: str,
    condition: str,
    start: dt.datetime | str,
    end: dt.datetime | str,
    minutes: float | None = None,
    unit: str | None = None,
    store: Store | None = None,
    time_zone: str | None = None,
    method: str | None = None,
    level: str | None = None,
    least: float | None = None,
) -> LookResult:
    """Where a condition held in a building's samples over a range, without
    saving anything: the one-time look, and the way to try a check before
    it is saved. `group`, `condition`, `minutes` and `unit` as in
    `set_quality_check`, and `method` and `level` in place of a condition
    for a check that learns (its `low` and `high` are then of the hours it
    flagged, with what was usual beside them). At most 31 days. Nothing is
    changed and no finding is made."""
    from plenum.ops.edit import Ambiguous, _resolve

    result = LookResult()
    try:
        result.start, result.end = quality._as_utc(start), quality._as_utc(end)
    except ValueError:
        result.problems.append("start and end are times, such as 2026-03-01")
        return result
    if result.end <= result.start:
        result.problems.append("the range ends after it starts")
    elif result.end - result.start > dt.timedelta(days=MAX_LOOK_DAYS):
        result.problems.append(f"a look is over at most {MAX_LOOK_DAYS} days at a time")
    with conn.cursor() as cur:
        try:
            bid, _, _ = _resolve(cur, building, kinds=("location",))
        except (ValueError, Ambiguous) as exc:
            result.problems.append(str(exc))
            bid = None
        c, f = _draft(
            cur,
            "a look",
            group,
            condition,
            minutes,
            unit,
            result.problems,
            time_zone,
            method,
            level,
            least,
        )
        if bid is None or c is None or result.problems:
            conn.rollback()
            return result
        _, result.group_words = _group_words(cur, c)
        result.condition = check_words(c)
        points = quality._points(cur, bid)
        above = quality._above(cur, {p.cls for p in points})
        if c.method:
            who = learners(c, points, above)
            result.points = len(who)
        else:
            who, result.points = members(cur, c, f, points, above)
        result.checked = len(who)
    conn.rollback()
    if not who:
        result.problems.append(
            f"no point of this building in {result.group_words} can be checked"
            + (": none has each [name] exactly once on its equipment" if result.points else "")
        )
        return result
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "quality")
        except StoreError as exc:
            result.problems.append(str(exc))
            return result
    try:
        if c.method:
            runs = quality_learn.found(
                store, c.method, c.level, who, result.start, result.end, c.for_s, c.least
            )
            usual = {(r.point, r.start): (r.usual_low, r.usual_high) for r in runs}
            rows = [(r.point, r.start, r.end, r.samples, r.low, r.high) for r in runs]
        else:
            usual = {}
            rows = found(store, c, f, who, result.start, result.end)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    finally:
        if opened is not None:
            opened.close()
    by_id = {p.id: p for p in points}
    result.total = len(rows)
    result.truncated = len(rows) > MAX_FOUND
    for pid, s, e, n, low, high in rows[:MAX_FOUND]:
        p = by_id[pid]
        result.found.append(
            Seen(pid, p.name, p.owner, p.unit, s, e, n, low, high, *usual.get((pid, s), ()))
        )
    result.note = (
        f"{result.checked} of {result.points} points checked. Nothing was saved, and "
        "these are not findings."
    )
    return result
