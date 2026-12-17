"""Host-side specs for ADR 0381 ("a tooltip is read through one embedded library"), authored
by red-phase (ADR 0139) from the synthesized plan `0381_red_plan.md` (tests 1-27).

Two kinds of spec live here: pure file checks (layout, symlinks, tocs, single-source guards)
and Lua specs that drive the REAL addon (or a bare Lua runtime for the LibStub minor rules)
through `tests/wow_addon_harness.py`. No addon code is written or edited here.

Harness additions this pass makes (all in `tests/wow_addon_harness.py`, inert until a toc lists
a `Libs\\...` line): toc backslash paths are walked through the `Libs` symlink (never
`.resolve()`d); the addon folder / toc lookup comes from the toc's own directory;
`reload()` clears `_G.LibStub` (a /reload rebuilds the Lua state); `Addon.lib / lib_minor /
load_extra_lua`; the real client's `strmatch` alias (which the vendored LibStub calls) is
defined at addon-file execution.
"""
from __future__ import annotations

from tests import REPO_ROOT

import os
import re
from pathlib import Path

import pytest
from tests.wow_addon_harness import (
    LuaRuntime,
    SCHEMA_VERSION,
    Addon,
    _to_py,
    addon_files_from_toc,
    load_addon,
)

ROOT = REPO_ROOT
ADDONS = ROOT / "addons"
LIBS = ADDONS / "Libs"
LIBSTUB_SRC = LIBS / "LibStub" / "LibStub.lua"
LIB_SRC = LIBS / "LibCaptureTooltip-1.0" / "LibCaptureTooltip-1.0.lua"
CT_DIR = ADDONS / "Ironledger_Capture"
CW_DIR = ADDONS / "Ironledger_Walk"
CT_TOC = CT_DIR / "Ironledger_Capture.toc"
CW_TOC = CW_DIR / "Ironledger_Walk.toc"
MAJOR = "LibCaptureTooltip-1.0"
TOC_LIBSTUB = "Libs\\LibStub\\LibStub.lua"
TOC_LIB = "Libs\\LibCaptureTooltip-1.0\\LibCaptureTooltip-1.0.lua"
BUILD = "69913"
KEY = "1.60.1"
LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR = "item:4566::::::::16:1490:::1:12918"

D1_NAMES = [
    "fieldRaw", "colourHex", "productId", "collectProducts", "buildTooltipLines",
    "clientString", "filterAppearance", "linesEqual", "hasPlaceholder", "spellComplete",
    "readMeta", "requestOnce", "expired", "productState", "attempt", "itemDataType",
]
D1_CONSTANTS = ["MAX_TOOLTIP_ATTEMPTS", "NOT_LOADED_TICKS"]


# ── helpers ──────────────────────────────────────────────────────────────────────
def _parse(path):
    headers, files = {}, []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("##"):
            key, _, value = line[2:].partition(":")
            headers[key.strip()] = value.strip()
        elif not line.startswith("#"):
            files.append(line)
    return headers, files


def line(text, **kw):
    return {"leftText": text, **kw}


def nested(product_id):
    return {"leftText": "", "type": 19, "tooltipType": 0, "tooltipID": product_id}


def flush(a, n=1):
    for _ in range(n):
        a.flush_tickers()


def boot(**kw):
    return load_addon(client="forever", **kw)


def lib_of(a):
    lib = a.lib()
    assert lib is not None, "LibStub('LibCaptureTooltip-1.0') is not registered (ADR 0381 D1)"
    return lib


def rawequal(a, x, y) -> bool:
    return bool(a.lua.eval("rawequal")(x, y))


def bare():
    """A bare Lua runtime: no WoW mock, only the real client's `strmatch` alias."""
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute("strmatch = string.match")
    return lua


def run_file(lua, path: Path, name="Extra"):
    assert path.is_file(), f"{path} does not exist (ADR 0381 D3/D4)"
    lua.eval("function(src, nm, ns) local f = assert((loadstring or load)(src, '=lib')) "
             "return f(nm, ns) end")(path.read_text(), name, lua.table())


def run_src(lua, src: str, name="Extra"):
    lua.eval("function(src, nm, ns) local f = assert((loadstring or load)(src, '=lib')) "
             "return f(nm, ns) end")(src, name, lua.table())


def lib_minor_literal() -> int:
    m = re.search(r"(?m)^local\s+MINOR\s*=\s*(\d+)", LIB_SRC.read_text())
    assert m, "library source must open with `local MINOR = <int>`"
    return int(m.group(1))


def with_minor(src: str, minor: int) -> str:
    return re.sub(r"(?m)^(local\s+MINOR\s*=\s*)\d+", lambda m: m.group(1) + str(minor), src, 1)


SPY_SRC = """
function()
  local s = { stored = {}, skipped = {}, fails = 0, reads = 0 }
  s.store = function(m) s.stored[#s.stored + 1] = m end
  s.onSkip = function(k, r) s.skipped[#s.skipped + 1] = { k, r } end
  s.onFail = function() s.fails = s.fails + 1 end
  return s
end
"""


def spy(a):
    return a.lua.eval(SPY_SRC)()


def reader(a, s, body):
    """A Lua read function: bumps `s.reads` then runs `body` (which may use `s.reads`)."""
    return a.lua.eval(
        "function(s) return function() s.reads = s.reads + 1; %s end end" % body)(s)


def attempt(a, lib, s, key, id_, read, owner="walk", timed=True):
    return bool(lib.attempt(key, id_, read, s.store, owner, timed, s.onFail, s.onSkip))


def skips(s):
    return [(s.skipped[i][1], s.skipped[i][2]) for i in range(1, len(s.skipped) + 1)]


STABLE = "return {lines={{leftText='Stable'},{leftText='Binds when picked up'}}}"


def scan_new_library_sites(root: Path):
    hits = []
    pat = re.compile(r"NewLibrary\s*\(\s*([\"'])LibCaptureTooltip-1\.0\1")
    for dirpath, _dirs, files in os.walk(root, followlinks=False):
        for f in files:
            if f.endswith(".lua"):
                p = Path(dirpath) / f
                if pat.search(p.read_text(errors="replace")):
                    hits.append(p)
    return hits


def definition_hits(text: str, name: str) -> bool:
    n = re.escape(name)
    pats = [
        rf"(?m)^\s*(local\s+)?function\s+{n}\b",
        rf"(?m)^\s*(local\s+)?{n}\s*=\s*function\b",
        rf"\bns\.{n}\s*=",
        rf"(?m)^\s*(local\s+)?lib\.{n}\s*=\s*function\b",
        rf"(?m)^\s*function\s+lib[.:]{n}\b",
    ]
    return any(re.search(p, text) for p in pats)


def constant_hits(text: str, name: str) -> bool:
    return bool(re.search(rf"(?m)^\s*(local\s+)?(lib\.)?{re.escape(name)}\s*=", text))


# ══════════════════════════════════════════════════════════════════════════════
# Layout and guards
# ══════════════════════════════════════════════════════════════════════════════
def test_library_source_exists_once_and_libstub_vendored():
    """[RED] D3: the single library source and the vendored LibStub exist; `addons/Libs` has
    no toc (it is not an addon)."""
    assert LIB_SRC.is_file()
    assert LIBSTUB_SRC.is_file()
    assert list(LIBS.rglob("*.toc")) == []
    text = LIB_SRC.read_text()
    assert re.search(r'LibStub:NewLibrary\(\s*"LibCaptureTooltip-1\.0"\s*,\s*MINOR\s*\)', text)
    assert re.search(r"(?m)^local\s+MINOR\s*=\s*\d+\s*$", text)
    assert re.search(r"if not lib then return end", text)
    assert re.search(r'LIBSTUB_MAJOR\s*,\s*LIBSTUB_MINOR\s*=\s*"LibStub"\s*,\s*2', LIBSTUB_SRC.read_text())


def test_each_addon_libs_is_a_relative_symlink_to_parent_libs():
    """[RED] D4: both Libs entries are relative symlinks to `../Libs`, not dangling."""
    for d in (CT_DIR, CW_DIR):
        p = d / "Libs"
        assert p.is_symlink(), f"{p} is not a symlink"
        assert os.readlink(p) == "../Libs"
        assert p.resolve() == LIBS.resolve()
        through = p / "LibCaptureTooltip-1.0" / "LibCaptureTooltip-1.0.lua"
        assert through.is_file()
        assert through.read_bytes() == LIB_SRC.read_bytes()


def test_both_tocs_list_libstub_then_library_before_own_files():
    """[RED] D4/D6: the two Libs lines come first in both tocs, exact strings with
    backslashes; Ironledger_Walk is otherwise unchanged and still depends on Ironledger_Capture."""
    _h, ct = _parse(CT_TOC)
    assert ct[:2] == [TOC_LIBSTUB, TOC_LIB]
    # Issue #74: the character-state library follows the tooltip library.
    assert ct[2] == "Libs\\LibCharacterState-1.0\\LibCharacterState-1.0.lua"
    assert ct[3:5] == ["CurrencyCatalog.lua", "Ironledger_Capture.lua"]   # ADR 0396 catalog first
    assert ct.count(TOC_LIBSTUB) == 1 and ct.count(TOC_LIB) == 1
    headers, cw = _parse(CW_TOC)
    assert cw[:2] == [TOC_LIBSTUB, TOC_LIB]
    # ADR 0639 D6: the first-party minimap-button library follows the tooltip library.
    assert cw[2:] == ["Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua",
                      "Ironledger_Walk.lua", "Walks.lua"]
    assert cw.count(TOC_LIBSTUB) == 1 and cw.count(TOC_LIB) == 1
    # ADR 0382 D2: Ironledger_Walk owns its walk and no longer depends on Ironledger_Capture.
    assert "Dependencies" not in headers


def test_guard_newlibrary_major_appears_only_in_the_single_source(tmp_path):
    """[RED] D7 guard: exactly one file registers the library (symlinks not followed)."""
    # self-check: the scanner is not vacuous
    (tmp_path / "x.lua").write_text("local l = LibStub:NewLibrary('LibCaptureTooltip-1.0', 3)")
    assert scan_new_library_sites(tmp_path) == [tmp_path / "x.lua"]
    assert scan_new_library_sites(ADDONS) == [LIB_SRC]


def test_guard_no_d1_helper_is_defined_in_an_addon_file():
    """[RED] D6/D7 guard: the D1 helpers and constants are defined only in the library; an
    alias such as `local x = lib.x` is allowed."""
    # the scanner flags definitions, not calls or aliases
    assert definition_hits("local function hasPlaceholder(lines)", "hasPlaceholder")
    assert definition_hits("ns.buildTooltipLines = f", "buildTooltipLines")
    assert not definition_hits("local hasPlaceholder = lib.hasPlaceholder", "hasPlaceholder")
    assert not definition_hits("lib.attempt(k, 1)", "attempt")
    assert constant_hits("    local MAX_TOOLTIP_ATTEMPTS = 25", "MAX_TOOLTIP_ATTEMPTS")
    # the library defines every name (so the guard is not vacuous)
    assert LIB_SRC.is_file(), "library source missing"
    src = LIB_SRC.read_text()
    for n in D1_NAMES:
        assert definition_hits(src, n), f"library does not define {n}"
    for n in D1_CONSTANTS:
        assert constant_hits(src, n), f"library does not define {n}"
    # no consumer file defines any of them
    offenders = []
    for d in (CT_DIR, CW_DIR):
        for p in sorted(d.glob("*.lua")):
            text = p.read_text()
            for n in D1_NAMES:
                if definition_hits(text, n):
                    offenders.append((p.name, n))
            for n in D1_CONSTANTS:
                if constant_hits(text, n):
                    offenders.append((p.name, n))
    assert offenders == []
    # ns.buildTooltipLines is gone everywhere under addons/
    leftovers = []
    for dirpath, _dirs, files in os.walk(ADDONS, followlinks=False):
        for f in files:
            if f.endswith(".lua") and "ns.buildTooltipLines" in (Path(dirpath) / f).read_text(errors="replace"):
                leftovers.append(f)
    assert leftovers == []


# ══════════════════════════════════════════════════════════════════════════════
# Loading and one instance
# ══════════════════════════════════════════════════════════════════════════════
def test_booting_ironledger_capture_registers_the_library_via_libstub():
    """[RED] D7: a toc boot registers the library through LibStub, and ADDON_LOADED still
    reaches Ironledger_Capture."""
    a = boot()
    lib = lib_of(a)
    minor = a.lib_minor()
    assert isinstance(minor, (int, float)) and int(minor) >= 1
    assert lib.MAX_TOOLTIP_ATTEMPTS == 25
    assert lib.NOT_LOADED_TICKS == 25
    a.login()
    # No written shape changes, so no bump: the db carries the addon's own version.
    assert a.db().get("v") == SCHEMA_VERSION


def test_ironledger_walk_libs_files_alone_register_the_library():
    """[RED] D4/D6: Ironledger_Walk's two Libs toc entries register the library with no
    Ironledger_Capture present."""
    _h, files = _parse(CW_TOC)
    paths = [CW_DIR.joinpath(*f.split("\\")) for f in files[:2]]
    lua = bare()
    for p in paths:
        run_file(lua, p, "Ironledger_Walk")
    assert lua.globals()["Ironledger_Capture"] is None
    lib = lua.eval("(LibStub('LibCaptureTooltip-1.0', true))")
    assert lib is not None
    assert lua.eval("type(LibStub('LibCaptureTooltip-1.0').buildTooltipLines)") == "function"


def test_one_instance_serves_both_addons_when_booted_together():
    """[RED] D2/D7: ironledger_walk boot (the library file runs twice) leaves one registered
    table, the first copy's minor, and a working mapping."""
    solo = boot()
    minor0 = solo.lib_minor()
    assert lib_of(solo) is not None
    a = boot(ironledger_walk=True)
    lib = lib_of(a)
    assert a.lib_minor() == minor0
    assert rawequal(a, lib, a.lib())
    assert a.lua.eval("(function() local n = 0 for k in pairs(LibStub.libs) do "
                      "if k == 'LibCaptureTooltip-1.0' then n = n + 1 end end return n end)()") == 1
    lines, secret = lib.buildTooltipLines(a._py_to_lua([line("ok", rightText="r")]))
    assert secret is False
    assert _to_py(lines) == {1: {"left": "ok", "right": "r"}}


def test_library_load_registers_no_frame_event_or_saved_variables():
    """[RED] D1: loading LibStub and the library creates no frame, registers no event, adds
    no SavedVariables; the only new global is LibStub."""
    lua = bare()
    lua.execute("CF, RE = 0, 0; function CreateFrame() CF = CF + 1 return "
                "setmetatable({}, {__index = function() return function() RE = RE + 1 end end}) end")
    before = set(lua.globals().keys())
    run_file(lua, LIBSTUB_SRC)
    run_file(lua, LIB_SRC)
    after = set(lua.globals().keys())
    assert after - before == {"LibStub"}
    assert lua.globals()["CF"] == 0 and lua.globals()["RE"] == 0
    assert lua.globals()["Ironledger_CaptureDB"] is None and lua.globals()["Ironledger_WalkDB"] is None


def test_libstub_answers_nil_silently_and_errors_when_not_silent():
    """[RED] D4: a library nobody loaded answers nil to a silent fetch and raises, naming the
    library, to a plain one."""
    lua = bare()
    run_file(lua, LIBSTUB_SRC)
    assert lua.eval("(LibStub('LibCaptureTooltip-1.0', true))") is None
    ok, msg = lua.eval("function() local ok, e = pcall(LibStub, 'LibCaptureTooltip-1.0') "
                       "return ok, tostring(e) end")()
    assert ok is False
    assert "LibCaptureTooltip-1.0" in msg


def test_ironledger_capture_without_the_library_keeps_its_other_captures():
    """[RED] ADR 0331: with the library not loaded, Ironledger_Capture still boots and its other
    captures run; only the tooltip parts are unavailable."""
    files = [p for p in addon_files_from_toc() if "LibCaptureTooltip" not in p.name]
    a = load_addon(client="forever", addon_path=files)
    a.set_money(12345)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Quarterstaff")])
    a.login()
    flush(a, 4)
    assert a.db().get("v") == SCHEMA_VERSION
    assert a.char()
    assert a.g.Ironledger_WalkAPI is None   # ADR 0382 D2: Ironledger_Capture never walks
    assert a.link_tooltips() is None


# ══════════════════════════════════════════════════════════════════════════════
# Minor semantics
# ══════════════════════════════════════════════════════════════════════════════
def test_equal_minor_loaded_second_is_a_noop():
    """[RED] D5/D7: a second copy at the same minor changes nothing."""
    a = boot()
    lib = lib_of(a)
    minor0 = a.lib_minor()
    lib["__marker"] = "first"
    lib.requestOnce(42, "walk")
    fn_before = lib.buildTooltipLines
    src = with_minor(LIB_SRC.read_text(), minor0) + \
        "\nlib.buildTooltipLines = function() return {'CLOBBERED'}, false end\nlib.__marker = 'second'\n"
    a.load_extra_lua(src)
    assert rawequal(a, a.lib(), lib)
    assert a.lib_minor() == minor0
    assert lib["__marker"] == "first"
    assert rawequal(a, lib.buildTooltipLines, fn_before)
    assert lib.requested(42) is True


def test_lower_minor_loaded_second_is_a_noop():
    """[RED] D5/D7: the real library loaded after a higher minor is a no-op."""
    lua = bare()
    run_file(lua, LIBSTUB_SRC)
    run_src(lua, "local l = LibStub:NewLibrary('LibCaptureTooltip-1.0', 99); l.__marker = 'kept'")
    run_file(lua, LIB_SRC)
    assert lua.eval("LibStub('LibCaptureTooltip-1.0').__marker") == "kept"
    assert lua.eval("LibStub('LibCaptureTooltip-1.0').buildTooltipLines") is None
    assert lua.eval("LibStub.minors['LibCaptureTooltip-1.0']") == 99


def test_higher_minor_upgrades_in_place_keeping_the_request_set():
    """[RED] D2/D5: a higher minor upgrades the SAME table and keeps the session's requests."""
    a = boot()
    lib = lib_of(a)
    minor0 = int(a.lib_minor())
    lib.requestOnce(77, "walk")
    src = with_minor(LIB_SRC.read_text(), minor0 + 1) + "\nlib.__v2 = true\n"
    a.load_extra_lua(src)
    assert rawequal(a, a.lib(), lib)
    assert lib["__v2"] is True
    assert int(a.lib_minor()) == minor0 + 1
    assert lib.requested(77) is True
    lib.requestOnce(77, "link")
    assert a.item_load_requests().count(77) == 1


# ══════════════════════════════════════════════════════════════════════════════
# Request set
# ══════════════════════════════════════════════════════════════════════════════
def _link_boot(product):
    a = boot(ironledger_walk=True)
    a.set_item_data_cached(4566, True)
    a.set_item_data_cached(product, False)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_link_tooltip_data(LINK, [line("Host"), nested(product)])
    return a


def test_request_set_is_one_set_across_walk_and_link():
    """[RED] D2: an item is requested at most once per session whichever consumer asks
    first."""
    a = _link_boot(300)
    lib = lib_of(a)
    a.login()
    flush(a, 2)
    lib.requestOnce(300, "walk")
    assert a.item_load_requests().count(300) == 1
    assert lib.requested(300) is True
    lib.requestOnce(301, "walk")
    assert a.item_load_requests().count(301) == 1
    assert len(a.item_load_requests()) == 2

    b = _link_boot(300)
    libb = lib_of(b)
    libb.requestOnce(300, "walk")
    b.login()
    flush(b, 2)
    assert b.item_load_requests().count(300) == 1
    assert libb.requested(300) is True


def test_request_set_resets_on_reload():
    """[RED] D2: the set lives for one Lua state; a reload starts a new session."""
    a = boot()
    lib1 = lib_of(a)
    lib1.requestOnce(555, "link")
    assert a.item_load_requests().count(555) == 1
    a.reload()
    lib2 = lib_of(a)
    assert not rawequal(a, lib1, lib2)
    lib2.requestOnce(555, "link")
    assert a.item_load_requests().count(555) == 2


def test_request_once_boundaries():
    """[RED] D2: first call requests, repeats are no-ops, ids are independent, a nil id
    records nothing and raises nothing."""
    a = boot()
    lib = lib_of(a)
    for _ in range(3):
        lib.requestOnce(1, "walk")
    lib.requestOnce(2, "link")
    assert a.item_load_requests() == [1, 2]
    ok = a.lua.eval("function(lib) return (pcall(lib.requestOnce, nil, 'walk')) end")(lib)
    assert ok is True
    assert a.item_load_requests() == [1, 2]
    assert lib.requested(1) is True and lib.requested(2) is True
    assert lib.requested(3) is False
    assert lib.requested(None) is False
    lib.requestOnce(3, "walk")
    assert a.item_load_requests() == [1, 2, 3]


# ══════════════════════════════════════════════════════════════════════════════
# Engine
# ══════════════════════════════════════════════════════════════════════════════
def test_attempt_stores_once_after_two_stable_reads():
    """[RED] 0374 D5: the first read is never stored, the second equal read stores once, the
    key then stays finished; no skip is reported."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(200, True)
    s = spy(a)
    read = reader(a, s, STABLE)
    assert attempt(a, lib, s, "200", 200, read) is False
    assert len(s.stored) == 0
    assert attempt(a, lib, s, "200", 200, read) is True
    assert len(s.stored) == 1
    assert attempt(a, lib, s, "200", 200, read) is True
    assert len(s.stored) == 1
    assert skips(s) == []
    assert s.reads == 2


def test_attempt_unstable_reports_onskip_once_at_max_attempts():
    """[RED] 0374 D5: an unstable key finishes on exactly the 25th counted read, reports
    `unstable` once, and is never read again."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(9, True)
    s = spy(a)
    read = reader(a, s, "return {lines={{leftText='n' .. s.reads}}}")
    results = [attempt(a, lib, s, "9", 9, read, timed=False) for _ in range(30)]
    assert results[:24] == [False] * 24
    assert results[24:] == [True] * 6
    assert skips(s) == [("9", "unstable")]
    assert len(s.stored) == 0
    assert s.reads == 25


def test_each_skip_reason_reaches_onskip_and_nothing_is_written():
    """[RED] 0374 D5 / 0376: placeholder, spell, no_tooltip, not_loaded and (through refuse)
    not_found each reach onSkip exactly once; the library writes no SavedVariables."""
    a = boot()
    lib = lib_of(a)
    before = a.saved_variables_text()
    S = Addon.FOREVER_CLIENT_STRINGS

    def drive(key, id_, body, n=25):
        s = spy(a)
        read = reader(a, s, body)
        for _ in range(n):
            attempt(a, lib, s, key, id_, read)
        return skips(s), s

    a.set_item_data_cached(10, True)
    got, s = drive("10", 10, "return {lines={{leftText='%s'}}}" % S["RETRIEVING_ITEM_INFO"])
    assert got == [("10", "placeholder")] and len(s.stored) == 0

    a.set_item_data_cached(11, True)
    a.set_item_use_spell(11, 555)
    got, _s = drive("11", 11, STABLE)
    assert got == [("11", "spell")]

    a.set_item_data_cached(12, True)
    got, _s = drive("12", 12, "return nil")
    assert got == [("12", "no_tooltip")]

    # not_loaded: an uncached walk id that nobody answers
    a.set_item_data_cached(13, False)
    s = spy(a)
    read = reader(a, s, STABLE)
    lib.requestOnce(13, "walk")
    for _ in range(25):
        lib.tick("walk")
    assert attempt(a, lib, s, "13", 13, read) is True
    assert skips(s) == [("13", "not_loaded")]

    # not_found: the client refuses a product a host names
    a.set_item_data_cached(14, True)
    a.set_item_data_cached(904, False)
    s = spy(a)
    read = reader(a, s, "return {lines={{leftText='Host'},{leftText='',tooltipType=0,tooltipID=904}}}")
    attempt(a, lib, s, "14", 14, read)
    assert lib.refuse(904) is True
    assert skips(s) == [("14", "not_found")]

    assert a.saved_variables_text() == before


def test_not_loaded_expires_on_its_own_owners_clock():
    """[RED] 0376 D3: another owner's ticks never age a request; the 25th tick of its own
    owner does."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(902, False)
    s = spy(a)
    read = reader(a, s, STABLE)
    lib.requestOnce(902, "walk")
    for _ in range(24):
        lib.tick("link")
        assert attempt(a, lib, s, "902", 902, read) is False
    for _ in range(24):
        lib.tick("walk")
        assert attempt(a, lib, s, "902", 902, read) is False
    assert skips(s) == []
    lib.tick("walk")
    assert attempt(a, lib, s, "902", 902, read) is True
    assert skips(s) == [("902", "not_loaded")]
    assert lib.productState(902, "walk") == "not_loaded"


def test_refused_product_fails_every_waiting_host_once_across_owners():
    """[RED] 0376 D3/D7 + D2: a refused product ends every host awaiting it, whichever owner,
    once each, with one request for the product."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(903, True)
    a.set_item_data_cached(905, True)
    a.set_item_data_cached(904, False)
    body = "return {lines={{leftText='Host'},{leftText='',tooltipType=0,tooltipID=904}}}"
    s1, s2 = spy(a), spy(a)
    r1, r2 = reader(a, s1, body), reader(a, s2, body)
    assert attempt(a, lib, s1, "903", 903, r1, owner="walk", timed=True) is False
    assert attempt(a, lib, s2, "item:905", 905, r2, owner="link", timed=False) is False
    assert a.item_load_requests().count(904) == 1
    assert lib.refuse(904) is True
    assert skips(s1) == [("903", "not_found")] and s1.fails == 1
    assert skips(s2) == [("item:905", "not_found")] and s2.fails == 1
    assert lib.refuse(904) is False
    assert skips(s1) == [("903", "not_found")] and skips(s2) == [("item:905", "not_found")]
    assert a.item_load_requests().count(904) == 1


def test_secret_answer_finishes_without_store_or_skip():
    """[RED] 0332 D1: a secret value finishes the key with neither a store nor a skip."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(906, True)
    s = spy(a)
    read = a.lua.eval("function(s) return function() s.reads = s.reads + 1 "
                      "return {lines={{leftText='ok'},{leftText=MOCK.SECRET_VALUE}}} end end")(s)
    assert attempt(a, lib, s, "906", 906, read) is True
    assert len(s.stored) == 0 and skips(s) == []
    assert attempt(a, lib, s, "906", 906, read) is True
    assert s.reads == 1


def test_build_tooltip_lines_contract_matches_today():
    """[RED] D1/0379: the library's mapping has today's shape (inputs and outputs lifted from
    the existing item-tooltip and Legacy specs)."""
    a = boot()
    lib = lib_of(a)

    def run(raw):
        lines, secret = lib.buildTooltipLines(a._py_to_lua(raw))
        return (_to_py(lines) if lines is not None else None), bool(secret)

    assert run([{"leftText": "ok", "rightText": "r"}]) == ({1: {"left": "ok", "right": "r"}}, False)
    white = {"r": 1.0, "g": 1.0, "b": 1.0}
    assert run([line("Copper Ore", leftColor=white)]) == (
        {1: {"left": "Copper Ore", "leftColor": "ffffff"}}, False)
    mixin = a.color_mixin(1, 0.8235294222831726, 0)
    lines, secret = lib.buildTooltipLines(a.lua.eval("function(c) return {{leftText='x', leftColor=c}} end")(mixin))
    assert secret is False and _to_py(lines) == {1: {"left": "x", "leftColor": "ffd200"}}
    assert run([]) == ({}, False) or run([]) == ([], False)
    assert run([{"leftText": "ok"}, {"leftText": a.g.MOCK.SECRET_VALUE}]) == (None, True)
    ok = a.lua.eval("function(lib) return (pcall(lib.buildTooltipLines, "
                    "{{}, {leftColor = 'zz', args = 5}})) end")(lib)
    assert ok is True


def test_strings_report_and_client_string():
    """[RED] 0374 D6: the seven client strings are library-owned; absent and empty ones are
    missing, in STRING_NAMES order."""
    a = boot()
    lib = lib_of(a)
    names = [lib.STRING_NAMES[i] for i in range(1, len(lib.STRING_NAMES) + 1)]
    assert sorted(names) == sorted(Addon.FOREVER_CLIENT_STRINGS)
    assert len(names) == 7
    values, missing = lib.stringsReport()
    assert _to_py(values) == Addon.FOREVER_CLIENT_STRINGS
    assert _to_py(missing) in ({}, [])
    assert lib.clientString("RETRIEVING_ITEM_INFO") == "Retrieving item information"
    a.set_client_string(names[0], None)
    a.set_client_string(names[3], "")
    values, missing = lib.stringsReport()
    miss = _to_py(missing)
    assert [miss[k] for k in sorted(miss)] == [names[0], names[3]]
    assert names[0] not in _to_py(values) and names[3] not in _to_py(values)
    assert lib.clientString(names[0]) is None and lib.clientString(names[3]) is None
    for n in names:
        a.set_client_string(n, None)
    assert lib.hasPlaceholder(a._py_to_lua([{"left": "Copper Ore"}, {"left": "Mining"}])) is False


# ══════════════════════════════════════════════════════════════════════════════
# Consumers through the library
# ══════════════════════════════════════════════════════════════════════════════
def _legacy_boot(lines):
    a = boot()
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 11, 16, 5)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "spell_id": 12345}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_trait_entry_tooltip(137371, 5, lines)
    return a


LEGACY_TREES_STAGE = """
    Constants.LegacyConsts = { LEGACY_TREE_PROFESSIONS_ID = 1187,
        LEGACY_TREE_ADVENTURE_ID = 1188, LEGACY_TREE_PROGRESSION_ID = 1189,
        LEGACY_POINTS_TRAIT_CURRENCY_ID = 4225 }
    C_Traits.GetConfigIDByTreeID = function(t) return t + 1000 end
    C_Traits.GetTreeNodes = function(t) if t == 1187 then return { 10 } end return {} end
    C_Traits.GetNodeInfo = function(cfg, n)
        if n == 10 then return { ID = 10, maxRanks = 2, entryIDs = { 20 } } end
    end
    C_Traits.GetEntryInfo = function(cfg, e)
        if e == 20 then return { definitionID = 30, maxRanks = 2 } end
    end
    C_Traits.GetDefinitionInfo = function(d) if d == 30 then return { spellID = 40 } end end
    C_Spell.GetSpellName = function(s) if s == 40 then return "Legacy Spell" end end
    C_Spell.GetSpellTexture = function(s) if s == 40 then return 999 end end
    C_TooltipInfo.GetTraitEntry = function(e, r)
        return { lines = { { leftText = "Passive" } } }
    end
"""


def _run_legacy_trees(a):
    a.lua.execute(LEGACY_TREES_STAGE)
    a.g.Ironledger_Walk.Refresh()
    a.g.Ironledger_Walk.startKind("legacy_trees")
    a.ironledger_walk_drain("legacy_trees")


def test_legacy_walk_resolves_the_mapping_through_the_library():
    """[RED] 0379/D1 x 0382 D8: Ironledger_Walk's legacy_trees walk maps every rank's text through
    the library at call time (patching the shared table changes its output); unpatched output
    is the library's own mapped lines. (Legacy.lua no longer captures node text: D10.)"""
    plain = boot(ironledger_walk=True)
    _run_legacy_trees(plain)
    assert plain.ironledger_walk_walk("legacy_trees")["data"]["entry:20"]["texts"][2] == {
        1: {"left": "Passive"}}

    a = boot(ironledger_walk=True)
    lib = lib_of(a)
    a.lua.execute("MARK_CALLS = 0")
    lib["buildTooltipLines"] = a.lua.eval(
        "function(raw) MARK_CALLS = MARK_CALLS + 1 return {{left='MARK'}}, false end")
    _run_legacy_trees(a)
    texts = a.ironledger_walk_walk("legacy_trees")["data"]["entry:20"]["texts"]
    assert texts == {1: {1: {"left": "MARK"}}, 2: {1: {"left": "MARK"}}, 3: {1: {"left": "MARK"}}}
    assert a.g.MARK_CALLS == 3   # ranks 0..2 of the one entry


def test_two_addon_boot_ironledger_walk_walk_still_completes():
    """[RED] 0381 D6 x 0382 D2: with both addons loaded (two library copies) Ironledger_Walk's item
    walk captures two cached stable items into its own walk record with no duplicate request."""
    a = load_addon(client="forever", item_list=[1001, 1002],
                   ironledger_walk=True, start_walk=True)
    lib_of(a)
    for i in (1001, 1002):
        a.set_item_data_cached(i, True)
        a.set_tooltip_data(i, [line("Item %d" % i)])
    a.login()
    flush(a, 4)
    tt = a.item_tooltips(BUILD)
    assert tt is not None and set(tt) == {1001, 1002}
    assert "itemTooltips" not in a.db()
    assert tt[1001]["lines"] == {1: {"left": "Item 1001"}}
    assert tt[1002]["lines"] == {1: {"left": "Item 1002"}}
    reqs = a.item_load_requests()
    assert len(reqs) == len(set(reqs))
    assert lib_of(a).requested(1001) is True
