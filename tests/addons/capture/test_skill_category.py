"""Host-side specs for ADR 0373 D1: Ironledger_Capture records each skill's
`skillLineCategoryID` as `category` beside `rank`, `max` and `id`, on the C_SkillInfo
(Forever) arm only.

RED phase (red-phase agent, ADR 0139). Drives the real, unmodified addon through
`tests/wow_addon_harness.py` and asserts on the emitted `Ironledger_CaptureDB`. The shared
druid fixture's exact dicts (with `category`) are pinned in `tests/addons/capture/test_modern_skills.py`
and `tests/addons/capture/test_skill_line_id.py`, amended for this ADR; this file holds the new cases.

Binding interface: `skills[<name>] = {rank=, max=, id=, category=}` (category 11 or 9 are the
only values that reach `skills`); the legacy (Era) arm stays exactly `{rank, max}`;
`weapon_skills` keep exactly `{rank, max}`; `SCHEMA_VERSION` 72 -> 73 (pinned as a floor).
"""
from __future__ import annotations


from tests.addons.capture.test_modern_skills import _EXPECTED_WEAPON_SKILLS, _stage_druid_fixture
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


def test_comprehension_poisons_lockpicking_are_captured_with_category_9():
    """[RED] The three skills the ADR is about already pass the 11/9 filter; they now
    round-trip with their id and category."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(3012, "Comprehension", rank=1, max_rank=75, category_id=9)
    a.set_modern_skill_line(40, "Poisons", rank=10, max_rank=75, category_id=9)
    a.set_modern_skill_line(633, "Lockpicking", rank=15, max_rank=75, category_id=9)

    a.login()

    assert a.char()["skills"] == {
        "Comprehension": {"rank": 1, "max": 75, "id": 3012, "category": 9},
        "Poisons": {"rank": 10, "max": 75, "id": 40, "category": 9},
        "Lockpicking": {"rank": 15, "max": 75, "id": 633, "category": 9},
    }


def test_child_line_never_donates_its_category_in_either_walk_order():
    """[RED] A duplicate child line carrying a different category (9) never supplies the
    category of its category-11 parent, whichever order the walk meets them."""
    parent = dict(rank=9, max_rank=75, category_id=11, parent_skill_line_id=0)
    child = dict(rank=50, max_rank=75, category_id=9, parent_skill_line_id=171)

    a = load_addon(client="forever")
    a.set_modern_skill_line(171, "Alchemy", **parent)
    a.set_modern_skill_line(2937, "Alchemy", **child)
    a.login()

    b = load_addon(client="forever")
    b.set_modern_skill_line(2937, "Alchemy", **child)
    b.set_modern_skill_line(171, "Alchemy", **parent)
    b.login()

    expected = {"Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11}}
    assert a.char()["skills"] == expected
    assert b.char()["skills"] == expected


def test_resnapshot_and_reload_keep_category_and_drop_a_vanished_skill():
    """[RED] A SKILL_LINES_CHANGED re-snapshot replaces the facet wholesale (Alchemy gone,
    Comprehension at its new rank, category intact), and /reload plus login keeps it."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(3012, "Comprehension", rank=1, max_rank=75, category_id=9)
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11)
    a.login()

    a.clear_modern_skills()
    a.set_modern_skill_line(3012, "Comprehension", rank=2, max_rank=75, category_id=9)
    a.skill_lines_changed()
    expected = {"Comprehension": {"rank": 2, "max": 75, "id": 3012, "category": 9}}
    assert a.char()["skills"] == expected

    a.reload()
    a.login()

    assert a.char()["skills"] == expected


def test_off_scope_categories_are_still_not_captured_as_skills():
    """[GUARD] Recording the category must not widen the filter: category 12 and the
    harness default 0 produce no skills row, and a weapon (category 6) stays exactly
    {rank, max} in weapon_skills."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(9001, "Mystery", rank=5, max_rank=10, category_id=12)
    a.set_modern_skill_line(555, "NoCat", rank=3, max_rank=75)
    a.set_modern_skill_line(173, "Daggers", rank=1, max_rank=30, category_id=6)

    a.login()

    assert a.char().get("skills", {}) == {}
    assert a.weapon_skills() == {"Daggers": {"rank": 1, "max": 30}}


def test_weapon_skills_unchanged_beside_the_category_capture():
    """[GUARD] On the druid fixture the weapon rows keep exactly {rank, max}."""
    a = load_addon(client="forever")
    _stage_druid_fixture(a)

    a.login()

    assert a.weapon_skills() == _EXPECTED_WEAPON_SKILLS


def test_addon_schema_version_is_at_least_73():
    """[RED] The category capture bumped SCHEMA_VERSION 72 -> 73, stamped into the DB
    (pinned as a floor: later ADRs bump it again)."""
    a = load_addon(client="forever")
    _stage_druid_fixture(a)

    a.login()

    assert SCHEMA_VERSION >= 73
    assert a.db()["v"] == SCHEMA_VERSION
