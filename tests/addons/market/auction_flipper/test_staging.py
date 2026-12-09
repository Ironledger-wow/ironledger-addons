"""ADR 0291's `Stage()` on the Forever client: the D6 predicate, D9 buyout-only scope, D7
refusal rails and D5 identity, each driven through a landed replicate scan (ADR 0717 D7).
The board's ordering is the Forever board's own (profit per run, then total profit) and is
pinned by the column-sort and profit-per-run specs.

`Stage()` is pure over the foundation's latest scan and issues NO query; every test here
calls it directly after the scan lands (the scan callback has already staged once, so this
is a restage from the same scan).
"""
from __future__ import annotations


from tests.auctionflipper_mock import candidates, rejected
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    set_realm_id,
    stage_item_info,
    stage_replicate_rows,
)
from tests.suite_defaults import REALM_ID

# Trickster's Leggings of the Owl / of the Bear (F3, the ADR's own live collision):
# distinct item ids sharing a name PREFIX -- the exact join this project's identity rule
# (item id, never name) forbids joining on.
OWL_ITEM_ID = 17743
BEAR_ITEM_ID = 17744
OWL_NAME = "Trickster's Leggings of the Owl"
BEAR_NAME = "Trickster's Leggings of the Bear"


def _stage(items, *, money: int = 10_000_000):
    """Boot the flipper, land ONE scan of `items` -- (item_id, name, vendor_price or None,
    quantity, buyout_total) each; a None vendor price leaves the client with no answer
    for it -- and call the REAL `Stage()`. Returns the addon."""
    a = boot_ironledger_market(with_flipper=True, money=money)
    rows = []
    for item_id, name, vendor_price, quantity, buyout_total in items:
        item_link = link(item_id, name)
        if vendor_price is not None:
            stage_item_info(a, item_link, name=name, sell_price=vendor_price)
        rows.append(replicate_row(item_id, item_link=item_link, count=quantity,
                                  buyout=buyout_total))
    stage_replicate_rows(a, rows)
    request_and_answer(a)
    a.g.AuctionFlipper.Stage()
    return a


def _stage_one(item_id: int, name: str, vendor_price: int | None, quantity: int,
               buyout_total: int, *, money: int = 10_000_000):
    return _stage([(item_id, name, vendor_price, quantity, buyout_total)], money=money)


def _by_item(rows: list, item_id: int) -> dict | None:
    for r in rows:
        if r.get("itemId") == item_id:
            return r
    return None


def test_any_positive_margin_fires():
    """vendorPrice 100, buyoutTotal 99, qty 1 -> STAGED. Pins the operator's ruling
    (addon min_unit_margin=0); would fail under a mirrored 100c floor."""
    a = _stage_one(5002, "Cheap Trinket", vendor_price=100, quantity=1, buyout_total=99)
    rows = candidates(a)
    assert len(rows) == 1 and rows[0].get("itemId") == 5002


def test_zero_margin_does_not_fire():
    """total_margin > 0 is STRICT -- vendorPrice*qty == buyoutTotal must not stage."""
    a = _stage_one(5003, "Break-Even Bauble", vendor_price=100, quantity=1,
                   buyout_total=100)
    assert candidates(a) == []


def test_no_buyout_listing_is_not_a_candidate():
    """A bid-only listing (buyout 0) is refused, reason 'no buyout' (D9 buyout side only)."""
    a = _stage_one(5004, "Bid Only Blade", vendor_price=500, quantity=1, buyout_total=0)
    assert candidates(a) == []
    row = _by_item(rejected(a), 5004)
    assert row is not None, f"expected a rejected row for item 5004, got {rejected(a)!r}"
    assert row.get("reason") == "no buyout"


def test_many_candidates_each_evaluated_independently():
    """One refusal does not short-circuit the rest: item A has no cached vendor price
    (refused), item B qualifies -- B must still be staged."""
    a = _stage([(5006, "No Price Item", None, 1, 50),       # A: no vendor price answer
                (5007, "Qualifying Item", 500, 1, 100)])    # B: qualifies cleanly
    rows = candidates(a)
    assert _by_item(rows, 5007) is not None, f"item B must still be staged: {rows!r}"
    assert _by_item(rejected(a), 5006) is not None, "item A must be recorded as rejected"


def test_unaffordable_at_staging_never_offered():
    """GetMoney below buyoutTotal: refused, reason 'unaffordable', never offered."""
    a = _stage_one(5011, "Pricey Item", vendor_price=1_000_000, quantity=1,
                   buyout_total=500, money=100)
    assert candidates(a) == []
    row = _by_item(rejected(a), 5011)
    assert row is not None, f"expected a rejected row, got {rejected(a)!r}"
    assert row.get("reason") == "unaffordable"


def test_scan_realm_mismatch_refuses_all_candidates():
    """A scan landed on another realm (ADR 0481: another realm id) refuses the candidate,
    reason 'scan realm mismatch'."""
    a = _stage_one(5012, "Wrong Realm Item", vendor_price=500, quantity=1,
                   buyout_total=100)
    set_realm_id(a, REALM_ID + 1)
    a.g.AuctionFlipper.Stage()
    assert candidates(a) == []
    row = _by_item(rejected(a), 5012)
    assert row is not None, f"expected a rejected row, got {rejected(a)!r}"
    assert row.get("reason") == "scan realm mismatch"


# ──────────────────────────────────────────────────────────────────────────────
# E. Identity (D5)
# ──────────────────────────────────────────────────────────────────────────────
def test_item_id_identity_survives_name_prefix_collision():
    """Trickster's Leggings of the Owl / of the Bear -- distinct item ids sharing a
    name PREFIX -- are staged as SEPARATE, correctly-identified candidates."""
    a = _stage([(OWL_ITEM_ID, OWL_NAME, 500, 1, 100),
                (BEAR_ITEM_ID, BEAR_NAME, 500, 1, 200)])
    owl_link, bear_link = link(OWL_ITEM_ID, OWL_NAME), link(BEAR_ITEM_ID, BEAR_NAME)
    rows = candidates(a)
    owl_row = _by_item(rows, OWL_ITEM_ID)
    bear_row = _by_item(rows, BEAR_ITEM_ID)
    assert owl_row is not None and bear_row is not None, f"both must be staged: {rows!r}"
    assert owl_row.get("link") == owl_link
    assert owl_row.get("name") == OWL_NAME
    assert bear_row.get("link") == bear_link
    assert bear_row.get("name") == BEAR_NAME
