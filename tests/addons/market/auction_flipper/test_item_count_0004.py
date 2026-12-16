"""ADR 0004 -- "An item whose level isn't read yet counts once in the item count".

A listing whose suffix is read and whose level isn't counts under its item ID and suffix:
one item only when no listing of that item ID and suffix has a read level, otherwise one of
the copies already counted (D1). A listing whose suffix can't be read counts by its item ID
and bonus IDs, the rest of the link set aside (D2). The count stays in the one pass (D3).
ADR 0005 replaces D1 (the level is no longer part of the count); these specs hold under it.
"""
from __future__ import annotations

from tests.ironledger_market_mock import forever_link
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    GORILLA_BONUS,
    GORILLA_NAME,
    LEGGINGS_LINK,
    MONKEY,
    MONKEY_BONUS,
    MONKEY_NAME,
    SWORD,
    UNMAPPED_BONUS,
    boot_board,
)
from tests.addons.market.auction_flipper.test_item_count_0003 import _counts

# `levels` names what `C_Item.GetDetailedItemLevelInfo` answers per link: None is "not read
# yet" (the client hasn't loaded the item); a link not named answers the mock's default, 1.


def _gorilla(**kw):
    return forever_link(SWORD, GORILLA_NAME, bonus=(GORILLA_BONUS,), **kw)


def _unmapped(**kw):
    return forever_link(SWORD, "Edged Bastard Sword of the Unknown", bonus=(UNMAPPED_BONUS,), **kw)


def test_unread_level_copies_differing_in_item_context_count_as_one_item():
    """D1: the Medicine Staff case, one auction house row whose copies' links differ in the
    item context and the type-28 modifier, with no level read for any of them."""
    plain = _gorilla()
    modded = _gorilla(modifiers=((28, 5254),))
    with_context = _gorilla(context=1, modifiers=((28, 5240),))
    a = boot_board([(plain, 1, 100), (modded, 1, 100), (with_context, 1, 100)],
                   levels={plain: None, modded: None, with_context: None})

    assert _counts(a) == "3 listings, 1 item."


def test_an_unread_level_copy_joins_a_read_copy_of_its_item_and_suffix():
    """D1: one Gorilla copy has its level read, the other (item context set) doesn't; the
    second is one of the copies already counted, whichever comes first in the pass."""
    unread = _gorilla(context=1)
    a = boot_board([(unread, 1, 100), (GORILLA, 1, 100)], levels={unread: None, GORILLA: 18})

    assert _counts(a) == "2 listings, 1 item."


def test_an_unread_level_copy_counts_once_when_no_copy_of_its_suffix_is_read():
    """D1: Monkey's level isn't read and no Monkey copy is, so it counts on its own beside
    Gorilla (read) and the leggings (read)."""
    levels = {GORILLA: 18, MONKEY: None, LEGGINGS_LINK: 21}
    a = boot_board([(GORILLA, 1, 100), (MONKEY, 1, 90), (LEGGINGS_LINK, 1, 100)], levels=levels)

    assert _counts(a) == "3 listings, 3 items."


def test_unmapped_bonus_copies_differing_in_item_context_count_as_one_item():
    """D2: a bonus ID not in the map leaves the suffix unread; the copies count by item ID
    and bonus IDs, so an item context and a modifier don't split them. Gorilla, read, stays
    its own item."""
    first = _unmapped()
    second = _unmapped(context=1, modifiers=((28, 5240),))
    levels = {first: 18, second: 18, GORILLA: 18}
    a = boot_board([(first, 1, 100), (second, 1, 100), (GORILLA, 1, 100)], levels=levels)

    assert _counts(a) == "3 listings, 2 items."


def test_unmapped_bonus_ids_stay_apart_from_a_mapped_suffix_of_the_same_item():
    """D2: an unread suffix never joins a read one: two bonus ID sets, two items."""
    mixed = forever_link(SWORD, MONKEY_NAME, bonus=(MONKEY_BONUS, UNMAPPED_BONUS))
    levels = {mixed: 18, MONKEY: 18}
    a = boot_board([(mixed, 1, 100), (MONKEY, 1, 90)], levels=levels)

    assert _counts(a) == "2 listings, 2 items."
