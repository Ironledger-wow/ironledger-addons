"""ADR 0323 D5: one restage walks the item catalog a bounded number of times.

Measured on the Forever beta (2026-10-07): AuctionFlipper's Stage asked the
foundation for each item's link and vendor price, and each answer walked the whole
item catalog, so a restage over a realm's catalog was quadratic. The client killed
it ("script ran too long" in GetItemLink) and became unresponsive. A catalog walk is
a `pairs()` over the catalog table; the number of those per restage must not grow
with the number of items.
"""
from __future__ import annotations


from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

N_ITEMS = 60
FIRST_ID = 2000

# Wrap the global `pairs` so a walk over the catalog table is counted. The addon
# resolves `pairs` as a global at call time, so the wrap sees every call.
_COUNT_CATALOG_WALKS = """
MOCK_CATALOG_WALKS = 0
local realPairs = pairs
function MOCK_COUNT_WALKS_OF(catalog)
    MOCK_CATALOG_WALKS = 0
    pairs = function(t, ...)
        if t == catalog then MOCK_CATALOG_WALKS = MOCK_CATALOG_WALKS + 1 end
        return realPairs(t, ...)
    end
end
"""


def _walks_during_stage(a, catalog) -> int:
    a.lua.execute(_COUNT_CATALOG_WALKS)
    a.g.MOCK_COUNT_WALKS_OF(catalog)
    a.g.AuctionFlipper.Stage(True)
    return int(a.g.MOCK_CATALOG_WALKS)


def test_forever_restage_walks_the_catalog_a_bounded_number_of_times():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    rows = []
    for i in range(N_ITEMS):
        item_id = FIRST_ID + i
        item_link = link(item_id, f"Item {i}")
        stage_item_info(a, item_link, name=f"Item {i}", rarity=1, sell_price=100)
        rows.append(replicate_row(item_id, item_link=item_link, count=1, buyout=50))
    stage_replicate_rows(a, rows)
    request_and_answer(a)   # ADR 0323 R1/R2: a scan is recorded only on request

    catalog = a.g.Ironledger_MarketDB["itemDB_" + str(a.g.WOW_PROJECT_ID)]
    walks = _walks_during_stage(a, catalog)

    assert len(a.g.AuctionFlipper.candidates) == N_ITEMS
    assert walks <= 2, f"{walks} catalog walks for {N_ITEMS} items"


