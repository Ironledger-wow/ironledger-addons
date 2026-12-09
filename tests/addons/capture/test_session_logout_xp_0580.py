"""Host-side specs for ADR 0580: the logout session sample carries the live XP reading.

At PLAYER_LOGOUT teardown the client reads XP as 0/0 (and a stale level). The old guard
carried the previous SESSION SAMPLE forward, which is up to a heartbeat stale. ADR 0580
reads the level/xp/xpmax triple from the persisted `xpBar` (0444: refreshed at PLAYER_LOGIN
and every PLAYER_XP_UPDATE) and the rest facts from the newest live in-memory rest reading.

RIGHT-REASON RED: the logout row today carries the last session sample's stale values, so the
assertions on the newer live values fail on feature-missing mismatches. [GUARD] specs pin
behaviour that must survive the change.
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon

LVL, XP0, MAX = 17, 2097, 17700


def _boot(level=LVL, xp=XP0, mx=MAX, rested=27604, resting=False, reststate=1, login=True):
    """A level-17 character who logged in at `xp`, with one heartbeat sample taken."""
    a = load_addon(player_level=level)
    a.set_xp(xp, mx)
    a.set_rested(rested, resting=resting, reststate=reststate)
    a.set_time(1000)
    if login:
        a.login()
    a.time_played(45870)
    return a


def _update(a, xp, mx=MAX, level=None):
    if level is not None:
        a.set_level(level)
    a.set_xp(xp, mx)
    a.fire("PLAYER_XP_UPDATE", "player")


def _teardown(a, level=None, t=2000):
    """The teardown zero read, then PLAYER_LOGOUT."""
    if level is not None:
        a.set_level(level)
    a.set_xp(0, 0)
    a.set_rested(None)
    a.set_time(t)
    a.logout()


def _xpbar(a):
    b = a.char(REALM, "Bob").get("xpBar")
    return dict(b) if isinstance(b, dict) else b


def test_logout_carries_xp_earned_since_last_sample_from_xpbar():
    a = _boot()
    assert a.session()[-1]["xp"] == 2097
    a.set_time(1500)
    _update(a, 6546)
    _teardown(a)
    last = a.session()[-1]
    assert (last["lvl"], last["xp"], last["xpmax"]) == (17, 6546, 17700)


def test_logout_xp_comes_from_latest_update_not_first():
    a = _boot()
    a.set_time(1400)
    _update(a, 3000)
    a.set_time(1500)
    _update(a, 4200)
    _teardown(a)
    assert a.session()[-1]["xp"] == 4200
    assert _xpbar(a) == {"level": 17, "xp": 4200, "max": 17700}


def test_logout_after_midsession_ding_uses_xpbar_triple():
    a = _boot(xp=17000)
    a.set_time(1500)
    _update(a, 300, 18900, level=18)
    _teardown(a, level=17)
    last = a.session()[-1]
    assert (last["lvl"], last["xp"], last["xpmax"]) == (18, 300, 18900)


def test_relogin_uses_this_logins_reading_not_previous_xpbar():
    first = _boot(xp=500)
    assert _xpbar(first)["xp"] == 500
    b = load_addon(player_level=LVL, saved_vars=first.saved_vars())
    b.set_xp(500, MAX)            # the /played reply anchors a sample that still reads 500
    b.set_rested(27604, resting=False, reststate=1)
    b.set_time(3000)
    b.time_played(46000)
    b.set_xp(900, MAX)            # this login's reading: saved xpBar (500) is now stale
    b.login()
    _teardown(b, t=3200)
    assert b.session()[-1]["xp"] == 900


def test_logout_with_no_xpbar_stores_raw_read_without_error():
    a = _boot(login=False)
    assert _xpbar(a) in (None, {})
    _teardown(a)
    last = a.session()[-1]
    assert (last["xp"], last["xpmax"]) == (0, 0)
    assert a.error_handler_calls() == []


def test_logout_xpbar_malformed_is_ignored():
    a = _boot(login=False)
    a.g.Ironledger_CaptureDB["chars"][f"{REALM}.Bob"]["xpBar"] = a.lua.table(level="x")
    _teardown(a)
    last = a.session()[-1]
    assert (last["xp"], last["xpmax"]) == (0, 0)
    assert a.error_handler_calls() == []


def test_logout_rested_from_xp_update_reading():
    a = _boot()
    a.set_time(1500)
    a.set_rested(23000, resting=False, reststate=1)
    _update(a, 6546)
    _teardown(a)
    last = a.session()[-1]
    assert (last["rested"], last["resting"], last["reststate"]) == (23000, 0, 1)


def test_logout_rested_from_update_exhaustion_reading():
    a = _boot(rested=1000)
    a.set_time(1500)
    a.set_rested(1800, resting=False, reststate=1)
    a.fire("UPDATE_EXHAUSTION")
    _teardown(a)
    assert a.session()[-1]["rested"] == 1800


def test_logout_resting_flag_from_player_update_resting():
    a = _boot(rested=500, resting=False, reststate=2)
    a.set_time(1500)
    a.set_rested(500, resting=True, reststate=1)
    a.fire("PLAYER_UPDATE_RESTING")
    _teardown(a)
    last = a.session()[-1]
    assert (last["resting"], last["reststate"], last["rested"]) == (1, 1, 500)


def test_newer_session_sample_beats_older_event_reading():
    a = _boot(rested=1000)
    a.set_time(1100)
    a.set_rested(900, resting=False, reststate=1)
    a.fire("UPDATE_EXHAUSTION")
    a.set_time(1200)
    a.set_rested(700, resting=False, reststate=1)
    a.time_played(46000)
    _teardown(a)
    assert a.session()[-1]["rested"] == 700


def test_teardown_event_readings_do_not_poison_rest_reading():
    a = _boot(rested=1800, resting=True, reststate=1)
    a.set_xp(0, 0)
    a.set_rested(None)
    a.fire("UPDATE_EXHAUSTION")
    a.fire("PLAYER_UPDATE_RESTING")
    a.set_time(2000)
    a.logout()
    last = a.session()[-1]
    assert last["rested"] == 1800
    assert last["resting"] == 1


def test_teardown_xp_update_leaves_xpbar_and_logout_intact():
    a = _boot()
    a.set_time(1500)
    _update(a, 6546)
    a.set_xp(0, 0)
    a.fire("PLAYER_XP_UPDATE", "player")
    assert _xpbar(a) == {"level": 17, "xp": 6546, "max": 17700}
    a.set_rested(None)
    a.set_time(2000)
    a.logout()
    assert _xpbar(a) == {"level": 17, "xp": 6546, "max": 17700}
    assert a.session()[-1]["xp"] == 6546


def test_nil_exhaustion_on_valid_read_is_zero_reading():
    a = _boot(rested=1800)
    a.set_time(1500)
    a.set_rested(None, resting=False, reststate=2)
    _update(a, 3000)
    a.fire("UPDATE_EXHAUSTION")
    _teardown(a)
    assert a.session()[-1]["rested"] == 0


def test_rest_reading_does_not_leak_across_loads():
    first = _boot(rested=9000)
    b = load_addon(player_level=LVL, saved_vars=first.saved_vars())
    b.set_xp(XP0, MAX)
    b.set_rested(100, resting=False, reststate=1)
    b.set_time(3000)
    b.time_played(46000)          # this load's sample reads rested 100
    b.set_rested(300, resting=False, reststate=1)
    b.login()
    b.fire("UPDATE_EXHAUSTION")   # this load's newest live reading: 300
    _teardown(b, t=3200)
    assert b.session()[-1]["rested"] == 300     # not 9000 (load 1), not 100 (older sample)


# ── guards ───────────────────────────────────────────────────────────────────
def test_valid_logout_read_is_stored_raw():
    """[GUARD] A valid (non-zero) teardown read is stored as read, never replaced by xpBar."""
    a = _boot()
    a.set_xp(5000, MAX)           # no event: xpBar still says 2097
    a.set_time(2000)
    a.logout()
    assert a.session()[-1]["xp"] == 5000


def test_at_cap_logout_unchanged():
    """[GUARD] At the level cap the bar is legitimately 0/0 and is stored as read."""
    a = load_addon(player_level=60)
    a.set_xp(0, 0)
    a.set_time(1000)
    a.login()
    a.time_played(45870)
    a.set_time(2000)
    a.logout()
    last = a.session()[-1]
    assert (last["lvl"], last["xp"], last["xpmax"]) == (60, 0, 0)


def test_logout_does_not_append_xp_gains():
    """[GUARD] The logout sample is session telemetry only; it books no XP row."""
    a = _boot()
    a.set_time(1500)
    _update(a, 6546)
    a.flush_timers()              # the debounced ledger books the update's gain now
    before = a.char(REALM, "Bob").get("xp_gains")
    n = len(before) if isinstance(before, dict) else 0
    _teardown(a)
    after = a.char(REALM, "Bob").get("xp_gains")
    assert (len(after) if isinstance(after, dict) else 0) == n


def test_double_logout_same_second_keeps_live_values():
    """The same-second coalesced logout row is replaced wholesale and must hold the live xp."""
    a = _boot()
    a.set_time(1500)
    _update(a, 6546)
    a.set_xp(0, 0)
    a.set_rested(None)
    a.set_time(2000)
    a.logout()
    n = len(a.session())
    a.logout()
    assert len(a.session()) == n
    assert a.session()[-1]["xp"] == 6546


def test_schema_version_is_at_least_127():
    a = _boot()
    assert a.db()["v"] >= 127
