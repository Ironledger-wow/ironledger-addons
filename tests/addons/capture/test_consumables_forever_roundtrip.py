"""ADR 0352 end to end (red phase, ADR 0139): a Forever session through the REAL addon, serialized
the way the client writes SavedVariables, ingested with ``ingest_consumables.main``.

  RT1  five real uses (single-candidate potion, two settled shared uses, a bandage, a
       Hearthstone) land as exactly five ``character_consumable_use`` rows; a shared use whose
       bags cannot attribute it (both fell) and a shared use pending at logout write nothing.
  RT2  re-ingest is idempotent.
  RT3  wiring on the Era profile: one use round-trips as one row.
  RT4  the ingest module's docstring names its new trigger and not the retired one.

All [RED] except where noted: today the addon never reads UNIT_SPELLCAST_SUCCEEDED for consumables.
"""
from __future__ import annotations


import json
import sqlite3

import ironledger.ingest.capture.consumables as ingest_consumables
from tests.wow_addon_harness import load_addon

from tests.suite_defaults import GAME, REALM

NAME = "Bob"
WATER, SPRING, MUFFIN, MUSHROOM = 5350, 159, 5349, 4604


def _forever_session() -> str:
    a = load_addon(client="forever")
    a.stock_consumable(118, 439, item_name="Minor Healing Potion", bag=1, slot=1, stack=3)
    a.stock_consumable(WATER, 430, item_name="Conjured Water", bag=0, slot=1, stack=16)
    a.stock_consumable(SPRING, 430, item_name="Refreshing Spring Water", bag=0, slot=2, stack=5)
    a.stock_consumable(1251, 746, item_name="Linen Bandage", bag=1, slot=2, stack=4)
    a.stock_consumable(6948, 8690, item_name="Hearthstone", bag=1, slot=3)
    a.stock_consumable(MUFFIN, 433, item_name="Conjured Muffin", bag=0, slot=3, stack=4)
    a.stock_consumable(MUSHROOM, 433, item_name="Forest Mushroom Cap", bag=0, slot=4, stack=2)
    a.bag_update()
    a.set_time(1000); a.use_item(439)                         # single candidate: at the cast
    a.set_time(1010); a.use_item(430)                         # shared: water fell
    a.consume(WATER); a.set_time(1011); a.bag_update()
    a.set_time(1020); a.use_item(430)                         # shared: spring fell
    a.consume(SPRING); a.set_time(1021); a.bag_update()
    a.set_time(1030); a.use_item(746)                         # bandage: single candidate
    a.set_time(1040); a.use_item(8690)                        # hearthstone: single candidate
    a.set_time(1050); a.use_item(433)                         # shared: both fell, nothing
    a.consume(MUFFIN); a.consume(MUSHROOM); a.set_time(1051); a.bag_update()
    a.set_time(1060); a.use_item(430)                         # shared: pending at logout
    a.logout()
    return a.saved_variables_text()


def _ingest(tmp_path, capsys, text, game=GAME):
    lua = tmp_path / "Ironledger_Capture.lua"
    lua.write_text(text, encoding="latin-1")
    ingest_consumables.main(["--path", str(lua), "--game", game])
    return json.loads(capsys.readouterr().out)


def _rows(db_file):
    conn = sqlite3.connect(db_file)
    try:
        return conn.execute(
            "SELECT game, realm, name, scan_ts, item_id, item_name, spell_id "
            "FROM character_consumable_use ORDER BY scan_ts, item_id").fetchall()
    finally:
        conn.close()


def test_rt1_a_forever_session_round_trips_into_exactly_five_rows(isolated_db, tmp_path, capsys):
    """[RED] The unattributable (1050) and the pending-at-logout (1060) uses leave no row."""
    _ingest(tmp_path, capsys, _forever_session())
    assert _rows(isolated_db) == [
        (GAME, REALM, NAME, 1000, 118, "Minor Healing Potion", 439),
        (GAME, REALM, NAME, 1010, WATER, "Conjured Water", 430),
        (GAME, REALM, NAME, 1020, SPRING, "Refreshing Spring Water", 430),
        (GAME, REALM, NAME, 1030, 1251, "Linen Bandage", 746),
        (GAME, REALM, NAME, 1040, 6948, "Hearthstone", 8690),
    ]


def test_rt2_reingest_is_idempotent(isolated_db, tmp_path, capsys):
    """[RED] A second ingest of the same SavedVariables adds nothing."""
    text = _forever_session()
    _ingest(tmp_path, capsys, text)
    first = _rows(isolated_db)
    second = _ingest(tmp_path, capsys, text)
    assert len(first) == 5
    assert _rows(isolated_db) == first
    assert second["rows_inserted"] == 0


def test_rt4_the_ingest_docstring_names_the_new_trigger_not_the_retired_one():
    """[RED] D6: the docstring is the only change the ingest needs."""
    doc = ingest_consumables.__doc__
    assert "UNIT_SPELLCAST_SUCCEEDED" in doc
    assert "COMBAT_LOG_EVENT_UNFILTERED" not in doc
