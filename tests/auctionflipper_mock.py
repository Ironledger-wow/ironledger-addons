"""Shared test infrastructure for ADR 0291 (`addons/AuctionFlipper/`) — RED phase
(`red-phase`, ADR 0139), authoring the synthesized/ratified `0291_red_plan.md` §3.2.

**CORRECTION PASS (2026-08-26):** the original version of this module was written from a
prose description of AHDB's API and invented FOUR data shapes that do not exist — all 180
tests it drove passed against an AHDB that never ships, in-game. This version is rebuilt
against **ground truth**: `tests/fixtures/ahdb_savedvars_shapes.json` (excerpted verbatim
from the operator's live `AuctionDB.lua` SavedVariables) and the installed AHDB v1.09.0
source (`MoLib/MoLibAH.lua`), not a description of it. `tests/test_auctionflipper_mock_fidelity.py`
pins the shapes below against that fixture directly, so this module can never silently
drift back to an invented one.

The four corrected shapes:

1. **A scan entry (`AuctionDBSaved.ah[i]`) has NO `items` field.** It is scalar CONTEXT
   only (`realm`/`faction`/`ts` here — the real entry also carries `count`/`itemsCount`/
   `elapsed`/… scalars this addon never reads, plus a private serialized `data` blob this
   addon must never parse). `add_scan()` below takes no items list.
2. **`AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID]` is keyed by AHDB's compressed v4key**
   (`"i7473?1030"`, `"i792:852"`, …), **never a numeric item id**, and carries the item
   UNIVERSE + the vendor price both — this table, not the scan entry, is what `Stage()`
   must walk. `_count_`/`_infoCount_` are AHDB's own housekeeping meta keys
   (`MoLibAH.lua:76,91,195-196`), present from the start exactly as `InitItemDB` leaves
   them — a `Stage()` that doesn't skip them is exercised. A KNOWN entry is the CSV
   `"<sellPrice>,<stackCount>,<classID>,<subClassID>,<rarity>,<minLevel><itemLink>"` (no
   separator before the link); an UNCACHED entry (`GetItemInfo` never resolved) is a BARE
   link string, which always starts with `"|"` (AHDB's own `HasItemInfo` discriminator).
   `set_item_db_known`/`set_item_db_bare` DERIVE a v4key from `item_id` (`_v4key`) rather
   than taking one as a numeric key directly.
3. **`AuctionDB:AHGetAuctionInfoByLink(link)` returns ONE TABLE, never a tuple:**
   `{found, ts, quantity, numAuctions, numSellers, minBid, minBuyout, rawData}`, or
   `{error="UNKNOWN_ITEM"}`/`{error="INVALID_ITEM_LINK"}`, or `{found=false}`. The mock's
   accessor AGGREGATES this live from the staged `rawData` ladder — exactly as the real
   `MoLibAH.lua:111-169` does — rather than trusting a caller-supplied aggregate, so a
   stack's RAW total buyout and AHDB's own ROUNDED per-unit `minBuyout` can genuinely
   differ (the case plan test 9 exercises) without this mock having to fake the
   discrepancy by hand.
4. **`rawData` is keyed by SELLER (always `""` in Classic Era), and each seller's
   auctions are an array of comma-packed strings** `"timeleft,itemCount,minBid,
   buyoutPrice,curBid"`, with a trailing ZERO field rendered EMPTY (`AuctionDB.lua`'s own
   `zeroToEmpty`) rather than a literal `"0"` — `extractAuctionData` (real
   `MoLibAH.lua:530`, reproduced verbatim below) turns an empty field back into `nil`,
   never a fabricated `0`. `set_ladder()` below stages ONE auction per call (every plan
   test buys exactly one listing per press, so one auction is the whole ladder a
   candidate is evaluated against).

Scoped to THESE specs, deliberately NOT folded into the Ironledger_Capture harness
(`tests/wow_addon_harness.py`): this feature's WoW API surface (the AHDB accessors, the
live "list" browse results QueryAuctionItems/PlaceAuctionBid work against) is unrelated
to Ironledger_Capture's SavedVariables capture, and bolting it onto that already-large
module would grow it for a concern only these specs exercise. It DOES reuse
`wow_addon_harness.Addon`/`_to_py` — the generic mock client (`CreateFrame`/`FIRE`/
`IS_REGISTERED`, `C_Timer`, `GetMoney`/`MOCK_SET_MONEY`, `GetRealmName`/`MOCK_SET_REALM`,
`UnitFactionGroup` -> "Alliance") is already addon-agnostic, and `Addon.__init__`/
`Addon.reload` now take an `addon_path` (ADR 0291's harness addition #1) so a SECOND
addon file boots into that same generic mock client, in its own fresh `LuaRuntime`
(every `Addon()` already gets one — no cross-contamination with Ironledger_Capture specs).

Remaining (unaffected by the correction) mocked surfaces:
  * `GetNumAuctionItems("list")` / `GetAuctionItemInfo("list", i)` /
    `GetAuctionItemLink("list", i)` are the LIVE browse results `Verify()`/`Execute()`
    read — same positional `GetAuctionItemInfo` shape as `test_addon_bids.py`'s
    `_BID_MOCK` / `test_addon_auction_endings.py`'s `_AUCTION_MOCK` (this module follows
    that idiom, per the plan). Already faithful to the real client (see the source's own
    "doc" comment at `MoLibAH.lua:7-9`) — not one of the four corrected shapes.
  * `QueryAuctionItems(...)` / `CanSendAuctionQuery()` mirror the Ironledger_Capture
    owner/bidder specs' idiom: a call-recording no-op + a settable throttle gate.
  * `PlaceAuctionBid(type, index, amount)` records every call's args, so a spec can
    assert the call COUNT (zero, or exactly one) and its exact arguments — the addon's
    ONLY spend surface (D4).
  * `AuctionDB.AHendOfScanCB` (D10): the pre-existing MoLib override point
    (`MoLibAH.lua:787`, itself overridden by AHDB at `AuctionDB.lua:411`), invoked by
    AHDB after a sweep's scan entry is written (`MoLibAH.lua:760`). A call-recording
    no-op so a D10 spec can prove the addon's wrap calls THROUGH to it.

**ADR 0306 additions** (`tests/test_auctionflipper_selection.py`): `AuctionDB.waitingForAH`/
`AHinDump` (AHDB's own scan-in-flight flags D3's guard reads, staged via
`set_waiting_for_ah`/`set_ah_in_dump`) and `MOCK_FLIPPER_CLICK_ROW(i)` (drives the row
widget's REAL registered OnClick via `MOCK_FRAME_BY_NAME("AuctionFlipperRow"..i):Click()`,
never a direct call to `AuctionFlipper.OnRowClick` -- `click_row` below). Corrects 0305's own
Context, which blamed the shared `CanSendAuctionQuery` throttle for the incident; the real
mechanism (verified against installed AHDB source) is `waitingForAH`/`AHinDump`, a DISTINCT
pair this addon never gated on before 0306.

**ADR 0306 D6 additions** (`tests/test_auctionflipper_window_render.py`): the missing window
render -- the state line (`window.stateText`) and the row marker's colour
(`row.nameText`, an ADDITIONAL field reference onto the SAME FontString `rowName[i]`
already holds, per the ratified interface). Four Lua helpers, each following the
`MOCK_FLIPPER_SCAN_AGE_TEXT` idiom exactly (look the frame up, discriminate the harness's
self-returning `_noop` widget stand-in via `getmetatable(fs).__call`):
`MOCK_FLIPPER_STATE_LINE_TEXT`/`MOCK_FLIPPER_STATE_LINE_COLOR` (`state_line_text`/
`state_line_color` below) and `MOCK_FLIPPER_ROW_NAME_TEXT`/`MOCK_FLIPPER_ROW_NAME_COLOR`
(`row_name_text`/`row_name_color` below). The colour pair returns a Lua ARRAY TABLE
(`{r, g, b}`), never a bare multi-return -- lupa truncates multi-returns across the
Python/Lua boundary, so returning one avoids that trap by construction -- and `nil` when
`SetTextColor` was never called at all, distinguished from an explicit white `(1, 1, 1)`
via the harness's new `SetTextColor`/`GetTextColor` addition to `CreateFrame`'s mock frame
(`tests/wow_addon_harness.py`).
"""
from __future__ import annotations

from pathlib import Path

from tests.suite_defaults import REALM, REALM_ID
from tests.wow_addon_harness import Addon, _to_py, lua_type, load_client_profile

_ADDONS_ROOT = Path(__file__).resolve().parent.parent / "addons"
# ADR 0323 D1: AuctionFlipper moves under the Ironledger_Market foundation's `Features/`
# directory; `addons/AuctionFlipper/` is retired (green phase). Booting these two
# paths together (via `Addon`'s new list-form `addon_path`, ADR 0323 harness addition
# 1) is `boot_flipper()`'s job below — every test in this module still calls that one
# function, so re-pointing it here is the whole migration for this file.
FOUNDATION_ADDON = _ADDONS_ROOT / "Ironledger_Market" / "Ironledger_Market.lua"
FLIPPER_ADDON = _ADDONS_ROOT / "Ironledger_Market" / "Features" / "AuctionFlipper.lua"

# Templated from the named client profile's `project_id` (ADR 0321 D6) — only needs to
# match between the `AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID]` key the mock builds
# and the key the addon computes off the same global, exactly as the real client's
# WOW_PROJECT_ID constant does for AHDB itself. `WOW_PROJECT_ID` (the module constant,
# still 2 today via the default "classic_era" profile) is kept for backward
# compatibility — `tests/test_auctionflipper_mock_fidelity.py` imports it directly.
WOW_PROJECT_ID = load_client_profile("classic_era")["project_id"]

# The flipper-window drivers (row clicks, state line), kept apart from the AHDB
# surface so a modern-client boot (ADR 0323: no AHDB there) can still drive and read
# the flipper's real window.
ROW_CLICK_LUA = r"""
-- ADR 0306 D1: drive the REAL registered OnClick on the row widget named
-- "AuctionFlipperRow"..i, via the SAME Click() a real mouse click would invoke --
-- never calling AuctionFlipper.OnRowClick directly, so a spec through this accessor
-- proves the widget is genuinely wired, not bypassed. Returns false (a safe no-op)
-- when that row frame doesn't exist at all -- either the row slot index is out of the
-- window's own range, or (today, RED) the addon hasn't built clickable row widgets
-- yet.
function MOCK_FLIPPER_CLICK_ROW(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return false end
    f:Click()
    return true
end

-- ADR 0318 D2: the mirror-image right-click drive -- SAME lookup/return-false-on-missing
-- idiom as MOCK_FLIPPER_CLICK_ROW above, but via the REAL "RightButton" gesture the
-- harness's now button-aware Click() accepts (tests/wow_addon_harness.py), never a
-- direct call to AuctionFlipper.OnRowClick.
function MOCK_FLIPPER_RIGHT_CLICK_ROW(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return false end
    f:Click("RightButton")
    return true
end

-- ADR 0306 D6: read the state-line FontString `window.stateText` -- SAME lookup +
-- discriminator as `MOCK_FLIPPER_SCAN_AGE_TEXT` above (a real FontString's mock table
-- is only indexable; the harness's self-returning `_noop` stand-in is ALSO callable, so
-- checking the resolved value's own metatable for `__call` is what tells them apart).
-- `nil` when the window doesn't exist, the field was never assigned (today, RED), or it
-- resolved to the `_noop` stand-in.
function MOCK_FLIPPER_STATE_LINE_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.stateText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end   -- the _noop stand-in, not a real FontString
    return fs:GetText()
end

-- ADR 0306 D6: the state line's colour. SAME lookup/discriminator as
-- `MOCK_FLIPPER_STATE_LINE_TEXT` above, then reads the harness's `SetTextColor`
-- addition's own `_color` field directly (a PLAIN table field, never routed through
-- `_frame_mt`'s metatable, so an absent `_color` is a genuine "SetTextColor was never
-- called" rather than a stand-in false positive) -- `nil` in that case, distinguished
-- from an explicit white `(1, 1, 1)`. Returns an ARRAY TABLE `{r, g, b}`, never a bare
-- multi-return: lupa truncates multi-returns crossing the Python/Lua boundary, so a
-- bare `return r, g, b` here would silently drop `g`/`b` on the Python side.
function MOCK_FLIPPER_STATE_LINE_COLOR()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.stateText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    if type(fs._color) ~= "table" then return nil end
    return { fs._color[1], fs._color[2], fs._color[3] }
end

-- ADR 0305 D3 / ADR 0322 R5: read the Buy button's REAL Enable/Disable state (harness
-- addition: Enable/Disable/IsEnabled on CreateFrame's mock frame, defaulting
-- `_enabled = true`) rather than any state the addon's Lua table happens to carry --
-- this is what proves a genuine `:Disable()`/`:Enable()` call reached the button, not
-- merely that some Lua field computed correctly. `true` when the window/button was
-- never built yet, matching a real button's default-enabled state. Lives here (the
-- SHARED `ROW_CLICK_LUA` prelude, embedded under BOTH arms via `_FLIPPER_MOCK_TEMPLATE`'s
-- `__ROW_CLICK_LUA__` placeholder AND loaded directly for a modern/forever boot) rather
-- than duplicated per arm: the Buy button is generic (`AuctionFlipperWindow.buyButton`),
-- not an AHDB-specific shape, so ADR 0322's modern-arm Buy-button specs need the SAME
-- accessor the legacy-arm specs already had.
function MOCK_FLIPPER_BUY_BUTTON_ENABLED()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return true end
    local btn = w.buyButton
    if type(btn) ~= "table" or type(btn.IsEnabled) ~= "function" then return true end
    return btn:IsEnabled() and true or false
end

-- ADR 0306 D7/Ruling 4 / ADR 0322 R5: read the Buy button's REAL text, mirroring the
-- `MOCK_FLIPPER_BUY_BUTTON_ENABLED` idiom's discriminator (a real button's `GetText`
-- must be a genuine function, never the harness's self-returning `_noop` widget
-- stand-in) -- but defaulting to `nil` (no window, no label) rather than a fallback
-- string, matching `MOCK_FLIPPER_SCAN_AGE_TEXT`'s "absent means nil" idiom, since a
-- spec pins the button's text to an EXACT string. Shared with the modern arm for the
-- same reason as `MOCK_FLIPPER_BUY_BUTTON_ENABLED` above.
function MOCK_FLIPPER_BUY_BUTTON_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local btn = w.buyButton
    if type(btn) ~= "table" or type(btn.GetText) ~= "function" then return nil end
    return btn:GetText()
end

-- ADR 0323 R7 harness fidelity fix (red-phase, ADR 0139), same shape as the R6 fix
-- immediately below: `MOCK_FLIPPER_ROW_NAME_TEXT` (ADR 0306 D6) was defined only in
-- `_FLIPPER_MOCK_TEMPLATE`'s own body (the legacy/Era AHDB mock), never in this shared
-- `ROW_CLICK_LUA` prelude -- so no modern ("forever") boot has ever had it either. R7's
-- own grouped-item tests are the FIRST to read a row's name text on the modern arm at
-- all, and without this they would TypeError on a missing global (a harness gap,
-- wrong-reason red) rather than reach a genuine assertion. Duplicated here VERBATIM
-- (never modified) -- harmless on a legacy boot, where `_FLIPPER_MOCK_TEMPLATE` still
-- also defines it (Lua simply reassigns the same global to an identical function a
-- second time).
function MOCK_FLIPPER_ROW_NAME_TEXT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.nameText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

-- ADR 0323 R6 harness fidelity fix: `MOCK_FLIPPER_SCAN_AGE_TEXT` (ADR 0291 D15) was
-- defined only in `_FLIPPER_MOCK_TEMPLATE`'s own body (the legacy/Era AHDB mock), never
-- in this shared `ROW_CLICK_LUA` prelude -- so no modern ("forever") boot has ever had
-- it. R6's own tests are the FIRST to read the scan-age label on the modern arm at all,
-- and without this they would TypeError on a missing global (a harness gap, wrong-reason
-- red) rather than reach a genuine assertion. Duplicated here VERBATIM (never modified)
-- -- harmless on a legacy boot, where `_FLIPPER_MOCK_TEMPLATE` still also defines it
-- (Lua simply reassigns the same global to an identical function a second time).
function MOCK_FLIPPER_SCAN_AGE_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.scanAgeText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end   -- the _noop stand-in, not a real FontString
    return fs:GetText()
end

-- ADR 0323 R6: read the new summary-line FontString `window.scanSummaryText` -- SAME
-- lookup + discriminator idiom as `MOCK_FLIPPER_SCAN_AGE_TEXT` above (a real
-- FontString's mock table is only indexable; the harness's self-returning `_noop`
-- stand-in is ALSO callable, so checking the resolved value's own metatable for
-- `__call` is what tells them apart). `nil` when the window doesn't exist, the field
-- was never assigned (today, RED -- the summary line does not exist yet), or it
-- resolved to the `_noop` stand-in. Shared with the modern arm (the only arm R6
-- applies to) for the same reason as the Buy-button accessors above: this prelude is
-- loaded for BOTH a legacy boot (embedded in `_FLIPPER_MOCK_TEMPLATE`) and a modern
-- boot (`marketscanner_mock.boot_market_scanner`, which loads `ROW_CLICK_LUA`
-- directly), so one accessor serves both, and the GUARD spec on Era simply finds the
-- field never created at all.
function MOCK_FLIPPER_SCAN_SUMMARY_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.scanSummaryText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end   -- the _noop stand-in, not a real FontString
    return fs:GetText()
end

-- ADR 0323 R7 (red-phase, ADR 0139): a row's INFO FontString text via `row.infoText`
-- -- the price/margin half of a row's display, the modern grouped-item counterpart
-- to `row.nameText`'s own field reference (`MOCK_FLIPPER_ROW_NAME_TEXT` above). SAME
-- lookup/discriminator idiom. `nil` when the row/field doesn't exist -- today (RED)
-- `rowInfo[i]` is never cross-referenced onto the row widget at all (only
-- `rowName[i]` gained that reference, under ADR 0306 D6), so this answers nil for
-- every row until that reference is added alongside it.
function MOCK_FLIPPER_ROW_INFO_TEXT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.infoText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

-- ADR 0323 R7 (red-phase, ADR 0139): the new scan-summary FontString's own TOP anchor
-- Y offset -- its FIRST recorded `SetPoint` call, read straight off the harness's own
-- `_points` recording (`tests/wow_addon_harness.py`'s `CreateFrame` mock frame, ADR
-- 0319 D13 harness addition 4) rather than a second, Python-side copy of the offset.
-- `nil` when the window/field doesn't exist or was never anchored at all.
function MOCK_FLIPPER_SCAN_SUMMARY_ANCHOR_Y()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.scanSummaryText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    local pts = fs._points
    if type(pts) ~= "table" then return nil end
    local p = pts[1]
    if not p then return nil end
    return p.y
end

-- ADR 0323 R12 (red-phase, ADR 0139): the Vendor Flips list's new header row -- four
-- FontStrings the window is expected to expose as window.headerItem/headerCount/
-- headerPrice/headerProfit. SAME lookup/discriminator idiom as every other window-level
-- FontString accessor above. `nil` when the window doesn't exist, the field was never
-- assigned (today, RED -- R12 has not been built yet), or it resolved to the harness's
-- `_noop` widget stand-in.
function MOCK_FLIPPER_HEADER_ITEM_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.headerItem
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

function MOCK_FLIPPER_HEADER_COUNT_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.headerCount
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

function MOCK_FLIPPER_HEADER_PRICE_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.headerPrice
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

function MOCK_FLIPPER_HEADER_PROFIT_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.headerProfit
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

-- ADR 0323 R12: the header row's own anchor Y -- same `_points`-reading idiom as
-- `MOCK_FLIPPER_SCAN_SUMMARY_ANCHOR_Y` above, read off `window.headerItem`'s FIRST
-- recorded `SetPoint` call -- so a spec can prove the header sits BELOW the scan
-- summary line and ABOVE the first row, without a second Python-side copy of either
-- offset.
function MOCK_FLIPPER_HEADER_ANCHOR_Y()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.headerItem
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    local pts = fs._points
    if type(pts) ~= "table" then return nil end
    local p = pts[1]
    if not p then return nil end
    return p.y
end

-- ADR 0323 R12: a row's COUNT FontString -- the count moves OUT of `row.nameText`
-- (which under R12 reads just the item name, no " x<count>" suffix) into its own
-- `row.countText` field reference. SAME lookup/discriminator idiom as
-- `MOCK_FLIPPER_ROW_NAME_TEXT`/`MOCK_FLIPPER_ROW_INFO_TEXT` above. `nil` when the
-- row/field doesn't exist -- today (RED) `row.countText` is never created at all.
function MOCK_FLIPPER_ROW_COUNT_TEXT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.countText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:GetText()
end

-- ADR 0323 R12: a row's own FRAME anchor Y -- the `AuctionFlipperRow<i>` Button
-- widget itself (never the FontString nested inside it), so a spec can prove the
-- header row sits ABOVE the first row's own position, not merely below the scan
-- summary line. Same `_points`-reading idiom as `MOCK_FLIPPER_SCAN_SUMMARY_ANCHOR_Y`/
-- `MOCK_FLIPPER_HEADER_ANCHOR_Y` above.
function MOCK_FLIPPER_ROW_FRAME_ANCHOR_Y(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local pts = f._points
    if type(pts) ~= "table" then return nil end
    local p = pts[1]
    if not p then return nil end
    return p.y
end

-- ADR 0322 R10 item 4 (red-phase, ADR 0139): `C_AuctionHouse.GetItemKeyInfo(itemKey)`
-- -- a row's kind, staged per item id, `nil` until staged (the real API's own
-- "item info not loaded yet" case). Deliberately added HERE, in this shared,
-- additive module, rather than in `tests/wow_addon_harness.py` (another session owns
-- that file concurrently) -- guarded by `if C_AuctionHouse then ... end` since this
-- prelude is ALSO embedded for a legacy (Era) boot, where that global does not exist
-- at all. `MOCK_ITEM_KEY_INFO` is declared with `or {}` so re-executing this prelude
-- (the modern arm's own boot path) never clobbers an already-staged table.
MOCK_ITEM_KEY_INFO = MOCK_ITEM_KEY_INFO or {}

if C_AuctionHouse then
    function C_AuctionHouse.GetItemKeyInfo(itemKey)
        local id = type(itemKey) == "table" and itemKey.itemID or itemKey
        return MOCK_ITEM_KEY_INFO[id]
    end
end

-- Stage a KNOWN kind for `itemID` -- the measured `ItemKeyInfo` shape's `isCommodity`
-- field is the only one this addon reads; the rest (`itemName`/`isEquipment`/
-- `iconFileID`/`isPet`/`battlePetSpeciesID`/`quality`) are included for shape
-- fidelity but asserted on by no spec.
function MOCK_SET_ITEM_KEY_INFO(itemID, isCommodity)
    MOCK_ITEM_KEY_INFO[itemID] = {
        itemID = itemID, isCommodity = isCommodity and true or false,
        itemName = "Mock Item", isEquipment = false, iconFileID = 0,
        isPet = false, battlePetSpeciesID = 0, quality = 1,
    }
end

-- Revert `itemID` to the "not yet loaded" nil answer -- models a client cache quirk,
-- or simply never having staged it at all (the harness default already answers nil
-- for that case; this is for a test that must UNDO a prior stage mid-run).
function MOCK_CLEAR_ITEM_KEY_INFO(itemID)
    MOCK_ITEM_KEY_INFO[itemID] = nil
end

-- ADR 0323 R13 (red-phase, ADR 0139): "The columns are a fixed grid, and the
-- selected row shows its state". Three additive capabilities the generic harness
-- (`tests/wow_addon_harness.py`, owned by another session concurrently) has no
-- reader for at all, added here instead: (1) a FontString/Texture's own TEMPLATE
-- argument (`CreateFontString`/`CreateTexture`'s discarded 3rd arg) -- needed to
-- prove "every row uses one font object"; (2) a Texture's `SetColorTexture`/
-- `SetVertexColor` (an unknown texture method resolves through `_frame_mt`'s
-- `_noop` stand-in today and is silently swallowed -- there is nothing for a
-- selection-tint spec to read at all without this); (3) a generic anchor-chain
-- resolver, so a fixed-grid column's ABSOLUTE right edge can be asserted
-- independently of HOW a green-phase implementation chooses to anchor it (directly
-- to the window, or chained through its own row/another header) -- pinning the
-- RENDERED result (what a screenshot would show), never one particular anchor
-- chain.
--
-- All wrapped onto the EXISTING global `CreateFrame` (never replacing any of its
-- behaviour, only adding to the SAME table it already builds), so every kind
-- (Frame/Button/FontString) and every pre-existing spec that never reads any of
-- these three new capabilities is byte-for-byte unaffected.

-- A real FontString/Texture's mock table is only INDEXABLE; the harness's
-- self-returning `_noop` stand-in (an absent field falling through `_frame_mt`'s
-- `__index`) is ALSO callable -- same discriminator every other accessor in this
-- module already uses, factored out once here since the new resolver below needs
-- it at every step of an anchor chain, not just at the leaf.
local function _mockIsNoop(t)
    if type(t) ~= "table" then return true end
    local mt = getmetatable(t)
    return mt ~= nil and mt.__call ~= nil
end

-- Resolve a FontString/frame's own ABSOLUTE left/right X edges (window-local
-- pixels) by walking its `SetPoint` anchor chain (the harness's own `_points`
-- recording) all the way back to the window -- the window itself is the
-- recursion's base case (left edge 0, right edge its own `_width`). Every
-- `SetPoint` call this addon makes passes an EXPLICIT `relativeTo` (never Lua's
-- "fall back to the parent" default), so an unresolvable chain here means a
-- missing/not-yet-built field, never a case this addon exercises -- `nil, nil` in
-- that case, exactly like every other "field doesn't exist yet" accessor in this
-- module.
local function _resolveLeftRight(fs)
    if _mockIsNoop(fs) then return nil, nil end
    if fs._name == "AuctionFlipperWindow" then
        return 0, fs._width
    end
    local pts = fs._points
    if type(pts) ~= "table" then return nil, nil end
    local p = pts[1]
    if not p then return nil, nil end
    if _mockIsNoop(p.relativeTo) then return nil, nil end
    local relLeft, relRight = _resolveLeftRight(p.relativeTo)
    if relLeft == nil then return nil, nil end
    local width = fs._width or 0
    local baseX
    if p.relativePoint == "TOPLEFT" then baseX = relLeft
    elseif p.relativePoint == "TOPRIGHT" then baseX = relRight
    else return nil, nil end
    local pointX = baseX + (p.x or 0)
    if p.point == "TOPLEFT" then
        return pointX, pointX + width
    elseif p.point == "TOPRIGHT" then
        return pointX - width, pointX
    end
    return nil, nil
end

local _origCreateFrame = CreateFrame
function CreateFrame(kind, name, parent, template)
    local f = _origCreateFrame(kind, name, parent, template)

    if kind == "Texture" then
        f.SetColorTexture = function(self, r, g, b, a)
            self._colorTexture = { r, g, b, a }
        end
        f.SetVertexColor = function(self, r, g, b, a)
            self._vertexColor = { r, g, b, a }
        end
    end

    -- `f.CreateFontString`/`f.CreateTexture` are the harness's own generic
    -- closures (`function(self) return CreateFrame("FontString"/"Texture") end`),
    -- present on EVERY frame regardless of kind -- wrapped here to capture the
    -- TEMPLATE argument they otherwise discard, forwarding through to the
    -- original for the real (now also colour-capable, via the recursive
    -- `CreateFrame` call above) construction.
    local _origCFS = f.CreateFontString
    f.CreateFontString = function(self, fsName, layer, inheritsFrom)
        local fs = _origCFS(self, fsName, layer, inheritsFrom)
        fs._fontTemplate = inheritsFrom
        return fs
    end
    local _origCT = f.CreateTexture
    f.CreateTexture = function(self, texName, layer, inheritsFrom)
        local tex = _origCT(self, texName, layer, inheritsFrom)
        tex._fontTemplate = inheritsFrom
        return tex
    end

    return f
end

-- The window's own `_width` (ADR 0323 R13 widened the modern-arm window to 400px,
-- ADR 0452 R3 to 472px; Era's own stays 360). `nil` when the window doesn't exist yet.
function MOCK_FLIPPER_WINDOW_WIDTH()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    return w._width
end

-- ADR 0453: window height and the state line's justification, plus a GENERAL resolver
-- for any widget's window-local rect. `window.stateText._justifyH` is recorded by the
-- harness's SetJustifyH (false when never set, returned here as nil).
function MOCK_FLIPPER_WINDOW_HEIGHT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    return w._height
end

function MOCK_FLIPPER_STATE_JUSTIFY_H()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.stateText
    if _mockIsNoop(fs) then return nil end
    if not fs._justifyH then return nil end
    return fs._justifyH
end

-- Anchor name -> (horizontal kind, vertical kind): L/C/R and T/M/B.
local _ANCHOR_KINDS = {
    TOPLEFT = { "L", "T" }, TOP = { "C", "T" }, TOPRIGHT = { "R", "T" },
    LEFT = { "L", "M" }, CENTER = { "C", "M" }, RIGHT = { "R", "M" },
    BOTTOMLEFT = { "L", "B" }, BOTTOM = { "C", "B" }, BOTTOMRIGHT = { "R", "B" },
}

-- One axis from its constraints: `cons` is a list of {kind, value}, kind in
-- lo/mid/hi ("L"|"T" -> lo is the left/TOP edge, "C"|"M" mid, "R"|"B" hi), `size` the
-- frame's own extent on that axis. Returns (lo, hi) or nil. Two distinct edges fix both
-- (width derived); one edge uses `size`.
local function _solveAxis(cons, size, loK, midK, hiK, flip)
    local lo, mid, hi
    for _, c in ipairs(cons) do
        if c[1] == loK and lo == nil then lo = c[2]
        elseif c[1] == midK and mid == nil then mid = c[2]
        elseif c[1] == hiK and hi == nil then hi = c[2] end
    end
    -- `flip`: the vertical axis grows DOWNWARD from its top edge (offset convention).
    local sgn = flip and -1 or 1
    if lo ~= nil and hi ~= nil then return lo, hi end
    if lo ~= nil then return lo, lo + sgn * size end
    if hi ~= nil then return hi - sgn * size, hi end
    if mid ~= nil then return mid - sgn * size / 2, mid + sgn * size / 2 end
    return nil
end

local function _resolveRect(fs, window)
    if _mockIsNoop(fs) then return nil end
    if fs == window then
        return { l = 0, r = fs._width, t = 0, b = -fs._height }
    end
    local pts = fs._points
    if type(pts) ~= "table" or #pts == 0 then return nil end
    local hc, vc = {}, {}
    for _, p in ipairs(pts) do
        local rel = p.relativeTo
        if rel == nil then rel = window end
        local rr = _resolveRect(rel, window)
        if rr == nil then return nil end
        local mine = _ANCHOR_KINDS[p.point]
        local theirs = _ANCHOR_KINDS[p.relativePoint or p.point]
        if not mine or not theirs then return nil end
        local function pick(kind, lo, mid, hi, loK, hiK)
            if kind == loK then return lo elseif kind == hiK then return hi end
            return mid
        end
        local bx = pick(theirs[1], rr.l, (rr.l + rr.r) / 2, rr.r, "L", "R")
        local by = pick(theirs[2], rr.t, (rr.t + rr.b) / 2, rr.b, "T", "B")
        hc[#hc + 1] = { mine[1], bx + (p.x or 0) }
        vc[#vc + 1] = { mine[2], by + (p.y or 0) }
    end
    local l, r = _solveAxis(hc, fs._width or 0, "L", "C", "R", false)
    local t, b = _solveAxis(vc, fs._height or 0, "T", "M", "B", true)
    if l == nil or t == nil then return nil end
    return { l = l, r = r, t = t, b = b }
end

-- `target`: a window field name ("buyButton", "scanButton", "stateText", "emptyText",
-- "headerItem", ...) or "row:<i>" (frame AuctionFlipperRow<i>). Window-local rect:
-- origin the window's top-left, y in WoW offset convention (0 at the top, negative
-- downward). `nil` when the widget is missing/_noop/unresolvable.
function MOCK_FLIPPER_WIDGET_RECT(target)
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs
    local idx = type(target) == "string" and target:match("^row:(%d+)$")
    local uidx = type(target) == "string" and target:match("^urow:(%d+)$")
    if idx then fs = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. idx)
    elseif uidx then fs = MOCK_FRAME_BY_NAME("AuctionFlipperUnaffordableRow" .. uidx)
    else fs = w[target] end
    local r = _resolveRect(fs, w)
    if r == nil then return nil end
    return { left = r.l, right = r.r, top = r.t, bottom = r.b,
             centerX = (r.l + r.r) / 2, centerY = (r.t + r.b) / 2 }
end

-- `window.<field>`'s own ABSOLUTE (left, right) X edges, via the resolver above.
-- `field` names one of `headerItem`/`headerCount`/`headerPrice`/`headerProfit`.
-- `nil` when the window/field doesn't exist or the chain cannot be resolved.
function MOCK_FLIPPER_HEADER_EDGES(field)
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local left, right = _resolveLeftRight(w[field])
    if left == nil then return nil end
    return { left = left, right = right }
end

-- Row `i`'s own `<field>` (or the row's own FRAME, via `field = "frame"`) ABSOLUTE
-- (left, right) X edges -- same resolver, same `nil`-when-unresolvable idiom.
function MOCK_FLIPPER_ROW_FIELD_EDGES(i, field)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local target = f
    if field ~= "frame" then target = f[field] end
    local left, right = _resolveLeftRight(target)
    if left == nil then return nil end
    return { left = left, right = right }
end

-- Row `i`'s own PRICE/PROFIT FontStrings via `row.priceText`/`row.profitText` (ADR
-- 0323 R13 -- price and profit split off the combined `row.infoText`, amending the
-- R12 design pin test_auctionflipper_column_headers.py made). Same lookup/
-- discriminator idiom as `MOCK_FLIPPER_ROW_NAME_TEXT`.
function MOCK_FLIPPER_ROW_PRICE_TEXT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.priceText
    if _mockIsNoop(fs) then return nil end
    return fs:GetText()
end

function MOCK_FLIPPER_ROW_PROFIT_TEXT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.profitText
    if _mockIsNoop(fs) then return nil end
    return fs:GetText()
end

-- ADR 0452 R1: the Total profit column. `window.headerTotalProfit` (the header) and
-- `row.totalProfitText` (each row's FontString), same lookup/discriminator idiom as
-- the other header/row accessors. `nil` when absent (today, RED) or the `_noop` stand-in.
function MOCK_FLIPPER_HEADER_TOTAL_PROFIT_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.headerTotalProfit
    if _mockIsNoop(fs) then return nil end
    return fs:GetText()
end

function MOCK_FLIPPER_ROW_TOTAL_PROFIT_TEXT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.totalProfitText
    if _mockIsNoop(fs) then return nil end
    return fs:GetText()
end

-- Row `i`'s `<field>` FontString colour as an `{r, g, b}` array, or `nil` when the
-- field is absent or `SetTextColor` was never called on it.
function MOCK_FLIPPER_ROW_FIELD_COLOR(i, field)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f[field]
    if _mockIsNoop(fs) then return nil end
    if type(fs._color) ~= "table" then return nil end
    return { fs._color[1], fs._color[2], fs._color[3] }
end

-- ADR 0478: nil if row/field absent, else whether the FontString had SetWordWrap(false)
-- called explicitly (the client's default wraps, so "never called" is NOT off).
function MOCK_FLIPPER_ROW_WORD_WRAP_OFF(i, field)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f[field]
    if _mockIsNoop(fs) then return nil end
    return fs._wordWrapSet == true and fs._wordWrap == false
end

-- The TEMPLATE row `i`'s `<field>` FontString was created with (ADR 0323 R13:
-- "every row uses one font, the small row font"), via the `_fontTemplate` capture
-- the `CreateFrame` wrap above attaches. `field` names one of `nameText`/
-- `countText`/`priceText`/`profitText`.
function MOCK_FLIPPER_ROW_FONT(i, field)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f[field]
    if _mockIsNoop(fs) then return nil end
    return fs._fontTemplate
end

-- Row `i`'s own selection-tint TEXTURE colour (ADR 0323 R13: "the selected row
-- carries a translucent background tint ... whose colour names its state"), via
-- `row.tintTexture` -- this file's own design choice for the field name (R13 names
-- no field; see the red-phase's own test-file docstring for the pin). `nil` when
-- the row/texture doesn't exist, is hidden (`IsShown() == false`), or was never
-- given a colour with an explicit alpha at all (a 3-arg `SetColorTexture`/
-- `SetVertexColor` call is not a genuine translucent tint).
function MOCK_FLIPPER_ROW_TINT(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local tex = f.tintTexture
    if _mockIsNoop(tex) then return nil end
    if tex.IsShown and not tex:IsShown() then return nil end
    local c = tex._colorTexture or tex._vertexColor
    if type(c) ~= "table" or c[4] == nil then return nil end
    return { c[1], c[2], c[3], c[4] }
end

-- ADR 0472: the "Can't afford" section. Row frames `AuctionFlipperUnaffordableRow<i>`,
-- section widgets are window fields (`unaffordableHeading`, `unaffordableHeader*`).
local function _urow(i) return MOCK_FRAME_BY_NAME("AuctionFlipperUnaffordableRow" .. i) end

-- text of row `i`'s `<field>` FontString: nil when the frame/field is absent, "" when empty.
function MOCK_FLIPPER_UROW_TEXT(i, field)
    local f = _urow(i)
    if not f then return nil end
    local fs = rawget(f, field)
    if _mockIsNoop(fs) then return nil end
    return fs:GetText() or ""
end

function MOCK_FLIPPER_UROW_COLOR(i, field)
    local f = _urow(i)
    if not f then return nil end
    local fs = rawget(f, field)
    if _mockIsNoop(fs) then return nil end
    if type(fs._color) ~= "table" then return nil end
    return { fs._color[1], fs._color[2], fs._color[3] }
end

function MOCK_FLIPPER_UROW_FONT(i, field)
    local f = _urow(i)
    if not f then return nil end
    local fs = rawget(f, field)
    if _mockIsNoop(fs) then return nil end
    return fs._fontTemplate
end

function MOCK_FLIPPER_UROW_WORD_WRAP_OFF(i, field)
    local f = _urow(i)
    if not f then return nil end
    local fs = rawget(f, field)
    if _mockIsNoop(fs) then return nil end
    return fs._wordWrapSet == true and fs._wordWrap == false
end

function MOCK_FLIPPER_UROW_EDGES(i, field)
    local f = _urow(i)
    if not f then return nil end
    local target = f
    if field ~= "frame" then target = rawget(f, field) end
    local left, right = _resolveLeftRight(target)
    if left == nil then return nil end
    return { left = left, right = right }
end

function MOCK_FLIPPER_UROW_SHOWN(i)
    local f = _urow(i)
    if not f then return nil end
    return f:IsShown() and true or false
end

function MOCK_FLIPPER_UROW_HAS_CLICK_SCRIPT(i)
    local f = _urow(i)
    if not f then return false end
    if rawget(f, "_onclick") then return true end
    local sc = f._scripts or {}
    return (sc.OnClick or sc.OnMouseUp or sc.OnMouseDown) and true or false
end

function MOCK_FLIPPER_UROW_HAS_FIELD(i, name)
    local f = _urow(i)
    if not f then return false end
    return not _mockIsNoop(rawget(f, name))
end

function MOCK_FLIPPER_CLICK_UROW(i)
    local f = _urow(i)
    if not f then return false end
    local sc = f._scripts or {}
    if rawget(f, "_onclick") then f._onclick(f, "LeftButton"); return true end
    if sc.OnClick then sc.OnClick(f, "LeftButton"); return true end
    if sc.OnMouseUp then sc.OnMouseUp(f, "LeftButton"); return true end
    if sc.OnMouseDown then sc.OnMouseDown(f, "LeftButton"); return true end
    return false
end

-- A window-level FontString by field name: text (nil absent), font, shown, edges.
function MOCK_FLIPPER_WFIELD_TEXT(field)
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = rawget(w, field)
    if _mockIsNoop(fs) then return nil end
    return fs:GetText() or ""
end

function MOCK_FLIPPER_WFIELD_FONT(field)
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = rawget(w, field)
    if _mockIsNoop(fs) then return nil end
    return fs._fontTemplate
end

function MOCK_FLIPPER_WFIELD_EDGES(field)
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local left, right = _resolveLeftRight(rawget(w, field))
    if left == nil then return nil end
    return { left = left, right = right }
end

-- IsShown of "urow:<i>" or a window field; nil when absent.
function MOCK_FLIPPER_WIDGET_SHOWN(target)
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local idx = type(target) == "string" and target:match("^urow:(%d+)$")
    local idx2 = type(target) == "string" and target:match("^row:(%d+)$")
    local fs
    if idx then fs = _urow(idx)
    elseif idx2 then fs = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. idx2)
    else fs = rawget(w, target) end
    if _mockIsNoop(fs) then return nil end
    return fs:IsShown() and true or false
end

"""

_FLIPPER_MOCK_TEMPLATE = r"""
WOW_PROJECT_ID = __WOW_PROJECT_ID__

-- The real client always exposes InsecureActionButtonTemplate's key-binding override
-- call; AHDB's own shipped precedent (Context 5) calls it from its AUCTION_HOUSE_SHOW
-- handler, so AuctionFlipper's D4 button plausibly does too. A permissive no-op so an
-- AUCTION_HOUSE_SHOW fire doesn't crash on a genuine WoW global we don't otherwise
-- model (the button/keybinding mechanism itself is out of scope for these specs --
-- Playwright/in-game per the plan; every test drives Stage/Verify/Execute directly).
function SetOverrideBindingClick(owner, isPriority, key, buttonName, mouseClick) end
function ClearOverrideBindings(owner) end

-- ── ground-truth shape 1: a scan entry carries scalar CONTEXT ONLY, no `items` ──────
AuctionDBSaved = { ah = {} }
-- ── ground-truth shape 2: itemDB_<WOW_PROJECT_ID> is keyed by a v4key, never a
-- numeric item id; `_count_`/`_infoCount_` are AHDB's own housekeeping meta keys,
-- present from the start (`InitItemDB`, MoLibAH.lua:190-203) ─────────────────────────
AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID] = { _count_ = 0, _infoCount_ = 0 }

-- ADR 0291 D10: the pre-existing MoLib override point (`MoLibAH.lua:787`, itself
-- overridden by AHDB at `AuctionDB.lua:411`), invoked by AHDB after a sweep's scan
-- entry is written (`MoLibAH.lua:760`). Modeled as a CALL-RECORDING no-op so a D10
-- spec can prove the addon's wrap calls THROUGH to it (never replaces it) --
-- `FLIPPER_AHEND_CALLS` counts every time this pre-existing implementation actually
-- runs, whether invoked directly or reached via the addon's wrap.
FLIPPER_AHEND_CALLS = 0

local function mround(num, increment)
    return math.floor(num / increment + 0.5) * increment
end

AuctionDB = {
    -- ADR 0306 D3 -- the exact and only guard a click's search is refused on: AHDB
    -- publishes these two while its OWN `getAll` sweep is in flight
    -- (`waitingForAH` set at `MoLibAH.lua:327`, cleared in `AHrestoreNormal`;
    -- `AHinDump` alongside it). Both default false (no scan in flight), so every spec
    -- that never calls `set_waiting_for_ah`/`set_ah_in_dump` models the common case.
    waitingForAH = false,
    AHinDump = false,
    -- ── ground-truth shape 3: ONE TABLE, never a tuple. Aggregated LIVE from the
    -- staged `rawData` ladder (ground-truth shape 4) exactly as the real
    -- `MoLibAH.lua:111-169` does, never a caller-supplied aggregate -- so a stack's raw
    -- total buyout and AHDB's own ROUNDED per-unit minBuyout can genuinely differ. ──
    AHGetAuctionInfoByLink = function(self, link)
        local err = FLIPPER_LADDER_ERROR[link]
        if err then return { error = err } end
        local l = FLIPPER_LADDER[link]
        if not l or not l.found then
            return { found = false, ts = l and l.ts or nil }
        end
        local res = { found = true, ts = l.ts, rawData = l.rawData,
                      quantity = 0, numAuctions = 0, numSellers = 0 }
        for seller, auctionsBySeller in pairs(l.rawData or {}) do
            res.numSellers = res.numSellers + 1
            for _, auction in ipairs(auctionsBySeller) do
                local _timeLeft, itemCount, minBid, buyoutPrice, bidAmount =
                    self:extractAuctionData(auction)
                itemCount = itemCount or 0
                res.quantity = res.quantity + itemCount
                res.numAuctions = res.numAuctions + 1
                local bid = bidAmount or minBid
                if bid and itemCount > 0 then
                    local rBidPerItem = mround(bid / itemCount, 0.1)
                    res.minBid = res.minBid and math.min(res.minBid, rBidPerItem) or rBidPerItem
                end
                if buyoutPrice and itemCount > 0 then
                    local rBuyPerItem = mround(buyoutPrice / itemCount, 0.1)
                    res.minBuyout = res.minBuyout and math.min(res.minBuyout, rBuyPerItem) or rBuyPerItem
                end
            end
        end
        return res
    end,
    -- ── ground-truth shape 4: reverse of AHDB's own `auctionEntry` -- real
    -- `MoLibAH.lua:530` verbatim. A trailing zero field arrives EMPTY (never "0"),
    -- which `ahStrToNum` turns back into nil, never a fabricated 0. ──────────────────
    extractAuctionData = function(self, auction)
        local function ahStrToNum(numS)
            if not numS or #numS == 0 then return nil end
            return tonumber(numS)
        end
        local timeLeftS, itemCountS, minBidS, buyoutPriceS, curBidS =
            auction:match("^(.*),(.*),(.*),(.*),(.*)$")
        return ahStrToNum(timeLeftS), ahStrToNum(itemCountS), ahStrToNum(minBidS),
               ahStrToNum(buyoutPriceS), ahStrToNum(curBidS)
    end,
    AHendOfScanCB = function(self, ...)
        FLIPPER_AHEND_CALLS = FLIPPER_AHEND_CALLS + 1
    end,
}

FLIPPER_LADDER = {}       -- link -> {found, ts, rawData={[seller]={auctionStr,...}}}
FLIPPER_LADDER_ERROR = {} -- link -> error string (AHDB erroring on a corrupt/
                           -- unresolvable item -- the accessor returns a single
                           -- {error=...} table instead of its normal 8-field one)
FLIPPER_LIST = {}         -- 1-based live browse "list" results:
                           -- { item=, link=, name=, count=, buyout= }
-- ADR 0304 D7: the real client's GetNumAuctionItems("list") returns TWO values,
-- numBatchAuctions and totalAuctions -- the completeness signal D2's absence-proof
-- gate reads. Initializes to 0 (a COMPLETE empty page, never an ambiguous unknown),
-- matching a fresh boot before any list has ever been staged.
FLIPPER_LIST_TOTAL = 0
FLIPPER_CAN_QUERY = true
-- ADR 0318 D7: the REAL client's `CanSendAuctionQuery()` returns TWO values,
-- `normalQueryOk, dumpOk` -- searches and dumps throttle SEPARATELY. A mock that only
-- ever returned one value could not tell a correct D7 implementation (destructures the
-- FIRST return only, via `local normalQueryOk = CanSendAuctionQuery()`) from a wrong one
-- that reads the second -- this is a harness fidelity gap of the exact class the ADR
-- 0304 D7 precedent corrected. Defaults true (no gate closed), matching
-- FLIPPER_CAN_QUERY's own pre-0318 default, so every spec that never calls
-- MOCK_FLIPPER_SET_DUMP_OK is unaffected.
FLIPPER_DUMP_OK = true
FLIPPER_QUERY_CALLS = {}  -- recorded QueryAuctionItems calls
FLIPPER_BID_CALLS = {}    -- recorded PlaceAuctionBid calls
-- ADR 0318 D3: `SortAuctionSetSort(type, column)` calls, recorded in order, so a spec
-- can prove a sort call rides IMMEDIATELY before every query (including a page
-- advance) -- neither this nor FLIPPER_APPLY_SORT_CALLS below existed on the mock at
-- all before 0318, since 0306 never sorted anything.
FLIPPER_SORT_CALLS = {}
-- D3 explicitly forbids ever calling SortAuctionApplySort ("riding the same query at no
-- extra round trip... with no SortAuctionApplySort") -- a call-recording COUNTER, never
-- a silent no-op, so a wrong implementation that calls it is actually caught rather than
-- swallowed.
FLIPPER_APPLY_SORT_CALLS = 0
-- ADR 0318 D4: the client GLOBAL page size the addon must read (never a literal 50 nor
-- `ceil(total/50)`). Defaults 50, the real client's own value (MoLibAH.lua:556), so a
-- spec that never calls MOCK_FLIPPER_SET_PAGE_SIZE/MOCK_FLIPPER_UNSET_PAGE_SIZE models
-- the common case.
NUM_AUCTION_ITEMS_PER_PAGE = 50
-- ADR 0318 D1/D4: an OPTIONAL full virtual multi-page result set. When staged (non-nil),
-- QueryAuctionItems's own `page` argument slices FLIPPER_PAGE_SIZE rows from it on every
-- call and republishes FLIPPER_LIST/FLIPPER_LIST_TOTAL from that slice -- so a
-- click-driven query for page N genuinely serves rows
-- [N*pageSize, N*pageSize+pageSize) through GetNumAuctionItems("list"), exactly as the
-- real client pages a live result set. `nil` (the default) leaves QueryAuctionItems a
-- pure recording no-op, exactly as every pre-0318 spec already relies on (staging the
-- browse directly via MOCK_FLIPPER_SET_LIST instead).
FLIPPER_PAGED_ROWS = nil
FLIPPER_PAGE_SIZE = nil
FLIPPER_PAGED_TOTAL = nil

-- ── test setters (called from Python) ──────────────────────────────────────
function MOCK_FLIPPER_ADD_SCAN(realm, faction, ts)
    AuctionDBSaved.ah[#AuctionDBSaved.ah + 1] = { realm = realm, faction = faction, ts = ts }
end
function MOCK_FLIPPER_CLEAR_SCANS() AuctionDBSaved.ah = {} end

-- D2 fail-loud rails: model AHDB itself being absent, or present but missing the one
-- public accessor the addon reads through.
function MOCK_FLIPPER_UNSET_AUCTIONDB() AuctionDB = nil end
function MOCK_FLIPPER_UNSET_ACCESSOR() AuctionDB.AHGetAuctionInfoByLink = nil end

function MOCK_FLIPPER_SET_ITEMDB(v4key, raw)
    AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID][v4key] = raw
end
function MOCK_FLIPPER_CLEAR_ITEMDB()
    AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID] = { _count_ = 0, _infoCount_ = 0 }
end

function MOCK_FLIPPER_SET_LADDER(link, found, ts, rawData)
    FLIPPER_LADDER[link] = { found = found, ts = ts, rawData = rawData }
end
-- Wipe the live ladder wholesale -- models AHDB's own per-sweep replace
-- (`ahAuctionInfoCache.ahKeyedResult` is REASSIGNED, not merged, at MoLibAH.lua:738).
-- itemDB entries are never touched by this (the vendor-price catalog only grows).
function MOCK_FLIPPER_CLEAR_LADDER() FLIPPER_LADDER = {} end

function MOCK_FLIPPER_SET_LADDER_ERROR(link, err) FLIPPER_LADDER_ERROR[link] = err end
function MOCK_FLIPPER_CLEAR_LADDER_ERROR() FLIPPER_LADDER_ERROR = {} end

-- ADR 0291 D10: model AHDB itself completing a sweep and invoking its OWN
-- end-of-scan callback (`MoLibAH.lua:760`) -- whatever `AuctionDB.AHendOfScanCB`
-- currently resolves to: the pre-existing no-op above (no wrap installed yet), or the
-- addon's D10 wrap once `AUCTION_HOUSE_SHOW` has installed it.
function MOCK_FLIPPER_CALL_AHEND_OF_SCAN_CB()
    if AuctionDB and AuctionDB.AHendOfScanCB then
        AuctionDB:AHendOfScanCB()
    end
end
function MOCK_FLIPPER_AHEND_OF_SCAN_CB_CALLS() return FLIPPER_AHEND_CALLS end

-- `total` is a LITERAL passthrough (no `or` default) so a spec can stage a genuine
-- Lua nil (ADR 0304 B6) distinctly from any real integer, including 0.
function MOCK_FLIPPER_SET_LIST(list, total) FLIPPER_LIST = list; FLIPPER_LIST_TOTAL = total end

function MOCK_FLIPPER_SET_CAN_QUERY(b) FLIPPER_CAN_QUERY = b and true or false end
-- ADR 0318 D7: the SECOND CanSendAuctionQuery() return, `dumpOk` -- staged
-- INDEPENDENTLY of the first, so a spec can prove the addon destructures ONLY
-- `normalQueryOk` (setting this false alone must never refuse a search).
function MOCK_FLIPPER_SET_DUMP_OK(b) FLIPPER_DUMP_OK = b and true or false end

-- ADR 0318 D4: LITERAL passthrough (no coercion), so a spec can stage a non-50 int, a
-- genuinely malformed value (a string, 0, a negative number), or -- via
-- MOCK_FLIPPER_UNSET_PAGE_SIZE below -- nothing at all, modelling a client
-- build/timing window where the global has not resolved.
function MOCK_FLIPPER_SET_PAGE_SIZE(n) NUM_AUCTION_ITEMS_PER_PAGE = n end
function MOCK_FLIPPER_UNSET_PAGE_SIZE() NUM_AUCTION_ITEMS_PER_PAGE = nil end

-- ADR 0318 D1/D4: stage the FULL virtual multi-page result set QueryAuctionItems's own
-- `page` argument slices from (see FLIPPER_PAGED_ROWS above). `total` models AHDB's own
-- `totalAuctions` for the WHOLE search, independent of the staged row count, matching
-- D9's "the total belongs to the current search" semantics.
function MOCK_FLIPPER_SET_PAGED_LIST(rows, pageSize, total)
    FLIPPER_PAGED_ROWS = rows
    FLIPPER_PAGE_SIZE = pageSize
    FLIPPER_PAGED_TOTAL = total
end
function MOCK_FLIPPER_CLEAR_PAGED_LIST()
    FLIPPER_PAGED_ROWS = nil
    FLIPPER_PAGE_SIZE = nil
    FLIPPER_PAGED_TOTAL = nil
end

-- ADR 0291 D15: AHDB re-sweeps every `AuctionDB.tickerInterval` seconds -- LITERAL
-- passthrough, no `or` default, so a spec can stage 0, a negative number, or a
-- malformed string. The mock's AuctionDB has no `tickerInterval` field until this is
-- called at all, which already models "absent" faithfully.
function MOCK_FLIPPER_SET_TICKER_INTERVAL(v) AuctionDB.tickerInterval = v end

-- ADR 0306 D3: stage AHDB's own scan-in-flight flags directly on the shared
-- `AuctionDB` table -- these are AHDB's own published state, never something this
-- addon owns or writes, so the setter mutates the SAME global the guard reads.
function MOCK_FLIPPER_SET_WAITING_FOR_AH(b) AuctionDB.waitingForAH = b and true or false end
function MOCK_FLIPPER_SET_AH_IN_DUMP(b) AuctionDB.AHinDump = b and true or false end

__ROW_CLICK_LUA__-- ADR 0306 A6: proves a row is driven through a REAL clickable widget -- a
-- `CreateFrame("Button", ...)` with a registered OnClick script -- never a FontString
-- (which cannot take a click at all) and never a bypassed direct call to
-- `AuctionFlipper.OnRowClick`. False when the row frame is missing, is any OTHER
-- `CreateFrame` kind, or has no OnClick script registered.
function MOCK_FLIPPER_ROW_IS_CLICKABLE(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return false end
    if f._kind ~= "Button" then return false end
    return f:GetScript("OnClick") ~= nil
end

-- ADR 0318 D2: whether row `i` genuinely registered to receive BOTH mouse buttons --
-- either the single "AnyUp"/"AnyDown" spec (the real client's own vocabulary for "every
-- button-up/down gesture at once") or the explicit "LeftButton*"+"RightButton*" pair.
-- False when the row is missing, was never registered at all (harness's
-- RegisterForClicks addition, tests/wow_addon_harness.py), or registered for only one
-- button -- the genuine D2 regression this test exists to catch: a right-click landing
-- on a widget that never asked to hear it.
function MOCK_FLIPPER_ROW_REGISTERED_FOR_BOTH_BUTTONS(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return false end
    local regs = f._registeredClicks
    if type(regs) ~= "table" then return false end
    local left, right, any = false, false, false
    for _, v in ipairs(regs) do
        if v == "AnyUp" or v == "AnyDown" then any = true end
        if v == "LeftButtonUp" or v == "LeftButtonDown" then left = true end
        if v == "RightButtonUp" or v == "RightButtonDown" then right = true end
    end
    return any or (left and right)
end

-- ADR 0306 D6: a row's name FontString COLOUR -- same lookup as
-- `MOCK_FLIPPER_ROW_NAME_TEXT` above, same `_color`-field / array-table idiom as
-- `MOCK_FLIPPER_STATE_LINE_COLOR`. `nil` for an EMPTY slot (refreshWindow only ever
-- calls `SetText("")` on one, never `SetTextColor` at all) -- this is what lets a spec
-- prove the accessor genuinely distinguishes "never coloured" from an explicit white.
function MOCK_FLIPPER_ROW_NAME_COLOR(i)
    local f = MOCK_FRAME_BY_NAME("AuctionFlipperRow" .. i)
    if not f then return nil end
    local fs = f.nameText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    if type(fs._color) ~= "table" then return nil end
    return { fs._color[1], fs._color[2], fs._color[3] }
end

-- ADR 0306 D6 AMENDMENT: `window.emptyText` -- ratified AFTER the original D6 red pass
-- found no test anywhere pinned the empty-state message at all ("resting a decision on
-- a widget no test can observe" is exactly the failure mode this project treats as a
-- bug). Same lookup + discriminator as `MOCK_FLIPPER_SCAN_AGE_TEXT`. `window.emptyText`
-- is an ADDITIONAL reference onto the SAME FontString the addon's private `emptyText`
-- upvalue already holds -- that upvalue itself is untouched.
function MOCK_FLIPPER_EMPTY_TEXT()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.emptyText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end   -- the _noop stand-in, not a real FontString
    return fs:GetText()
end

-- ADR 0306 D6 AMENDMENT: whether `window.emptyText` is genuinely SHOWN. Same
-- lookup/discriminator as `MOCK_FLIPPER_EMPTY_TEXT` above, reading `IsShown()` instead
-- of `GetText()` -- `IsShown` is already a generic capability on EVERY mock frame
-- (present since the harness's very first `CreateFrame`, long before this ADR), so
-- this needs no new harness primitive, only the discriminator-safe plumbing onto the
-- newly-ratified field. Proves the empty-state message is genuinely HIDDEN once a
-- board stages, not merely that some other line also renders. `nil` (never `false`)
-- when the window/field is absent, so a spec can tell "unknown" apart from a genuine
-- hidden.
function MOCK_FLIPPER_EMPTY_SHOWN()
    local w = MOCK_FRAME_BY_NAME("AuctionFlipperWindow")
    if not w then return nil end
    local fs = w.emptyText
    if type(fs) ~= "table" then return nil end
    local mt = getmetatable(fs)
    if mt and mt.__call then return nil end
    return fs:IsShown()
end

-- ── mocked WoW API the addon reads ─────────────────────────────────────────
-- ADR 0304 D7: the real client's arity is (numBatchAuctions, totalAuctions) -- a
-- harness fidelity gap the mock is corrected to (D2's completeness gate cannot be
-- tested through a mock that cannot express a partial result set).
function GetNumAuctionItems(which)
    if which == "list" then return #FLIPPER_LIST, FLIPPER_LIST_TOTAL end
    return 0, 0
end
function GetAuctionItemInfo(which, i)
    if which ~= "list" then return end
    local a = FLIPPER_LIST[i]
    if not a then return end
    -- name, texture, count, quality, canUse, level, levelColHeader, minBid,
    -- minIncrement, buyoutPrice, bidAmount, highBidder, bidderFullName, owner,
    -- ownerFullName, saleStatus, itemId, hasAllInfo (same authentic order the
    -- Ironledger_Capture owner/bidder mocks already use).
    return a.name, "tex", a.count, 2, true, 1, "REQ", 0, 1,
           a.buyout, 0, nil, nil, "Seller", "Seller", 0, a.item, true
end
function GetAuctionItemLink(which, i)
    if which ~= "list" then return nil end
    local a = FLIPPER_LIST[i]; return a and a.link or nil
end

-- ADR 0318 D7: TWO values, `normalQueryOk, dumpOk` -- see FLIPPER_DUMP_OK above for why
-- the mock's own arity had to be corrected before a D7 implementation could be told
-- apart from a wrong one.
function CanSendAuctionQuery() return FLIPPER_CAN_QUERY, FLIPPER_DUMP_OK end

-- ADR 0318 D3: `SortAuctionSetSort(type, column)` -- recorded in call order alongside
-- QueryAuctionItems so a spec can prove ordering (D3: immediately before every query,
-- including a page advance, never SortAuctionApplySort).
function SortAuctionSetSort(sortType, column)
    FLIPPER_SORT_CALLS[#FLIPPER_SORT_CALLS + 1] = { type = sortType, column = column }
end
function SortAuctionApplySort(sortType)
    FLIPPER_APPLY_SORT_CALLS = FLIPPER_APPLY_SORT_CALLS + 1
end

function QueryAuctionItems(name, minLevel, maxLevel, page, isUsable, qualityIndex,
                           getAll, exactMatch, filterData)
    -- ADR 0318 D1/D3: `page` and the sort-call count AT THIS INSTANT are recorded onto
    -- the SAME entry (rather than a parallel table) so a spec can correlate "this query
    -- asked for page N" with "this many sort calls had already happened" without a
    -- second lookup. `query_calls()` on the Python side still projects only the
    -- pre-0318 {name, exactMatch} shape for byte-for-byte backward compatibility with
    -- every dict-equality assertion ADR 0318 does not name for amendment -- see
    -- `query_pages`/`query_sort_counts` below for the new fields.
    FLIPPER_QUERY_CALLS[#FLIPPER_QUERY_CALLS + 1] =
        { name = name, exactMatch = exactMatch, page = page,
          sortCallsAtQuery = #FLIPPER_SORT_CALLS }
    -- ADR 0318 D1/D4: when a multi-page result set is staged, genuinely SERVE the
    -- queried page -- see FLIPPER_PAGED_ROWS above.
    if FLIPPER_PAGED_ROWS ~= nil and type(page) == "number" then
        local size = FLIPPER_PAGE_SIZE or 50
        local startIdx = page * size + 1
        local endIdx = startIdx + size - 1
        local slice = {}
        for i = startIdx, math.min(endIdx, #FLIPPER_PAGED_ROWS) do
            slice[#slice + 1] = FLIPPER_PAGED_ROWS[i]
        end
        FLIPPER_LIST = slice
        FLIPPER_LIST_TOTAL = FLIPPER_PAGED_TOTAL
    end
end

function PlaceAuctionBid(btype, index, amount)
    FLIPPER_BID_CALLS[#FLIPPER_BID_CALLS + 1] = { type = btype, index = index, amount = amount }
end
-- MOCK_RUN_SLASH used to be defined here; ADR 0323 harness addition 6 promoted it into
-- the shared `_PRELUDE` (tests/wow_addon_harness.py) since Ironledger_Market needs the
-- identical capability for its own on-request command -- this module's own
-- `run_slash_flip()` below keeps working unchanged against the promoted copy.
"""
_FLIPPER_MOCK_TEMPLATE = _FLIPPER_MOCK_TEMPLATE.replace("__ROW_CLICK_LUA__", ROW_CLICK_LUA)


def _flipper_mock_lua(project_id: int) -> str:
    """The AHDB/AuctionFlipper mock Lua, templated for `project_id` (ADR 0321 D6)."""
    return _FLIPPER_MOCK_TEMPLATE.replace("__WOW_PROJECT_ID__", str(project_id))



# Byte-identical to the pre-0321 module-level constant (still project id 2, via the
# default "classic_era" profile) — `boot_ahdb_mock()` below keeps using this directly.
_FLIPPER_MOCK = _flipper_mock_lua(WOW_PROJECT_ID)


def boot_flipper(realm: str = REALM, money: int = 10_000_000,
                  client: str = "classic_era", realm_id: int | None = REALM_ID) -> Addon:
    """Boot the real AuctionFlipper addon (FileNotFoundError today: `addons/Ironledger_Market/`
    doesn't exist yet — ADR 0323 D1 moved it under the Ironledger_Market foundation's
    `Features/` directory) with the AHDB + live-list + PlaceAuctionBid mock injected.
    `money` defaults generously high (a spec testing D7 affordability overrides it
    explicitly) so a spec unrelated to affordability never accidentally trips the
    "unaffordable" rail. `client` (ADR 0321 D6, replacing the retired `c_timer=` flag)
    threads to `Addon(client=...)` AND templates the injected mock's own `WOW_PROJECT_ID`
    from the SAME named profile, so `AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID]` always
    matches whatever the addon itself reads. `UnitFactionGroup` is inherited from the
    shared `_PRELUDE` and reads the profile's faction (the PLAYER's own faction, not
    AHDB's per-scan `faction` field — F1/D7 deliberately never gates on it).

    ADR 0323 D1/D7: boots the FOUNDATION (`Ironledger_Market.lua`) and the moved feature
    (`Features/AuctionFlipper.lua`) together, in toc order, via `Addon`'s list-form
    `addon_path` (harness addition 1) — every existing call site in this module is
    unaffected by the move; only this one function threads the new path."""
    a = Addon(client=client, addon_path=[FOUNDATION_ADDON, FLIPPER_ADDON])
    a.lua.execute(_flipper_mock_lua(load_client_profile(client)["project_id"]))
    a.g.MOCK_SET_REALM(realm)
    if realm_id is not None:
        # ADR 0481: the realm id is read from the player GUID (`None` leaves it nil).
        a.add_unit("player", f"Player-{realm_id}-00000001", "Bob", "MAGE", 60)
    a.g.MOCK_SET_MONEY(money)
    return a


def boot_ahdb_mock() -> Addon:
    """Boot ONLY the mocked AHDB surface (`AuctionDBSaved`/`AuctionDB`), with NO
    AuctionFlipper addon loaded — used solely by `tests/test_auctionflipper_mock_fidelity.py`,
    which must be able to inspect the modeled shapes even before `addons/AuctionFlipper/`
    exists. Rides the harness's DEFAULT addon (Ironledger_Capture, which already exists)
    purely as a vehicle for the shared generic mock WoW client (`_PRELUDE`); Ironledger_Capture
    itself is never exercised — no Ironledger_Capture-specific setter is ever called."""
    a = Addon()
    a.lua.execute(_FLIPPER_MOCK)
    return a


def link(item_id: int, name: str, quality: str = "ffffffff") -> str:
    """A realistic full item hyperlink `itemIdFromLink` parses `item_id` out of — same
    idiom as `test_addon_bids.py`'s `BOOK_LINK`/`LINEN_LINK`. Always starts with `|`
    (the color code), matching AHDB's own `HasItemInfo` bare-link discriminator."""
    return f"|c{quality}|Hitem:{item_id}:0:0:0:0:0:0:0:0|h[{name}]|h|r"


def _v4key(item_id: int) -> str:
    """A synthetic-but-shape-faithful AHDB v4key. The real client's `ItemLinkToId`
    compresses a hyperlink into `i<baseId>[?<suffixId>|:<extra>]` (`MoLibAH.lua:24-48`);
    none of these specs' items carry a random-property suffix, so `i<item_id>` alone
    already satisfies every real-shape requirement `Stage()` must honour: an `"i"`
    prefix, and a STRING key never equal to (nor parsed as) the bare numeric item id —
    that comes from the ITEM LINK at the tail of the itemDB value instead, exactly as
    `AddToItemDB` writes it, never from the key."""
    return f"i{item_id}"


def add_scan(a: Addon, *, realm: str = REALM, faction: str = "Neutral",
             ts: int = 1000) -> None:
    """Append one AHDB scan-session entry to `AuctionDBSaved.ah` — CONTEXT ONLY
    (ground-truth shape 1: a real scan entry has no `items` field at all; the item
    universe lives in itemDB, walked via `set_item_db_known`/`set_item_db_bare` below).
    `faction` defaults to "Neutral" (F1: AHDB's own `context.faction` degrades to
    "Neutral" with no target, the common case) — deliberately NOT the player's own
    faction, so a spec that never overrides it exercises the neutral-scan path plan
    test 14 pins as non-blocking."""
    a.g.MOCK_FLIPPER_ADD_SCAN(realm, faction, ts)


def clear_scans(a: Addon) -> None:
    """Discard every staged scan-session entry."""
    a.g.MOCK_FLIPPER_CLEAR_SCANS()


def clear_ladder(a: Addon) -> None:
    """Wipe the live auction ladder wholesale — models AHDB's own per-sweep replace
    (ground truth: `ahAuctionInfoCache.ahKeyedResult` is REASSIGNED, not merged, at the
    end of every real scan, `MoLibAH.lua:738`). itemDB entries are NEVER cleared by this
    call (the vendor-price catalog only grows); an item whose ladder is not re-staged
    after this reverts to AHDB's own `{found=false}` "not currently listed" state —
    models "the operator re-scanned" between two presses without inventing a shape."""
    a.g.MOCK_FLIPPER_CLEAR_LADDER()


def set_item_db_known(a: Addon, item_id: int, vendor_price: int, item_link: str,
                       stack_count: int = 1, class_id: int = 0, sub_class_id: int = 0,
                       rarity: int = 1, min_level: int = 0) -> None:
    """Stage a KNOWN vendor price for `item_id`: the full CSV+link AHDB's `AddToItemDB`
    writes once `GetItemInfo` has resolved the item (Context 4), keyed by a v4key
    DERIVED from `item_id` (ground-truth shape 2 — never the bare numeric id itself)."""
    raw = f"{vendor_price},{stack_count},{class_id},{sub_class_id},{rarity},{min_level}{item_link}"
    a.g.MOCK_FLIPPER_SET_ITEMDB(_v4key(item_id), raw)


def set_item_db_bare(a: Addon, item_id: int, item_link: str) -> None:
    """Stage an UNCACHED itemDB entry: a bare link with no numeric vendor-price prefix
    (Context 4 / plan test 10) — `AuctionDB`'s own `HasItemInfo` distinguishes this from
    a resolved entry (it always starts with `"|"`); refuses with reason "no vendor
    price", never coerced to 0."""
    a.g.MOCK_FLIPPER_SET_ITEMDB(_v4key(item_id), item_link)


def _ze(v) -> str:
    """AHDB's own `zeroToEmpty`: a zero/nil field packs as the EMPTY string, never a
    literal "0" — `extractAuctionData` turns that back into `nil`, never a fabricated 0."""
    return "" if not v else str(v)


def set_ladder(a: Addon, item_link: str, *, found: bool = True, ts: int = 1000,
                count: int = 1, buyout: int | None = None, min_bid: int = 0,
                cur_bid: int = 0, timeleft: int = 1, seller: str = "") -> None:
    """Stage `AuctionDB:AHGetAuctionInfoByLink(item_link)`'s REAL return: a SINGLE table
    the mock's accessor AGGREGATES LIVE from a seller-keyed `rawData` ladder of
    comma-packed auction strings (ground-truth shapes 3 + 4) — never a caller-supplied
    aggregate, so AHDB's own ROUNDED per-unit `minBuyout` and the RAW exact total can
    genuinely differ without this mock faking the discrepancy by hand (plan test 9).
    `count`/`buyout` describe ONE auction — every plan test buys exactly one listing per
    press, so one auction is the whole ladder a candidate is evaluated against. Seller
    defaults to `""` (Classic Era always uses the empty-string seller). `found=False`
    stages a vendor-priced item with nothing currently listed (AHDB's own `{found=false}`
    shape, no rawData at all); a link never staged here at all defaults to that SAME
    `{found=false}` from the mock's accessor itself, not this setter."""
    if not found:
        a.g.MOCK_FLIPPER_SET_LADDER(item_link, False, ts, None)
        return
    if buyout is None:
        raise ValueError("buyout is required when found=True")
    auction = ",".join(_ze(v) for v in (timeleft, count, min_bid, buyout, cur_bid))
    raw_data = a.lua.table_from({seller: a.lua.table_from([auction])})
    a.g.MOCK_FLIPPER_SET_LADDER(item_link, True, ts, raw_data)


def set_ladder_multi(a: Addon, item_link: str, auctions: list[tuple[int, int]], *,
                      ts: int = 1000, seller: str = "") -> None:
    """Stage a ladder of SEVERAL comma-packed auctions under one seller -- `set_ladder`
    builds exactly one; identical-duplicate coverage (D3's shared `consumed` ledger)
    needs several. `auctions` is a list of `(count, buyout)` pairs, each describing one
    auction's item count and total buyout. Promoted out of
    `test_auctionflipper_consumed.py`'s former private `_set_ladder_multi` (ADR 0304) so
    a third private copy in a new spec isn't the duplication CLAUDE.md calls a bug."""
    packed = [",".join(_ze(v) for v in (1, count, 0, buyout, 0)) for count, buyout in auctions]
    raw = a.lua.table_from({seller: a.lua.table_from(packed)})
    a.g.MOCK_FLIPPER_SET_LADDER(item_link, True, ts, raw)


def set_ladder_error(a: Addon, item_link: str, error: str = "UNKNOWN_ITEM") -> None:
    """Stage `AuctionDB:AHGetAuctionInfoByLink(item_link)` returning a SINGLE
    `{error=...}` table -- AHDB erroring internally on a corrupt/unresolvable item (plan
    test 17), rather than the ordinary `found=false` "not currently listed" case
    (`set_ladder(found=False)`)."""
    a.g.MOCK_FLIPPER_SET_LADDER_ERROR(item_link, error)


_UNSET = object()   # distinguishes "total not given" (-> len(rows)) from an explicit
                    # `total=None` (-> genuine Lua nil, ADR 0304 B6) -- Python's own
                    # `None` can't serve as the "not given" sentinel too, or the two
                    # cases would collapse into one.


def set_live_list(a: Addon, rows: list[dict], total: int | None = _UNSET) -> None:
    """Stage the LIVE browse "list" results `Verify()`/`Execute()` read. Each row:
    `{item, link, name, count, buyout}` (a total buyout, not per-unit) — same shape as
    the Ironledger_Capture owner/bidder mocks.

    `total` models the real client's `GetNumAuctionItems("list")` second return,
    `totalAuctions` (ADR 0304 D7). Omitted, it DEFAULTS to `len(rows)` -- a COMPLETE
    answer -- so every pre-0304 call site (`batch == total` today) is unaffected. Pass
    an explicit larger int to model a partial page (D2), or `total=None` to model the
    real API reporting no total at all (a genuine Lua nil, B6) -- distinct from the
    omitted-argument default."""
    if total is _UNSET:
        total = len(rows)
    a.g.MOCK_FLIPPER_SET_LIST(a.lua.table_from([a.lua.table_from(r) for r in rows]), total)


def set_can_query(a: Addon, can: bool) -> None:
    a.g.MOCK_FLIPPER_SET_CAN_QUERY(can)


def set_ticker_interval(a: Addon, v) -> None:
    """Set `AuctionDB.tickerInterval` (ADR 0291 D15 -- the cadence `RepaintScanAge` reads
    LIVE at every repaint). LITERAL passthrough, no `or` default, so a spec can stage `0`,
    `-5`, or a genuinely malformed `"120"` string. Never calling this at all already models
    "absent" faithfully -- the mock's `AuctionDB` has no `tickerInterval` field today."""
    a.g.MOCK_FLIPPER_SET_TICKER_INTERVAL(v)


def unset_auction_db(a: Addon) -> None:
    a.g.MOCK_FLIPPER_UNSET_AUCTIONDB()


def unset_accessor(a: Addon) -> None:
    a.g.MOCK_FLIPPER_UNSET_ACCESSOR()


def call_ahend_of_scan_cb(a: Addon) -> None:
    """Model AHDB itself finishing a sweep and invoking its own end-of-scan callback
    (`MoLibAH.lua:760`, ADR 0291 D10) -- whatever `AuctionDB.AHendOfScanCB` currently
    resolves to: the mock's pre-existing implementation (no wrap installed), or the
    addon's D10 wrap once `AUCTION_HOUSE_SHOW` has installed it."""
    a.g.MOCK_FLIPPER_CALL_AHEND_OF_SCAN_CB()


def ahend_of_scan_cb_call_count(a: Addon) -> int:
    """How many times the PRE-EXISTING (pre-wrap) `AHendOfScanCB` implementation has
    actually run -- proves D10's wrap calls THROUGH to it rather than replacing it."""
    return int(a.g.MOCK_FLIPPER_AHEND_OF_SCAN_CB_CALLS())


def run_slash_flip(a: Addon) -> bool:
    """Type `/flip` through the same generic dispatch the real client uses (resolves
    whichever SLASH_<KEY>1 == "/flip" the addon registered). Returns False if nothing
    claimed the command (the addon doesn't exist yet, or registered a different one)."""
    return bool(a.g.MOCK_RUN_SLASH("/flip"))


def _rows(raw) -> list:
    """Flatten a `parse_file`-shaped 1-indexed dict (`{1: …, 2: …}`) into a Python list
    in document order — same idiom as `test_addon_bids.py`'s `_bid_rows`. `[]` for an
    empty Lua array, `[]` for anything that isn't a dict (nil/absent)."""
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def flipper_state(a: Addon) -> dict:
    """The whole `_G.AuctionFlipper` table as a pure-Python dict (`{}` if absent)."""
    obj = a.g.AuctionFlipper
    return _to_py(obj) if lua_type(obj) == "table" else {}


def candidates(a: Addon) -> list:
    return _rows(flipper_state(a).get("candidates"))


def row_of(a: Addon, item_id: int) -> int:
    """The 1-based board position `item_id` landed at. Board order is margin-sorted,
    so specs resolve a row by item rather than assuming its position."""
    for i, c in enumerate(candidates(a), start=1):
        if c.get("itemId") == item_id:
            return i
    raise AssertionError(f"item {item_id} is not on the board: {candidates(a)!r}")


def rejected(a: Addon) -> list:
    return _rows(flipper_state(a).get("rejected"))


def messages(a: Addon) -> list:
    return _rows(flipper_state(a).get("messages"))


def ready(a: Addon):
    return flipper_state(a).get("ready")


def buyable_index(a: Addon) -> int | None:
    """`AuctionFlipper.buyableIndex` (ADR 0305 D2/D3) -- the 1-based position in
    `candidates` a press would buy, or `None` when no row matches the live results.
    Same idiom as `ready(a)` above."""
    val = flipper_state(a).get("buyableIndex")
    return int(val) if isinstance(val, (int, float)) else None


def _legacy_buy_button_enabled(a: Addon) -> bool:
    """Whether `AuctionFlipperWindow.buyButton` reads enabled (ADR 0305 D3) -- reads the
    mock frame's OWN `Enable`/`Disable`/`IsEnabled` (harness addition), so this proves a
    genuine `:Disable()`/`:Enable()` call reached the button, not merely that
    `AuctionFlipper.buyableIndex` computed correctly. `True` when the window/button
    doesn't exist yet, matching a real button's default-enabled state."""
    return bool(a.g.MOCK_FLIPPER_BUY_BUTTON_ENABLED())


def _legacy_click_row(a: Addon, visual_row: int) -> bool:
    """Click row `visual_row` (1-based, the same position `refreshWindow()` paints it
    at) through the REAL registered OnClick on `AuctionFlipperRow<visual_row>` (ADR
    0306 D1) -- never a direct call to `AuctionFlipper.OnRowClick`. Returns `False`
    (a safe no-op, never an exception) when that row frame doesn't exist at all."""
    return bool(a.g.MOCK_FLIPPER_CLICK_ROW(visual_row))


def _legacy_row_is_clickable(a: Addon, visual_row: int) -> bool:
    """Whether `AuctionFlipperRow<visual_row>` is a REAL clickable widget -- a
    `CreateFrame("Button", ...)` with a registered OnClick script (ADR 0306's row
    widgets, replacing today's unclickable `FontString`s) -- proving A6's "driven
    through a widget, not a bypassed direct call" requirement independently of
    whether a click has actually been made yet."""
    return bool(a.g.MOCK_FLIPPER_ROW_IS_CLICKABLE(visual_row))


def set_waiting_for_ah(a: Addon, b: bool) -> None:
    """Stage AHDB's own `AuctionDB.waitingForAH` (ADR 0306 D3's guard) directly."""
    a.g.MOCK_FLIPPER_SET_WAITING_FOR_AH(b)


def set_ah_in_dump(a: Addon, b: bool) -> None:
    """Stage AHDB's own `AuctionDB.AHinDump` (ADR 0306 D3's guard) directly."""
    a.g.MOCK_FLIPPER_SET_AH_IN_DUMP(b)


def selected_index(a: Addon) -> int | None:
    """`AuctionFlipper.selectedIndex` (ADR 0306) -- nil, or the 1-based index into
    `candidates` a row click armed. Same idiom as `buyable_index(a)` above."""
    val = flipper_state(a).get("selectedIndex")
    return int(val) if isinstance(val, (int, float)) else None


def selection_state(a: Addon) -> str:
    """The REAL `AuctionFlipper.SelectionState()` (ADR 0306 D6/Ruling 1) -- one of
    `"none" | "ready" | "searching" | "refused"`. Called directly (it is a PURE
    function, no widget wiring to prove), unlike `click_row` above."""
    return a.g.AuctionFlipper.SelectionState()


def _legacy_buy_button_label(a: Addon) -> str | None:
    """The Buy button's REAL rendered text (ADR 0306 D7/Ruling 4), or `None` when the
    window/button doesn't exist yet."""
    text = a.g.MOCK_FLIPPER_BUY_BUTTON_TEXT()
    return text if isinstance(text, str) else None


def _color3(raw) -> tuple[float, float, float] | None:
    """Flatten a colour helper's Lua array table (`{r, g, b}`, never a bare multi-return
    -- lupa truncates those crossing the boundary) into a 3-tuple. `None` for anything
    that isn't a dict (a genuine Lua nil -- `SetTextColor` was never called). Same
    document-order flattening idiom as `_rows` above."""
    if not isinstance(raw, dict):
        return None
    return tuple(raw[k] for k in sorted(raw))


def _legacy_state_line_text(a: Addon) -> str | None:
    """`window.stateText`'s REAL rendered text (ADR 0306 D6), or `None` when the window
    doesn't exist yet, the field was never assigned (today, RED), or it resolved to the
    harness's `_noop` widget stand-in."""
    text = a.g.MOCK_FLIPPER_STATE_LINE_TEXT()
    return text if isinstance(text, str) else None


def _legacy_state_line_color(a: Addon) -> tuple[float, float, float] | None:
    """`window.stateText`'s REAL colour (ADR 0306 D6), or `None` when `SetTextColor` was
    never called on it -- distinct from an explicit white `(1, 1, 1)` (harness addition:
    `SetTextColor`/`GetTextColor` on `CreateFrame`'s mock frame, `tests/wow_addon_harness.py`)."""
    return _color3(_to_py(a.g.MOCK_FLIPPER_STATE_LINE_COLOR()))


def _legacy_row_name_text(a: Addon, visual_row: int) -> str | None:
    """Row `visual_row`'s name FontString's REAL rendered text via `row.nameText` (ADR
    0306 D6's new field reference onto the SAME object the addon's private `rowName[i]`
    already holds), or `None` when the row/field doesn't exist."""
    text = a.g.MOCK_FLIPPER_ROW_NAME_TEXT(visual_row)
    return text if isinstance(text, str) else None


def _legacy_row_name_color(a: Addon, visual_row: int) -> tuple[float, float, float] | None:
    """Row `visual_row`'s name FontString's REAL colour, or `None` when `SetTextColor`
    was never called on it -- an EMPTY slot's name text is never coloured at all (only
    `SetText("")`), which is what lets a spec prove the accessor genuinely distinguishes
    "never coloured" from an explicit white."""
    return _color3(_to_py(a.g.MOCK_FLIPPER_ROW_NAME_COLOR(visual_row)))


def _legacy_empty_text(a: Addon) -> str | None:
    """`window.emptyText`'s REAL rendered text (ADR 0306 D6 amendment), or `None` when
    the window doesn't exist yet, the field was never assigned (today, RED), or it
    resolved to the harness's `_noop` widget stand-in."""
    text = a.g.MOCK_FLIPPER_EMPTY_TEXT()
    return text if isinstance(text, str) else None


def _legacy_empty_text_shown(a: Addon) -> bool | None:
    """Whether `window.emptyText` is genuinely SHOWN (ADR 0306 D6 amendment) -- `None`
    when the window/field doesn't exist yet (today, RED)."""
    val = a.g.MOCK_FLIPPER_EMPTY_SHOWN()
    return val if isinstance(val, bool) else None


def staged_scan_state(a: Addon):
    """`AuctionFlipper.stagedScanState` (ADR 0291 D15) -- `"ok"` / `"no_scan"` /
    `"other_realm"`, or `None` if `Stage()` has never run."""
    return flipper_state(a).get("stagedScanState")


def staged_scan_ts(a: Addon):
    """`AuctionFlipper.stagedScanTs` (ADR 0291 D15) -- the number `Stage()` captured, or
    `None`. `_to_py` (the harness's Lua-table-to-dict conversion `flipper_state` uses) DROPS
    nil values, so an unset `stagedScanTs` reads back as an ABSENT key -- indistinguishable,
    on the Python side, from the field never having been written at all -- and `.get`
    already answers `None` for a missing key either way, which is exactly what D15 requires
    (`nil` whenever the state is not `"ok"`)."""
    return flipper_state(a).get("stagedScanTs")


def _legacy_scan_age_text(a: Addon) -> str | None:
    """The composed `colorCode .. text .. "|r"` `RepaintScanAge` writes into the window's
    `scanAgeText` FontString (ADR 0291 D15), or `None` when the window isn't built yet OR
    the field hasn't been assigned. The Lua-side helper (`MOCK_FLIPPER_SCAN_AGE_TEXT`)
    discriminates a real FontString from the harness's self-returning `_noop` frame-field
    stand-in by metatable (`_noop` alone is callable) -- see its definition above for why a
    plain `GetText()` read cannot make that call on its own."""
    text = a.g.MOCK_FLIPPER_SCAN_AGE_TEXT()
    return text if isinstance(text, str) else None


def _legacy_scan_summary_text(a: Addon) -> str | None:
    """The new summary line's REAL rendered text (ADR 0323 R6), read via
    `window.scanSummaryText` -- `None` when the window isn't built yet, the field
    was never assigned (today, RED), or it resolved to the harness's `_noop` widget
    stand-in. Same "absent means None" idiom as `scan_age_text`/`empty_text` above."""
    text = a.g.MOCK_FLIPPER_SCAN_SUMMARY_TEXT()
    return text if isinstance(text, str) else None


def _legacy_row_info_text(a: Addon, visual_row: int) -> str | None:
    """Row `visual_row`'s info FontString's REAL rendered text via `row.infoText` (ADR
    0323 R7's new field reference onto the SAME object the addon's private
    `rowInfo[i]` already holds, mirroring `row_name_text`'s `row.nameText`), or `None`
    when the row/field doesn't exist."""
    text = a.g.MOCK_FLIPPER_ROW_INFO_TEXT(visual_row)
    return text if isinstance(text, str) else None


def scan_summary_anchor_y(a: Addon) -> float | None:
    """`window.scanSummaryText`'s first registered `SetPoint` Y offset (ADR 0323 R7's
    layout ruling: the summary line must sit wholly below the title bar), or `None`
    when the window/field doesn't exist or has never been anchored at all."""
    val = a.g.MOCK_FLIPPER_SCAN_SUMMARY_ANCHOR_Y()
    return float(val) if isinstance(val, (int, float)) else None


def _legacy_header_item_text(a: Addon) -> str | None:
    """`window.headerItem`'s REAL rendered text (ADR 0323 R12), or `None` when the
    window isn't built yet, the field was never assigned (today, RED -- R12's header
    row doesn't exist yet), or it resolved to the harness's `_noop` widget stand-in."""
    text = a.g.MOCK_FLIPPER_HEADER_ITEM_TEXT()
    return text if isinstance(text, str) else None


def _legacy_header_count_text(a: Addon) -> str | None:
    """`window.headerCount`'s REAL rendered text (ADR 0323 R12), same idiom as
    `header_item_text` above."""
    text = a.g.MOCK_FLIPPER_HEADER_COUNT_TEXT()
    return text if isinstance(text, str) else None


def _legacy_header_price_text(a: Addon) -> str | None:
    """`window.headerPrice`'s REAL rendered text (ADR 0323 R12), same idiom as
    `header_item_text` above."""
    text = a.g.MOCK_FLIPPER_HEADER_PRICE_TEXT()
    return text if isinstance(text, str) else None


def _legacy_header_profit_text(a: Addon) -> str | None:
    """`window.headerProfit`'s REAL rendered text (ADR 0323 R12), same idiom as
    `header_item_text` above."""
    text = a.g.MOCK_FLIPPER_HEADER_PROFIT_TEXT()
    return text if isinstance(text, str) else None


def header_anchor_y(a: Addon) -> float | None:
    """`window.headerItem`'s first registered `SetPoint` Y offset (ADR 0323 R12's
    layout ruling: the header sits below the scan summary line and above the first
    row), or `None` when the window/field doesn't exist or has never been anchored."""
    val = a.g.MOCK_FLIPPER_HEADER_ANCHOR_Y()
    return float(val) if isinstance(val, (int, float)) else None


def _legacy_row_count_text(a: Addon, visual_row: int) -> str | None:
    """Row `visual_row`'s own COUNT FontString via `row.countText` (ADR 0323 R12 --
    the count moves out of the name text's " x<count>" suffix into its own field), or
    `None` when the row/field doesn't exist."""
    text = a.g.MOCK_FLIPPER_ROW_COUNT_TEXT(visual_row)
    return text if isinstance(text, str) else None


def row_frame_anchor_y(a: Addon, visual_row: int) -> float | None:
    """Row `visual_row`'s own FRAME (the `AuctionFlipperRow<i>` Button widget, never
    a FontString nested inside it) first registered `SetPoint` Y offset (ADR 0323
    R12's layout ruling: the header sits above the first row), or `None` when the
    row/field doesn't exist or has never been anchored."""
    val = a.g.MOCK_FLIPPER_ROW_FRAME_ANCHOR_Y(visual_row)
    return float(val) if isinstance(val, (int, float)) else None


def last_action(a: Addon):
    """`lastAction` (`{ok, reason, itemId, quantity, totalPrice}`) or None (never set)."""
    state = flipper_state(a)
    val = state.get("lastAction")
    return val if isinstance(val, dict) else None


def bid_calls(a: Addon) -> list:
    """Every recorded `PlaceAuctionBid(type, index, amount)` call, in call order."""
    return _rows(_to_py(a.g.FLIPPER_BID_CALLS))


def query_calls(a: Addon) -> list:
    """Every recorded `QueryAuctionItems(...)` call, in call order. Projected to the
    pre-0318 `{name, exactMatch}` shape ONLY, for byte-for-byte backward compatibility
    with every existing dict-equality assertion ADR 0318 does not name for amendment
    (`tests/test_auctionflipper_selection.py`'s
    `test_click_row_absent_from_browse_issues_exactly_one_exact_match_query`). The
    ADR 0318 `page`/sort-ordering fields the mock now ALSO records live on the same
    underlying Lua entries — read them via `query_pages`/`query_sort_counts` below."""
    calls = _rows(_to_py(a.g.FLIPPER_QUERY_CALLS))
    return [{"name": c.get("name"), "exactMatch": c.get("exactMatch")} for c in calls]


def query_pages(a: Addon) -> list:
    """The `page` argument of every recorded `QueryAuctionItems(...)` call, in call
    order (ADR 0318 D1/D4) — the accessor the page-advance tests use to prove which page
    each successive click asked for. Kept SEPARATE from `query_calls()` (see its
    docstring for why)."""
    calls = _rows(_to_py(a.g.FLIPPER_QUERY_CALLS))
    return [c.get("page") for c in calls]


def query_sort_counts(a: Addon) -> list:
    """How many `SortAuctionSetSort` calls had already happened at the moment each
    recorded `QueryAuctionItems` call fired, in call order (ADR 0318 D3) — the ordering
    proof: when a sort rides every query (never just the first), the Nth query's own
    value equals N."""
    calls = _rows(_to_py(a.g.FLIPPER_QUERY_CALLS))
    return [int(c["sortCallsAtQuery"]) if "sortCallsAtQuery" in c else 0 for c in calls]


def sort_calls(a: Addon) -> list:
    """Every recorded `SortAuctionSetSort(type, column)` call, in call order (ADR 0318
    D3)."""
    return _rows(_to_py(a.g.FLIPPER_SORT_CALLS))


def apply_sort_call_count(a: Addon) -> int:
    """How many times `SortAuctionApplySort` was called — must stay 0 forever (ADR 0318
    D3: 'riding the same query at no extra round trip... with no SortAuctionApplySort')."""
    return int(a.g.FLIPPER_APPLY_SORT_CALLS)


def set_dump_ok(a: Addon, ok: bool) -> None:
    """Stage `CanSendAuctionQuery()`'s SECOND return, `dumpOk` (ADR 0318 D7) —
    independently of the first (`set_can_query`), so a spec can prove the addon
    destructures ONLY the first."""
    a.g.MOCK_FLIPPER_SET_DUMP_OK(ok)


def set_page_size(a: Addon, n) -> None:
    """Stage the client global `NUM_AUCTION_ITEMS_PER_PAGE` (ADR 0318 D4) — LITERAL
    passthrough, so a spec can stage a non-50 int or a genuinely malformed value; see
    `unset_page_size` for the "absent entirely" case."""
    a.g.MOCK_FLIPPER_SET_PAGE_SIZE(n)


def unset_page_size(a: Addon) -> None:
    """Model a client build/timing window where `NUM_AUCTION_ITEMS_PER_PAGE` has not
    resolved (ADR 0318 D4's "never claims exhaustion" defensive rail)."""
    a.g.MOCK_FLIPPER_UNSET_PAGE_SIZE()


def stage_paged_list(a: Addon, rows: list, page_size: int, total: int | None = None) -> None:
    """Stage a FULL virtual multi-page live-browse result set (ADR 0318 D1/D4):
    `QueryAuctionItems`'s own `page` argument slices `page_size` rows from it on every
    call, so a click-driven query for page N genuinely serves rows
    `[N*page_size, N*page_size+page_size)` through `GetNumAuctionItems("list")` — exactly
    as the real client pages a live result set. `total` defaults to `len(rows)`."""
    if total is None:
        total = len(rows)
    a.g.MOCK_FLIPPER_SET_PAGED_LIST(
        a.lua.table_from([a.lua.table_from(r) for r in rows]), page_size, total)


def clear_paged_list(a: Addon) -> None:
    """Discard a staged multi-page result set (ADR 0318 D1/D4) — reverts
    `QueryAuctionItems` to a pure recording no-op."""
    a.g.MOCK_FLIPPER_CLEAR_PAGED_LIST()


def right_click_row(a: Addon, visual_row: int) -> bool:
    """Right-click row `visual_row` (ADR 0318 D2) through the REAL registered OnClick,
    via the button-aware `Click()` the harness now supports — never a direct call to
    `AuctionFlipper.OnRowClick`. Returns `False` (a safe no-op) when that row frame
    doesn't exist at all — same idiom as `click_row` above."""
    return bool(a.g.MOCK_FLIPPER_RIGHT_CLICK_ROW(visual_row))


def row_registered_for_both_buttons(a: Addon, visual_row: int) -> bool:
    """Whether row `visual_row` genuinely registered to receive BOTH mouse buttons (ADR
    0318 D2) — via `"AnyUp"`/`"AnyDown"` or the explicit Left+Right pair."""
    return bool(a.g.MOCK_FLIPPER_ROW_REGISTERED_FOR_BOTH_BUTTONS(visual_row))


def search_page(a: Addon) -> int | None:
    """`AuctionFlipper.searchPage` (ADR 0318 D1/D8/D9) — the 0-based page last
    REQUESTED for the current selection, or `None` whenever nothing is selected."""
    val = flipper_state(a).get("searchPage")
    return int(val) if isinstance(val, (int, float)) else None


def search_total(a: Addon) -> int | None:
    """`AuctionFlipper.searchTotal` (ADR 0318 D9) — `totalAuctions` as reported by an
    answer that landed FOR THIS SELECTION, or `None` until then."""
    val = flipper_state(a).get("searchTotal")
    return int(val) if isinstance(val, (int, float)) else None


def search_exhausted(a: Addon) -> bool:
    """`AuctionFlipper.searchExhausted` (ADR 0318 D5) — the stateful terminal flag: every
    page walked, no match."""
    return bool(flipper_state(a).get("searchExhausted"))


# ── ADR 0322 -- the modern (C_AuctionHouse) search/buy arm ------------------------
# Thin Python wrappers over the harness-level mock added to tests/wow_addon_harness.py
# _PRELUDE (additive, shared by Ironledger_Capture's own D2 owned-auctions spec --
# that module reads the SAME C_AuctionHouse global directly rather than through a
# second, AuctionFlipper-flavoured copy of these wrappers).

def set_throttle_ready(a: Addon, ready: bool) -> None:
    """Stage C_AuctionHouse.IsThrottledMessageSystemReady() (R4, measured
    2026-10-08) -- defaults True (every spec that never calls this models the
    common "ready" case)."""
    a.g.MOCK_SET_THROTTLE_READY(ready)


def stage_detailed_item_level(a: Addon, item_link, level) -> None:
    """ADR 0607 H2: stage what `C_Item.GetDetailedItemLevelInfo(item_link)` answers for that
    exact argument (a link string or an item id). `None` answers nil (the client does not
    know the level). A link never staged answers the mock's default level, 1."""
    a.g.MOCK_SET_DETAILED_ITEM_LEVEL(item_link, level)


def stage_commodity_search_results(a: Addon, item_id: int, tiers: list[dict]) -> None:
    """Stage GetNumCommoditySearchResults(item_id)/GetCommoditySearchResultInfo(item_id,
    i)'s answer -- tiers in the given (1-indexed) order, each a price-tier dict
    (measured shape: unitPrice, quantity summed across owners, timeLeftSeconds,
    plus whatever else a test stages) -- the real client answers cheapest tier first,
    so a test orders tiers that way itself; this mock does no sorting of its own."""
    rows = a.lua.table_from([a.lua.table_from(t) for t in tiers])
    a.g.MOCK_SET_COMMODITY_SEARCH_RESULTS(item_id, rows)


def stage_item_search_results(a: Addon, item_id: int, rows: list[dict], *,
                              item_level: int | None = None, suffix: int = 0) -> None:
    """Stage GetNumItemSearchResults(itemKey)/GetItemSearchResultInfo(itemKey, i)'s
    answer for item_id -- rows in the given (1-indexed) order, each one auction
    (measured shape: auctionID, buyoutAmount as the stack total, quantity, a
    timeLeft band). ADR 0607 H3: with `item_level` given the rows are staged under the
    full key `"id:level:suffix"` and answer only a search for exactly that key; without it
    they answer any key of the item (the pre-0607 behaviour)."""
    lrows = a.lua.table_from([a.lua.table_from(r) for r in rows])
    if item_level is None:
        a.g.MOCK_SET_ITEM_SEARCH_RESULTS(item_id, lrows)
    else:
        a.g.MOCK_SET_ITEM_SEARCH_RESULTS_BY_KEY(f"{item_id}:{item_level}:{suffix}", lrows)


def fire_commodity_search_results_updated(a: Addon, item_id: int) -> None:
    """Deliver COMMODITY_SEARCH_RESULTS_UPDATED(itemID) -- measured to fire TWICE per
    search; call this twice to model that, once for the single-answer case."""
    a.fire("COMMODITY_SEARCH_RESULTS_UPDATED", item_id)


def fire_item_search_results_updated(a: Addon, item_key) -> None:
    """Deliver ITEM_SEARCH_RESULTS_UPDATED(itemKey). item_key may be a bare item id
    (int) or a dict shaped like MakeItemKey's own answer, sent as-is. ADR 0607 H4: a bare
    id sends `{itemID=id, itemLevel=1, itemSuffix=0, battlePetSpeciesID=0}`, a plain fixture
    item at the mock's default level (`C_Item.GetDetailedItemLevelInfo`, 1), which is exactly
    the key the addon builds for an unstaged plain item."""
    if isinstance(item_key, int):
        item_key = {"itemID": item_key, "itemLevel": 1, "itemSuffix": 0,
                    "battlePetSpeciesID": 0}
    key = a.lua.table_from(item_key)
    a.fire("ITEM_SEARCH_RESULTS_UPDATED", key)


def fire_commodity_price_updated(a: Addon, unit_price: int, total_price: int) -> None:
    """Deliver COMMODITY_PRICE_UPDATED(unitPrice, totalPrice) -- measured to carry NO
    item/quantity identity at all; the addon must track "which quote is this" itself."""
    a.fire("COMMODITY_PRICE_UPDATED", unit_price, total_price)


def fire_commodity_purchase_succeeded(a: Addon) -> None:
    """Deliver COMMODITY_PURCHASE_SUCCEEDED() -- measured to carry no arguments at
    all."""
    a.fire("COMMODITY_PURCHASE_SUCCEEDED")


def stage_item_key_info(a: Addon, item_id: int, is_commodity: bool) -> None:
    """Stage `C_AuctionHouse.GetItemKeyInfo(itemKey)`'s known answer for `item_id`
    (ADR 0322 R10 item 4, measured shape `item_key_info` in
    `forever_beta_1.60.1.70291_auction_shapes.json`) -- unstaged (or cleared via
    `clear_item_key_info`) answers `nil`, the real API's "item info not loaded yet"
    case."""
    a.g.MOCK_SET_ITEM_KEY_INFO(item_id, is_commodity)


def clear_item_key_info(a: Addon, item_id: int) -> None:
    """Revert `item_id`'s `GetItemKeyInfo` answer to `nil` (ADR 0322 R10 item 4) --
    models the item info never having loaded, or a client cache quirk clearing it."""
    a.g.MOCK_CLEAR_ITEM_KEY_INFO(item_id)


def fire_item_key_item_info_received(a: Addon, item_id: int) -> None:
    """Deliver ITEM_KEY_ITEM_INFO_RECEIVED(itemID) (ADR 0322 R10 item 4) -- fires
    when a previously-nil `GetItemKeyInfo` answer's item info arrives."""
    a.fire("ITEM_KEY_ITEM_INFO_RECEIVED", item_id)


def search_query_calls(a: Addon) -> list[dict]:
    """Every recorded C_AuctionHouse.SendSearchQuery(itemKey, sorts, separateOwnerItems)
    call, in call order."""
    return _rows(_to_py(a.g.MOCK_AUC_SEARCH_CALLS()))


def commodity_start_calls(a: Addon) -> list[dict]:
    """Every recorded StartCommoditiesPurchase(itemID, quantity, unitPrice) call, in
    call order."""
    return _rows(_to_py(a.g.MOCK_AUC_START_CALLS()))


def commodity_confirm_calls(a: Addon) -> list[dict]:
    """Every recorded ConfirmCommoditiesPurchase(itemID, quantity) call, in call
    order."""
    return _rows(_to_py(a.g.MOCK_AUC_CONFIRM_CALLS()))


def commodity_cancel_call_count(a: Addon) -> int:
    """How many times CancelCommoditiesPurchase() (takes no args, measured) has been
    called."""
    return int(a.g.MOCK_AUC_CANCEL_CALL_COUNT())


def modern_bid_calls(a: Addon) -> list[dict]:
    """Every recorded C_AuctionHouse.PlaceBid(auctionID, amount) call, in call order
    -- a DISTINCT recorder from the legacy PlaceAuctionBid (bid_calls above), so a
    spec can assert one is empty while the other is populated."""
    return _rows(_to_py(a.g.MOCK_AUC_PLACE_BID_CALLS()))


def flip_marks(a: Addon) -> list[dict]:
    """ADR 0623: every recorded `C_AuctionHouse` purchase/search call's `{call, marker}`, where
    `marker` is `Ironledger_Market.flipPurchase` at call time (nil -> None), in call order."""
    return a.flip_marks()


def make_auction_call_raise(a: Addon, call: str, on: bool = True) -> None:
    """ADR 0623: make the stubbed `C_AuctionHouse.<call>` record its mark and then `error("boom")`."""
    a.make_auction_call_raise(call, on)


def stage_container_free_slots(a: Addon, bag: int, free: int, family: int = 0) -> None:
    """Stage C_Container.GetContainerNumFreeSlots(bag) -> (free, family) -- an
    unstaged bag answers (0, 0) (the harness default)."""
    a.g.MOCK_SET_CONTAINER_FREE_SLOTS(bag, free, family)


def stage_item_family(a: Addon, item_id: int, family: int) -> None:
    """Stage C_Item.GetItemFamily(item_id) -- an unstaged item answers 0
    (unrestricted family, the harness default)."""
    a.g.MOCK_SET_ITEM_FAMILY(item_id, family)


# ── ADR 0323 R13 -- the fixed column grid and the selection tint ─────────────────

def window_width(a: Addon) -> float | None:
    """`window._width` (ADR 0323 R13 widened the modern-arm window to 400px, ADR 0452
    R3 to 472px; Era's own stays 360), or `None` when the window doesn't exist yet."""
    val = a.g.MOCK_FLIPPER_WINDOW_WIDTH()
    return float(val) if isinstance(val, (int, float)) else None


def header_edges(a: Addon, field: str) -> tuple[float, float] | None:
    """`window.<field>`'s own ABSOLUTE (left, right) X edges (ADR 0323 R13's fixed
    column grid), resolved by walking its `SetPoint` anchor chain back to the
    window -- implementation-agnostic to WHICH frame the chain names along the way.
    `field` is one of `"headerItem"`/`"headerCount"`/`"headerPrice"`/
    `"headerProfit"`. `None` when the field doesn't exist or its chain cannot be
    resolved (today, RED -- none of R13's grid is built yet)."""
    raw = _to_py(a.g.MOCK_FLIPPER_HEADER_EDGES(field))
    if not isinstance(raw, dict):
        return None
    return (raw["left"], raw["right"])


def row_field_edges(a: Addon, visual_row: int, field: str) -> tuple[float, float] | None:
    """Row `visual_row`'s `<field>` (or the row's own FRAME, via `field="frame"`)
    ABSOLUTE (left, right) X edges -- same resolver/idiom as `header_edges` above.
    `field` is one of `"frame"`/`"nameText"`/`"countText"`/`"priceText"`/
    `"profitText"`."""
    raw = _to_py(a.g.MOCK_FLIPPER_ROW_FIELD_EDGES(visual_row, field))
    if not isinstance(raw, dict):
        return None
    return (raw["left"], raw["right"])


def _legacy_row_price_text(a: Addon, visual_row: int) -> str | None:
    """Row `visual_row`'s own PRICE FontString via `row.priceText` (ADR 0323 R13 --
    price and profit split off the combined `row.infoText`), or `None` when the
    row/field doesn't exist (today, RED)."""
    text = a.g.MOCK_FLIPPER_ROW_PRICE_TEXT(visual_row)
    return text if isinstance(text, str) else None


def _legacy_row_profit_text(a: Addon, visual_row: int) -> str | None:
    """Row `visual_row`'s own PROFIT FontString via `row.profitText`, same idiom as
    `row_price_text` above."""
    text = a.g.MOCK_FLIPPER_ROW_PROFIT_TEXT(visual_row)
    return text if isinstance(text, str) else None


def row_font(a: Addon, visual_row: int, field: str) -> str | None:
    """The TEMPLATE row `visual_row`'s `<field>` FontString was created with (ADR
    0323 R13: "every row uses one font, the small row font"), or `None` when the
    row/field doesn't exist, or the mock's font-template capture never saw a call
    at all."""
    text = a.g.MOCK_FLIPPER_ROW_FONT(visual_row, field)
    return text if isinstance(text, str) else None


def row_word_wrap_off(a: Addon, visual_row: int, field: str) -> bool | None:
    """ADR 0478: `None` when row/field absent, else whether `SetWordWrap(false)` was
    explicitly called on that FontString."""
    v = a.g.MOCK_FLIPPER_ROW_WORD_WRAP_OFF(visual_row, field)
    return v if isinstance(v, bool) else None


def urow_word_wrap_off(a: Addon, i: int, field: str) -> bool | None:
    v = a.g.MOCK_FLIPPER_UROW_WORD_WRAP_OFF(i, field)
    return v if isinstance(v, bool) else None


def row_tint(a: Addon, visual_row: int) -> tuple[float, float, float, float] | None:
    """Row `visual_row`'s own selection-tint TEXTURE colour (ADR 0323 R13: "the
    selected row carries a translucent background tint ... whose colour names its
    state") as `(r, g, b, a)`, or `None` when the row/texture doesn't exist, is
    hidden, or was never coloured with an explicit alpha at all (today, RED -- no
    row has a tint texture)."""
    raw = _to_py(a.g.MOCK_FLIPPER_ROW_TINT(visual_row))
    if not isinstance(raw, dict):
        return None
    return tuple(raw[k] for k in sorted(raw))


# ── ADR 0452 -- the Total profit column ──────────────────────────────────────────

def _legacy_header_total_profit_text(a: Addon) -> str | None:
    """`window.headerTotalProfit`'s text (ADR 0452 R1), or `None` when absent."""
    text = a.g.MOCK_FLIPPER_HEADER_TOTAL_PROFIT_TEXT()
    return text if isinstance(text, str) else None


def _legacy_row_total_profit_text(a: Addon, visual_row: int) -> str | None:
    """Row `visual_row`'s `row.totalProfitText` text (ADR 0452 R1), or `None` when the
    row/field doesn't exist; `""` on an empty slot."""
    text = a.g.MOCK_FLIPPER_ROW_TOTAL_PROFIT_TEXT(visual_row)
    return text if isinstance(text, str) else None


def row_field_color(a: Addon, visual_row: int, field: str) -> tuple[float, float, float] | None:
    """Row `visual_row`'s `<field>` FontString colour `(r, g, b)`, or `None` when the
    field is absent or never coloured."""
    return _color3(_to_py(a.g.MOCK_FLIPPER_ROW_FIELD_COLOR(visual_row, field)))


# ── ADR 0453 -- the button strip geometry ────────────────────────────────────────

def widget_rect(a: Addon, target: str) -> dict | None:
    """`target`'s resolved window-local rect `{left, right, top, bottom, centerX,
    centerY}` (origin the window's top-left; y in WoW offset convention: 0 at the window
    top, negative downward), or `None` when the widget is missing or unresolvable.
    `target` is a window field name (`"buyButton"`, `"scanButton"`, `"stateText"`,
    `"emptyText"`, `"headerItem"`, ...) or `"row:<i>"`."""
    raw = _to_py(a.g.MOCK_FLIPPER_WIDGET_RECT(target))
    return raw if isinstance(raw, dict) else None


def window_height(a: Addon) -> float | None:
    """`window._height`, or `None` when the window doesn't exist yet."""
    val = a.g.MOCK_FLIPPER_WINDOW_HEIGHT()
    return float(val) if isinstance(val, (int, float)) else None


def state_justify_h(a: Addon) -> str | None:
    """`window.stateText`'s recorded `SetJustifyH` value, or `None` when never set."""
    val = a.g.MOCK_FLIPPER_STATE_JUSTIFY_H()
    return val if isinstance(val, str) else None


# ── ADR 0472 -- the "Can't afford" section ───────────────────────────────────────

def unaffordable_rows(a: Addon) -> list:
    """`AuctionFlipper.unaffordable` (every listed row, in order) as plain dicts; `[]`
    when absent (today, RED)."""
    return _rows(flipper_state(a).get("unaffordable"))


def unaffordable_ids(a: Addon) -> list:
    return [r.get("itemId") for r in unaffordable_rows(a)]


def _legacy_urow_text(a: Addon, i: int, field: str) -> str | None:
    """Section row `i`'s `<field>` text; `None` when the frame/field is absent, `""` empty."""
    text = a.g.MOCK_FLIPPER_UROW_TEXT(i, field)
    return text if isinstance(text, str) else None


def urow_color(a: Addon, i: int, field: str):
    return _color3(_to_py(a.g.MOCK_FLIPPER_UROW_COLOR(i, field)))


def urow_font(a: Addon, i: int, field: str) -> str | None:
    text = a.g.MOCK_FLIPPER_UROW_FONT(i, field)
    return text if isinstance(text, str) else None


def urow_edges(a: Addon, i: int, field: str) -> tuple[float, float] | None:
    """(left, right) of section row `i`'s `<field>` (or `"frame"`)."""
    raw = _to_py(a.g.MOCK_FLIPPER_UROW_EDGES(i, field))
    if not isinstance(raw, dict):
        return None
    return (raw["left"], raw["right"])


def _legacy_urow_shown(a: Addon, i: int) -> bool | None:
    val = a.g.MOCK_FLIPPER_UROW_SHOWN(i)
    return bool(val) if isinstance(val, bool) else None


def _legacy_urow_has_click_script(a: Addon, i: int) -> bool:
    return bool(a.g.MOCK_FLIPPER_UROW_HAS_CLICK_SCRIPT(i))


def _legacy_urow_has_field(a: Addon, i: int, name: str) -> bool:
    return bool(a.g.MOCK_FLIPPER_UROW_HAS_FIELD(i, name))


def _legacy_click_urow(a: Addon, i: int) -> bool:
    """Run a registered click script on section row `i`; `False` if there is none."""
    return bool(a.g.MOCK_FLIPPER_CLICK_UROW(i))


def uheader_text(a: Addon, field: str) -> str | None:
    """A window-level FontString's text by field name (`unaffordableHeading`,
    `unaffordableHeaderItem`, ...); `None` when absent."""
    text = a.g.MOCK_FLIPPER_WFIELD_TEXT(field)
    return text if isinstance(text, str) else None


def uheader_font(a: Addon, field: str) -> str | None:
    text = a.g.MOCK_FLIPPER_WFIELD_FONT(field)
    return text if isinstance(text, str) else None


def uheader_edges(a: Addon, field: str) -> tuple[float, float] | None:
    raw = _to_py(a.g.MOCK_FLIPPER_WFIELD_EDGES(field))
    if not isinstance(raw, dict):
        return None
    return (raw["left"], raw["right"])


def widget_shown(a: Addon, target: str) -> bool | None:
    """IsShown of a window field, `"row:<i>"` or `"urow:<i>"`; `None` when absent."""
    val = a.g.MOCK_FLIPPER_WIDGET_SHOWN(target)
    return bool(val) if isinstance(val, bool) else None


# ═══ ADR 0613: the modern client shows the board in a TAB of the auction house ══════════════
# The window accessors above read `AuctionFlipperWindow`, which the modern client no longer
# builds. Each helper named here keeps its signature and answers from the tab on a modern boot
# (a client with `C_AuctionHouse`); an Era boot (the window) answers exactly as before.

from tests.auctionflipper_tab import (  # noqa: E402
    browse_more_calls, browse_query_calls, browse_result, button_template, close_ah,
    fire_ah_close, fire_ah_show, fire_browse_failure, fire_browse_results_added,
    fire_browse_results_updated, flip_slash, flipper_tab_created, frame as _frame,
    gsc, list_click, list_columns, list_entries, list_highlighted, list_state,
    select_flipper_tab, show_ah, stage_browse_results, stage_item_name,
    tab_fontstring_text,
)

_EMPTY_SLOTS = 14   # a row slot with no entry reads empty, like an unused slot of the old window


def _modern(a: Addon) -> bool:
    return lua_type(a.g.C_AuctionHouse) == "table"


def _entry(a: Addon, which: str, n: int):
    entries = list_entries(a, which)
    return entries[n - 1] if 1 <= n <= len(entries) else None


def _candidate_of(a: Addon, entry: dict) -> dict:
    """The board row (`AuctionFlipper.candidates` / `.unaffordable`) an entry stands for."""
    for pool in (candidates(a), unaffordable_rows(a)):
        for c in pool:
            if c.get("rowKey") == entry.get("rowKey"):
                return c
    return {}


def _slot_text(a: Addon, which: str, n: int, fmt):
    entry = _entry(a, which, n)
    if entry is None:
        return "" if 1 <= n <= _EMPTY_SLOTS else None
    return fmt(entry)


def _header_for(a: Addon, which: str, *, field: str | None = None, template: str | None = None):
    for col in list_columns(a, which):
        if field is not None and col.get("extra") == [field]:
            return col.get("headerText")
        if template is not None and template in str(col.get("cellTemplate")):
            return col.get("headerText")
    return None


def click_row(a: Addon, visual_row: int) -> bool:
    """Click row `visual_row`. On the modern client that is Blizzard's left click on the
    list line, and a click on an item row sends a browse first (ADR 0613 D4): this helper then
    answers that browse the way the auction house does, with the clicked row's item listed, so
    a spec about what follows the click (the search, the arming, the buy) starts from a
    cooperative auction house. A spec about the browse step itself clicks with `click_line`,
    which answers nothing."""
    if _modern(a):
        before = len(browse_query_calls(a))
        entry = _entry(a, "flips", visual_row)
        ok = list_click(a, "flips", visual_row)
        if ok and entry is not None and len(browse_query_calls(a)) > before:
            resolve_browse(a, entry["itemKey"])
        return ok
    return _legacy_click_row(a, visual_row)


def click_line(a: Addon, visual_row: int) -> bool:
    """Blizzard's left click on the flips list's line `visual_row`, and nothing more."""
    return list_click(a, "flips", visual_row)


def row_is_clickable(a: Addon, visual_row: int) -> bool:
    if _modern(a):
        from tests.auctionflipper_tab import list_has_selection_callback
        return list_has_selection_callback(a, "flips") and _entry(a, "flips", visual_row) is not None
    return _legacy_row_is_clickable(a, visual_row)


def buy_button_enabled(a: Addon) -> bool:
    if _modern(a):
        btn = _frame(a, "AuctionFlipperBuyButton")
        return True if btn is None else bool(btn.IsEnabled(btn))
    return _legacy_buy_button_enabled(a)


def buy_button_label(a: Addon) -> str | None:
    if _modern(a):
        btn = _frame(a, "AuctionFlipperBuyButton")
        text = None if btn is None else btn.GetText(btn)
        return text if isinstance(text, str) else None
    return _legacy_buy_button_label(a)


def state_line_text(a: Addon) -> str | None:
    if _modern(a):
        return tab_fontstring_text(a, "stateText")
    return _legacy_state_line_text(a)


def state_line_color(a: Addon):
    """On the modern client the tab sets no colour of its own (a Blizzard font object carries
    it), so there is never one to read."""
    if _modern(a):
        return None
    return _legacy_state_line_color(a)


def row_name_text(a: Addon, visual_row: int) -> str | None:
    if _modern(a):
        return _slot_text(a, "flips", visual_row, lambda e: _candidate_of(a, e).get("name"))
    return _legacy_row_name_text(a, visual_row)


def row_name_color(a: Addon, visual_row: int):
    if _modern(a):
        return None
    return _legacy_row_name_color(a, visual_row)


def empty_text(a: Addon) -> str | None:
    if _modern(a):
        st = list_state(a, "flips")
        text = None if st is None else st.get("text")
        return text if isinstance(text, str) else None
    return _legacy_empty_text(a)


def empty_text_shown(a: Addon) -> bool | None:
    if _modern(a):
        st = list_state(a, "flips")
        return None if st is None else st.get("state") == "nosearch"
    return _legacy_empty_text_shown(a)


def scan_age_text(a: Addon) -> str | None:
    if _modern(a):
        return tab_fontstring_text(a, "scanAgeText")
    return _legacy_scan_age_text(a)


def scan_summary_text(a: Addon) -> str | None:
    if _modern(a):
        return tab_fontstring_text(a, "scanSummaryText")
    return _legacy_scan_summary_text(a)


def row_info_text(a: Addon, visual_row: int) -> str | None:
    if _modern(a):
        return None   # the combined info text is gone: price and profit are their own columns
    return _legacy_row_info_text(a, visual_row)


def header_item_text(a: Addon) -> str | None:
    """The flips list's name column header (ADR 0615: "Name"; the 0613 "Item" item cell is gone)."""
    if _modern(a):
        return _header_for(a, "flips", template="NameCell")
    return _legacy_header_item_text(a)


def header_count_text(a: Addon) -> str | None:
    if _modern(a):
        return _header_for(a, "flips", template="Quantity")
    return _legacy_header_count_text(a)


def header_price_text(a: Addon) -> str | None:
    if _modern(a):
        return _header_for(a, "flips", field="priceEach")
    return _legacy_header_price_text(a)


def header_profit_text(a: Addon) -> str | None:
    if _modern(a):
        return _header_for(a, "flips", field="profitEach")
    return _legacy_header_profit_text(a)


def header_total_profit_text(a: Addon) -> str | None:
    if _modern(a):
        return _header_for(a, "flips", field="totalProfit")
    return _legacy_header_total_profit_text(a)


def row_count_text(a: Addon, visual_row: int) -> str | None:
    if _modern(a):
        return _slot_text(a, "flips", visual_row, lambda e: str(e.get("totalQuantity")))
    return _legacy_row_count_text(a, visual_row)


def row_price_text(a: Addon, visual_row: int) -> str | None:
    if _modern(a):
        return _slot_text(a, "flips", visual_row, lambda e: gsc(e["priceEach"]))
    return _legacy_row_price_text(a, visual_row)


def row_profit_text(a: Addon, visual_row: int) -> str | None:
    if _modern(a):
        return _slot_text(a, "flips", visual_row, lambda e: "+" + gsc(e["profitEach"]))
    return _legacy_row_profit_text(a, visual_row)


def row_total_profit_text(a: Addon, visual_row: int) -> str | None:
    if _modern(a):
        return _slot_text(a, "flips", visual_row, lambda e: "+" + gsc(e["totalProfit"]))
    return _legacy_row_total_profit_text(a, visual_row)


_UROW_FIELDS = {
    "nameText": lambda a, e: _candidate_of(a, e).get("name"),
    "goldShortText": lambda a, e: gsc(e["goldShort"]),
    "countText": lambda a, e: str(e.get("totalQuantity")),
    "priceText": lambda a, e: gsc(e["priceEach"]),
    "profitText": lambda a, e: "+" + gsc(e["profitEach"]),
    "totalProfitText": lambda a, e: "+" + gsc(e["totalProfit"]),
}


def urow_text(a: Addon, i: int, field: str) -> str | None:
    if _modern(a):
        if field not in _UROW_FIELDS:
            return None
        return _slot_text(a, "cant_afford", i, lambda e: _UROW_FIELDS[field](a, e))
    return _legacy_urow_text(a, i, field)


def urow_shown(a: Addon, i: int) -> bool | None:
    if _modern(a):
        if _frame(a, "AuctionFlipperCantAffordList") is None:
            return None
        return _entry(a, "cant_afford", i) is not None
    return _legacy_urow_shown(a, i)


def row_highlighted(a: Addon, visual_row: int) -> bool | None:
    """Does the flips list's highlight callback mark row `visual_row` (the flipper's selected
    row)? `None` when there is no such entry."""
    marks = list_highlighted(a, "flips")
    return marks[visual_row - 1] if 1 <= visual_row <= len(marks) else None


# ── the browse step of a row click (ADR 0613 D4) ────────────────────────────────────────────

def resolve_browse(a: Addon, key: dict) -> None:
    """Answer a pending click's browse with a result whose key is `key` (all four fields).
    With no browse pending the flipper ignores the event, so this is safe to call on any
    modern click path (a commodity row, a search already sent)."""
    row = browse_result(key["itemID"], key["itemLevel"], key["itemSuffix"],
                        species=key.get("battlePetSpeciesID", 0))
    stage_browse_results(a, [row], full=True)
    fire_browse_results_updated(a)


def resolve_browse_for_item(a: Addon, item_id: int) -> None:
    """`resolve_browse` for the flips-list entry of `item_id`: the auction house answers the
    browse a click sent (for instance one that waited for the throttle). Legacy: nothing."""
    if not _modern(a):
        return
    for entry in list_entries(a, "flips"):
        if entry["itemKey"]["itemID"] == item_id:
            resolve_browse(a, entry["itemKey"])
            return


def click_urow(a: Addon, i: int) -> bool:
    """Click the Can't afford list's row `i`: that list has no selection callback, so
    Blizzard disables its lines and a click does nothing (ADR 0613 D3)."""
    if _modern(a):
        return list_click(a, "cant_afford", i)
    return _legacy_click_urow(a, i)


def urow_has_click_script(a: Addon, i: int) -> bool:
    if _modern(a):
        from tests.auctionflipper_tab import list_has_selection_callback
        return list_has_selection_callback(a, "cant_afford")
    return _legacy_urow_has_click_script(a, i)


def urow_has_field(a: Addon, i: int, name: str) -> bool:
    if _modern(a):
        return False
    return _legacy_urow_has_field(a, i, name)
