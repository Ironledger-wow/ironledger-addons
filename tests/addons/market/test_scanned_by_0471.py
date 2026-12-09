"""ADR 0471 (issue #128): a market scan names its scanner by the full name (red phase).

`finishScanRead` must read the scanner through `GetUnitName("player", false)` (the full
name, surname included, no realm suffix), so the record's `shortChar` is "My Bankhole"
and `char` is "My Bankhole-<realm>". `UnitName` answers the first name only on the
Forever client, which is what the scanner credits today.
"""
from __future__ import annotations

import re
import sqlite3

from ironledger.ingest.market import ahdb as ingest_ahdb
from tests.ironledger_market_mock import (
    FOUNDATION_PATH,
    boot_ironledger_market,
    last_scan,
    replicate_row,
    request_and_answer,
    stage_replicate_rows,
)
from tests.suite_defaults import GAME

FOREVER_REALM = "CAMWOW US1 Realm 5 PvE"
LINEN, ORE = 2589, 2770


def _scan_as_my_bankhole():
    a = boot_ironledger_market(realm=FOREVER_REALM)
    a.set_time(1700000000)
    a.add_unit("player", "GUID1", "My", "PALADIN", 28, surname="Bankhole")
    stage_replicate_rows(a, [
        replicate_row(LINEN, count=1, buyout=10),
        replicate_row(ORE, count=1, buyout=10),
    ])
    request_and_answer(a)
    return a


def _client_file(scan: dict) -> str:
    """The recorded scan written the way the client writes an array entry of `["ah"]`
    (a bare `{`, one field per line), which is the shape the ingest parser reads."""
    lines = ["Ironledger_MarketDB = {", '["ah"] = {', "{"]
    for k, v in scan.items():
        lines.append(f'["{k}"] = ' + (f'"{v}",' if isinstance(v, str) else f"{v},"))
    lines += ["},", "},", "}"]
    return "\n".join(lines) + "\n"


def test_scan_record_names_the_scanner_by_full_name():
    """[RED] the record carries the surname: first name only is the defect."""
    a = _scan_as_my_bankhole()
    s = last_scan(a)

    assert s["shortChar"] == "My Bankhole"
    assert s["char"] == "My Bankhole-CAMWOW US1 Realm 5 PvE"


def test_scanner_name_is_read_without_the_realm_suffix():
    """[RED] the player is read through GetUnitName(unit, false), never with showRealm."""
    a = _scan_as_my_bankhole()
    calls = a.get_unit_name_calls()

    assert ("player", False) in calls
    assert not [c for c in calls if c[0] == "player" and c[1]]


def test_a_unit_realm_never_leaks_into_the_name():
    """[GUARD] a unit carrying a realm still yields the bare name; char adds the realm once."""
    a = boot_ironledger_market(realm="Whitemane")
    a.set_time(1700000000)
    a.add_unit("player", "GUID1", "Pickleslover", "PALADIN", 28, realm="Whitemane")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_and_answer(a)
    s = last_scan(a)

    assert s["shortChar"] == "Pickleslover"
    assert s["char"] == "Pickleslover-Whitemane"


def test_ironledger_market_source_reads_no_name_through_unitname():
    """[RED] the foundation source has no direct UnitName( call (comments excluded)."""
    text = FOUNDATION_PATH.read_text(encoding="utf-8", errors="replace")
    code = "\n".join(re.sub(r"--.*$", "", ln) for ln in text.splitlines())

    hits = re.findall(r"(?<![A-Za-z_])UnitName\s*\(", code)
    assert hits == [], f"Ironledger_Market.lua still calls UnitName( {len(hits)} time(s)"


def test_ingested_scan_is_credited_to_the_full_name(isolated_db, tmp_path):
    """[RED] the recorded scan, ingested, is stored in ahdb_scan.scanned_by by full name."""
    a = _scan_as_my_bankhole()
    p = tmp_path / "Ironledger_Market.lua"
    p.write_text(_client_file(last_scan(a)))

    ingest_ahdb.main(["--path", str(p), "--game", GAME])

    conn = sqlite3.connect(isolated_db)
    try:
        got = [r[0] for r in conn.execute("SELECT scanned_by FROM ahdb_scan")]
    finally:
        conn.close()
    assert got == ["My Bankhole-CAMWOW US1 Realm 5 PvE"]
