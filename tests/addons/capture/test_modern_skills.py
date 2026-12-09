"""Host-side specs for ADR 0331 D3's modern skills arm (`C_SkillInfo`), classified by
`skillLineCategoryID` rather than header name/position.

RED phase (red-phase agent, ADR 0089/0139): the feature does not exist yet. These drive
the **real, unmodified** addon (`addons/Ironledger_Capture/Ironledger_Capture.lua`) through
the mock WoW client (`tests/wow_addon_harness.py`) and assert on the emitted
`Ironledger_CaptureDB["chars"][k]["skills"]` / `["weapon_skills"]` facets — the
name-keyed `{rank, max}` shape of ADRs 0116/0169.

At authoring time `snapshotSkills()` read only the bare `GetNumSkillLines`/`GetSkillLineInfo`/
`ExpandSkillHeader` globals, which are nil on Forever (measured absent), so every [RED] test
here failed on a call to a nil global.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon

# ── the measured druid fixture (ADR 0331 D3; tests/client_profiles/measurements/
#    forever_beta_1.60.1.69913_druid_professions.json's skill_lines_all, verbatim) ────────
_DRUID_HEADERS = [
    (7, "Class Skills"), (11, "Professions"), (9, "Secondary Skills"),
    (6, "Weapon Skills"), (8, "Armor Proficiencies"), (10, "Languages"),
]
_DRUID_ROWS = [
    # (skillID, name, rank, max, categoryID, parentSkillLineID)
    (574, "Balance", 1, 1, 7, 0),
    (573, "Restoration", 1, 1, 7, 0),
    (171, "Alchemy", 9, 75, 11, 0),
    (2937, "Alchemy", 9, 75, 11, 171),
    (182, "Herbalism", 22, 75, 11, 0),
    (2944, "Herbalism", 22, 75, 11, 182),
    (185, "Cooking", 4, 75, 9, 0),
    (2939, "Cooking", 4, 75, 9, 185),
    (173, "Daggers", 1, 30, 6, 0),
    (95, "Defense", 29, 30, 6, 0),
    (3014, "Feral Combat", 1, 30, 6, 0),
    (54, "Maces", 1, 30, 6, 0),
    (136, "Staves", 21, 30, 6, 0),
    (160, "Two-Handed Maces", 1, 30, 6, 0),
    (162, "Unarmed", 1, 30, 6, 0),
    (415, "Cloth", 1, 1, 8, 0),
    (414, "Leather", 1, 1, 8, 0),
    (98, "Language: Common", 300, 300, 10, 0),
    (113, "Language: Darnassian", 300, 300, 10, 0),
]

# ADR 0365 D1 amendment: the C_SkillInfo arm records each parent row's `skillID` as `id`
# beside rank/max (the child rows 2937/2944/2939 never donate theirs).
_EXPECTED_SKILLS = {
    "Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11},
    "Herbalism": {"rank": 22, "max": 75, "id": 182, "category": 11},
    "Cooking": {"rank": 4, "max": 75, "id": 185, "category": 9},
}
_EXPECTED_WEAPON_SKILLS = {
    "Daggers": {"rank": 1, "max": 30},
    "Defense": {"rank": 29, "max": 30},
    "Feral Combat": {"rank": 1, "max": 30},
    "Maces": {"rank": 1, "max": 30},
    "Staves": {"rank": 21, "max": 30},
    "Two-Handed Maces": {"rank": 1, "max": 30},
    "Unarmed": {"rank": 1, "max": 30},
}


def _stage_druid_fixture(a) -> None:
    for skill_id, name in _DRUID_HEADERS:
        a.set_modern_skill_line(skill_id, name, is_header=True)
    for skill_id, name, rank, max_rank, category_id, parent in _DRUID_ROWS:
        a.set_modern_skill_line(skill_id, name, rank=rank, max_rank=max_rank,
                                category_id=category_id, parent_skill_line_id=parent)


# ── the flagship contract test ─────────────────────────────────────────────────────────
def test_login_on_forever_profile_classifies_full_druid_fixture_into_skills_and_weapon_skills():
    """The flagship D3 contract test: staging the EXACT measured druid skill-line list (13
    non-header rows across 6 headers) and reading it through the modern C_SkillInfo arm
    classifies category 11/9 into ['skills'] and category 6 into ['weapon_skills'], skipping
    headers, duplicate children and off-scope categories, in the name-keyed {rank,max}
    shape."""
    a = load_addon(client="forever")
    _stage_druid_fixture(a)

    a.login()

    assert a.char().get("skills") == _EXPECTED_SKILLS
    assert a.weapon_skills() == _EXPECTED_WEAPON_SKILLS


# ── duplicate child lines: parent wins, order-independent ─────────────────────────────────
def test_modern_duplicate_child_line_different_rank_parent_wins():
    """D3: when a duplicate child line (non-zero parentSkillLineID) carries a DIFFERENT rank
    than its parent (a plausible stale-cache client state, not just the fixture's identical-
    rank case), the parent's value wins — the child is SKIPPED, never merged or overwritten."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11,
                            parent_skill_line_id=0)
    a.set_modern_skill_line(2937, "Alchemy", rank=50, max_rank=75, category_id=11,
                            parent_skill_line_id=171)

    a.login()

    assert a.char()["skills"] == {"Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11}}  # ADR 0365 D1


def test_modern_duplicate_child_before_parent_still_parent_wins():
    """D3 ordering-independence companion to the previous test: the walk order (child line
    appearing BEFORE its parent in the enumeration) must not change the outcome."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(2937, "Alchemy", rank=50, max_rank=75, category_id=11,
                            parent_skill_line_id=171)
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11,
                            parent_skill_line_id=0)

    a.login()

    assert a.char()["skills"] == {"Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11}}  # ADR 0365 D1


# ── category boundary ──────────────────────────────────────────────────────────────────
def test_modern_category_outside_6_9_11_lands_in_neither_facet():
    """D3 boundary: a skillLineCategoryID that is none of 6/9/11 (e.g. a hypothetical 12) is
    ignored by both facets — pinned with a synthetic id to prove the rule is an allow-list of
    exactly {6,9,11}, not merely 'skip the ids seen in the druid fixture'."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(9001, "Mystery Category", rank=5, max_rank=10, category_id=12,
                            parent_skill_line_id=0)

    a.login()

    assert a.char().get("skills", {}) == {}
    assert a.weapon_skills() == {}


# ── header rows skipped ────────────────────────────────────────────────────────────────
def test_modern_arm_skips_header_rows():
    """A row with isHeader=True never lands in either facet, even if its
    skillLineCategoryID happened to collide with 6/9/11 (it never does in practice —
    category 0 — but the skip must be by the isHeader flag, not an accidental category
    filter)."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(11, "Professions", is_header=True)
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11)

    a.login()

    assert "Professions" not in a.char().get("skills", {})
    assert a.char().get("skills") == {"Alchemy": {"rank": 9, "max": 75, "id": 171, "category": 11}}  # ADR 0365 D1


# ── collapsed header expansion ─────────────────────────────────────────────────────────
def test_modern_arm_expands_a_collapsed_header_before_reading_children():
    """A collapsed Weapon Skills header's children are still captured — the addon expands
    it first via C_SkillInfo.ExpandSkillHeader."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(6, "Weapon Skills", is_header=True, is_collapsed=True)
    a.set_modern_skill_line(173, "Daggers", rank=1, max_rank=30, category_id=6)

    a.login()

    assert a.weapon_skills() == {"Daggers": {"rank": 1, "max": 30}}


# ── nil-safety ─────────────────────────────────────────────────────────────────────────
def test_modern_arm_nil_rank_and_max_coerce_to_zero():
    """Nil-safety: a skill row with nil rank/max is
    captured as {rank:0, max:0}, never dropped or erroring."""
    a = load_addon(client="forever")
    a.set_modern_skill_line(999, "Thrown", rank=None, max_rank=None, category_id=6)

    a.login()

    assert a.weapon_skills() == {"Thrown": {"rank": 0, "max": 0}}


