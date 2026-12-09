"""RED phase (`red-phase`, ADR 0139) for ADR 0323 R5
(`docs/decisions/0323-the-market-source-on-a-second-client.md`, "Rulings at
implementation"): an item's rejection reason in `AuctionFlipper.rejected` names what
stopped its MOST PROMISING listing, ranked "unaffordable" over "below margin" over
"no buyout" -- never the first reason any listing in the item's ladder happened to
hit.

Code under test: `evaluateItemListings` in
`addons/Ironledger_Market/Features/AuctionFlipper.lua` (today: `reason = reason or ...`,
first listing to fail wins, regardless of how much more promising a LATER listing
was). R5's own measured case (2026-10-08 beta, Minor Wizard Oil, item 20744, vendor
500c, money 75c): listings `[qty 1 buyout 600, qty 1 buyout 300, qty 1 buyout 300]`
report "unaffordable" under the ranked rule; today's first-wins code reports "below
margin" instead (the first listing's margin failure), which is scenario 1 below.

Every scenario runs on the Forever client via `tests.ironledger_market_mock.boot_ironledger_market`
(a real `REPLICATE_ITEM_LIST_UPDATE` answer, D5's own listing order). Scenarios 1-2 are expected RED (today's first-wins
code answers the wrong reason); scenarios 3-5 are GUARD/ratchet -- they already pass
under first-wins (a uniform reason, or a staged candidate that bypasses `reason`
entirely) and must stay green once R5 lands.
"""
from __future__ import annotations

from tests.auctionflipper_mock import candidates, rejected
from tests.ironledger_market_mock import (boot_ironledger_market, link, replicate_row,
                                       request_and_answer, stage_item_info,
                                       stage_replicate_rows)


def _by_item(rows: list, item_id: int) -> dict | None:
    for r in rows:
        if r.get("itemId") == item_id:
            return r
    return None


def _stage(item_id: int, name: str, vendor_price: int, money: int,
           auctions: list[tuple[int, int]]):
    """One `REPLICATE_ITEM_LIST_UPDATE` answer carrying several rows for
    the SAME item id, in the given order (`handleReplicateUpdate` appends to
    `listingsByItemId[itemID]` in `GetReplicateItemInfo` index order, i.e. the order
    the rows are staged in)."""
    a = boot_ironledger_market(with_flipper=True, money=money)
    item_link = link(item_id, name)
    stage_item_info(a, item_link, name=name, rarity=1, sell_price=vendor_price)
    rows = [replicate_row(item_id, item_link=item_link, count=count, buyout=buyout)
            for count, buyout in auctions]
    stage_replicate_rows(a, rows)
    request_and_answer(a)
    a.g.AuctionFlipper.Stage()
    return a


# ──────────────────────────────────────────────────────────────────────────────
# 1. [RED] over-priced first, then an unaffordable-but-profitable listing ->
#    "unaffordable" -- R5's own measured case (Minor Wizard Oil, item 20744, vendor
#    500c, money 75c, listings [qty1@600, qty1@300, qty1@300]).
# ──────────────────────────────────────────────────────────────────────────────
def test_overpriced_then_unaffordable_reports_unaffordable():
    item_id = 20744
    a = _stage(item_id, "Minor Wizard Oil", vendor_price=500, money=75,
               auctions=[(1, 600), (1, 300), (1, 300)])
    assert _by_item(candidates(a), item_id) is None, (
        "item 20744 must not stage -- every listing fails (600 is below margin, "
        "300/300 are profitable but unaffordable at 75c on hand)")
    row = _by_item(rejected(a), item_id)
    assert row is not None, f"expected a rejected row for item {item_id}, got {rejected(a)!r}"
    assert row.get("reason") == "unaffordable", (
        f"the 300c listings are closer to a buy (profitable, just short on gold) than "
        f"the 600c listing's margin failure -- expected 'unaffordable', got {row.get('reason')!r}")


# ──────────────────────────────────────────────────────────────────────────────
# 2. [RED] a no-buyout listing first, then an over-priced one -> "below margin"
#    (a priced-but-unprofitable listing is closer to a buy than one with no buyout
#    at all).
# ──────────────────────────────────────────────────────────────────────────────
def test_no_buyout_then_overpriced_reports_below_margin():
    item_id = 20745
    a = _stage(item_id, "No Buyout Then Overpriced", vendor_price=500,
               money=10_000_000, auctions=[(1, 0), (1, 600)])
    assert _by_item(candidates(a), item_id) is None
    row = _by_item(rejected(a), item_id)
    assert row is not None, f"expected a rejected row for item {item_id}, got {rejected(a)!r}"
    assert row.get("reason") == "below margin", (
        f"a priced-but-unprofitable listing is closer to a buy than a no-buyout one -- "
        f"expected 'below margin', got {row.get('reason')!r}")


# ──────────────────────────────────────────────────────────────────────────────
# 3. [GUARD] only no-buyout listings -> "no buyout" (a uniform reason across every
#    listing; already correct under first-wins and must stay correct under R5).
# ──────────────────────────────────────────────────────────────────────────────
def test_only_no_buyout_listings_reports_no_buyout():
    item_id = 20746
    a = _stage(item_id, "All No Buyout", vendor_price=500, money=10_000_000,
               auctions=[(1, 0), (2, 0)])
    assert _by_item(candidates(a), item_id) is None
    row = _by_item(rejected(a), item_id)
    assert row is not None, f"expected a rejected row for item {item_id}, got {rejected(a)!r}"
    assert row.get("reason") == "no buyout"


# ──────────────────────────────────────────────────────────────────────────────
# 4. [GUARD] only over-priced listings -> "below margin" (uniform reason, already
#    correct under first-wins).
# ──────────────────────────────────────────────────────────────────────────────
def test_only_overpriced_listings_reports_below_margin():
    item_id = 20747
    a = _stage(item_id, "All Overpriced", vendor_price=500, money=10_000_000,
               auctions=[(1, 600), (1, 700)])
    assert _by_item(candidates(a), item_id) is None
    row = _by_item(rejected(a), item_id)
    assert row is not None, f"expected a rejected row for item {item_id}, got {rejected(a)!r}"
    assert row.get("reason") == "below margin"


# ──────────────────────────────────────────────────────────────────────────────
# 5. [GUARD] an affordable profitable listing anywhere in the list -> the item is a
#    CANDIDATE, not in `rejected`, regardless of the other listings' own failures
#    (a staged row bypasses `reason` entirely -- already correct under first-wins).
# ──────────────────────────────────────────────────────────────────────────────
def test_affordable_profitable_listing_anywhere_is_a_candidate():
    item_id = 20748
    a = _stage(item_id, "One Good Listing", vendor_price=500, money=10_000_000,
               auctions=[(1, 600), (1, 50), (1, 0)])
    row = _by_item(candidates(a), item_id)
    assert row is not None, (
        f"the profitable, affordable 50c listing must stage the item: {rejected(a)!r}")
    assert _by_item(rejected(a), item_id) is None, (
        "a staged item must never also appear in rejected")
