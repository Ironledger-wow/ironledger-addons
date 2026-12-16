"""ADR 0619 -- "The Flips rows rest while a scan runs". RED phase (`red-phase`, ADR 0139),
authoring the orchestrator's ratified plan (design ensemble L2 adversarial + L3 stateful), driven
through the REAL addon (`addons/Ironledger_Market/Features/AuctionFlipper.lua`, modern arm) under the
tab harness (`tests/auctionflipper_tab.py`).

What is missing today: nothing reads `Ironledger_Market.GetRequestState().outstanding` on the left
pane. A click on a Flips row while a scan runs is sent to the auction house like any other, and no
row is drawn at half opacity. Every [RED] fails on an assertion about that (a click that selected
or sent a lookup, a row frame still at alpha 1), never on a harness error. [GUARD] tests pass today
and must stay green once the feature lands.

The ratified interface the specs pin (everything else is green's choice):

* the pane rests exactly while `Ironledger_Market.GetRequestState and
  Ironledger_Market.GetRequestState().outstanding == true`, read LIVE at click time and at every
  repaint that follows the scan state (the Scan press, the automatic scan on open, the answer, the
  60 s abandonment, `AUCTION_HOUSE_CLOSED`); a missing `GetRequestState` or an `outstanding` that is
  not true is awake;
* a Flips row click while resting: the list's selection callback answers false and nothing else
  happens (no `OnRowClick`, no search or browse, no selection or highlight, no state line or Buy
  change, nothing queued for the throttle); silent, no new text;
* every row LINE frame of BOTH left lists (the ScrollBox frame the pool hands out) has
  `SetAlpha(0.5)` called while resting and `SetAlpha(1)` once awake, ABSOLUTE values; the list
  frame, its headers, the ScrollBox container, the scroll bar, the mini tabs, the auctions list and
  its lines, Buy, Scan and every FontString are never set to 0.5;
* the selected row is dimmed like the rest and keeps its selection, highlight, auctions and Buy;
* hover: the name tooltip shows while resting; hovering never selects (the line's hover highlight
  is not pinned either way: 0619 D4 names the tooltip only);
* the alpha follows the scan state on the SAME repaint as the "Scanning, Ns" text (no ticker wait
  after a press, an answer or a close; abandonment waits on the ticker), and a row frame acquired
  later (a scroll, a restage) takes the current state: the harness ScrollBox fires
  `ScrollBoxListMixin.Event.OnInitializedFrame` per acquire and keeps a pooled frame's alpha, as
  Blizzard's does (see `tests/auctionflipper_tab.py`, "the list's ScrollBox").

Fixtures: `tests/addons/market/auction_flipper/auctionflipper_sort.py`'s BOARD_A at gold 300: Flips [Iron, Ash, Moss], Can't afford
[Ember, Wick, Candle] (three rows each, all inside the harness ScrollBox's capacity of 8).
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import restage
from tests.auctionflipper_mock import (
    buy_button_enabled,
    buy_button_label,
    click_line,
    click_row,
    commodity_cancel_call_count,
    commodity_start_calls,
    empty_text,
    scan_age_text,
    search_query_calls,
    selected_index,
    set_throttle_ready,
    state_line_text,
    stage_container_free_slots,
    stage_item_key_info,
)
from tests.addons.market.auction_flipper.auctionflipper_sort import (
    ASH,
    CANT,
    EMBER,
    FLIPS,
    IRON,
    KINDS,
    LINK,
    MOSS,
    NAME,
    VENDOR,
    arrows,
    board,
    click_header,
    keys,
    order,
    saved_sort,
)
from tests.auctionflipper_tab import (
    NameCell,
    alpha_calls,
    browse_query_calls,
    click_mini_tab,
    close_ah,
    frame,
    frame_alpha,
    header_alphas,
    line_click,
    line_log,
    list_entries,
    list_has_selection_callback,
    list_headers,
    list_click,
    list_highlighted,
    list_shown,
    mini_tab_state,
    row_alphas,
    row_frames,
    scan_abandoned,
    scan_answered,
    scan_button_press,
    scroll_list,
    scroll_parts,
    set_money,
    show_ah,
    tooltip_log,
    stage_item_name,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    TIMEOUT,
    answer,
    auction,
    item_key,
    stage_scan,
)
from tests.ironledger_market_mock import (
    forever_link,
    fire_replicate_update,
    get_request_state,
    pass_time,
    settle,
)

AGING = "|cffffd100"
FRESH = "|cff19ff19"
HALF, FULL = 0.5, 1
FLIPS_KEYS = keys(IRON, ASH, MOSS)


# ── helpers ───────────────────────────────────────────────────────────────────────────────────────
def _outstanding(a) -> bool:
    return get_request_state(a)["outstanding"] is True


def _rows_at(a, value, *, flips=3, cant=3):
    """Every showing row frame of both left lists is at `value` (and there are that many)."""
    assert row_alphas(a, FLIPS) == [value] * flips, row_frames(a, FLIPS)
    assert row_alphas(a, CANT) == [value] * cant, row_frames(a, CANT)


def _snap(a) -> dict:
    """Everything a refused click must leave exactly as it was."""
    return {
        "selected": selected_index(a),
        "browse": len(browse_query_calls(a)),
        "search": len(search_query_calls(a)),
        "state": state_line_text(a),
        "buy": (buy_button_label(a), buy_button_enabled(a)),
        "highlighted": list_highlighted(a, FLIPS),
        "start": len(commodity_start_calls(a)),
        "cancel": commodity_cancel_call_count(a),
    }


def _reopen_with_automatic_scan(a):
    """Close the auction house, let the schedule come due, open it: the on-open attempt is an
    AUTOMATIC scan, outstanding (ADR 0388)."""
    close_ah(a)
    a.set_time(int(a.g.GetServerTime()) + 1000)
    show_ah(a)
    state = get_request_state(a)
    assert state["outstanding"] is True and state["automatic"] is True, "arrange: an automatic scan"


def _wide_board(n: int):
    """`n` flips with distinct totals (as the 0617 twelve-row board), none unaffordable."""
    ids = [9301 + i for i in range(n)]
    links = {i: forever_link(i, f"Piece {chr(65 + k)}") for k, i in enumerate(ids)}
    scan = [(links[i], 1, 100 + 7 * k) for k, i in enumerate(ids)]
    a = board(scan, money=10_000, kinds={i: False for i in ids}, vendor={i: 1000 for i in ids})
    return a, ids


# ── D2: a click while resting does nothing ────────────────────────────────────────────────────────
def test_a_click_while_a_pressed_scan_runs_changes_nothing():
    """[RED] D1/D2: the three ways a row is clicked (the list's selection path, the line's own
    click, the name cell's hand-off) all do nothing while the Scan button's scan is outstanding."""
    a = board()
    before = _snap(a)
    scan_button_press(a)
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r" and _outstanding(a)
    list_click(a, FLIPS, 1)
    click_line(a, 2)
    line_click(a, FLIPS, 3)
    NameCell.in_line(a, FLIPS, 1).fire("OnMouseUp", "LeftButton")
    assert _snap(a) == before
    assert before["selected"] is None and before["highlighted"] == [False, False, False]


def test_a_click_during_the_automatic_scan_on_open_changes_nothing():
    """[RED] D1 "whatever started the scan": the schedule's scan rests the pane like the button's."""
    a = board()
    _reopen_with_automatic_scan(a)
    before = _snap(a)
    list_click(a, FLIPS, 1)
    line_click(a, FLIPS, 2)
    assert _snap(a) == before
    assert selected_index(a) is None and not search_query_calls(a) and not browse_query_calls(a)


def test_a_click_ignored_while_resting_is_never_queued_for_the_throttle():
    """[RED] D2 "no search": a click refused by the rest must not wait for the throttle and fire a
    surprise lookup when it frees."""
    a = board()
    scan_button_press(a)
    set_throttle_ready(a, False)
    line_click(a, FLIPS, 1)
    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert browse_query_calls(a) == [] and search_query_calls(a) == []
    assert selected_index(a) is None


def test_a_right_click_is_inert_resting_or_awake_and_the_left_click_works_again_on_wake():
    """[RED] D2: only a left click acts. Resting, a right click and a left click select nothing;
    awake again, the same cell's right click still does nothing and its left click selects."""
    a = board()
    cell = NameCell.in_line(a, FLIPS, 1)
    scan_button_press(a)
    cell.fire("OnMouseUp", "RightButton")
    cell.fire("OnMouseUp", "LeftButton")
    assert selected_index(a) is None and not search_query_calls(a)
    scan_answered(a)
    cell.fire("OnMouseUp", "RightButton")
    assert selected_index(a) is None
    cell.fire("OnMouseUp", "LeftButton")
    assert [e for e in line_log(a) if e[0] == "OnClick"] == [
        ("OnClick", "RightButton"), ("OnClick", "LeftButton"),
        ("OnClick", "RightButton"), ("OnClick", "LeftButton")]
    assert selected_index(a) == 1


def test_the_rest_reads_the_request_state_not_the_age_text():
    """[RED] D1 "exactly while ... outstanding": the foundation's answer alone decides, live. A
    stub saying outstanding rests the pane with no Scan press and the idle age on screen; one saying
    not outstanding, or answering no field at all, wakes it."""
    a = board()
    stub = "Ironledger_Market.GetRequestState = function() return %s end"
    a.lua.execute(stub % "{ outstanding = true, startedAt = GetServerTime(), automatic = false }")
    a.flush_tickers()
    list_click(a, FLIPS, 1)
    assert selected_index(a) is None and not search_query_calls(a) and not browse_query_calls(a)
    _rows_at(a, HALF)
    a.lua.execute(stub % "{ outstanding = false }")
    a.flush_tickers()
    _rows_at(a, FULL)
    assert click_row(a, 1) is True and selected_index(a) == 1
    a.lua.execute(stub % "{ outstanding = true, startedAt = GetServerTime(), automatic = false }")
    a.flush_tickers()
    _rows_at(a, HALF)
    a.lua.execute(stub % "{}")
    a.flush_tickers()
    _rows_at(a, FULL)


# ── D1: when the pane wakes ───────────────────────────────────────────────────────────────────────
def test_the_rows_are_half_opaque_the_instant_the_scan_is_pressed_and_full_once_it_lands():
    """[RED] D1+D3 core transition: the dim flips on the very repaint that writes "Scanning, 0s",
    in both lists, and back on the answer's own repaint, with no tick between."""
    a = board()
    _rows_at(a, FULL)
    scan_button_press(a)
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    _rows_at(a, HALF)
    scan_answered(a)
    assert scan_age_text(a).startswith(FRESH) and not _outstanding(a)
    _rows_at(a, FULL)


def test_the_rows_wake_the_moment_the_answer_lands_and_a_click_works_at_once():
    """[GUARD] D1 "wakes when it is not": no waiting for the once-a-second ticker; the answer's
    restage leaves the rows at full opacity and the first click is looked up."""
    a = board()
    scan_button_press(a)
    scan_answered(a)
    assert not _outstanding(a)
    _rows_at(a, FULL)
    assert click_row(a, 1) is True
    assert selected_index(a) == 1 and len(search_query_calls(a)) == 1


def test_the_rows_wake_when_the_scan_is_abandoned_at_the_timeout():
    """[RED] D1/0475: an automatic scan nobody answers rests the pane for its 60 s and no longer."""
    a = board()
    _reopen_with_automatic_scan(a)
    _rows_at(a, HALF)
    pass_time(a, 59)
    assert _outstanding(a)
    click_line(a, 1)
    assert selected_index(a) is None
    _rows_at(a, HALF)
    pass_time(a, 1)
    assert not _outstanding(a)
    _rows_at(a, FULL)
    assert click_row(a, 1) is True and selected_index(a) == 1


def test_the_rows_wake_when_the_auction_house_closes_mid_scan():
    """[RED] D1: closing the auction house abandons the scan; the pane must not stay dim."""
    a = board()
    scan_button_press(a)
    _rows_at(a, HALF)
    close_ah(a)
    assert not _outstanding(a)
    _rows_at(a, FULL)


def test_a_no_answer_age_text_does_not_keep_the_pane_resting():
    """[RED] D1: after an abandoned press the age reads "No answer" for good, but the pane is awake
    (a rest keyed to that text would never wake)."""
    a = board()
    a.set_time(int(a.g.GetServerTime()) + 1000)   # the harness clock is constant: age the landed scan
    scan_button_press(a)
    _rows_at(a, HALF)
    scan_abandoned(a)
    assert scan_age_text(a).endswith("No answer|r")
    _rows_at(a, FULL)
    assert click_row(a, 1) is True
    assert selected_index(a) == 1 and len(search_query_calls(a)) == 1


def test_a_late_answer_after_the_abandon_does_not_dim_the_rows_again():
    """[RED] D1: the answer that arrives after the 60 s is ignored; the rows stay awake."""
    a = board()
    scan_button_press(a)
    _rows_at(a, HALF)
    scan_abandoned(a)
    _rows_at(a, FULL)
    text = scan_age_text(a)
    fire_replicate_update(a)
    settle(a)
    assert not _outstanding(a)
    _rows_at(a, FULL)
    assert scan_age_text(a) == text


def test_a_click_after_the_answer_is_looked_up_and_not_swallowed():
    """[RED] D1/Context: a click during the scan is ignored (no browse), the answer lands, and the
    next click is a normal one: one browse, one search, no "No answer" line."""
    a = board()
    scan_button_press(a)
    click_line(a, 1)
    assert browse_query_calls(a) == []
    scan_answered(a)
    assert click_row(a, 1) is True
    assert len(browse_query_calls(a)) == 1 and len(search_query_calls(a)) == 1
    assert selected_index(a) == 1 and "No answer" not in (state_line_text(a) or "")


def test_the_scans_own_restage_leaves_the_new_rows_awake_and_clickable():
    """[RED] D1/D3: the answer rebuilds the board (new items) and flips the request state in the
    same call; the new rows are at full opacity and the third one is clickable."""
    a = board()
    new = [(forever_link(9401 + i, f"New {chr(65 + i)}"), 1, 100 + 10 * i) for i in range(3)]
    for i in range(3):
        stage_item_key_info(a, 9401 + i, False)
    a.set_time(int(a.g.GetServerTime()) + 1000)
    stage_scan(a, new, vendor={9401 + i: 1000 for i in range(3)}, land=False)
    scan_button_press(a)
    _rows_at(a, HALF)
    scan_answered(a)
    assert order(a) == keys(9401, 9402, 9403)
    _rows_at(a, FULL, cant=0)
    assert click_row(a, 3) is True
    assert selected_index(a) == 3 and len(search_query_calls(a)) == 1


# ── D3: which frames are dimmed ───────────────────────────────────────────────────────────────────
def test_only_the_rows_of_both_left_lists_are_dimmed_and_everything_else_keeps_full_opacity():
    """[RED] D3: the rows of Flips and Can't afford are at 0.5; the lists, their headers, scroll
    bars and ScrollBox containers, the mini tabs, Buy, Scan, the auctions list and its lines and
    the tab's text never are (dimming the list frame would dim its headers)."""
    a = board()
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    assert list_entries(a, "auctions"), "arrange: the chosen flip's auctions are listed"
    scan_button_press(a)
    _rows_at(a, HALF)
    names = ["AuctionFlipperTab", "AuctionFlipperFlipsList", "AuctionFlipperCantAffordList",
             "AuctionFlipperAuctionsList", "AuctionFlipperFlipsMiniTab",
             "AuctionFlipperCantAffordMiniTab", "AuctionFlipperBuyButton",
             "AuctionFlipperScanButton", "tab.scanAgeText", "tab.stateText", "tab.scanSummaryText"]
    for name in names:
        assert frame_alpha(a, name) == FULL, name
        assert HALF not in alpha_calls(a, name), name
    for which in (FLIPS, CANT, "auctions"):
        parts = scroll_parts(a, which)
        assert parts["box"] == FULL and parts["bar"] == FULL, which
        assert not parts["box_half"] and not parts["bar_half"], which
        for h in header_alphas(a, which):
            assert h["alpha"] == FULL and h["half"] is False, which
    assert row_alphas(a, "auctions") == [FULL] * len(list_entries(a, "auctions"))
    assert all(HALF not in f["calls"] for f in row_frames(a, "auctions"))


def test_the_dimming_is_absolute_across_repeated_repaints_and_scan_cycles():
    """[RED] D1/D3: five ticker repaints, a direct repaint and a restage inside one scan never
    compound the alpha; three press/answer cycles alternate exactly 0.5 and 1, and no row frame was
    ever set to another value."""
    a = board()
    scan_button_press(a)
    for _ in range(5):
        pass_time(a, 1)
        _rows_at(a, HALF)
    a.g.AuctionFlipper.RepaintScanAge()
    a.g.AuctionFlipper.RepaintScanAge()
    _rows_at(a, HALF)
    restage(a)
    _rows_at(a, HALF)
    scan_answered(a)
    _rows_at(a, FULL)
    pass_time(a, 3)
    _rows_at(a, FULL)
    for _ in range(2):
        scan_button_press(a)
        _rows_at(a, HALF)
        scan_answered(a)
        _rows_at(a, FULL)
    for which in (FLIPS, CANT):
        for f in row_frames(a, which):
            assert f["calls"] and set(f["calls"]) <= {HALF, FULL}, f


def test_the_selected_row_is_dimmed_too_and_keeps_its_selection_auctions_and_buy():
    """[RED] D3/D5: a row chosen before the scan keeps its selection, highlight, auctions and Buy
    through the scan start and a click on another row, and is drawn at half opacity like the rest."""
    a = board()
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    before = _snap(a)
    auctions = list_entries(a, "auctions")
    assert before["selected"] == 1 and before["highlighted"][0] is True and auctions
    scan_button_press(a)
    _rows_at(a, HALF)
    assert _snap(a) == before
    list_click(a, FLIPS, 2)
    line_click(a, FLIPS, 2)
    assert _snap(a) == before
    assert list_entries(a, "auctions") == auctions
    assert frame_alpha(a, "AuctionFlipperBuyButton") == FULL


def test_a_row_frame_created_while_resting_is_dim_too():
    """[RED] D3: a restage during the scan that grows the Flips list (gold rises, Can't afford rows
    become flips) acquires new pooled frames while resting; they take the current state."""
    a = board()
    scan_button_press(a)
    _rows_at(a, HALF)
    assert len(row_frames(a, FLIPS)) == 3
    set_money(a, 100_000_000)
    restage(a)
    assert len(order(a)) == 6 and len(row_frames(a, FLIPS)) == 6
    assert row_alphas(a, FLIPS) == [HALF] * 6
    scan_answered(a)
    assert row_alphas(a, FLIPS) == [FULL] * 6


def test_the_rows_are_dim_on_the_rows_a_scroll_recycles_while_resting_and_awake_after():
    """[RED] D3/D4: twelve flips in a ScrollBox that shows eight. Awake, scrolling re-points the
    same pooled frames (the harness pool guard); resting, every showing frame is 0.5 before and
    after a scroll; once awake a re-acquired frame is back to 1 (the pool never resets alpha)."""
    a, ids = _wide_board(12)
    assert row_alphas(a, FLIPS) == [FULL] * 8 and [f["rowKey"] for f in row_frames(a, FLIPS)] == keys(*ids[:8])
    scroll_list(a, FLIPS, 5)
    assert [f["rowKey"] for f in row_frames(a, FLIPS)] == keys(*ids[4:12])
    scroll_list(a, FLIPS, 1)
    scan_button_press(a)
    assert row_alphas(a, FLIPS) == [HALF] * 8
    scroll_list(a, FLIPS, 5)
    assert [f["rowKey"] for f in row_frames(a, FLIPS)] == keys(*ids[4:12])
    assert row_alphas(a, FLIPS) == [HALF] * 8
    scroll_list(a, FLIPS, 1)
    assert row_alphas(a, FLIPS) == [HALF] * 8
    scan_abandoned(a)
    assert row_alphas(a, FLIPS) == [FULL] * 8
    scroll_list(a, FLIPS, 5)
    assert row_alphas(a, FLIPS) == [FULL] * 8


def test_pooled_frames_dimmed_by_a_scan_are_full_again_when_the_scans_restage_reuses_them():
    """[RED] D1/D3: the answer's restage re-acquires the very frames the rest dimmed; none keeps the
    stale 0.5, before or after a scroll."""
    a, ids = _wide_board(12)
    scan_button_press(a)
    assert row_alphas(a, FLIPS) == [HALF] * 8
    scan_answered(a)
    assert row_alphas(a, FLIPS) == [FULL] * 8
    scroll_list(a, FLIPS, 5)
    assert row_alphas(a, FLIPS) == [FULL] * 8
    scroll_list(a, FLIPS, 1)
    assert row_alphas(a, FLIPS) == [FULL] * 8


def test_a_single_row_rests_and_wakes():
    """[RED] D3 boundary: one flip is dimmed and restored like many."""
    a = board([(LINK[IRON], 1, 100)], kinds={IRON: False}, vendor={IRON: 1000})
    assert order(a) == keys(IRON)
    scan_button_press(a)
    assert row_alphas(a, FLIPS) == [HALF]
    scan_answered(a)
    assert row_alphas(a, FLIPS) == [FULL]


def test_an_empty_board_rests_without_error_and_dims_nothing():
    """[GUARD] D2/D3 boundary: no flips at all: the scan press and answer raise nothing, there are no
    row frames, a click does nothing, and no frame (the list and its empty-state text included) is
    ever set to 0.5."""
    a = board([(LINK[IRON], 1, 2000)], kinds={IRON: False}, vendor={IRON: 1000})
    assert order(a) == [] and order(a, CANT) == []
    text = empty_text(a)
    scan_button_press(a)
    assert row_frames(a, FLIPS) == [] and row_frames(a, CANT) == []
    assert list_click(a, FLIPS, 1) is False and list_click(a, FLIPS, 99) is False
    assert selected_index(a) is None and empty_text(a) == text
    for name in ("AuctionFlipperFlipsList", "AuctionFlipperCantAffordList"):
        assert frame_alpha(a, name) == FULL and HALF not in alpha_calls(a, name)
    scan_answered(a)
    assert row_frames(a, FLIPS) == []


def test_switching_mini_tabs_while_resting_shows_the_other_list_dim_and_both_wake_together():
    """[RED] D3/D4 "both left lists": the mini tabs still work (and stay at full opacity), the list
    shown later is already dim, and the answer wakes both."""
    a = board()
    scan_button_press(a)
    click_mini_tab(a, "cant_afford")
    assert mini_tab_state(a, "cant_afford")["selected"] is True
    assert list_shown(a, "cant_afford") is True and list_shown(a, "flips") is False
    assert row_alphas(a, CANT) == [HALF] * 3
    for name in ("AuctionFlipperFlipsMiniTab", "AuctionFlipperCantAffordMiniTab"):
        assert frame_alpha(a, name) == FULL
    click_mini_tab(a, "flips")
    assert row_alphas(a, FLIPS) == [HALF] * 3
    scan_answered(a)
    click_mini_tab(a, "cant_afford")
    assert row_alphas(a, CANT) == [FULL] * 3 and row_alphas(a, FLIPS) == [FULL] * 3


def test_a_restage_during_the_scan_keeps_the_rows_of_both_lists_dim():
    """[RED] D3: a repaint that rebuilds the board while the scan runs (a restage from the same
    scan) leaves the rows of the list that was hidden, and of the one shown, at half opacity."""
    a = board()
    scan_button_press(a)
    click_mini_tab(a, "cant_afford")
    stage_item_name(a, IRON, "Iron")
    a.fire("GET_ITEM_INFO_RECEIVED", IRON, True)
    restage(a)
    assert _outstanding(a)
    _rows_at(a, HALF)
    click_mini_tab(a, "flips")
    _rows_at(a, HALF)


def test_cant_afford_rows_have_no_click_resting_or_awake():
    """[GUARD] D2 parenthetical/0472: the Can't afford list never gets a selection callback (that
    would enable its lines once awake), and a click on it does nothing in any phase."""
    a = board()
    click_mini_tab(a, "cant_afford")
    assert list_has_selection_callback(a, CANT) is False
    assert list_click(a, CANT, 1) is False
    scan_button_press(a)
    assert list_has_selection_callback(a, CANT) is False
    assert list_click(a, CANT, 1) is False and line_click(a, CANT, 1) is True
    assert selected_index(a) is None and not search_query_calls(a)
    scan_answered(a)
    assert list_has_selection_callback(a, CANT) is False
    assert list_click(a, CANT, 1) is False
    assert selected_index(a) is None


# ── D4: what still works ──────────────────────────────────────────────────────────────────────────
def test_the_name_tooltip_still_shows_while_resting_and_hovering_never_selects():
    """[GUARD] D4: hovering a name cell shows the item tooltip and leaving hides it; the cell still
    takes the mouse (the rest is not an EnableMouse(false)); hovering selects nothing."""
    a = board()
    cell = NameCell.in_line(a, FLIPS, 1)
    scan_button_press(a)
    cell.fire("OnEnter")
    assert tooltip_log(a) == [("SetOwner", str(cell.id()), "ANCHOR_RIGHT"),
                              ("SetHyperlink", list_entries(a, FLIPS)[0]["itemLink"]), ("Show",)]
    assert ("OnLineEnter",) in line_log(a)
    cell.fire("OnLeave")
    assert tooltip_log(a)[-1] == ("Hide",) and line_log(a)[-1] == ("OnLineLeave",)
    assert cell.takes_mouse() is True
    assert selected_index(a) is None and not browse_query_calls(a)


def test_a_header_click_still_sorts_while_resting_and_the_rows_stay_dim():
    """[RED] D3/D4/0617: a header click reorders and saves while the scan runs, sends nothing, and
    the re-laid rows are at half opacity; the headers are enabled and at full opacity."""
    a = board()
    scan_button_press(a)
    assert order(a) == FLIPS_KEYS
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(ASH, IRON, MOSS) and arrows(a, FLIPS)[NAME] == "sorted"
    assert saved_sort(a)["flips"] == {"column": "name", "reverse": False}
    _rows_at(a, HALF)
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(MOSS, IRON, ASH) and arrows(a, FLIPS)[NAME] == "reversed"
    _rows_at(a, HALF)
    assert all(h["enabled"] for h in list_headers(a, FLIPS))
    assert all(h["alpha"] == FULL and not h["half"] for h in header_alphas(a, FLIPS))
    assert selected_index(a) is None and not browse_query_calls(a) and not search_query_calls(a)


# ── D5: a lookup already sent ─────────────────────────────────────────────────────────────────────
def test_a_lookup_sent_before_the_scan_still_times_out_and_its_retry_is_refused_until_it_ends():
    """[RED] D5/0477, AMENDED by ADR 0007 D1: the lookup sent before the scan is neither
    cancelled nor extended, and while the scan runs its resend is not sent (the 0477 line reads
    at 13 s, after one search), the retry click is refused while the scan runs, and works after
    it."""
    a = board()
    click_row(a, 1)
    assert len(search_query_calls(a)) == 1 and selected_index(a) == 1
    scan_button_press(a)
    _rows_at(a, HALF)
    pass_time(a, 12)
    assert state_line_text(a) != TIMEOUT
    pass_time(a, 1)
    assert _outstanding(a) and state_line_text(a) == TIMEOUT
    assert len(search_query_calls(a)) == 1
    before = _snap(a)
    list_click(a, FLIPS, 1)
    line_click(a, FLIPS, 1)
    assert _snap(a) == before and len(search_query_calls(a)) == 1
    scan_answered(a)
    assert click_row(a, 1) is True and len(search_query_calls(a)) == 2


def test_a_lookup_answer_arriving_during_the_scan_still_fills_the_auctions_pane():
    """[GUARD] D5 "unchanged": the lookup sent before the scan is answered mid-scan; the auctions
    list fills and the selection stands (the rest gates clicks only)."""
    a = board()
    click_row(a, 1)
    scan_button_press(a)
    pass_time(a, 3)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    assert _outstanding(a)
    assert len(list_entries(a, "auctions")) == 1 and selected_index(a) == 1


# ── D1: the exactly-while oracle across a script of events ────────────────────────────────────────
def test_the_dim_and_the_click_follow_the_request_state_through_a_script_of_events():
    """[RED] D1 "exactly while": after every step of a script (close, open, press, time, answer,
    abandon), both lists' rows are 0.5 iff the foundation says outstanding, else 1, and a click is
    inert exactly then."""
    a = board()

    def press_if_enabled():
        btn = frame(a, "AuctionFlipperScanButton")
        if btn.IsEnabled(btn):
            scan_button_press(a)

    steps = [
        close_ah,
        show_ah,
        lambda a: press_if_enabled(),
        lambda a: pass_time(a, 2),
        scan_answered,
        lambda a: (a.set_time(int(a.g.GetServerTime()) + 1000), press_if_enabled()),
        lambda a: pass_time(a, 60),
        close_ah,
        show_ah,
        lambda a: (a.set_time(int(a.g.GetServerTime()) + 1000), press_if_enabled()),
        scan_answered,
    ]
    seen_resting = False
    for i, step in enumerate(steps):
        step(a)
        resting = _outstanding(a)
        seen_resting = seen_resting or resting
        _rows_at(a, HALF if resting else FULL)
        if resting:
            browses = len(browse_query_calls(a))
            list_click(a, FLIPS, 1)
            assert len(browse_query_calls(a)) == browses, f"step {i}: a click got through while resting"
    assert seen_resting, "arrange: the script must rest the pane at least once"
