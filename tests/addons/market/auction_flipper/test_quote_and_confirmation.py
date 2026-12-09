"""ADR 0456 D1 + D2 -- RED phase (`red-phase`, ADR 0139), authoring the orchestrator's
synthesized plan (union of the L1 contract / L2 adversarial / L3 stateful planners,
deduplicated) and the binding "Rulings at implementation" R1-R3 against
`addons/Ironledger_Market/Features/AuctionFlipper.lua`, modern arm (Forever) only.

D1 -- an unprofitable quote is cancelled by the addon itself and its row removed when
`COMMODITY_PRICE_UPDATED` lands, with the state line
"<Item>: quote <qty> for <total>, no longer profitable. Removed." The "Press to cancel."
line and the "Cancel quote" button label are retired (R1); after the removal nothing is
armed (R2).

D2 -- an item buyout (`C_AuctionHouse.PlaceBid`) retires its unit when the server
confirms it (`AUCTION_HOUSE_PURCHASE_COMPLETED(auctionID)`), no longer at the call;
`AUCTION_HOUSE_SHOW_ERROR` drops the OLDEST pending buyout, `AUCTION_HOUSE_CLOSED` all of
them (R3).

What is missing today: a quote that lands unprofitable stays on the board as
"Quote: ..., no longer profitable. Press to cancel." with a "Cancel quote" button and no
cancel call; an item press removes its unit at the `PlaceBid` call and the feature frame
listens to neither event. Every [RED] below fails on an assertion about that behaviour,
never on a harness error. [GUARD] tests pass today and must stay green.

Lens origin tags: L1 = contract, L2 = adversarial, L3 = stateful.

Helpers live in `tests/addons/market/auction_flipper/auctionflipper_board.py` (shared, public) rather than as one more
inline copy.
"""
from __future__ import annotations

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import (
    answer_commodity,
    answer_item,
    bags,
    boot,
    cols,
    count_of,
    fire_purchase_completed,
    fire_show_error,
    ids,
    item_bags,
    press,
    restage,
    set_live_vendor_price,
    stage_board,
)
from tests.auctionflipper_mock import (
    buy_button_enabled,
    buy_button_label,
    candidates,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    last_action,
    modern_bid_calls,
    row_of,
    search_query_calls,
    selected_index,
    state_line_text,
)

ITEM = 2589          # Linen Cloth
OTHER = 2600
PELT = 6392          # Torn Bear Pelt, the operator's reported incident
OIL = 20744          # Minor Wizard Oil, three one-unit auctions on the board


def _arm_quote(a, vendor=60):
    """Two commodities on the board (ITEM selected), ITEM's live tiers answered, press 1
    sent: Start(ITEM, 5, 43) is out and its quote is awaited."""
    stage_board(a, [
        (ITEM, "Linen Cloth", vendor, [(1, 1)]),
        (OTHER, "Other Item", vendor, [(1, 1)]),
    ])
    bags(a, ITEM)
    answer_commodity(a, ITEM, [{"unitPrice": 43, "quantity": 5, "timeLeftSeconds": 1000}])
    press(a)
    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]


def _oil_board(a):
    stage_board(a, [
        (OIL, "Minor Wizard Oil", 500, [(1, 200), (1, 200), (1, 200)]),
        (3002, "Filler Low", 200, [(1, 195)]),
    ])
    assert count_of(a, OIL) == "3"


def _oil_press(a, auction_id=48809850, quantity=3, *, click=True):
    answer_item(a, OIL, [{"auctionID": auction_id, "buyoutAmount": 200,
                          "quantity": quantity, "timeLeft": 1}], click=click)
    press(a)


# ── D1: an unprofitable quote is cancelled and its row removed ──────────────────────

def test_unprofitable_quote_is_cancelled_and_its_row_removed_with_the_removed_line():
    """[RED] D1 (L1/L2/L3): 350 >= vendor(60) x 5 = 300 when the quote lands -> the addon
    cancels the quote once, never confirms or buys, the row leaves the board, the other
    row stays, and the state line says why. The window never offers 'Cancel quote'."""
    a = boot()
    _arm_quote(a)

    fire_commodity_price_updated(a, 70, 350)

    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []
    assert modern_bid_calls(a) == []
    assert ITEM not in ids(a)
    assert OTHER in ids(a)
    assert state_line_text(a) == (
        "Linen Cloth: quote 5 for 3s 50c, no longer profitable. Removed.")
    assert buy_button_label(a) != "Cancel quote"


def test_the_operators_torn_bear_pelt_incident_reads_exactly():
    """[RED] D1 copy (L1/L2): the reported case, quote 7 for 756c against a live vendor
    price of 100 (700 for 7 units)."""
    a = boot()
    stage_board(a, [
        (PELT, "Torn Bear Pelt", 100, [(7, 560)]),
        (3001, "Filler High", 200, [(1, 100)]),
    ])
    bags(a, PELT)
    answer_commodity(a, PELT, [{"unitPrice": 80, "quantity": 7, "timeLeftSeconds": 1000}])
    press(a)
    assert commodity_start_calls(a) == [{"itemID": PELT, "quantity": 7, "unitPrice": 80}]

    fire_commodity_price_updated(a, 108, 756)

    assert state_line_text(a) == (
        "Torn Bear Pelt: quote 7 for 7s 56c, no longer profitable. Removed.")
    assert PELT not in ids(a)
    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []


@pytest.mark.parametrize("unit,total,money", [(60, 300, "3s 0c"), (70, 350, "3s 50c")])
def test_a_quote_at_or_above_vendor_times_quantity_is_removed(unit, total, money):
    """[RED] D1 (L1/L2): equality is unprofitable (total == vendor x qty is removed) and
    so is anything above."""
    a = boot()
    _arm_quote(a)

    fire_commodity_price_updated(a, unit, total)

    assert commodity_cancel_call_count(a) == 1
    assert ITEM not in ids(a)
    assert state_line_text(a) == (
        f"Linen Cloth: quote 5 for {money}, no longer profitable. Removed.")


def test_a_quote_one_copper_below_vendor_times_quantity_stays_and_buys_on_the_next_press():
    """[GUARD] D1 boundary (L2/L3): 299 < 300 is profitable -> the row stays, nothing is
    cancelled, the quoted line and the 'Buy' button show, and the next press confirms."""
    a = boot()
    _arm_quote(a)

    fire_commodity_price_updated(a, 60, 299)

    assert commodity_cancel_call_count(a) == 0
    assert ITEM in ids(a)
    assert state_line_text(a) == "Quote: 5 for 2s 99c. Press again to buy."
    assert buy_button_label(a) == "Buy"
    assert buy_button_enabled(a) is True
    press(a)
    assert commodity_confirm_calls(a) == [{"itemID": ITEM, "quantity": 5}]


def test_a_profitable_quote_keeps_its_row_line_and_the_buy_label():
    """[GUARD] D1/R1 (L1/L3): the only quote the window ever holds is a profitable one:
    'Quote: <qty> for <total>. Press again to buy.', button 'Buy', never the retired
    texts."""
    a = boot()
    _arm_quote(a)

    fire_commodity_price_updated(a, 43, 215)

    assert state_line_text(a) == "Quote: 5 for 2s 15c. Press again to buy."
    assert buy_button_label(a) == "Buy"
    assert "Press to cancel" not in state_line_text(a)
    assert commodity_cancel_call_count(a) == 0
    assert commodity_confirm_calls(a) == []
    assert ITEM in ids(a)


@pytest.mark.parametrize("live,removed", [(40, True), (120, False)])
def test_the_quote_is_judged_on_the_live_vendor_price_not_the_scan_time_one(live, removed):
    """[RED for 40, GUARD for 120] D1/R9.2 (L1/L2): the scan saw vendor 60; by the time
    the quote lands the client answers `live`. 215 >= 40 x 5 is unprofitable (removed);
    215 < 120 x 5 is profitable (kept)."""
    a = boot()
    _arm_quote(a)
    set_live_vendor_price(a, ITEM, live, name="Linen Cloth")

    fire_commodity_price_updated(a, 43, 215)

    if removed:
        assert commodity_cancel_call_count(a) == 1
        assert ITEM not in ids(a)
        assert state_line_text(a) == (
            "Linen Cloth: quote 5 for 2s 15c, no longer profitable. Removed.")
    else:
        assert commodity_cancel_call_count(a) == 0
        assert ITEM in ids(a)
        assert state_line_text(a) == "Quote: 5 for 2s 15c. Press again to buy."


def test_a_quote_landing_with_no_live_vendor_price_cancels_but_keeps_the_row():
    """[RED] D1 nil branch (L1/L2): the market said nothing, so the row STAYS with the
    existing price-changed notice, the quote is cancelled once and nothing is bought."""
    a = boot()
    _arm_quote(a)
    set_live_vendor_price(a, ITEM, None, name="Linen Cloth")

    fire_commodity_price_updated(a, 43, 215)

    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []
    assert ITEM in ids(a)
    assert state_line_text(a) == "The vendor price for this item changed. Click the row again."


def test_a_nil_live_vendor_price_quote_is_not_a_verdict_a_restage_still_shows_the_row():
    """[GUARD] D1 nil branch + D3 (L2): nothing is recorded when the market said nothing;
    after the price answers again a same-scan restage shows the row whole."""
    a = boot()
    _arm_quote(a)
    set_live_vendor_price(a, ITEM, None, name="Linen Cloth")
    fire_commodity_price_updated(a, 43, 215)
    set_live_vendor_price(a, ITEM, 60, name="Linen Cloth")

    restage(a)

    assert ITEM in ids(a)
    assert count_of(a, ITEM) == "1"


def test_the_removed_line_clears_on_the_next_row_click():
    """[RED] D1 (L1/L2): the report flag is cleared by the next row click -- the state line
    is the click's own, not the Removed copy."""
    a = boot()
    _arm_quote(a)
    fire_commodity_price_updated(a, 70, 350)
    assert ITEM not in ids(a), "arrange: D1 must have removed the row"

    click_row(a, row_of(a, OTHER))

    line = state_line_text(a)
    assert line == "Searching the auction house."
    assert "Removed" not in line


def test_the_removed_line_clears_on_a_restage():
    """[RED] D1 (L1/L2/L3): a restage clears the report flag, and the removed row stays
    gone (that is D3's remembered verdict)."""
    a = boot()
    _arm_quote(a)
    fire_commodity_price_updated(a, 70, 350)
    assert "Removed" in state_line_text(a)

    restage(a)

    assert "Removed" not in state_line_text(a)
    assert state_line_text(a) == "Click a row to search the auction house for it."
    assert ITEM not in ids(a)


def test_after_the_removal_nothing_is_armed_and_a_second_price_update_is_ignored():
    """[RED] R2 (L2/L3): the button is a disabled 'Buy' until the next click; a second
    COMMODITY_PRICE_UPDATED after the cancel is ignored (0322 D4b) -- no second cancel, no
    extra removal, and a press starts no purchase."""
    a = boot()
    _arm_quote(a)
    fire_commodity_price_updated(a, 70, 350)
    assert commodity_cancel_call_count(a) == 1, "arrange: D1 must have cancelled the quote"

    assert buy_button_enabled(a) is False
    assert buy_button_label(a) == "Buy"

    fire_commodity_price_updated(a, 999, 9999)
    press(a)

    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []
    assert len(commodity_start_calls(a)) == 1
    assert ids(a) == [OTHER]


def test_the_removed_selected_row_leaves_a_valid_selection():
    """[RED] D1 (L2): the selected row is the one removed -- the selection is cleared or
    points at an existing row, never at the removed item."""
    a = boot()
    _arm_quote(a)
    fire_commodity_price_updated(a, 70, 350)
    assert ITEM not in ids(a), "arrange: D1 must have removed the row"

    sel = selected_index(a)

    assert sel is None or 1 <= sel <= len(candidates(a))
    press(a)
    assert len(commodity_start_calls(a)) == 1


def test_removing_the_only_row_leaves_an_empty_board_and_no_error():
    """[RED] D1 (L2): the last row removed by an unprofitable quote leaves an empty
    board, cleanly."""
    a = boot()
    stage_board(a, [(ITEM, "Linen Cloth", 60, [(1, 1)])])
    bags(a, ITEM)
    answer_commodity(a, ITEM, [{"unitPrice": 43, "quantity": 5, "timeLeftSeconds": 1000}])
    press(a)

    fire_commodity_price_updated(a, 70, 350)

    assert candidates(a) == []
    restage(a)
    assert candidates(a) == []


def test_the_confirm_press_rejudges_a_profitable_quote_when_the_live_price_moves():
    """[GUARD] R1 / 0322 D4c / 0323 R9.2 (L2): a quote that landed profitable and then
    became unprofitable by the confirm press is cancelled with the existing outcome, the
    row STAYS, nothing is bought, and nothing is remembered (a vendor-price move is not
    a market answer)."""
    a = boot()
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)
    set_live_vendor_price(a, ITEM, 40, name="Linen Cloth")

    press(a)

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1
    action = last_action(a)
    assert action is not None and action.get("ok") is False
    assert ITEM in ids(a)
    set_live_vendor_price(a, ITEM, 60, name="Linen Cloth")
    restage(a)
    assert ITEM in ids(a)
    assert count_of(a, ITEM) == "1"


# ── D2: an item buyout retires its unit when the server confirms it ─────────────────

def test_an_item_press_retires_nothing_until_the_purchase_is_confirmed():
    """[RED] D2 (L1/L2/L3): `PlaceBid` alone leaves the row at 3; the matching
    AUCTION_HOUSE_PURCHASE_COMPLETED takes one unit off."""
    a = boot()
    _oil_board(a)

    _oil_press(a)

    assert modern_bid_calls(a) == [{"auctionID": 48809850, "amount": 200}]
    assert count_of(a, OIL) == "3"
    fire_purchase_completed(a, 48809850)
    assert count_of(a, OIL) == "2"


@pytest.mark.parametrize("other_id", [999, 0, None])
def test_a_completion_for_another_auction_retires_nothing_and_leaves_the_pending_one(other_id):
    """[RED] R3 (L1/L2): a completion that is not the pending auction's id (including nil)
    retires nothing; the real confirmation still works afterwards."""
    a = boot()
    _oil_board(a)
    _oil_press(a)

    fire_purchase_completed(a, other_id)

    assert count_of(a, OIL) == "3"
    fire_purchase_completed(a, 48809850)
    assert count_of(a, OIL) == "2"


def test_a_repeated_completion_for_one_auction_retires_one_unit_only():
    """[RED] R3 (L2): the same auction id confirmed twice retires once."""
    a = boot()
    _oil_board(a)
    _oil_press(a)
    assert count_of(a, OIL) == "3", "arrange: the press itself retires nothing (D2)"

    fire_purchase_completed(a, 48809850)
    fire_purchase_completed(a, 48809850)

    assert count_of(a, OIL) == "2"


def test_a_completion_with_no_pending_buyout_retires_nothing():
    """[GUARD] R3 (L2): nothing pressed, or pressed-for-nothing, then a completion: the
    board is untouched and nothing errors."""
    a = boot()
    _oil_board(a)
    fire_purchase_completed(a, 1234)
    assert count_of(a, OIL) == "3"

    answer_item(a, OIL, [{"auctionID": 5, "buyoutAmount": 200, "quantity": 3,
                          "timeLeft": 1}])
    fire_purchase_completed(a, 5)

    assert modern_bid_calls(a) == []
    assert count_of(a, OIL) == "3"
    restage(a)
    assert count_of(a, OIL) == "3"


def test_a_shown_error_drops_the_pending_buyout_and_a_late_completion_retires_nothing():
    """[RED] D2/R3 (L1/L2/L3): AUCTION_HOUSE_SHOW_ERROR drops the pending buyout; a
    completion for it afterwards retires nothing, and a restage still shows 3."""
    a = boot()
    _oil_board(a)
    _oil_press(a)

    fire_show_error(a, 10)
    fire_purchase_completed(a, 48809850)

    assert count_of(a, OIL) == "3"
    restage(a)
    assert count_of(a, OIL) == "3"


def test_each_of_two_pending_buyouts_is_retired_by_its_own_completion():
    """[RED] R3 (L2, rewritten from 'second PlaceBid replaces pending'): two PlaceBids
    are pending in call order by auction id; each completion retires its own id and only
    that one, whichever arrives first."""
    a = boot()
    _oil_board(a)
    _oil_press(a, auction_id=11)
    answer_item(a, OIL, [{"auctionID": 22, "buyoutAmount": 200, "quantity": 3,
                          "timeLeft": 1}], click=False)
    press(a)
    assert [c["auctionID"] for c in modern_bid_calls(a)] == [11, 22]

    fire_purchase_completed(a, 22)
    assert count_of(a, OIL) == "2"
    fire_purchase_completed(a, 11)
    assert count_of(a, OIL) == "1"
    fire_purchase_completed(a, 11)
    fire_purchase_completed(a, 22)
    assert count_of(a, OIL) == "1"


def test_a_shown_error_drops_the_oldest_of_two_pending_buyouts():
    """[RED] R3 (L2): SHOW_ERROR after two PlaceBids drops the FIRST (oldest); its late
    completion retires nothing, the second's still does."""
    a = boot()
    _oil_board(a)
    _oil_press(a, auction_id=11)
    answer_item(a, OIL, [{"auctionID": 22, "buyoutAmount": 200, "quantity": 3,
                          "timeLeft": 1}], click=False)
    press(a)

    fire_show_error(a, 10)
    fire_purchase_completed(a, 11)
    assert count_of(a, OIL) == "3"
    fire_purchase_completed(a, 22)

    assert count_of(a, OIL) == "2"


def test_closing_the_auction_house_forgets_pending_buyouts_and_the_row_reappears():
    """[RED] R3 / Consequences (L1/L2): an unconfirmed buyout leaves the row whole; a
    completion landing after AUCTION_HOUSE_CLOSED retires nothing; the reopened board
    shows all 3 and the row can be searched again."""
    a = boot()
    _oil_board(a)
    _oil_press(a)
    assert count_of(a, OIL) == "3", "arrange: the press itself retires nothing (D2)"

    a.fire("AUCTION_HOUSE_CLOSED")
    fire_purchase_completed(a, 48809850)
    a.fire("AUCTION_HOUSE_SHOW")

    assert count_of(a, OIL) == "3"
    before = len(search_query_calls(a))
    click_row(a, row_of(a, OIL))
    assert len(search_query_calls(a)) == before + 1
