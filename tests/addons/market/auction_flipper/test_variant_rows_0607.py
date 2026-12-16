"""ADR 0607 D1/D2/D3/I6 -- RED phase (`red-phase`, ADR 0139): a modern Vendor Flips row is one
auction house item key `(item id, item level, suffix)`, built from the listing's own link.

What is missing today: the board makes one row per item id, so every variant of an item merges
into one row (named after whichever variant was seen first), the row carries no `itemLevel`,
`itemSuffix` or `rowKey`, a link whose bonus list the client's data does not map is boarded
anyway, and Ironledger_Market ships no generated `BonusSuffix.lua`. Every [RED] fails on a board
assertion (a merged row, a missing field, a boarded unknown variant) or on the missing file;
[GUARD] passes today and must stay green.

The fixture links come from `forever_link` (the real link shape); the bonus-list map is staged
by `boot_ironledger_market(bonus_suffix=...)`, so no spec but the last depends on the committed
file. Gorilla (bonus list 12723 -> 14303, level 18) and the Leggings (level 21) are measured;
the Monkey variant (12724 -> 14302) and the unmapped list 99999 are invented. Money figures
are copper; the sword sells to a vendor for 500c unless a test says otherwise.
"""
from __future__ import annotations

from tests import REPO_ROOT

from pathlib import Path


from tests.addons.market.auction_flipper.auctionflipper_board import restage
from tests.auctionflipper_mock import (
    buy_button_enabled,
    candidates,
    rejected,
    row_count_text,
    row_name_text,
    row_price_text,
    row_profit_text,
    row_total_profit_text,
    scan_summary_text,
    unaffordable_rows,
    urow_text,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    GORILLA_MOD,
    GORILLA_NAME,
    GORILLA_SUFFIX,
    G_KEY,
    LEGGINGS,
    LEGGINGS_LINK,
    LEGGINGS_NAME,
    L_KEY,
    MONKEY,
    MONKEY_NAME,
    M_KEY,
    SWORD,
    boot_board,
    index_of,
    keys,
    row,
)
from tests.ironledger_market_mock import boot_ironledger_market, forever_link

ROOT = REPO_ROOT
MS_DIR = ROOT / "addons" / "Ironledger_Market"
UNKNOWN_VARIANT = "unknown variant"


def _unmapped(name="Edged Bastard Sword of the Unknown", bonus=(99999,), **kw):
    return forever_link(SWORD, name, bonus=bonus, **kw)


def _cols(a, row_key):
    i = index_of(a, row_key)
    return (row_count_text(a, i), row_price_text(a, i), row_profit_text(a, i),
            row_total_profit_text(a, i))


def _reasons(a, item_id):
    return [r.get("reason") for r in rejected(a) if r.get("itemId") == item_id]


_boot_with = boot_board


# ── D1/D2: the row key ───────────────────────────────────────────────────────────────

def test_plain_item_row_key_is_item_level_from_link_and_suffix_zero():
    """[RED] D2: a link with no bonus list has suffix 0 and the level the client answers for
    the link (21): the row key is `2865:21:0`, the name the link's own."""
    a = _boot_with([(LEGGINGS_LINK, 1, 100)])

    rows = candidates(a)

    assert len(rows) == 1
    r = rows[0]
    assert (r["itemId"], r["itemLevel"], r["itemSuffix"], r["rowKey"]) == (
        LEGGINGS, 21, 0, "2865:21:0")
    assert row_name_text(a, 1).strip() == LEGGINGS_NAME


def test_gorilla_variant_row_key_comes_from_bonus_list_map():
    """[RED] D2/D3: bonus list 12723 maps to suffix 14303 and the link answers level 18, so the
    row key is `3196:18:14303`, named from the variant's own link."""
    a = _boot_with([(GORILLA, 1, 100)])

    rows = candidates(a)

    assert len(rows) == 1
    r = rows[0]
    assert (r["itemId"], r["itemLevel"], r["itemSuffix"], r["rowKey"]) == (
        SWORD, 18, GORILLA_SUFFIX, "3196:18:14303")
    assert r["name"] == GORILLA_NAME


def test_variants_of_one_item_board_as_separate_rows_with_own_figures():
    """[RED] D1: Gorilla (two listings, 100c and 120c) and Monkey (one, 90c) are two rows
    with their own count, price, profit and total profit, Gorilla first (780c > 410c)."""
    a = _boot_with([(GORILLA, 1, 100), (GORILLA, 1, 120), (MONKEY, 1, 90)])

    assert keys(a) == [G_KEY, M_KEY]
    assert _cols(a, G_KEY) == ("2", "1s 0c", "+4s 0c", "+7s 80c")
    assert _cols(a, M_KEY) == ("1", "90c", "+4s 10c", "+4s 10c")
    assert row_name_text(a, 1).strip() == GORILLA_NAME
    assert row_name_text(a, 2).strip() == MONKEY_NAME


def test_row_name_is_its_own_variants_not_first_seen():
    """[RED] D1: with the Monkey listing first in the scan, each row is still named for its
    own variant, never for the first variant of the item seen."""
    a = _boot_with([(MONKEY, 1, 90), (GORILLA, 1, 100), (GORILLA, 1, 120)])

    assert row(a, G_KEY)["name"] == GORILLA_NAME
    assert row(a, M_KEY)["name"] == MONKEY_NAME


def test_listings_differing_only_by_item_modifier_share_one_row():
    """[RED] D1: two links of one bonus list that differ only by an item modifier share a
    buy page: one row of three units (1 + a stack of 2), priced by its cheapest unit."""
    a = _boot_with([(GORILLA, 1, 100), (GORILLA_MOD, 2, 230)])

    assert keys(a) == [G_KEY]
    count, price, profit, _total = _cols(a, G_KEY)
    assert (count, price, profit) == ("3", "1s 0c", "+4s 0c")


def test_same_bonus_list_but_different_item_level_are_different_rows():
    """[RED] D1/D2: one bonus list, two item levels (18 and 19): two rows, first-seen first,
    one unit each."""
    a = _boot_with([(GORILLA, 1, 100), (GORILLA_MOD, 1, 100)],
                   levels={GORILLA: 18, GORILLA_MOD: 19})

    assert keys(a) == [G_KEY, "3196:19:14303"]
    assert [row_count_text(a, i) for i in (1, 2)] == ["1", "1"]


def test_different_suffix_same_level_are_two_rows():
    """[RED] D1: two bonus lists at one level are two rows, each named for its own suffix."""
    a = _boot_with([(GORILLA, 1, 100), (MONKEY, 1, 100)])

    assert keys(a) == [G_KEY, M_KEY]
    assert [r["name"] for r in candidates(a)] == [GORILLA_NAME, MONKEY_NAME]


def test_rows_sort_by_per_row_total_margin_across_variants_and_items():
    """[RED] D1/0452: rows sort by their own total margin across variants and items: Gorilla
    1100c (400c + 500c asks against 1000c), the leggings 700c, Monkey 300c."""
    a = _boot_with(
        [(GORILLA, 1, 400), (GORILLA, 1, 500), (MONKEY, 1, 700), (LEGGINGS_LINK, 1, 100)],
        vendor={SWORD: 1000, LEGGINGS: 800})

    assert keys(a) == [G_KEY, L_KEY, M_KEY]
    assert [c["totalMargin"] for c in candidates(a)] == [1100, 700, 300]


def test_restaging_the_same_scan_is_stable_in_rows_and_order():
    """[RED] D1: two variants with identical numbers keep first-seen order through every
    restage of the same scan."""
    a = _boot_with([(GORILLA, 1, 100), (MONKEY, 1, 100)])
    assert keys(a) == [G_KEY, M_KEY]

    for _ in range(3):
        restage(a)
        assert keys(a) == [G_KEY, M_KEY]


# ── D3: an unknown variant is rejected ──────────────────────────────────────────────

def test_unmapped_bonus_list_is_rejected_unknown_variant():
    """[RED] D3: a bonus list the map does not hold is not boarded; the item is rejected as
    an unknown variant and the Buy button stays disabled."""
    a = _boot_with([(_unmapped(), 1, 100)])

    assert candidates(a) == []
    assert _reasons(a, SWORD) == [UNKNOWN_VARIANT]
    assert buy_button_enabled(a) is False


def test_nil_item_level_is_rejected_unknown_variant():
    """[RED] D3: a link whose item level the client does not answer is not boarded."""
    a = _boot_with([(GORILLA, 1, 100)], levels={GORILLA: None})

    assert candidates(a) == []
    assert _reasons(a, SWORD) == [UNKNOWN_VARIANT]


def test_no_bonus_list_but_level_unanswered_is_rejected():
    """[RED] D3: a plain link (no bonus list) is still rejected when its level is unanswered."""
    a = _boot_with([(LEGGINGS_LINK, 1, 100)], levels={LEGGINGS_LINK: None})

    assert candidates(a) == []
    assert _reasons(a, LEGGINGS) == [UNKNOWN_VARIANT]


def test_zero_item_level_is_rejected_unknown_variant():
    """[RED] D3 (I5): an answer of 0 is not a level: the listing is not boarded."""
    a = _boot_with([(GORILLA, 1, 100)], levels={GORILLA: 0})

    assert candidates(a) == []
    assert _reasons(a, SWORD) == [UNKNOWN_VARIANT]


def test_unknown_variant_listing_does_not_block_its_known_sibling():
    """[RED] D3 (I5): rejection is per listing: the two Gorilla listings still board as one
    row of two units over their own listings only, and the item has no rejected entry."""
    a = _boot_with([(GORILLA, 1, 100), (_unmapped(), 1, 50), (GORILLA, 1, 120)])

    assert keys(a) == [G_KEY]
    assert _cols(a, G_KEY) == ("2", "1s 0c", "+4s 0c", "+7s 80c")
    assert _reasons(a, SWORD) == []


def test_extra_unmapped_bonus_id_beside_a_mapped_one_is_unknown_variant():
    """[RED] D3: every bonus id of the link must be mapped: 12723 beside an unmapped 7777 is
    an unknown variant."""
    a = _boot_with([(_unmapped(bonus=(12723, 7777)), 1, 100)],
                   levels={_unmapped(bonus=(12723, 7777)): 18})

    assert candidates(a) == []
    assert _reasons(a, SWORD) == [UNKNOWN_VARIANT]


def test_bonus_run_parsed_by_numbonusids_not_to_end_of_link():
    """[RED] D2: the bonus ids are the numBonusIDs that follow the count, not everything to
    the end of the link: the modifier pair `28:5240` after them is not read as bonus ids, so
    the variant boards with suffix 14303."""
    a = _boot_with([(GORILLA_MOD, 1, 100)])

    assert keys(a) == [G_KEY]
    assert candidates(a)[0]["itemSuffix"] == GORILLA_SUFFIX


def test_two_mapped_bonus_ids_with_different_suffixes_are_unknown_variant():
    """[RED] D2/D3 (I4): two mapped bonus lists that name different suffixes cannot be one
    key: the listing is an unknown variant."""
    both = _unmapped(bonus=(12723, 12724))
    a = _boot_with([(both, 1, 100)], levels={both: 18})

    assert candidates(a) == []
    assert _reasons(a, SWORD) == [UNKNOWN_VARIANT]


def test_unknown_variant_ranks_below_price_reasons():
    """[RED] D3 (I5): an item with an unknown-variant listing and a below-margin listing is
    rejected for the price reason (600c against a 500c vendor price), not the variant."""
    a = _boot_with([(_unmapped(), 1, 100), (GORILLA, 1, 600)])

    assert candidates(a) == []
    assert _reasons(a, SWORD) == ["below margin"]


# ── counts and Can't afford ──────────────────────────────────────────────────────────

def test_rows_per_variant_count_in_scan_summary_flip_count():
    """[RED] I6: the summary's flip count counts rows (Gorilla, Monkey, leggings: 3). The item
    count counts auction house item keys too, so the same 3 (ADR 0003 D1; it was 2, one per
    item ID, before)."""
    a = _boot_with([(GORILLA, 1, 100), (GORILLA, 1, 120), (MONKEY, 1, 90),
                    (LEGGINGS_LINK, 1, 100)])

    text = scan_summary_text(a).removesuffix(" Next scan in 15m 0s.")

    assert text == "4 listings, 3 items. 3 flips."


def test_cant_afford_section_is_keyed_per_variant():
    """[RED] D1/I6: with 150c, Monkey (120c) boards and Gorilla (200c) is its own Can't afford
    row; with 50c both are, richer margin first (Monkey 380c, Gorilla 300c)."""
    a = _boot_with([(GORILLA, 1, 200), (MONKEY, 1, 120)], money=150)

    assert keys(a) == [M_KEY]
    assert [u["rowKey"] for u in unaffordable_rows(a)] == [G_KEY]
    assert urow_text(a, 1, "nameText").strip() == GORILLA_NAME

    b = _boot_with([(GORILLA, 1, 200), (MONKEY, 1, 120)], money=50)

    assert keys(b) == []
    assert [u["rowKey"] for u in unaffordable_rows(b)] == [M_KEY, G_KEY]
    assert [urow_text(b, i, "nameText").strip() for i in (1, 2)] == [MONKEY_NAME,
                                                                      GORILLA_NAME]


# ── D3: the generated data file ─────────────────────────────────────────────────────

def test_toc_loads_bonus_suffix_data_before_scanner_and_flipper():
    """[RED] D3 (I1): the generated data file exists and loads before the foundation and the
    feature that read it, after only the embedded libraries (ADR 0613 D1); the feature's
    template XML loads last (ADR 0613 D3)."""
    files = [ln.strip() for ln in (MS_DIR / "Ironledger_Market.toc").read_text().splitlines()
             if ln.strip() and not ln.strip().startswith("#")]

    assert (MS_DIR / "BonusSuffix.lua").is_file()
    assert files == ["Libs/LibStub/LibStub.lua", "Libs/LibAHTab/LibAHTab.lua",
                     "BonusSuffix.lua", "Ironledger_Market.lua", "Features/AuctionFlipper.lua",
                     "Features/AuctionFlipperTemplates.xml"]


def test_committed_map_loads_and_holds_the_measured_pair():
    """[RED] D3 (I1): booting the real addon loads the committed file through the toc into
    the one global, and it holds the measured pair 12723 -> 14303."""
    a = boot_ironledger_market(client="forever", with_flipper=True)

    mapping = a.g.Ironledger_MarketBonusSuffix

    assert mapping is not None, "the toc loads no Ironledger_MarketBonusSuffix global"
    assert mapping[12723] == 14303
