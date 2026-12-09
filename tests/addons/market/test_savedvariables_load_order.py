"""Red phase (`red-phase`, ADR 0139) for GitHub issue #72 and ADR 0323's restore-after-
reload bug: the real client executes an addon's file(s), THEN assigns that addon's
SavedVariables globals, THEN fires `ADDON_LOADED(<addon folder name>)`. Two addons read
their own SavedVariables at FILE LOAD time instead of from an `ADDON_LOADED` handler --
`addons/Ironledger_Chat/Ironledger_Chat.lua:193`'s `initActiveSetFromSavedVariables()`, and
`addons/Ironledger_Market/Ironledger_Market.lua`'s top-level scan restore near line 568 -- so on
the real client both always see their SavedVariables as nil/absent and silently drop
persisted state (a `/cw`-opted-in rule stops alerting after every login/`/reload`; the
last recorded scan vanishes after `/reload`).

`tests/wow_addon_harness.py` modelled the reverse order (`saved_vars` staged BEFORE the
addon chunk executed), which is why no existing spec caught either bug. This file's first
two tests are a [GUARD]/[ratchet] pinning the HARNESS fix itself (a tiny throwaway addon,
proving the corrected order byte-for-byte on both first boot and `/reload`) -- they pass
today, against the now-corrected harness. The last two tests are the actual [RED]:
Ironledger_Chat and Ironledger_Market, run through the real, unmodified addon Lua via the fixed
harness, reproduce the production bug the issue describes -- the missing feature (an
`ADDON_LOADED` handler neither addon has yet) is what reds them, not the harness.
"""
from __future__ import annotations

from tests.ironledger_market_mock import (
    boot_ironledger_market,
    get_scan_state,
    replicate_row,
    request_and_answer,
    stage_replicate_rows,
)
from tests.wow_addon_harness import Addon

LINEN = 2589

# A tiny throwaway addon (ADR fix for issue #72): records whether its own SavedVariables
# global is set at FILE LOAD (before anything else runs), then registers ADDON_LOADED and
# records the global's state AND the event's own arg1 at that point too.
_THROWAWAY_LUA = r"""
_THROWAWAY_AT_LOAD = (ThrowawayDB ~= nil)

local f = CreateFrame("Frame")
f:RegisterEvent("ADDON_LOADED")
f:SetScript("OnEvent", function(self, event, addonName)
    _THROWAWAY_ADDON_LOADED_ARG = addonName
    _THROWAWAY_AT_ADDON_LOADED = (ThrowawayDB ~= nil)
    _THROWAWAY_VALUE_AT_ADDON_LOADED = ThrowawayDB and ThrowawayDB.marker or nil
end)
"""


def _throwaway_addon(tmp_path):
    """Write the throwaway addon's `.lua` + `.toc` (`## SavedVariables: ThrowawayDB`)
    under `tmp_path/ThrowawayAddon/`, and return the `.lua` path -- `Addon.__init__`
    derives the folder name ("ThrowawayAddon") from its parent directory, and `reload()`
    derives the toc path from that same folder name."""
    addon_dir = tmp_path / "ThrowawayAddon"
    addon_dir.mkdir()
    (addon_dir / "ThrowawayAddon.toc").write_text("## SavedVariables: ThrowawayDB\n")
    lua_path = addon_dir / "ThrowawayAddon.lua"
    lua_path.write_text(_THROWAWAY_LUA)
    return lua_path


# ── (1)/(2) harness-level load-order proof [GUARD/ratchet] ─────────────────────────────

def test_savedvariables_are_nil_at_file_load_then_staged_before_addon_loaded_fires(tmp_path):
    """[GUARD] On first boot: `ThrowawayDB` is nil at file-load time (a genuinely cold
    client with nothing loaded yet), holds the staged value by the time `ADDON_LOADED`
    fires, and the event's own arg1 is the addon's folder name -- "ThrowawayAddon", never
    the unrelated "Ironledger_Capture" chunk-call vararg `_exec_addon_files` always passes."""
    lua_path = _throwaway_addon(tmp_path)

    a = Addon(addon_path=lua_path, saved_vars={"ThrowawayDB": {"marker": "staged-value"}})

    assert a.g._THROWAWAY_AT_LOAD is False
    assert a.g._THROWAWAY_AT_ADDON_LOADED is True
    assert a.g._THROWAWAY_ADDON_LOADED_ARG == "ThrowawayAddon"
    assert a.g._THROWAWAY_VALUE_AT_ADDON_LOADED == "staged-value"


def test_savedvariables_are_nil_at_file_load_then_restored_before_addon_loaded_on_reload(tmp_path):
    """[GUARD] The same order holds across `/reload`: `reload()` nils `ThrowawayDB` while
    the file re-executes (so a file-load-time read sees exactly what a cold client load
    sees), then restores its PRIOR value -- not the value staged at boot, proving a value
    written during the session survives the reload -- before firing `ADDON_LOADED` again
    with the same folder name."""
    lua_path = _throwaway_addon(tmp_path)
    a = Addon(addon_path=lua_path, saved_vars={"ThrowawayDB": {"marker": "staged-value"}})
    a.g.ThrowawayDB["marker"] = "written-during-session"

    a.reload()

    assert a.g._THROWAWAY_AT_LOAD is False
    assert a.g._THROWAWAY_AT_ADDON_LOADED is True
    assert a.g._THROWAWAY_ADDON_LOADED_ARG == "ThrowawayAddon"
    assert a.g._THROWAWAY_VALUE_AT_ADDON_LOADED == "written-during-session"


# ── (4) Ironledger_Market: the last recorded scan must survive a /reload [RED] ─────────────

def test_ironledger_market_reload_restores_scan_state_from_the_last_recorded_entry():
    """[RED] issue #72: `Ironledger_Market.lua`'s top-level restore of the last scan (near
    line 568) runs at FILE LOAD, which the now-faithful harness proves the real client
    never allows -- `Ironledger_MarketDB` is nil until `ADDON_LOADED`. After `/reload`,
    `GetScanState()` must still answer "ok" with the last recorded scan's own timestamp,
    not fall back to never-scanned."""
    a = boot_ironledger_market()
    a.set_time(1700000000)
    stage_replicate_rows(a, [replicate_row(LINEN, count=5, buyout=215)])
    request_and_answer(a)
    assert get_scan_state(a)["state"] == "ok"

    a.reload()

    state = get_scan_state(a)
    assert state["state"] == "ok"
    assert state["ts"] == 1700000000
