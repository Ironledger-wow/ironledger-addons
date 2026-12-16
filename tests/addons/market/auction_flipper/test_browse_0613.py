"""ADR 0613 D4-D6 -- an item row's click browses before it searches; the newest click wins;
each request waits its turn and has its own 10 second deadline. RED phase (`red-phase`, ADR
0139), authoring the orchestrator's ratified plan.

These specs click with `click_line` (Blizzard's left click on the list line, which answers
nothing) so every browse answer is delivered by the spec itself. Today a click sends the item
search at once and never browses, so every [RED] fails on the missing `SendBrowseQuery` or on
the withdrawn refusal, never on a harness error.
"""
from __future__ import annotations

from tests.auctionflipper_mock import (
    buy_button_enabled,
    click_line,
    commodity_start_calls,
    modern_bid_calls,
    search_query_calls,
    selected_index,
    set_throttle_ready,
    state_line_text,
    stage_item_key_info,
)
from tests.auctionflipper_tab import (
    browse_more_calls,
    browse_query_calls,
    browse_result,
    close_ah,
    fire_browse_failure,
    fire_browse_results_added,
    fire_browse_results_updated,
    list_entries,
    search_key_is_staged,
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
    NONE_PROFITABLE,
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
    rescan,
    stage_scan,
)
from tests.ironledger_market_mock import forever_link

BASE_NAME = "Edged Bastard Sword"
GOR = item_key(SWORD, 18, 14303)
MON = item_key(SWORD, 18, 14302)
BOARD = [(GORILLA, 1, 80), (MONKEY, 1, 90)]
BROWSE_QUERY = {"searchString": BASE_NAME, "sorts": {}, "filters": {}, "itemClassFilters": {}}


def _world(**kw):
    a = boot_board(BOARD, **kw)
    show_ah(a)
    stage_item_name(a, SWORD, BASE_NAME)
    return a


def _res(key, **kw):
    """A browse result for `key` (species 0, as the client's non-nilable field defaults)."""
    return browse_result(key["itemID"], key["itemLevel"], key["itemSuffix"], **kw)


def _answer_browse(a, results, full=True):
    stage_browse_results(a, results, full=full)
    fire_browse_results_updated(a)


def _click(a, row_key):
    return click_line(a, keys(a).index(row_key) + 1)


def _search_ids(a):
    return [c["itemKey"] for c in search_query_calls(a)]


# ── D4: the browse ─────────────────────────────────────────────────────────────────────────────
def test_the_first_click_sends_one_browse_with_the_base_name_and_no_search():
    """[RED] D4: one SendBrowseQuery, searchString the item's base name (no suffix), empty
    sorts/filters/itemClassFilters; no item search yet; the line says Searching, Buy off."""
    a = _world()
    _click(a, G_KEY)
    assert browse_query_calls(a) == [BROWSE_QUERY]
    assert search_query_calls(a) == []
    assert state_line_text(a) == SEARCHING
    assert buy_button_enabled(a) is False


def test_an_uncached_item_name_sends_no_browse_and_ends_as_an_unanswered_search():
    """[RED] D4: a nil name sends nothing; the click ends at once on the 0477 timeout line, the
    row stays on the board and nothing is selected."""
    a = _world()
    stage_item_name(a, SWORD, None)
    _click(a, G_KEY)
    assert browse_query_calls(a) == []
    assert search_query_calls(a) == []
    assert state_line_text(a) == TIMEOUT
    assert selected_index(a) is None
    assert keys(a) == [G_KEY, M_KEY]


def test_a_matching_result_sends_the_search_with_that_results_own_key_table():
    """[RED] D4: the item search carries the very `itemKey` table of the matching result, with
    empty sorts and separateOwnerItems false."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(MON), _res(GOR)])
    (call,) = search_query_calls(a)
    assert call["itemKey"] == GOR
    assert search_key_is_staged(a, 1, 2) is True
    assert call["sorts"] == {}
    assert call["separateOwnerItems"] is False


def test_the_full_path_arms_and_a_second_click_buys_with_one_browse():
    """[RED] D4: click, browse answer, item answer arms Buy, a second click buys the auction;
    the browse went out exactly once."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(GOR)])
    assert buy_button_enabled(a) is False
    answer(a, GOR, [auction(7001, 80)])
    assert buy_button_enabled(a) is True
    _click(a, G_KEY)
    assert modern_bid_calls(a) == [{"auctionID": 7001, "amount": 80}]
    assert len(browse_query_calls(a)) == 1


def test_buy_stays_disabled_until_the_item_search_answers():
    """[RED] D4: a browse answer alone arms nothing."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(GOR)])
    assert len(search_query_calls(a)) == 1
    assert buy_button_enabled(a) is False
    assert state_line_text(a) == SEARCHING


def test_the_added_event_is_read_from_its_own_payload_not_from_get_browse_results():
    """[RED] D4: `..._ADDED` carries the result; `GetBrowseResults()` answers nothing."""
    a = _world()
    _click(a, G_KEY)
    stage_browse_results(a, [], full=True)
    fire_browse_results_added(a, [_res(GOR)])
    (call,) = search_query_calls(a)
    assert call["itemKey"] == GOR
    assert search_key_is_staged(a, 1, 1, source="added") is True


def test_a_known_commodity_row_skips_the_browse_and_sends_its_commodity_search():
    """[RED] D4/0322 R10, AMENDED by ADR 0621 D1: a known commodity never browses; its click sends
    the commodity search for the row's key and starts no purchase until that answer lands."""
    linen = forever_link(LINEN, "Linen Cloth")
    a = boot_variants()
    stage_item_key_info(a, LINEN, True)
    stage_scan(a, [(linen, 5, 215), (GORILLA, 1, 80)], vendor={LINEN: 60, SWORD: 500}, levels=LEVELS)
    show_ah(a)
    click_line(a, [e["itemKey"]["itemID"] for e in list_entries(a)].index(LINEN) + 1)
    assert browse_query_calls(a) == []
    assert [c["itemKey"]["itemID"] for c in search_query_calls(a)] == [LINEN]
    assert commodity_start_calls(a) == []


def test_a_row_of_unknown_kind_takes_the_browse_path():
    """[RED] D4: no staged kind for the item: not a known commodity, so it browses."""
    a = _world()
    _click(a, G_KEY)
    assert len(browse_query_calls(a)) == 1


# ── D6: the throttle ───────────────────────────────────────────────────────────────────────────
def test_the_browse_waits_for_the_throttle_and_goes_out_once_on_ready():
    """[RED] D6: not ready: nothing sent, the waiting line; ready: exactly one browse."""
    a = _world()
    set_throttle_ready(a, False)
    _click(a, G_KEY)
    assert browse_query_calls(a) == []
    assert state_line_text(a) == WAITING
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert browse_query_calls(a) == [BROWSE_QUERY]
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert len(browse_query_calls(a)) == 1


def test_the_item_search_is_gated_separately_from_the_browse():
    """[RED] D6: browse sent, throttle drops, the matching answer queues the search; ready sends
    it once."""
    a = _world()
    _click(a, G_KEY)
    set_throttle_ready(a, False)
    _answer_browse(a, [_res(GOR)])
    assert search_query_calls(a) == []
    assert state_line_text(a) == WAITING
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert _search_ids(a) == [GOR]


def test_the_page_request_is_gated_by_the_throttle_too():
    """[RED] D5/D6: not full and no match, throttle not ready: the page request waits, then goes
    once on ready."""
    a = _world()
    _click(a, G_KEY)
    set_throttle_ready(a, False)
    _answer_browse(a, [_res(MON)], full=False)
    assert browse_more_calls(a) == 0
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert browse_more_calls(a) == 1


# ── D5: paging and a key the browse does not list ──────────────────────────────────────────────
def test_no_match_and_not_full_requests_more_once_per_answer():
    """[RED] D5: each non-matching, non-full answer asks for one more page; no search yet."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(MON)], full=False)
    assert browse_more_calls(a) == 1
    _answer_browse(a, [_res(MON)], full=False)
    assert browse_more_calls(a) == 2
    assert search_query_calls(a) == []


def test_a_match_on_a_later_page_arrives_by_the_added_event_and_searches():
    """[RED] D5: page one misses, the added page carries the row's key: the search is sent."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(MON)], full=False)
    fire_browse_results_added(a, [_res(GOR)])
    assert _search_ids(a) == [GOR]


def test_a_last_page_without_a_match_removes_the_row_as_gone():
    """[RED] D5: full and no match: the row leaves the board, the sibling stays, nothing selected."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(MON)], full=False)
    stage_browse_results(a, [_res(MON)], full=True)
    fire_browse_results_added(a, [])
    assert keys(a) == [M_KEY]
    assert selected_index(a) is None
    assert search_query_calls(a) == []


def test_full_and_empty_results_remove_the_row():
    """[RED] D5: an empty, full browse answer removes the row."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [], full=True)
    assert keys(a) == [M_KEY]


def test_each_near_miss_key_is_no_match():
    """[RED] D4/0607 D5: a result differing in exactly one of the four fields is not the row's
    key, so the full browse removes the row (each variant in its own world)."""
    near = [
        _res(item_key(SWORD + 1, 18, 14303)),
        _res(item_key(SWORD, 19, 14303)),
        _res(item_key(SWORD, 18, 14304)),
        _res(item_key(SWORD, 18, 14303), species=7),
    ]
    for result in near:
        a = _world()
        _click(a, G_KEY)
        _answer_browse(a, [result], full=True)
        assert search_query_calls(a) == [], result
        assert keys(a) == [M_KEY], result


def test_an_absent_species_is_zero_and_matches():
    """[RED] D4: a result with no `battlePetSpeciesID` equals the row's key with species 0, and
    the search goes out with that result's own key, untouched."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(GOR, species=None)])
    assert search_key_is_staged(a, 1, 1) is True


def test_browse_failure_ends_the_click_as_an_unanswered_search_and_keeps_the_row():
    """[RED] D5: the failure event: the 0477 timeout line, Buy off, nothing selected, row kept."""
    a = _world()
    _click(a, G_KEY)
    fire_browse_failure(a)
    assert state_line_text(a) == TIMEOUT
    assert buy_button_enabled(a) is False
    assert selected_index(a) is None
    assert keys(a) == [G_KEY, M_KEY]


def test_browse_events_with_no_click_waiting_are_ignored():
    """[GUARD] D4: Blizzard's own tab or another addon browsing sends nothing of ours."""
    a = _world()
    stage_browse_results(a, [_res(GOR)], full=True)
    fire_browse_results_updated(a)
    fire_browse_results_added(a, [_res(GOR)])
    fire_browse_failure(a)
    assert search_query_calls(a) == []
    assert browse_query_calls(a) == []
    assert browse_more_calls(a) == 0
    assert keys(a) == [G_KEY, M_KEY]


def test_a_result_with_no_item_key_is_skipped_and_raises_nothing():
    """[RED] D4: a malformed entry beside the real one: the real one still matches."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [{"totalQuantity": 1, "minPrice": 5}, _res(GOR)])
    assert _search_ids(a) == [GOR]


def test_two_identical_key_results_send_one_search():
    """[RED] D4: a duplicate of the matching key sends the search once."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(GOR), _res(GOR)])
    assert len(search_query_calls(a)) == 1


# ── D6: deadlines ──────────────────────────────────────────────────────────────────────────────
def test_the_browse_has_its_own_ten_second_deadline():
    """[RED] D6/0477, AMENDED by ADR 0007 D1: resent at 3 s, still searching at 12.9 s; at 13
    the click ends unanswered."""
    a = _world()
    _click(a, G_KEY)
    a.advance(3)
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT
    assert selected_index(a) is None


def test_a_late_browse_answer_after_the_deadline_is_ignored():
    """[RED] D6: the deadline passed, so a browse answer now sends no search."""
    a = _world()
    _click(a, G_KEY)
    a.advance(3)     # ADR 0007 D1: the resend, then its 10 s
    a.advance(10)
    _answer_browse(a, [_res(GOR)])
    assert search_query_calls(a) == []
    assert state_line_text(a) == TIMEOUT


def test_a_page_request_and_the_search_each_start_a_fresh_deadline():
    """[RED] D6, AMENDED by ADR 0007 D1: the browse answered at 6 s sends the search, whose own
    resend is 3 s and deadline 13 s from then, not from the click."""
    a = _world()
    _click(a, G_KEY)
    a.advance(6)
    _answer_browse(a, [_res(GOR)])
    a.advance(3)
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT


def test_the_page_request_starts_a_fresh_deadline():
    """[RED] D6, AMENDED by ADR 0007 D1: paging at 6 s restarts the clock for the next answer."""
    a = _world()
    _click(a, G_KEY)
    a.advance(6)
    _answer_browse(a, [_res(MON)], full=False)
    a.advance(3)
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT


def test_a_queued_request_has_no_deadline():
    """[RED] D6: waiting on the throttle for a minute is not a timeout; the browse still goes
    out on ready."""
    a = _world()
    set_throttle_ready(a, False)
    _click(a, G_KEY)
    a.advance(60)
    assert state_line_text(a) == WAITING
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert browse_query_calls(a) == [BROWSE_QUERY]
    assert state_line_text(a) == SEARCHING


# ── D6: the newest click wins ──────────────────────────────────────────────────────────────────
def test_the_newest_click_wins_and_the_replaced_rows_late_answer_is_ignored():
    """[RED] D6: click A, click B while A's browse is pending: no refusal line, B is current, a
    browse answer listing only A sends nothing, B's own answer sends B's search."""
    a = _world()
    _click(a, G_KEY)
    _click(a, M_KEY)
    assert state_line_text(a) != NOT_READY
    assert len(browse_query_calls(a)) == 2
    _answer_browse(a, [_res(GOR)])
    assert search_query_calls(a) == []
    _answer_browse(a, [_res(MON)])
    assert _search_ids(a) == [MON]


def test_a_click_on_another_row_while_the_item_search_is_in_flight_replaces_it():
    """[RED] D6: A's search is out; click B: no refusal, B becomes current, A's late item answer
    arms nothing."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(GOR)])
    assert _search_ids(a) == [GOR]
    _click(a, M_KEY)
    assert state_line_text(a) != NOT_READY
    answer(a, GOR, [auction(7001, 80)])
    assert buy_button_enabled(a) is False
    assert modern_bid_calls(a) == []


def test_a_second_click_on_the_same_pending_row_starts_it_again():
    """[RED] D6, AMENDED by ADR 0007 D2: same row while its browse is pending: a second browse
    goes out, no refusal, and the deadlines start again from the second click."""
    a = _world()
    _click(a, G_KEY)
    a.advance(2)
    _click(a, G_KEY)
    assert len(browse_query_calls(a)) == 2
    assert state_line_text(a) != NOT_READY
    a.advance(3)
    a.advance(9.9)
    assert state_line_text(a) == SEARCHING
    a.advance(0.1)
    assert state_line_text(a) == TIMEOUT


def test_a_queued_click_is_replaced_by_a_later_click():
    """[RED] D6: the queue holds only the newest click's next request."""
    a = _world()
    set_throttle_ready(a, False)
    _click(a, G_KEY)
    _click(a, M_KEY)
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert len(browse_query_calls(a)) == 1
    _answer_browse(a, [_res(MON)])
    assert _search_ids(a) == [MON]


# ── lifecycle ──────────────────────────────────────────────────────────────────────────────────
def test_a_click_on_a_cant_afford_row_browses_nothing():
    """[RED] D3: the can't-afford list is display only (red until the list exists)."""
    a = boot_board([(GORILLA, 1, 80), (MONKEY, 1, 90)], money=85)
    show_ah(a)
    assert [e["rowKey"] for e in list_entries(a, "cant_afford")] == [M_KEY]
    from tests.auctionflipper_mock import click_urow
    click_urow(a, 1)
    assert browse_query_calls(a) == []


def test_closing_the_auction_house_clears_the_pending_browse_and_its_deadline():
    """[RED] D6: close, then a late browse answer sends nothing and the timeout never fires."""
    a = _world()
    _click(a, G_KEY)
    assert len(browse_query_calls(a)) == 1, "arrange: the browse must be pending"
    close_ah(a)
    _answer_browse(a, [_res(GOR)])
    assert search_query_calls(a) == []
    show_ah(a)
    _click(a, G_KEY)
    assert len(browse_query_calls(a)) == 2


def test_closing_clears_a_queued_request_and_reopening_browses_afresh():
    """[RED] D6: a queued browse dies with the close; a click after reopening sends a new one."""
    a = _world()
    set_throttle_ready(a, False)
    _click(a, G_KEY)
    close_ah(a)
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert browse_query_calls(a) == []
    show_ah(a)
    _click(a, G_KEY)
    assert browse_query_calls(a) == [BROWSE_QUERY]


def test_a_rescan_while_the_browse_is_pending_leaves_a_late_answer_harmless():
    """[RED] D4: a new scan lands mid-browse; the answer then arrives and nothing errors, any
    search sent is for a row still on the board."""
    a = _world()
    _click(a, G_KEY)
    assert len(browse_query_calls(a)) == 1, "arrange: the browse must be pending"
    rescan(a, [(GORILLA, 1, 80)])
    _answer_browse(a, [_res(GOR)])
    assert all(k == GOR for k in _search_ids(a))
    assert keys(a) == [G_KEY]


def test_a_miss_removal_leaves_the_queue_usable_for_the_next_click():
    """[RED] D5: after a row is removed as gone, clicking the sibling browses and searches."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [], full=True)
    assert keys(a) == [M_KEY]
    _click(a, M_KEY)
    assert len(browse_query_calls(a)) == 2
    _answer_browse(a, [_res(MON)])
    assert _search_ids(a) == [MON]


def test_the_purchase_confirmation_still_works_through_the_browse_path():
    """[RED] D4: after browse, search and buy, the client's completion event closes the buy."""
    a = _world()
    _click(a, G_KEY)
    _answer_browse(a, [_res(GOR)])
    answer(a, GOR, [auction(7001, 80)])
    _click(a, G_KEY)
    assert modern_bid_calls(a) == [{"auctionID": 7001, "amount": 80}]
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 7001)
    assert len(modern_bid_calls(a)) == 1
    assert NONE_PROFITABLE not in (state_line_text(a) or "")
