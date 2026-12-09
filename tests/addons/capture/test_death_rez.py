"""ADR 0383 (a death ends when the character is alive again), Lua addon side. Red phase (ADR 0139).

Binding plan: D1 (the rez time is the first `PLAYER_ALIVE` / `PLAYER_UNGHOST` at which
`UnitIsDeadOrGhost("player")` is false; never `UnitHealth`), D2 (`releaseTs` stamped once, at the
first such event where `UnitIsGhost("player")` is true), D6 (open, killer, double-`PLAYER_DEAD`,
loadout stamp and logout flush unchanged), D7 (`SCHEMA_VERSION` >= 86), R1 (`rezRule = 1` marks
every row the bumped addon closes or flushes), R3 (an unreadable state closes nothing and
stamps no release), R4 (the four life mocks exist on every profile, default alive), R8 (a
`/reload` with no logout drops the open death, 0114's behaviour).

Sequences T1-T3 use the epochs measured in the resurrection probe
(`client_profiles/measurements/forever_beta_1.60.1.70291_resurrection_probe.json`). The death
recap identifies the death.

Right-reason red: today both events close at the first fire with `rezTs = time()`, never stamp
`releaseTs` or `rezRule`, and `SCHEMA_VERSION` is 85.
"""
from __future__ import annotations

import pytest

from tests.kill_event_support import boot as boot_forever
from tests.kill_event_support import creature
from tests.wow_addon_harness import SCHEMA_VERSION, load_client_profile

THORN = creature(3268, 1)


def _boot():
    return boot_forever()


def _recap(ident):
    return [{"event": "SWING_DAMAGE", "sourceGUID": THORN, "timestamp": ident, "amount": 40,
             "overkill": 0}]


def _die(a, t, state="dead"):
    """One death: the recap identity staged, `PLAYER_DEAD` fired twice (measured)."""
    a.set_death_recap(_recap(float(t) + 0.5))
    a.event_at(t, "PLAYER_DEAD", state)
    a.event_at(t, "PLAYER_DEAD", state)


def _only(a):
    rows = a.deaths()
    assert len(rows) == 1, rows
    return rows[0]


def _spirit_healer(a, t=1791666116):
    _die(a, t)
    a.event_at(t + 1, "PLAYER_ALIVE", "ghost")
    a.event_at(t + 7, "PLAYER_UNGHOST", "alive")


# ============================ the three measured paths ============================

def test_player_spell_rez_without_release_closes_at_alive_event():
    a = _boot()
    _die(a, 1791665935)
    a.event_at(1791665968, "RESURRECT_REQUEST", "dead", "Bustin Myface")
    assert a.deaths() == []                         # a rez request closes and stamps nothing
    a.event_at(1791665972, "PLAYER_ALIVE", "alive")
    row = _only(a)
    assert row["ts"] == 1791665935
    assert row["rezTs"] == 1791665972
    assert "releaseTs" not in row
    assert row["rezRule"] == 1


def test_spirit_healer_stamps_release_at_alive_then_rez_at_unghost():
    a = _boot()
    _die(a, 1791666116)
    a.event_at(1791666117, "PLAYER_ALIVE", "ghost")
    assert a.deaths() == []                         # the release does not close the death
    a.event_at(1791666123, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert (row["ts"], row["releaseTs"], row["rezTs"]) == (1791666116, 1791666117, 1791666123)
    assert row["rezRule"] == 1


def test_corpse_run_release_at_one_second_rez_at_thirty():
    a = _boot()
    _die(a, 1791666137)
    a.event_at(1791666138, "PLAYER_ALIVE", "ghost")
    a.event_at(1791666167, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert (row["ts"], row["releaseTs"], row["rezTs"]) == (1791666137, 1791666138, 1791666167)
    assert row["rezRule"] == 1


@pytest.mark.parametrize("closer", ["PLAYER_ALIVE", "PLAYER_UNGHOST"])
def test_ghost_rez_by_spell_closes_at_whichever_event_fires(closer):
    a = _boot()
    _die(a, 1000)
    a.event_at(1001, "PLAYER_ALIVE", "ghost")
    a.event_at(1040, closer, "alive")
    row = _only(a)
    assert (row["releaseTs"], row["rezTs"]) == (1001, 1040)


# ============================ ordering / state ============================

def test_early_events_while_dead_or_ghost_do_not_close():
    a = _boot()
    _die(a, 1000)
    for t, ev, st in [(1002, "PLAYER_ALIVE", "dead"), (1003, "PLAYER_UNGHOST", "dead"),
                      (1005, "PLAYER_ALIVE", "ghost"), (1006, "PLAYER_UNGHOST", "ghost")]:
        a.event_at(t, ev, st)
        assert a.deaths() == []
    a.logout()
    row = _only(a)
    assert row["releaseTs"] == 1005                 # a "dead" event stamped no release
    assert "rezTs" not in row


def test_release_stamped_once_first_ghost_event_wins():
    a = _boot()
    _die(a, 1000)
    a.event_at(1010, "PLAYER_ALIVE", "ghost")
    a.event_at(1020, "PLAYER_UNGHOST", "ghost")
    a.event_at(1050, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert (row["releaseTs"], row["rezTs"]) == (1010, 1050)


def test_close_is_idempotent_second_event_after_close_is_noop():
    a = _boot()
    _spirit_healer(a)
    before = _only(a)
    a.event_at(1791666130, "PLAYER_ALIVE", "alive")
    after = _only(a)
    assert after["rezTs"] == before["rezTs"] == 1791666123
    assert after == before


def test_rez_event_with_no_ghost_event_seen_has_no_release():
    a = _boot()
    _die(a, 1000)
    a.event_at(1030, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert row["rezTs"] == 1030
    assert "releaseTs" not in row


def test_release_does_not_leak_into_the_next_death():
    a = _boot()
    _spirit_healer(a, 1000)
    _die(a, 2000)
    a.event_at(2030, "PLAYER_ALIVE", "alive")
    first, second = a.deaths()
    assert first["releaseTs"] == 1001
    assert second["rezTs"] == 2030
    assert "releaseTs" not in second


def test_health_is_never_consulted_alive_means_unitisdeadorghost_false():
    a = _boot()
    a.set_unit_health("secret")
    _die(a, 1000)
    a.event_at(1037, "PLAYER_ALIVE", "alive")
    assert _only(a)["rezTs"] == 1037
    assert a.error_handler_calls() == []


def test_a_dead_character_with_positive_health_does_not_close():
    a = _boot()
    a.set_unit_health(100)
    _die(a, 1000)
    a.event_at(1010, "PLAYER_ALIVE", "dead")
    assert a.deaths() == []


def test_an_alive_character_with_zero_health_closes():
    a = _boot()
    a.set_unit_health(0)
    _die(a, 1000)
    a.event_at(1010, "PLAYER_ALIVE", "alive")
    assert _only(a)["rezTs"] == 1010


def test_closing_never_calls_unithealth():
    a = _boot()
    a.set_life_api_error("UnitHealth")             # any call would raise into the handler
    _die(a, 1000)
    a.event_at(1005, "PLAYER_ALIVE", "ghost")
    a.event_at(1040, "PLAYER_UNGHOST", "alive")
    assert _only(a)["rezTs"] == 1040
    assert a.error_handler_calls() == []


# ============================ D6 unchanged ============================

def test_double_player_dead_still_one_row_with_new_close():
    a = _boot()
    _die(a, 1000)
    a.event_at(1001, "PLAYER_DEAD", "dead")        # a third fire while open is still a no-op
    a.event_at(1005, "PLAYER_ALIVE", "ghost")
    a.event_at(1030, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert row["ts"] == 1000
    assert row["killerGuid"] == THORN


def test_second_player_dead_after_close_with_same_recap_identity_writes_nothing():
    a = _boot()
    _die(a, 1000)
    a.event_at(1005, "PLAYER_ALIVE", "ghost")
    a.event_at(1030, "PLAYER_UNGHOST", "alive")
    a.event_at(1031, "PLAYER_DEAD", "dead")        # same recap still staged: the same death
    a.logout()
    assert len(a.deaths()) == 1


def test_closed_row_keeps_loadout_stamp_and_killer():
    from tests.loadout_support import FP_A, TANK, WALL, boot, login_read, new_set

    a = boot()
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    login_read(a)
    a.set_death_recap(_recap(3000.5))
    a.event_at(3000, "PLAYER_DEAD", "dead")
    a.event_at(3001, "PLAYER_ALIVE", "ghost")
    a.event_at(3030, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert row["loadout"] == {"build": FP_A, "set": 0, "setSince": WALL}
    assert row["killerGuid"] == THORN
    assert (row["releaseTs"], row["rezTs"]) == (3001, 3030)


# ============================ login, reload, logout ============================

@pytest.mark.parametrize("state", ["alive", "ghost"])
def test_login_player_alive_with_no_open_death_is_a_noop(state):
    a = _boot()
    a.login()
    a.event_at(1000, "PLAYER_ALIVE", state)
    assert a.deaths() == []
    assert "deaths" not in a.char()
    assert a.error_handler_calls() == []


def test_logout_flush_without_release_has_neither_ts_and_is_marked():
    a = _boot()
    _die(a, 1000)
    a.logout()
    row = _only(a)
    assert "rezTs" not in row and "releaseTs" not in row
    assert row["rezRule"] == 1


def test_logout_flush_after_release_keeps_release_ts():
    a = _boot()
    _die(a, 1000)
    a.event_at(1004, "PLAYER_ALIVE", "ghost")
    a.logout()
    row = _only(a)
    assert row["releaseTs"] == 1004
    assert "rezTs" not in row
    assert row["rezRule"] == 1


def test_logout_flush_does_not_read_life_state():
    a = _boot()
    _die(a, 1000)
    a.set_life_state("alive")                       # alive now, but no event fired
    a.logout()
    assert "rezTs" not in _only(a)


def test_logout_with_no_open_death_after_a_closed_one_adds_nothing():
    a = _boot()
    _spirit_healer(a)
    a.logout()
    assert len(a.deaths()) == 1


def test_flush_then_reload_then_login_alive_adds_no_duplicate():
    a = _boot()
    _die(a, 1000)
    a.event_at(1004, "PLAYER_ALIVE", "ghost")
    a.logout()
    flushed = _only(a)
    a.reload()
    a.login()
    a.event_at(1100, "PLAYER_ALIVE", "alive")
    assert _only(a) == flushed


def test_reload_mid_death_without_logout_loses_the_open_death_but_never_corrupts():
    """Characterization (R8): the open death is memory only; a real /reload fires
    PLAYER_LOGOUT, which flushes it (previous test)."""
    a = _boot()
    _die(a, 1000)
    a.set_life_state("ghost")
    a.reload()
    a.login()
    a.event_at(1010, "PLAYER_ALIVE", "ghost")
    a.event_at(1040, "PLAYER_UNGHOST", "alive")
    assert a.deaths() == []
    assert a.error_handler_calls() == []


# ============================ unreadable state (R3) ============================

def _unreadable(a, mode, *names):
    if mode == "raises":
        a.set_life_api_error(*names)
    elif mode == "secret":
        a.set_life_api_secret(*names)
    else:                                           # "absent": the global does not exist
        for n in names:
            setattr(a.g, n, None)


@pytest.mark.parametrize("mode", ["raises", "secret", "absent"])
def test_unreadable_dead_or_ghost_closes_nothing_and_stamps_no_release(mode):
    a = _boot()
    _die(a, 1000)
    _unreadable(a, mode, "UnitIsDeadOrGhost")
    a.event_at(1005, "PLAYER_ALIVE", "ghost")
    a.event_at(1040, "PLAYER_UNGHOST", "alive")
    assert a.deaths() == []
    assert a.error_handler_calls() == []
    a.logout()
    row = _only(a)
    assert "rezTs" not in row and "releaseTs" not in row


@pytest.mark.parametrize("mode", ["raises", "secret"])
def test_a_later_readable_alive_event_closes_after_an_unreadable_one(mode):
    a = _boot()
    _die(a, 1000)
    _unreadable(a, mode, "UnitIsDeadOrGhost")
    a.event_at(1005, "PLAYER_ALIVE", "ghost")
    a.set_life_api_error("UnitIsDeadOrGhost", flag=False)
    a.set_life_api_secret("UnitIsDeadOrGhost", flag=False)
    a.event_at(1040, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert row["rezTs"] == 1040
    assert "releaseTs" not in row                   # the unreadable event stamped none


@pytest.mark.parametrize("mode", ["raises", "secret", "absent"])
def test_unreadable_ghost_stamps_no_release_and_the_death_still_closes(mode):
    a = _boot()
    _die(a, 1000)
    _unreadable(a, mode, "UnitIsGhost")
    a.event_at(1005, "PLAYER_ALIVE", "ghost")
    a.event_at(1040, "PLAYER_UNGHOST", "alive")
    row = _only(a)
    assert row["rezTs"] == 1040
    assert "releaseTs" not in row
    assert a.error_handler_calls() == []


# ============================ schema + profile ============================

def test_schema_version_floor_after_0383():
    assert SCHEMA_VERSION >= 86
    a = _boot()
    _spirit_healer(a)
    assert a.db()["v"] == SCHEMA_VERSION


def test_profile_forever_lists_the_four_measured_accessors():
    api = load_client_profile("forever")["api"]
    for name in ("UnitIsDeadOrGhost", "UnitIsGhost", "UnitIsDead", "UnitHealth"):
        assert name in api


def test_life_mocks_exist_on_every_profile_default_alive():
    """Harness validation (R4): plain booleans, default alive, UnitHealth secret."""
    a = _boot()
    g = a.g
    assert (g.UnitIsDeadOrGhost("player"), g.UnitIsGhost("player"), g.UnitIsDead("player")) \
        == (False, False, False)
    health = g.UnitHealth("player")
    assert a.g.issecretvalue(health)
    a.set_life_state("ghost")
    assert (g.UnitIsDeadOrGhost("player"), g.UnitIsGhost("player"), g.UnitIsDead("player")) \
        == (True, True, False)
    a.set_life_state("dead")
    assert (g.UnitIsDeadOrGhost("player"), g.UnitIsGhost("player"), g.UnitIsDead("player")) \
        == (True, False, True)
