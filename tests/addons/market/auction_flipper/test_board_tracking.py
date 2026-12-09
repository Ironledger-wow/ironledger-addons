"""ADR 0323 R8 -- RED phase (`red-phase`, ADR 0139), authoring the orchestrator's
ratified test plan verbatim against the operator's "Rulings at implementation" R8 in
`docs/decisions/0323-the-market-source-on-a-second-client.md` ("The board tracks what
is still worth buying").

Measured incident (2026-10-09, Lurch on the Forever beta): a scan with Gooey Spider
Leg (itemID 2251, vendor sell price 12c) listed as a 3-stack for 30c and a 6-stack for
60c (both profitable: unit price 10c < vendor 12c) plus one-unit listings at 12c (NOT
profitable: unit price equals vendor, fails the existing strict `> 0` margin test).
The flipper bought all 9 profitable units for 90c through quote-and-confirm, and the
row stayed on the board.

The feature is MISSING today in two distinct, independently-wrong ways this file pins
separately:

1. **The modern board's row count is the qualifying-LISTING count, never the unit
   count.** `groupItemRowsForModernBoard` (`addons/Ironledger_Market/Features/
   AuctionFlipper.lua`) sets `quantity = #rows` -- the number of qualifying listings
   `evaluateItemListings` returned -- so Gooey's row (2 profitable listings totalling 9
   units) names itself "x2", never "x9". Every `[RED]` test that stages Gooey's exact
   measured scan (`_stage_board` below) fails on this today.
2. **`retireModernRow` decrements a hard-coded 1 regardless of how many units a
   landed purchase actually bought**, and only table.remove()s outright when the
   row's OWN (wrong, listing-count) quantity was already <= 1 -- it never reads
   `quoteQty`/the purchased result's own quantity at all. This is the incident
   itself: Gooey's row (staged at the wrong count of 2) drops to 1 and stays, instead
   of retiring at 9/9 bought.
3. **Nothing ever retires a row off a live search answer that finds no profitable
   result at all** (bought out, or priced up since the scan) -- the row simply sits
   there showing a stale, no-longer-true "profitable" count forever, with no rescan
   to correct it.

Boot idiom, harness helpers and money/bag staging all reused verbatim from
`tests/addons/market/auction_flipper/test_modern_buy.py` and `tests/addons/market/auction_flipper/test_grouped_items.py`
(`boot_ironledger_market(client="forever", with_flipper=True)`, `click_row`/`row_of`/
`row_name_text`, `stage_commodity_search_results`/`fire_commodity_search_results_updated`,
`stage_item_search_results`/`fire_item_search_results_updated`,
`stage_container_free_slots`/`stage_item_info`'s id-keyed bag-cap lookup). No new mock
helper was needed -- every accessor this file reads already exists.

**Re-check of the two existing files for the old listing-count reading (per the
plan's own instruction):** neither `tests/addons/market/auction_flipper/test_grouped_items.py` nor
`tests/addons/market/auction_flipper/test_modern_buy.py` needed a change. Every scenario in those
files that stages a MULTI-unit listing (`test_measured_grouped_result_is_buyable_...`
and friends in grouped_items.py's section A) uses that quantity only for the LIVE
margin/bag-cap formula (ADR 0322 R6's own click-time arithmetic), never for a board
row's displayed COUNT. Every scenario in either file that DOES read a board row's
displayed count or its post-purchase decrement
(`test_scan_with_many_listings_of_one_item_boards_exactly_one_row_per_item`,
`test_a_landed_purchase_decrements_the_grouped_count_without_a_rescan`,
`test_guard_era_keeps_one_row_per_listing`) deliberately stages ONE-UNIT auctions,
where the listing count and the unit count are the same number by construction -- so
R8's fix changes neither test's expected numbers. `test_commodity_purchase_succeeded_
retires_the_row_with_no_restage` in modern_buy.py stages a single one-unit listing and
confirms a 5-unit quote, so under either the old or the new arithmetic the row's count
(1) is exhausted and removed -- also unaffected.

**Interpretive notes flagged for the orchestrator (not re-litigated here):**

* **Test 4** (the item path, "3 one-unit Minor Wizard Oil auctions ... x3 ... x2") is
  deliberately NOT a genuine right-reason red for either half of R8: with every
  auction holding exactly one unit, the listing count and the unit count collapse to
  the same number both before and after the fix, and the EXISTING decrement-by-one
  behaviour for an item purchase already produces "x3" -> "x2" today, unchanged by
  R8 (an item buy retires "one auction's units", which for a one-unit auction is 1).
  The plan's own parenthetical anticipates this ("the existing grouped-items
  decrement test may already cover this; keep it consistent"). Written here anyway,
  verbatim, per the plan; confirmed GREEN today in the Red Proof section below, not
  forced red.
* **Test 7**'s sub-cases (money-capped-to-zero "stays"; ADR 0476 replaced the bag case) are
  similarly not a red TODAY in isolation: nothing currently ever removes a row off a
  live search answer at all, so "the row stays" already holds trivially. They are
  written and kept as guards against an over-eager green-phase implementation that
  would remove ANY zero-quantity live result rather than only a genuinely
  no-longer-profitable one (R8: "stays... because clearing bags or adding gold makes
  it buyable again") -- the plan did not tag them `[GUARD]` explicitly, but their
  content is a ratchet by construction given test 5/6 already cover the removal side
  of the same branch.
"""
from __future__ import annotations


from tests.auctionflipper_mock import (
    buy_button_label,
    candidates,
    click_row,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    modern_bid_calls,
    row_count_text,
    row_name_text,
    row_of,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_search_results,
    state_line_text,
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

# The measured item: Gooey Spider Leg, vendor sell price 12c.
GOOEY = 2251
GOOEY_NAME = "Gooey Spider Leg"
GOOEY_VENDOR = 12

# Two filler items staged alongside Gooey so the board is never empty once Gooey's
# row is removed -- one ranks ABOVE Gooey's total margin (18c: 6c off the 3-stack +
# 12c off the 6-stack), one BELOW, so a test can prove the remaining rows keep their
# relative order.
FILLER_HIGH = 3001   # vendor 200, buyout 100 -> total margin 100 (> Gooey's 18)
FILLER_LOW = 3002    # vendor 200, buyout 195 -> total margin 5    (< Gooey's 18)


def _stage_board(a) -> None:
    """Land one scan: Gooey Spider Leg's exact measured listings (a profitable
    3-stack for 30c, a profitable 6-stack for 60c, and two NOT-profitable one-unit
    listings at 12c -- unit price 12 equals vendor 12, failing the existing strict
    `> 0` margin test) plus the two filler items."""
    gooey_link = link(GOOEY, GOOEY_NAME)
    stage_item_info(a, gooey_link, name=GOOEY_NAME, sell_price=GOOEY_VENDOR)
    high_link = link(FILLER_HIGH, "Filler High")
    stage_item_info(a, high_link, name="Filler High", sell_price=200)
    low_link = link(FILLER_LOW, "Filler Low")
    stage_item_info(a, low_link, name="Filler Low", sell_price=200)

    stage_replicate_rows(a, [
        replicate_row(GOOEY, item_link=gooey_link, count=3, buyout=30),
        replicate_row(GOOEY, item_link=gooey_link, count=6, buyout=60),
        replicate_row(GOOEY, item_link=gooey_link, count=1, buyout=12),
        replicate_row(GOOEY, item_link=gooey_link, count=1, buyout=12),
        replicate_row(FILLER_HIGH, item_link=high_link, count=1, buyout=100),
        replicate_row(FILLER_LOW, item_link=low_link, count=1, buyout=195),
    ])
    request_and_answer(a)


def _press(a) -> None:
    a.g.AuctionFlipper.Execute()


def _click_and_answer_commodity(a, item_id, tiers) -> None:
    click_row(a, row_of(a, item_id))
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)


# ── 1. the board names its profitable UNITS, never the listing count ────────────

def test_row_name_shows_units_not_listing_count():
    """[RED] R8: 3 + 6 = 9 profitable units across 2 listings -> a Count of "9",
    never "2" (today's `groupItemRowsForModernBoard` sets `quantity = #rows`, the
    qualifying LISTING count).

    **Rewritten for ADR 0323 R12 (red-phase, ADR 0139):** the count used to be read
    off the name text's own " x<count>" suffix; R12 moves it into its own
    `row.countText` field and the name never carries that suffix at all -- see
    `tests/addons/market/auction_flipper/test_column_headers.py`'s module docstring for the full
    R12 plan. R8's own "units, never listings" claim is now pinned on
    `row_count_text` directly."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    row = row_of(a, GOOEY)

    name_text = row_name_text(a, row)
    assert name_text is not None
    assert "Gooey Spider Leg" in name_text
    assert "x9" not in name_text and "x2" not in name_text

    assert row_count_text(a, row) == "9", (
        "R8: the board names its profitable UNITS (9), never the listing count (2)")


# ── 2. the measured incident itself: buying every unit retires the row ──────────

def test_commodity_purchase_exhausting_every_unit_removes_the_row_and_keeps_order():
    """[RED] R8, the reported incident verbatim: a quote covering the FULL staged
    count (9 units at 10c, total 90c) retires the row entirely once confirmed --
    today `retireModernRow` decrements a hard-coded 1 off the row's own (wrong)
    listing-count quantity (2), so it drops to 1 and stays, which is exactly "bought
    all 9 ... row stayed on the board". The remaining rows (the two fillers) must
    keep their relative board order."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    stage_item_info(a, GOOEY, stack_count=50)
    stage_container_free_slots(a, 0, 50)

    _click_and_answer_commodity(a, GOOEY, [
        {"unitPrice": 10, "quantity": 9, "timeLeftSeconds": 1000},
        {"unitPrice": 12, "quantity": 50, "timeLeftSeconds": 1000},
    ])
    _press(a)   # press 1: Start(2251, 9, 10)
    assert commodity_start_calls(a) == [{"itemID": GOOEY, "quantity": 9, "unitPrice": 10}]

    fire_commodity_price_updated(a, 10, 90)
    _press(a)   # press 2: Confirm(2251, 9)
    assert commodity_confirm_calls(a) == [{"itemID": GOOEY, "quantity": 9}]

    fire_commodity_purchase_succeeded(a)

    ids = [c.get("itemId") for c in candidates(a)]
    assert GOOEY not in ids, "a purchase covering all 9 staged units must retire the row"
    assert ids == [FILLER_HIGH, FILLER_LOW], "the remaining rows must keep their order"


# ── 3. a purchase capped below the full count decrements and stays ──────────────

def test_commodity_purchase_capped_below_full_count_decrements_and_stays():
    """[RED] R8: money affords only 5 of the 9 staged units -> the row decrements by
    the units actually bought (5), leaving "x4" and staying on the board -- never a
    full removal (today's behaviour once the board-count fix alone is imagined
    applied without the decrement-amount fix) and never a flat -1 (today's actual
    behaviour)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    stage_item_info(a, GOOEY, stack_count=50)
    stage_container_free_slots(a, 0, 50)
    # Lowered AFTER staging (D4a's own money read is LIVE, at Stage() time too) --
    # staging with money=50 up front would reject Gooey's own 60c 6-stack listing
    # as "unaffordable" before it ever reaches the board at all.
    a.g.MOCK_SET_MONEY(50)

    _click_and_answer_commodity(a, GOOEY, [
        {"unitPrice": 10, "quantity": 9, "timeLeftSeconds": 1000},
    ])
    _press(a)   # press 1: Start(2251, 5, 10) -- money caps the plan at 5
    assert commodity_start_calls(a) == [{"itemID": GOOEY, "quantity": 5, "unitPrice": 10}]

    fire_commodity_price_updated(a, 10, 50)
    _press(a)   # press 2: Confirm(2251, 5)
    assert commodity_confirm_calls(a) == [{"itemID": GOOEY, "quantity": 5}]

    fire_commodity_purchase_succeeded(a)

    # Rewritten for ADR 0323 R12 (red-phase, ADR 0139): the count now lives in its
    # own `row.countText` field, never in the name's " x<count>" suffix.
    row = row_of(a, GOOEY)
    assert row_count_text(a, row) == "4"
    name_text = row_name_text(a, row)
    assert name_text is not None
    assert "x4" not in name_text


# ── 4. the item path, deliberately NOT a genuine red (see module docstring) ─────

MINOR_WIZARD_OIL = 20744


def test_item_path_units_equal_listing_count_and_decrements_by_one():
    """3 profitable one-unit Minor Wizard Oil auctions board with a Count of "3";
    one landed item buy decrements it to "2" -- the SAME arithmetic
    `tests/addons/market/auction_flipper/test_grouped_items.py`'s
    `test_a_landed_purchase_decrements_the_grouped_count_without_a_rescan` already
    pins (207 -> 206), at a smaller count. NOT tagged [RED] for R8's own decrement
    arithmetic: see this file's module docstring for why a one-unit auction
    collapses R8's two fixes into the existing behaviour.

    **Rewritten for ADR 0323 R12 (red-phase, ADR 0139):** the count used to be read
    off the name text's own " x<count>" suffix (confirmed GREEN under the OLD
    rendering); R12 moves it into its own `row.countText` field, so the count
    assertions below now target `row_count_text` and ARE expected to go [RED] on
    R12 alone, even though R8's underlying decrement arithmetic stays unchanged and
    green."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    item_link = link(MINOR_WIZARD_OIL, "Minor Wizard Oil")
    stage_item_info(a, item_link, name="Minor Wizard Oil", sell_price=500)
    stage_replicate_rows(a, [
        replicate_row(MINOR_WIZARD_OIL, item_link=item_link, count=1, buyout=200),
        replicate_row(MINOR_WIZARD_OIL, item_link=item_link, count=1, buyout=200),
        replicate_row(MINOR_WIZARD_OIL, item_link=item_link, count=1, buyout=200),
    ])
    request_and_answer(a)
    stage_item_info(a, MINOR_WIZARD_OIL, stack_count=1)
    stage_container_free_slots(a, 0, 10)

    row = row_of(a, MINOR_WIZARD_OIL)
    assert row_count_text(a, row) == "3"
    name_text = row_name_text(a, row)
    assert name_text is not None
    assert "x3" not in name_text

    click_row(a, row)
    stage_item_search_results(a, MINOR_WIZARD_OIL, [
        {"auctionID": 48809850, "buyoutAmount": 200, "quantity": 3, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, MINOR_WIZARD_OIL)
    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 48809850, "amount": 200}]
    # REWRITTEN for ADR 0456 D2: the press retires nothing; the unit leaves the row when
    # the server confirms the buyout (AUCTION_HOUSE_PURCHASE_COMPLETED for its auction id).
    assert row_count_text(a, row_of(a, MINOR_WIZARD_OIL)) == "3"
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 48809850)
    row = row_of(a, MINOR_WIZARD_OIL)
    assert row_count_text(a, row) == "2"
    name_text = row_name_text(a, row)
    assert name_text is not None
    assert "x2" not in name_text


# ── 5/6. a click that finds nothing profitable retires the row outright ─────────

def test_commodity_click_with_no_profitable_tier_removes_the_row():
    """[RED] R8: a click whose LIVE commodity answer has no tier below vendor price
    (bought out, or priced up since the scan) retires the row outright -- today
    nothing ever removes a row off a live search answer, so Gooey's (stale) row
    survives untouched."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    stage_item_info(a, GOOEY, stack_count=50)
    stage_container_free_slots(a, 0, 50)

    _click_and_answer_commodity(a, GOOEY, [
        {"unitPrice": 15, "quantity": 50, "timeLeftSeconds": 1000},
    ])

    assert state_line_text(a) == "Gooey Spider Leg no longer available."
    ids = [c.get("itemId") for c in candidates(a)]
    assert GOOEY not in ids


def test_item_click_with_no_profitable_result_removes_the_row():
    """[RED] R8: same as the commodity case above, for an item click whose live
    answer has no profitable result (every buyout at or above vendor)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    item_id, name, vendor = 2976, "Hunting Gloves", 700
    item_link = link(item_id, name)
    stage_item_info(a, item_link, name=name, sell_price=vendor)
    stage_replicate_rows(a, [
        replicate_row(item_id, item_link=item_link, count=1, buyout=600),
    ])
    request_and_answer(a)
    stage_item_info(a, item_id, stack_count=1)
    stage_container_free_slots(a, 0, 10)

    click_row(a, row_of(a, item_id))
    stage_item_search_results(a, item_id, [
        {"auctionID": 300, "buyoutAmount": 750, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, item_id)

    ids = [c.get("itemId") for c in candidates(a)]
    assert item_id not in ids


# ── 7. gold-capped to zero STAYS; bag space never caps (ADR 0476) ────────────────

def test_commodity_with_no_bag_space_is_sized_and_armed_not_capped():
    """ADR 0476: a profitable commodity answer with zero free bag slots is sized to
    every profitable unit and armed ("Get quote"); the row stays on the board."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    stage_item_info(a, GOOEY, stack_count=20)
    stage_container_free_slots(a, 0, 0)

    _click_and_answer_commodity(a, GOOEY, [
        {"unitPrice": 10, "quantity": 5, "timeLeftSeconds": 1000},
    ])

    assert state_line_text(a) == "Press to get a quote for 5 at up to 10c each."
    assert GOOEY in [c.get("itemId") for c in candidates(a)]
    assert buy_button_label(a) == "Get quote"


def test_commodity_money_capped_to_zero_stays_on_the_board_with_the_money_line():
    """Same as above, gold-capped: no money for even one unit."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    stage_item_info(a, GOOEY, stack_count=20)
    stage_container_free_slots(a, 0, 10)
    # Lowered AFTER staging -- see test_commodity_purchase_capped_below_full_count_
    # decrements_and_stays above for why money=0 at BOOT would empty the board
    # before this test ever gets to click anything.
    a.g.MOCK_SET_MONEY(0)

    _click_and_answer_commodity(a, GOOEY, [
        {"unitPrice": 10, "quantity": 5, "timeLeftSeconds": 1000},
    ])

    assert state_line_text(a) == "Not enough money for one unit."
    assert GOOEY in [c.get("itemId") for c in candidates(a)]


# ── 8. the next landed scan brings a removed row back ────────────────────────────

def test_next_landed_scan_brings_a_removed_row_back():
    """[RED] R8: "Every row returns with the next scan" -- after a no-profit click
    retires Gooey's row (test 5's own scenario), a fresh scan landing (the same
    replicate rows, re-read) rebuilds the board from the scan's own ground truth,
    independent of the live click's prior verdict."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_board(a)
    stage_item_info(a, GOOEY, stack_count=50)
    stage_container_free_slots(a, 0, 50)

    _click_and_answer_commodity(a, GOOEY, [
        {"unitPrice": 15, "quantity": 50, "timeLeftSeconds": 1000},
    ])
    assert GOOEY not in [c.get("itemId") for c in candidates(a)], (
        "setup: the row must actually be retired before the restage can be proven "
        "to bring it back")

    # REWRITTEN for ADR 0456 D3: the verdict is remembered for the scan it was learned
    # from (a same-scan restage keeps the row gone); only a NEWER scan brings it back,
    # and the harness clock is constant, so move it first or the scan would be the same.
    a.set_time(int(a.g.GetServerTime()) + 1000)
    request_scan(a)
    fire_replicate_update(a)

    assert GOOEY in [c.get("itemId") for c in candidates(a)]


# ── 9. GUARD: Era's per-listing board is unaffected by R8 ───────────────────────

