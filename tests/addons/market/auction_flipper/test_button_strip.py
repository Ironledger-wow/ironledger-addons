"""ADR 0453 -- "The Vendor Flips buttons sit above the list". The window geometry this ADR
pinned belonged to the standalone window the flipper no longer builds (ADR 0613); what remains
is that the Buy and Scan buttons still fire their actions.
"""
from __future__ import annotations


from tests.auctionflipper_mock import (
    click_row,
    commodity_start_calls,
    fire_commodity_search_results_updated,
    row_of,
    scan_age_text,
    stage_commodity_search_results,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    open_ah_idle,
    replicate_call_count,
)
from tests.addons.market.auction_flipper.test_modern_buy import _bag_ample, _stage_candidate

ITEM = 2589   # Linen Cloth, the measured commodity
AGING = "|cffffd100"


def test_buttons_still_fire_their_actions_after_the_move():
    """[GUARD] moving the buttons does not unwire them. Arrangements lifted from
    test_ironledger_market_screen_actions.py (Buy) and test_ironledger_market_scan_progress.py
    (Scan)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM, vendor_price=60)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))
    stage_commodity_search_results(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)
    buy = a.g.MOCK_FRAME_BY_NAME("AuctionFlipperBuyButton")
    assert buy is not None
    buy.Click(buy)
    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]

    b = boot_ironledger_market(client="forever", with_flipper=True)
    open_ah_idle(b)
    scan = b.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")
    assert scan is not None
    before = replicate_call_count(b)
    scan.Click(scan)
    assert replicate_call_count(b) == before + 1
    assert scan_age_text(b) == f"{AGING}Scanning, 0s|r"


