"""RED phase (red-phase, ADR 0139) authoring ADR 0419 -- the addon captures the player's
numeric race id beside its token.

Ratified interface: `entry()` sets `c["race_id"] = select(3, UnitRace("player"))`, a plain
unguarded assignment immediately after `c["race"]` (entry() mutates the stored table in
place, so a nil third return REMOVES a previously stored key: latest-wins).
`SCHEMA_VERSION` 106 -> 107 (a `>=` ratchet here).

Drives the real addon through the `player_race_id=` / `race_id=` plumbing this pass adds to
`tests/wow_addon_harness.py` (UnitRace's third return).

Hermetic (ADR 0062).
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import REALM


def _is_plain_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


@pytest.mark.parametrize("rid", [95, 96])
def test_entry_captures_race_id_beside_token(rid):  # [RED]
    a = load_addon(player_race="Skyborne", player_race_id=rid)
    a.fire("PLAYER_LOGIN")
    got = a.char()["race_id"]
    assert got == rid and _is_plain_number(got)
    assert a.char()["race"] == "Skyborne"


@pytest.mark.parametrize("client", ["forever"])
def test_race_id_captured_for_a_non_skyborne(client):  # [RED]
    a = load_addon(client=client, player_race="Orc", player_race_id=2)
    a.fire("PLAYER_LOGIN")
    assert a.char()["race_id"] == 2
    assert a.char()["race"] == "Orc"


def test_entry_stores_race_id_zero_verbatim():  # [RED]
    a = load_addon(player_race="Human", player_race_id=0)
    a.fire("PLAYER_LOGIN")
    assert a.char()["race_id"] == 0


def test_no_race_id_key_when_client_returns_no_third_value():  # [GUARD]
    a = load_addon(player_race="Orc")
    a.fire("PLAYER_LOGIN")
    assert "race_id" not in a.char()
    assert a.char()["race"] == "Orc"


def test_race_id_stable_across_captures_in_one_session():  # [RED]
    a = load_addon(player_race="Skyborne", player_race_id=96)
    a.login()
    assert a.char().get("race_id") == 96
    a.bag_update()
    assert a.char().get("race_id") == 96
    a.logout()
    assert a.char().get("race_id") == 96


def _reboot_with_db(prior_db, **kw):
    a = load_addon(**kw)
    a.g.Ironledger_CaptureDB = a._py_to_lua(prior_db)
    return a


def test_race_id_survives_fresh_boot():  # [RED]
    a1 = load_addon(player_race="Skyborne", player_race_id=95)
    a1.login()
    prior = a1.db()
    a2 = _reboot_with_db(prior, player_race="Skyborne", player_race_id=95)
    assert a2.char().get("race_id") == 95
    a2.login()
    assert a2.char().get("race_id") == 95


def test_pre_bump_entry_heals_at_next_login():  # [RED]
    a1 = load_addon(player_race="Skyborne")  # no third return: a pre-bump-shaped entry
    a1.login()
    prior = a1.db()
    assert "race_id" not in prior["chars"][f"{REALM}.Bob"]
    a2 = _reboot_with_db(prior, player_race="Skyborne", player_race_id=95)
    assert "race_id" not in a2.char()
    a2.login()
    assert a2.char()["race_id"] == 95
    assert a2.db()["v"] == SCHEMA_VERSION


def test_changed_race_id_overwrites_on_next_login():  # [RED]
    a1 = load_addon(player_race="Skyborne", player_race_id=95)
    a1.login()
    prior = a1.db()
    prior["chars"][f"{REALM}.Bob"]["race_id"] = 95  # present even before the feature lands
    a2 = _reboot_with_db(prior, player_race="Skyborne", player_race_id=96)
    a2.login()
    assert a2.char()["race_id"] == 96


def test_client_with_no_third_value_clears_stored_race_id():  # [RED]
    a1 = load_addon(player_race="Skyborne")
    a1.login()
    prior = a1.db()
    prior["chars"][f"{REALM}.Bob"]["race_id"] = 95  # stored by a bumped build earlier
    a2 = _reboot_with_db(prior, player_race="Skyborne")
    a2.login()
    assert "race_id" not in a2.char()
    assert a2.char()["race"] == "Skyborne"


def test_schema_version_at_least_107():  # [RED]
    assert SCHEMA_VERSION >= 107, (
        f"Ironledger_Capture.lua SCHEMA_VERSION is {SCHEMA_VERSION}, expected at least 107 "
        "(ADR 0419 bumps 106 -> 107)")
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
