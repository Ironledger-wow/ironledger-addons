"""Host-side specs for the unnamed party-kill XP grant (ADR 0281 / 0110).

RED PHASE (ADR 0089/0139): none of this exists in the addon yet. `captureXpGain`'s
unnamed branch (`^You gain (%d+) experience%.`), the `QUEST_TURNED_IN`
suppression window, and the D3 `lastKill`-exclusion are all missing. These specs drive
the **real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and
assert on what it writes to `Ironledger_CaptureDB[...]["xp_gains"]`.

Ground truth (ADR 0281):
  * D1 — a second `captureXpGain` branch matches the unnamed shape
    (`"You gain 108 experience."`, optionally suffixed with the SAME rested/group
    bonus clauses 0117 already parses) and appends `source='kill'`, `mob=''`.
  * D2 — the append is DEFERRED (`C_Timer.After(QUEST_XP_SUPPRESS_SEC, ...)`), captured
    with the ARRIVAL `ts` (not a flush-time clock read — adjudication A2). `QUEST_TURNED_IN`
    is re-registered and, order-agnostically, suppresses the unnamed grant: it cancels
    every currently-pending append (amount-agnostic) AND stamps a marker so an unnamed
    line arriving within `QUEST_XP_SUPPRESS_SEC` afterward is dropped outright. Cancellation
    is never retroactive. `PLAYER_LOGOUT` flushes whatever is still pending (after applying
    the cancel rule) — the ADR 0268 D3 precedent.
  * D3 — `mob` is ALWAYS empty on an unnamed row; ADR 0143's `lastKill` context (stashed by
    a fresh on-target kill) must NEVER stamp a `mobLevel` onto it — the kill was, by
    construction, one the player didn't witness.
  * The named branch (0117) is UNCHANGED: still synchronous, never suppressed/deferred.

RIGHT-REASON RED: every positive-capture test fires an unnamed line and asserts a row
appears (against current code, the unnamed shape is never matched at all — `captureXpGain`
returns early on `if not amount then return end` — so the assertion reds because the
capture branch is missing, not because of a harness bug).
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon


def _xp_gains(a, realm=REALM, name="Bob"):
    """The character's `["xp_gains"]` array as a Python list (parse_file yields a Lua
    array as {1:…, 2:…}; flatten to a list in key order). Empty if none yet."""
    raw = a.char(realm, name).get("xp_gains")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


# ── D1: the unnamed shape is captured (after the deferred flush) ─────────────
def test_unnamed_line_without_bonus_is_captured_after_flush():
    a = load_addon()
    a.set_time(1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience.")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["amount"] == 108
    assert e["source"] == "kill"
    assert e["mob"] == ""
    assert e["restedBonus"] == 0
    assert e["groupBonus"] == 0


def test_unnamed_line_with_group_bonus_reuses_suffix_parsing():
    """ADR's verbatim line: `"You gain 108 experience. (+31 group bonus)"`."""
    a = load_addon()
    a.set_time(1100)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience. (+31 group bonus)")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["groupBonus"] == 31
    assert e["restedBonus"] == 0


def test_unnamed_line_with_rested_and_group_bonus():
    a = load_addon()
    a.set_time(1200)
    a.set_rested(450)     # ADR 0579: the rested share is read from the pool, not the suffix
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "You gain 142 experience. (+71 exp Rested bonus, +21 group bonus)")
    a.set_rested(308)
    a.fire("PLAYER_XP_UPDATE", "player")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["restedBonus"] == 71
    assert e["restedRule"] == 1
    assert e["groupBonus"] == 21


def test_unnamed_line_zero_amount_is_captured():
    """Nothing special-cases a zero grant — it is still captured as a row."""
    a = load_addon()
    a.set_time(1300)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 0 experience.")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["amount"] == 0


def test_unnamed_line_large_amount():
    a = load_addon()
    a.set_time(1400)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 999999 experience.")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["amount"] == 999999


def test_garbled_unnamed_like_message_creates_no_row():
    a = load_addon()
    a.set_time(1500)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain experience from questing.")
    a.flush_timers()

    assert _xp_gains(a) == []


# ── D2: the append is deferred until flush, named lines are unaffected ───────
def test_unnamed_append_is_deferred_until_flush():
    a = load_addon()
    a.set_time(1600)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 50 experience.")

    assert _xp_gains(a) == []
    assert a.pending_timer_count() >= 1


def test_named_line_still_appends_synchronously():
    a = load_addon()
    a.set_time(1700)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 45 experience.")

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["amount"] == 45


def test_deferred_row_keeps_arrival_ts_not_flush_ts():
    """Adjudication A2: appendXpGain must accept the ARRIVAL ts rather than reading
    `time()` itself at flush — a flush-time clock read would corrupt every deferred
    row's timestamp."""
    a = load_addon()
    a.set_time(8000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 60 experience.")
    a.set_time(8500)
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["ts"] == 8000


# ── D2: QUEST_TURNED_IN suppression, both orderings ───────────────────────────
def test_quest_turned_in_is_registered():
    """Right-reason red: without QUEST_TURNED_IN registered, every cancel test below
    passes vacuously (FIRE is a silent no-op on an unregistered event)."""
    a = load_addon()
    assert a.is_registered("QUEST_TURNED_IN") is True


def test_turn_in_after_pending_unnamed_line_cancels_it():
    a = load_addon()
    a.set_time(2000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 2350 experience.")
    a.quest_turned_in(999, 2350, 0)
    a.flush_timers()

    assert _xp_gains(a) == []


def test_turn_in_before_unnamed_line_also_suppresses_it():
    """D2 second half — was CONTINGENT in the L2 lens; ruled IN by the amendment."""
    a = load_addon()
    a.set_time(2100)
    a.quest_turned_in(999, 2350, 0)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 2350 experience.")
    a.flush_timers()

    assert _xp_gains(a) == []


def test_turn_in_cancels_all_pending_appends_not_just_one():
    a = load_addon()
    a.set_time(2200)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 10 experience.")
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 20 experience.")
    a.quest_turned_in(1, 0, 0)
    a.flush_timers()

    assert _xp_gains(a) == []


def test_turn_in_cancels_regardless_of_its_own_xp_amount():
    """Addon-side suppression is amount-agnostic; amount matching is D6's job, on a
    different (backfill) record."""
    a = load_addon()
    a.set_time(2300)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 10 experience.")
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 20 experience.")
    a.quest_turned_in(504, 999, 0)
    a.flush_timers()

    assert _xp_gains(a) == []


def test_turn_in_with_no_pending_appends_is_a_harmless_noop():
    a = load_addon()
    a.set_time(2400)
    a.quest_turned_in(1, 0, 0)

    assert _xp_gains(a) == []

    # no stuck flag: an unnamed line arriving well after the suppression window
    # still captures normally.
    a.set_time(2402)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 10 experience.")
    a.flush_timers()

    assert len(_xp_gains(a)) == 1


def test_suppression_marker_expires_after_the_window():
    """2s > the 1.0s QUEST_XP_SUPPRESS_SEC window — the marker has expired."""
    a = load_addon()
    a.set_time(6000)
    a.quest_turned_in(505, 40, 0)
    a.set_time(6002)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 90 experience.")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["amount"] == 90


def test_suppression_boundary_at_exactly_one_second_still_suppresses():
    """Inclusive boundary: a turn-in arriving exactly QUEST_XP_SUPPRESS_SEC after a still-
    pending unnamed line still cancels it (cancellation is not itself time-gated — only
    the marker half of D2 is)."""
    a = load_addon()
    a.set_time(11000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 33 experience.")
    a.set_time(11001)
    a.quest_turned_in(506, 33, 0)
    a.flush_timers()

    assert _xp_gains(a) == []


def test_turn_in_does_not_retroactively_remove_a_settled_row():
    a = load_addon()
    a.set_time(2500)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 80 experience.")
    a.flush_timers()
    assert len(_xp_gains(a)) == 1

    a.quest_turned_in(503, 80, 0)

    assert len(_xp_gains(a)) == 1


# ── D2: PLAYER_LOGOUT flush, on the ADR 0268 D3 precedent ────────────────────
def test_logout_flushes_a_still_pending_unnamed_append():
    a = load_addon()
    a.set_time(2600)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 45 experience.")
    a.logout()   # no flush_timers() — PLAYER_LOGOUT must flush it itself

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["amount"] == 45


def test_logout_does_not_resurrect_a_cancelled_append():
    a = load_addon()
    a.set_time(2700)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 22 experience.")
    a.quest_turned_in(507, 22, 0)
    a.logout()

    assert _xp_gains(a) == []


# ── D3: mob is empty, and lastKill is NEVER used to infer a level ────────────
def test_unnamed_row_uses_the_existing_kill_source_value():
    """No new `source` enum value — the pair `(source='kill' AND mob='')` is the
    discriminator, so every consumer that groups by source keeps working."""
    a = load_addon()
    a.set_time(2900)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 15 experience.")
    a.flush_timers()

    gains = _xp_gains(a)
    assert len(gains) == 1
    assert gains[0]["source"] == "kill"


# ── ordering: multiple deferred grants flush in fire order ───────────────────
def test_multiple_deferred_grants_flush_in_fire_order():
    a = load_addon()
    a.set_time(2800)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 10 experience.")
    a.set_time(2801)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 20 experience.")
    a.flush_timers()

    gains = _xp_gains(a)
    assert [g["amount"] for g in gains] == [10, 20]
