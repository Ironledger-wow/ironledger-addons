"""ADR 0003 -- "The summary's item count groups items as the auction house does".

The summary line's item count is the number of distinct client item keys (item ID, item
level, suffix: Ironledger ADR 0607 D1) with at least one listing (D1). A listing whose key
can't be read counts as ADR 0004 says (it amends D2). The scan record's `itemsCount`
stays AHDB's v4key count (D4).
"""
from __future__ import annotations

from tests.auctionflipper_mock import scan_summary_text
from tests.ironledger_market_mock import forever_link, scans
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    GORILLA_MOD,
    GORILLA_NAME,
    LEGGINGS_LINK,
    MONKEY,
    SWORD,
    boot_board,
)

NEXT = " Next scan in 15m 0s."


def _counts(a) -> str:
    """The summary's "N listings, M items." part."""
    text = scan_summary_text(a).removesuffix(NEXT)
    return text.split(". ")[0] + "."


def _unmapped(*, modifiers=()):
    return forever_link(SWORD, "Edged Bastard Sword of the Unknown", bonus=(99999,),
                        modifiers=modifiers)


def test_two_suffixes_of_one_item_id_count_as_two_items():
    """D1: Gorilla and Monkey are one item ID with two suffixes; the auction house shows two
    rows, so they are two items (the leggings a third)."""
    a = boot_board([(GORILLA, 1, 100), (MONKEY, 1, 90), (LEGGINGS_LINK, 1, 100)])

    assert _counts(a) == "3 listings, 3 items."


def test_copies_differing_only_in_a_type_28_modifier_count_as_one_item():
    """D1: the auction house groups both links under one key (same ID, level and suffix)."""
    a = boot_board([(GORILLA, 1, 100), (GORILLA_MOD, 1, 110)])

    assert _counts(a) == "2 listings, 1 item."


def test_an_unread_suffix_counts_by_its_item_id_and_bonus_ids():
    """D2, as ADR 0004 D2 amends it: two unmapped links differing only in their modifier are
    one item; the unmapped variant and Gorilla of the same item ID stay two."""
    first, second = _unmapped(), _unmapped(modifiers=((28, 5240),))
    levels = {GORILLA: 18, first: 18, second: 18}
    a = boot_board([(first, 1, 100), (second, 1, 100), (GORILLA, 1, 100)], levels=levels)

    assert _counts(a) == "3 listings, 2 items."


def test_the_scan_record_still_counts_every_v4key():
    """D4: the record's `itemsCount` is AHDB's count of v4keys, unchanged (here 2: the
    modifier keeps the two links' v4keys apart)."""
    a = boot_board([(GORILLA, 1, 100), (GORILLA_MOD, 1, 110)])

    assert _counts(a) == "2 listings, 1 item."
    assert scans(a)[-1]["itemsCount"] == 2
