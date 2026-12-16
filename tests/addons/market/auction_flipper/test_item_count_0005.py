"""ADR 0005 -- "The item count is by item and suffix, and a copy with no link joins its item".

The summary's item count is the number of distinct item IDs and suffixes with at least one
listing; the item level is not part of it (D1). A copy with no link joins its item ID's linked
copies, and counts once only when no listing of that item ID has a link (D3). One pass (D4).
"""
from __future__ import annotations

from tests.ironledger_market_mock import (
    drain_timers,
    fire_replicate_update,
    forever_link,
    replicate_row,
    request_and_answer,
    request_scan,
    stage_item_info,
    stage_replicate_rows,
)
from tests.auctionflipper_mock import stage_detailed_item_level
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    GORILLA_BONUS,
    GORILLA_NAME,
    LEGGINGS_LINK,
    MONKEY,
    SWORD,
    VENDOR,
    boot_board,
    boot_variants,
)
from tests.addons.market.auction_flipper.test_item_count_0003 import _counts


def _rows(a, linked=(), bare=(), levels=None):
    """Replicate rows for `linked` `(link, count, buyout)` and `bare` `(item_id, count, buyout)`
    copies, the bare ones with no link (a row read before the client loaded its item)."""
    rows = []
    for link, count, buyout in linked:
        item_id = int(link.split("Hitem:")[1].split(":")[0])
        name = link.split("[")[1].split("]")[0]
        stage_item_info(a, link, name=name, sell_price=VENDOR[item_id])
        rows.append(replicate_row(item_id, name=name, item_link=link, count=count, buyout=buyout))
    for item_id, count, buyout in bare:
        stage_item_info(a, item_id, sell_price=VENDOR[item_id], stack_count=1)
        row = replicate_row(item_id, name="Bare", count=count, buyout=buyout)
        row["link"] = None
        rows.append(row)
    for link, level in (levels or {}).items():
        stage_detailed_item_level(a, link, level)
    stage_replicate_rows(a, rows)


def test_copies_of_one_item_and_suffix_at_different_levels_count_as_one_item():
    """D1: two Gorilla copies whose links answer different levels (their sellers' levels in
    the link-level field) are one auction house row, so one item."""
    seller_21 = forever_link(SWORD, GORILLA_NAME, bonus=(GORILLA_BONUS,)).replace(
        "Hitem:3196:::::::", "Hitem:3196:::::::21", 1)
    assert seller_21 != GORILLA
    a = boot_board([(GORILLA, 1, 100), (seller_21, 1, 100)], levels={GORILLA: 18, seller_21: 21})

    assert _counts(a) == "2 listings, 1 item."


def test_two_suffixes_of_one_item_id_still_count_as_two_items():
    """D1: the suffix stays part of the count, whatever the levels."""
    a = boot_board([(GORILLA, 1, 100), (MONKEY, 1, 90)], levels={GORILLA: 18, MONKEY: 22})

    assert _counts(a) == "2 listings, 2 items."


def test_a_copy_with_no_link_joins_a_linked_copy_of_its_item_id():
    """D3: a bare sword row and a Gorilla copy of the same item ID are one item; the
    leggings, linked, a second."""
    a = boot_variants()
    _rows(a, linked=[(GORILLA, 1, 100), (LEGGINGS_LINK, 1, 100)], bare=[(SWORD, 1, 100)],
          levels={GORILLA: 18, LEGGINGS_LINK: 21})
    request_and_answer(a)

    assert _counts(a) == "3 listings, 2 items."


def test_a_copy_with_no_link_counts_once_when_its_item_id_has_no_linked_copy():
    """D3: the sword's catalog link comes from an earlier scan; this scan holds only bare
    sword rows, so they count as one item between them."""
    a = boot_variants()
    _rows(a, linked=[(GORILLA, 1, 100)], levels={GORILLA: 18})
    request_and_answer(a)
    a.set_time(int(a.g.GetServerTime()) + 1000)
    _rows(a, bare=[(SWORD, 1, 100), (SWORD, 2, 150)])
    request_scan(a)
    fire_replicate_update(a)
    drain_timers(a)

    assert _counts(a) == "2 listings, 1 item."
