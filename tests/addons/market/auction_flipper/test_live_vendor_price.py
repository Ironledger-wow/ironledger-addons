"""ADR 0323 R9 -- a vendor price is the client's current answer, never a remembered
one. Red phase (`red-phase`, ADR 0139), authoring the orchestrator's ratified plan
for `docs/decisions/0323-the-market-source-on-a-second-client.md` R9 verbatim.

Measured incident (2026-10-09, Forever beta): item 20744 Minor Wizard Oil's catalog
entry was written "500,1,0,8,1,5<link>" at its first sighting; the client's
`C_Item.GetItemInfo` answer later changed to 100 (and so did the tooltip and
Auctionator), but `addons/Ironledger_Market/Ironledger_Market.lua`'s `updateItemDBEntry`
("already resolved -- never downgraded", the comment near line 195) kept the
catalog entry -- and `Ironledger_Market.GetVendorPrice` -- pinned at 500 forever.
AuctionFlipper then staged and bought the item as a flip against AH listings at 300
each: a real loss, since the vendor actually paid only 100.

Two rules replace the old one (R9), and neither exists in the shipped addons today,
so every `[RED]` test below fails on an assertion against the OLD, still-shipped
behaviour (the stale catalog price winning, or a press buying/confirming on a price
that has since moved) -- never on a harness/mock error:

  1. `Ironledger_Market.lua` -- each scan REWRITES an item's catalog entry from the
     client's CURRENT `C_Item.GetItemInfo` answer whenever it differs from the
     stored one (latest wins); an uncached answer still never overwrites a resolved
     entry with a bare link (unchanged -- see the [GUARD] below).
  2. `Features/AuctionFlipper.lua` -- the flipper reads the vendor price LIVE from
     `C_Item.GetItemInfo`, both when it judges a row's margin at staging and again
     at the press, and refuses the buy ("vendor price changed") when the live
     answer is absent or makes the row unprofitable. A stored (catalog) price is
     never enough on its own to spend gold.

Boot idiom, helpers and mocks are reused verbatim from
`tests/addons/market/test_record.py` (`boot_ironledger_market`/`stage_item_info`/
`unstage_item_info`/`item_db`/`get_vendor_price`) and `tests/addons/market/auction_flipper/test_modern_buy.py`
(`boot_ironledger_market(client="forever", with_flipper=True)`/`click_row`/`row_of`/
the commodity and item search-result mocks).
"""
from __future__ import annotations


from tests.auctionflipper_mock import (
    state_line_text,
    candidates,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    fire_commodity_price_updated,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    row_of,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_search_results,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    get_vendor_price,
    item_db,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
    unstage_item_info,
)

OIL = 20744   # Minor Wizard Oil -- the measured item (2026-10-09, Forever beta)


def _stage_oil_candidate(a, *, vendor_price: int = 500, buyout: int = 300) -> str:
    """Land one scan with ONE Minor Wizard Oil listing, resolved at `vendor_price`
    at scan time. Returns the item's hyperlink (the key the catalog resolves it
    under)."""
    oil_link = link(OIL, "Minor Wizard Oil")
    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=vendor_price)
    stage_replicate_rows(a, [replicate_row(OIL, item_link=oil_link, count=1, buyout=buyout)])
    request_and_answer(a)
    return oil_link


def _bag_ample_for_oil(a) -> None:
    stage_item_info(a, OIL, stack_count=20)
    stage_container_free_slots(a, 0, 10)


# ── 1/2. Ironledger_Market.lua -- the catalog rewrite rule (R9.1) ──────────────────────

def test_catalog_entry_rewrites_from_a_differing_live_answer():
    """[RED] R9.1: a second scan's `C_Item.GetItemInfo` answer differs from the
    stored one (500 -> 100, the measured incident) -- the catalog entry is
    REWRITTEN (latest wins), not frozen at its first sighting."""
    a = boot_ironledger_market()
    oil_link = _stage_oil_candidate(a, vendor_price=500)
    assert item_db(a)["i20744"].startswith("500,")
    assert get_vendor_price(a, OIL) == 500

    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=100)
    stage_replicate_rows(a, [replicate_row(OIL, item_link=oil_link, count=1, buyout=300)])
    request_and_answer(a)

    assert item_db(a)["i20744"].startswith("100,")
    assert get_vendor_price(a, OIL) == 100


def test_guard_uncached_answer_still_never_downgrades_a_resolved_entry_to_a_bare_link():
    """[GUARD] R9.1's second clause, unchanged by the rewrite rule above: a scan
    whose live answer goes uncached (a client cache quirk) never reverts an
    already-resolved catalog entry back to a bare link."""
    a = boot_ironledger_market()
    oil_link = _stage_oil_candidate(a, vendor_price=500)
    assert item_db(a)["i20744"].startswith("500,")

    unstage_item_info(a, oil_link)
    stage_replicate_rows(a, [replicate_row(OIL, item_link=oil_link, count=1, buyout=300)])
    request_and_answer(a)

    assert item_db(a)["i20744"].startswith("500,")
    assert get_vendor_price(a, OIL) == 500


# ── 3. AuctionFlipper.lua -- staging reads the live price (R9.2) ───────────────────

def test_stage_uses_the_live_vendor_price_not_the_frozen_catalog_one():
    """[RED] R9.2: the catalog was written while the vendor price was 500 (scan
    time); the client's live answer has since dropped to 100 with no rescan at
    all -- a restage must judge margin against the LIVE price (300 buyout >= 100
    live price: unprofitable), never the catalog's stale 500."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    oil_link = _stage_oil_candidate(a, vendor_price=500, buyout=300)
    assert row_of(a, OIL)   # setup sanity: profitable at the scan-time price

    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=100)
    a.g.AuctionFlipper.Stage(True)

    assert all(c.get("itemId") != OIL for c in candidates(a))


# ── 4/5/6. AuctionFlipper.lua -- the press-time check (R9.2) ───────────────────────

def test_press_time_check_commodity_cancels_when_the_live_price_drops_before_confirming():
    """[RED] R9.2, commodity branch: the quote was armed and priced while the live
    vendor price was 500 (profitable: 600 < 500*5); the client's own answer drops to
    100 before the SECOND press (600 >= 100*5 now) -- the press must cancel rather
    than confirm, naming "vendor price changed", never the pre-existing "unprofitable"
    (that reason stays pinned, unchanged, for a quote that was never profitable in
    the first place -- see `tests/addons/market/auction_flipper/test_modern_buy.py`)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    oil_link = _stage_oil_candidate(a, vendor_price=500, buyout=300)
    _bag_ample_for_oil(a)

    click_row(a, row_of(a, OIL))
    stage_commodity_search_results(a, OIL, [{"unitPrice": 120, "quantity": 5,
                                              "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, OIL)
    a.g.AuctionFlipper.Execute()   # press 1: Start(20744, 5, 120)
    fire_commodity_price_updated(a, 120, 600)   # quoted total: 600

    # The client's own live answer drops -- the catalog is untouched (no rescan).
    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=100)

    a.g.AuctionFlipper.Execute()   # press 2

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1
    action = last_action(a)
    assert action is not None and action.get("reason") == "vendor price changed"


def test_press_time_check_item_refuses_when_the_live_price_drops_before_the_press():
    """[RED] R9.2, item branch: armed (buyout 300, live price 500 at the click/arm
    answer); the client's live answer drops to 100 before the press (300 is no
    longer below vendor) -- the press must refuse rather than buy, naming "vendor
    price changed"."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    oil_link = _stage_oil_candidate(a, vendor_price=500, buyout=300)
    _bag_ample_for_oil(a)

    click_row(a, row_of(a, OIL))
    stage_item_search_results(a, OIL, [{"auctionID": 1, "buyoutAmount": 300, "quantity": 1}])
    fire_item_search_results_updated(a, OIL)

    # The client's own live answer drops, both the link-keyed and id-keyed forms
    # (the implementation's own lookup key is not pinned by this test either way).
    stage_item_info(a, oil_link, name="Minor Wizard Oil", sell_price=100)
    stage_item_info(a, OIL, sell_price=100, stack_count=20)

    a.g.AuctionFlipper.Execute()

    assert modern_bid_calls(a) == []
    action = last_action(a)
    assert action is not None and action.get("reason") == "vendor price changed"
    # The window says why, so the operator is not left guessing at a dead press.
    assert state_line_text(a) == "The vendor price for this item changed. Click the row again."


def test_press_time_check_absent_live_price_refuses_the_press():
    """[RED] R9.2: an absent live price (uncached) is never enough on its own to
    spend gold, even with an already-armed row and a healthy catalog price."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    oil_link = _stage_oil_candidate(a, vendor_price=500, buyout=300)
    _bag_ample_for_oil(a)

    click_row(a, row_of(a, OIL))
    stage_item_search_results(a, OIL, [{"auctionID": 1, "buyoutAmount": 300, "quantity": 1}])
    fire_item_search_results_updated(a, OIL)

    unstage_item_info(a, oil_link)
    unstage_item_info(a, OIL)

    a.g.AuctionFlipper.Execute()

    assert modern_bid_calls(a) == []
    action = last_action(a)
    assert action is not None and action.get("reason") == "vendor price changed"
