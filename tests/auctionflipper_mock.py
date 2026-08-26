"""Shared test infrastructure for ADR 0291 (`addons/AuctionFlipper/`) — RED phase
(`red-phase`, ADR 0139), authoring the synthesized/ratified `0291_red_plan.md` §3.2.

Scoped to THESE specs, deliberately NOT folded into the CharacterTracker harness
(`tests/wow_addon_harness.py`): this feature's WoW API surface (the AHDB accessors, the
live "list" browse results QueryAuctionItems/PlaceAuctionBid work against) is unrelated
to CharacterTracker's SavedVariables capture, and bolting it onto that already-large
module would grow it for a concern only these specs exercise. It DOES reuse
`wow_addon_harness.Addon`/`_to_py` — the generic mock client (`CreateFrame`/`FIRE`/
`IS_REGISTERED`, `C_Timer`, `GetMoney`/`MOCK_SET_MONEY`, `GetRealmName`/`MOCK_SET_REALM`,
`UnitFactionGroup` -> "Alliance") is already addon-agnostic, and `Addon.__init__`/
`Addon.reload` now take an `addon_path` (ADR 0291's harness addition #1) so a SECOND
addon file boots into that same generic mock client, in its own fresh `LuaRuntime`
(every `Addon()` already gets one — no cross-contamination with CharacterTracker specs).

Ground truth for the mocked AHDB surface (ADR 0291 Context, read from the installed
AHDB v1.09.0 source, not assumed):
  * `AuctionDB:AHGetAuctionInfoByLink(link)` (`MoLib/MoLibAH.lua:111`) -> `(found, ts,
    quantity, numAuctions, numSellers, minBid, minBuyout, rawData)`, `rawData` the full
    per-seller ladder. Mocked here as a link-keyed table a spec stages directly with
    `set_ladder` — `rawData` modeled as a ONE-ROW ladder `{ {count=, buyout=} }` so a
    spec can pin an EXACT total buyout independent of the (rounded) `minBuyout`, the
    fact plan test 9 exercises.
  * `AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID]` (`MoLib/MoLibAH.lua:56-65`) is an
    item-id-keyed table: a KNOWN vendor price is the full CSV
    `"<sellPrice>,<stackCount>,<classID>,<subClassID>,<rarity>,<minLevel><link>"`
    (`set_item_db_known`); an item AHDB has seen listed but never resolved
    `GetItemInfo` for is a BARE link string with no numeric prefix (`set_item_db_bare`,
    plan test 10); an item AHDB has never seen at all is simply ABSENT from the table
    (never call either setter for that id, plan test 11).
  * `AuctionDBSaved.ah` (`MoLibAH.lua:748`) is the array of past SCAN SESSIONS, one
    entry per completed sweep (not per item — the ADR forbids parsing `entry.data`, the
    private serialized ladder blob). Modeled here with a PUBLIC `items` field (an array
    of the item hyperlinks scanned that sweep — the "what to look at" driver named by
    D3) alongside `realm`/`faction`/`ts`, so `Stage()` can discover candidates AND gate
    on `AuctionDBSaved.ah[#AuctionDBSaved.ah].realm`/`.faction` (closing the
    `AHRestoreData` "last scan entry regardless of realm/faction" gap, D7) without ever
    touching the forbidden `entry.data`.
  * `GetNumAuctionItems("list")` / `GetAuctionItemInfo("list", i)` /
    `GetAuctionItemLink("list", i)` are the LIVE browse results `Verify()`/`Execute()`
    read — same positional `GetAuctionItemInfo` shape as `test_addon_bids.py`'s
    `_BID_MOCK` / `test_addon_auction_endings.py`'s `_AUCTION_MOCK` (this module follows
    that idiom, per the plan).
  * `QueryAuctionItems(...)` / `CanSendAuctionQuery()` mirror the CharacterTracker
    owner/bidder specs' idiom: a call-recording no-op + a settable throttle gate.
  * `PlaceAuctionBid(type, index, amount)` records every call's args, so a spec can
    assert the call COUNT (zero, or exactly one) and its exact arguments — the addon's
    ONLY spend surface (D4).
"""
from __future__ import annotations

from pathlib import Path

import lupa

from tests.wow_addon_harness import Addon, _to_py

FLIPPER_ADDON = (Path(__file__).resolve().parent.parent / "addons"
                  / "AuctionFlipper" / "AuctionFlipper.lua")

# Arbitrary but FIXED for the life of the mock — only needs to match between the
# `AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID]` key the mock builds and the key the
# (future) addon computes off the same global, exactly as the real client's
# WOW_PROJECT_ID constant does for AHDB itself.
WOW_PROJECT_ID = 2

_FLIPPER_MOCK = r"""
WOW_PROJECT_ID = __WOW_PROJECT_ID__

-- The real client always exposes InsecureActionButtonTemplate's key-binding override
-- call; AHDB's own shipped precedent (Context 5) calls it from its AUCTION_HOUSE_SHOW
-- handler, so AuctionFlipper's D4 button plausibly does too. A permissive no-op so an
-- AUCTION_HOUSE_SHOW fire doesn't crash on a genuine WoW global we don't otherwise
-- model (the button/keybinding mechanism itself is out of scope for these specs --
-- Playwright/in-game per the plan; every test drives Stage/Verify/Execute directly).
function SetOverrideBindingClick(owner, isPriority, key, buttonName, mouseClick) end
function ClearOverrideBindings(owner) end

AuctionDBSaved = { ah = {} }
AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID] = {}

-- ADR 0291 D10: the pre-existing MoLib override point (`MoLibAH.lua:787`, itself
-- overridden by AHDB at `AuctionDB.lua:411`), invoked by AHDB after a sweep's scan
-- entry is written (`MoLibAH.lua:760`). Modeled as a CALL-RECORDING no-op so a D10
-- spec can prove the addon's wrap calls THROUGH to it (never replaces it) --
-- `FLIPPER_AHEND_CALLS` counts every time this pre-existing implementation actually
-- runs, whether invoked directly or reached via the addon's wrap.
FLIPPER_AHEND_CALLS = 0

AuctionDB = {
    AHGetAuctionInfoByLink = function(self, link)
        local err = FLIPPER_LADDER_ERROR[link]
        if err then return { error = err } end
        local l = FLIPPER_LADDER[link]
        if not l then return false end
        return l.found, l.ts, l.quantity, l.numAuctions, l.numSellers,
               l.minBid, l.minBuyout, l.rawData
    end,
    AHendOfScanCB = function(self, ...)
        FLIPPER_AHEND_CALLS = FLIPPER_AHEND_CALLS + 1
    end,
}

FLIPPER_LADDER = {}       -- link -> {found, ts, quantity, numAuctions, numSellers,
                           --          minBid, minBuyout, rawData}
FLIPPER_LADDER_ERROR = {} -- link -> error string (AHDB erroring on a corrupt/
                           -- unresolvable item -- the accessor returns a single
                           -- {error=...} table instead of its normal 8-tuple)
FLIPPER_LIST = {}         -- 1-based live browse "list" results:
                           -- { item=, link=, name=, count=, buyout= }
FLIPPER_CAN_QUERY = true
FLIPPER_QUERY_CALLS = {}  -- recorded QueryAuctionItems calls
FLIPPER_BID_CALLS = {}    -- recorded PlaceAuctionBid calls

-- ── test setters (called from Python) ──────────────────────────────────────
function MOCK_FLIPPER_ADD_SCAN(realm, faction, ts, items)
    AuctionDBSaved.ah[#AuctionDBSaved.ah + 1] =
        { realm = realm, faction = faction, ts = ts, items = items }
end
function MOCK_FLIPPER_CLEAR_SCANS() AuctionDBSaved.ah = {} end

-- D2 fail-loud rails: model AHDB itself being absent, or present but missing the one
-- public accessor the addon reads through.
function MOCK_FLIPPER_UNSET_AUCTIONDB() AuctionDB = nil end
function MOCK_FLIPPER_UNSET_ACCESSOR() AuctionDB.AHGetAuctionInfoByLink = nil end

function MOCK_FLIPPER_SET_ITEMDB(itemId, raw)
    AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID][itemId] = raw
end
function MOCK_FLIPPER_CLEAR_ITEMDB() AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID] = {} end

function MOCK_FLIPPER_SET_LADDER(link, found, ts, quantity, numAuctions, numSellers,
                                 minBid, minBuyout, rawCount, rawBuyout)
    local raw = nil
    if rawCount ~= nil and rawBuyout ~= nil then
        raw = { { count = rawCount, buyout = rawBuyout } }
    end
    FLIPPER_LADDER[link] = {
        found = found, ts = ts, quantity = quantity, numAuctions = numAuctions,
        numSellers = numSellers, minBid = minBid, minBuyout = minBuyout, rawData = raw,
    }
end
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

function MOCK_FLIPPER_SET_LIST(list) FLIPPER_LIST = list end

function MOCK_FLIPPER_SET_CAN_QUERY(b) FLIPPER_CAN_QUERY = b and true or false end

-- ── mocked WoW API the addon reads ─────────────────────────────────────────
function GetNumAuctionItems(which)
    if which == "list" then return #FLIPPER_LIST end
    return 0
end
function GetAuctionItemInfo(which, i)
    if which ~= "list" then return end
    local a = FLIPPER_LIST[i]
    if not a then return end
    -- name, texture, count, quality, canUse, level, levelColHeader, minBid,
    -- minIncrement, buyoutPrice, bidAmount, highBidder, bidderFullName, owner,
    -- ownerFullName, saleStatus, itemId, hasAllInfo (same authentic order the
    -- CharacterTracker owner/bidder mocks already use).
    return a.name, "tex", a.count, 2, true, 1, "REQ", 0, 1,
           a.buyout, 0, nil, nil, "Seller", "Seller", 0, a.item, true
end
function GetAuctionItemLink(which, i)
    if which ~= "list" then return nil end
    local a = FLIPPER_LIST[i]; return a and a.link or nil
end

function CanSendAuctionQuery() return FLIPPER_CAN_QUERY end
function QueryAuctionItems(name, minLevel, maxLevel, page, isUsable, qualityIndex,
                           getAll, exactMatch, filterData)
    FLIPPER_QUERY_CALLS[#FLIPPER_QUERY_CALLS + 1] =
        { name = name, exactMatch = exactMatch }
end

function PlaceAuctionBid(btype, index, amount)
    FLIPPER_BID_CALLS[#FLIPPER_BID_CALLS + 1] = { type = btype, index = index, amount = amount }
end

-- Generic "type a slash command" dispatcher (not CharacterTracker-specific — it scans
-- EVERY registered SLASH_<KEY><n> global for the typed command, exactly like the real
-- client resolving `/flip` to whichever addon registered it, under whatever internal
-- key name it chose) so a spec can drive the `/flip` entry point without presupposing
-- the addon's own SlashCmdList key.
function MOCK_RUN_SLASH(cmd)
    for k, v in pairs(_G) do
        if type(k) == "string" and v == cmd then
            local base = k:match("^SLASH_(.+)%d+$")
            if base and SlashCmdList and SlashCmdList[base] then
                SlashCmdList[base]("", nil)
                return true
            end
        end
    end
    return false
end
""".replace("__WOW_PROJECT_ID__", str(WOW_PROJECT_ID))


def boot_flipper(realm: str = "Whitemane", money: int = 10_000_000,
                  c_timer: bool = True) -> Addon:
    """Boot the real AuctionFlipper addon (FileNotFoundError today: the addon doesn't
    exist yet) with the AHDB + live-list + PlaceAuctionBid mock injected. `money`
    defaults generously high (a spec testing D7 affordability overrides it explicitly)
    so a spec unrelated to affordability never accidentally trips the "unaffordable"
    rail. `UnitFactionGroup` is inherited from the shared `_PRELUDE` and always reads
    "Alliance" (the PLAYER's own faction, not AHDB's per-scan `faction` field — F1/D7
    deliberately never gates on it)."""
    a = Addon(c_timer=c_timer, addon_path=FLIPPER_ADDON)
    a.lua.execute(_FLIPPER_MOCK)
    a.g.MOCK_SET_REALM(realm)
    a.g.MOCK_SET_MONEY(money)
    return a


def link(item_id: int, name: str, quality: str = "ffffffff") -> str:
    """A realistic full item hyperlink `itemIdFromLink` parses `item_id` out of — same
    idiom as `test_addon_bids.py`'s `BOOK_LINK`/`LINEN_LINK`."""
    return f"|c{quality}|Hitem:{item_id}:0:0:0:0:0:0:0:0|h[{name}]|h|r"


def add_scan(a: Addon, items: list[str], realm: str = "Whitemane",
             faction: str = "Neutral", ts: int = 1000) -> None:
    """Append one AHDB scan-session entry to `AuctionDBSaved.ah`. `faction` defaults to
    "Neutral" (F1: AHDB's own `context.faction` degrades to "Neutral" with no target,
    the common case) — deliberately NOT the player's own faction, so a spec that never
    overrides it exercises the neutral-scan path plan test 14 pins as non-blocking."""
    a.g.MOCK_FLIPPER_ADD_SCAN(realm, faction, ts, a.lua.table_from(items))


def clear_scans(a: Addon) -> None:
    """Discard every staged scan session — models the operator re-scanning between two
    presses (a fresh `add_scan` replaces "what to look at", D3)."""
    a.g.MOCK_FLIPPER_CLEAR_SCANS()


def set_item_db_known(a: Addon, item_id: int, vendor_price: int, item_link: str,
                       stack_count: int = 1, class_id: int = 0, sub_class_id: int = 0,
                       rarity: int = 1, min_level: int = 0) -> None:
    """Stage a KNOWN vendor price for `item_id`: the full CSV+link AHDB's `AddToItemDB`
    writes once `GetItemInfo` has resolved the item (Context 4)."""
    raw = f"{vendor_price},{stack_count},{class_id},{sub_class_id},{rarity},{min_level}{item_link}"
    a.g.MOCK_FLIPPER_SET_ITEMDB(item_id, raw)


def set_item_db_bare(a: Addon, item_id: int, item_link: str) -> None:
    """Stage an UNCACHED itemDB entry: a bare link with no numeric vendor-price prefix
    (Context 4 / plan test 10) — `AuctionDB`'s own `HasItemInfo` distinguishes this from
    a resolved entry; refuses with reason "no vendor price", never coerced to 0."""
    a.g.MOCK_FLIPPER_SET_ITEMDB(item_id, item_link)


def set_ladder(a: Addon, item_link: str, *, found: bool = True, ts: int = 1000,
                quantity: int = 1, num_auctions: int = 1, num_sellers: int = 1,
                min_bid: int = 0, min_buyout: float | None = None,
                raw_count: int | None = None, raw_buyout: int | None = None) -> None:
    """Stage `AuctionDB:AHGetAuctionInfoByLink(item_link)`'s return. `min_buyout`
    defaults to the EXACT per-unit price (matching `raw_buyout // raw_count`) unless a
    spec deliberately sets it to AHDB's own rounded value to model plan test 9 (a stack
    whose rounded ppu*qty != buyoutTotal must be judged on `buyoutTotal`, never
    `min_buyout * quantity`)."""
    if raw_count is None:
        raw_count = quantity
    if min_buyout is None and raw_buyout is not None and raw_count:
        min_buyout = raw_buyout / raw_count
    a.g.MOCK_FLIPPER_SET_LADDER(item_link, found, ts, quantity, num_auctions,
                                 num_sellers, min_bid, min_buyout, raw_count, raw_buyout)


def set_ladder_error(a: Addon, item_link: str, error: str = "UNKNOWN_ITEM") -> None:
    """Stage `AuctionDB:AHGetAuctionInfoByLink(item_link)` returning a SINGLE
    `{error=...}` table instead of its normal 8-tuple -- AHDB erroring internally on a
    corrupt/unresolvable item (plan test 17), rather than the ordinary `found=false`
    "not currently listed" case (`set_ladder(found=False)`)."""
    a.g.MOCK_FLIPPER_SET_LADDER_ERROR(item_link, error)


def set_live_list(a: Addon, rows: list[dict]) -> None:
    """Stage the LIVE browse "list" results `Verify()`/`Execute()` read. Each row:
    `{item, link, name, count, buyout}` (a total buyout, not per-unit) — same shape as
    the CharacterTracker owner/bidder mocks."""
    a.g.MOCK_FLIPPER_SET_LIST(a.lua.table_from([a.lua.table_from(r) for r in rows]))


def set_can_query(a: Addon, can: bool) -> None:
    a.g.MOCK_FLIPPER_SET_CAN_QUERY(can)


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
    return _to_py(obj) if lupa.lua_type(obj) == "table" else {}


def candidates(a: Addon) -> list:
    return _rows(flipper_state(a).get("candidates"))


def rejected(a: Addon) -> list:
    return _rows(flipper_state(a).get("rejected"))


def messages(a: Addon) -> list:
    return _rows(flipper_state(a).get("messages"))


def ready(a: Addon):
    return flipper_state(a).get("ready")


def last_action(a: Addon):
    """`lastAction` (`{ok, reason, itemId, quantity, totalPrice}`) or None (never set)."""
    state = flipper_state(a)
    val = state.get("lastAction")
    return val if isinstance(val, dict) else None


def bid_calls(a: Addon) -> list:
    """Every recorded `PlaceAuctionBid(type, index, amount)` call, in call order."""
    return _rows(_to_py(a.g.FLIPPER_BID_CALLS))


def query_calls(a: Addon) -> list:
    """Every recorded `QueryAuctionItems(...)` call, in call order."""
    return _rows(_to_py(a.g.FLIPPER_QUERY_CALLS))
