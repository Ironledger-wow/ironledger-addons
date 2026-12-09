"""ADR 0418 -- Legacy challenge progress is captured per character, Lua addon side (red phase,
ADR 0139).

Ratified interface (the red plan binds):

  * `Ironledger_Capture` writes the challenge progress walk into
    `Ironledger_CaptureDB.chars["<realm>.<name>"].legacyChallenges =
    {ts, challenges = {[id] = {completed, wasEarnedByMe, month?, day?, year? (only when
    completed), earnedBy? (only a non-empty string), criteria = {[n] = {completed,
    quantity}}}}}`, wholesale overwrite per capture, per character. The ROOT
    `Ironledger_CaptureDB.legacyChallenges` is never written.
  * `SCHEMA_VERSION` rises by one (a `>=` ratchet here, the 0419 race-id bump shares the next
    number: whichever lands first takes it).
  * The `ADDON_LOADED` cutover sweep DELETES a root `legacyChallenges` of any type outright,
    unconditionally and idempotently (not gated by the version stamp); per-character
    sections are untouched.
  * Triggers and the `legacyArmed()` gate are unchanged (login plus the shared debounce on
    `RECEIVED_ACHIEVEMENT_LIST`, `ACHIEVEMENT_EARNED`, `CRITERIA_UPDATE`).

Harness additions this pass: `set_legacy_challenges(..., earned_by=)` (the 14th
`GetAchievementInfo` return, passed through verbatim) and `legacy_challenges(realm, name)` reading
the CHARACTER's section.

Tags: [RED] fails today because the feature is missing (the progress still lands on the root,
`earnedBy` is never read, the sweep trims instead of deleting, SCHEMA_VERSION is 106); [GUARD]
passes today and must stay green. Hermetic (ADR 0062): the real addon under the mock client.
"""
from __future__ import annotations

import sqlite3

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import GAME, REALM


def _boot(**kw):
    return load_addon(client="forever", ironledger_walk=True, **kw)


def _categories(a):
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])


def _section(a, name="Bob"):
    return a.char(REALM, name).get("legacyChallenges")


def _read(a, name="Bob"):
    """The character's own flattened section; a missing one is the feature being absent."""
    section = a.legacy_challenges(REALM, name)
    assert section is not None, f"chars[{REALM}.{name}].legacyChallenges was never written"
    return section


def _walk_definitions(a):
    """Run Ironledger_Walk's `legacy_challenges` walk to done (the ingest's definitions half)."""
    a.set_legacy_constants()
    a.g.Ironledger_Walk.startKind("legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "done"
    return a.ironledger_walk_walk("legacy_challenges")


# == per-character location ================================================================

def test_challenge_progress_is_written_on_the_character_not_the_root():
    """[RED] D1: the progress lands in `chars[realm.name].legacyChallenges` (no name, text,
    points or category: those are Ironledger_Walk's) and the root section is absent."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [
        {"id": 64283, "name": "Played in the WoW: Forever Beta", "completed": True,
         "was_earned_by_me": True, "month": 10, "day": 11, "year": 26, "points": 16,
         "criteria": []},
        {"id": 728, "name": "Explore Orgrimmar", "completed": False,
         "criteria": [{"text": "Orgrimmar", "completed": True, "quantity": 1, "required": 1,
                       "type": 43, "asset_id": 100}]}])
    a.login()
    a.flush_timers()

    assert a.db().get("legacyChallenges") is None
    section = a.char(REALM, "Bob")["legacyChallenges"]
    assert isinstance(section["ts"], (int, float))
    ch = _read(a)["challenges"]
    assert ch[64283] == {"completed": True, "wasEarnedByMe": True, "month": 10, "day": 11,
                         "year": 26, "criteria": []}
    assert ch[728]["completed"] is False and ch[728]["wasEarnedByMe"] is False
    assert ch[728]["criteria"] == [{"completed": True, "quantity": 1, "text": "Orgrimmar", "asset": 100}]
    for row in ch.values():
        for definition in ("name", "description", "icon", "points", "category", "index"):
            assert definition not in row


def test_earned_by_is_stored_when_a_nonempty_string():
    """[RED] D1: `GetAchievementInfo`'s 14th return is persisted as `earnedBy`, beside the
    account's `completed` and this character's own `wasEarnedByMe`."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [{"id": 62353, "name": "Explore Durotar", "completed": True,
                                 "was_earned_by_me": False, "earned_by": "Cabbage",
                                 "month": 10, "day": 11, "year": 26, "criteria": []}])
    a.login()
    a.flush_timers()

    row = _read(a)["challenges"][62353]
    assert row["earnedBy"] == "Cabbage"
    assert row["wasEarnedByMe"] is False
    assert row["completed"] is True


def test_addon_earnedby_stored_only_when_nonempty_string():
    """[RED] D1: a nil, empty-string or non-string `earnedBy` leaves the key absent; only a
    non-empty string is stored."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [
        {"id": 1, "name": "nil", "completed": True, "earned_by": None, "criteria": []},
        {"id": 2, "name": "empty", "completed": True, "earned_by": "", "criteria": []},
        {"id": 3, "name": "number", "completed": True, "earned_by": 5, "criteria": []},
        {"id": 4, "name": "text", "completed": True, "earned_by": "Cabbage", "criteria": []}])
    a.login()
    a.flush_timers()

    ch = _read(a)["challenges"]
    for cid in (1, 2, 3):
        assert "earnedBy" not in ch[cid], cid
    assert ch[4]["earnedBy"] == "Cabbage"


def test_addon_incomplete_challenge_has_no_date_but_keeps_flags():
    """[RED] D1: month/day/year are written only when completed (a stale client date on an
    incomplete challenge is dropped); both flags are still stored."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [{"id": 7, "name": "Open", "completed": False,
                                 "was_earned_by_me": False, "month": 9, "day": 9, "year": 9,
                                 "criteria": []}])
    a.login()
    a.flush_timers()

    assert _read(a)["challenges"][7] == {
        "completed": False, "wasEarnedByMe": False, "criteria": []}


def test_schema_version_is_108():
    """[RED] The addon's `SCHEMA_VERSION` rises by one past 0419's 107 (a ratchet) and a login
    stamps it."""
    assert SCHEMA_VERSION >= 108
    a = load_addon(client="forever")
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION


# == per-character state ===================================================================

def test_addon_two_characters_keep_separate_progress():
    """[RED] D1: a second character of the same file writes its own section and never
    overwrites the first's (one challenge, two different answers)."""
    a = _boot(player_name="Bob")
    _categories(a)
    a.set_legacy_challenges(1, [{"id": 100, "name": "Shared", "completed": True,
                                 "was_earned_by_me": True, "criteria": []}])
    a.login()
    a.flush_timers()

    b = _boot(player_name="Binkbonk", saved_vars={"Ironledger_CaptureDB": a.db()})
    _categories(b)
    b.set_legacy_challenges(1, [{"id": 100, "name": "Shared", "completed": True,
                                 "was_earned_by_me": False, "criteria": []}])
    b.login()
    b.flush_timers()

    assert _read(b, "Bob")["challenges"][100]["wasEarnedByMe"] is True
    assert _read(b, "Binkbonk")["challenges"][100]["wasEarnedByMe"] is False
    assert b.db().get("legacyChallenges") is None


def test_addon_recapture_replaces_wholesale_dropping_vanished_challenge():
    """[RED] D1: a later walk overwrites the whole section (a challenge the client no longer
    returns is gone) and `ts` does not go backwards."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [
        {"id": 100, "name": "A", "completed": False, "criteria": []},
        {"id": 200, "name": "B", "completed": False, "criteria": []}])
    a.login()
    a.flush_timers()
    first = _read(a)
    assert set(first["challenges"]) == {100, 200}

    a.set_legacy_challenges(1, [{"id": 100, "name": "A", "completed": False, "criteria": []}])
    a.fire("CRITERIA_UPDATE")
    a.flush_timers()
    second = _read(a)
    assert set(second["challenges"]) == {100}
    assert second["ts"] >= first["ts"]


def test_addon_unready_category_list_leaves_prior_char_section():
    """[RED] D1/0375 D5: an empty `GetCategoryList()` (not loaded yet) writes nothing and the
    character's prior section stays exactly as it was."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [{"id": 100, "name": "A", "completed": True, "criteria": []}])
    a.login()
    a.flush_timers()
    before = _read(a)
    assert before is not None and set(before["challenges"]) == {100}

    a.set_legacy_categories([])
    a.fire("CRITERIA_UPDATE")
    a.flush_timers()
    assert _read(a) == before


def test_addon_unreadable_index_and_criteria_error_skip_only_that_item():
    """[RED] D1/0375 D5: an unreadable achievement index is skipped, a criteria read that
    raises yields an empty list for that challenge only, and the rest is written."""
    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [
        {"id": 1, "name": "gone", "completed": False, "unreadable": True, "criteria": []},
        {"id": 2, "name": "boom", "completed": False, "criteria": "error"},
        {"id": 3, "name": "fine", "completed": True,
         "criteria": [{"text": "x", "completed": True, "quantity": 2, "required": 2}]}])
    a.login()
    a.flush_timers()

    ch = _read(a)["challenges"]
    assert set(ch) == {2, 3}
    assert ch[2]["criteria"] == []
    assert ch[3]["criteria"] == [{"completed": True, "quantity": 2, "text": "x"}]


def test_achievement_events_rewrite_only_the_logged_in_characters_section():
    """[RED] D1 (triggers unchanged): three trigger fires inside one debounce window settle as
    one walk into the logged-in character's section; another character's section and the
    root are untouched."""
    a = _boot(player_name="Bob")
    _categories(a)
    a.set_legacy_challenges(1, [{"id": 728, "name": "Explore Durotar", "completed": False,
                                 "criteria": [{"text": "Orgrimmar", "completed": False,
                                              "quantity": 0, "required": 1, "type": 43}]}])
    a.login()
    a.flush_timers()
    other = {"ts": 5, "challenges": {728: {"completed": True, "wasEarnedByMe": True,
                                           "criteria": {1: {"completed": True, "quantity": 1}}}}}
    db = a.db()
    db["chars"][f"{REALM}.Zed"] = {"realm": REALM, "name": "Zed", "legacyChallenges": other}

    b = _boot(player_name="Bob", saved_vars={"Ironledger_CaptureDB": db})
    _categories(b)
    b.set_legacy_challenges(1, [{"id": 728, "name": "Explore Durotar", "completed": True,
                                 "was_earned_by_me": True, "month": 10, "day": 11, "year": 26,
                                 "criteria": [{"text": "Orgrimmar", "completed": True,
                                              "quantity": 1, "required": 1, "type": 43}]}])
    b.login()
    b.flush_timers()
    b.fire("CRITERIA_UPDATE")
    b.fire("ACHIEVEMENT_EARNED", 728)
    b.fire("CRITERIA_UPDATE")
    b.flush_timers()

    bob = _read(b, "Bob")["challenges"][728]
    assert bob["completed"] is True and bob["wasEarnedByMe"] is True
    assert bob["criteria"] == [{"completed": True, "quantity": 1, "text": "Orgrimmar"}]
    assert b.char(REALM, "Zed")["legacyChallenges"] == other
    assert b.db().get("legacyChallenges") is None


# == the ADDON_LOADED cutover sweep ========================================================

def _swept(db):
    return load_addon(client="forever", saved_vars={"Ironledger_CaptureDB": db})


def _root_with(value, v=106):
    return {"v": v, "chars": {f"{REALM}.Bob": {"realm": REALM, "name": "Bob", "level": 10}},
            "legacyChallenges": value}


def test_cutover_sweep_deletes_root_legacy_challenges_outright():
    """[RED] D1: a leftover root section (a v106 file) is deleted whole at ADDON_LOADED, not
    trimmed, and a second boot over the result changes nothing."""
    db = _root_with({"ts": 5, "challenges": {77: {
        "completed": True, "wasEarnedByMe": True,
        "criteria": {1: {"completed": True, "quantity": 2}}}}})
    db["legacyPoints"] = {1: {"ts": 1, "earned": 16, "outOf": 81, "cap": 16}}
    db["chars"][f"{REALM}.Bob"]["legacyBuild"] = {"ts": 5}
    a = _swept(db)
    assert "legacyChallenges" not in a.db()
    assert a.db()["legacyPoints"][1]["earned"] == 16
    assert a.db()["chars"][f"{REALM}.Bob"]["legacyBuild"] == {"ts": 5}
    assert "legacyChallenges" not in a.db()["chars"][f"{REALM}.Bob"]   # nothing migrated

    snapshot = a.db()
    assert _swept(snapshot).db() == snapshot


@pytest.mark.parametrize("junk", [
    "junk", 3, True, {}, {"challenges": "junk", "categories": 3}, {"ts": 1}],
    ids=["string", "number", "bool", "empty-table", "malformed-table", "ts-only"])
def test_cutover_sweep_deletes_root_non_table_and_malformed_forms(junk):
    """[RED for the table forms, may already pass for the non-table ones] D1: the root
    section is removed whatever its type or shape, without a Lua error."""
    a = _swept(_root_with(junk))
    assert "legacyChallenges" not in a.db()
    assert a.error_handler_calls() == []


def test_cutover_sweep_leaves_per_character_section_alone():
    """[RED] (the root half; the character half is an invariant) D1: the sweep never touches `chars[...].legacyChallenges`, whatever the root
    section holds; only the root one goes."""
    section = {"ts": 9, "challenges": {77: {"completed": True, "wasEarnedByMe": True,
                                            "criteria": {1: {"completed": True,
                                                             "quantity": 1}}}}}
    db = _root_with({"ts": 5, "challenges": {}})
    db["chars"][f"{REALM}.Bob"]["legacyChallenges"] = section
    a = _swept(db)
    assert a.db()["chars"][f"{REALM}.Bob"]["legacyChallenges"] == section
    assert "legacyChallenges" not in a.db()


def test_cutover_sweep_runs_when_version_already_current():
    """[RED] D1: the sweep is not gated by the version stamp: a file already stamped with the
    current version that still holds a root section is cleaned at ADDON_LOADED."""
    a = _swept(_root_with({"ts": 5, "challenges": {}}, v=SCHEMA_VERSION))
    assert "legacyChallenges" not in a.db()


# == the real ingest reads what the real addon wrote =======================================

def test_addon_output_round_trips_through_the_real_ingest(tmp_path, monkeypatch):
    """[RED] D1/D2 end to end: the Ironledger_Walk definitions and the Ironledger_Capture file the
    real addon produced land through the real ingest as definition rows plus per-character
    progress rows, and nothing account-wide."""
    from ironledger.ingest.capture.legacy import ingest
    from ironledger.store.paths import SCHEMA_PATH
    from tests.ingest_runner_helpers import forbid_config, with_facts

    forbid_config(monkeypatch, tmp_path)

    a = _boot()
    _categories(a)
    a.set_legacy_challenges(1, [
        {"id": 728, "name": "Explore Durotar", "completed": True, "was_earned_by_me": True,
         "month": 10, "day": 11, "year": 26,
         "criteria": [{"text": "Orgrimmar", "completed": True, "quantity": 1, "required": 1,
                       "type": 43, "asset_id": 262},
                      {"text": "Razor Hill", "completed": False, "quantity": 0, "required": 1,
                       "type": 43, "asset_id": 263}]},
        {"id": 62012, "name": "150 Alchemy Skill", "completed": False,
         "criteria": [{"text": "Alchemy", "completed": False, "quantity": 75,
                       "required": 150, "type": 7}]}])
    walk = _walk_definitions(a)
    a.login()
    a.flush_timers()

    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_PATH.read_text())
    ingest(conn, with_facts({"walks": {"legacy_challenges": walk}}, account="A#1"), GAME)
    ingest(conn, with_facts(a.db(), account="A#1"), GAME)

    assert conn.execute("SELECT COUNT(*) FROM account_legacy_challenge").fetchone()[0] == 2
    assert conn.execute(
        "SELECT realm, name, challenge_id, completed, was_earned_by_me "
        "FROM character_legacy_challenge ORDER BY challenge_id").fetchall() == [
        (REALM, "Bob", 728, 1, 1), (REALM, "Bob", 62012, 0, 0)]
    assert conn.execute(
        "SELECT ordinal, completed, quantity FROM character_legacy_criterion "
        "WHERE challenge_id = 728 ORDER BY ordinal").fetchall() == [(1, 1, 1), (2, 0, 0)]
