"""Host-side specs for ADR 0331 D3's amendment (2026-09-19) -- a learned recipe is kept
only where the client says it belongs to the open profession, and the recipes capture also
fires on TRADE_SKILL_DATA_SOURCE_CHANGED.

RED PHASE (ADR 0089/0139): `snapshotTradeSkillUI()` does not yet filter `known` by
`C_TradeSkillUI.IsRecipeInSkillLine(recipeID, base.professionID)`, and `captureRecipes` is
not yet wired to TRADE_SKILL_DATA_SOURCE_CHANGED. These specs drive the real, unmodified
addon (`addons/Ironledger_Capture/Ironledger_Capture.lua`) through the mock WoW client
(`tests/wow_addon_harness.py`, extended in this same pass with `IsRecipeInSkillLine`/
`IsRecipeInBaseSkillLine` mocks, the recipe-dict `profession_id` field, and the
`C_TradeSkillUI.IsRecipeInSkillLine` togglable-API entry) and assert on the emitted
`["recipes"]` section.

The measured defect (`tests/client_profiles/measurements/
forever_beta_1.60.1.69913_recipe_attribution.json`): on TRADE_SKILL_SHOW the client already
names the NEW profession in `GetBaseProfessionInfo()` while `GetAllRecipeIDs()` still serves
the PREVIOUS profession's list; the correct list arrives with
TRADE_SKILL_DATA_SOURCE_CHANGED, unhandled at authoring time. Every test here runs under
`client="forever"`.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon


def _fishing_base():
    return {
        "professionName": "Fishing", "professionID": 356,
        "skillLevel": 20, "maxSkillLevel": 75, "isPrimaryProfession": False,
    }


def _cooking_base():
    return {
        "professionName": "Cooking", "professionID": 185,
        "skillLevel": 11, "maxSkillLevel": 75, "isPrimaryProfession": False,
    }


def _alchemy_base():
    return {
        "professionName": "Alchemy", "professionID": 171,
        "skillLevel": 40, "maxSkillLevel": 75, "isPrimaryProfession": True,
    }


# ── [RED] a stale list on TRADE_SKILL_SHOW files nothing under the new profession ──────
def test_stale_list_on_show_files_nothing_under_the_new_profession():
    """Fishing is opened and correctly captured. The client then moves to Cooking but
    (the measured defect) `GetAllRecipeIDs()` still serves Fishing's stale list on the very
    next TRADE_SKILL_SHOW. The fixed capture must reject every recipe by id (none is owned
    by 185) and, per the existing empty-capture skip, write nothing for Cooking at all --
    leaving Fishing's own entry untouched.

    Red today: with no id-ownership filter, the stale Fish Bowl recipe is filed under
    Cooking."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui("Fishing", [
        {"recipe_id": 1229745, "name": "Fish Bowl", "learned": True, "profession_id": 356},
    ])
    a.set_base_profession_info(_fishing_base())
    a.trade_skill_show()
    fishing_before = a.recipes()["Fishing"]

    # The client moves to Cooking WITHOUT refreshing the staged recipe list (the measured
    # stale state).
    a.set_base_profession_info(_cooking_base())
    a.set_time(2000)
    a.trade_skill_show()

    recipes = a.recipes()
    assert "Cooking" not in recipes
    assert recipes["Fishing"] == fishing_before


# ── [RED] TRADE_SKILL_DATA_SOURCE_CHANGED captures the open profession's own recipes ───
def test_data_source_changed_captures_the_open_professions_own_recipes():
    """The correct recipe list for the now-open profession arrives with
    TRADE_SKILL_DATA_SOURCE_CHANGED (measured: Cooking's own two learned recipes plus one
    unlearned one, all owned by 185). The fixed capture must be wired to that event and
    write Cooking's `known` set to exactly the two LEARNED ids.

    Red today: `captureRecipes` is not wired to TRADE_SKILL_DATA_SOURCE_CHANGED at all, so
    firing it captures nothing -- `a.recipes()` stays `None`."""
    a = load_addon(client="forever")
    a.set_base_profession_info(_cooking_base())
    a.open_tradeskill_ui("Cooking", [
        {"recipe_id": 2538, "name": "Charred Wolf Meat", "learned": True,
         "profession_id": 185},
        {"recipe_id": 8604, "name": "Herb Baked Egg", "learned": True, "profession_id": 185},
        {"recipe_id": 1263067, "name": "Iron Oven", "learned": False, "profession_id": 185},
    ])

    a.trade_skill_data_source_changed()

    cooking = (a.recipes() or {}).get("Cooking")
    assert cooking is not None
    assert {r["spell"] for r in cooking["known"]} == {2538, 8604}


# ── [RED] a foreign recipe in the list is dropped by id ─────────────────────────────────
def test_a_foreign_recipe_in_the_list_is_dropped_by_id():
    """Alchemy is open; the staged list carries one recipe it actually owns (7183) plus one
    that belongs to a different profession entirely (3275 "Linen Bandage", owned by 129
    First Aid) -- identity is by id, never by which window happened to be open. The fixed
    capture must keep only 7183.

    Red today: with no ownership filter, both recipes are captured."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui("Alchemy", [
        {"recipe_id": 7183, "name": "Elixir of Minor Defense", "learned": True,
         "profession_id": 171},
        {"recipe_id": 3275, "name": "Linen Bandage", "learned": True, "profession_id": 129},
    ])
    a.set_base_profession_info(_alchemy_base())

    a.trade_skill_show()

    alchemy = a.recipes()["Alchemy"]
    assert {r["spell"] for r in alchemy["known"]} == {7183}


# ── [RED] a stale list preserves a previous snapshot of that profession ─────────────────
def test_stale_list_preserves_a_previous_snapshot_of_that_profession():
    """Cooking is captured correctly first -- via the ALREADY-wired TRADE_SKILL_LIST_UPDATE
    event, with a list that is already exactly Cooking's own, so this precondition needs
    neither the DATA_SOURCE_CHANGED wiring nor the id filter under test (isolating the
    stale-overwrite defect below). The client then lands back in the stale state (base still
    Cooking, but the staged list is Fishing's, mismatched ownership) and TRADE_SKILL_SHOW
    fires again. The fixed capture must reject the stale Fish Bowl by id, leave `known`
    empty, and (per the existing empty-capture skip) leave Cooking's previous snapshot
    exactly as it was.

    Red today: the stale list overwrites Cooking's real snapshot with the foreign one."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui("Cooking", [
        {"recipe_id": 2538, "name": "Charred Wolf Meat", "learned": True,
         "profession_id": 185},
        {"recipe_id": 8604, "name": "Herb Baked Egg", "learned": True, "profession_id": 185},
    ])
    a.set_base_profession_info(_cooking_base())
    a.fire("TRADE_SKILL_LIST_UPDATE")
    cooking_before = a.recipes()["Cooking"]
    assert {r["spell"] for r in cooking_before["known"]} == {2538, 8604}

    a.open_tradeskill_ui("Fishing", [
        {"recipe_id": 1229745, "name": "Fish Bowl", "learned": True, "profession_id": 356},
    ])
    a.set_time(2000)
    a.trade_skill_show()

    cooking = a.recipes()["Cooking"]
    assert {r["spell"] for r in cooking["known"]} == {2538, 8604}


# ── [GUARD] IsRecipeInBaseSkillLine is never consulted ──────────────────────────────────
def test_is_recipe_in_base_skill_line_is_never_consulted():
    """[GUARD] The amendment measured `IsRecipeInBaseSkillLine` false for every recipe and
    states plainly it is "not used". A spy on the mock proves the capture never even calls
    it while still correctly capturing the recipe it owns -- true today (nothing calls it at
    all yet) and must stay true once the amendment lands (which must reach for
    `IsRecipeInSkillLine`, never this one)."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui("Alchemy", [
        {"recipe_id": 7183, "name": "Elixir of Minor Defense", "learned": True,
         "profession_id": 171},
    ])
    a.set_base_profession_info(_alchemy_base())

    a.trade_skill_show()

    assert a.is_recipe_in_base_skill_line_call_count() == 0
    assert a.recipes()["Alchemy"]["known"][0]["spell"] == 7183
