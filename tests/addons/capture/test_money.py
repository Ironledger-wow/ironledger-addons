"""Host-side spec for the money facet's logout-race fix (ADR 0200, Option A) — the money
facet's FIRST addon spec (ADR 0110; ADR 0046 shipped money capture untested at the addon
layer, which is how this race survived).

This drives the **real, unmodified** addon (``addons/Ironledger_Capture/Ironledger_Capture.lua``)
through the mock WoW client (``tests/wow_addon_harness.py``) and asserts on the emitted
``Ironledger_CaptureDB["chars"][k]["money"]`` array — an append-only ring of
``{ts, copper}`` rows.

What Option A decides (the contract these specs pin):
  * ``PLAYER_MONEY`` caches ``GetMoney()`` into a pending slot **before** the ``moneyPending``
    throttle guard (Ironledger_Capture.lua:1015) — every ``PLAYER_MONEY`` refreshes the cache,
    so a burst caches the **newest** value, not the first.
  * The 5s debounce timer flushes the **cached** value via ``appendMoney(<cached value>)``
    (a new value parameter), **not** a fresh ``GetMoney()`` read.
  * ``PLAYER_LOGOUT`` flushes the cached slot **only when ``moneyPending`` is set** (a burst
    the timer never drained), and the teardown ``appendMoney(true)`` live read is **removed**.
    So a raced outflow's post-change balance survives logout via the cache; and when nothing
    is pending, logout appends no money row.
  * The ``copper > 0`` zero-guard (Ironledger_Capture.lua:1000) and one-settled-row-per-burst
    throttle are **preserved**.

The C_Timer delay is out of scope for the harness (``wow_addon_harness.py:22-24``, operator-
verified in-game); we model the timer firing ONLY via ``flush_timers()`` and "the timer never
fired" by simply NOT calling it. That flush/no-flush distinction is the whole mechanism.

Harness-limitation resolution (the load-bearing subtlety — flagged for the orchestrator).
``GetMoney()`` in the harness returns the author-set mock (``wow_addon_harness.py:464``), so at
``PLAYER_LOGOUT`` the CURRENT addon's live teardown read returns whatever the test last set —
NOT the unreliable 0/stale value a real client returns during teardown. So the bare sequence
"outflow + PLAYER_MONEY + PLAYER_LOGOUT (no flush)" does NOT red in the harness: the current
addon's live logout read coincidentally recovers the post-outflow balance. To reproduce the
PRODUCTION teardown condition — where that live read is unreliable — the raced tests below set
the mock to the teardown value (0, the ~97% case; or a stale repeat, the ~3% case) *before*
``PLAYER_LOGOUT``. That is a SETUP condition, never an assertion about the addon: per ADR 0200
a spec must **not** pin "teardown reads 0" as guaranteed, and none here does — every assertion
is on the CACHED post-outflow balance, which Option A records independent of the teardown read.
That independence is exactly what these specs pin.

Realm/name default to the ``load_addon`` defaults (``REALM.Bob``).
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon

# Balances used across the specs (all > 0 unless a spec is exercising the zero-guard).
B0 = 500        # login-anchor / pre-outflow balance
B1 = 200        # post-outflow balance (a gold-moving action, e.g. mailing gold to an alt)


def _money(a, realm: str = REALM, name: str = "Bob") -> list[dict]:
    """The character's ``["money"]`` append-only array as a Python list in key order.
    parse_file yields the Lua array as a 1-indexed dict ``{1:…, 2:…}``; flatten it (mirrors
    the harness's own ``session()`` accessor). Empty if no money row has been written yet."""
    raw = a.char(realm, name).get("money")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


# ── The load-bearing reds: a raced outflow's post-change balance survives logout ──────────

def test_outflow_then_logout_without_timer_records_cached_post_outflow_balance():
    """THE bug fix (ADR 0200). Model the exact production incident: a login anchor at B0; a
    gold-moving outflow to B1 fires ``PLAYER_MONEY`` (arming the 5s timer); then ``PLAYER_LOGOUT``
    beats the timer — NO ``flush_timers()``. The last recorded balance must be B1 (the
    post-outflow value the cache holds), NOT the frozen pre-outflow B0.

    The teardown read is set to 0 (the dominant ~97% real-teardown case) as a SETUP condition,
    not a pin — Option A ignores it and records the cache regardless. RED against the current
    addon: with no cache, ``PLAYER_LOGOUT``'s live ``appendMoney(true)`` reads the 0, the
    ``copper > 0`` zero-guard skips it, and the last recorded sample stays frozen at B0."""
    a = load_addon()
    a.set_time(1000); a.set_money(B0); a.login()          # login anchor at B0
    a.set_time(1002); a.set_money(B1); a.fire("PLAYER_MONEY")   # outflow → cache B1, arm timer
    a.set_time(1003); a.set_money(0)                      # model the unreliable teardown read
    a.logout()                                            # timer never fired (no flush)

    samples = _money(a)
    assert samples, "expected at least the login anchor to be recorded"
    assert samples[-1]["copper"] == B1                    # post-outflow balance survives via cache


def test_logout_flush_uses_cached_value_not_a_stale_live_read():
    """Isolates the CACHE from the zero-guard. Same race, but the teardown read is a STALE
    non-zero repeat of the anchor (B0 — the documented ~3% teardown case), so the zero-guard
    never fires. The recorded post-outflow balance must still be B1 (the cache), proving the
    logout flush uses the CACHED value rather than a fresh (here stale) ``GetMoney()``.

    RED against the current addon: its live teardown ``appendMoney(true)`` reads the stale B0
    and records B0, losing the real post-outflow B1."""
    a = load_addon()
    a.set_time(1000); a.set_money(B0); a.login()          # login anchor at B0
    a.set_time(1002); a.set_money(B1); a.fire("PLAYER_MONEY")   # outflow → cache B1, arm timer
    a.set_time(1003); a.set_money(B0)                     # stale teardown read repeats the anchor
    a.logout()                                            # no flush

    samples = _money(a)
    assert samples[-1]["copper"] == B1                    # cache wins over the stale live read


def test_burst_flush_records_newest_cached_value_not_a_live_read_at_flush():
    """A vendor/AH burst fires many ``PLAYER_MONEY`` in one throttle window. The cache write
    sits BEFORE the ``moneyPending`` guard, so every ``PLAYER_MONEY`` refreshes it and the timer
    flushes the NEWEST cached value. Fire 900 then 800 (both in one window, no flush); then set
    a sentinel live balance 777 that is never a ``PLAYER_MONEY`` (so it is never cached); then
    flush the single armed timer. The settled sample must be 800 — the newest CACHED value.

    RED against the current addon: its timer callback does a fresh ``GetMoney()`` at flush and
    records the live 777. A naive 'cache only the first ``PLAYER_MONEY``' green would record 900;
    this assertion pins 800 and rejects both."""
    a = load_addon()
    a.set_time(1000); a.set_money(1000); a.login()        # anchor
    a.set_time(1001); a.set_money(900); a.fire("PLAYER_MONEY")   # first of burst → cache 900
    a.set_time(1002); a.set_money(800); a.fire("PLAYER_MONEY")   # newest of burst → cache 800
    a.set_time(1005); a.set_money(777)                    # live balance at flush (never cached)
    a.flush_timers()                                      # the one armed timer fires

    samples = _money(a)
    assert samples[-1]["copper"] == 800                   # newest cached value, not the live 777


def test_logout_with_no_pending_change_appends_no_money_row():
    """``moneyPending`` gates the logout flush. After a burst is drained by the timer flush
    (which clears ``moneyPending``), a subsequent ``PLAYER_LOGOUT`` with nothing newly pending
    must append NO money row — the last change already landed, and Option A REMOVES the teardown
    ``appendMoney(true)`` liveness write. So only the anchor + the one settled burst row remain.

    RED against the current addon: its ``PLAYER_LOGOUT`` still runs ``appendMoney(true)``, which
    appends a third (logout-liveness) row even though nothing changed."""
    a = load_addon()
    a.set_time(1000); a.set_money(1000); a.login()        # anchor  (row 1)
    a.set_time(1001); a.set_money(900); a.fire("PLAYER_MONEY")   # burst → arm timer
    a.set_time(1005); a.flush_timers()                    # settle  (row 2); clears moneyPending
    a.set_time(1010); a.logout()                          # nothing pending → must append nothing

    samples = _money(a)
    assert len(samples) == 2                              # anchor + one settled burst row only
    assert all(s["ts"] != 1010 for s in samples)          # no logout-liveness money row


# ── Preserved behaviour (ADR 0200 asks these be pinned; they PASS against the current addon,
#    guarding the green-phase against a regression). ───────────────────────────────────────

def test_burst_with_one_timer_flush_appends_exactly_one_settled_row():
    """The throttle's original purpose is preserved: many ``PLAYER_MONEY`` in one window plus
    one timer flush settle to EXACTLY ONE new row (not one per copper). Passes against the
    current addon and must keep passing after Option A — a green that appended per-``PLAYER_MONEY``
    would red this."""
    a = load_addon()
    a.set_time(1000); a.set_money(1000); a.login()        # anchor
    a.set_time(1001); a.set_money(999); a.fire("PLAYER_MONEY")
    a.set_time(1001); a.set_money(998); a.fire("PLAYER_MONEY")
    a.set_time(1001); a.set_money(997); a.fire("PLAYER_MONEY")   # three in one window
    a.set_time(1005); a.flush_timers()                    # one timer → one settled row

    samples = _money(a)
    assert len(samples) == 2                              # anchor + exactly one settled burst row


def test_zero_guard_still_skips_a_real_zero_read_over_a_positive_balance():
    """The ``copper > 0`` zero-guard (Ironledger_Capture.lua:1000) is preserved. Feed a 0 into
    ``appendMoney`` through the DEBOUNCE path (a ``PLAYER_MONEY`` at 0 then a timer flush) — NOT
    through a logout teardown read, since Option A removes that read (ADR 0200 line 149: a spec
    may not pin 'teardown reads 0' as guaranteed). With a positive balance on record, the 0 must
    be skipped: only the positive anchor remains. Passes against the current addon and must keep
    passing after Option A — a green that flushed the cached 0 WITHOUT the guard would red this."""
    a = load_addon()
    a.set_time(1000); a.set_money(B0); a.login()          # positive anchor on record
    a.set_time(1002); a.set_money(0); a.fire("PLAYER_MONEY")   # a 0 read enters the debounce path
    a.set_time(1005); a.flush_timers()                    # flush → appendMoney(0) → guard skips

    samples = _money(a)
    assert len(samples) == 1                              # the spurious 0 was skipped
    assert samples[-1]["copper"] == B0                    # positive balance preserved
