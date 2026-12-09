"""ADR 0481 (the addons record the realm id on everything they key by realm), Ironledger_Market
half. Red phase (ADR 0139), authored from the synthesized plan `0481_red_plan.md`.

The scan record gains `realmId` (a number) beside the unchanged `realm`; `scanAnchor` is
keyed by the NUMBER id; `GetScanState` judges "other realm" by id. Realm switches are done by
re-staging the player GUID (`set_realm_id`), because on Forever 71037 `GetRealmName()` answers
`""` on every realm.

Tags: [RED] fails until the feature lands, [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.ironledger_market_mock import (
    anchor_keys,
    boot_ironledger_market,
    db,
    fire_replicate_update,
    get_scan_state,
    get_schedule_state,
    last_scan,
    pass_time,
    raw_anchor,
    replicate_call_count,
    replicate_row,
    request_and_answer,
    scans,
    seed_anchor,
    set_realm_id,
    settle,
    stage_replicate_rows,
)
from tests.suite_defaults import REALM

LINEN = 2589


def _rows(a, n=1):
    stage_replicate_rows(a, [replicate_row(300000 + i, count=1, buyout=10) for i in range(n)])


def _blank(realm_id=6923, **kw):
    """A 71037 client: blank realm name, the realm id only in the player GUID."""
    a = boot_ironledger_market(realm="", realm_id=realm_id, **kw)
    a.stage_realm_71037()
    return a


def _no_guid():
    """A player with a name but no GUID at all."""
    a = boot_ironledger_market(realm="", realm_id=None)
    a.add_unit("player", None, "Bob", "MAGE", 60)
    return a


def _land_scan_at(a, t):
    """Open the AH at server time `t` and land the on-open scan (anchor t)."""
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    _rows(a)
    fire_replicate_update(a)
    settle(a)


# ── the scan record ─────────────────────────────────────────────────────────────────
def test_ms_scan_record_on_71037_stamps_blank_realm_and_realm_id():
    """[RED] D2/D4: on 71037 the record is still written, with `realm == ""` and the GUID's
    `realmId` as a number."""
    a = _blank()
    a.set_time(1000)
    _rows(a)
    request_and_answer(a)
    assert len(scans(a)) == 1
    s = last_scan(a)
    assert s["realm"] == ""
    assert s.get("realmId") == 6923
    assert isinstance(s.get("realmId"), int)
    assert s["ts"] == 1000


def test_ironledger_market_scan_record_named_realm_keeps_name_and_adds_id():
    """[RED] D2: a named realm keeps `realm` and `char`, gains the id, and the record
    format version stays 6."""
    a = boot_ironledger_market(realm=REALM, realm_id=6923)
    _rows(a)
    request_and_answer(a)
    s = last_scan(a)
    assert s["realm"] == REALM
    assert s["char"] == f"Bob-{REALM}"
    assert s.get("realmId") == 6923
    assert s["dataFormatVersion"] == 6


def test_ironledger_market_scan_record_nil_guid_omits_realm_id_but_records():
    """[GUARD] D4: no GUID at write time, the scan is still recorded, with no `realmId`."""
    a = _no_guid()
    _rows(a)
    request_and_answer(a)
    assert len(scans(a)) == 1
    assert "realmId" not in last_scan(a)


def test_ironledger_market_scan_record_realm_api_missing_still_carries_realm_id():
    """[RED] D1: `GetRealmName` absent: the record is written with `realmId` and no `realm`
    (the name is whatever the call answers, nil included)."""
    a = boot_ironledger_market(realm_id=6923)
    a.lua.execute("GetRealmName = nil")
    _rows(a)
    request_and_answer(a)
    s = last_scan(a)
    assert s is not None
    assert s.get("realm") is None
    assert s.get("realmId") == 6923


# ── scanAnchor keyed by the number id ───────────────────────────────────────────────
def test_ms_anchor_is_keyed_by_numeric_realm_id_at_send():
    """[RED] D3 (+0475 D2): the send writes `scanAnchor[6923]`, not `scanAnchor[""]`."""
    a = _blank()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    assert db(a).get("scanAnchor") == {6923: 1000}
    assert anchor_keys(a) == [6923]
    assert raw_anchor(a, "") is None


def test_ms_two_blank_named_realms_keep_separate_anchors():
    """[RED] D3: realms 6923 and 6924, both named `""`, never share an anchor: the second
    realm's on-open attempt is not suppressed by the first's."""
    a = _blank()
    _land_scan_at(a, 1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    set_realm_id(a, 6924)
    pass_time(a, 100)   # 1100
    _rows(a)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 2
    fire_replicate_update(a)
    settle(a)
    assert raw_anchor(a, 6923) == 1000
    assert raw_anchor(a, 6924) == 1100
    st = get_schedule_state(a)
    assert st["anchor"] == 1100 and st["nextDue"] == 2000
    set_realm_id(a, 6923)
    assert get_schedule_state(a)["anchor"] == 1000


def test_ms_numeric_anchor_survives_reload_and_governs_reopen():
    """[RED] D3: the numeric-keyed anchor round-trips a reload and a reopen inside 900 s
    sends nothing; the next attempt is due at 1900."""
    a = _blank()
    _land_scan_at(a, 1000)
    a.fire("AUCTION_HOUSE_CLOSED")

    a.reload()

    assert anchor_keys(a) == [6923]
    assert raw_anchor(a, 6923) == 1000
    pass_time(a, 100)   # 1100
    c0 = replicate_call_count(a)
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == c0
    assert get_schedule_state(a)["nextDue"] == 1900
    pass_time(a, 799)   # 1899
    assert replicate_call_count(a) == c0
    pass_time(a, 1)
    assert replicate_call_count(a) == c0 + 1


def test_ms_legacy_string_keyed_anchor_is_ignored_not_migrated():
    """[RED] D3: a pre-0481 `scanAnchor[""]` (what 71037 already wrote) does not suppress
    the on-open attempt and is left in place beside the new number key."""
    a = _blank()
    seed_anchor(a, "", 950)
    a.reload()
    a.set_time(1000)
    _rows(a)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, "") == 950
    assert raw_anchor(a, 6923) == 1000
    assert sorted(anchor_keys(a), key=str) == ["", 6923]


def test_ms_guid_unavailable_sends_and_records_but_writes_no_anchor():
    """[RED] D4: with no realm id the request and the scan still happen, but no anchor is
    written under any key."""
    a = _no_guid()
    a.set_time(1000)
    _rows(a)

    request_and_answer(a)

    assert replicate_call_count(a) == 1
    assert last_scan(a)["realm"] == ""
    assert "realmId" not in last_scan(a)
    assert anchor_keys(a) == []


def test_ironledger_market_anchor_id_zero_is_valid():
    """[RED] D1: realm id 0 is a usable anchor key: a fresh anchor under it suppresses the
    on-open attempt, and the next attempt lands at anchor + 900."""
    a = boot_ironledger_market(realm="", realm_id=0)
    seed_anchor(a, 0, 940)
    a.reload()
    a.set_time(1000)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 0
    pass_time(a, 840)   # 1840
    assert replicate_call_count(a) == 1
    assert raw_anchor(a, 0) == 1840


@pytest.mark.parametrize("bad", ["soon", True, -5, 0])
def test_ironledger_market_garbage_anchor_under_id_key_counts_as_no_anchor(bad):
    """[RED] 0475 robustness carried to the id key: a stored value under the id that is not
    a positive number reads as absent: the on-open attempt is sent and the send replaces it."""
    a = boot_ironledger_market(realm_id=6923)
    seed_anchor(a, 6923, bad)
    a.reload()
    a.set_time(1000)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, 6923) == 1000


def test_ironledger_market_garbage_scan_anchor_table_is_replaced_by_the_send_under_the_id():
    """[RED] A `scanAnchor` that is not a table is replaced by one holding the id key."""
    a = boot_ironledger_market(realm_id=6923)
    a.lua.eval("function(v) Ironledger_MarketDB = Ironledger_MarketDB or {}; "
               "Ironledger_MarketDB.scanAnchor = v end")("x")
    a.reload()
    a.set_time(1000)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert db(a).get("scanAnchor") == {6923: 1000}


def test_ironledger_market_future_anchor_clamped_by_id():
    """[RED] A future anchor under an id reads as the time it was first seen at and holds
    there; another realm's future anchor is clamped afresh, not inherited."""
    a = boot_ironledger_market(realm="", realm_id=6923)
    seed_anchor(a, 6923, 4600)
    seed_anchor(a, 6924, 4600)
    a.reload()
    a.set_time(1000)
    assert get_schedule_state(a)["anchor"] == 1000
    pass_time(a, 200)   # 1200
    assert get_schedule_state(a)["anchor"] == 1000   # held, not drifting
    set_realm_id(a, 6924)
    assert get_schedule_state(a)["anchor"] == 1200   # clamped when first read, not inherited


# ── GetScanState compares ids ───────────────────────────────────────────────────────
def test_ms_scan_state_is_other_realm_by_id_when_names_are_both_blank():
    """[RED] `other_realm` is judged by realm id: two blank-named realms differ."""
    a = _blank()
    a.set_time(1000)
    _rows(a)
    request_and_answer(a)
    assert get_scan_state(a) == {"state": "ok", "ts": 1000}

    set_realm_id(a, 6924)
    other = get_scan_state(a)
    assert other["state"] == "other_realm"
    assert other.get("ts") is None

    set_realm_id(a, 6923)
    assert get_scan_state(a) == {"state": "ok", "ts": 1000}


def test_ironledger_market_scan_state_compares_realm_id_not_name():
    """[RED] The converse: the same id under a different name is the same realm."""
    a = boot_ironledger_market(realm="Old Name", realm_id=6923)
    a.set_time(1000)
    _rows(a)
    request_and_answer(a)
    assert get_scan_state(a)["state"] == "ok"

    a.g.MOCK_SET_REALM("")

    assert get_scan_state(a) == {"state": "ok", "ts": 1000}
