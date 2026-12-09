"""One shared debounce helper (red phase, ADR 0139) -- CLAUDE.md "a missing shared helper is
never a licence to write one more inline copy".

The addon writes the same debounce inline at seven sites: a pending flag, `C_Timer.After(SEC,
function() pending = false; fn() end)`, and a synchronous fallback when C_Timer is absent
(Durability.lua, Legacy.lua, and in Ironledger_Capture.lua the gear item-info retry, the PLAYER_MONEY
debounce, and the questlog / stats / actionbars snapshot arms).

Ratified interface: `local arm = ns.debounce(seconds, fn)`, defined on the addon namespace in
`Ironledger_Capture.lua` beside `ns.cleanNumber`.
  * `arm(...)` with nothing pending schedules ONE `fn()` after `seconds` via `C_Timer.After`;
    further `arm()` calls before it fires are coalesced (no second timer); once it fires the next
    `arm()` schedules again.
  * When `C_Timer` or `C_Timer.After` is absent, `arm()` calls `fn()` synchronously.
  * `fn` runs through `ns.guarded` (an error is reported to the error handler, never raised to the
    caller). `ns.guarded` is defined LATER in Ironledger_Capture.lua than most call sites, so the
    helper must resolve it when it fires, not when `ns.debounce` is defined.
  * `arm.pending()` -> boolean: true between a scheduling `arm()` and the timer firing. The money
    site's PLAYER_LOGOUT flush reads its pending flag (`if moneyPending then ... end`), so the
    returned value is a callable TABLE (`__call`) carrying a `pending` function, not a bare function.

Tags: [RED] fails today (helper / its use absent). Existing per-facet behaviour is pinned by the
facet specs and is not re-pinned here.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import addon_dir, load_addon

LUA_DIR = addon_dir()

def _boot():
    return load_addon(client="forever")


def _counter(a):
    """A Lua `fn` that counts its calls in a Lua table; returns (fn, box)."""
    box = a.lua.table()
    box["n"] = 0
    fn = a.lua.eval("function(box) return function() box.n = box.n + 1 end end")(box)
    return fn, box


def _make(a, seconds=3):
    fn, box = _counter(a)
    arm = a.ns_call("debounce", seconds, fn)
    return arm, box


# ── helper contract ─────────────────────────────────────────────────────────────────


def test_arm_schedules_one_timer_and_fires_fn_once_after_flush():  # [RED]
    a = _boot()
    base = a.pending_timer_count()
    arm, box = _make(a)
    arm()
    assert a.pending_timer_count() == base + 1
    assert box["n"] == 0, "fn must not run synchronously while C_Timer exists"
    a.flush_timers()
    assert box["n"] == 1


def test_arm_uses_the_given_delay():  # [RED]
    a = _boot()
    arm, box = _make(a, seconds=7)
    a.flush_timers()  # drain boot timers
    arm()
    assert list(a.lua.eval("_PENDING_TIMER_DELAYS").values()) == [7]


def test_repeated_arm_before_fire_coalesces_to_one_timer_and_one_call():  # [RED]
    a = _boot()
    base = a.pending_timer_count()
    arm, box = _make(a)
    arm()
    arm()
    arm()
    assert a.pending_timer_count() == base + 1
    a.flush_timers()
    assert box["n"] == 1


def test_arm_after_fire_schedules_again():  # [RED]
    a = _boot()
    arm, box = _make(a)
    arm()
    a.flush_timers()
    arm()
    a.flush_timers()
    assert box["n"] == 2


def test_each_debounce_instance_has_its_own_pending_state():  # [RED]
    a = _boot()
    arm1, box1 = _make(a)
    arm2, box2 = _make(a)
    arm1()
    arm2()
    a.flush_timers()
    assert (box1["n"], box2["n"]) == (1, 1)


def test_pending_reports_armed_state():  # [RED]
    a = _boot()
    arm, box = _make(a)
    assert arm["pending"]() is False
    arm()
    assert arm["pending"]() is True
    a.flush_timers()
    assert arm["pending"]() is False


def test_without_c_timer_arm_calls_fn_synchronously_every_time():  # [RED]
    a = _boot()
    arm, box = _make(a)
    a.lua.execute("C_Timer = nil")
    arm()
    assert box["n"] == 1
    arm()
    assert box["n"] == 2
    assert arm["pending"]() is False


def test_without_c_timer_after_arm_calls_fn_synchronously():  # [RED]
    a = _boot()
    arm, box = _make(a)
    a.lua.execute("C_Timer = { NewTicker = function() end }")
    arm()
    assert box["n"] == 1


def test_error_in_fn_on_timer_fire_is_reported_not_raised_and_rearms():  # [RED]
    a = _boot()
    fn = a.lua.eval("function() error('boom-debounce', 0) end")
    arm = a.ns_call("debounce", 1, fn)
    before = len(a.error_handler_calls())
    arm()
    a.flush_timers()  # must not raise
    calls = a.error_handler_calls()
    assert len(calls) == before + 1 and "boom-debounce" in calls[-1]
    assert arm["pending"]() is False
    base = a.pending_timer_count()
    arm()
    assert a.pending_timer_count() == base + 1


def test_error_in_fn_on_synchronous_fallback_is_reported_not_raised():  # [RED]
    a = _boot()
    fn = a.lua.eval("function() error('boom-sync', 0) end")
    arm = a.ns_call("debounce", 1, fn)
    a.lua.execute("C_Timer = nil")
    before = len(a.error_handler_calls())
    arm()  # must not raise
    calls = a.error_handler_calls()
    assert len(calls) == before + 1 and "boom-sync" in calls[-1]


def test_arguments_to_arm_are_not_required_by_fn():  # [RED]
    """`arm(...)` accepts and ignores extra arguments (event handlers pass event args)."""
    a = _boot()
    arm, box = _make(a)
    arm("PLAYER_MONEY", 123)
    a.flush_timers()
    assert box["n"] == 1


# ── source scan: the seven inline idioms are gone ───────────────────────────────────

_FILES = {
    "Durability.lua": 1,
    "Legacy.lua": 1,
    "Ironledger_Capture.lua": 5,  # gear item-info, money, questlog, stats, actionbars
}
# `C_Timer.After(<anything>, function() <something>Pending = false` -- the debounce-reset callback.
# One-shot delays (`C_Timer.After(2, captureGear)`, bank/mail 0.3s, auction 0.5s, QuestLedger
# settle, the readiness gate) never reset a pending flag, so they cannot match.
_RESET_IN_TIMER = re.compile(r"C_Timer\.After\([^\n]*?function\(\)\s*\w*[Pp]ending\s*=\s*false")
_RESET_ON_NEXT_LINE = re.compile(r"C_Timer\.After\([^\n]*function\(\)\s*\n\s*\w*[Pp]ending\s*=\s*false")
_EARLY_RETURN_ON_PENDING = re.compile(r"if\s+\w*[Pp]ending\s+then\s+return\s+end")


def _src(name):
    return (LUA_DIR / name).read_text()


def test_no_inline_pending_flag_timer_reset_remains():  # [RED]
    offenders = []
    for name in _FILES:
        s = _src(name)
        for rx in (_RESET_IN_TIMER, _RESET_ON_NEXT_LINE):
            for m in rx.finditer(s):
                offenders.append((name, s.count("\n", 0, m.start()) + 1))
    assert offenders == [], f"inline debounce idioms remain (file, line): {offenders}"


def test_no_inline_pending_early_return_remains():  # [RED]
    offenders = []
    for name in _FILES:
        s = _src(name)
        for m in _EARLY_RETURN_ON_PENDING.finditer(s):
            offenders.append((name, s.count("\n", 0, m.start()) + 1))
    assert offenders == [], f"inline `if pending then return end` remains (file, line): {offenders}"


def test_each_site_file_calls_ns_debounce_the_expected_number_of_times():  # [RED]
    got = {name: len(re.findall(r"ns\.debounce\(", _src(name))) for name in _FILES}
    # the definition `ns.debounce = function` is not a call and does not match `ns.debounce(`
    assert got == _FILES


def test_ns_debounce_is_defined_once_before_its_first_call():  # [RED]
    s = _src("Ironledger_Capture.lua")
    assert len(re.findall(r"ns\.debounce\s*=", s)) == 1
    d = re.search(r"ns\.debounce\s*=", s).start()
    first_call = s.index("ns.debounce(")  # first `ns.debounce(` call (the definition has no paren)
    assert d < first_call
