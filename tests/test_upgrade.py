"""0.46.0: `plenum upgrade` (ops/upgrade.py; docs/runbook.md, Upgrading).

A fake release source and a fake command runner: no network, and nothing
is installed into the test's environment."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from plenum.ops import upgrade as up


def _wheel(path: Path, package: str, version: str) -> Path:
    """A wheel with only what the upgrade reads in it: its METADATA."""
    stem = package.replace("-", "_")
    f = path / up.wheel_name(package, version)
    with zipfile.ZipFile(f, "w") as z:
        z.writestr(f"{stem}-{version}.dist-info/METADATA", f"Name: {package}\nVersion: {version}\n")
    return f


def _release(folder: Path, version: str, nodes=True, constraints=True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _wheel(folder, "plenum", version)
    if nodes:
        _wheel(folder, "plenum-node-credentials", version)
        _wheel(folder, "plenum-node-distech", version)
    if constraints:
        (folder / "constraints.txt").write_text("rdflib==7.1.4\n")
    return folder


class FakeGitHub:
    """GitHub's releases API and downloads, from files on disk."""

    def __init__(self, releases: dict[str, Path], latest: str, digests=True):
        self.releases, self.latest, self.digests = releases, latest, digests
        self.asked: list[str] = []

    def __call__(self, url: str):
        self.asked.append(url)
        if url.startswith("https://api.github.com/"):
            which = url.rsplit("/releases/", 1)[1]
            v = self.latest if which == "latest" else which.removeprefix("tags/v")
            if v not in self.releases:
                raise _http_error(url, 404)
            assets = []
            for f in sorted(self.releases[v].iterdir()):
                a = {"name": f.name, "browser_download_url": f"https://dl.example/{v}/{f.name}"}
                if self.digests:
                    a["digest"] = "sha256:" + hashlib.sha256(f.read_bytes()).hexdigest()
                assets.append(a)
            body = {"tag_name": f"v{v}", "assets": assets, "html_url": f"https://gh/v{v}"}
            return io.BytesIO(json.dumps(body).encode())
        v, name = url.removeprefix("https://dl.example/").split("/", 1)
        return io.BytesIO((self.releases[v] / name).read_bytes())


def _http_error(url, code):
    import urllib.error

    return urllib.error.HTTPError(url, code, "Not Found", {}, None)


class FakeRunner:
    """Answers each command as a host would, and records them."""

    def __init__(self, installs="0.46.0", units=("plenum-web",), may_restart=True, fail=()):
        self.ran: list[list[str]] = []
        self.installs, self.units, self.may_restart, self.fail = installs, units, may_restart, fail

    def __call__(self, cmd):
        self.ran.append(cmd)
        text = " ".join(cmd)
        for f in self.fail:
            if f in text:
                return 1, f"ERROR: {f} went wrong"
        if cmd[:2] == ["systemctl", "cat"]:
            unit = cmd[-1].removesuffix(".service")
            return (0, "") if unit in self.units else (1, f"No files found for {unit}")
        if "restart" in cmd:
            return (0, "") if self.may_restart else (1, "sudo: a password is required")
        if "importlib.metadata" in text:
            return 0, self.installs + "\n"
        if text.endswith("migrate"):
            return 0, "applied: nothing (up to date)\n"
        return 0, ""

    def did(self, word):
        return [c for c in self.ran if word in " ".join(c)]


def _host(tmp_path, version="0.45.4", nodes=(), **kw):
    kw.setdefault("extras", ["brick", "bacnet"])
    return up.Host(
        python="/opt/plenum/venv/bin/python",
        prefix="/opt/plenum/venv",
        version=version,
        node_envs=list(nodes),
        **kw,
    )


def _node(owner_writable=True, plenum_env=False):
    if plenum_env:
        return up.NodeEnv(
            "/opt/plenum/venv",
            "/opt/plenum/venv/bin/python",
            {"plenum-node-distech": "0.45.4"},
            True,
            True,
        )
    return up.NodeEnv(
        "/home/volttron/venv",
        "/home/volttron/venv/bin/python",
        {"plenum-node-credentials": "0.45.4", "plenum-node-distech": "0.45.4"},
        False,
        owner_writable,
        "volttron",
    )


@pytest.fixture
def gh(tmp_path):
    rel = {v: _release(tmp_path / "releases" / v, v) for v in ("0.45.3", "0.45.4", "0.46.0")}
    return FakeGitHub(rel, latest="0.46.0")


def _go(tmp_path, gh=None, runner=None, host=None, **kw):
    lines: list[str] = []
    r = up.upgrade(
        source=up.GitHub("https://github.com/example/plenum", opener=gh) if gh else None,
        runner=runner or FakeRunner(),
        host=host or _host(tmp_path),
        say=lines.append,
        folder=tmp_path / "work",
        **kw,
    )
    return r, lines


def test_versions_compare_as_releases_do():
    k = up.version_key
    assert k("0.46.0") > k("0.45.10") > k("0.45.4") > k("0.45.3")
    assert k("0.46.0") > k("0.46.0rc1") > k("0.46.0b2") > k("0.46.0a1") > k("0.45.4")
    assert k("v0.46.0") == k("0.46.0") == k("0.46")
    with pytest.raises(ValueError):
        k("latest")


def test_the_latest_release_installed_migrated_and_restarted(tmp_path, gh):
    run = FakeRunner()
    r, lines = _go(tmp_path, gh, run, commit=True)
    assert r.ok and r.committed and (r.installed, r.version) == ("0.45.4", "0.46.0"), r.problems
    assert "the latest" in r.source and gh.asked[0].endswith("/releases/latest")
    assert [(s.name, s.state) for s in r.steps] == [
        ("find the release", "done"),
        ("download the files", "done"),
        ("install Plenum", "done"),
        ("update the database", "done"),
        ("restart the web app", "done"),
    ]
    assert "sha256 the release publishes" in r.steps[1].said
    (pip,) = run.did("pip install")
    # the extras installed now are kept, and the release's constraints file is used
    assert pip[-1].endswith("plenum-0.46.0-py3-none-any.whl[brick,bacnet]")
    assert pip[pip.index("-c") + 1].endswith("constraints.txt")
    # migrate is a new process of the new code, after pip
    (migrate,) = run.did("migrate")
    assert (
        run.ran.index(migrate) > run.ran.index(pip) and migrate[0] == "/opt/plenum/venv/bin/python"
    )
    assert "from plenum.cli import main" in " ".join(migrate)
    assert run.did("restart plenum-web") and r.by_hand == []
    assert any("restart the web app: plenum-web restarted" in ln for ln in lines)
    assert not (tmp_path / "work").exists()  # the files are gone once all is done


def test_a_named_version(tmp_path, gh):
    run = FakeRunner(installs="0.45.4")
    r, _ = _go(tmp_path, gh, run, version="0.45.4", host=_host(tmp_path, "0.45.3"), commit=True)
    assert r.ok and r.version == "0.45.4" and gh.asked[0].endswith("/releases/tags/v0.45.4")
    r, _ = _go(tmp_path, gh, version="0.47.0")
    assert not r.ok and "there is no release 0.47.0" in r.problems[0]


def test_from_a_folder_with_no_network(tmp_path):
    folder = _release(tmp_path / "copied", "0.46.0", nodes=False)
    run = FakeRunner()
    r, _ = _go(tmp_path, runner=run, from_dir=folder, commit=True)
    assert r.ok and r.committed and r.source == f"the files in {folder}", r.problems
    assert r.steps[1].name == "check the files" and "sha256" not in r.steps[1].said
    (pip,) = run.did("pip install")
    assert pip[pip.index("--find-links") + 1] == str(folder)  # library wheels copied beside
    assert pip[-1] == f"{folder}/plenum-0.46.0-py3-none-any.whl[brick,bacnet]"
    assert (folder / "plenum-0.46.0-py3-none-any.whl").exists()  # left where they were
    # the newest in the folder, unless one is named
    _release(folder, "0.45.9", nodes=False)
    assert _go(tmp_path, from_dir=folder)[0].version == "0.46.0"
    r, _ = _go(tmp_path, from_dir=folder, version="0.45.8")
    assert "holds no Plenum 0.45.8, only 0.45.9, 0.46.0" in r.problems[0]


def test_a_missing_or_wrong_file_stops_it_before_anything_changes(tmp_path, gh):
    folder = _release(tmp_path / "copied", "0.46.0", nodes=False, constraints=False)
    run = FakeRunner()
    r, _ = _go(tmp_path, runner=run, from_dir=folder, commit=True)
    assert not r.ok and "has no constraints.txt" in r.problems[0]
    assert run.ran == []
    # a wheel whose name says one version and holds another
    folder = tmp_path / "odd"
    folder.mkdir()
    (folder / "constraints.txt").write_text("x==1\n")
    _wheel(folder, "plenum", "0.45.9").rename(folder / up.wheel_name("plenum", "0.46.0"))
    r, _ = _go(tmp_path, runner=run, from_dir=folder, commit=True)
    assert "holds version 0.45.9, not 0.46.0" in r.problems[0] and run.ran == []
    assert [s.state for s in r.steps[2:]] == ["not done"] * 3
    # a download that is not the file the release published: the API gives the digest of
    # the file as published, and the download is another
    body = gh(up.API.format(repo="example/plenum", which="latest")).read()
    (gh.releases["0.46.0"] / "constraints.txt").write_text("changed after\n")

    def opener(url):
        return io.BytesIO(body) if url.startswith("https://api.github.com/") else gh(url)

    r, _ = _go(tmp_path, opener, FakeRunner(), commit=True)
    assert not r.ok and "its sha256 differs" in r.problems[0]


def test_the_dry_run_changes_nothing(tmp_path, gh):
    run = FakeRunner(units=("plenum-web", "plenum-node-sync"))
    r, lines = _go(tmp_path, gh, run, host=_host(tmp_path, nodes=[_node()]))
    assert r.ok and not r.committed
    assert [s.state for s in r.steps[1:]] == ["would do"] * 6
    # it asks only whether the services are there; it downloads, installs and restarts nothing
    assert all(c[:2] == ["systemctl", "cat"] for c in run.ran)
    assert gh.asked == ["https://api.github.com/repos/example/plenum/releases/latest"]
    assert not (tmp_path / "work").exists()
    assert "dry run: nothing was downloaded or changed. --commit does it" in r.notes
    assert any("install Plenum: 0.46.0 into /opt/plenum/venv" in ln for ln in lines)
    install = next(s for s in r.steps if s.name == "install Plenum")
    assert "-c" in install.command and "[brick,bacnet]" in install.command


def test_node_packages_on_this_host_are_upgraded_too(tmp_path, gh):
    run = FakeRunner(units=("plenum-web", "plenum-node-sync"))
    host = _host(tmp_path, nodes=[_node(plenum_env=True), _node()])
    r, _ = _go(tmp_path, gh, run, host=host, commit=True)
    assert r.ok and r.committed, r.problems
    assert [s.name for s in r.steps] == [
        "find the release",
        "download the files",
        "install Plenum",
        "update the database",
        "update the node packages in Plenum's own venv",  # before the restart that takes it up
        "restart the web app",
        "update the node packages in /home/volttron/venv",
        "restart plenum-node-sync",
    ]
    assert all(s.state == "done" for s in r.steps)
    mine, node = run.did("--no-deps")
    assert mine[0] == "/opt/plenum/venv/bin/python" and mine[-1].endswith(
        "plenum_node_distech-0.46.0-py3-none-any.whl"
    )
    assert node[0] == "/home/volttron/venv/bin/python" and [Path(x).name for x in node[-2:]] == [
        "plenum_node_credentials-0.46.0-py3-none-any.whl",
        "plenum_node_distech-0.46.0-py3-none-any.whl",
    ]
    assert run.did("restart plenum-node-sync")
    assert any("stop the BACnet proxy, start the driver" in n for n in r.notes)


def test_no_node_package_here_is_said(tmp_path, gh):
    run = FakeRunner()
    r, _ = _go(tmp_path, gh, run)
    assert not any("node" in s.name for s in r.steps)
    assert any("no node package is installed on this host" in n for n in r.notes)
    # and the node wheels are not asked for: a release without them is fine
    for f in gh.releases["0.46.0"].glob("plenum_node_*"):
        f.unlink()
    assert _go(tmp_path, gh, run, commit=True)[0].ok


def test_a_node_venv_of_another_user_is_left_as_a_command(tmp_path, gh):
    run = FakeRunner(units=("plenum-web", "plenum-node-sync"))
    host = _host(tmp_path, nodes=[_node(owner_writable=False)])
    r, _ = _go(tmp_path, gh, run, host=host, commit=True)
    assert r.ok and r.committed
    assert r.by_hand[0].startswith("sudo -u volttron /home/volttron/venv/bin/python -m pip")
    assert r.by_hand[1] == "sudo systemctl restart plenum-node-sync"
    assert not run.did("--no-deps")
    assert (tmp_path / "work").exists() and r.folder == str(tmp_path / "work")


def test_a_restart_it_may_not_do_is_given_as_a_command(tmp_path, gh):
    run = FakeRunner(may_restart=False)
    r, _ = _go(tmp_path, gh, run, commit=True)
    assert r.ok and r.committed
    web = r.steps[-1]
    assert (web.name, web.state) == ("restart the web app", "by hand")
    assert "may not restart plenum-web without a password" in web.said
    assert r.by_hand == ["sudo systemctl restart plenum-web"]
    assert run.did("sudo -n systemctl restart plenum-web")  # it asked without a prompt
    # no such service, no systemd, or asked not to: said, with the command
    r, _ = _go(tmp_path, gh, FakeRunner(units=()), commit=True)
    assert "there is no service plenum-web here" in r.steps[-1].said
    r, _ = _go(tmp_path, gh, FakeRunner(), host=_host(tmp_path, systemd=False), commit=True)
    assert "this host has no systemd" in r.steps[-1].said
    run = FakeRunner()
    r, _ = _go(tmp_path, gh, run, commit=True, restart=False)
    assert r.by_hand == ["sudo systemctl restart plenum-web"] and not run.did("systemctl restart")
    # as root, no sudo
    run = FakeRunner()
    _go(tmp_path, gh, run, host=_host(tmp_path, root=True), commit=True)
    assert run.did("systemctl restart")[0] == ["systemctl", "restart", "plenum-web"]


def test_it_stops_at_the_first_failure_and_says_what_was_not_done(tmp_path, gh):
    run = FakeRunner(fail=("migrate",))
    r, _ = _go(tmp_path, gh, run, commit=True)
    assert not r.ok and not r.committed
    assert [(s.name, s.state) for s in r.steps[2:]] == [
        ("install Plenum", "done"),
        ("update the database", "failed"),
        ("restart the web app", "not done"),
    ]
    assert "migrate went wrong" in r.steps[3].said
    assert "do not restart it before plenum migrate works" in r.problems[0]
    assert not run.did("systemctl restart")
    run = FakeRunner(fail=("pip install",))
    r, _ = _go(tmp_path, gh, run, commit=True)
    assert r.steps[2].state == "failed" and not run.did("migrate")
    # pip ended, yet the version is not the one asked for
    r, _ = _go(tmp_path, gh, FakeRunner(installs="0.45.4"), commit=True)
    assert "the Plenum installed is not 0.46.0" in r.problems[0]


def test_going_back_is_refused_unless_forced(tmp_path, gh):
    run = FakeRunner()
    r, _ = _go(tmp_path, gh, run, version="0.45.3", commit=True)
    assert not r.ok and "older than the Plenum installed (0.45.4)" in r.problems[0]
    assert run.ran == []
    r, _ = _go(
        tmp_path, gh, FakeRunner(installs="0.45.3"), version="0.45.3", force=True, commit=True
    )
    assert r.ok and r.committed and "(forced)" in r.steps[0].said
    # the same release: nothing to do
    r, _ = _go(tmp_path, gh, run, host=_host(tmp_path, "0.46.0"), commit=True)
    assert r.ok and not r.committed and "is installed already" in r.notes[0]


def test_what_it_refuses_before_it_starts(tmp_path, gh):
    run = FakeRunner()
    r, _ = _go(tmp_path, gh, run, host=_host(tmp_path, in_container=True))
    assert "docker compose pull && docker compose up -d" in r.problems[0] and gh.asked == []
    r, _ = _go(tmp_path, gh, run, host=_host(tmp_path, editable=True))
    assert "source folder" in r.problems[0]
    r, _ = _go(tmp_path, gh, run, host=_host(tmp_path, database=False))
    assert "set -a; . /opt/plenum/plenum.env; set +a" in r.problems[0]
    r, _ = _go(tmp_path, gh, run, host=_host(tmp_path, writable=False), commit=True)
    assert "run plenum upgrade as the user that owns it" in r.problems[0]
    assert run.ran == []


def test_github_out_of_reach_points_to_from(tmp_path):
    def offline(url):
        raise OSError("Network is unreachable")

    r, _ = _go(tmp_path, offline)
    assert "plenum upgrade --from FOLDER" in r.problems[0]


def test_the_repository_and_extras_are_read_from_the_install():
    assert up.repository() == "https://github.com/plenum-project/plenum"
    from importlib import metadata

    extras = up.installed_extras(metadata.distribution("plenum"))
    assert "dev" not in extras and "mqtt" not in extras  # dev is never carried; mqtt is empty
    assert "brick" in extras  # brickschema is installed where the tests run


def test_the_command_line_prints_each_step(tmp_path, gh, monkeypatch, capsys):
    from plenum import cli

    calls = {}

    def fake(**kw):
        calls.update(kw)
        kw["say"]("  done      find the release: x")
        return up.UpgradeResult(installed="0.45.4", version="0.46.0", committed=True,
                                by_hand=["sudo systemctl restart plenum-web"])  # fmt: skip

    monkeypatch.setattr(up, "upgrade", fake)
    assert cli.main(["upgrade", "0.46.0", "--commit", "--no-restart"]) == 2
    out = capsys.readouterr().out
    assert "find the release: x" in out and "To do by hand:" in out
    assert calls["version"] == "0.46.0" and calls["commit"] and not calls["restart"]
    assert calls["web_service"] == "plenum-web"
    assert cli.main(["upgrade"]) == 2  # the fake says committed; the dry run is the default
    assert calls["commit"] is False


def test_a_node_venv_it_may_not_read_does_not_stop_the_upgrade(tmp_path, gh, monkeypatch):
    # /home/volttron is its user's alone on many hosts (0.46.0 crashed there)
    real = up.os.scandir

    def scandir(path):
        if str(path).startswith("/home/volttron"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(up.os, "scandir", scandir)
    monkeypatch.setattr(up, "_owner", lambda p: "volttron" if "volttron" in str(p) else "root")
    found = up.probe()
    assert found.closed == [up.ClosedEnv("/home/volttron/venv", "volttron", False)]

    host = _host(tmp_path, systemd=True)
    host.closed = found.closed
    run = FakeRunner(units=("plenum-web", "plenum-node-sync"))
    r, lines = _go(tmp_path, gh, run, host, commit=True)
    assert r.ok and r.committed, r.problems
    look, creds, distech, restart = r.by_hand
    pip = "sudo -u volttron /home/volttron/venv/bin/python -m pip"
    assert look == f"{pip} list | grep plenum-node"
    assert creds.startswith(f"{pip} install") and "plenum_node_credentials-0.46.0" in creds
    assert "plenum_node_distech-0.46.0" in distech
    assert restart == "sudo systemctl restart plenum-node-sync"
    # the wheels are where the other user can read them
    wheel = Path(creds.split()[-1])
    assert wheel.is_file() and wheel.stat().st_mode & 0o004
    assert wheel.parent.stat().st_mode & 0o005 == 0o005
    assert not run.did("--no-deps")  # nothing was tried in it

    # the dry run says the same, and a host that runs no node is not bothered
    dry, _ = _go(tmp_path, gh, run, host)
    assert dry.ok and len(dry.by_hand) == 4
    quiet, _ = _go(tmp_path, gh, FakeRunner(), host)
    assert quiet.ok and quiet.by_hand == []
