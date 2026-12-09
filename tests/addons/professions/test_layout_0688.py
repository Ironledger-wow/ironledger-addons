"""ADR 0688 -- the route window is laid out as the client's crafting window (red phase).

World W (`tests/ironledger_professions_lua.py::W_DATA`), Alchemy at skill 20, as the 0639 window spec
derives it by hand: two steps, 1002 Uncommon Elixir (20-30, orange, ~10 crafts, Peacebloom x10 and
Empty Vial x10, vendor-taught, 1 alternative, disenchantable) and 1003 Plain Draught (30-60,
~30 crafts, Empty Vial x30, trainer fee unknown). Bob holds 4 Peacebloom and Amy 3, so the shopping
list's Have for Peacebloom is 7 against a need of 10, and 0 Empty Vial against 10.

The window (ADR 0688, plan rulings R1-R11): a `PortraitFrameTemplate` frame with three named
panes. `Ironledger_ProfessionsFrame.List` holds the `Done to N` line and the pooled step rows
(`List.rows`, each a Button with `.icon` `.label` `.range` `.selected` `.hover`);
`Ironledger_ProfessionsFrame.Details` holds the selected step's card and its pooled reagent slots
(`Details.slots`, each with `.icon` `.count` `.name`); `Ironledger_ProfessionsFrame.Shopping` is the
scrolling pane (its scroll child `Shopping.Content`) holding the route's shopping list and crafts.
Selection is observed through the rows' `.selected` texture and the details; there is no new
public function on `Ironledger_Professions`. The readers are in `tests/ironledger_professions_lua.py`
(`rows`, `slots`, `pane_texts`, `click_row`, ...).

Every expected value is derived by hand from the ADR and the plan; difficulty colours are read
from the compute plan's first colour range, never from thresholds.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import re

import pytest

from tests.ironledger_market_mock import drain_timers
from tests.ironledger_professions_lua import (
    ALCHEMY, BLACKSMITHING, NO_ROUTES, OTHER_PRODUCT, STAR, STAR_HOVER, TAILORING, VENDOR_MARK,
    _r, all_rows, bar_info, boot_route, client_colour, click_row, compute, compute_calls,
    crafts_rows, details_icon, first_colour, frame, hide, hover_row, hover_with, hovers, joined,
    kinds, label_rgb, pane_cells, pane_info, pane_plain, pane_texts, picker_info, plain, portrait,
    py, route_data_snapshot, route_text, row_names, rows, selected_indexes, set_skills,
    shopping_row_marks, shopping_rows, show, slots, spy_compute, stage_scan, text_info, texts,
)
from tests.addons.professions.test_window_0639 import (
    FORMULA, PEACEBLOOM, VIAL_AH, VIAL_BELOW, VIAL_VENDOR_ONLY, VIAL_VENDOR_ROW, _any_depth_boot,
    _fill, _no_alternative, opened, world,
)
from tests.ironledger_professions_lua import coin, lua_string_literals, route_lua_sources
from tests.addons.professions.test_window_0639 import AL20, SCAN, T

AL1 = {ALCHEMY: ("Alchemy", 1)}
ICONS = {2000: "icon-2000", 3000: "icon-3000", 4000: "icon-4000", 6001: "icon-6001",
         6002: "icon-6002", 6003: "icon-6003"}
SKILL_ATLAS = {"orange": "Professions-Icon-Skill-High", "yellow": "Professions-Icon-Skill-Medium",
               "green": "Professions-Icon-Skill-Low", "grey": None}
DIFFICULTY = {"orange": "DIFFICULT_DIFFICULTY_COLOR", "yellow": "FAIR_DIFFICULTY_COLOR",
              "green": "EASY_DIFFICULTY_COLOR", "grey": "TRIVIAL_DIFFICULTY_COLOR"}
GAP_SENTENCE_15 = "No guide recipe skills up from 15 to 30."


def staged(**kw):
    """World W with the item icons staged (before the window is first drawn), window shown."""
    a = world(**kw)
    for item_id, icon in ICONS.items():
        a.set_item_meta(item_id, icon=icon)
    show(a)
    return a


def _gap(d):
    """W without 1002 and 1006: the range 20-30 is a gap (a gap from 15 at skill 15)."""
    d["routes"]["Alchemy"]["candidates"] = [c for c in d["routes"]["Alchemy"]["candidates"]
                                            if c["spell_id"] in (1001, 1003)]


def _alias(d):
    """1001 (1-15), then a gap 15-30, then a recipe whose spell id is 15 (30-60): a gap whose start
    skill equals another step's spell id."""
    r = d["routes"]["Alchemy"]
    d["spells"][15] = {"name": "Fifteen Draught", "product_id": 6003, "product_qty": 1,
                       "trivial_low": 100, "trivial_high": 130, "reagents": _r((3000, 1)),
                       "teachers": {}}
    r["candidates"] = [{"spell_id": 1001, "from": 1, "to": 15, "main_rank": 1},
                       {"spell_id": 15, "from": 30, "to": 60, "main_rank": 2}]
    r["main_spells"] = {1001: True, 15: True}


def _many_steps(d):
    """Thirty recipes of two skill points each over 1-60."""
    r = d["routes"]["Alchemy"]
    cands, main = [], {}
    for k in range(30):
        sid = 3100 + k
        d["spells"][sid] = {"name": f"Step {k:02d}", "product_id": 6001, "product_qty": 1,
                            "trivial_low": 100, "trivial_high": 130, "reagents": _r((2000, 1)),
                            "teachers": {}}
        cands.append({"spell_id": sid, "from": 2 * k + 1, "to": min(2 * k + 3, 60),
                      "main_rank": k + 1})
        main[sid] = True
    r["candidates"], r["main_spells"] = cands, main


def has_point(info, point, x, y, rel="frame"):
    """True when `info` (a pane, picker, bar, ...) is anchored at `point` (x, y) to `rel` (the
    window frame unless told); `rel=None` accepts any anchor frame."""
    return any(p["point"] == point and (rel is None or p["rel"] == rel) and p["x"] == x
               and p["y"] == y for p in info["points"])


def details_name(a):
    """The recipe name drawn in the Details pane: the one `GameFontHighlightMed2` text."""
    got = [c for c in pane_cells(a, "Details") if c["font"] == "GameFontHighlightMed2"]
    assert len(got) == 1, [c["text"] for c in pane_cells(a, "Details")]
    return got[0]


# ═════════════════════════════ the left pane: the step list (D2) ═══════════════════════════
def test_the_list_holds_a_done_line_then_one_row_per_step_in_route_order():
    """[RED] D2: at skill 20 the List pane reads `Done to 20` (muted, not a row) then a row per
    step, in route order, each with its `from-to` range."""
    a = opened()
    assert row_names(a) == ["Uncommon Elixir", "Plain Draught"]
    assert [r["range"] for r in rows(a)] == ["20-30", "30-60"]
    done = [c for c in pane_cells(a, "List") if plain(c["text"]) == "Done to 20"]
    assert len(done) == 1 and done[0]["font"] == "GameFontDisable"
    assert not any(r["name"].startswith("Done to") for r in all_rows(a))


def test_a_row_is_a_twenty_high_button_with_an_unwrapped_label_and_a_muted_right_range():
    """[RED] D2/R7: 20 high, a Button with an OnClick, label in `GameFontHighlight_NoShadow` with
    word wrap off, range in `GameFontDisable` right-aligned."""
    a = opened()
    for r in rows(a):
        assert r["kind"] == "Button" and r["has_click"]
        assert r["height"] == 20
        assert r["label_font"] == "GameFontHighlight_NoShadow"
        assert r["label_wrap_set"] is True and r["label_wrap"] is False
        assert r["range_font"] == "GameFontDisable" and r["range_justify"] == "RIGHT"


@pytest.mark.parametrize("skills,present", [(AL20, True), (AL1, False),
                                            ({}, False)], ids=["above-start", "at-start", "untrained"])
def test_the_done_line_appears_only_when_the_skill_is_above_the_route_start(skills, present):
    """[RED] D2: `Done to N` is the List's first line only when the skill is above the start; it
    is never one of the clickable rows."""
    a = opened(skills=skills)
    done = [t for t in pane_texts(a, "List") if t.startswith("Done to")]
    assert bool(done) is present
    assert not any(r["name"].startswith("Done to") for r in all_rows(a))


def test_a_complete_route_lists_only_done_and_shows_nothing_else():
    """[RED] R4/D5: skill at the route end: the List holds only `Done to 60`; the details pane is
    empty, no slots, no shopping and no crafts; the bar reads 60 / 60; no step is selected."""
    a = opened(skills={ALCHEMY: ("Alchemy", 60)})
    assert pane_texts(a, "List") == ["Done to 60"]
    assert rows(a) == [] and selected_indexes(a) == []
    assert pane_texts(a, "Details") == [] and slots(a) == []
    assert pane_texts(a, "Shopping") == [] and crafts_rows(a) == []
    assert bar_info(a)["text"] == "60 / 60"


@pytest.mark.parametrize("data", [None, OTHER_PRODUCT], ids=["no-file", "other-product"])
def test_no_routes_hides_the_picker_and_portrait_and_details_read_the_sentence(data):
    """[RED] D6/R11: no route for this client: the picker, the skill bar and the portrait are
    hidden, the list has no rows, Details reads only the no-routes sentence, Shopping is empty."""
    a = boot_route(route_data=data)
    show(a)
    p = picker_info(a)
    assert p is not None and p["shown"] is False
    assert rows(a) == [] and selected_indexes(a) == []
    assert pane_texts(a, "Details") == [NO_ROUTES]
    assert pane_texts(a, "Shopping") == []
    assert portrait(a)["shown"] is False
    assert not bar_info(a)["shown"]


def test_a_gap_row_reads_no_recipe_muted_with_its_range_and_no_icon():
    """[RED] D2/R7: a gap step is a `No recipe` row in the muted font, its range beside it, no
    skill-up icon, no star; it is still a clickable row."""
    a = opened(route_data=route_text(_gap), skills={ALCHEMY: ("Alchemy", 15)})
    first = rows(a)[0]
    assert first["name"] == "No recipe" and first["range"] == "15-30"
    assert first["label_font"] == "GameFontDisable" and first["range_font"] == "GameFontDisable"
    assert first["icon_atlas"] is None and STAR not in first["label"] and first["has_click"]
    assert [r["name"] for r in rows(a)][1] == "Plain Draught"


def test_a_gap_fill_row_is_its_name_a_space_then_the_star():
    """[RED] R7: a catalog fill row's label is the recipe name, a space, then the gold star; no
    other row wears it."""
    a = opened(route_data=route_text(_fill))
    fills = [r for r in rows(a) if STAR in r["label"]]
    assert len(fills) == 1
    assert fills[0]["label"] == "Filler Draught " + STAR
    assert sum(STAR in r["label"] for r in rows(a)) == 1


def test_every_step_gets_a_row_however_many_there_are():
    """[RED] D2: thirty steps are thirty rows, in order, none dropped, the last one clickable (the
    list scrolls; it never truncates)."""
    a = opened(route_data=route_text(_many_steps), skills=AL1)
    assert row_names(a) == [f"Step {k:02d}" for k in range(30)]
    click_row(a, 29)
    assert selected_indexes(a) == [29]


def force_first_colour(a, colour):
    """Make the plan's first colour range of the first step read `colour`. A recipe is only a step
    while its start is below the green threshold, so the planner itself never starts a step green or
    grey; the window must still dress such a first range (R7), so the plan is doctored at the one
    seam the window reads it through (`Ironledger_Professions.ComputeView`, as `spy_compute` wraps it)."""
    a.lua.execute(f"""
        local orig = Ironledger_Professions.ComputeView
        Ironledger_Professions.ComputeView = function(...)
            local v = orig(...)
            local s = v and v.steps and v.steps[1]
            if s and s.colour_ranges and s.colour_ranges[1] then
                s.colour_ranges[1].colour = "{colour}"
            end
            return v
        end""")


@pytest.mark.parametrize("colour,skill,low,high,forced", [
    ("orange", 20, 45, 60, False), ("yellow", 25, 25, 40, False),
    ("green", 20, 45, 60, True), ("grey", 20, 45, 60, True)])
def test_a_rows_icon_and_label_colour_follow_the_first_colour_range(colour, skill, low, high, forced):
    """[RED] D2/R7: orange `Professions-Icon-Skill-High` + DIFFICULT, yellow `-Medium` + FAIR,
    green `-Low` + EASY, grey no icon + TRIVIAL; the colour is the plan's first colour range."""
    def tune(d):
        d["spells"][1002]["trivial_low"], d["spells"][1002]["trivial_high"] = low, high
    a = world(route_data=route_text(tune), skills={ALCHEMY: ("Alchemy", skill)})
    if forced:
        force_first_colour(a, colour)
    show(a)
    assert first_colour(a) == colour, "the scenario must start in the colour under test"
    row = rows(a)[0]
    assert row["icon_atlas"] == SKILL_ATLAS[colour]
    assert label_rgb(row) == client_colour(a, DIFFICULTY[colour])


def test_the_icon_and_label_use_the_first_range_when_the_step_changes_colour_midway():
    """[RED] R7: orange then yellow within one step: the row wears the orange icon and colour; the
    details' mark line lists both ranges."""
    def tune(d):
        d["spells"][1002]["trivial_low"], d["spells"][1002]["trivial_high"] = 25, 40
    a = opened(route_data=route_text(tune))
    ranges = compute(a, "Alchemy")["steps"][0]["colour_ranges"]
    assert [r["colour"] for r in ranges[:2]] == ["orange", "yellow"]
    row = rows(a)[0]
    assert row["icon_atlas"] == "Professions-Icon-Skill-High"
    assert label_rgb(row) == client_colour(a, "DIFFICULT_DIFFICULTY_COLOR")
    body = pane_plain(a, "Details")
    for r in ranges:
        assert f"{r['from']}-{r['to']}" in body


def test_row_and_slot_names_escape_their_pipes():
    """[RED] D7: a hostile recipe or item name draws its pipes as `||` in the list row, the
    details name and the reagent slot."""
    def hostile(d):
        d["items"][2000]["name"] = "Pea|cffff0000bloom|r"
        d["spells"][1002]["name"] = "Elixir|nof"
    a = opened(route_data=route_text(hostile))
    assert "Elixir||nof" in rows(a)[0]["label"]
    assert any("Elixir||nof" in t for t in pane_texts(a, "Details"))
    assert any("Pea||cffff0000bloom||r" in (s["name"] or "") for s in slots(a))


# ═════════════════════════════ selection (D3, R1-R3) ═════════════════════════════
def test_the_first_step_is_selected_when_the_window_opens():
    """[RED] D3: the first row wears `Professions_Recipe_Active` and no other does; the details
    show its recipe."""
    a = opened()
    assert selected_indexes(a) == [0]
    for r in rows(a):
        if r["is_selected"]:
            assert r["selected"]["atlas"] == "Professions_Recipe_Active"
    assert plain(details_name(a)["text"]) == "Uncommon Elixir"


def test_clicking_a_row_selects_it_and_fills_the_details_pane_only():
    """[RED] D2/D4: clicking row 2 moves the Active texture, swaps the details to Plain Draught
    (~30 crafts, trainer fee unknown, Empty Vial x30), and leaves the Shopping pane exactly as it
    was."""
    a = opened()
    before = (shopping_rows(a), crafts_rows(a), pane_texts(a, "Shopping"))
    click_row(a, 1)
    assert selected_indexes(a) == [1]
    assert plain(details_name(a)["text"]) == "Plain Draught"
    body = pane_plain(a, "Details")
    assert "Crafts: ~30" in body and f"Total: {coin(1350)}" in body
    assert "Trainer: fee unknown" in body and "Crafts: ~10" not in body
    assert [s["name_plain"] for s in slots(a)] == ["Empty Vial"]
    assert (shopping_rows(a), crafts_rows(a), pane_texts(a, "Shopping")) == before


def test_a_click_re_draws_from_the_plan_already_computed():
    """[RED] R3: a click never calls ComputeView."""
    a = opened()
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    click_row(a, 1)
    click_row(a, 0)
    click_row(a, 1)
    assert compute_calls(a) == base


def test_clicking_the_selected_row_again_changes_nothing_and_stacks_nothing():
    """[RED] R3: an idempotent click: same rows, same slots, same details texts."""
    a = opened()
    click_row(a, 0)
    before = (len(rows(a)), [s["name_plain"] for s in slots(a)], pane_texts(a, "Details"))
    click_row(a, 0)
    click_row(a, 0)
    assert selected_indexes(a) == [0]
    assert (len(rows(a)), [s["name_plain"] for s in slots(a)], pane_texts(a, "Details")) == before
    assert len(before[1]) == 2


def test_switching_back_and_forth_leaves_no_stale_slots_or_details():
    """[RED] D4: step 2 has one reagent and step 1 two; the pooled slots follow each click."""
    a = opened()
    click_row(a, 1)
    assert [s["name_plain"] for s in slots(a)] == ["Empty Vial"]
    assert "Peacebloom" not in pane_plain(a, "Details")
    click_row(a, 0)
    assert [s["name_plain"] for s in slots(a)] == ["Peacebloom", "Empty Vial"]
    click_row(a, 1)
    assert [s["name_plain"] for s in slots(a)] == ["Empty Vial"]
    assert "Peacebloom" not in pane_plain(a, "Details")


def test_only_the_selected_steps_card_is_in_the_details():
    """[RED] Context/D4: one step's details at a time. Step 1's card is `Crafts: ~10`; step 2's
    only after its click."""
    a = opened()
    body = pane_plain(a, "Details")
    assert "Crafts: ~10" in body and "Crafts: ~30" not in body
    click_row(a, 1)
    body = pane_plain(a, "Details")
    assert "Crafts: ~30" in body and "Crafts: ~10" not in body


def test_hover_draws_the_hover_texture_at_half_alpha_and_leaving_hides_it():
    """[RED] D2: a hovered row shows `Professions_Recipe_Hover` at alpha 0.5, hidden on leave; the
    selected row keeps its Active texture throughout; it starts hidden."""
    a = opened()
    assert not any(r["is_hovered"] for r in rows(a))
    hover_row(a, 1, True)
    second = rows(a)[1]
    assert second["is_hovered"] and second["hover"]["atlas"] == "Professions_Recipe_Hover"
    assert second["hover"]["alpha"] == 0.5
    assert not rows(a)[0]["is_hovered"]
    hover_row(a, 0, True)
    assert rows(a)[0]["is_selected"] and rows(a)[0]["is_hovered"]
    hover_row(a, 1, False)
    assert not rows(a)[1]["is_hovered"]
    assert rows(a)[0]["is_selected"]


@pytest.mark.parametrize("trigger", ["scan", "bag", "learned"])
def test_a_scan_a_bag_change_or_a_learned_recipe_keeps_the_selected_step(trigger):
    """[RED] R1: a redraw while shown keeps the selected step by identity, with one compute."""
    a = opened()
    click_row(a, 1)
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    if trigger == "scan":
        stage_scan(a, SCAN + [(3000, 10, 100)], T + 60)
    elif trigger == "bag":
        a.set_bag_item(0, 3, 3000, 5)
        a.fire("BAG_UPDATE_DELAYED")
    else:
        a.set_known_spells([1002])
        a.fire("NEW_RECIPE_LEARNED")
    drain_timers(a)
    assert compute_calls(a) == base + 1
    assert selected_indexes(a) == [1]
    assert plain(details_name(a)["text"]) == "Plain Draught"


def test_selection_survives_a_skill_up_that_moves_the_steps_range():
    """[RED] R2: the step is identified by its spell id: Plain Draught stays selected as skill
    rises 20 to 22, and the first row's range moves to 22-30."""
    a = opened()
    click_row(a, 1)
    set_skills(a, {ALCHEMY: ("Alchemy", 22)})
    drain_timers(a)
    assert [r["range"] for r in rows(a)] == ["22-30", "30-60"]
    assert selected_indexes(a) == [1]
    assert plain(details_name(a)["text"]) == "Plain Draught"


def test_selection_follows_its_recipe_when_an_earlier_step_drops_out_of_the_plan():
    """[RED] R2: skill 1 lists three steps; select the second (1002, index 1); at skill 16 the
    first step is done, 1002 is the first row (16-30), and it is still the selected one."""
    a = opened(skills=AL1)
    assert row_names(a) == ["Minor Potion", "Uncommon Elixir", "Plain Draught"]
    click_row(a, 1)
    set_skills(a, {ALCHEMY: ("Alchemy", 16)})
    drain_timers(a)
    assert row_names(a) == ["Uncommon Elixir", "Plain Draught"]
    assert rows(a)[0]["range"] == "16-30"
    assert selected_indexes(a) == [0]
    assert plain(details_name(a)["text"]) == "Uncommon Elixir"


def test_the_first_step_is_selected_when_the_selected_recipe_leaves_the_plan():
    """[RED] R1: select 1002 at skill 20; at skill 35 it is done, so the first step (Plain
    Draught) is selected. A complete route selects nothing, and coming back selects the first step,
    not the earlier pick."""
    a = opened()
    click_row(a, 0)
    set_skills(a, {ALCHEMY: ("Alchemy", 35)})
    drain_timers(a)
    assert row_names(a) == ["Plain Draught"] and selected_indexes(a) == [0]
    click_row(a, 0)
    set_skills(a, {ALCHEMY: ("Alchemy", 60)})
    drain_timers(a)
    assert rows(a) == [] and selected_indexes(a) == []
    set_skills(a, {ALCHEMY: ("Alchemy", 20)})
    drain_timers(a)
    assert selected_indexes(a) == [0]
    assert plain(details_name(a)["text"]) == "Uncommon Elixir"


def test_a_gap_step_is_selectable_and_is_the_first_selection_when_first():
    """[RED] R2: a gap step first in the plan is selected on open; its details are the sentence
    alone: no `Reagents`, no crafts, no slots."""
    a = opened(route_data=route_text(_gap), skills={ALCHEMY: ("Alchemy", 15)})
    assert selected_indexes(a) == [0]
    assert pane_texts(a, "Details") == [GAP_SENTENCE_15]
    assert slots(a) == []


def test_a_selected_gap_stays_selected_across_a_redraw():
    """[RED] R2: a gap that is not first, selected, stays selected when a bag change redraws; the
    recipe row after it is not."""
    a = opened(route_data=route_text(_alias), skills=AL1)
    assert row_names(a) == ["Minor Potion", "No recipe", "Fifteen Draught"]
    click_row(a, 1)
    assert pane_texts(a, "Details") == [GAP_SENTENCE_15]
    a.set_bag_item(0, 4, 2000, 9)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    assert selected_indexes(a) == [1]
    assert pane_texts(a, "Details") == [GAP_SENTENCE_15]


def test_a_gap_whose_start_skill_equals_a_spell_id_is_not_that_recipe():
    """[RED] R2: the gap starts at skill 15 and a later recipe has spell id 15: selecting the
    recipe keeps it (not the gap) across a redraw; the namespaces never alias."""
    a = opened(route_data=route_text(_alias), skills=AL1)
    click_row(a, 2)
    assert plain(details_name(a)["text"]) == "Fifteen Draught"
    a.set_bag_item(0, 4, 2000, 9)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    assert selected_indexes(a) == [2]
    assert plain(details_name(a)["text"]) == "Fifteen Draught"


def test_the_picker_resets_the_selection_to_the_first_step_even_for_the_same_profession():
    """[RED] R1: `Select` resets to the first step, the same profession included, and back from
    another profession."""
    a = opened()
    click_row(a, 1)
    a.g.Ironledger_Professions.Select("Alchemy")
    assert selected_indexes(a) == [0]
    click_row(a, 1)
    a.g.Ironledger_Professions.Select("Tailoring")
    assert row_names(a) == ["Linen Bandage"] and selected_indexes(a) == [0]
    a.g.Ironledger_Professions.Select("Alchemy")
    assert selected_indexes(a) == [0]
    assert plain(details_name(a)["text"]) == "Uncommon Elixir"


def test_every_opening_selects_the_first_step():
    """[RED] R1: hiding and showing the window again selects the first step, not the one last
    chosen."""
    a = opened()
    click_row(a, 1)
    hide(a)
    show(a)
    assert selected_indexes(a) == [0]
    assert plain(details_name(a)["text"]) == "Uncommon Elixir"


def test_the_foot_tick_never_changes_the_selection_or_computes():
    """[RED] R1: the one-second foot tick repaints only the foot."""
    a = opened()
    click_row(a, 1)
    spy_compute(a)
    base = compute_calls(a)
    a.set_time(T + 17 * 60)
    a.flush_tickers()
    assert "Prices from a scan 17m ago" in joined(a)
    assert compute_calls(a) == base
    assert selected_indexes(a) == [1]


def test_a_reload_loses_the_selection_and_the_saved_variables_hold_none():
    """[RED] D3: the selection is session state: a reload opens on the first step, and
    `Ironledger_ProfessionsDB` carries only the place and the remembered professions."""
    a = opened()
    click_row(a, 1)
    a.reload()
    a.login()
    show(a)
    assert selected_indexes(a) == [0]
    assert set(py(a.g.Ironledger_ProfessionsDB)) <= {"point", "chars", "minimapAngle"}


def test_a_mixed_burst_keeps_the_selection_costs_one_compute_and_leaks_no_frames():
    """[RED] D3/0639: a burst of events with row 2 selected is one redraw, one compute; redrawing
    again creates no more frames (the row and slot pools are reused)."""
    a = opened()
    click_row(a, 1)
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)

    def burst():
        for e in ("SKILL_LINES_CHANGED", "NEW_RECIPE_LEARNED", "LEARNED_SPELL_IN_SKILL_LINE",
                  "BAG_UPDATE_DELAYED", "BAG_UPDATE_DELAYED"):
            a.fire(e)
        drain_timers(a)
    burst()
    assert compute_calls(a) == base + 1 and selected_indexes(a) == [1]
    made = len(kinds(a))
    burst()
    assert len(kinds(a)) == made


def test_shrinking_the_plan_leaves_no_ghost_rows_or_slots():
    """[RED] D2/D4: skill 1 shows three rows; at skill 31 only Plain Draught is left, with one
    slot; the earlier rows' texts are gone from the List pane."""
    a = opened(skills=AL1)
    assert len(rows(a)) == 3
    set_skills(a, {ALCHEMY: ("Alchemy", 31)})
    drain_timers(a)
    assert row_names(a) == ["Plain Draught"] and rows(a)[0]["range"] == "31-60"
    body = pane_plain(a, "List")
    assert "Minor Potion" not in body and "Uncommon Elixir" not in body and "Done to 31" in body
    assert [s["name_plain"] for s in slots(a)] == ["Empty Vial"]
    assert "Peacebloom" not in pane_plain(a, "Details")


# ═════════════════════════════ the details pane (D4) ═════════════════════════════
def test_the_details_name_and_icon_are_the_products_at_the_clients_places():
    """[RED] D4/R9: a 40 square icon of the product at (8, -8), the recipe name in its quality
    colour in `GameFontHighlightMed2` at (56, -8)."""
    a = staged()
    icon = details_icon(a)
    assert icon["shown"] and icon["tex"] == "icon-6002"
    assert has_point(icon, "TOPLEFT", 8, -8, rel="Details")
    name = details_name(a)
    assert name["text"] == "|cff1eff00Uncommon Elixir|r"
    assert (name["x"], name["y"]) == (56, 8)


def test_the_details_lines_run_top_down_in_the_clients_order():
    """[RED] D4/R9: mark line at (56, -30) with the ranges and the best-action badge, then the
    muted source, the Crafts / Per point / Total line (one row), the gold `Reagents` heading,
    the slots, `Can craft N now`, the alternatives label; nothing of the shopping list."""
    a = staged()
    cells = pane_cells(a, "Details")
    by = {plain(c["text"]): c for c in cells}
    name_y = details_name(a)["y"]
    mark = by["20-30"]
    assert (mark["x"], mark["y"]) == (56, 30) and name_y < mark["y"]
    assert by["AH"]["y"] == mark["y"]   # W's disposition: the auction house is best
    source = by["Vendor"]
    assert source["font"] == "GameFontDisable" and source["y"] > mark["y"]
    line = [by["Crafts: ~10"], by[f"Per point: {coin(486)}"], by[f"Total: {coin(4860)}"]]
    assert len({c["y"] for c in line}) == 1 and line[0]["y"] > source["y"]
    heading = by["Reagents"]
    assert heading["font"] == "GameFontNormal" and heading["y"] > line[0]["y"]
    placed = slots(a)
    assert placed and min(s["y"] for s in placed) > heading["y"]
    craft = by["Can craft 0 now"]
    assert craft["y"] > max(s["y"] for s in placed)
    alt = by["1 alternative"]
    assert alt["y"] > craft["y"]
    body = pane_plain(a, "Details")
    for other in ("Route - ", "Shopping List", "Trainer fees", "Unit price"):
        assert other not in body
    assert "Known" not in body


def test_a_step_without_a_product_or_icon_draws_without_error():
    """[RED] D4: 1006 has no product id, so no icon is drawn and its name has no quality colour of
    its own; its reagent slot is still drawn."""
    def only_alt(d):
        d["routes"]["Alchemy"]["candidates"] = [c for c in d["routes"]["Alchemy"]["candidates"]
                                                if c["spell_id"] != 1002]
    a = opened(route_data=route_text(only_alt))
    assert plain(details_name(a)["text"]) == "Alt Elixir"
    icon = details_icon(a)
    assert not icon or not icon.get("shown") or not icon.get("tex")
    assert [s["name_plain"] for s in slots(a)] == ["Empty Vial"]


def test_a_known_step_reads_known_with_no_source_in_the_details():
    """[RED] D4: a known recipe's details show `Known` and no source line; its formula is not on
    the shopping list."""
    a = world()
    a.set_known_spells([1002])
    show(a)
    body = pane_plain(a, "Details")
    assert "Known" in body and "Vendor" not in body
    assert "Elixir Formula" not in pane_plain(a, "Shopping")


def test_can_craft_is_on_the_current_step_only():
    """[RED] D4: step 2 draws no `Can craft`; step 1 draws it once."""
    a = opened()
    assert pane_plain(a, "Details").count("Can craft") == 1
    click_row(a, 1)
    assert "Can craft" not in pane_plain(a, "Details")
    click_row(a, 0)
    assert pane_plain(a, "Details").count("Can craft") == 1


def test_the_hover_tips_follow_the_selected_step():
    """[RED] D4: the alternatives tip exists only while a step with alternatives is selected; the
    colour range tip is there for both."""
    a = opened()
    assert len(hover_with(a, "(picked)")) == 1 and hover_with(a, "Orange:")
    click_row(a, 1)
    assert hover_with(a, "(picked)") == [] and hover_with(a, "Orange:")


def test_a_step_with_no_reagents_shows_neither_the_heading_nor_slots():
    """[RED] R5: a recipe with no reagents draws no `Reagents` heading and no slot, no error."""
    def none(d):
        d["spells"][1002]["reagents"] = {}
    a = opened(route_data=route_text(none), known=[1002])
    assert plain(details_name(a)["text"]) == "Uncommon Elixir"
    assert "Reagents" not in pane_plain(a, "Details") and slots(a) == []


def test_the_selected_star_fill_keeps_its_mark_hover_in_the_details():
    """[RED] D4: the star mark of a gap fill stays in the details mark line, with its tip."""
    a = opened(route_data=route_text(_fill))
    assert plain(details_name(a)["text"]) == "Filler Draught"
    assert any(STAR in t for t in pane_texts(a, "Details"))
    assert len(hover_with(a, STAR_HOVER)) == 1


# ═════════════════════════════ the reagent slots (D4, R6) ═════════════════════════════
def test_a_slot_is_an_icon_a_have_over_need_count_and_a_quality_coloured_name():
    """[RED] D4/R6: step 1's slots: Peacebloom (held 7 of 10) and Empty Vial (0 of 10), each with
    the item's icon at 32 square, the count `have/need`, the name in its quality colour in
    `GameFontHighlightSmall`; both are short, so both counts are red."""
    a = staged()
    got = slots(a)
    assert [(s["icon_tex"], s["count"], s["name"]) for s in got] == [
        ("icon-2000", "7/10", "|cffffffffPeacebloom|r"), ("icon-3000", "0/10", "|cffffffffEmpty Vial|r")]
    for s in got:
        assert (s["icon_w"], s["icon_h"]) == (32, 32)
        assert s["name_font"] == "GameFontHighlightSmall"
        assert s["red"] is True


def test_slots_lay_out_in_two_columns_230_wide_filling_left_to_right():
    """[RED] D4/R9: three reagents are two on the first row (x 8 and 246), the third under the
    first."""
    def three(d):
        d["items"][4000] = {"name": "Moonroot", "quality": 3, "vendor_sell": 1, "de": False}
        d["spells"][1002]["reagents"] = _r((2000, 1), (3000, 1), (4000, 1))
    a = opened(route_data=route_text(three), bags={2000: 4, 4000: 10})
    got = slots(a)
    assert [s["name_plain"] for s in got] == ["Peacebloom", "Empty Vial", "Moonroot"]
    assert [s["x"] for s in got] == [8, 246, 8]
    assert got[0]["y"] == got[1]["y"] < got[2]["y"]
    assert {s["w"] for s in got} == {230}
    assert got[2]["name"] == "|cff0070ddMoonroot|r"


@pytest.mark.parametrize("held,count,red", [(0, "0/10", True), (9, "9/10", True),
                                            (10, "10/10", False), (11, "11/10", False)])
def test_a_count_is_red_exactly_when_have_is_less_than_need(held, count, red):
    """[RED] R6: Empty Vial need 10 for this step; have is the shopping line's Have. Short is red;
    equal or more is not."""
    a = opened(bags={2000: 4, 3000: held})
    vial = [s for s in slots(a) if s["name_plain"] == "Empty Vial"][0]
    assert vial["count"] == count and vial["red"] is red


def test_a_slots_have_is_the_shopping_lines_have_by_item_id():
    """[RED] R6: two items sharing a name get their own have from their own shopping line, never
    merged by name; the counts equal the compute plan's lines."""
    def twins(d):
        _no_alternative(d)
        d["items"][2001] = {"name": "Peacebloom", "quality": 1, "vendor_sell": 1, "de": False}
        d["spells"][1002]["reagents"] = _r((2000, 1), (2001, 1))
    a = opened(route_data=route_text(twins), bags={2000: 4, 2001: 10})
    plan = compute(a, "Alchemy")
    have = {ln["item_id"]: ln["have"] for ln in plan["shopping"]}
    need = {r["item_id"]: r["total"] for r in plan["steps"][0]["reagents"]}
    assert have[2000] != have[2001]
    assert [s["count"] for s in slots(a)] == [f"{have[2000]}/{need[2000]}",
                                              f"{have[2001]}/{need[2001]}"]


def test_the_need_is_the_steps_total_not_one_crafts_worth():
    """[RED] R6: ~10 crafts need 10 of each reagent; a step of one craft needs 1."""
    a = opened()
    plan = compute(a, "Alchemy")
    assert [r["total"] for r in plan["steps"][0]["reagents"]] == [10, 10]
    assert [s["count"].split("/")[1] for s in slots(a)] == ["10", "10"]
    b = opened(skills={ALCHEMY: ("Alchemy", 29)})
    one = [r["total"] for r in compute(b, "Alchemy")["steps"][0]["reagents"]]
    assert [s["count"].split("/")[1] for s in slots(b)] == [str(n) for n in one]
    assert max(one) < 10


def test_a_reagent_with_no_shopping_line_has_have_zero(db, monkeypatch, tmp_path):
    """[RED] R6: the Bronze chain crafts its Bars in-route, so a step's Bar reagent has no
    shopping line; its slot reads `0/need` in red, and no error."""
    from tests.ironledger_professions_fixtures import load_cases

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["two_level_chain_bronze_from_ore"])
    show(a)
    plan = compute(a, "Tailoring")
    lines = {ln["item_id"] for ln in plan["shopping"]}
    missing = [r for st in plan["steps"] for r in st["reagents"] if r["item_id"] not in lines]
    assert missing, "the case must have a reagent the list has no line for"
    for i, st in enumerate(plan["steps"]):
        click_row(a, i)
        gone = {r["item_id"]: r for r in st["reagents"] if r["item_id"] not in lines}
        for s in slots(a):
            for r in gone.values():
                if s["name_plain"] == r["name"]:
                    assert s["count"] == f"0/{r['total']}" and s["red"] is True


def test_slot_counts_follow_a_bag_change_without_changing_the_selection():
    """[RED] R6/R1: step 2's Empty Vial reads 0/30 red, then 12/30 red after 12 land in the bags,
    the shopping list's Have reading the same 12, step 2 still selected."""
    a = opened()
    click_row(a, 1)
    assert [s["count"] for s in slots(a)] == ["0/30"]
    a.set_bag_item(0, 2, 3000, 12)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    got = slots(a)
    assert [s["count"] for s in got] == ["12/30"] and got[0]["red"] is True
    assert selected_indexes(a) == [1]
    vial = [r for r in shopping_rows(a) if r[0] == "Empty Vial"][0]
    assert vial[2] == "12"


# ═════════════════════════════ the shopping pane (D5, R9) ═════════════════════════════
def test_the_shopping_pane_holds_the_route_wide_list_and_nothing_else_does():
    """[RED] D5: the heading with the total, `Shopping List`, the column titles, the fees row, the
    total and the unknown-fee note are in Shopping; none of them is in List or Details."""
    a = opened()
    shop = pane_plain(a, "Shopping")
    for want in (f"Route - {coin(7060)}", "Shopping List", "Item", "Need", "Have", "Buy",
                 "Unit price", "Cost", "Trainer fees", "Total",
                 "Fees unknown for 1 trainer recipe, not included."):
        assert want in shop.split("\n"), want
    for pane in ("List", "Details"):
        lines = pane_plain(a, pane).split("\n")
        for gone in ("Shopping List", "Unit price", "Trainer fees", "Total"):
            assert gone not in lines, (pane, gone)
        assert not any(ln.startswith("Route - ") for ln in lines)


@pytest.mark.parametrize("scan,want", [
    (SCAN, [FORMULA, PEACEBLOOM, VIAL_VENDOR_ONLY]),
    (VIAL_BELOW, [FORMULA, PEACEBLOOM, VIAL_AH, VIAL_VENDOR_ROW])])
def test_the_shopping_rows_are_the_same_whichever_step_is_selected(scan, want):
    """[RED] D5: the rows (the vendor continuation row included) decode at the narrowed columns and
    never change with the selection."""
    a = opened(scan=scan)
    for i in (0, 1, 0):
        click_row(a, i)
        assert shopping_rows(a) == want
    if scan is VIAL_BELOW:
        assert shopping_row_marks(a) == [True, False, False, True]
    else:
        assert shopping_row_marks(a) == [True, False, True]


def test_the_shopping_columns_are_in_order_and_fit_the_scroll_child():
    """[RED] R9: the scroll child is 480 wide; the headers sit at Item 0 (150), Need 170 (40), Have
    212 (40), Buy 254 (40), Unit price 296 (80), Cost 378 (100); the figures are right-justified; the
    last column ends inside the child; the vendor mark sits at 152."""
    a = opened()
    info = pane_info(a, "Shopping")
    assert info["kind"] == "ScrollFrame" and info["content_w"] == 480 and info["content_parent_ok"]
    heads = {plain(c["text"]): c for c in pane_cells(a, "Shopping")
             if plain(c["text"]) in ("Item", "Need", "Have", "Buy", "Unit price", "Cost")}
    got = [(h, heads[h]["x"], heads[h]["w"]) for h in ("Item", "Need", "Have", "Buy", "Unit price", "Cost")]
    assert got == [("Item", 0, 150), ("Need", 170, 40), ("Have", 212, 40), ("Buy", 254, 40),
                   ("Unit price", 296, 80), ("Cost", 378, 100)]
    assert all(heads[h]["justify"] == "RIGHT" for h in ("Need", "Have", "Buy", "Unit price", "Cost"))
    assert 378 + 100 <= info["content_w"]
    marks = [c for c in pane_cells(a, "Shopping") if c["text"] == VENDOR_MARK]
    assert marks and all(c["x"] == 152 for c in marks)
    for label in ("Trainer fees", "Total"):
        row = [c for c in pane_cells(a, "Shopping") if plain(c["text"]) == label]
        assert len(row) == 1 and row[0]["x"] == 0
    total_row = [c for c in pane_cells(a, "Shopping") if plain(c["text"]) == "Total"][0]["y"]
    cost = [c for c in pane_cells(a, "Shopping") if c["y"] == total_row and c["x"] != 0]
    assert [c["x"] for c in cost] == [378]


def test_the_crafts_columns_sit_at_the_narrowed_places(db, monkeypatch, tmp_path):
    """[RED] R9: the Crafts table: Recipe 0 (150), Makes 155 (150), Crafts 310 (50, right), By 370
    (108), inside the 480 scroll child, and its rows decode."""
    from tests.ironledger_professions_fixtures import load_cases

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["two_level_chain_bronze_from_ore"])
    show(a)
    heads = {plain(c["text"]): c for c in pane_cells(a, "Shopping")
             if plain(c["text"]) in ("Recipe", "Makes", "By") or (
                 plain(c["text"]) == "Crafts" and c["x"] != 0)}
    assert [(h, heads[h]["x"], heads[h]["w"]) for h in ("Recipe", "Makes", "Crafts", "By")] == [
        ("Recipe", 0, 150), ("Makes", 155, 150), ("Crafts", 310, 50), ("By", 370, 108)]
    assert heads["Crafts"]["justify"] == "RIGHT"
    assert crafts_rows(a) == [["Recipe 3902", "Copper Bar x5", "5", "A"],
                              ["Recipe 3904", "Tin Bar x5", "5", "A"],
                              ["Recipe 3905", "Bronze x10", "5", "A"]]
    assert 370 + 108 <= pane_info(a, "Shopping")["content_w"]


# ═════════════════════════════ the frame, geometry, portrait (D1, R8, R9) ═════════════════
def test_the_window_is_an_800_by_600_portrait_frame_titled_ironledger_professions():
    """[RED] D1: a PortraitFrameTemplate frame, 800 by 600, titled `Ironledger Professions` through
    SetTitle, movable, closable with Escape."""
    a = opened()
    f = frame(a)
    assert f._template == "PortraitFrameTemplate"
    assert (f._width, f._height) == (800, 600)
    assert portrait(a)["title"] == "Ironledger Professions"
    assert f.IsMovable(f) is True
    assert "Ironledger_ProfessionsFrame" in list(py(a.g.UISpecialFrames))


def test_the_picker_and_the_skill_bar_sit_where_the_client_draws_them():
    """[RED] D1/R9: picker TOPLEFT (60, -30) 170 by 22 reading `Name (skill)`; the bar TOPLEFT
    (280, -40) 300 by 14, value 20 of 60, text `20 / 60`; untrained reads `0 / 60`."""
    a = opened()
    p = picker_info(a)
    assert has_point(p, "TOPLEFT", 60, -30) and (p["w"], p["h"]) == (170, 22)
    assert p["text"] == "Alchemy (20)"
    b = bar_info(a)
    assert has_point(b, "TOPLEFT", 280, -40) and (b["w"], b["h"]) == (300, 14)
    assert (b["value"], b["min"], b["max"], b["text"]) == (20, 0, 60, "20 / 60")
    a.g.Ironledger_Professions.Select("Tailoring")
    assert bar_info(a)["text"] == "0 / 60"


def test_the_list_details_and_shopping_panes_are_placed_as_the_clients_window():
    """[RED] R9: List TOPLEFT (5, -72) 274 wide down to BOTTOMLEFT (5, 30); Details TOPLEFT
    (283, -72) to TOPRIGHT (-8, -72), 270 high; Shopping TOPLEFT (283, -348) to BOTTOMRIGHT
    (-8, 30)."""
    a = opened()
    lst, det, shop = (pane_info(a, n) for n in ("List", "Details", "Shopping"))
    assert has_point(lst, "TOPLEFT", 5, -72) and has_point(lst, "BOTTOMLEFT", 5, 30)
    assert lst["w"] == 274
    assert has_point(det, "TOPLEFT", 283, -72) and has_point(det, "TOPRIGHT", -8, -72)
    assert det["h"] == 270
    assert has_point(shop, "TOPLEFT", 283, -348) and has_point(shop, "BOTTOMRIGHT", -8, 30)


def test_the_panes_wear_the_clients_background_atlases():
    """[RED] D2/D4: the list is over `Professions-background-summarylist`, the details over
    `common-insideframe`."""
    a = opened()
    assert "Professions-background-summarylist" in pane_info(a, "List")["atlases"]
    assert "common-insideframe" in pane_info(a, "Details")["atlases"]


def test_the_foot_stays_at_the_bottom_left():
    """[RED] D1/R9: the scan-age foot is anchored BOTTOMLEFT (16, 10)."""
    a = opened()
    foot = text_info(a, "Prices from a scan")
    assert foot is not None and has_point(foot, "BOTTOMLEFT", 16, 10)


def test_the_portrait_is_the_professions_texture_and_follows_the_picker():
    """[RED] R8: `SetPortraitToAsset(GetTradeSkillTexture(skill line id))` and the portrait shown;
    it follows `Select`; an unanswered profession hides it and never passes nil."""
    a = world()
    a.set_trade_skill_texture(ALCHEMY, "tex-alch")
    a.set_trade_skill_texture(BLACKSMITHING, "tex-bs")
    show(a)
    got = portrait(a)
    assert got["shown"] is True and got["assets"] and got["assets"][-1] == "tex-alch"
    a.g.Ironledger_Professions.Select("Blacksmithing")
    got = portrait(a)
    assert got["shown"] is True and got["assets"][-1] == "tex-bs"
    a.g.Ironledger_Professions.Select("Tailoring")             # 197: the client answers nothing
    got = portrait(a)
    assert got["shown"] is False and None not in got["assets"]
    assert ALCHEMY in a.trade_skill_texture_calls() and TAILORING in a.trade_skill_texture_calls()


def test_no_skill_line_id_or_no_api_hides_the_portrait_without_error():
    """[RED] R8: a route with no skill line id, and a client with no `GetTradeSkillTexture`, draw
    no portrait."""
    def no_line(d):
        del d["routes"]["Alchemy"]["skill_line_id"]
    a = world(route_data=route_text(no_line))
    a.set_trade_skill_texture(ALCHEMY, "tex-alch")
    show(a)
    assert portrait(a)["shown"] is False
    b = world()
    b.lua.execute("C_TradeSkillUI.GetTradeSkillTexture = nil")
    show(b)
    assert portrait(b)["shown"] is False


# ═════════════════════════════ copy rules and the unchanged plan ═════════════════════════
def test_every_window_string_is_ascii_and_em_dash_free_for_every_selected_step():
    """[RED] D7: with each step selected (a gap among them), every shown text and hover line is
    drawable by the client's font, has no em dash and no internal document reference, and the
    new strings are among them."""
    seen = []
    for kw in ({}, {"route_data": route_text(_gap), "skills": {ALCHEMY: ("Alchemy", 15)}}):
        a = opened(**kw)
        for i in range(len(rows(a))):
            click_row(a, i)
            seen += texts(a) + [ln for ls in hovers(a) for ln in ls]
    for want in ("No recipe", "Reagents", "Done to 20"):
        assert any(want in plain(t) for t in seen), want
    for t in seen:
        assert re.sub(r"\|T[^|]*\|t", "", t).isascii(), t
        assert "—" not in t and not re.search(r"\bADR\b", t), t
    for src in route_lua_sources():
        for lit in lua_string_literals(src.read_text()):
            assert "—" not in lit


def test_the_plan_and_the_route_data_are_untouched_by_choosing_steps_and_professions():
    """[GUARD] No planner change: the plan of world W is the same after every profession is
    chosen, and the shared route data is exactly what it was."""
    a = world()
    before_plan, before_data = compute(a, "Alchemy"), route_data_snapshot(a)
    show(a)
    for p in ("Alchemy", "Blacksmithing", "Tailoring", "Alchemy"):
        a.g.Ironledger_Professions.Select(p)
    assert compute(a, "Alchemy") == before_plan
    assert route_data_snapshot(a) == before_data
