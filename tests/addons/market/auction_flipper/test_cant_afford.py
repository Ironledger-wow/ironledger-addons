"""ADR 0472 -- "The Vendor Flips window lists the flips you cannot afford". RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's binding plan (rulings R1-R5)
against `addons/Ironledger_Market/Features/AuctionFlipper.lua`, modern arm (Forever).

What is missing today: no `AuctionFlipper.unaffordable`, no `unaffordableHeading` /
`unaffordableHeader*` widgets and no `AuctionFlipperUnaffordableRow<i>` frames. Every
[RED] test first asserts the section CONTENT exists, so it fails on that assertion
(never on a harness error). [GUARD] tests pass now and must stay green.

Fixtures (copper): UA 7001 V=5000 [(1,3000)]; UB 7002 V=10000 [(2,6000)]; UC 7003
V=3000 [(1,2000),(1,2500),(1,3000)] (the third is margin 0); F 7100 V=500 [(1,200)]
(affordable at G=1000); F2 7101 V=20 [(3,30)] (a commodity to buy).
"""
from __future__ import annotations

import pytest

from tests.auctionflipper_tab import list_columns, list_entries
from tests.ironledger_market_mock import set_realm_id
from tests.suite_defaults import REALM_ID
from tests.addons.market.auction_flipper.auctionflipper_board import (
    boot,
    buy_commodity,
    item_bags,
    ids,
    restage,
    stage_board,
)
from tests.auctionflipper_mock import (
    buy_button_enabled,
    buy_button_label,
    click_row,
    click_urow,
    row_count_text,
    row_price_text,
    row_highlighted,
    row_profit_text,
    row_total_profit_text,
    scan_summary_text,
    search_query_calls,
    state_line_text,
    unaffordable_ids,
    unaffordable_rows,
    urow_has_click_script,
    urow_shown,
    urow_text,
)

UA, UB, UC, F, F2 = 7001, 7002, 7003, 7100, 7101
BASE_HEIGHT = 448
PITCH = 22
MAX_ROWS = 14
FIELDS = ["nameText", "goldShortText", "countText", "priceText", "profitText",
          "totalProfitText"]
HEADERS = ["unaffordableHeaderItem", "unaffordableHeaderGoldShort",
           "unaffordableHeaderCount", "unaffordableHeaderPrice",
           "unaffordableHeaderProfit", "unaffordableHeaderTotalProfit"]
ITEM_UA = (UA, "Ash Ring", 5000, [(1, 3000)])
ITEM_UB = (UB, "Bone Helm", 10000, [(2, 6000)])
ITEM_UC = (UC, "Cloth Cape", 3000, [(1, 2000), (1, 2500), (1, 3000)])
ITEM_F = (F, "Flip Dagger", 500, [(1, 200)])
ITEM_F2 = (F2, "Flip Wand", 20, [(3, 30)])
WORLD_W = [ITEM_UA, ITEM_UB, ITEM_UC, ITEM_F]
RED = (1, 0.1, 0.1)
GREEN = (0.25, 1.0, 0.25)


def _world(items=None, gold=1000):
    a = boot()
    a.set_money(gold)
    stage_board(a, items if items is not None else WORLD_W)
    return a


def _rescan(a, items):
    """A NEWER scan of `items` at the current gold."""
    a.set_time(int(a.g.GetServerTime()) + 1000)
    stage_board(a, items)


def _usection(a):
    """The section as rendered: [(name, short, count, price, profit, total), ...] for
    every SHOWN row frame, in slot order."""
    out = []
    for i in range(1, MAX_ROWS + 1):
        if urow_shown(a, i) is not True:
            continue
        out.append(tuple(urow_text(a, i, f) for f in FIELDS))
    return out


def _cols(a):
    """Section rows without the name column: (short, count, price, profit, total)."""
    return [r[1:] for r in _usection(a)]


def _need_section(a):
    """RED anchor: the section must exist with at least one shown row."""
    assert unaffordable_rows(a), "the section is missing: AuctionFlipper.unaffordable is empty"
    assert urow_shown(a, 1) is True, "no section row frame is shown"


def _flips_snapshot(a):
    return [(i, row_count_text(a, n), row_price_text(a, n), row_profit_text(a, n),
             row_total_profit_text(a, n)) for n, i in enumerate(ids(a), start=1)]


def _section_state(a):
    return (unaffordable_ids(a), _usection(a))


def _many(n, base_id=7200):
    """n distinct-total unaffordable items: totals strictly increasing with index."""
    return [(base_id + i, f"Zed{i:02d}", 10000 + 100 * i, [(1, 5000)])
            for i in range(1, n + 1)]


# ── content ──────────────────────────────────────────────────────────────────────

def test_the_section_lists_exactly_the_unaffordable_items_by_total_profit():
    """[RED] 1: World W at 1000c: UB, UA, UC in that order with every column; slot 4 empty."""
    a = _world()
    assert ids(a) == [F]
    assert unaffordable_ids(a) == [UB, UA, UC]
    assert _cols(a) == [
        ("50s 0c", "2", "30s 0c", "+70s 0c", "+1g 40s 0c"),
        ("20s 0c", "1", "30s 0c", "+20s 0c", "+20s 0c"),
        ("10s 0c", "2", "20s 0c", "+10s 0c", "+15s 0c"),
    ]
    for want, row in zip(["Bone Helm", "Ash Ring", "Cloth Cape"], _usection(a)):
        assert want in row[0]
    assert urow_shown(a, 4) is False
    assert urow_text(a, 4, "nameText") == ""


def test_gold_short_follows_the_cheapest_per_unit_listing_not_the_lowest_buyout():
    """[RED] 2: V=3000 [(3,6000),(1,2500)] at 1000c: the 3@6000 listing is 2000 each, so
    short is 6000-1000 = 50s 0c (not 25-10 = 15s); count 4, total 3000+500."""
    a = _world([(7010, "Mixed Stack", 3000, [(3, 6000), (1, 2500)])])
    _need_section(a)
    assert _cols(a) == [("50s 0c", "4", "20s 0c", "+10s 0c", "+35s 0c")]


def test_large_values_render_as_gold_silver_copper():
    """[RED] 3: V=3,000,000 [(1,2,500,000)] at 0c: short 250g 0s 0c, total +50g 0s 0c."""
    a = _world([(7011, "Royal Crown", 3000000, [(1, 2500000)])], gold=0)
    _need_section(a)
    row = _cols(a)[0]
    assert row[0] == "250g 0s 0c"
    assert row[4] == "+50g 0s 0c"


@pytest.mark.parametrize("gold,buyout,short", [(100, 105, "5c"), (100, 200, "1s 0c")])
def test_small_gold_short_boundaries(gold, buyout, short):
    """[RED] 3: shorts of 5c and 100c read through the money format."""
    a = _world([(7012, "Small Gap", 1000, [(1, buyout)])], gold=gold)
    _need_section(a)
    assert _cols(a)[0][0] == short


def test_an_item_with_one_affordable_and_one_unaffordable_listing_is_only_a_flip():
    """[GUARD] 4: V=5000 [(1,500),(1,3000)] at 1000c is a flips-list item, never listed."""
    a = _world([(7013, "Half Reach", 5000, [(1, 500), (1, 3000)])])
    assert ids(a) == [7013]
    assert 7013 not in unaffordable_ids(a)


def test_below_margin_only_and_no_buyout_only_items_are_never_listed():
    """[GUARD] 5: a listing at vendor value and a no-buyout listing, at 0c, never list."""
    a = _world([(7014, "Even Money", 100, [(1, 100)]),
                (7015, "Bid Only", 5000, [(1, 0)])], gold=0)
    assert unaffordable_ids(a) == []
    assert ids(a) == []


def test_a_below_margin_listing_beside_an_unaffordable_one_is_ignored():
    """[RED] 6: V=3000 [(1,3500) below margin, (1,2000)] at 1000c: count 1, total +10s."""
    a = _world([(7016, "Mixed Bag", 3000, [(1, 3500), (1, 2000)])])
    _need_section(a)
    assert _cols(a) == [("10s 0c", "1", "20s 0c", "+10s 0c", "+10s 0c")]


def test_a_no_buyout_listing_beside_an_unaffordable_one_is_ignored():
    """[RED] 7: V=3000 [(1,0) no buyout, (1,2000)] at 1000c: count 1, short 10s 0c."""
    a = _world([(7017, "Bid Beside", 3000, [(1, 0), (1, 2000)])])
    _need_section(a)
    assert _cols(a) == [("10s 0c", "1", "20s 0c", "+10s 0c", "+10s 0c")]


def test_gold_equal_to_the_buyout_is_affordable_and_one_less_is_listed_short_1c():
    """[RED] 8: at 2000c a 2000c buyout is a flip; at 1999c it is listed, short 1c."""
    item = [(7018, "Edge Case", 5000, [(1, 2000)])]
    a = _world(item, gold=2000)
    assert ids(a) == [7018] and unaffordable_ids(a) == []
    b = _world(item, gold=1999)
    assert ids(b) == []
    _need_section(b)
    assert unaffordable_ids(b) == [7018]
    assert _cols(b)[0][0] == "1c"


def test_a_multi_listing_commodity_sums_units_and_margins():
    """[RED] 9: V=20 C(2@38) A(3@30) B(4@64) at 0c: count 9, total +48c, price each 10c,
    profit each +10c, short 30c (the 3@30 listing's whole buyout)."""
    a = _world([(3500, "Test Belt", 20, [(2, 38), (3, 30), (4, 64)])], gold=0)
    _need_section(a)
    assert _cols(a) == [("30c", "9", "10c", "+10c", "+48c")]


@pytest.mark.parametrize("items,line", [
    ([ITEM_UA, ITEM_UB, ITEM_UC], "No flips you can afford (3 need more gold)."),
    ([ITEM_UA], "No flips you can afford (1 needs more gold)."),
])
def test_the_summary_line_is_unchanged(items, line):
    """[GUARD] 10: the 0323 summary still counts the unaffordable items."""
    a = _world(items)
    assert line in scan_summary_text(a)


def test_no_section_text_carries_a_float_artifact_or_an_em_dash():
    """[RED] 11 (ADR 0613): every can't-afford entry amount is an exact whole integer (the
    coin display formats it, so no float artifact can reach the screen) and no header text
    carries an em dash or a float artifact."""
    a = _world(WORLD_W + [(7019, "Royal Crown", 3000000, [(1, 2500000)])])
    _need_section(a)
    entries = list_entries(a, "cant_afford")
    assert entries, "arrange: the section must have entries"
    for e in entries:
        for k in ("goldShort", "priceEach", "profitEach", "totalProfit", "totalQuantity"):
            assert type(e[k]) is int, (k, e[k])
    for col in list_columns(a, "cant_afford"):
        low = col["headerText"].lower()
        for bad in (".", "nan", "inf", "e+", "—"):
            assert bad not in low, f"{bad!r} in header {col['headerText']!r}"


# ── order and size ───────────────────────────────────────────────────────────────

def test_sixteen_items_keep_all_in_the_list_and_show_fourteen():
    """[RED] 12 (ADR 0613): 16 distinct totals: the public list holds all 16 sorted desc, and
    the tab's scrolling list holds all 16 entries (no 14-row cut, no window height)."""
    items = _many(16)
    a = _world(items)
    _need_section(a)
    rows = unaffordable_rows(a)
    assert len(rows) == 16
    totals = [r["totalMargin"] for r in rows]
    assert totals == sorted(totals, reverse=True)
    # The tab's list is a scrolling Blizzard list: every entry is in it, none is cut at 14.
    assert len(list_entries(a, "cant_afford")) == 16
    assert list_entries(a, "cant_afford")[0]["rowKey"] == rows[0]["rowKey"]


def test_order_is_by_total_profit_not_gold_short():
    """[RED] 13: totals A 3000 > B 2000 > C 1000 while shorts are A 1000, B 7000, C 3000."""
    items = [(7021, "Order C", 5000, [(1, 4000)]),
             (7022, "Order B", 10000, [(1, 8000)]),
             (7023, "Order A", 5000, [(1, 2000)])]
    a = _world(items)
    _need_section(a)
    assert unaffordable_ids(a) == [7023, 7022, 7021]
    assert [r["goldShort"] for r in unaffordable_rows(a)] == [1000, 7000, 3000]


def test_equal_totals_keep_catalog_first_seen_order_across_restages_and_reload():
    """[RED] 14: equal totals scanned 7013..: order 7033, 7031, 7032; a bigger total goes
    first; stable over 3 restages and after a reload."""
    items = [(7033, "Tie C", 5000, [(1, 3000)]),
             (7031, "Tie A", 5000, [(1, 3000)]),
             (7032, "Tie B", 5000, [(1, 3000)]),
             (7034, "Tie Big", 6000, [(1, 3000)])]
    a = _world(items)
    want = [7034, 7033, 7031, 7032]
    assert unaffordable_ids(a) == want
    for _ in range(3):
        restage(a)
        assert unaffordable_ids(a) == want
    a.reload()
    a.set_money(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    assert unaffordable_ids(a) == want


# ── transitions ──────────────────────────────────────────────────────────────────

def test_the_section_appears_and_disappears_across_scans():
    """[RED] 15 (ADR 0613): F only -> no entries; + UA -> one entry; UA gone -> none; UA
    back -> one again (the list's entries, not a window height)."""
    a = _world([ITEM_F])
    assert list_entries(a, "cant_afford") == []
    _rescan(a, [ITEM_F, ITEM_UA])
    _need_section(a)
    assert len(list_entries(a, "cant_afford")) == 1
    _rescan(a, [ITEM_F])
    assert list_entries(a, "cant_afford") == []
    assert urow_shown(a, 1) is not True
    _rescan(a, [ITEM_F, ITEM_UA])
    assert len(list_entries(a, "cant_afford")) == 1


def test_repeated_show_events_do_not_duplicate_or_reorder():
    """[RED] 17: three AUCTION_HOUSE_SHOW, a close and a show change nothing."""
    a = _world()
    _need_section(a)
    before = _section_state(a)
    for _ in range(3):
        a.fire("AUCTION_HOUSE_SHOW")
    a.fire("AUCTION_HOUSE_CLOSED")
    a.fire("AUCTION_HOUSE_SHOW")
    assert _section_state(a) == before


def test_a_gold_change_without_a_restage_leaves_both_lists_unchanged():
    """[RED] 18: set_money(2500) then (0) with no restage: section and flips list stay."""
    a = _world()
    _need_section(a)
    before = (_section_state(a), _flips_snapshot(a))
    a.set_money(2500)
    assert (_section_state(a), _flips_snapshot(a)) == before
    a.set_money(0)
    assert (_section_state(a), _flips_snapshot(a)) == before


def test_a_restage_after_gold_rises_moves_items_to_the_flips_list():
    """[RED] 19: 2500c -> UC is a flip, shorts UB 35s / UA 5s; 6000c -> section hidden;
    back to 1000c -> World W exactly."""
    a = _world()
    original = _section_state(a)
    a.set_money(2500)
    a.fire("AUCTION_HOUSE_SHOW")
    assert ids(a) == [UC, F]
    assert unaffordable_ids(a) == [UB, UA]
    assert [r[0] for r in _cols(a)] == ["35s 0c", "5s 0c"]
    a.set_money(6000)
    a.fire("AUCTION_HOUSE_SHOW")
    assert unaffordable_ids(a) == []
    assert urow_shown(a, 1) is not True
    assert list_entries(a, "cant_afford") == []
    a.set_money(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    assert unaffordable_ids(a) == original[0]
    assert _section_state(a) == original
    _need_section(a)


def test_a_newly_landed_scan_uses_the_current_gold():
    """[RED] 20: gold rises to 2500 and a NEWER scan lands: shorts follow 2500."""
    a = _world()
    _need_section(a)
    a.set_money(2500)
    _rescan(a, WORLD_W)
    assert unaffordable_ids(a) == [UB, UA]
    assert [r[0] for r in _cols(a)] == ["35s 0c", "5s 0c"]


def test_a_realm_mismatch_empties_the_section_and_the_realm_back_restores_it():
    """[RED] 21: a different realm clears and hides it; back returns it."""
    a = _world()
    _need_section(a)
    original = _section_state(a)
    set_realm_id(a, REALM_ID + 1)   # ADR 0481: another realm is another realm id
    a.fire("AUCTION_HOUSE_SHOW")
    assert unaffordable_ids(a) == []
    assert urow_shown(a, 1) is not True
    assert list_entries(a, "cant_afford") == []
    set_realm_id(a, REALM_ID)
    a.fire("AUCTION_HOUSE_SHOW")
    assert _section_state(a) == original


def test_no_scan_after_a_landed_scan_clears_the_section():
    """[RED] 22: the scanner answering no_scan (its GetScanState replaced) empties it."""
    a = _world()
    _need_section(a)
    a.lua.execute('Ironledger_Market.GetScanState = function() return { state = "no_scan" } end')
    a.fire("AUCTION_HOUSE_SHOW")
    assert unaffordable_ids(a) == []
    assert urow_shown(a, 1) is not True
    assert list_entries(a, "cant_afford") == []


# ── reload ───────────────────────────────────────────────────────────────────────

def test_a_reload_restores_the_same_section():
    """[RED] 23: ids and texts come back after a /reload (money set explicitly)."""
    a = _world()
    _need_section(a)
    before = _section_state(a)
    a.reload()
    a.set_money(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    assert _section_state(a) == before


def test_a_reload_with_different_gold_recomputes_gold_short():
    """[RED] 24: after a reload at 2500c, UB is short 35s 0c and UA 5s 0c."""
    a = _world()
    _need_section(a)
    a.reload()
    a.set_money(2500)
    a.fire("AUCTION_HOUSE_SHOW")
    assert unaffordable_ids(a) == [UB, UA]
    assert [r[0] for r in _cols(a)] == ["35s 0c", "5s 0c"]


# ── the flips list is unaffected ─────────────────────────────────────────────────

def test_the_flips_list_is_identical_with_and_without_the_section():
    """[RED] 25 (ADR 0613): the flips list's entries and columns, and the Buy button, are
    the same with and without the can't-afford section."""
    with_section = _world([ITEM_F, ITEM_UA, ITEM_UB])
    without = _world([ITEM_F])
    assert list_entries(without, "flips"), "arrange: the flips list must hold the flip"
    assert list_entries(with_section, "flips") == list_entries(without, "flips")
    assert list_columns(with_section, "flips") == list_columns(without, "flips")
    assert buy_button_label(with_section) == buy_button_label(without) == "Buy"


def test_section_rows_take_no_click_no_selection_and_no_tint():
    """[RED] 26: no selection callback, click_urow False, nothing selected, no search call,
    Buy state unchanged."""
    a = _world()
    _need_section(a)
    sel = (row_highlighted(a, 1), state_line_text(a))
    calls, buy = len(search_query_calls(a)), buy_button_enabled(a)
    for i in (1, 2, 3):
        assert urow_has_click_script(a, i) is False
        assert click_urow(a, i) is False
    assert (row_highlighted(a, 1), state_line_text(a)) == sel
    assert len(search_query_calls(a)) == calls
    assert buy_button_enabled(a) == buy


def test_a_commodity_buy_touches_only_its_own_row():
    """[RED] 27: buying F2 leaves the section texts unchanged."""
    a = _world(WORLD_W + [ITEM_F2])
    _need_section(a)
    before = _section_state(a)
    buy_commodity(a, F2, 3, 10)
    assert _section_state(a) == before


def _flip_items(n):
    return [(7300 + i, f"Flip{i:02d}", 5000, [(1, 100 + i)]) for i in range(1, n + 1)]


def test_a_restage_treats_the_selection_as_it_does_without_the_section():
    """[GUARD] 30 (adjusted: the flipper keeps a flips-row selection across a restage today,
    so the guard pins that the section changes nothing about it): the selection highlight
    and state line after a restage equal those of a world with no section; the
    section list is as before."""
    outcomes = []
    for items in (WORLD_W, [ITEM_F]):
        a = _world(items)
        before = unaffordable_ids(a)
        item_bags(a, F)
        click_row(a, 1)
        a.fire("AUCTION_HOUSE_SHOW")
        assert unaffordable_ids(a) == before
        outcomes.append((row_highlighted(a, 1), state_line_text(a)))
    assert outcomes[0] == outcomes[1]


# ── remembered verdicts (R1) ─────────────────────────────────────────────────────

def test_a_remembered_gone_item_is_not_listed_and_a_newer_scan_brings_it_back():
    """[RED] 31: F2 bought out, gold drops to 5c, same scan restaged: not in the section
    nor the flips list; a NEWER scan lists it in the section."""
    a = _world([ITEM_F2])
    buy_commodity(a, F2, 3, 10)
    a.set_money(5)
    restage(a)
    assert F2 not in unaffordable_ids(a)
    assert F2 not in ids(a)
    _rescan(a, [ITEM_F2])
    _need_section(a)
    assert unaffordable_ids(a) == [F2]


def test_units_already_bought_come_off_an_unaffordable_row():
    """[RED] 32: X V=20 [(10,100)], 9 bought, then 5c and a same-scan restage: count 1,
    total +10c, price each 10c."""
    a = _world([(7051, "Bulk Item", 20, [(10, 100)])])
    buy_commodity(a, 7051, 9, 10)
    a.set_money(5)
    restage(a)
    _need_section(a)
    row = _cols(a)[0]
    assert (row[1], row[2], row[4]) == ("1", "10c", "+10c")


# ── look and geometry ────────────────────────────────────────────────────────────

def test_heading_and_header_texts_and_fonts():
    """[RED] 33 (ADR 0615 D3, amending 0613; ADR 0617 D6): the column headers read Name, Total
    profit and Gold short (the fonts are Blizzard's own list headers now)."""
    a = _world()
    _need_section(a)
    texts = ["Name", "Total profit", "Gold short"]
    assert [c["headerText"] for c in list_columns(a, "cant_afford")] == texts


