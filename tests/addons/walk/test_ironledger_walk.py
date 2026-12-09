"""Host-side specs for ADR 0377 ("a walk is started from its own addon, with a status
window"), the Lua addon half, authored by red-phase (ADR 0139) from the synthesized plan
(`0377_red_plan.md`, PART L).

Two parts, both driven through the REAL addons over the mock WoW client
(`tests/wow_addon_harness.py`):

  * the item tooltip walk's ENGINE behaviour (ADR 0377 D2, D4), which ADR 0382 D2 moved from
    Ironledger_Capture's `Ironledger_WalkAPI` (removed) onto Ironledger_Walk's own engine. The
    section A specs keep every behavioural assertion and drive it the way the window does:
    `a.start_walk()` is the Start button, `a.pause_walk()` the Pause/Resume button,
    `a.stop_walk()` the Stop button, and `a.walk_state()` is `Ironledger_Walk.viewModel`;
  * the `Ironledger_Walk` addon (D1, D3 to D6): a registry of walk kinds, a status window, the
    `/walk` slash, a minimap button, and a `Ironledger_WalkDB` (settings, walks and receipts).

ADR 0382 #78 MIGRATION (red-phase) notes. The list is the staged catalog only (`start_walk(ids)`
stages those ids as the catalog entry first), so the API-argument specs retire: a non-table
`ids` ("invalid"), the input-list copy and the fresh-copy `state()`. Where the engine API
answered a boolean the spec now reads the observable state instead; the one engine-only
distinction the window cannot express (`resume()` refused during combat, a second `pause()`
answering false) is dropped in favour of the button semantics (pressing Pause on a paused walk
resumes it). An empty list is now UNAVAILABLE (never a zero-read "done"). Storage assertions
read `Ironledger_WalkDB.walks.item_tooltips`.

Harness additions this pass makes (all in `tests/wow_addon_harness.py`, defaulting so every
existing spec keeps its result): `load_addon(ironledger_walk=True, start_walk=True)`,
`Addon.start_walk / walk_api / walk_state / ironledger_walk_view / ironledger_walk_db / run_script /
set_pointer / set_minimap / tooltip_lines / catalog_ids`, and in the mock client a stored script
table for every script name (Show/Hide fire OnShow/OnHide), `SetShown / ClearAllPoints /
GetParent / GetCenter / SetEnabled`, a settable `Minimap`, `GetCursorPosition`, and a recording
`GameTooltip`.

Timing model (unchanged from 0374): one `flush_tickers()` is one tick; `start()` reads
nothing itself, the first read happens on the next tick; a cached, stable item is read on tick
1 and stored on tick 2.
"""
from __future__ import annotations

import math
import re

import pytest

from tests.wow_addon_harness import Addon, load_addon

BUILD = "69913"
KEY = "1.60.1"
KIND = "item_tooltips"
RETRIEVING = Addon.FOREVER_CLIENT_STRINGS["RETRIEVING_ITEM_INFO"]
SKIP_KEYS = ["placeholder", "spell", "unstable", "no_tooltip", "not_found", "not_loaded"]
ZERO_SKIPS = {k: 0 for k in SKIP_KEYS}
LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR = "item:4566::::::::16:1490:::1:12918"


# ── helpers ──────────────────────────────────────────────────────────────────────
def line(text, **kw):
    return {"leftText": text, **kw}


def flush(a, n=1):
    for _ in range(n):
        a.flush_tickers()


def stage(a, item_id, text="Item", cached=True):
    a.set_item_data_cached(item_id, cached)
    a.set_tooltip_data(item_id, [line("%s %d" % (text, item_id))])


def ct(item_list=None, client="forever", **kw):
    """Ironledger_Walk ALONE (ADR 0382 D2: its own engine, no Ironledger_Capture), with an optional
    finished Item list walk (ADR 0412 D1). (The name is kept from the section-A specs that
    drove Ironledger_Capture's engine; they now drive Ironledger_Walk's.)"""
    return load_addon(client=client, item_list=item_list, ironledger_walk_only=True, **kw)


def cw(ids=(100, 101, 102), client="forever", **kw):
    """Ironledger_Capture then Ironledger_Walk, with a finished Item list walk (ADR 0412 D1)."""
    item_list = list(ids) if ids is not None else None
    return load_addon(client=client, item_list=item_list, ironledger_walk=True, **kw)


def call(obj, name, *args):
    """Method call (colon syntax) on a Lua object."""
    return getattr(obj, name)(obj, *args)


def r2(res):
    """Normalise a `(ok, reason)` return that lupa may hand back as a bare bool."""
    if isinstance(res, tuple):
        return (res + (None, None))[:2]
    return res, None


def frame(a, name):
    return a.g[name]


def button(a, which, kind=KIND):
    return a.g["Ironledger_Walk%s_%s" % (which, kind)]


def click(a, which, kind=KIND):
    b = button(a, which, kind)
    call(b, "Click")


def enabled(a, which, kind=KIND):
    return bool(call(button(a, which, kind), "IsEnabled"))


def ui_text(a, field, kind=KIND):
    fs = a.g.Ironledger_Walk.ui[kind][field]
    return call(fs, "GetText")


def state_word(a, kind=KIND):
    """The walk-state half of a row's state line; ADR 0382 D6 appends the freshness after
    a "  |  " separator."""
    return ui_text(a, "stateText", kind).split("  |  ")[0]


def window_shown(a):
    return bool(call(a.g.Ironledger_WalkFrame, "IsShown"))


def combat(a, flag):
    """Enter or leave combat the way the client does: the lockdown flag and its event."""
    a.set_in_combat(flag)
    a.fire("PLAYER_REGEN_DISABLED" if flag else "PLAYER_REGEN_ENABLED")


def drain(a, limit=80):
    for _ in range(limit):
        if a.walk_state()["state"] in ("done", "stopped"):
            return
        a.flush_tickers()
    raise AssertionError("walk did not finish: %r" % a.walk_state())


def stored(a, item_id):
    tt = a.item_tooltips(BUILD)
    return None if tt is None else tt.get(item_id)


def next_session(a, ids, prune=False, **kw):
    """A fresh boot carrying `a`'s SavedVariables. `prune=True` models the ingest prune (ADR
    0382 D12): the walk's data, skipped and strings entries removed, its header kept."""
    sv = a.saved_vars()
    if prune:
        rec = sv["Ironledger_WalkDB"]["walks"]["item_tooltips"]
        sv["Ironledger_WalkDB"]["walks"]["item_tooltips"] = {
            k: v for k, v in rec.items() if k not in ("data", "skipped", "strings")}
    return load_addon(client="forever", item_list=list(ids),
                      saved_vars=sv, ironledger_walk_only=True, **kw)


def stored_db(build_ids):
    """SavedVariables holding `{id: tooltip}` in the item walk record on the forever build."""
    return {"Ironledger_WalkDB": {"walks": {"item_tooltips": {
        "build": "%s.%s" % (KEY, BUILD), "shape": 2, "count": len(list(build_ids)),
        "data": {i: {"lines": {1: {"left": "Stored %d" % i}}} for i in build_ids}}}}}


FAKE_LUA = """
FAKE_CALLS = {}
FAKE_STATE = %(state)s
local function copy(t) local c = {} for k, v in pairs(t) do c[k] = v end return c end
FAKE_API = {
    start  = function(ids) FAKE_CALLS[#FAKE_CALLS + 1] = {"start", ids} return true end,
    pause  = function() FAKE_CALLS[#FAKE_CALLS + 1] = {"pause"} return true end,
    resume = function() FAKE_CALLS[#FAKE_CALLS + 1] = {"resume"} return true end,
    stop   = function() FAKE_CALLS[#FAKE_CALLS + 1] = {"stop"} return true end,
    state  = function() local c = copy(FAKE_STATE) c.skipped = copy(FAKE_STATE.skipped) return c end,
}
FAKE_LIST = %(list)s
"""


def lua_literal(obj):
    if isinstance(obj, dict):
        return "{" + ", ".join("[%r] = %s" % (str(k), lua_literal(v)) for k, v in obj.items()) + "}"
    if isinstance(obj, str):
        return '"%s"' % obj
    return repr(obj)


def fake_kind(a, kid="fake", title="Fake", list_csv="1,2,3", **state):
    """Register a stub kind whose API state the spec controls (pure view-model arithmetic)."""
    base = {"state": "running", "total": 10, "alreadyStored": 0, "captured": 2,
            "finished": 2, "remaining": 8, "activeSeconds": 40, "skipped": dict(ZERO_SKIPS)}
    base.update(state)
    a.lua.execute(FAKE_LUA % {
        "state": lua_literal(base),
        "list": "nil" if list_csv is None else lua_literal(list_csv)})
    ok = a.lua.eval(
        "function() return Ironledger_Walk.register({id = %r, title = %r, "
        "list = function(version) return FAKE_LIST end, api = FAKE_API}) end"
        % (kid, title))()
    assert ok is True
    return kid


def set_fake(a, **state):
    for k, v in state.items():
        a.lua.execute("FAKE_STATE.%s = %s" % (k, lua_literal(v)))


def fake_calls(a):
    raw = a.g.FAKE_CALLS
    return [raw[i][1] for i in range(1, len(raw) + 1)]


# ══════════════════════════════════════════════════════════════════════════════
# A. The item walk's engine behaviour, on Ironledger_Walk's own engine (ADR 0377 D2/D4, 0382 D2)
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_capture_has_no_walk_api_and_the_item_kind_starts_idle_with_zero_counts():
    """[RED] ADR 0382 D2: `Ironledger_WalkAPI` does not exist; with a catalog the item
    kind is idle, every count zero, all six skip keys present."""
    a = load_addon(client="forever", item_list=[100], ironledger_walk=True)
    assert a.g.Ironledger_WalkAPI is None
    a = ct([100])
    s = a.walk_state()
    assert s["state"] == "idle"
    assert (s["alreadyStored"], s["captured"], s["finished"]) == (0, 0, 0)
    assert s["skipped"] == ZERO_SKIPS


def test_login_alone_starts_no_walk_and_arms_no_ticker():
    """[RED] D2/D4: PLAYER_LOGIN with a catalog for the running build, the items cached and
    many ticks reads, requests and stores nothing; the walk ticker is never armed."""
    a = ct([100, 101])
    stage(a, 100)
    stage(a, 101)
    baseline = a.active_ticker_count()
    a.login()
    flush(a, 6)
    assert a.item_load_requests() == []
    assert a.tooltip_reads(100) == 0 and a.tooltip_reads(101) == 0
    assert a.item_tooltips() is None
    assert a.ironledger_walk_walk() is None
    assert a.active_ticker_count() == baseline
    assert a.walk_state()["state"] == "idle"


def test_start_walks_ids_and_stores_them():
    """[RED] start over cached stable items: running at once, the first read on the next tick
    (never inside start), both stored by tick 2, then done."""
    a = ct()
    stage(a, 100, "A")
    stage(a, 101, "B")
    a.start_walk([100, 101])
    s = a.walk_state()
    assert (s["state"], s["total"], s["captured"], s["remaining"]) == ("running", 2, 0, 2)
    assert a.tooltip_reads(100) == 0 and a.item_load_requests() == []
    flush(a, 3)
    assert stored(a, 100)["lines"] == {1: {"left": "A 100"}}
    assert stored(a, 101)["lines"] == {1: {"left": "B 101"}}
    s = a.walk_state()
    assert (s["state"], s["captured"], s["finished"], s["remaining"]) == ("done", 2, 2, 0)


def test_start_filters_dedups_and_keeps_order():
    """[RED] D2: only positive integers survive, duplicates once, in first-seen order."""
    a = ct()
    a.start_walk([0, -5, "abc", 1.5, 2770, 2770, 4969])
    assert a.walk_state()["total"] == 2
    stage(a, 2770)
    stage(a, 4969)
    flush(a)
    assert a.tooltip_reads(2770) == 1 and a.tooltip_reads(4969) == 1


def test_start_while_running_is_refused_and_changes_nothing():
    """[RED] D2: an active walk refuses a second start; its list and counters are untouched and
    no second ticker is armed."""
    a = ct()
    stage(a, 100, cached=False)
    a.start_walk([100])
    assert a.walk_state()["state"] == "running"
    tickers = a.active_ticker_count()
    a.start_walk([100, 101, 102])
    assert a.walk_state()["state"] == "running"
    assert a.walk_state()["total"] == 1
    assert a.active_ticker_count() == tickers


@pytest.mark.parametrize("how", ["paused", "paused_combat"])
def test_start_while_paused_is_also_refused(how):
    """[RED] D2: paused and paused-for-combat walks are active too."""
    a = ct()
    stage(a, 100, cached=False)
    a.start_walk([100])
    if how == "paused":
        a.pause_walk()
    else:
        combat(a, True)
    assert a.walk_state()["state"] == how
    a.start_walk([101])
    assert a.walk_state()["state"] == how
    assert a.walk_state()["total"] == 1


@pytest.mark.parametrize("members", [None, {"Spell": 1}, {"Item": "0", "Spell": 1}],
                         ids=["no-enum", "no-item-member", "item-not-a-number"])
def test_start_without_a_numeric_enum_item_does_nothing(members):
    """[RED] D2: the gate includes `Enum.TooltipDataType.Item` being a number: no walk record,
    no request."""
    kw = {"absent_api": ("Enum.TooltipDataType",)} if members is None else {}
    a = ct(**kw)
    if members is not None:
        a.set_tooltip_data_enum(members)
    a.start_walk([100])
    assert a.walk_state()["state"] in ("idle", "unavailable")
    assert a.ironledger_walk_walk() is None
    assert a.item_load_requests() == []


def test_start_with_a_missing_build_number_does_nothing():
    """[RED] D2: a nil build number fails the gate; nothing is written."""
    a = ct()
    a.set_build_info("1.60.1", None, "Sep 17 2026", 16001)
    a.start_walk([100])
    assert a.walk_state()["state"] in ("idle", "unavailable")
    assert a.ironledger_walk_walk() is None
    assert "itemTooltipStrings" not in a.db()


def test_start_with_an_empty_list_is_unavailable_and_walks_nothing():
    """[RED] ADR 0382 D3 (changes the 0377 "done at once"): an empty list is unavailable, never
    a zero-read walk; no ticker, no record."""
    a = ct()
    baseline = a.active_ticker_count()
    a.start_walk([])
    s = a.walk_state()
    assert s["state"] == "unavailable"
    assert a.ironledger_walk_walk() is None
    assert a.active_ticker_count() == baseline


def test_state_counts_while_running():
    """[RED] D2: 4 ids, 2 stable and cached, 2 uncached: after two ticks total 4, captured 2,
    finished 2, remaining 2, nothing skipped."""
    a = ct()
    for i in (100, 101):
        stage(a, i)
    for i in (102, 103):
        stage(a, i, cached=False)
    a.start_walk([100, 101, 102, 103])
    flush(a, 2)
    s = a.walk_state()
    assert (s["state"], s["total"], s["captured"], s["finished"], s["remaining"],
            s["alreadyStored"]) == ("running", 4, 2, 2, 2, 0)
    assert s["skipped"] == ZERO_SKIPS


def test_skips_counted_per_reason_and_finished_is_captured_plus_skips():
    """[RED] D2/D5: one item per skip reason plus one good one: each reason counts once,
    finished = captured + sum(skipped), remaining = total - finished at every tick, and the
    walk ends done with nothing remaining."""
    a = ct()
    stage(a, 1, "P")
    a.set_tooltip_data(1, [line("Name"), line(RETRIEVING)])             # placeholder
    a.set_item_use_spell(2, 774)
    a.set_tooltip_data(2, [line("Potion"), line("Use: heals")])          # spell never cached
    a.set_item_data_cached(2, True)
    a.set_item_data_cached(3, True)
    a.set_tooltip_data(3, None)                                          # no_tooltip
    stage(a, 4, cached=False)                                            # refused: not_found
    stage(a, 5, cached=False)                                            # never answers: not_loaded
    a.set_item_data_cached(6, True)
    a.set_tooltip_sequence(6, [[line("R%d" % i)] for i in range(1, 61)])  # unstable
    stage(a, 7)                                                          # captured
    a.start_walk([1, 2, 3, 4, 5, 6, 7])
    flush(a)
    a.item_data_load_result(4, False)
    for _ in range(80):
        s = a.walk_state()
        assert s["finished"] == s["captured"] + sum(s["skipped"].values())
        assert s["remaining"] == s["total"] - s["finished"]
        assert set(s["skipped"]) == set(SKIP_KEYS)
        if s["state"] == "done":
            break
        flush(a)
    s = a.walk_state()
    assert s["state"] == "done"
    assert s["skipped"] == {k: 1 for k in SKIP_KEYS}
    assert (s["captured"], s["finished"], s["remaining"], s["total"]) == (1, 7, 0, 7)


def test_not_loaded_is_counted_on_tick_26():
    """[RED] D2 / 0376 D3: an item that never answers is skipped 'not_loaded' on tick 26,
    and that finishes the walk."""
    a = ct()
    stage(a, 100, cached=False)
    a.start_walk([100])
    flush(a, 25)
    assert a.walk_state()["skipped"]["not_loaded"] == 0
    assert a.walk_state()["state"] == "running"
    flush(a)
    s = a.walk_state()
    assert s["skipped"]["not_loaded"] == 1 and s["state"] == "done"


def test_pause_holds_the_walk_and_resume_continues_it():
    """[RED] D2/D4: pausing -> 'paused' and nothing is requested or read across ticks;
    pressing the button again -> running, and the walk finishes."""
    a = ct()
    for i in (100, 101, 102):
        stage(a, i)
    a.start_walk([100, 101, 102])
    a.pause_walk()
    assert a.walk_state()["state"] == "paused"
    flush(a, 5)
    assert a.item_load_requests() == [] and a.tooltip_reads(100) == 0
    assert a.walk_state()["captured"] == 0
    a.pause_walk()
    assert a.walk_state()["state"] == "running"
    flush(a, 3)
    s = a.walk_state()
    assert (s["state"], s["captured"]) == ("done", 3)


def test_combat_pauses_the_walk_and_the_end_of_combat_resumes_it():
    """[RED] D4 / 0345 D2: the walk reports 'paused_combat' whenever the client is in
    lockdown, reads nothing meanwhile, and runs again by itself when combat ends."""
    a = ct()
    for i in (100, 101, 102):
        stage(a, i)
    a.start_walk([100, 101, 102])
    combat(a, True)
    assert a.walk_state()["state"] == "paused_combat"
    flush(a, 3)
    assert a.tooltip_reads(100) == 0 and a.walk_state()["captured"] == 0
    combat(a, False)
    assert a.walk_state()["state"] == "running"
    flush(a, 3)
    s = a.walk_state()
    assert (s["state"], s["captured"]) == ("done", 3)


def test_a_manual_pause_survives_the_end_of_combat():
    """[RED] D4: combat ending never resumes a walk the operator paused; pressing Resume
    during combat reports 'paused_combat', and the end of combat then runs it."""
    a = ct()
    stage(a, 100)
    a.start_walk([100])
    a.pause_walk()
    combat(a, True)
    assert a.walk_state()["state"] == "paused"
    combat(a, False)
    flush(a, 5)
    assert a.walk_state()["state"] == "paused"
    assert a.tooltip_reads(100) == 0
    combat(a, True)
    a.pause_walk()   # the button reads Resume while paused
    assert a.walk_state()["state"] == "paused_combat"
    combat(a, False)
    assert a.walk_state()["state"] == "running"


def test_a_walk_started_in_combat_waits_for_it_to_end():
    """[RED] D4: starting while in combat reports 'paused_combat', reads nothing, and
    begins when combat ends."""
    a = ct()
    stage(a, 100)
    combat(a, True)
    a.start_walk([100])
    assert a.walk_state()["state"] == "paused_combat"
    flush(a, 3)
    assert a.tooltip_reads(100) == 0
    combat(a, False)
    flush(a)
    assert a.tooltip_reads(100) == 1


def test_pause_during_combat_pause_becomes_a_manual_pause():
    """[RED] D2: pressing Pause on a walk that is paused for combat makes it 'paused'."""
    a = ct()
    stage(a, 100)
    a.start_walk([100])
    combat(a, True)
    a.pause_walk()
    assert a.walk_state()["state"] == "paused"


def test_stop_freezes_the_walk_and_cancels_its_ticker():
    """[RED] D2/D4: Stop -> 'stopped', ticker cancelled, counters frozen; pause and stop on a
    stopped or idle walk change nothing. A catalog is staged so the walk has a list (a kind
    with no list reads unavailable, ADR 0382 D7)."""
    a = ct(item_list=[100, 101])
    baseline = a.active_ticker_count()
    a.pause_walk()
    a.stop_walk()
    assert a.walk_state()["state"] == "idle"
    stage(a, 100)
    stage(a, 101, cached=False)
    a.start_walk([100, 101])
    flush(a, 4)
    reads = a.tooltip_reads(101)
    a.stop_walk()
    s = a.walk_state()
    assert (s["state"], s["captured"], s["remaining"]) == ("stopped", 1, 1)
    assert a.active_ticker_count() == baseline
    flush(a, 5)
    assert a.tooltip_reads(101) == reads
    assert a.walk_state() == s
    a.pause_walk()
    a.stop_walk()
    assert a.walk_state()["state"] == "stopped"
    assert a.walk_state() == s


@pytest.mark.parametrize("how", ["running", "paused", "paused_combat"])
def test_stop_works_from_every_active_state(how):
    """[RED] D2: running, paused and paused-for-combat walks all stop."""
    a = ct()
    stage(a, 100, cached=False)
    a.start_walk([100])
    if how == "paused":
        a.pause_walk()
    elif how == "paused_combat":
        combat(a, True)
    assert a.walk_state()["state"] == how
    a.stop_walk()
    assert a.walk_state()["state"] == "stopped"


def test_stop_then_start_skips_what_is_already_stored():
    """[RED] D4 / 0374 resume check: a stopped walk started again on the same build skips the
    ids still in the walk's data, counts them as alreadyStored, resets its session
    counters, and never re-reads them."""
    a = ct()
    stage(a, 100)
    stage(a, 101, cached=False)
    a.start_walk([100, 101])
    flush(a, 4)
    assert stored(a, 100) is not None
    a.stop_walk()
    reads_100 = a.tooltip_reads(100)
    stage(a, 101)
    a.start_walk([100, 101])
    s = a.walk_state()
    assert (s["state"], s["total"], s["alreadyStored"], s["captured"], s["remaining"]) == (
        "running", 1, 1, 0, 1)
    flush(a, 4)
    assert a.tooltip_reads(100) == reads_100
    s = a.walk_state()
    assert (s["state"], s["captured"], s["remaining"]) == ("done", 1, 0)


def test_start_after_done_is_allowed_and_resets_the_session_counters():
    """[RED] D2: a finished walk can be started again; the session's captured count is back to
    0 and nothing is raised."""
    a = ct()
    stage(a, 100)
    a.start_walk([100])
    flush(a, 3)
    assert a.walk_state()["state"] == "done" and a.walk_state()["captured"] == 1
    a.start_walk([100])
    assert a.walk_state()["captured"] == 0
    assert a.error_handler_calls() == []


def test_after_an_ingest_prune_the_whole_list_is_walked_again():
    """[RED] D4 last sentence: with the walk's data pruned out of the SavedVariables the next
    walk skips nothing."""
    a = ct([100, 101])
    stage(a, 100)
    stage(a, 101)
    a.start_walk()
    flush(a, 3)
    assert a.walk_state()["captured"] == 2
    kept = next_session(a, [100, 101])
    kept.start_walk()
    assert kept.walk_state()["alreadyStored"] == 2
    pruned = next_session(a, [100, 101], prune=True)
    pruned.start_walk()
    s = pruned.walk_state()
    assert (s["alreadyStored"], s["total"]) == (0, 2)


def test_a_different_build_walks_everything_again():
    """[RED] D2: the resume check is per running build: ids stored under another build are
    not skipped."""
    a = ct(saved_vars=stored_db([100]))
    a.set_build_info("1.60.1", "70000", "Oct 01 2026", 16001)
    a.start_walk([100])
    s = a.walk_state()
    assert (s["alreadyStored"], s["total"]) == (0, 1)


def test_resume_check_counts_stored_ids_for_the_running_build():
    """[RED] D2: ids already stored for the running build are dropped from the walk and
    counted in alreadyStored."""
    a = ct(saved_vars=stored_db([100, 101]))
    a.start_walk([100, 101, 102, 103])
    s = a.walk_state()
    assert (s["alreadyStored"], s["total"], s["remaining"]) == (2, 2, 2)


def test_a_31167_id_list_is_not_read_inside_start():
    """[RED] D2/context: the full Forever list starts in one call; running, total 31167,
    nothing read, one ticker armed."""
    a = ct()
    baseline = a.active_ticker_count()
    a.start_walk(list(range(1, 31168)))
    s = a.walk_state()
    assert (s["state"], s["total"], s["remaining"]) == ("running", 31167, 31167)
    assert sum(a.tooltip_reads(i) for i in range(1, 51)) == 0
    assert a.active_ticker_count() == baseline + 1


def test_client_strings_are_recorded_when_the_walk_starts_not_at_login():
    """[RED] D2 / 0374 D6: the per-build client strings are written at start."""
    a = ct([100])
    stage(a, 100, cached=False)
    a.login()
    assert a.item_tooltip_strings(BUILD) is None
    a.start_walk()
    rec = a.item_tooltip_strings(BUILD)
    assert rec is not None
    assert rec["values"] == Addon.FOREVER_CLIENT_STRINGS
    assert len(rec["missing"]) == 0


def test_active_seconds_counts_walking_time_from_gettime():
    """[RED] D2/D5: the elapsed time is the time since start, read live from GetTime."""
    a = ct()
    stage(a, 100, cached=False)
    a.set_time(1000)
    a.start_walk([100])
    assert a.walk_state()["elapsed"] == pytest.approx(0)
    a.set_time(1065)
    assert a.walk_state()["elapsed"] == pytest.approx(65)


def test_active_seconds_excludes_manual_pause_and_combat():
    """[RED] D5 (operator ruling): time paused by the operator or for combat is not
    counted."""
    a = ct()
    stage(a, 100, cached=False)
    a.set_time(1000)
    a.start_walk([100])
    a.set_time(1010)
    a.pause_walk()
    a.set_time(1100)
    a.pause_walk()
    a.set_time(1120)
    assert a.walk_state()["elapsed"] == pytest.approx(30)
    combat(a, True)
    a.set_time(1200)
    combat(a, False)
    a.set_time(1210)
    assert a.walk_state()["elapsed"] == pytest.approx(40)


def test_active_seconds_freezes_at_stop_and_at_done():
    """[RED] D2: the elapsed time stops moving when the walk stops or finishes."""
    a = ct()
    stage(a, 100, cached=False)
    a.set_time(2000)
    a.start_walk([100])
    a.set_time(2070)
    a.stop_walk()
    a.set_time(5000)
    assert a.walk_state()["elapsed"] == pytest.approx(70)
    b = ct()
    stage(b, 100)
    b.set_time(2000)
    b.start_walk([100])
    flush(b)
    b.set_time(2090)
    flush(b)
    assert b.walk_state()["state"] == "done"
    assert b.walk_state()["elapsed"] == pytest.approx(90)
    b.set_time(9000)
    assert b.walk_state()["elapsed"] == pytest.approx(90)


def test_restart_resets_active_seconds():
    """[RED] D2: a new start begins a fresh active time."""
    a = ct()
    stage(a, 100, cached=False)
    a.set_time(1000)
    a.start_walk([100])
    a.set_time(1050)
    a.stop_walk()
    a.set_time(2000)
    a.start_walk([100])
    a.set_time(2007)
    assert a.walk_state()["elapsed"] == pytest.approx(7)


def test_held_link_capture_stays_on_with_no_walk():
    """[GUARD] Scope / 0374 D9: held-link capture needs no walk; with none started a held
    link is still stored and the walk stays idle."""
    a = load_addon(client="forever")
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Quarterstaff")])
    a.login()
    flush(a, 2)
    assert a.link_tooltips(BUILD) == {ISTR: {1: {"left": "Quarterstaff"}}}
    assert "itemTooltips" not in a.db()
    assert a.item_load_requests() == []


def test_reload_mid_walk_does_not_resume_the_walk():
    """[RED] D2/D4: a reload drops the running walk (it reads Stopped with its partial data, no
    ticker, no further reads); what was stored stays."""
    a = ct([100, 101])
    stage(a, 100)
    stage(a, 101, cached=False)
    a.start_walk()
    flush(a, 4)
    assert stored(a, 100) is not None
    a.reload()
    a.login()
    reads = a.tooltip_reads(101)
    flush(a, 5)
    assert a.walk_state()["state"] == "stopped"
    assert a.tooltip_reads(101) == reads
    assert stored(a, 100) is not None


def test_logout_during_a_walk_is_safe():
    """[RED] D2: PLAYER_LOGOUT mid-walk raises nothing and leaves the state readable."""
    a = ct()
    stage(a, 100, cached=False)
    a.start_walk([100])
    a.fire("PLAYER_LOGOUT")
    assert a.error_handler_calls() == []
    assert a.walk_state()["state"] in ("running", "stopped")


def test_ironledger_capture_alone_registers_no_walk_slash_and_no_walk_api():
    """[RED] D1/D2: the status window belongs to Ironledger_Walk; without it `/walk` is nothing,
    and Ironledger_Capture has no engine API any more."""
    a = load_addon(client="forever", item_list=[100])
    a.login()
    assert a.run_slash("/walk") is False
    assert a.g.Ironledger_WalkAPI is None


# ══════════════════════════════════════════════════════════════════════════════
# B. Ironledger_Walk: registry, view model, formatting (D3, D5)
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_walk_boots_hidden_with_defaults_and_starts_nothing():
    """[RED] D1/D3/D4: the window is hidden at load, Ironledger_WalkDB holds the default minimap
    angle 225 and no window position, one built-in kind, no walk, no new ticker."""
    base = load_addon(client="forever", item_list=[100]).active_ticker_count()
    a = cw()
    assert window_shown(a) is False
    db = a.ironledger_walk_db()
    assert db["minimapAngle"] == 225
    assert "window" not in db
    # ADR 0382 D8: item tooltips is registered first, then Ironledger_Walk's own build-level walks.
    assert a.g.Ironledger_Walk.kinds[1].id == KIND
    kind = a.g.Ironledger_Walk.kinds[1]
    assert (kind.id, kind.title) == (KIND, "Item tooltips")
    assert a.walk_state()["state"] == "idle"
    assert a.active_ticker_count() == base
    assert a.error_handler_calls() == []


def test_boots_without_a_generated_item_catalog():
    """[GUARD] D1/D7 (ADR 0412 D2): a fresh clone has no generated list file and none exists
    any more; Ironledger_Walk loads anyway and, with no finished Item list walk, the kind is
    unavailable."""
    a = cw(ids=None)
    assert a.g.Ironledger_CaptureItemCatalog is None
    assert a.ironledger_walk_view(KIND)["available"] is False
    assert a.error_handler_calls() == []


@pytest.mark.parametrize("sec,text", [
    (0, "0:00:00"), (0.9, "0:00:00"), (59, "0:00:59"), (60, "0:01:00"), (61, "0:01:01"),
    (3599, "0:59:59"), (3600, "1:00:00"), (3661, "1:01:01"), (360000, "100:00:00"),
    (None, "--:--:--"), (-5, "--:--:--"), (float("nan"), "--:--:--"),
    (float("inf"), "--:--:--"), (float("-inf"), "--:--:--")])
def test_format_duration(sec, text):
    """[RED] D5: H:MM:SS, floored; nil, NaN, negative or infinite show '--:--:--'."""
    a = cw()
    assert a.g.Ironledger_Walk.formatDuration(sec) == text


def test_register_accepts_a_valid_kind_and_rejects_the_rest():
    """[RED] D3: register() returns true for a complete new kind, false for a duplicate id
    (including the built-in) or a missing field; kinds keeps registration order."""
    a = cw()
    a.lua.execute("STUB_API = {start = function() return true end, pause = function() return true end, "
                  "resume = function() return true end, stop = function() return true end, "
                  "state = function() return {state = 'idle'} end}")
    ok = a.lua.eval(
        "function() return Ironledger_Walk.register({id = 'x', title = 'X', "
        "list = function(v) return nil end, api = STUB_API}) end")()
    assert ok is True
    bad = a.lua.eval("""function()
        local list, api = function(v) return nil end, STUB_API
        return {
            Ironledger_Walk.register({id = 'x', title = 'X', list = list, api = api}),
            Ironledger_Walk.register({id = 'item_tooltips', title = 'Dup', list = list, api = api}),
            Ironledger_Walk.register({title = 'T', list = list, api = api}),
            Ironledger_Walk.register({id = 'y', list = list, api = api}),
            Ironledger_Walk.register({id = 'y', title = 'Y', api = api}),
            Ironledger_Walk.register({id = 'y', title = 'Y', list = list}),
            Ironledger_Walk.register({}),
            Ironledger_Walk.register(nil),
        }
    end""")()
    assert [bad[i] for i in range(1, 9)] == [False] * 8
    kinds = a.g.Ironledger_Walk.kinds
    ids = [kinds[i].id for i in range(1, len(kinds) + 1)]
    assert ids[0] == KIND and ids[-1] == "x" and ids.count("x") == 1
    assert kinds[1].title == "Item tooltips"


def test_item_kind_list_is_the_finished_item_list_walks_ids_ascending():
    """[RED] ADR 0412 D1: the built-in kind walks the ids held in `walks.item_list.data` once
    the Item list walk is finished on the running build, in ascending order."""
    a = cw(ids=[9, 7, 8])
    view = a.ironledger_walk_view(KIND)
    assert view["available"] is True
    a.start_walk()
    assert a.catalog_ids() == [7, 8, 9]
    assert a.walk_state()["total"] == 3


@pytest.mark.parametrize("client,kw", [
    ("forever", {}),
    ("forever", {"item_list": [100], "item_list_receipt": "old_build"}),
    ("forever", {"item_list": [100], "item_list_receipt": None}),
], ids=["no-list", "other-build", "no-receipt"])
def test_a_kind_without_a_list_for_the_client_is_unavailable(client, kw):
    """[RED] ADR 0412 D1: no finished Item list walk on the running build: the kind is
    'unavailable' with the plain text, cannot start, and pressing Start does nothing."""
    a = load_addon(client=client, ironledger_walk=True, **kw)
    a.g.Ironledger_Walk.Refresh()
    v = a.ironledger_walk_view(KIND)
    assert v["available"] is False
    assert v["state"] == "unavailable"
    assert (v["canStart"], v["canPause"], v["canStop"]) == (False, False, False)
    if client == "forever":
        assert v["stateText"] == "Run the Item list walk first"
        assert state_word(a) == "Run the Item list walk first"
    assert enabled(a, "Start") is False
    baseline = a.active_ticker_count()
    a.g.Ironledger_Walk.startKind(KIND)
    click(a, "Start")
    assert a.walk_state()["state"] == "unavailable"
    assert a.item_load_requests() == []
    assert a.active_ticker_count() == baseline


def test_view_model_is_pure_and_echoes_the_engine_numbers():
    """[RED] D5: the view model carries the title, the counts, the six skips and the skip
    labels in the fixed order with their counts."""
    a = cw()
    fake_kind(a, total=10, alreadyStored=3, captured=2, finished=4, remaining=6,
              activeSeconds=40, skipped=dict(ZERO_SKIPS, spell=2, no_tooltip=1, not_found=4))
    v = a.ironledger_walk_view("fake")
    assert v["title"] == "Fake" and v["available"] is True and v["state"] == "running"
    assert (v["total"], v["alreadyStored"], v["captured"], v["finished"], v["remaining"]) == (
        10, 3, 2, 4, 6)
    assert v["elapsed"] == 40
    assert v["skipped"] == dict(ZERO_SKIPS, spell=2, no_tooltip=1, not_found=4)
    assert [v["skipText"][i] for i in range(1, 7)] == [
        {"label": "Placeholder never cleared", "count": 0},
        {"label": "Spell not loaded", "count": 2},
        {"label": "Never stable", "count": 0},
        {"label": "No tooltip", "count": 1},
        {"label": "Not on this server", "count": 4},
        {"label": "No answer", "count": 0}]


@pytest.mark.parametrize("state,text", [
    ("idle", "Not started"), ("running", "Running"), ("paused", "Paused"),
    ("paused_combat", "Paused (combat)"), ("stopped", "Stopped"), ("done", "Done")])
def test_state_text_per_engine_state(state, text):
    """[RED] D5: one plain label per engine state."""
    a = cw()
    fake_kind(a, state=state)
    v = a.ironledger_walk_view("fake")
    assert v["state"] == state and v["stateText"] == text


@pytest.mark.parametrize("state,start,pause,stop,label", [
    ("idle", True, False, False, "Pause"),
    ("running", False, True, True, "Pause"),
    ("paused", False, True, True, "Resume"),
    ("paused_combat", False, True, True, "Pause"),
    ("stopped", True, False, False, "Pause"),
    ("done", True, False, False, "Pause")])
def test_view_model_button_flags_and_pause_label(state, start, pause, stop, label):
    """[RED] D4: Start in idle/stopped/done, Pause and Stop while active, the Pause button
    reads 'Resume' only when paused."""
    a = cw()
    fake_kind(a, state=state)
    v = a.ironledger_walk_view("fake")
    assert (v["canStart"], v["canPause"], v["canStop"], v["pauseLabel"]) == (
        start, pause, stop, label)


@pytest.mark.parametrize("state,finished,remaining,elapsed,eta", [
    ("running", 2, 8, 40, 160),
    ("paused", 2, 8, 40, 160),
    ("paused_combat", 5, 5, 100, 100),
    ("running", 0, 10, 30, None),
    ("running", 10, 0, 100, 0),
    ("done", 10, 0, 100, 0),
    ("idle", 0, 0, 0, None),
    ("stopped", 2, 8, 40, None),
])
def test_eta_is_remaining_times_elapsed_over_finished(state, finished, remaining, elapsed, eta):
    """[RED] D5: eta = remaining * elapsed / finished while active; 0 when nothing remains;
    nil with nothing finished or when the walk is not active."""
    a = cw()
    fake_kind(a, state=state, finished=finished, remaining=remaining, activeSeconds=elapsed,
              total=finished + remaining, captured=finished)
    v = a.ironledger_walk_view("fake")
    assert v.get("eta") == eta
    assert v["elapsed"] == elapsed


def test_a_fake_kind_without_a_list_is_unavailable():
    """[RED] D3: availability is whether the kind's list answers for the running client."""
    a = cw()
    fake_kind(a, list_csv=None)
    v = a.ironledger_walk_view("fake")
    assert (v["available"], v["state"], v["canStart"]) == (False, "unavailable", False)


def test_start_kind_passes_the_parsed_list_and_pause_kind_toggles():
    """[RED] D4: startKind hands the kind's api the parsed ids; pauseKind pauses a running
    (or combat-paused) walk and resumes a paused one; stopKind stops."""
    a = cw()
    fake_kind(a, state="idle", list_csv="5,6,6,x,7")
    a.g.Ironledger_Walk.startKind("fake")
    start_args = a.g.FAKE_CALLS[1][2]
    assert [start_args[i] for i in range(1, len(start_args) + 1)] == [5, 6, 7]
    set_fake(a, state="running")
    a.g.Ironledger_Walk.pauseKind("fake")
    set_fake(a, state="paused")
    a.g.Ironledger_Walk.pauseKind("fake")
    set_fake(a, state="paused_combat")
    a.g.Ironledger_Walk.pauseKind("fake")
    a.g.Ironledger_Walk.stopKind("fake")
    assert fake_calls(a) == ["start", "pause", "resume", "pause", "stop"]


def test_start_kind_does_nothing_for_an_unavailable_kind():
    """[RED] D3: an unavailable kind is never started."""
    a = cw()
    fake_kind(a, state="idle", list_csv=None)
    a.g.Ironledger_Walk.startKind("fake")
    assert fake_calls(a) == []


# ══════════════════════════════════════════════════════════════════════════════
# C. Ironledger_Walk: window, buttons, slash, refresh (D4, D5, D6)
# ══════════════════════════════════════════════════════════════════════════════
def test_walk_slash_toggles_the_window_and_ignores_arguments():
    """[RED] D6: `/walk` shows then hides the window; arguments do nothing; no walk starts."""
    a = cw()
    assert a.g.SLASH_IRONLEDGER_WALK1 == "/walk"
    assert a.run_slash("/walk") is True
    assert window_shown(a) is True
    a.run_slash("/walk")
    assert window_shown(a) is False
    a.run_slash("/walk start now please")
    assert window_shown(a) is True
    a.run_slash("/walk")
    assert window_shown(a) is False
    assert a.walk_state()["state"] == "idle"
    assert a.error_handler_calls() == []


def test_the_window_is_movable():
    """[RED] D1: the window can be dragged."""
    a = cw()
    assert a.g.Ironledger_WalkFrame.GetScript(a.g.Ironledger_WalkFrame, "OnDragStop") is not None


def test_dragging_the_window_saves_its_position():
    """[RED] D1: position lands in Ironledger_WalkDB.window on drag stop, and not before."""
    a = cw()
    assert "window" not in a.ironledger_walk_db()
    a.run_script(a.g.Ironledger_WalkFrame, "OnDragStop")
    assert isinstance(a.ironledger_walk_db().get("window"), dict)
    assert a.ironledger_walk_db()["window"]


def test_nothing_walks_until_start_is_pressed_then_the_button_walks_the_catalog():
    """[RED] D4: opening the window and many ticks walk nothing; the Start button hands the
    whole catalog to the engine and the walk completes."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i)
    a.login()
    a.run_slash("/walk")
    flush(a, 3)
    assert a.tooltip_reads(100) == 0 and a.walk_state()["state"] == "idle"
    click(a, "Start")
    s = a.walk_state()
    assert (s["state"], s["total"]) == ("running", 3)
    flush(a, 4)
    s = a.walk_state()
    assert (s["state"], s["captured"]) == ("done", 3)
    assert set(a.item_tooltips(BUILD) or {}) == {100, 101, 102}


@pytest.mark.parametrize("ids,total", [([100, "abc", 101, 0, -5, 1.5], 2), ([100, 101], 2)])
def test_start_button_walks_only_the_valid_ids_of_the_item_list(ids, total):
    """[RED] ADR 0412 D1: a list with junk keys degrades gracefully; only positive integer
    keys are walked."""
    a = load_addon(client="forever", item_list=ids, ironledger_walk=True)
    stage(a, 100)
    stage(a, 101)
    click(a, "Start")
    flush(a, 4)
    s = a.walk_state()
    assert (s["total"], s["state"], s["captured"]) == (total, "done", total)
    assert a.error_handler_calls() == []


def test_pause_button_pauses_and_resumes_and_relabels_itself():
    """[RED] D4: the Pause button pauses, becomes 'Resume', and resumes."""
    a = cw([100])
    stage(a, 100, cached=False)
    click(a, "Start")
    click(a, "Pause")
    assert a.walk_state()["state"] == "paused"
    assert state_word(a) == "Paused"
    assert call(button(a, "Pause"), "GetText") == "Resume"
    click(a, "Pause")
    assert a.walk_state()["state"] == "running"
    assert state_word(a) == "Running"
    assert call(button(a, "Pause"), "GetText") == "Pause"


def test_stop_button_stops_the_walk():
    """[RED] D4: Stop ends the walk; Start is offered again, Stop and Pause are not."""
    a = cw([100])
    stage(a, 100, cached=False)
    click(a, "Start")
    click(a, "Stop")
    assert a.walk_state()["state"] == "stopped"
    assert state_word(a) == "Stopped"
    assert (enabled(a, "Start"), enabled(a, "Pause"), enabled(a, "Stop")) == (True, False, False)


def test_button_enablement_follows_the_walk_state():
    """[RED] D4: Start / Pause / Stop enabled per state, and the state label with it."""
    a = cw([100])
    stage(a, 100, cached=False)
    seen = {}

    def snap(name):
        a.g.Ironledger_Walk.Refresh()
        seen[name] = (state_word(a), enabled(a, "Start"), enabled(a, "Pause"),
                      enabled(a, "Stop"))

    snap("idle")
    a.start_walk()
    snap("running")
    combat(a, True)
    snap("paused_combat")
    combat(a, False)
    a.stop_walk()
    snap("stopped")
    b = cw([100])
    stage(b, 100)
    b.start_walk()
    flush(b, 3)
    b.g.Ironledger_Walk.Refresh()
    seen["done"] = (state_word(b), enabled(b, "Start"), enabled(b, "Pause"),
                    enabled(b, "Stop"))
    assert seen == {
        "idle": ("Not started", True, False, False),
        "running": ("Running", False, True, True),
        "paused_combat": ("Paused (combat)", False, True, True),
        "stopped": ("Stopped", True, False, False),
        "done": ("Done", True, False, False)}


def test_pause_button_during_combat_pause_makes_it_a_manual_pause():
    """[RED] D4: pressing Pause while paused for combat holds the walk past the end of
    combat."""
    a = cw([100])
    stage(a, 100)
    click(a, "Start")
    combat(a, True)
    click(a, "Pause")
    combat(a, False)
    assert a.walk_state()["state"] == "paused"


def test_window_shows_skips_by_label_in_order_with_their_counts():
    """[RED] D5: every reason is listed under its plain label, in the fixed order, with its
    count, zeros included; no nil, NaN or inf."""
    a = cw([1, 2, 3])
    a.set_tooltip_data(1, [line("Name"), line(RETRIEVING)])
    a.set_item_data_cached(1, True)                       # placeholder
    stage(a, 2, cached=False)                              # refused
    stage(a, 3)                                            # captured
    click(a, "Start")
    flush(a)
    a.item_data_load_result(2, False)
    drain(a)
    a.g.Ironledger_Walk.Refresh()
    text = ui_text(a, "skipsText")
    labels = ["Placeholder never cleared", "Spell not loaded", "Never stable", "No tooltip",
              "Not on this server", "No answer"]
    positions = [text.index(label) for label in labels]
    assert positions == sorted(positions)
    counts = {label: int(re.search(re.escape(label) + r"\D{0,4}(\d+)", text).group(1))
              for label in labels}
    assert counts == {"Placeholder never cleared": 1, "Spell not loaded": 0,
                      "Never stable": 0, "No tooltip": 0, "Not on this server": 1,
                      "No answer": 0}
    for bad in ("nil", "nan", "NaN", "inf"):
        assert bad not in text


def test_window_shows_the_already_stored_count():
    """[RED] D5: how many items the resume check skipped is shown."""
    a = cw([100, 101, 102], saved_vars=stored_db([100, 101]))
    click(a, "Start")
    a.g.Ironledger_Walk.Refresh()
    assert "2" in ui_text(a, "alreadyText")


def test_window_shows_active_time_and_the_eta_from_the_rate():
    """[RED] D5: elapsed is active walking time as H:MM:SS; with 2 of 4 finished in 40 s the
    estimate is 40 s; before anything finished it is '--:--:--'."""
    a = cw([100, 101, 102, 103])
    stage(a, 100)
    stage(a, 101)
    stage(a, 102, cached=False)
    stage(a, 103, cached=False)
    a.set_time(1000)
    click(a, "Start")
    a.g.Ironledger_Walk.Refresh()
    assert "--:--:--" in ui_text(a, "etaText")
    flush(a, 2)
    a.set_time(1040)
    a.g.Ironledger_Walk.Refresh()
    assert "0:00:40" in ui_text(a, "elapsedText")
    assert "0:00:40" in ui_text(a, "etaText")
    a.set_time(4665)
    a.g.Ironledger_Walk.Refresh()
    assert "1:01:05" in ui_text(a, "elapsedText")


def test_eta_reads_zero_when_nothing_remains_and_elapsed_freezes():
    """[RED] D5: a finished walk shows an estimate of 0:00:00 and a frozen elapsed time."""
    a = cw([100])
    stage(a, 100)
    a.set_time(2000)
    click(a, "Start")
    flush(a)
    a.set_time(2090)
    flush(a)
    assert a.walk_state()["state"] == "done"
    a.g.Ironledger_Walk.Refresh()
    assert "0:01:30" in ui_text(a, "elapsedText")
    assert "0:00:00" in ui_text(a, "etaText")
    a.set_time(5000)
    a.g.Ironledger_Walk.Refresh()
    assert "0:01:30" in ui_text(a, "elapsedText")


def test_window_repaints_while_open_with_one_ticker_per_open():
    """[RED] D5: the refresh ticker exists only while the window is shown (one per open),
    and the open window follows the engine without any click."""
    a = cw([100])
    stage(a, 100)
    base = a.active_ticker_count()
    counts = []
    for _ in range(2):
        a.run_slash("/walk")
        counts.append(a.active_ticker_count())
        a.run_slash("/walk")
        counts.append(a.active_ticker_count())
    assert counts == [base + 1, base, base + 1, base]
    a.run_slash("/walk")
    assert state_word(a) == "Not started"
    a.start_walk()
    flush(a, 4)
    assert state_word(a) == "Done"


def test_a_hidden_window_is_not_repainted_and_a_reopened_one_is_fresh():
    """[GUARD] D5: nothing repaints a hidden window; OnShow refreshes at once. (The engine moves
    on while the window is hidden: combat starts, which the Pause button path does not
    touch; the old spec used the engine API's stop() for this.)"""
    a = cw([100])
    stage(a, 100, cached=False)
    a.run_slash("/walk")
    a.start_walk()
    flush(a, 2)
    assert state_word(a) == "Running"
    a.run_slash("/walk")
    combat(a, True)
    flush(a, 3)
    assert state_word(a) == "Running"
    a.run_slash("/walk")
    assert state_word(a) == "Paused (combat)"


def test_window_copy_has_no_em_dash_no_internal_doc_refs_and_no_raw_values():
    """[RED] CLAUDE.md copy standards: every string the window and the minimap tooltip show
    is free of em dashes, 'ADR', 'nil', 'nan' and 'inf'."""
    a = cw([100, 101])
    stage(a, 100)
    stage(a, 101, cached=False)
    click(a, "Start")
    flush(a, 3)
    a.g.Ironledger_Walk.Refresh()
    shown = [ui_text(a, f) for f in ("stateText", "alreadyText", "skipsText", "elapsedText",
                                     "etaText")]
    shown += [call(button(a, w), "GetText") for w in ("Start", "Pause", "Stop")]
    a.run_script(a.g.Ironledger_WalkMinimapButton, "OnEnter")
    shown += a.tooltip_lines()
    for text in shown:
        assert text is not None
        assert "—" not in text
        assert "ADR" not in text
        for bad in ("nil", "nan", "NaN", "inf"):
            assert bad not in text, (bad, text)


# ══════════════════════════════════════════════════════════════════════════════
# D. Ironledger_Walk: minimap button (D6)
# ══════════════════════════════════════════════════════════════════════════════
def _anchor(button_):
    point, rel, rel_point, x, y = call(button_, "GetPoint", 1)
    return point, rel, rel_point, x, y


def test_minimap_button_is_a_plain_button_parented_to_the_minimap():
    """[RED] D6: a Button on the Minimap; no third-party library is involved. LibStub is present
    since ADR 0381 embeds LibCaptureTooltip-1.0, and since ADR 0639 the button comes from the
    first-party LibMinimapButton-1.0; those two are the only libraries registered."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    assert b is not None
    assert b._kind == "Button"
    assert call(b, "GetParent")._name == "Minimap"
    assert a.lua.eval("(function() local n = {} for k in pairs(LibStub.libs) do n[#n + 1] = k end table.sort(n) return table.concat(n, ',') end)()") == "LibCaptureTooltip-1.0,LibMinimapButton-1.0"
    assert call(b, "GetNumPoints") == 1


def test_minimap_button_sits_at_the_default_angle_on_a_ring_around_the_minimap():
    """[RED] D6: default 225 degrees, radius Minimap width / 2 + 10 about the centre."""
    a = cw()
    point, rel, rel_point, x, y = _anchor(a.g.Ironledger_WalkMinimapButton)
    assert (point, rel._name, rel_point) == ("CENTER", "Minimap", "CENTER")
    r = 70 + 10
    assert x == pytest.approx(math.cos(math.radians(225)) * r, abs=1e-6)
    assert y == pytest.approx(math.sin(math.radians(225)) * r, abs=1e-6)


def test_minimap_button_uses_the_saved_angle_and_the_minimap_size():
    """[RED] D6: a saved angle of 90 puts it straight above the centre; a wider Minimap
    moves the ring out with it."""
    a = cw(saved_vars={"Ironledger_WalkDB": {"minimapAngle": 90}})
    _p, _r, _rp, x, y = _anchor(a.g.Ironledger_WalkMinimapButton)
    assert abs(x) < 1e-6 and y == pytest.approx(80)
    a.set_minimap(500, 500, width=200)
    a.reload()
    _p, _r, _rp, x, y = _anchor(a.g.Ironledger_WalkMinimapButton)
    assert abs(x) < 1e-6 and y == pytest.approx(110)


def test_minimap_button_click_toggles_the_window():
    """[RED] D6: clicking the button opens then closes the status window."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    call(b, "Click")
    assert window_shown(a) is True
    call(b, "Click")
    assert window_shown(a) is False


@pytest.mark.parametrize("cursor,angle", [
    ((500, 600), 90), ((400, 500), 180), ((500, 400), 270), ((600, 500), 0),
    ((400, 400), 225), ((600, 600), 45)])
def test_dragging_the_minimap_button_saves_the_angle(cursor, angle):
    """[RED] D6: the angle follows the cursor about the Minimap centre, normalised to
    [0, 360), and is saved on drag stop."""
    a = cw()
    a.set_minimap(500, 500)
    b = a.g.Ironledger_WalkMinimapButton
    a.set_pointer(*cursor)
    a.run_script(b, "OnDragStart")
    a.run_script(b, "OnUpdate", 0.01)
    a.run_script(b, "OnDragStop")
    saved = a.ironledger_walk_db()["minimapAngle"]
    assert 0 <= saved < 360
    assert saved == pytest.approx(angle, abs=1e-6)
    _p, _r, _rp, x, y = _anchor(b)
    assert call(b, "GetNumPoints") == 1
    assert math.hypot(x, y) == pytest.approx(80)
    assert x == pytest.approx(math.cos(math.radians(angle)) * 80, abs=1e-6)
    assert y == pytest.approx(math.sin(math.radians(angle)) * 80, abs=1e-6)


def test_a_dragged_angle_survives_a_reload():
    """[RED] D1/D6: the saved angle positions the button at the next load."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    a.set_pointer(600, 500)
    a.run_script(b, "OnDragStart")
    a.run_script(b, "OnUpdate", 0.01)
    a.run_script(b, "OnDragStop")
    a.reload()
    assert a.ironledger_walk_db()["minimapAngle"] == pytest.approx(0, abs=1e-6)
    _p, _r, _rp, x, y = _anchor(a.g.Ironledger_WalkMinimapButton)
    assert x == pytest.approx(80) and abs(y) < 1e-6


def test_minimap_tooltip_names_the_running_walk_and_its_progress():
    """[RED] D6: no walk -> 'No walk running'; an active walk -> its state and
    'finished of total'; a stopped walk is not running."""
    a = cw([100, 101, 102, 103])
    stage(a, 100)
    stage(a, 101)
    stage(a, 102, cached=False)
    stage(a, 103, cached=False)
    b = a.g.Ironledger_WalkMinimapButton
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Ironledger Walk", "No walk running"]
    click(a, "Start")
    flush(a, 2)
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Ironledger Walk", "Item tooltips: Running, 2 of 4"]
    click(a, "Pause")
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Ironledger Walk", "Item tooltips: Paused, 2 of 4"]
    combat(a, True)
    click(a, "Stop")
    combat(a, False)
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Ironledger Walk", "No walk running"]


# ══════════════════════════════════════════════════════════════════════════════
# E. Ironledger_WalkDB holds settings only (D1)
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_walk_db_holds_settings_walks_and_receipts_and_ironledger_capture_none_of_them():
    """[RED] D1 x ADR 0382 D2/D3/D5: after a complete walk, a window drag and a minimap drag,
    Ironledger_WalkDB holds the settings, the walk record and its receipt and nothing else; the
    walked tooltips are in it and Ironledger_CaptureDB holds none."""
    a = cw([100, 101])
    stage(a, 100)
    stage(a, 101)
    click(a, "Start")
    flush(a, 4)
    a.run_script(a.g.Ironledger_WalkFrame, "OnDragStop")
    a.set_pointer(500, 600)
    b = a.g.Ironledger_WalkMinimapButton
    a.run_script(b, "OnDragStart")
    a.run_script(b, "OnUpdate", 0.01)
    a.run_script(b, "OnDragStop")
    db = a.ironledger_walk_db()
    assert set(db) <= {"minimapAngle", "window", "walks", "receipts"}
    assert set((a.ironledger_walk_walk() or {}).get("data") or {}) == {100, 101}
    assert set(a.item_tooltips(BUILD) or {}) == {100, 101}
    assert a.ironledger_walk_receipt() is not None
    assert "itemTooltips" not in a.db()
    assert "Ironledger_WalkDB" not in a.db()


def test_walk_started_from_ironledger_walk_round_trips_through_the_real_parser(tmp_path):
    """[RED] D1/D12: the emitted SavedVariables of a Start-button walk parse through the real
    shared parser (from Ironledger_Walk.lua) to the walk's tooltip rows."""
    from ironledger.ingest.capture.savedvars import parse_root

    a = cw([100, 101])
    stage(a, 100, "A")
    stage(a, 101, "B")
    click(a, "Start")
    flush(a, 4)
    path = tmp_path / "Ironledger_Walk.lua"
    path.write_text(a.ironledger_walk_saved_variables_text(), encoding="latin-1")
    root = parse_root(path)
    assert "item_tooltips" in root.get("walks", {}), "Ironledger_Walk.lua holds no item walk"
    data = root["walks"]["item_tooltips"]["data"]
    assert data[100]["lines"][1] == {"left": "A 100"}
    assert data[101]["lines"][1] == {"left": "B 101"}
