"""ADR 0322 D2 -- Ironledger_Capture's owned-auction capture on the modern
(`C_AuctionHouse`) arm. RED phase (`red-phase`, ADR 0139), authoring the
synthesized/ratified `0322_red_plan.md` section 1.8 verbatim.

D2's whole point: the modern arm emits the SAME `["auctions"]` shape
(`{ts=, list={ {item=, link=, name=, count=, buyout=, bid=, timeleft=}, ... } }`) the
legacy "owner" list capture already writes (ADR 0048/0288), so `backend/ironledger/ingest/capture/auctions.py`
needs ZERO change. `captureAuctions()` has no modern arm at all today: it reads only
`GetNumAuctionItems`/`GetAuctionItemInfo` (legacy, absent on Forever) and the addon
never registers for `OWNED_AUCTIONS_UPDATED` or calls `C_AuctionHouse.QueryOwnedAuctions`
anywhere. Every `[RED]` test below therefore fails on an EMPTY/missing `["auctions"]`
section or a zero call count, never on a mock/harness error.

Row shapes are the MEASURED ones, verbatim:
`forever_beta_1.60.1.69913_ledger_pass.json` `auction.post.GetOwnedAuctionInfo_row`
(the commodity row, item 2675/Crawler Claw, no `itemLink`) and
`forever_beta_1.60.1.70291_auction_shapes.json` `owned_auction_item_row` (the item row,
item 7005/Skinning Knife, WITH `itemLink`) -- that same fixture also confirms
`GetOwnedAuctions()` answers an array of exactly this per-element shape. Time-left
bands: `Enum.AuctionHouseTimeLeftBand` `{Short=0,Medium=1,Long=2,VeryLong=3}` and
`GetTimeLeftBandInfo(0)/(1)` `(0,1800)/(1800,7200)`, same fixture.
"""
from __future__ import annotations


from ironledger.ingest.capture.auctions import to_records
from tests.ironledger_market_mock import stage_timeleft_band_enum
from tests.suite_defaults import GAME, REALM
from tests.wow_addon_harness import load_addon

SKINNING_KNIFE_LINK = "|cnIQ1:|Hitem:7005::::::::13:1489::14::::::|h[Skinning Knife]|h|r"
CRAWLER_CLAW_LINK = "|cffffffff|Hitem:2675:0:0:0:0:0:0:0:0|h[Crawler Claw]|h|r"


def _stage_owned(a, rows: list[dict]) -> None:
    lrows = [a.lua.table_from(r) for r in rows]
    a.g.MOCK_SET_OWNED_AUCTIONS(a.lua.table_from(lrows))


def _fire_owned_updated(a) -> None:
    a.fire("OWNED_AUCTIONS_UPDATED")


def _query_owned_call_count(a) -> int:
    return int(a.g.MOCK_AUC_QUERY_OWNED_CALL_COUNT())


def _set_throttle_ready(a, ready: bool) -> None:
    a.g.MOCK_SET_THROTTLE_READY(ready)


def _stage_bands(a) -> None:
    stage_timeleft_band_enum(a, {"Short": 0, "Medium": 1, "Long": 2, "VeryLong": 3})


def _stage_item_info(a, item_id: int, name: str, link: str | None = None) -> None:
    row = {"name": name, "link": link}
    a.g.MOCK_SET_ITEM_INFO_FULL(item_id, a.lua.table_from(row))


def _auction_list(a, realm: str = REALM, name: str = "Bob") -> list:
    section = a.char(realm, name).get("auctions")
    if not isinstance(section, dict):
        return []
    raw = section.get("list")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def _item_row(auction_id, item_id, quantity, buyout_amount, time_left_seconds,
              item_link, item_level=4):
    return {
        "auctionID": auction_id,
        "itemKey": {"itemID": item_id, "itemSuffix": 0, "itemLevel": item_level,
                    "battlePetSpeciesID": 0},
        "quantity": quantity, "buyoutAmount": buyout_amount,
        "timeLeftSeconds": time_left_seconds, "status": 0, "itemLink": item_link,
    }


def _commodity_row(auction_id, item_id, quantity, buyout_amount, time_left_seconds,
                    item_level=13):
    return {
        "auctionID": auction_id,
        "itemKey": {"itemID": item_id, "itemSuffix": 0, "itemLevel": item_level,
                    "battlePetSpeciesID": 0},
        "quantity": quantity, "buyoutAmount": buyout_amount,
        "timeLeftSeconds": time_left_seconds, "status": 0,
    }


def _boot():
    a = load_addon(client="forever")
    _stage_bands(a)
    return a


# ── the proactive query (D2 bullet 1) ────────────────────────────────────────────

def test_proactive_query_sent_once_on_open_when_throttle_ready():
    """[RED]: `AUCTION_HOUSE_SHOW` sends `QueryOwnedAuctions({})` exactly once when the
    throttle is already ready."""
    a = _boot()

    a.fire("AUCTION_HOUSE_SHOW")

    assert _query_owned_call_count(a) == 1


def test_proactive_query_deferred_until_throttle_ready_and_never_sent_twice():
    """[RED]: not ready at open -> deferred to the first
    `AUCTION_HOUSE_THROTTLED_SYSTEM_READY` while still open, and never sent a second
    time in the same open even if that event fires again."""
    a = _boot()
    _set_throttle_ready(a, False)

    a.fire("AUCTION_HOUSE_SHOW")
    assert _query_owned_call_count(a) == 0

    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert _query_owned_call_count(a) == 1

    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")   # fires again later, same open
    assert _query_owned_call_count(a) == 1


# ── capture into the existing ["auctions"] shape (D2 bullet 2) ──────────────────

def test_capture_item_row_and_commodity_row_round_trips_through_real_ingest():
    """[RED] D2's whole point: an item row (carries `itemLink`, `buyout` = the stack
    total) and a commodity row (no `itemLink`, `buyout` = `buyoutAmount * quantity`)
    both land in the SAME `["auctions"]["list"]` shape, and the REAL
    `ironledger.ingest.capture.auctions.to_records()` parses it with zero code change."""
    a = _boot()
    a.set_time(1750000000)
    _stage_item_info(a, 7005, "Skinning Knife")
    _stage_item_info(a, 2675, "Crawler Claw", link=CRAWLER_CLAW_LINK)
    a.fire("AUCTION_HOUSE_SHOW")
    _stage_owned(a, [
        _item_row(48225039, 7005, 1, 100, 28798, SKINNING_KNIFE_LINK),
        _commodity_row(5497906, 2675, 3, 15, 28789),
    ])

    _fire_owned_updated(a)

    rows = _auction_list(a)
    assert len(rows) == 2
    by_item = {r.get("item"): r for r in rows}

    knife = by_item.get(7005)
    assert knife == {"item": 7005, "link": SKINNING_KNIFE_LINK, "name": "Skinning Knife",
                      "count": 1, "buyout": 100, "timeleft": 3}

    claw = by_item.get(2675)
    assert claw == {"item": 2675, "link": CRAWLER_CLAW_LINK, "name": "Crawler Claw",
                     "count": 3, "buyout": 45, "timeleft": 3}

    records = to_records(a.db()["chars"], GAME)
    assert len(records) == 1
    realm, name, ts, auctions = records[0]
    assert (realm, name, ts) == (REALM, "Bob", 1750000000)
    by_id = {row["item_id"]: row for row in auctions}
    assert by_id[7005]["quantity"] == 1
    assert by_id[7005]["buyout_copper"] == 100
    assert by_id[7005]["bid_copper"] is None
    assert by_id[2675]["quantity"] == 3
    assert by_id[2675]["buyout_copper"] == 45


def test_empty_owned_list_captures_as_an_empty_list():
    """[RED]: an empty `GetOwnedAuctions()` answer is a genuine "nothing posted" and
    clears the section, same as the legacy arm."""
    a = _boot()
    a.fire("AUCTION_HOUSE_SHOW")
    _stage_owned(a, [])

    _fire_owned_updated(a)

    section = a.char().get("auctions")
    assert isinstance(section, dict)
    assert _auction_list(a) == []


def test_closed_ah_ignores_owned_auctions_updated():
    """[RED] ADR 0048 no-clobber: an update while the AH is closed must not replace the
    prior snapshot."""
    a = _boot()
    _stage_item_info(a, 7005, "Skinning Knife")
    a.fire("AUCTION_HOUSE_SHOW")
    _stage_owned(a, [_item_row(48225039, 7005, 1, 100, 28798, SKINNING_KNIFE_LINK)])
    _fire_owned_updated(a)
    assert len(_auction_list(a)) == 1

    a.fire("AUCTION_HOUSE_CLOSED")
    _stage_owned(a, [])   # a later answer the client is no longer listening for
    _fire_owned_updated(a)

    rows = _auction_list(a)
    assert len(rows) == 1, f"the prior snapshot must survive an update while closed: {rows!r}"
    assert rows[0]["item"] == 7005


def test_double_fire_replaces_wholesale_not_additively():
    """[RED]: `OWNED_AUCTIONS_UPDATED` fires TWICE per request (measured) -- the SAME
    list must be written once, never appended twice."""
    a = _boot()
    _stage_item_info(a, 7005, "Skinning Knife")
    a.fire("AUCTION_HOUSE_SHOW")
    _stage_owned(a, [_item_row(48225039, 7005, 1, 100, 28798, SKINNING_KNIFE_LINK)])

    _fire_owned_updated(a)
    _fire_owned_updated(a)   # the measured double-fire for one request

    assert len(_auction_list(a)) == 1


# ── GUARD: the Era (legacy) owner-list capture is unaffected ────────────────────

