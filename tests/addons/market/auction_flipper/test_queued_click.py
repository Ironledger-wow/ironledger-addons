"""ADR 0322 R8/R9 -- "Rulings at implementation" (operator, 2026-10-09). RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's ratified plan verbatim.

R8 replaces R4's flat refusal: a click while
`C_AuctionHouse.IsThrottledMessageSystemReady()` is false no longer drops the click
outright -- it QUEUES that row's search, the state line reports the wait, and the
queued search is sent on the next `AUCTION_HOUSE_THROTTLED_SYSTEM_READY`. Only the
LATEST click is kept: a second click on another row before the throttle frees
replaces the queued one. The STALE test that pinned R4's old refusal copy ("The
auction house is not ready. Click the row again.") is
`tests/addons/market/auction_flipper/test_modern_buy.py::test_click_refuses_when_throttle_not_ready`
-- rewritten in place (renamed
`test_click_while_throttle_not_ready_queues_the_search_for_the_next_ready_event`) in
that same file, named here per this red phase's own report.

R9: your own auctions are never offered. An item search result whose
`containsOwnerItem` or `containsAccountItem` is true is not buyable (the Buy button
stays disabled, a press issues no `PlaceBid`) even when it is otherwise profitable;
a commodity tier with either flag set is excluded from D4a's quantity/price
computation entirely. Every search keeps `separateOwnerItems=false`, the value the
client's own UI sends: a row's kind is learned only from the search's answer, so the
argument cannot differ by kind (ADR 0322 R9).

**Right-reason red, by construction.** Today's `onRowClickModern`/
`onCommoditySearchResultsUpdated`/`onItemSearchResultsUpdated` (ADR 0322, already
shipped) neither queue a refused click, nor read `containsOwnerItem`/
`containsAccountItem` at all. Every `[RED]`
test below reds on that mismatch -- a genuine `AssertionError` -- never a missing
symbol or a harness/mock error.

**Pinned wording (red-phase choice):** the new "queued, waiting on the throttle"
state-line copy is "Waiting for the auction house to be ready." (no em dash),
distinct from the retired flat refusal.
"""
from __future__ import annotations

from tests.auctionflipper_mock import (
    resolve_browse_for_item,
    buy_button_enabled,
    click_row,
    commodity_start_calls,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    row_of,
    search_query_calls,
    set_throttle_ready,
    stage_commodity_search_results,
    stage_container_free_slots,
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

ITEM = 2589          # Linen Cloth, the measured commodity (forever auction_shapes.json)
OTHER = 2600
ITEM_KIND = 2976      # Hunting Gloves -- a non-commodity item in the shared fixtures
COMMODITY_KIND = 2589

WAITING_FOR_THROTTLE = "Waiting for the auction house to be ready."


def _stage_candidates(a, specs):
    """Same idiom as `tests/addons/market/auction_flipper/test_modern_buy.py::_stage_candidates`,
    defined independently here (never imported cross-file) -- `specs`: a list of
    `(item_id, name, vendor_price, scan_buyout, scan_count)`."""
    rows = []
    for item_id, name, vendor_price, scan_buyout, scan_count in specs:
        item_link = link(item_id, name)
        stage_item_info(a, item_link, name=name, sell_price=vendor_price)
        rows.append(replicate_row(item_id, item_link=item_link, count=scan_count,
                                   buyout=scan_buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _stage_candidate(a, item_id=ITEM, name="Linen Cloth", vendor_price=100,
                      scan_buyout=1, scan_count=1):
    _stage_candidates(a, [(item_id, name, vendor_price, scan_buyout, scan_count)])


def _bag_ample(a, item_id: int, stack_count: int = 20, free: int = 10) -> None:
    stage_item_info(a, item_id, stack_count=stack_count)
    stage_container_free_slots(a, 0, free)


def _press(a):
    a.g.AuctionFlipper.Execute()


# ──────────────────────────────────────────────────────────────────────────────
# R8.8: a click while the throttle is not ready queues the search instead of
# dropping it, and sends it on the next AUCTION_HOUSE_THROTTLED_SYSTEM_READY.
# ──────────────────────────────────────────────────────────────────────────────
def test_click_while_not_ready_queues_and_sends_on_the_next_ready_event():
    """[RED] R8: nothing is sent while the throttle is not ready, but the click is
    queued; it is sent once `AUCTION_HOUSE_THROTTLED_SYSTEM_READY` fires."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a)
    set_throttle_ready(a, False)

    click_row(a, row_of(a, ITEM))

    assert search_query_calls(a) == []
    assert state_line_text(a) == WAITING_FOR_THROTTLE

    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    resolve_browse_for_item(a, ITEM)    # ADR 0613 D4: the queued request is the browse

    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["itemKey"]["itemID"] == ITEM


# ──────────────────────────────────────────────────────────────────────────────
# R8.9: a second click on another row before READY replaces the queued one -- only
# the latest clicked item is searched.
# ──────────────────────────────────────────────────────────────────────────────
def test_second_click_before_ready_replaces_the_queued_search():
    """[RED] R8: only the LATEST click survives the wait -- an earlier queued row is
    discarded, never searched."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [
        (ITEM, "Linen Cloth", 100, 1, 1),
        (OTHER, "Other Item", 100, 1, 1),
    ])
    set_throttle_ready(a, False)

    click_row(a, row_of(a, ITEM))
    click_row(a, row_of(a, OTHER))
    assert search_query_calls(a) == []

    set_throttle_ready(a, True)
    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    resolve_browse_for_item(a, OTHER)   # ADR 0613 D4: the queued request is the browse

    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["itemKey"]["itemID"] == OTHER


# ──────────────────────────────────────────────────────────────────────────────
# R9.11: an item search result flagged as the operator's own auction is never
# buyable, even when it is the most profitable live result.
# ──────────────────────────────────────────────────────────────────────────────
def test_item_result_flagged_contains_owner_item_is_not_buyable():
    """[RED] R9: `containsOwnerItem = true` on the ONLY live result disables the Buy
    button and refuses a press -- no `PlaceBid`, even though the result is
    profitable (buyout 600 against a 700 vendor price)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM_KIND, name="Hunting Gloves", vendor_price=700,
                      scan_buyout=600, scan_count=1)
    _bag_ample(a, ITEM_KIND)
    click_row(a, row_of(a, ITEM_KIND))

    stage_item_search_results(a, ITEM_KIND, [
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1,
         "containsOwnerItem": True, "containsAccountItem": False},
    ])
    fire_item_search_results_updated(a, ITEM_KIND)

    assert buy_button_enabled(a) is False

    _press(a)

    assert modern_bid_calls(a) == []


def test_item_result_flagged_contains_account_item_is_not_buyable():
    """[RED] R9: the SAME rail for the account-wide flag -- `containsAccountItem`
    true refuses a press just as `containsOwnerItem` does."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM_KIND, name="Hunting Gloves", vendor_price=700,
                      scan_buyout=600, scan_count=1)
    _bag_ample(a, ITEM_KIND)
    click_row(a, row_of(a, ITEM_KIND))

    stage_item_search_results(a, ITEM_KIND, [
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1,
         "containsOwnerItem": False, "containsAccountItem": True},
    ])
    fire_item_search_results_updated(a, ITEM_KIND)

    assert buy_button_enabled(a) is False

    _press(a)

    assert modern_bid_calls(a) == []


# ──────────────────────────────────────────────────────────────────────────────
# R9.12: a commodity tier flagged as the operator's own is excluded from D4a's
# quantity and marginal-price computation entirely.
# ──────────────────────────────────────────────────────────────────────────────
def test_commodity_tier_flagged_contains_owner_item_is_excluded_from_the_plan():
    """[RED] R9: two tiers staged, the CHEAPER one flagged `containsOwnerItem` --
    the quantity and marginal price must come only from the unflagged, more
    expensive tier (12 units at 40c), never the cheaper flagged one (50 at 10c)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM, vendor_price=100)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))

    stage_commodity_search_results(a, ITEM, [
        {"unitPrice": 10, "quantity": 50, "timeLeftSeconds": 1000,
         "containsOwnerItem": True},
        {"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000,
         "containsOwnerItem": False},
    ])
    fire_commodity_search_results_updated(a, ITEM)

    assert state_line_text(a) == "Press to get a quote for 12 at up to 40c each."

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 12, "unitPrice": 40}]


def test_commodity_tier_flagged_contains_account_item_is_excluded_from_the_plan():
    """[RED] R9: the same exclusion for the account-wide flag."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM, vendor_price=100)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))

    stage_commodity_search_results(a, ITEM, [
        {"unitPrice": 10, "quantity": 50, "timeLeftSeconds": 1000,
         "containsAccountItem": True},
        {"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000,
         "containsAccountItem": False},
    ])
    fire_commodity_search_results_updated(a, ITEM)

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 12, "unitPrice": 40}]


# ──────────────────────────────────────────────────────────────────────────────
# R9: every search keeps separateOwnerItems=false, whatever kind the row answers as.
# ──────────────────────────────────────────────────────────────────────────────
def test_guard_commodity_kind_search_keeps_separate_owner_items_false():
    """[GUARD] the click's search is sent with separateOwnerItems=false, the value
    the client's own UI sends; the kind is unknown when the search goes out."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=COMMODITY_KIND, vendor_price=100)
    _bag_ample(a, COMMODITY_KIND)

    click_row(a, row_of(a, COMMODITY_KIND))
    stage_commodity_search_results(a, COMMODITY_KIND, [
        {"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000},
    ])
    fire_commodity_search_results_updated(a, COMMODITY_KIND)

    calls = search_query_calls(a)
    assert len(calls) == 1
    assert calls[0]["separateOwnerItems"] is False
