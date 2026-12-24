"""The sum of the Total profit column, above it on the mini tabs' row (#15).

It is a number with no label: the sum of `totalProfit` over the rows of the list that is showing,
right-aligned over that list's Total profit column. The column is the last one on Flips and the
one before Gold short on Can't afford. With no rows nothing shows.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings, restage
from tests.addons.market.auction_flipper.auctionflipper_sort import (
    CANT,
    CANT_A,
    FLIPS,
    FLIPS_A,
    IRON,
    LINK,
    MOSS,
    TOTAL,
    VENDOR,
    board,
    click_header,
    key,
    order,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import rescan
from tests.auctionflipper_mock import (
    click_row,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    stage_container_free_slots,
)
from tests.auctionflipper_tab import (
    click_mini_tab,
    frame_points,
    list_entries,
    money_string,
    tab_fontstring_justify_h,
    tab_fontstring_text,
)
from tests.ironledger_market_mock import stage_item_info

FIELD = "totalProfitText"
FLIPS_HEADER = "AuctionFlipperFlipsList.HeaderContainer"
CANT_HEADER = "AuctionFlipperCantAffordList.HeaderContainer"
PADDING, MONEY_WIDTH = 10, 120


def _shown(a):
    return tab_fontstring_text(a, FIELD)


def _column_sum(a, which):
    return sum(e["totalProfit"] for e in list_entries(a, which))


def test_flips_shows_the_sum_of_its_total_profit_column_and_nothing_else():
    a = board()
    assert _column_sum(a, FLIPS) == 900 + 600 + 870
    assert _shown(a) == money_string(2370)


def test_cant_afford_shows_its_own_sum_and_flips_its_own_again():
    a = board()
    click_mini_tab(a, CANT)
    assert _shown(a) == money_string(1200 + 900 + 400)
    click_mini_tab(a, FLIPS)
    assert _shown(a) == money_string(2370)


def test_it_stands_right_aligned_over_the_showing_lists_total_profit_column():
    a = board()
    assert tab_fontstring_justify_h(a, FIELD) == "RIGHT"
    before = frame_points(a, f"tab.{FIELD}")
    assert [(p["point"], p["rel"], p["relPoint"], p["x"]) for p in before] == [
        ("BOTTOMRIGHT", FLIPS_HEADER, "TOPRIGHT", -PADDING)]
    assert before[0]["y"] > 0, "on the mini tabs' row, above the list"
    click_mini_tab(a, CANT)
    assert [(p["point"], p["rel"], p["relPoint"], p["x"]) for p in frame_points(a, f"tab.{FIELD}")] == [
        ("BOTTOMRIGHT", CANT_HEADER, "TOPRIGHT", -PADDING - MONEY_WIDTH)]
    click_mini_tab(a, FLIPS)
    assert frame_points(a, f"tab.{FIELD}") == before


def test_a_list_with_no_rows_shows_no_number():
    a = board(FLIPS_A)
    click_mini_tab(a, CANT)
    assert not _shown(a)
    b = board(CANT_A)
    assert not _shown(b)
    click_mini_tab(b, CANT)
    assert _shown(b) == money_string(2500)


def test_sorting_leaves_it_and_a_newer_scan_updates_it():
    a = board()
    click_header(a, FLIPS, TOTAL)
    assert _shown(a) == money_string(2370)
    restage(a)
    assert _shown(a) == money_string(2370)
    rescan(a, [(LINK[IRON], 1, 100)], vendor=VENDOR)
    assert _shown(a) == money_string(900)


def test_it_follows_a_purchase_as_the_column_does():
    a = board()
    a.set_money(200)
    stage_item_info(a, MOSS, stack_count=1000)
    stage_container_free_slots(a, 0, 50)
    click_row(a, order(a).index(key(MOSS)) + 1)
    answer_with_own_listings(a, MOSS)
    click_row(a, order(a).index(key(MOSS)) + 1)
    fire_commodity_price_updated(a, 40, 200)
    a.g.AuctionFlipper.Execute()
    fire_commodity_purchase_succeeded(a)
    left = _column_sum(a, FLIPS)
    assert left < 2370, "arrange: the purchase landed"
    assert _shown(a) == money_string(left)
