"""ADR 0359 D4/D5/D6, R1 -- the loadout stamp on deaths and kill XP rows, Lua addon side (red
phase, ADR 0139).

The stamp is a nested `["loadout"]` table `{build?, set?, setSince?}` on a `["deaths"]` entry
(taken as `PLAYER_DEAD` opens the row) and on an `["xp_gains"]` entry with `source = "kill"`
(taken as the row is appended). `build` is the ADR 0356 D13 fingerprint of the ACTIVE spec
group's build in the latest `["talents"]` snapshot; `set`/`setSince` are the worn set's
generation (D4). A field is omitted when not capturable, and the key is omitted when no field is;
an exploration row carries no stamp. The helper is exported as `ns.loadoutStamp()` (R1).

Every expected fingerprint is the ADR 0356 D13 oracle over an independently written canonical
string. Right-reason red: no row carries a `loadout` key and `ns.loadoutStamp` is not exported.
"""
from __future__ import annotations

import pytest

from tests.loadout_support import (
    FP_A,
    FP_B,
    HEAL,
    RANKS_B,
    TANK,
    WALL,
    boot,
    commit_build,
    die,
    enter,
    kill_xp,
    login_read,
    new_set,
    stamp,
    stamp_now,
)
from tests.talent_trait_support import (
    CFG, CFG2, LEGACY_CFG, MEASURED_RANKS, TREE, canonical_trait, fp, stage_class, stage_legacy,
    warlock_nodes, with_ranks)

T = WALL
FULL = {"build": FP_A, "set": 0, "setSince": T}


def _worn(a, *, sets=2, wear=0):
    """Tanking (id 0) and Healing (id 1) saved, set `wear` worn, the login read done."""
    new_set(a, "Tanking", TANK)
    if sets > 1:
        new_set(a, "Healing", HEAL)
    if wear is not None:
        a.wear_equipment_set(wear)
    return login_read(a)


# =============================================================================
# the stamp on a death
# =============================================================================

def test_a_death_carries_build_set_and_set_since():
    a = boot()
    _worn(a)
    assert die(a)["loadout"] == FULL


def test_the_death_stamp_is_taken_as_the_row_opens_not_at_resurrection():
    a = boot()
    _worn(a)
    a.set_time(3000)
    a.fire("PLAYER_DEAD")
    a.swap_equipment_set(1)                       # a ghost cannot swap, but the instant is what is pinned
    commit_build(a, RANKS_B, ts=3010)
    a.set_time(3060)
    a.fire("PLAYER_ALIVE")
    (row,) = a.deaths()
    assert row["loadout"] == FULL


def test_an_open_death_flushed_at_logout_keeps_its_stamp():
    a = boot()
    _worn(a)
    a.set_time(3000)
    a.fire("PLAYER_DEAD")
    a.logout()
    (row,) = a.deaths()
    assert row.get("rezTs") is None and row["loadout"] == FULL


def test_each_death_is_stamped_at_its_own_instant():
    a = boot()
    _worn(a)
    first = die(a, 3000)
    a.swap_equipment_set(1)
    commit_build(a, RANKS_B, ts=3100)
    second = die(a, 3200)
    assert first["loadout"] == FULL
    assert second["loadout"] == {"build": FP_B, "set": 1, "setSince": T}


def test_the_ring_cap_evicts_oldest_first_with_the_stamp_intact_on_the_survivors():
    a = boot()
    _worn(a)
    for i in range(201):
        die(a, 3000 + i * 100, rez=10, capped=True)
    rows = a.deaths()
    assert len(rows) == 200 and rows[0]["ts"] == 3100
    assert all(r["loadout"] == FULL for r in rows)


# =============================================================================
# the stamp on kill XP
# =============================================================================

def test_a_named_kill_xp_row_is_stamped():
    a = boot()
    _worn(a)
    assert kill_xp(a)["loadout"] == FULL


def test_an_unnamed_party_kill_row_is_stamped():
    a = boot()
    _worn(a)
    a.set_time(3500)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience. (+31 group bonus)")
    a.flush_timers()                              # the unnamed grant is appended after a short delay
    (row,) = a.xp_gains()
    assert row["source"] == "kill" and row["mob"] == ""
    assert row["loadout"] == FULL


def test_kill_xp_rows_are_stamped_at_their_own_instants():
    a = boot()
    _worn(a)
    one = kill_xp(a, 3500)
    a.swap_equipment_set(1)
    two = kill_xp(a, 3600)
    commit_build(a, RANKS_B, ts=3650)
    three = kill_xp(a, 3700)
    assert one["loadout"] == FULL
    assert two["loadout"] == {"build": FP_A, "set": 1, "setSince": T}
    assert three["loadout"] == {"build": FP_B, "set": 1, "setSince": T}


def test_an_exploration_xp_row_carries_no_stamp():
    a = boot()
    _worn(a)
    kill_xp(a, 3500)
    a.set_time(3600)
    a.fire("CHAT_MSG_SYSTEM", "Discovered Northshire Abbey: 35 experience gained")
    rows = a.xp_gains()
    explo = [r for r in rows if r["source"] == "exploration"]
    assert len(explo) == 1 and "loadout" not in explo[0]
    assert "loadout" in [r for r in rows if r["source"] == "kill"][0], "positive control"


def test_a_quest_turn_in_xp_carries_no_stamp():
    a = boot()
    _worn(a)
    kill_xp(a, 3500)
    a.set_time(3600)
    a.quest_turned_in(1234, xp=300, money=100)
    a.flush_timers()
    assert all("loadout" not in r for r in a.xp_gains() if r["source"] != "kill")
    assert all("loadout" not in t for t in a.quest_turnins())
    assert "loadout" in a.xp_gains()[0], "positive control"


# =============================================================================
# partial and absent stamps (D5, R1)
# =============================================================================

def test_no_set_worn_omits_the_set_fields_and_keeps_the_build():
    a = boot()
    _worn(a, wear=None)
    row = die(a)
    assert row["loadout"] == {"build": FP_A}


def test_no_talents_snapshot_omits_the_build_and_keeps_the_set():
    a = boot()
    a.set_spec_groups(num=1, active=1, combat_configs={1: CFG}, active_config=None)
    _worn(a)
    assert a.talents() is None, "setup: the client is not ready, so no snapshot exists"
    assert kill_xp(a)["loadout"] == {"set": 0, "setSince": T}


def test_nothing_capturable_omits_the_loadout_key_and_still_writes_the_row():
    a = boot()
    a.set_spec_groups(num=1, active=1, combat_configs={1: CFG}, active_config=None)
    _worn(a, wear=None)
    row = die(a)
    assert "loadout" not in row
    assert "loadout" not in kill_xp(a)
    assert row["ts"] == 3000


def test_set_id_zero_is_stamped_not_dropped():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    login_read(a)
    assert kill_xp(a)["loadout"]["set"] == 0


def test_inside_the_login_gate_with_no_generation_yet_the_set_fields_are_omitted():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    enter(a)                                       # the 6 s gate has not elapsed: no generation exists
    row = die(a, 2003, rez=0)                      # the clock stays at the gate's read time
    assert row["loadout"] == {"build": FP_A}
    a.advance(6.0)
    assert a.equipment_sets()["sets"][0]["since"] == 2003, "D2: since is the snapshot's ts"
    assert die(a, 2100)["loadout"] == {"build": FP_A, "set": 0, "setSince": 2003}, \
        "positive control: after the read the set is stamped"


def test_after_a_reload_the_persisted_generation_stamps_inside_the_gate():
    a = boot()
    _worn(a)
    a.set_time(T + 300)
    a.reload()
    a.login()                                      # the persisted section holds the generation
    a.player_entering_world()
    assert die(a, T + 303)["loadout"] == FULL


def test_a_hand_change_that_unequips_the_set_omits_the_set_fields():
    a = boot()
    _worn(a)
    a.set_worn(5, 999)
    assert die(a)["loadout"] == {"build": FP_A}


# =============================================================================
# D4: the helper is the only decider of the worn set
# =============================================================================

def _overlap_no_swap(a):
    new_set(a, "B", TANK)
    new_set(a, "C", TANK)
    a.wear_equipment_set(0)
    login_read(a)


def _overlap_swapped(a, to):
    new_set(a, "B", TANK)
    new_set(a, "C", TANK)
    login_read(a)
    a.swap_equipment_set(to)


def _overlap_other_swap(a):
    new_set(a, "B", TANK)
    new_set(a, "C", TANK)
    new_set(a, "A", HEAL)
    login_read(a)
    a.swap_equipment_set(2)
    a.wear_equipment_set(0)
    a.set_worn(1, TANK[1])


CASES = {
    "none-worn": (lambda a: _worn(a, wear=None), None),
    "one-worn": (lambda a: _worn(a, wear=1), 1),
    "overlap-no-swap": (_overlap_no_swap, None),
    "overlap-swapped-to-0": (lambda a: _overlap_swapped(a, 0), 0),
    "overlap-swapped-to-1": (lambda a: _overlap_swapped(a, 1), 1),
    "overlap-last-swap-elsewhere": (_overlap_other_swap, None),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_equipped_and_the_stamp_agree_at_the_same_instant(case):
    setup, want = CASES[case]
    a = boot()
    setup(a)
    sec = a.equipment_sets()
    got = stamp(die(a))
    if want is None:
        assert "equipped" not in sec
        assert "set" not in got and "setSince" not in got
    else:
        assert sec["equipped"]["set"] == want
        assert (got["set"], got["setSince"]) == (sec["equipped"]["set"], sec["equipped"]["since"])
    assert got["build"] == FP_A


def test_the_loadout_stamp_helper_is_exported_and_answers_the_current_stamp():
    a = boot()
    _worn(a)
    assert stamp_now(a) == FULL


def test_the_loadout_stamp_helper_answers_nothing_when_nothing_is_capturable():
    a = boot()
    a.set_spec_groups(num=1, active=1, combat_configs={1: CFG}, active_config=None)
    _worn(a, wear=None)
    assert stamp_now(a) == {}


# =============================================================================
# the build half (D5: committed build of the ACTIVE spec group)
# =============================================================================

def _two_groups(a, active):
    stage_class(a, num=2, active=active, combat={1: CFG, 2: CFG2},
                cfg=CFG2 if active == 2 else CFG)
    a.set_trait_config(CFG, tree_ids=(TREE,))
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG, TREE, warlock_nodes())
    a.set_trait_nodes(CFG2, TREE, with_ranks(warlock_nodes(), RANKS_B))


def test_the_stamp_names_the_active_spec_groups_build_and_follows_a_switch():
    a = boot()
    _two_groups(a, active=2)
    _worn(a)
    groups = a.talents()["specGroups"]
    fps = [groups[k]["fingerprint"] for k in sorted(groups)]
    assert fps == [FP_A, FP_B], "setup: group 1 holds the measured build, group 2 the other"
    assert kill_xp(a, 3500)["loadout"]["build"] == FP_B
    a.set_spec_groups(num=2, active=1, combat_configs={1: CFG, 2: CFG2}, active_config=CFG)
    a.set_time(3600)
    a.fire("ACTIVE_COMBAT_CONFIG_CHANGED", CFG)
    a.fire("PLAYER_TALENT_UPDATE")
    assert kill_xp(a, 3700)["loadout"]["build"] == FP_A


def test_a_switch_changes_the_build_not_the_set_and_writes_no_swap_row():
    a = boot()
    _two_groups(a, active=1)
    _worn(a)
    before = a.equipment_sets()
    a.set_spec_groups(num=2, active=2, combat_configs={1: CFG, 2: CFG2}, active_config=CFG2)
    a.set_time(T + 60)
    a.fire("ACTIVE_COMBAT_CONFIG_CHANGED", CFG2)
    a.fire("PLAYER_TALENT_UPDATE")
    got = kill_xp(a, 3500)["loadout"]
    assert got == {"build": FP_B, "set": 0, "setSince": T}
    assert a.equipment_swaps() == []
    assert a.equipment_sets()["ts"] == before["ts"], "a spec switch is not a sets snapshot trigger"


def test_the_same_build_in_both_groups_stamps_one_build_and_no_group():
    a = boot()
    _two_groups(a, active=1)
    a.set_trait_nodes(CFG2, TREE, warlock_nodes())
    _worn(a)
    got = kill_xp(a)["loadout"]
    assert got["build"] == FP_A
    assert set(got) <= {"build", "set", "setSince"}


def test_staged_points_never_change_the_stamped_build_until_committed():
    a = boot()
    _worn(a)
    a.set_trait_config(CFG, tree_ids=(TREE,), staged=True)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), RANKS_B))
    a.set_time(3400)
    a.fire("PLAYER_TALENT_UPDATE")
    assert kill_xp(a, 3500)["loadout"]["build"] == FP_A
    a.set_trait_config(CFG, tree_ids=(TREE,), staged=False)
    a.set_time(3550)
    a.fire("TRAIT_CONFIG_UPDATED", CFG)
    assert kill_xp(a, 3600)["loadout"]["build"] == FP_B


def test_a_legacy_point_spent_restamps_with_a_new_build():
    a = boot()
    _worn(a)
    assert kill_xp(a, 3500)["loadout"]["build"] == FP_A
    stage_legacy(a, spent={1188: [(110298, 5)]})
    a.set_time(3550)
    a.fire("TRAIT_CONFIG_UPDATED", LEGACY_CFG)
    want = fp(canonical_trait(MEASURED_RANKS, {1188: {110298: 5}}))
    assert want != FP_A
    assert kill_xp(a, 3600)["loadout"]["build"] == want


# =============================================================================
# D6: a secret value is never stored
# =============================================================================

def test_a_secret_is_equipped_omits_the_set_fields_and_the_row_is_still_written():
    a = boot()
    _worn(a)
    a.set_equipment_secret("isEquipped")
    row = die(a)
    assert row["loadout"] == {"build": FP_A}
    assert not a.db_holds_secret() and a.error_handler_calls() == []


def test_a_secret_set_id_omits_the_set_fields_of_a_kill_row():
    a = boot()
    _worn(a, sets=1)
    a.set_equipment_secret("ids:0")
    row = kill_xp(a)
    assert row["loadout"] == {"build": FP_A}
    assert not a.db_holds_secret() and a.error_handler_calls() == []
