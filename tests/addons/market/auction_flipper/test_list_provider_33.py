"""Issue #33: opening the auction house raised "Data provider not set" three times, once for each
Vendor Flips list.

The client runs a list's OnShow (Blizzard_AuctionHouseItemList.lua:233-236: Init, the layout, a
refresh) inside CreateFrame when the new list is drawn at once, and the refresh raises when the list
has no data provider yet (line 338). The flipper built its lists under a tab that was shown, inside
the shown auction house, and set each provider only after CreateFrame returned.
`tests/auctionflipper_tab.py` models both client behaviours.
"""
from __future__ import annotations

from tests.auctionflipper_tab import (
    close_ah,
    libahtab_tab_count,
    list_frames,
    select_flipper_tab,
    show_ah,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import GORILLA, MONKEY, boot_board

BOARD = [(GORILLA, 1, 80), (MONKEY, 1, 90)]


def test_opening_the_auction_house_raises_no_lua_error():
    """Each list is built before it can be drawn, so its first refresh has a provider."""
    a = boot_board(BOARD)
    show_ah(a)
    lists = list_frames(a)
    assert set(lists) == {"flips", "cant_afford", "auctions"}


def test_each_list_refreshes_with_its_provider_once_the_tab_is_shown():
    """Selecting the tab draws the lists; each has its provider set."""
    a = boot_board(BOARD)
    show_ah(a)
    select_flipper_tab(a)
    for name, f in list_frames(a).items():
        assert f.getNumEntries is not None, name


def test_the_tab_is_made_on_the_first_auction_house_show_37():
    """Issue #37: with the tab hidden, no list ran its Init inside CreateFrame, and walking a
    list's rows before Init errors in the client, so buildTab stopped before LibAHTab made the tab.
    """
    a = boot_board(BOARD)
    show_ah(a)
    assert libahtab_tab_count(a) == 1
    close_ah(a)
    show_ah(a)
    assert libahtab_tab_count(a) == 1
