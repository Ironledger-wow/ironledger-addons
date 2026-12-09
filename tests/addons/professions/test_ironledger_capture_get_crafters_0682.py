"""ADR 0682 D5 -- Ironledger_Capture's reader `GetCrafters(skillLineId, spellId, productId, exclude)`
(red phase, ADR 0139).

It answers an array of `{name, rank, known}` for every character of the logged-in character's
realm id and faction, OTHER than the logged-in one and not a key of `exclude`, with a captured
skills row whose `id` is the line; `known` is true when its captured recipes hold the spell id or
the product id in a section whose `professionID` is the line. Sorted by name; junk arguments
answer an empty table; a read never writes the saved variables. `Ironledger_Capture.GetCrafters`
does not exist yet, so each spec reds on that missing function.
"""
from __future__ import annotations

import pytest

from tests.ironledger_professions_lua import py, seed_other_character, set_skills
from tests.suite_defaults import REALM_ID
from tests.wow_addon_harness import _to_py, load_addon

MINING, ALCHEMY = 186, 171
SPELL, PRODUCT = 3902, 2840


def boot():
    a = load_addon(client="forever")
    a.set_time(1_700_000_000)
    a.login()
    return a


def crafters(a, line=MINING, spell=SPELL, product=PRODUCT, exclude=None):
    ex = a.lua.table_from({n: True for n in exclude}) if exclude else None
    return py(a.g.Ironledger_Capture.GetCrafters(line, spell, product, ex))


def rows(got):
    return [(r["name"], r["rank"], r["known"]) for r in got]


def smith(a, name, *, rank=79, known=((SPELL, 0),), line=MINING, **kw):
    """An alt with a Mining row and, for each `(spell, product)`, a recipe in the Mining section."""
    seed_other_character(a, name, skills={line: ("Mining", rank)},
                         recipes={"Mining": (line, list(known))} if known else None, **kw)


def test_a_character_with_the_skill_row_is_listed_with_its_rank_and_whether_it_knows_the_recipe():
    """[RED] Amy (rank 79, knows the spell) and Bea (rank 40, knows nothing) are both crafters of
    line 186: Bea is listed unknown, with her rank."""
    a = boot()
    smith(a, "Amy")
    smith(a, "Bea", rank=40, known=())
    assert rows(crafters(a)) == [("Amy", 79, True), ("Bea", 40, False)]


def test_a_character_without_a_skill_row_on_the_line_is_not_listed_even_knowing_the_spell():
    """[RED] Cal has the recipe in a Mining section but no Mining skills row (or a row of another
    line): not a crafter."""
    a = boot()
    seed_other_character(a, "Cal", skills={ALCHEMY: ("Alchemy", 150)},
                         recipes={"Mining": (MINING, [(SPELL, 0)])})
    assert crafters(a) == [] or not crafters(a)


def test_known_by_spell_id_or_by_product_id():
    """[RED] Dee holds only the product id (a TradeSkill row), Eve only the spell id; each is known."""
    a = boot()
    smith(a, "Dee", known=[(0, PRODUCT)])
    smith(a, "Eve", known=[(SPELL, 0)])
    assert rows(crafters(a)) == [("Dee", 79, True), ("Eve", 79, True)]


def test_known_only_counts_inside_the_section_of_that_professions_line():
    """[RED] Fay holds the spell and product ids in an Alchemy section (professionID 171) while her
    Mining row is rank 79: listed, known false."""
    a = boot()
    seed_other_character(a, "Fay", skills={MINING: ("Mining", 79), ALCHEMY: ("Alchemy", 150)},
                         recipes={"Alchemy": (ALCHEMY, [(SPELL, PRODUCT)])})
    assert rows(crafters(a)) == [("Fay", 79, False)]


def test_a_null_spell_or_product_id_matches_on_the_other():
    """[RED] With the product id nil only the spell id is looked for, and the reverse."""
    a = boot()
    smith(a, "Gus", known=[(SPELL, 0)])
    assert rows(crafters(a, product=None)) == [("Gus", 79, True)]
    assert rows(crafters(a, spell=None)) == [("Gus", 79, False)]


def test_scope_the_other_faction_other_realm_and_the_logged_in_character_are_left_out():
    """[RED] Hordie (Horde), Elsewhere (another realm id) and the logged-in character's own live
    Mining row are not in the answer."""
    a = boot()
    set_skills(a, {MINING: ("Mining", 300)})
    smith(a, "Hordie", faction="Horde")
    smith(a, "Elsewhere", realm_id=REALM_ID + 1)
    smith(a, "Amy")
    assert rows(crafters(a)) == [("Amy", 79, True)]


def test_exclude_names_are_left_out():
    """[RED] A name that is a key of `exclude` (a hidden character) is not listed."""
    a = boot()
    smith(a, "Amy")
    smith(a, "Hid")
    assert rows(crafters(a, exclude=["Hid"])) == [("Amy", 79, True)]


def test_the_answer_is_sorted_by_name():
    """[RED] Zed was seeded first, Amy and Cyd after: the answer runs Amy, Cyd, Zed (Bob is the harness's logged-in character)."""
    a = boot()
    for n in ("Zed", "Amy", "Cyd"):
        smith(a, n)
    assert [r[0] for r in rows(crafters(a))] == ["Amy", "Cyd", "Zed"]


@pytest.mark.parametrize("line", [None, "186", 0, -1, 1.5])
def test_a_junk_skill_line_answers_an_empty_table(line):
    """[RED] A nil, string, zero, negative or fractional line id answers `{}` without an error."""
    a = boot()
    smith(a, "Amy")
    got = a.g.Ironledger_Capture.GetCrafters(line, SPELL, PRODUCT)
    assert got is not None and not py(got)


def test_get_crafters_does_not_write_the_saved_variables():
    """[RED] A read leaves Ironledger_CaptureDB as it was."""
    a = boot()
    smith(a, "Amy")
    before = _to_py(a.g.Ironledger_CaptureDB)
    crafters(a)
    crafters(a, line=None)
    assert _to_py(a.g.Ironledger_CaptureDB) == before
