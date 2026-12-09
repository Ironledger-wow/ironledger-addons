"""ADR 0322 R10 -- "The row is the button: click, buy, click, buy" (operator,
2026-10-10: "when I click click click it should buy buy buy"). RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's ratified plan verbatim against
`docs/decisions/0322-a-second-auction-house-arm-for-the-modern-client-api.md` R10
(reading R1 through R10 and 0323 R7/R8/R9 for context, per the task).

Measured fact (same day, fixture
`tests/client_profiles/measurements/forever_beta_1.60.1.70291_auction_shapes.json`
key `place_bid_needs_current_results`): `PlaceBid` buys only while that item's
search results are the CURRENT ones -- a remembered `auctionID` from an earlier
search is silently ignored, and every purchase needs a real click. R10 therefore
retires the old split ("click searches, a separate Buy-button press buys") for the
row itself: once a row's results are current, a FURTHER click on that SAME row
performs the next buy step directly; a click on a DIFFERENT row makes IT current
instead (so the first row's results are "no longer current" and a later click back
on it searches again). The Buy button stays as a second way to press the SAME step,
unchanged.

**What is missing today** (verified directly against the shipped
`addons/Ironledger_Market/Features/AuctionFlipper.lua`, not a stale docstring):
`onRowClickModern` calls `startModernSearch(c.itemId)` unconditionally on every left
click that reaches it -- there is no branch at all for "this row is already current
and answered; advance the buy/quote state machine instead of re-searching". So a
second (or third) click on an already-current row today ALWAYS re-sends
`SendSearchQuery` and NEVER calls `PlaceBid`/`StartCommoditiesPurchase`/
`ConfirmCommoditiesPurchase` -- only the Buy button's `Execute()` does that.
`C_AuctionHouse.GetItemKeyInfo` is never referenced anywhere in the file at all
(grepped) -- there is no per-row kind cache and no `ITEM_KEY_ITEM_INFO_RECEIVED`
handler, so a known-commodity row's first click cannot skip the search either.
Every `[RED]` test below fails on that exact mismatch (an extra recorded search
call, or an empty buy/quote-call list) -- never on a harness/mock error.

**Resolution of this file's own earlier interpretive flag.** The first version of
this file flagged a genuine tension between R10 bullet 3 ("Commodity row: no
search; the first click sends `StartCommoditiesPurchase`...") read completely
literally, and R1's "the snapshot says nothing about whether an item is a
commodity". The ADR has since been amended (operator, 2026-10-10) with **R10 item
4**, closing that gap rather than leaving it to a reading: a row's kind comes from
`C_AuctionHouse.GetItemKeyInfo(itemKey).isCommodity`
(`AuctionHouseDocumentation.lua:326`/`:1644`; measured shape `item_key_info` in
`tests/client_profiles/measurements/forever_beta_1.60.1.70291_auction_shapes.json`
-- a full `ItemKeyInfo` table: `itemName`, `isCommodity`, `isEquipment`,
`iconFileID`, `isPet`, `itemID`, `battlePetSpeciesID`, `quality`). The flipper asks
it for every board row after each scan; a `nil` answer (item info not loaded yet)
is filled in on `ITEM_KEY_ITEM_INFO_RECEIVED(itemID)`; a row whose kind is STILL
unknown at click time takes the item path's first step (a search), whose answer
names the kind, exactly as R1 already provided. So:

- a row with a KNOWN `isCommodity=true` kind: the FIRST click sends
  `StartCommoditiesPurchase` directly, no search at all, ever;
- a row with a KNOWN `isCommodity=false` kind: unchanged -- first click searches,
  later clicks (while current) buy;
- a row whose kind is still unknown (never staged, or staged but not yet answered):
  first click searches, exactly as before R10 item 4 existed; the search's own
  answer names the kind going forward.

This file is now consistent top to bottom with that resolution; nothing here is
read against a chosen interpretation any more.

Boot idiom, harness helpers and money/bag staging all reused verbatim from
`tests/addons/market/auction_flipper/test_modern_buy.py` (`boot_ironledger_market(client="forever",
with_flipper=True)`, `click_row`/`row_of`, `stage_item_search_results`/
`fire_item_search_results_updated`, `stage_commodity_search_results`/
`fire_commodity_search_results_updated`, `stage_container_free_slots`/
`stage_item_info`'s id-keyed bag-cap lookup). `AUCTION_HOUSE_PURCHASE_COMPLETED`
(test 3) is fired directly via `a.fire(...)`, the same idiom
`test_auctionflipper_modern_buy.py` already uses for `AUCTION_HOUSE_CLOSED`. TWO
new mock helpers were needed for R10 item 4 and are added to
`tests/auctionflipper_mock.py` (additive, NOT `tests/wow_addon_harness.py`, which
another session owns concurrently): `stage_item_key_info`/`clear_item_key_info`
(stage `C_AuctionHouse.GetItemKeyInfo`'s per-item answer, guarded by
`if C_AuctionHouse then ... end` so the same shared prelude stays harmless on an
Era boot) and `fire_item_key_item_info_received`.

**Re-check of existing specs that pinned the old split (per the task's own
instruction):** grepped every `click_row(...)` call site across
`tests/test_auctionflipper_*.py`/`tests/test_ironledger_market_*.py`. Exactly ONE test
pinned the OLD "a further click on an already-current commodity row re-searches"
behaviour as part of its own setup:
`tests/addons/market/auction_flipper/test_screen_actions.py::test_buy_button_disabled_until_a_commodity_sizes_then_reads_get_quote`
-- rewritten in that file (see its own updated docstring/comment) rather than here,
since it is that file's test, not this one's. Every other multi-click sequence found
(`test_auctionflipper_selection.py`, `test_auctionflipper_paging.py`,
`test_auctionflipper_window_render.py`) drives the LEGACY (Era) arm, which R10 never
touches (`C_AuctionHouse ~= nil` still selects `onRowClickModern` only on the modern
arm); every modern-arm multi-click sequence in `test_auctionflipper_queued_click.py`,
`test_ironledger_market_live_vendor_price.py`, `test_auctionflipper_grouped_items.py` and
`test_auctionflipper_board_tracking.py` clicks only ONE time per distinct row before
buying through the Buy button (`Execute()`), which R10 leaves byte-unchanged -- none
of them assert what a SECOND click on an already-current row does, so none of them
contradict R10 and none needed a rewrite.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings, click_to_quote
from tests.auctionflipper_mock import (
    buy_button_enabled,
    buy_button_label,
    candidates,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_search_results_updated,
    fire_item_key_item_info_received,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    row_of,
    search_query_calls,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_key_info,
    stage_item_search_results,
    state_line_text,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

COMMODITY = 2589          # Linen Cloth, the measured commodity (forever auction_shapes.json)
ITEM_A = 2976             # Hunting Gloves, a non-commodity item (modern_buy.py's own fixture)
ITEM_B = 2977
OTHER_COMMODITY = 2600


def _stage_candidates(a, specs):
    """`specs`: `(item_id, name, vendor_price, scan_buyout, scan_count)` -- same idiom
    as `tests/addons/market/auction_flipper/test_modern_buy.py`'s own helper, redefined independently
    here (never imported cross-file, per this project's test-module convention)."""
    rows = []
    for item_id, name, vendor_price, scan_buyout, scan_count in specs:
        item_link = link(item_id, name)
        stage_item_info(a, item_link, name=name, sell_price=vendor_price)
        rows.append(replicate_row(item_id, item_link=item_link, count=scan_count,
                                   buyout=scan_buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _stage_candidate(a, item_id, name, vendor_price, scan_buyout=1, scan_count=1):
    _stage_candidates(a, [(item_id, name, vendor_price, scan_buyout, scan_count)])


def _bag_ample(a, item_id: int, stack_count: int = 20, free: int = 10) -> None:
    stage_item_info(a, item_id, stack_count=stack_count)
    stage_container_free_slots(a, 0, free)


def _press_buy_button(a) -> None:
    """Press the REAL `AuctionFlipperBuyButton` widget through its own registered
    `Click()` -- same idiom as `tests/addons/market/auction_flipper/test_screen_actions.py`'s own
    `_press_buy_button` -- so a passing assertion proves the on-screen button, not
    merely `Execute()` itself."""
    btn = a.g.MOCK_FRAME_BY_NAME("AuctionFlipperBuyButton")
    assert btn is not None, "AuctionFlipperBuyButton does not exist"
    btn.Click(btn)


# ── Item rows (R10 bullets 1/2) ───────────────────────────────────────────────────

def test_first_click_on_item_row_sends_one_search_and_buys_nothing():
    """[Confirms existing behaviour -- see module docstring] R10 bullet 1 / item 4's
    third bullet: a row whose kind is STILL UNKNOWN at click (never staged via
    `GetItemKeyInfo`) takes the item path's first step -- the row's very first
    click makes it the current search; the row/state line shows it is loading, and
    nothing is bought yet."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    _bag_ample(a, ITEM_A)
    # Deliberately NOT staging `stage_item_key_info` for ITEM_A: this test pins the
    # "kind still unknown" branch, not the "known isCommodity=false" one (see
    # test_second_click_on_current_item_row_buys_the_armed_result_with_no_new_search
    # below for that).

    click_row(a, row_of(a, ITEM_A))

    assert len(search_query_calls(a)) == 1
    assert search_query_calls(a)[0]["itemKey"]["itemID"] == ITEM_A
    assert modern_bid_calls(a) == []
    assert state_line_text(a) == "Searching the auction house."


def test_second_click_on_current_item_row_buys_the_armed_result_with_no_new_search():
    """[RED] R10 bullet 2 / item 4's fourth bullet: a row with a KNOWN
    `isCommodity=false` kind is the unchanged item path -- first click still
    searches, and once the item's answer has landed, a SECOND click on the SAME row
    calls `PlaceBid(auctionID, buyoutAmount)` exactly once, with no new
    `SendSearchQuery` -- today's shipped `onRowClickModern` instead re-searches and
    never buys from a click at all."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, ITEM_A, False)   # KNOWN non-commodity, staged BEFORE the
                                             # scan lands (R10 item 4: "after each
                                             # scan the flipper asks it for every
                                             # board row") -- unchanged item path
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    _bag_ample(a, ITEM_A)
    click_row(a, row_of(a, ITEM_A))   # click 1: search (a known-false kind still searches)
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 100, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)
    assert state_line_text(a) == "Press to buy for 6s 0c."

    click_row(a, row_of(a, ITEM_A))   # click 2: buy, per R10

    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]
    assert len(search_query_calls(a)) == 1
    assert last_action(a) == {"ok": True, "itemId": ITEM_A, "quantity": 1, "totalPrice": 600}


def test_third_click_buys_the_next_auction_after_the_purchase_completes_with_no_new_search():
    """[RED] R10 bullet 2, continued: `AUCTION_HOUSE_PURCHASE_COMPLETED(auctionID)`
    confirms the second click's buy; the client's own search answer then updates
    (staged here as a fresh `ITEM_SEARCH_RESULTS_UPDATED` naming the next-best
    result, with NO `SendSearchQuery` ever sent for it) and a THIRD click buys that
    next auction -- again with no new search call recorded anywhere in the
    sequence."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    _bag_ample(a, ITEM_A)
    click_row(a, row_of(a, ITEM_A))   # click 1: search
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
        {"auctionID": 5490765, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)

    click_row(a, row_of(a, ITEM_A))   # click 2: buys auction 5490764

    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]

    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 5490764)   # confirms the click-2 buy

    # The client's own search answer refreshes with 5490764 gone -- no addon-sent
    # SendSearchQuery produced this update.
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 5490765, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)

    click_row(a, row_of(a, ITEM_A))   # click 3: buys the next auction

    assert modern_bid_calls(a) == [
        {"auctionID": 5490764, "amount": 600},
        {"auctionID": 5490765, "amount": 650},
    ]
    assert len(search_query_calls(a)) == 1


def test_click_on_a_different_row_makes_it_current_and_a_later_click_back_searches_again():
    """[Confirms existing behaviour -- see module docstring] R10: clicking a
    DIFFERENT item row makes THAT item current (one search, no buy); a later click
    back on the first row searches it again, since its results are no longer
    current."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM_A, "Hunting Gloves", 700, 600, 1),
        (ITEM_B, "Other Gloves", 700, 600, 1),
    ])
    _bag_ample(a, ITEM_A)
    _bag_ample(a, ITEM_B)

    click_row(a, row_of(a, ITEM_A))   # click 1: searches A
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 1, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)

    click_row(a, row_of(a, ITEM_B))   # click 2: a DIFFERENT row -> searches B instead
    stage_item_search_results(a, ITEM_B, [
        {"auctionID": 2, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_B)   # clears B's own search-in-flight

    calls = search_query_calls(a)
    assert len(calls) == 2
    assert calls[0]["itemKey"]["itemID"] == ITEM_A
    assert calls[1]["itemKey"]["itemID"] == ITEM_B
    assert modern_bid_calls(a) == []   # neither click ever bought anything

    click_row(a, row_of(a, ITEM_A))   # click 3: BACK on A -- no longer current, searches again

    calls = search_query_calls(a)
    assert len(calls) == 3
    assert calls[2]["itemKey"]["itemID"] == ITEM_A
    assert modern_bid_calls(a) == []


def test_click_on_current_item_row_with_nothing_buyable_buys_nothing_and_keeps_r8_removal():
    """[GUARD] R10: a click on the current row whose live answer has nothing buyable
    (here: capped to zero by money, so ADR 0323 R8 keeps the row on the board) buys
    nothing and names the limit -- never a `PlaceBid`, and never a re-search. (ADR
    0476: bag space no longer caps; money is the only cap left.)"""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    a.g.MOCK_SET_MONEY(0)

    click_row(a, row_of(a, ITEM_A))   # click 1: search
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 1, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)
    assert state_line_text(a) == "No profitable listing is up now."
    assert ITEM_A in [c.get("itemId") for c in candidates(a)]   # R8: stays, money-capped

    click_row(a, row_of(a, ITEM_A))   # click 2: still nothing to buy

    assert modern_bid_calls(a) == []
    assert len(search_query_calls(a)) == 1
    assert last_action(a) == {"ok": False, "reason": "unaffordable", "itemId": ITEM_A}
    assert ITEM_A in [c.get("itemId") for c in candidates(a)]


def test_live_price_drop_refuses_a_row_click_buy_with_vendor_price_changed_reason():
    """[RED] 0323 R9.2 still applies to a row-click buy: the live vendor price
    dropping between the click that armed the row and the click that would buy it
    refuses the buy -- no `PlaceBid`, reason "vendor price changed"."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    oil_link = link(20744, "Minor Wizard Oil")
    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=500)
    stage_replicate_rows(a, [replicate_row(20744, item_link=oil_link, count=1, buyout=300)])
    request_and_answer(a)
    _bag_ample(a, 20744)

    click_row(a, row_of(a, 20744))   # click 1: search, vendor live price still 500
    stage_item_search_results(a, 20744, [
        {"auctionID": 1, "buyoutAmount": 300, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 20744)
    assert state_line_text(a) == "Press to buy for 3s 0c."

    # The client's own live answer drops to 100 -- 300 is no longer below vendor.
    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=100)
    stage_item_info(a, 20744, sell_price=100, stack_count=20)

    click_row(a, row_of(a, 20744))   # click 2: would-be buy, refused live

    assert modern_bid_calls(a) == []
    action = last_action(a)
    assert action is not None and action.get("reason") == "vendor price changed"
    assert state_line_text(a) == "The vendor price for this item changed. Click the row again."


# ── Commodity rows (R10 bullet 3, as resolved by R10 item 4) ─────────────────────

def test_first_click_on_commodity_row_with_known_kind_searches_and_the_next_click_starts_the_purchase():
    """[RED] R10 bullet 3 + item 4, AMENDED by ADR 0621 D1 (every click searches): a row whose
    `GetItemKeyInfo` already answers `isCommodity=true` (staged before the scan lands) sends
    its commodity search on the first click and no `StartCommoditiesPurchase`; once the live
    answer has landed, the next click sends `StartCommoditiesPurchase(itemID, quantity,
    unitPrice)` -- the live units capped by D4a."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)   # KNOWN commodity, staged before the scan
    _stage_candidate(a, COMMODITY, "Linen Cloth", 100, scan_buyout=480, scan_count=12)
    _bag_ample(a, COMMODITY)

    click_row(a, row_of(a, COMMODITY))   # click 1: the search (0621 D1), no quote yet

    assert commodity_start_calls(a) == []
    assert [c["itemKey"]["itemID"] for c in search_query_calls(a)] == [COMMODITY]
    answer_with_own_listings(a, COMMODITY)
    click_row(a, row_of(a, COMMODITY))   # click 2: the quote

    assert commodity_start_calls(a) == [{"itemID": COMMODITY, "quantity": 12, "unitPrice": 40}]
    assert len(search_query_calls(a)) == 1


def test_second_click_on_commodity_row_confirms_the_quote_when_profitable():
    """[RED] R10 bullet 3 + item 4, continued: once `COMMODITY_PRICE_UPDATED`
    lands, a further click on the row confirms under D4c
    (`ConfirmCommoditiesPurchase`) when the quote is still profitable -- no search
    beyond the first click's own (ADR 0621 D1)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # search, answer, click: Start(2589, 5, 43) (0621 D1)
    assert commodity_start_calls(a) == [{"itemID": COMMODITY, "quantity": 5, "unitPrice": 43}]
    fire_commodity_price_updated(a, 43, 215)   # 215 < vendor(60)*5=300 -> profitable

    click_row(a, row_of(a, COMMODITY))   # confirm, per R10

    assert commodity_confirm_calls(a) == [{"itemID": COMMODITY, "quantity": 5}]
    assert commodity_cancel_call_count(a) == 0
    assert len(search_query_calls(a)) == 1   # the one search of the first click only


def test_second_click_on_commodity_row_cancels_the_quote_when_it_became_unprofitable():
    """[GUARD] R10 bullet 3 + item 4 / 0322 D4c, REWRITTEN for ADR 0456 R1: a quote now
    only ever lands profitable (an unprofitable one is cancelled and its row removed when
    it lands). The second click's own live re-check still cancels, never confirms, when
    the live vendor price fell below the quote in between; the row stays."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # search, answer, click: Start(2589, 5, 43) (0621 D1)
    fire_commodity_price_updated(a, 43, 215)   # 215 < vendor(60)*5=300 -> profitable
    stage_item_info(a, link(COMMODITY, "Linen Cloth"), name="Linen Cloth", sell_price=43)
    stage_item_info(a, COMMODITY, sell_price=43, stack_count=20)   # 215 == 43*5 now

    click_row(a, row_of(a, COMMODITY))   # click 2: cancel, per R10

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1
    action = last_action(a)
    assert action is not None and action.get("ok") is False
    assert candidates(a)
    assert len(search_query_calls(a)) == 1   # the one search of the first click only


def test_an_unprofitable_quote_landing_on_a_selected_row_removes_it_without_a_second_click():
    """[RED] R10 + ADR 0456 D1: the first click's quote lands unprofitable: the addon
    cancels it and removes the row, so there is no second click to make."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # search, answer, click: Start(2589, 5, 43) (0621 D1)

    fire_commodity_price_updated(a, 70, 350)   # 350 > vendor(60)*5=300 -> unprofitable

    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []
    assert all(c.get("itemId") != COMMODITY for c in candidates(a))


def test_commodity_kind_resolves_after_scan_via_item_key_item_info_received():
    """[RED] R10 item 4: a row whose `GetItemKeyInfo` answers `nil` right after the
    scan (item info not loaded yet) stays on the item path's first step (search)
    UNTIL `ITEM_KEY_ITEM_INFO_RECEIVED(itemID)` fires with the kind now staged
    `isCommodity=true` -- from that point on, a click sends the commodity search (ADR 0621 D1
    amends the old "straight to `StartCommoditiesPurchase`"), and the next click starts the quote."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 100, scan_buyout=480, scan_count=12)   # GetItemKeyInfo(COMMODITY) is nil
    _bag_ample(a, COMMODITY)

    stage_item_key_info(a, COMMODITY, True)   # the item info arrives...
    fire_item_key_item_info_received(a, COMMODITY)   # ...and the client says so

    click_to_quote(a, COMMODITY)   # first click after the kind resolved: its search (0621 D1)

    assert commodity_start_calls(a) == [{"itemID": COMMODITY, "quantity": 12, "unitPrice": 40}]
    assert len(search_query_calls(a)) == 1


def test_buy_button_still_performs_the_same_confirm_step_as_a_click():
    """[RED] R10's own closing line: "The Buy button stays as a second way to
    press the same step." A click starts the purchase (per the known-kind fast
    path above); pressing the REAL Buy button widget then performs the SAME next
    step (confirm) a second click would -- the two are interchangeable steps.
    Still red today for the same root cause as the rest of this section: the
    click never starts a purchase at all without the feature, so there is nothing
    for the button's press to confirm."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # search, answer, click: Start(2589, 5, 43) (0621 D1)
    assert commodity_start_calls(a) == [{"itemID": COMMODITY, "quantity": 5, "unitPrice": 43}]
    fire_commodity_price_updated(a, 43, 215)

    _press_buy_button(a)   # press (button): confirm -- the SAME next step a click would take

    assert commodity_confirm_calls(a) == [{"itemID": COMMODITY, "quantity": 5}]
    assert commodity_cancel_call_count(a) == 0


def test_clicking_a_different_row_cancels_a_pending_commodity_quote_and_starts_its_own_first_step():
    """[RED] R10 bullet 3 + D4b: clicking a DIFFERENT row while a quote is pending
    (awaiting `COMMODITY_PRICE_UPDATED`) cancels that quote exactly once, and starts
    the NEW row's own first step. `OTHER_COMMODITY`'s kind is deliberately left
    UNKNOWN (never staged via `GetItemKeyInfo`), so its own first step is a search
    (R1/item 4's "kind still unknown" fallback) -- proving the cancel and the new
    row's own flow are independent of which path the new row will turn out to take."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidates(a, [
        (COMMODITY, "Linen Cloth", 60, 215, 5),
        (OTHER_COMMODITY, "Other Cloth", 60, 1, 1),
    ])
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # search, answer, click: Start(2589, 5, 43) -- quote pending
    assert commodity_start_calls(a) == [{"itemID": COMMODITY, "quantity": 5, "unitPrice": 43}]

    click_row(a, row_of(a, OTHER_COMMODITY))   # click on a DIFFERENT row, unknown kind

    assert commodity_cancel_call_count(a) == 1
    calls = search_query_calls(a)
    # ADR 0621 D1: the known-commodity click searched too (call 1); the new row's own first
    # step is the second.
    assert len(calls) == 2
    assert calls[0]["itemKey"]["itemID"] == COMMODITY
    assert calls[1]["itemKey"]["itemID"] == OTHER_COMMODITY


# ── Buy button (R5 labels unchanged) ──────────────────────────────────────────────

def test_buy_button_still_performs_the_same_step_as_a_row_click_for_an_item():
    """[GUARD] R10's closing line, the item-row counterpart: the Buy button still
    performs the same buy an equivalent row click would, with R5's existing label."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    _bag_ample(a, ITEM_A)
    click_row(a, row_of(a, ITEM_A))
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)
    assert buy_button_enabled(a) is True
    assert buy_button_label(a) == "Buy"

    _press_buy_button(a)

    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]


# ── A row being bought ignores clicks, as the greyed Buy button does ──────────────
# Operator report (2026-12-06): spamming a row mid-purchase still did something while the
# Buy button sat greyed out. The row is the button, so a click on the row whose buyout or
# quote is in flight does nothing at all: no search, no purchase call, no refusal message.

def test_click_on_a_row_whose_buyout_is_unconfirmed_does_nothing():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, ITEM_A, False)
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    _bag_ample(a, ITEM_A)
    click_row(a, row_of(a, ITEM_A))
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
        {"auctionID": 5490765, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)
    click_row(a, row_of(a, ITEM_A))   # buys 5490764; the server has not confirmed yet
    before = last_action(a)

    click_row(a, row_of(a, ITEM_A))
    click_row(a, row_of(a, ITEM_A))

    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]
    assert len(search_query_calls(a)) == 1
    assert last_action(a) == before


def test_click_on_a_row_awaiting_its_quote_does_nothing():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # Start sent, the quote not back yet
    before = last_action(a)

    click_row(a, row_of(a, COMMODITY))

    assert len(commodity_start_calls(a)) == 1
    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 0
    assert len(search_query_calls(a)) == 1
    assert last_action(a) == before


def test_click_on_a_row_whose_confirmed_purchase_is_unfinished_does_nothing():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)
    fire_commodity_price_updated(a, 43, 215)
    click_row(a, row_of(a, COMMODITY))   # confirms; the purchase has not landed yet
    before = last_action(a)

    click_row(a, row_of(a, COMMODITY))

    assert commodity_confirm_calls(a) == [{"itemID": COMMODITY, "quantity": 5}]
    assert len(commodity_start_calls(a)) == 1
    assert commodity_cancel_call_count(a) == 0
    assert len(search_query_calls(a)) == 1
    assert last_action(a) == before
