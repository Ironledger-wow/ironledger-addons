"""Specs (ADR 0496 D2-D4, on guide snapshots since ADR 0585) for the recipe item a route step needs.

A recipe item neither sold nor listed makes an unknown recipe unobtainable, which is not a
candidate at all (ADR 0585 D4), so the "unlisted" cases below are recipes the character knows.

Ratified interface (`query_layer.route_for_profession`): each step dict gains `teaching_item`, None
for a craft no item teaches, else `{"item_id", "name", "source": "vendor"|"ah"|"unlisted",
"unit_price"}`. Candidates are the `craft_teaching_item` rows of the step's spell; the price is
the vendor price (source "vendor") else the latest scan's cheapest unit (source "ah", rounded
half up) else unpriced ("unlisted"); the cheapest priced candidate wins (ties: lower item id),
and with none priced the lowest item id. The shopping list gets one unit of the item for every
not-done step whose recipe the character does not know, at the position where the route first
uses the recipe, before that step's reagents. Hermetic (ADR 0062).
"""
from __future__ import annotations


from tests.ironledger_professions_world import (
    SCAN_TS,
    char,
    item,
    knows,
    scan,
    shop,
    skill,
    spell,
    stock,
    teach,
    vendor,
    view,
    write_guide,
)

PATTERN = 900


def _route(db, monkeypatch, tmp_path, *, rank=0, steps=None, reagents=((50, 1),)):
    """Route `1-6` over spell 1001 (reagent Linen 50 x1), recipe item 900 teaches it."""
    item(db, 50, "Linen Cloth")
    item(db, PATTERN, "Pattern: Linen Bag")
    spell(db, 1001, name="Linen Bag", reagents=list(reagents))
    write_guide(monkeypatch, tmp_path, steps or [(1, 6, 1001)])
    char(db, "A")
    skill(db, "A", rank)


def _step(db):
    return view(db)["steps"][0]


# ═══════════════════════════ D2: the teaching item on a step ═══════════════════════════


def test_a_trainer_craft_has_no_teaching_item(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    assert _step(db)["teaching_item"] is None


def test_a_vendor_sold_recipe_item_is_named_with_its_vendor_price(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    vendor(db, PATTERN, 4000)
    assert _step(db)["teaching_item"] == {
        "item_id": PATTERN, "name": "Pattern: Linen Bag", "source": "vendor", "unit_price": 4000}


def test_an_ah_listed_recipe_item_is_priced_at_the_cheapest_unit(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    scan(db, SCAN_TS, [(PATTERN, 1, 9000), (PATTERN, 1, 7000), (PATTERN, 2, 20000)])
    assert _step(db)["teaching_item"] == {
        "item_id": PATTERN, "name": "Pattern: Linen Bag", "source": "ah", "unit_price": 7000}


def test_an_ah_unit_price_rounds_half_up(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    scan(db, SCAN_TS, [(PATTERN, 2, 101)])
    assert _step(db)["teaching_item"]["unit_price"] == 51


def test_an_item_neither_sold_nor_listed_is_unlisted(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    knows(db, "A", "Linen Bag", spell_id=1001)
    assert _step(db)["teaching_item"] == {
        "item_id": PATTERN, "name": "Pattern: Linen Bag", "source": "unlisted", "unit_price": None}


def test_the_cheapest_priced_of_several_teaching_items_is_named(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    item(db, 901, "Plans: Other")
    teach(db, PATTERN, 1001)
    teach(db, 901, 1001)
    vendor(db, PATTERN, 4000)
    scan(db, SCAN_TS, [(901, 1, 2500)])
    ti = _step(db)["teaching_item"]
    assert (ti["item_id"], ti["source"], ti["unit_price"]) == (901, "ah", 2500)


def test_equally_priced_teaching_items_take_the_lower_item_id(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    item(db, 901, "Plans: Other")
    teach(db, 901, 1001)
    teach(db, PATTERN, 1001)
    vendor(db, PATTERN, 3000)
    vendor(db, 901, 3000)
    assert _step(db)["teaching_item"]["item_id"] == PATTERN


def test_a_priced_item_beats_a_lower_id_unlisted_one(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    item(db, 901, "Plans: Other")
    teach(db, PATTERN, 1001)
    teach(db, 901, 1001)
    vendor(db, 901, 3000)
    assert _step(db)["teaching_item"]["item_id"] == 901


def test_with_no_item_priced_the_lowest_item_id_is_named_unlisted(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    item(db, 901, "Plans: Other")
    teach(db, 901, 1001)
    teach(db, PATTERN, 1001)
    knows(db, "A", "Linen Bag", spell_id=1001)
    ti = _step(db)["teaching_item"]
    assert (ti["item_id"], ti["source"], ti["unit_price"]) == (PATTERN, "unlisted", None)


# ═══════════════════════════ D3: the shopping list ═══════════════════════════


def test_an_unknown_recipe_adds_one_line_before_the_steps_reagents(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    vendor(db, PATTERN, 4000)
    v = view(db)
    assert [ln["item_id"] for ln in v["shopping"]] == [PATTERN, 50]
    line = shop(v, PATTERN)
    assert (line["need"], line["have"], line["buy"]) == (1, 0, 1)
    assert (line["source"], line["unit_price"], line["cost"]) == ("vendor", 4000, 4000)
    assert line["short"] is False


def test_an_ah_recipe_line_is_priced_from_the_book(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    scan(db, SCAN_TS, [(PATTERN, 1, 7000)])
    line = shop(view(db), PATTERN)
    assert (line["source"], line["listed"], line["cost"], line["short"]) == ("ah", 1, 7000, False)


def test_a_recipe_known_by_spell_id_adds_no_line(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    knows(db, "A", "Some Name", spell_id=1001)
    assert shop(view(db), PATTERN) is None


def test_a_recipe_known_by_product_id_adds_no_line(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    spell(db, 1001, name="Linen Bag", product=100, qty=1, reagents=[(50, 1)])
    teach(db, PATTERN, 1001)
    knows(db, "A", "Bag", product=100)
    assert shop(view(db), PATTERN) is None


def test_a_recipe_two_remaining_steps_use_adds_one_line(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path, steps=[(1, 6, 1001), (6, 11, 1002), (11, 16, 1001)])
    spell(db, 1002, reagents=[(51, 1)])
    teach(db, PATTERN, 1001)
    vendor(db, PATTERN, 4000)
    lines = [ln for ln in view(db)["shopping"] if ln["item_id"] == PATTERN]
    assert len(lines) == 1 and lines[0]["need"] == 1


def test_a_step_below_the_planned_range_adds_no_recipe_line(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path, rank=6, steps=[(1, 6, 1001), (6, 11, 1002)])
    spell(db, 1002, reagents=[(51, 1)])
    teach(db, PATTERN, 1001)
    assert shop(view(db), PATTERN) is None


def test_a_held_recipe_item_counts_as_have_and_buys_nothing(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    vendor(db, PATTERN, 4000)
    stock(db, "A", PATTERN, 1)
    line = shop(view(db), PATTERN)
    assert (line["need"], line["have"], line["buy"], line["cost"]) == (1, 1, 0, 0)


def test_the_total_includes_the_recipe_line(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path)
    teach(db, PATTERN, 1001)
    vendor(db, PATTERN, 4000)
    vendor(db, 50, 10)
    v = view(db)
    assert v["total"] == 4000 + 5 * 10
    assert v["total"] == sum(ln["cost"] for ln in v["shopping"])
