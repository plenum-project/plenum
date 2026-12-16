"""0.40.3: a module of the service layer only reaches for names that the
module it imported really has.

Most modules write `from plenum.ops import publish as core` and call
`core.open_store`. Two wrote `from plenum.ops import core`, which is another
module with no `open_store`, and failed the first time they opened the store
themselves. Their tests passed a store in, so nothing caught it. This reads
every module and checks each `name.attribute` where `name` is a module it
imported."""

import ast
import importlib
import pkgutil
import types

import pytest

import plenum
import plenum.ops

MODULES = sorted(
    m.name
    for m in pkgutil.walk_packages(plenum.__path__, "plenum.")
    if m.name.startswith(("plenum.ops.", "plenum.publish."))
    or m.name in ("plenum.cli", "plenum.web", "plenum.mcp_server", "plenum.chat_api")
)


def _imported_modules(tree: ast.Module, module: types.ModuleType) -> dict[str, types.ModuleType]:
    """The names a module binds to other modules at its top level."""
    names = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            names += [a.asname or a.name for a in node.names]
        elif isinstance(node, ast.Import):
            names += [a.asname for a in node.names if a.asname]
    found = {n: getattr(module, n, None) for n in names}
    return {n: m for n, m in found.items() if isinstance(m, types.ModuleType)}


def _rebound(tree: ast.Module) -> set[str]:
    """Names a module also assigns to or takes as an argument somewhere: a
    local of the same name hides the imported module, so those are left out."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.add(node.id)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
    return out


def test_this_looks_at_the_modules_that_open_the_store():
    assert {"plenum.ops.adjust_history", "plenum.ops.virtual_calc"} <= set(MODULES)


@pytest.mark.parametrize("name", MODULES)
def test_every_name_taken_from_an_imported_module_is_there(name):
    try:
        module = importlib.import_module(name)
    except ImportError as exc:  # an optional extra that is not installed
        pytest.skip(str(exc))
    if not getattr(module, "__file__", None) or not module.__file__.endswith(".py"):
        pytest.skip("not a source module")
    with open(module.__file__, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    modules = _imported_modules(tree, module)
    hidden = _rebound(tree)
    missing = sorted(
        {
            f"{node.value.id}.{node.attr}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in modules
            and node.value.id not in hidden
            and not hasattr(modules[node.value.id], node.attr)
        }
    )
    assert not missing, f"{name} uses names its imports do not have: {missing}"
