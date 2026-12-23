"""ADR 0011: the Professions panes (#81, #82, #83).

The fixture is `support.ROUTES`, with minimum skills added where a spec needs them: Alchemy 1-60
Minor Healing Potion (101, yellow 45, grey 65), 60-125 Lesser Healing Potion (102, yellow 90, grey
130), 125-150 Elixir of Wisdom (103, yellow 125, grey 165), 150-175 Greater Mana Potion (104, yellow
150, grey 170). The green threshold is (yellow + grey) / 2, rounded down.

The harness's `GameTooltip:SetSpellByID(id)` and `SetItemByID(id)` record `spell:<id>` and
`item:<id>` as the tooltip's line.

Tags: [RED] fails today because the feature is missing.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json

import pytest

from tests import REPO_ROOT
from tests.addons.professions.support import (
    ALCHEMY, TAILORING, body, boot, click_row, hovers, py, routes_lua, select, set_skills,
    shopping_lines, texts, view,
)

MIN_SKILLS = {102: 50, 103: 125, 104: 150}


def _with_min(d):
    for sid, m in MIN_SKILLS.items():
        d["spells"][sid]["min_skill"] = m


ROUTES_MIN = routes_lua(mutate=_with_min)

_PROBES = r"""
function PANES_ROWS()
    local list = Ironledger_ProfessionsFrame.List
    local out = {}
    for i = 1, #list.rows do
        local r = list.rows[i]
        if rawget(r, "_shown") ~= false then
            local c = rawget(r.label, "_color")
            out[#out + 1] = {
                label = r.label._text or "",
                colour = c and string.format("%.3f,%.3f,%.3f", c[1], c[2], c[3]) or "",
                icon = (rawget(r.icon, "_shown") ~= false) and (r.icon._atlas or "") or "",
                star = rawget(r, "star") ~= nil and rawget(r.star, "_shown") ~= false,
                arrow = rawget(r, "now") ~= nil,
            }
        end
    end
    return out
end
function PANES_HOVER_ROW(i)
    local list = Ironledger_ProfessionsFrame.List
    local n = 0
    for j = 1, #list.rows do
        local r = list.rows[j]
        if rawget(r, "_shown") ~= false then
            n = n + 1
            if n == i then
                GameTooltip._lines = {}
                r._scripts.OnEnter(r)
                local lines = {}
                for k = 1, #GameTooltip._lines do lines[k] = GameTooltip._lines[k] end
                return lines
            end
        end
    end
end
function PANES_DETAILS_ICONS()
    local d = Ironledger_ProfessionsFrame.Details
    local function tex(t)
        if not t or rawget(t, "_shown") == false then return "" end
        return tostring(t._texturePath or "")
    end
    return { recipe = tex(rawget(d, "recipeIcon")), product = tex(rawget(d, "icon")) }
end
function PANES_DETAILS_HEIGHT()
    return Ironledger_ProfessionsFrame.Details._height
end
"""


def _boot(routes=ROUTES_MIN, **kw):
    a = boot(routes, **kw)
    a.lua.execute(_PROBES)
    return a


def _open(a, profession="Alchemy"):
    a.run_slash("/professions")
    select(a, profession)


def _rgb(c):
    return "%.3f,%.3f,%.3f" % (int(c[2:4], 16) / 255, int(c[4:6], 16) / 255, int(c[6:8], 16) / 255)


ORANGE, YELLOW, GREEN, GREY, RED = (_rgb(h) for h in (
    "ffff8040", "ffffff00", "ff40c040", "ff808080", "ffff1919"))


def _rows(a):
    return py(a.g.PANES_ROWS()) or []


def _all_hover_lines(a, pane):
    return [ln for ls in hovers(a, pane) for ln in ls]


# ── D1: the head ───────────────────────────────────────────────────────────────────────────
def test_the_profession_and_rank_read_once_on_the_picker():
    """[RED] D1: `Alchemy (70)` is the picker's text and is not repeated below it."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    assert texts(a).count("Alchemy (70)") == 1
    assert a.g.Ironledger_ProfessionsFrame.Picker._text == "Alchemy (70)"


def test_an_untrained_profession_reads_not_trained_on_the_picker_and_its_menu():
    """[RED] D1: the picker button and its menu row read `Alchemy (not trained)`."""
    a = _boot(skills={TAILORING: 5})
    _open(a)
    assert a.g.Ironledger_ProfessionsFrame.Picker._text == "Alchemy (not trained)"
    labels = [p["label"] for p in py(a.g.Ironledger_Professions.Professions())]
    assert labels == ["Alchemy (not trained)", "Tailoring (5)"]
    assert texts(a).count("Alchemy (not trained)") == 1


# ── D2: colours from the current skill ─────────────────────────────────────────────────────
def test_each_step_is_coloured_at_the_current_skill_and_red_below_its_minimum():
    """[RED] D2: at 70 the step ahead is orange (below yellow 90), and the two whose minimum skill
    (125, 150) is above 70 are red; the done step has no colour."""
    v = view(_boot(skills={ALCHEMY: 70}), "Alchemy")
    assert [s["colour"] for s in v["steps"]] == [None, "orange", "red", "red"]


def test_the_colours_move_with_the_skill():
    """[RED] D2: at 130, Elixir of Wisdom (min 125, yellow 125, green from 145) is yellow;
    Greater Mana Potion (min 150) is still red. At 146 the elixir is green."""
    a = _boot(skills={ALCHEMY: 130})
    assert [s["colour"] for s in view(a, "Alchemy")["steps"]] == [None, None, "yellow", "red"]
    set_skills(a, {ALCHEMY: 146})
    assert [s["colour"] for s in view(a, "Alchemy")["steps"]] == [None, None, "green", "red"]


def test_a_recipe_with_no_known_minimum_is_never_red():
    """[RED] D2: without min_skill, the steps ahead are orange at 70, by their trivial levels."""
    v = view(_boot(routes_lua(), skills={ALCHEMY: 70}), "Alchemy")
    assert [s["colour"] for s in v["steps"]] == [None, "orange", "orange", "orange"]


def test_a_step_with_no_trivial_levels_is_grey():
    """[RED] D2.3."""
    def bare(d):
        for k in ("trivial_low", "trivial_high"):
            del d["spells"][101][k]
    v = view(_boot(routes_lua(mutate=bare), skills={ALCHEMY: 1}), "Alchemy")
    assert v["steps"][0]["colour"] == "grey"


def test_the_rows_draw_the_colour_and_its_skill_up_icon():
    """[RED] D2: the label in the client's colour; orange's High icon, and none for red."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    rs = _rows(a)
    assert [r["colour"] for r in rs[1:]] == [ORANGE, RED, RED]
    assert [r["icon"] for r in rs[1:]] == ["Professions-Icon-Skill-High", "", ""]


def test_the_rows_redraw_when_the_skill_changes():
    """[RED] D2: a skill-up repaints the open window."""
    a = _boot(skills={ALCHEMY: 130})
    _open(a)
    assert _rows(a)[2]["colour"] == YELLOW
    set_skills(a, {ALCHEMY: 146})
    a.advance(0)                   # the redraw the skill change schedules
    assert _rows(a)[2]["colour"] == GREEN
    assert _rows(a)[2]["icon"] == "Professions-Icon-Skill-Low"


# ── D3: the rows ───────────────────────────────────────────────────────────────────────────
def test_no_arrow_marks_the_current_step_and_it_opens_selected():
    """[RED] D3.1."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    assert not any(r["arrow"] for r in _rows(a))
    from tests.addons.professions.support import rows
    assert [r["selected"] for r in rows(a)] == [False, True, False, False]


def test_a_star_marks_each_recipe_not_learned_and_not_done():
    """[RED] D3.2: 102 is known, 103 and 104 are not; the done step has no star."""
    a = _boot(skills={ALCHEMY: 70}, known=[101, 102])
    _open(a)
    assert [r["star"] for r in _rows(a)] == [False, False, True, True]


def test_hovering_a_row_shows_its_recipes_spell_tooltip():
    """[RED] D3.3."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    assert py(a.g.PANES_HOVER_ROW(3)) == ["spell:103"]


# ── D4: the details pane ───────────────────────────────────────────────────────────────────
def test_the_details_draw_the_recipe_icon_then_the_product_icon():
    """[RED] D4.1: the spell's own icon and the product's item icon."""
    a = _boot(skills={ALCHEMY: 70})
    a.set_spell_modern(102, "Lesser Healing Potion", 136071)
    a.set_item_meta(858, "Lesser Healing Potion", 1, 134830)
    _open(a)
    assert py(a.g.PANES_DETAILS_ICONS()) == {"recipe": "136071", "product": "134830"}


def test_the_details_icons_hover_the_spell_and_the_item():
    """[RED] D4.1."""
    a = _boot(skills={ALCHEMY: 70})
    a.set_spell_modern(102, "Lesser Healing Potion", 136071)
    a.set_item_meta(858, "Lesser Healing Potion", 1, 134830)
    _open(a)
    lines = _all_hover_lines(a, "Details")
    assert "spell:102" in lines and "item:858" in lines


def test_crafts_and_can_craft_now_are_both_shown():
    """[RED] D4.3: the current step shows its crafts and what can be crafted now."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    text = body(a, "Details")
    assert "Crafts: ~" in text and "Can craft 0 now" in text


def test_the_alternatives_are_listed_by_name_in_preference_order_with_no_count_label():
    """[RED] D4.5: the heading, then up to five alternatives, the label gone."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    t = texts(a, "Details")
    assert "Alternatives" in t
    names = ["Minor Healing Potion", "Elixir of Lion's Strength", "Weak Troll's Blood Elixir",
             "Elixir of Minor Defense", "Swiftness Potion"]
    plain = [body(a, "Details")]
    for n in names:
        assert n in plain[0]
    assert "Rage Potion" not in plain[0]
    positions = [plain[0].index(n) for n in names]
    assert positions == sorted(positions)
    assert "5 alternatives" not in plain[0]


def test_each_alternative_hovers_its_icons_and_its_details():
    """[RED] D4.5: an alternative's two icons hover its spell and its product, and its name hovers
    its details: name, colour ranges with their chances, how it is learned, its crafts over the
    step's range (60-125) and its reagents."""
    a = _boot(skills={ALCHEMY: 70})
    a.set_spell_modern(105, "Elixir of Lion's Strength", 136072)
    a.set_item_meta(2454, "Elixir of Lion's Strength", 1, 134838)
    _open(a)
    hs = hovers(a, "Details")
    lines = [ln for ls in hs for ln in ls]
    assert "spell:105" in lines and "item:2454" in lines
    (tip,) = [ls for ls in hs if "Elixir of Lion's Strength" in ls[0]]
    joined = "\n".join(tip)
    assert "chance to skill up" in joined
    assert "Source not recorded" in joined
    assert "Crafts:" in joined


def test_the_alternatives_star_and_colour_like_the_rows():
    """[RED] D4.5: an alternative not learned carries the star; its name is in its D2 colour."""
    a = _boot(skills={ALCHEMY: 70}, known=[101])
    _open(a)
    alts = py(a.g.Ironledger_Professions.ComputeView("Alchemy"))["steps"][1]["alternatives"]
    by_id = {x["spell_id"]: x for x in alts}
    assert by_id[101]["known"] is True and by_id[105]["known"] is False
    assert by_id[101]["colour"] == "grey"      # 70 is past Minor Healing Potion's grey 65
    assert by_id[105]["colour"] == "green"     # yellow 40, grey 80: green from 60


def test_the_details_pane_is_300_high():
    """[RED] D4.6."""
    a = _boot(skills={ALCHEMY: 70})
    _open(a)
    assert a.g.PANES_DETAILS_HEIGHT() == 300


# ── D5: the shopping list's item tooltip ───────────────────────────────────────────────────
def test_the_shopping_lists_items_hover_their_item_tooltip_and_have_keeps_held_by():
    """[RED] D5: every Item cell hovers `item:<id>`; Have still hovers "Held by"."""
    a = _boot(skills={ALCHEMY: 70}, bags={2447: 3})
    _open(a)
    hs = hovers(a, "Shopping")
    lines = [ln for ls in hs for ln in ls]
    v = view(a, "Alchemy")
    for line in shopping_lines(v):
        assert f"item:{line['item_id']}" in lines
    assert any(ls[0] == "Held by" for ls in hs)


# ── D6: the minimum skill is in the data ───────────────────────────────────────────────────
def _render_mod():
    script = REPO_ROOT / "scripts" / "render-professions-routes"
    loader = importlib.machinery.SourceFileLoader("render_professions_routes_0011", str(script))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("given,want", [(95, 95), (None, None)])
def test_the_render_keeps_each_spells_minimum_skill(tmp_path, given, want):
    """[RED] D6: `min_skill` passes from recipes.json into Routes.lua; absent stays absent."""
    root = tmp_path / "professions"
    folder = root / "guides" / "tailoring"
    folder.mkdir(parents=True)
    (folder / "wow-professions.json").write_text(json.dumps(
        {"game": "wowf", "profession": "Tailoring", "guide": "wow-professions",
         "steps": [{"from": 1, "to": 10, "spell_id": 101}]}))
    sp = {"name": "Recipe 101", "trivial_low": 1, "trivial_high": 20, "reagents": [],
          "teachers": []}
    if given is not None:
        sp["min_skill"] = given
    (root / "recipes.json").write_text(json.dumps(
        {"game": "wowf", "professions": {"Tailoring": 197}, "spells": {"101": sp}, "items": {}}))
    built = _render_mod().build(root)["spells"][101]
    assert built.get("min_skill") == want
