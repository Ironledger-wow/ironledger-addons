"""Host-side specs for ADR 0365 D1: Ironledger_Capture records each profession's skill-line
id (`SkillLineAttributes.skillID`) as `id` beside `rank` and `max`, on the C_SkillInfo
(Forever) arm only.

RED phase (red-phase agent, ADR 0139). Drives the real, unmodified addon through
`tests/wow_addon_harness.py` and asserts on the emitted `Ironledger_CaptureDB`. Reuses the
measured druid fixture from `tests/addons/capture/test_modern_skills.py`.

Binding interface (red plan): `skills[<name>] = {rank=, max=, id=<skillID>}` on parent rows
only (the existing `parentSkillLineID == 0` rule); a struct with nil `skillID` yields no
`id` key and no error; the legacy (Era) arm never emits `id`; `weapon_skills` keep exactly
`{rank, max}`; `SCHEMA_VERSION` 68 -> 69.
"""
from __future__ import annotations


from tests.addons.capture.test_modern_skills import _EXPECTED_WEAPON_SKILLS, _stage_druid_fixture
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


def test_forever_login_records_skill_id_beside_rank_and_max():
    """[RED] The load-bearing capture: each parent profession row carries its skillID as
    `id`; the duplicate child rows (2937/2944/2939) never become the id."""
    a = load_addon(client="forever")
    _stage_druid_fixture(a)

    a.login()

    assert a.char()["skills"] == {
        "Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11},
        "Herbalism": {"rank": 22, "max": 75, "id": 182, "category": 11},
        "Cooking": {"rank": 4, "max": 75, "id": 185, "category": 9},
    }


def test_child_line_never_donates_its_id_in_either_walk_order():
    """[RED] A duplicate child line (non-zero parentSkillLineID, different rank) never
    supplies the id or the rank, whichever order the walk meets parent and child."""
    parent = dict(rank=9, max_rank=75, category_id=11, parent_skill_line_id=0)
    child = dict(rank=50, max_rank=75, category_id=11, parent_skill_line_id=171)

    a = load_addon(client="forever")
    a.set_modern_skill_line(171, "Alchemy", **parent)
    a.set_modern_skill_line(2937, "Alchemy", **child)
    a.login()
    parent_first = a.char()["skills"]

    b = load_addon(client="forever")
    b.set_modern_skill_line(2937, "Alchemy", **child)
    b.set_modern_skill_line(171, "Alchemy", **parent)
    b.login()
    child_first = b.char()["skills"]

    expected = {"Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11}}
    assert parent_first == expected
    assert child_first == expected


def test_nil_skill_id_omits_the_key_and_still_captures_rank():
    """[RED-or-GUARD as measured] A struct with no skillID yields no `id` key (never a
    fabricated 0), still captures rank/max, and does not error."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(None, "Herbalism", rank=5, max_rank=75, category_id=11)

    a.login()

    # ADR 0373 D1 amendment: the category is independent of the id, so it is still recorded.
    assert a.char()["skills"] == {"Herbalism": {"rank": 5, "max": 75, "category": 11}}
    assert "id" not in a.char()["skills"]["Herbalism"]


def test_skill_up_resnapshot_keeps_id_and_updates_rank():
    """[RED] A SKILL_LINES_CHANGED re-snapshot after a ding keeps the id and takes the
    new rank."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(182, "Herbalism", rank=22, max_rank=75, category_id=11)
    a.login()

    a.clear_modern_skills()
    a.set_modern_skill_line(182, "Herbalism", rank=23, max_rank=75, category_id=11)
    a.skill_lines_changed()

    assert a.char()["skills"]["Herbalism"] == {"rank": 23, "max": 75, "id": 182, "category": 11}


def test_reload_then_relogin_keeps_skill_id():
    """[RED] A /reload followed by a fresh login re-snapshots with the ids intact."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11)
    a.set_modern_skill_line(186, "Mining", rank=50, max_rank=75, category_id=11)
    a.login()

    a.reload()
    a.login()

    assert a.char()["skills"] == {
        "Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11},
        "Mining": {"rank": 50, "max": 75, "id": 186, "category": 11},
    }


def test_weapon_skills_shape_unchanged_by_id_capture():
    """[GUARD] Only professions gain `id`; weapon_skills keep exactly {rank, max}."""
    a = load_addon(client="forever")
    _stage_druid_fixture(a)

    a.login()

    assert a.weapon_skills() == _EXPECTED_WEAPON_SKILLS


def test_addon_schema_version_is_at_least_69():
    """The id capture bumped the addon SCHEMA_VERSION 68 -> 69, stamped into the DB. Pinned
    as a floor: later ADRs bump it again (0336 took 70)."""
    a = load_addon(client="forever")
    _stage_druid_fixture(a)

    a.login()

    assert SCHEMA_VERSION >= 69
    assert a.db()["v"] == SCHEMA_VERSION
