"""ADR 0621 -- "A row click rebuilds its row from the live auctions". RED phase (`red-phase`,
ADR 0139), authoring the orchestrator's binding plan against
`addons/Ironledger_Market/Features/AuctionFlipper.lua`, modern arm (Forever), through the real addon
under the mock client.

What is missing today: a click on a known-commodity row sends no search at all (it starts the
quote from the scan's cheapest price), and no live answer ever rewrites a row's listings, so the
left pane keeps the scan's figures however the live auctions differ. Every [RED] fails on an
assertion about the missing search call or the row's figures, never on a harness error. [GUARD]
tests pass today and must stay green.

Fixtures (every number below is derived by hand from the ADR's rules):

* LINEN (commodity, vendor 100), scan rows (units, total buyout): 5 for 400, 5 for 450, 5 for 490,
  i.e. 80, 90 and 98 a unit, margins 20, 10 and 2 a unit: 15 units, Total profit 160.
* SWORD "of the Gorilla" (item, vendor 500), scan rows 1 for 300, 1 for 400, 1 for 450.
* Commodity answer tiers are (units, unit price); an item answer is a list of auctions
  (id, buyout, units), each of `quantity` units at that buyout.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import (
    bags,
    fire_purchase_completed,
    fire_show_error,
    ids,
    item_bags,
    press,
    record_of,
    restage,
)
from tests.auctionflipper_mock import (
    browse_query_calls,
    buy_button_enabled,
    candidates,
    click_row,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    fire_commodity_search_results_updated,
    modern_bid_calls,
    search_query_calls,
    stage_commodity_search_results,
    state_line_text,
)
from tests.addons.market.auction_flipper.auctionflipper_sort import FLIPS, TOTAL, click_header, order
from tests.auctionflipper_tab import list_entries, set_money, show_ah
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    G_KEY,
    GORILLA,
    LINEN,
    M_KEY,
    MONKEY,
    SEARCHING,
    SWORD,
    GORILLA_SUFFIX,
    GORILLA_NAME,
    answer,
    auction,
    boot_board,
    item_key,
    keys,
)
from tests.ironledger_market_mock import forever_link

LINEN_LINK = forever_link(LINEN, "Linen Cloth")
L_KEY = f"{LINEN}:1:0"
GOR = item_key(SWORD, 18, GORILLA_SUFFIX)
AMPLE = 10_000
LINEN_GONE = "Linen Cloth no longer available."
GORILLA_GONE = f"{GORILLA_NAME} no longer available."

SCAN_C = [(LINEN_LINK, 5, 400), (LINEN_LINK, 5, 450), (LINEN_LINK, 5, 490)]
SCAN_I = [(GORILLA, 1, 300), (GORILLA, 1, 400), (GORILLA, 1, 450)]
SCAN_LISTINGS_C = [(5, 80), (5, 90), (5, 98)]


def _tiers(*pairs, **extra):
    """Commodity answer tiers from (units, unit price) pairs, cheapest first as the client sends."""
    return [{"unitPrice": price, "quantity": units, "timeLeftSeconds": 1000, **extra}
            for units, price in pairs]


def _board_c(listings=SCAN_C, *, money=AMPLE, known=True, **kw):
    """`known=False` leaves the kind to be learned by the row's own answer (a purchase flow that
    works the same before and after the feature); `known=True` is the shipped known-commodity row."""
    a = boot_board(listings, kinds={LINEN: True} if known else None, money=money, **kw)
    show_ah(a)
    return a


def _board_i(listings=SCAN_I, *, money=AMPLE, **kw):
    a = boot_board(listings, kinds={SWORD: False}, money=money, **kw)
    show_ah(a)
    return a


def _answer_c(a, tiers, *, click=True):
    """Click the commodity row (unless `click=False`) and answer its live search with `tiers`."""
    bags(a, LINEN)
    if click:
        click_row(a, order(a).index(L_KEY) + 1)
    stage_commodity_search_results(a, LINEN, tiers)
    fire_commodity_search_results_updated(a, LINEN)


def _answer_i(a, results, *, click=True):
    item_bags(a, SWORD)
    if click:
        click_row(a, order(a).index(G_KEY) + 1)
    answer(a, GOR, results)


def _cand(a, row_key):
    for c in candidates(a):
        if c.get("rowKey") == row_key:
            return c
    raise AssertionError(f"row {row_key!r} is not on the board: {keys(a)!r}")


def _listings(a, row_key):
    """The row's listings as (units remaining, buyout per unit), in listing order."""
    raw = _cand(a, row_key)["listings"]
    return [(l["remaining"], l["buyoutPerUnit"]) for _, l in sorted(raw.items())]


def _entry(a, row_key):
    for e in list_entries(a, "flips"):
        if e["rowKey"] == row_key:
            return e
    raise AssertionError(f"row {row_key!r} is not on the Flips list")


def _figures(a, row_key):
    e = _entry(a, row_key)
    return (e["totalQuantity"], e["priceEach"], e["totalProfit"])


def _quote_and_buy(a, units, unit_price, total):
    """Press for the quote the gold sized to `units`, deliver it, press to confirm, and land the
    purchase. Leaves the gold as the caller set it (the mock never debits a purchase)."""
    press(a)
    assert commodity_start_calls(a)[-1]["quantity"] == units, "arrange: the buy plans `units`"
    fire_commodity_price_updated(a, unit_price, total)
    press(a)
    assert commodity_confirm_calls(a)[-1]["quantity"] == units
    fire_commodity_purchase_succeeded(a)


# ── D1: every click searches ──────────────────────────────────────────────────────────────

def test_a_click_on_a_known_commodity_row_sends_its_search_and_waits_for_the_answer():
    """[RED] D1: the click sends SendSearchQuery with the row's key (no browse, no quote); until
    the answer lands there is no stand-in tier, no armed Buy, and the line reads Searching."""
    a = _board_c()
    click_row(a, 1)
    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["itemKey"] == {"itemID": LINEN, "itemLevel": 1, "itemSuffix": 0,
                                   "battlePetSpeciesID": 0}
    assert browse_query_calls(a) == []
    assert commodity_start_calls(a) == []
    assert list_entries(a, "auctions") == []
    assert buy_button_enabled(a) is False
    assert state_line_text(a) == SEARCHING


# ── D2: the answer rebuilds the row ───────────────────────────────────────────────────────

def test_a_commodity_answer_rebuilds_the_rows_listings_from_the_live_tiers():
    """[RED] D2: tiers 3@70, 4@85, 5@99, 2@100, 10@120 against vendor 100: the three below
    vendor replace the scan's; 12 units, price each 70, Total profit 3*30 + 4*15 + 5*1 = 155."""
    a = _board_c()
    assert _listings(a, L_KEY) == SCAN_LISTINGS_C, "arrange: the scan's listings"
    _answer_c(a, _tiers((3, 70), (4, 85), (5, 99), (2, 100), (10, 120)))
    assert _listings(a, L_KEY) == [(3, 70), (4, 85), (5, 99)]
    c = _cand(a, L_KEY)
    first = c["listings"][1]
    assert (first["stagedUnits"], first["buyoutPerUnit"], first["buyoutTotal"],
            first["unitMargin"], first["stagedMargin"]) == (3, 70, 210, 30, 90)
    assert _figures(a, L_KEY) == (12, 70, 155)


def test_a_commodity_rebuild_reads_profit_per_run_at_the_current_gold():
    """[RED] D2/0616: with 400 gold the run buys 3 at 70 (210), then 2 of the 4 at 85 (170):
    3*30 + floor(60 * 2 / 4) = 120."""
    a = _board_c()
    _answer_c(a, _tiers((3, 70), (4, 85), (5, 99), (2, 100), (10, 120)))
    set_money(a, 400)
    assert _entry(a, L_KEY)["profitPerRun"] == 120


def test_an_item_answer_rebuilds_the_rows_listings_from_the_live_auctions():
    """[RED] D2: auctions 350, 420, 450, 500, 600 against vendor 500 (scan: 300, 400, 450): the
    three below vendor replace the scan's: 3 units, price each 350, 150 + 80 + 50 = 280."""
    a = _board_i()
    assert _figures(a, G_KEY) == (3, 300, 350), "arrange: the scan's figures"
    _answer_i(a, [auction(1, 350), auction(2, 420), auction(3, 450), auction(4, 500),
                  auction(5, 600)])
    assert _listings(a, G_KEY) == [(1, 350), (1, 420), (1, 450)]
    first = _cand(a, G_KEY)["listings"][1]
    assert (first["stagedUnits"], first["buyoutTotal"], first["unitMargin"],
            first["stagedMargin"]) == (1, 350, 150, 150)
    assert _figures(a, G_KEY) == (3, 350, 280)


def test_an_item_result_of_several_units_becomes_one_listing_per_unit():
    """[RED] D2: a result of 3 at 350 and one of 1 at 450: four one-unit listings, Total profit
    3*150 + 50 = 500."""
    a = _board_i()
    _answer_i(a, [auction(1, 350, 3), auction(2, 450)])
    assert _listings(a, G_KEY) == [(1, 350), (1, 350), (1, 350), (1, 450)]
    assert _figures(a, G_KEY) == (4, 350, 500)


def test_a_commodity_rebuild_leaves_out_own_and_account_stock_and_unpriced_tiers():
    """[RED] D2: a tier of the character's own stock, one of the account's, and one at 0 a unit
    are left out; only 4@85 remains: Total profit 4 * 15 = 60."""
    a = _board_c()
    tiers = (_tiers((3, 70))[0] | {"containsOwnerItem": True},
             _tiers((4, 85))[0],
             _tiers((2, 0))[0],
             _tiers((6, 90))[0] | {"containsAccountItem": True})
    _answer_c(a, list(tiers))
    assert _listings(a, L_KEY) == [(4, 85)]
    assert _figures(a, L_KEY) == (4, 85, 60)


def test_an_item_rebuild_leaves_out_own_and_account_stock_and_unpriced_results():
    """[RED] D2: an own auction, an account one, a zero buyout and one with no buyout are left
    out; only 450 remains: Total profit 50."""
    a = _board_i()
    no_buyout = auction(4, 0)
    del no_buyout["buyoutAmount"]
    _answer_i(a, [auction(1, 350) | {"containsOwnerItem": True}, auction(2, 0),
                  auction(3, 420) | {"containsAccountItem": True}, no_buyout,
                  auction(5, 450)])
    assert _listings(a, G_KEY) == [(1, 450)]
    assert _figures(a, G_KEY) == (1, 450, 50)


# ── D3: no gold filter ────────────────────────────────────────────────────────────────────

def test_an_item_answer_keeps_an_auction_the_gold_cannot_cover():
    """[RED] D3: 400 gold covers the 350 auction but not the 420 one; both stay, Total profit
    150 + 80 = 230, Profit / run 150, and the row stays on Flips."""
    a = _board_i()
    set_money(a, 400)
    _answer_i(a, [auction(1, 350), auction(2, 420)])
    assert _listings(a, G_KEY) == [(1, 350), (1, 420)]
    e = _entry(a, G_KEY)
    assert (e["totalQuantity"], e["totalProfit"], e["profitPerRun"]) == (2, 230, 150)
    assert G_KEY in keys(a)


def test_an_answer_whose_only_auctions_are_unaffordable_keeps_the_row_with_zero_a_run():
    """[RED] D3: 100 gold against one 350 auction: the row stays on Flips holding it, Total
    profit 150, Profit / run 0, and it is not removed."""
    a = _board_i()
    set_money(a, 100)
    _answer_i(a, [auction(1, 350)])
    assert _listings(a, G_KEY) == [(1, 350)]
    e = _entry(a, G_KEY)
    assert (e["totalQuantity"], e["totalProfit"], e["profitPerRun"]) == (1, 150, 0)
    assert state_line_text(a) != GORILLA_GONE


def test_a_commodity_tier_the_gold_cannot_cover_stays_and_counts_in_total_profit():
    """[RED] D3: 50 gold cannot buy one unit of the 3@70 tier: it stays, Total profit 3 * 30 =
    90, Profit / run 0."""
    a = _board_c()
    set_money(a, 50)
    _answer_c(a, _tiers((3, 70)))
    assert _listings(a, L_KEY) == [(3, 70)]
    e = _entry(a, L_KEY)
    assert (e["totalQuantity"], e["totalProfit"], e["profitPerRun"]) == (3, 90, 0)


# ── D4: gone ──────────────────────────────────────────────────────────────────────────────

def test_a_commodity_answer_with_nothing_below_vendor_removes_the_row_with_the_notice():
    """[RED] D4: tiers 2@100 and 5@120 against vendor 100: the row leaves and the line names it."""
    a = _board_c(SCAN_C + [(GORILLA, 1, 300)])
    _answer_c(a, _tiers((2, 100), (5, 120)))
    assert LINEN not in ids(a)
    assert state_line_text(a) == LINEN_GONE
    assert buy_button_enabled(a) is False


def test_guard_an_item_answer_with_nothing_below_vendor_removes_the_row_with_the_notice():
    """[GUARD] D4/0618: the live auction asks 600 against vendor 500: row gone, notice."""
    a = _board_i(SCAN_I + [(MONKEY, 1, 100)])
    _answer_i(a, [auction(1, 600)])
    assert keys(a) == [M_KEY]
    assert state_line_text(a) == GORILLA_GONE


# ── D5: a landed purchase takes units off the live listings ───────────────────────────────

def test_a_commodity_purchase_after_the_rebuild_takes_the_cheapest_units_off_the_live_tiers():
    """[RED] D5: live tiers 3@70, 4@85, 5@99; 380 gold plans 5 units (3@70 + 2@85); after the
    buy the row holds 2@85 and 5@99: 7 units, price each 85, Total profit 2*15 + 5*1 = 35, and
    the record counts the 5 bought."""
    a = _board_c(known=False)
    _answer_c(a, _tiers((3, 70), (4, 85), (5, 99)))
    set_money(a, 380)
    _quote_and_buy(a, 5, 85, 380)
    assert _listings(a, L_KEY) == [(2, 85), (5, 99)]
    set_money(a, AMPLE)
    assert _figures(a, L_KEY) == (7, 85, 35)
    assert record_of(a)["bought"] == {L_KEY: 5}


def test_an_item_purchase_after_the_rebuild_takes_the_bought_unit_off():
    """[RED] D5: live auctions 350, 420, 450 (id 1 is the 350): buying id 1 leaves 420 and 450:
    2 units, price each 420, Total profit 80 + 50 = 130, and the record counts 1."""
    a = _board_i()
    _answer_i(a, [auction(1, 350), auction(2, 420), auction(3, 450)])
    press(a)
    assert modern_bid_calls(a)[-1]["auctionID"] == 1, "arrange: the cheapest is bought"
    fire_purchase_completed(a, 1)
    assert _listings(a, G_KEY) == [(1, 420), (1, 450)]
    assert _figures(a, G_KEY) == (2, 420, 130)
    assert record_of(a)["bought"] == {G_KEY: 1}


def test_an_item_purchase_from_a_group_takes_one_unit_of_that_buyout():
    """[RED] D5: a result of 3 at 350 and one at 450: buying the 350 leaves 2@350 and 450:
    3 units, price each 350, Total profit 2*150 + 50 = 350."""
    a = _board_i()
    _answer_i(a, [auction(1, 350, 3), auction(2, 450)])
    press(a)
    fire_purchase_completed(a, 1)
    assert _listings(a, G_KEY) == [(1, 350), (1, 350), (1, 450)]
    assert _figures(a, G_KEY) == (3, 350, 350)


def test_buying_the_last_live_unit_removes_the_row_with_the_notice_and_counts_it():
    """[RED] D5/D4: the one qualifying auction (350) is bought: the row leaves, the line names
    it, and the record still counts the unit."""
    a = _board_i(SCAN_I + [(MONKEY, 1, 100)])
    _answer_i(a, [auction(1, 350), auction(2, 600)])
    press(a)
    fire_purchase_completed(a, 1)
    assert keys(a) == [M_KEY]
    assert state_line_text(a) == GORILLA_GONE
    assert record_of(a)["bought"] == {G_KEY: 1}


def test_a_commodity_purchase_of_every_live_unit_removes_the_row_with_the_notice():
    """[RED] D5/D4: the only live tier, 3@70, is bought whole: the row is gone and named."""
    a = _board_c(SCAN_C + [(GORILLA, 1, 300)], known=False)
    _answer_c(a, _tiers((3, 70)))
    set_money(a, 210)
    _quote_and_buy(a, 3, 70, 210)
    assert LINEN not in ids(a)
    assert state_line_text(a) == LINEN_GONE
    assert record_of(a)["bought"] == {L_KEY: 3}


def test_a_later_commodity_answer_replaces_the_listings_so_a_buy_is_not_taken_off_twice():
    """[RED] D5: after buying 5 (listings 2@85, 5@99) the client answers again with what is now
    live, 2@85 and 5@99: the row holds exactly that, never 2 units fewer again."""
    a = _board_c(known=False)
    _answer_c(a, _tiers((3, 70), (4, 85), (5, 99)))
    set_money(a, 380)
    _quote_and_buy(a, 5, 85, 380)
    set_money(a, AMPLE)
    stage_commodity_search_results(a, LINEN, _tiers((2, 85), (5, 99)))
    fire_commodity_search_results_updated(a, LINEN)
    assert _listings(a, L_KEY) == [(2, 85), (5, 99)]
    assert _figures(a, L_KEY) == (7, 85, 35)


def test_a_later_commodity_answer_with_new_auctions_replaces_the_listings_wholesale():
    """[RED] D5/D2: after a buy, an answer showing a new cheaper tier 6@60 beside 5@99 replaces
    them: 11 units, price each 60, Total profit 6*40 + 5*1 = 245."""
    a = _board_c(known=False)
    _answer_c(a, _tiers((3, 70), (4, 85), (5, 99)))
    set_money(a, 380)
    _quote_and_buy(a, 5, 85, 380)
    set_money(a, AMPLE)
    stage_commodity_search_results(a, LINEN, _tiers((6, 60), (5, 99)))
    fire_commodity_search_results_updated(a, LINEN)
    assert _listings(a, L_KEY) == [(6, 60), (5, 99)]
    assert _figures(a, L_KEY) == (11, 60, 245)


def test_a_later_item_answer_replaces_the_listings_after_a_purchase():
    """[RED] D5: after buying id 1 (350), the client's answer lists 420 and 450 (and a new 380):
    the row holds those three, never one fewer again: 3 units, price each 380, 120 + 80 + 50."""
    a = _board_i()
    _answer_i(a, [auction(1, 350), auction(2, 420), auction(3, 450)])
    press(a)
    fire_purchase_completed(a, 1)
    answer(a, GOR, [auction(4, 380), auction(2, 420), auction(3, 450)])
    assert _listings(a, G_KEY) == [(1, 380), (1, 420), (1, 450)]
    assert _figures(a, G_KEY) == (3, 380, 250)


# ── D6: order and memory ──────────────────────────────────────────────────────────────────

def test_a_rebuild_never_reorders_the_list_under_the_default_order():
    """[RED] D6: clicking Linen (second) and answering 10@50 lifts its Total profit to 500, above
    the Gorilla's 200, yet it stays second."""
    a = boot_board(SCAN_C + [(GORILLA, 1, 300)], kinds={LINEN: True, SWORD: False}, money=AMPLE)
    show_ah(a)
    before = order(a)
    assert before == [G_KEY, L_KEY], "arrange: Linen (160) ranks below the Gorilla (200)"
    _answer_c(a, _tiers((10, 50)))
    assert _entry(a, L_KEY)["totalProfit"] == 500
    assert order(a) == before


def test_a_rebuild_never_reorders_the_list_under_a_chosen_column_sort():
    """[RED] D6/0617: under the Total profit sort the same rebuild leaves the order as it was."""
    a = boot_board(SCAN_C + [(GORILLA, 1, 300)], kinds={LINEN: True, SWORD: False}, money=AMPLE)
    show_ah(a)
    click_header(a, FLIPS, TOTAL)
    before = order(a)
    _answer_c(a, _tiers((10, 50)))
    assert _entry(a, L_KEY)["totalProfit"] == 500
    assert order(a) == before


def test_guard_a_restage_after_a_rebuild_builds_the_row_from_the_scan_again():
    """[GUARD] D6: the rebuilt row is not remembered; a restage of the same scan reads the
    scan's figures (15 units, price each 80, Total profit 160)."""
    a = _board_c()
    _answer_c(a, _tiers((3, 70)))
    restage(a)
    assert _figures(a, L_KEY) == (15, 80, 160)


def test_guard_a_restage_after_a_purchase_builds_the_row_from_the_scan_less_the_bought_units():
    """[GUARD] D6/0456: an item bought off the live auctions is remembered by count; the restage
    builds the row from the scan (3 units) less that one."""
    a = _board_i()
    _answer_i(a, [auction(1, 350), auction(2, 420)])
    press(a)
    fire_purchase_completed(a, 1)
    restage(a)
    assert _entry(a, G_KEY)["totalQuantity"] == 2
    assert record_of(a)["bought"] == {G_KEY: 1}


# ── guards: stale answers and presses that buy nothing ────────────────────────────────────

def test_guard_an_answer_for_another_row_rebuilds_neither_row():
    """[GUARD] D2: the Gorilla is selected; the answer for the Monkey's search lands: neither
    row's listings change."""
    a = _board_i(SCAN_I + [(MONKEY, 1, 100)])
    g0, m0 = _listings(a, G_KEY), _listings(a, M_KEY)
    click_row(a, order(a).index(G_KEY) + 1)
    answer(a, item_key(SWORD, 18, 14302), [auction(9, 50)])
    assert _listings(a, G_KEY) == g0
    assert _listings(a, M_KEY) == m0


def test_guard_a_late_answer_for_a_row_no_longer_selected_rebuilds_nothing():
    """[GUARD] D2: the Gorilla is clicked, then the Monkey; the Gorilla's late answer lands:
    neither row is rebuilt."""
    a = _board_i(SCAN_I + [(MONKEY, 1, 100)])
    g0, m0 = _listings(a, G_KEY), _listings(a, M_KEY)
    click_row(a, order(a).index(G_KEY) + 1)
    click_row(a, order(a).index(M_KEY) + 1)
    answer(a, GOR, [auction(1, 350)])
    assert _listings(a, G_KEY) == g0
    assert _listings(a, M_KEY) == m0


def test_guard_a_commodity_answer_for_another_item_rebuilds_nothing():
    """[GUARD] D2: Linen is selected; a commodity answer for another item id lands."""
    a = _board_c()
    before = _listings(a, L_KEY)
    click_row(a, 1)
    stage_commodity_search_results(a, 9999, _tiers((3, 10)))
    fire_commodity_search_results_updated(a, 9999)
    assert _listings(a, L_KEY) == before


def test_guard_a_quote_changes_no_listing_beyond_the_answers_rebuild():
    """[GUARD] D5: pressing for the quote and the quote arriving buy nothing."""
    a = _board_c()
    _answer_c(a, _tiers((3, 70), (4, 85), (5, 99)))
    before = _listings(a, L_KEY)
    set_money(a, 380)
    press(a)
    fire_commodity_price_updated(a, 85, 380)
    assert _listings(a, L_KEY) == before


def test_guard_a_failed_item_buy_changes_no_listing_beyond_the_answers_rebuild():
    """[GUARD] D5: the press places the buyout; the client's error means nothing was bought."""
    a = _board_i()
    _answer_i(a, [auction(1, 350), auction(2, 420)])
    before = _listings(a, G_KEY)
    press(a)
    fire_show_error(a)
    assert _listings(a, G_KEY) == before
    assert not (record_of(a) or {}).get("bought")
