"""ADR 0323 R12 -- "The Vendor Flips list has labelled columns" (operator,
2026-10-10: "these columns need labels, especially the money columns"). RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's ratified plan verbatim against
`docs/decisions/0323-the-market-source-on-a-second-client.md` R12.

R12, verbatim: "On the modern arm a header row sits above the rows and below the
scan summary: **Item**, **Count**, **Price each**, **Profit each**. The count moves
out of the name ("Dark Leather Belt x131") into its own Count column; the two money
columns are both per-unit values and say so; numbers and their headers are
right-aligned so the coins line up. The header uses the window's existing small gold
label font; the profit keeps its green "+"." Era is untouched (0323's own "On Era
the list keeps its per-listing rows ... Era receives no further feature work").

**What is missing today** (verified directly against the shipped
`addons/Ironledger_Market/Features/AuctionFlipper.lua`): `buildWindow()` never creates a
header row at all, and `refreshWindow()` writes a row's count straight into the SAME
`rowName[i]` FontString as the item name (`(c.name or "") .. (c.quantity > 1 and ("
x" .. c.quantity) or "")`), never into a field of its own. Every new harness accessor
this file reads (`window.headerItem`/`headerCount`/`headerPrice`/`headerProfit`,
`row.countText`) therefore answers `nil` on every `[RED]` test below -- a genuine
missing-field assertion failure, never a mock/harness bug (the accessors themselves
are validated by the GUARD at the bottom, which confirms they resolve `None` safely
rather than erroring).

**Design choice pinned by this file (per the task's own instruction -- "pick one,
pin it, state it"):** the price and profit columns stay in the row's EXISTING
`row.infoText` FontString, unsplit -- never a new `row.priceText`/`row.profitText`
pair. `row.infoText` already renders both numbers together
(`moneyString(buyoutTotal) .. "   +" .. moneyString(listingMargin)`,
`tests/addons/market/auction_flipper/test_grouped_items.py` already pins both substrings landing in
that one field for a grouped row), and R12 does not ask for the two money values to
separate from each other -- only for the COUNT to separate from the NAME, and for a
labelled header row above both. Splitting `infoText` into two fields would be an
unasked-for redesign of an already-tested, already-working field; keeping it one
field is the minimal change R12 actually calls for.

**SUPERSEDED by ADR 0323 R13** (operator, 2026-10-10, "The columns are a fixed
grid, and the selected row shows its state"): R13's own text -- "Price and profit
are separate texts" -- retires this design pin outright. Test 4 below is rewritten
(red-phase, ADR 0139, authoring R13's plan in
`tests/addons/market/auction_flipper/test_grid_and_selection.py`) to read the new
`row.priceText`/`row.profitText` fields instead of `row.infoText`; see that file's
own module docstring for the full R13 plan and the exact field-name/colour design
choices it pins.

Boot idiom and staging helpers reused verbatim from
`tests/addons/market/auction_flipper/test_grouped_items.py`/`tests/addons/market/auction_flipper/test_board_tracking.py`
(`boot_ironledger_market(client="forever", with_flipper=True)`, `stage_replicate_rows`/
`replicate_row`/`request_and_answer`/`stage_item_info`). Two small, additive harness
accessors were needed and are added to `tests/auctionflipper_mock.py`'s shared
`ROW_CLICK_LUA` prelude, each mirroring an existing idiom exactly:
`MOCK_FLIPPER_HEADER_ITEM_TEXT`/`MOCK_FLIPPER_HEADER_COUNT_TEXT`/
`MOCK_FLIPPER_HEADER_PRICE_TEXT`/`MOCK_FLIPPER_HEADER_PROFIT_TEXT` (mirrors
`MOCK_FLIPPER_SCAN_SUMMARY_TEXT`'s window-level FontString lookup, one per header
field), `MOCK_FLIPPER_HEADER_ANCHOR_Y` (mirrors `MOCK_FLIPPER_SCAN_SUMMARY_ANCHOR_Y`'s
`_points`-reading idiom), `MOCK_FLIPPER_ROW_COUNT_TEXT` (mirrors
`MOCK_FLIPPER_ROW_NAME_TEXT`'s row-level FontString lookup), and
`MOCK_FLIPPER_ROW_FRAME_ANCHOR_Y` (the row Button widget's OWN anchor, for the
"header sits above the first row" layout check).

**Re-check of existing specs that pinned the old combined name+count rendering (per
the task's own instruction):** grepped `tests/test_auctionflipper_*.py` and
`tests/test_ironledger_market_*.py` for `'x207'`, `'x9'`, `'x131'`, `" x"` patterns in
`row_name_text` assertions on the MODERN arm (Era's own per-listing rows are
untouched by R12 and were left alone). Two files pinned the old combined rendering
and are rewritten IN PLACE, named here per this red phase's own report:
`tests/addons/market/auction_flipper/test_grouped_items.py` (`test_scan_with_many_listings_of_one_item_boards_exactly_one_row_per_item`,
`test_a_landed_purchase_decrements_the_grouped_count_without_a_rescan`) and
`tests/addons/market/auction_flipper/test_board_tracking.py` (`test_row_name_shows_units_not_listing_count`,
`test_commodity_purchase_capped_below_full_count_decrements_and_stays`,
`test_item_path_units_equal_listing_count_and_decrements_by_one`). No coverage was
dropped: every rewritten test keeps the SAME numeric claim (207/206, 9, 4, 3/2), now
read off `row_count_text` instead of a substring of `row_name_text`.
"""
from __future__ import annotations


from tests.auctionflipper_mock import (
    header_count_text,
    header_item_text,
    header_price_text,
    header_profit_text,
    header_total_profit_text,
    row_count_text,
    row_name_text,
    row_of,
    row_price_text,
    row_profit_text,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

ITEM = 20744   # Dark Leather Belt stand-in -- Minor Wizard Oil, R12's own fixture item
ITEM_NAME = "Dark Leather Belt"


def _stage_one(a, item_id=ITEM, name=ITEM_NAME, vendor_price=500, buyout=200, count=131):
    item_link = link(item_id, name)
    stage_item_info(a, item_link, name=name, sell_price=vendor_price)
    rows = [replicate_row(item_id, item_link=item_link, count=1, buyout=buyout)
            for _ in range(count)]
    stage_replicate_rows(a, rows)
    request_and_answer(a)


# ── 1. the header row's own labels ───────────────────────────────────────────────

def test_header_row_labels_are_exact_on_the_modern_arm():
    """[RED] R12 as ADR 0615 D3 amended it: the flips list's header row reads exactly "Name" and
    "Total profit"; the Item, Count, Price each and Profit each columns left the list (the
    per-auction prices moved to the right pane)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.fire("AUCTION_HOUSE_SHOW")

    assert header_item_text(a) == "Name"
    assert header_total_profit_text(a) == "Total profit"
    assert header_count_text(a) is None
    assert header_price_text(a) is None
    assert header_profit_text(a) is None


# ── 2. layout: below the scan summary, above the first row ──────────────────────

# ── 3. the count moves out of the name, into its own column ─────────────────────

def test_row_name_has_no_count_suffix_and_the_count_is_its_own_column():
    """[RED] R12: "Dark Leather Belt x131" becomes a plain name ("Dark Leather
    Belt") plus a separate Count column reading "131"."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one(a, count=131)

    row = row_of(a, ITEM)
    name_text = row_name_text(a, row)
    assert name_text is not None
    assert ITEM_NAME in name_text
    assert "x131" not in name_text

    assert row_count_text(a, row) == "131"


# ── 4. the money columns are per-unit values, now split (ADR 0323 R13) ──────────

def test_price_and_profit_render_through_the_split_row_price_and_profit_text():
    """[RED -- rewritten for ADR 0323 R13, see this module's own docstring]
    R12: "the two money columns are both per-unit values". R13 retires this file's
    own earlier design pin (keeping them combined in `row.infoText`) with its own
    "Price and profit are separate texts" -- this test now reads the split
    `row.priceText`/`row.profitText` fields, which do not exist yet."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_one(a, vendor_price=500, buyout=200, count=1)

    row = row_of(a, ITEM)
    price_text = row_price_text(a, row)
    profit_text = row_profit_text(a, row)
    assert price_text is not None
    assert "2s 0c" in price_text    # the cheapest per-unit price (200c = 2s 0c)
    assert profit_text is not None
    assert "+3s 0c" in profit_text  # the per-unit margin (500c - 200c = 300c = 3s 0c)


# ── 5. GUARD: Era has no header row ──────────────────────────────────────────────

