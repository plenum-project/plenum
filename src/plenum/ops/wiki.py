"""A wiki page per building (0.15.0, decisions 2026-11-17).

The model says what a building is made of. A wiki page holds what the model
cannot: the naming conventions used in the building, its history, its
quirks. It is words a person wrote, in Markdown, one page per building.

Never structure. What serves what, what is where and what measures what
are the model's: a sentence in a page saying so is a second copy that goes
stale and that nothing checks. The page says "boxes on the BMS are named
VAV-<number>, with no floor in the name"; it does not say which rooms
VAV-301 serves.

Every save is kept as a revision. Emptying a page takes it down (the
building has no page again) and is a revision too, so nothing a person
wrote is lost by a save.

A page reaches readers of the analytics store only when a person publishes
the building's `wiki` area (ops/publish.py).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import psycopg

from plenum.ops.edit import ACTOR, Ambiguous, _building
from plenum.ops.results import Result, Sample

# One page is read whole by a person or an agent before working in the
# building. Past this it is a document, and documents are not what this is.
MAX_CHARS = 20_000
HISTORY = 50  # revisions listed with a page, newest first


@dataclass
class Revision:
    revision: int
    saved_at: dt.datetime | None
    saved_by: str | None
    note: str | None
    chars: int


@dataclass
class PageLine:
    """One building in the list of pages."""

    id: str
    name: str
    code: str | None
    site: str | None
    hidden: bool
    has_page: bool = False
    chars: int = 0
    revision: int | None = None
    updated_at: dt.datetime | None = None
    updated_by: str | None = None


@dataclass
class WikiResult(Result):
    """With a building: its page (`text` is Markdown, None when it has no
    page) and its revisions, newest first. With `revision`: the text as it
    was saved then. With no building: every building, and which have a page."""

    building: Sample | None = None
    code: str | None = None
    text: str | None = None
    revision: int | None = None  # the revision `text` is
    current_revision: int | None = None  # the page's; None when it has no page
    updated_at: dt.datetime | None = None
    updated_by: str | None = None
    history: list[Revision] = field(default_factory=list)
    buildings: list[PageLine] = field(default_factory=list)
    max_chars: int = MAX_CHARS
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class WikiEditResult(Result):
    action: str = "set_wiki"
    committed: bool = False
    target: Sample | None = None
    before: dict[str, int | None] = field(default_factory=dict)  # revision, chars
    after: dict[str, int | None] = field(default_factory=dict)
    changed: bool = True  # false: the text is what the page already says
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _code(cur: psycopg.Cursor, building_id: str) -> str | None:
    cur.execute(
        "select i.external_id from identifier i join source_system s on s.code = i.source_system "
        "where i.entity_id = %s and s.kind = 'spatial' "
        "order by i.source_system, i.external_id limit 1",
        (building_id,),
    )
    row = cur.fetchone()
    return row[0] if row else None


def _list(cur: psycopg.Cursor, hidden: bool) -> list[PageLine]:
    from plenum.ops.publish import _building_list

    listed = _building_list(cur).rows.get("building", [])
    cur.execute(
        "select building_id::text, length(text), revision, updated_at, updated_by from wiki_page"
    )
    pages = {r[0]: r[1:] for r in cur.fetchall()}
    cur.execute(
        "select id::text from location where id = any(%s::uuid[]) and location_hidden(id)",
        ([b["building_id"] for b in listed],),
    )
    out_of_view = {r[0] for r in cur.fetchall()}
    out = []
    for b in listed:
        bid = b["building_id"]
        line = PageLine(
            id=bid,
            name=b["building_name"],
            code=b["building_code"],
            site=b["site_name"],
            hidden=bid in out_of_view,
        )
        if bid in pages:
            line.has_page = True
            line.chars, line.revision, line.updated_at, line.updated_by = pages[bid]
        # a hidden building is out of view, but its page is not lost from the list
        if hidden or not line.hidden or line.has_page:
            out.append(line)
    return out


def wiki(
    conn: psycopg.Connection,
    building: str | None = None,
    revision: int | None = None,
    hidden: bool = False,
) -> WikiResult:
    """A building's wiki page, or (no building) the buildings and which have
    one. `revision` reads the page as it was saved then."""
    result = WikiResult()
    with conn.cursor() as cur:
        if building is None:
            result.buildings = _list(cur, hidden)
            conn.rollback()
            return result
        try:
            bid, name, curie = _building(cur, building, "has a wiki page")
        except Ambiguous:
            raise
        except ValueError as exc:
            result.problems.append(str(exc))
            conn.rollback()
            return result
        result.building = Sample(bid, name, curie)
        result.code = _code(cur, bid)
        cur.execute(
            "select text, revision, updated_at, updated_by from wiki_page where building_id = %s",
            (bid,),
        )
        page = cur.fetchone()
        if page:
            result.text, result.revision, result.updated_at, result.updated_by = page
            result.current_revision = page[1]
        cur.execute(
            "select revision, saved_at, saved_by, note, length(text) from wiki_revision "
            "where building_id = %s order by revision desc limit %s",
            (bid, HISTORY),
        )
        result.history = [Revision(*r) for r in cur.fetchall()]
        if revision is not None:
            cur.execute(
                "select text, saved_at, saved_by from wiki_revision "
                "where building_id = %s and revision = %s",
                (bid, revision),
            )
            old = cur.fetchone()
            if old is None:
                result.problems.append(f"{name}'s page has no revision {revision}")
                result.text = result.revision = None
            else:
                result.text, result.updated_at, result.updated_by = old
                result.revision = revision
    conn.rollback()
    return result


def set_wiki(
    conn: psycopg.Connection,
    building: str,
    text: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> WikiEditResult:
    """Save a building's wiki page: `text` (Markdown) becomes the whole page.
    Empty text takes the page down. Every save is a revision. A dry run (the
    default) says what would change; nothing is saved without commit=True.

    It is not published by this: a person publishes the building's wiki area."""
    result = WikiEditResult()
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if "\x00" in text:
        result.problems.append("the text has a character a page cannot hold (NUL)")
        return result
    with conn.cursor() as cur:
        try:
            bid, name, curie = _building(cur, building, "has a wiki page")
        except Ambiguous:
            raise
        except ValueError as exc:
            result.problems.append(str(exc))
            conn.rollback()
            return result
        result.target = Sample(bid, name, curie)
        cur.execute(
            "select text, revision from wiki_page where building_id = %s for update", (bid,)
        )
        page = cur.fetchone()
        was = page[0] if page else ""
        result.before = {"revision": page[1] if page else None, "chars": len(was)}
        result.after = dict(result.before)
        if len(text) > MAX_CHARS:
            result.problems.append(
                f"the page would be {len(text):,} characters; the most a page holds is "
                f"{MAX_CHARS:,}. Shorten it: a page is read whole before working in the building"
            )
        elif not text and not page:
            result.problems.append(f"{name} has no wiki page, and the text is empty")
        if result.problems:
            conn.rollback()
            return result
        result.changed = text != was
        if not result.changed:
            result.notes.append("the page already says this; nothing to save")
            conn.rollback()
            return result
        cur.execute(
            "select coalesce(max(revision), 0) + 1 from wiki_revision where building_id = %s",
            (bid,),
        )
        number = cur.fetchone()[0]
        result.after = {"revision": number if text else None, "chars": len(text)}
        if not text:
            result.notes.append(f"{name}'s page is taken down; its revisions are kept")
        result.notes.append(
            "not published by this: a person publishes the building's wiki area on the Publish page"
        )
        if not commit:
            conn.rollback()
            return result
        who = (ACTOR.get() or by) if by in (None, "agent") else by
        cur.execute(
            "insert into wiki_revision (building_id, revision, text, note, saved_by) "
            "values (%s, %s, %s, %s, %s)",
            (bid, number, text, (note or "").strip() or None, who),
        )
        if text:
            cur.execute(
                """
                insert into wiki_page (building_id, text, revision, updated_by)
                values (%s, %s, %s, %s)
                on conflict (building_id) do update
                set text = excluded.text, revision = excluded.revision,
                    updated_by = excluded.updated_by, updated_at = now()
                """,
                (bid, text, number, who),
            )
        else:
            cur.execute("delete from wiki_page where building_id = %s", (bid,))
    conn.commit()
    result.committed = True
    return result
