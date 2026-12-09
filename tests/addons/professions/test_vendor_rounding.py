"""A route rounds a vendor price one way: half up, from the same exact unit price its plan costs
with (the defect the in-game port, ADR 0639 D7, surfaced: the shopping list and a recipe item's
price used Python's round-half-even on the float while the plan used the exact fraction, so a
half-copper vendor price read one copper apart on one page). Hermetic (ADR 0062)."""
from __future__ import annotations

from tests.ironledger_professions_world import (char, item, shop, skill, spell, teach, vendor, view,
                                          write_guide)


def _route(db, monkeypatch, tmp_path, n):
    spell(db, 1001, name="Linen Bag", reagents=[(50, n)])
    write_guide(monkeypatch, tmp_path, [(1, 2, 1001)])  # one craft
    char(db, "A")
    skill(db, "A", 0)


def test_a_half_copper_vendor_unit_and_cost_round_half_up(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path, 5)
    vendor(db, 50, 1, stack=2)          # 0.5c a unit, 2.5c for five
    line = shop(view(db), 50)
    assert (line["source"], line["unit_price"], line["cost"]) == ("vendor", 1, 3)


def test_the_shopping_total_equals_the_step_cost_for_a_half_copper_vendor_reagent(
        db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path, 5)
    vendor(db, 50, 1, stack=2)
    v = view(db)
    assert v["total"] == v["steps"][0]["net_cost"] == 3


def test_a_half_copper_vendor_recipe_item_rounds_half_up(db, monkeypatch, tmp_path):
    _route(db, monkeypatch, tmp_path, 1)
    item(db, 900, "Pattern: Linen Bag")
    teach(db, 900, 1001)
    vendor(db, 900, 5, stack=2)         # 2.5c
    assert view(db)["steps"][0]["teaching_item"]["unit_price"] == 3
