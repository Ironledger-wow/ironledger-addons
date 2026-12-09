"""ADR 0323 R13 -- "The columns are a fixed grid, and the selected row shows its
state" (operator, 2026-10-10), as it stands on the auction house tab (ADR 0613): price and
profit are separate column texts, and the current row is marked by Blizzard's list
highlight (the tab has no tint texture of its own), on exactly one row.
"""
from __future__ import annotations


from tests.addons.market.auction_flipper.auctionflipper_board import click_to_quote
from tests.auctionflipper_mock import (
    row_highlighted,
    candidates,
    click_row,
    fire_commodity_price_updated,
    fire_item_search_results_updated,
    row_of,
    row_price_text,
    row_profit_text,
    stage_container_free_slots,
    stage_item_key_info,
    stage_item_search_results,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

ITEM = 20744              # Minor Wizard Oil -- R12's own fixture item, reused here
ITEM_NAME = "Minor Wizard Oil"
ITEM_A = 2976              # Hunting Gloves, a non-commodity item
ITEM_B = 2977
COMMODITY = 2589           # Linen Cloth
OIL = 20744

def _stage_one(a, item_id=ITEM, name=ITEM_NAME, vendor_price=500, buyout=200, count=1):
    item_link = link(item_id, name)
    stage_item_info(a, item_link, name=name, sell_price=vendor_price)
    rows = [replicate_row(item_id, item_link=item_link, count=1, buyout=buyout)
            for _ in range(count)]
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _stage_candidates(a, specs):
    """`specs`: `(item_id, name, vendor_price, scan_buyout, scan_count)`."""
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


# ── 1-5: the fixed column grid ───────────────────────────────────────────────────

def test_price_and_profit_text_render_the_staged_rows_values():
    """[RED] R13: "Price and profit are separate texts." Same numbers as the now-
    superseded R12 design-pin test
    (`tests/addons/market/auction_flipper/test_column_headers.py::test_price_and_profit_render_through_the_existing_row_info_text`,
    rewritten alongside this file): vendor 500, buyout 200 -> cheapest per-unit
    price "2s 0c", per-unit margin "+3s 0c"."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one(a, vendor_price=500, buyout=200, count=1)
    row = row_of(a, ITEM)

    price_text = row_price_text(a, row)
    profit_text = row_profit_text(a, row)
    assert price_text is not None, "row.priceText does not exist yet"
    assert "2s 0c" in price_text
    assert profit_text is not None, "row.profitText does not exist yet"
    assert "+3s 0c" in profit_text


# ── the selection mark ────────────────────────────────────────────────────────────

def test_guard_no_row_is_marked_before_any_click():
    """[GUARD] R13: "No other row is tinted" implies no row is marked at all before any
    click."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM_A, "Hunting Gloves", 700, 600, 1),
        (ITEM_B, "Other Gloves", 700, 600, 1),
    ])

    assert row_highlighted(a, row_of(a, ITEM_A)) is False
    assert row_highlighted(a, row_of(a, ITEM_B)) is False


def test_commodity_quote_that_lands_unprofitable_leaves_no_row_to_mark():
    """[RED] R13, REWRITTEN for ADR 0456 D1: "red when ... an unprofitable quote" is
    retired along with the held unprofitable quote. The quote is cancelled and the row
    removed when it lands."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    stage_item_key_info(a, COMMODITY, True)
    _stage_candidate(a, COMMODITY, "Linen Cloth", 60, scan_buyout=215, scan_count=5)
    _bag_ample(a, COMMODITY)
    click_to_quote(a, COMMODITY)   # search, answer, click: the quote is awaited (ADR 0621 D1)

    fire_commodity_price_updated(a, 70, 350)   # 350 > vendor(60)*5=300 -> unprofitable

    assert all(c.get("itemId") != COMMODITY for c in candidates(a))


def test_clicking_a_different_row_moves_the_tint_to_it():
    """[RED] R13's own "No other row is tinted", exercised across a retarget:
    clicking a DIFFERENT row moves the mark to it and clears the old one. ADR 0613: the
    tab has no tint; Blizzard's list highlight marks the current row."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM_A, "Hunting Gloves", 700, 600, 1),
        (ITEM_B, "Other Gloves", 700, 600, 1),
    ])
    _bag_ample(a, ITEM_A)
    _bag_ample(a, ITEM_B)
    a.g.MOCK_SET_MONEY(0)   # drop AFTER staging

    click_row(a, row_of(a, ITEM_A))
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 1, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)
    # A's own search has LANDED (unaffordable, money=0) -- not in flight, so a click
    # on a different row is free to retarget rather than being refused as "already
    # searching" (ADR 0322 R4).

    click_row(a, row_of(a, ITEM_B))   # a DIFFERENT row -- retargets

    assert row_highlighted(a, row_of(a, ITEM_A)) is False, "the old row must lose its mark"
    assert row_highlighted(a, row_of(a, ITEM_B)) is True


def test_a_restage_clears_the_tint():
    """[RED] ADR 0323 R8/R13: "a restage clears any pending click outcome ... the
    next paint reflects the fresh scan" -- the current-row mark is one such outcome (ADR
    0613: Blizzard's list highlight stands in for the tint)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)
    _bag_ample(a, ITEM_A)
    click_row(a, row_of(a, ITEM_A))
    stage_item_search_results(a, ITEM_A, [
        {"auctionID": 1, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, ITEM_A)
    assert row_highlighted(a, row_of(a, ITEM_A)) is True

    _stage_candidate(a, ITEM_A, "Hunting Gloves", 700, scan_buyout=600)   # a fresh scan

    assert row_highlighted(a, row_of(a, ITEM_A)) is False, "a restage must clear the mark"
