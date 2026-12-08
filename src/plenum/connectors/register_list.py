"""Find rows in a maker's register list.

A meter's Modbus map runs to thousands of registers and an owner wants a
handful. Nothing here imports the list: it is searched for the few rows that
match what was asked for ("active power total", "voltage a-b"), and those
rows go back to whoever asked — the agent, which turns them into points and
checks each against the live device.

Reads .csv/.tsv/.txt with the standard library and .xlsx with openpyxl
(`pip install 'plenum[xlsx]'`). The file is data: nothing in it is run.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

XLSX_HINT = "openpyxl is not installed: pip install 'plenum[xlsx]'"
MAX_CELL = 200


def _cell(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if isinstance(value, float) and value.is_integer():
        text = str(int(value))
    return text[:MAX_CELL]


def _sheets(path: Path) -> dict[str, list[list[str]]]:
    """Every sheet as rows of text. A CSV is one sheet named after the file."""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as exc:
            raise ImportError(XLSX_HINT) from exc
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            return {
                ws.title: [[_cell(c) for c in row] for row in ws.iter_rows(values_only=True)]
                for ws in wb.worksheets
            }
        finally:
            wb.close()
    if suffix in (".csv", ".tsv", ".txt"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        dialect = csv.excel_tab if suffix == ".tsv" or text[:2000].count("\t") > 5 else csv.excel
        return {
            path.name: [[_cell(c) for c in row] for row in csv.reader(text.splitlines(), dialect)]
        }
    raise ValueError(
        f"{path.name}: a register list is read from .xlsx or .csv, not {suffix or '?'}"
    )


def _header(rows: list[list[str]]) -> int:
    """The row that names the columns: the first of the top few with several
    filled cells that reads like headings (an address or register column)."""
    best, best_score = 0, -1
    for i, row in enumerate(rows[:25]):
        filled = [c for c in row if c]
        if len(filled) < 3:
            continue
        words = " ".join(filled).lower()
        score = len(filled) + 5 * bool(re.search(r"regist|address|offset", words))
        score += 3 * bool(re.search(r"type|format|unit|descr|name|quantity", words))
        if score > best_score:
            best, best_score = i, score
    return best


def search(file: str, query: str = "", sheet: str | None = None, limit: int = 20) -> dict:
    """Rows of a register list that contain every word of `query`, best match
    first, each as {column: value} under the sheet's own headings. With no
    query: the sheets, their headings and a few sample rows, to see how the
    list is laid out before searching it."""
    path = Path(file)
    if not path.is_file():
        raise ValueError(f"no such file: {file}")
    sheets = _sheets(path)
    words = [w for w in re.split(r"\s+", query.lower().strip()) if w]
    out: dict = {"file": path.name, "query": query.strip() or None, "sheets": [], "rows": []}
    scored: list[tuple[float, int, dict]] = []
    for title, rows in sheets.items():
        rows = [r for r in rows if any(r)]
        if not rows:
            continue
        h = _header(rows)
        header = [c or f"column {i + 1}" for i, c in enumerate(rows[h])]
        body = rows[h + 1 :]
        info = {"sheet": title, "rows": len(body), "columns": [c for c in header if c][:30]}
        out["sheets"].append(info)
        if sheet is not None and title != sheet:
            continue
        if not words:
            if sheet is not None or len(sheets) == 1:
                out["rows"] = [_record(title, header, r) for r in body[: min(limit, 8)]]
            continue
        for n, r in enumerate(body):
            text = " ".join(r).lower()
            if not all(w in text for w in words):
                continue
            first = r[0].lower() if r else ""
            # the name column matching, whole words and a short row rank higher
            score = 3.0 * sum(w in first for w in words)
            score += sum(bool(re.search(rf"\b{re.escape(w)}\b", text)) for w in words)
            score -= len(first) / 80
            scored.append((-score, n, _record(title, header, r)))
    if words:
        scored.sort(key=lambda x: (x[0], x[1]))
        out["matched"] = len(scored)
        out["rows"] = [rec for _, _, rec in scored[:limit]]
    return out


def _record(sheet: str, header: list[str], row: list[str]) -> dict:
    rec = {"sheet": sheet}
    for name, value in zip(header, row, strict=False):
        if value and value != "---":
            rec[name] = value
    return rec
