"""ADR 0359 D2/D4/D6 -- the `["equipmentSets"]` snapshot, Lua addon side (red phase, ADR 0139).

Drives the real addon through the `C_EquipmentSet` mock of `tests/wow_addon_harness.py` under
the Forever profile and asserts on the emitted `Ironledger_CaptureDB`. Groups:

  A  the 6 s login gate (nothing at PLAYER_LOGIN; one timer per session's first
     PLAYER_ENTERING_WORLD; events before the read write nothing)
  B  generations (id plus `since`; id 0; the id reused after a delete; a rename; nothing pruned)
  C  the section's content (items, ignored, assignedSpec, numLost, canUse)
  D  the worn set (`equipped`, the overlap tiebreak by generation)
  G  secret values (D6)

Every gate test ends with a positive control (a section IS written once the gate elapses), so
none passes vacuously against an addon that writes nothing.

Right-reason red: the addon registers no `EQUIPMENT_SETS_CHANGED` and writes no `equipmentSets`
section, so each test fails on `no ['equipmentSets'] snapshot` or on an assertion against the
absent section.
"""
from __future__ import annotations

import pytest

from tests.loadout_support import (
    HEAL, LEAF, SECTION_KEYS, SET_KEYS, TANK, WALL, boot, by_gen, enter, login_read, new_set,
    read_at)

T = WALL


# =============================================================================
# A -- the login gate (D2)
# =============================================================================

def test_no_snapshot_at_player_login_but_one_after_the_gate():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.set_time(T)
    a.login()
    assert a.equipment_sets() is None, "PLAYER_LOGIN reads numLost wrong on a fresh login"
    a.player_entering_world()
    a.advance(6.0)
    assert a.equipment_sets() is not None


def test_the_snapshot_is_written_at_exactly_six_seconds_after_entering_world():
    a = boot()
    new_set(a, "Tanking", TANK)
    enter(a)
    a.advance(5.9)
    assert a.equipment_sets() is None, "written before the 6 s gate elapsed"
    a.advance(0.1)
    sec = a.equipment_sets()
    assert sec is not None and sec["ts"] == T


def test_no_entering_world_means_no_snapshot_ever():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.set_time(T)
    a.login()
    a.advance(120.0)
    assert a.equipment_sets() is None
    a.player_entering_world()
    a.advance(6.0)
    assert a.equipment_sets() is not None, "positive control: PLAYER_ENTERING_WORLD arms the read"


def test_a_later_entering_world_arms_no_second_read():
    a = boot()
    sid = new_set(a, "Tanking", TANK)
    first = login_read(a)
    a.rename_equipment_set(sid, "Bear", fire_events=False)
    a.set_time(T + 100)
    a.player_entering_world()                      # a loading screen, not the session's first
    a.advance(6.0)
    sec = a.equipment_sets()
    assert sec["ts"] == first["ts"] == T
    assert sec["sets"][0]["name"] == "Tanking", "the loading-screen PEW rewrote the section"


def test_two_entering_worlds_before_the_read_arm_one_timer_not_two():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.set_time(T)
    a.login()
    a.player_entering_world()
    a.advance(3.0)
    a.player_entering_world()                      # a second one before the first timer fires
    a.set_time(T + 1)
    a.advance(3.0)                                 # the first (t=6) timer
    first = a.equipment_sets()
    assert first is not None and first["ts"] == T + 1
    a.set_time(T + 100)
    a.advance(3.5)                                 # a second timer would be due at t=9
    assert a.equipment_sets()["ts"] == T + 1, "a second PLAYER_ENTERING_WORLD armed a second read"


def test_a_cold_login_read_is_never_stored_as_lost_items():
    a = boot()
    new_set(a, "Tanking", TANK)                    # nothing worn: its items sit in the bags
    a.set_bags_cold(True)
    enter(a)
    a.settle_item_data()
    a.advance(6.0)
    sec = a.equipment_sets()
    assert sec is not None
    assert sec["sets"][0]["numLost"] == 0, "the cold PLAYER_LOGIN skew was stored"


def test_events_before_the_login_read_write_nothing_then_the_read_lands():
    a = boot()
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    enter(a)
    a.fire("EQUIPMENT_SETS_CHANGED")
    a.fire("PLAYER_EQUIPMENT_CHANGED", 5, True)
    a.swap_equipment_set(1)
    assert a.equipment_sets() is None, "an event wrote the section inside the gate"
    assert len(a.equipment_swaps()) == 1, "a swap inside the gate still appends its ledger row"
    a.advance(6.0)
    assert a.equipment_sets() is not None


def test_a_swap_inside_the_gate_lands_in_the_login_reads_last_swap():
    a = boot()
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    enter(a)
    a.swap_equipment_set(1)
    a.advance(6.0)
    sec = a.equipment_sets()
    assert sec["lastSwap"] == {"set": 1, "since": T}
    assert sec["equipped"] == {"set": 1, "since": T}


@pytest.mark.parametrize("event,args", [
    ("EQUIPMENT_SETS_CHANGED", ()),
    ("EQUIPMENT_SWAP_FINISHED", (True, 0)),
    ("PLAYER_EQUIPMENT_CHANGED", (5, True)),
])
def test_each_event_rewrites_the_section_once_the_login_read_has_run(event, args):
    a = boot()
    new_set(a, "Tanking", TANK)
    login_read(a)
    sec = read_at(a, T + 500, event, *args)
    assert sec["ts"] == T + 500


def test_a_reload_restarts_the_gate_and_the_generation_continues():
    a = boot()
    new_set(a, "Tanking", TANK)
    login_read(a)
    a.set_time(T + 500)
    a.reload()
    a.login()
    assert a.equipment_sets()["ts"] == T, "the SavedVariables section is still the old one"
    a.player_entering_world()
    a.advance(5.9)
    assert a.equipment_sets()["ts"] == T
    a.advance(0.1)
    sec = a.equipment_sets()
    assert sec["ts"] == T + 500 and sec["sets"][0]["since"] == T


# =============================================================================
# the snapshot's shape (D2)
# =============================================================================

def test_the_login_snapshot_has_the_documented_shape():
    a = boot()
    new_set(a, "Tanking", TANK, icon=132341, assigned_spec=1)
    new_set(a, "Healing", HEAL, icon=132095)
    a.wear_equipment_set(0)
    sec = login_read(a)
    assert set(sec) == {"ts", "canUse", "equipped", "sets"}, "lastSwap is absent before any swap"
    assert sec["ts"] == T and sec["canUse"] is True
    assert sec["equipped"] == {"set": 0, "since": T}
    assert len(sec["sets"]) == 2
    assert by_gen(sec, 0) == {
        "set": 0, "since": T, "name": "Tanking", "icon": 132341, "assignedSpec": 1,
        "numLost": 0, "present": True, "equipped": True, "items": TANK, "ignored": []}
    assert by_gen(sec, 1) == {
        "set": 1, "since": T, "name": "Healing", "icon": 132095, "numLost": 0,
        "present": True, "equipped": False, "items": HEAL, "ignored": []}


def test_the_section_and_set_keys_stay_inside_the_documented_set():
    a = boot()
    new_set(a, "Tanking", TANK, ignored=[13, 14], assigned_spec=2)
    a.wear_equipment_set(0)
    sec = login_read(a)
    assert set(sec) <= SECTION_KEYS
    for s in sec["sets"]:
        assert set(s) <= SET_KEYS, set(s) - SET_KEYS
        for derivable in ("numItems", "numEquipped", "numInInventory", "numIgnored"):
            assert derivable not in s


def test_set_id_zero_is_a_valid_generation_in_every_field():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    sec = login_read(a)
    assert sec["sets"][0]["set"] == 0 and sec["sets"][0]["since"] == T
    assert sec["equipped"] == {"set": 0, "since": T}, "a set id of 0 was treated as absent"


# =============================================================================
# B -- generations (D2, R2)
# =============================================================================

def test_a_continuing_id_keeps_its_since():
    a = boot()
    new_set(a, "Tanking", TANK)
    login_read(a)
    read_at(a, T + 10)
    sec = read_at(a, T + 20, "PLAYER_EQUIPMENT_CHANGED", 5, True)
    assert [s["since"] for s in sec["sets"]] == [T]


def test_a_rename_keeps_the_generation_and_updates_the_name():
    a = boot()
    sid = new_set(a, "Tanking", TANK)
    login_read(a)
    a.set_time(T + 50)
    a.rename_equipment_set(sid, "Bear")
    sec = a.equipment_sets()
    assert len(sec["sets"]) == 1
    assert (sec["sets"][0]["since"], sec["sets"][0]["name"]) == (T, "Bear")


def test_a_deleted_id_reused_by_the_next_set_opens_a_new_generation():
    a = boot()
    new_set(a, "Tanking", TANK, icon=111)
    new_set(a, "Berserk", LEAF)
    login_read(a)
    a.set_time(T + 100)
    a.delete_equipment_set(0)
    gone = a.equipment_sets()
    old = by_gen(gone, 0, T)
    assert old["present"] is False
    assert (old["name"], old["icon"], old["items"]) == ("Tanking", 111, TANK), \
        "a deleted generation keeps its last read values"
    assert by_gen(gone, 1, T)["present"] is True
    a.set_time(T + 200)
    assert a.create_equipment_set("Healing", HEAL) == 0, "the lowest free id is reused"
    sec = a.equipment_sets()
    assert len(sec["sets"]) == 3
    assert by_gen(sec, 0, T)["present"] is False and by_gen(sec, 0, T)["name"] == "Tanking"
    new = by_gen(sec, 0, T + 200)
    assert (new["present"], new["name"], new["items"]) == (True, "Healing", HEAL)
    assert by_gen(sec, 1, T)["name"] == "Berserk"


def test_a_vanished_id_is_kept_marked_absent_never_dropped():
    a = boot()
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    login_read(a)
    a.delete_equipment_set(1, fire_events=False)
    a.set_time(T + 500)
    a.reload()
    a.login()
    a.player_entering_world()
    a.advance(6.0)
    sec = a.equipment_sets()
    assert by_gen(sec, 1, T)["present"] is False
    assert by_gen(sec, 0, T)["present"] is True


def test_an_unseen_delete_and_recreate_continues_the_generation_like_a_rename():
    a = boot()
    new_set(a, "Tanking", TANK)
    login_read(a)
    a.delete_equipment_set(0, fire_events=False)
    new_set(a, "Healing", HEAL)                    # takes the freed id 0, the addon never saw it absent
    a.set_time(T + 900)
    a.reload()
    a.login()
    a.player_entering_world()
    a.advance(6.0)
    sec = a.equipment_sets()
    assert len(sec["sets"]) == 1
    assert (sec["sets"][0]["since"], sec["sets"][0]["name"]) == (T, "Healing")
    assert sec["sets"][0]["items"] == HEAL


def test_since_strictly_increases_per_id_across_delete_and_recreate_in_one_second():
    a = boot()
    new_set(a, "Gen0", TANK)
    login_read(a)
    for i in range(1, 5):                          # five generations of id 0, one wall clock
        a.delete_equipment_set(0)
        assert a.create_equipment_set(f"Gen{i}", TANK) == 0
    sec = a.equipment_sets()
    gens = sorted((s["since"], s["name"]) for s in sec["sets"] if s["set"] == 0)
    assert [n for _, n in gens] == [f"Gen{i}" for i in range(5)], "nothing is pruned"
    sinces = [s for s, _ in gens]
    assert sinces == sorted(set(sinces)) and len(sinces) == 5, "since must be distinct per id"
    assert sinces[0] == T and sinces[1] == T + 1, "a tie is raised by one second"
    assert [s["present"] for s in sec["sets"] if s["set"] == 0].count(True) == 1


def test_no_sets_ever_seen_writes_an_empty_sets_table():
    a = boot()
    sec = login_read(a)
    assert sec["sets"] == [] and sec["canUse"] is True
    assert "equipped" not in sec


def test_zero_sets_after_some_were_seen_marks_every_generation_absent():
    a = boot()
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    a.wear_equipment_set(0)
    login_read(a)
    a.delete_equipment_set(0)
    sec = a.equipment_sets()
    a.delete_equipment_set(1)
    sec = a.equipment_sets()
    assert len(sec["sets"]) == 2 and not any(s["present"] for s in sec["sets"])
    assert "equipped" not in sec


def test_sets_are_ordered_present_first_by_id_then_since_descending():
    a = boot()
    for name in ("S0", "S1", "S2"):
        new_set(a, name, {1: ord(name[1])})
    login_read(a)
    a.set_time(T + 10)
    a.delete_equipment_set(1)
    a.delete_equipment_set(0)
    a.set_time(T + 20)
    a.create_equipment_set("S0b", {1: 77})         # id 0 again
    a.set_time(T + 30)
    a.delete_equipment_set(0)
    a.set_time(T + 40)
    a.create_equipment_set("S0c", {1: 78})         # id 0 once more
    sec = a.equipment_sets()
    order = [(s["set"], s["since"], s["present"]) for s in sec["sets"]]
    assert order == [(0, T + 40, True), (2, T, True),
                     (0, T + 20, False), (0, T, False), (1, T, False)], order


# =============================================================================
# C -- the section's content (D2)
# =============================================================================

def test_items_omit_holes_and_ignored_is_the_sorted_true_slots():
    a = boot()
    new_set(a, "Tanking", {1: 16846, 5: 16845}, ignored=[14, 13])
    sec = login_read(a)
    s = sec["sets"][0]
    assert s["items"] == {1: 16846, 5: 16845}
    assert s["ignored"] == [13, 14]


def test_no_ignored_slots_writes_an_empty_ignored_table():
    a = boot()
    new_set(a, "Tanking", TANK)
    s = login_read(a)["sets"][0]
    assert "ignored" in s and s["ignored"] == []


def test_a_set_with_no_items_is_kept_with_an_empty_items_table():
    a = boot()
    new_set(a, "Empty", {})
    s = login_read(a)["sets"][0]
    assert "items" in s and s["items"] == {}


def test_assigned_spec_is_omitted_when_the_client_answers_nothing():
    a = boot()
    new_set(a, "Tanking", TANK)
    assert "assignedSpec" not in login_read(a)["sets"][0]


@pytest.mark.parametrize("spec", [1, 2])
def test_assigned_spec_stores_the_raw_index_even_for_the_locked_group(spec):
    a = boot()
    new_set(a, "Tanking", TANK, assigned_spec=spec)
    assert login_read(a)["sets"][0]["assignedSpec"] == spec


def test_num_lost_is_the_eighth_return_of_the_set_info():
    a = boot()
    sid = new_set(a, "Tanking", TANK)
    a.set_equipment_set_lost(sid, 3)
    assert login_read(a)["sets"][0]["numLost"] == 3


def test_a_modified_set_refreshes_its_items_and_ignored_and_drops_stale_slots():
    a = boot()
    sid = new_set(a, "Tanking", {1: 100, 5: 200}, ignored=[13, 14])
    login_read(a)
    a.set_time(T + 30)
    a.modify_equipment_set(sid, items={1: 100}, ignored=[14])
    s = a.equipment_sets()["sets"][0]
    assert s["items"] == {1: 100}, "the slot-5 hole must not keep its stale value"
    assert s["ignored"] == [14]


def test_item_locations_are_never_read_and_the_readers_are():
    a = boot()
    new_set(a, "Tanking", TANK)
    login_read(a)
    calls = a.equipment_set_calls()
    assert "GetEquipmentSetInfo" in calls and "GetEquipmentSetIDs" in calls
    assert "GetItemLocations" not in calls


def test_can_use_false_still_writes_and_carries_the_sets_forward_unchanged():
    a = boot()
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    a.wear_equipment_set(0)
    before = login_read(a)
    assert "equipped" in before
    a.set_can_use_equipment_sets(False)
    after = read_at(a, T + 40)
    assert after["canUse"] is False and after["ts"] == T + 40
    assert after["sets"] == before["sets"], "a set was marked absent or rewritten"
    assert "equipped" not in after, "R4: equipped is omitted when the sets cannot be used"


# =============================================================================
# D -- the worn set (D4, R2)
# =============================================================================

def test_no_set_equipped_omits_equipped():
    a = boot()
    new_set(a, "Tanking", TANK)
    assert "equipped" not in login_read(a)


def test_exactly_one_equipped_set_is_the_worn_set():
    a = boot()
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    a.wear_equipment_set(1)
    sec = login_read(a)
    assert sec["equipped"] == {"set": 1, "since": T}
    assert by_gen(sec, 1)["equipped"] is True and by_gen(sec, 0)["equipped"] is False


def _overlapping(a):
    """Sets 0 and 1 hold identical items (both read equipped when either is worn); set 2 is
    distinct."""
    new_set(a, "B", TANK)
    new_set(a, "C", TANK)
    new_set(a, "A", HEAL)


def test_overlapping_sets_with_no_swap_at_all_give_no_equipped_set():
    a = boot()
    _overlapping(a)
    a.wear_equipment_set(0)
    sec = login_read(a)
    assert by_gen(sec, 0)["equipped"] and by_gen(sec, 1)["equipped"]
    assert "equipped" not in sec


@pytest.mark.parametrize("swap_to", [0, 1])
def test_overlapping_sets_pick_the_last_swap_among_them(swap_to):
    a = boot()
    _overlapping(a)
    login_read(a)
    a.swap_equipment_set(swap_to)
    sec = a.equipment_sets()
    assert sec["equipped"] == {"set": swap_to, "since": T}
    assert sec["lastSwap"] == {"set": swap_to, "since": T}


def test_overlapping_sets_whose_last_swap_is_not_among_them_give_none():
    a = boot()
    _overlapping(a)
    login_read(a)
    a.swap_equipment_set(2)                        # lastSwap = A
    a.wear_equipment_set(0)                        # then B (and so C) is worn by hand
    sec = read_at(a, T + 5, "PLAYER_EQUIPMENT_CHANGED", 1, True)
    assert by_gen(sec, 0)["equipped"] and by_gen(sec, 1)["equipped"]
    assert sec["lastSwap"] == {"set": 2, "since": T}
    assert "equipped" not in sec


def test_a_hand_change_stops_a_set_reading_equipped_without_a_swap_row():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    sec = login_read(a)
    assert sec["equipped"] == {"set": 0, "since": T}
    a.set_time(T + 9)
    a.set_worn(5, 999)
    sec = a.equipment_sets()
    assert by_gen(sec, 0)["equipped"] is False and "equipped" not in sec
    assert a.equipment_swaps() == []


def test_the_last_swap_survives_a_reload_and_breaks_the_tie_after_it():
    a = boot()
    _overlapping(a)
    login_read(a)
    a.swap_equipment_set(1)
    assert a.equipment_sets()["equipped"]["set"] == 1
    a.set_time(T + 300)
    a.reload()
    a.login()
    a.player_entering_world()
    a.advance(6.0)
    sec = a.equipment_sets()
    assert sec["lastSwap"] == {"set": 1, "since": T}
    assert sec["equipped"] == {"set": 1, "since": T}


def test_the_tiebreak_compares_generations_not_bare_ids():
    a = boot()
    new_set(a, "Old0", HEAL)
    new_set(a, "B", TANK)
    login_read(a)
    a.swap_equipment_set(0)                        # lastSwap = Gen(0, T)
    a.set_time(T + 100)
    a.delete_equipment_set(0)
    a.set_time(T + 200)
    assert a.create_equipment_set("New0", TANK) == 0   # Gen(0, T+200) overlaps set 1
    a.wear_equipment_set(1)
    sec = read_at(a, T + 210, "PLAYER_EQUIPMENT_CHANGED", 1, True)
    assert by_gen(sec, 0, T + 200)["equipped"] and by_gen(sec, 1)["equipped"]
    assert sec["lastSwap"] == {"set": 0, "since": T}
    assert "equipped" not in sec, "the reused id 0 won the tiebreak by bare id"


# =============================================================================
# G -- secret values never stored (D6)
# =============================================================================

def test_a_secret_set_id_drops_that_set_and_carries_its_generation_forward():
    a = boot()
    sid0 = new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    login_read(a)
    a.set_equipment_secret("ids:1")
    a.set_time(T + 60)
    a.rename_equipment_set(0, "Bear")
    a.rename_equipment_set(1, "Heals")             # unreadable: its entry carries forward
    sec = a.equipment_sets()
    assert sec["ts"] == T + 60
    assert by_gen(sec, 0)["name"] == "Bear"
    carried = by_gen(sec, 1, T)
    assert carried["present"] is True and carried["name"] == "Healing"
    assert not a.db_holds_secret()
    a.clear_equipment_secret("ids:1")
    sec = read_at(a, T + 90)
    assert by_gen(sec, 1, T)["name"] == "Heals" and len(sec["sets"]) == 2, "same generation"


def test_a_secret_info_field_is_omitted_and_the_rest_is_stored():
    a = boot()
    new_set(a, "Tanking", TANK, assigned_spec=1)
    a.set_equipment_secret("numLost:0")
    s = login_read(a)["sets"][0]
    assert "numLost" not in s
    assert (s["name"], s["items"], s["assignedSpec"]) == ("Tanking", TANK, 1)
    assert not a.db_holds_secret() and a.error_handler_calls() == []


def test_a_secret_assigned_spec_is_omitted():
    a = boot()
    new_set(a, "Tanking", TANK, assigned_spec=1)
    a.set_equipment_secret("assignedSpec")
    s = login_read(a)["sets"][0]
    assert "assignedSpec" not in s and s["name"] == "Tanking"
    assert not a.db_holds_secret()


def test_a_secret_item_slot_drops_only_that_slot():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.set_equipment_secret("items:0:5")
    s = login_read(a)["sets"][0]
    assert s["items"] == {1: TANK[1], 8: TANK[8]}
    assert not a.db_holds_secret()


def test_a_secret_is_equipped_reads_as_not_equipped():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    a.set_equipment_secret("isEquipped")
    sec = login_read(a)
    assert "equipped" not in sec
    assert not sec["sets"][0].get("equipped")
    assert not a.db_holds_secret() and a.error_handler_calls() == []


def test_a_secret_name_never_errors_and_is_never_stored():
    a = boot()
    new_set(a, "Tanking", TANK)
    a.set_equipment_secret("name")
    sec = login_read(a)
    assert sec["sets"][0]["items"] == TANK
    assert not a.db_holds_secret() and a.error_handler_calls() == []
