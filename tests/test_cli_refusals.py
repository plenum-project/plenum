"""A refused write says so on the CLI, and never prints the success line."""

from __future__ import annotations

import io

import pytest

from plenum import cli
from tests.conftest import TEST_URL


def _run(monkeypatch, capsys, argv, stdin=""):
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = cli.main(["--database-url", TEST_URL, *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_a_short_password_is_refused_not_reported_as_added(db, monkeypatch, capsys):
    code, out, err = _run(monkeypatch, capsys, ["user", "add", "sam", "--role", "admin"], "short\n")
    assert code == 1
    assert "added" not in out and "refused" in err and "at least 12" in err
    code, out, _ = _run(monkeypatch, capsys, ["user", "list"])
    assert "sam" not in out


def test_a_good_password_is_reported_as_added(db, monkeypatch, capsys):
    code, out, err = _run(
        monkeypatch, capsys, ["user", "add", "sam", "--role", "admin"], "a long enough one\n"
    )
    assert code == 0 and "added as admin" in out and "refused" not in err


def test_the_interactive_prompt_stops_before_asking_twice(monkeypatch):
    asked = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda p: asked.append(p) or "short")
    with pytest.raises(SystemExit, match="at least 12"):
        cli._new_password("password for sam: ")
    assert asked == ["password for sam: "]


def test_a_missing_extra_is_named_not_a_traceback(monkeypatch, capsys):
    """`plenum brick-load` on an install without the brick extra: say which
    extra, and how to install it."""

    def no_brick(args):
        raise ModuleNotFoundError("No module named 'brickschema'", name="brickschema")

    monkeypatch.setattr(cli, "cmd_brick_load", no_brick)
    assert cli.main(["brick-load"]) == 2
    err = capsys.readouterr().err
    assert "'brick' extra" in err and "[brick]" in err


def test_an_unknown_missing_module_still_raises(monkeypatch):
    def broken(args):
        raise ModuleNotFoundError("No module named 'nope'", name="nope")

    monkeypatch.setattr(cli, "cmd_brick_load", broken)
    with pytest.raises(ModuleNotFoundError):
        cli.main(["brick-load"])


def test_a_load_with_an_unmatched_row_says_what_it_loaded_not_refused(db, monkeypatch, capsys):
    """0.26.0: the rows that matched are written, so the line must say so."""
    from pathlib import Path

    ex = Path(__file__).resolve().parents[1] / "examples"
    maps = ex / "mappings"
    for file, mapping in (
        ("archibus-buildings-sample.csv", "archibus-buildings.toml"),
        ("archibus-rooms-sample.csv", "archibus-rooms.toml"),
    ):
        code, _, _ = _run(
            monkeypatch,
            capsys,
            ["load-locations", str(ex / file), "--mapping", str(maps / mapping)],
        )
        assert code in (0, 1)  # 1: loaded, with warnings
    code, out, err = _run(
        monkeypatch,
        capsys,
        [
            "load-attributes",
            str(ex / "ceiling-heights-sample.csv"),
            "--mapping",
            str(maps / "ceiling-heights.toml"),
        ],
    )
    assert code == 0 and "matched 3 of 5 rows" in out and "refused" not in err
    assert "unmatched: ceiling-heights-sample.csv:6" in err
