"""RED phase (red-phase, ADR 0139) authoring ADR 0369 D1 -- the addon captures the
player's sex with the profile.

Ratified interface: `entry()` sets `c["sex"] = UnitSex("player")` verbatim and bare
(unguarded, like `UnitRace`), immediately after `c["race"]`. A nil answer writes no key;
the value is overwritten on every capture (latest-wins). `SCHEMA_VERSION` 71 -> 72.
`UnitSex` joins ADR 0321's accessor registry (the `all_absent` profile's `api` list).

Drives the real addon through the `player_sex=` / `sex=` plumbing this pass adds to
`tests/wow_addon_harness.py`. Fails today because `entry()` writes no `["sex"]` key.

Hermetic (ADR 0062).
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import REALM


@pytest.mark.parametrize("sex", [2, 3])
def test_entry_captures_sex_verbatim_male_and_female(sex):  # [RED]
    a = load_addon(player_sex=sex)
    a.fire("PLAYER_LOGIN")
    got = a.char()["sex"]
    assert got == sex
    assert isinstance(got, (int, float)) and not isinstance(got, bool)


@pytest.mark.parametrize("sex", [1, 7])
def test_entry_stores_any_client_integer_verbatim(sex):  # [RED]
    a = load_addon(player_sex=sex)
    a.fire("PLAYER_LOGIN")
    assert a.char()["sex"] == sex


def test_entry_records_no_sex_key_when_unit_has_none():  # [GUARD]
    a = load_addon()
    a.fire("PLAYER_LOGIN")
    assert "sex" not in a.char()


def test_sex_is_captured_beside_race_without_disturbing_it():  # [RED]
    a = load_addon(player_race="Orc", player_sex=2)
    a.fire("PLAYER_LOGIN")
    assert a.char()["race"] == "Orc"
    assert a.char()["sex"] == 2


def test_sex_is_stable_across_captures_in_one_session():  # [RED]
    a = load_addon(player_race="Orc", player_sex=2)
    a.login()
    assert a.char().get("sex") == 2
    a.bag_update()
    assert a.char().get("sex") == 2
    a.logout()
    assert a.char().get("sex") == 2


def _reboot_with_db(prior_db, **kw):
    a = load_addon(**kw)
    a.g.Ironledger_CaptureDB = a._py_to_lua(prior_db)
    return a


def test_stored_sex_survives_a_fresh_addon_boot():  # [RED]
    a1 = load_addon(player_race="Orc", player_sex=2)
    a1.login()
    prior = a1.db()
    a2 = _reboot_with_db(prior, player_race="Orc", player_sex=2)
    assert a2.char().get("sex") == 2
    a2.login()
    assert a2.char().get("sex") == 2
    assert a2.char().get("race") == "Orc"


def test_relog_with_a_changed_answer_overwrites_stored_sex():  # [RED]
    a1 = load_addon(player_sex=3)
    a1.login()
    prior = a1.db()
    prior["chars"][f"{REALM}.Bob"]["sex"] = 3  # present even before the feature lands
    a2 = _reboot_with_db(prior, player_sex=2)
    a2.login()
    assert a2.char()["sex"] == 2


def test_all_absent_client_still_captures_sex():  # [RED]
    # UnitSex is a core accessor present on every client (ADR 0321 registry): the
    # all_absent profile lists it beside UnitRace, so the bare read resolves.
    a = load_addon(client="all_absent", player_sex=3)
    a.deliver("PLAYER_LOGIN")
    assert a.char()["sex"] == 3


def test_schema_version_is_at_least_72():  # [RED]
    assert SCHEMA_VERSION >= 72, (
        f"Ironledger_Capture.lua SCHEMA_VERSION is {SCHEMA_VERSION}, expected at least 72 "
        "(ADR 0369 bumps 71 -> 72)")
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
