"""Specs (ADR 0543, on guide snapshots since ADR 0585): a route recipe opens the Item page of what it crafts.

D1: every `route_for_profession` step carries a public `product_id` (the spell's
`craft_spell.product_id`; None for an enchant). D2: a step card's
title is an Item page link (`item_href(product_id)`, `itip route-recipe`, `data-iid`, same tab)
when `product_id` is set, and today's Wowhead spell link when it is None. (ADR 0592 removed the
card's "Learned from" teaching link.) [GUARD] tests pass today and must stay green.

Hermetic (ADR 0062): the `db` fixture and `tests/ironledger_professions_world.py`.
"""
from __future__ import annotations


from tests.ironledger_professions_world import char, item, skill, spell, view, write_guide


def _step(db, spell_id):
    return next(s for s in view(db)["steps"] if s["spell_id"] == spell_id)


def _belt_world(db, monkeypatch, tmp_path):
    """Route 1-6 Linen Belt (product Green Cloak 200, Linen Cloth x2). Character A at skill 0."""
    item(db, 50, "Linen Cloth")
    item(db, 200, "Green Cloak", quality="Uncommon")
    spell(db, 1001, name="Linen Belt", product=200, qty=1, reagents=[(50, 2)])
    write_guide(monkeypatch, tmp_path, [(1, 6, 1001)])
    char(db, "A")
    skill(db, "A", 0)
    db.commit()


def _enchant_world(db, monkeypatch, tmp_path):
    item(db, 50, "Rune of X")
    spell(db, 2001, name="Enchant Bracer", product=None, reagents=[(50, 1)])
    write_guide(monkeypatch, tmp_path, [(1, 6, 2001)])
    char(db, "A")
    skill(db, "A", 0)
    db.commit()


# ═══════════════════════════ D1: the query layer ═══════════════════════════


def test_a_crafting_step_carries_its_products_item_id(db, monkeypatch, tmp_path):
    """[RED] D1: a step whose spell creates an item exposes that item id as product_id."""
    _belt_world(db, monkeypatch, tmp_path)
    step = _step(db, 1001)
    assert step["product_id"] == 200


def test_an_enchant_step_has_product_id_none(db, monkeypatch, tmp_path):
    """[RED] D1: a spell with a NULL product yields product_id None, the key still present."""
    _enchant_world(db, monkeypatch, tmp_path)
    step = _step(db, 2001)
    assert "product_id" in step
    assert step["product_id"] is None


def test_every_step_in_every_state_carries_product_id(db, monkeypatch, tmp_path):
    """[RED] D1: product_id is public on current and remaining steps alike."""
    item(db, 50, "Linen Cloth")
    item(db, 200, "Cloak A")
    item(db, 201, "Cloak B")
    spell(db, 1001, name="One", product=200, qty=1, reagents=[(50, 1)])
    spell(db, 1002, name="Two", product=201, qty=1, reagents=[(50, 1)])
    spell(db, 1003, name="Three", reagents=[(50, 1)])
    write_guide(monkeypatch, tmp_path, [(1, 6, 1001), (6, 11, 1002), (11, 16, 1003)])
    char(db, "A")
    skill(db, "A", 8)
    db.commit()
    rows = [(s["spell_id"], s["state"], s["product_id"]) for s in view(db)["steps"]]
    assert rows == [(1002, "current", 201), (1003, "remaining", None)]
