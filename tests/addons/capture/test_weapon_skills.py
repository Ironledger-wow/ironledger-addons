"""Host-side specs for the Ironledger_Capture ``["weapon_skills"]`` capture facet (ADRs
0169/0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert on
what it writes to ``Ironledger_CaptureDB``. Under ADR 0169 the addon's ``snapshotSkills()``
walk additionally collects the lines under the **"Weapon Skills"** header into a NEW
latest-wins facet on each character's record, alongside the existing ``["skills"]``
(professions / secondary skills) facet it already writes:

    Ironledger_CaptureDB.chars["Realm.Name"].weapon_skills = {
        ["One-Handed Swords"] = { rank = 45, max = 65 },
        ["Daggers"]           = { rank = 60, max = 65 },
        ...
    }

Interface FORMALIZED for the implementer (binding — see the agent return note):
  * NEW facet ``["weapon_skills"]`` on the char record: the SAME name-keyed
    ``{<skill>: {rank, max}}`` shape as ``["skills"]`` (no per-entry timestamp — the char
    record's own top-level ``ts`` carries the capture stamp, mirroring ``["skills"]``),
    but collecting the rows under the "Weapon Skills" header instead of the profession
    headers.
  * Same triggers as ``["skills"]``: PLAYER_LOGIN + SKILL_LINES_CHANGED, same one-walk
    header expansion (collapsed "Weapon Skills" header expanded before reading).
  * rank/max coerce to 0 when GetSkillLineInfo returns nil (``rank or 0``), mirroring
    ``["skills"]``.
  * No Weapon Skills header → ``["weapon_skills"] = {}`` (present, empty), mirroring how
    ``["skills"]`` yields ``{}`` with no profession headers.
  * ``SCHEMA_VERSION`` bumps 39 → 40.

Why every NEW-facet spec reds for the right reason (feature absent):
  * Today ``snapshotSkills()`` filters the skill-line walk to the profession headers only,
    so no ``["weapon_skills"]`` section is ever written → ``a.weapon_skills()`` is ``None``
    and every content/empty assertion reds against the absent facet.
  * ``SCHEMA_VERSION`` is still 39, so the ``>= 40`` version assert reds.

The two ``["skills"]``-facet guards (professions still captured, weapon lines never
polluting ``["skills"]``) pass on today's addon by construction — they are the regression
guard the green phase must keep green while it adds the sibling facet (ADR 0169 Option C:
"extends, not replaces, the skills facet").
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

WEAPON_HEADER = "Weapon Skills"          # ADR 0169 enUS header the walk collects under
PROFESSIONS = "Professions"
SECONDARY = "Secondary Skills"


# ── schema version ─────────────────────────────────────────────────────────────
def test_schema_version_bumped_to_at_least_40():
    """ADR 0169 bumps the addon ``SCHEMA_VERSION`` 39 → 40 for the ``["weapon_skills"]``
    facet. Pinned as ``>= 40`` (the ADR 0122 ratchet-pin idiom) so it reds now (the addon
    still stamps 39) yet never drags on a later facet's bump. ``login()`` writes the DB via
    the capture cascade, so the top-level ``["v"]`` is observable."""
    a = load_addon()
    a.login()
    assert a.db().get("v") >= 40, (
        f"Ironledger_CaptureDB['v'] = {a.db().get('v')!r} (derived SCHEMA_VERSION "
        f"= {SCHEMA_VERSION}); ADR 0169 requires >= 40")


# ── happy path: capture the Weapon Skills lines ────────────────────────────────
def test_login_captures_weapon_skill_line_with_rank_and_max():
    """PLAYER_LOGIN captures a line under the "Weapon Skills" header into ``["weapon_skills"]``
    with its rank + max, in the same ``{rank, max}`` shape as ``["skills"]``."""
    a = load_addon()
    a.set_modern_skill_line(43, "One-Handed Swords", rank=45, max_rank=65, category_id=6)
    a.login()
    assert a.weapon_skills() == {"One-Handed Swords": {"rank": 45, "max": 65}}


def test_login_captures_all_weapon_lines_with_1h_and_2h_distinct():
    """Every line under the Weapon Skills header is captured. The game names 1H and 2H
    trainings SEPARATELY (ADR 0169), so "One-Handed Swords" and "Two-Handed Swords" land as
    two distinct keys — never coalesced."""
    a = load_addon()
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.set_modern_skill_line(43, "One-Handed Swords", rank=45, max_rank=65, category_id=6)
    a.set_modern_skill_line(55, "Two-Handed Swords", rank=20, max_rank=65, category_id=6)
    a.set_modern_skill_line(45, "Bows", rank=10, max_rank=65, category_id=6)
    a.login()
    assert a.weapon_skills() == {
        "Daggers": {"rank": 60, "max": 65},
        "One-Handed Swords": {"rank": 45, "max": 65},
        "Two-Handed Swords": {"rank": 20, "max": 65},
        "Bows": {"rank": 10, "max": 65},
    }


def test_single_weapon_line_boundary():
    """The single-line boundary: a character who has trained exactly one weapon type gets a
    one-entry facet (not a bare scalar, not the worn line unioned in — capture is raw)."""
    a = load_addon()
    a.set_modern_skill_line(162, "Unarmed", rank=5, max_rank=65, category_id=6)
    a.login()
    assert a.weapon_skills() == {"Unarmed": {"rank": 5, "max": 65}}


# ── cross-facet isolation (ADR 0169 Option C: extend, don't pollute) ───────────
def test_weapon_skills_excludes_profession_and_secondary_lines():
    """Profession ("Professions") and secondary-skill ("Secondary Skills") lines are NOT
    collected into ``["weapon_skills"]`` — only the weapon line is. Reds now: the facet is
    absent (None), so it fails the exact-equality against the single expected weapon entry."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=150, category_id=11)
    a.set_modern_skill_line(129, "First Aid", rank=150, max_rank=150, category_id=9)
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.login()
    assert a.weapon_skills() == {"Daggers": {"rank": 60, "max": 65}}


def test_skills_facet_excludes_weapon_lines():
    """REGRESSION GUARD (existing facet, passes on today's addon): the weapon lines must NOT
    leak into the existing ``["skills"]`` facet — its consumers (professions card, recipe
    joins, skill-up economics) treat every row as a profession (ADR 0169 Option B rejection).
    ``["skills"]`` holds only the profession + secondary lines."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=150, category_id=11)
    a.set_modern_skill_line(129, "First Aid", rank=150, max_rank=150, category_id=9)
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.set_modern_skill_line(43, "One-Handed Swords", rank=45, max_rank=65, category_id=6)
    a.login()
    assert a.char().get("skills") == {
        "Mining": {"rank": 74, "max": 150, "id": 186, "category": 11},
        "First Aid": {"rank": 150, "max": 150, "id": 129, "category": 9},
    }


def test_both_facets_populated_from_the_same_login():
    """Both facets are written by the ONE login walk (ADR 0169 "same header-walk"): the
    professions land in ``["skills"]`` AND the weapon lines land in ``["weapon_skills"]``,
    from a single PLAYER_LOGIN. Reds now on the ``["weapon_skills"]`` half (absent facet)
    while the ``["skills"]`` half already holds."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=150, category_id=11)
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.login()
    assert a.char().get("skills") == {"Mining": {"rank": 74, "max": 150, "id": 186, "category": 11}}
    assert a.weapon_skills() == {"Daggers": {"rank": 60, "max": 65}}


def test_lines_under_other_headers_land_in_neither_facet():
    """Lines under headers that are NEITHER a profession header NOR "Weapon Skills" (e.g.
    "Languages", "Class Skills") appear in neither facet — armor proficiencies / languages /
    class skills stay out of scope (ADR 0169 Decision). The legit weapon line is still the
    sole ``["weapon_skills"]`` entry, and the off-scope line is absent from ``["skills"]``."""
    a = load_addon()
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.set_modern_skill_line(98, "Common", rank=300, max_rank=300, category_id=10)
    a.set_modern_skill_line(95, "Defense", rank=100, max_rank=105, category_id=7)
    a.login()
    assert a.weapon_skills() == {"Daggers": {"rank": 60, "max": 65}}
    assert "Common" not in (a.char().get("skills") or {})
    assert "Defense" not in (a.char().get("skills") or {})


# ── collapsed header (one-walk expansion) ──────────────────────────────────────
def test_collapsed_weapon_header_still_captured():
    """A COLLAPSED "Weapon Skills" header hides its child rows from the skill window until the
    walk expands it (the live client's real behavior). ADR 0169 keeps ``["skills"]``'s
    "same one-walk expansion", so a collapsed weapon header must still yield its lines."""
    a = load_addon()
    a.set_modern_skill_line(6, WEAPON_HEADER, is_header=True, is_collapsed=True)   # children hidden until the walk expands
    a.set_modern_skill_line(43, "One-Handed Swords", rank=45, max_rank=65, category_id=6)
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.login()
    assert a.weapon_skills() == {
        "One-Handed Swords": {"rank": 45, "max": 65},
        "Daggers": {"rank": 60, "max": 65},
    }


# ── SKILL_LINES_CHANGED: latest-wins refresh ───────────────────────────────────
def test_skill_lines_changed_refreshes_weapon_rank_latest_wins():
    """SKILL_LINES_CHANGED refreshes ``["weapon_skills"]`` latest-wins, identical to
    ``["skills"]`` (ADR 0169 same triggers): after training One-Handed Swords 45 → 46, the
    facet shows the NEW rank once the event fires."""
    a = load_addon()
    a.set_modern_skill_line(43, "One-Handed Swords", rank=45, max_rank=65, category_id=6)
    a.login()                                   # captures rank 45
    a.set_modern_skill_line(43, "One-Handed Swords", rank=46, max_rank=65, category_id=6)   # a training point bought
    a.skill_lines_changed()
    assert a.weapon_skills() == {"One-Handed Swords": {"rank": 46, "max": 65}}


def test_skill_lines_changed_captures_newly_trained_weapon_type():
    """A weapon type trained for the FIRST TIME appears in the facet on SKILL_LINES_CHANGED,
    not only at the next login — the motivating case (buying a training mid-leveling changes
    the answer) fires immediately."""
    a = load_addon()
    a.set_modern_skill_line(173, "Daggers", rank=60, max_rank=65, category_id=6)
    a.login()                                   # only Daggers known at login
    a.set_modern_skill_line(43, "One-Handed Swords", rank=1, max_rank=65, category_id=6)    # just trained
    a.skill_lines_changed()
    assert a.weapon_skills() == {
        "Daggers": {"rank": 60, "max": 65},
        "One-Handed Swords": {"rank": 1, "max": 65},
    }


# ── edges: empty facet + nil safety ────────────────────────────────────────────
def test_no_weapon_header_yields_empty_facet():
    """A character with NO "Weapon Skills" header (e.g. only professions) gets a present-but-
    EMPTY ``["weapon_skills"] = {}`` — mirroring how ``["skills"]`` yields ``{}`` with no
    profession headers (the sibling-facet convention). Reds now: the section is unwritten
    (``None``), which is not ``{}``."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=150, category_id=11)
    a.set_modern_skill_line(129, "First Aid", rank=150, max_rank=150, category_id=9)
    a.login()
    assert a.weapon_skills() == {}


def test_nil_rank_and_max_coerce_to_zero():
    """GetSkillLineInfo returning nil rank/max lands as 0s (``rank or 0``), mirroring the
    ``["skills"]`` facet's nil-safety — a weapon line with unreadable rank/max is captured as
    ``{rank: 0, max: 0}`` rather than dropped or erroring."""
    a = load_addon()
    a.set_modern_skill_line(176, "Thrown", rank=None, max_rank=None, category_id=6)   # nil rank, nil max
    a.login()
    assert a.weapon_skills() == {"Thrown": {"rank": 0, "max": 0}}
