"""ADR 0393 -- the hearthstone cooldown, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures the Hearthstone (item 6948) cooldown into a new latest-wins
`char["hearth"]` section, written by a NEW file `addons/Ironledger_Capture/Hearthstone.lua`
(toc, after `TradeLedger.lua`; private namespace `ns`). Forever only; specs drive the REAL addon
through `tests/wow_addon_harness.py`.

Ratified interface (orchestrator plan, pass 1): section `{ts=time(), item=6948, ready=<int epoch>|nil,
duration=<int>, enabled=<bool>, bind=<string>|nil}`; `C_Container.GetItemCooldown(6948)` is read ONLY
on BAG_UPDATE_COOLDOWN and HEARTHSTONE_BOUND (never at PLAYER_LOGIN / PLAYER_ENTERING_WORLD /
PLAYER_LOGOUT); start, duration and enable each pass `ns.cleanNumber` and any nil, a negative
duration, or a raising call skips the write (the previous section stays byte-identical);
`enable == 0` -> `enabled=false`, no `ready`; `duration > 0` and enabled -> `ready =
floor(time() + (start + duration - GetTime()) + 0.5)` from the RAW numbers; `duration == 0` -> no
`ready`, `enabled=true`; stored `duration = floor(raw + 0.5)`; `bind = GetBindLocation()` when it
answers a non-empty non-secret string, else absent (a write still happens; a later unreadable bind
clears a stored one). A rewrite happens only when, against the STORED section, ready flips
nil<->number, `|new - stored| > 1`, enabled differs, or bind differs. FACETS `["hearth"]` needs
C_Container.GetItemCooldown, GetTime and event:BAG_UPDATE_COOLDOWN; GetBindLocation and
HEARTHSTONE_BOUND are optional. Only item 6948 is ever read.

Every `[RED]` fails today because the facet does not exist; `[GUARD]` passes today and stays green.
Lens origin of each spec is tagged L2 (adversarial) / L3 (stateful).
"""
from __future__ import annotations

import re

import pytest

from tests.wow_addon_harness import (SCHEMA_VERSION, addon_dir, addon_files_from_toc,
                                     load_addon)

T0 = 1790000000
G0 = 1000.0
STONE = 6948
FIELDS = {"ts", "item", "ready", "duration", "enabled", "bind"}


# -- helpers -------------------------------------------------------------------

def _boot(**kw):
    """A booted Forever addon, the wall clock at T0 and the frame clock at G0 (independent
    zeros), the measured bind staged, the stone ready."""
    a = load_addon(client="forever", **kw)
    a.set_time(T0)
    a.set_gettime(G0)
    a.set_bind_location("The Crossroads")
    a.set_item_cooldown(STONE, 0, 0, 1)
    return a


def _read(a, event="BAG_UPDATE_COOLDOWN"):
    a.fire(event)


def _cast(a, duration=3600, start=None, enable=1):
    """A cooldown that started `start` (default: now on the frame clock)."""
    a.set_item_cooldown(STONE, G0 if start is None else start, duration, enable)


def _ready_at(a, target, now):
    """Move wall time to `now` and stage a read whose computed ready is exactly `target`."""
    a.set_time(now)
    a.set_item_cooldown(STONE, G0, target - now, 1)


def _section(a):
    s = a.hearth()
    assert s, "no hearth section was written"
    return s


# -- the section ---------------------------------------------------------------

def test_cast_read_stores_the_whole_section_with_absolute_ready():
    """[RED] L2+L3: the measured cast (start == GetTime, 3600 s) writes the full section; ready is
    an absolute epoch."""
    a = _boot()
    _cast(a)
    _read(a)
    assert a.hearth() == {"ts": T0, "item": STONE, "ready": T0 + 3600, "duration": 3600,
                          "enabled": True, "bind": "The Crossroads"}


def test_ready_stone_stores_a_row_with_no_ready_key():
    """[RED] L2+L3: (0, 0, 1) is stored so 'ready' is distinguishable from 'not captured'; never a
    fabricated ready time."""
    a = _boot()
    _read(a)
    assert a.hearth() == {"ts": T0, "item": STONE, "duration": 0, "enabled": True,
                          "bind": "The Crossroads"}
    assert "ready" not in a.hearth()


@pytest.mark.parametrize("start,duration", [(0, 3600), (G0 - 100, 3600), (0, 0)])
def test_on_hold_enable_zero_is_disabled_with_no_ready(start, duration):
    """[RED] L2+L3: enable == 0 means the clock has not started: enabled false and no ready, even
    with a past start or a positive duration (the enable check wins)."""
    a = _boot()
    a.set_item_cooldown(STONE, start, duration, 0)
    _read(a)
    s = _section(a)
    assert s["enabled"] is False
    assert "ready" not in s
    assert s["duration"] == duration


@pytest.mark.parametrize("remaining,offset", [(3600.4, 3600), (3600.5, 3601), (3599.4, 3599),
                                              (3599.5, 3600)])
def test_ready_rounds_half_up(remaining, offset):
    """[RED] L2: ready = floor(time() + remaining + 0.5), the off-by-one boundary."""
    a = _boot()
    a.set_item_cooldown(STONE, G0, remaining, 1)
    _read(a)
    assert _section(a)["ready"] == T0 + offset


@pytest.mark.parametrize("gt,start,duration,offset", [
    (5.0, 5.0, 3600, 3600),
    (1571703.413, 1571703.413, 3600, 3600),
    (1571700.25, 1571700.25, 3600.49, 3600),
    (1571700.25, 1571700.25, 3600.5, 3601),
    (1571700.25, 1571600.0, 3600, 3500),
])
def test_ready_is_derived_by_difference_so_the_clock_zeros_never_leak(gt, start, duration, offset):
    """[RED] L2+L3: GetTime and time() have unrelated zeros; ready is the difference added to the
    epoch, never a zero-based startTime added to it."""
    a = _boot()
    a.set_gettime(gt)
    a.set_item_cooldown(STONE, start, duration, 1)
    _read(a)
    assert _section(a)["ready"] == T0 + offset


def test_relog_reading_counted_from_cast_start_replaces_the_cast_reading():
    """[RED] L2: the measured relog read counts from the cast start (9.6 s earlier): a > 1 s change
    replaces the section, ts and all."""
    a = _boot()
    a.set_gettime(1571703.413)
    a.set_item_cooldown(STONE, 1571703.413, 3600, 1)
    _read(a)
    assert _section(a)["ready"] == T0 + 3600
    a.set_time(T0 + 78)
    a.set_gettime(1571780.756)
    a.set_item_cooldown(STONE, 1571693.841, 3600, 1)
    _read(a)
    assert _section(a)["ready"] == T0 + 3591
    assert _section(a)["ts"] == T0 + 78


def test_global_cooldown_is_stored_like_any_read_then_cleared_by_the_ready_read():
    """[RED] L2+L3: a 1.5 s GCD read is stored (no special case; duration rounds to 2); the
    following (0, 0, 1) read clears ready (number -> nil is a change)."""
    a = _boot()
    a.set_gettime(1571618.722)
    a.set_item_cooldown(STONE, 1571618.537, 1.5, 1)
    _read(a)
    first = _section(a)
    assert first["enabled"] is True
    assert first["ready"] == T0 + 1
    assert first["duration"] == 2
    a.set_time(T0 + 10)
    a.set_gettime(1571628.672)
    a.set_item_cooldown(STONE, 0, 0, 1)
    _read(a)
    second = _section(a)
    assert "ready" not in second
    assert second["duration"] == 0
    assert second["ts"] == T0 + 10


def test_duration_is_stored_as_whole_seconds():
    """[RED] L2: the duration field is an integer, rounded half up (1.5 -> 2), 3600 stays 3600."""
    a = _boot()
    a.set_item_cooldown(STONE, G0, 1.5, 1)
    _read(a)
    d = _section(a)["duration"]
    assert d == 2 and isinstance(d, int)
    b = _boot()
    _cast(b)
    _read(b)
    assert _section(b)["duration"] == 3600 and isinstance(_section(b)["duration"], int)


def test_section_is_one_latest_wins_table_with_only_the_planned_keys():
    """[RED] L2: three changing reads leave ONE section (no ring, no numeric keys)."""
    a = _boot()
    for i, target in enumerate((T0 + 3600, T0 + 3000, T0 + 100)):
        _ready_at(a, target, T0 + i)
        _read(a)
        s = _section(a)
        assert set(s) <= FIELDS
        assert s["ready"] == target


# -- skipped reads -------------------------------------------------------------

_BAD = [
    ("secret_start", dict(start="secret", duration=3600, enable=1)),
    ("secret_duration", dict(start=G0, duration="secret", enable=1)),
    ("secret_enable", dict(start=G0, duration=3600, enable="secret")),
    ("secret_all", dict(start=G0, duration=3600, enable=1, secret="all")),
    ("string_duration", dict(start=G0, duration="abc", enable=1)),
    ("numeric_string_duration", dict(start=G0, duration="3600", enable=1)),
    ("table_duration", dict(start=G0, duration=3600, enable=1, nonnumeric={})),
    ("nil_start", dict(start=None, duration=3600, enable=1)),
    ("nil_duration", dict(start=G0, duration=None, enable=1)),
    ("nil_enable", dict(start=G0, duration=3600, enable=None)),
    ("all_nil", dict(start=None, duration=None, enable=None)),
    ("negative_duration", dict(start=G0, duration=-5, enable=1)),
    ("raises", dict(start=G0, duration=3600, enable=1, raises=True)),
]


@pytest.mark.parametrize("bad", [b for _, b in _BAD], ids=[n for n, _ in _BAD])
def test_unreadable_answer_skips_the_write_and_keeps_the_previous_section(bad):
    """[RED] L2+L3: a secret / non-number / nil / negative / raising answer writes nothing: the
    earlier section stays byte-identical (ts included), no sentinel is saved, no Lua error."""
    a = _boot()
    _cast(a)
    _read(a)
    before = dict(_section(a))
    a.set_time(T0 + 40)
    kw = dict(bad)
    a.set_item_cooldown(STONE, kw.pop("start"), kw.pop("duration"), kw.pop("enable"), **kw)
    _read(a)
    assert a.hearth() == before
    assert "__secret__" not in a.saved_variables_text()


@pytest.mark.parametrize("bad", [b for _, b in _BAD], ids=[n for n, _ in _BAD])
def test_unreadable_first_answer_writes_no_section_at_all(bad):
    """[GUARD] L2+L3: with no prior section a bad answer never fabricates one (passes today
    because nothing is written; it must stay so once the facet lands)."""
    a = _boot()
    kw = dict(bad)
    a.set_item_cooldown(STONE, kw.pop("start"), kw.pop("duration"), kw.pop("enable"), **kw)
    _read(a)
    assert a.hearth() == {}
    assert "hearth" not in a.char()


def test_client_lacking_the_cooldown_accessor_writes_nothing_and_does_not_crash():
    """[GUARD] L2: C_Container.GetItemCooldown absent -> inert; the addon still boots (passes today)."""
    a = _boot(absent_api=("C_Container.GetItemCooldown",))
    _read(a)
    assert a.hearth() == {}
    assert a.item_cooldown_reads() == 0
    _refresh(a)
    assert a.db()["chars"]


# -- the rewrite rule ----------------------------------------------------------

@pytest.mark.parametrize("target,rewritten", [
    (T0 + 3601, False), (T0 + 3599, False), (T0 + 3600, False),
    (T0 + 3602, True), (T0 + 3598, True),
])
def test_one_second_of_ready_drift_is_no_change_two_seconds_is(target, rewritten):
    """[RED] L2+L3: against the STORED ready, |delta| <= 1 leaves the section (ts included)
    alone; > 1 rewrites it."""
    a = _boot()
    _cast(a)
    _read(a)
    _ready_at(a, target, T0 + 6)
    _read(a)
    s = _section(a)
    if rewritten:
        assert (s["ready"], s["ts"]) == (target, T0 + 6)
    else:
        assert (s["ready"], s["ts"]) == (T0 + 3600, T0)


def test_drift_is_judged_against_the_stored_value_not_a_rolling_baseline():
    """[RED] L3: 3600 -> 3601 (no change) -> 3602 (delta 2 vs the STORED 3600: rewrite) -> 3601
    (delta 1 vs the new stored 3602: no change)."""
    a = _boot()
    _cast(a)
    _read(a)
    _ready_at(a, T0 + 3601, T0 + 5)
    _read(a)
    assert (_section(a)["ready"], _section(a)["ts"]) == (T0 + 3600, T0)
    _ready_at(a, T0 + 3602, T0 + 6)
    _read(a)
    assert (_section(a)["ready"], _section(a)["ts"]) == (T0 + 3602, T0 + 6)
    _ready_at(a, T0 + 3601, T0 + 7)
    _read(a)
    assert (_section(a)["ready"], _section(a)["ts"]) == (T0 + 3602, T0 + 6)


def test_unrelated_bag_cooldown_events_leave_the_section_byte_identical():
    """[RED] L2+L3: BAG_UPDATE_COOLDOWN fires for any bag item; the same absolute reading re-read
    later (frame clock advanced with the wall clock) does not churn ts, even x50."""
    a = _boot()
    _cast(a)
    _read(a)
    before = dict(_section(a))
    a.set_time(T0 + 300)
    a.set_gettime(G0 + 300)
    for _ in range(50):
        _read(a)
    assert a.hearth() == before


def test_a_ready_to_nil_transition_clears_the_stored_ready_key():
    """[RED] L2: number -> nil rewrites and the ready key is gone (never left stale: a false
    future time)."""
    a = _boot()
    _cast(a)
    _read(a)
    a.set_time(T0 + 3601)
    a.set_item_cooldown(STONE, 0, 0, 1)
    _read(a)
    s = _section(a)
    assert "ready" not in s and s["ts"] == T0 + 3601


def test_nil_to_ready_transition_sets_it():
    """[RED] L2: nil -> number rewrites even though a second apart."""
    a = _boot()
    _read(a)
    assert "ready" not in a.hearth()
    a.set_time(T0 + 1)
    _cast(a)
    _read(a)
    assert _section(a)["ready"] == T0 + 1 + 3600


def test_enabled_flip_alone_rewrites_even_though_ready_is_nil_on_both_sides():
    """[RED] L3: nil == nil must not hide an enabled change."""
    a = _boot()
    _read(a)
    a.set_time(T0 + 9)
    a.set_item_cooldown(STONE, 0, 0, 0)
    _read(a)
    assert a.hearth() == {"ts": T0 + 9, "item": STONE, "duration": 0, "enabled": False,
                          "bind": "The Crossroads"}


# -- the bind ------------------------------------------------------------------

def test_hearthstone_bound_rewrites_on_a_bind_change_with_the_cooldown_identical():
    """[RED] L2+L3: HEARTHSTONE_BOUND triggers a read; a changed bind alone rewrites (new ts); the
    next BAG_UPDATE_COOLDOWN refreshes it too."""
    a = _boot()
    _read(a)
    a.set_time(T0 + 50)
    a.set_bind_location("Orgrimmar")
    _read(a, "HEARTHSTONE_BOUND")
    assert a.hearth() == {"ts": T0 + 50, "item": STONE, "duration": 0, "enabled": True,
                          "bind": "Orgrimmar"}
    a.set_time(T0 + 60)
    a.set_bind_location("Undercity")
    _read(a)
    assert (_section(a)["bind"], _section(a)["ts"]) == ("Undercity", T0 + 60)


@pytest.mark.parametrize("how", ["nil", "empty", "secret", "raises", "accessor_absent"])
def test_unreadable_bind_still_writes_the_cooldown_with_bind_absent(how):
    """[RED] L2+L3: bind is display-only; an unreadable one never costs the cooldown and is never
    '' or the sentinel."""
    kw = {"absent_api": ("GetBindLocation",)} if how == "accessor_absent" else {}
    a = _boot(**kw)
    if how == "nil":
        a.set_bind_location(None)
    elif how == "empty":
        a.set_bind_location("")
    elif how == "secret":
        a.set_bind_location("secret")
    elif how == "raises":
        a.set_bind_location("x", raises=True)
    _cast(a)
    _read(a)
    assert a.hearth() == {"ts": T0, "item": STONE, "ready": T0 + 3600, "duration": 3600,
                          "enabled": True}
    assert "__secret__" not in a.saved_variables_text()


def test_bind_going_unreadable_after_a_good_read_clears_it():
    """[RED] L3: a later unreadable bind with the same cooldown rewrites with bind absent."""
    a = _boot()
    _read(a)
    assert _section(a)["bind"] == "The Crossroads"
    a.set_time(T0 + 10)
    a.set_bind_location(None)
    _read(a)
    assert "bind" not in a.hearth()
    assert _section(a)["ts"] == T0 + 10


def test_hearthstone_bound_with_an_unreadable_cooldown_does_not_write():
    """[RED] L2: the bind event goes through the same read; a secret cooldown skips the write even
    with a new bind (none fabricated, a prior section unchanged)."""
    a = _boot()
    a.set_bind_location("Orgrimmar")
    a.set_item_cooldown(STONE, 0, 0, 1, secret="all")
    _read(a, "HEARTHSTONE_BOUND")
    assert a.hearth() == {}
    b = _boot()
    _cast(b)
    _read(b)
    before = dict(_section(b))
    b.set_time(T0 + 5)
    b.set_bind_location("Orgrimmar")
    b.set_item_cooldown(STONE, 0, 0, 1, secret="all")
    _read(b, "HEARTHSTONE_BOUND")
    assert b.hearth() == before


# -- triggers ------------------------------------------------------------------

def test_login_and_entering_world_take_no_read():
    """[RED] L2+L3: a PLAYER_LOGIN / PLAYER_ENTERING_WORLD read could land before the server's
    reading and capture a stale ready; only the later BAG_UPDATE_COOLDOWN writes."""
    a = _boot()
    a.login()
    a.fire("PLAYER_ENTERING_WORLD")
    assert a.item_cooldown_calls() == []
    assert a.hearth() == {}
    a.set_item_cooldown(STONE, G0 - 86.9, 3600, 1)
    _read(a)
    assert a.item_cooldown_calls() == [STONE]
    assert _section(a)["ready"] == T0 + 3513


def test_logout_takes_no_read_and_keeps_a_near_future_ready():
    """[RED] L2+L3: nothing reads the cooldown at PLAYER_LOGOUT (accessors misreport during
    teardown); a section holding a GCD ready survives it."""
    a = _boot()
    a.set_item_cooldown(STONE, G0, 1.5, 1)
    _read(a)
    n = a.item_cooldown_reads()
    a.set_item_cooldown(STONE, 0, 0, 1)   # a logout read would clear it
    a.logout()
    assert a.item_cooldown_reads() == n
    assert _section(a)["ready"] == T0 + 2


def test_only_the_hearthstone_is_ever_read():
    """[RED] L2: the 24 h Crumbling Hearthstone (282006) and every other item are out of scope."""
    a = _boot()
    a.set_item_cooldown(282006, G0, 86400, 1)
    _read(a)
    _read(a, "HEARTHSTONE_BOUND")
    assert set(a.item_cooldown_calls()) == {STONE}
    s = _section(a)
    assert s["item"] == STONE and "ready" not in s


def test_reload_keeps_the_section_and_installs_one_listener_set():
    """[RED] L3: after a /reload the section persists and one BAG_UPDATE_COOLDOWN performs exactly
    one read (no doubled listener)."""
    a = _boot()
    _cast(a)
    _read(a)
    before = dict(_section(a))
    a.reload()
    assert a.hearth() == before
    n = a.item_cooldown_reads()
    a.set_item_cooldown(STONE, 0, 0, 1)
    a.set_time(T0 + 70)
    _read(a)
    assert a.item_cooldown_reads() - n == 1
    assert a.hearth() == {"ts": T0 + 70, "item": STONE, "duration": 0, "enabled": True,
                          "bind": "The Crossroads"}


def test_other_facets_do_not_disturb_the_section_and_it_does_not_disturb_them():
    """[RED] L3: a debounced money capture after a hearth write leaves the section identical and
    the money history intact."""
    a = _boot()
    _cast(a)
    _read(a)
    before = dict(_section(a))
    a.set_money(7603)
    a.player_money()
    a.flush_timers()
    assert a.hearth() == before
    money = a.char().get("money")
    last = money[max(money)] if isinstance(money, dict) else money[-1]
    assert last["copper"] == 7603


# -- capability report (ADR 0353) ----------------------------------------------

def _refresh(a):
    """Drive one entry() refresh so the capability report is written."""
    a._refresh_n = getattr(a, "_refresh_n", 0) + 1
    a.set_money(5000 + a._refresh_n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _hearth_unavailable(a):
    _refresh(a)
    report = a.unavailable()
    assert report is not None, "the character entry carries no `unavailable` report"
    return "hearth" in report


@pytest.mark.parametrize("kw", [
    dict(absent_api=("C_Container.GetItemCooldown",)),
    dict(absent_api=("GetTime",)),
    dict(absent_events=("BAG_UPDATE_COOLDOWN",)),
])
def test_a_client_lacking_a_requirement_reports_the_facet_and_writes_no_section(kw):
    """[RED] L2+L3: a missing C_Container.GetItemCooldown, GetTime or BAG_UPDATE_COOLDOWN is
    reported under `hearth` and nothing is written or read."""
    a = load_addon(client="forever", **kw)
    a.set_bind_location("The Crossroads")
    assert _hearth_unavailable(a) is True
    _read(a)
    assert a.hearth() == {}
    assert a.item_cooldown_reads() == 0


@pytest.mark.parametrize("kw", [
    dict(),
    dict(absent_api=("GetBindLocation",)),
    dict(absent_events=("HEARTHSTONE_BOUND",)),
])
def test_a_missing_optional_piece_is_not_reported_and_the_cooldown_is_still_written(kw):
    """[RED] L2+L3: GetBindLocation / HEARTHSTONE_BOUND are not requirements. (Fails today
    because the cooldown is not written; the not-reported half is a guard on the facet table.)"""
    a = load_addon(client="forever", **kw)
    a.set_time(T0)
    a.set_gettime(G0)
    a.set_item_cooldown(STONE, G0, 3600, 1)
    assert _hearth_unavailable(a) is False
    a.set_time(T0)
    _read(a)
    s = _section(a)
    assert s["ready"] == T0 + 3600
    if "absent_api" in kw:
        assert "bind" not in s


# -- wiring --------------------------------------------------------------------

def test_hearthstone_lua_is_toc_listed_after_tradeledger_and_boots():
    """[RED] L3: the module is registered after TradeLedger.lua with the private-namespace line,
    the default boot executes the toc list, and the schema version in the file is the harness's
    (bumped past 93)."""
    toc = [p.name for p in addon_files_from_toc()]
    assert "Hearthstone.lua" in toc, "Hearthstone.lua is not listed in the toc"
    assert toc.index("Hearthstone.lua") > toc.index("TradeLedger.lua")
    text = (addon_dir() / "Hearthstone.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == toc
    _cast(a)
    _read(a)
    assert a.hearth()
    assert a.db()["v"] == SCHEMA_VERSION
    assert SCHEMA_VERSION > 93
