"""ADR 0431 -- a Legacy objective's text is kept per faction, Lua addon side (red phase, ADR 0139).

Ratified interface (the red plan binds): `Legacy.lua` `readCriteriaProgress` writes
`chars[realm.name].legacyChallenges.challenges[id].criteria[n] = {completed, quantity, text?,
asset?}`: `text` is the 1st `GetAchievementCriteriaInfo` return only when a non-secret
non-empty string, `asset` the 8th only when a non-secret number (a bool is not a number);
otherwise the key is absent. `criteriaType` and `required` are NOT written. `SCHEMA_VERSION`
rises past 0430's 109 (a `>= 110` ratchet; the orchestrator bumps the literal).

Harness additions this pass: `set_legacy_challenges` criteria take `text_by_faction`,
`asset_by_faction` (answered per mock faction) and `secret_text` / `secret_asset`.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today.
"""
from __future__ import annotations

import sqlite3

from ironledger.store.paths import SCHEMA_PATH
from tests.ingest_runner_helpers import forbid_config, with_facts
from tests.suite_defaults import REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

FROSTWOLF = "Reach exalted reputation with the Frostwolf Clan"
STORMPIKE = "Reach exalted reputation with the Stormpike Guard"


def _boot(**kw):
    a = load_addon(client="forever", ironledger_walk=True, **kw)
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    return a


def _stage_av(a):
    """Master of Alterac Valley, one objective whose text and asset differ per faction."""
    a.set_legacy_challenges(1, [{
        "id": 62046, "name": "Master of Alterac Valley", "completed": False,
        "criteria": [{"text": "unused", "completed": False, "quantity": 100,
                      "required": 42000, "type": 243,
                      "text_by_faction": {"Horde": FROSTWOLF, "Alliance": STORMPIKE},
                      "asset_by_faction": {"Horde": 729, "Alliance": 730}}]}])


def _capture(a):
    a.login()
    a.flush_timers()


def _criteria(a, name="Bob", challenge_id=62046):
    section = a.legacy_challenges(REALM, name)
    assert section is not None, f"chars[{REALM}.{name}].legacyChallenges was never written"
    return section["challenges"][challenge_id]["criteria"]


def test_addon_criterion_text_and_asset_kept_in_character_section():
    """[RED] D1: the 1st (text) and 8th (asset) returns ride beside completed/quantity; the
    criterion's type and required count stay the walk's."""
    a = _boot()
    a.set_faction("Horde")
    a.set_legacy_challenges(1, [{
        "id": 62046, "name": "Master of Alterac Valley", "completed": False,
        "criteria": [{"text": FROSTWOLF, "completed": False, "quantity": 100,
                      "required": 42000, "type": 243, "asset_id": 729}]}])
    _capture(a)

    crit = _criteria(a)
    assert crit == [{"completed": False, "quantity": 100, "text": FROSTWOLF, "asset": 729}]
    assert "type" not in crit[0] and "required" not in crit[0]


def test_addon_two_factions_store_their_own_text_and_asset():
    """[RED] The same objective read by a Horde and an Alliance character stores each
    faction's own answer on its own character, with that character's faction recorded."""
    a = _boot()
    a.set_faction("Horde")
    _stage_av(a)
    _capture(a)

    b = load_addon(client="forever", ironledger_walk=True, player_name="Binkbonk",
                   saved_vars={"Ironledger_CaptureDB": a.db()})
    b.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    b.set_faction("Alliance")
    _stage_av(b)
    _capture(b)

    assert b.char(REALM, "Bob")["faction"] == "Horde"
    assert b.char(REALM, "Binkbonk")["faction"] == "Alliance"
    assert _criteria(b, "Bob") == [
        {"completed": False, "quantity": 100, "text": FROSTWOLF, "asset": 729}]
    assert _criteria(b, "Binkbonk") == [
        {"completed": False, "quantity": 100, "text": STORMPIKE, "asset": 730}]


def test_addon_criterion_without_text_or_asset_keeps_the_old_two_key_shape():
    """[RED] A nil or empty text and a nil asset leave both keys absent; a real text and
    asset are kept (so the first two rows prove the rule, the third that it is not blanket)."""
    a = _boot()
    a.set_faction("Horde")
    a.set_legacy_challenges(1, [{"id": 3, "name": "Three", "criteria": [
        {"text": None, "completed": True, "quantity": 2, "required": 2},
        {"text": "", "completed": False, "quantity": 0, "required": 1},
        {"text": "Orgrimmar", "completed": False, "quantity": 0, "required": 1,
         "asset_id": 262}]}])
    _capture(a)

    assert _criteria(a, challenge_id=3) == [
        {"completed": True, "quantity": 2},
        {"completed": False, "quantity": 0},
        {"completed": False, "quantity": 0, "text": "Orgrimmar", "asset": 262}]


def test_addon_text_and_asset_stored_only_when_nonsecret_valid_types():
    """[RED] A number text, a bool/string asset or a secret value leaves the key absent; a
    zero asset is a number and is kept."""
    a = _boot()
    a.set_faction("Horde")
    base = {"completed": True, "quantity": 1, "required": 1}
    a.set_legacy_challenges(1, [{"id": 9, "name": "Hygiene", "criteria": [
        dict(base, text=7, asset_id=True),
        dict(base, text="ok0", asset_id=0),
        dict(base, text="ok1", asset_id="x"),
        dict(base, text="ok2", asset_id=5, secret_text=True),
        dict(base, text="ok3", asset_id=5, secret_asset=True)]}])
    _capture(a)

    assert _criteria(a, challenge_id=9) == [
        {"completed": True, "quantity": 1},
        {"completed": True, "quantity": 1, "text": "ok0", "asset": 0},
        {"completed": True, "quantity": 1, "text": "ok1"},
        {"completed": True, "quantity": 1, "asset": 5},
        {"completed": True, "quantity": 1, "text": "ok3"}]
    assert a.error_handler_calls() == []


def test_addon_neutral_faction_still_captures_text_unfiltered():
    """[RED] A nil `UnitFactionGroup` writes faction 'Neutral' and the text anyway: dropping
    the character is the ingest's job."""
    a = _boot()
    a.set_faction(None)
    a.set_legacy_challenges(1, [{"id": 4, "name": "Four", "criteria": [
        {"text": "Orgrimmar", "completed": False, "quantity": 0, "required": 1,
         "asset_id": 262}]}])
    _capture(a)

    assert a.char(REALM, "Bob")["faction"] == "Neutral"
    assert _criteria(a, challenge_id=4)[0]["text"] == "Orgrimmar"


def test_addon_text_recaptured_on_trigger_and_replaced_wholesale():
    """[RED] A later trigger burst rewrites the section: a reworded text replaces the old and
    a vanished criterion is gone."""
    a = _boot()
    a.set_faction("Horde")
    a.set_legacy_challenges(1, [{"id": 5, "name": "Five", "criteria": [
        {"text": "A", "asset_id": 1}, {"text": "B", "asset_id": 2}]}])
    _capture(a)
    assert [c.get("text") for c in _criteria(a, challenge_id=5)] == ["A", "B"]

    a.set_legacy_challenges(1, [{"id": 5, "name": "Five", "criteria": [
        {"text": "A2", "asset_id": 11}]}])
    a.fire("CRITERIA_UPDATE")
    a.flush_timers()

    assert _criteria(a, challenge_id=5) == [
        {"completed": False, "quantity": 0, "text": "A2", "asset": 11}]


def test_addon_criteria_read_that_raises_still_yields_empty_criteria_beside_text():
    """[RED] The pcall boundary is kept: an erroring challenge reads no criteria while its
    sibling keeps its text."""
    a = _boot()
    a.set_faction("Horde")
    a.set_legacy_challenges(1, [
        {"id": 6, "name": "Boom", "criteria": "error"},
        {"id": 7, "name": "Fine", "criteria": [{"text": "Fine text", "asset_id": 3}]}])
    _capture(a)

    assert _criteria(a, challenge_id=6) == []
    assert _criteria(a, challenge_id=7)[0]["text"] == "Fine text"


def test_addon_schema_version_rises_past_0430():
    """[RED] SCHEMA_VERSION is at least 110 (0430 takes 109) and a login stamps it."""
    a = load_addon(client="forever")
    a.login()
    assert SCHEMA_VERSION >= 110
    assert a.db()["v"] == SCHEMA_VERSION


def test_addon_output_round_trips_into_the_faction_table(monkeypatch, tmp_path):
    """[RED] The real addon file from a Horde and an Alliance character, through the real
    ingest, fills `account_legacy_criterion_faction` under each character's faction."""
    from ironledger.ingest.capture.legacy import ingest

    forbid_config(monkeypatch, tmp_path)
    a = _boot()
    a.set_faction("Horde")
    _stage_av(a)
    _capture(a)
    b = load_addon(client="forever", ironledger_walk=True, player_name="Binkbonk",
                   saved_vars={"Ironledger_CaptureDB": a.db()})
    b.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    b.set_faction("Alliance")
    _stage_av(b)
    _capture(b)

    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_PATH.read_text())
    ingest(conn, with_facts(b.db(), account="A#1"), "wow_classic_beta")

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "account_legacy_criterion_faction" in tables, "the faction table does not exist"
    rows = conn.execute(
        "SELECT faction, challenge_id, ordinal, text, asset_id, account "
        "FROM account_legacy_criterion_faction ORDER BY faction").fetchall()
    assert rows == [("Alliance", 62046, 1, STORMPIKE, 730, "A#1"),
                    ("Horde", 62046, 1, FROSTWOLF, 729, "A#1")]
