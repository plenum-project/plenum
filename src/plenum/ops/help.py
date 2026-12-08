"""The help an operator reads on a screen, and the agent answers from.

One source for both (decisions 2026-11-10): the files in `plenum/help/`
ship with the package; the Help button shows them and the agent's `help`
tool returns the same text, so an answer from the agent cannot say something
the page does not. Explanations belong here, not on the screens.

A topic is a file name without `.md`; its title is its first `# ` line.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import resources

from plenum.ops.results import Result


@dataclass
class HelpTopic:
    topic: str
    title: str


@dataclass
class HelpResult(Result):
    """`topics` is always the list of what there is; `text` (Markdown) and
    `title` are set when one topic was asked for."""

    topics: list[HelpTopic] = field(default_factory=list)
    topic: str | None = None
    title: str | None = None
    text: str | None = None


def _files() -> dict[str, str]:
    root = resources.files("plenum") / "help"
    out: dict[str, str] = {}
    if root.is_dir():
        for f in sorted(root.iterdir(), key=lambda p: p.name):
            if f.name.endswith(".md"):
                out[f.name[:-3]] = f.read_text(encoding="utf-8")
    return out


def _title(topic: str, text: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return topic


def help(topic: str | None = None) -> HelpResult:  # noqa: A001 - the operation's name
    """The help topics, and one topic's text when `topic` is given."""
    files = _files()
    result = HelpResult(topics=[HelpTopic(t, _title(t, text)) for t, text in files.items()])
    if topic is not None:
        key = topic.strip().lower()
        if key not in files:
            known = ", ".join(files) or "none"
            raise ValueError(f"no help topic {topic!r}: there is {known}")
        result.topic, result.text = key, files[key]
        result.title = _title(key, files[key])
    return result
