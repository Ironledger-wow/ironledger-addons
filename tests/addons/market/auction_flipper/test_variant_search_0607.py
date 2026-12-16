"""ADR 0607 D5/D6 (search side) -- RED phase (`red-phase`, ADR 0139): a click searches the row's
own four-field item key, an answer is read only when its key equals the row's in all four
fields, and the selection, the "same row already current" test, the queued click, the
in-flight search and its ten-second deadline are all keyed by the row key, not the item id.

Today the row search is `MakeItemKey(itemId)` (level 0 under the faithful mock, a key no
listing carries) and the board has no variant rows, so every [RED] fails on a missing row key
(the board holds one merged row), on the search key's `itemLevel`/`itemSuffix`, or on an
answer for another key being read. [GUARD] passes today and must stay green.

Board used throughout: Gorilla (`3196:18:14303`, one listing at 80c) and Monkey
(`3196:18:14302`, one listing at 90c, an INVENTED variant), vendor 500c, so Gorilla sorts
first (420c against 410c).
"""
from __future__ import annotations

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings
from tests.auctionflipper_mock import (
    resolve_browse,
    buy_button_enabled,
    candidates,
    click_row,
    commodity_start_calls,
    fire_item_search_results_updated,
    modern_bid_calls,
    search_query_calls,
    selected_index,
    set_throttle_ready,
    stage_item_key_info,
    stage_item_search_results,
    state_line_text,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    LEGGINGS,
    LEGGINGS_LINK,
    LEVELS,
    LINEN,
    G_KEY,
    M_KEY,
    MONKEY,
    NOT_READY,
    SEARCHING,
    SWORD,
    TIMEOUT,
    WAITING,
    boot_variants,
    stage_scan,
    answer,
    auction,
    boot_board,
    click,
    index_of,
    item_key,
    keys,
    press,
)
from tests.ironledger_market_mock import forever_link

GOR = item_key(SWORD, 18, 14303)
MON = item_key(SWORD, 18, 14302)
TWO = [(GORILLA, 1, 80), (MONKEY, 1, 90)]


def _board():
    return boot_board(TWO)


def _no_bid(a):
    press(a)
    assert modern_bid_calls(a) == []


# ── the search sends the row's own key ───────────────────────────────────────────────

def test_click_sends_the_rows_own_four_field_key():
    """[RED] D5: a click on the Gorilla row searches `(3196, 18, 14303, 0)` with `{}` sorts and
    `false`; a click on the plain leggings row searches `(2865, 21, 0, 0)`."""
    a = _board()

    click(a, G_KEY)

    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["itemKey"] == GOR
    assert calls[0]["sorts"] == {}
    assert calls[0]["separateOwnerItems"] is False

    b = boot_board([(LEGGINGS_LINK, 1, 100)])
    click(b, "2865:21:0")
    assert [c["itemKey"] for c in search_query_calls(b)] == [item_key(LEGGINGS, 21, 0)]


def test_matching_key_answer_arms_and_second_click_buys_that_auction():
    """[RED] D5: the answer for the row's own key arms the row, and a second click on the
    current row buys the auction that answer listed."""
    a = _board()
    click(a, G_KEY)

    answer(a, GOR, [auction(7001, 80)])
    assert buy_button_enabled(a) is True
    click(a, G_KEY)

    assert modern_bid_calls(a) == [{"auctionID": 7001, "amount": 80}]


@pytest.mark.parametrize("payload", [
    item_key(SWORD, 19, 14303),
    item_key(SWORD, 18, 14302),
    item_key(SWORD, 18, 14303, 1),
    item_key(3197, 18, 14303),
], ids=["itemLevel", "itemSuffix", "battlePetSpeciesID", "itemID"])
def test_every_single_field_mismatch_of_the_key_is_ignored(payload):
    """[RED] D5: an answer whose key differs from the row's in ANY one of the four fields is
    ignored: the search stays in flight and nothing can be bought."""
    a = _board()
    click(a, G_KEY)
    stage_item_search_results(a, SWORD, [auction(7001, 80)], item_level=18, suffix=14303)

    fire_item_search_results_updated(a, payload)

    assert state_line_text(a) == SEARCHING
    assert buy_button_enabled(a) is False
    _no_bid(a)


def test_an_answer_naming_another_key_is_ignored_until_the_rows_own_arrives():
    """[RED] D5: the sibling variant's answer does not answer the Gorilla search; the
    Gorilla's own answer does, and the press buys its auction, never the sibling's."""
    a = _board()
    click(a, G_KEY)
    stage_item_search_results(a, SWORD, [auction(1001, 90)], item_level=18, suffix=14302)

    answer(a, MON, [auction(1001, 90)], stage=False)

    assert state_line_text(a) == SEARCHING
    assert buy_button_enabled(a) is False
    _no_bid(a)

    answer(a, GOR, [auction(1002, 80)])
    assert buy_button_enabled(a) is True
    press(a)
    assert modern_bid_calls(a) == [{"auctionID": 1002, "amount": 80}]


# ── a sibling variant is a different row ─────────────────────────────────────────────

def test_clicking_the_sibling_variant_of_the_current_row_searches_instead_of_buying():
    """[RED] D6: with the Gorilla armed, a click on the Monkey row is a different row: it
    searches the Monkey key and buys nothing. Control: a click on the armed Gorilla row buys."""
    a = _board()
    click(a, G_KEY)
    answer(a, GOR, [auction(1002, 80)])
    assert buy_button_enabled(a) is True

    click(a, M_KEY)

    assert modern_bid_calls(a) == []
    assert [c["itemKey"] for c in search_query_calls(a)] == [GOR, MON]
    assert selected_index(a) == index_of(a, M_KEY)
    assert state_line_text(a) == SEARCHING

    b = _board()
    click(b, G_KEY)
    answer(b, GOR, [auction(1002, 80)])
    click(b, G_KEY)
    assert modern_bid_calls(b) == [{"auctionID": 1002, "amount": 80}]


def test_click_on_sibling_while_search_in_flight_replaces_it():
    """[RED] D6 (ADR 0613: the newest click wins): a click on the sibling while the Gorilla
    search is in flight is not refused; the Monkey is searched in its turn and is the line's
    subject (no not-ready line)."""
    a = _board()
    click(a, G_KEY)

    click(a, M_KEY)

    assert [c["itemKey"] for c in search_query_calls(a)] == [GOR, MON]
    assert state_line_text(a) == SEARCHING


def test_deadline_belongs_to_the_row_key_not_the_item():
    """[RED] D6/0477, AMENDED by ADR 0007 D1: the Gorilla search drops at exactly 13 seconds (a
    resend at 3); the Monkey search sent after it has its own fresh deadlines, and the dropped
    search's timer does not fire early."""
    a = _board()
    click(a, G_KEY)
    a.advance(3)
    a.advance(9.9)
    assert state_line_text(a) != TIMEOUT
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT
    assert selected_index(a) is None
    assert buy_button_enabled(a) is False

    click(a, M_KEY)
    assert [c["itemKey"] for c in search_query_calls(a)] == [GOR, GOR, MON]
    a.advance(3)
    a.advance(9)
    assert state_line_text(a) != TIMEOUT
    a.advance(1)
    assert state_line_text(a) == TIMEOUT


def test_late_answer_for_the_dropped_row_is_ignored_after_sibling_click():
    """[RED] D5/D6: after the Gorilla search is dropped and the Monkey is in flight, the
    Gorilla's late answer changes nothing and buys nothing."""
    a = _board()
    click(a, G_KEY)
    a.advance(10)
    click(a, M_KEY)

    answer(a, GOR, [auction(1002, 80)])

    assert state_line_text(a) == SEARCHING
    _no_bid(a)


def test_queued_click_holds_the_row_key_and_a_sibling_click_replaces_it():
    """[RED] D6/0322 R8: with the throttle busy, a click queues its row; a click on the
    sibling replaces it; the next ready event sends exactly one search, for the Monkey key."""
    a = _board()
    set_throttle_ready(a, False)

    click(a, G_KEY)
    click(a, M_KEY)

    assert search_query_calls(a) == []
    assert state_line_text(a) == WAITING

    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    resolve_browse(a, MON)    # ADR 0613 D4: the queued request is the browse
    assert [c["itemKey"] for c in search_query_calls(a)] == [MON]
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert [c["itemKey"] for c in search_query_calls(a)] == [MON]


def test_double_fired_answer_for_the_row_buys_once():
    """[RED] D5: the answer event delivered twice for the row's key arms one purchase, and
    one press places one bid."""
    a = _board()
    click(a, G_KEY)
    answer(a, GOR, [auction(1002, 80)])
    answer(a, GOR, [auction(1002, 80)], stage=False)

    press(a)

    assert modern_bid_calls(a) == [{"auctionID": 1002, "amount": 80}]


def test_no_profitable_answer_removes_only_that_variant_row():
    """[RED] D6: the Gorilla search's only live auction asks 900c against a 500c vendor
    price: the Gorilla row leaves the board and the Monkey row stays."""
    a = _board()
    click(a, G_KEY)

    answer(a, GOR, [auction(1003, 900)])

    assert keys(a) == [M_KEY]
    assert state_line_text(a) == "Edged Bastard Sword of the Gorilla no longer available."


def test_commodity_rows_stay_keyed_by_item_id_and_search_and_buy_from_the_item_id():
    """[RED] D6, AMENDED by ADR 0621 D1: a known commodity's click sends its commodity search
    from the item id (no browse), and its quote, started after the live answer, is for the item
    id, on a board that also holds a variant row."""
    a = _board_with_commodity()

    click_commodity(a)

    assert [c["itemKey"]["itemID"] for c in search_query_calls(a)] == [LINEN]
    assert commodity_start_calls(a) == []
    answer_with_own_listings(a, LINEN)
    click_commodity(a)
    assert commodity_start_calls(a) == [{"itemID": LINEN, "quantity": 5, "unitPrice": 43}]


def _board_with_commodity():
    linen = forever_link(LINEN, "Linen Cloth")
    a = boot_variants()
    stage_item_key_info(a, LINEN, True)       # a KNOWN commodity, staged before the scan
    stage_scan(a, [(linen, 5, 215), (GORILLA, 1, 80)], vendor={LINEN: 60, SWORD: 500},
               levels=LEVELS)
    assert any(c["itemId"] == LINEN for c in candidates(a)), "arrange: the commodity boards"
    return a


def click_commodity(a):
    row = [c["itemId"] for c in candidates(a)].index(LINEN) + 1
    click_row(a, row)
