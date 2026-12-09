"""ADR 0452 -- "The Vendor Flips list shows each row's total profit". RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's synthesized plan (R1-R3 and the
rulings I1-I6) verbatim against `addons/Ironledger_Market/Features/AuctionFlipper.lua`,
modern arm (Forever) only.

What is missing today: the window is 400 px wide, there is no `window.headerTotalProfit`
and no `row.totalProfitText`, and a landed purchase lowers a row's Count while its
(never shown) `totalMargin` stays at its staged value. Every [RED] test fails because
that text does not exist (the accessor answers `None`), or because the figure it shows
would not follow the purchases; none fails on a harness error.

Tests assert ONLY on rendered text (count / price / profit / total columns), widget
geometry and colours, and candidate ids/order -- never on a row's internal fields.

Pinned existing behaviour (verified by reading `AuctionFlipper.lua`, not the feature):
the modern purchase paths (`retireModernRow` at COMMODITY_PURCHASE_SUCCEEDED and at the
item press) never call `retireListing`, so ADR 0305 D4's consumed budget is NOT fed on
the modern arm. A restage therefore rebuilds every row from the scan in full, the
bought units come back, and the restage tests below pin exactly that (I6: "the total is
the scan's figure less landed purchases", a fresh scan being a fresh figure).

Helpers are redefined here rather than imported across spec modules (project
convention). The commodity-buy drive follows `test_auctionflipper_board_tracking.py`.
"""
from __future__ import annotations


import pytest

from tests.auctionflipper_mock import (
    candidates,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    header_total_profit_text,
    modern_bid_calls,
    row_count_text,
    row_of,
    row_price_text,
    row_profit_text,
    row_total_profit_text,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_search_results,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    link,
    replicate_row,
    request_and_answer,
    request_scan,
    stage_item_info,
    stage_replicate_rows,
)

from tests.addons.market.auction_flipper.auctionflipper_board import (  # noqa: E402
    answer_item_with_own_listings,
    answer_with_own_listings,
    buy_commodity as board_buy_commodity,
)

TINT_COLOR_GREEN = (0.25, 1.0, 0.25)

# board_tracking's measured Gooey Spider Leg board
GOOEY = 2251
GOOEY_VENDOR = 12
FILLER_HIGH = 3001   # vendor 200, buyout 100 -> total margin 100
FILLER_LOW = 3002    # vendor 200, buyout 195 -> total margin 5

B2 = 3500            # the multi-tier commodity: V=20, scan order C, A, B
B2_NAME = "Test Belt"


# ── staging ──────────────────────────────────────────────────────────────────────

def _stage(a, items):
    """Land one scan. `items`: (item_id, name, vendor, [(count, buyout), ...]); the
    scan's rows keep the order given."""
    rows = []
    for item_id, name, vendor, listings in items:
        item_link = link(item_id, name)
        stage_item_info(a, item_link, name=name, sell_price=vendor)
        for count, buyout in listings:
            rows.append(replicate_row(item_id, item_link=item_link, count=count,
                                      buyout=buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _stage_one(a, item_id, vendor, listings, name="Test Item"):
    _stage(a, [(item_id, name, vendor, listings)])


def _stage_b2(a):
    """A=L(3@30) B=L(4@64) C=L(2@38), V=20, staged order C, A, B: unit prices 10, 16,
    19; margins 30, 16, 2; units 9, total 48."""
    _stage_one(a, B2, 20, [(2, 38), (3, 30), (4, 64)], name=B2_NAME)


def _stage_gooey_board(a):
    """Gooey: 3-stack for 30c, 6-stack for 60c (profitable) and two one-unit 12c
    listings (NOT profitable: unit price equals vendor) plus the two fillers."""
    _stage(a, [
        (GOOEY, "Gooey Spider Leg", GOOEY_VENDOR, [(3, 30), (6, 60), (1, 12), (1, 12)]),
        (FILLER_HIGH, "Filler High", 200, [(1, 100)]),
        (FILLER_LOW, "Filler Low", 200, [(1, 195)]),
    ])


def _cols(a, item_id):
    """(count, price each, profit each, total profit) as rendered on the item's row."""
    r = row_of(a, item_id)
    return (row_count_text(a, r), row_price_text(a, r), row_profit_text(a, r),
            row_total_profit_text(a, r))


def _ids(a):
    return [c.get("itemId") for c in candidates(a)]


def _press(a):
    a.g.AuctionFlipper.Execute()


def _answer_commodity(a, item_id, tiers):
    click_row(a, row_of(a, item_id))
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)


def _bags(a, item_id):
    stage_item_info(a, item_id, stack_count=1000)
    stage_container_free_slots(a, 0, 50)


def _buy_commodity(a, item_id, qty, live_unit_price):
    """Buy `qty` units through the shared drive (ADR 0621: the click's live answer rebuilds
    the row from the row's own listings, and the gold limits the plan to `qty`)."""
    board_buy_commodity(a, item_id, qty, live_unit_price)


def _boot():
    return boot_ironledger_market(client="forever", with_flipper=True)


# ── layout ───────────────────────────────────────────────────────────────────────

def test_header_reads_total_profit():
    """[RED] R1: the header right of Profit each reads "Total profit"."""
    a = _boot()
    a.fire("AUCTION_HOUSE_SHOW")

    assert header_total_profit_text(a) == "Total profit"


# ── rendering ────────────────────────────────────────────────────────────────────

def test_single_listing_row_shows_its_margin_as_the_total():
    """[RED] R1/R2: V=500, L(1@200): price 2s 0c, profit each +3s 0c, total +3s 0c,
    (ADR 0613: the money cell is Blizzard's, so the colour is not ours to pin)."""
    a = _boot()
    _stage_one(a, 4100, 500, [(1, 200)])

    assert _cols(a, 4100) == ("1", "2s 0c", "+3s 0c", "+3s 0c")


def test_multi_tier_row_total_sums_every_listing_while_per_unit_columns_stay_cheapest():
    """[RED] R2: V=20, A=L(3@30) B=L(4@64) C=L(2@38), staged C, A, B: count 9, price
    each 10c, profit each +10c, total 30+16+2 = +48c."""
    a = _boot()
    _stage_b2(a)

    assert _cols(a, B2) == ("9", "10c", "+10c", "+48c")


def test_non_qualifying_listings_are_excluded_and_board_order_is_by_total():
    """[RED] R2/R7: Gooey's two 12c one-unit listings do not qualify: count 9, total
    +18c; fillers +1s 0c / +5c; board order [HIGH, GOOEY, LOW]."""
    a = _boot()
    _stage_gooey_board(a)

    assert _cols(a, GOOEY)[0] == "9" and _cols(a, GOOEY)[3] == "+18c"
    assert _cols(a, FILLER_HIGH)[3] == "+1s 0c"
    assert _cols(a, FILLER_LOW)[3] == "+5c"
    assert _ids(a) == [FILLER_HIGH, GOOEY, FILLER_LOW]


@pytest.mark.parametrize("vendor,listings,expected_total", [
    (20000, [(1, 7655)], "+1g 23s 45c"),
    (15000, [(1, 5000)], "+1g 0s 0c"),
])
def test_totals_of_a_gold_or_more_read_in_g_s_c(vendor, listings, expected_total):
    """[RED] R1: a total of 1g or more reads in g/s/c."""
    a = _boot()
    _stage_one(a, 4100, vendor, listings)

    assert _cols(a, 4100)[3] == expected_total


def test_two_listing_gold_total_with_cheapest_unit_columns():
    """[RED] R1/R2: V=8000, L(1@3000)+L(1@2000): total +1g 10s 0c, price each 20s 0c,
    profit each +60s 0c."""
    a = _boot()
    _stage_one(a, 4100, 8000, [(1, 3000), (1, 2000)])

    assert _cols(a, 4100) == ("2", "20s 0c", "+60s 0c", "+1g 10s 0c")


def test_many_one_unit_listings_sum_into_a_large_total():
    """[RED] R2: 131 x L(1@200), V=500: count 131, total 131 x 3s = +3g 93s 0c."""
    a = _boot()
    _stage_one(a, 4100, 500, [(1, 200)] * 131)

    count, _, _, total = _cols(a, 4100)
    assert count == "131"
    assert total == "+3g 93s 0c"


# ── commodity purchases ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("qty,expected", [
    (3, ("6", "16c", "+4c", "+18c")),
    (5, ("4", "16c", "+4c", "+10c")),
    (4, ("5", None, None, "+14c")),
    (8, ("1", "19c", "+1c", "+1c")),
])
def test_a_commodity_purchase_removes_units_from_the_cheapest_listings_first(qty, expected):
    """[RED] R2/I1/I3: buying `qty` of the 9 units (cheapest first: A 3@10, then B
    4@16, then C 2@19) leaves the remaining units' count and total, with the per-unit
    columns following the cheapest listing still held. Buy 4 takes A's 3 and 1 of B's 4,
    leaving B's 3 (floor(16 x 3 / 4) = 12) plus C's 2: total +14c."""
    a = _boot()
    _stage_b2(a)

    _buy_commodity(a, B2, qty, 10)

    count, price, profit, total = _cols(a, B2)
    assert (count, total) == (expected[0], expected[3])
    if expected[1] is not None:
        assert (price, profit) == (expected[1], expected[2])


def test_two_purchases_in_a_row_compound():
    """[RED] I3: buy 2 -> A keeps 1 unit (price still 10c), 7 units, +28c; buy 2 more
    -> A is spent, 5 units, +14c, price each now 16c."""
    a = _boot()
    _stage_b2(a)

    _buy_commodity(a, B2, 2, 10)
    count, price, _, total = _cols(a, B2)
    assert (count, price, total) == ("7", "10c", "+28c")

    _buy_commodity(a, B2, 2, 10)
    count, price, _, total = _cols(a, B2)
    assert (count, price, total) == ("5", "16c", "+14c")


def test_a_partly_bought_listing_keeps_its_exact_margin_share():
    """[RED] I1, amended for ADR 0621: V=4, L(5@13): staged 5 units, price 2c, profit each
    +1c, total +7c. A click rebuilds the row from the live auctions, whose per-unit buyout
    is 2c (D2: margin = vendor less buyout per unit, times units), so after each buy the
    remaining total is the exact unit margin 2c x the units left, never re-rounded from the
    previous figure: 4 -> 8, 3 -> 6, 2 -> 4."""
    a = _boot()
    _stage_one(a, 4100, 4, [(5, 13)])
    assert _cols(a, 4100) == ("5", "2c", "+1c", "+7c")

    for expected_count, expected_total in (("4", "+8c"), ("3", "+6c"), ("2", "+4c")):
        _buy_commodity(a, 4100, 1, 2)
        count, _, _, total = _cols(a, 4100)
        assert (count, total) == (expected_count, expected_total)


def test_partial_margin_uses_integer_arithmetic_on_a_large_listing():
    """[RED] I1: V=5, L(100@400): margin 100. Buying 71 leaves 29 units, total
    floor(100 x 29 / 100) = +29c."""
    a = _boot()
    _stage_one(a, 4100, 5, [(100, 400)])

    _buy_commodity(a, 4100, 71, 4)

    count, _, _, total = _cols(a, 4100)
    assert (count, total) == ("29", "+29c")


def test_a_row_whose_total_rounds_to_nothing_stays_until_its_last_unit_is_bought():
    """[RED] I5, amended for ADR 0621: V=2, L(3@5): staged 3 units, profit each +0c, total
    +1c. The click's live answer rebuilds it at 1c a unit (margin 1c a unit), so after one
    buy: 2 units, +2c; after another: 1 unit, +1c; the third buy removes the row."""
    a = _boot()
    _stage_one(a, 4100, 2, [(3, 5)])
    count, _, profit, total = _cols(a, 4100)
    assert (count, profit, total) == ("3", "+0c", "+1c")

    _buy_commodity(a, 4100, 1, 1)
    count, _, _, total = _cols(a, 4100)
    assert (count, total) == ("2", "+2c")

    _buy_commodity(a, 4100, 1, 1)
    count, _, _, total = _cols(a, 4100)
    assert (count, total) == ("1", "+1c")

    _buy_commodity(a, 4100, 1, 1)
    assert 4100 not in _ids(a)


def test_a_purchase_does_not_reorder_the_board_and_a_restage_keeps_the_remainder():
    """[RED] R2/R7, REWRITTEN for ADR 0456 D3: X (V=20, L(10@100), total 100) outranks Y
    (V=100, L(1@70), total 30) at staging. Buying 9 of X leaves X at +10c below Y's +30c,
    yet the order stays [X, Y]. A restage of the same scan applies the remembered
    purchase (X keeps its 1 remaining unit, +10c); only a NEWER scan returns X whole at
    +1s 0c."""
    a = _boot()
    x, y = 4001, 4002
    _stage(a, [(x, "Item X", 20, [(10, 100)]), (y, "Item Y", 100, [(1, 70)])])
    assert _ids(a) == [x, y]

    _buy_commodity(a, x, 9, 10)

    assert _cols(a, x)[3] == "+10c"
    assert _cols(a, y)[3] == "+30c"
    assert _ids(a) == [x, y]

    request_scan(a)
    fire_replicate_update(a)

    assert _ids(a) == [x, y]
    assert _cols(a, x)[3] == "+10c"

    a.set_time(int(a.g.GetServerTime()) + 1000)
    request_scan(a)
    fire_replicate_update(a)

    assert _ids(a) == [x, y]
    assert _cols(a, x)[3] == "+1s 0c"


def test_buying_every_gooey_unit_clears_the_stale_slot_text():
    """[RED] R2: Gooey's 9 units bought (Start 2251, 9, 10; quote 10, 90) removes the
    row: ids [HIGH, LOW], slot 2 reads +5c, and the now-empty slot 3 reads "" in both
    the total and the count."""
    a = _boot()
    _stage_gooey_board(a)

    _buy_commodity(a, GOOEY, 9, 10)

    assert _ids(a) == [FILLER_HIGH, FILLER_LOW]
    assert row_total_profit_text(a, 2) == "+5c"
    assert row_total_profit_text(a, 3) == ""
    assert row_count_text(a, 3) == ""


def test_guard_over_purchase_removes_the_row_with_no_negative_total_anywhere():
    """[GUARD] I5: a purchase of more units than the row holds (the live tier has 12,
    the scan 9) removes the row; no total anywhere reads a negative figure."""
    a = _boot()
    _stage_gooey_board(a)

    board_buy_commodity(a, GOOEY, 12, 10, tiers=[
        {"unitPrice": 10, "quantity": 12, "timeLeftSeconds": 1000}])

    assert GOOEY not in _ids(a)
    for i in range(1, 15):
        assert "-" not in (row_total_profit_text(a, i) or "")


# ── non-landed actions leave the figures alone ───────────────────────────────────

def _b2_clicked_and_answered(a):
    _stage_b2(a)
    _bags(a, B2)
    click_row(a, row_of(a, B2))
    answer_with_own_listings(a, B2)   # ADR 0621: the answer rebuilds the row, so mirror it


def _assert_b2_untouched(a):
    count, _, _, total = _cols(a, B2)
    assert (count, total) == ("9", "+48c")


def test_start_alone_changes_nothing():
    """[RED] I4: a Start (quote request) with no purchase leaves 9 units / +48c."""
    a = _boot()
    _b2_clicked_and_answered(a)
    _press(a)
    assert len(commodity_start_calls(a)) == 1

    _assert_b2_untouched(a)


def test_an_unprofitable_quote_is_cancelled_at_landing_and_removes_the_row_without_a_buy():
    """[RED] I4, REWRITTEN for ADR 0456 D1: Start, then an unprofitable quote (total above
    vendor value) lands: the addon cancels it itself and removes the row -- no second press,
    nothing confirmed, no units bought (the old 'second press cancels, still 9 units /
    +48c' is retired)."""
    a = _boot()
    _b2_clicked_and_answered(a)
    _press(a)
    fire_commodity_price_updated(a, 30, 270)   # 270 > vendor(20) x 9 = 180
    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []

    assert B2 not in _ids(a)
    _press(a)
    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1


def test_a_stray_success_after_the_house_closes_changes_nothing():
    """[RED] I4: Start, quote, AUCTION_HOUSE_CLOSED (cancels the quote), then a stray
    COMMODITY_PURCHASE_SUCCEEDED: still 9 units / +48c."""
    a = _boot()
    _b2_clicked_and_answered(a)
    _press(a)
    fire_commodity_price_updated(a, 10, 90)
    a.fire("AUCTION_HOUSE_CLOSED")
    fire_commodity_purchase_succeeded(a)

    _assert_b2_untouched(a)


def test_a_bare_stray_success_changes_nothing():
    """[RED] I4: a COMMODITY_PURCHASE_SUCCEEDED with no purchase in flight at all."""
    a = _boot()
    _stage_b2(a)
    fire_commodity_purchase_succeeded(a)

    _assert_b2_untouched(a)


def test_a_confirm_with_no_success_event_changes_nothing():
    """[RED] I4: Confirm sent but COMMODITY_PURCHASE_SUCCEEDED never arrives: the units
    are only removed when the client confirms."""
    a = _boot()
    _b2_clicked_and_answered(a)
    _press(a)
    fire_commodity_price_updated(a, 10, 90)
    _press(a)
    assert len(commodity_confirm_calls(a)) == 1

    _assert_b2_untouched(a)


def test_guard_a_duplicate_success_event_does_not_remove_units_twice():
    """[GUARD/RED] I4: after buying 3 (6 units, +18c) a second
    COMMODITY_PURCHASE_SUCCEEDED changes nothing."""
    a = _boot()
    _stage_b2(a)
    _buy_commodity(a, B2, 3, 10)

    fire_commodity_purchase_succeeded(a)

    count, _, _, total = _cols(a, B2)
    assert (count, total) == ("6", "+18c")


def test_a_live_answer_with_other_tiers_and_no_buy_does_not_recompute_the_total():
    """[RED] I6, amended for ADR 0621 D2: a click whose live tiers differ from the scan's
    REBUILDS the row from them (no buy needed): the two live tiers hold 7 units, 3 x 10c
    and 4 x 16c: +30c + +16c = +46c."""
    a = _boot()
    _stage_b2(a)
    _bags(a, B2)
    _answer_commodity(a, B2, [
        {"unitPrice": 10, "quantity": 3, "timeLeftSeconds": 1000},
        {"unitPrice": 16, "quantity": 4, "timeLeftSeconds": 1000},
    ])

    count, _, _, total = _cols(a, B2)
    assert (count, total) == ("7", "+46c")


# ── item purchases ───────────────────────────────────────────────────────────────

def _item_bags(a, item_id):
    stage_item_info(a, item_id, stack_count=1)
    stage_container_free_slots(a, 0, 10)


def test_an_item_purchase_removes_the_cheapest_listing_when_the_server_confirms_it():
    """[RED] I3/I4, REWRITTEN for ADR 0456 D2: V=700, L(1@500) L(1@600) L(1@650): staged 3
    units, price 5s 0c, profit each +2s 0c, total +3s 50c. The press buying auction 1
    (500c) changes nothing; AUCTION_HOUSE_PURCHASE_COMPLETED(1) leaves 2 units, total
    +1s 50c, price each 6s 0c, profit each +1s 0c."""
    a = _boot()
    item = 2976
    _stage_one(a, item, 700, [(1, 500), (1, 600), (1, 650)], name="Hunting Gloves")
    assert _cols(a, item) == ("3", "5s 0c", "+2s 0c", "+3s 50c")
    _item_bags(a, item)

    click_row(a, row_of(a, item))
    stage_item_search_results(a, item, [
        {"auctionID": 1, "buyoutAmount": 500, "quantity": 1, "timeLeft": 1},
        {"auctionID": 2, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
        {"auctionID": 3, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, item)
    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 1, "amount": 500}]
    assert _cols(a, item) == ("3", "5s 0c", "+2s 0c", "+3s 50c")
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 1)
    assert _cols(a, item) == ("2", "6s 0c", "+1s 0c", "+1s 50c")


def test_a_multi_unit_scan_listing_keeps_its_share_after_one_unit_is_bought():
    """[RED] I1/I4, REWRITTEN for ADR 0456 D2, amended for ADR 0621: V=400, L(3@1000):
    margin 200, total +2s 0c. The click's live answer holds the three units as three
    one-unit auctions at 333c (D2), each worth 67c. An item buyout the server confirms
    removes one unit off the listing of the auction it bought (D5): 2 units, 2 x 67 =
    +1s 34c."""
    a = _boot()
    item = 2976
    _stage_one(a, item, 400, [(3, 1000)], name="Hunting Gloves")
    assert _cols(a, item)[3] == "+2s 0c"
    _item_bags(a, item)

    answer_item_with_own_listings(a, item, first_auction_id=7)
    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 7, "amount": 333}]
    assert _cols(a, item)[0] == "3"   # the press itself retires nothing
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 7)
    count, _, _, total = _cols(a, item)
    assert (count, total) == ("2", "+1s 34c")


def test_a_put_back_row_holds_the_one_auction_it_was_put_back_for():
    """[RED] R2/0322 R10: V=700, L(1@600) plus a filler. Buying it removes the row; a
    further live answer for the still-current item offering auction 2 at 650 puts it
    back with count 1, price 6s 50c, profit each +50c, total +50c. Buying that one
    removes it again [GUARD]."""
    a = _boot()
    item = 2976
    _stage(a, [
        (item, "Hunting Gloves", 700, [(1, 600)]),
        (FILLER_LOW, "Filler Low", 200, [(1, 195)]),
    ])
    _item_bags(a, item)

    click_row(a, row_of(a, item))
    stage_item_search_results(a, item, [
        {"auctionID": 1, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, item)
    _press(a)
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 1)
    assert item not in _ids(a), "arrange: the scan-staged unit is spent"

    stage_item_search_results(a, item, [
        {"auctionID": 2, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, item)

    assert _cols(a, item) == ("1", "6s 50c", "+50c", "+50c")

    _press(a)
    assert modern_bid_calls(a)[-1] == {"auctionID": 2, "amount": 650}
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 2)
    assert item not in _ids(a)


# ── restage ──────────────────────────────────────────────────────────────────────

def test_a_restage_of_the_same_scan_keeps_the_remainder_and_a_changed_newer_scan_replaces_it():
    """[RED] I6, REWRITTEN for ADR 0456 D3: after buying 3 of B2's 9 units (6 / +18c), a
    restage of the same scan applies the remembered purchase (still 6 / +18c). A NEWER
    scan (one listing L(4@300), V=100) is ground truth and shows 4 / +1s 0c, the old
    purchase not subtracted from it."""
    a = _boot()
    _stage_b2(a)
    _buy_commodity(a, B2, 3, 10)
    assert _cols(a, B2)[3] == "+18c"

    request_scan(a)
    fire_replicate_update(a)
    count, _, _, total = _cols(a, B2)
    assert (count, total) == ("6", "+18c")

    a.set_time(int(a.g.GetServerTime()) + 1000)
    _stage_one(a, B2, 100, [(4, 300)], name=B2_NAME)
    count, _, _, total = _cols(a, B2)
    assert (count, total) == ("4", "+1s 0c")


def test_a_restage_that_shrinks_the_board_clears_the_vacated_slots():
    """[RED] R1: a 3-item board restaged with only one item blanks the totals of slots
    2 and 3."""
    a = _boot()
    _stage(a, [
        (4001, "Item X", 200, [(1, 100)]),
        (4002, "Item Y", 200, [(1, 150)]),
        (4003, "Item Z", 200, [(1, 190)]),
    ])
    assert row_total_profit_text(a, 3) == "+10c"

    _stage(a, [(4001, "Item X", 200, [(1, 100)])])

    assert row_total_profit_text(a, 1) == "+1s 0c"
    assert row_total_profit_text(a, 2) == ""
    assert row_total_profit_text(a, 3) == ""
