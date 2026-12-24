"""The milestones 150 and 225 (#17, this repository's ADR 0014).

The recipe list has a marker at each, and the shopping list is one group per milestone, each headed
by the skill it leads to and holding what is needed to get there. The groups add up to what the
route needs as a whole: a step that crosses a milestone is divided there, and what the account
holds is counted once, toward the earliest group.

The route here is a Tailoring of five steps, 1 to 300. Its second step, 140 to 175, crosses 150 and
turns yellow at 145, so its crafts are fractions rounded up once over the step.
"""
from __future__ import annotations

import pytest

from tests.addons.professions.support import (
    ADDON_DIR, ALCHEMY, TAILORING, boot, body, cells, click_row, expected_crafts, frame, hovers, list_order,
    plain, py, routes_lua, rows, select, show, view,
)

CLOTH, THREAD, DYE = 2589, 2320, 2996
STEPS = [(1, 140), (140, 175), (175, 225), (225, 260), (260, 300)]
NAMES = ["Linen", "Crossing", "Wool", "Silk", "Rune"]


def _route(d):
    spells = {}
    for i, name in enumerate(NAMES):
        lo, hi = (145, 200) if name == "Crossing" else (300, 330)
        reagents = [{"item_id": CLOTH, "qty": 2}]
        if name == "Silk":
            reagents.append({"item_id": THREAD, "qty": 1})
        if name == "Rune":
            reagents = [{"item_id": DYE, "qty": 1}]
        spells[301 + i] = {"name": name, "trivial_low": lo, "trivial_high": hi, "teachers": [],
                           "reagents": reagents}
    d["spells"].update(spells)
    d["professions"]["Tailoring"]["steps"] = [
        {"spell_id": 301 + i, "from": f, "to": t, "alternatives": []}
        for i, (f, t) in enumerate(STEPS)]


def _boot(skill=1, mutate=None, **kw):
    def both(d):
        _route(d)
        if mutate:
            mutate(d)
    skills = {ALCHEMY: 1}
    if skill is not None:
        skills[TAILORING] = skill
    return boot(routes_lua(mutate=both), skills=skills, **kw)


def _open(a, profession="Tailoring"):
    show(a)
    select(a, profession)
    return a


def _groups(v):
    return [(g["to"], [(x["item_id"], x["need"]) for x in g["lines"]]) for g in v["shopping"]]


def _marks(a):
    return [r["text"] for r in list_order(a) if r["mark"]]


CROSS_ALL = expected_crafts(140, 175, 145, 200)
CROSS_FIRST = expected_crafts(140, 150, 145, 200)


# ── the shopping list's groups ─────────────────────────────────────────────────────────────
def test_each_group_holds_what_its_milestone_needs_and_a_crossing_step_is_divided():
    v = view(_boot(1), "Tailoring")
    assert _groups(v) == [
        (150, [(CLOTH, 2 * (139 + CROSS_FIRST))]),
        (225, [(CLOTH, 2 * (CROSS_ALL - CROSS_FIRST + 50))]),
        (300, [(CLOTH, 2 * 35), (THREAD, 35), (DYE, 40)]),
    ]


@pytest.mark.parametrize("skill,to", [(None, [150, 225, 300]), (149, [150, 225, 300]),
                                      (150, [225, 300]), (160, [225, 300]), (224, [225, 300]),
                                      (225, [300]), (299, [300]), (300, [])])
def test_a_milestone_already_reached_has_no_group(skill, to):
    assert [g["to"] for g in view(_boot(skill), "Tailoring")["shopping"]] == to


@pytest.mark.parametrize("skill", [1, 100, 143, 149, 150, 160, 200, 224, 225, 280])
def test_the_groups_add_up_to_the_steps_own_reagents(skill):
    v = view(_boot(skill), "Tailoring")
    want: dict = {}
    for st in v["steps"]:
        for r in st["reagents"]:
            if r["total"]:
                want[r["item_id"]] = want.get(r["item_id"], 0) + r["total"]
    got: dict = {}
    for g in v["shopping"]:
        for line in g["lines"]:
            got[line["item_id"]] = got.get(line["item_id"], 0) + line["need"]
    assert got == want


def test_a_group_with_nothing_to_get_there_is_not_shown():
    """The steps to 225 turn grey before their end, so their crafts are not known."""
    def grey(d):
        d["spells"][303].update(trivial_low=175, trivial_high=200)
    assert [g["to"] for g in view(_boot(175, grey), "Tailoring")["shopping"]] == [300]


def test_a_route_that_ends_before_a_milestone_is_one_group_to_its_end():
    assert [g["to"] for g in view(boot(skills={TAILORING: 1}), "Tailoring")["shopping"]] == [50]


# ── the holdings, counted once ─────────────────────────────────────────────────────────────
def test_what_is_held_counts_toward_the_earliest_group_and_never_twice():
    first = 2 * (139 + CROSS_FIRST)
    a = _boot(1, bags={CLOTH: first + 7})
    one, two, three = [g["lines"][0] for g in view(a, "Tailoring")["shopping"]]
    assert (one["have"], one["get"], one["done"], one["counted"]) == (first + 7, 0, True, 0)
    assert (two["have"], two["get"], two["counted"]) == (7, two["need"] - 7, first)
    assert (three["have"], three["get"], three["counted"]) == (0, three["need"], first + 7)


def test_the_have_hover_says_what_the_groups_above_already_count():
    first = 2 * (139 + CROSS_FIRST)
    a = _open(_boot(1, bags={CLOTH: first + 7}))
    tips = [t for t in hovers(a, "Shopping") if t[0] == "Held by"]
    assert tips == [["Held by", f"Bob: {first + 7}"],
                    ["Held by", f"Bob: {first + 7}", f"Counted above: {first}"],
                    ["Held by", f"Bob: {first + 7}", f"Counted above: {first + 7}"]]


def test_the_details_still_show_everything_the_account_holds():
    a = _open(_boot(1, bags={CLOTH: 500}))
    click_row(a, 3)
    assert "500/70" in body(a, "Details").split("\n")


# ── the shopping list as drawn ─────────────────────────────────────────────────────────────
def test_each_group_is_drawn_under_its_heading_once():
    a = _open(_boot(1))
    said = [plain(c["text"]) for c in cells(a, "Shopping")]
    assert [t for t in said if t.startswith("To ")] == ["To 150", "To 225", "To 300"]
    assert said.count("Need") == said.count("Item") == 1
    fonts = {c["font"] for c in cells(a, "Shopping") if c["text"].startswith("To ")}
    assert fonts == {"GameFontNormal"}


def test_a_wrapped_item_name_never_runs_into_the_next_heading():
    def long_name(d):
        d["items"][CLOTH]["name"] = "Ein sehr langer Name eines Gegenstandes " * 3
    a = _open(_boot(1, long_name))
    placed = sorted((-(b["y"]), b["h"], b["text"]) for b in _placed(a))
    for (y, h, text), (nxt, _, _) in zip(placed, placed[1:]):
        assert nxt >= y + h, text


def _placed(a):
    """Every shown text of the Item column: its top, its wrapped height, its text."""
    a.lua.execute(r"""
    function MILE_ITEM_COLUMN()
        local out, root = {}, Ironledger_ProfessionsFrame.Shopping.Content
        for i = 1, #_MOCK_FRAMES do
            local f = _MOCK_FRAMES[i]
            if rawget(f, "_parent") == root and rawget(f, "_shown") ~= false and f._points[1]
               and f._points[1].x == 0 then
                local t = rawget(f, "label") or f
                if type(rawget(t, "_text")) == "string" and t._text ~= "" then
                    local lines = math.ceil(t:GetStringWidth() / f._width)
                    out[#out + 1] = { y = f._points[1].y, h = 12 * lines, text = t._text,
                                      box = f._height }
                end
            end
        end
        return out
    end""")
    return py(a.g.MILE_ITEM_COLUMN())


def test_a_wrapped_item_names_cell_is_as_tall_as_its_text():
    def long_name(d):
        d["items"][CLOTH]["name"] = "Ein sehr langer Name eines Gegenstandes " * 3
    a = _open(_boot(1, long_name))
    tall = [b for b in _placed(a) if b["text"].count("Gegenstandes") == 3]
    assert len(tall) == 3 and all(b["box"] >= b["h"] > 12 for b in tall)


# ── the recipe list's markers ──────────────────────────────────────────────────────────────
def test_a_marker_stands_above_the_first_step_that_starts_at_or_past_it():
    a = _open(_boot(1))
    assert [r["text"] for r in list_order(a)] == [
        "Linen", "Crossing", "150", "Wool", "225", "Silk", "Rune"]


def test_the_markers_are_not_steps_and_the_rows_keep_their_order_and_clicks():
    a = _open(_boot(1))
    assert [r["label"] for r in rows(a)] == NAMES
    click_row(a, 2)
    assert [r["selected"] for r in rows(a)] == [False, False, True, False, False]
    assert _marks(a) == ["150", "225"]


def test_a_reached_milestones_marker_is_muted_as_the_steps_above_it_are():
    a = _open(_boot(150))
    assert [(r["text"], r["font"]) for r in list_order(a) if r["mark"]] == [
        ("150", "GameFontDisable"), ("225", "GameFontNormal")]


def test_nothing_in_the_recipe_list_overlaps_or_is_wider_than_it():
    a = _open(_boot(1))
    placed = list_order(a)
    for one, two in zip(placed, placed[1:]):
        assert two["y"] >= one["y"] + one["h"], two["text"]
    assert {r["w"] for r in placed} == {placed[0]["w"]}
    assert frame(a).List.Content._height >= placed[-1]["y"] + placed[-1]["h"]


def test_a_route_that_starts_past_a_milestone_or_ends_at_it_has_no_marker_there():
    def late(d):
        d["professions"]["Tailoring"]["steps"] = d["professions"]["Tailoring"]["steps"][2:3]
    a = _open(_boot(175, late))
    assert _marks(a) == []
    assert [g["to"] for g in view(a, "Tailoring")["shopping"]] == [225]


def test_switching_to_a_shorter_route_leaves_no_marker_behind():
    a = _open(_boot(1))
    assert _marks(a) == ["150", "225"]
    select(a, "Alchemy")
    assert _marks(a) == ["150"]
    assert "225" not in body(a, "List").split("\n")


# ── the routes the addon ships ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("profession", [
    "Alchemy", "Blacksmithing", "Cooking", "Enchanting", "Engineering", "First Aid",
    "Leatherworking", "Tailoring"])
def test_every_shipped_route_has_both_markers_and_its_groups_add_up(profession):
    a = _open(boot((ADDON_DIR / "Routes.lua").read_text(encoding="utf-8")), profession)
    v = view(a, profession)
    assert _marks(a) == ["150", "225"]
    assert [g["to"] for g in v["shopping"]] == [150, 225, 300]
    want = sum(r["total"] or 0 for st in v["steps"] for r in st["reagents"])
    assert sum(line["need"] for g in v["shopping"] for line in g["lines"]) == want
    longest = max(len(line["name"]) for g in v["shopping"] for line in g["lines"])
    assert longest * 7 <= 200, "every shipped item name fits the Item column on one line"
