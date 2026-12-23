"""ADR 0617 D5/D6 -- "Can't afford is a list alone". RED phase (`red-phase`, ADR 0139), authoring
the orchestrator's ratified plan (design ensemble L2 + L3). The sorting half of the ADR (D1-D4) is
`test_auctionflipper_column_sort_0617.py`; fixtures: `tests/addons/market/auction_flipper/auctionflipper_sort.py` (BOARD_A).

While the Can't afford mini tab is selected the tab shows that list across its full width: the
Flips list, the auctions list and the Buy button are hidden (the list's RIGHT anchored to the
tab's RIGHT), the mini tabs and the state line stay (the state line reaching the tab's right edge
while Buy is hidden). Selecting Flips brings everything back as it was, with no search, cancel or
quote. The mini tab choice is tab state: kept across the auction house closing and reopening,
Flips again after a /reload, never saved.

Every [RED] fails because the feature is missing (the auctions list and Buy stay shown, the list
keeps half the tab, the columns lack Total profit), never on a harness error; a [GUARD] passes
today and must stay green.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings, reload_ah, restage
from tests.auctionflipper_mock import (
    buy_button_enabled,
    buy_button_label,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    search_query_calls,
    selected_index,
    stage_container_free_slots,
    state_line_text,
)
from tests.addons.market.auction_flipper.auctionflipper_sort import (
    BOARD_A,
    CANT,
    FLIPS,
    FLIPS_A,
    IRON,
    MOSS,
    VENDOR,
    board,
    key,
    keys,
    order,
)
from tests.auctionflipper_tab import (
    browse_query_calls,
    click_mini_tab,
    close_ah,
    frame,
    frame_points,
    frame_shown,
    list_columns,
    list_entries,
    list_has_selection_callback,
    list_click,
    list_highlighted,
    mini_tab_state,
    show_ah,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import answer, auction, item_key, rescan
from tests.ironledger_market_mock import stage_item_info

TAB = "AuctionFlipperTab"
FLIPS_LIST, CANT_LIST, AUCTIONS = ("AuctionFlipperFlipsList", "AuctionFlipperCantAffordList",
                                   "AuctionFlipperAuctionsList")
BUY = "AuctionFlipperBuyButton"
MINI = ("AuctionFlipperFlipsMiniTab", "AuctionFlipperCantAffordMiniTab")
STATE = "tab.stateText"
NAME_TPL, MONEY_TPL = "AuctionFlipperNameCellTemplate", "AuctionFlipperMoneyCellTemplate"
HIDDEN = (FLIPS_LIST, AUCTIONS, BUY)


def _chosen():
    """BOARD_A with Iron chosen and its one auction answered: the right pane, the highlight and
    the Buy button all hold something to lose."""
    a = board()
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    return a


def _anchors(a, name):
    return sorted((p["point"], p["rel"], p["relPoint"], p["x"], p["y"]) for p in frame_points(a, name))


def _snapshot(a):
    """Everything the tab shows and where it stands, to compare a round trip against."""
    names = (FLIPS_LIST, CANT_LIST, AUCTIONS, BUY, *MINI, STATE)
    return {
        "shown": {n: frame_shown(a, n) for n in names},
        "anchors": {n: _anchors(a, n) for n in (FLIPS_LIST, AUCTIONS, BUY, STATE)},   # not the hidden list's own
        "highlight": list_highlighted(a, FLIPS),
        "lines": list_entries(a, "auctions"),
        "buy": (buy_button_label(a), buy_button_enabled(a)),
        "state": state_line_text(a),
        "selected": selected_index(a),
        "minis": [mini_tab_state(a, w)["selected"] for w in (FLIPS, CANT)],
    }


def _lookups(a):
    return (len(browse_query_calls(a)), len(search_query_calls(a)), len(commodity_start_calls(a)),
            len(commodity_confirm_calls(a)), commodity_cancel_call_count(a))


def _only_cant_afford_shows(a):
    assert frame_shown(a, CANT_LIST) is True
    for n in HIDDEN:
        assert frame_shown(a, n) is False, f"{n} is still shown on the Can't afford view"


# ── D6: the columns ───────────────────────────────────────────────────────────────────────────
def test_the_cant_afford_columns_are_name_total_profit_and_gold_short_with_money_cells():
    """[RED] D6: Name (the name cell), Total profit (money cell, `totalProfit`), Gold short (money
    cell, `goldShort`); no Profit / run, which is 0 on every Can't afford row (0616 D2)."""
    a = board()
    cols = [(c["headerText"], c["cellTemplate"], c["extra"]) for c in list_columns(a, CANT)]
    assert cols == [("Name", NAME_TPL, ["name"]), ("Total profit", MONEY_TPL, ["totalProfit"]),
                    ("Gold short", MONEY_TPL, ["goldShort"])]
    assert "Profit / run" not in [c[0] for c in cols]


# ── D5: the view ──────────────────────────────────────────────────────────────────────────────
def test_selecting_cant_afford_hides_the_flips_list_the_auctions_list_and_buy_and_spans_the_tab():
    """[RED] D5: the Can't afford list shows across the tab (its RIGHT anchored to the tab's
    RIGHT), under the mini tabs, which stay; the state line stays, reaching the tab's right
    edge; the Flips list keeps its own RIGHT on the tab's CENTER."""
    a = _chosen()
    click_mini_tab(a, CANT)
    _only_cant_afford_shows(a)
    assert all(frame_shown(a, n) is True for n in (*MINI, STATE))
    cant = frame_points(a, CANT_LIST)
    assert [(p["rel"], p["relPoint"]) for p in cant if p["point"] == "RIGHT"] == [(TAB, "RIGHT")]
    state = frame_points(a, STATE)
    assert [(p["rel"], p["relPoint"]) for p in state if p["point"] == "BOTTOMRIGHT"] == [
        (TAB, "BOTTOMRIGHT")]
    flips = frame_points(a, FLIPS_LIST)
    assert [(p["rel"], p["relPoint"]) for p in flips if p["point"] == "RIGHT"] == [(TAB, "CENTER")]


def test_going_back_to_flips_restores_everything_and_sends_nothing():
    """[RED] D5: Flips again: every frame, anchor, highlight, line, Buy label and state, the
    selection and the mini tabs as before the trip (the state line ending at the tab's centre, as
    the Flips list does); no browse, search, cancel or quote call in between."""
    a = _chosen()
    before, lookups = _snapshot(a), _lookups(a)
    click_mini_tab(a, CANT)
    _only_cant_afford_shows(a)
    assert _lookups(a) == lookups
    click_mini_tab(a, FLIPS)
    assert _snapshot(a) == before
    assert _lookups(a) == lookups
    assert [(p["rel"], p["relPoint"]) for p in frame_points(a, STATE)
            if p["point"] == "BOTTOMRIGHT"] == [(TAB, "BOTTOM")]
    assert [(p["rel"], p["relPoint"]) for p in frame_points(a, FLIPS_LIST) if p["point"] == "RIGHT"] == [
        (TAB, "CENTER")]


def test_toggling_the_tabs_over_and_over_is_idempotent():
    """[RED] D5: five round trips: every frame shows or hides as on the first trip, and no anchor
    list grows."""
    a = _chosen()
    before = _snapshot(a)
    click_mini_tab(a, CANT)
    away = _snapshot(a)
    _only_cant_afford_shows(a)
    for _ in range(5):
        click_mini_tab(a, FLIPS)
        assert _snapshot(a) == before
        click_mini_tab(a, CANT)
        assert _snapshot(a) == away
    click_mini_tab(a, CANT)
    assert _snapshot(a) == away, "selecting the selected tab changes nothing"


def test_a_quote_landing_while_on_cant_afford_does_not_show_the_hidden_frames():
    """[RED] D5: a 5 unit Moss quote is awaited; the operator moves to Can't afford; the quote
    lands and the tab repaints: the Buy button and the auctions list stay hidden, and are back on
    Flips."""
    a = board()
    a.set_money(200)
    stage_item_info(a, MOSS, stack_count=1000)
    stage_container_free_slots(a, 0, 50)
    click_row(a, order(a).index(key(MOSS)) + 1)   # the search (ADR 0621 D1)
    answer_with_own_listings(a, MOSS)
    click_row(a, order(a).index(key(MOSS)) + 1)   # the quote
    assert commodity_start_calls(a)[-1]["quantity"] == 5, "arrange: the quote is awaited"
    click_mini_tab(a, CANT)
    fire_commodity_price_updated(a, 40, 200)
    _only_cant_afford_shows(a)
    click_mini_tab(a, FLIPS)
    assert all(frame_shown(a, n) is True for n in HIDDEN)


def test_a_restage_while_on_cant_afford_keeps_the_hidden_frames_hidden():
    """[RED] D5: a same-scan restage, a newer scan and the repaints they cause leave the Flips
    list, the auctions list and Buy hidden."""
    a = board()
    click_mini_tab(a, CANT)
    restage(a)
    _only_cant_afford_shows(a)
    rescan(a, BOARD_A, vendor=VENDOR)
    _only_cant_afford_shows(a)
    assert mini_tab_state(a, CANT)["selected"] is True


def test_the_choice_is_kept_when_the_auction_house_closes_and_reopens():
    """[RED] D4/D5: close and show with Can't afford selected: still selected, the same frames
    hidden."""
    a = _chosen()
    click_mini_tab(a, CANT)
    close_ah(a)
    show_ah(a)
    _only_cant_afford_shows(a)
    assert [mini_tab_state(a, w)["selected"] for w in (FLIPS, CANT)] == [False, True]


def test_a_reload_opens_the_tab_on_flips_and_nothing_is_saved():
    """[GUARD] D4: after a /reload the tab opens on Flips: the lists, Buy and the mini tab as on a
    first open (the choice is tab state, never saved). Green today (the choice is a file local);
    it must stay so once the Can't afford view hides frames."""
    a = board()
    click_mini_tab(a, CANT)
    reload_ah(a)
    assert [mini_tab_state(a, w)["selected"] for w in (FLIPS, CANT)] == [True, False]
    assert frame_shown(a, FLIPS_LIST) is True and frame_shown(a, CANT_LIST) is False
    assert frame_shown(a, AUCTIONS) is True and frame_shown(a, BUY) is True
    from tests.addons.market.auction_flipper.auctionflipper_board import flipper_db
    assert "tab" not in (flipper_db(a) or {}) and "pane" not in (flipper_db(a) or {})


def test_an_empty_cant_afford_list_still_hides_the_right_pane_and_buy():
    """[RED] D5: nothing is short of gold (the three Can't afford flips left out): the view still
    hides the Flips list, the auctions list and Buy and shows the (empty) list."""
    a = board(FLIPS_A)
    assert list_entries(a, CANT) == []
    click_mini_tab(a, CANT)
    _only_cant_afford_shows(a)
    assert all(frame_shown(a, n) is True for n in MINI)


def test_cant_afford_rows_stay_display_only():
    """[GUARD] D5: the list has no selection callback, a click on a row selects and searches
    nothing."""
    a = board()
    click_mini_tab(a, CANT)
    before = (selected_index(a), len(browse_query_calls(a)), len(search_query_calls(a)))
    assert list_has_selection_callback(a, CANT) is False
    assert list_click(a, CANT, 1) is False
    assert (selected_index(a), len(browse_query_calls(a)), len(search_query_calls(a))) == before
    assert order(a, CANT) == keys(*[9201, 9202, 9203])
