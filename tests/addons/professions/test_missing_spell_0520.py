"""Specs (the professions route crash, retargeted by ADR 0585): a guide step whose spell has no
skill range in the craft catalog.

`route_for_profession` once raised TypeError on a step whose spell id had no `craft_spell` row,
taking the whole Professions page down. Since ADR 0585 D1 such a spell is simply not a candidate:
the segment it would have covered becomes a gap step (R11) with nothing to buy, the call does not
raise, and the card says no guide recipe skills up there. A spell with a `craft_spell` row but no
`craft_spell_skill` row is not a candidate either.

Hermetic (ADR 0062): the `db` fixture's schema'd temp DB and `tests/ironledger_professions_world.py`.
"""
from __future__ import annotations


from tests.ironledger_professions_world import char, item, shop, skill, spell, view, write_guide
from tests.suite_defaults import GAME

GHOST = 9999   # a spell id with no craft_spell row
NO_SKILL = 9998  # a spell with a craft_spell row and no craft_spell_skill row


def _world(db, monkeypatch, tmp_path):
    """Guide `1-6` Linen Belt (Linen Cloth x2, a real spell), `6-11` a ghost spell whose only
    trace is one reagent row (Rune Thread x1), `11-16` a spell with a row but no skill range."""
    item(db, 50, "Linen Cloth")
    item(db, 51, "Rune Thread")
    spell(db, 1001, name="Linen Belt", reagents=[(50, 2)])
    db.execute("INSERT INTO craft_spell_reagent(game, spell_id, seq, item_id, qty) "
               "VALUES(?,?,?,?,?)", (GAME, GHOST, 1, 51, 1))
    db.execute("INSERT INTO craft_spell(game, spell_id, name, source) VALUES(?,?,?,?)",
               (GAME, NO_SKILL, "No Range", "test"))
    write_guide(monkeypatch, tmp_path, [(1, 6, 1001), (6, 11, GHOST), (11, 16, NO_SKILL)])
    char(db, "A")
    skill(db, "A", 0)
    db.commit()


def test_a_spell_without_a_skill_range_is_never_a_step_and_does_not_raise(
        db, monkeypatch, tmp_path):
    """[RED] the view builds; the real spell is a step, the other two ranges are gap steps."""
    _world(db, monkeypatch, tmp_path)
    v = view(db)
    assert [(s["from"], s["to"], s["gap"], s["spell_id"]) for s in v["steps"]] == [
        (1, 6, False, 1001), (6, 16, True, None)]
    assert all(s["spell_id"] not in (GHOST, NO_SKILL) for s in v["steps"])
    assert isinstance(v["steps"][0]["expected_crafts"], int)


def test_the_needs_leave_out_the_spells_without_a_range(db, monkeypatch, tmp_path):
    """[RED] the shopping list holds the real step's Linen Cloth and not the ghost's Rune Thread."""
    _world(db, monkeypatch, tmp_path)
    v = view(db)
    assert shop(v, 50) is not None
    assert shop(v, 51) is None
