"""ADR 0607 D6 (remembered verdicts) -- RED phase (`red-phase`, ADR 0139): the "bought" and
"gone" verdicts the board remembers (ADR 0456), and a row's removal and return (0323 R8), are
keyed by the row key `"<item id>:<level>:<suffix>"`, never the item id: a purchase or a search
that rules one variant out leaves its sibling variants alone.

Today there is no variant row to key by (the board holds one merged row per item id and the
saved record is keyed by item id), so every [RED] fails on a missing row key or on a verdict
that spread across the item. The pre-0607 record test pins the operator's caution: a record
keyed by numeric item id hides nothing.

Board used throughout (vendor 500c): Gorilla `3196:18:14303` and Monkey `3196:18:14302` (an
INVENTED variant), each with its own listings; levels 18.
"""
from __future__ import annotations

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import (
    fire_purchase_completed,
    flipper_db,
    land_newer_scan,
    matching_record,
    record_of,
    reload_ah,
    reopen_ah,
    restage,
    seed_flipper_db,
)
from tests.auctionflipper_mock import (
    candidates,
    row_count_text,
    row_price_text,
    state_line_text,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    LEGGINGS,
    LEGGINGS_LINK,
    G_KEY,
    L_KEY,
    M_KEY,
    MONKEY,
    SWORD,
    answer,
    auction,
    boot_board,
    click,
    index_of,
    item_key,
    keys,
    press,
    rescan,
)

VIA = ["restage", "reopen", "reload"]
GOR = item_key(SWORD, 18, 14303)
MON = item_key(SWORD, 18, 14302)
# Gorilla: three listings (100c, 110c, 120c); Monkey: two (90c, 95c).
FIVE = [(GORILLA, 1, 100), (GORILLA, 1, 110), (GORILLA, 1, 120), (MONKEY, 1, 90),
        (MONKEY, 1, 95)]


def go(a, via):
    """Return to the board by the named route: a same-scan restage, a close and reopen
    inside the interval, or a `/reload` with no close before it."""
    {"restage": restage, "reopen": reopen_ah, "reload": reload_ah}[via](a)


def _count(a, row_key):
    return row_count_text(a, index_of(a, row_key))


def _price(a, row_key):
    return row_price_text(a, index_of(a, row_key))


def _buy_gorilla(a, auction_id=1002, buyout=100):
    """Click the Gorilla row, answer its key with the row's own auctions (ADR 0621 D2: the
    answer rebuilds the row, so an answer holding only the auction bought would empty it;
    one auction per unit, cheapest first, the cheapest numbered `auction_id`), press (it buys
    that cheapest one) and deliver the client's confirmation for it."""
    click(a, G_KEY)
    row = next(c for c in candidates(a) if c["rowKey"] == G_KEY)
    prices = sorted(l["buyoutPerUnit"] for l in row["listings"].values()
                    for _ in range(l["remaining"]))
    assert prices[0] == buyout, "arrange: the cheapest Gorilla auction is the one bought"
    answer(a, GOR, [auction(auction_id + i, p) for i, p in enumerate(prices)])
    press(a)
    fire_purchase_completed(a, auction_id)


def _rule_out(a, row_key, key):
    """Click the row and answer its key with only an auction above the vendor price."""
    click(a, row_key)
    answer(a, key, [auction(1003, 900)])


@pytest.mark.parametrize("via", VIA)
def test_a_purchase_decrements_only_its_variant_row_and_the_rest_survives_every_return(via):
    """[RED] D6/0456: buying the cheapest Gorilla auction leaves Gorilla at two units (110c
    cheapest now) and Monkey untouched at two (90c), now and after every return."""
    a = boot_board(FIVE)
    _buy_gorilla(a)

    def snapshot():
        return (_count(a, G_KEY), _price(a, G_KEY), _count(a, M_KEY), _price(a, M_KEY))

    assert snapshot() == ("2", "1s 10c", "2", "90c")
    go(a, via)
    assert snapshot() == ("2", "1s 10c", "2", "90c")


@pytest.mark.parametrize("via", VIA)
def test_a_row_ruled_out_by_its_own_search_is_gone_only_for_that_variant(via):
    """[RED] D6/0456: a Gorilla search whose only auction asks above the vendor price takes
    the Gorilla row off the board and out of every return; the Monkey row stays at two."""
    a = boot_board(FIVE)
    _rule_out(a, G_KEY, GOR)
    assert state_line_text(a) == "Edged Bastard Sword of the Gorilla no longer available."
    assert keys(a) == [M_KEY]

    go(a, via)

    assert keys(a) == [M_KEY]
    assert _count(a, M_KEY) == "2"


@pytest.mark.parametrize("via", VIA)
def test_remembered_bought_units_reduce_only_their_variant_row(via):
    """[RED] D6/0456: Gorilla holds two auctions (400c, 500c) and Monkey one (700c) against a
    1000c vendor price; after the 400c Gorilla buy, a return shows Gorilla at one unit (500c)
    and Monkey at one unit (700c) unchanged."""
    a = boot_board([(GORILLA, 1, 400), (GORILLA, 1, 500), (MONKEY, 1, 700)],
                   vendor={SWORD: 1000})
    _buy_gorilla(a, auction_id=7001, buyout=400)

    go(a, via)

    assert (_count(a, G_KEY), _price(a, G_KEY)) == ("1", "5s 0c")
    assert (_count(a, M_KEY), _price(a, M_KEY)) == ("1", "7s 0c")


def test_gone_and_bought_marks_clear_on_a_newer_scan_for_both_variants():
    """[RED] D6/0456: a Gorilla unit bought and the Monkey ruled out are both forgotten when
    a newer scan lands: each variant returns at the count the scan holds."""
    a = boot_board(FIVE)
    _buy_gorilla(a)
    _rule_out(a, M_KEY, MON)
    assert keys(a) == [G_KEY]
    assert _count(a, G_KEY) == "2"

    land_newer_scan(a)

    assert sorted(keys(a)) == sorted([G_KEY, M_KEY])
    assert (_count(a, G_KEY), _count(a, M_KEY)) == ("3", "2")


def test_record_keys_are_row_keys_and_a_pre_0607_record_hides_nothing():
    """[RED] D6/0456 R5: a bought unit is recorded under the row key string, and a record
    written before 0607 (numeric item-id keys) is no record of any variant: every row boards
    at the count the scan holds."""
    a = boot_board(FIVE)
    _buy_gorilla(a)
    rec = record_of(a)
    assert rec["bought"] == {G_KEY: 1}
    assert rec["gone"] == {}

    b = boot_board(FIVE + [(LEGGINGS_LINK, 1, 100)])
    seed_flipper_db(b, {"record": matching_record(b, bought={SWORD: 2}, gone={LEGGINGS: True})})
    restage(b)

    assert sorted(keys(b)) == sorted([G_KEY, M_KEY, L_KEY])
    assert (_count(b, G_KEY), _count(b, M_KEY), _count(b, L_KEY)) == ("3", "2", "1")
    assert flipper_db(b) is not None


def test_row_removal_and_return_keyed_by_variant():
    """[RED] D6/0323 R8: a scan holding both variants, then one holding only Monkey, then
    both again: the Gorilla row leaves with the scan that drops it and returns with the one
    that restores it, the Monkey row never moving."""
    a = boot_board([(GORILLA, 1, 100), (MONKEY, 1, 90)])
    assert sorted(keys(a)) == sorted([G_KEY, M_KEY])

    rescan(a, [(MONKEY, 1, 90)])
    assert keys(a) == [M_KEY]

    rescan(a, [(GORILLA, 1, 100), (MONKEY, 1, 90)])
    assert sorted(keys(a)) == sorted([G_KEY, M_KEY])
