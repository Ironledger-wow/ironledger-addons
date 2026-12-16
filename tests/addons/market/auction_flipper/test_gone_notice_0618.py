"""ADR 0618 -- "A flip a click finds gone says so by name". RED phase (`red-phase`, ADR 0139),
authoring the orchestrator's binding plan against `addons/Ironledger_Market/Features/AuctionFlipper.lua`,
modern arm (Forever), driven through the real addon under the mock client.

What is missing today: a click whose live answer removes its row leaves the state line to the
generic answer-state text ("No profitable listing is up now." / "No profitable units are listed
now."), which names no item; after a browse that never finds the row, the pane reads the same
leftover lines. Every [RED] fails on an assertion about that text (or the buy button), never on a
harness error. [GUARD] tests pass today and must stay green (0323 R8 unaffordable keeps its row,
0456 D1's quote notice keeps its text, the no-answer line outranks).

The notice is "<plain name> no longer available." for each of the three removal paths: a full
browse that never lists the row's key, an item search with no profitable auction, and a commodity
search with no profitable tier. The Gorilla sword's board name is the quality-coloured
"... (18)" while its plain name carries neither, so the exact text proves both are stripped.
"""
from __future__ import annotations

import re

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import (
    answer_commodity,
    bags,
    boot,
    ids,
    press,
    stage_board,
)
from tests.auctionflipper_mock import (
    buy_button_enabled,
    buy_button_label,
    click_line,
    click_row,
    commodity_cancel_call_count,
    fire_commodity_price_updated as _fire_price,
    state_line_text,
)
from tests.auctionflipper_tab import (
    fire_browse_results_updated,
    list_entries,
    list_state,
    set_money,
    show_ah,
    close_ah,
    stage_browse_results,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    G_KEY,
    GORILLA,
    GORILLA_NAME,
    GORILLA_SUFFIX,
    M_KEY,
    MONKEY,
    SEARCHING,
    SWORD,
    TIMEOUT,
    answer,
    auction,
    boot_board,
    item_key,
    keys,
    rescan,
)

BOARD = [(GORILLA, 1, 80), (MONKEY, 1, 90)]
GOR = item_key(SWORD, 18, GORILLA_SUFFIX)
GONE = f"{GORILLA_NAME} no longer available."
LINEN = 2589
LINEN_GONE = "Linen Cloth no longer available."


def _sword_board(**kw):
    """The Gorilla and Monkey rows on the shown Forever board; the Gorilla's name is coloured
    with quality 3 and carries its item level in the list."""
    a = boot_board(BOARD, quality={SWORD: 3}, kinds={SWORD: False}, **kw)
    show_ah(a)
    return a


def _gone_by_browse(a):
    """Click row 1 (no browse answer yet), then the browse comes back full without its key."""
    click_line(a, 1)
    stage_browse_results(a, [], full=True)
    fire_browse_results_updated(a)


def _gone_by_item_search(a):
    click_row(a, 1)
    answer(a, GOR, [auction(1, 600)])  # vendor 500: unprofitable


def _linen_board():
    a = boot()
    stage_board(a, [(LINEN, "Linen Cloth", 100, [(5, 200)]),
                    (3001, "Filler High", 200, [(1, 100)])])
    show_ah(a)
    return a


def _gone_by_commodity(a):
    bags(a, LINEN)
    answer_commodity(a, LINEN, [{"unitPrice": 150, "quantity": 50, "timeLeftSeconds": 1000}])


def _pane(a):
    st = list_state(a, "auctions")
    assert st is not None, "the auctions list was not created"
    return st


def _assert_notice(a, text):
    assert state_line_text(a) == text
    assert state_line_text(a) != SEARCHING
    assert _pane(a)["text"] == text
    assert list_entries(a, "auctions") == []
    assert buy_button_enabled(a) is False
    assert buy_button_label(a) == "Buy"


# ── D1: the three removal paths ───────────────────────────────────────────────────────────

def test_a_browse_that_never_finds_the_row_says_the_item_is_no_longer_available():
    """[RED] D1: the full browse lacks the row's key: row gone, the state line and the pane read
    the plain name (no level, no colour) and the sentence; Buy is disabled."""
    a = _sword_board()
    _gone_by_browse(a)
    assert keys(a) == [M_KEY]
    _assert_notice(a, GONE)


def test_an_item_search_with_no_profitable_auction_says_the_item_is_no_longer_available():
    """[RED] D1: the live auction asks 600 against vendor 500: the row leaves and the notice
    names it."""
    a = _sword_board()
    _gone_by_item_search(a)
    assert keys(a) == [M_KEY]
    _assert_notice(a, GONE)


def test_a_commodity_search_with_no_profitable_tier_says_the_item_is_no_longer_available():
    """[RED] D1: every live tier is at 150 against vendor 100: the row leaves and the notice names
    it."""
    a = _linen_board()
    _gone_by_commodity(a)
    assert LINEN not in ids(a)
    _assert_notice(a, LINEN_GONE)


# ── D2: how long it holds ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["browse", "item"])
def test_the_notice_holds_through_a_repaint_and_a_gold_change(path):
    """[RED] D2: a window repaint and a change of gold leave the notice as it was."""
    a = _sword_board()
    (_gone_by_browse if path == "browse" else _gone_by_item_search)(a)
    assert state_line_text(a) == GONE
    set_money(a, 12_345)
    a.fire("PLAYER_MONEY")
    a.fire("BAG_UPDATE")
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    _assert_notice(a, GONE)


def test_clicking_another_row_clears_the_notice():
    """[RED] D2: the next click (any row) replaces the notice with its own searching line."""
    a = _sword_board()
    _gone_by_browse(a)
    assert state_line_text(a) == GONE
    click_line(a, 1)  # the Monkey row, now first
    assert state_line_text(a) == SEARCHING
    assert "no longer available" not in _pane(a)["text"]


def test_a_rescan_clears_the_notice():
    """[RED] D2: the next restage clears it."""
    a = _sword_board()
    _gone_by_item_search(a)
    assert state_line_text(a) == GONE
    rescan(a, BOARD)
    assert "no longer available" not in state_line_text(a)
    assert "no longer available" not in _pane(a)["text"]


def test_closing_and_reopening_the_auction_house_clears_the_notice():
    """[RED] D2: a close and show restages the window; the notice does not survive."""
    a = _sword_board()
    _gone_by_browse(a)
    assert state_line_text(a) == GONE
    close_ah(a)
    show_ah(a)
    assert "no longer available" not in state_line_text(a)
    assert "no longer available" not in _pane(a)["text"]


def test_a_no_answer_line_from_the_next_click_outranks_the_notice():
    """[GUARD-after-notice] D2: the notice yields to the no-answer line above it. Arranged
    through the notice first, so it is red until the notice exists."""
    a = _sword_board()
    _gone_by_browse(a)
    assert state_line_text(a) == GONE
    click_line(a, 1)
    a.advance(3)     # ADR 0007 D1: the resend, then its 10 s
    a.advance(10)
    assert state_line_text(a) == TIMEOUT
    assert _pane(a)["text"] == TIMEOUT


# ── D3: unchanged ─────────────────────────────────────────────────────────────────────────

def test_guard_an_item_answer_whose_only_failure_is_gold_keeps_the_row_without_the_notice():
    """[GUARD] D3/0323 R8: the board was staged with money; by the answer gold is 10 against an
    80c auction: the row stays and the existing text reads, no notice."""
    a = _sword_board()
    click_row(a, 1)
    set_money(a, 10)
    answer(a, GOR, [auction(1, 80)])
    assert G_KEY in keys(a)
    assert state_line_text(a) == "No profitable listing is up now."
    assert "no longer available" not in state_line_text(a)


def test_guard_an_unprofitable_quote_keeps_the_removed_quote_text():
    """[GUARD] D3/0456 D1: the quote's own notice is unchanged."""
    a = boot()
    stage_board(a, [(LINEN, "Linen Cloth", 60, [(1, 1)]),
                    (2600, "Other Item", 60, [(1, 1)])])
    bags(a, LINEN)
    answer_commodity(a, LINEN, [{"unitPrice": 43, "quantity": 5, "timeLeftSeconds": 1000}])
    press(a)
    _fire_price(a, 70, 350)
    assert state_line_text(a) == "Linen Cloth: quote 5 for 3s 50c, no longer profitable. Removed."
    assert commodity_cancel_call_count(a) == 1


def test_the_notice_text_has_no_em_dash_and_no_adr_reference():
    """[RED] D1 copy standard: the exact text read from the state line carries neither."""
    a = _sword_board()
    _gone_by_browse(a)
    text = state_line_text(a)
    assert text == GONE
    assert "—" not in text and not re.search(r"ADR\s*\d", text)
