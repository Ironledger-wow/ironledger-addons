"""The route and progress along it (#74, this repository's ADR 0010 D1 and D3, with the picker and
step list of Ironledger ADR 0688 kept).

The fixture routes are `support.ROUTES`: Alchemy 1-60 Minor Healing Potion, 60-125 Lesser Healing
Potion (a trainer, skill 50, 1s 50c), 125-150 Elixir of Wisdom (taught by an item), 150-175
Greater Mana Potion (no source recorded, grey from 170); Tailoring 1-25 Bolt of Linen Cloth,
25-50 Brown Linen Robe. A step covers `from <= skill < to`.
"""
from __future__ import annotations

import pytest

from tests.addons.professions.support import (
    ALCHEMY, GUID, ROUTE_MAX, TAILORING, body, boot, click_row, expected_crafts, hovers, py,
    rows, routes_lua, select, set_skills, show, step_crafts, view,
)


def _labels(a):
    return [p["label"] for p in py(a.g.Ironledger_Professions.Professions())]


# ── the picker (D3.1) ──────────────────────────────────────────────────────────────────────
def test_professions_lists_every_route_alphabetically_with_the_skill_from_the_client():
    a = boot(skills={TAILORING: 42})
    got = py(a.g.Ironledger_Professions.Professions())
    assert [p["name"] for p in got] == ["Alchemy", "Tailoring"]
    assert got[0]["skill"] is None          # not trained
    assert got[1]["skill"] == 42
    assert _labels(a) == ["Alchemy", "Tailoring (42)"]


def test_the_skill_is_read_live_by_skill_line_id():
    a = boot(skills={ALCHEMY: 20})
    assert view(a, "Alchemy")["skill"] == 20
    set_skills(a, {ALCHEMY: 61})
    assert view(a, "Alchemy")["skill"] == 61


def test_the_picker_offers_every_profession_and_remembers_the_choice_per_character():
    a = boot(skills={ALCHEMY: 20, TAILORING: 5})
    a.run_slash("/professions")
    b = a.lua.eval("function() return Ironledger_ProfessionsFrame.Picker end")()
    assert b is not None
    a.run_script(b, "OnClick")
    assert a.menu_labels() == ["Alchemy (20)", "Tailoring (5)"]
    a.pick_menu("Tailoring (5)")
    assert "Bolt of Linen Cloth" in body(a, "List")
    assert py(a.g.Ironledger_ProfessionsDB)["chars"][GUID]["profession"] == "Tailoring"
    a.run_slash("/professions")
    a.run_slash("/professions")
    assert "Bolt of Linen Cloth" in body(a, "List")


def test_the_first_opening_shows_the_highest_trained_profession():
    a = boot(skills={ALCHEMY: 20, TAILORING: 30})
    a.run_slash("/professions")
    assert "Bolt of Linen Cloth" in body(a, "List")


# ── the current step (D3.1) ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("skill,current", [
    (1, 0), (59, 0), (60, 1), (124, 1), (125, 2), (174, 3),
])
def test_the_current_step_is_the_one_whose_range_holds_the_skill(skill, current):
    v = view(boot(skills={ALCHEMY: skill}), "Alchemy")
    assert v["current"] == current + 1
    assert [s["current"] is True for s in v["steps"]] == [i == current for i in range(4)]


def test_an_untrained_profession_starts_at_the_first_step():
    v = view(boot(), "Alchemy")
    assert v["trained"] is False and v["skill"] is None
    assert v["current"] == 1 and v["steps"][0]["current"] is True
    assert not any(s["done"] for s in v["steps"])
    assert v["steps"][0]["expected_crafts"] == step_crafts("Alchemy", 0, 1)


@pytest.mark.parametrize("skill", [175, 300])
def test_a_skill_at_or_past_the_routes_end_has_no_current_step(skill):
    v = view(boot(skills={ALCHEMY: skill}), "Alchemy")
    assert v["complete"] is True and v["current"] is None
    assert all(s["done"] for s in v["steps"])
    assert v["shopping"] == []


# ── done, marked, and the skill against 300 (D3.2) ─────────────────────────────────────────
def test_steps_below_the_skill_are_done():
    v = view(boot(skills={ALCHEMY: 130}), "Alchemy")
    assert [s["done"] is True for s in v["steps"]] == [True, True, False, False]
    assert v["route_max"] == ROUTE_MAX


def test_the_window_greys_done_steps_marks_the_current_one_and_reads_skill_over_300():
    a = boot(skills={ALCHEMY: 70})
    a.run_slash("/professions")
    rs = rows(a)
    assert [r["label"] for r in rs] == ["Minor Healing Potion", "Lesser Healing Potion",
                                       "Elixir of Wisdom", "Greater Mana Potion"]
    assert [r["range"] for r in rs] == ["1-60", "60-125", "125-150", "150-175"]
    assert rs[0]["font"] == "GameFontDisable"
    assert [r["now"] for r in rs] == [False, True, False, False]
    # the current step is the one selected when the window opens
    assert [r["selected"] for r in rs] == [False, True, False, False]
    assert "70 / 300" in body(a)
    assert "Alchemy (70)" in body(a)


def test_an_untrained_profession_reads_not_trained_and_zero_over_300():
    a = boot(skills={TAILORING: 5})
    a.run_slash("/professions")
    select(a, "Alchemy")
    assert "Alchemy (not trained)" in body(a) and "0 / 300" in body(a)


def test_a_finished_route_says_so():
    a = boot(skills={ALCHEMY: 200})
    a.run_slash("/professions")
    assert "Route complete" in body(a)


# ── expected crafts (D3.3) ─────────────────────────────────────────────────────────────────
def test_the_arithmetic_held_over_from_the_old_addon():
    """Orange is one craft a point; from yellow, (grey - yellow) / (grey - s) summed and rounded
    up once; a remaining point at grey or past means no number."""
    assert expected_crafts(1, 25, 25, 50) == 24
    assert expected_crafts(1, 60, 45, 65) == 44 + 27
    assert expected_crafts(45, 46, 45, 65) == 1
    assert expected_crafts(150, 175, 150, 170) is None


@pytest.mark.parametrize("skill", [1, 30, 59])
def test_expected_crafts_count_from_the_skill_inside_the_current_step(skill):
    v = view(boot(skills={ALCHEMY: skill}), "Alchemy")
    assert v["steps"][0]["expected_crafts"] == step_crafts("Alchemy", 0, skill)
    # a later step counts from its own start
    assert v["steps"][1]["expected_crafts"] == step_crafts("Alchemy", 1, 60)
    assert v["steps"][2]["expected_crafts"] == step_crafts("Alchemy", 2, 125)


def test_a_step_that_turns_grey_before_its_end_has_no_expected_crafts():
    v = view(boot(skills={ALCHEMY: 1}), "Alchemy")
    assert v["steps"][3]["expected_crafts"] is None


def test_a_spell_without_trivial_levels_has_no_expected_crafts_and_no_colours():
    def bare(d):
        del d["spells"][101]["trivial_low"]
        del d["spells"][101]["trivial_high"]
    v = view(boot(routes_lua(mutate=bare), skills={ALCHEMY: 1}), "Alchemy")
    assert v["steps"][0]["expected_crafts"] is None and v["steps"][0]["colour_ranges"] == []


def test_the_details_show_the_crafts_of_the_selected_step():
    a = boot(skills={ALCHEMY: 30})
    a.run_slash("/professions")
    assert f"Crafts: ~{step_crafts('Alchemy', 0, 30)}" in body(a, "Details")
    click_row(a, 3)
    assert "Crafts: unknown" in body(a, "Details")


# ── colour ranges (D3.3) ───────────────────────────────────────────────────────────────────
def test_colour_ranges_are_runs_of_orange_yellow_green_from_the_skill():
    """Minor Healing Potion: yellow 45, grey 65, so green from (45 + 65) / 2 = 55."""
    v = view(boot(skills={ALCHEMY: 1}), "Alchemy")
    runs = [(r["colour"], r["from"], r["to"]) for r in v["steps"][0]["colour_ranges"]]
    assert runs == [("orange", 1, 45), ("yellow", 46, 55), ("green", 56, 60)]
    late = view(boot(skills={ALCHEMY: 50}), "Alchemy")
    assert [r["colour"] for r in late["steps"][0]["colour_ranges"]] == ["yellow", "green"]
    grey = view(boot(skills={ALCHEMY: 1}), "Alchemy")["steps"][3]["colour_ranges"]
    assert [r["colour"] for r in grey] == ["yellow", "green", "grey"]   # 150-175, grey from 170


def test_the_colour_ranges_hover_their_chance():
    a = boot(skills={ALCHEMY: 1})
    a.run_slash("/professions")
    tips = [ln for ls in hovers(a, "Details") for ln in ls]
    assert "Orange: 100% to 100% chance to skill up" in tips


# ── known, or how it is learned (D3.3) ─────────────────────────────────────────────────────
def test_known_is_read_from_the_spell_book_at_every_compute():
    a = boot(skills={ALCHEMY: 1})
    assert view(a, "Alchemy")["steps"][0]["known"] is False
    a.set_known_spells([101])
    assert view(a, "Alchemy")["steps"][0]["known"] is True
    calls = a.spell_known_calls()
    assert {"spell": 101, "bank": 0} in calls


@pytest.mark.parametrize("index,known,want", [
    (0, [101], "Known"),
    (1, [], "Trainer, skill 50, 1s 50c"),
    (2, [], "Taught by Recipe: Elixir of Wisdom"),
    (3, [], "Source not recorded"),
])
def test_a_step_shows_known_or_how_it_is_learned(index, known, want):
    a = boot(skills={ALCHEMY: 1}, known=known)
    a.run_slash("/professions")
    click_row(a, index)
    assert want in body(a, "Details")


def test_the_trainers_fee_reads_in_gold_silver_and_copper():
    a = boot(skills={TAILORING: 1})
    a.run_slash("/professions")
    select(a, "Tailoring")
    assert "Trainer, skill 1, 1g 50s" in body(a, "Details")


def test_a_source_is_in_the_view_as_data():
    v = view(boot(skills={ALCHEMY: 1}), "Alchemy")
    assert v["steps"][1]["trainer"] == {"skill": 50, "cost": 150}
    assert [t["name"] for t in v["steps"][2]["teachers"]] == ["Recipe: Elixir of Wisdom"]
    assert v["steps"][3]["trainer"] is None and v["steps"][3]["teachers"] == []


# ── alternatives (D1.2) ────────────────────────────────────────────────────────────────────
def test_the_alternatives_hover_lists_up_to_five_by_name():
    a = boot(skills={ALCHEMY: 70})
    a.run_slash("/professions")
    assert "5 alternatives" in body(a, "Details")
    tip = [ls for ls in hovers(a, "Details") if ls[0] == "Alternatives"]
    assert tip == [["Alternatives", "Minor Healing Potion", "Elixir of Lion's Strength",
                    "Weak Troll's Blood Elixir", "Elixir of Minor Defense", "Swiftness Potion"]]


def test_one_alternative_reads_singular():
    a = boot(skills={ALCHEMY: 1})
    a.run_slash("/professions")
    assert "1 alternative" in body(a, "Details") and "1 alternatives" not in body(a, "Details")


# ── a missing or malformed route degrades (D2) ─────────────────────────────────────────────
@pytest.mark.parametrize("src", [
    "Ironledger_ProfessionsRoutes = nil",
    "Ironledger_ProfessionsRoutes = 7",
    "Ironledger_ProfessionsRoutes = { professions = 'x' }",
    "Ironledger_ProfessionsRoutes = { professions = { Alchemy = { steps = 'x' }, "
    "Tailoring = { steps = { { spell_id = 'a' } } }, Cooking = 3 } }",
])
def test_a_missing_or_malformed_route_degrades_to_an_empty_picker(src):
    a = boot(src, skills={ALCHEMY: 20})
    assert py(a.g.Ironledger_Professions.Professions()) == []
    a.run_slash("/professions")
    assert "No routes" in body(a)
    assert rows(a) == []


def test_a_malformed_profession_is_left_out_and_the_others_kept():
    def broken(d):
        d["professions"]["Tailoring"]["steps"] = "x"
    a = boot(routes_lua(mutate=broken), skills={ALCHEMY: 20})
    assert [p["name"] for p in py(a.g.Ironledger_Professions.Professions())] == ["Alchemy"]


def test_a_spell_or_item_missing_from_the_routes_reads_by_number():
    def missing(d):
        del d["spells"][102]
        del d["items"][2447]
    a = boot(routes_lua(mutate=missing), skills={ALCHEMY: 1})
    v = view(a, "Alchemy")
    assert v["steps"][1]["name"] == "Spell 102"
    assert v["steps"][1]["expected_crafts"] is None
    assert v["shopping"][0]["name"] == "Item 2447"
    show(a)
    assert "Spell 102" in body(a, "List")
