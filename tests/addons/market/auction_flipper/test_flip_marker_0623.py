"""ADR 0623 D1 -- the Vendor Flipper raises a flip marker around its own purchase calls, Ironledger_Market
(Lua addon) side (red phase, ADR 0139).

`addons/Ironledger_Market/Features/AuctionFlipper.lua` sets the global `Ironledger_Market.flipPurchase = true`
immediately before each `C_AuctionHouse.PlaceBid`, `StartCommoditiesPurchase` and
`ConfirmCommoditiesPurchase` it makes, calls under `pcall`, sets `Ironledger_Market.flipPurchase = nil`
straight after and re-raises a raised error unchanged. `CancelCommoditiesPurchase`, `SendSearchQuery`
and every other call are NOT bracketed; the foundation (`Ironledger_Market.lua`) never mentions the marker.

The harness's stubbed `C_AuctionHouse` calls record `{call, marker}` (the marker's value at call time,
nil -> None; `tests.auctionflipper_mock.flip_marks`) and `make_auction_call_raise` makes one record and
then `error("boom")`. Drives the REAL flipper through the real row / button widgets.

`[RED]` fails today because the marker is never raised (every purchase call records `marker None`);
`[GUARD]` passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.auctionflipper_mock import (FOUNDATION_ADDON, click_row, commodity_cancel_call_count,
                                       commodity_confirm_calls, commodity_start_calls,
                                       fire_commodity_price_updated, fire_item_search_results_updated,
                                       flip_marks, make_auction_call_raise, modern_bid_calls, row_of,
                                       stage_item_search_results)
from tests.ironledger_market_mock import boot_ironledger_market, link, stage_item_info
from tests.addons.market.auction_flipper.test_modern_buy import (ITEM, _arm_quote, _bag_ample,
                                                  _click_and_answer_commodity, _press,
                                                  _stage_candidate, _stage_item_candidate)

PURCHASE_CALLS = ("PlaceBid", "StartCommoditiesPurchase", "ConfirmCommoditiesPurchase")
RESULT = {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1}


def _boot():
    return boot_ironledger_market(client="forever", with_flipper=True)


def _marker(a):
    return a.g.Ironledger_Market.flipPurchase


def _purchase_marks(a):
    return [m for m in flip_marks(a) if m["call"] in PURCHASE_CALLS]


def _item_answered(a):
    """One item candidate (2976) clicked and answered with the buyable auction 5490764 at 600."""
    _stage_item_candidate(a)
    click_row(a, row_of(a, 2976))
    stage_item_search_results(a, 2976, [dict(RESULT)])
    fire_item_search_results_updated(a, 2976)


def _commodity_answered(a):
    """The commodity (Linen Cloth 2589) clicked and answered with 5 at 43 each, vendor price 60."""
    _stage_candidate(a, vendor_price=60)
    _bag_ample(a, ITEM)
    _click_and_answer_commodity(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                           "timeLeftSeconds": 1000}])


def _commodity_quoted(a):
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)


def test_flipper_raises_marker_around_item_buyout_and_clears_it():
    """[RED] D1: the item press makes exactly one `PlaceBid(5490764, 600)`, issued while
    `Ironledger_Market.flipPurchase == true`, and the marker is nil again once the press returns."""
    a = _boot()
    _item_answered(a)
    assert _marker(a) is None

    _press(a)

    assert [m for m in flip_marks(a) if m["call"] == "PlaceBid"] == [
        {"call": "PlaceBid", "marker": True}]
    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]
    assert _marker(a) is None


def test_flipper_marks_start_and_confirm_but_not_search_or_cancel():
    """[RED] D1 "nothing else sets it": press one's Start and press two's Confirm are issued under the
    marker (nil again after each); the click's SendSearchQuery is not; and on the cancel path the
    CancelCommoditiesPurchase is issued with the marker nil and no Confirm is made."""
    a = _boot()
    _arm_quote(a)   # click (a search) then press one: Start
    assert _marker(a) is None
    fire_commodity_price_updated(a, 43, 215)
    assert _marker(a) is None
    _press(a)       # press two: Confirm
    assert _marker(a) is None

    assert _purchase_marks(a) == [{"call": "StartCommoditiesPurchase", "marker": True},
                                  {"call": "ConfirmCommoditiesPurchase", "marker": True}]
    searches = [m for m in flip_marks(a) if m["call"] == "SendSearchQuery"]
    assert searches and all(m["marker"] is None for m in searches)
    assert commodity_start_calls(a) and commodity_confirm_calls(a)

    b = _boot()
    _arm_quote(b)
    fire_commodity_price_updated(b, 43, 215)
    stage_item_info(b, link(ITEM, "Linen Cloth"), name="Linen Cloth", sell_price=43)
    stage_item_info(b, ITEM, sell_price=43, stack_count=20)
    _press(b)       # the live price moved to equal the quote: cancelled, not confirmed
    assert commodity_cancel_call_count(b) == 1
    cancels = [m for m in flip_marks(b) if m["call"] == "CancelCommoditiesPurchase"]
    assert cancels == [{"call": "CancelCommoditiesPurchase", "marker": None}]
    assert not [m for m in flip_marks(b) if m["call"] == "ConfirmCommoditiesPurchase"]
    assert _marker(b) is None


def test_refused_presses_never_raise_the_marker():
    """[GUARD] D1 "immediately before each call it makes": a press that refuses (item press before
    the answer; item whose live vendor price fell below its buyout; commodity press while awaiting the
    quote; commodity whose live price moved to equal the quote) makes no purchase call, so the marker
    is never raised and no purchase mark is recorded."""
    a = _boot()
    _stage_item_candidate(a)
    click_row(a, row_of(a, 2976))
    _press(a)
    assert _purchase_marks(a) == [] and _marker(a) is None

    b = _boot()
    _item_answered(b)
    stage_item_info(b, link(2976, "Hunting Gloves"), name="Hunting Gloves", sell_price=500)
    stage_item_info(b, 2976, sell_price=500, stack_count=20)
    _press(b)
    assert modern_bid_calls(b) == []
    assert _purchase_marks(b) == [] and _marker(b) is None

    c = _boot()
    _commodity_answered(c)
    _press(c)                      # Start, so it is armed...
    before = len(_purchase_marks(c))
    _press(c)                      # ...a second press while awaiting the quote refuses
    assert len(_purchase_marks(c)) == before and _marker(c) is None

    d = _boot()
    _arm_quote(d)
    fire_commodity_price_updated(d, 43, 215)
    stage_item_info(d, link(ITEM, "Linen Cloth"), name="Linen Cloth", sell_price=43)
    stage_item_info(d, ITEM, sell_price=43, stack_count=20)
    before = len(_purchase_marks(d))
    _press(d)
    assert len(_purchase_marks(d)) == before and _marker(d) is None


@pytest.mark.parametrize("call", PURCHASE_CALLS)
def test_marker_is_cleared_when_each_purchase_call_raises(call):
    """[RED] D1: when the wrapped purchase call raises, the marker was still true AT the call and is
    nil afterwards (propagation of the error is not asserted); the stub is then restored and the
    next press that makes the call raises the marker again (never left stuck true)."""
    a = _boot()
    if call == "PlaceBid":
        _item_answered(a)
    elif call == "StartCommoditiesPurchase":
        _commodity_answered(a)
    else:
        _commodity_quoted(a)
    make_auction_call_raise(a, call)

    try:
        _press(a)
    except Exception:
        pass

    mine = [m for m in flip_marks(a) if m["call"] == call]
    assert mine == [{"call": call, "marker": True}]
    assert _marker(a) is None

    make_auction_call_raise(a, call, False)
    try:
        _press(a)
    except Exception:
        pass
    later = [m for m in flip_marks(a) if m["call"] == call][1:]
    assert all(m["marker"] is True for m in later)
    assert _marker(a) is None


def test_ironledger_market_foundation_never_sets_the_marker():
    """[GUARD] D1: a booted flipper that has landed a scan and built its board, with no press, never
    raises the marker, and the foundation file does not mention it at all."""
    a = _boot()
    _stage_candidate(a)
    assert _marker(a) is None
    assert flip_marks(a) == [] or all(m["marker"] is None for m in flip_marks(a))
    assert "flipPurchase" not in FOUNDATION_ADDON.read_text()
