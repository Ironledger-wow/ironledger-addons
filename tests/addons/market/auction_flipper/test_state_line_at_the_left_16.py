"""Ironledger ADR 0615 D5 (amended 2026-12-22, #16): the Vendor Flips tab's state line stands at the
left, below the left pane's list and above the auction house's money amount.

On Flips it ends where the left list does, at the tab's centre, so it never runs under the right
pane or Buy. On Can't afford (one list across the tab, ADR 0617 D5) it reaches the tab's right edge.
Longer text wraps, and grows upwards: both of its anchors are on the tab's bottom, it has no fixed
height, and the lists stand on its top.
"""
from __future__ import annotations

import pytest

from tests.auctionflipper_mock import state_line_text
from tests.addons.market.auction_flipper.auctionflipper_sort import CANT, FLIPS, board
from tests.auctionflipper_tab import (
    click_mini_tab,
    frame_points,
    frame_size_calls,
    tab_fontstring_justify_h,
)

TAB = "AuctionFlipperTab"
STATE = "tab.stateText"
LISTS = {FLIPS: "AuctionFlipperFlipsList", CANT: "AuctionFlipperCantAffordList"}


def _anchors(a, name=STATE):
    return {p["point"]: (p["rel"], p["relPoint"], p["y"]) for p in frame_points(a, name)}


def _on(which):
    a = board()
    if which != FLIPS:
        click_mini_tab(a, which)
    return a


@pytest.mark.parametrize("which, right", [(FLIPS, "BOTTOM"), (CANT, "BOTTOMRIGHT")])
def test_the_state_line_is_left_aligned_under_the_showing_list_and_as_wide(which, right):
    a = _on(which)
    assert tab_fontstring_justify_h(a, "stateText") == "LEFT"
    assert _anchors(a) == {"BOTTOMLEFT": (TAB, "BOTTOMLEFT", 0), "BOTTOMRIGHT": (TAB, right, 0)}


@pytest.mark.parametrize("which", [FLIPS, CANT])
def test_longer_text_grows_upwards_and_the_list_gives_it_room(which):
    a = _on(which)
    assert frame_size_calls(a, STATE)["height"] == []
    assert _anchors(a, LISTS[which])["BOTTOMLEFT"][:2] == (STATE, "TOPLEFT")


def test_back_on_flips_the_state_line_ends_at_the_tabs_centre_again():
    a = board()
    before = frame_points(a, STATE)
    click_mini_tab(a, CANT)
    click_mini_tab(a, FLIPS)
    assert frame_points(a, STATE) == before


def test_the_state_text_is_unchanged():
    assert state_line_text(board()) == "Click a row to search the auction house for it."
