"""ADR 0481 (the addons record the realm id on everything they key by realm), AuctionFlipper
half. Red phase (ADR 0139), authored from the synthesized plan `0481_red_plan.md`.

`AuctionFlipperDB.record` (ADR 0456 R5) carries `realmId` beside `realm`, and it applies only
on that id: the id comes from the player GUID, so a realm switch is `set_realm_id`. A stored
record without `realmId` is no record. Tags: [RED] fails until the feature lands, [GUARD]
passes today and must stay green.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import (
    B2,
    buy_commodity,
    cols,
    count_of,
    matching_record,
    plain_row_key,
    record_of,
    reload_ah,
    restage,
    seed_flipper_db,
    world_w,
)
from tests.auctionflipper_mock import staged_scan_ts
from tests.ironledger_market_mock import boot_ironledger_market, request_and_answer, set_realm_id


def _blank_world(realm_id=6923):
    """The 71037 board: blank realm name, the realm id only in the player GUID, world W
    landed in one scan."""
    a = boot_ironledger_market(client="forever", with_flipper=True, realm="", realm_id=realm_id)
    a.stage_realm_71037()
    world_w(a)
    return a


def _bought(rec):
    return dict(rec["bought"].items())


def test_flipper_record_carries_realm_id_and_applies_only_on_that_id():
    """[RED] D3: the record is stamped with the GUID's realm id; the same scan timestamp
    landed on another realm id (the name is blank on both) shows the rows whole, and the
    next remembered purchase is filed under the new id."""
    a = _blank_world()
    buy_commodity(a, B2, 5, 10)
    rec = record_of(a)
    assert rec is not None
    assert rec.get("realmId") == 6923
    assert rec["faction"] == str(a.g.UnitFactionGroup("player"))
    assert rec["ts"] == staged_scan_ts(a)
    restage(a)
    assert count_of(a, B2) == "4", "arrange: remembered under the same scan"

    set_realm_id(a, 6924)
    request_and_answer(a)

    assert count_of(a, B2) == "9"
    buy_commodity(a, B2, 1, 10)
    rec = record_of(a)
    assert rec.get("realmId") == 6924
    assert _bought(rec) == {plain_row_key(B2): 1}


def test_flipper_record_without_realm_id_is_no_record():
    """[RED] D3: a pre-0481 record (a realm name, no `realmId`) is ignored, so the board
    shows whole; the next write replaces it with one carrying the id."""
    a = _blank_world()
    seed_flipper_db(a, {"record": matching_record(a, bought={plain_row_key(B2): 5}, omit_realm_id=True)})

    restage(a)

    assert count_of(a, B2) == "9"
    buy_commodity(a, B2, 1, 10)
    rec = record_of(a)
    assert rec.get("realmId") == 6923
    assert _bought(rec) == {plain_row_key(B2): 1}


def test_flipper_old_name_keyed_record_is_replaced_without_error():
    """[RED] The upgrade boundary: a record keyed only by the blank realm name is replaced
    at the next stage-and-write, never matched and never an error."""
    a = _blank_world()
    seed_flipper_db(a, {"record": {
        "realm": "", "faction": str(a.g.UnitFactionGroup("player")),
        "ts": staged_scan_ts(a), "bought": {}, "gone": {}}})

    restage(a)
    buy_commodity(a, B2, 2, 10)

    rec = record_of(a)
    assert rec.get("realmId") == 6923
    assert _bought(rec) == {plain_row_key(B2): 2}


def test_flipper_remembered_purchase_survives_reload_under_realm_id():
    """[RED] A purchase, a `/reload` and a second purchase on the same GUID realm accumulate
    under one record carrying the id."""
    a = _blank_world()
    buy_commodity(a, B2, 2, 10)
    reload_ah(a)

    buy_commodity(a, B2, 3, 10)

    rec = record_of(a)
    assert _bought(rec) == {plain_row_key(B2): 5}
    assert rec.get("realmId") == 6923


def test_auctionflipper_nil_guid_creates_no_record():
    """[RED] With no realm id nothing is remembered: a purchase writes no record."""
    a = boot_ironledger_market(client="forever", with_flipper=True, realm="", realm_id=None)
    a.add_unit("player", None, "Bob", "MAGE", 60)
    world_w(a)

    buy_commodity(a, B2, 2, 10)

    assert record_of(a) is None
