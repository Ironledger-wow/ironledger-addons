"""Shared test drivers and readers for AuctionFlipper (ADR 0291), the vendor-flip feature
of Ironledger_Market (`addons/Ironledger_Market/Features/AuctionFlipper.lua`, ADR 0323 D1).

A flipper spec boots the foundation and the feature together on the Forever client with
`tests.ironledger_market_mock.boot_ironledger_market(with_flipper=True)`, which also executes
`ROW_CLICK_LUA` below into the boot. This module holds what those specs share: the Lua
accessors in `ROW_CLICK_LUA`, the `C_AuctionHouse` search/buy stagers and recorders
(ADR 0322), and the board readers, which answer from the auction house tab the flipper
shows its board in (ADR 0613; `tests.auctionflipper_tab` drives the tab itself).
"""
from __future__ import annotations

from pathlib import Path


from tests.wow_addon_harness import Addon, _to_py, lua_type

_ADDONS_ROOT = Path(__file__).resolve().parent.parent / "addons"
# ADR 0323 D1: AuctionFlipper lives under the Ironledger_Market foundation's `Features/`
# directory; `tests.ironledger_market_mock.boot_ironledger_market(with_flipper=True)` boots the two
# together.
FOUNDATION_ADDON = _ADDONS_ROOT / "Ironledger_Market" / "Ironledger_Market.lua"
FLIPPER_ADDON = _ADDONS_ROOT / "Ironledger_Market" / "Features" / "AuctionFlipper.lua"

# Lua stand-ins the flipper boot needs beyond the generic harness, executed into a flipper
# boot by `tests.ironledger_market_mock.boot_ironledger_market`.
ROW_CLICK_LUA = r"""
-- ADR 0322 R10 item 4 (red-phase, ADR 0139): `C_AuctionHouse.GetItemKeyInfo(itemKey)`
-- -- a row's kind, staged per item id, `nil` until staged (the real API's own
-- "item info not loaded yet" case). Deliberately added HERE, in this shared,
-- additive module, rather than in `tests/wow_addon_harness.py`. `MOCK_ITEM_KEY_INFO` is
-- declared with `or {}` so re-executing this prelude never clobbers an already-staged table.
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

-- Two capabilities the generic harness has no reader for, wrapped onto the EXISTING global
-- `CreateFrame` (only adding to the table it already builds): a FontString/Texture's
-- TEMPLATE argument (`_fontTemplate`, read by `tests.auctionflipper_tab`'s font readers),
-- and a Texture's `SetColorTexture`/`SetVertexColor` recording.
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
"""


_UNSET = object()   # distinguishes "total not given" (-> len(rows)) from an explicit
                    # `total=None` (-> genuine Lua nil, ADR 0304 B6) -- Python's own
                    # `None` can't serve as the "not given" sentinel too, or the two
                    # cases would collapse into one.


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


def selected_index(a: Addon) -> int | None:
    """`AuctionFlipper.selectedIndex` (ADR 0306) -- nil, or the 1-based index into
    `candidates` a row click armed. Same idiom as `buyable_index(a)` above."""
    val = flipper_state(a).get("selectedIndex")
    return int(val) if isinstance(val, (int, float)) else None


def _color3(raw) -> tuple[float, float, float] | None:
    """Flatten a colour helper's Lua array table (`{r, g, b}`, never a bare multi-return
    -- lupa truncates those crossing the boundary) into a 3-tuple. `None` for anything
    that isn't a dict (a genuine Lua nil -- `SetTextColor` was never called). Same
    document-order flattening idiom as `_rows` above."""
    if not isinstance(raw, dict):
        return None
    return tuple(raw[k] for k in sorted(raw))


def staged_scan_ts(a: Addon):
    """`AuctionFlipper.stagedScanTs` (ADR 0291 D15) -- the number `Stage()` captured, or
    `None`. `_to_py` (the harness's Lua-table-to-dict conversion `flipper_state` uses) DROPS
    nil values, so an unset `stagedScanTs` reads back as an ABSENT key -- indistinguishable,
    on the Python side, from the field never having been written at all -- and `.get`
    already answers `None` for a missing key either way, which is exactly what D15 requires
    (`nil` whenever the state is not `"ok"`)."""
    return flipper_state(a).get("stagedScanTs")


def last_action(a: Addon):
    """`lastAction` (`{ok, reason, itemId, quantity, totalPrice}`) or None (never set)."""
    state = flipper_state(a)
    val = state.get("lastAction")
    return val if isinstance(val, dict) else None


# ── ADR 0322 -- the C_AuctionHouse search/buy path ---------------------------------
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
    -- a buy through the flipper never bids, so a spec asserts this stays empty."""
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


# ── ADR 0472 -- the "Can't afford" section ───────────────────────────────────────


def unaffordable_rows(a: Addon) -> list:
    """`AuctionFlipper.unaffordable` (every listed row, in order) as plain dicts; `[]`
    when absent (today, RED)."""
    return _rows(flipper_state(a).get("unaffordable"))


def unaffordable_ids(a: Addon) -> list:
    return [r.get("itemId") for r in unaffordable_rows(a)]


# ═══ ADR 0613: the board is a TAB of the auction house ════════════════════════════════════════
# Each board reader here answers from the tab.


from tests.auctionflipper_tab import (  # noqa: E402
    browse_more_calls, browse_query_calls, browse_result, button_template, close_ah,
    fire_ah_close, fire_ah_show, fire_browse_failure, fire_browse_results_added,
    fire_browse_results_updated, flip_slash, flipper_tab_created, frame as _frame,
    gsc, list_click, list_columns, list_entries, list_highlighted, list_state,
    select_flipper_tab, show_ah, stage_browse_results, stage_item_name,
    tab_fontstring_text,
)

_EMPTY_SLOTS = 14   # a row slot with no entry reads empty, like an unused slot of the old window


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
    """Click row `visual_row`: Blizzard's left click on the
    list line, and a click on an item row sends a browse first (ADR 0613 D4): this helper then
    answers that browse the way the auction house does, with the clicked row's item listed, so
    a spec about what follows the click (the search, the arming, the buy) starts from a
    cooperative auction house. A spec about the browse step itself clicks with `click_line`,
    which answers nothing."""
    before = len(browse_query_calls(a))
    entry = _entry(a, "flips", visual_row)
    ok = list_click(a, "flips", visual_row)
    if ok and entry is not None and len(browse_query_calls(a)) > before:
        resolve_browse(a, entry["itemKey"])
    return ok


def click_line(a: Addon, visual_row: int) -> bool:
    """Blizzard's left click on the flips list's line `visual_row`, and nothing more."""
    return list_click(a, "flips", visual_row)


def row_is_clickable(a: Addon, visual_row: int) -> bool:
    from tests.auctionflipper_tab import list_has_selection_callback
    return list_has_selection_callback(a, "flips") and _entry(a, "flips", visual_row) is not None


def buy_button_enabled(a: Addon) -> bool:
    btn = _frame(a, "AuctionFlipperBuyButton")
    return True if btn is None else bool(btn.IsEnabled(btn))


def buy_button_label(a: Addon) -> str | None:
    btn = _frame(a, "AuctionFlipperBuyButton")
    text = None if btn is None else btn.GetText(btn)
    return text if isinstance(text, str) else None


def state_line_text(a: Addon) -> str | None:
    return tab_fontstring_text(a, "stateText")


def row_name_text(a: Addon, visual_row: int) -> str | None:
    return _slot_text(a, "flips", visual_row, lambda e: _candidate_of(a, e).get("name"))


def empty_text(a: Addon) -> str | None:
    st = list_state(a, "flips")
    text = None if st is None else st.get("text")
    return text if isinstance(text, str) else None


def empty_text_shown(a: Addon) -> bool | None:
    st = list_state(a, "flips")
    return None if st is None else st.get("state") == "nosearch"


def scan_age_text(a: Addon) -> str | None:
    return tab_fontstring_text(a, "scanAgeText")


def scan_summary_text(a: Addon) -> str | None:
    return tab_fontstring_text(a, "scanSummaryText")


def header_item_text(a: Addon) -> str | None:
    """The flips list's name column header (ADR 0615: "Name"; the 0613 "Item" item cell is gone)."""
    return _header_for(a, "flips", template="NameCell")


def header_count_text(a: Addon) -> str | None:
    return _header_for(a, "flips", template="Quantity")


def header_price_text(a: Addon) -> str | None:
    return _header_for(a, "flips", field="priceEach")


def header_profit_text(a: Addon) -> str | None:
    return _header_for(a, "flips", field="profitEach")


def header_total_profit_text(a: Addon) -> str | None:
    return _header_for(a, "flips", field="totalProfit")


def row_count_text(a: Addon, visual_row: int) -> str | None:
    return _slot_text(a, "flips", visual_row, lambda e: str(e.get("totalQuantity")))


def row_price_text(a: Addon, visual_row: int) -> str | None:
    return _slot_text(a, "flips", visual_row, lambda e: gsc(e["priceEach"]))


def row_profit_text(a: Addon, visual_row: int) -> str | None:
    return _slot_text(a, "flips", visual_row, lambda e: "+" + gsc(e["profitEach"]))


def row_total_profit_text(a: Addon, visual_row: int) -> str | None:
    return _slot_text(a, "flips", visual_row, lambda e: "+" + gsc(e["totalProfit"]))


_UROW_FIELDS = {
    "nameText": lambda a, e: _candidate_of(a, e).get("name"),
    "goldShortText": lambda a, e: gsc(e["goldShort"]),
    "countText": lambda a, e: str(e.get("totalQuantity")),
    "priceText": lambda a, e: gsc(e["priceEach"]),
    "profitText": lambda a, e: "+" + gsc(e["profitEach"]),
    "totalProfitText": lambda a, e: "+" + gsc(e["totalProfit"]),
}


def urow_text(a: Addon, i: int, field: str) -> str | None:
    if field not in _UROW_FIELDS:
        return None
    return _slot_text(a, "cant_afford", i, lambda e: _UROW_FIELDS[field](a, e))


def urow_shown(a: Addon, i: int) -> bool | None:
    if _frame(a, "AuctionFlipperCantAffordList") is None:
        return None
    return _entry(a, "cant_afford", i) is not None


def row_highlighted(a: Addon, visual_row: int) -> bool | None:
    """Does the flips list's highlight callback mark row `visual_row` (the flipper's selected
    row)? `None` when there is no such entry."""
    marks = list_highlighted(a, "flips")
    return marks[visual_row - 1] if 1 <= visual_row <= len(marks) else None


# ── the browse step of a row click (ADR 0613 D4) ────────────────────────────────────────────


def resolve_browse(a: Addon, key: dict) -> None:
    """Answer a pending click's browse with a result whose key is `key` (all four fields).
    With no browse pending the flipper ignores the event, so this is safe to call on any
    click path (a commodity row, a search already sent)."""
    row = browse_result(key["itemID"], key["itemLevel"], key["itemSuffix"],
                        species=key.get("battlePetSpeciesID", 0))
    stage_browse_results(a, [row], full=True)
    fire_browse_results_updated(a)


def resolve_browse_for_item(a: Addon, item_id: int) -> None:
    """`resolve_browse` for the flips-list entry of `item_id`: the auction house answers the
    browse a click sent (for instance one that waited for the throttle)."""
    for entry in list_entries(a, "flips"):
        if entry["itemKey"]["itemID"] == item_id:
            resolve_browse(a, entry["itemKey"])
            return


def click_urow(a: Addon, i: int) -> bool:
    """Click the Can't afford list's row `i`: that list has no selection callback, so
    Blizzard disables its lines and a click does nothing (ADR 0613 D3)."""
    return list_click(a, "cant_afford", i)


def urow_has_click_script(a: Addon, i: int) -> bool:
    from tests.auctionflipper_tab import list_has_selection_callback
    return list_has_selection_callback(a, "cant_afford")


