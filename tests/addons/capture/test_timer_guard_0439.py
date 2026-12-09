"""ADR 0439: a timer callback fails alone too -- `ns.after` / `ns.ticker` run their callback
through `ns.guarded` at fire time; no raw `C_Timer.After` / `C_Timer.NewTicker` remains in the
addon outside those two helpers.

Red phase (ADR 0139). Reaches `ns` through `Addon.ns_call` (ADR 0394). The ticker handle is
passed to the callback by the harness's `FLUSH_TICKERS` (the real client does the same).

Tags: [RED] fails today; [PIN] passes today and must stay green.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import addon_dir, load_addon

LUA_DIR = addon_dir()


def _boot():
    return load_addon(client="forever")


def _recorder(a):
    """A Lua fn recording its args into box.calls (list of arg tables)."""
    box = a.lua.table()
    box["calls"] = a.lua.table()
    fn = a.lua.eval(
        "function(box) return function(...) box.calls[#box.calls+1] = { n = select('#', ...), ... } end end")(box)
    return fn, box


def _raiser(a, msg):
    return a.lua.eval(f"function() error('{msg}') end")


def _n(box):
    return len(box["calls"])


# 1
def test_after_schedules_and_runs_guarded_callback():  # [RED]
    a = _boot()
    fn, box = _recorder(a)
    assert a.ns_call("after", 1, fn, "a", 2) is True
    assert _n(box) == 0
    a.flush_timers()
    assert _n(box) == 1
    call = box["calls"][1]
    assert call[1] == "a" and call[2] == 2


# 2
def test_after_throwing_callback_reaches_error_handler_once_and_other_timers_still_run():  # [RED]
    a = _boot()
    a.flush_timers()  # drain boot timers
    base = len(a.error_handler_calls())
    fn, box = _recorder(a)
    a.ns_call("after", 1, _raiser(a, "boom-A"))
    a.ns_call("after", 1, fn)
    a.flush_timers()
    errs = a.error_handler_calls()[base:]
    assert len(errs) == 1 and "boom-A" in errs[0]
    assert _n(box) == 1


# 3
def test_after_without_c_timer_returns_false_and_runs_nothing():  # [RED]
    a = _boot()
    fn, box = _recorder(a)
    a.lua.execute("C_Timer.After = nil")
    assert a.ns_call("after", 1, fn) is False
    assert _n(box) == 0


# 4
def test_ticker_throwing_callback_keeps_ticking_and_reports_each_tick():  # [RED]
    a = _boot()
    a.flush_timers()
    base = len(a.error_handler_calls())
    fn, box = _recorder(a)
    handle = a.ns_call("ticker", 1, _raiser(a, "boom-T"))
    assert handle is not None
    a.ns_call("ticker", 1, fn)
    a.flush_tickers()
    a.flush_tickers()
    errs = [e for e in a.error_handler_calls()[base:] if "boom-T" in e]
    assert len(errs) == 2
    assert _n(box) == 2


# 5
def test_ticker_callback_receives_handle():  # [RED]
    a = _boot()
    fn, box = _recorder(a)
    handle = a.ns_call("ticker", 1, fn)
    a.flush_tickers()
    assert _n(box) == 1
    assert box["calls"][1][1] is not None
    # Compared in Lua: two lupa wrappers of one table never compare equal in Python.
    assert a.lua.eval("rawequal")(box["calls"][1][1], handle)


# 6
def test_ticker_without_c_timer_returns_nil():  # [RED]
    a = _boot()
    a.lua.execute("C_Timer.NewTicker = nil")
    assert a.ns_call("ticker", 1, _raiser(a, "never")) is None


# 7
def test_debounce_still_coalesces_and_is_guarded():  # [PIN]
    a = _boot()
    a.flush_timers()
    fn, box = _recorder(a)
    arm = a.ns_call("debounce", 3, fn)
    arm()
    arm()
    a.flush_timers()
    assert _n(box) == 1
    base = len(a.error_handler_calls())
    arm2 = a.ns_call("debounce", 3, _raiser(a, "boom-D"))
    arm2()
    a.flush_timers()
    errs = a.error_handler_calls()[base:]
    assert len(errs) == 1 and "boom-D" in errs[0]


# 8
def test_issue_46_stats_debounce_failure_is_reported_once_not_raised():  # [PIN]
    a = _boot()
    a.login()
    a.flush_timers()
    base = len(a.error_handler_calls())
    a.break_accessor("time", "boom-stats")
    a.unit_stats()
    a.flush_timers()
    errs = [e for e in a.error_handler_calls()[base:] if "boom-stats" in e]
    assert len(errs) == 1


# 9
def test_gear_recapture_timer_failure_is_reported_not_raised():  # [RED]
    a = _boot()
    a.login()
    a.break_accessor("GetInventoryItemLink", "boom-gear")
    a.flush_timers()  # must not raise: the 2s/6s captureGear timers fire
    errs = [e for e in a.error_handler_calls() if "boom-gear" in e]
    assert errs, "captureGear's timer failure must reach the error handler"


# 10
def test_money_heartbeat_ticker_failure_is_reported_not_raised():  # [RED]
    a = _boot()
    a.login()
    a.break_accessor("GetMoney", "boom-money")
    a.flush_tickers()  # must not raise
    errs = [e for e in a.error_handler_calls() if "boom-money" in e]
    assert errs


# 11 (D2)
def _strip(src: str) -> str:
    return "\n".join(re.sub(r"--.*$", "", line) for line in src.splitlines())


def test_no_raw_c_timer_calls_in_source():  # [RED]
    after, ticker, where = 0, 0, []
    for f in sorted(LUA_DIR.glob("*.lua")):
        code = _strip(f.read_text(encoding="utf-8"))
        na = code.count("C_Timer.After(")
        nt = code.count("C_Timer.NewTicker(")
        after += na
        ticker += nt
        if na or nt:
            where.append((f.name, na, nt))
    assert after == 1 and ticker == 1, f"raw timer calls remain: {where}"
    assert [w[0] for w in where] == ["Ironledger_Capture.lua"], where
