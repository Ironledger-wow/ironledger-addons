"""Host-side specs for ADR 0349 D1: a craft's profession is read from its own spell id.

RED phase (red-phase agent, ADR 0139), authoring the ratified plan. These drive the REAL,
unmodified Ironledger_Capture addon through the mock WoW client (Forever profile) and assert
on the emitted `["crafts"]` ledger.

Interface under test (ADR 0349 D1 + R2):
  * Where `C_TradeSkillUI.GetProfessionInfoByRecipeID` exists, `onCraftSpellcastSucceeded`
    calls it ONCE with the event's `spellID` and takes `parentProfessionName` from a TABLE
    answer. A nil / empty / "UNKNOWN" / non-string parent, a non-table answer, or a raised
    error writes nothing. The answer is FINAL: no fall back to a window read.
  * Entry shape stays exactly `{ts, spellId, profession}`.
  * The 0353 `crafts` requirement is the function alone, and `SCHEMA_VERSION` is bumped.

Answer shapes are the MEASURED ones in
`tests/client_profiles/measurements/forever_beta_1.60.1.70205_capture_probe.json`
(`recipe_id_sweep`, `profession_window_spells`); the harness mock models them
(`stage_recipe_profession`, `stage_window_open_spell`, and a default non-recipe struct).

Right-reason red: on Forever today `crafts` is not capturable at all (neither legacy global
exists), so every positive assertion fails on an EMPTY ledger and every "writes nothing"
test also pins `recipe_profession_calls()`, which is empty today. Tests tagged [GUARD] pass
now and must stay green.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

FN = "C_TradeSkillUI.GetProfessionInfoByRecipeID"
CRAFT_BUFFER_CAP = 1000

# Spell ids measured in the capture probe.
LIGHT_LEATHER = 2881
LIGHT_ARMOR_KIT = 2152
BASIC_CAMPFIRE = 1229737            # exists in no Era dump
NON_RECIPE_IDS = [587, 597, 5504, 5505, 433, 673, 6603, 99999999]
WINDOW_OPEN_SPELLS = [(3104, "Leatherworking"), (2550, "Cooking"),
                      (2656, "Mining"), (3273, "First Aid")]


def _forever():
    return load_addon(client="forever")


# -- L1: a recipe cast writes the parent profession -----------------------------

def test_recipe_cast_writes_parent_profession_with_exactly_three_keys():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking", profession_id=2917,
                              parent_id=165)
    a.set_time(500)
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.crafts() == [{"ts": 500, "spellId": LIGHT_LEATHER,
                           "profession": "Leatherworking"}]


# -- L2: an open window of another profession has no bearing ---------------------

def test_open_window_of_another_profession_has_no_bearing():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.open_tradeskill_ui("Fishing", [{"recipe_id": 7620, "name": "Fishing Pole"}])
    a.set_base_profession_info({"professionName": "Fishing", "professionID": 356})
    a.set_time(600)
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.crafts() == [{"ts": 600, "spellId": LIGHT_LEATHER,
                           "profession": "Leatherworking"}]


# -- L3: measured non-recipe ids write nothing but are each asked about once -----

def test_measured_non_recipe_ids_write_nothing_and_are_each_looked_up():
    a = _forever()
    for i, spell in enumerate(NON_RECIPE_IDS):
        a.set_time(700 + i)
        a.craft(spell_id=spell)
    assert a.recipe_profession_calls() == NON_RECIPE_IDS
    assert a.crafts() == []


# -- L4: a conjure with an unrelated window open writes nothing ------------------

def test_conjure_with_an_unrelated_window_open_writes_nothing():
    a = _forever()
    a.open_tradeskill_ui("Tailoring", [{"recipe_id": 2387, "name": "Linen Cloak"}])
    a.set_base_profession_info({"professionName": "Tailoring", "professionID": 197})
    a.define_global_function("GetTradeSkillLine", "Tailoring")
    a.craft(spell_id=587)
    assert a.recipe_profession_calls() == [587]
    assert a.crafts() == []


# -- L5: a profession-window open names a profession but no parent ---------------

@pytest.mark.parametrize("spell_id,profession", WINDOW_OPEN_SPELLS,
                         ids=[p for _s, p in WINDOW_OPEN_SPELLS])
def test_profession_window_open_spell_writes_nothing(spell_id, profession):
    a = _forever()
    a.stage_window_open_spell(spell_id, profession)
    a.craft(spell_id=spell_id)
    assert a.recipe_profession_calls() == [spell_id]
    assert a.crafts() == []


# -- L6: an unusable parentProfessionName writes nothing -------------------------

@pytest.mark.parametrize("parent", [None, "", "UNKNOWN", 12345, True],
                         ids=["absent", "empty", "UNKNOWN", "number", "bool"])
def test_unusable_parent_profession_name_writes_nothing(parent):
    a = _forever()
    a.set_recipe_profession_raw(LIGHT_LEATHER, {"professionName": "Leatherworking",
                                                "parentProfessionName": parent})
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.recipe_profession_calls() == [LIGHT_LEATHER]
    assert a.crafts() == []
    assert a.error_handler_calls() == []


# -- L7: a non-table answer writes nothing ---------------------------------------

@pytest.mark.parametrize("answer", [None, "Leatherworking"], ids=["nil", "bare-string"])
def test_non_table_answer_writes_nothing(answer):
    a = _forever()
    a.set_recipe_profession_raw(LIGHT_LEATHER, answer)
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.recipe_profession_calls() == [LIGHT_LEATHER]
    assert a.crafts() == []
    assert a.error_handler_calls() == []


# -- L8: a raising call writes nothing and the next good cast still writes -------

def test_raising_call_writes_nothing_and_the_next_good_cast_writes():
    a = _forever()
    a.set_recipe_profession_error(LIGHT_ARMOR_KIT)
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.set_time(800)
    a.craft(spell_id=LIGHT_ARMOR_KIT)
    assert a.recipe_profession_calls() == [LIGHT_ARMOR_KIT]
    assert a.crafts() == []
    a.set_time(801)
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.crafts() == [{"ts": 801, "spellId": LIGHT_LEATHER,
                           "profession": "Leatherworking"}]


# -- L9: the answer is final, never a window fallback ----------------------------

def test_a_non_recipe_answer_is_final_even_with_a_live_legacy_window_read():
    a = _forever()
    a.define_global_function("GetTradeSkillLine", "Tailoring")
    a.define_global_function("GetCraftDisplaySkillLine", "Enchanting")
    a.craft(spell_id=587)
    assert a.recipe_profession_calls() == [587]
    assert a.crafts() == []


# -- L10: exactly one call with the event spell id; nil spell id makes no call ---

def test_called_once_with_the_event_spell_id_and_never_with_nil():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.recipe_profession_calls() == [LIGHT_LEATHER]
    a.craft(spell_id=None)
    assert a.recipe_profession_calls() == [LIGHT_LEATHER]
    assert len(a.crafts()) == 1


# -- L11: a non-player unit is gated before the lookup ---------------------------

def test_non_player_unit_makes_no_call_and_writes_nothing():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.craft(spell_id=LIGHT_LEATHER)                    # the player's own cast records
    a.craft(spell_id=LIGHT_LEATHER, unit="party1")     # a groupmate's does not
    assert a.recipe_profession_calls() == [LIGHT_LEATHER]
    assert len(a.crafts()) == 1


# -- L12: not coalesced; ring capped FIFO ----------------------------------------

def test_two_casts_in_the_same_second_are_two_entries():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.set_time(900)
    a.craft(spell_id=LIGHT_LEATHER)
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.crafts() == [
        {"ts": 900, "spellId": LIGHT_LEATHER, "profession": "Leatherworking"}] * 2


def test_ring_is_capped_at_1000_fifo():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    overflow = 3
    for i in range(CRAFT_BUFFER_CAP + overflow):
        a.set_time(10000 + i)
        a.craft(spell_id=LIGHT_LEATHER)
    entries = a.crafts()
    assert len(entries) == CRAFT_BUFFER_CAP
    assert entries[0]["ts"] == 10000 + overflow
    assert entries[-1]["ts"] == 10000 + CRAFT_BUFFER_CAP + overflow - 1


# -- L13: no addon-side allowlist ------------------------------------------------

def test_recipe_with_no_craft_map_row_is_still_written_by_the_addon():
    a = _forever()
    a.stage_recipe_profession(BASIC_CAMPFIRE, "Cooking")
    a.set_time(1000)
    a.craft(spell_id=BASIC_CAMPFIRE)
    assert a.crafts() == [{"ts": 1000, "spellId": BASIC_CAMPFIRE, "profession": "Cooking"}]


# -- L15: the function dropped from a Forever client -----------------------------

def test_forever_without_the_function_writes_nothing_and_reports_it_first():
    a = _forever()
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.drop_api(FN)
    a.craft(spell_id=LIGHT_LEATHER)
    assert a.crafts() == []
    a.set_time(1301)
    a.set_money(1301)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    report = a.unavailable()
    assert report is not None and "crafts" in report
    assert report["crafts"][0] == FN


# -- L16: the login prune keeps the unchanged entry shape ------------------------

def test_guard_login_prune_keeps_id_keyed_entries_and_drops_legacy_ones():
    """[GUARD]"""
    a = _forever()
    keep = {"ts": 1400, "spellId": LIGHT_LEATHER, "profession": "Leatherworking"}
    a.seed_crafts([keep,
                   {"ts": 1401, "profession": "Tailoring", "productId": 4334},
                   {"ts": 1402, "spellId": 3871, "profession": "UNKNOWN"}])
    a.login()
    assert a.crafts() == [keep]


# -- L17: schema bump -------------------------------------------------------------

def test_schema_version_is_bumped_past_65_and_stamped():
    assert SCHEMA_VERSION > 65
    a = _forever()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION


# -- L18: the 0353 report ---------------------------------------------------------

def test_forever_does_not_report_crafts_and_all_absent_names_the_function():
    a = _forever()
    a.set_money(1)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    report = a.unavailable()
    assert report is not None and "crafts" not in report

    b = load_addon(client="all_absent")
    b.deliver("PLAYER_LOGIN")
    assert b.unavailable()["crafts"] == [FN]


# -- L19: a full session ----------------------------------------------------------

def test_full_session_writes_exactly_the_three_craft_entries_in_order():
    a = _forever()
    a.stage_window_open_spell(3104, "Leatherworking")
    a.stage_recipe_profession(LIGHT_LEATHER, "Leatherworking")
    a.stage_recipe_profession(LIGHT_ARMOR_KIT, "Leatherworking")
    a.set_recipe_profession_raw(20577, {"professionName": "Racial - Undead",
                                        "isPrimaryProfession": False})
    session = [(100, 3104), (101, LIGHT_LEATHER), (101, LIGHT_LEATHER),
               (102, LIGHT_ARMOR_KIT), (103, 587), (104, 673), (105, 99999999),
               (106, 20577)]
    for ts, spell in session:
        a.set_time(ts)
        a.craft(spell_id=spell)
    assert a.crafts() == [
        {"ts": 101, "spellId": LIGHT_LEATHER, "profession": "Leatherworking"},
        {"ts": 101, "spellId": LIGHT_LEATHER, "profession": "Leatherworking"},
        {"ts": 102, "spellId": LIGHT_ARMOR_KIT, "profession": "Leatherworking"},
    ]
