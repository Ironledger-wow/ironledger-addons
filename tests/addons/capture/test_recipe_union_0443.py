"""Host-side specs for ADR 0443 -- a profession keeps every recipe it has shown.

RED PHASE (ADR 0089/0139): Ironledger_Capture's `captureRecipes` substitutes each read for the
stored `(character, profession)` list, never checks whether the window is the character's
own, stamps no `professionID`, and nothing clears a section whose profession left the skill
snapshot. These specs drive the real, unmodified addon through the mock WoW client
(`tests/wow_addon_harness.py`, extended in this same pass with the three window-kind
accessors, `set_trade_skill_window_kind` and `seed_recipe_section`) on the Forever client and
assert on the emitted `["recipes"]` map.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay
green once the feature lands.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

ALCHEMY, TAILORING, COOKING, FISHING = 171, 197, 185, 356


def _base(name, pid):
    return {"professionName": name, "professionID": pid, "skillLevel": 10,
            "maxSkillLevel": 75, "isPrimaryProfession": True}


def _rec(rid, name, **kw):
    return {"recipe_id": rid, "name": name, "learned": kw.pop("learned", True), **kw}


def _entry(spell, name, item=0):
    return {"spell": spell, "item": item, "name": name}


def _read(a, profession, pid, recipes, *, t=None, event="TRADE_SKILL_SHOW"):
    """One window read: stage the base profession + recipe list, then fire `event`."""
    if t is not None:
        a.set_time(t)
    a.set_base_profession_info(_base(profession, pid))
    a.open_tradeskill_ui(profession, recipes)
    a.fire(event)


def _names(section):
    return sorted(e["name"] for e in section["known"])


def _spells(section):
    return {e["name"]: e["spell"] for e in section["known"]}


ABC = [_rec(1, "A"), _rec(2, "B"), _rec(3, "C")]


# ── D1: a window that is not the character's own writes nothing ────────────────────────
def test_own_window_with_all_three_accessors_false_writes():
    """GUARD: with linked/guild/NPC all false the read lands as today."""
    a = load_addon(client="forever")
    a.set_trade_skill_window_kind(linked=False, guild=False, npc=False)
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert _names(a.recipes()["Alchemy"]) == ["A", "B", "C"]


@pytest.mark.parametrize("kind", ["linked", "guild", "npc"])
def test_foreign_window_writes_no_section(kind):
    a = load_addon(client="forever")
    a.set_trade_skill_window_kind(**{kind: True})
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert not a.recipes() or "Alchemy" not in a.recipes()


def test_foreign_window_blocks_every_trigger():
    a = load_addon(client="forever")
    a.set_trade_skill_window_kind(guild=True)
    a.set_base_profession_info(_base("Alchemy", ALCHEMY))
    a.open_tradeskill_ui("Alchemy", ABC)
    for ev in ("TRADE_SKILL_SHOW", "TRADE_SKILL_LIST_UPDATE",
               "TRADE_SKILL_DATA_SOURCE_CHANGED"):
        a.set_time(1000)
        a.fire(ev)
    assert not a.recipes() or "Alchemy" not in a.recipes()


def test_foreign_window_leaves_an_existing_section_untouched():
    a = load_addon(client="forever")
    a.seed_recipe_section("Alchemy", 500, [_entry(9, "Old")], profession_id=ALCHEMY)
    before = a.recipes()["Alchemy"]
    a.set_trade_skill_window_kind(linked=True)
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert a.recipes()["Alchemy"] == before


def test_foreign_then_own_window_same_profession_only_own_lands():
    a = load_addon(client="forever")
    a.set_trade_skill_window_kind(guild=True)
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "Foreign")], t=1000)
    a.set_trade_skill_window_kind(guild=False)
    _read(a, "Alchemy", ALCHEMY, [_rec(2, "Own")], t=2000)
    assert _names(a.recipes()["Alchemy"]) == ["Own"]


def test_only_first_return_of_window_kind_accessor_is_read():
    a = load_addon(client="forever")
    a.set_trade_skill_window_kind(linked=(False, "Someone"))
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert _names(a.recipes()["Alchemy"]) == ["A", "B", "C"]

    b = load_addon(client="forever")
    b.set_trade_skill_window_kind(linked=(True, None))
    _read(b, "Alchemy", ALCHEMY, ABC, t=1000)
    assert not b.recipes() or "Alchemy" not in b.recipes()


@pytest.mark.parametrize("accessor", ["IsTradeSkillLinked", "IsTradeSkillGuild", "IsNPCCrafting"])
def test_absent_foreign_accessor_counts_as_own_window(accessor):
    """GUARD: an absent accessor is never called and never blocks."""
    a = load_addon(client="forever")
    a.drop_api("C_TradeSkillUI." + accessor)
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert _names(a.recipes()["Alchemy"]) == ["A", "B", "C"]


def test_all_three_accessors_absent_counts_as_own_window():
    """GUARD."""
    a = load_addon(client="forever")
    for acc in ("IsTradeSkillLinked", "IsTradeSkillGuild", "IsNPCCrafting"):
        a.drop_api("C_TradeSkillUI." + acc)
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert _names(a.recipes()["Alchemy"]) == ["A", "B", "C"]


def test_one_accessor_true_while_others_absent_still_blocks():
    a = load_addon(client="forever")
    a.drop_api("C_TradeSkillUI.IsTradeSkillLinked")
    a.drop_api("C_TradeSkillUI.IsNPCCrafting")
    a.set_trade_skill_window_kind(guild=True)
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert not a.recipes() or "Alchemy" not in a.recipes()


# ── D2: a section carries its profession's id ──────────────────────────────────────────
def test_read_stamps_the_base_professions_id_on_the_section():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    assert a.recipes()["Alchemy"]["professionID"] == 171


@pytest.mark.parametrize("variant", ["key_missing", "zero"])
def test_read_with_no_base_profession_id_stores_no_professionID(variant):
    """GUARD (passes today: nothing stamps an id yet). An id of 0 counts as none."""
    a = load_addon(client="forever")
    a.set_time(1000)
    base = _base("Alchemy", 0)
    if variant == "key_missing":
        del base["professionID"]
    a.set_base_profession_info(base)
    a.open_tradeskill_ui("Alchemy", ABC)
    a.trade_skill_show()
    section = (a.recipes() or {}).get("Alchemy")
    assert section is not None
    assert "professionID" not in section


def test_a_pre_v112_section_gets_its_profession_id_stamped_by_the_next_read():
    a = load_addon(client="forever")
    a.seed_recipe_section("Alchemy", 500, [_entry(9, "Old")])
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "A")], t=1000)
    section = a.recipes()["Alchemy"]
    assert section["professionID"] == 171
    assert _names(section) == ["A", "Old"]


# ── D3: a read is merged, never substituted ────────────────────────────────────────────
def test_filtered_read_keeps_recipes_absent_from_the_read():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "A")], t=2000)
    section = a.recipes()["Alchemy"]
    assert _names(section) == ["A", "B", "C"]
    assert section["ts"] == 2000


def test_a_filtered_read_that_carries_a_newly_learned_recipe_adds_it():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "A"), _rec(4, "D")], t=2000)
    assert _names(a.recipes()["Alchemy"]) == ["A", "B", "C", "D"]


def test_merge_replaces_stored_entry_of_same_name_with_the_reads_fields():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, [_rec(7183, "Elixir")], t=1000)
    _read(a, "Alchemy", ALCHEMY, [_rec(9999, "Elixir")], t=2000)
    known = a.recipes()["Alchemy"]["known"]
    assert len(known) == 1
    assert known[0]["spell"] == 9999


def test_duplicate_names_in_one_read_collapse_to_last_entry():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, [_rec(10, "Dup"), _rec(20, "Dup")], t=1000)
    known = a.recipes()["Alchemy"]["known"]
    assert len(known) == 1
    assert known[0]["spell"] == 20


def test_nameless_read_entry_is_dropped_by_the_merge():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "A"), _rec(2, ""), _rec(3, "C")], t=1000)
    assert _names(a.recipes()["Alchemy"]) == ["A", "C"]


def test_merge_is_idempotent_over_repeated_identical_reads():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    first = _names(a.recipes()["Alchemy"])
    _read(a, "Alchemy", ALCHEMY, ABC, t=2000)
    _read(a, "Alchemy", ALCHEMY, ABC, t=3000)
    section = a.recipes()["Alchemy"]
    assert _names(section) == first == ["A", "B", "C"]
    assert len(section["known"]) == 3


def test_successive_events_accumulate_the_union():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "A")], t=1000, event="TRADE_SKILL_SHOW")
    _read(a, "Alchemy", ALCHEMY, [_rec(2, "B")], t=1001, event="TRADE_SKILL_LIST_UPDATE")
    _read(a, "Alchemy", ALCHEMY, [_rec(3, "C")], t=1002,
          event="TRADE_SKILL_DATA_SOURCE_CHANGED")
    assert _names(a.recipes()["Alchemy"]) == ["A", "B", "C"]


def test_empty_read_writes_nothing_and_keeps_the_stored_section():
    """GUARD (0038): an empty read leaves the stored section, ts included, alone."""
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, ABC, t=1000)
    before = a.recipes()["Alchemy"]
    _read(a, "Alchemy", ALCHEMY, [], t=2000)
    assert a.recipes()["Alchemy"] == before


def test_stale_list_race_guard_still_filters_before_merge():
    a = load_addon(client="forever")
    a.seed_recipe_section("Cooking", 500, [_entry(8604, "Herb Baked Egg")],
                          profession_id=COOKING)
    _read(a, "Cooking", COOKING, [
        _rec(2538, "Charred Wolf Meat", profession_id=COOKING),
        _rec(1229745, "Fish Bowl", profession_id=FISHING),
    ], t=1000)
    assert _names(a.recipes()["Cooking"]) == ["Charred Wolf Meat", "Herb Baked Egg"]


def test_unlearned_recipes_never_enter_the_union():
    a = load_addon(client="forever")
    _read(a, "Alchemy", ALCHEMY, [_rec(1, "A"), _rec(2, "B", learned=False)], t=1000)
    _read(a, "Alchemy", ALCHEMY, [_rec(3, "C", learned=False)], t=2000)
    assert _names(a.recipes()["Alchemy"]) == ["A"]


def test_merge_touches_only_the_open_profession():
    a = load_addon(client="forever")
    a.seed_recipe_section("Alchemy", 500, [_entry(9, "Old")], profession_id=ALCHEMY)
    alchemy = a.recipes()["Alchemy"]
    _read(a, "Tailoring", TAILORING, [_rec(1, "A")], t=1000)
    _read(a, "Tailoring", TAILORING, [_rec(2, "B")], t=2000)
    assert a.recipes()["Alchemy"] == alchemy
    assert _names(a.recipes()["Tailoring"]) == ["A", "B"]


# ── D4: a dropped profession clears its section ────────────────────────────────────────
def _skill(a, sid, name, rank=10, category=11):
    a.set_modern_skill_line(sid, name, rank=rank, max_rank=75, category_id=category)


def _seed_two(a):
    a.seed_recipe_section("Alchemy", 500, [_entry(1, "A"), _entry(2, "B")],
                          profession_id=ALCHEMY)
    a.seed_recipe_section("Tailoring", 500, [_entry(3, "T")], profession_id=TAILORING)


def test_dropped_profession_section_is_cleared_when_skill_snapshot_lacks_it():
    a = load_addon(client="forever")
    _seed_two(a)
    tailoring = a.recipes()["Tailoring"]
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.skill_lines_changed()
    alchemy = a.recipes()["Alchemy"]
    assert alchemy["known"] == []
    assert alchemy["ts"] == 5000
    assert alchemy["professionID"] == ALCHEMY
    assert a.recipes()["Tailoring"] == tailoring


def test_dropped_profession_is_cleared_at_login_too():
    a = load_addon(client="forever")
    _seed_two(a)
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.login()
    assert a.recipes()["Alchemy"]["known"] == []
    assert a.recipes()["Alchemy"]["ts"] == 5000


def test_profession_still_in_snapshot_is_not_cleared():
    a = load_addon(client="forever")
    _seed_two(a)
    before = a.recipes()["Alchemy"]
    _skill(a, ALCHEMY, "Alchemy")
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.skill_lines_changed()
    assert a.recipes()["Alchemy"] == before


@pytest.mark.parametrize("row_name,row_id,cleared", [
    ("Alchemy", 999, True),
    ("Alkemie", ALCHEMY, False),
])
def test_id_match_not_name_match(row_name, row_id, cleared):
    a = load_addon(client="forever")
    a.seed_recipe_section("Alchemy", 500, [_entry(1, "A")], profession_id=ALCHEMY)
    _skill(a, row_id, row_name)
    a.set_time(5000)
    a.skill_lines_changed()
    known = a.recipes()["Alchemy"]["known"]
    assert (known == []) is cleared


def test_section_without_professionID_is_never_cleared():
    """GUARD."""
    a = load_addon(client="forever")
    a.seed_recipe_section("Alchemy", 500, [_entry(1, "A")])
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.skill_lines_changed()
    assert _names(a.recipes()["Alchemy"]) == ["A"]
    assert a.recipes()["Alchemy"]["ts"] == 500


def test_empty_skill_snapshot_clears_nothing():
    """GUARD."""
    a = load_addon(client="forever")
    _seed_two(a)
    before = a.recipes()
    a.clear_modern_skills()
    a.set_time(5000)
    a.skill_lines_changed()
    assert a.recipes() == before


def test_snapshot_holding_only_weapon_skills_clears_nothing():
    """GUARD."""
    a = load_addon(client="forever")
    _seed_two(a)
    before = a.recipes()
    _skill(a, 1180, "Daggers", category=6)
    a.set_time(5000)
    a.skill_lines_changed()
    assert a.recipes() == before


def test_a_cleared_section_keeps_its_ts_across_repeated_skill_captures():
    a = load_addon(client="forever")
    _seed_two(a)
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.skill_lines_changed()
    a.set_time(6000)
    a.skill_lines_changed()
    alchemy = a.recipes()["Alchemy"]
    assert alchemy["known"] == []
    assert alchemy["ts"] == 5000


def test_relearned_profession_merges_into_the_cleared_list_fresh():
    a = load_addon(client="forever")
    _seed_two(a)
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.skill_lines_changed()
    _read(a, "Alchemy", ALCHEMY, [_rec(8, "Fresh")], t=6000)
    section = a.recipes()["Alchemy"]
    assert _names(section) == ["Fresh"]
    assert section["professionID"] == ALCHEMY


def test_skill_capture_never_touches_other_characters_recipes():
    """GUARD."""
    a = load_addon(client="forever")
    a.seed_recipe_section("Alchemy", 500, [_entry(1, "A")], profession_id=ALCHEMY, name="Alt")
    before = a.recipes(name="Alt")
    _skill(a, TAILORING, "Tailoring")
    a.set_time(5000)
    a.skill_lines_changed()
    assert a.recipes(name="Alt") == before


# ── D6 ─────────────────────────────────────────────────────────────────────────────────
def test_schema_version_is_112():
    a = load_addon(client="forever")
    a.login()
    assert SCHEMA_VERSION >= 112
    assert int(a.g.Ironledger_CaptureDB["v"]) == SCHEMA_VERSION
