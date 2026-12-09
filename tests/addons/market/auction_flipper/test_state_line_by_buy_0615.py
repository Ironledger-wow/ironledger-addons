"""ADR 0615 D5 (amended 2026-12-04) -- the Vendor Flips tab's state line reads right-aligned
against the Buy button. RED phase (`red-phase`, ADR 0139).

On Flips the state line is justified RIGHT with its RIGHT anchored to Buy's LEFT. On Can't afford
(Buy hidden, ADR 0617 D5) it stays justified RIGHT and its RIGHT is the tab's RIGHT. Back on Flips
it is at Buy's LEFT again. The text itself is unchanged.

[RED] fails because the line is still justified LEFT; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

from tests.auctionflipper_mock import state_line_text
from tests.addons.market.auction_flipper.auctionflipper_sort import CANT, FLIPS, board
from tests.auctionflipper_tab import (
    click_mini_tab,
    frame_points,
    frame_shown,
    tab_fontstring_justify_h,
)

TAB = "AuctionFlipperTab"
BUY = "AuctionFlipperBuyButton"
STATE = "tab.stateText"


def _right(a):
    return [p for p in frame_points(a, STATE) if p["point"] == "RIGHT"]


def test_on_flips_the_state_line_is_right_justified_and_its_right_is_on_buys_left():
    """[RED] D5: JustifyH RIGHT, one RIGHT anchor on Buy's LEFT, with the gap it already has
    (left of Buy, never overlapping it)."""
    a = board()
    assert frame_shown(a, BUY) is True
    assert tab_fontstring_justify_h(a, "stateText") == "RIGHT"
    right = _right(a)
    assert [(p["rel"], p["relPoint"]) for p in right] == [(BUY, "LEFT")]
    assert right[0]["x"] <= 0 and right[0]["y"] == 0


def test_on_cant_afford_the_state_line_stays_right_justified_and_reaches_the_tabs_right():
    """[RED] D5/0617 D5: Buy is hidden; the line stays RIGHT justified, its RIGHT on the tab's RIGHT."""
    a = board()
    click_mini_tab(a, CANT)
    assert frame_shown(a, BUY) is False
    assert tab_fontstring_justify_h(a, "stateText") == "RIGHT"
    assert [(p["rel"], p["relPoint"]) for p in _right(a)] == [(TAB, "RIGHT")]


def test_back_on_flips_the_state_lines_right_is_on_buys_left_again():
    """[GUARD] D5: the round trip restores the anchor, gap included."""
    a = board()
    before = _right(a)
    click_mini_tab(a, CANT)
    click_mini_tab(a, FLIPS)
    assert [(p["rel"], p["relPoint"]) for p in _right(a)] == [(BUY, "LEFT")]
    assert _right(a) == before


def test_the_state_text_is_unchanged():
    """[GUARD] D5: only the alignment moves; a fresh board still says what it said."""
    a = board()
    assert state_line_text(a) == "Click a row to search the auction house for it."
