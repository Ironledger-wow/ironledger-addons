"""RED-phase specs (ADR 0552, amending 0550) for a route's coloured shopping list:
`query_layer.route_for_profession` shopping lines gain `"quality"`.

Every test is [RED] against the shipping state. Hermetic (ADR 0062).
"""
from __future__ import annotations


from tests.ironledger_professions_world import char, item, shop, skill, spell, view, write_guide


# ═══════════════════════════ the shopping line's quality ═══════════════════════════


def test_a_shopping_line_carries_its_items_quality(db, monkeypatch, tmp_path):
    item(db, 50, "Linen Cloth", quality="Rare")
    spell(db, 1001, name="Linen Belt", reagents=[(50, 2)])
    write_guide(monkeypatch, tmp_path, [(1, 6, 1001)])
    char(db, "A")
    skill(db, "A", 0)
    db.commit()
    assert shop(view(db), 50)["quality"] == "Rare"


def test_a_shopping_line_of_an_unknown_item_has_no_quality(db, monkeypatch, tmp_path):
    spell(db, 1001, name="Linen Belt", reagents=[(60, 2)])
    write_guide(monkeypatch, tmp_path, [(1, 6, 1001)])
    char(db, "A")
    skill(db, "A", 0)
    db.commit()
    line = shop(view(db), 60)
    assert line is not None and line["quality"] is None
