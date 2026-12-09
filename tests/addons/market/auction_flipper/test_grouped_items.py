"""ADR 0322 R6 / ADR 0323 R7 -- RED phase (`red-phase`, ADR 0139), authoring the
orchestrator's ratified plan verbatim against the operator's "Rulings at
implementation" sections of
`docs/decisions/0322-a-second-auction-house-arm-for-the-modern-client-api.md` (R6) and
`docs/decisions/0323-the-market-source-on-a-second-client.md` (R7).

Measured fixture: `tests/client_profiles/measurements/forever_beta_1.60.1.70291_auction_shapes.json`
key `item_search_result_grouped` -- 144 one-unit Minor Wizard Oil (20744) auctions at
2s grouped into ONE `GetItemSearchResultInfo` result (`quantity`=144, `buyoutAmount`=200,
one `auctionID`=48809850, vendor sell price 500; bags: backpack 0 free, bag 1 one free;
item family 0; `GetMoney`=2706).

R6 (section A below): `addons/Ironledger_Market/Features/AuctionFlipper.lua`'s
`onItemSearchResultsUpdated` today treats a grouped result's `quantity` as the number
of units ONE auction holds -- multiplying the vendor price by it for the margin check
AND requiring bag room for the WHOLE group before `computeBagCap` -- rather than R6's
correction: `buyoutAmount` is one auction's buyout, margin is judged on ONE unit, and
the bag check needs room for only one auction's units (a non-stacking item: 1; a
stacking item whose per-auction unit count is unmeasured: its own stack size, the
cautious upper bound). Every `[RED]` test below pins a case where the measured/R6
formula and today's shipped formula disagree, so each one fails today for that exact
reason (never a harness/fixture bug).

R7 (section B below): `AuctionFlipper.Stage()` boards one row PER LISTING on every
client today (`evaluateItemListings` returns a row for every qualifying listing, and
`Stage()` flattens all of them straight onto the board with no grouping at all) -- the
exact incident R7 names: 207 profitable Minor Wizard Oil listings filled every visible
row and hid every other item. R7 requires the MODERN arm to board exactly one row per
item (naming the item, its profitable-listing count, cheapest price, and per-unit
margin, sorted by each item's TOTAL margin across its profitable listings); Era keeps
its existing per-listing rows unchanged (section B's one `[GUARD]`).

Section C pins R7's own layout ruling ("The scan summary sits wholly below the title
bar, never under its border art") structurally, via the harness's `_points` anchor
recording (ADR 0319 D13 harness addition 4) -- not a visual/Playwright check, a single
recorded `SetPoint` Y offset.

Boot idiom, harness helpers and money/bag staging all reused verbatim from
`tests/addons/market/auction_flipper/test_modern_buy.py` (`boot_ironledger_market(client="forever",
with_flipper=True)`, `click_row`/`_row_of`, `stage_item_search_results` +
`fire_item_search_results_updated`, `stage_container_free_slots`/`stage_item_info`'s
id-keyed bag-cap lookup) and `tests/addons/market/auction_flipper/test_scan_progress.py` /
`tests/addons/market/auction_flipper/test_screen_actions.py` (`stage_replicate_rows`/`replicate_row`/
`request_and_answer` to land a scan).

**Interpretive choices made while authoring this file (flagged for the orchestrator,
not re-litigated here):**

* Test 2 (no bag room) is explicit in the plan ("reuse the existing 'No bag space for
  this item.' copy"); test 4 (unaffordable) is not -- the plan only parenthesizes
  "(unaffordable)". Byexecuting a literal "not buyable" boolean check alone, test 4
  would ALREADY pass today (the affordability leg, `money >= buyoutAmount`, is
  unaffected by the R6 grouping fix -- it was never scaled by the group's `quantity` in
  either the old or the corrected formula). To make test 4 a genuine right-reason red,
  this file asserts a granular `lastAction.reason` of `"unaffordable"` -- reusing this
  SAME file's own existing vocabulary (`REASON_RANK`'s `"unaffordable"`/`"below
  margin"`/`"no buyout"`, used for the identical cause in the LEGACY staging-time
  rejection reason, a few hundred lines above `onItemSearchResultsUpdated`) rather than
  inventing a new word. Test 2's bag-space reason dict shape
  (`{"ok": False, "reason": "bag space", "itemId": ...}`) mirrors the EXISTING
  commodity-branch precedent (`test_commodity_zero_bag_space_buys_nothing_and_names_the_limit`)
  exactly, for the same symmetry.
* Test 3 (margin failure) and test 5b (stacking-item margin failure) keep the
  EXISTING, already-shipped generic fallback copy ("No profitable listing is up
  now.") -- the plan explicitly quotes this exact string for test 3, so no new reason
  tracking is invented for a margin-only rejection.
"""
from __future__ import annotations


from tests.auctionflipper_mock import (
    row_of,
    buy_button_enabled,
    buy_button_label,
    candidates,
    click_row,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    row_count_text,
    row_name_text,
    row_price_text,
    row_profit_text,
    scan_summary_text,
    search_query_calls,
    stage_container_free_slots,
    stage_item_family,
    stage_item_search_results,
    state_line_text,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)


# ADR 0476: the bag-space check is gone. The R6 cases below that once staged bag room as a
# precondition keep their staging as inert noise (it no longer decides anything); the
# no-room cases now arm and buy (see `tests/addons/market/auction_flipper/test_no_bag_checks_0476.py`).


def _press(a) -> None:
    a.g.AuctionFlipper.Execute()


def _stage_one_listing_board(a, item_id: int, name: str, vendor_price: int) -> None:
    """Land ONE scan holding a single (arbitrary) listing for `item_id`, just enough
    to put it on the board so a row exists to click -- the modern buy DECISION below
    is driven entirely by the LIVE search answer (R1), never by this scan listing."""
    item_link = link(item_id, name)
    stage_item_info(a, item_link, name=name, sell_price=vendor_price)
    stage_replicate_rows(a, [replicate_row(item_id, item_link=item_link, count=1, buyout=1)])
    request_and_answer(a)


# ── A. 0322 R6 -- a grouped item-search result is judged on ONE auction's units ──

def test_measured_grouped_result_is_buyable_with_room_for_one_unit():
    """[GUARD] R6, the measured case: 144 one-unit Minor Wizard Oil auctions grouped
    into one result (quantity=144, buyoutAmount=200, auctionID=48809850), money 2706.
    Margin is judged on ONE unit and the result is buyable (ADR 0476: no bag check;
    the staged 1 free slot is inert)."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=2706)
    _stage_one_listing_board(a, 20744, "Minor Wizard Oil", 500)
    stage_item_info(a, 20744, stack_count=1)   # the id-keyed bag-cap lookup
    stage_container_free_slots(a, 0, 0)
    stage_container_free_slots(a, 1, 1)

    click_row(a, row_of(a, 20744))
    stage_item_search_results(a, 20744, [
        {"auctionID": 48809850, "buyoutAmount": 200, "quantity": 144, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 20744)

    assert buy_button_enabled(a) is True
    assert buy_button_label(a) == "Buy"

    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 48809850, "amount": 200}]


def test_no_bag_room_at_all_still_arms_and_buys_the_result():
    """[RED] ADR 0476: with NEITHER bag holding any free room the grouped result is
    still armed and bought -- the window never checks bag space."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=2706)
    _stage_one_listing_board(a, 20744, "Minor Wizard Oil", 500)
    stage_item_info(a, 20744, stack_count=1)
    stage_container_free_slots(a, 0, 0)
    stage_container_free_slots(a, 1, 0)

    click_row(a, row_of(a, 20744))
    stage_item_search_results(a, 20744, [
        {"auctionID": 48809850, "buyoutAmount": 200, "quantity": 144, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 20744)

    assert buy_button_enabled(a) is True
    assert buy_button_label(a) == "Buy"

    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 48809850, "amount": 200}]


def test_margin_below_vendor_per_unit_refuses_despite_grouped_quantity_profitable():
    """[RED] R6: margin is judged on ONE unit -- buyoutAmount 600 against vendor 500
    fails even though the grouped quantity (10) would read profitable under the OLD
    group-multiplied formula (600 < 500*10). Bag room is kept ample under EITHER
    formula (10 units of room, stack size 1) so only the margin rule is exercised."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one_listing_board(a, 3100, "Stack One Item", 500)
    stage_item_info(a, 3100, stack_count=1)
    stage_container_free_slots(a, 0, 10)

    click_row(a, row_of(a, 3100))
    stage_item_search_results(a, 3100, [
        {"auctionID": 500001, "buyoutAmount": 600, "quantity": 10, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 3100)

    assert state_line_text(a) == "Stack One Item no longer available."
    assert buy_button_enabled(a) is False

    _press(a)

    assert modern_bid_calls(a) == []


def test_unaffordable_one_auction_buyout_refuses_and_names_the_limit():
    """[RED] R6: affordability is judged against ONE auction's buyout -- unaffected by
    the grouping fix itself -- but the item branch today names NO reason at all for
    why nothing is armed ('nothing armed', the same generic value for every cause).
    See this file's module docstring for why this test asserts a granular
    'unaffordable' reason (reusing this file's own existing REASON_RANK vocabulary)
    rather than only the boolean, which would already pass today."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=150)
    _stage_one_listing_board(a, 3101, "Plain Item", 500)
    stage_item_info(a, 3101, stack_count=1)
    stage_container_free_slots(a, 0, 5)

    click_row(a, row_of(a, 3101))
    stage_item_search_results(a, 3101, [
        {"auctionID": 500002, "buyoutAmount": 200, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 3101)

    assert buy_button_enabled(a) is False

    _press(a)

    assert modern_bid_calls(a) == []
    assert last_action(a) == {"ok": False, "reason": "unaffordable", "itemId": 3101}


def test_stacking_item_buyable_with_zero_free_slots():
    """[RED] ADR 0476: a stacking item is buyable with ZERO free slots; margin is
    judged on one unit: 400 < vendor 500."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one_listing_board(a, 4100, "Stacking Reagent", 500)
    stage_item_info(a, 4100, stack_count=20)
    stage_item_family(a, 4100, 0)
    stage_container_free_slots(a, 0, 0)   # no free slot at all: irrelevant (ADR 0476)

    click_row(a, row_of(a, 4100))
    stage_item_search_results(a, 4100, [
        {"auctionID": 600001, "buyoutAmount": 400, "quantity": 100, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 4100)

    assert buy_button_enabled(a) is True
    assert buy_button_label(a) == "Buy"

    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 600001, "amount": 400}]


def test_stacking_item_not_buyable_when_one_unit_margin_fails():
    """[RED] R6: margin is judged on ONE unit even though 600 < vendor(500)*stackSize
    (20) would read profitable under a naive stack-multiplied formula -- the correct
    per-unit comparison (600 against 500) fails. Bag room is kept ample (1000 units)
    under either formula so only the margin rule is exercised."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one_listing_board(a, 4200, "Stacking Reagent Two", 500)
    stage_item_info(a, 4200, stack_count=20)
    stage_item_family(a, 4200, 0)
    stage_container_free_slots(a, 0, 50)   # 50*20 = 1000 units, ample either way

    click_row(a, row_of(a, 4200))
    stage_item_search_results(a, 4200, [
        {"auctionID": 600002, "buyoutAmount": 600, "quantity": 100, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 4200)

    assert state_line_text(a) == "Stacking Reagent Two no longer available."
    assert buy_button_enabled(a) is False

    _press(a)

    assert modern_bid_calls(a) == []


def test_picks_the_result_with_the_best_one_auction_margin():
    """[RED] R6: among several results, a press buys the one with the greatest
    ONE-AUCTION margin -- never the one with the greatest GROUP-multiplied margin the
    OLD formula ranked by. Result A (buyout 300, quantity 10): one-auction margin 200,
    OLD group margin 4700. Result B (buyout 450, quantity 100): one-auction margin 50,
    OLD group margin 49550 -- the OLD formula wrongly prefers B."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one_listing_board(a, 4300, "Multi Listing Item", 500)
    stage_item_info(a, 4300, stack_count=1)
    stage_container_free_slots(a, 0, 1000)

    click_row(a, row_of(a, 4300))
    stage_item_search_results(a, 4300, [
        {"auctionID": 111, "buyoutAmount": 300, "quantity": 10, "timeLeft": 1},
        {"auctionID": 222, "buyoutAmount": 450, "quantity": 100, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 4300)

    assert state_line_text(a) == "Press to buy for 3s 0c."

    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 111, "amount": 300}]


# ── B. 0323 R7 -- the Vendor Flips list boards one row per item (modern arm) ─────

MINOR_WIZARD_OIL = 20744
TRIVIAL_REAGENT = 9100


def _stage_grouped_scan(a, specs: list[tuple[int, str, int, list[tuple[int, int]]]]) -> None:
    """`specs`: `(item_id, name, vendor_price, [(buyout, count), ...])` -- one
    replicate row per listing (so `Stage()` sees that many distinct auctions), landed
    in a single scan. Mirrors `test_auctionflipper_modern_buy.py`'s own
    `_stage_candidates`, extended to several listings per item."""
    rows = []
    for item_id, name, vendor_price, listings in specs:
        item_link = link(item_id, name)
        stage_item_info(a, item_link, name=name, sell_price=vendor_price)
        for buyout, count in listings:
            rows.append(replicate_row(item_id, item_link=item_link, count=count, buyout=buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _stage_207_and_3(a) -> None:
    _stage_grouped_scan(a, [
        (MINOR_WIZARD_OIL, "Minor Wizard Oil", 500, [(200, 1)] * 207),
        (TRIVIAL_REAGENT, "Trivial Reagent", 100, [(90, 1)] * 3),
    ])


def test_scan_with_many_listings_of_one_item_boards_exactly_one_row_per_item():
    """[RED] R7: 207 profitable Minor Wizard Oil listings plus 3 of another item board
    as exactly TWO rows (one per item), never 210 (one per listing -- today's
    behaviour, and the exact incident R7 names). Ordered by TOTAL margin across each
    item's profitable listings, descending, so Minor Wizard Oil (207 x 3s0c, far
    larger) sorts first; its row names the item, its own Count column reads "207",
    and the cheapest price (2s 0c) and the per-unit margin (+3s 0c) still render.

    **Rewritten for ADR 0323 R12 (red-phase, ADR 0139):** the count used to live
    inside the name text ("Minor Wizard Oil x207"); R12 moves it into its own
    `row.countText` field and the name no longer carries an " x<count>" suffix at
    all -- see `tests/addons/market/auction_flipper/test_column_headers.py`'s module docstring for
    the full R12 plan. The name/count assertions below are updated to the split.

    **Rewritten AGAIN for ADR 0323 R13 (red-phase, ADR 0139):** R13's own "Price
    and profit are separate texts" retires R12's "stay combined in `row.infoText`"
    design pin; the price/margin assertions below now read the split
    `row.priceText`/`row.profitText` fields instead (see
    `tests/addons/market/auction_flipper/test_grid_and_selection.py`'s module docstring for the
    full R13 plan). No coverage dropped -- same numeric claims (2s 0c / +3s 0c)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_207_and_3(a)

    rows = candidates(a)
    assert len(rows) == 2
    assert rows[0].get("itemId") == MINOR_WIZARD_OIL

    name_text = row_name_text(a, 1)
    assert name_text is not None
    assert "Minor Wizard Oil" in name_text
    assert "x207" not in name_text

    assert row_count_text(a, 1) == "207"

    price_text = row_price_text(a, 1)
    profit_text = row_profit_text(a, 1)
    assert price_text is not None
    assert "2s 0c" in price_text
    assert profit_text is not None
    assert "+3s 0c" in profit_text


def test_scan_summary_flip_count_counts_items_not_listings():
    """[RED] R7: "the summary's flip count counts items" -- two items qualify (not
    210 listings), so the summary ends '2 flips.'"""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_207_and_3(a)

    text = scan_summary_text(a)
    assert text is not None
    # ADR 0388 R5: the AH is open and nothing is outstanding, so the summary carries a
    # trailing countdown sentence after the counts; the counts part still ends "2 flips."
    assert text.removesuffix(" Next scan in 15m 0s.").endswith("2 flips.")


def test_clicking_the_grouped_row_searches_for_that_item():
    """[RED] R7/R1: clicking the (now single) Minor Wizard Oil row sends
    SendSearchQuery(MakeItemKey(20744)), exactly as 0322 R1 already describes for an
    ungrouped row -- requires the grouped row to exist in the first place."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_207_and_3(a)
    assert len(candidates(a)) == 2   # the grouped row must exist to click it

    click_row(a, row_of(a, MINOR_WIZARD_OIL))

    calls = search_query_calls(a)
    assert calls
    assert calls[-1]["itemKey"]["itemID"] == MINOR_WIZARD_OIL


def test_a_landed_purchase_decrements_the_grouped_count_without_a_rescan():
    """[RED] R7: buying ONE auction off the grouped row drops its displayed count by
    one (x207 -> x206), with no rescan -- today's per-item retirement
    (`retireModernRow`) REMOVES the row OUTRIGHT by identity, which would make Minor
    Wizard Oil disappear entirely rather than count down. Bag/margin are staged ample
    under EITHER the old or the R6-corrected formula, isolating this test to R7's
    decrement behaviour alone."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_207_and_3(a)
    stage_item_info(a, MINOR_WIZARD_OIL, stack_count=1)
    stage_container_free_slots(a, 0, 207)   # ample under the old group-sized bag check too

    click_row(a, row_of(a, MINOR_WIZARD_OIL))
    stage_item_search_results(a, MINOR_WIZARD_OIL, [
        {"auctionID": 48809850, "buyoutAmount": 200, "quantity": 207, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, MINOR_WIZARD_OIL)

    _press(a)

    assert modern_bid_calls(a) == [{"auctionID": 48809850, "amount": 200}]
    # REWRITTEN for ADR 0456 D2: the press retires nothing; the server's
    # AUCTION_HOUSE_PURCHASE_COMPLETED for the auction id the PlaceBid named does.
    assert row_count_text(a, row_of(a, MINOR_WIZARD_OIL)) == "207"
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 48809850)

    rows_after = candidates(a)
    assert any(c.get("itemId") == MINOR_WIZARD_OIL for c in rows_after), (
        "the row was removed outright instead of decremented")
    new_row = row_of(a, MINOR_WIZARD_OIL)
    # Rewritten for ADR 0323 R12 (red-phase, ADR 0139): the count now lives in its
    # own `row.countText` field, never in the name's " x<count>" suffix.
    name_text = row_name_text(a, new_row)
    assert name_text is not None
    assert "x206" not in name_text
    assert row_count_text(a, new_row) == "206"


# ── C. layout (structural only -- the visual check is in game) ──────────────────
