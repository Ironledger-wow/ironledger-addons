"""ADR 0322 -- the modern (C_AuctionHouse) buy arm for AuctionFlipper. RED phase
(`red-phase`, ADR 0139), authoring the synthesized/ratified `0322_red_plan.md` section
1 verbatim, as refined by the operator's "Rulings at implementation" R1/R4 (both
measured 2026-10-08, `forever_beta_1.60.1.70291_auction_shapes.json`).

The feature is MISSING today: `AuctionFlipper.OnRowClick`/`Execute` on the Forever
client still take the pre-0322 code path (a top-of-`Execute` guard on the LEGACY
`PlaceAuctionBid` global, absent on Forever, refuses outright; `OnRowClick` falls
through to a no-op `sendSearchQuery` gated on the LEGACY `QueryAuctionItems`, also
absent). Every `C_AuctionHouse.SendSearchQuery`/`StartCommoditiesPurchase`/
`ConfirmCommoditiesPurchase`/`CancelCommoditiesPurchase`/`PlaceBid` call this file
expects is therefore recorded ZERO times against today's addon -- every `[RED]` below
fails on that count/shape mismatch, never on a mock/harness error.

R1: a row's kind and its live prices come from a SEARCH sent on click, answered by
`COMMODITY_SEARCH_RESULTS_UPDATED`/`ITEM_SEARCH_RESULTS_UPDATED` naming the kind --
never from the snapshot. R4: the search is sent only while
`IsThrottledMessageSystemReady()` is true, with `MakeItemKey(itemID)`, `{}` sorts and
`separateOwnerItems=false` (measured: a script-sent search issued only after that
throttle read true was answered and left the auction house working).

Boot idiom: `tests.ironledger_market_mock.boot_ironledger_market(client="forever",
with_flipper=True)` + `request_and_answer` to land one Ironledger_Market replicate scan
(builds `AuctionFlipper.candidates` exactly as the legacy arm's own specs do), then
drive the real `OnRowClick`/`Execute` through the real button/row widgets
(`click_row`/`a.g.AuctionFlipper.Execute()`), never by poking internals.
"""
from __future__ import annotations


from tests.auctionflipper_mock import (
    resolve_browse_for_item,
    row_of,
    candidates,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    search_query_calls,
    set_throttle_ready,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_search_results,
    state_line_text,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    link,
    replicate_row,
    request_and_answer,
    request_scan,
    stage_item_info,
    stage_replicate_rows,
)

ITEM = 2589          # Linen Cloth, the measured commodity (forever auction_shapes.json)
OTHER = 2600


def _stage_candidates(a, specs):
    """`specs`: list of `(item_id, name, vendor_price, scan_buyout, scan_count)`. Stages
    each item's vendor price + ONE legacy-shaped replicate listing (just enough to put
    it on the board at SOME margin -- the modern commodity/item buy decision below is
    driven entirely by the LIVE search answer, never by this scan listing, per R1) and
    lands one scan."""
    rows = []
    for item_id, name, vendor_price, scan_buyout, scan_count in specs:
        item_link = link(item_id, name)
        stage_item_info(a, item_link, name=name, sell_price=vendor_price)
        rows.append(replicate_row(item_id, item_link=item_link, count=scan_count,
                                   buyout=scan_buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _stage_candidate(a, item_id=ITEM, name="Linen Cloth", vendor_price=100,
                      scan_buyout=1, scan_count=1):
    _stage_candidates(a, [(item_id, name, vendor_price, scan_buyout, scan_count)])


def _bag_ample(a, item_id: int, stack_count: int = 20, free: int = 10) -> None:
    """Stage bag space generously (an id-keyed `C_Item.GetItemInfo` is SEPARATE from
    the link-keyed one Ironledger_Market's own scan recording uses for vendor price). ADR
    0476: nothing reads bag space any more, so this is inert staging kept by the older
    specs below."""
    stage_item_info(a, item_id, stack_count=stack_count)
    stage_container_free_slots(a, 0, free)


def _click_and_answer_commodity(a, item_id, tiers, visual_row=None):
    row = visual_row or row_of(a, item_id)
    click_row(a, row)
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)


def _press(a):
    a.g.AuctionFlipper.Execute()


# ── A. click / search gating (R1/R4) ─────────────────────────────────────────────

# STALE-TEST REWRITE (ADR 0323 R8, operator 2026-10-09): this test used to pin R4's
# flat refusal -- "The auction house is not ready. Click the row again." -- which R8
# retires outright. A click while the throttle is not ready now QUEUES that row's
# search instead of dropping it; the state line says the search is waiting, and the
# queued search is sent on the next `AUCTION_HOUSE_THROTTLED_SYSTEM_READY`. Renamed
# (from `test_click_refuses_when_throttle_not_ready`) to stop documenting behaviour
# R8 supersedes; see `tests/addons/market/auction_flipper/test_queued_click.py` for the rest of R8/R9.
def test_click_while_throttle_not_ready_queues_the_search_for_the_next_ready_event():
    """[RED] R8 (amending R4): a click sends NOTHING immediately while the throttle
    is not ready, but queues that row's search; the state line says the search is
    waiting, and the queued search is sent on the next
    `AUCTION_HOUSE_THROTTLED_SYSTEM_READY`."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a)
    set_throttle_ready(a, False)

    click_row(a, row_of(a, ITEM))

    assert search_query_calls(a) == []
    assert state_line_text(a) == "Waiting for the auction house to be ready."

    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    resolve_browse_for_item(a, ITEM)    # ADR 0613 D4: the queued request is the browse

    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["itemKey"]["itemID"] == ITEM


def test_click_sends_exactly_one_search_query_with_the_ratified_arguments():
    """[RED] R1/R4: `SendSearchQuery(MakeItemKey(itemId), {}, false)` exactly once."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a)

    click_row(a, row_of(a, ITEM))

    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["itemKey"]["itemID"] == ITEM
    assert calls[0]["sorts"] == {}
    assert calls[0]["separateOwnerItems"] is False
    assert state_line_text(a) == "Searching the auction house."


def test_second_click_while_a_search_is_in_flight_replaces_it():
    """ADR 0613 D6 (was 0322 R4's refusal): the newest click wins, so a click on a DIFFERENT
    row while a search is in flight looks that row up in turn."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM, "Linen Cloth", 100, 1, 1),
        (OTHER, "Other Item", 100, 1, 1),
    ])

    click_row(a, row_of(a, ITEM))
    click_row(a, row_of(a, OTHER))

    assert [c["itemKey"]["itemID"] for c in search_query_calls(a)] == [ITEM, OTHER]


def test_repeat_answer_for_the_same_item_is_ignored():
    """[RED]: the commodity answer fires TWICE, measured -- only the FIRST is read."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=60)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))

    stage_commodity_search_results(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)   # the FIRST answer: read
    stage_commodity_search_results(a, ITEM, [{"unitPrice": 99, "quantity": 1,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)    # the repeat: must be ignored

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]


def test_answer_for_a_different_item_is_ignored():
    """[RED]: an answer naming another item id never satisfies this item's in-flight
    search."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=60)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))

    stage_commodity_search_results(a, OTHER, [{"unitPrice": 1, "quantity": 99,
                                                "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, OTHER)
    _press(a)
    assert commodity_start_calls(a) == []
    assert last_action(a)["reason"] == "searching"

    stage_commodity_search_results(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)
    _press(a)
    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]


# ── B. commodity quantity sizing (D4a), driven by the LIVE answer, not the scan ──

def test_commodity_quantity_is_every_profitable_unit_when_abundant():
    """[RED] D4a baseline: one profitable tier, no cap binding -> the full count."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    _bag_ample(a, ITEM)

    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 12,
                                            "timeLeftSeconds": 1000}])
    assert state_line_text(a) == "Press to get a quote for 12 at up to 40c each."

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 12, "unitPrice": 40}]
    assert commodity_confirm_calls(a) == []


def test_commodity_quantity_capped_by_money_filled_cheapest_tier_first():
    """[RED] D4a money cap: two profitable tiers + one unprofitable; money affords the
    cheap tier plus a partial fill of the next, exactly."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=880)
    _stage_candidate(a, vendor_price=100)
    _bag_ample(a, ITEM)

    _click_and_answer_commodity(a, ITEM, [
        {"unitPrice": 40, "quantity": 10, "timeLeftSeconds": 1000},
        {"unitPrice": 60, "quantity": 15, "timeLeftSeconds": 1000},
        {"unitPrice": 120, "quantity": 5, "timeLeftSeconds": 1000},   # not profitable
    ])
    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 18, "unitPrice": 60}]


def test_commodity_zero_money_buys_nothing_and_names_the_limit():
    """[RED] D4a's zero-cap case: money cannot afford even one unit."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=10)
    _stage_candidate(a, vendor_price=100)
    _bag_ample(a, ITEM)

    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 50, "quantity": 10,
                                            "timeLeftSeconds": 1000}])
    assert state_line_text(a) == "Not enough money for one unit."

    _press(a)
    assert commodity_start_calls(a) == []


def test_commodity_no_profitable_tiers_buys_nothing_and_names_the_limit():
    """[RED] D4a's zero-cap case: every tier's unit price is at or above vendor."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=50)
    _bag_ample(a, ITEM)

    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 50, "quantity": 10,
                                            "timeLeftSeconds": 1000}])
    assert state_line_text(a) == "Linen Cloth no longer available."

    _press(a)
    assert commodity_start_calls(a) == []


# ── C. the two-press confirm state machine (D4b/D4c), measured numbers ──────────
# StartCommoditiesPurchase(2589, 5, 43) -> COMMODITY_PRICE_UPDATED(43, 215), the
# ledger pass's own measured sequence; vendor=60 so vendor*quantity=300 and 215<300.

def _arm_quote(a, vendor_price=60):
    _stage_candidate(a, vendor_price=vendor_price)
    _bag_ample(a, ITEM)
    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                            "timeLeftSeconds": 1000}])
    _press(a)   # press 1: Start(2589, 5, 43)


def test_press_recomputes_quantity_live_from_money_between_answer_and_press():
    """[RED] D4a: money changes BETWEEN the answer landing and the press -- the press
    asks for the LIVE-affordable count, never the one true when the answer landed."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    _bag_ample(a, ITEM)
    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 30,
                                            "timeLeftSeconds": 1000}])
    a.g.MOCK_SET_MONEY(439)   # floor(439/40) == 10, not the answer-time-ample 30

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 10, "unitPrice": 40}]


def test_press_ignores_bag_space_changes_between_answer_and_press():
    """[RED] ADR 0476: bags ample at answer time, then no free slot and a partial
    stack before the press -- the press still asks for every profitable unit."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_item_info(a, ITEM, stack_count=20)
    stage_container_free_slots(a, 0, 10)   # ample at answer time
    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 30,
                                            "timeLeftSeconds": 1000}])
    stage_container_free_slots(a, 0, 0)
    a.g.MOCK_SET_BAG_ITEM(0, 1, ITEM, 7, link(ITEM, "Linen Cloth"))

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 30, "unitPrice": 40}]


def test_press_before_the_quote_lands_refuses_without_a_second_start():
    """[RED] D4b: a second press while still awaiting the quote refuses -- never a
    second Start, never a Confirm/Cancel."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)
    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]

    _press(a)   # press 2, no COMMODITY_PRICE_UPDATED yet

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]
    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 0
    assert last_action(a)["reason"] == "waiting for the quote"


def test_price_updated_stores_the_quote_and_never_confirms_or_cancels_by_itself():
    """[RED] D4b: the quote event alone never buys and never cancels."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)

    fire_commodity_price_updated(a, 43, 215)

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 0
    assert state_line_text(a) == "Quote: 5 for 2s 15c. Press again to buy."


def test_repeated_price_updated_is_ignored():
    """[RED]: a second, bogus `COMMODITY_PRICE_UPDATED` must not overwrite the first
    quote this addon is tracking."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)
    fire_commodity_price_updated(a, 999, 9999)   # bogus repeat: must be ignored

    _press(a)   # press 2: confirms against the ORIGINAL 215, not 9999

    assert commodity_confirm_calls(a) == [{"itemID": ITEM, "quantity": 5}]
    assert commodity_cancel_call_count(a) == 0


def test_press_two_confirms_when_the_quote_is_strictly_profitable():
    """[RED] D4c measured happy path: 215 < vendor(60)*5=300 -> confirm."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)

    _press(a)   # press 2

    assert commodity_confirm_calls(a) == [{"itemID": ITEM, "quantity": 5}]
    assert commodity_cancel_call_count(a) == 0


# REWRITTEN for ADR 0456 D1/R1 (red-phase, ADR 0139): a quote that lands with total >=
# vendor x quantity is no longer held for a second press to cancel; the addon cancels it
# itself and removes the row (pinned in `tests/addons/market/auction_flipper/test_quote_and_confirmation.py`).
# The confirm press keeps its own live re-check (0322 D4c / 0323 R9.2), now reachable only
# by a quote that landed profitable and then became unprofitable before the press.
def test_press_two_cancels_when_the_live_price_moved_to_equal_the_quote():
    """[GUARD] D4c's inequality is STRICT, re-judged at the confirm press (R1): a quote
    that landed profitable (215 < 60 x 5) and whose live vendor price then fell to 43
    (215 == 43 x 5) does not confirm: it is cancelled, the row stays, nothing is bought,
    and the existing 'vendor price changed' outcome is reported."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)
    assert state_line_text(a) == "Quote: 5 for 2s 15c. Press again to buy."
    stage_item_info(a, link(ITEM, "Linen Cloth"), name="Linen Cloth", sell_price=43)
    stage_item_info(a, ITEM, sell_price=43, stack_count=20)

    _press(a)

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1
    assert last_action(a)["ok"] is False
    assert candidates(a)   # nothing bought: the row stays on the board


def test_a_quote_above_vendor_times_quantity_is_cancelled_when_it_lands_and_never_confirmed():
    """[RED] D1 (rewrite of the old 'press two cancels and reports unprofitable'): a
    quote above vendor x quantity (350 > 300) is cancelled by the addon the moment it
    lands -- no second press is needed, and a press afterwards confirms nothing."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)
    fire_commodity_price_updated(a, 70, 350)   # 350 > 300

    assert commodity_cancel_call_count(a) == 1

    _press(a)

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1
    assert all(c.get("itemId") != ITEM for c in candidates(a))


def test_stale_price_updated_after_a_cancel_is_ignored():
    """[RED]: `COMMODITY_PRICE_UPDATED` carries no item/quantity identity at all
    (measured) -- a late answer to an ALREADY-cancelled quote must never be mistaken
    for a different row's quote."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM, "Linen Cloth", 60, 1, 1),
        (OTHER, "Other Item", 60, 1, 1),
    ])
    _bag_ample(a, ITEM)
    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                            "timeLeftSeconds": 1000}])
    _press(a)   # Start sent for ITEM, quote outstanding

    click_row(a, row_of(a, OTHER))   # cancels ITEM's outstanding quote
    assert commodity_cancel_call_count(a) == 1

    fire_commodity_price_updated(a, 43, 215)   # the stale, identity-less answer

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1   # not cancelled a second time


def test_commodity_purchase_succeeded_retires_the_row_with_no_restage():
    """[RED] D4b, the full happy path: Start -> quote -> Confirm -> Succeeded retires
    the row by identity, no timer, no restage."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)
    _press(a)   # press 2: Confirm

    fire_commodity_purchase_succeeded(a)

    assert last_action(a) == {"ok": True, "itemId": ITEM, "quantity": 5, "totalPrice": 215}
    assert all(c.get("itemId") != ITEM for c in candidates(a))


# ── D. cancels (D4b): other-row click, AH close, a landed scan ──────────────────

def test_clicking_another_row_cancels_an_outstanding_commodity_quote():
    """[RED] D4b: clicking ANY other row cancels an outstanding quote exactly once."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM, "Linen Cloth", 60, 1, 1),
        (OTHER, "Other Item", 60, 1, 1),
    ])
    _bag_ample(a, ITEM)
    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                            "timeLeftSeconds": 1000}])
    _press(a)

    click_row(a, row_of(a, OTHER))

    assert commodity_cancel_call_count(a) == 1


def test_closing_the_auction_house_cancels_an_outstanding_commodity_quote():
    """[RED] D4b: `AUCTION_HOUSE_CLOSED` cancels an outstanding quote exactly once."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)

    a.fire("AUCTION_HOUSE_CLOSED")

    assert commodity_cancel_call_count(a) == 1


def test_a_landed_scan_cancels_an_outstanding_commodity_quote():
    """[RED] D4b: a restage (every landed scan) cancels an outstanding quote exactly
    once, before rebuilding the board."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _arm_quote(a)

    request_scan(a)
    fire_replicate_update(a)   # a fresh landed scan -> Ironledger_Market's own callback
                                # restages AuctionFlipper (Stage(true))

    assert commodity_cancel_call_count(a) == 1


# ── E. the item (non-commodity) buy path (D4d) ───────────────────────────────────

def _stage_item_candidate(a, item_id=2976, name="Hunting Gloves", vendor_price=700):
    _stage_candidate(a, item_id=item_id, name=name, vendor_price=vendor_price,
                      scan_buyout=600, scan_count=1)
    _bag_ample(a, item_id)


def test_item_answer_picks_the_max_margin_buyable_result_and_buys_it():
    """[RED] D4d: the press buys the live result with the LARGEST margin, by
    `PlaceBid(auctionID, buyoutAmount)` -- never the legacy `PlaceAuctionBid`."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_item_candidate(a)
    click_row(a, row_of(a, 2976))

    stage_item_search_results(a, 2976, [
        {"auctionID": 100, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
        {"auctionID": 300, "buyoutAmount": 750, "quantity": 1, "timeLeft": 1},   # not
                                                                                  # buyable
    ])
    fire_item_search_results_updated(a, 2976)
    assert state_line_text(a) == "Press to buy for 6s 0c."

    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]
    assert last_action(a) == {"ok": True, "itemId": 2976, "quantity": 1, "totalPrice": 600}
    # REWRITTEN for ADR 0456 D2: the press retires nothing; the server's
    # AUCTION_HOUSE_PURCHASE_COMPLETED for the auction id the PlaceBid was sent for does.
    assert any(c.get("itemId") == 2976 for c in candidates(a))
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 5490764)
    # ADR 0621 D5: the answer rebuilt the row from the live auctions below the vendor price
    # (the 650 and the 600), so the bought 600 comes off and the 650 survives.
    rows = [c for c in candidates(a) if c.get("itemId") == 2976]
    assert [(r["quantity"], r["buyoutTotal"]) for r in rows] == [(1, 650)]


def test_item_press_before_the_answer_lands_refuses():
    """[RED] D4d: a press before `ITEM_SEARCH_RESULTS_UPDATED` has landed refuses."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_item_candidate(a)
    click_row(a, row_of(a, 2976))

    _press(a)

    assert modern_bid_calls(a) == []
    assert last_action(a)["reason"] == "searching"


def test_item_none_buyable_names_the_right_line_and_refuses_the_press():
    """[RED]: every live result is unbuyable (buyout above vendor value) -> the
    "none buyable" line, and a press refuses with no match armed."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_item_candidate(a)
    click_row(a, row_of(a, 2976))

    stage_item_search_results(a, 2976, [
        {"auctionID": 300, "buyoutAmount": 750, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 2976)
    assert state_line_text(a) == "Hunting Gloves no longer available."

    _press(a)

    assert modern_bid_calls(a) == []
    assert last_action(a)["reason"] == "nothing armed"


# ── F. the default state line, and STATE_LINE_UNAVAILABLE's retirement ──────────

def test_default_state_line_with_candidates_and_no_selection():
    """[RED] 1.6: `STATE_LINE_UNAVAILABLE` is gone on Forever; the default line invites
    a click."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a)

    text = state_line_text(a)

    assert text == "Click a row to search the auction house for it."
    assert text != "Buying from this list is not available on this client."


# ── G. GUARD: the Era (legacy) path stays byte-identical ─────────────────────────

