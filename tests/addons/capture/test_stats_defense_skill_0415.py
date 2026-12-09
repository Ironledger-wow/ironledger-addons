"""Red phase for ADR 0415 D1: defense is read from `UnitDefenseSkill`, not `UnitDefense`.

Forever (the only game, ADR 0384) has `UnitDefenseSkill("player") -> skill rank, gear
modifier` (measured `53, 0` legs empty, `53, 1` with the +1 defense trousers; ledger pass
`defense_skill`) and no `UnitDefense`. `defense` is the SUM. A failing
read names `UnitDefenseSkill` in `degraded`; a call that answers a non-number in either slot
is a failing read, never a zero; a secret answer skips the whole sheet (ADR 0332). No
`UnitDefense` fallback. `SCHEMA_VERSION` is 105.

Harness additions this pass (tests/wow_addon_harness.py, tests/client_profiles/forever.json):
the `UnitDefenseSkill` Lua mock (with the optional ``MOCK.stats.defenseSkillAnswer`` raw
override), its `_TOGGLABLE_API` entry (forever lists it) and its place in
``Addon._STAT_ACCESSOR_NAMES``.
"""
from __future__ import annotations

import json


from tests.suite_defaults import GAME
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


def _snapshot(a, trigger="equipment_changed"):
    getattr(a, trigger)()
    a.flush_timers()
    return a.stats()


def _forever():
    return load_addon(client="forever")


# ── the measured reads ──────────────────────────────────────────────────────────
def test_measured_53_0_legs_empty_stores_53():
    a = _forever()
    a.set_stats(defense=53, defenseModifier=0)
    s = _snapshot(a, "login")
    assert s["defense"] == 53
    assert s["degraded"] == []
    assert s["armor"] == 3500
    assert a.error_handler_calls() == []


def test_measured_53_1_with_trousers_stores_54():
    a = _forever()
    a.set_stats(defense=54, defenseModifier=1)
    s = _snapshot(a)
    assert s["defense"] == 54
    assert s["degraded"] == []


def test_sum_uses_both_slots_298_plus_17():
    a = _forever()
    a.set_stats()   # defaults: 315 total, modifier 17 -> skill 298
    s = _snapshot(a, "unit_stats")
    assert s["defense"] == 315


def test_negative_modifier_is_summed():
    a = _forever()
    a.set_stats(defense=48, defenseModifier=-5)
    s = _snapshot(a)
    assert s["defense"] == 48


def test_zero_skill_zero_modifier_is_a_present_zero():
    a = _forever()
    a.set_stats(defense=0, defenseModifier=0)
    s = _snapshot(a)
    assert "defense" in s
    assert s["defense"] == 0
    assert s["degraded"] == []


def test_forever_full_sheet_has_empty_degraded():
    a = _forever()
    a.set_stats(str=45, agi=30, sta=80, int=200, spi=150, ap=220, rap=110,
                defense=315, armor=3500, hpMax=3200, manaMax=4800)
    s = _snapshot(a)
    assert s["defense"] == 315
    assert s["armor"] == 3500
    assert s["str"] == 45
    assert s["degraded"] == []


# ── a failing read is named ─────────────────────────────────────────────────────
def test_absent_skill_accessor_is_named_and_only_defense_goes():
    a = _forever()
    a.set_stats()
    a.set_stat_api_absent("UnitDefenseSkill")
    s = _snapshot(a)
    assert "defense" not in s
    assert s["degraded"] == ["UnitDefenseSkill"]
    assert s["armor"] == 3500
    assert s["str"] == 45


def test_nil_global_skill_accessor_is_named():
    a = _forever()
    a.set_stats()
    a.g.UnitDefenseSkill = None
    s = _snapshot(a)
    assert "defense" not in s
    assert s["degraded"] == ["UnitDefenseSkill"]
    assert s["armor"] == 3500
    assert s["str"] == 45


def test_skill_failing_with_others_lists_all_names():
    a = _forever()
    a.set_stats()
    a.set_stat_api_absent("UnitDefenseSkill", "GetBlockChance", "UnitArmor")
    s = _snapshot(a)
    assert sorted(s["degraded"]) == ["GetBlockChance", "UnitArmor", "UnitDefenseSkill"]
    assert "defense" not in s
    assert "blockPct" not in s
    assert "armor" not in s
    assert s["str"] == 45


def test_nil_skill_rank_is_a_failed_read_not_zero():
    a = _forever()
    a.set_stats()
    a.lua.execute("MOCK.stats.defenseSkillAnswer = {nil, 0}")
    s = _snapshot(a)
    assert "defense" not in s
    assert "UnitDefenseSkill" in s["degraded"]


def test_nil_modifier_is_a_failed_read_not_zero():
    a = _forever()
    a.set_stats()
    a.lua.execute("MOCK.stats.defenseSkillAnswer = {53}")
    s = _snapshot(a)
    assert "defense" not in s
    assert "UnitDefenseSkill" in s["degraded"]


def test_absent_then_recovering_shrinks_degraded():
    a = _forever()
    a.set_stats()
    a.set_stat_api_absent("UnitDefenseSkill")
    s1 = _snapshot(a, "equipment_changed")
    assert s1["degraded"] == ["UnitDefenseSkill"]
    assert "defense" not in s1
    a.clear_stat_api_absent("UnitDefenseSkill")
    s2 = _snapshot(a, "unit_stats")
    assert s2["degraded"] == []
    assert s2["defense"] == 315


def test_present_then_lost_drops_defense_not_stale():
    a = _forever()
    a.set_stats()
    s1 = _snapshot(a, "equipment_changed")
    assert s1["defense"] == 315
    a.set_stat_api_absent("UnitDefenseSkill")
    s2 = _snapshot(a, "unit_stats")
    assert "defense" not in s2
    assert s2["degraded"] == ["UnitDefenseSkill"]


# ── no UnitDefense path at all ──────────────────────────────────────────────────
def test_forever_boot_has_skill_global_not_unitdefense():
    a = _forever()
    assert a.g.UnitDefenseSkill is not None
    assert a.g.UnitDefense is None


# ── secrecy (ADR 0332) ──────────────────────────────────────────────────────────
def test_secret_skill_skips_whole_sheet_keeps_prior():
    a = _forever()
    a.set_stats()
    prior = _snapshot(a)
    assert prior is not None
    a.set_stats(str=99)
    a.set_stat_secret("UnitDefenseSkill")
    s = _snapshot(a, "combat_rating_update")
    assert s == prior
    assert a.error_handler_calls() == []


def test_first_snapshot_with_secret_skill_writes_nothing():
    a = _forever()
    a.set_stats()
    a.set_stat_secret("UnitDefenseSkill")
    s = _snapshot(a)
    assert s is None
    assert a.error_handler_calls() == []


def test_restricted_then_combat_ends_defense_lands():
    a = _forever()
    a.set_stats(defense=54, defenseModifier=1)
    a.set_stats_restricted(True)
    assert _snapshot(a) is None
    a.set_stats_restricted(False)
    a.player_regen_enabled()
    a.flush_timers()
    s = a.stats()
    assert s["defense"] == 54
    assert s["degraded"] == []


# ── versioning / healing / ingest ───────────────────────────────────────────────
def test_pre_105_row_heals_on_next_login():
    seeded = {"v": 104, "chars": {"Whitemane.Bob": {
        "realm": "Whitemane", "name": "Bob",
        "stats": {"ts": 1, "str": 45, "degraded": {1: "UnitDefense"}}}}}
    a = load_addon(client="forever", saved_vars={"Ironledger_CaptureDB": seeded})
    a.set_stats(defense=54, defenseModifier=1)
    s = _snapshot(a, "login")
    assert s["defense"] == 54
    assert s["degraded"] == []
    assert int(a.db()["v"]) >= 105


def test_defense_round_trips_through_ingest_parser():
    from ironledger.ingest.capture.stats import stats_records_from_chars
    a = _forever()
    a.set_stats(defense=54, defenseModifier=1)
    _snapshot(a)
    (_, _, _, fields), = stats_records_from_chars(a.db()["chars"], GAME)
    assert fields["defense"] == 54
    assert fields["degraded"] == "[]"

    b = _forever()
    b.set_stats()
    b.set_stat_api_absent("UnitDefenseSkill")
    _snapshot(b)
    (_, _, _, fields), = stats_records_from_chars(b.db()["chars"], GAME)
    assert fields["defense"] is None
    assert json.loads(fields["degraded"]) == ["UnitDefenseSkill"]


def test_schema_version_is_at_least_105():
    """A floor, not an exact pin: later ADRs bump the version (0417 to 106)."""
    a = load_addon()
    a.login()
    assert SCHEMA_VERSION >= 105
    assert int(a.db()["v"]) >= 105
