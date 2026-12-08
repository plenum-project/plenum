"""The uploads folder: where a file a person or an assistant hands Plenum
lands on the host, and the only place a caller on the network may name.

A file comes in from the browser (`/api/upload`) or as text over MCP
(`upload_table`). Either way its name is reduced to safe characters and a
name already there is never overwritten: the new file gets a numbered suffix.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

UPLOAD_DIR_VAR = "PLENUM_UPLOAD_DIR"
# text an assistant sends in one call; a browser upload has its own, larger limit
MAX_TABLE_TEXT = 20 * 1024 * 1024
TABLE_SUFFIXES = (".csv", ".tsv", ".txt")


def upload_dir() -> Path:
    """PLENUM_UPLOAD_DIR, else ~/.plenum/uploads for the user running Plenum."""
    return Path(os.environ.get(UPLOAD_DIR_VAR) or Path.home() / ".plenum" / "uploads")


def safe_name(name: str | None, default: str = "upload.csv") -> str:
    """The last part of `name`, with anything but letters, digits, `.`, `_`
    and `-` turned into `_`. Never a hidden file, never empty."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name or default).name).lstrip(".")
    return base or "x"


def free_target(folder: Path, base: str) -> Path:
    """A path in `folder` for `base` that nothing is at yet: `base`, else
    `stem-2.suffix`, `stem-3.suffix`, …"""
    target = folder / base
    n = 1
    while target.exists():
        n += 1
        target = folder / f"{Path(base).stem}-{n}{Path(base).suffix}"
    return target


def save_table(name: str, text: str, folder: Path | None = None) -> dict:
    """Write `text` as a new table file in the uploads folder and return its
    path, name and size. Raises ValueError for a name that is not a table
    file's, for empty text and for text over the limit."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("the file has no text")
    data = text.encode("utf-8")
    if len(data) > MAX_TABLE_TEXT:
        raise ValueError(
            f"the text is {len(data):,} bytes; one call takes {MAX_TABLE_TEXT:,} at most. "
            "Ask the operator to drop a larger file on the Data sources page."
        )
    base = safe_name(name)
    if Path(base).suffix.lower() not in TABLE_SUFFIXES:
        raise ValueError(f"a table file's name ends in one of {', '.join(TABLE_SUFFIXES)}")
    folder = folder or upload_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = free_target(folder, base)
    with target.open("xb") as out:  # "x": never over a file that appeared meanwhile
        out.write(data)
    return {"path": str(target), "name": target.name, "bytes": len(data)}
