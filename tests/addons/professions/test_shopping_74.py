"""The shopping list (#74, this repository's ADR 0010 D5).

It is the reagents of the remaining steps, each step's reagents times its expected crafts from
the current skill on, in route order of first need, summed per item within each
milestone's group (ADR 0014, `test_milestones_17.py`), less what every character of
this realm and faction holds. A reagent is listed as the recipe names it, never expanded into
what makes it. A step with no expected crafts (it turns grey before its end) adds nothing: its
number of crafts is not known. No price, no total, no badge.
"""
from __future__ import annotations

import re

from tests.addons.professions.support import (
    ALCHEMY, TAILORING, body, boot, cells, compute_calls, hide, hovers, select, shopping_lines,
    show, spy_compute, step_crafts, texts, view,
)


def _needs(v):
    return [(x["item_id"], x["need"]) for x in shopping_lines(v)]


# ── what it lists (D5.1) ───────────────────────────────────────────────────────────────────
def test_the_list_is_each_remaining_steps_reagents_times_its_crafts_in_route_order():
    s0, s1, s2 = (step_crafts("Alchemy", i, f) for i, f in ((0, 1), (1, 60), (2, 125)))
    v = view(boot(skills={ALCHEMY: 1}), "Alchemy")
    assert _needs(v) == [(2447, s0 + s1), (3371, s0), (2450, s1), (3372, s1 + s2), (3356, s2)]


def test_the_list_counts_from_the_skill_inside_the_current_step():
    s1, s2 = step_crafts("Alchemy", 1, 70), step_crafts("Alchemy", 2, 125)
    v = view(boot(skills={ALCHEMY: 70}), "Alchemy")
    assert _needs(v) == [(2447, s1), (2450, s1), (3372, s1 + s2), (3356, s2)]


def test_an_untrained_profession_lists_the_whole_route():
    assert view(boot(), "Alchemy")["shopping"] == view(boot(skills={ALCHEMY: 1}), "Alchemy")["shopping"]


def test_a_reagent_with_a_quantity_multiplies_it():
    v = view(boot(skills={TAILORING: 1}), "Tailoring")
    assert shopping_lines(v)[0]["item_id"] == 2589
    assert shopping_lines(v)[0]["need"] == 24 * 2       # 1-25 all orange: 24 crafts, 2 cloth each


# ── need, have, still to get (D5.1) ────────────────────────────────────────────────────────
def test_each_line_is_need_have_and_still_to_get():
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4, 3371: 500})
    v = view(a, "Alchemy")
    pea = shopping_lines(v)[0]
    assert (pea["name"], pea["have"], pea["get"], pea["done"]) == (
        "Peacebloom", 4, pea["need"] - 4, False)
    vial = shopping_lines(v)[1]
    assert (vial["have"], vial["get"], vial["done"]) == (500, 0, True)


def test_the_window_shows_need_have_get_and_a_held_line_as_done():
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4, 3371: 500})
    a.run_slash("/professions")
    shown = [t for t in texts(a, "Shopping")]
    for head in ("Shopping List", "Item", "Need", "Have", "Get"):
        assert head in [re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", t) for t in shown], head
    need = shopping_lines(view(a, "Alchemy"))[0]["need"]
    plain = body(a, "Shopping").split("\n")
    assert "Peacebloom" in plain and str(need) in plain and str(need - 4) in plain
    assert "Done" in plain
    have = [c for c in cells(a, "Shopping") if c["text"] == "0"]
    assert have and all(c["font"] == "GameFontDisable" for c in have)


# ── a reagent the route makes is listed as itself (D5.2) ───────────────────────────────────
def test_a_reagent_made_by_a_route_step_is_listed_and_never_expanded():
    s0, s1 = step_crafts("Tailoring", 0, 1), step_crafts("Tailoring", 1, 25)
    v = view(boot(skills={TAILORING: 1}), "Tailoring")
    assert _needs(v) == [(2589, s0 * 2), (2996, s1 * 2), (2320, s1)]
    assert shopping_lines(v)[1]["name"] == "Bolt of Linen Cloth"


# ── no price, no total, no badge (D5.3) ────────────────────────────────────────────────────
def test_no_line_heading_or_hover_is_a_price_a_total_or_a_badge():
    a = boot(skills={TAILORING: 1}, bags={2589: 3})
    a.run_slash("/professions")
    select(a, "Tailoring")
    said = texts(a, "Shopping") + [ln for ls in hovers(a, "Shopping") for ln in ls]
    for s in said:
        assert not re.search(r"\b(total|cost|price|unit|buy|AH|DE|vendor|best|\[coin)", s,
                             re.IGNORECASE), s
    line = shopping_lines(view(a, "Tailoring"))[0]
    assert set(line) == {"item_id", "name", "quality", "need", "have", "get", "done", "holders",
                         "counted"}


def test_a_completed_route_shows_no_shopping_list():
    a = boot(skills={TAILORING: 50})
    a.run_slash("/professions")
    select(a, "Tailoring")
    assert "Shopping List" not in body(a, "Shopping")


# ── redrawing (the coalescer, Ironledger ADR 0639 D5) ──────────────────────────────────────
def test_a_burst_of_bag_changes_redraws_a_shown_window_once():
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4})
    show(a)
    spy_compute(a)
    a.set_bag_item(0, 1, 2447, 9)
    a.bag_update()
    a.bag_update()
    a.fire("SKILL_LINES_CHANGED")
    assert compute_calls(a) == 0
    a.advance(0)
    assert compute_calls(a) == 1
    assert shopping_lines(view(a, "Alchemy"))[0]["have"] == 9
    assert "9" in body(a, "Shopping").split("\n")


def test_a_hidden_window_recomputes_only_when_it_opens():
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4})
    show(a)
    hide(a)
    spy_compute(a)
    a.set_bag_item(0, 1, 2447, 9)
    a.bag_update()
    a.advance(1)
    assert compute_calls(a) == 0
    show(a)
    assert compute_calls(a) == 1
    assert "9" in body(a, "Shopping").split("\n")
