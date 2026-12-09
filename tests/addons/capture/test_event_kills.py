"""Host-side specs for ADR 0355 (kill step): the open-world census and the kill XP mob level
are read from `UNIT_DIED`, `PARTY_KILL` and the kill XP line on a client with no combat log.

RED phase (red-phase agent, ADR 0139). The event arm does not exist: `PARTY_KILL` and
`UNIT_DIED` are not registered, so every credit on the Forever profile reds because the feature is
missing (an empty census, no `mobLevel`), never because of the harness.

Interface under test (the ratified plan + Rulings at implementation R1-R5):
  * `UNIT_DIED(guid)` of a `Creature-`/`Vehicle-` GUID that parses to an npcID anchors a pending
    victim (zone, run state, `time()`, target-matched name and level read AT that event).
  * Credit signals: a `PARTY_KILL` by the player's own GUID, and a named kill XP line that does
    not share its frame with a player `PARTY_KILL`. A signal pairs with a victim within 1 s
    either side (inclusive) and settles on its own 1 s `C_Timer.After`.
  * A line pairs with the victims inside its window that no player `PARTY_KILL` names; exactly
    one is credited, more than one credits none. A victim is credited at most once.
  * Credit writes the census bucket `["world_kills"]["<npc>:<zone>"]` (outside an open run) and
    stamps `mobLevel` on the row the line already appended, when paired one to one and the
    victim was target-matched at its `UNIT_DIED`.
  * Pending state is memory only: a signal pending at logout or reload settles nothing.

Every window spec moves the clock with `Addon.advance` (due-aware), never `flush_timers`.
"""
from __future__ import annotations

import pytest

from tests.kill_event_support import (
    BYSTANDER_NPC, ENFORCER, OTHER_PLAYER, OVERSEER, PET, PLAINSTRIDER, T0, WORLD_KILL_CAP,
    ZONE, CONTROL_KEY, assert_no_error, boot, census, creature, levels, nothing_credited, settle, vehicle,
)

A = creature(3283, 1)          # a Venture Co. Enforcer
C = creature(3283, 2)          # another Enforcer (same npcID)
B = creature(3286, 1)          # a Venture Co. Overseer
BYST = creature(BYSTANDER_NPC, 1)
ENF, OVR = ENFORCER[0], OVERSEER[0]
BUCKET = f"3283:{ZONE}"


def _line_enf(a, xp=276):
    a.xp_kill_line(ENF, xp)


# =============================== the control and the orders ===============================

def test_player_party_kill_credits_exactly_its_victim():
    a = boot()
    a.set_target(A, ENF, 17)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a) == {BUCKET: {"npc": 3283, "name": ENF, "zone": ZONE, "n": 1,
                                  "firstTs": 1000, "lastTs": 1000}}
    assert levels(a) == [17]


@pytest.mark.parametrize("order", [("pk", "ud", "line"), ("pk", "line", "ud"),
                                   ("ud", "pk", "line"), ("ud", "line", "pk")])
def test_player_kill_pairs_in_every_in_frame_order(order):
    a = boot()
    a.set_target(A, ENF, 16)
    fire = {"pk": lambda: a.party_kill(target_guid=A), "ud": lambda: a.event_unit_died(A),
            "line": lambda: _line_enf(a)}
    for step in order:
        fire[step]()
    a.advance(0.5)
    assert census(a) == {}, "nothing is written before the settlement timer"
    rows = a.xp_gains()
    assert len(rows) == 1 and rows[0]["source"] == "kill" and rows[0]["mob"] == ENF
    assert "mobLevel" not in rows[0], "the level is stamped at settlement"
    assert a.pending_timer_delays().count(1) >= 1
    a.advance(0.5)
    assert census(a) == {BUCKET: {"npc": 3283, "name": ENF, "zone": ZONE, "n": 1,
                                  "firstTs": 1000, "lastTs": 1000}}
    assert levels(a) == [16]


def test_pet_kill_with_no_party_kill_is_credited_by_the_xp_line_in_the_same_frame():
    a = boot()
    a.set_pet(PET)
    a.set_target(creature(3244, 7), PLAINSTRIDER[0], 11)
    a.event_unit_died(creature(3244, 7))
    a.xp_kill_line(PLAINSTRIDER[0], 100)
    settle(a)
    assert census(a)[f"3244:{ZONE}"]["n"] == 1
    assert census(a)[f"3244:{ZONE}"]["name"] == PLAINSTRIDER[0]
    assert levels(a) == [11]


def test_bystander_unit_died_alone_credits_nothing():
    a = boot()
    a.event_unit_died(BYST)
    a.advance(5)
    nothing_credited(a)
    assert a.xp_gains() == []


def test_a_grey_mob_the_pet_lands_has_no_signal_and_is_not_counted():
    a = boot()
    a.set_pet(PET)
    a.event_unit_died(creature(3244, 9))
    a.advance(5)
    nothing_credited(a)


def test_grey_player_kill_is_credited_by_party_kill_without_an_xp_line():
    a = boot()
    g = creature(3244, 6)
    a.party_kill(target_guid=g)
    a.event_unit_died(g)
    settle(a)
    assert census(a)[f"3244:{ZONE}"]["n"] == 1
    assert a.xp_gains() == []


# ============================== who is a signal, who anchors ==============================

def test_another_players_party_kill_credits_nothing():
    a = boot()
    a.party_kill(OTHER_PLAYER, A)
    a.event_unit_died(A)
    a.advance(5)
    nothing_credited(a)


def test_a_pet_attacker_party_kill_is_no_signal():
    """R1: only the player's own GUID is a PARTY_KILL signal (Era's pet credit is the combat
    log's, not this arm's)."""
    a = boot()
    a.set_pet(PET)
    a.party_kill(PET, A)
    a.event_unit_died(A)
    a.advance(5)
    nothing_credited(a)


def test_a_kill_another_member_lands_that_gives_the_character_xp_is_counted():
    """D3: another member's PARTY_KILL is no signal, but the character's own kill XP line is,
    with the unit that died as its sole candidate."""
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(OTHER_PLAYER, A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1
    assert levels(a) == [16]


def test_party_kill_without_a_unit_died_credits_nothing():
    a = boot()
    a.party_kill(target_guid=A)
    a.advance(5)
    nothing_credited(a)


def test_kill_xp_line_without_any_unit_died_writes_no_census_and_no_level():
    a = boot()
    a.xp_kill_line("Mob", 50)
    a.advance(5)
    nothing_credited(a)
    rows = a.xp_gains()
    assert len(rows) == 1 and rows[0]["source"] == "kill" and "mobLevel" not in rows[0]


def test_the_players_own_unit_died_never_anchors():
    """A player GUID parses to no npcID: with a real pet kill in the same frame, only the
    creature is a candidate, so it is credited."""
    a = boot()
    a.set_pet(PET)
    a.event_unit_died(a.player_guid())
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1
    assert_no_error(a)


def test_a_pet_guid_unit_died_never_anchors():
    """R1: a Pet- GUID parses a sixth field but is not a Creature/Vehicle, so it is neither a
    candidate nor a voiding second candidate."""
    a = boot()
    a.event_unit_died(PET)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1


def test_a_pet_guid_alone_with_a_line_credits_nothing():
    a = boot()
    a.event_unit_died(PET)
    _line_enf(a)
    settle(a)
    nothing_credited(a)


def test_a_vehicle_guid_anchors_like_a_creature():
    a = boot()
    v = vehicle(3283, 4)
    a.event_unit_died(v)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1


@pytest.mark.parametrize("guid", ["", "Creature-0-1", "Creature-0-1-2-3-x-4", "Pet-0-1-2-3-4-5"],
                         ids=["empty", "short", "non-numeric", "pet"])
def test_malformed_guids_do_not_error_or_anchor(guid):
    a = boot()
    a.event_unit_died(guid)
    a.xp_kill_line("Mob", 10)
    settle(a)
    nothing_credited(a)
    assert_no_error(a)


def test_a_table_valued_guid_does_not_error_or_anchor():
    a = boot()
    a.event_unit_died(a.lua.table())
    a.party_kill(target_guid=a.lua.table())
    a.xp_kill_line("Mob", 10)
    settle(a)
    nothing_credited(a)
    assert_no_error(a)


def test_nil_arguments_do_not_error():
    a = boot()
    a.party_kill(target_guid=None)
    a.event_unit_died(None)
    a.fire("PARTY_KILL")
    a.fire("UNIT_DIED")
    settle(a)
    nothing_credited(a)
    assert_no_error(a)


# ================================== the 1 second window ===================================

def test_unit_died_126ms_after_the_line_is_still_paired():
    """Measured pet case: the UNIT_DIED lands in a later frame than the line."""
    a = boot()
    a.set_target(B, OVR, 18)
    a.xp_kill_line(OVR, 30)
    a.advance(0.126)
    a.event_unit_died(B)
    a.advance(1)
    assert census(a)[f"3286:{ZONE}"]["n"] == 1
    assert levels(a) == [18]


def test_unit_died_117ms_after_the_player_party_kill_and_line_is_credited():
    """Measured player case (the PARTY_KILL and its line share a frame)."""
    a = boot()
    a.set_target(B, OVR, 18)
    a.party_kill(target_guid=B)
    a.xp_kill_line(OVR, 30)
    a.advance(0.117)
    a.event_unit_died(B)
    a.advance(1)
    assert census(a)[f"3286:{ZONE}"]["n"] == 1
    assert levels(a) == [18]


def test_unit_died_before_the_signal_within_the_window_is_credited():
    a = boot()
    a.event_unit_died(A)
    a.advance(0.4)
    _line_enf(a)
    a.advance(1)
    assert census(a)[BUCKET]["n"] == 1


@pytest.mark.parametrize("signal", ["pk", "line"])
@pytest.mark.parametrize("direction", ["ud_after", "ud_before"])
@pytest.mark.parametrize("delta,credited", [(0.99, True), (1.05, False), (1.5, False)])
def test_window_edges_pair_inside_and_not_outside(signal, direction, delta, credited):
    a = boot()

    def sig():
        if signal == "pk":
            a.party_kill(target_guid=A)
        else:
            _line_enf(a)

    if direction == "ud_after":
        sig()
        a.advance(delta)
        a.event_unit_died(A)
    else:
        a.event_unit_died(A)
        a.advance(delta)
        sig()
    a.advance(2.5)
    if credited:
        assert BUCKET in census(a)
    else:
        nothing_credited(a)


@pytest.mark.parametrize("direction", ["ud_after", "ud_before"])
def test_a_unit_died_exactly_one_second_from_its_signal_is_credited(direction):
    """R2: the window is inclusive. The clock is placed with set_gettime so no timer runs
    between the two events."""
    a = boot()
    if direction == "ud_after":
        _line_enf(a)
        a.set_gettime(T0 + 1.0)
        a.event_unit_died(A)
    else:
        a.event_unit_died(A)
        a.set_gettime(T0 + 1.0)
        _line_enf(a)
    a.advance(3)
    assert census(a)[BUCKET]["n"] == 1


def test_nothing_is_written_before_the_settlement_timer():
    a = boot()
    a.set_target(A, ENF, 17)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    assert 1 in a.pending_timer_delays()
    assert census(a) == {}
    assert levels(a) == [None]
    a.advance(1)
    assert BUCKET in census(a)
    assert levels(a) == [17]


def test_each_signal_arms_its_own_one_second_timer():
    a = boot()
    before = a.pending_timer_delays().count(1)
    a.xp_kill_line("Mob One", 10)
    a.advance(0.3)
    a.xp_kill_line("Mob Two", 10)
    assert a.pending_timer_delays().count(1) >= before + 2


def test_a_signal_settles_on_its_own_timer_even_when_the_unit_died_arrives_last():
    a = boot()
    _line_enf(a)
    a.advance(0.9)
    a.event_unit_died(A)
    assert census(a) == {}
    a.advance(0.1)
    assert census(a)[BUCKET]["n"] == 1


def test_a_signal_does_not_settle_before_its_timer():
    a = boot()
    _line_enf(a)
    a.event_unit_died(A)
    a.advance(0.4)
    assert census(a) == {}
    a.advance(0.5)
    assert census(a) == {}
    a.advance(0.1)
    assert census(a)[BUCKET]["n"] == 1


def test_a_victim_older_than_two_seconds_is_never_credited_by_a_later_signal():
    a = boot()
    a.event_unit_died(A)
    a.advance(2.5)
    _line_enf(a)
    a.advance(2)
    nothing_credited(a)


# ============================ more than one candidate credits none ============================

def test_two_deaths_inside_one_lines_window_credit_none_and_the_row_stays():
    a = boot()
    a.set_target(A, ENF, 16)
    a.event_unit_died(A)
    a.event_unit_died(B)
    _line_enf(a)
    settle(a)
    nothing_credited(a)
    rows = a.xp_gains()
    assert len(rows) == 1 and rows[0]["source"] == "kill" and rows[0]["mob"] == ENF
    assert rows[0]["amount"] == 276 and "mobLevel" not in rows[0]


def test_a_bystander_death_inside_a_lines_window_voids_the_pet_kill():
    a = boot()
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.4)
    a.event_unit_died(BYST)
    settle(a)
    nothing_credited(a)


def test_a_bystander_death_after_the_lines_timer_has_settled_does_not_void_it():
    a = boot()
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(1.0)
    a.event_unit_died(BYST)
    a.advance(2)
    assert census(a)[BUCKET]["n"] == 1


def test_a_bystander_death_long_before_the_line_does_not_void_it():
    a = boot()
    a.event_unit_died(BYST)
    a.advance(1.2)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1


def test_two_pet_kills_inside_one_window_credit_neither_and_a_later_one_is_fine():
    a = boot()
    a.set_pet(PET)
    a.set_target(A, ENF, 16)
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.5)
    a.set_target(B, OVR, 18)
    a.event_unit_died(B)
    a.xp_kill_line(OVR, 30)
    a.advance(2)
    assert census(a) == {}
    assert levels(a) == [None, None]
    a.advance(5)
    a.set_target(C, ENF, 16)
    a.event_unit_died(C)
    _line_enf(a)
    a.advance(1)
    assert set(census(a)) == {BUCKET} and census(a)[BUCKET]["n"] == 1


def test_a_player_party_kill_victim_is_not_a_candidate_for_a_neighbouring_pet_kill():
    a = boot()
    a.set_pet(PET)
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.5)
    a.set_target(B, OVR, 18)
    a.event_unit_died(B)
    a.xp_kill_line(OVR, 30)
    a.advance(2)
    assert {k: v["n"] for k, v in census(a).items()} == {BUCKET: 1, f"3286:{ZONE}": 1}
    assert levels(a) == [16, 18]


def test_a_pets_victim_a_moment_earlier_is_not_credited_by_the_players_own_kill_line():
    """The same-frame line is the player kill's line and is not a second signal."""
    a = boot()
    y = creature(3286, 9)
    a.event_unit_died(y)
    a.advance(0.3)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert set(census(a)) == {BUCKET}


def test_a_party_kill_victim_and_a_later_frame_line_naming_another_death_credit_both():
    """D2 item 3: the line's candidates are the victims no player PARTY_KILL names, so a
    later-frame line credits the unnamed bystander-looking death as its sole candidate."""
    a = boot()
    k18, k19 = creature(3283, 18), creature(3286, 19)
    a.party_kill(target_guid=k18)
    a.event_unit_died(k18)
    a.advance(0.2)
    a.set_target(k19, OVR, 12)
    a.event_unit_died(k19)
    a.advance(0.1)
    a.xp_kill_line(OVR, 30)
    settle(a)
    assert {k: v["n"] for k, v in census(a).items()} == {BUCKET: 1, f"3286:{ZONE}": 1}
    assert levels(a) == [12]


def test_a_later_frame_line_for_a_party_kill_victim_credits_it_once_and_pairs_no_level():
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.advance(0.3)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1
    assert levels(a) == [None]


def test_one_victim_with_two_lines_is_credited_once_and_takes_no_level():
    a = boot()
    a.set_target(A, ENF, 16)
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.3)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1
    assert levels(a) == [None, None]


def test_duplicate_unit_died_for_one_guid_is_one_candidate():
    a = boot()
    a.set_target(A, ENF, 16)
    a.event_unit_died(A)
    a.advance(0.1)
    a.event_unit_died(A)
    a.advance(0.1)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1
    assert levels(a) == [16]


def test_same_name_creatures_are_decided_by_guid_never_by_name():
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.4)
    a.event_unit_died(C)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1
    assert levels(a) == [16]


@pytest.mark.parametrize("target_name,line_mob", [("Venture Co. Overseer", ENF),
                                                  ("Venture Co. Enforcer Stormtide", ENF)])
def test_the_lines_mob_name_is_never_compared_or_stored_against_the_kill(target_name, line_mob):
    a = boot()
    g = creature(3286, 24) if target_name == "Venture Co. Overseer" else A
    npc = 3286 if g == creature(3286, 24) else 3283
    a.set_target(g, target_name, 18)
    a.event_unit_died(g)
    a.xp_kill_line(line_mob, 30)
    settle(a)
    assert census(a)[f"{npc}:{ZONE}"]["name"] == target_name
    assert levels(a) == [18]
    assert a.xp_gains()[0]["mob"] == line_mob


def test_aoe_two_party_kills_two_lines_in_one_frame_credit_both_with_no_levels():
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.party_kill(target_guid=B)
    a.event_unit_died(A)
    a.event_unit_died(B)
    _line_enf(a)
    a.xp_kill_line(OVR, 30)
    settle(a)
    got = census(a)
    assert set(got) == {BUCKET, f"3286:{ZONE}"} and all(v["n"] == 1 for v in got.values())
    assert got[BUCKET]["name"] == ENF
    assert "name" not in got[f"3286:{ZONE}"] or got[f"3286:{ZONE}"]["name"] is None
    assert levels(a) == [None, None]


def test_one_party_kill_with_two_lines_in_one_frame_pairs_no_level_and_credits_no_other_victim():
    """R3: both lines are that frame's lines, not signals, so the second death is not credited."""
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.event_unit_died(B)
    _line_enf(a)
    a.xp_kill_line(OVR, 30)
    settle(a)
    assert set(census(a)) == {BUCKET} and census(a)[BUCKET]["n"] == 1
    assert levels(a) == [None, None]


# ===================== the target match, the census bucket, the clock =====================

def test_an_untargeted_kill_is_counted_nameless_and_not_levelled():
    a = boot()
    a.set_target(B, OVR, 5)            # a different creature is targeted
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    bucket = census(a)[BUCKET]
    assert bucket["n"] == 1 and bucket.get("name") is None
    assert levels(a) == [None]


def test_the_target_is_read_at_unit_died_not_at_settlement():
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    a.set_target(B, OVR, 99)
    settle(a)
    assert census(a)[BUCKET]["name"] == ENF
    assert levels(a) == [16]


def test_a_target_acquired_after_the_unit_died_gives_no_name_and_no_level():
    a = boot()
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    a.set_target(A, ENF, 16)
    settle(a)
    assert census(a)[BUCKET].get("name") is None
    assert levels(a) == [None]


def test_an_untargeted_first_kill_leaves_a_nameless_bucket_that_a_named_kill_never_renames():
    a = boot()
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.advance(5)
    a.set_target(C, ENF, 16)
    a.party_kill(target_guid=C)
    a.event_unit_died(C)
    settle(a)
    bucket = census(a)[BUCKET]
    assert bucket["n"] == 2 and bucket.get("name") is None


def test_a_named_bucket_keeps_its_name_through_an_untargeted_kill():
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.advance(5)
    a.clear_target()
    a.party_kill(target_guid=C)
    a.event_unit_died(C)
    settle(a)
    bucket = census(a)[BUCKET]
    assert bucket["n"] == 2 and bucket["name"] == ENF


def test_the_zone_is_read_at_unit_died_not_at_settlement():
    a = boot()
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.set_location("Orgrimmar", None, None, None, mapid=85)
    settle(a)
    assert set(census(a)) == {BUCKET}


def test_the_zone_falls_back_to_zero_when_the_map_is_unknown():
    a = boot()
    a.set_location(None)
    g = creature(3653, 2)
    a.party_kill(target_guid=g)
    a.event_unit_died(g)
    settle(a)
    assert "3653:0" in census(a) and census(a)["3653:0"]["zone"] == 0


def test_first_and_last_ts_take_time_at_the_unit_died_not_at_settlement():
    a = boot()
    a.set_time(1000)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.set_time(1500)                       # time() has moved by settlement
    settle(a)
    bucket = census(a)[BUCKET]
    assert bucket["firstTs"] == 1000 and bucket["lastTs"] == 1000


def test_repeat_kills_count_and_advance_last_ts_only():
    a = boot()
    for t, serial in ((100, 1), (200, 2), (300, 3)):
        a.set_time(t)
        g = creature(3283, serial)
        a.party_kill(target_guid=g)
        a.event_unit_died(g)
        a.advance(5)
    bucket = census(a)[BUCKET]
    assert (bucket["n"], bucket["firstTs"], bucket["lastTs"]) == (3, 100, 300)


def test_the_world_kill_cap_applies_on_the_event_arm():
    a = boot()
    for i in range(WORLD_KILL_CAP):
        g = creature(100000 + i, 1)
        a.party_kill(target_guid=g)
        a.event_unit_died(g)
        a.advance(1.0)
    assert len(census(a)) == WORLD_KILL_CAP
    new = creature(300000, 1)
    a.party_kill(target_guid=new)
    a.event_unit_died(new)
    a.advance(3)
    assert f"300000:{ZONE}" not in census(a) and len(census(a)) == WORLD_KILL_CAP
    old = creature(100000, 2)
    a.party_kill(target_guid=old)
    a.event_unit_died(old)
    a.advance(3)
    assert census(a)[f"100000:{ZONE}"]["n"] == 2


def test_emitted_shapes_are_unchanged():
    a = boot()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert set(census(a)[BUCKET]) == {"npc", "name", "zone", "n", "firstTs", "lastTs"}
    assert set(a.xp_gains()[0]) <= {"ts", "amount", "restedBonus", "source", "mob", "mobLevel", "groupBonus"}
    assert a.xp_gains()[0]["mobLevel"] == 16


# ============================ lines that are never a credit signal ============================

@pytest.mark.parametrize("text", ["You gain 1050 experience.",
                                  "You gain 40 experience. (+10 group bonus)"],
                         ids=["quest-shape", "unnamed-party-kill"])
def test_an_unnamed_xp_line_is_not_a_credit_signal(text):
    a = boot()
    a.event_unit_died(A)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", text)
    settle(a)
    nothing_credited(a)
    assert all("mobLevel" not in r for r in a.xp_gains())


def test_an_exploration_line_is_not_a_credit_signal():
    a = boot()
    a.event_unit_died(A)
    a.fire("CHAT_MSG_SYSTEM", "Discovered Hillsbrad Fields: 100 experience gained")
    settle(a)
    nothing_credited(a)
    assert all("mobLevel" not in r for r in a.xp_gains())


# ================================ the dungeon run gate (D4) ================================

def _event_arm_in_a_run():
    """Forever, where the combat log is restricted: the event arm is selected, and a dungeon run
    can open."""
    return boot()


def test_the_event_arm_runs_on_a_client_without_the_combat_log():
    a = _event_arm_in_a_run()
    a.set_target(A, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET]["n"] == 1 and levels(a) == [16]


def test_a_kill_inside_an_open_run_levels_but_does_not_enter_the_world_census():
    a = _event_arm_in_a_run()
    a.enter_instance(43)
    a.fire("PLAYER_ENTERING_WORLD")
    assert a.open_run_slot() is not None, "precondition: a dungeon run is open"
    a.set_target(A, ENF, 20)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")
    settle(a)
    assert census(a) == {}
    assert levels(a) == [20]


def test_a_kill_just_before_a_run_opens_is_counted_in_the_world_census():
    a = _event_arm_in_a_run()
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    a.enter_instance(43)
    a.fire("PLAYER_ENTERING_WORLD")
    settle(a)
    assert census(a)[BUCKET]["n"] == 1


# ===================================== secret values (D6) =====================================

def test_a_secret_unit_died_guid_writes_no_kill_and_never_raises():
    a = boot()
    a.event_unit_died(a.SECRET)
    _line_enf(a)
    settle(a)
    nothing_credited(a)
    assert len(a.xp_gains()) == 1
    assert_no_error(a)


def test_a_secret_party_kill_attacker_credits_nothing():
    a = boot()
    a.party_kill(a.SECRET, A)
    a.event_unit_died(A)
    settle(a)
    nothing_credited(a)
    assert_no_error(a)


def test_a_secret_party_kill_target_credits_nothing():
    a = boot()
    a.party_kill(a.player_guid(), a.SECRET)
    a.event_unit_died(A)
    settle(a)
    nothing_credited(a)
    assert_no_error(a)


def test_a_secret_target_guid_reads_as_untargeted():
    """R4: no comparison of the secret, the kill is credited with no name and no level."""
    a = boot()
    a.set_target(a.SECRET, ENF, 16)
    a.party_kill(target_guid=A)
    a.event_unit_died(A)
    _line_enf(a)
    settle(a)
    assert census(a)[BUCKET].get("name") is None
    assert levels(a) == [None]
    assert_no_error(a)


# ============================== pending state is memory only (R5) ==============================

def test_a_reload_mid_window_drops_the_pending_signal_and_recovers():
    a = boot()
    a.set_target(A, ENF, 16)
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.3)
    a.reload()
    a.login()
    a.event_unit_died(C)
    a.advance(3)
    assert census(a) == {}
    assert levels(a) == [None], "the row the line appended before the reload keeps no level"
    d = creature(3283, 5)
    a.party_kill(target_guid=d)
    a.event_unit_died(d)
    a.advance(3)
    assert census(a)[BUCKET]["n"] == 1, "the reloaded client re-initialised cleanly"
    assert_no_error(a)


def test_a_signal_pending_at_logout_writes_nothing():
    a = boot()
    g = creature(3244, 0xC0FFEE)         # a control kill first: the arm demonstrably credits
    a.party_kill(target_guid=g)
    a.event_unit_died(g)
    a.advance(3)
    assert set(census(a)) == {CONTROL_KEY}
    a.advance(5)
    a.set_target(A, ENF, 16)
    a.event_unit_died(A)
    _line_enf(a)
    a.advance(0.3)
    a.logout()
    a.advance(2)
    assert set(census(a)) == {CONTROL_KEY}
    assert levels(a) == [None]
