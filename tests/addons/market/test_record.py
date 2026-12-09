"""ADR 0323 D4 — the recorded file is the AHDB record shape, verbatim (red phase,
ADR 0139).

`addons/Ironledger_Market/Ironledger_Market.lua` does not exist yet: every `[RED]` test below
fails with a `FileNotFoundError` on that path (via `boot_ironledger_market`) -- the
feature is missing, not the harness.

Ratified shapes (0323_red_plan.md §1.3, pinned against `tests/fixtures/
ahdb_savedvars_shapes.json` and `forever_beta_1.60.1.69913_ledger_pass.json`):
scan scalar fields (`ts`/`realm`/`faction`/`region`/`char`/`shortChar`/`count`/
`itemsCount`/`dataFormatVersion`/`dataFormatInfo`/`data`, no `items` array), the
v4key algorithm, the data blob's zero-to-empty encoding, and the
`Enum.AuctionHouseTimeLeftBand` by-NAME mapping.

Every scan below is recorded via `request_and_answer`/an explicit `request_scan`
first (the operator's "Rulings at implementation", R2): a scan is recorded ONLY as
the answer to its own request, so a test "records a scan" by going through that
path, never by firing `REPLICATE_ITEM_LIST_UPDATE` unrequested. R2 also supersedes
the old content-identity duplicate rule outright -- see
`test_further_updates_after_the_recorded_one_are_ignored_until_the_next_request`
and `test_a_new_request_records_the_next_distinct_answer`.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import json

import pytest

from ironledger.ingest.market import ahdb as ingest_ahdb
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    item_db,
    item_link_to_v4key,
    last_scan,
    link,
    register_counting_callback,
    callback_count,
    replicate_row,
    request_and_answer,
    request_scan,
    scans,
    stage_item_info,
    stage_replicate_rows,
    stage_timeleft_band_enum,
    unstage_item_info,
)

ORE = 2770       # Copper Ore -- the ledger_pass commodity example
LINEN = 2589

_SHAPES = json.loads(
    (REPO_ROOT / "tests"
     / "fixtures" / "ahdb_savedvars_shapes.json").read_text())


def _blob(a) -> str:
    return last_scan(a)["data"]


def test_recorded_scan_matches_ahdb_scalar_fields_verbatim():
    """[RED] D4 happy path: the written `["ah"]` entry carries AHDB's own scalar
    fields, stamped from the stated sources."""
    a = boot_ironledger_market()
    a.set_time(1700000000)
    a.g.MOCK_SET_REALM("Whitemane")
    a.add_unit("player", "GUID1", "Pickleslover", "PALADIN", 28)
    stage_replicate_rows(a, [
        replicate_row(LINEN, count=1, buyout=10),
        replicate_row(ORE, count=1, buyout=10),
    ])

    request_and_answer(a)
    s = last_scan(a)

    assert s["ts"] == 1700000000
    assert s["realm"] == "Whitemane"
    assert s["faction"] == "Alliance"
    assert s["region"] == "90"
    assert s["char"] == "Pickleslover-Whitemane"
    assert s["shortChar"] == "Pickleslover"
    assert s["count"] == 2
    assert s["dataFormatVersion"] == 6
    assert s["dataFormatInfo"] == _SHAPES["scan_entry_scalars"]["dataFormatInfo"]
    assert "items" not in s


def test_recorded_scan_never_gains_a_modern_only_field():
    """[RED] D4's explicit out-of-scope line: a field the modern API supplies that
    AHDB never did (quality/saleStatus/hasAllInfo/level/levelType) is not added."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(LINEN, quality_id=4, sale_status=1,
                                            has_all_info=True, level=60)])

    request_and_answer(a)
    s = last_scan(a)

    assert "timeLeftRule" in s   # ADR 0421 D1: the one modern-only field, a rule stamp
    for forbidden in ("quality", "qualityID", "saleStatus", "hasAllInfo", "level",
                       "levelType"):
        assert forbidden not in s
    assert set(s.keys()) <= {"ts", "realm", "faction", "region", "char", "shortChar",
                              "count", "itemsCount", "dataFormatVersion",
                              "dataFormatInfo", "data", "timeLeftRule",
                              "realmId"}   # ADR 0481: the realm id, beside `realm`


def test_foundation_never_writes_auction_db_saved():
    """[RED] D4: the global is `Ironledger_MarketDB`, never `AuctionDBSaved` -- staged
    as an untouched sentinel BEFORE any scan, so a regression that reaches for the
    familiar AHDB name is actually caught."""
    a = boot_ironledger_market()
    a.lua.execute("AuctionDBSaved = { __sentinel = true }")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])

    request_and_answer(a)

    assert a.g.AuctionDBSaved["__sentinel"] is True
    assert "ah" not in __import__("tests.wow_addon_harness", fromlist=["_to_py"])._to_py(
        a.g.AuctionDBSaved)
    assert last_scan(a) is not None   # Ironledger_MarketDB was written instead


def test_item_db_catalog_entry_matches_ahdb_v4key_shape():
    """[RED] D4: the itemDB_<project> entry for a resolved item is AHDB's CSV+link
    shape, keyed by a v4key, never a bare numeric id."""
    a = boot_ironledger_market()
    item_link = link(ORE, "Copper Ore")
    stage_item_info(a, item_link, name="Copper Ore", rarity=1, sell_price=5,
                     stack_count=1, class_id=7, sub_class_id=4, min_level=0)
    stage_replicate_rows(a, [replicate_row(ORE, item_link=item_link, count=1, buyout=10)])

    request_and_answer(a)
    catalog = item_db(a)

    key = item_link_to_v4key(item_link)
    assert key == "i2770"
    assert key in catalog
    assert catalog[key].startswith("5,1,7,4,1,0")
    assert "|" in catalog[key]
    assert "2770" not in catalog   # never the bare numeric id as a key


def test_commodity_stack_is_recorded_as_one_listing_with_the_stack_total_buyout():
    """[RED] D4, measured verbatim (ledger_pass: itemID 2770, count 20, buyoutPrice
    2900): a commodity stack is one row -- count is the stack size, buyout its
    total -- never split into per-unit listings."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(ORE, count=20, buyout=2900, min_bid=0,
                                            min_increment=0, bid_amount=0)])

    request_and_answer(a)
    rows = list(ingest_ahdb.parse_data_blob(_blob(a)))

    assert len(rows) == 1
    _item_key, item_id, _tl, qty, min_bid, buyout, _cur = rows[0]
    assert item_id == ORE
    assert qty == 20
    assert buyout == 2900
    assert min_bid == 0


def test_seller_is_empty_and_zero_bid_fields_survive_as_a_real_zero():
    """[RED] D4 per-field: `seller` is always written empty; `minBid`/`curBid` are
    written as answered, including a real 0 -- never dropped, never coerced."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=200, min_bid=0,
                                            bid_amount=0)])

    request_and_answer(a)
    blob = _blob(a)
    rows = list(ingest_ahdb.parse_data_blob(blob))

    assert "!/" in blob   # an empty seller segment, AHDB's own shape
    assert len(rows) == 1
    _item_key, _item_id, _tl, _qty, min_bid, _buyout, cur_bid = rows[0]
    assert min_bid == 0
    assert cur_bid == 0


def _timeleft_by_item(a):
    """{item_id: timeleft} from the recorded blob (keyed by id, never blob order)."""
    return {r[1]: r[2] for r in ingest_ahdb.parse_data_blob(_blob(a))}


def _band_rows(bands, first_id=1000, **kw):
    return [replicate_row(first_id + i, count=1, buyout=10, timeleft_band=b, **kw)
            for i, b in enumerate(bands)]


def test_timeleft_passes_the_legacy_answer_through_one_to_four():
    """[RED] ADR 0421 D1: `GetReplicateItemTimeLeft` answers the legacy 1-4 scale
    (the AHDB positions), so a raw 1, 2, 3 or 4 is recorded as itself."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, _band_rows([1, 2, 3, 4]))

    request_and_answer(a)

    got = _timeleft_by_item(a)
    assert [got[1000 + i] for i in range(4)] == [1, 2, 3, 4]


_ENUMS = {
    "absent": None,
    "scrambled": {"Short": 9, "Medium": 7, "Long": 3, "VeryLong": 1},
    "modern": {"Short": 0, "Medium": 1, "Long": 2, "VeryLong": 3},
    "reversed": {"Short": 4, "Medium": 3, "Long": 2, "VeryLong": 1},
}


@pytest.mark.parametrize("enum", list(_ENUMS))
def test_timeleft_is_independent_of_the_band_enum(enum):
    """[RED] ADR 0421 D1: the recorded value never reads `Enum.AuctionHouseTimeLeftBand`,
    whatever (or nothing) the client publishes for it."""
    a = boot_ironledger_market()
    if _ENUMS[enum] is not None:
        stage_timeleft_band_enum(a, _ENUMS[enum])
    stage_replicate_rows(a, _band_rows([1, 2, 3, 4]))

    request_and_answer(a)

    got = _timeleft_by_item(a)
    assert [got[1000 + i] for i in range(4)] == [1, 2, 3, 4]


@pytest.mark.parametrize("modern_enum", [False, True])
@pytest.mark.parametrize("raw", [None, 0, 5, 9, -1, 2.5, 0.5, 4.5, "3", "", True])
def test_timeleft_is_zero_for_anything_outside_one_to_four(raw, modern_enum):
    """[RED] ADR 0421 D1: anything that is not exactly the number 1, 2, 3 or 4 is
    recorded as 0 (unknown) and the row's other fields survive."""
    a = boot_ironledger_market()
    if modern_enum:
        stage_timeleft_band_enum(a, _ENUMS["modern"])
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10, timeleft_band=raw)])

    request_and_answer(a)
    rows = list(ingest_ahdb.parse_data_blob(_blob(a)))

    assert len(rows) == 1
    _k, _id, timeleft, qty, _min_bid, buyout, _cur = rows[0]
    assert (timeleft, qty, buyout) == (0, 1, 10)


def test_a_zero_timeleft_row_does_not_shift_its_neighbours():
    """[RED] ADR 0421 D1: a row recorded with time left 0 packs its leading field
    empty; every later field stays in its own slot, for each neighbour."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [
        replicate_row(1001, count=3, min_bid=7, buyout=450, bid_amount=2, timeleft_band=0),
        replicate_row(1002, count=3, min_bid=7, buyout=450, bid_amount=2, timeleft_band=4),
        replicate_row(1003, count=3, min_bid=7, buyout=450, bid_amount=2, timeleft_band=None),
    ])

    request_and_answer(a)
    got = {r[1]: (r[2], r[3], r[4], r[5], r[6])
           for r in ingest_ahdb.parse_data_blob(_blob(a))}

    assert got == {1001: (0, 3, 7, 450, 2), 1002: (4, 3, 7, 450, 2),
                   1003: (0, 3, 7, 450, 2)}


def test_every_modern_scan_record_carries_time_left_rule_one():
    """[RED] ADR 0421 D1: every scan the modern arm records is stamped
    `timeLeftRule = 1` (a number), including a scan whose rows are all unknown."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, _band_rows([None, 0, 3]))
    request_and_answer(a)
    stage_replicate_rows(a, _band_rows([0, 0], first_id=2000))
    a.set_time(1700000999)
    request_scan(a)
    fire_replicate_update(a)

    recorded = scans(a)
    assert len(recorded) == 2
    for s in recorded:
        rule = s.get("timeLeftRule")
        assert isinstance(rule, (int, float)) and not isinstance(rule, bool)
        assert rule == 1


def test_further_updates_after_the_recorded_one_are_ignored_until_the_next_request():
    """[RED] R2 supersedes the content-identity rule: once a request's answer has
    been recorded, every FURTHER firing is ignored until the NEXT request --
    regardless of whether the staged content differs, not merely when it is
    byte-identical."""
    a = boot_ironledger_market()
    cb = register_counting_callback(a)
    a.fire("AUCTION_HOUSE_SHOW")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_scan(a)
    fire_replicate_update(a)
    assert len(scans(a)) == 1
    assert callback_count(a, cb) == 1

    stage_replicate_rows(a, [replicate_row(LINEN, count=2, buyout=20)])   # DIFFERENT content
    fire_replicate_update(a)   # no new request_scan() -- must be ignored

    assert len(scans(a)) == 1
    assert callback_count(a, cb) == 1


def test_a_new_request_records_the_next_distinct_answer():
    """[RED] R2's positive half: a genuinely NEW request's answer is read and
    recorded as a second scan, and callbacks run again."""
    a = boot_ironledger_market()
    cb = register_counting_callback(a)
    a.fire("AUCTION_HOUSE_SHOW")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_scan(a)
    fire_replicate_update(a)
    assert len(scans(a)) == 1

    stage_replicate_rows(a, [replicate_row(LINEN, count=2, buyout=20)])
    request_scan(a)   # a genuinely new request
    fire_replicate_update(a)

    assert len(scans(a)) == 2
    assert callback_count(a, cb) == 2


def test_zero_row_answer_is_recorded_as_a_scan_with_count_zero():
    """[RED] D3/D4: a legitimate empty-realm answer is a full scan, not an error --
    recorded with `count == 0` and an empty `data`."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [])

    request_and_answer(a)
    s = last_scan(a)

    assert s is not None
    assert s["count"] == 0
    assert s["data"] in ("", None)


def test_reload_restores_the_latest_scan_from_the_last_recorded_entry():
    """[RED] D4: after `/reload`, in-memory state is restored from the last
    `Ironledger_MarketDB["ah"]` record so `GetScanState`/`GetListings` answer before
    the next scan."""
    from tests.ironledger_market_mock import get_listings, get_scan_state

    a = boot_ironledger_market()
    a.set_time(1700000000)
    stage_replicate_rows(a, [replicate_row(LINEN, count=5, buyout=215)])
    request_and_answer(a)
    assert get_scan_state(a)["state"] == "ok"

    a.reload()

    state = get_scan_state(a)
    assert state["state"] == "ok"
    assert state["ts"] == 1700000000
    rows = get_listings(a, LINEN)
    assert len(rows) == 1
    assert rows[0]["quantity"] == 5


# ──────────────────────────────────────────────────────────────────────────────
# Coordinator follow-up (post-report): itemDB never downgrades; `_count_`/
# `_infoCount_` housekeeping (AHDB `AddToItemDB`, MoLibAH.lua:68-92, verbatim).
# ──────────────────────────────────────────────────────────────────────────────
ITEM_A, ITEM_B, ITEM_C, ITEM_D = 9001, 9002, 9003, 9004
LINK_A, LINK_B, LINK_C, LINK_D = (link(ITEM_A, "A"), link(ITEM_B, "B"),
                                   link(ITEM_C, "C"), link(ITEM_D, "D"))


def test_itemdb_csv_entry_is_never_downgraded_once_resolved():
    """[RED] D4: "a bare entry is upgraded to the CSV form when a later scan
    resolves it; a CSV entry is never downgraded." Resolving an item, then making
    the live accessor answer uncached again (a client cache quirk), must not
    revert the already-written CSV entry back to a bare link on the next scan."""
    a = boot_ironledger_market()
    stage_item_info(a, LINK_A, name="A", rarity=1, sell_price=5, class_id=7,
                     sub_class_id=4, min_level=0)
    stage_replicate_rows(a, [replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=100)])
    request_and_answer(a)
    assert item_db(a)["i9001"].startswith("5,1,7,4,1,0")

    unstage_item_info(a, LINK_A)   # the live accessor now answers nil again
    stage_replicate_rows(a, [replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=120)])
    request_and_answer(a)   # a genuinely new request/answer cycle (R2)

    assert item_db(a)["i9001"].startswith("5,1,7,4,1,0")


def test_itemdb_count_is_distinct_v4keys_and_infocount_is_resolved_count():
    """[RED] D4, AHDB `AddToItemDB` verbatim (MoLibAH.lua:68-92): after a scan
    with N distinct v4keys of which K resolved, `_count_ == N` and
    `_infoCount_ == K`."""
    a = boot_ironledger_market()
    stage_item_info(a, LINK_A, name="A", sell_price=5)
    stage_item_info(a, LINK_B, name="B", sell_price=6)
    # ITEM_C deliberately never staged -- stays uncached (bare link).
    stage_replicate_rows(a, [
        replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=100),
        replicate_row(ITEM_B, item_link=LINK_B, count=1, buyout=100),
        replicate_row(ITEM_C, item_link=LINK_C, count=1, buyout=100),
    ])

    request_and_answer(a)

    catalog = item_db(a)
    assert catalog["_count_"] == 3
    assert catalog["_infoCount_"] == 2


def test_itemdb_count_and_infocount_both_bump_by_one_for_a_new_resolved_key():
    """[RED] AHDB `AddToItemDB` verbatim: a later scan adding one new, already-
    resolved key bumps BOTH `_count_` and `_infoCount_` by exactly one."""
    a = boot_ironledger_market()
    stage_item_info(a, LINK_A, name="A", sell_price=5)
    stage_item_info(a, LINK_B, name="B", sell_price=6)
    stage_replicate_rows(a, [
        replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=100),
        replicate_row(ITEM_B, item_link=LINK_B, count=1, buyout=100),
        replicate_row(ITEM_C, item_link=LINK_C, count=1, buyout=100),
    ])
    request_and_answer(a)
    before = item_db(a)
    assert before["_count_"] == 3 and before["_infoCount_"] == 2

    stage_item_info(a, LINK_D, name="D", sell_price=7)
    stage_replicate_rows(a, [
        replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=100),
        replicate_row(ITEM_B, item_link=LINK_B, count=1, buyout=100),
        replicate_row(ITEM_C, item_link=LINK_C, count=1, buyout=100),
        replicate_row(ITEM_D, item_link=LINK_D, count=1, buyout=100),
    ])
    request_and_answer(a)   # a genuinely new request/answer cycle (R2)

    after = item_db(a)
    assert after["_count_"] == 4
    assert after["_infoCount_"] == 3


def test_itemdb_upgrading_a_bare_entry_bumps_only_infocount_never_count():
    """[RED] AHDB `AddToItemDB` verbatim: an existing key that resolves on a
    LATER scan (upgrading a bare entry to CSV) bumps `_infoCount_` by one and
    leaves `_count_` untouched -- it was already counted when first seen."""
    a = boot_ironledger_market()
    stage_item_info(a, LINK_A, name="A", sell_price=5)
    stage_item_info(a, LINK_B, name="B", sell_price=6)
    # ITEM_C starts bare (uncached).
    stage_replicate_rows(a, [
        replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=100),
        replicate_row(ITEM_B, item_link=LINK_B, count=1, buyout=100),
        replicate_row(ITEM_C, item_link=LINK_C, count=1, buyout=100),
    ])
    request_and_answer(a)
    before = item_db(a)
    assert before["_count_"] == 3 and before["_infoCount_"] == 2
    assert before["i9003"].startswith("|")   # bare link (AHDB's own HasItemInfo test)

    stage_item_info(a, LINK_C, name="C", sell_price=9)   # resolves on the next scan
    stage_replicate_rows(a, [
        replicate_row(ITEM_A, item_link=LINK_A, count=1, buyout=100),
        replicate_row(ITEM_B, item_link=LINK_B, count=1, buyout=100),
        replicate_row(ITEM_C, item_link=LINK_C, count=1, buyout=150),   # differs: forces a new scan
    ])
    request_and_answer(a)   # a genuinely new request/answer cycle (R2)

    after = item_db(a)
    assert after["_count_"] == 3          # unchanged -- no new key
    assert after["_infoCount_"] == 3       # bumped by exactly one
    assert after["i9003"].startswith("9,")


def test_an_amount_of_1e14_copper_or_more_is_written_as_plain_digits():
    """A buyout at or past 1e14 copper (measured on Forever 2026-12-04: a Solid Shot
    stack listed at ~2.87e14) is written as its exact integer digits. Lua's
    `tostring` formats a number with %.14g, so such an amount came out as
    `2.8689997131861e+14`, losing its last digits and failing the ingest."""
    shot = 3033
    big = 286899971318612
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(shot, count=2869, buyout=big, min_bid=big,
                                            bid_amount=0)])

    request_and_answer(a)
    blob = _blob(a)
    rows = list(ingest_ahdb.parse_data_blob(blob))

    assert "e+" not in blob
    _item_key, _item_id, _tl, qty, min_bid, buyout, _cur = rows[0]
    assert (qty, min_bid, buyout) == (2869, big, big)
