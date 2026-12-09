"""ADR 0617 D1-D4 -- "The Vendor Flips lists sort by a clicked column". RED phase (`red-phase`,
ADR 0139), authoring the orchestrator's ratified plan (design ensemble L2 + L3). The Can't afford
view's own change (D5/D6) is `test_auctionflipper_cant_afford_alone_0617.py`.

The REAL addon runs under the tab harness (`tests/auctionflipper_tab.py`), whose table builder is
now Blizzard's (`AddColumn`, `AddFixedWidthColumn` ..., an `AuctionHouseTableHeaderStringTemplate`
button per column with its arrow). Every [RED] fails because the feature is missing (the headers
are disabled, nothing sorts, nothing is saved), never on a harness error; a [GUARD] passes today
and must stay green.

The ratified interface the specs pin (everything else is green's choice):

* each left list has its OWN sort owner (not the tab), providing `RegisterHeader`,
  `SetSortOrder(token)`, `GetSortOrderState(token)` and `GetAuctionHouseFrame()`;
* the sort tokens are the entry field names: `name`, `profitPerRun`, `totalProfit`, `goldShort`;
* first click: money highest first / Name A to Z (arrow "sorted"); the same column again toggles
  (arrow "reversed"); another column starts at its first direction; a click never returns to the
  default order; ties keep the list's default order, never reversed;
* saved at the click only: `AuctionFlipperDB.sort = {flips = {column, reverse}, cantAfford = {...}}`;
  read at Stage(); an absent or malformed value is the default order for that list and is left
  untouched until that list's next click.

Fixtures and their derived numbers: `tests/addons/market/auction_flipper/auctionflipper_sort.py`. Plan fixtures were re-derived
from the rules; none needed correcting (BOARD_A, BOARD_T, the Name/total/short orders all hold).
The specs below add: a put-back, a remembered partly bought Can't afford row (DUST/PEBBLE), a
twelve-row board with distinct totals, a Name-case board and a level/colour board.

Plan correction, reported: the "set_money alone never reorders" guard is written on the default
order (it passes today); the chosen-order half of that behaviour is pinned by every test that
sorts, then restages.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import (
    flipper_db,
    land_newer_scan,
    record_of,
    reload_ah,
    reopen_ah,
    restage,
    seed_flipper_db,
)
from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings
from tests.auctionflipper_mock import (
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    modern_bid_calls,
    search_query_calls,
    selected_index,
    stage_container_free_slots,
    stage_item_key_info,
)
from tests.addons.market.auction_flipper.auctionflipper_sort import (
    ASH,
    BOARD_A,
    BOARD_T,
    CANDLE,
    CANT,
    EMBER,
    FIG,
    FLIPS,
    IRON,
    KINDS,
    LINK,
    MOSS,
    NAME,
    RUN,
    SHORT,
    TOTAL,
    VENDOR,
    WICK,
    arrows,
    board,
    buy_commodity_units,
    click_header,
    key,
    keys,
    order,
    saved_sort,
)
from tests.auctionflipper_tab import (
    browse_query_calls,
    click_mini_tab,
    frame,
    header_click,
    list_columns,
    list_entries,
    list_headers,
    list_highlighted,
    owner_contract,
    rebuild_list_layout,
    show_ah,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    answer,
    auction,
    boot_variants,
    item_key,
    keys as board_keys,
    rescan,
    stage_scan,
)
from tests.ironledger_market_mock import forever_link, stage_item_info

from pathlib import Path

ROOT = REPO_ROOT
FLIPS_TOKENS = [(NAME, "name"), (RUN, "profitPerRun"), (TOTAL, "totalProfit")]
CANT_TOKENS = [(NAME, "name"), (TOTAL, "totalProfit"), (SHORT, "goldShort")]
SAVED_KEY = {FLIPS: "flips", CANT: "cantAfford"}

# the first click on a column, and the second (the reverse), on BOARD_A (see auctionflipper_sort.py)
FIRST = [
    (FLIPS, NAME, [ASH, IRON, MOSS]),
    (FLIPS, RUN, [IRON, ASH, MOSS]),
    (FLIPS, TOTAL, [IRON, MOSS, ASH]),
    (CANT, NAME, [CANDLE, EMBER, WICK]),
    (CANT, TOTAL, [EMBER, WICK, CANDLE]),
    (CANT, SHORT, [EMBER, CANDLE, WICK]),
]
SECOND = [
    (FLIPS, NAME, [MOSS, IRON, ASH]),
    (FLIPS, RUN, [MOSS, ASH, IRON]),
    (FLIPS, TOTAL, [ASH, MOSS, IRON]),
    (CANT, NAME, [WICK, EMBER, CANDLE]),
    (CANT, TOTAL, [CANDLE, WICK, EMBER]),
    (CANT, SHORT, [WICK, CANDLE, EMBER]),
]
DEFAULT = {FLIPS: [IRON, ASH, MOSS], CANT: [EMBER, WICK, CANDLE]}
DEFAULT_KEYS = {w: keys(*ids) for w, ids in DEFAULT.items()}


def _ids(a, which=FLIPS):
    return order(a, which)


# ── the headers ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("which,tokens", [(FLIPS, FLIPS_TOKENS), (CANT, CANT_TOKENS)])
def test_every_left_header_is_an_enabled_button_with_its_text_and_its_token(which, tokens):
    """[RED] D1: each header of the Flips list (Name, Profit / run, Total profit) and the Can't
    afford list (Name, Total profit, Gold short) is an enabled sort button with its own text (never
    blank: a custom sort order built through an `Add*Column` would be) and the field-name token."""
    a = board()
    hs = list_headers(a, which)
    assert [(h["headerText"], h["sortOrder"]) for h in hs] == tokens
    assert all(h["enabled"] and h["headerText"] for h in hs)


def test_each_left_list_has_its_own_sort_owner_and_not_the_tab():
    """[RED] D1: one owner within a list, a different owner for the other list, neither the tab
    (one owner for both lists would make a click on one list sort the other)."""
    a = board()
    owners = {w: {c["ownerId"] for c in list_columns(a, w)} for w in (FLIPS, CANT)}
    assert all(len(o) == 1 for o in owners.values()), owners
    assert owners[FLIPS] != owners[CANT], "the two lists share one sort owner"
    for w in (FLIPS, CANT):
        assert not any(c["ownerIsTab"] for c in list_columns(a, w)), f"{w}: the owner is the tab"
        assert all(c["ownerId"] == c["cellOwnerId"] for c in list_columns(a, w)), \
            f"{w}: the cells and the header have different owners"


@pytest.mark.parametrize("which", [FLIPS, CANT])
def test_the_sort_owner_provides_what_blizzards_headers_and_cells_ask_of_it(which):
    """[RED] D1: `RegisterHeader`, `SetSortOrder`, `GetSortOrderState`, and `GetAuctionHouseFrame`
    (Blizzard's cells still ask their owner for the auction house frame), which answers it."""
    a = board()
    contract = owner_contract(a, which)
    assert contract, "arrange: the list must have columns"
    for c in contract:
        assert c == {"registerHeader": True, "setSortOrder": True, "getSortOrderState": True,
                     "getAuctionHouseFrame": True, "frameOk": True}


@pytest.mark.parametrize("which", [FLIPS, CANT])
def test_before_any_click_no_arrow_shows_and_the_order_is_the_default(which):
    """[GUARD] D1: no arrow shows while the list is in its default order. (Green today because
    nothing sorts yet; stays green as the statement of the default.)"""
    a = board()
    assert all(v is None for v in arrows(a, which).values())
    assert order(a, which) == DEFAULT_KEYS[which]


def test_the_right_panes_headers_stay_disabled_and_a_click_on_one_changes_nothing():
    """[GUARD] D1/D2: the auctions list is not sorted (Buy takes its cheapest first): Price,
    Profit, Available are disabled, arrowless, and a click on one is swallowed."""
    a = board()
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    before = (list_entries(a, "auctions"), order(a), order(a, CANT))
    hs = list_headers(a, "auctions")
    assert [h["headerText"] for h in hs] == ["Price", "Profit", "Available"]
    assert all(not h["enabled"] and h["arrow"] is None for h in hs)
    for h in hs:
        assert header_click(a, "auctions", h["headerText"], allow_disabled=True) is False
    assert (list_entries(a, "auctions"), order(a), order(a, CANT)) == before


# ── clicks ─────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("which,header,ids", FIRST)
def test_a_first_click_sorts_by_the_column_and_shows_its_arrow(which, header, ids):
    """[RED] D1: money columns highest first, Name A to Z; the arrow shows "sorted" on that column
    only (BOARD_A, gold 300)."""
    a = board()
    click_header(a, which, header)
    assert order(a, which) == keys(*ids)
    assert arrows(a, which) == {h: ("sorted" if h == header else None)
                                for h in arrows(a, which)}


@pytest.mark.parametrize("which,header,ids", SECOND)
def test_a_second_click_on_the_same_column_reverses_the_direction(which, header, ids):
    """[RED] D1: money columns lowest first, Name Z to A; the arrow reads "reversed"."""
    a = board()
    click_header(a, which, header)
    click_header(a, which, header)
    assert order(a, which) == keys(*ids)
    assert arrows(a, which)[header] == "reversed"


def test_the_same_column_toggles_forever_and_never_returns_to_the_default_order():
    """[RED] D1: Total profit three times over: sorted, reversed, sorted again; the default order
    [Iron, Ash, Moss] never comes back by clicking."""
    a = board()
    seen = []
    for _ in range(4):
        click_header(a, FLIPS, TOTAL)
        seen.append((order(a), arrows(a, FLIPS)[TOTAL]))
    assert seen == [(keys(IRON, MOSS, ASH), "sorted"), (keys(ASH, MOSS, IRON), "reversed"),
                    (keys(IRON, MOSS, ASH), "sorted"), (keys(ASH, MOSS, IRON), "reversed")]
    assert all(o != DEFAULT_KEYS[FLIPS] for o, _ in seen)


def test_another_column_starts_at_its_first_direction_and_clears_the_old_arrow():
    """[RED] D1: Total profit clicked twice (reversed), then Name: Name A to Z (sorted), the
    Total profit arrow gone; Total profit again starts at highest first, not where it left off."""
    a = board()
    click_header(a, FLIPS, TOTAL)
    click_header(a, FLIPS, TOTAL)
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(ASH, IRON, MOSS)
    assert arrows(a, FLIPS) == {NAME: "sorted", RUN: None, TOTAL: None}
    click_header(a, FLIPS, TOTAL)
    assert order(a) == keys(IRON, MOSS, ASH)
    assert arrows(a, FLIPS) == {NAME: None, RUN: None, TOTAL: "sorted"}


def test_name_sorts_a_to_z_ignoring_case():
    """[RED] D1: "apple", "Banana", "cherry": apple, Banana, cherry (byte order would put the
    capital first); the default is the profit order [cherry, Banana, apple]."""
    apple, banana, cherry = 9111, 9112, 9113
    names = {apple: "apple", banana: "Banana", cherry: "cherry"}
    link = {i: forever_link(i, n) for i, n in names.items()}
    a = board([(link[apple], 1, 300), (link[banana], 1, 200), (link[cherry], 1, 100)],
              money=10_000, kinds={i: False for i in names}, vendor={i: 1000 for i in names})
    assert order(a) == keys(cherry, banana, apple), "arrange: the default is the profit order"
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(apple, banana, cherry)


def test_name_is_the_plain_name_without_item_level_or_colour_and_ties_keep_the_default_order():
    """[RED] D1/D2: two variants of "Plain Ring" at item levels 30 and 20 (an epic, so their
    names read "(30)" / "(20)" in colour) and "Aardvark" (white): Name A to Z is [Aardvark, 30, 20]
    (the variants tie on the plain name and keep the default order, which is not their displayed
    names' order), and Z to A is [30, 20, Aardvark] (the tie is never reversed)."""
    hi = forever_link(9120, "Plain Ring", bonus=(12723,))
    lo = forever_link(9120, "Plain Ring", bonus=(12724,))
    aard = forever_link(9121, "Aardvark")
    a = board([(hi, 1, 100), (lo, 1, 200), (aard, 1, 100)], money=10_000,
              kinds={9120: False, 9121: False}, vendor={9120: 1000, 9121: 500},
              levels={hi: 30, lo: 20}, quality={9120: 4, 9121: 1})
    hi_key, lo_key, aard_key = "9120:30:14303", "9120:20:14302", "9121:1:0"
    assert order(a) == [hi_key, lo_key, aard_key], "arrange: the default is the profit order"
    click_header(a, FLIPS, NAME)
    assert order(a) == [aard_key, hi_key, lo_key]
    click_header(a, FLIPS, NAME)
    assert order(a) == [hi_key, lo_key, aard_key]


def test_equal_figures_keep_the_default_order_in_both_directions():
    """[RED] D2: BOARD_T, Total profit 900 / 600 / 600: Ash and Fig tie, and the default order
    (Ash's run 600 above Fig's 500) breaks it in both directions, never [Fig, Ash, Iron]."""
    a = board(BOARD_T)
    assert order(a) == keys(IRON, ASH, FIG), "arrange: the default order"
    click_header(a, FLIPS, TOTAL)
    assert order(a) == keys(IRON, ASH, FIG)
    click_header(a, FLIPS, TOTAL)
    assert order(a) == keys(ASH, FIG, IRON)


def test_profit_per_run_sorts_by_the_gold_at_the_click():
    """[RED] D2 (L3 T9): staged at 300 gold the run order is [Iron 900, Ash 600, Moss 416]; with
    10,000 gold at the click Moss's run is 870, and the click sorts [Iron, Moss, Ash] by the
    figures the rows show now. The second click is the exact reverse."""
    a = board()
    a.set_money(10_000)
    click_header(a, FLIPS, RUN)
    assert order(a) == keys(IRON, MOSS, ASH)
    assert [e["profitPerRun"] for e in list_entries(a)] == [900, 870, 600]
    click_header(a, FLIPS, RUN)
    assert order(a) == keys(ASH, MOSS, IRON)


def test_the_two_lists_sort_independently_even_under_the_same_header_text():
    """[RED] D1 (L3 T11): Total profit on both lists is two columns with one text. Clicking it on
    Flips leaves Can't afford in its default order with no arrow; clicking it on Can't afford then
    changes only that list; each toggles on its own."""
    a = board()
    click_header(a, FLIPS, TOTAL)
    assert order(a) == keys(IRON, MOSS, ASH)
    assert order(a, CANT) == DEFAULT_KEYS[CANT] and arrows(a, CANT)[TOTAL] is None
    click_header(a, CANT, TOTAL)
    click_header(a, CANT, TOTAL)
    assert order(a, CANT) == keys(CANDLE, WICK, EMBER)
    assert order(a) == keys(IRON, MOSS, ASH) and arrows(a, FLIPS)[TOTAL] == "sorted"


def test_a_click_on_an_empty_list_is_kept_and_orders_the_rows_when_they_come():
    """[RED] D1: no scan yet, Total profit clicked on the (empty) Flips list; the scan that lands
    is ordered [Iron, Moss, Ash], not the default [Iron, Ash, Moss]."""
    a = boot_variants(money=300)
    for i, is_commodity in KINDS.items():
        stage_item_key_info(a, i, is_commodity)
    show_ah(a)
    assert order(a) == []
    click_header(a, FLIPS, TOTAL)
    stage_scan(a, BOARD_A, vendor=VENDOR)
    assert order(a) == keys(IRON, MOSS, ASH)
    assert arrows(a, FLIPS)[TOTAL] == "sorted"


def test_the_reverse_of_twelve_distinct_totals_is_the_exact_mirror():
    """[RED] D1/D2: twelve flips whose totals all differ, scanned in a shuffled order: the
    first click is by total (highest first), the second its exact mirror (no row lost or doubled,
    which a comparator that is not strict could do)."""
    ids = [9301 + i for i in range(12)]
    links = {i: forever_link(i, f"Piece {chr(65 + n)}") for n, i in enumerate(ids)}
    buyout = {i: 100 + 7 * n for n, i in enumerate(ids)}     # total margin 900 - 7n
    scan = [(links[ids[(n * 5) % 12]], 1, buyout[ids[(n * 5) % 12]]) for n in range(12)]
    a = board(scan, money=10_000, kinds={i: False for i in ids}, vendor={i: 1000 for i in ids})
    click_header(a, FLIPS, TOTAL)
    first = order(a)
    assert first == keys(*ids)
    click_header(a, FLIPS, TOTAL)
    assert order(a) == first[::-1]


def test_a_single_row_sorts_without_error_and_shows_the_arrow():
    """[RED] D1: one flip: both clicks leave it, the arrow toggles."""
    a = board([(LINK[IRON], 1, 100)], kinds={IRON: False}, vendor={IRON: 1000})
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(IRON) and arrows(a, FLIPS)[NAME] == "sorted"
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(IRON) and arrows(a, FLIPS)[NAME] == "reversed"


# ── selection and what a click leaves alone ───────────────────────────────────────────────────
def test_a_click_keeps_the_chosen_flip_its_auctions_the_highlight_and_the_armed_auction():
    """[RED] D1 (L3 T29): Iron chosen and answered with one auction; Name moves it from row 1 to
    row 2; the selection follows the row, the right pane and the armed auction are as they were,
    no search was sent, and Buy still bids that auction."""
    a = board()
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    lookups = (len(browse_query_calls(a)), len(search_query_calls(a)))
    lines = list_entries(a, "auctions")
    assert lines, "arrange: the right pane holds the answer"
    click_header(a, FLIPS, NAME)
    assert order(a) == keys(ASH, IRON, MOSS)
    assert selected_index(a) == 2
    assert list_highlighted(a, FLIPS) == [False, True, False]
    assert list_entries(a, "auctions") == lines
    assert (len(browse_query_calls(a)), len(search_query_calls(a))) == lookups
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    assert modern_bid_calls(a) == [{"auctionID": 1, "amount": 100}]


def test_a_click_on_a_row_under_a_chosen_order_resolves_the_row_by_its_key():
    """[RED] D1 (L3 T30, L2 I-2): under Name the first row is Ash, which sits at board index 2 by
    default; clicking it searches Ash and selects it, not whatever the default order had first."""
    a = board()
    click_header(a, FLIPS, NAME)
    assert click_row(a, 1)
    assert search_query_calls(a)[-1]["itemKey"]["itemID"] == ASH
    assert selected_index(a) == 1
    assert list_highlighted(a, FLIPS) == [True, False, False]


def test_a_held_quote_survives_a_click_and_confirms_exactly_once():
    """[RED] D1: a quote for 5 Moss is held (price 40 each); Total profit moves Moss from row 3 to
    row 2; nothing is cancelled, the selection follows, and one Buy confirms the one quote."""
    a = board()
    a.set_money(200)
    stage_item_info(a, MOSS, stack_count=1000)
    stage_container_free_slots(a, 0, 50)
    click_row(a, order(a).index(key(MOSS)) + 1)   # the search (ADR 0621 D1)
    answer_with_own_listings(a, MOSS)
    click_row(a, order(a).index(key(MOSS)) + 1)   # the quote
    assert commodity_start_calls(a)[-1]["quantity"] == 5, "arrange: a 5 unit quote is requested"
    fire_commodity_price_updated(a, 40, 200)
    click_header(a, FLIPS, TOTAL)
    assert order(a) == keys(IRON, MOSS, ASH) and selected_index(a) == 2
    assert commodity_cancel_call_count(a) == 0
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    assert len(commodity_confirm_calls(a)) == 1
    assert commodity_confirm_calls(a)[0]["quantity"] == 5
    fire_commodity_purchase_succeeded(a)


def test_a_header_click_on_the_cant_afford_list_leaves_the_flips_list_and_selection_alone():
    """[RED] D1: Moss chosen on Flips; a sort of the other list changes neither the Flips order,
    its selection nor its highlight."""
    a = board()
    click_row(a, 3)
    before = (order(a), selected_index(a), list_highlighted(a, FLIPS))
    click_mini_tab(a, CANT)
    click_header(a, CANT, SHORT)
    assert order(a, CANT) == keys(EMBER, CANDLE, WICK)
    assert (order(a), selected_index(a), list_highlighted(a, FLIPS)) == before


# ── restage, purchase and the remembered rows ─────────────────────────────────────────────────
def test_the_chosen_sort_survives_a_rescan_a_restage_and_a_close_and_reopen():
    """[RED] D3: Name chosen; a newer scan, a same-scan restage and a close and reopen all keep
    [Ash, Iron, Moss]."""
    a = board()
    click_header(a, FLIPS, NAME)
    rescan(a, BOARD_A, vendor=VENDOR)
    assert order(a) == keys(ASH, IRON, MOSS)
    restage(a)
    assert order(a) == keys(ASH, IRON, MOSS)
    reopen_ah(a)
    assert order(a) == keys(ASH, IRON, MOSS)
    assert arrows(a, FLIPS)[NAME] == "sorted"


def test_a_restage_sorts_profit_per_run_by_the_gold_it_stages_with_and_keeps_the_direction():
    """[RED] D2/D3: Profit / run clicked twice at 300 gold (lowest first [Moss 416, Ash 600, Iron
    900]); at 599 gold (still short of Wick's 600, so the board's rows stay the same) Moss's run is
    814 (300 + 290 + floor(280 x 4 / 5)), and the restage re-sorts by the new figures, still lowest
    first: [Ash, Moss, Iron]."""
    a = board()
    click_header(a, FLIPS, RUN)
    click_header(a, FLIPS, RUN)
    assert order(a) == keys(MOSS, ASH, IRON)
    a.set_money(599)
    restage(a)
    assert order(a) == keys(ASH, MOSS, IRON)


def test_the_gold_changing_alone_never_reorders_the_list():
    """[GUARD] D3: a gold change with no restage moves the Profit / run figures and not the order
    (0616 D3). (Written on the default order, which passes today; every sort test above carries the
    chosen order through a restage.)"""
    a = board()
    a.set_money(10_000)
    assert order(a) == keys(IRON, ASH, MOSS)
    assert [e["profitPerRun"] for e in list_entries(a)] == [900, 600, 870]


@pytest.mark.parametrize("header,expect", [(TOTAL, [IRON, MOSS, ASH]), (NAME, [ASH, IRON, MOSS])])
def test_a_landed_commodity_purchase_never_reorders_the_chosen_sort(header, expect):
    """[RED] D3 (0452 R7): buying all 5 units of Moss's cheapest listing drops its total from 870
    to 570, below Ash's 600; the row keeps its place under Total profit (and Name is unaffected)."""
    a = board()
    click_header(a, FLIPS, header)
    assert order(a) == keys(*expect), "arrange: the chosen order"
    buy_commodity_units(a, MOSS, 5, 40)
    entries = {e["rowKey"]: e for e in list_entries(a)}
    assert entries[key(MOSS)]["totalProfit"] == 570
    assert order(a) == keys(*expect)


def test_a_row_a_purchase_removes_leaves_the_rest_in_the_chosen_order():
    """[RED] D3: Total profit [Iron, Moss, Ash]; the one Iron auction is bought and confirmed: the
    list is [Moss, Ash]."""
    a = board()
    click_header(a, FLIPS, TOTAL)
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 1)
    assert order(a) == keys(MOSS, ASH)


def test_a_row_a_live_answer_puts_back_joins_the_end_until_the_next_click():
    """[RED] D3 (0322 R10): Iron is bought off the Total profit order; a later live answer puts it
    back at the END ([Moss, Ash, Iron], no sort on its own); the next header click sorts it in
    (Total profit again, lowest first: Ash 600, Iron's put-back margin 750, Moss 870)."""
    a = board()
    click_header(a, FLIPS, TOTAL)
    click_row(a, 1)
    answer(a, item_key(IRON, 1, 0), [auction(1, 100)])
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 1)
    assert order(a) == keys(MOSS, ASH)
    answer(a, item_key(IRON, 1, 0), [auction(2, 250)])    # affordable at 300 gold, margin 750
    assert order(a) == keys(MOSS, ASH, IRON)
    click_header(a, FLIPS, TOTAL)
    assert order(a) == keys(ASH, IRON, MOSS)


@pytest.mark.parametrize("via", ["reopen", "reload"])
@pytest.mark.parametrize("header,gold,expect", [
    (TOTAL, 300, [IRON, MOSS, ASH]),
    (RUN, 599, [IRON, MOSS, ASH]),
    (NAME, 300, [ASH, IRON, MOSS]),
])
def test_a_remembered_partly_bought_row_keeps_the_position_its_figure_before_the_take_gave(
        via, header, gold, expect):
    """[RED] D3 (0616 D4, L3 T26): 5 of Moss's 15 units are bought, so Moss reads total 570 (and a
    run of 570 at 599 gold), below Ash's 600, but the restage ranks it by its figure BEFORE the
    take (870): under Total profit and Profit / run it stays above Ash; Name is unaffected. Also
    through a /reload (the sort is saved, the take remembered)."""
    a = board()
    click_header(a, FLIPS, header)
    buy_commodity_units(a, MOSS, 5, 40)
    a.set_money(gold)
    (reopen_ah if via == "reopen" else reload_ah)(a)
    assert order(a) == keys(*expect)
    moss = {e["rowKey"]: e for e in list_entries(a)}[key(MOSS)]
    assert moss["totalProfit"] == 570


def test_a_remembered_partly_bought_cant_afford_row_keeps_its_gold_short_before_the_take():
    """[RED] D3: Dust (a commodity, 5 at 200 and 5 at 260) is bought off its cheap listing at 300
    gold; the gold then falls to 100 and the board restages. Dust now shows a gold short of 160
    (its 260 listing) but is ranked by the 100 it was short before the take (its 200 listing), below
    Pebble's 130 (Pebble, vendor 300, is worth 70 to Dust's 240, so the default order is [Dust,
    Pebble]): Gold short highest first is [Pebble, Dust], not [Dust, Pebble]."""
    dust, pebble = 9401, 9402
    link = {dust: forever_link(dust, "Dust"), pebble: forever_link(pebble, "Pebble")}
    a = board([(link[dust], 5, 200), (link[dust], 5, 260), (link[pebble], 1, 230)],
              kinds={dust: True, pebble: False}, vendor={dust: 100, pebble: 300})
    buy_commodity_units(a, dust, 5, 40)
    click_mini_tab(a, CANT)
    click_header(a, CANT, SHORT)
    a.set_money(100)
    reopen_ah(a)
    assert order(a, CANT) == keys(pebble, dust)
    assert [e["goldShort"] for e in list_entries(a, CANT)] == [130, 160]


# ── saving (D4) ───────────────────────────────────────────────────────────────────────────────
def test_the_sort_is_written_at_the_click_per_list_in_the_documented_shape():
    """[RED] D4: Total profit once on Flips, Name twice on Can't afford:
    `AuctionFlipperDB.sort = {flips = {column = "totalProfit", reverse = false},
    cantAfford = {column = "name", reverse = true}}`."""
    a = board()
    assert saved_sort(a) is None
    click_header(a, FLIPS, TOTAL)
    assert saved_sort(a) == {"flips": {"column": "totalProfit", "reverse": False}}
    click_header(a, CANT, NAME)
    click_header(a, CANT, NAME)
    assert saved_sort(a) == {"flips": {"column": "totalProfit", "reverse": False},
                             "cantAfford": {"column": "name", "reverse": True}}
    click_header(a, FLIPS, RUN)
    assert saved_sort(a)["flips"] == {"column": "profitPerRun", "reverse": False}


def test_a_click_writes_the_sort_with_no_saved_variables_table_yet():
    """[RED] D4: `AuctionFlipperDB` nil (a first run): a header click creates it with the sort.
    Before any click the list reads the default order and nothing is written."""
    a = board()
    seed_flipper_db(a, None)
    restage(a)
    assert order(a) == DEFAULT_KEYS[FLIPS] and flipper_db(a) is None
    click_header(a, FLIPS, NAME)
    assert saved_sort(a) == {"flips": {"column": "name", "reverse": False}}


@pytest.mark.parametrize("via", ["reopen", "reload"])
def test_both_lists_are_restored_independently_after_a_close_or_a_reload(via):
    """[RED] D4: Flips by Total profit reversed, Can't afford by Name; the order and the arrows
    come back after a close and reopen and after a /reload (read at Stage, never at file load),
    and the saved value is still what the clicks wrote."""
    a = board()
    click_header(a, FLIPS, TOTAL)
    click_header(a, FLIPS, TOTAL)
    click_header(a, CANT, NAME)
    saved = saved_sort(a)
    (reopen_ah if via == "reopen" else reload_ah)(a)
    assert order(a) == keys(ASH, MOSS, IRON)
    assert order(a, CANT) == keys(CANDLE, EMBER, WICK)
    assert arrows(a, FLIPS) == {NAME: None, RUN: None, TOTAL: "reversed"}
    assert arrows(a, CANT) == {NAME: "sorted", TOTAL: None, SHORT: None}
    assert saved_sort(a) == saved


def test_a_rebuilt_layout_reads_the_state_again_and_shows_the_arrow():
    """[RED] D1: the headers read `GetSortOrderState` when they are built (Blizzard's Init calls
    UpdateArrow), so a rebuilt layout still shows the arrow of the chosen sort."""
    a = board()
    click_header(a, FLIPS, NAME)
    rebuild_list_layout(a, FLIPS)
    assert arrows(a, FLIPS) == {NAME: "sorted", RUN: None, TOTAL: None}


def test_only_one_list_saved_leaves_the_other_in_its_default_order():
    """[RED] D4: a saved Flips sort and nothing for Can't afford: Can't afford is the default."""
    a = board()
    seed_flipper_db(a, {"sort": {"flips": {"column": "name", "reverse": False}}})
    restage(a)
    assert order(a) == keys(ASH, IRON, MOSS)
    assert order(a, CANT) == DEFAULT_KEYS[CANT]
    seed_flipper_db(a, {"sort": {"cantAfford": {"column": "goldShort", "reverse": False}}})
    restage(a)
    assert order(a) == DEFAULT_KEYS[FLIPS]
    assert order(a, CANT) == keys(EMBER, CANDLE, WICK)


BAD = [
    (FLIPS, {"column": "goldShort", "reverse": False}),    # a column the Flips list lacks
    (FLIPS, {"column": "avgProfit", "reverse": False}),    # a column no list has (any more)
    (FLIPS, {"column": 123, "reverse": False}),
    (FLIPS, {"column": {}, "reverse": False}),
    (FLIPS, {"column": "x", "reverse": False}),
    (FLIPS, {"column": "name", "reverse": "yes"}),
    (FLIPS, {"column": "name"}),
    (FLIPS, "a string"),
    (FLIPS, 42),
    (CANT, {"column": "profitPerRun", "reverse": False}),  # a column the Can't afford list lacks
    (CANT, {"column": "avgProfit", "reverse": False}),
    (CANT, {"column": 123, "reverse": False}),
    (CANT, {"column": {}, "reverse": False}),
    (CANT, {"column": "totalProfit", "reverse": "yes"}),
    (CANT, {"column": "totalProfit"}),
    (CANT, "a string"),
]


@pytest.mark.parametrize("bad_list,bad", BAD)
def test_a_saved_value_the_list_cannot_use_is_the_default_order_and_is_left_as_it_is(bad_list, bad):
    """[RED] D4: the bad value for one list reads that list in its default order with no error; the
    OTHER list's good saved sort (the control) is still applied; the bad value stays in the file
    until that list's next click, which then replaces it."""
    other = CANT if bad_list == FLIPS else FLIPS
    good = {"column": "name", "reverse": False}
    a = board()
    seed_flipper_db(a, {"sort": {SAVED_KEY[bad_list]: bad, SAVED_KEY[other]: good}})
    restage(a)
    assert order(a, bad_list) == DEFAULT_KEYS[bad_list]
    assert order(a, other) == keys(*([ASH, IRON, MOSS] if other == FLIPS else [CANDLE, EMBER, WICK]))
    assert saved_sort(a)[SAVED_KEY[bad_list]] == bad
    click_header(a, bad_list, NAME)
    assert saved_sort(a)[SAVED_KEY[bad_list]] == {"column": "name", "reverse": False}
    assert saved_sort(a)[SAVED_KEY[other]] == good


@pytest.mark.parametrize("sort", ["yes", 5, True, {"flips": "name"}, {"flips": 7, "cantAfford": "x"}])
def test_a_sort_that_is_not_a_table_of_the_two_lists_reads_both_in_the_default_order(sort):
    """[RED] D4: a malformed `sort` hides and reorders nothing, raises nothing, and is left; the
    first click then writes a usable one. (The positive control: a valid click works afterwards.)"""
    a = board()
    seed_flipper_db(a, {"sort": sort})
    restage(a)
    assert order(a) == DEFAULT_KEYS[FLIPS] and order(a, CANT) == DEFAULT_KEYS[CANT]
    assert flipper_db(a)["sort"] == sort
    click_header(a, FLIPS, NAME)
    assert saved_sort(a)["flips"] == {"column": "name", "reverse": False}


def test_a_restage_never_rewrites_the_saved_sort():
    """[RED] D4: the saved value is written at a click only. A seeded sort carrying an extra field
    is applied (the Can't afford control) and is byte for byte what it was after two restages and
    a reopen."""
    a = board()
    seeded = {"flips": {"column": "name", "reverse": True, "note": 1},
              "cantAfford": {"column": "goldShort", "reverse": False, "note": 2}}
    seed_flipper_db(a, {"sort": seeded})
    for go in (restage, restage, reopen_ah):
        go(a)
        assert order(a, CANT) == keys(EMBER, CANDLE, WICK), "arrange: the sort is applied"
        assert saved_sort(a) == seeded


def test_the_record_stays_intact_beside_the_sort_and_a_discarded_record_leaves_the_sort():
    """[RED] D4: a bought-units record and a sort sit side by side in `AuctionFlipperDB`; a newer
    scan discards the record (0456) and the sort remains and is applied."""
    a = board()
    click_header(a, FLIPS, TOTAL)
    buy_commodity_units(a, MOSS, 5, 40)
    assert record_of(a)["bought"] == {key(MOSS): 5}
    assert saved_sort(a) == {"flips": {"column": "totalProfit", "reverse": False}}
    a.g.MOCK_SET_MONEY(300)  # back to the stage gold: the buy left 200, which would drop Moss's dearer listings
    land_newer_scan(a)
    assert record_of(a) is None
    assert saved_sort(a) == {"flips": {"column": "totalProfit", "reverse": False}}
    assert order(a) == keys(IRON, MOSS, ASH)


def test_a_saved_sort_is_applied_at_the_first_stage_before_the_tab_exists():
    """[RED] D4: the scan lands with the auction house closed (the tab is built at the first show);
    the saved sort already orders `AuctionFlipper.candidates`, and the tab opens with the arrow."""
    a = boot_variants(money=300)
    for i, is_commodity in KINDS.items():
        stage_item_key_info(a, i, is_commodity)
    seed_flipper_db(a, {"sort": {"flips": {"column": "totalProfit", "reverse": False}}})
    stage_scan(a, BOARD_A, vendor=VENDOR)
    assert board_keys(a) == keys(IRON, MOSS, ASH)
    show_ah(a)
    assert order(a) == keys(IRON, MOSS, ASH)
    assert arrows(a, FLIPS)[TOTAL] == "sorted"


def test_the_toc_still_declares_the_one_saved_variables_line():
    """[GUARD] D4: the sort lives in `AuctionFlipperDB`, already declared beside `Ironledger_MarketDB`;
    no new saved variable."""
    toc = (ROOT / "addons" / "Ironledger_Market" / "Ironledger_Market.toc").read_text()
    lines = [ln for ln in toc.splitlines() if ln.startswith("## SavedVariables:")]
    assert lines == ["## SavedVariables: Ironledger_MarketDB, AuctionFlipperDB"]
