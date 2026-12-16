"""ADR 0477 -- "A row search with no answer is dropped after 10 seconds". RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's ratified plan (T1-T17).

Every clock move goes through `Addon.advance` (never `flush_timers`, which ignores
delays). AMENDED by ADR 0007 D1: an unanswered search is sent once more 3 s after its send and
dropped 10 s after that resend, at send + 13 s; `_resend` moves the clock past the resend
first (the harness arms a timer set by a callback at the end of that `advance`). ADR 0007 D2:
a click on the waiting row starts it again (T10, T14). Today nothing ever drops an in-flight search, so every [RED] test fails on the
assertion that the timeout line / forgotten row is missing, never on a harness error.
"""
from __future__ import annotations

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import boot, stage_board
from tests.auctionflipper_tab import browse_query_calls
from tests.auctionflipper_mock import (
    buy_button_enabled,
    click_row,
    commodity_start_calls,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    modern_bid_calls,
    row_of,
    search_query_calls,
    selected_index,
    set_throttle_ready,
    stage_commodity_search_results,
    stage_item_search_results,
    state_line_text,
)

TIMEOUT = "No answer from the auction house. Click the row again."
NOT_READY = "The auction house is not ready. Click the row again."
WAITING = "Waiting for the auction house to be ready."

COMMODITY = 2589
ITEM = 2976
TIERS = [{"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000}]
ITEM_ROWS = [{"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1,
              "containsOwnerItem": False, "containsAccountItem": False}]


def _world():
    a = boot()
    stage_board(a, [
        (COMMODITY, "Linen Cloth", 100, [(1, 1)]),
        (ITEM, "Hunting Gloves", 700, [(1, 600)]),
    ])
    return a


def _restage(a):
    a.set_time(int(a.g.GetServerTime()) + 1000)
    stage_board(a, [
        (COMMODITY, "Linen Cloth", 100, [(1, 1)]),
        (ITEM, "Hunting Gloves", 700, [(1, 600)]),
    ])


def _click(a, item=COMMODITY):
    return click_row(a, row_of(a, item))


def _answer(a, item=COMMODITY):
    if item == COMMODITY:
        stage_commodity_search_results(a, item, TIERS)
        fire_commodity_search_results_updated(a, item)
    else:
        stage_item_search_results(a, item, ITEM_ROWS)
        fire_item_search_results_updated(a, item)


def _no_purchase(a):
    a.g.AuctionFlipper.Execute()
    assert commodity_start_calls(a) == []
    assert modern_bid_calls(a) == []


def _assert_dropped(a):
    assert state_line_text(a) == TIMEOUT
    assert buy_button_enabled(a) is False


def _assert_not_dropped(a):
    assert state_line_text(a) != TIMEOUT


def _resend(a):
    """ADR 0007 D1: the 3 s to the resend; the drop is 10 s after it."""
    a.advance(3)


# T1
def test_search_is_dropped_at_exactly_send_plus_ten_seconds():
    """[RED] D1, AMENDED by ADR 0007 D1: 12.9 s in nothing happens; at 13.0 s the row is
    forgotten, Buy is disabled, the line reads the timeout and a press buys nothing."""
    a = _world()
    _click(a)
    _resend(a)
    a.advance(9.9)
    _assert_not_dropped(a)
    a.advance(0.1)
    _assert_dropped(a)
    assert selected_index(a) is None
    _no_purchase(a)


# T2
def test_search_is_not_dropped_at_nine_seconds_but_is_at_ten():
    """[RED] D1, AMENDED by ADR 0007 D1: 12 s then 1 s more."""
    a = _world()
    _click(a)
    _resend(a)
    a.advance(9)
    _assert_not_dropped(a)
    a.advance(1)
    _assert_dropped(a)


# T3
def test_a_click_after_the_drop_sends_a_fresh_search():
    """[RED] D1: the dropped row can be clicked again; a second search goes out and the
    line is neither the timeout nor the refusal."""
    a = _world()
    _click(a)
    _resend(a)
    a.advance(10)
    _assert_dropped(a)
    _click(a)
    assert len(search_query_calls(a)) == 3    # the click, its resend, the new click
    assert state_line_text(a) not in (TIMEOUT, NOT_READY)


# T4
@pytest.mark.parametrize("item", [COMMODITY, ITEM])
def test_a_late_answer_after_the_drop_is_ignored(item):
    """[RED] D2: an answer arriving after the drop changes nothing."""
    a = _world()
    _click(a, item)
    _resend(a)
    a.advance(10)
    _assert_dropped(a)
    _answer(a, item)
    _assert_dropped(a)
    _no_purchase(a)


# T5
def test_guard_an_answered_search_is_never_dropped():
    """[GUARD] a search answered in time keeps its line and Buy state 20 s later."""
    a = _world()
    _click(a)
    _answer(a)
    line, enabled = state_line_text(a), buy_button_enabled(a)
    a.advance(20)
    assert state_line_text(a) == line
    assert buy_button_enabled(a) is enabled


# T6
def test_an_answered_searchs_timer_does_not_drop_the_next_search():
    """[RED] search A answered at t0, the OTHER row clicked at t0+5 (search B; a re-click
    of the answered row toggles or quotes instead of searching): at t0+10 B is not
    dropped, at t0+18 it is (ADR 0007 D1: resent at t0+8, dropped 10 s later)."""
    a = _world()
    _click(a)
    _answer(a)
    a.advance(5)
    _click(a, ITEM)
    assert len(search_query_calls(a)) == 2
    _resend(a)
    a.advance(2)
    _assert_not_dropped(a)
    a.advance(8)
    _assert_dropped(a)


# T9
def test_a_restage_clears_the_timeout_notice():
    """[RED] D1: the notice lasts until the next restage."""
    a = _world()
    _click(a)
    _resend(a)
    a.advance(10)
    _assert_dropped(a)
    _restage(a)
    _assert_not_dropped(a)


# T10
def test_a_restage_leaves_the_search_in_flight_to_its_deadline():
    """[RED] D4, AMENDED by ADR 0007: a restage at t0+2 neither ends the search nor moves its
    deadlines: resent at t0+3, not dropped at t0+12.9, dropped at t0+13."""
    a = _world()
    _click(a)
    a.advance(2)
    _restage(a)
    assert state_line_text(a) != NOT_READY
    assert len(search_query_calls(a)) == 1
    a.advance(1)
    assert len(search_query_calls(a)) == 2
    a.advance(9.9)
    _assert_not_dropped(a)
    a.advance(0.1)
    _assert_dropped(a)


# T11
def test_closing_the_auction_house_drops_the_in_flight_search_with_no_line():
    """[RED] D3: close + reopen leaves the pre-click line (not the timeout); a late
    answer is ignored and a press buys nothing."""
    a = _world()
    baseline = state_line_text(a)
    _click(a)
    a.fire("AUCTION_HOUSE_CLOSED")
    a.fire("AUCTION_HOUSE_SHOW")
    assert state_line_text(a) == baseline
    _answer(a)
    assert state_line_text(a) == baseline
    assert state_line_text(a) != TIMEOUT
    _no_purchase(a)


# T12
def test_a_click_after_close_and_reopen_sends_a_search():
    """[RED] D3: the dropped search no longer refuses the click."""
    a = _world()
    _click(a)
    a.fire("AUCTION_HOUSE_CLOSED")
    a.fire("AUCTION_HOUSE_SHOW")
    _click(a)
    assert len(search_query_calls(a)) == 2
    assert state_line_text(a) != NOT_READY


# T13
def test_a_pre_close_timer_does_not_drop_a_post_reopen_search():
    """[RED] A at t0, close/reopen t0+1, B at t0+2 (ADR 0007: resent at t0+5): not dropped at
    t0+13 (A's deadline), dropped at t0+15."""
    a = _world()
    _click(a)
    a.advance(1)
    a.fire("AUCTION_HOUSE_CLOSED")
    a.fire("AUCTION_HOUSE_SHOW")
    a.advance(1)
    _click(a)
    _resend(a)
    a.advance(8)
    _assert_not_dropped(a)
    a.advance(2)
    _assert_dropped(a)


# T14
def test_a_repeated_click_starts_the_row_again():
    """[RED] D4, REPLACED by ADR 0007 D2: a click at t0+2 on the pending row starts it again (a
    second search, no NOT_READY line), with fresh deadlines: resent at t0+5, dropped at t0+15."""
    a = _world()
    _click(a)
    a.advance(2)
    _click(a)
    assert len(search_query_calls(a)) == 2
    assert state_line_text(a) != NOT_READY
    _resend(a)
    assert len(search_query_calls(a)) == 3
    a.advance(9.9)
    _assert_not_dropped(a)
    a.advance(0.1)
    _assert_dropped(a)


# T15
def test_a_queued_search_has_no_deadline_until_it_is_sent():
    """[GUARD+RED] D4: queued while the throttle is not ready, nothing drops it in 30 s;
    after the READY send it is dropped at send + 10 s, not before."""
    a = _world()
    set_throttle_ready(a, False)
    _click(a)
    a.advance(30)
    assert state_line_text(a) == WAITING
    assert search_query_calls(a) == []
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert len(browse_query_calls(a)) == 1    # ADR 0613 D6: the first request out is the browse
    _resend(a)
    a.advance(9.9)
    _assert_not_dropped(a)
    a.advance(0.1)
    _assert_dropped(a)


# T16
def test_a_replaced_queued_search_is_timed_from_its_own_send():
    """[RED] A queued, replaced by B at t0+5, READY + send at t0+5: dropped at t0+18 (ADR 0007
    D1)."""
    a = _world()
    set_throttle_ready(a, False)
    _click(a, COMMODITY)
    a.advance(5)
    _click(a, ITEM)
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert len(browse_query_calls(a)) == 1    # ADR 0613 D6: the first request out is the browse
    _resend(a)
    a.advance(9.9)
    _assert_not_dropped(a)
    a.advance(0.1)
    _assert_dropped(a)


# T17
def test_a_reclick_at_the_drop_is_dropped_ten_seconds_later():
    """[RED] after a drop at t0+13, a re-click at t0+13 is dropped at t0+26, not before
    (ADR 0007 D1)."""
    a = _world()
    _click(a)
    _resend(a)
    a.advance(10)
    _assert_dropped(a)
    _click(a)
    assert len(search_query_calls(a)) == 3
    _resend(a)
    a.advance(9.9)
    _assert_not_dropped(a)
    a.advance(0.1)
    _assert_dropped(a)
