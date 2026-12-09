"""Host-side specs for the XP-bar ledger (ADR 0444 / 0110).

RED PHASE (ADR 0089/0139): none of this exists in the addon yet. The XP bar is the XP
ledger and the chat only labels it: every valid `PLAYER_XP_UPDATE` reading is differenced
against the previous reading, the chat rows (named kill, settled unnamed, exploration, and
a `QUEST_TURNED_IN` `xpReward`) are the labels, and the unlabelled remainder is booked as an
`unattributed` row (a negative remainder as an `overcount` row). The persisted reading lives
at `c["xpBar"] = {level, xp, max}`. A reading crossing more than one level is booked as an
amount-less span row the ingest closes against `client_level_experience`.

RIGHT-REASON RED: every test reds because no `xpBar` is written and no `unattributed` /
`overcount` / span row is ever booked (an assertion on absent behaviour), never a harness
fault. Guard-ish tests that book nothing assert `xpBar` too, so they red until it exists.
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

KILL45 = "Kobold Vermin dies, you gain 45 experience."


def _xp_gains(a, realm=REALM, name="Bob"):
    raw = a.char(realm, name).get("xp_gains")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def _bar(a, level, xp, mx):
    a.set_level(level)
    a.set_xp(xp, mx)
    a.fire("PLAYER_XP_UPDATE", "player")


def _login_at(a, level, xp, mx, t=1000):
    a.set_time(t)
    a.set_level(level)
    a.set_xp(xp, mx)
    a.login()


def _fresh(level=10, xp=500, mx=1000, t=1000):
    a = load_addon()
    _login_at(a, level, xp, mx, t)
    return a


def _brief(rows):
    return [(r.get("source"), r.get("amount"), r.get("mob")) for r in rows]


def _xpbar(a):
    b = a.char(REALM, "Bob").get("xpBar")
    return dict(b) if isinstance(b, dict) else b


# ── D4: the first reading is the login reading ───────────────────────────────
def test_first_reading_with_no_saved_bar_sets_baseline_only():
    a = _fresh(10, 500, 1000)
    a.flush_timers()
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 10, "xp": 500, "max": 1000}


def test_login_reading_equal_to_saved_books_nothing():
    a = _fresh(10, 500, 1000)
    a.logout()
    a.reload()
    a.set_level(10)
    a.set_xp(500, 1000)
    a.login()
    a.flush_timers()
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 10, "xp": 500, "max": 1000}


def test_saved_bar_reconciles_first_reading_of_next_session_as_unattributed():
    a = _fresh(10, 500, 1000)
    a.logout()
    a.reload()
    a.set_time(5000)
    a.set_level(10)
    a.set_xp(700, 1000)
    a.login()
    a.advance(1.1)
    rows = _xp_gains(a)
    assert len(rows) == 1
    r = rows[0]
    assert (r["source"], r["amount"], r["mob"]) == ("unattributed", 200, "")
    assert (r["restedBonus"], r["groupBonus"], r["ts"]) == (0, 0, 5000)
    assert "mobLevel" not in r and "loadout" not in r
    assert _xpbar(a) == {"level": 10, "xp": 700, "max": 1000}


def test_offline_multi_level_gain_is_a_span_at_login():
    a = _fresh(5, 100, 400)
    a.logout()
    a.reload()
    a.set_time(12000)
    a.set_level(7)
    a.set_xp(20, 600)
    a.login()
    a.advance(1.1)
    rows = _xp_gains(a)
    assert len(rows) == 1
    r = rows[0]
    assert r.get("amount") is None
    assert (r["fromLevel"], r["fromXp"], r["fromMax"]) == (5, 100, 400)
    assert (r["toLevel"], r["toXp"], r["labelled"], r["ts"]) == (7, 20, 0, 12000)


# ── D2/D3: bar movement books the unlabelled remainder ───────────────────────
def test_unlabelled_in_level_movement_is_booked_unattributed():
    a = _fresh(10, 500, 1000)
    a.set_time(1010)
    _bar(a, 10, 800, 1000)
    a.flush_timers()
    rows = _xp_gains(a)
    assert len(rows) == 1
    r = rows[0]
    assert (r["amount"], r["source"], r["mob"]) == (300, "unattributed", "")
    assert (r["restedBonus"], r["groupBonus"], r["ts"]) == (0, 0, 1010)
    assert "mobLevel" not in r and "loadout" not in r
    assert _xpbar(a) == {"level": 10, "xp": 800, "max": 1000}


def test_bar_move_row_is_stamped_at_bar_update_not_settle():
    a = _fresh(5, 100, 400)
    a.set_time(3000)
    _bar(a, 5, 160, 400)
    a.set_time(3007)
    a.advance(1.1)
    rows = _xp_gains(a)
    assert len(rows) == 1
    assert (rows[0]["amount"], rows[0]["ts"]) == (60, 3000)


def test_burst_books_one_row_stamped_at_the_last_bar_update():
    a = _fresh(5, 100, 400)
    a.set_time(4000)
    _bar(a, 5, 130, 400)
    a.advance(0.4)
    a.set_time(4003)
    _bar(a, 5, 170, 400)
    a.advance(1.1)
    rows = _xp_gains(a)
    assert len(rows) == 1
    assert (rows[0]["amount"], rows[0]["ts"]) == (70, 4003)


def test_each_bar_update_restarts_the_settle_timer():
    a = _fresh(5, 100, 400)
    _bar(a, 5, 130, 400)
    a.advance(0.6)
    _bar(a, 5, 150, 400)
    a.advance(0.6)
    assert _xp_gains(a) == []
    a.advance(0.5)
    rows = _xp_gains(a)
    assert len(rows) == 1
    assert rows[0]["amount"] == 50


def test_fully_labelled_named_kill_books_nothing_extra():
    a = _fresh()
    a.set_time(1010)
    _bar(a, 10, 545, 1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", KILL45)
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("kill", 45, "Kobold Vermin")]
    assert _xpbar(a) == {"level": 10, "xp": 545, "max": 1000}


def test_label_before_bar_update_is_counted_either_way():
    a = _fresh()
    a.set_time(1010)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", KILL45)
    _bar(a, 10, 545, 1000)
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("kill", 45, "Kobold Vermin")]
    assert _xpbar(a) == {"level": 10, "xp": 545, "max": 1000}


def test_label_arriving_after_bar_update_restarts_the_timer():
    a = _fresh(5, 100, 400)
    _bar(a, 5, 145, 400)
    a.advance(0.5)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", KILL45)
    a.advance(1.1)
    assert _brief(_xp_gains(a)) == [("kill", 45, "Kobold Vermin")]
    assert _xpbar(a) == {"level": 5, "xp": 145, "max": 400}


def test_partial_label_books_only_the_remainder():
    a = _fresh()
    a.set_time(1010)
    _bar(a, 10, 600, 1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", KILL45)
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("kill", 45, "Kobold Vermin"),
                                    ("unattributed", 55, "")]


def test_unnamed_party_kill_row_labels_the_bar():
    a = _fresh()
    _bar(a, 10, 608, 1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience.")
    a.flush_timers()
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("kill", 108, "")]
    assert _xpbar(a) == {"level": 10, "xp": 608, "max": 1000}


def test_unnamed_label_settles_before_reconcile():
    a = _fresh(5, 100, 400)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience. (+31 group bonus)")
    _bar(a, 5, 208, 400)
    a.advance(1.1)
    a.advance(1.1)
    rows = _xp_gains(a)
    assert _brief(rows) == [("kill", 108, "")]
    assert rows[0]["groupBonus"] == 31


def test_logout_settles_pending_unnamed_label_before_reconciling():
    a = _fresh(5, 100, 400)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience.")
    _bar(a, 5, 208, 400)
    a.logout()
    assert _brief(_xp_gains(a)) == [("kill", 108, "")]


def test_quest_turn_in_xp_reward_labels_the_bar_and_writes_no_row():
    a = _fresh()
    _bar(a, 10, 750, 1000)
    a.quest_turned_in(77, 250, 0)
    a.flush_timers()
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 10, "xp": 750, "max": 1000}


def test_quest_turn_in_before_bar_update_also_labels():
    a = _fresh(5, 100, 1000)
    a.quest_turned_in(1234, 250, 500)
    _bar(a, 5, 350, 1000)
    a.advance(1.1)
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 5, "xp": 350, "max": 1000}


def test_quest_turn_in_own_unnamed_line_is_not_double_counted():
    a = _fresh(5, 100, 1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 250 experience.")
    a.quest_turned_in(1234, 250, 0)
    _bar(a, 5, 350, 1000)
    a.advance(1.1)
    a.advance(1.1)
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 5, "xp": 350, "max": 1000}


def test_exploration_row_labels_the_bar():
    a = _fresh()
    _bar(a, 10, 535, 1000)
    a.fire("CHAT_MSG_SYSTEM", "Discovered Northshire Abbey: 35 experience gained")
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("exploration", 35, "")]
    assert _xpbar(a) == {"level": 10, "xp": 535, "max": 1000}


def test_unnamed_line_dropped_by_quest_suppression_becomes_unattributed():
    a = _fresh(5, 100, 1000, t=8000)
    a.quest_turned_in(1, 0, 0)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience.")
    _bar(a, 5, 208, 1000)
    a.flush_timers()
    a.flush_timers()
    rows = _xp_gains(a)
    assert _brief(rows) == [("unattributed", 108, "")]
    assert rows[0]["ts"] == 8000


def test_suppressed_unnamed_line_beside_a_quest_reward_books_only_the_kill():
    a = _fresh(5, 100, 1000, t=8000)
    a.quest_turned_in(1, 250, 0)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 108 experience.")
    _bar(a, 5, 458, 1000)
    a.flush_timers()
    a.flush_timers()
    rows = _xp_gains(a)
    assert _brief(rows) == [("unattributed", 108, "")]
    assert rows[0]["ts"] == 8000


# ── D2: level boundary arithmetic ────────────────────────────────────────────
def test_single_ding_movement_is_prevmax_minus_prevxp_plus_xp():
    a = _fresh(10, 900, 1000)
    _bar(a, 11, 150, 1200)
    a.flush_timers()
    rows = _xp_gains(a)
    assert _brief(rows) == [("unattributed", 250, "")]
    assert "fromLevel" not in rows[0]
    assert _xpbar(a) == {"level": 11, "xp": 150, "max": 1200}


def test_ding_split_over_two_updates_with_labels_books_nothing():
    a = _fresh(5, 350, 400)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Wolf dies, you gain 30 experience.")
    _bar(a, 5, 380, 400)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Wolf dies, you gain 30 experience.")
    _bar(a, 6, 10, 500)
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("kill", 30, "Wolf"), ("kill", 30, "Wolf")]
    assert _xpbar(a) == {"level": 6, "xp": 10, "max": 500}


# ── D3: overcount, late labels, booked accumulation ──────────────────────────
def test_double_count_is_trimmed_to_bar_as_overcount_row():
    a = _fresh(5, 100, 400, t=9000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Boar dies, you gain 100 experience.")
    _bar(a, 5, 160, 400)
    a.flush_timers()
    rows = _xp_gains(a)
    assert _brief(rows) == [("kill", 100, "Boar"), ("overcount", -40, "")]
    assert (rows[1]["restedBonus"], rows[1]["groupBonus"], rows[1]["ts"]) == (0, 0, 9000)


def test_late_label_after_settle_nets_via_overcount_in_next_window():
    a = _fresh(5, 100, 400)
    _bar(a, 5, 200, 400)
    a.advance(1.1)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Boar dies, you gain 100 experience.")
    a.advance(1.1)
    assert _brief(_xp_gains(a)) == [("unattributed", 100, ""), ("kill", 100, "Boar"),
                                    ("overcount", -100, "")]


def test_booked_total_prevents_rebooking_in_a_second_burst():
    a = _fresh()
    a.set_time(1010)
    _bar(a, 10, 600, 1000)
    a.flush_timers()
    a.set_time(1100)
    _bar(a, 10, 650, 1000)
    a.flush_timers()
    rows = _xp_gains(a)
    assert [r["amount"] for r in rows] == [100, 50]
    assert rows[1]["ts"] == 1100


def test_reconcile_is_idempotent_across_repeated_flush_and_logout():
    a = _fresh(5, 100, 400)
    _bar(a, 5, 150, 400)
    a.advance(1.1)
    a.flush_timers()
    a.advance(5)
    _bar(a, 5, 170, 400)
    a.advance(1.1)
    a.logout()
    a.logout()
    assert _brief(_xp_gains(a)) == [("unattributed", 50, ""), ("unattributed", 20, "")]


# ── D3/D4: logout ────────────────────────────────────────────────────────────
def test_logout_flush_reconciles_from_last_update_not_teardown_read():
    a = _fresh(10, 500, 1000)
    _bar(a, 10, 800, 1000)
    a.set_xp(0, 0)
    a.logout()
    rows = _xp_gains(a)
    assert _brief(rows) == [("unattributed", 300, "")]
    assert _xpbar(a) == {"level": 10, "xp": 800, "max": 1000}


# ── reading validity ─────────────────────────────────────────────────────────
def test_xp_update_with_zero_max_is_skipped():
    a = _fresh(10, 500, 1000)
    a.set_xp(0, 0)
    a.fire("PLAYER_XP_UPDATE", "player")
    _bar(a, 10, 600, 1000)
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("unattributed", 100, "")]
    assert _xpbar(a) == {"level": 10, "xp": 600, "max": 1000}


def test_xp_update_for_non_player_unit_is_ignored():
    a = _fresh(10, 500, 1000)
    a.set_xp(800, 1000)
    a.fire("PLAYER_XP_UPDATE", "party1")
    a.flush_timers()
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 10, "xp": 500, "max": 1000}


def test_lower_reading_rebaselines_without_booking():
    a = _fresh(10, 500, 1000)
    _bar(a, 10, 400, 1000)
    a.flush_timers()
    assert _xp_gains(a) == []
    assert _xpbar(a) == {"level": 10, "xp": 400, "max": 1000}
    _bar(a, 10, 450, 1000)
    a.flush_timers()
    assert _brief(_xp_gains(a)) == [("unattributed", 50, "")]


def test_max_level_reading_books_nothing():
    a = load_addon()
    _login_at(a, 60, 0, 0)
    _bar(a, 60, 0, 0)
    a.flush_timers()
    assert _xp_gains(a) == []
    assert _xpbar(a) is None or _xpbar(a) == {}


# ── D5: multi-level span ─────────────────────────────────────────────────────
def test_multi_level_span_row_carries_raw_facts_and_no_amount():
    a = _fresh(10, 500, 1000)
    a.set_time(1010)
    _bar(a, 12, 200, 3000)
    a.flush_timers()
    rows = _xp_gains(a)
    assert len(rows) == 1
    r = rows[0]
    assert set(r) == {"ts", "source", "mob", "restedBonus", "groupBonus", "fromLevel",
                      "fromXp", "fromMax", "toLevel", "toXp", "labelled"}
    assert r["ts"] == 1010 and r["source"] == "unattributed" and r["mob"] == ""
    assert (r["restedBonus"], r["groupBonus"]) == (0, 0)
    assert (r["fromLevel"], r["fromXp"], r["fromMax"]) == (10, 500, 1000)
    assert (r["toLevel"], r["toXp"], r["labelled"]) == (12, 200, 0)
    assert _xpbar(a) == {"level": 12, "xp": 200, "max": 3000}


def test_multi_level_span_labelled_is_the_window_label_total():
    a = _fresh(10, 500, 1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 40 experience.")
    _bar(a, 12, 200, 3000)
    a.flush_timers()
    rows = _xp_gains(a)
    assert len(rows) == 2
    assert (rows[0]["source"], rows[0]["amount"]) == ("kill", 40)
    assert rows[1].get("amount") is None
    assert rows[1]["labelled"] == 40


def test_span_is_booked_exactly_once():
    a = _fresh(5, 100, 400)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Ogre dies, you gain 200 experience.")
    _bar(a, 8, 50, 700)
    a.advance(1.1)
    a.logout()
    a.logout()
    rows = _xp_gains(a)
    assert len(rows) == 2
    assert (rows[0]["source"], rows[0]["amount"]) == ("kill", 200)
    assert (rows[1]["labelled"], rows[1]["fromLevel"], rows[1]["toLevel"]) == (200, 5, 8)


# ── D6: no kill-context stamps on the new sources ────────────────────────────
def test_new_sources_carry_no_kill_context_stamps():
    a = _fresh(5, 100, 400)
    a.fire("PARTY_KILL")
    _bar(a, 5, 160, 400)
    a.flush_timers()
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Boar dies, you gain 100 experience.")
    a.flush_timers()
    rows = _xp_gains(a)
    new = [r for r in rows if r.get("source") in ("unattributed", "overcount")]
    assert {r["source"] for r in new} == {"unattributed", "overcount"}
    for r in new:
        assert "mobLevel" not in r and "loadout" not in r


# ── D8: schema version ───────────────────────────────────────────────────────
def test_schema_version_rises_to_114():
    assert SCHEMA_VERSION >= 114
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
