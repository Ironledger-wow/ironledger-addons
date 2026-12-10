"""RED phase (`red-phase`, ADR 0139), authoring the synthesized `0291_red_plan.md` §4 D6
shared-fixture pair for ADR 0291 (`docs/decisions/0291-one-keypress-per-purchase-flip-
execution-addon.md`).

D6 duplicates the vendor-flip margin predicate on purpose (Python evaluates history,
Lua evaluates live client state Python cannot see) and pins BOTH implementations
against ONE shared JSON fixture (`tests/fixtures/vendor_flip_predicate_cases.json`) so a
divergence between them reds a test rather than costing gold. The D6 amendment makes the
threshold a PER-SURFACE parameter (Python keeps `min_unit_margin=100`; the addon fires on
ANY positive margin, `min_unit_margin=0`) — the fixture's job is therefore to pin the
EXPRESSION

    total_margin = vendor_price * quantity - buyout_total
    fires  iff   vendor_price is KNOWN
           and   buyout_total > 0
           and   total_margin > 0
           and   total_margin >= min_unit_margin * quantity

evaluated at EACH ROW'S OWN stated `min_unit_margin` (not a single hardcoded constant),
so the same file exercises Python's real deployed threshold (100, via rows named
`python_*`) and the addon's real deployed threshold (0, via rows named `addon_*`) without
drift. Every row's `buyout_total` is EXACTLY divisible by `quantity` — this shared file
does not exercise `backend/ironledger/strategy/plugins/vendor_flip.py`'s own per-level floor-division idiom
(`PriceLevel.ppu = buyout // qty`, an existing/unrelated Python quirk `assess()` already
has), only the D6 margin comparison itself; test 9's separate, Lua-only spec (in
`tests/addons/market/auction_flipper/test_staging.py`) is what proves the addon reads `buyoutTotal`
raw rather than re-deriving it from AHDB's rounded `minBuyout * quantity`.

`backend/ironledger/strategy/plugins/vendor_flip.py` is UNTOUCHED (ADR 0291 Implementation impact: "the Python
pipeline is unchanged") — this file drives the EXISTING `VendorFlip().assess()` through a
tiny STUB `MarketView` (duck-typing `vendor_price`/`name`/`order_book` only, the three
methods `assess()` calls) built fresh per fixture row, never a real DB.

Test 47 (Python) is RED only in the sense that `tests/fixtures/vendor_flip_predicate_cases.json`
is new; the assertions themselves pass today (`vendor_flip.py` already implements the D6
expression correctly at its own threshold) -- this file is a CHARACTERIZATION/regression
pin, not a feature-missing red. Test 48 (Lua) drives the REAL `AuctionFlipper.Stage()`
through the SAME rows.

Test 48 runs on the Forever client (ADR 0717 D7): each fixture row is one replicate
listing in a landed scan, its vendor price the client's live answer (no answer for the
`vendor_price_unknown_never_fires` row). A firing row is one board row whose profit each
(`listingMargin`, the cheapest held listing's unit margin) is the row's `unit_margin`.
"""
from __future__ import annotations

import json

import pytest

from ironledger.market.view import PriceLevel
from ironledger.store.paths import ROOT
from ironledger.strategy.plugins.vendor_flip import VendorFlip
from tests.auctionflipper_mock import candidates
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

_FIXTURE_PATH = ROOT / "tests" / "fixtures" / "vendor_flip_predicate_cases.json"
_CASES: list[dict] = json.loads(_FIXTURE_PATH.read_text())

_PRODUCT_ID = 90210   # arbitrary fixed id -- the stub MarketView ignores it entirely


class _StubMarketView:
    """Duck-types ONLY the three `MarketView` methods `VendorFlip.assess()` calls
    (`vendor_price`, `name`, `order_book`) -- never a real DB, never subclasses the real
    `MarketView`. One order-book level, built so `ppu = buyout_total // quantity` is
    EXACT (the fixture rows are chosen so this never loses precision) -- see module
    docstring for why that precision matters here specifically."""

    def __init__(self, vendor_price: int | None, quantity: int, buyout_total: int):
        self._vendor_price = vendor_price
        self._quantity = quantity
        self._buyout_total = buyout_total

    def vendor_price(self, item_id: int):
        return self._vendor_price

    def name(self, item_id: int) -> str:
        return "Fixture Item"

    def order_book(self, item_id: int) -> list[PriceLevel]:
        if self._quantity <= 0:
            return []
        ppu = self._buyout_total // self._quantity
        return [PriceLevel(ppu=ppu, units=self._quantity, listings=1)]


# ──────────────────────────────────────────────────────────────────────────────
# 47. Python: VendorFlip().assess() through a stub MarketView, per fixture row
# ──────────────────────────────────────────────────────────────────────────────
def _python_applicable(case: dict) -> bool:
    """EVERY row. `VendorFlip(min_unit_margin=...)` accepts any threshold, so every
    fixture row is drivable on the Python side at its OWN stated floor.

    This is deliberately NOT filtered to the deployed threshold. D6 exists so that a
    divergence between the two surfaces reds a test rather than costing gold, and a
    fixture whose rows are each exercised by only ONE surface cannot detect any
    divergence at all - it would be a shared file, not a shared pin. The rows the Lua
    side can drive (`min_unit_margin == 0`, plus the threshold-independent
    unknown-price row) are therefore driven by BOTH surfaces, and those overlapping
    rows are the whole anti-drift guarantee.

    One of them, `addon_zero_margin_does_not_fire`, currently reds against
    `vendor_flip.py`: its loop breaks on `margin < min_unit_margin` (strict), so at a
    threshold of 0 a zero margin does not break and the item FIRES, while D6's
    normative predicate carries `total_margin > 0` as a SEPARATE clause and says it
    must not. That is a real gap between `vendor_flip.py` and the predicate the ADR
    now states normatively - invisible at the deployed threshold of 100 (where
    `margin >= 100` already implies `margin > 0`), and exactly the latent divergence
    D6 was written to surface. It is fixed in the implementation, not hidden by
    narrowing this fixture."""
    return True


_PYTHON_CASES = [c for c in _CASES if _python_applicable(c)]

# Not a test: a collection-time sanity check that the filter above hasn't silently
# collapsed to nothing (or to only the vendor-unknown row) as the fixture evolves --
# parametrize would otherwise just quietly run zero/one cases.
assert any(c["fires"] for c in _PYTHON_CASES) and any(not c["fires"] for c in _PYTHON_CASES), (
    "the Python-applicable fixture subset must cover at least one firing and one "
    "non-firing case")


@pytest.mark.parametrize("case", _PYTHON_CASES, ids=[c["name"] for c in _PYTHON_CASES])
def test_python_predicate_matches_shared_fixture_cases(case):
    view = _StubMarketView(case["vendor_price"], case["quantity"], case["buyout_total"])
    strategy = VendorFlip(min_unit_margin=case["min_unit_margin"])
    a = strategy.assess(view, _PRODUCT_ID)

    fires = bool(a and a.fires)
    assert fires == case["fires"], (
        f"{case['name']}: expected fires={case['fires']}, got {fires} "
        f"(assessment={a!r})")
    if case["fires"]:
        assert a.unit_margin == case["unit_margin"], (
            f"{case['name']}: expected unit_margin={case['unit_margin']}, "
            f"got {a.unit_margin}")


# ──────────────────────────────────────────────────────────────────────────────
# 48. Lua: the REAL AuctionFlipper.Stage(), per fixture row, at the addon's own
#     min_unit_margin=0 threshold — driven through the shared JSON, not re-typed.
# ──────────────────────────────────────────────────────────────────────────────
def _lua_applicable(case: dict) -> bool:
    """`Stage()`'s `min_unit_margin` is a FIXED 0 (D6 amendment) baked into the addon
    itself, not a parameter this harness can override the way `VendorFlip(min_unit_margin=…)`
    can. A row is safely driveable through the REAL addon only when its pinned `fires`
    would hold at threshold 0 too: either it was AUTHORED at threshold 0
    (`min_unit_margin == 0`), or its refusal is threshold-INDEPENDENT (an unknown vendor
    price refuses before any margin math runs at all). A `python_*` row whose `fires`
    is False purely because its total margin clears 0 but not the 100 floor (a positive-
    but-sub-100 margin) would flip to `fires=True` at the addon's real 0 floor — that is
    exactly the D6 amendment's point (the two surfaces deliberately differ), and
    `test_python_predicate_matches_shared_fixture_cases` is what proves THAT case, at
    Python's own real threshold."""
    return case["min_unit_margin"] == 0 or case["vendor_price"] is None


_LUA_CASES = [c for c in _CASES if _lua_applicable(c)]

assert any(c["fires"] for c in _LUA_CASES) and any(not c["fires"] for c in _LUA_CASES), (
    "the addon-applicable fixture subset must cover at least one firing and one "
    "non-firing case")


def _stage_one(case: dict):
    """Boot a fresh AuctionFlipper instance, land a scan holding ONE fixture-row listing,
    call Stage(), and report whether it fired (landed in `candidates`) or was rejected. A
    `vendor_price` of None models the client having no vendor price answer for the item
    -- the real D7 "no vendor price" rail, not "never scanned at all"."""
    a = boot_ironledger_market(with_flipper=True)
    item_id = 77000 + abs(hash(case["name"])) % 1000
    item_link = link(item_id, case["name"])
    if case["vendor_price"] is not None:
        stage_item_info(a, item_link, name=case["name"], sell_price=case["vendor_price"])
    stage_replicate_rows(a, [replicate_row(item_id, item_link=item_link,
                                           count=case["quantity"],
                                           buyout=case["buyout_total"])])
    request_and_answer(a)
    a.g.AuctionFlipper.Stage()
    rows = candidates(a)
    assert len(rows) <= 1, f"{case['name']}: expected at most one candidate, got {rows!r}"
    return (rows[0] if rows else None), item_id


@pytest.mark.parametrize("case", _LUA_CASES, ids=[c["name"] for c in _LUA_CASES])
def test_lua_predicate_matches_shared_fixture_cases(case):
    row, item_id = _stage_one(case)
    if not case["fires"]:
        assert row is None, f"{case['name']}: expected no candidate, got {row!r}"
        return
    assert row is not None and row.get("itemId") == item_id, (
        f"{case['name']}: expected a candidate, got {row!r}")
    assert row.get("listingMargin") == case["unit_margin"], (
        f"{case['name']}: expected profit each {case['unit_margin']}, got {row!r}")
