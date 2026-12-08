"""Units (0.7.3, migration 0021): one list for every data source; a source's
spelling resolves to it or is kept as unmapped, never guessed."""

from __future__ import annotations

import inspect
import re

import pytest

from plenum import ops
from plenum.connectors.base import DiscoveredPoint
from plenum.ops.units import resolve, unit_key

# BACnet engineering units Plenum ships no unit for (radiation, currency,
# brewing, data rates and other units a building rarely reports), as
# bacpypes3 0.1 names them. Listed so that coverage is a known number: a unit
# added to the list comes off this one in the same change.
UNMAPPED_BACNET = {
    "active-energy-pulse-value", "alcohol-by-volume", "ampere-seconds", "ampere-square-hours",
    "ampere-square-meters", "ampere-squared-hour-pulse-value", "amperes-per-meter",
    "amperes-per-square-meter", "apparent-energy-pulse-value", "becquerels",
    "becquerels-per-cubic-meter", "bits-per-second", "btu-per-hour-per-watt",
    "btu-per-watt-hour-seasonal", "btus-per-day", "btus-per-minute", "btus-per-second",
    "bytes-per-second", "coefficient-of-performance", "coefficient-of-performance-seasonal",
    "cubic-meter-pulse-value", "currency1", "currency10", "currency2", "currency3", "currency4",
    "currency5", "currency6", "currency7", "currency8", "currency9", "decibels-millivolt",
    "decibels-volt", "degree-hours-celsius", "degree-hours-fahrenheit",
    "degree-minutes-celsius", "degree-minutes-fahrenheit", "degree-seconds-celsius",
    "degree-seconds-fahrenheit", "degrees-celsius-per-day", "degrees-fahrenheit-per-day",
    "degrees-lovibond", "degrees-plato", "european-bitterness-units",
    "european-brewing-convention", "gigabits-per-second", "gigabytes-per-second", "gigawatts",
    "grains-of-water-per-pound-dry-air", "grams-per-cubic-centimeter", "grams-per-day",
    "grams-per-gram", "grams-per-hour", "grams-per-liter", "grams-per-milliliter",
    "grams-per-square-meter", "gray", "hundredths-seconds", "imperial-gallons-per-second",
    "international-bittering-units", "joule-seconds", "joules-per-cubic-meter",
    "joules-per-day", "joules-per-hour", "joules-per-kelvin", "joules-per-kilogram-kelvin",
    "joules-per-minute", "kilo-btus-per-day", "kilo-btus-per-minute", "kilo-btus-per-second",
    "kilobecquerels", "kilobits-per-second", "kilobytes-per-second", "kilograms-per-day",
    "kilograms-per-kilogram", "kilograms-per-liter", "kilojoules-per-day",
    "kilojoules-per-hour", "kilojoules-per-kelvin", "kilojoules-per-minute",
    "kilowatt-per-ton-refrigeration", "liters-per-day", "long-tons", "long-tons-per-day",
    "long-tons-per-hour", "long-tons-per-minute", "long-tons-per-second", "lumens-per-watt",
    "mega-btus-per-day", "mega-btus-per-hour", "mega-btus-per-minute", "mega-btus-per-second",
    "megabecquerels", "megabits-per-second", "megabytes-per-second", "megajoules-per-day",
    "megajoules-per-hour", "megajoules-per-kelvin", "megajoules-per-kilogram-dry-air",
    "megajoules-per-minute", "megajoules-per-square-foot", "megajoules-per-square-meter",
    "metric-tonnes", "metric-tonnes-per-day", "metric-tonnes-per-hour",
    "metric-tonnes-per-minute", "metric-tonnes-per-second", "micrograms-per-cubic-centimeter",
    "micrograms-per-kilogram", "micrograms-per-liter", "micrograms-per-milliliter", "microgray",
    "microseconds", "microsiemens-per-centimeter", "microsieverts", "microsieverts-per-hour",
    "miles", "milligrams-per-cubic-centimeter", "milligrams-per-gram",
    "milligrams-per-kilogram", "milligrams-per-milliliter", "milligray",
    "milliliters-per-minute", "millimeters-per-year", "million-cubic-feet-per-day",
    "million-cubic-feet-per-minute", "million-standard-cubic-feet-per-day",
    "million-standard-cubic-feet-per-minute", "millions-of-imperial-gallons",
    "millions-of-us-gallons", "millirems", "millirems-per-hour", "millisiemens-per-centimeter",
    "millisiemens-per-meter", "millisieverts", "mils-per-year", "minutes-per-kelvin",
    "mole-percent", "nanograms-per-cubic-centimeter", "nanograms-per-cubic-meter",
    "nanograms-per-kilogram", "nanograms-per-liter", "nanograms-per-milliliter", "nanoseconds",
    "nautical-miles", "newton-seconds", "newtons-per-meter", "ohm-meter-squared-per-meter",
    "ohm-meters", "ounce-force-inches", "particles-per-cubic-foot", "particles-per-cubic-meter",
    "per-billion", "per-day", "per-million", "per-millisecond", "percent-obscuration-per-foot",
    "percent-obscuration-per-meter", "percent-per-day", "percent-per-hour",
    "percent-per-minute", "percent-per-second", "picocuries-per-liter", "picoseconds",
    "pound-force-feet", "pound-force-inches", "pounds-force-per-square-inch-absolute",
    "pounds-force-per-square-inch-gauge", "pounds-mass-per-day", "psi-per-degree-fahrenheit",
    "pulses-per-minute", "reactive-energy-pulse-value", "short-tons", "short-tons-per-day",
    "short-tons-per-hour", "short-tons-per-minute", "short-tons-per-second", "sieverts",
    "site-unit1", "site-unit10", "site-unit2", "site-unit3", "site-unit4", "site-unit5",
    "site-unit6", "site-unit7", "site-unit8", "site-unit9", "specific-gravity",
    "square-meters-per-newton", "standard-cubic-feet-per-day", "teslas",
    "thousand-cubic-feet-per-day", "thousand-standard-cubic-feet-per-day", "tons",
    "tons-per-hour", "us-gallons-per-day", "us-gallons-per-second", "volt-square-hours",
    "volt-squared-hour-pulse-value", "volts-per-kelvin", "volts-per-meter", "volume1",
    "volume10", "volume2", "volume3", "volume4", "volume5", "volume6", "volume7", "volume8",
    "volume9", "volumetric-flow1", "volumetric-flow10", "volumetric-flow2", "volumetric-flow3",
    "volumetric-flow4", "volumetric-flow5", "volumetric-flow6", "volumetric-flow7",
    "volumetric-flow8", "volumetric-flow9", "watt-hours-per-cubic-meter", "webers", "yards",
}  # fmt: skip


def _r(db, raw):
    with db.cursor() as cur:
        out = resolve(cur, raw)
    db.rollback()
    return out


def test_every_spelling_of_a_unit_is_the_same_unit(db):
    for raw in ("°F", "degrees-fahrenheit", "DegreesFahrenheit", "degreesFahrenheit", "degF",
                " °F ", "Fahrenheit"):  # fmt: skip
        assert _r(db, raw)[0] == "°F", raw
    for raw, unit in {
        "kilowatts": "kW", "KW": "kW", "kw": "kW", "kilowatt-hours": "kWh", "KWH": "kWh",
        "cubic-feet-per-minute": "cfm", " cfm": "cfm", "CFM": "cfm", "inches-of-water": "inH₂O",
        "inH2O": "inH₂O", "in wc": "inH₂O", "percent-relative-humidity": "%RH", "percent": "%",
        "us-gallons-per-minute": "gal/min", "gpm": "gal/min", "tons-refrigeration": "tonref",
        "kilovolt-amperes-reactive": "kVAR", "delta-degrees-fahrenheit": "Δ°F", "Δ°F": "Δ°F",
        "parts-per-million": "ppm", "hertz": "Hz", "revolutions-per-minute": "rpm",
        # one unit under the spelling of either BACnet library version (0043)
        "kilohms": "kΩ", "kiloohms": "kΩ", "megohms": "MΩ", "megaohms": "MΩ",
        "watts-per-meter-per-degree-kelvin": "W/mK", "watts-per-meter-per-kelvin": "W/mK",
        "watts-per-square-meter-degree-kelvin": "W/m²K",
        "watts-per-square-meter-per-kelvin": "W/m²K", "degrees-kelvin": "K", "kelvin": "K",
        "delta-degrees-celsius": "Δ°C", "joules-per-second": "W",
    }.items():  # fmt: skip
        assert _r(db, raw)[0] == unit, raw


def test_case_decides_where_it_must_and_nothing_is_guessed(db):
    assert _r(db, "mW")[0] == "mW" and _r(db, "MW")[0] == "MW"  # exact symbols
    assert _r(db, "mw") == (None, "mw")  # milli or mega? unmapped, not guessed
    assert _r(db, "widgets-per-fortnight") == (None, "widgets-per-fortnight")
    for none in ("no-units", "noUnits", "", None, "NONE", "---"):
        assert _r(db, none)[0] is None
    assert _r(db, "no-units") == (None, None) and _r(db, None) == (None, None)
    assert unit_key(" Degrees_Fahrenheit ") == "degreesfahrenheit"


def test_the_list_is_consistent(db):
    with db.cursor() as cur:
        cur.execute("select count(*), count(qudt_iri) from unit")
        total, with_qudt = cur.fetchone()
        assert total >= 170 and with_qudt >= total - 6  # a few have no QUDT unit (Δ°F, pf)
        cur.execute("select key from unit_alias where key <> unit_key(key)")
        assert cur.fetchall() == []  # stored keys are already folded
        cur.execute(
            "select qudt_iri from unit where qudt_iri not like 'http://qudt.org/vocab/unit/%'"
        )
        assert cur.fetchall() == []
    db.rollback()


def test_bacnet_engineering_units_are_covered_or_listed(db):
    basetypes = pytest.importorskip("bacpypes3.basetypes")
    src = inspect.getsource(basetypes.EngineeringUnits)
    numbers = re.findall(r"^\s+[a-zA-Z][A-Za-z0-9]*\s*=\s*(\d+)", src, re.M)
    names = {str(basetypes.EngineeringUnits(int(n))) for n in numbers}
    unmapped = {n for n in names if _r(db, n)[0] is None and n != "no-units"}
    assert unmapped == UNMAPPED_BACNET
    assert len(names) - len(unmapped) >= 191


def test_distech_v2_units_resolve(db):
    """What the Distech driver's client reports for a v2 controller."""
    for symbol in ("°F", "Δ°F", "%", "cfm", "inH₂O", "ppm", "s", "min", "h"):
        assert _r(db, symbol)[0] == symbol


def test_search_finds_a_unit_by_what_was_typed(db):
    first = lambda q: [u.symbol for u in ops.units(db, q).units]  # noqa: E731
    assert first("kW")[0] == "kW" and "kWh" in first("kW")[:4]
    assert first("kilow")[0] in ("kW", "kWh") and "MW" not in first("kilow")
    assert first("fahr")[0] == "°F"
    assert first("gpm")[0] == "gal/min"  # a spelling, not the symbol
    assert first("degF")[0] == "°F"
    assert "cfm" in first("flow") and "L/s" in first("flow")  # by quantity
    assert ops.units(db, "zzzz").units == [] and ops.units(db).total >= 170


@pytest.fixture
def device(db):
    assert ops.register_node(db, "node1", commit=True).ok
    assert ops.add_connection(
        db, "node1", "bacnet", "AHU-1", "bacnet://10.0.0.11/1001", "campus/bldg/AHU-1", commit=True
    ).ok
    return db


def test_learn_stores_the_unit_and_keeps_what_the_source_said(device):
    r = ops.learn(
        device,
        "AHU-1",
        [
            DiscoveredPoint("analogInput,1", "1001", "SA-T", "number", "degrees-fahrenheit"),
            DiscoveredPoint("analogInput,2", "1001", "SA-FLOW", "number", " cfm"),
            DiscoveredPoint("analogInput,3", "1001", "ODD", "number", "smoots"),
            DiscoveredPoint("analogInput,4", "1001", "ODD-2", "number", "Smoots"),
            DiscoveredPoint("binaryValue,1", "1001", "OCC", "bool", "no-units"),
        ],
        commit=True,
    )
    assert r.ok and r.unmapped_units == ["smoots", "Smoots"]
    pts = {p.name: p for p in ops.learned_points(device, "AHU-1").points}
    assert (pts["SA-T"].unit, pts["SA-T"].unit_raw) == ("°F", "degrees-fahrenheit")
    assert (pts["SA-FLOW"].unit, pts["SA-FLOW"].unit_raw) == ("cfm", "cfm")
    assert (pts["ODD"].unit, pts["ODD"].unit_raw) == (None, "smoots")  # unmapped, kept
    assert (pts["OCC"].unit, pts["OCC"].unit_raw) == (None, None)  # no unit: not unmapped
    un = ops.unmapped_units(device).unmapped
    assert [(u.raw.lower(), u.points, u.devices) for u in un] == [("smoots", 2, 1)]


def test_mapping_a_spelling_fixes_every_point_that_says_it(device):
    ops.learn(
        device,
        "AHU-1",
        [
            DiscoveredPoint("analogInput,3", "1001", "ODD", "number", "smoots"),
            DiscoveredPoint("analogInput,4", "1001", "ODD-2", "number", "Smoots"),
        ],
        commit=True,
    )
    site = ops.create(device, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(device, "AHU-1", location=site, connection="AHU-1", commit=True)
    assert len(ops.bind_connection(device, "AHU-1", eq.target.id, commit=True).points) == 2
    assert not ops.map_unit(device, "smoots", "not-a-unit", commit=True).ok
    assert not ops.map_unit(device, "kilowatts", "m", commit=True).ok  # already means kW
    dry = ops.map_unit(device, "smoots", "m")
    assert dry.ok and dry.points == 2 and not dry.committed
    assert ops.unmapped_units(device).unmapped  # the dry run changed nothing
    r = ops.map_unit(device, "smoots", "meter", by="sam", commit=True)  # by any known spelling
    assert r.ok and r.unit == "m" and r.points == 2 and r.model_points == 2
    assert ops.unmapped_units(device).unmapped == []
    with device.cursor() as cur:
        cur.execute("select distinct unit from point")
        assert cur.fetchall() == [("m",)]
    device.rollback()
    # and the next learn knows the spelling
    again = ops.learn(
        device, "AHU-1", [DiscoveredPoint("analogInput,9", "1001", "NEW", "number", "SMOOTS")],
        commit=True,
    )  # fmt: skip
    assert again.unmapped_units == []


def test_a_modbus_point_takes_a_unit_of_the_list_only(db):
    ops.register_node(db, "node1", commit=True)
    ops.add_connection(db, "node1", "modbus", "MTR", "10.0.0.20/1", "c/b/MTR", commit=True)
    bad = ops.set_modbus_point(db, "MTR", "kW", "holding_register", 3059, "float", unit="kilowats")
    assert not bad.ok and "not a unit in the list" in bad.problems[0]
    ok = ops.set_modbus_point(
        db, "MTR", "kW", "holding_register", 3059, "float", unit="KW", commit=True
    )
    assert ok.ok and ok.after["unit"] == "kW"  # stored as the list's symbol
    none = ops.set_modbus_point(db, "MTR", "Flag", "coil", 1, "bool", unit=" ", commit=True)
    assert none.ok and none.after["unit"] is None


def test_migration_0021_maps_the_units_already_stored(monkeypatch):
    """Upgrade path: points learned before 0.7.3 hold whatever the source
    said. The migration resolves what it knows, keeps the rest as unmapped,
    and drops "no units"."""
    import importlib
    import os

    from plenum.db import connect

    migrate_mod = importlib.import_module("plenum.db.migrate")  # the module, not the function

    url = os.environ.get("PLENUM_TEST_DATABASE_URL")
    if not url:
        pytest.skip("PLENUM_TEST_DATABASE_URL not set")
    everything = migrate_mod.available_migrations()
    before = [m for m in everything if m[0] < "0021"]
    conn = connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("drop schema if exists plenum cascade")
        conn.commit()
        monkeypatch.setattr(migrate_mod, "available_migrations", lambda: before)
        migrate_mod.migrate(conn)
        with conn.cursor() as cur:
            cur.execute("set search_path = plenum, public")
        conn.commit()
        assert ops.register_node(conn, "node1", commit=True).ok
        ops.add_connection(
            conn, "node1", "bacnet", "AHU-1", "bacnet://10.0.0.11/1001", "c/b/AHU-1", commit=True
        )
        with conn.cursor() as cur:
            cur.execute("select id from connection")
            cid = cur.fetchone()[0]
            for i, unit in enumerate(["degrees-fahrenheit", " cfm", "smoots", "noUnits", None]):
                cur.execute(
                    "insert into connection_point (connection_id, external_id, name, kind, unit) "
                    "values (%s, %s, %s, 'number', %s)",
                    (cid, f"analogInput,{i}", f"P{i}", unit),
                )
        conn.commit()
        monkeypatch.setattr(migrate_mod, "available_migrations", lambda: everything)
        assert migrate_mod.migrate(conn) == [m[0] for m in everything if m[0] >= "0021"]
        with conn.cursor() as cur:
            cur.execute("select unit, unit_raw from connection_point order by name")
            assert cur.fetchall() == [
                ("°F", "degrees-fahrenheit"),
                ("cfm", "cfm"),
                (None, "smoots"),
                (None, None),
                (None, None),
            ]
    finally:
        conn.close()
