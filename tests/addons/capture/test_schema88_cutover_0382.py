"""Host-side specs for ADR 0382 issue #78, the Ironledger_Capture half of the cutover (D10, D11):
the cutover. Authored by red-phase (ADR 0139) from the synthesized plan
(`0382_78_red_plan.md`, "Ironledger_Capture after the cutover").

Ratified behaviour pinned here, driving the REAL addon through `tests/wow_addon_harness.py`:

  * Ironledger_Capture never writes `itemTooltips`, `itemTooltipSkipped`, `itemTooltipStrings`
    or `legacyTraitTooltips`; it keeps `linkTooltips` (held-item links), `legacyBuild` and
    `legacyPoints`; `Ironledger_WalkAPI` does not exist.
  * `legacyChallenges` holds PROGRESS only: `{ts, challenges = {[id] = {completed,
    wasEarnedByMe, month?, day?, year?, criteria = {{completed, quantity}}}}}`: no name,
    description, icon, points, category, index or required, and no `categories`. ADR 0431
    D1 amends the criterion shape: each criterion also keeps the client's `text` (and `asset`
    when answered), so the per-faction objective text is read from the login capture.
  * At EVERY `ADDON_LOADED` (unconditional and idempotent, so it also covers a db already
    stamped 88 that still holds a retired section) the addon deletes the four retired
    sections and the definition fields of `legacyChallenges`, keeping progress; a non-table
    junk value becomes nil.

ADR 0418 amendment: the progress section moved onto the character
(`chars[<realm>.<name>].legacyChallenges`), so the sweep no longer trims a root
`legacyChallenges` down to its progress: it DELETES the root section outright, of any type, at
every `ADDON_LOADED`. The per-character contract is pinned in
`tests/addons/capture/test_legacy_per_character_0418.py`.

Version note: the plan names the cutover's SCHEMA_VERSION 88, but the working tree's ADR 0337
vendor ledger had already taken 88 when this was authored, so the exact number is NOT pinned
here. The sweep is unconditional (not gated by the version stamp), which is what the specs
below prove; the number is the green phase's to take next free.

Tags: [RED] fails today because the feature is missing (the sections are still written, the
sweep does not exist, SCHEMA_VERSION is 87 ...); [GUARD] already holds and must stay true.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

RETIRED = ("itemTooltips", "itemTooltipSkipped", "itemTooltipStrings", "legacyTraitTooltips")
LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"


def v87_db(**extra):
    """A Ironledger_CaptureDB as schema 87 left it: every retired section populated."""
    db = {
        "v": 87,
        "chars": {"Whitemane.Bob": {"realm": "Whitemane", "name": "Bob", "level": 10,
                                    "legacyBuild": {"ts": 5}}},
        "itemTooltips": {"69913": {100: {"lines": {1: {"left": "x"}}}}},
        "itemTooltipSkipped": {"69913": {101: "unstable"}},
        "itemTooltipStrings": {"69913": {"values": {"A": "b"}, "missing": {1: "C"}}},
        "legacyTraitTooltips": {20: {1: {"build": "69913", "lines": {1: {"left": "y"}}}}},
        "linkTooltips": {"69913": {"item:4566": {1: {"left": "z"}}}},
        "legacyPoints": {1: {"ts": 1, "earned": 16, "outOf": 81, "cap": 16}},
    }
    db.update(extra)
    return db


def v87_challenges():
    return {"ts": 9,
            "categories": {1: {"id": 1, "name": "Legacy", "parent": 0}},
            "challenges": {
                77: {"category": 1, "index": 1, "name": "Slay", "description": "Kill it",
                     "icon": 5, "points": 10, "completed": True, "month": 3, "day": 4,
                     "year": 26, "wasEarnedByMe": True,
                     "criteria": {1: {"text": "boar", "completed": True, "quantity": 3,
                                      "required": 3}}},
                78: {"category": 1, "index": 2, "name": "Dig", "description": "d", "icon": 6,
                     "points": 5, "completed": False, "wasEarnedByMe": False,
                     "criteria": {1: {"text": "hole", "completed": False, "quantity": 0,
                                      "required": 1}}}}}


PROGRESS_77 = {"completed": True, "month": 3, "day": 4, "year": 26, "wasEarnedByMe": True,
               "criteria": {1: {"completed": True, "quantity": 3, "text": "boar"}}}
PROGRESS_78 = {"completed": False, "wasEarnedByMe": False,
               "criteria": {1: {"completed": False, "quantity": 0, "text": "hole"}}}


def boot(db, **kw):
    return load_addon(client="forever", saved_vars={"Ironledger_CaptureDB": db}, **kw)


# ══════════════════════════════════════════════════════════════════════════════
# Version and the removed engine
# ══════════════════════════════════════════════════════════════════════════════
def test_a_login_stamps_the_current_schema_version_over_the_swept_db():
    """[GUARD] D11: the swept db is stamped with the addon's SCHEMA_VERSION on login (the
    number itself is the green phase's: see the module note)."""
    a = boot(v87_db())
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION


def test_ironledger_capture_has_no_walk_api():
    """[RED] D2/D10: Ironledger_Capture no longer walks, on every client."""
    a = load_addon(client="forever")
    a.login()
    assert a.g.Ironledger_WalkAPI is None


# ══════════════════════════════════════════════════════════════════════════════
# The sweep at ADDON_LOADED (D11)
# ══════════════════════════════════════════════════════════════════════════════
def test_addon_loaded_deletes_the_four_retired_sections_and_keeps_everything_else():
    """[RED] D11: before any login the four sections are gone; links, points, builds and the
    characters are exactly as saved."""
    a = boot(v87_db())
    db = a.db()
    for gone in RETIRED:
        assert gone not in db, gone
    assert db["linkTooltips"] == {"69913": {"item:4566": {1: {"left": "z"}}}}
    assert db["legacyPoints"][1]["earned"] == 16
    assert db["chars"]["Whitemane.Bob"]["legacyBuild"] == {"ts": 5}
    assert db["chars"]["Whitemane.Bob"]["name"] == "Bob"


def test_addon_loaded_deletes_the_root_challenges_section_outright():
    """[RED] D10/D11 (amended by ADR 0418 D1): a root `legacyChallenges` is retired whole, the
    progress with the definition fields; nothing is kept at the root and nothing is migrated
    onto a character."""
    a = boot(v87_db(legacyChallenges=v87_challenges()))
    assert "legacyChallenges" not in a.db()
    assert "legacyChallenges" not in a.db()["chars"]["Whitemane.Bob"]


def test_the_sweep_runs_on_a_db_already_stamped_current_that_still_holds_a_retired_section():
    """[RED] D11: the sweep is unconditional (not gated by the version stamp), so a db already
    stamped with the current version but holding a leftover retired section or a root
    `legacyChallenges` is cleaned at ADDON_LOADED."""
    db = v87_db(legacyChallenges=v87_challenges())
    db["v"] = SCHEMA_VERSION
    a = boot(db)
    got = a.db()
    for gone in RETIRED:
        assert gone not in got, gone
    assert "legacyChallenges" not in got


def test_the_sweep_is_idempotent_and_a_second_boot_changes_nothing():
    """[RED] D11: booting again over the swept db re-creates nothing and alters nothing."""
    first = boot(v87_db(legacyChallenges=v87_challenges()))
    snapshot = first.db()
    assert "itemTooltips" not in snapshot       # the sweep did run
    second = boot(snapshot)
    assert second.db() == snapshot
    third = boot(second.db())
    assert third.db() == snapshot


@pytest.mark.parametrize("extra,absent", [
    ({"itemTooltips": "junk", "itemTooltipStrings": 7, "legacyTraitTooltips": 5}, RETIRED),
    ({"legacyChallenges": "junk"}, ("legacyChallenges",)),
], ids=["junk-retired-sections", "junk-challenges"])
def test_the_sweep_tolerates_non_table_junk_by_removing_it(extra, absent):
    """[RED] D11: a retired section holding a non-table, or a non-table `legacyChallenges`, is
    removed without raising."""
    a = boot(v87_db(**extra))
    for gone in absent:
        assert gone not in a.db(), gone
    assert a.error_handler_calls() == []


def test_the_sweep_deletes_a_root_challenges_section_whatever_its_contents_are_junk():
    """[RED] D11 (amended by ADR 0418 D1): `{challenges = 'junk', categories = 3}` is deleted
    whole, with no Lua error."""
    a = boot(v87_db(legacyChallenges={"challenges": "junk", "categories": 3}))
    assert "legacyChallenges" not in a.db()
    assert a.error_handler_calls() == []


def test_a_db_with_none_of_the_sections_boots_unchanged():
    """[GUARD] D11: a db that never had the sections gets none created."""
    a = boot({"v": 87, "chars": {}})
    for gone in RETIRED:
        assert gone not in a.db()
    assert "legacyChallenges" not in a.db()


# ══════════════════════════════════════════════════════════════════════════════
# What Legacy.lua captures afterwards (D10)
# ══════════════════════════════════════════════════════════════════════════════
def stage_legacy(a):
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 11, 16, 5)
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_nodes(1188, [{"node_id": 110301, "active_rank": 1, "max_ranks": 5,
                               "entry_id": 500010, "spell_id": 12345}])
    a.set_trait_entry_tooltip(500010, 1, [{"leftText": "t"}])
    a.set_legacy_categories([{"id": 1, "name": "Legacy", "parent": 0}])
    a.set_legacy_challenges(1, [
        {"id": 77, "name": "Slay", "description": "d", "icon": 5, "points": 10,
         "completed": True, "month": 3, "day": 4, "year": 26, "was_earned_by_me": True,
         "criteria": [{"text": "boar", "completed": True, "quantity": 3, "required": 3}]},
        {"id": 78, "name": "Dig", "description": "d", "icon": 6, "points": 5,
         "completed": False, "was_earned_by_me": False,
         "criteria": [{"text": "hole", "completed": False, "quantity": 0, "required": 1}]}])


def test_legacy_capture_writes_challenge_progress_only():
    """[RED] D10 (amended by ADR 0418 D1 and ADR 0431 D1): the challenge capture records, on the
    CHARACTER, completion, date, who earned it and the criteria's completed, quantity and text,
    and none of the definition (no name, description, icon, points, category, index or a
    criterion's required); the root section is never written."""
    a = load_addon(client="forever")
    stage_legacy(a)
    a.login()
    a.flush_timers()
    got = a.char()["legacyChallenges"]
    assert got["challenges"] == {77: PROGRESS_77, 78: PROGRESS_78}
    assert "categories" not in got
    assert "legacyChallenges" not in a.db()


def test_legacy_capture_reads_and_writes_no_node_text_but_keeps_build_and_points():
    """[RED] D10: no `GetTraitEntry` read and no `legacyTraitTooltips`, while `legacyBuild`
    still lists the taken node at its rank and `legacyPoints` is still appended."""
    a = load_addon(client="forever")
    stage_legacy(a)
    a.login()
    a.flush_timers()
    assert a.trait_entry_tooltip_calls() == []
    assert "legacyTraitTooltips" not in a.db()
    nodes = a.legacy_build()["trees"][1188]["nodes"]
    assert [(n["nodeId"], n["rank"]) for n in nodes] == [(110301, 1)]
    assert [(r["earned"], r["outOf"], r["cap"]) for r in a.legacy_points()] == [(16, 81, 16)]


def test_link_activity_writes_only_linktooltips():
    """[RED] D10: a held-item link is captured into `linkTooltips` and nothing else: no
    walked section appears, whatever the link's fate."""
    a = load_addon(client="forever")
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [{"leftText": "Quarterstaff"}])
    a.login()
    a.flush_tickers()
    a.flush_tickers()
    assert list(a.link_tooltips("69913")) == ["item:4566::::::::16:1490:::1:12918"]
    for gone in RETIRED:
        assert gone not in a.db(), gone
