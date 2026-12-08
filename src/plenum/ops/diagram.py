"""Where the boxes of a diagram were put (0.10.0).

A diagram is generated from the model; a box that is moved stays where it was
put. This is the arrangement only — the drawing, never the model — so it is
not in the edit log and removing it loses nothing but a layout."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import psycopg

from plenum.ops.results import Result

MAX_NODES = 5000  # one picture; far above any building's equipment
MAX_KEY = 200


@dataclass
class DiagramPositions(Result):
    view: str = ""
    positions: dict[str, list[float]] = field(default_factory=dict)  # node -> [x, y]
    problems: list[str] = field(default_factory=list)
    committed: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems


def _key(text: str, what: str, problems: list[str]) -> str:
    text = (text or "").strip()
    if not text or len(text) > MAX_KEY:
        problems.append(f"{what} must be 1 to {MAX_KEY} characters")
    return text


def diagram_positions(conn: psycopg.Connection, view: str) -> DiagramPositions:
    """The saved places of one picture: node -> [x, y]. Empty when it has
    never been arranged, and the diagram is then laid out from the model."""
    result = DiagramPositions()
    result.view = _key(view, "view", result.problems)
    if result.problems:
        return result
    with conn.cursor() as cur:
        cur.execute("select node, x, y from diagram_position where view = %s", (result.view,))
        result.positions = {node: [x, y] for node, x, y in cur.fetchall()}
    return result


def save_diagram_positions(
    conn: psycopg.Connection,
    view: str,
    positions: dict[str, list[float]],
    by: str | None = None,
    commit: bool = False,
) -> DiagramPositions:
    """Replace the saved places of one picture with `positions`. An empty
    `positions` clears it: the picture goes back to the generated layout."""
    result = DiagramPositions()
    result.view = _key(view, "view", result.problems)
    if len(positions) > MAX_NODES:
        result.problems.append(f"more than {MAX_NODES} boxes in one picture")
    rows: list[tuple[str, str, float, float, str | None]] = []
    for node, at in positions.items():
        name = _key(str(node), "a box's id", result.problems)
        ok = (
            isinstance(at, list | tuple)
            and len(at) == 2
            and all(isinstance(v, int | float) and not isinstance(v, bool) for v in at)
            and all(math.isfinite(v) for v in at)
        )
        if not ok:
            result.problems.append(f"{name or '?'}: a place is two numbers, x and y")
            continue
        rows.append((result.view, name, float(at[0]), float(at[1]), by))
    if result.problems:
        result.problems = sorted(set(result.problems))
        return result
    with conn.cursor() as cur:
        cur.execute("delete from diagram_position where view = %s", (result.view,))
        if rows:
            cur.executemany(
                "insert into diagram_position (view, node, x, y, updated_by) "
                "values (%s, %s, %s, %s, %s)",
                rows,
            )
    result.positions = {r[1]: [r[2], r[3]] for r in rows}
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
