"""ADR 0616 -- "The Flips list ranks by profit per mailbox run". RED phase (`red-phase`, ADR
0139), authoring the orchestrator's ratified plan (design ensemble L2 + L3).

The REAL addon runs under the tab harness (`tests/auctionflipper_tab.py`). Every [RED] fails
because the feature is missing (no `profitPerRun` on an entry, no Profit / run column, the
list still ranked by total profit), never on a harness error; [GUARD] tests pass today and
must stay green.

Fixture rules the plan's numbers rest on (stated here because they bound what a row can hold):

* A Flips row only holds the listings affordable AT STAGE TIME (a listing whose whole buyout
  exceeds the gold is dropped from the row, even a commodity listing). So a live case boots with
  ample gold and lowers it with `set_money`; only the sort tests choose the stage gold on
  purpose.
* The mock never debits gold on a purchase, so a spec that wants the balance to fall after a
  buy calls `set_money` itself.
* `kinds={id: bool}` is set explicitly everywhere the kind matters (True = commodity).

Plan correction (reported): test 29's BIG row (100 units for 9000) is not affordable at the
plan's stage gold of 100, so it would never board. BIG here is a commodity of three 5-unit
listings (195 each, margin 305, total 915) staged with 200 gold, so one run buys
5 units (305) while the whole flip is 915; SMALL is an item worth 400. Run order is
[SMALL, BIG] (400 > 305), total order [BIG, SMALL] (915 > 400). Test 32's "BIG 1000" is 915.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings
from tests.auctionflipper_mock import (
    candidates,
    click_row,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    stage_container_free_slots,
)
from tests.auctionflipper_tab import (
    cell_text,
    close_ah,
    frame,
    list_columns,
    list_entries,
    money_cell_amounts,
    set_money,
    show_ah,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    LEGGINGS_LINK,
    LINEN,
    MONKEY,
    SWORD,
    answer,
    auction,
    boot_board,
    item_key,
    rescan,
)
from tests.ironledger_market_mock import forever_link, stage_item_info

LINEN_LINK = forever_link(LINEN, "Linen Cloth")
LINEN_KEY = item_key(LINEN, 1, 0)
AMPLE = 10_000
MONEY_TPL = "AuctionFlipperMoneyCellTemplate"

ITEM_KINDS = {LINEN: False}
COMMODITY_KINDS = {LINEN: True}

# The item fixture IA: A=1 for 10 (margin 90), B=5 for 200 (300), C=2 for 50 (150); vendor 100.
IA = [(LINEN_LINK, 1, 10), (LINEN_LINK, 5, 200), (LINEN_LINK, 2, 50)]
# The commodity fixture CP: P=10 for 80 (8 each, margin 920), Q=5 for 25 (5 each, margin 475).
CP = [(LINEN_LINK, 10, 80), (LINEN_LINK, 5, 25)]


def _board(listings, *, kinds=None, money=AMPLE, **kw):
    a = boot_board(listings, kinds=kinds, money=money, **kw)
    show_ah(a)
    return a


def _entry(a, which="flips"):
    (e,) = list_entries(a, which)
    return e


def _run(a):
    return _entry(a).get("profitPerRun")


def _runs_at(listings, kinds, golds, **kw):
    """The Profit / run of the one row after each gold in `golds` (set live, no restage)."""
    a = _board(listings, kinds=kinds, **kw)
    out = []
    for g in golds:
        set_money(a, g)
        out.append(_run(a))
    return out


def _names_order(a, which="flips"):
    return [e["rowKey"] for e in list_entries(a, which)]


def _buy_commodity_units(a, item_id, units, unit_price, row=1):
    """Drive one confirmed commodity buy of `units` at `unit_price` from board row `row`.
    A click on a row whose kind is known (`kinds` at boot) searches (ADR 0621 D1), the live
    answer (the row's own listings) arms it, and the next click asks for the quote, sized by the
    gold at that moment, so the gold is set to cover exactly `units` first: the buy is then
    the money-limited run the ADR describes. Leaves the gold at that amount (the mock never
    debits a purchase); the caller sets what it wants next."""
    set_money(a, units * unit_price)
    stage_item_info(a, item_id, stack_count=1000)
    stage_container_free_slots(a, 0, 50)
    click_row(a, row)
    answer_with_own_listings(a, item_id)
    click_row(a, row)
    assert commodity_start_calls(a)[-1]["quantity"] == units, "arrange: the buy plans exactly `units`"
    fire_commodity_price_updated(a, unit_price, unit_price * units)
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    assert commodity_confirm_calls(a)[-1]["quantity"] == units
    fire_commodity_purchase_succeeded(a)


# ── entry and columns ──────────────────────────────────────────────────────────────────────
def test_an_entry_carries_an_integer_profit_per_run_and_no_average():
    """[RED] D2: Linen (vendor 100) listed 5 for 200 with ample gold: the run buys all 5, 300."""
    a = _board([(LINEN_LINK, 5, 200)], kinds=ITEM_KINDS)
    e = _entry(a)
    assert e.get("profitPerRun") == 300
    assert type(e["profitPerRun"]) is int
    assert "avgProfit" not in e


def test_the_flips_columns_are_name_profit_per_run_and_total_profit_with_money_cells():
    """[RED] D1: Name, Profit / run (money cell, `profitPerRun`), Total profit (money cell,
    `totalProfit`); Can't afford carries Name, Total profit and Gold short (ADR 0617 D6)."""
    a = _board([(GORILLA, 1, 80)])
    flips = [(c["headerText"], c["cellTemplate"], c["extra"]) for c in list_columns(a, "flips")]
    assert flips == [("Name", "AuctionFlipperNameCellTemplate", ["name"]),
                     ("Profit / run", MONEY_TPL, ["profitPerRun"]),
                     ("Total profit", MONEY_TPL, ["totalProfit"])]
    cant = [(c["headerText"], c["cellTemplate"], c["extra"]) for c in list_columns(a, "cant_afford")]
    assert cant == [("Name", "AuctionFlipperNameCellTemplate", ["name"]),
                    ("Total profit", MONEY_TPL, ["totalProfit"]),
                    ("Gold short", MONEY_TPL, ["goldShort"])]


def test_the_profit_per_run_cell_shows_the_value_and_a_zero_renders():
    """[RED] D1/D2: the money cell on `profitPerRun` shows the entry's figure; a 0 (no gold)
    renders as a 0 amount without error."""
    a = _board([(LINEN_LINK, 5, 200)], kinds=ITEM_KINDS)
    assert money_cell_amounts(a, MONEY_TPL, "profitPerRun", _entry(a)) == [300]
    set_money(a, 0)
    e = _entry(a)
    assert e.get("profitPerRun") == 0
    assert money_cell_amounts(a, MONEY_TPL, "profitPerRun", e) == [0]
    assert cell_text(a, MONEY_TPL, "profitPerRun", e) == cell_text(a, MONEY_TPL, "totalProfit", {"totalProfit": 0})


# ── the item rule ──────────────────────────────────────────────────────────────────────────
def test_item_rule_ten_copper_buys_only_the_cheap_auction():
    """[RED] D2: gold 10 affords only A (10c, margin 90)."""
    assert _runs_at(IA, ITEM_KINDS, [10]) == [90]


def test_item_rule_two_hundred_takes_the_largest_margin_not_the_most_auctions():
    """[RED] D2: gold 200 takes B (300), not A + C (240)."""
    assert _runs_at(IA, ITEM_KINDS, [200]) == [300]


def test_item_rule_two_fifty_takes_b_then_c():
    """[RED] D2: gold 250: B (300, left 50), then C (150)."""
    assert _runs_at(IA, ITEM_KINDS, [250]) == [450]


def test_item_rule_two_forty_nine_takes_b_then_a_and_c_does_not_fit():
    """[RED] D2: gold 249: B (300, left 49), A (90, left 39), C (50) does not fit."""
    assert _runs_at(IA, ITEM_KINDS, [249]) == [390]


def test_item_rule_one_ninety_nine_cannot_afford_b_so_takes_c_and_a():
    """[RED] D2: gold 199: B is out; C (150, left 149), A (90)."""
    assert _runs_at(IA, ITEM_KINDS, [199]) == [240]


def test_item_rule_with_ample_gold_the_run_equals_the_total_profit():
    """[RED] D2: gold covers every auction: Profit / run equals Total profit (540)."""
    a = _board(IA, kinds=ITEM_KINDS)
    e = _entry(a)
    assert e["totalProfit"] == 540
    assert e.get("profitPerRun") == 540


def test_item_rule_no_gold_or_too_little_is_an_integer_zero():
    """[RED] D2: 0 gold and 9 gold (below the cheapest 10c auction) read 0, never nil."""
    a = _board(IA, kinds=ITEM_KINDS)
    for g in (0, 9):
        set_money(a, g)
        v = _run(a)
        assert v == 0 and type(v) is int, g


def test_item_rule_a_stack_is_never_partly_bought():
    """[RED] D2: one auction of 5 for 200 (margin 300) with 199 gold buys nothing."""
    assert _runs_at([(LINEN_LINK, 5, 200)], ITEM_KINDS, [199]) == [0]


def test_item_rule_a_margin_tie_goes_to_the_first_in_scan_order_e_first():
    """[RED] D2: E=2 for 110 (margin 90) scans before D=1 for 10 (margin 90), G=1 for 50
    (margin 50); gold 110: E first (left 0), run 90."""
    scan = [(LINEN_LINK, 2, 110), (LINEN_LINK, 1, 10), (LINEN_LINK, 1, 50)]
    assert _runs_at(scan, ITEM_KINDS, [110]) == [90]


def test_item_rule_a_margin_tie_goes_to_the_first_in_scan_order_d_first():
    """[RED] D2: the same auctions with D scanned before E: D (left 100), E does not fit, G
    (50): 90 + 50 = 140."""
    scan = [(LINEN_LINK, 1, 10), (LINEN_LINK, 2, 110), (LINEN_LINK, 1, 50)]
    assert _runs_at(scan, ITEM_KINDS, [110]) == [140]


def test_item_rule_after_a_whole_auction_is_bought_the_run_is_the_total_of_the_rest():
    """[RED] D2/0452, amended for ADR 0621: buy A (the cheapest per unit) and confirm it; with
    ample gold the run of the rest (B + C) equals the row's remaining total, 450. The click's
    live answer holds the row's own units as one-unit auctions (D2: an item's listing is one
    per unit, so the rebuild leaves B and C as staged, 5 x 60 + 2 x 75), A's the cheapest."""
    a = _board(IA, kinds=ITEM_KINDS)
    click_row(a, 1)
    row = next(c for c in candidates(a) if c.get("itemId") == LINEN)
    prices = sorted(l["buyoutPerUnit"] for l in row["listings"].values()
                    for _ in range(l["remaining"]))
    answer(a, LINEN_KEY, [auction(1 + i, p) for i, p in enumerate(prices)])
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 1)
    e = _entry(a)
    assert (e["totalProfit"], e["totalQuantity"]) == (450, 7), "arrange: A's one unit came off"
    assert e.get("profitPerRun") == 450


def test_an_unanswered_kind_is_computed_as_an_item_never_a_share_of_a_stack():
    """[RED] D2: the client has not answered the kind (no `kinds`): a 5-unit auction at 200
    with 120 gold is 0 (a commodity reading would give a partial share)."""
    assert _runs_at([(LINEN_LINK, 5, 200)], None, [120]) == [0]


# ── the commodity rule ─────────────────────────────────────────────────────────────────────
def test_commodity_rule_cheapest_per_unit_first_not_scan_order():
    """[RED] D2: gold 25 buys Q's 5 units (5c each), not P's (8c each): 475."""
    assert _runs_at(CP, COMMODITY_KINDS, [25]) == [475]


def test_commodity_rule_leftover_gold_below_one_unit_adds_nothing():
    """[RED] D2: gold 30: Q (25), 5 left buys no 8c unit of P: 475."""
    assert _runs_at(CP, COMMODITY_KINDS, [30]) == [475]


def test_commodity_rule_a_listing_is_partly_taken_at_its_floored_share():
    """[RED] D2: gold 33: Q, then 1 unit of P: 475 + floor(920 x 1 / 10) = 567; gold 42: two
    units, 475 + 184 = 659."""
    assert _runs_at(CP, COMMODITY_KINDS, [33, 42]) == [567, 659]


def test_commodity_rule_enough_gold_for_every_unit_equals_the_total():
    """[RED] D2: 105 gold (the 105 the units cost) and 100_000 both read 1395 == total."""
    a = _board(CP, kinds=COMMODITY_KINDS)
    assert _entry(a)["totalProfit"] == 1395
    assert _runs_at(CP, COMMODITY_KINDS, [105, 100_000]) == [1395, 1395]


def test_commodity_rule_one_copper_short_of_every_unit_drops_a_unit_of_p():
    """[RED] D2: gold 104: Q, then floor(79 / 8) = 9 units of P: 475 + floor(920 x 9 / 10) =
    1303."""
    assert _runs_at(CP, COMMODITY_KINDS, [104]) == [1303]


def test_commodity_rule_no_gold_is_an_integer_zero():
    """[RED] D2: 0 gold reads 0, never nil."""
    a = _board(CP, kinds=COMMODITY_KINDS)
    set_money(a, 0)
    v = _run(a)
    assert v == 0 and type(v) is int


def test_commodity_rule_the_run_never_exceeds_the_units_the_row_holds():
    """[RED] D2: 3 units for 24 (margin 276) with 1000 gold: 276, not more."""
    assert _runs_at([(LINEN_LINK, 3, 24)], COMMODITY_KINDS, [1000]) == [276]


def test_commodity_rule_a_fractional_unit_price_uses_the_stored_per_unit_buyout():
    """[RED] D2: 3 units for 200 (margin 100, stored unit price 66) with 140 gold: two units,
    floor(100 x 2 / 3) = 66; the whole flip is still 100."""
    a = _board([(LINEN_LINK, 3, 200)], kinds=COMMODITY_KINDS)
    set_money(a, 140)
    e = _entry(a)
    assert e.get("profitPerRun") == 66
    assert e["totalProfit"] == 100


def test_commodity_rule_after_a_partial_buy_the_run_follows_the_units_still_held():
    """[RED] D2/0452: 2 for 150 (profit 50) and 3 for 270 (profit 30). Buying the 2 cheap
    units leaves the 3 for 270: ample gold reads 30 (== total); 90 gold buys one unit,
    floor(30 x 1 / 3) = 10."""
    a = _board([(LINEN_LINK, 2, 150), (LINEN_LINK, 3, 270)], kinds=COMMODITY_KINDS)
    _buy_commodity_units(a, LINEN, 2, 75)
    set_money(a, AMPLE)
    e = _entry(a)
    assert (e["totalProfit"], e["totalQuantity"]) == (30, 3), "arrange: the row keeps 3 units"
    assert e.get("profitPerRun") == 30
    set_money(a, 90)   # the mock never debits gold on a buy
    assert _run(a) == 10


def test_commodity_rule_the_gold_boundary_of_one_listing():
    """[RED] D2: 5 for 200 (margin 300): gold 200 buys all 5 (300); 199 buys 4 (240)."""
    assert _runs_at([(LINEN_LINK, 5, 200)], COMMODITY_KINDS, [200, 199]) == [300, 240]


def test_the_operators_example_ten_of_twenty_units_per_run():
    """[RED] D2/D3 (the ADR's example): four listings of 5 units at 250 (50c each, margin 250
    each, total 1000). Gold 500 buys ten units, 500. After buying ten (gold 0): the row keeps
    ten units and reads 0; at gold 1000 it reads 500 == the remaining total; a close and show
    keeps the row and the value follows the gold."""
    a = _board([(LINEN_LINK, 5, 250)] * 4, kinds=COMMODITY_KINDS)
    assert _entry(a)["totalProfit"] == 1000
    set_money(a, 500)
    assert _run(a) == 500
    set_money(a, AMPLE)
    _buy_commodity_units(a, LINEN, 10, 50)
    set_money(a, 0)
    e = _entry(a)
    assert e["totalQuantity"] == 10, "arrange: ten units remain"
    assert e.get("profitPerRun") == 0
    set_money(a, 1000)
    e = _entry(a)
    assert (e["totalProfit"], e.get("profitPerRun")) == (500, 500)
    close_ah(a)
    show_ah(a)
    e = _entry(a)
    assert e["totalQuantity"] == 10
    assert e.get("profitPerRun") == 500
    set_money(a, 250)
    assert _run(a) == 250


# ── read live (D3) ─────────────────────────────────────────────────────────────────────────
def test_the_value_follows_the_gold_on_the_next_read_and_reading_changes_nothing():
    """[RED] D3: changing gold changes the next read with no restage; repeated reads agree;
    Total profit and the unit count never move (the computation is read-only)."""
    a = _board(IA, kinds=ITEM_KINDS)
    base = _entry(a)
    assert base.get("profitPerRun") == 540
    set_money(a, 200)
    first = _entry(a)
    second = _entry(a)
    assert first.get("profitPerRun") == second.get("profitPerRun") == 300
    assert (first["totalProfit"], first["totalQuantity"]) == (540, 8)
    assert (second["totalProfit"], second["totalQuantity"]) == (540, 8)
    set_money(a, 10)
    assert _run(a) == 90
    set_money(a, AMPLE)
    assert _run(a) == 540


# ── the order (D4) ─────────────────────────────────────────────────────────────────────────
# BIG: a commodity of three 5-unit listings at 195 (margin 305 each; total 915), all affordable at 200 gold. SMALL: an item
# (margin 400). At 200 gold BIG's run is 305 and SMALL's 400.
BIG_LISTINGS = [(LINEN_LINK, 5, 195)] * 3
BIG_KEY = f"{LINEN}:1:0"
SMALL_KEY = f"{SWORD}:18:14303"
SORT_KINDS = {LINEN: True, SWORD: False}


def _sort_board(money=200):
    # BIG is scanned first, so a scan-order tiebreak would also put it first.
    a = _board(BIG_LISTINGS + [(GORILLA, 1, 100)], kinds=SORT_KINDS, money=money)
    return a


def test_the_flips_list_ranks_by_profit_per_run_not_total_profit():
    """[RED] D4: stage gold 200: SMALL (run 400, total 400) above BIG (run 305, total 915)."""
    a = _sort_board()
    es = list_entries(a, "flips")
    assert [e["rowKey"] for e in es] == [SMALL_KEY, BIG_KEY]
    assert [e.get("profitPerRun") for e in es] == [400, 305]
    assert [e["totalProfit"] for e in es] == [400, 915]


def test_equal_runs_rank_by_total_profit_highest_first():
    """[RED] D4: X (one auction 1 for 100, run 400, total 400) is scanned before Y (1 for 100
    and 1 for 300: run 400 at gold 300, total 600): Y first."""
    a = _board([(GORILLA, 1, 100), (LEGGINGS_LINK, 1, 100), (LEGGINGS_LINK, 1, 300)],
               kinds={SWORD: False, 2865: False}, money=300)
    es = list_entries(a, "flips")
    assert [e.get("profitPerRun") for e in es] == [400, 400]
    assert [e["totalProfit"] for e in es] == [600, 400]
    assert es[0]["rowKey"].startswith("2865:")


def test_equal_run_and_total_keep_scan_order_and_a_swapped_scan_swaps_them():
    """[RED] D4: two variants of one item, both 1 for 100 (run 400, total 400): the first
    scanned ranks first, and scanning the other first swaps them."""
    kinds = {SWORD: False}
    a = _board([(GORILLA, 1, 100), (MONKEY, 1, 100)], kinds=kinds)
    es = list_entries(a, "flips")
    assert [e.get("profitPerRun") for e in es] == [400, 400]
    assert [e["rowKey"] for e in es] == [f"{SWORD}:18:14303", f"{SWORD}:18:14302"]
    b = _board([(MONKEY, 1, 100), (GORILLA, 1, 100)], kinds=kinds)
    es = list_entries(b, "flips")
    assert [e.get("profitPerRun") for e in es] == [400, 400]
    assert [e["rowKey"] for e in es] == [f"{SWORD}:18:14302", f"{SWORD}:18:14303"]


def test_the_order_is_set_at_stage_and_a_new_stage_re_ranks_with_the_new_gold():
    """[RED] D4: staged at 200 gold ([SMALL, BIG]); raising gold to 10_000 changes the values
    (BIG 915, SMALL 400) but not the order; a rescan of the same listings, and a close and
    show, re-rank to [BIG, SMALL]."""
    a = _sort_board()
    set_money(a, AMPLE)
    es = list_entries(a, "flips")
    assert [e["rowKey"] for e in es] == [SMALL_KEY, BIG_KEY]
    assert [e.get("profitPerRun") for e in es] == [400, 915]
    rescan(a, BIG_LISTINGS + [(GORILLA, 1, 100)])
    es = list_entries(a, "flips")
    assert [e["rowKey"] for e in es] == [BIG_KEY, SMALL_KEY]
    assert [e.get("profitPerRun") for e in es] == [915, 400]
    # A second board: the same gold change, then the auction house closing and reopening.
    b = _sort_board()
    set_money(b, AMPLE)
    close_ah(b)
    show_ah(b)
    assert _names_order(b) == [BIG_KEY, SMALL_KEY]


def test_a_live_gold_drop_never_reorders_and_a_zero_row_stays():
    """[RED] D3/D4: gold falling to 0 after staging leaves both rows, in order, each reading 0."""
    a = _sort_board()
    set_money(a, 0)
    es = list_entries(a, "flips")
    assert [e["rowKey"] for e in es] == [SMALL_KEY, BIG_KEY]
    assert [e.get("profitPerRun") for e in es] == [0, 0]


def _purchase_board():
    # A: a commodity, 10 units for 100 (10c each, margin 900); B: an item worth 400. Ample gold,
    # so the order is A (900), B (400).
    a = _board([(LINEN_LINK, 10, 100), (GORILLA, 1, 100)], kinds=SORT_KINDS)
    assert _names_order(a) == [BIG_KEY, SMALL_KEY], "arrange: A outranks B at staging"
    return a


def test_a_landed_partial_purchase_never_reorders():
    """[RED] D4/0452 R7: buying 8 of A's 10 units leaves it worth 180, below B's 400, and it
    stays first; its run is the 180 of the units it still holds."""
    a = _purchase_board()
    _buy_commodity_units(a, LINEN, 8, 10)
    set_money(a, AMPLE)
    es = list_entries(a, "flips")
    assert [e["rowKey"] for e in es] == [BIG_KEY, SMALL_KEY]
    assert [e["totalProfit"] for e in es] == [180, 400]
    assert [e.get("profitPerRun") for e in es] == [180, 400]


def test_a_remembered_partial_purchase_keeps_the_rank_its_units_before_the_take_gave():
    """[RED] D4/0456: after buying 8 of A's units, a close and show restages the same scan
    with the take remembered: A (now worth 180) is ranked by the run it had before the take
    at the stage gold (900), so it stays above B (400)."""
    a = _purchase_board()
    _buy_commodity_units(a, LINEN, 8, 10)
    set_money(a, AMPLE)   # the stage gold of the restage below
    close_ah(a)
    show_ah(a)
    es = list_entries(a, "flips")
    assert [e["rowKey"] for e in es] == [BIG_KEY, SMALL_KEY]
    assert [e["totalProfit"] for e in es] == [180, 400]
    assert [e.get("profitPerRun") for e in es] == [180, 400]


# ── guards ─────────────────────────────────────────────────────────────────────────────────
def test_the_cant_afford_list_keeps_gold_short_and_its_total_profit_order():
    """[GUARD] D1/D4/0472: with 100 gold the two unaffordable variants list highest total
    first with Gold short; the list's columns are Name, Total profit and Gold short (ADR 0617 D6)."""
    a = _board([(GORILLA, 1, 150), (MONKEY, 1, 120)], kinds={SWORD: False}, money=100)
    es = list_entries(a, "cant_afford")
    assert [e["totalProfit"] for e in es] == [380, 350]
    assert [e["goldShort"] for e in es] == [20, 50]
    assert [c["headerText"] for c in list_columns(a, "cant_afford")] == ["Name", "Total profit", "Gold short"]


def test_with_ample_gold_the_order_is_still_highest_total_profit_first():
    """[GUARD] D4: 420, 410, 300 as 0615 pinned (a run equal to the total ranks the same)."""
    a = _board([(MONKEY, 1, 90), (GORILLA, 1, 80), (LINEN_LINK, 5, 200)])
    assert [e["totalProfit"] for e in list_entries(a, "flips")] == [420, 410, 300]
