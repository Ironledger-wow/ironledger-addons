"""ADR 0007 -- "A row request with no answer is sent once more" (amends Ironledger ADR 0477 D1
and D4). Issue #58.

D1: a row request (browse, next page or search) with no answer 3 seconds after its send is
sent once more, through the throttle; the resend has 0477's 10 seconds, after which the click
ends on "No answer". D2: a click on the row whose lookup is waiting starts that row again.
D3: an answer to either send is read.

Every clock move goes through `Addon.advance`. The browse specs click with `click_line`,
which answers nothing, so every answer is delivered by the spec itself.
"""
from __future__ import annotations

from tests.auctionflipper_mock import (
    buy_button_enabled,
    click_line,
    search_query_calls,
    selected_index,
    set_throttle_ready,
    stage_item_key_info,
    state_line_text,
)
from tests.auctionflipper_tab import (
    browse_more_calls,
    browse_query_calls,
    browse_result,
    fire_browse_results_updated,
    list_entries,
    show_ah,
    stage_browse_results,
    stage_item_name,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    G_KEY,
    LEVELS,
    LINEN,
    MONKEY,
    M_KEY,
    NOT_READY,
    SEARCHING,
    SWORD,
    TIMEOUT,
    WAITING,
    answer,
    auction,
    boot_board,
    boot_variants,
    item_key,
    keys,
    stage_scan,
)
from tests.ironledger_market_mock import forever_link

BASE_NAME = "Edged Bastard Sword"
GOR = item_key(SWORD, 18, 14303)
MON = item_key(SWORD, 18, 14302)
BOARD = [(GORILLA, 1, 80), (MONKEY, 1, 90)]


def _world():
    a = boot_board(BOARD)
    show_ah(a)
    stage_item_name(a, SWORD, BASE_NAME)
    return a


def _res(key):
    return browse_result(key["itemID"], key["itemLevel"], key["itemSuffix"])


def _answer_browse(a, results, full=True):
    stage_browse_results(a, results, full=full)
    fire_browse_results_updated(a)


def _click(a, row_key=G_KEY):
    return click_line(a, keys(a).index(row_key) + 1)


def _to_search(a):
    """Click the Gorilla row and answer its browse at once: its item search is out."""
    _click(a)
    _answer_browse(a, [_res(GOR)])
    assert len(search_query_calls(a)) == 1


def _commodity_world():
    linen = forever_link(LINEN, "Linen Cloth")
    a = boot_variants()
    stage_item_key_info(a, LINEN, True)
    stage_scan(a, [(linen, 5, 215), (GORILLA, 1, 80)], vendor={LINEN: 60, SWORD: 500},
               levels=LEVELS)
    show_ah(a)
    return a


def _click_linen(a):
    return click_line(a, [e["itemKey"]["itemID"] for e in list_entries(a)].index(LINEN) + 1)


def _armed_reference():
    """A world whose Gorilla search was answered at once: the state a resend's answer must reach."""
    a = _world()
    _to_search(a)
    answer(a, GOR, [auction(7001, 80)])
    return state_line_text(a), buy_button_enabled(a)


# ── D1: the resend ─────────────────────────────────────────────────────────────────────────────
def test_an_unanswered_browse_is_sent_once_more_at_three_seconds():
    """D1: one browse until 2.9 s; at 3.0 s a second, the same query; still searching."""
    a = _world()
    _click(a)
    a.advance(2.9)
    assert len(browse_query_calls(a)) == 1
    a.advance(0.1)
    calls = browse_query_calls(a)
    assert len(calls) == 2
    assert calls[1] == calls[0]
    assert state_line_text(a) == SEARCHING


def test_an_unanswered_search_is_sent_once_more_at_three_seconds():
    """D1: the item search, too, is sent again 3 s after its send, with the same key."""
    a = _world()
    _to_search(a)
    a.advance(2.9)
    assert len(search_query_calls(a)) == 1
    a.advance(0.1)
    calls = search_query_calls(a)
    assert [c["itemKey"] for c in calls] == [GOR, GOR]
    assert state_line_text(a) == SEARCHING


def test_a_known_commodity_search_is_sent_once_more_at_three_seconds():
    """D1, the case measured in game: a commodity row's direct search with no answer."""
    a = _commodity_world()
    _click_linen(a)
    a.advance(3)
    assert [c["itemKey"]["itemID"] for c in search_query_calls(a)] == [LINEN, LINEN]
    assert state_line_text(a) != TIMEOUT


def test_the_resends_answer_is_read():
    """D1/D3: the search resent at 3 s and answered at 4 s arms the row as an answer in time does."""
    expected = _armed_reference()
    a = _world()
    _to_search(a)
    a.advance(4)
    answer(a, GOR, [auction(7001, 80)])
    assert (state_line_text(a), buy_button_enabled(a)) == expected


def test_the_resent_browses_answer_sends_the_search():
    """D1/D3: a browse answered after its resend goes on to the item search."""
    a = _world()
    _click(a)
    a.advance(4)
    _answer_browse(a, [_res(GOR)])
    assert [c["itemKey"] for c in search_query_calls(a)] == [GOR]


def test_an_answer_in_time_sends_nothing_more():
    """D1: a search answered at 1 s is never resent."""
    a = _world()
    _to_search(a)
    a.advance(1)
    answer(a, GOR, [auction(7001, 80)])
    a.advance(20)
    assert len(search_query_calls(a)) == 1
    assert state_line_text(a) != TIMEOUT


def test_an_unanswered_resend_ends_ten_seconds_after_it():
    """D1: resent at 3 s, no answer: still searching at 12.9 s, "No answer" at 13 s, nothing
    selected, and no third send."""
    a = _world()
    _to_search(a)
    a.advance(3)        # the harness arms a callback's timer at the end of its advance
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT
    assert selected_index(a) is None
    assert len(search_query_calls(a)) == 2


def test_each_request_of_a_lookup_gets_its_own_resend():
    """D1: the browse is resent at 3 s and answered at 4 s; the search it sends is resent 3 s
    after its own send, at 7 s."""
    a = _world()
    _click(a)
    a.advance(4)
    _answer_browse(a, [_res(GOR)])
    a.advance(2.9)
    assert len(search_query_calls(a)) == 1
    a.advance(0.1)
    assert len(search_query_calls(a)) == 2


def test_a_page_request_is_resent_too():
    """D1: a next-page request with no answer is sent once more at 3 s."""
    a = _world()
    _click(a)
    _answer_browse(a, [_res(MON)], full=False)
    assert browse_more_calls(a) == 1
    a.advance(3)
    assert browse_more_calls(a) == 2


def test_a_resend_waits_for_the_throttle():
    """D1: at 3 s the throttle is not ready, so the resend queues; it goes out on ready and
    ends 10 s after that send, not before."""
    a = _world()
    _to_search(a)
    set_throttle_ready(a, False)
    a.advance(3)
    assert len(search_query_calls(a)) == 1
    assert state_line_text(a) == WAITING
    a.advance(30)
    assert state_line_text(a) == WAITING
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert len(search_query_calls(a)) == 2
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT


# ── D2: a click on the waiting row ─────────────────────────────────────────────────────────────
def test_a_click_on_the_row_whose_browse_waits_sends_it_again():
    """D2: same row at 1 s while its browse waits: a second browse goes out, no refusal."""
    a = _world()
    _click(a)
    a.advance(1)
    _click(a)
    assert len(browse_query_calls(a)) == 2
    assert state_line_text(a) not in (NOT_READY, TIMEOUT)


def test_a_click_on_the_row_whose_search_waits_starts_the_row_again():
    """D2: same row while its item search waits: the row's first request, the browse, goes out
    again."""
    a = _world()
    _to_search(a)
    a.advance(1)
    _click(a)
    assert len(browse_query_calls(a)) == 2


def test_the_restarted_rows_browse_answer_is_read():
    """D2/D3: the first browse's answer (for the same row) arrives after the second click: it
    is read, and the search goes out."""
    a = _world()
    _click(a)
    _click(a)
    _answer_browse(a, [_res(GOR)])
    assert [c["itemKey"] for c in search_query_calls(a)] == [GOR]


def test_a_restarted_row_has_fresh_deadlines():
    """D2: clicked at 0 and again at 2 s: resent at 5 s, "No answer" at 15 s, not before."""
    a = _world()
    _click(a)
    a.advance(2)
    _click(a)
    a.advance(2.9)
    assert len(browse_query_calls(a)) == 2
    a.advance(0.1)
    assert len(browse_query_calls(a)) == 3
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT


def test_a_click_on_another_row_still_replaces_the_waiting_one():
    """0613 D6 stands: B replaces A, and A's resend never goes out."""
    a = _world()
    _click(a)
    _click(a, M_KEY)
    a.advance(2.9)
    assert len(browse_query_calls(a)) == 2
    a.advance(0.1)
    assert len(browse_query_calls(a)) == 3    # B's own resend, not A's
