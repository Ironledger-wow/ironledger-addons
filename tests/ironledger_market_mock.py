"""Shared test infrastructure for ADR 0323 (`addons/Ironledger_Market/`) — RED phase
(`red-phase`, ADR 0139), authoring the synthesized/ratified `0323_red_plan.md` AS
AMENDED by the operator's "Rulings at implementation" (R1/R2/R3): no automatic scans
(R1), a scan is recorded only once as the answer to its own request (R2), and a
request's start/finish are announced in chat (R3).

`request_and_answer(a)` below is the R1/R2 replacement for firing an unrequested
`REPLICATE_ITEM_LIST_UPDATE`: it opens the auction house, calls `RequestScan()` and
fires the answer event, so a test "records a scan" through the real on-request path.

Reuses `tests.wow_addon_harness.Addon`'s list-form `addon_path` (harness addition 1) to
boot the foundation and, optionally, the feature module together in ONE Lua runtime, in
toc order.

v4key (ADR 0323 §1.3): `item_link_to_v4key` below reproduces AHDB's `ItemLinkToId`
(`MoLibAH.lua:24`) in pure Python, pinned against the four measured pairs in
`tests/fixtures/ahdb_savedvars_shapes.json`'s `item_db_entries` — used to compute the
EXPECTED key a test should find in a recorded `itemDB_<n>`/data blob, since the addon
that computes it doesn't exist yet to compute it for us.
"""
from __future__ import annotations

import re

from tests.auctionflipper_mock import FLIPPER_ADDON as FLIPPER_PATH
from tests.auctionflipper_mock import FOUNDATION_ADDON as FOUNDATION_PATH
from tests.auctionflipper_mock import ROW_CLICK_LUA
from tests.auctionflipper_tab import TAB_LUA, install_tab_stand_ins, register_toc_templates
from tests.suite_defaults import CLIENT, REALM, REALM_ID
from tests.wow_addon_harness import Addon, _to_py, lua_type

__all__ = [
    "drain_timers", "ironledger_market_toc_files", "ironledger_market_toc_xml_files",
    "FOUNDATION_PATH", "FLIPPER_PATH",
    "boot_ironledger_market", "item_link_to_v4key", "link", "forever_link",
    "replicate_row", "stage_replicate_rows", "fire_replicate_update",
    "replicate_call_count", "get_num_replicate_items_call_count",
    "get_replicate_item_info_call_count",
    "stage_timeleft_band_enum", "stage_item_info",
    "stage_sellable_tooltip", "stage_unsellable_tooltip", "stage_no_tooltip",
    "stage_empty_tooltip", "stage_tooltip_without_lines_key", "sell_price_line",
    "NAME_LINE_TYPE",
    "unstage_item_info",
    "db", "scans", "last_scan", "item_db",
    "get_scan_state", "get_listings", "get_vendor_price", "get_interval_minutes",
    "set_interval_minutes", "get_interval_seconds", "get_item_ids", "get_item_link",
    "request_scan", "request_and_answer", "register_counting_callback", "callback_count",
    "pass_time", "settle", "get_schedule_state", "get_request_state",
    "raw_anchor", "seed_anchor", "set_realm_id", "anchor_keys", "open_ah_idle", "tick_to", "stall_read",
]


def boot_ironledger_market(client: str = CLIENT, *, with_flipper: bool = False,
                         realm: str = REALM, money: int = 10_000_000,
                         realm_id: int | None = REALM_ID,
                         player_name: str = "Bob",
                         bonus_suffix: dict | None = None) -> Addon:
    """Boot the foundation (`Ironledger_Market.lua`), optionally with the moved feature
    (`Features/AuctionFlipper.lua`, D1/D7) alongside it, in ONE Lua runtime via the
    harness's list-form `addon_path`.

    ADR 0607 H6: the addon files are the `.toc`'s own list, in toc order (so the generated
    `BonusSuffix.lua`, once the toc lists it, loads FIRST like the real client). With
    `bonus_suffix=None` the real generated file is loaded through the toc. With a dict, that
    file is NOT loaded at all (a spec that names a synthetic map never depends on, nor is
    reset by, the committed file, a `/reload` included) and, after boot, the global
    `Ironledger_MarketBonusSuffix` is set to the dict (bonus list id -> name description id)."""
    paths = ironledger_market_toc_files(with_flipper=with_flipper,
                                    suffix_file=bonus_suffix is None)
    # ADR 0613: the flipper is a tab in the auction house, built from Blizzard's own
    # templates, so it boots with those stand-ins and the auction house frame in place (the
    # real client has them loaded before any addon file runs).
    a = Addon(client=client, addon_path=paths, pre_lua=TAB_LUA if with_flipper else None)
    if with_flipper:
        install_tab_stand_ins(a)
        register_toc_templates(a, ironledger_market_toc_xml_files(with_flipper=with_flipper))
    if bonus_suffix is not None:
        a.g.Ironledger_MarketBonusSuffix = a.lua.table_from(bonus_suffix)
    if with_flipper:
        a.lua.execute(ROW_CLICK_LUA)
    a.g.MOCK_SET_REALM(realm)
    if realm_id is not None:
        # ADR 0481: the realm id comes from the player GUID, so the player unit is staged
        # with `Player-<realm_id>-...`; `realm_id=None` leaves `UnitGUID("player")` nil.
        a.add_unit("player", f"Player-{realm_id}-00000001", player_name, "MAGE", 60)
    if with_flipper:
        a.g.MOCK_SET_MONEY(money)
    a.lua.execute(_SELLABLE_BY_DEFAULT_LUA)
    return a


# ADR 0491 H3: on a Ironledger_Market boot, an item id whose tooltip was NEVER explicitly staged
# answers a sellable tooltip (one SellPrice line), so every spec that predates the rule keeps
# its meaning. Any explicit stage, an explicit nil included, wins. The harness-wide default
# (nil for an unstaged id) is untouched: Ironledger_Walk specs rely on it.
_SELLABLE_BY_DEFAULT_LUA = """
if C_TooltipInfo and C_TooltipInfo.GetItemByID then
    MOCK_EXPLICIT_TIP = {}
    MOCK_BARE_TIP = {}
    local setData, setSeq = MOCK_SET_ITEM_TOOLTIP_DATA, MOCK_SET_ITEM_TOOLTIP_SEQ
    function MOCK_SET_ITEM_TOOLTIP_DATA(id, lines)
        MOCK_EXPLICIT_TIP[id] = true
        MOCK_BARE_TIP[id] = nil
        return setData(id, lines)
    end
    function MOCK_SET_ITEM_TOOLTIP_SEQ(id, seq)
        MOCK_EXPLICIT_TIP[id] = true
        MOCK_BARE_TIP[id] = nil
        return setSeq(id, seq)
    end
    function MOCK_SET_BARE_TIP(id)
        MOCK_EXPLICIT_TIP[id] = true
        MOCK_BARE_TIP[id] = true
    end
    local orig = C_TooltipInfo.GetItemByID
    C_TooltipInfo.GetItemByID = function(id)
        if MOCK_BARE_TIP[id] then
            MOCK.itemTooltipReads[id] = (MOCK.itemTooltipReads[id] or 0) + 1
            return {}
        end
        if not MOCK_EXPLICIT_TIP[id] then
            MOCK.itemTooltipReads[id] = (MOCK.itemTooltipReads[id] or 0) + 1
            return { lines = { { type = 22, leftText = "Item" },
                               { type = Enum.TooltipDataLineType.SellPrice } } }
        end
        return orig(id)
    end
end
"""


_TOC = FOUNDATION_PATH.parent / "Ironledger_Market.toc"
_SUFFIX_FILE = "BonusSuffix.lua"


def ironledger_market_toc_xml_files(*, with_flipper: bool) -> list:
    """The Ironledger_Market `.xml` files its toc lists (ADR 0613), in toc order, as paths. A
    toc `.xml` line is not Lua: its virtual `<Frame>` declarations are registered as frame
    templates (`tests.auctionflipper_tab.register_toc_templates`). The feature module's own
    xml (`Features/...`) is dropped unless `with_flipper`."""
    out = []
    for line in _TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".xml"):
            continue
        if line.startswith("Features/") and not with_flipper:
            continue
        out.append(FOUNDATION_PATH.parent.joinpath(*line.split("/")))
    return out


def ironledger_market_toc_files(*, with_flipper: bool, suffix_file: bool = True) -> list:
    """The Ironledger_Market `.lua` files its toc lists, in toc order, as paths. The feature
    module (`Features/AuctionFlipper.lua`) is dropped unless `with_flipper`, and the
    generated `BonusSuffix.lua` (ADR 0607 D3) is dropped when `suffix_file` is False."""
    out = []
    for line in _TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".lua"):
            continue
        if line.startswith("Features/") and not with_flipper:
            continue
        if line == _SUFFIX_FILE and not suffix_file:
            continue
        out.append(FOUNDATION_PATH.parent.joinpath(*line.split("/")))
    return out


def set_realm_id(a: Addon, realm_id: int | None) -> None:
    """Re-stage the player's GUID on another realm id (ADR 0481): a mid-session realm
    switch whose `GetRealmName()` answer is unchanged. `None` makes the GUID nil."""
    a.set_player_guid(None if realm_id is None else f"Player-{realm_id}-00000001")


# ── v4key (ADR 0323 §1.3) ────────────────────────────────────────────────────────
_V4_HEADER = re.compile(r"^\|[^|]+\|H([^|]+)\|")
_V4_FIRST_SEG = re.compile(r"^(.)[^:]+:")
_V4_COMBINE = re.compile(
    r"^(i[-\d]+:[-\d]*:[-\d]*:[-\d]*:[-\d]*:[-\d]*:[-\d]*):"
    r"[-\d]*:[-\d]*:[-\d]*:[-\d]*:[-\d]*(.*)$")
_V4_TRIM_TRAILING = re.compile(r":[:0]*$")
_V4_COLON_RUN = re.compile(r":{2,}")


def item_link_to_v4key(item_link: str) -> str | None:
    """AHDB's `ItemLinkToId` v4key algorithm (`MoLibAH.lua:24`), reproduced exactly —
    pinned against the four measured pairs in
    `tests/fixtures/ahdb_savedvars_shapes.json`'s `item_db_entries` (e.g. the full-link
    form reduces to `"i7473?1030"`, a link carrying a literal `:852` suffix reduces to
    `"i792:852"`). `None` for a string that isn't a hyperlink at all."""
    m = _V4_HEADER.match(item_link)
    if not m:
        return None
    short = m.group(1)
    short = _V4_FIRST_SEG.sub(r"\1", short, count=1)
    short = _V4_COMBINE.sub(r"\1\2", short, count=1)
    short = _V4_TRIM_TRAILING.sub("", short, count=1)
    short = _V4_COLON_RUN.sub(lambda mo: chr(57 + len(mo.group(0))), short)
    return short


def link(item_id: int, name: str = "Item", quality: str = "ffffffff") -> str:
    """A full item hyperlink with no random-property suffix (`item_link_to_v4key`
    reduces it to `"i<item_id>"`) — same idiom as `tests.auctionflipper_mock.link`."""
    return f"|c{quality}|Hitem:{item_id}:0:0:0:0:0:0:0:0|h[{name}]|h|r"


_plain_link = link


def forever_link(item_id: int, name: str = "Item", *, bonus=(), modifiers=(),
                 quality: str = "ffffffff", context: int | None = None) -> str:
    """ADR 0607 H5: a Forever item link in the client's own shape. After the item id come
    eleven empty header fields (enchant, gems, suffix, unique id, link level, spec, modifier
    mask, context) and then numBonusIDs, that many bonus ids, numModifiers and the
    `type:value` pairs (measured: `item:4566::::::::16:1490:::1:12918`). No `bonus` and no
    `modifiers` leaves the tail empty (a plain item); `modifiers` without `bonus` writes
    numBonusIDs 0. `item_link_to_v4key` reduces `forever_link(3196, bonus=(12723,))` to
    `"i3196@1:12723"` and, with `modifiers=((28, 5240),)`, to `"i3196@1:12723:1:28:5240"`.
    `context` fills the item context, the last header field (measured:
    `item:4575::::::::1:1489::1:1:12741:1:28:5240`)."""
    tail: list[str] = []
    if bonus or modifiers:
        tail.append(str(len(bonus)))
        tail.extend(str(b) for b in bonus)
    if modifiers:
        tail.append(str(len(modifiers)))
        for mod_type, mod_value in modifiers:
            tail.extend([str(mod_type), str(mod_value)])
    header = [""] * 11
    if context is not None:
        header[10] = str(context)
    return (f"|c{quality}|Hitem:{item_id}:" + ":".join(header) + ":" + ":".join(tail)
            + f"|h[{name}]|h|r")


# ── C_AuctionHouse replicate-mode staging (D3/D4) ────────────────────────────────
def replicate_row(item_id: int, *, name: str = "Item", texture: str = "tex",
                   count: int = 1, quality_id: int = 1, usable: bool = True,
                   level: int = 1, level_type: str = "ITEM_LEVEL_ABBR",
                   min_bid: int = 0, min_increment: int = 0, buyout: int = 0,
                   bid_amount: int = 0, high_bidder=None, bidder_full_name=None,
                   owner=None, owner_full_name=None, sale_status: int = 0,
                   has_all_info: bool = True, item_link: str | None = None,
                   link: str | None = None, timeleft_band=None) -> dict:
    """One `GetReplicateItemInfo`-shaped row (the measured 18-value order, ADR 0323
    §1.3) plus the two SEPARATE accessors (`GetReplicateItemLink`/
    `GetReplicateItemTimeLeft`) a real client answers per-index, not as part of the
    18-tuple. `owner`/`bid_amount`/`min_bid` all default to the measured common case
    (nil/0, `forever_beta_1.60.1.69913_ledger_pass.json`'s `replicate`)."""
    return {
        "name": name, "texture": texture, "count": count, "qualityID": quality_id,
        "usable": usable, "level": level, "levelType": level_type, "minBid": min_bid,
        "minIncrement": min_increment, "buyoutPrice": buyout, "bidAmount": bid_amount,
        "highBidder": high_bidder, "bidderFullName": bidder_full_name, "owner": owner,
        "ownerFullName": owner_full_name, "saleStatus": sale_status, "itemID": item_id,
        "hasAllInfo": has_all_info,
        "link": link or item_link or _plain_link(item_id, name),
        "timeLeftBand": timeleft_band,
    }


def stage_replicate_rows(a: Addon, rows: list[dict]) -> None:
    """Stage the FULL `GetNumReplicateItems()`/`GetReplicateItemInfo(i)`/
    `GetReplicateItemLink(i)`/`GetReplicateItemTimeLeft(i)` answer set for the next
    `REPLICATE_ITEM_LIST_UPDATE`, 1-indexed in the given order."""
    a.g.MOCK_SET_REPLICATE_ROWS(a.lua.table_from([a.lua.table_from(r) for r in rows]))


def fire_replicate_update(a: Addon) -> None:
    """Deliver `REPLICATE_ITEM_LIST_UPDATE`, the modern client's answer event. It
    carries no requester; under ADR 0323 R2 the addon reads it only while one of its
    own requests is outstanding (see `request_and_answer`)."""
    a.fire("REPLICATE_ITEM_LIST_UPDATE")


def replicate_call_count(a: Addon) -> int:
    """How many times `C_AuctionHouse.ReplicateItems()` has been called so far."""
    return int(a.g.MOCK_REPLICATE_CALL_COUNT())


def get_num_replicate_items_call_count(a: Addon) -> int:
    """How many times `C_AuctionHouse.GetNumReplicateItems()` has been called so far
    (ADR 0323 R2 harness addition, additive): the only way to prove an unrequested
    `REPLICATE_ITEM_LIST_UPDATE` is not read AT ALL, rather than merely "read but not
    recorded"."""
    return int(a.g.MOCK_GET_NUM_REPLICATE_ITEMS_CALL_COUNT())


def get_replicate_item_info_call_count(a: Addon) -> int:
    """How many times `C_AuctionHouse.GetReplicateItemInfo(i)` has been called so far
    (ADR 0323 R10 harness addition, additive): the only way to prove a large answer
    is read a BATCH at a time (at most 250 rows per frame), never the whole snapshot
    in one pass."""
    return int(a.g.MOCK_GET_REPLICATE_ITEM_INFO_CALL_COUNT())


def stage_timeleft_band_enum(a: Addon, mapping: dict[str, int]) -> None:
    """Stage `Enum.AuctionHouseTimeLeftBand` (name -> int) wholesale — unmeasured on
    the real client (harness addition 3), so a spec stages real-or-synthetic band
    names per test rather than trusting a hardcoded guess."""
    a.g.MOCK_SET_TIMELEFT_BAND_ENUM(a.lua.table_from(mapping))


def stage_item_info(a: Addon, item_link: str, *, name: str = "Item", rarity: int = 1,
                     sell_price: int = 0, stack_count: int = 1, class_id: int = 0,
                     sub_class_id: int = 0, min_level: int = 0, level: int = 1,
                     item_type: str = "", sub_type: str = "", equip_loc: str = "",
                     icon: str = "") -> None:
    """Stage `C_Item.GetItemInfo(item_link)`'s full positional answer (ADR 0323
    harness addition 4) for a RESOLVED item — slots match the shape D4's
    itemDB CSV reads (sellPrice=11, stackCount=8, classID=12, subClassID=13,
    rarity=3, minLevel=5). Never calling this for a link at all models an UNCACHED
    item (every return nil, including rarity) — the "bare link" itemDB case."""
    row = {
        "name": name, "link": item_link, "rarity": rarity, "level": level,
        "minLevel": min_level, "itemType": item_type, "subType": sub_type,
        "stackCount": stack_count, "equipLoc": equip_loc, "icon": icon,
        "sellPrice": sell_price, "classID": class_id, "subClassID": sub_class_id,
    }
    a.g.MOCK_SET_ITEM_INFO_FULL(item_link, a.lua.table_from(row))


def unstage_item_info(a: Addon, item_link: str) -> None:
    """Make a previously-RESOLVED link answer uncached again (nil, every return) --
    models a client cache quirk/eviction. The only way to test that a CSV itemDB
    entry is never downgraded once written, even though the live accessor stops
    answering it on a later scan."""
    a.g.MOCK_CLEAR_ITEM_INFO_FULL(item_link)


# ── ADR 0491 H2: the item tooltip's sell-price line ───────────────────────────────
NAME_LINE_TYPE = 22   # measured: an item's name line (the whole of Blinding Powder's tooltip)


def sell_price_line(a: Addon, **extra) -> dict:
    """A SellPrice line, its type read from the client's own `Enum.TooltipDataLineType`
    (never a bare 11). `extra` adds fields (e.g. `price=999`)."""
    return {"type": int(a.g.Enum.TooltipDataLineType.SellPrice), **extra}


def stage_sellable_tooltip(a: Addon, item_id: int) -> None:
    """The item's tooltip shows a sell price: a name line plus a SellPrice line."""
    a.set_tooltip_data(item_id, [{"type": NAME_LINE_TYPE, "leftText": "Item"},
                                  sell_price_line(a)])


def stage_unsellable_tooltip(a: Addon, item_id: int) -> None:
    """The measured 5530 shape: one type-22 name line, no sell-price line."""
    a.set_tooltip_data(item_id, [{"type": NAME_LINE_TYPE, "leftText": "Item"}])


def stage_no_tooltip(a: Addon, item_id: int) -> None:
    """An explicit nil: the client has no tooltip data for the item yet."""
    a.set_tooltip_data(item_id, None)


def stage_empty_tooltip(a: Addon, item_id: int) -> None:
    """`{lines = {}}`: a table whose `lines` is empty."""
    a.set_tooltip_data(item_id, [])


def stage_tooltip_without_lines_key(a: Addon, item_id: int) -> None:
    """A table answer with no `lines` key at all."""
    a.g.MOCK_SET_BARE_TIP(item_id)


# ── reading Ironledger_MarketDB (D4) ──────────────────────────────────────────────────
def db(a: Addon) -> dict:
    """The whole `Ironledger_MarketDB` as a pure-Python dict (`{}` if the foundation
    hasn't written it yet)."""
    obj = a.g.Ironledger_MarketDB
    return _to_py(obj) if lua_type(obj) == "table" else {}


def scans(a: Addon) -> list[dict]:
    """`Ironledger_MarketDB["ah"]` flattened to a Python list in file order (empty if
    unwritten)."""
    raw = db(a).get("ah")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def last_scan(a: Addon) -> dict | None:
    """The most recently recorded `["ah"]` entry, or `None` if none yet."""
    s = scans(a)
    return s[-1] if s else None


def item_db(a: Addon, project_id: int | None = None) -> dict:
    """`Ironledger_MarketDB["itemDB_<project_id>"]` (defaulting to the booted client's own
    `WOW_PROJECT_ID`) as a Python dict (`{}` if unwritten)."""
    pid = project_id if project_id is not None else int(a.g.WOW_PROJECT_ID)
    raw = db(a).get(f"itemDB_{pid}")
    return raw if isinstance(raw, dict) else {}


# ── the foundation's public lookup API (D5) ───────────────────────────────────────
def get_scan_state(a: Addon) -> dict:
    return _to_py(a.g.Ironledger_Market.GetScanState())


def get_listings(a: Addon, item_id: int) -> list:
    raw = _to_py(a.g.Ironledger_Market.GetListings(item_id))
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def get_vendor_price(a: Addon, item_id: int):
    return a.g.Ironledger_Market.GetVendorPrice(item_id)


def get_interval_minutes(a: Addon):
    return a.g.Ironledger_Market.GetIntervalMinutes()


def set_interval_minutes(a: Addon, n) -> bool:
    return bool(a.g.Ironledger_Market.SetIntervalMinutes(n))


def get_interval_seconds(a: Addon):
    return a.g.Ironledger_Market.GetIntervalSeconds()


def get_item_ids(a: Addon) -> list[int]:
    raw = _to_py(a.g.Ironledger_Market.GetItemIds())
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def get_item_link(a: Addon, item_id: int):
    return a.g.Ironledger_Market.GetItemLink(item_id)


def request_scan(a: Addon) -> None:
    a.g.Ironledger_Market.RequestScan()


def request_and_answer(a: Addon) -> None:
    """R1/R2 (0323 rulings): a scan is recorded only as the answer to its OWN
    request -- opens the auction house, calls `RequestScan()` and fires the
    answer event, so a test "records a scan" through the real on-request path
    rather than an update nobody asked for (which R2 now ignores outright)."""
    a.fire("AUCTION_HOUSE_SHOW")
    request_scan(a)
    fire_replicate_update(a)


def register_counting_callback(a: Addon, name: str = "MOCK_SCAN_CB") -> str:
    """Register a counting Lua closure via `Ironledger_Market.RegisterScanCallback` and
    return its global `name`, so a spec can both register the SAME function object
    twice (idempotency) and read its call count back via `callback_count`."""
    a.lua.execute(f"{name}_count = 0\nfunction {name}() {name}_count = {name}_count + 1 end")
    a.g.Ironledger_Market.RegisterScanCallback(a.g[name])
    return name


def callback_count(a: Addon, name: str = "MOCK_SCAN_CB") -> int:
    return int(a.g[f"{name}_count"])


def drain_timers(a: Addon, limit: int = 50) -> None:
    """Flush every queued `C_Timer.After` closure, repeatedly, until none remain.
    The harness's `flush_timers()` delivers ONE wave (a callback that arms another
    timer lands in the fresh queue), and a batched scan read (ADR 0323 R10) needs
    several waves to settle."""
    for _ in range(limit):
        if a.pending_timer_count() == 0:
            return
        a.flush_timers()
    raise AssertionError(
        f"timers never settled: {a.pending_timer_count()} still pending")


# ── ADR 0388 additions: the schedule's clock model and state readers ─────────────
def pass_time(a: Addon, seconds: int) -> None:
    """Let `seconds` whole seconds of server time pass, one second at a time. Per step:
    `advance(1)` FIRST (moves `GetTime()` and runs due `C_Timer.After` timers; before
    the first advance `GetTime()` follows the server clock, so advance-then-set keeps
    the two equal from the first step), THEN `set_time(GetServerTime() + 1)`, THEN
    `flush_tickers()` (the schedule's 1-second ticker). Use this for EVERY time passage
    in the 0388 specs; never mix bare `set_time` jumps with `advance` after the first
    `pass_time` in one test."""
    for _ in range(seconds):
        a.advance(1)
        a.set_time(int(a.g.GetServerTime()) + 1)
        a.flush_tickers()


def settle(a: Addon, limit: int = 200) -> None:
    """Run R10's `After(0)` batches and the grace timer to completion WITHOUT touching
    tickers (`advance(0)` runs only timers already due)."""
    for _ in range(limit):
        if a.pending_timer_count() == 0:
            return
        a.advance(0)
    raise AssertionError(
        f"timers never settled: {a.pending_timer_count()} still pending")


def get_schedule_state(a: Addon):
    """`Ironledger_Market.GetScheduleState()` as a dict, or None.

    A Lua table field set to nil is simply absent, so `_to_py` cannot carry it; the
    five ratified keys are filled in with None so a spec can pin "anchor is nil" as
    `== {..., "anchor": None, ...}` (orchestrator ruling on the green-phase escalation).
    """
    raw = _to_py(a.g.Ironledger_Market.GetScheduleState())
    if raw is None:
        return None
    return {k: raw.get(k) for k in ("open", "outstanding", "automatic", "anchor", "nextDue")}


def get_request_state(a: Addon) -> dict:
    return _to_py(a.g.Ironledger_Market.GetRequestState())


def raw_anchor(a: Addon, realm):
    """`Ironledger_MarketDB.scanAnchor[realm]` read raw (None when the table or key is
    absent). ADR 0481: `realm` is the realm id (an int, passed to Lua as a number); a
    string reads a legacy name-keyed entry."""
    return a.lua.eval(
        "function(r) local d = Ironledger_MarketDB; "
        "if type(d) ~= 'table' or type(d.scanAnchor) ~= 'table' then return nil end; "
        "return d.scanAnchor[r] end")(realm)


def anchor_keys(a: Addon) -> list:
    """Every key of `Ironledger_MarketDB.scanAnchor` as Python values (numbers stay numbers,
    strings stay strings); `[]` when the table is absent or not a table."""
    keys = a.lua.eval(
        "function() local d = Ironledger_MarketDB; "
        "if type(d) ~= 'table' or type(d.scanAnchor) ~= 'table' then return {} end; "
        "local out = {}; for k in pairs(d.scanAnchor) do out[#out + 1] = k end; "
        "return out end")()
    return [keys[i] for i in sorted(keys)]


def seed_anchor(a: Addon, realm, value) -> None:
    """Write `Ironledger_MarketDB.scanAnchor[realm] = value` (any Lua value, incl. a
    non-number) through Lua assignment, creating the tables as needed."""
    a.lua.eval(
        "function(r, v) Ironledger_MarketDB = Ironledger_MarketDB or {}; "
        "Ironledger_MarketDB.scanAnchor = Ironledger_MarketDB.scanAnchor or {}; "
        "Ironledger_MarketDB.scanAnchor[r] = v end")(realm, value)


def open_ah_idle(a: Addon) -> None:
    """Migration aid: open the auction house and let the on-open automatic attempt be
    abandoned (ADR 0475 D1: 60 s, no retry) so nothing is outstanding. The attempt is
    sent at the server time of the open and the next automatic one is not due for 15
    minutes, so a pressed wait stays well inside that."""
    a.fire("AUCTION_HOUSE_SHOW")
    pass_time(a, 60)


def tick_to(a: Addon, t: int) -> None:
    """ADR 0475: walk the server clock to `t` one second at a time, delivering the
    schedule's 1-second ticker at each step (`set_time` then `flush_tickers`). Unlike
    `pass_time` it never advances or flushes the one-shot timers, so a read's queued
    `After(0)` batches stay undelivered: a read stays "in flight" across server seconds."""
    for s in range(int(a.g.GetServerTime()) + 1, t + 1):
        a.set_time(s)
        a.flush_tickers()


def stall_read(a: Addon, rows: int = 600) -> None:
    """ADR 0475: stage `rows` replicate rows, deliver the answer and run ONE wave of the
    R10 batches (`flush_timers` delivers exactly the queued batch and leaves the batch
    it arms queued, the harness contract `test_close_mid_batched_read_*` relies on), so
    the read is in flight and stays so until `settle`."""
    stage_replicate_rows(
        a, [replicate_row(300000 + i, count=1, buyout=10) for i in range(rows)])
    fire_replicate_update(a)
    a.flush_timers()
