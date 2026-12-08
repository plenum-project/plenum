"""0.18.10: a Brick release is checked against the model before it is loaded.

The check says what the release itself changes: new findings, findings that
are gone, approved deviations Brick no longer reports, approved deviations
whose rule Brick reworded, and the classes the model uses that it deprecates.
"""

import pytest

from plenum import ops

brickschema = pytest.importorskip("brickschema")

REASON = "The heat exchanger heats the domestic water going to the tank."
NEW_WORDS = "HVAC equipment feeds HVAC equipment, a valve or a space."


def _id(result):
    assert result.ok and result.committed, result.problems
    return result.target.id


@pytest.fixture(scope="module")
def releases():
    """Two releases made from the packaged Brick, as a later Brick might be.

    reworded  the rule that stops a heat exchanger feeding a tank says it in
              new words, and Heating Coil is deprecated for Coil.
    relaxed   that rule is gone."""
    from rdflib import OWL, Literal, Namespace, URIRef

    sh = Namespace("http://www.w3.org/ns/shacl#")
    brick = Namespace("https://brickschema.org/schema/Brick#")
    ontology = URIRef("https://brickschema.org/schema/1.5/Brick")

    def release(version, change):
        g = brickschema.Graph(load_brick=True)
        g.set((ontology, OWL.versionInfo, Literal(version)))
        rule = next(
            s
            for s in g.objects(brick.HVAC_Equipment, sh.property)
            if g.value(s, sh.path) == brick.feeds
        )
        change(g, rule)
        return g.serialize(format="turtle").encode("utf-8")

    def reworded(g, rule):
        g.add((rule, sh.message, Literal(NEW_WORDS)))
        g.add((brick.Heating_Coil, OWL.deprecated, Literal(True)))
        g.add((brick.Heating_Coil, brick.isReplacedBy, brick.Coil))

    def relaxed(g, rule):
        g.remove((brick.HVAC_Equipment, sh.property, rule))

    return {"reworded": release("1.5.8", reworded), "relaxed": release("1.5.9", relaxed)}


@pytest.fixture
def solar(db):
    """HX-2 feeds a tank (approved) and a collector (not): two findings."""
    ops.brick_load(db)
    m = {"db": db}
    m["hx"] = _id(ops.add_equipment(db, "HX-2", "brick:Heat_Exchanger", commit=True))
    m["tank"] = _id(ops.add_equipment(db, "DHW1", "brick:Storage_Tank", commit=True))
    m["panel"] = _id(
        ops.add_equipment(db, "Solar Collector", "brick:Solar_Thermal_Collector", commit=True)
    )
    m["coil"] = _id(ops.add_equipment(db, "HC-1", "brick:Heating_Coil", commit=True))
    for other in ("tank", "panel", "coil"):
        assert ops.relate(db, m["hx"], "feeds", m[other], commit=True).ok
    finding = {"subject": m["hx"], "path": "feeds", "object": m["tank"]}
    assert ops.approve_deviations(db, [finding], REASON, "sam", commit=True).committed
    return m


def test_the_release_in_use_is_named(solar):
    info = ops.brick_release(solar["db"])
    assert info.packaged and info.brick == "the copy packaged with brickschema"
    assert info.version == "1.5.0" and info.classes > 1700
    assert info.pending is None and info.deprecated_in_use == []


def test_a_reworded_rule_is_pointed_out_and_nothing_changes_until_it_is_loaded(solar, releases):
    db = solar["db"]
    r = ops.brick_upgrade_check(db, releases["reworded"], "/tmp/x/Brick.ttl", "ada")
    assert r.ok and not r.committed, r.problems
    s = r.summary
    assert (s["was"], s["version"], s["source"]) == (
        "the copy packaged with brickschema",
        "1.5.8",
        "Brick.ttl",  # the name, never the path
    )
    # the approval still applies, under words Brick changed: read it again
    assert [(w["deviation"]["said"], w["now"]) for w in s["reworded"]] == [
        ("HX-2 feeds DHW1", NEW_WORDS)
    ]
    assert (
        s["reworded"][0]["was"] != NEW_WORDS and s["reworded"][0]["deviation"]["reason"] == REASON
    )
    assert "urn:plenum:" not in s["reworded"][0]["was"] and "DHW1" in s["reworded"][0]["was"]
    assert s["checked_by"] == "ada" and s["checked_at"]
    assert s["approvals_kept"] == 0 and s["stale"] == []
    # the finding nobody approved is the same finding: neither new nor gone
    assert s["resolved_findings"] == []
    assert not any(f["path"] == "feeds" for f in s["new_findings"])
    assert s["before"] == {"violations": 1, "warnings": 0, "approved": 1}
    assert s["after"]["approved"] == 1 and s["after"]["violations"] >= 1
    # a class the model uses is deprecated by the release
    assert s["model_classes"] == [
        {
            "curie": "brick:Heating_Coil",
            "label": "Heating Coil",
            "entities": 1,
            "change": "deprecated",
            "replaced_by": "brick:Coil",
        }
    ]
    assert s["classes"]["newly_deprecated"] == 1 and s["classes"]["removed"] == 0

    # nothing is loaded: the model is still checked against the Brick in use
    info = ops.brick_release(db)
    assert info.packaged and info.deprecated_in_use == []
    assert info.pending["version"] == "1.5.8" and info.pending["checked_by"] == "ada"
    assert info.pending["summary"]["reworded"][0]["now"] == NEW_WORDS
    assert ops.validate_brick(db).brick == "the copy packaged with brickschema"

    # loading it: the file that was checked, and who and what it replaced
    wrong = ops.brick_upgrade_load(db, "ada", sha256="0" * 64)
    assert not wrong.ok and "another file" in wrong.problems[0]
    done = ops.brick_upgrade_load(db, "ada", sha256=s["sha256"])
    assert done.ok and done.committed
    info = ops.brick_release(db)
    assert not info.packaged and info.version == "1.5.8" and info.loaded_by == "ada"
    assert info.previous == "the copy packaged with brickschema" and info.pending is None
    assert info.summary["reworded"][0]["now"] == NEW_WORDS
    assert [(c.curie, c.replaced_by) for c in info.deprecated_in_use] == [
        ("brick:Heating_Coil", "brick:Coil")
    ]
    # the check now runs against it, and the approval is matched again there
    v = ops.validate_brick(db)
    assert v.brick.startswith("Brick 1.5.8 (Brick.ttl, loaded ")
    assert [d.said for d in v.deviations] == ["HX-2 feeds DHW1"] and not v.stale
    # the same file again is refused before any check is run
    again = ops.brick_upgrade_check(db, releases["reworded"], "Brick.ttl", "ada")
    assert not again.ok and "already in use" in again.problems[0]
    assert not ops.brick_upgrade_load(db, "ada").ok  # nothing is waiting


def test_an_approval_the_release_no_longer_needs_is_named_stale(solar, releases):
    db = solar["db"]
    r = ops.brick_upgrade_check(db, releases["relaxed"], "Brick-1.5.9.ttl", "ada")
    assert r.ok, r.problems
    s = r.summary
    assert [d["said"] for d in s["stale"]] == ["HX-2 feeds DHW1"]
    assert [f["said"] for f in s["resolved_findings"]] == ["HX-2 feeds Solar Collector"]
    assert s["reworded"] == [] and s["new_findings"] == [] and s["model_classes"] == []
    assert s["after"] == {"violations": 0, "warnings": 0, "approved": 0}
    # the approval itself is untouched: the upgrade drops nothing
    assert len(ops.deviations(db).deviations) == 1
    assert ops.brick_upgrade_load(db, "ada").committed
    v = ops.validate_brick(db)
    assert v.ok and not v.deviations and [d.said for d in v.stale] == ["HX-2 feeds DHW1"]


def test_a_release_checked_earlier_is_replaced_or_discarded(solar, releases):
    db = solar["db"]
    assert ops.brick_upgrade_check(db, releases["relaxed"], "a.ttl", "ada").ok
    assert ops.brick_upgrade_check(db, releases["reworded"], "b.ttl", "ada").ok
    assert ops.brick_release(db).pending["source"] == "b.ttl"
    d = ops.brick_upgrade_discard(db)
    assert d.committed and d.notes == ["discarded b.ttl (Brick 1.5.8)"]
    assert ops.brick_release(db).pending is None
    assert ops.brick_upgrade_discard(db).notes == ["no release was waiting"]


def test_a_pending_release_goes_stale_when_the_brick_in_use_changes(solar, releases, tmp_path):
    db = solar["db"]
    assert ops.brick_upgrade_check(db, releases["relaxed"], "a.ttl", "ada").ok
    other = tmp_path / "Brick.ttl"
    other.write_bytes(releases["reworded"])
    ops.brick_load(db, other)  # someone loads another release on the host
    r = ops.brick_upgrade_load(db, "ada")
    assert not r.ok and "changed since a.ttl was checked" in r.problems[0]


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (b"", "is empty"),
        (b"\xff\xfe\x00", "it is not text"),
        (b"this is not turtle {", "it is not Turtle"),
        (
            b"@prefix owl: <http://www.w3.org/2002/07/owl#> . <urn:x> a owl:Class .",
            "it does not define brick:Equipment",
        ),
    ],
)
def test_a_file_that_is_not_a_brick_release_is_refused(db, raw, why):
    r = ops.brick_upgrade_check(db, raw, "notes.ttl", "ada")
    assert not r.ok and why in r.problems[0]
    assert ops.brick_release(db).pending is None


def test_over_http_an_admin_upgrades_and_everyone_reads(solar, releases):
    from plenum.web import build_app, required_role
    from tests.conftest import TEST_URL, signed_in

    app = build_app(TEST_URL)
    assert required_role("GET", "/api/brick/release") == "viewer"
    for path in ("/api/brick/upgrade", "/api/brick/upgrade/load", "/api/brick/upgrade/discard"):
        assert required_role("POST", path) == "admin"
    viewer, operator, admin = (signed_in(app, r) for r in ("viewer", "operator", "admin"))
    assert viewer.get("/api/brick/release").json()["packaged"] is True
    file = {"file": ("../../Brick 1.5.9.ttl", releases["relaxed"], "text/turtle")}
    assert operator.post("/api/brick/upgrade", files=file).status_code == 403
    assert operator.post("/api/brick/upgrade/load", json={"sha256": "x"}).status_code == 403

    r = admin.post("/api/brick/upgrade", files=file).json()
    assert r["ok"] and not r["committed"]
    assert r["summary"]["source"] == "Brick_1.5.9.ttl"  # a safe name, no path
    assert r["summary"]["checked_by"] == "test-admin"
    assert [d["said"] for d in r["summary"]["stale"]] == ["HX-2 feeds DHW1"]
    assert viewer.get("/api/brick/release").json()["pending"]["version"] == "1.5.9"

    bad = admin.post("/api/brick/upgrade", files={"file": ("x.ttl", b"not turtle {", "text/plain")})
    assert bad.status_code == 200 and not bad.json()["ok"]
    assert viewer.get("/api/brick/release").json()["pending"]["version"] == "1.5.9"  # kept

    done = admin.post("/api/brick/upgrade/load", json={"sha256": r["summary"]["sha256"]}).json()
    assert done["committed"] and done["release"]["loaded_by"] == "test-admin"
    info = viewer.get("/api/brick/release").json()
    assert info["version"] == "1.5.9" and info["pending"] is None
    assert info["previous"] == "the copy packaged with brickschema"
    assert admin.post("/api/brick/upgrade/discard").json()["notes"] == ["no release was waiting"]


def test_over_mcp_it_is_an_admins_and_the_load_is_a_build(solar, releases, tmp_path):
    import asyncio

    from plenum.mcp_server import ADMIN_TOOLS, build_server, needed_role
    from tests.conftest import TEST_URL

    assert "brick_upgrade" in ADMIN_TOOLS and needed_role("brick_upgrade", False) == "admin"
    assert needed_role("brick_release", True) == "viewer"
    file = tmp_path / "Brick.ttl"
    file.write_bytes(releases["relaxed"])

    async def call(name, args):
        from mcp import Client

        async with Client(build_server(TEST_URL, gate_builds=True)) as c:
            return await c.call_tool(name, args)

    assert asyncio.run(call("brick_release", {})).structured_content["packaged"]
    checked = asyncio.run(call("brick_upgrade", {"file": str(file), "by": "ada"}))
    assert not checked.is_error and not checked.structured_content["committed"]
    assert checked.structured_content["summary"]["version"] == "1.5.9"
    refused = asyncio.run(call("brick_upgrade", {"by": "ada", "commit": True}))
    assert refused.is_error and "builds over MCP are turned off" in refused.content[0].text
    ops.set_mcp_builds(solar["db"], True)
    done = asyncio.run(call("brick_upgrade", {"file": str(file), "by": "ada", "commit": True}))
    assert done.structured_content["committed"]
    assert asyncio.run(call("brick_release", {})).structured_content["loaded_by"] == "ada"


def test_cli(solar, releases, tmp_path, capsys):
    from plenum.cli import main
    from tests.conftest import TEST_URL

    file = tmp_path / "Brick.ttl"
    file.write_bytes(releases["reworded"])
    assert main(["--database-url", TEST_URL, "brick-upgrade"]) == 0
    assert "in use: the copy packaged with brickschema" in capsys.readouterr().out
    assert (
        main(["--database-url", TEST_URL, "brick-upgrade", "--file", str(file), "--by", "ada"]) == 0
    )
    out = capsys.readouterr().out
    assert "Brick 1.5.8 (Brick.ttl) against the copy packaged with brickschema" in out
    assert "deprecated: brick:Heating_Coil (1 in the model, use brick:Coil)" in out
    assert "approved, rule reworded: HX-2 feeds DHW1" in out and f"now: {NEW_WORDS}" in out
    assert "checked, not loaded" in out
    assert main(["--database-url", TEST_URL, "brick-upgrade"]) == 0
    assert "checked, not loaded (load it with --commit):" in capsys.readouterr().out
    assert main(["--database-url", TEST_URL, "brick-upgrade", "--commit"]) == 0
    assert "loaded: run `plenum validate-brick`" in capsys.readouterr().out
    assert ops.brick_release(solar["db"]).loaded_by.startswith("cli")
    assert main(["--database-url", TEST_URL, "brick-upgrade", "--commit"]) == 1
    assert "no release has been checked" in capsys.readouterr().err
