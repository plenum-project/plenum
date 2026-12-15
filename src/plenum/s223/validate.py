"""Check a 223 graph against the standard's own rules (SHACL).

The rules are the 223 release in use, with the three QUDT files its rules
read (units, quantity kinds and QUDT's own shapes), which ship inside Plenum
so the check needs no route out. The validator is `shifty` (the `s223`
extra): 223's rules are too many for `pyshacl`, which takes about a minute
on a thousand statements where `shifty` takes a second.

Only findings about the model's own things are kept; the standard's files
report a number about their own terms.

A finding is one of two kinds. 223 requires things Plenum does not hold yet
(every chiller "shall have at least one outlet using the medium
Fluid-Water"): a rule that says something required is absent is `missing`,
what the model has not recorded. Every other rule is `broken`: what the
model says is wrong by the standard.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from functools import lru_cache

from rdflib import RDF, Graph, Namespace, URIRef

from plenum.s223.load import packaged_bytes

SH = Namespace("http://www.w3.org/ns/shacl#")
QUDT_FILES = ("qudt-schema.ttl.gz", "qudt-units.ttl.gz", "qudt-quantitykinds.ttl.gz")
# the kinds of rule that say "this is required and is not there"
_ABSENT = ("MinCountConstraintComponent", "QualifiedMinCountConstraintComponent")
# and the wording of 223's query rules that say the same (they have no kind of their own)
_ABSENT_WORDS = ("does not contain", "does not have", "not connected at the cnx-level")


class ValidatorMissing(RuntimeError):
    """The `s223` extra is not installed."""


@dataclass
class Group:
    """Findings that say the same thing, about different things."""

    kind: str  # broken | missing
    severity: str  # violation | warning | info
    message: str
    count: int = 0
    examples: list[str] = field(default_factory=list)  # entity ids, a few


@dataclass
class CheckResult:
    statements: int = 0
    seconds: float = 0.0
    broken: int = 0  # violations that are not something absent
    missing: int = 0  # violations that say something required is absent
    warnings: int = 0
    info: int = 0
    groups: list[Group] = field(default_factory=list)


def available() -> bool:
    try:
        import shifty  # noqa: F401
    except ImportError:
        return False
    return True


@lru_cache(maxsize=1)
def _qudt() -> Graph:
    g = Graph()
    for name in QUDT_FILES:
        g.parse(data=packaged_bytes(name).decode("utf-8"), format="turtle")
    return g


def shapes(release: bytes) -> Graph:
    """The 223 release with what its rules read from QUDT."""
    g = Graph()
    g.parse(data=release.decode("utf-8"), format="turtle")
    for t in _qudt():
        g.add(t)
    return g


def _lettered(message: str, base: str, focus: str, things: set[str] | None = None) -> str:
    """The message with each thing it names as a letter: X is the thing the
    finding is about, Y and Z the others, in the order they are named."""
    letters: dict[str, str] = {focus: "X"}

    def letter(found: re.Match) -> str:
        iri = found.group(0).strip("<>")
        if iri not in letters:
            letters[iri] = "YZWVU"[min(len(letters) - 1, 4)]
        return letters[iri]

    if things is None:
        return re.sub(rf"<?{re.escape(base)}[0-9a-f-]+>?", letter, message)

    def named(found: re.Match) -> str:
        return letter(found) if found.group(0).strip("<>") in things else found.group(0)

    return re.sub(r"<?[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"`]+>?", named, message)


def check(model: Graph, base: str, release: bytes, things: set[str] | None = None) -> CheckResult:
    """Check `model` against the release's rules. Findings are kept for the
    model's own things: those under `base`, or, for a file that names its
    things its own way, the IRIs in `things`."""
    try:
        import shifty
    except ImportError as exc:
        raise ValidatorMissing(
            "the 223 check needs the validator: install Plenum with the s223 extra "
            "(pip install 'plenum[s223]' from the wheel, see the runbook)"
        ) from exc
    started = time.monotonic()
    _, report, _ = shifty.validate(model, shacl_graph=shapes(release))
    result = CheckResult(statements=len(model), seconds=round(time.monotonic() - started, 1))
    groups: dict[tuple[str, str, str], Group] = {}
    for res in report.subjects(RDF.type, SH.ValidationResult):
        focus = report.value(res, SH.focusNode)
        if not isinstance(focus, URIRef):
            continue
        if str(focus) not in things if things is not None else not str(focus).startswith(base):
            continue
        severity = str(report.value(res, SH.resultSeverity) or "").rpartition("#")[2].lower()
        severity = severity if severity in ("violation", "warning", "info") else "violation"
        component = str(report.value(res, SH.sourceConstraintComponent) or "").rpartition("#")[2]
        message = " ".join(str(report.value(res, SH.resultMessage) or component).split())
        # a message that names things is one finding per thing: count the kind,
        # with a letter for each thing so the sentence still says which is which
        message = _lettered(message, base, str(focus), things)
        message = re.sub(r"^s223:\s*", "", message)
        absent = component in _ABSENT or any(w in message for w in _ABSENT_WORDS)
        kind = "missing" if absent else "broken"
        if severity == "violation":
            if kind == "missing":
                result.missing += 1
            else:
                result.broken += 1
        elif severity == "warning":
            result.warnings += 1
        else:
            result.info += 1
        grp = groups.setdefault((kind, severity, message), Group(kind, severity, message))
        grp.count += 1
        if len(grp.examples) < 5:
            grp.examples.append(str(focus) if things is not None else str(focus)[len(base) :])
    order = {"violation": 0, "warning": 1, "info": 2}
    result.groups = sorted(
        groups.values(),
        key=lambda x: (x.kind != "broken", order[x.severity], -x.count, x.message),
    )
    return result
