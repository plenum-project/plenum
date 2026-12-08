"""SHACL-validate a model graph against the Brick shapes.

Uses `brickschema`'s validator (pyshacl under the hood) and keeps only the
results that concern the model's own nodes. The Brick release reports a
number of findings about its own QUDT references; those are not ours.

The shapes are those of the Brick that is loaded: the release file kept by
`plenum brick-load --file` when there is one (`ontology`), else the copy
packaged with `brickschema`. Validating against a different Brick than the
model was built from reports classes of the newer one as errors (0.11.7).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rdflib import RDF, Graph, Namespace, URIRef

SH = Namespace("http://www.w3.org/ns/shacl#")
_PATH_PREFIX = {
    "https://brickschema.org/schema/Brick#": "",
    "https://w3id.org/rec#": "rec:",
}


@dataclass
class Finding:
    """One thing Brick said about one node of the model, taken apart (0.12.1).

    `subject` and `obj` are entity ids (the node's IRI without the base);
    `obj` is None when the value is not a node of the model. `path` is the
    link as the model stores it (`feeds`, `rec:includes`), '' when the rule is
    about the node itself. `component` is the kind of SHACL rule. Together
    they are what an approved deviation is recorded against."""

    severity: str  # violation | warning
    subject: str
    path: str
    obj: str | None
    component: str
    message: str
    text: str  # the block as the report prints it

    @property
    def key(self) -> tuple[str, str, str | None, str]:
        return (self.subject, self.path, self.obj, self.component)


@dataclass
class ValidationResult:
    conforms: bool
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # the same findings, taken apart; a block that could not be is only above
    findings: list[Finding] = field(default_factory=list)
    brick: str = ""  # which Brick, and how big the graph was: set by the caller
    triples: int = 0

    @property
    def ok(self) -> bool:
        return not self.violations


def validate_graph(model: Graph, base: str, ontology: Graph | None = None) -> ValidationResult:
    """`ontology`: a brickschema.Graph holding the Brick release to validate
    against (it is added to, so pass one made for this call); None is the
    packaged copy."""
    import brickschema  # heavy import; only when validating

    g = ontology if ontology is not None else brickschema.Graph(load_brick=True)
    g += model
    _, results, report = g.validate()
    result = ValidationResult(conforms=True)
    for block in report.split("\n\n"):
        if base not in block:
            continue
        if "Severity: sh:Violation" in block:
            result.violations.append(block.strip())
        else:
            result.warnings.append(block.strip())
    result.conforms = not result.violations
    result.findings = _findings(results, base, result)
    return result


def path_name(iri: str) -> str:
    """brick:feeds -> `feeds`; rec:includes -> `rec:includes`: the predicate
    as `relationship` stores it. Any other IRI is kept whole."""
    for ns, prefix in _PATH_PREFIX.items():
        if iri.startswith(ns):
            return prefix + iri[len(ns) :]
    return iri


def _findings(results: Graph, base: str, result: ValidationResult) -> list[Finding]:
    """The report's results about the model's own nodes, each matched to its
    block of the printed report (by the lines that name its nodes)."""
    blocks = [("violation", b) for b in result.violations]
    blocks += [("warning", b) for b in result.warnings]
    taken: set[int] = set()
    found: list[Finding] = []
    for res in results.subjects(RDF.type, SH.ValidationResult):
        focus = results.value(res, SH.focusNode)
        if not isinstance(focus, URIRef) or not str(focus).startswith(base):
            continue
        value = results.value(res, SH.value)
        path = results.value(res, SH.resultPath)
        component = str(results.value(res, SH.sourceConstraintComponent) or "")
        obj = (
            str(value)[len(base) :]
            if isinstance(value, URIRef) and str(value).startswith(base)
            else None
        )
        needles = [f"Focus Node: <{focus}>", component.rpartition("#")[2]]
        if obj is not None:
            needles.append(f"<{value}>")
        if isinstance(path, URIRef):
            needles.append(f"<{path}>")
        at = next(
            (
                i
                for i, (_, b) in enumerate(blocks)
                if i not in taken and all(n in b for n in needles)
            ),
            None,
        )
        if at is None:
            continue  # stays in the printed lists, where it cannot be approved
        taken.add(at)
        severity, text = blocks[at]
        found.append(
            Finding(
                severity=severity,
                subject=str(focus)[len(base) :],
                path=path_name(str(path)) if isinstance(path, URIRef) else "",
                obj=obj,
                component=component.rpartition("#")[2],
                message=str(results.value(res, SH.resultMessage) or ""),
                text=text,
            )
        )
    return found


def validate_file(path: str, base: str, ontology: Graph | None = None) -> ValidationResult:
    model = Graph()
    model.parse(path, format="turtle")
    return validate_graph(model, base, ontology)
