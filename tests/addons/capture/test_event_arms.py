"""Host-side specs for ADR 0355 (arm selection): registration and the 0353 report.

Interface under test (D1, D8, 0353 R5):
  * `PARTY_KILL` and `UNIT_DIED` register statically; `COMBAT_LOG_EVENT_UNFILTERED` is never
    registered (Forever restricts it).
  * `xp_gains.mobLevel` and `world_kills` need `event:UNIT_DIED`, `event:PARTY_KILL`,
    `event:CHAT_MSG_COMBAT_XP_GAIN`, `GetTime`, `UnitGUID`, `UnitLevel` (and `UnitName` for the
    census); `deaths.killer` needs `C_DeathRecap.GetRecapEvents` and `C_Spell.GetSpellName`.
  * `dungeons.kills` keeps its combat-log requirement, so Forever reports it (ADR 0449 D1).
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, Addon, load_addon



def _refresh(a: Addon) -> None:
    a._refresh_n = getattr(a, "_refresh_n", 0) + 1
    a.set_time(2000 + a._refresh_n)
    a.set_money(5000 + a._refresh_n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _report(a: Addon) -> dict:
    _refresh(a)
    report = a.unavailable()
    assert report is not None, "the character entry carries no `unavailable` report"
    return report


def _forever(**kw) -> Addon:
    return load_addon(client="forever", **kw)


# ============================== registration (D1 amended gate) ==============================

def test_the_native_kill_and_death_events_register_statically():
    a = _forever()
    assert a.is_registered("PARTY_KILL")
    assert a.is_registered("UNIT_DIED")
    assert a.is_registered("CHAT_MSG_COMBAT_XP_GAIN")


def test_forever_never_registers_the_combat_log_even_with_every_event_source_present():
    a = _forever()
    assert a.is_registered("PARTY_KILL") and a.is_registered("UNIT_DIED")
    assert not a.is_registered("COMBAT_LOG_EVENT_UNFILTERED")
    assert a.forbidden_registrations() == []


# ==================================== the 0353 report ====================================

def test_forever_reports_no_world_kills_mob_level_or_killer_once_the_event_arm_answers():
    report = _report(_forever())
    for key in ("xp_gains.mobLevel", "world_kills", "deaths.killer"):
        assert key not in report, key


def test_forever_still_reports_the_dungeon_census_as_missing_the_combat_log():
    """0449 owns `dungeons.kills`; 0355 does not touch it."""
    report = _report(_forever())
    assert "CombatLogGetCurrentEventInfo" in report.get("dungeons.kills", [])


def test_a_missing_recap_namespace_reports_only_the_killer():
    report = _report(_forever(absent_api=("C_DeathRecap",)))
    assert "C_DeathRecap.GetRecapEvents" in report.get("deaths.killer", [])
    assert "xp_gains.mobLevel" not in report and "world_kills" not in report


def test_a_missing_recap_reader_reports_only_the_killer():
    report = _report(_forever(absent_api=("C_DeathRecap.GetRecapEvents",)))
    names = report.get("deaths.killer")
    assert names is not None
    assert "C_DeathRecap.GetRecapEvents" in names
    assert "xp_gains.mobLevel" not in report and "world_kills" not in report


def test_a_missing_spell_name_reader_reports_only_the_killer():
    report = _report(_forever(absent_api=("C_Spell.GetSpellName",)))
    assert "C_Spell.GetSpellName" in report.get("deaths.killer", [])
    assert "xp_gains.mobLevel" not in report and "world_kills" not in report


@pytest.mark.parametrize("event", ["UNIT_DIED", "PARTY_KILL", "CHAT_MSG_COMBAT_XP_GAIN"])
def test_a_refused_event_reports_the_kill_facets_with_its_name_and_not_the_killer(event):
    report = _report(_forever(absent_events=(event,)))
    for key in ("xp_gains.mobLevel", "world_kills"):
        assert f"event:{event}" in report.get(key, []), key
    assert "deaths.killer" not in report


def test_the_all_absent_client_reports_the_world_census():
    a = load_addon(client="all_absent")
    a.deliver("PLAYER_LOGIN")
    report = a.unavailable()
    assert report and "world_kills" in report
    for name in report["world_kills"]:
        if name.startswith("event:"):
            assert not a.is_registered(name.split(":", 1)[1])
        else:
            assert not a.api_exists(name)


# ======================================= the schema pin =======================================

def test_schema_version_is_bumped_past_the_queued_block_and_stamped():
    assert SCHEMA_VERSION >= 83
    a = _forever()
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    assert a.db()["v"] == SCHEMA_VERSION
