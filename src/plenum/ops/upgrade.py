"""`plenum upgrade`: a host's install brought to a release in one command
(0.46.0; docs/runbook.md, Upgrading).

The steps it does are the ones the runbook gives by hand, in that order:

1. find the release: the latest on the repository's GitHub releases, one
   named, or the files an operator copied into a folder (`--from`), for a
   host that cannot reach GitHub;
2. download the Plenum wheel and `constraints.txt` (and the two node wheels
   when a node package is installed on this host), and check them: each
   file's name and the version inside each wheel, and its sha256 where the
   release publishes one (GitHub gives each asset's digest);
3. install the Plenum wheel into the environment that runs this command,
   with the constraints file, keeping the extras that are installed now;
4. `plenum migrate`, in a new process, so that it is the new code that
   runs. It also works out again what Plenum takes from Brick when the
   release needs it (`brick.load.refresh`);
5. restart the web app's service (`plenum-web`);
6. where a node package is installed on this host (in Plenum's own
   environment, or a node's venv such as `/home/volttron/venv`), install
   its new wheel there and restart `plenum-node-sync`.

It is a dry run unless `commit`: the dry run finds the release and says
what each step would do, and downloads and changes nothing. It stops at the
first step that fails, saying what was done and what was not, with the
command for each step left. A step it may not do here (a service it cannot
restart without a password, a node venv another user owns) is not done and
is given as a command to run by hand. It refuses an older release unless
forced, and in a container it says how a container is upgraded instead.

Nothing here imports the rest of Plenum, so that it can be run by an
environment whose Plenum is older (tests/test_upgrade.py; the check in the
release notes of 0.46.0 ran it so against the 0.45.3 wheel).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol

REPOSITORY = "https://github.com/plenum-project/plenum"
API = "https://api.github.com/repos/{repo}/releases/{which}"
WEB_SERVICE = "plenum-web"
NODE_SERVICE = "plenum-node-sync"
# where the runbook (8.2) puts a node's venv, owned by the volttron user
NODE_VENVS = ("/home/volttron/venv",)
NODE_PACKAGES = ("plenum-node-credentials", "plenum-node-distech")
CONSTRAINTS = "constraints.txt"
# extras never carried to a host's install
_NOT_CARRIED = {"dev"}
ENV = "set -a; . /opt/plenum/plenum.env; set +a"


def wheel_name(package: str, version: str) -> str:
    """The file a release attaches for a package: `plenum-0.46.0-py3-none-any.whl`."""
    return f"{package.replace('-', '_')}-{version}-py3-none-any.whl"


# --- versions -----------------------------------------------------------------


_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?$")


def version_key(v: str) -> tuple:
    """A version as something to compare: 0.46.0 > 0.46.0rc1 > 0.45.10 > 0.45.4.
    Raises ValueError for one it cannot read."""
    m = _VERSION.match(v.strip())
    if not m:
        raise ValueError(f"{v!r} is not a version (it reads like 0.46.0)")
    nums = [int(x) for x in m.group(1).split(".")]
    nums += [0] * (4 - len(nums))
    pre = {"a": 0, "b": 1, "rc": 2}.get(m.group(2) or "", 3)
    return (*nums, pre, int(m.group(3) or 0))


# --- where a release comes from ----------------------------------------------------


@dataclass
class Asset:
    name: str
    url: str | None = None  # where to download it
    path: Path | None = None  # where it already is (`--from`)
    sha256: str | None = None  # as the release publishes it


@dataclass
class Release:
    version: str
    assets: dict[str, Asset]
    where: str  # in words: "the latest release on GitHub", "the files in /tmp/x"
    page: str | None = None


class Source(Protocol):
    def find(self, version: str | None) -> Release: ...

    def fetch(self, asset: Asset, folder: Path) -> Path: ...


class UpgradeError(RuntimeError):
    """A step that cannot be done; the message says why in words."""


def repository() -> str:
    """The repository's address, from the installed package's metadata."""
    try:
        for line in metadata.metadata("plenum").get_all("Project-URL") or []:
            label, _, url = line.partition(",")
            if label.strip().lower() in ("homepage", "repository", "source"):
                url = url.strip().rstrip("/")
                if url.startswith("https://github.com/"):
                    return url
    except metadata.PackageNotFoundError:
        pass
    return REPOSITORY


def _open(url: str, timeout: float = 60):
    """urllib honours HTTPS_PROXY (and NO_PROXY) from the environment."""
    req = urllib.request.Request(  # noqa: S310 - an https address
        url, headers={"User-Agent": "plenum-upgrade", "Accept": "application/vnd.github+json"}
    )
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - an https address


class GitHub:
    """A release on the repository's GitHub releases page."""

    def __init__(self, repo: str | None = None, opener: Callable[[str], Any] = _open):
        self.repo = (repo or repository()).removeprefix("https://github.com/").strip("/")
        self.opener = opener

    def find(self, version: str | None) -> Release:
        which = f"tags/v{version.lstrip('v')}" if version else "latest"
        url = API.format(repo=self.repo, which=which)
        try:
            with self.opener(url) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except OSError as exc:
            code = getattr(exc, "code", None)
            if code == 404:
                raise UpgradeError(
                    f"there is no release {version} on github.com/{self.repo}"
                    if version
                    else f"github.com/{self.repo} has no release yet"
                ) from exc
            reason = getattr(exc, "reason", None) or exc
            raise UpgradeError(
                f"GitHub could not be reached ({reason}). On a host that cannot reach it, "
                "download the release's files on another machine, copy them into one folder "
                "here and run `plenum upgrade --from FOLDER`"
            ) from exc
        tag = str(body.get("tag_name") or "")
        assets = {}
        for a in body.get("assets") or []:
            digest = str(a.get("digest") or "")
            assets[a["name"]] = Asset(
                a["name"],
                url=a.get("browser_download_url"),
                sha256=digest.removeprefix("sha256:") if digest.startswith("sha256:") else None,
            )
        return Release(
            tag.lstrip("v"),
            assets,
            f"release {tag} on github.com/{self.repo}" + ("" if version else " (the latest)"),
            body.get("html_url"),
        )

    def fetch(self, asset: Asset, folder: Path) -> Path:
        out = folder / asset.name
        try:
            with self.opener(asset.url or "") as resp, out.open("wb") as f:
                shutil.copyfileobj(resp, f)
        except OSError as exc:
            reason = getattr(exc, "reason", None) or exc
            raise UpgradeError(f"{asset.name} could not be downloaded ({reason})") from exc
        return out


class Folder:
    """A release's files copied into one folder (`plenum upgrade --from`)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def find(self, version: str | None) -> Release:
        if not self.path.is_dir():
            raise UpgradeError(f"{self.path} is not a folder")
        found = {}
        for f in self.path.iterdir():
            m = re.fullmatch(r"plenum-(.+)-py3-none-any\.whl", f.name)
            if m:
                found[m.group(1)] = f
        if not found:
            raise UpgradeError(
                f"there is no Plenum wheel in {self.path} (plenum-X.Y.Z-py3-none-any.whl)"
            )
        if version:
            version = version.lstrip("v")
            if version not in found:
                raise UpgradeError(
                    f"{self.path} holds no Plenum {version}, only {', '.join(sorted(found))}"
                )
        else:
            version = max(found, key=version_key)
        assets = {f.name: Asset(f.name, path=f) for f in self.path.iterdir() if f.is_file()}
        return Release(version, assets, f"the files in {self.path}")

    def fetch(self, asset: Asset, folder: Path) -> Path:
        if asset.path is None:
            raise UpgradeError(f"{asset.name} is not in {self.path}")
        return asset.path


# --- this host -------------------------------------------------------------------


@dataclass
class NodeEnv:
    """An environment on this host with a node package installed."""

    prefix: str
    python: str
    packages: dict[str, str]  # package -> version installed
    plenum_env: bool  # the environment Plenum runs in
    writable: bool
    owner: str | None = None


@dataclass
class ClosedEnv:
    """A node's venv this user may not read. It may hold node packages."""

    prefix: str
    owner: str | None = None
    named: bool = False  # an operator named it, so it is there


@dataclass
class Host:
    python: str
    prefix: str
    version: str | None  # Plenum's, installed
    extras: list[str] = field(default_factory=list)
    editable: bool = False
    writable: bool = True
    in_container: bool = False
    database: bool = True  # PLENUM_DATABASE_URL is set (or given)
    systemd: bool = True
    root: bool = False
    node_envs: list[NodeEnv] = field(default_factory=list)
    # a node's venv this user may not look into: what is in it is not known
    closed: list[ClosedEnv] = field(default_factory=list)


def _owner(path: Path) -> str | None:
    try:
        import pwd

        return pwd.getpwuid(path.stat().st_uid).pw_name
    except (ImportError, KeyError, OSError):
        return None


def installed_extras(dist: metadata.Distribution) -> list[str]:
    """The extras whose libraries are all installed now, so that the new wheel
    is installed with them and they move to the versions it was tested with."""
    need: dict[str, list[str]] = {}
    for req in dist.requires or []:
        m = re.search(r"""extra\s*==\s*["']([^"']+)["']""", req)
        if not m:
            continue
        name = re.match(r"[A-Za-z0-9._-]+", req)
        if name:
            need.setdefault(m.group(1), []).append(name.group(0))
    out = []
    for extra, names in sorted(need.items()):
        if extra in _NOT_CARRIED:
            continue
        try:
            for n in names:
                metadata.distribution(n)
        except metadata.PackageNotFoundError:
            continue
        out.append(extra)
    return out


def _site(prefix: Path) -> Path | None:
    """A venv's site-packages; None when there is none. Raises PermissionError
    for a venv this user may not look into: that is not "nothing there"."""
    try:
        with os.scandir(prefix / "lib") as found:
            names = sorted(e.name for e in found if e.name.startswith("python3"))
        for name in names:
            site = prefix / "lib" / name / "site-packages"
            with os.scandir(site):
                return site
    except (FileNotFoundError, NotADirectoryError):
        pass
    return None


def _closed_owner(prefix: Path) -> str | None:
    """Whose a venv is that cannot be read: its own owner, or the owner of the
    folder that closes it off."""
    for p in (prefix, *prefix.parents):
        owner = _owner(p)
        if owner:
            return owner if owner != "root" else None
    return None


def _node_packages(site: Path) -> dict[str, str]:
    got = {}
    for package in NODE_PACKAGES:
        stem = package.replace("-", "_")
        for d in site.glob(f"{stem}-*.dist-info"):
            got[package] = d.name[len(stem) + 1 : -len(".dist-info")]
    return got


def probe(node_venvs: list[str] | None = None, database_url: str | None = None) -> Host:
    """This host as it is: the environment running this command and the node
    venvs named (or the runbook's, where it exists)."""
    try:
        dist = metadata.distribution("plenum")
        version, extras = dist.version, installed_extras(dist)
        direct = dist.read_text("direct_url.json") or "{}"
        editable = bool(json.loads(direct).get("dir_info", {}).get("editable"))
    except metadata.PackageNotFoundError:
        version, extras, editable = None, [], False
    purelib = Path(sysconfig.get_paths()["purelib"])
    host = Host(
        python=sys.executable,
        prefix=sys.prefix,
        version=version,
        extras=extras,
        editable=editable,
        writable=os.access(purelib, os.W_OK),
        in_container=Path("/.dockerenv").exists() or Path("/run/.containerenv").exists(),
        database=bool(database_url or os.environ.get("PLENUM_DATABASE_URL")),
        systemd=bool(shutil.which("systemctl")) and Path("/run/systemd/system").is_dir(),
        root=hasattr(os, "geteuid") and os.geteuid() == 0,
    )
    mine = _node_packages(purelib)
    if mine:
        host.node_envs.append(NodeEnv(sys.prefix, sys.executable, mine, True, host.writable))
    named = node_venvs if node_venvs is not None else list(NODE_VENVS)
    for v in named:
        prefix = Path(v)
        if os.path.realpath(prefix) == os.path.realpath(sys.prefix):
            continue
        try:
            site = _site(prefix)
        except PermissionError:
            host.closed.append(ClosedEnv(str(prefix), _closed_owner(prefix), bool(node_venvs)))
            continue
        if site is None:
            if node_venvs:  # one named that is not there is said, not passed over
                raise UpgradeError(f"{prefix} is not a Python venv")
            continue
        got = _node_packages(site)
        if got:
            host.node_envs.append(
                NodeEnv(
                    str(prefix),
                    str(prefix / "bin" / "python"),
                    got,
                    False,
                    os.access(site, os.W_OK),
                    _owner(site),
                )
            )
    return host


# --- running a command ------------------------------------------------------------

Runner = Callable[[list[str]], tuple[int, str]]


def run_command(cmd: list[str]) -> tuple[int, str]:
    """Run a command -> (its exit code, what it printed, both streams)."""
    try:
        p = subprocess.run(  # noqa: S603 - fixed commands, no shell
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False
        )
    except OSError as exc:
        return 127, str(exc)
    return p.returncode, p.stdout or ""


def _q(cmd: list[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)


def _last_lines(text: str, n: int = 6) -> str:
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    return "\n".join("      " + ln for ln in lines[-n:])


# --- the upgrade -------------------------------------------------------------------


@dataclass
class Step:
    name: str
    state: str  # done | would do | failed | not done | by hand | skipped
    said: str = ""
    command: str | None = None  # the command, for one to run by hand


@dataclass
class UpgradeResult:
    action: str = "upgrade"
    installed: str | None = None  # the version before
    version: str | None = None  # the release
    source: str | None = None
    committed: bool = False
    steps: list[Step] = field(default_factory=list)
    by_hand: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    folder: str | None = None  # where the files are, when some are left to install by hand

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        out = dataclasses.asdict(self)
        out["ok"] = self.ok
        return out


STATE_WORDS = {
    "done": "done",
    "would do": "would do",
    "failed": "FAILED",
    "not done": "not done",
    "by hand": "by hand",
    "skipped": "skipped",
}


def upgrade(
    version: str | None = None,
    from_dir: str | Path | None = None,
    commit: bool = False,
    force: bool = False,
    restart: bool = True,
    web_service: str = WEB_SERVICE,
    node_service: str = NODE_SERVICE,
    node_venvs: list[str] | None = None,
    database_url: str | None = None,
    source: Source | None = None,
    runner: Runner = run_command,
    host: Host | None = None,
    say: Callable[[str], None] = lambda _line: None,
    folder: str | Path | None = None,
) -> UpgradeResult:
    """Bring this host's install to a release. A dry run unless `commit`.
    `say` is given each step's line as it ends, for a person watching."""
    r = UpgradeResult()

    def step(name: str, state: str, said: str = "", command: str | None = None) -> Step:
        s = Step(name, state, said, command)
        r.steps.append(s)
        if state == "by hand" and command:
            r.by_hand.append(command)
        say(f"  {STATE_WORDS[state]:<9} {name}" + (f": {said}" if said else ""))
        return s

    def stop(why: str) -> UpgradeResult:
        r.problems.append(why)
        return r

    try:
        h = host or probe(node_venvs, database_url)
    except UpgradeError as exc:
        return stop(str(exc))
    r.installed = h.version
    if h.in_container:
        return stop(
            "Plenum runs in a container here. A container is upgraded from the folder that "
            "holds compose.yaml, on the computer that runs Docker: "
            "`docker compose pull && docker compose up -d`"
        )
    if h.version is None:
        return stop(f"Plenum is not installed in {h.prefix}: run this with that venv's plenum")
    if h.editable:
        return stop(
            "this Plenum runs from a source folder (an editable install): update it there, "
            "with git pull and pip install -e ., not with plenum upgrade"
        )
    if not h.database:
        return stop(
            "PLENUM_DATABASE_URL is not set, and the upgrade runs `plenum migrate`. Read the "
            f"environment file first: `{ENV}`, then run this again"
        )

    # 1. the release
    src = source or (Folder(from_dir) if from_dir else GitHub())
    try:
        rel = src.find(version)
    except UpgradeError as exc:
        step("find the release", "failed", str(exc))
        return stop(str(exc))
    r.version, r.source = rel.version, rel.where
    try:
        newer = version_key(rel.version) > version_key(h.version)
        same = version_key(rel.version) == version_key(h.version)
    except ValueError as exc:
        return stop(str(exc))
    if same and not force:
        step("find the release", "done", f"{rel.where}: {rel.version}")
        r.notes.append(f"Plenum {h.version} is installed already: there is nothing to do")
        return r
    if not newer and not same and not force:
        step("find the release", "failed", f"{rel.where}: {rel.version}")
        return stop(
            f"{rel.version} is older than the Plenum installed ({h.version}). Going back is "
            "refused: migrations only go forward, and the database may already use what the "
            "older code does not know. Restore the backup taken before the upgrade instead "
            "(docs/backup.md), or pass --force if you know it is safe"
        )
    step(
        "find the release",
        "done",
        f"{rel.where}: {rel.version}, from {h.version}"
        + (" (forced)" if force and not newer else ""),
    )

    nodes = [e for e in h.node_envs if e.packages]
    # a closed venv is worth a step when this host runs a node, or was said to
    closed = [
        c for c in h.closed if c.named or not h.systemd or _service_exists(runner, node_service)
    ]
    wanted = [wheel_name("plenum", rel.version), CONSTRAINTS]
    for e in nodes:
        for p in e.packages:
            if wheel_name(p, rel.version) not in wanted:
                wanted.append(wheel_name(p, rel.version))
    if closed:  # which of them it holds is not known: have both at hand
        wanted += [n for p in NODE_PACKAGES if (n := wheel_name(p, rel.version)) not in wanted]
    missing = [n for n in wanted if n not in rel.assets]
    if missing:
        what = ", ".join(missing)
        step("check the files", "failed", f"{rel.where} has no {what}")
        return stop(
            f"{rel.where} has no {what}: "
            + (
                "copy every file of the release's Assets into that folder"
                if from_dir
                else "the release is not complete; try again later or name another"
            )
        )

    # the commands each step runs, also given to run by hand
    work = Path(folder) if folder else None
    if commit and work is None:
        work = Path(tempfile.mkdtemp(prefix=f"plenum-{rel.version}-"))
    shown_dir = Path(from_dir) if from_dir else (work or Path(f"plenum-{rel.version}"))

    def path_of(name: str) -> Path:
        return (rel.assets[name].path if from_dir else None) or shown_dir / name

    # the node wheels another user installs, where that user can read them: the
    # folder of the download is this user's alone, and so is a home folder
    shared = Path(tempfile.gettempdir()) / f"plenum-{rel.version}-node"

    def shared_path_of(name: str) -> Path:
        return shared / name

    wheel = path_of(wheel_name("plenum", rel.version))
    constraints = path_of(CONSTRAINTS)
    target = str(wheel) + (f"[{','.join(h.extras)}]" if h.extras else "")
    pip = [h.python, "-m", "pip", "install", "--disable-pip-version-check", "-c", str(constraints)]
    if from_dir:
        # a host without the package index takes any library wheel copied beside them
        pip += ["--find-links", str(from_dir)]
    pip.append(target)
    plenum_cli = [h.python, "-c", "import sys; from plenum.cli import main; sys.exit(main())"]
    migrate = plenum_cli + (["--database-url", database_url] if database_url else []) + ["migrate"]
    migrate_hand = f"{_q([str(Path(h.python).with_name('plenum')), 'migrate'])}"

    if not commit:
        step(
            "download the files" if not from_dir else "check the files",
            "would do",
            ", ".join(wanted) + ("" if from_dir else f", from {rel.where}"),
        )
        step(
            "install Plenum",
            "would do",
            f"{rel.version} into {h.prefix}"
            + (f", with the extras installed now ({', '.join(h.extras)})" if h.extras else "")
            + ", with the release's constraints.txt",
            _q(pip),
        )
        step(
            "update the database",
            "would do",
            "plenum migrate, by the new code (it also works Brick out again when the "
            "release needs it)",
            migrate_hand,
        )
        # the Distech client in Plenum's own venv first: the web app's restart takes it up
        for e in nodes:
            if not e.plenum_env:
                continue
            _node_env(h, r, step, runner, e, rel.version, path_of, node_service, restart, True)
        _restart_web(h, r, step, runner, web_service, restart, dry=True)
        for e in nodes:
            if not e.plenum_env:
                where = path_of if e.writable else shared_path_of
                _node_env(h, r, step, runner, e, rel.version, where, node_service, restart, True)
        for c in closed:
            _closed_env(h, r, step, runner, c, rel.version, shared_path_of, node_service)
        if not nodes and not closed:
            r.notes.append(
                "no node package is installed on this host: a node on another host is "
                "upgraded there, when the release's notes say the node packages changed"
            )
        r.notes.append("take a backup first: plenum backup (docs/runbook.md section 11)")
        r.notes.append("dry run: nothing was downloaded or changed. --commit does it")
        return r

    # 2. the files
    work = work or Path(tempfile.mkdtemp(prefix=f"plenum-{rel.version}-"))
    work.mkdir(parents=True, exist_ok=True)
    r.folder = str(work if not from_dir else from_dir)
    try:
        for name in wanted:
            a = rel.assets[name]
            got = src.fetch(a, work)
            _check(got, a, name, rel.version)
    except UpgradeError as exc:
        step("download the files" if not from_dir else "check the files", "failed", str(exc))
        _rest(r, step, ["install Plenum", "update the database", "restart the web app"])
        return stop(str(exc))
    checked = "names, versions" + (
        " and the sha256 the release publishes" if all(rel.assets[n].sha256 for n in wanted) else ""
    )
    step(
        "download the files" if not from_dir else "check the files",
        "done",
        f"{len(wanted)} files in {r.folder}; {checked} checked",
    )

    others = [e for e in nodes if not e.writable and not e.plenum_env]
    if others or closed:
        names = [n for n in wanted if n not in (wheel.name, CONSTRAINTS)]
        shared = _shared_copy([path_of(n) for n in names], rel.version)

    # 3. install
    if not h.writable:
        step(
            "install Plenum",
            "failed",
            f"{h.prefix} cannot be written by this user",
            _q(pip),
        )
        _rest(r, step, ["update the database", "restart the web app"])
        return stop(
            f"{h.prefix} cannot be written by this user: run plenum upgrade as the user that "
            "owns it (the one that installed it)"
        )
    say(f"  ...       installing Plenum {rel.version} (pip)")
    code, out = runner(pip)
    if code != 0:
        step("install Plenum", "failed", "pip stopped:\n" + _last_lines(out), _q(pip))
        _rest(r, step, ["update the database", "restart the web app"])
        return stop(
            "pip could not install the new wheel; nothing was changed by it (pip leaves the "
            "old one in place when it cannot install). What it said is above"
        )
    code, out = runner(
        [h.python, "-c", "import importlib.metadata as m; print(m.version('plenum'))"]
    )
    now = (out or "").strip().splitlines()[-1:] or [""]
    if code != 0 or now[0] != rel.version:
        step("install Plenum", "failed", f"pip ended, and Plenum reads {now[0] or 'nothing'}")
        _rest(r, step, ["update the database", "restart the web app"])
        return stop(f"after pip, the Plenum installed is not {rel.version}")
    step(
        "install Plenum",
        "done",
        f"{rel.version} in {h.prefix}" + (f" [{','.join(h.extras)}]" if h.extras else ""),
    )

    # 4. migrate, by the new code
    say("  ...       plenum migrate (the new code)")
    code, out = runner(migrate)
    if code != 0:
        step("update the database", "failed", "plenum migrate stopped:\n" + _last_lines(out))
        _rest(r, step, ["restart the web app"], migrate_hand)
        return stop(
            f"Plenum {rel.version} is installed and the database is not updated. The web app "
            "still runs the old code until it restarts: do not restart it before plenum "
            f"migrate works. Then: {migrate_hand}, and restart the web app"
        )
    said = "; ".join(ln.strip() for ln in out.strip().splitlines() if ln.strip()) or "done"
    step("update the database", "done", said)
    if "Brick was not worked out again" in out:
        r.notes.append(
            "Brick was not worked out again (above): everything else works; do what it says"
        )

    # 5. the web app (after the Distech client in its own venv, which it takes up when it
    # starts), 6. the node packages in a node's venv on this host
    for e in nodes:
        if e.plenum_env and not _node_env(
            h, r, step, runner, e, rel.version, path_of, node_service, restart
        ):
            _rest(r, step, ["restart the web app"])
            return r
    _restart_web(h, r, step, runner, web_service, restart, dry=False)
    for e in nodes:
        where = path_of if e.writable else shared_path_of
        if not e.plenum_env and not _node_env(
            h, r, step, runner, e, rel.version, where, node_service, restart
        ):
            return r
    for c in closed:
        _closed_env(h, r, step, runner, c, rel.version, shared_path_of, node_service)
    r.committed = True
    if r.by_hand:
        kept = str(shared) if others or closed else r.folder
        r.notes.append(f"the files stay in {kept} for the steps left to do by hand")
    elif not from_dir:
        shutil.rmtree(work, ignore_errors=True)
        r.folder = None
    r.notes.append("reload Plenum in the browser; an AI client reconnects to see new tools")
    r.notes.append(
        "read the release's row in the runbook's Upgrading table for anything more it asks "
        "(publishing again, a node step)" + (f": {rel.page}" if rel.page else "")
    )
    return r


def _shared_copy(wheels: list[Path], version: str) -> Path:
    """The node wheels in a folder every user of this host can read -> it."""
    out = Path(tempfile.mkdtemp(prefix=f"plenum-{version}-node-"))
    out.chmod(0o755)
    for w in wheels:
        to = out / w.name
        shutil.copyfile(w, to)
        to.chmod(0o644)
    return out


def _check(path: Path, asset: Asset, name: str, version: str) -> None:
    """A downloaded or copied file is the one named: its sha256 where the
    release publishes one, and a wheel's version as written inside it."""
    if not path.is_file() or path.stat().st_size == 0:
        raise UpgradeError(f"{name} is missing or empty")
    if asset.sha256:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != asset.sha256:
            raise UpgradeError(f"{name} is not the file the release published (its sha256 differs)")
    if name.endswith(".whl"):
        try:
            with zipfile.ZipFile(path) as z:
                meta = next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))
                text = z.read(meta).decode("utf-8", "replace")
        except (zipfile.BadZipFile, StopIteration) as exc:
            raise UpgradeError(f"{name} is not a wheel") from exc
        m = re.search(r"^Version:\s*(\S+)", text, re.M)
        if not m or m.group(1) != version:
            raise UpgradeError(f"{name} holds version {m.group(1) if m else 'none'}, not {version}")


def _rest(r: UpgradeResult, step, names: list[str], first: str | None = None) -> None:
    for i, n in enumerate(names):
        step(n, "not done", "", first if i == 0 and first else None)


def _service_exists(runner: Runner, name: str) -> bool:
    code, _ = runner(["systemctl", "cat", "--", f"{name}.service"])
    return code == 0


def _restart(h: Host, runner: Runner, name: str) -> tuple[bool, str]:
    """Restart a service -> (whether it was, what was said)."""
    cmd = ["systemctl", "restart", name] if h.root else ["sudo", "-n", "systemctl", "restart", name]
    code, out = runner(cmd)
    return code == 0, out


def _restart_web(h: Host, r: UpgradeResult, step, runner: Runner, name: str, restart: bool, dry):
    hand = f"sudo systemctl restart {name}"
    if not restart:
        step("restart the web app", "by hand", "skipped as asked (--no-restart)", hand)
        return
    if not h.systemd:
        step(
            "restart the web app",
            "by hand",
            "this host has no systemd: restart the web app the way it is run here",
            "restart `plenum web`",
        )
        return
    if not _service_exists(runner, name):
        step(
            "restart the web app",
            "by hand",
            f"there is no service {name} here (--service names yours)",
            "sudo systemctl restart <the service that runs plenum web>",
        )
        return
    if dry:
        step("restart the web app", "would do", f"systemctl restart {name}", hand)
        return
    ok, out = _restart(h, runner, name)
    if ok:
        step("restart the web app", "done", f"{name} restarted")
    else:
        step(
            "restart the web app",
            "by hand",
            f"this user may not restart {name} without a password ({_last_lines(out, 1).strip()})",
            hand,
        )


def _node_env(
    h: Host,
    r: UpgradeResult,
    step,
    runner: Runner,
    e: NodeEnv,
    version: str,
    path_of,
    node_service: str,
    restart: bool,
    dry: bool = False,
) -> bool:
    """Install the node wheels where a node package is installed on this host
    -> False when it failed (the upgrade stops there)."""
    where = "Plenum's own venv" if e.plenum_env else e.prefix
    name = f"update the node packages in {where}"
    wheels = [str(path_of(wheel_name(p, version))) for p in e.packages]
    # the runbook installs them with --no-deps: the Distech driver's own libraries come
    # with VOLTTRON on a node, and in Plenum's venv only its client is used (8.7)
    pip = [e.python, "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", *wheels]
    hand = _q(pip) if e.writable or not e.owner else f"sudo -u {e.owner} {_q(pip)}"
    was = ", ".join(f"{p} {v}" for p, v in e.packages.items())
    if not e.writable:
        step(name, "by hand", f"{was}; {e.prefix} belongs to {e.owner or 'another user'}", hand)
        _node_restart(h, r, step, runner, e, node_service, restart, dry, after_hand=True)
        return True
    if dry:
        step(name, "would do", f"{was} -> {version}", hand)
        _node_restart(h, r, step, runner, e, node_service, restart, dry)
        return True
    code, out = runner(pip)
    if code != 0:
        step(name, "failed", "pip stopped:\n" + _last_lines(out), hand)
        r.problems.append(
            f"Plenum is upgraded, and the node packages in {where} are not: what pip said is "
            "above; the node keeps working with its old packages"
        )
        return False
    step(name, "done", f"{was} -> {version}")
    _node_restart(h, r, step, runner, e, node_service, restart, dry)
    return True


def _closed_env(
    h: Host, r: UpgradeResult, step, runner: Runner, c: ClosedEnv, version, path_of, service: str
) -> None:
    """A node's venv this user cannot read: the commands to run by hand."""
    who = c.owner or "volttron"
    python = f"sudo -u {shlex.quote(who)} {shlex.quote(c.prefix + '/bin/python')} -m pip"
    look = f"{python} list | grep plenum-node"
    step(
        f"see which node packages are in {c.prefix}",
        "by hand",
        f"this user may not read it (it is {c.owner or 'another user'}'s). Install below only "
        "the ones this lists",
        look,
    )
    for p in NODE_PACKAGES:
        wheel = shlex.quote(str(path_of(wheel_name(p, version))))
        step(
            f"update {p}",
            "by hand",
            "if it is listed",
            f"{python} install --disable-pip-version-check --no-deps {wheel}",
        )
    if not h.systemd or _service_exists(runner, service):
        step(
            f"restart {service}",
            "by hand",
            "after the packages",
            f"sudo systemctl restart {service}",
        )
    r.notes.append(
        f"{c.prefix} could not be looked into, so its node packages were not upgraded here: "
        "the commands above do it"
    )


def _node_restart(h, r, step, runner, e: NodeEnv, service, restart, dry, after_hand=False):
    if e.plenum_env:
        # the Distech client in Plenum's venv is used by the web app: restarted with it
        return
    if "plenum-node-credentials" in e.packages:
        hand = f"sudo systemctl restart {service}"
        name = f"restart {service}"
        if not restart:
            step(name, "by hand", "skipped as asked (--no-restart)", hand)
        elif not h.systemd or not _service_exists(runner, service):
            step(name, "skipped", f"there is no service {service} here")
        elif dry or after_hand:
            step(name, "would do" if not after_hand else "by hand", "after the packages", hand)
        else:
            ok, out = _restart(h, runner, service)
            if ok:
                step(name, "done", f"{service} restarted")
            else:
                step(name, "by hand", f"this user may not restart {service}", hand)
    if "plenum-node-distech" in e.packages:
        r.notes.append(
            "the node's driver keeps the Distech code it started with: when the release's notes "
            "say the node packages changed, restart it as the volttron user "
            "as runbook 8.3 says (stop the driver, stop the BACnet proxy, start the driver)"
        )
