"""ADR 0349 D1+D2+D3 end to end: a Forever session through the REAL addon, serialized the way the
client writes SavedVariables, ingested with `ingest_craft.main(--game <the suite's Forever game>)`.

RED phase (red-phase agent, ADR 0139). Tags:
  RT1  rows resolve from the BETA map only (an Era map entry for the same spell is a trap).
       Red until the addon records a Forever craft (D1). The per-game map lookup is already
       in the working tree from ADR 0354 R10, so this is a guard on that half.
  RT2  re-ingest is idempotent; every row is provenance 'live' (red: no such column).
  RT3  a beta-only spell id (Basic Campfire 1229737) resolves on a beta ingest.
  RT4  an empty beta map with a populated Era map and a craft entry raises
       `CraftResolutionError` naming the game and the extraction remedy, and nothing lands
       (red until ADR 0349 R1's ingest change). The entry is seeded, not captured, so the
       red reason is the refusal text and not the addon.
  RT5  [GUARD] a file with no crafts and an empty beta map does not raise.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

import ironledger.ingest.capture.craft as ingest_craft
from tests.addons.capture import craft_seed_helpers as cs
from tests.wow_addon_harness import load_addon

ERA = cs.ERA
from tests.suite_defaults import GAME as BETA, REALM
NAME = "Bob"

LINEN_BANDAGE = 3275          # product 1251, reagent 2589, First Aid
HERB_BAKED_EGG = 8604         # product 6888, reagent 6889, Cooking
BASIC_CAMPFIRE = 1229737      # exists in no Era dump


def _forever_session(casts):
    """casts: [(ts, spell_id, parent profession)] -> SavedVariables text."""
    a = load_addon(client="forever")
    for _ts, spell, parent in casts:
        a.stage_recipe_profession(spell, parent)
    for ts, spell, _parent in casts:
        a.set_time(ts)
        a.craft(spell_id=spell)
    return a.saved_variables_text()


def _seeded_text(entries):
    a = load_addon(client="forever")
    a.login()                       # gives the record its realm and name
    a.seed_crafts(entries)
    return a.saved_variables_text()


def _ingest(tmp_path, capsys, text, game=BETA):
    lua = tmp_path / "Ironledger_Capture.lua"
    lua.write_text(text, encoding="latin-1")
    ingest_craft.main(["--path", str(lua), "--game", game])
    return json.loads(capsys.readouterr().out)


def _rows(db_file, sql, args=()):
    conn = sqlite3.connect(db_file)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_rt1_beta_session_resolves_from_the_beta_map_only(db, isolated_db, tmp_path, capsys):
    cs.craft_spell(db, BETA, LINEN_BANDAGE, 1251, 1, [(2589, 1)])
    cs.craft_spell(db, BETA, HERB_BAKED_EGG, 6888, 1, [(6889, 1)])
    cs.craft_spell(db, ERA, LINEN_BANDAGE, 9999, 3, [(8888, 7)], source="cmangos")  # trap
    db.commit()
    text = _forever_session([(1000, LINEN_BANDAGE, "First Aid"),
                             (1010, HERB_BAKED_EGG, "Cooking")])
    _ingest(tmp_path, capsys, text)
    assert _rows(isolated_db,
                 "SELECT game, realm, name, scan_ts, profession, product_id, product_qty, "
                 "spell_id FROM character_craft ORDER BY scan_ts") == [
        (BETA, REALM, NAME, 1000, "First Aid", 1251, 1, LINEN_BANDAGE),
        (BETA, REALM, NAME, 1010, "Cooking", 6888, 1, HERB_BAKED_EGG)]
    assert _rows(isolated_db,
                 "SELECT game, scan_ts, seq, item_id, qty FROM character_craft_reagent "
                 "ORDER BY scan_ts, seq") == [
        (BETA, 1000, 1, 2589, 1), (BETA, 1010, 1, 6889, 1)]


def test_rt2_reingest_is_idempotent_and_rows_are_live(db, isolated_db, tmp_path, capsys):
    cs.craft_spell(db, BETA, LINEN_BANDAGE, 1251, 1, [(2589, 1)])
    db.commit()
    text = _forever_session([(1000, LINEN_BANDAGE, "First Aid")])
    first = _ingest(tmp_path, capsys, text)
    second = _ingest(tmp_path, capsys, text)
    assert first["rows_inserted"] == 1
    assert second["rows_inserted"] == 0
    assert _rows(isolated_db, "SELECT COUNT(*) FROM character_craft")[0][0] == 1
    assert _rows(isolated_db, "SELECT COUNT(*) FROM character_craft_reagent")[0][0] == 1
    assert _rows(isolated_db, "SELECT DISTINCT provenance FROM character_craft") == [("live",)]


def test_rt3_beta_only_spell_id_resolves_on_a_beta_ingest(db, isolated_db, tmp_path, capsys):
    cs.craft_spell(db, BETA, BASIC_CAMPFIRE, 1229735, 1, [(2447, 1)])
    db.commit()
    _ingest(tmp_path, capsys, _forever_session([(1000, BASIC_CAMPFIRE, "Cooking")]))
    assert _rows(isolated_db,
                 "SELECT game, profession, product_id, product_qty, spell_id "
                 "FROM character_craft") == [(BETA, "Cooking", 1229735, 1, BASIC_CAMPFIRE)]


def test_rt4_empty_beta_map_refuses_naming_the_game_and_the_extraction(
        db, isolated_db, tmp_path, capsys):
    cs.craft_spell(db, ERA, LINEN_BANDAGE, 1251, 1, [(2589, 1)], source="cmangos")
    db.commit()
    text = _seeded_text([{"ts": 1000, "spellId": LINEN_BANDAGE, "profession": "First Aid"}])
    with pytest.raises(ingest_craft.CraftResolutionError) as exc:
        _ingest(tmp_path, capsys, text)
    message = str(exc.value)
    assert BETA in message
    assert "ingest.client.extract" in message
    assert "--crafts" in message
    assert _rows(isolated_db, "SELECT COUNT(*) FROM character_craft")[0][0] == 0


def test_rt5_guard_file_without_crafts_and_empty_beta_map_does_not_raise(
        db, isolated_db, tmp_path, capsys):
    """[GUARD]"""
    a = load_addon(client="forever")
    a.login()
    summary = _ingest(tmp_path, capsys, a.saved_variables_text())
    assert summary["crafts_in_file"] == 0
    assert summary["rows_inserted"] == 0
