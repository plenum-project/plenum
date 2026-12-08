"""One version number: Plenum and the two node packages are released together."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _project_version(folder: Path) -> str:
    return tomllib.loads((folder / "pyproject.toml").read_text())["project"]["version"]


def _module_version(path: Path) -> str:
    return re.search(r'^__version__ = "([^"]+)"', path.read_text(), re.M).group(1)


def test_the_three_packages_carry_one_version():
    plenum = _project_version(ROOT)
    assert _module_version(ROOT / "src/plenum/__init__.py") == plenum
    cred = ROOT / "node/credentials"
    assert _project_version(cred) == plenum
    assert _module_version(cred / "src/plenum_node_credentials/__init__.py") == plenum
    distech = ROOT / "node/distech"
    assert _project_version(distech) == plenum
    assert _module_version(distech / "src/volttron/driver/interfaces/distech/__init__.py") == plenum
