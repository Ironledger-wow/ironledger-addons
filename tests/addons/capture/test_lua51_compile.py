"""Lua-5.1-compile gate for every first-party addon (ADR 0331, ADR 0110).

The game client runs Lua 5.1, whose compiler enforces hard per-function limits: 60
upvalues and 200 local variables. `Ironledger_Capture.lua` once shipped broken against them
("function at line 3442 has more than 60 upvalues" at line 3726), because the harness
then booted addons under lupa's default runtime, Lua 5.5. The harness now boots under
LuaJIT 2.1 (ADR 0335), which enforces those limits but accepts syntax the client's 5.1
compiler rejects (`goto`, labels). This gate holds that syntax floor with its own
runtime, stock Lua 5.1, and is one of the two sanctioned `lupa` imports under `tests/`.

This module compiles (never executes — these files need the WoW API to run) every
first-party addon's `.lua` file under `lupa.lua51`, the real Lua 5.1 build lupa ships
alongside its default runtime, via `loadstring(src, "@<name>")`. `loadstring` returns
`nil, err` on a compile failure without ever running the chunk, so this is a pure
syntax/limits check, independent of the mock WoW API the rest of the harness provides.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import importlib
from pathlib import Path

import pytest

from tests.wow_addon_harness import LuaRuntime as HarnessLuaRuntime

ROOT = REPO_ROOT
# Recursive: an addon may load files from subfolders (Ironledger_Market/Features/, ADR 0323).
ADDON_LUA_FILES = sorted(ROOT.glob("addons/**/*.lua"))
_ADDON_IDS = [str(p.relative_to(ROOT)) for p in ADDON_LUA_FILES]

_EXPECTED_ADDONS = {"Ironledger_Capture", "Ironledger_Market"}

# Guard, at collection time, against a glob that silently finds nothing (which would
# make the parametrized test below pass vacuously with zero cases).
_discovered_addons = {p.relative_to(ROOT / "addons").parts[0] for p in ADDON_LUA_FILES}
_missing_addons = _EXPECTED_ADDONS - _discovered_addons
assert not _missing_addons, (
    f"Expected addon(s) {_missing_addons} not found among discovered .lua files "
    f"{_ADDON_IDS} — the glob addons/**/*.lua found nothing for them."
)


def _compile(lua, src: str, chunk_name: str):
    """Call Lua's `loadstring`, normalized to always a (chunk, err) pair.

    `loadstring` returns a single value (the compiled function) on success but a
    `(nil, err)` pair on failure — lupa hands back a bare chunk object in the success
    case rather than a 1-tuple, so unpacking unconditionally raises. Normalize here.
    """
    result = lua.globals().loadstring(src, chunk_name)
    if isinstance(result, tuple):
        return result
    return result, None


def _lua51_runtime():
    try:
        lua51 = importlib.import_module("lupa.lua51")
    except ImportError as exc:  # pragma: no cover - environment defect, not a skip
        raise AssertionError(
            "lupa.lua51 is unavailable in this environment. This gate must FAIL, "
            "never skip, when the real Lua 5.1 build isn't importable: a silently "
            "skipped gate is how Ironledger_Capture.lua shipped broken in the first "
            "place. Install/verify lupa's bundled Lua 5.1 runtime."
        ) from exc
    return lua51.LuaRuntime()


@pytest.mark.parametrize("lua_path", ADDON_LUA_FILES, ids=_ADDON_IDS)
def test_every_first_party_addon_lua_file_compiles_under_lua_5_1(lua_path: Path):
    lua = _lua51_runtime()
    src = lua_path.read_text()
    chunk_name = "@" + lua_path.name

    chunk, err = _compile(lua, src, chunk_name)

    assert chunk is not None, (
        f"{lua_path.relative_to(ROOT)} failed to compile under real Lua 5.1 "
        f"(the game client's runtime): {err}"
    )


def test_lua_5_1_gate_really_enforces_the_upvalue_limit():
    """GUARD: prove the gate has teeth on the upvalue limit specifically."""
    lua = _lua51_runtime()

    def _src(n: int) -> str:
        locals_decl = "\n".join(f"local v{i} = {i}" for i in range(n))
        refs = " + ".join(f"v{i}" for i in range(n))
        return f"{locals_decl}\nlocal function f() return {refs} end\nreturn f"

    chunk_60, err_60 = _compile(lua, _src(60), "@sixty_upvalues.lua")
    assert chunk_60 is not None, f"60 upvalues should compile under Lua 5.1: {err_60}"

    chunk_61, err_61 = _compile(lua, _src(61), "@sixtyone_upvalues.lua")
    assert chunk_61 is None, "61 upvalues should be REJECTED by the Lua 5.1 compiler"
    assert "upvalues" in str(err_61), (
        f"expected the Lua 5.1 compiler error to mention 'upvalues', got: {err_61}"
    )


def test_lua_5_1_gate_rejects_goto_which_the_harness_runtime_accepts():
    """GUARD (ADR 0335 D3): the reason the suite carries two runtimes. The harness boots
    addons under LuaJIT 2.1, which accepts `goto` and labels; the client's 5.1 compiler
    does not, so only this gate's stock-5.1 runtime holds that syntax floor."""
    src = "::top::\nif false then goto top end\nreturn 1"

    chunk_jit, err_jit = _compile(HarnessLuaRuntime(), src, "@goto.lua")
    assert chunk_jit is not None, f"LuaJIT 2.1 should compile goto: {err_jit}"

    chunk_51, err_51 = _compile(_lua51_runtime(), src, "@goto.lua")
    assert chunk_51 is None, "goto should be REJECTED by the Lua 5.1 compiler"
    assert "unexpected symbol near ':'" in str(err_51), err_51


def test_lua_5_1_gate_really_enforces_the_local_limit():
    """GUARD: prove the gate has teeth on the local-variable limit specifically."""
    lua = _lua51_runtime()

    def _src(n: int) -> str:
        return "\n".join(f"local v{i} = {i}" for i in range(n))

    chunk_200, err_200 = _compile(lua, _src(200), "@two_hundred_locals.lua")
    assert chunk_200 is not None, f"200 locals should compile under Lua 5.1: {err_200}"

    chunk_201, err_201 = _compile(lua, _src(201), "@two_hundred_one_locals.lua")
    assert chunk_201 is None, "201 locals should be REJECTED by the Lua 5.1 compiler"
    assert "local variables" in str(err_201), (
        f"expected the Lua 5.1 compiler error to mention 'local variables', got: {err_201}"
    )
