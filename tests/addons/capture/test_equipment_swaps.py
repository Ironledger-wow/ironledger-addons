"""ADR 0359 D3/D4/D13, R3 -- the `["equipmentSwaps"]` ledger and `lastSwap`, Lua addon side
(red phase, ADR 0139).

  E  one append-only row per EQUIPMENT_SWAP_FINISHED `{ts, set?, since?, ok?, build?}`; a failed
     result, a nil set id, a secret payload; a duplicate fire; refusals and PENDING leave nothing
  I  the addon is capture-only (it never calls a mutating C_EquipmentSet function) and its
     events are registered through the static registration

Right-reason red: the addon registers no `EQUIPMENT_SWAP_FINISHED` and writes no
`equipmentSwaps`, so every row assertion fails against the empty ledger.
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
    by_gen,
    commit_build,
    die,
    kill_xp,
    login_read,
    new_set,
)
from tests.talent_trait_support import CFG

T = WALL


def _two(a):
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    return login_read(a)


# =============================================================================
# E -- the ledger (D3, R3)
# =============================================================================

def test_a_swap_appends_a_row_with_ts_set_since_ok_and_build():
    a = boot()
    _two(a)
    a.set_time(T + 60)
    a.swap_equipment_set(1)
    assert a.equipment_swaps() == [{"ts": T + 60, "set": 1, "since": T, "ok": True, "build": FP_A}]


def test_a_swap_updates_last_swap_and_the_final_equipped_set_is_the_new_one():
    a = boot()
    _two(a)
    a.set_time(T + 60)
    a.swap_equipment_set(1)                        # FINISHED precedes the PLAYER_EQUIPMENT_CHANGED
    sec = a.equipment_sets()
    assert sec["equipped"] == {"set": 1, "since": T}
    assert sec["lastSwap"] == {"set": 1, "since": T}
    assert by_gen(sec, 1)["equipped"] is True and by_gen(sec, 0)["equipped"] is False
    assert len(a.equipment_swaps()) == 1, "the equipment-changed events append nothing"


def test_a_swap_to_set_zero_keeps_the_zero():
    a = boot()
    _two(a)
    a.swap_equipment_set(0)
    (row,) = a.equipment_swaps()
    assert row["set"] == 0 and row["since"] == T
    assert a.equipment_sets()["lastSwap"] == {"set": 0, "since": T}


def test_a_failed_result_is_a_row_with_ok_false_and_leaves_last_swap():
    a = boot()
    _two(a)
    a.swap_equipment_set(0)
    a.set_time(T + 5)
    a.swap_equipment_set(1, ok=False)
    first, failed = a.equipment_swaps()
    assert failed["ok"] is False and failed["set"] == 1 and failed["since"] == T
    assert a.equipment_sets()["lastSwap"] == {"set": 0, "since": T}


def test_a_nil_set_payload_is_a_row_without_set_or_since_and_leaves_last_swap():
    a = boot()
    _two(a)
    a.swap_equipment_set(0)
    a.swap_equipment_set(None)
    _, nil_row = a.equipment_swaps()
    assert nil_row["ok"] is True
    assert "set" not in nil_row and "since" not in nil_row
    assert a.equipment_sets()["lastSwap"] == {"set": 0, "since": T}


def test_a_secret_result_appends_a_row_without_ok_and_leaves_last_swap():
    a = boot()
    _two(a)
    a.swap_equipment_set(0)
    a.set_equipment_secret("swap_result")
    a.swap_equipment_set(1)
    _, row = a.equipment_swaps()
    assert "ok" not in row and row["set"] == 1
    assert not a.db_holds_secret() and a.error_handler_calls() == []
    assert a.equipment_sets()["lastSwap"] == {"set": 0, "since": T}


def test_a_secret_set_id_appends_a_row_without_set_or_since():
    a = boot()
    _two(a)
    a.set_equipment_secret("swap_setid")
    a.swap_equipment_set(1)
    (row,) = a.equipment_swaps()
    assert row["ok"] is True and "set" not in row and "since" not in row
    assert not a.db_holds_secret() and a.error_handler_calls() == []


def test_a_refused_swap_leaves_no_row_and_no_rewrite():
    a = boot()
    before = _two(a)
    a.set_time(T + 30)
    a.refuse_swap(1)
    assert a.equipment_swaps() == []
    assert a.equipment_sets()["ts"] == before["ts"]


def test_a_pending_event_alone_writes_nothing():
    a = boot()
    _two(a)
    a.fire("EQUIPMENT_SWAP_PENDING")
    assert a.equipment_swaps() == []
    a.swap_equipment_set(0)
    assert len(a.equipment_swaps()) == 1, "positive control: the finish is what appends"


def test_a_swap_with_a_missing_item_logs_ok_true_and_the_next_snapshot_shows_the_loss():
    a = boot()
    _two(a)
    a.swap_equipment_set(1, missing_item=True)
    (row,) = a.equipment_swaps()
    assert row["ok"] is True
    assert by_gen(a.equipment_sets(), 1)["numLost"] == 1


def test_a_swap_in_combat_is_recorded_like_any_other():
    a = boot()
    _two(a)
    a.set_in_combat(True)
    a.swap_equipment_set(1)
    (row,) = a.equipment_swaps()
    assert row["ok"] is True and row["set"] == 1


def test_a_duplicate_finished_fire_appends_a_second_row():
    a = boot()
    _two(a)
    a.fire("EQUIPMENT_SWAP_FINISHED", True, 0)
    a.fire("EQUIPMENT_SWAP_FINISHED", True, 0)
    assert len(a.equipment_swaps()) == 2


def test_the_ledger_is_uncapped_and_ordered():
    a = boot()
    _two(a)
    for i in range(250):
        a.set_time(T + 1 + i)
        a.swap_equipment_set(i % 2)
    rows = a.equipment_swaps()
    assert len(rows) == 250, "the ledger must not copy the 200-row death ring cap"
    assert [r["ts"] for r in rows] == [T + 1 + i for i in range(250)]
    assert [r["set"] for r in rows] == [i % 2 for i in range(250)]


def test_a_row_stamps_the_build_at_the_event_not_after_a_respec():
    a = boot()
    _two(a)
    a.swap_equipment_set(1)
    commit_build(a, RANKS_B, ts=T + 100)
    a.set_time(T + 110)
    a.swap_equipment_set(0)
    first, second = a.equipment_swaps()
    assert first["build"] == FP_A and second["build"] == FP_B


def test_a_swap_before_any_talents_snapshot_omits_build_only():
    a = boot()
    a.set_spec_groups(num=1, active=1, combat_configs={1: CFG}, active_config=None)  # not ready
    _two(a)
    assert a.talents() is None, "setup: the client is not ready, so no snapshot exists"
    a.swap_equipment_set(1)
    (row,) = a.equipment_swaps()
    assert "build" not in row
    assert (row["set"], row["since"], row["ok"]) == (1, T, True)


def test_last_swap_since_names_the_generation_at_swap_time_across_an_id_reuse():
    a = boot()
    _two(a)
    a.swap_equipment_set(0)
    a.set_time(T + 100)
    a.delete_equipment_set(0)
    a.set_time(T + 200)
    assert a.create_equipment_set("New0", HEAL) == 0
    sec = a.equipment_sets()
    assert sec["lastSwap"] == {"set": 0, "since": T}
    assert a.equipment_swaps()[0]["since"] == T


def test_the_ledger_survives_a_reload_and_appends_after_it():
    a = boot()
    _two(a)
    a.swap_equipment_set(1)
    a.set_time(T + 90)
    a.reload()
    a.login()
    a.player_entering_world()
    a.advance(6.0)
    a.swap_equipment_set(0)
    assert [r["set"] for r in a.equipment_swaps()] == [1, 0]


# =============================================================================
# I -- registration and capture-only (D1, D13, R3)
# =============================================================================

@pytest.mark.parametrize("make", [pytest.param(boot, id="forever")])
def test_the_set_and_swap_events_are_registered_and_pending_is_not(make):
    a = make()
    assert a.is_registered("EQUIPMENT_SETS_CHANGED")
    assert a.is_registered("EQUIPMENT_SWAP_FINISHED")
    assert not a.is_registered("EQUIPMENT_SWAP_PENDING")


def test_the_addon_never_calls_a_mutating_equipment_set_function():
    a = boot()
    _two(a)
    a.assign_spec_to_set(0, 1)
    a.swap_equipment_set(1)
    a.set_worn(1, 777)
    a.modify_equipment_set(1, items={1: 5})
    a.delete_equipment_set(1)
    die(a)
    kill_xp(a)
    a.logout()
    calls = a.equipment_set_calls()
    assert "GetEquipmentSetInfo" in calls, "positive control: the addon read the sets"
    mutators = {"AssignSpecToEquipmentSet", "ClearIgnoredSlotsForSave", "CreateEquipmentSet",
                "DeleteEquipmentSet", "IgnoreSlotForSave", "ModifyEquipmentSet",
                "PickupEquipmentSet", "SaveEquipmentSet", "UnassignEquipmentSetSpec",
                "UnignoreSlotForSave", "UseEquipmentSet"}
    assert not mutators & set(calls), mutators & set(calls)


def test_neither_new_section_leaks_a_function_or_the_secret_sentinel():
    a = boot()
    _two(a)
    a.swap_equipment_set(1)
    text = a.saved_variables_text()
    assert '["equipmentSets"]' in text and '["equipmentSwaps"]' in text
    assert "function" not in text and "<secret" not in text
