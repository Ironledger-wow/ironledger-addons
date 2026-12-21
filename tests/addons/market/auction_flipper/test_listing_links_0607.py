"""ADR 0607 D4 -- RED phase (`red-phase`, ADR 0139): the foundation hands each listing's
variant to the feature. `Ironledger_Market.GetListings(itemId)` keeps returning an item id's
listings, and each modern-arm row now also carries `link`, the link the scan recorded for that
listing's v4key (fresh scan: the group's link; after a `/reload`: the itemDB entry's link).
The scan itself and what it writes to `Ironledger_MarketDB` are unchanged.

Every [RED] fails today on a missing `link` key (a genuine KeyError/assertion on the row), or on
the board still boarding a link-less listing; [GUARD] tests pass today and must stay green.
Fixture links come from `forever_link`, measured to reduce through Ironledger_Market's own v4key
function to `i3196@1:12723` and `i3196@1:12723:1:28:5240` (the guard below).
"""
from __future__ import annotations

from tests.auctionflipper_mock import candidates, rejected
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    GORILLA_MOD,
    MONKEY,
    SWORD,
    LEGGINGS_LINK,
    boot_variants,
)
from tests.addons.market.auction_flipper.auctionflipper_board import reload_ah
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    forever_link,
    get_listings,
    item_db,
    item_link_to_v4key,
    last_scan,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)


def _land(a, rows):
    """`rows`: `(link, count, buyout)`; stage the links' item info and land one scan."""
    out = []
    for link, count, buyout in rows:
        stage_item_info(a, link, name="Edged Bastard Sword", sell_price=500)
        out.append(replicate_row(SWORD, item_link=link, count=count, buyout=buyout))
    stage_replicate_rows(a, out)
    request_and_answer(a)


def _pairs(a, item_id=SWORD):
    return {(r["buyoutTotal"], r["link"]) for r in get_listings(a, item_id)}


def test_getlistings_carries_each_listing_its_own_link():
    """[RED] D4: two variants of one item id; every row has the link of its own listing, and
    the fields it always had are untouched."""
    a = boot_ironledger_market(client="forever")
    _land(a, [(GORILLA, 1, 100), (MONKEY, 2, 300)])

    rows = get_listings(a, SWORD)

    assert len(rows) == 2
    assert {(r["quantity"], r["buyoutTotal"]) for r in rows} == {(1, 100), (2, 300)}
    assert {(r["buyoutTotal"], r["link"]) for r in rows} == {(100, GORILLA), (300, MONKEY)}


def test_listing_link_is_its_own_v4key_link_not_collapsed_by_item_modifier():
    """[RED] D1/D4: a listing whose link differs only by an item modifier is its own v4key
    group, so it keeps its own link rather than the plain variant's."""
    a = boot_ironledger_market(client="forever")
    _land(a, [(GORILLA, 1, 100), (GORILLA_MOD, 1, 110)])

    assert _pairs(a) == {(100, GORILLA), (110, GORILLA_MOD)}


def test_two_rows_of_one_v4key_share_the_groups_link():
    """[RED] D4: two listings of the same link (counts 1 and 3) both carry that link."""
    a = boot_ironledger_market(client="forever")
    _land(a, [(GORILLA, 1, 100), (GORILLA, 3, 270)])

    rows = get_listings(a, SWORD)

    assert len(rows) == 2
    assert [r["link"] for r in rows] == [GORILLA, GORILLA]


def test_listing_links_survive_reload_from_saved_scan():
    """[RED] D4: after a `/reload` the listings are rebuilt from the saved scan, and each row
    still has the link its v4key's itemDB entry holds."""
    a = boot_ironledger_market(client="forever")
    _land(a, [(GORILLA, 1, 100), (MONKEY, 2, 300)])
    before = _pairs(a)
    assert before == {(100, GORILLA), (300, MONKEY)}, "arrange: the fresh scan carries links"

    reload_ah(a)

    assert len(get_listings(a, SWORD)) == 2, "arrange: the saved scan is read back"
    assert _pairs(a) == before


def test_scan_record_is_unchanged_by_listing_links():
    """[GUARD] D4: the recorded scan holds the v4key group and the itemDB entry ends with the
    link, exactly as before; no link text enters the scan blob and no new scan key appears."""
    a = boot_ironledger_market(client="forever")
    _land(a, [(GORILLA, 1, 100)])

    s = last_scan(a)

    assert s["data"].startswith("i3196@1:12723!/")
    assert "Gorilla" not in s["data"] and "Hitem" not in s["data"]
    assert item_db(a)["i3196@1:12723"].endswith(GORILLA)
    assert set(s.keys()) <= {"ts", "realm", "faction", "region", "char", "shortChar",
                             "count", "firstCount", "itemsCount", "dataFormatVersion", "dataFormatInfo",
                             "data", "timeLeftRule", "realmId"}


def test_bare_link_less_replicate_row_has_no_link_and_is_not_boarded():
    """[GUARD] D3/D4 (I5): a replicate row the client gave no link for lists with no `link`, and
    its item is not boarded. (Its rejection reason is not pinned: with no link the item has no
    catalog entry, and Stage() skips an item with no catalog link before any reason applies.)"""
    a = boot_variants()
    stage_item_info(a, 5000, sell_price=500, stack_count=1)   # the live id-keyed vendor answer
    row = replicate_row(5000, name="Bare", count=1, buyout=100)
    row["link"] = None
    stage_replicate_rows(a, [row])
    request_and_answer(a)

    assert all(r.get("link") is None for r in get_listings(a, 5000))
    assert [c for c in candidates(a) if c.get("itemId") == 5000] == []


def test_guard_fixture_links_reduce_to_the_measured_v4keys():
    """[GUARD] the fixtures are real links: the foundation's own v4key function reduces them
    to the measured keys, and the plain leggings to the bare item key."""
    assert item_link_to_v4key(forever_link(SWORD, "x", bonus=(12723,))) == "i3196@1:12723"
    assert (item_link_to_v4key(forever_link(SWORD, "x", bonus=(12723,),
                                            modifiers=((28, 5240),)))
            == "i3196@1:12723:1:28:5240")
    assert item_link_to_v4key(LEGGINGS_LINK) == "i2865"
    assert "item:3196" + ":" * 12 + "1:12723" in GORILLA
