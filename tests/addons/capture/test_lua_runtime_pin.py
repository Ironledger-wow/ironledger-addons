"""The addon harness runs the client's own Lua (ADR 0335 D5).

Two specs hold the pin. The first boots a real `Addon()` and asks the runtime what it is:
LuaJIT 2.1, language version 5.1, the build whose compile limits, `xpcall` argument
forwarding and `bit` library match the game client (D2). The second reads every Python
module under `tests/` and proves the only `lupa` imports are the two sanctioned handles:
the harness's LuaJIT runtime and the compile gate's stock-5.1 runtime (D1, D3, D4). A
module taking lupa's package default boots under "the newest Lua available", and a module
taking any other runtime hands the harness objects its `lua_type` answers `None` for, so a
partial pin reads as "no data captured" rather than raising.

Neither spec skips. An unavailable pinned module fails the harness import, and therefore
this file, at collection: a gate that skips is how the 0331 regression shipped.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import ast
import warnings
from pathlib import Path

from tests.wow_addon_harness import Addon, LuaRuntime

TESTS = (REPO_ROOT / "tests")

# (module file relative to tests/, the lupa module it imports): the only two allowed.
SANCTIONED_LUPA_IMPORTS = {
    ("wow_addon_harness.py", "lupa.luajit21"),
    ("addons/capture/test_lua51_compile.py", "lupa.lua51"),
}


def _lupa_imports(tree: ast.AST) -> list[str]:
    """Every lupa module a parsed source imports, by dotted name: `import lupa`,
    `import lupa.x`, `from lupa import x` (resolved to `lupa.x`), `from lupa.x import y`,
    and the string form `importlib.import_module("lupa...")`."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.split(".")[0] == "lupa"]
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "lupa":
            if node.module == "lupa":
                found += [f"lupa.{a.name}" for a in node.names]
            else:
                found.append(node.module)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, (ast.Attribute, ast.Name))
            and (node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id) == "import_module"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and node.args[0].value.split(".")[0] == "lupa"
        ):
            found.append(node.args[0].value)
    return found


def _tests_tree_lupa_imports() -> set[tuple[str, str]]:
    out = set()
    for path in sorted(TESTS.rglob("*.py")):
        rel = str(path.relative_to(TESTS))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            warnings.simplefilter("ignore", DeprecationWarning)
            tree = ast.parse(path.read_text(), filename=rel)
        for mod in _lupa_imports(tree):
            out.add((rel, mod))
    return out


def test_a_booted_addon_runs_under_luajit_2_1_speaking_lua_5_1():
    addon = Addon()

    assert addon.lua.lua_implementation.startswith("LuaJIT 2.1"), addon.lua.lua_implementation
    assert addon.lua.lua_version == (5, 1)


def test_the_exported_runtime_is_the_pinned_luajit():
    lua = LuaRuntime()

    assert lua.lua_implementation.startswith("LuaJIT 2.1"), lua.lua_implementation
    # The client's runtime behaviours D2 names, measured rather than assumed.
    xpcall_forwarded = lua.eval(
        "(function() local ok, a, b = xpcall(function(...) return ... end, print, 7, 8) return b end)()"
    )
    assert xpcall_forwarded == 8
    assert lua.eval("type(bit)") == "table"


def test_the_only_lupa_imports_under_tests_are_the_two_sanctioned_handles():
    found = _tests_tree_lupa_imports()

    assert found == SANCTIONED_LUPA_IMPORTS, (
        "Only the harness's LuaJIT handle and the compile gate's stock-5.1 handle may import "
        "lupa; every other module takes LuaRuntime, lua_type and LuaError from "
        "tests.wow_addon_harness.\n"
        f"unsanctioned: {sorted(found - SANCTIONED_LUPA_IMPORTS)}\n"
        f"missing:      {sorted(SANCTIONED_LUPA_IMPORTS - found)}"
    )


def test_the_import_scan_sees_every_import_form():
    """GUARD: the scan above has teeth on each way a module can reach lupa."""
    src = "\n".join([
        "import lupa",
        "import lupa.lua54 as x",
        "from lupa import LuaRuntime",
        "from lupa.lua53 import lua_type",
        "import importlib",
        "importlib.import_module('lupa.lua52')",
        "from tests.wow_addon_harness import LuaRuntime",
    ])

    assert _lupa_imports(ast.parse(src)) == [
        "lupa", "lupa.lua54", "lupa.LuaRuntime", "lupa.lua53", "lupa.lua52",
    ]
