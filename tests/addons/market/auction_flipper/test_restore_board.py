"""ADR 0323 / issue #72 follow-up -- RED phase (`red-phase`, ADR 0139) for the
2026-10-09 in-game defect: after a `/reload` on the Forever beta, `GetScanState()`
reads "ok" and `GetListings(id)` answers (both already pinned by
`tests/addons/market/test_record.py::test_reload_restores_the_latest_scan_from_the_
last_recorded_entry` and `tests/addons/market/test_savedvariables_load_order.py::
test_ironledger_market_reload_restores_scan_state_from_the_last_recorded_entry`), but
`GetItemIds()` comes back EMPTY, so `AuctionFlipper` boards zero rows. Reproduced
with the operator's real SavedVariables: state ok, 106 listings for item 20744,
item ids 0, candidates 0.

Root cause (`addons/Ironledger_Market/Ironledger_Market.lua`): `GetItemIds()`'s modern arm
reads the in-memory `itemIdOrder` list, populated only by `noteItemId()` (line 61)
as `handleReplicateUpdate` walks a landed scan. `restoreLatestScanFromSavedVariables`
(near line 647) rebuilds `latestScan` (hence `GetScanState`/`GetListings`) straight
from the recorded `Ironledger_MarketDB.ah` entry, but never replays `noteItemId` for each
restored item -- so `itemIdOrder` stays the empty table it was initialised to at file
load, and every `[RED]` test below fails on an EMPTY `GetItemIds()`/`candidates`,
never on a harness/mock error.

Idioms reused verbatim from the two existing restore specs (`boot_ironledger_market`,
`stage_replicate_rows`/`replicate_row`, `request_and_answer`, `a.reload()`,
`get_item_ids`/`get_scan_state`) and from `tests/addons/market/auction_flipper/test_board_tracking.py`
(`boot_ironledger_market(client="forever", with_flipper=True)`, `tests.auctionflipper_mock.
candidates`, `stage_item_info` for a resolved vendor price).
"""
from __future__ import annotations

from tests.auctionflipper_mock import candidates
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    get_item_ids,
    get_scan_state,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

ITEM_A = 9101
ITEM_B = 9102

HIGH = 9201   # vendor 100, buyout 10 for 1 -> margin 90
LOW = 9202    # vendor 50, buyout 120 for 3 -> margin 30


def test_reload_restores_get_item_ids_in_first_seen_order():
    """[RED]: `GetItemIds()` must return the SAME ids, in the SAME first-seen order,
    after `/reload` that a fresh scan gave -- today it comes back `[]` because
    `restoreLatestScanFromSavedVariables` never repopulates `itemIdOrder`."""
    a = boot_ironledger_market(client="forever")
    a.set_time(1700000000)
    link_a = link(ITEM_A, "Item A")
    link_b = link(ITEM_B, "Item B")
    stage_replicate_rows(a, [
        replicate_row(ITEM_A, item_link=link_a, count=1, buyout=10),
        replicate_row(ITEM_B, item_link=link_b, count=1, buyout=10),
    ])

    request_and_answer(a)
    ids_before = get_item_ids(a)
    assert ids_before == [ITEM_A, ITEM_B]

    a.reload()

    assert get_scan_state(a)["state"] == "ok"   # the already-fixed half (issue #72)
    assert get_item_ids(a) == ids_before, (
        "GetItemIds() must restore after /reload exactly like GetScanState/GetListings "
        f"already do; got {get_item_ids(a)!r}")


def test_reload_restores_auctionflipper_candidates_with_same_rows():
    """[RED]: `AuctionFlipper.candidates` must hold the SAME items, counts and order
    after `/reload` that the board had before it -- today `Stage()` walks the now-
    empty `GetItemIds()` and boards zero rows, exactly the reported "candidates 0"."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(1700000000)
    high_link = link(HIGH, "High Margin Item")
    low_link = link(LOW, "Low Margin Item")
    stage_item_info(a, high_link, name="High Margin Item", sell_price=100)
    stage_item_info(a, low_link, name="Low Margin Item", sell_price=50)
    stage_replicate_rows(a, [
        replicate_row(HIGH, item_link=high_link, count=1, buyout=10),
        replicate_row(LOW, item_link=low_link, count=3, buyout=120),
    ])

    request_and_answer(a)
    before = candidates(a)
    assert [c.get("itemId") for c in before] == [HIGH, LOW]
    assert [c.get("quantity") for c in before] == [1, 3]

    a.reload()

    after = candidates(a)
    assert [c.get("itemId") for c in after] == [c.get("itemId") for c in before], (
        f"AuctionFlipper.candidates must survive /reload with the same items/order: {after!r}")
    assert [c.get("quantity") for c in after] == [c.get("quantity") for c in before]
