"""ADR 0579: a kill's rested share is read from the rested pool (Ironledger_Capture `xp_gains`).

The Forever client never prints the `(+N exp Rested bonus)` suffix; the share is half the
pool's fall (`GetXPExhaustion()`) across the kill, settled at the next `PLAYER_XP_UPDATE` for
the player and stamped `restedRule = 1`. Numbers come from the measured run in
`tests/client_profiles/measurements/wowf_1.60.1.71139_xp_probe.json` (pool 450 -> 330 -> 170 ->
50 -> nil for kills of 120/160/120/67 against an unrested 60/80/60/42).

Tags: [RED] fails now because the feature is missing; [GUARD] passes now and must stay green.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

from pathlib import Path

from tests.suite_defaults import REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

ADDON_DIR = REPO_ROOT / "addons" / "Ironledger_Capture"


def _rows(a, realm=REALM, name="Bob"):
    raw = a.char(realm, name).get("xp_gains")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def _kills(a):
    return [r for r in _rows(a) if r.get("source") == "kill"]


def _kill(a, mob, amount):
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", f"{mob} dies, you gain {amount} experience.")


def _unnamed(a, amount, suffix=""):
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", f"You gain {amount} experience.{suffix}")


def _settle(a, after, unit="player"):
    a.set_rested(after)
    a.fire("PLAYER_XP_UPDATE", unit)


def _share(r):
    return (r["restedBonus"], r.get("restedRule"))


# ── named kills settle from the pool ─────────────────────────────────────────
def test_named_fully_rested_takes_half():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Scorpid Worker", 120)
    _settle(a, 330)
    rows = _kills(a)
    assert len(rows) == 1
    assert (rows[0]["amount"], rows[0]["restedBonus"], rows[0]["restedRule"]) == (120, 60, 1)


def test_named_row_exists_synchronously_then_settles_in_place():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Scorpid Worker", 120)
    before = _kills(a)
    assert len(before) == 1
    assert before[0]["restedBonus"] == 0 and "restedRule" not in before[0]
    _settle(a, 330)
    after = _kills(a)
    assert len(after) == 1
    assert _share(after[0]) == (60, 1)


def test_unrested_kill_settled_with_zero_share_and_rule():  # [RED]
    a = load_addon()
    a.set_rested(None)
    _kill(a, "Scorpid Worker", 60)
    _settle(a, None)
    assert _share(_kills(a)[0]) == (0, 1)


def test_emptying_kill_takes_only_what_the_pool_had():  # [RED]
    a = load_addon()
    a.set_rested(50)
    _kill(a, "Scorpid Worker", 67)
    _settle(a, None)
    assert _share(_kills(a)[0]) == (25, 1)


def test_odd_pool_rounds_the_share_down():  # [RED]
    a = load_addon()
    a.set_rested(51)
    _kill(a, "Scorpid Worker", 100)
    _settle(a, None)
    assert _share(_kills(a)[0]) == (25, 1)


def test_rested_suffix_is_not_read():  # [RED]
    a = load_addon()
    a.set_rested(None)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Kobold Vermin dies, you gain 90 experience. (+45 exp Rested bonus)")
    _settle(a, None)
    assert _share(_kills(a)[0]) == (0, 1)


def test_group_bonus_kept_beside_pool_share():  # [RED]
    a = load_addon()
    a.set_rested(450)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Defias Captive dies, you gain 142 experience. (+71 exp Rested bonus, +21 group bonus)")
    _settle(a, 379)
    r = _kills(a)[0]
    assert (r["restedBonus"], r["restedRule"], r["groupBonus"]) == (35, 1, 21)


# ── several pending grants ───────────────────────────────────────────────────
def test_two_pending_split_in_arrival_order():  # [RED]
    a = load_addon()
    a.set_rested(1000)
    _kill(a, "Boar", 100)
    _kill(a, "Wolf", 300)
    _settle(a, 700)
    assert [_share(r) for r in _kills(a)] == [(50, 1), (100, 1)]


def test_each_kill_reads_its_own_before():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 300)
    _settle(a, 350)
    _kill(a, "Wolf", 300)
    _settle(a, 250)
    assert [_share(r) for r in _kills(a)] == [(50, 1), (50, 1)]


def test_fall_larger_than_amount_is_capped_at_the_amount():  # [RED]
    a = load_addon()
    a.set_rested(1000)
    _kill(a, "Boar", 40)
    _settle(a, 800)
    assert _share(_kills(a)[0]) == (20, 1)


def test_pool_rising_floors_the_fall_at_zero():  # [RED]
    a = load_addon()
    a.set_rested(100)
    _kill(a, "Boar", 60)
    _settle(a, 150)
    assert _share(_kills(a)[0]) == (0, 1)


def test_zero_amount_kill_takes_nothing():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 0)
    _settle(a, 440)
    assert _share(_kills(a)[0]) == (0, 1)


def test_second_update_does_not_apply_twice():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    _settle(a, 350)
    _settle(a, 250)
    rows = _kills(a)
    assert len(rows) == 1 and _share(rows[0]) == (50, 1)


def test_settled_row_unchanged_by_the_next_kill():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    _settle(a, 350)
    _kill(a, "Wolf", 150)
    _settle(a, 200)
    assert [_share(r) for r in _kills(a)] == [(50, 1), (75, 1)]


# ── what does not settle ─────────────────────────────────────────────────────
def test_other_unit_update_does_not_settle():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    _settle(a, 350, unit="party1")
    a.fire("PLAYER_XP_UPDATE")
    r = _kills(a)[0]
    assert r["restedBonus"] == 0 and "restedRule" not in r
    _settle(a, 350)   # the real update still settles it afterwards
    assert _share(_kills(a)[0]) == (50, 1)


def test_update_exhaustion_never_settles_and_adds_no_row():  # [GUARD]
    a = load_addon()
    a.set_rested(450)
    a.set_rested(100)
    a.fire("UPDATE_EXHAUSTION")
    assert _rows(a) == []
    _kill(a, "Boar", 100)
    a.set_rested(0)
    a.fire("UPDATE_EXHAUSTION")
    r = _kills(a)[0]
    assert r["restedBonus"] == 0 and "restedRule" not in r


def test_exploration_is_never_pending_and_takes_no_fall():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    a.fire("CHAT_MSG_SYSTEM", "Discovered Northshire Abbey: 35 experience gained")
    _settle(a, 350)
    rows = _rows(a)
    kill = [r for r in rows if r["source"] == "kill"][0]
    expl = [r for r in rows if r["source"] == "exploration"][0]
    assert _share(kill) == (50, 1)
    assert expl["restedBonus"] == 0 and "restedRule" not in expl


# ── unnamed grants (0281) ────────────────────────────────────────────────────
def test_unnamed_settled_before_flush_appends_settled_row():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _unnamed(a, 120)
    _settle(a, 330)
    assert _kills(a) == []
    a.flush_timers()
    rows = _kills(a)
    assert len(rows) == 1
    assert (rows[0]["amount"], rows[0]["mob"]) == (120, "")
    assert _share(rows[0]) == (60, 1)


def test_unnamed_flushed_before_update_still_settles_in_place():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _unnamed(a, 120)
    a.flush_timers()
    assert _share(_kills(a)[0]) == (0, None)
    _settle(a, 330)
    rows = _kills(a)
    assert len(rows) == 1 and _share(rows[0]) == (60, 1)


def test_unnamed_keeps_group_bonus_beside_pool_share():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _unnamed(a, 142, " (+21 group bonus)")
    _settle(a, 379)
    a.flush_timers()
    r = _kills(a)[0]
    assert (r["restedBonus"], r["restedRule"], r["groupBonus"]) == (35, 1, 21)


def test_quest_suppressed_before_update_takes_nothing_from_the_next_kill():  # [RED]
    a = load_addon()
    a.set_rested(450)
    _unnamed(a, 100)
    a.quest_turned_in(999, 100, 0)
    _kill(a, "Boar", 50)
    _settle(a, 400)
    a.flush_timers()
    rows = _kills(a)
    assert len(rows) == 1 and rows[0]["mob"] == "Boar"
    assert _share(rows[0]) == (25, 1)


def test_quest_suppressed_after_settle_leaves_no_row():  # [GUARD]
    a = load_addon()
    a.set_rested(450)
    _unnamed(a, 100)
    _settle(a, 350)
    a.quest_turned_in(999, 100, 0)
    a.flush_timers()
    assert _kills(a) == []


# ── logout and reload ────────────────────────────────────────────────────────
def test_pending_named_at_logout_keeps_row_without_rule():  # [GUARD]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    a.set_rested(350)
    a.logout()
    rows = _kills(a)
    assert len(rows) == 1
    assert rows[0]["restedBonus"] == 0 and "restedRule" not in rows[0]


def test_pending_unnamed_at_logout_is_flushed_without_rule():  # [GUARD]
    a = load_addon()
    a.set_rested(450)
    _unnamed(a, 100)
    a.set_rested(350)
    a.logout()
    rows = _kills(a)
    assert len(rows) == 1
    assert rows[0]["restedBonus"] == 0 and "restedRule" not in rows[0]


def test_pending_state_does_not_survive_a_reload():  # [GUARD]
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    b = load_addon(saved_vars=a.saved_vars())
    b.set_rested(350)
    b.fire("PLAYER_XP_UPDATE", "player")
    rows = _kills(b)
    assert len(rows) == 1
    assert rows[0]["restedBonus"] == 0 and "restedRule" not in rows[0]


# ── the 0444 bar ledger is unaffected ────────────────────────────────────────
def test_bar_ledger_books_no_extra_rows_from_settling():  # [RED]
    a = load_addon()
    a.set_time(1000)
    a.set_level(10)
    a.set_xp(500, 1000)
    a.set_rested(100)
    a.login()
    _kill(a, "Boar", 45)
    a.set_xp(545, 1000)
    _settle(a, 55)
    a.flush_timers()
    a.advance(1.1)
    rows = _rows(a)
    assert [r["source"] for r in rows] == ["kill"]
    assert _share(rows[0]) == (22, 1)


# ── the measured run, end to end ─────────────────────────────────────────────
def test_measured_yerking_run_each_kill_settles_on_its_own_update():  # [RED]
    a = load_addon()
    a.set_rested(450)
    for mob, amt, after in [("Scorpid Worker", 120, 330), ("Scorpid Worker", 160, 170),
                            ("Scorpid Worker", 120, 50), ("Scorpid Worker", 67, None),
                            ("Scorpid Worker", 42, None)]:
        _kill(a, mob, amt)
        _settle(a, after)
    _kill(a, "Scorpid Worker", 42)           # the ding: chat, level-up, two updates in one frame
    a.level_up(8)
    a.set_rested(None)
    a.fire("PLAYER_XP_UPDATE", "player")
    a.fire("PLAYER_XP_UPDATE", "player")
    rows = _kills(a)
    assert [r["amount"] for r in rows] == [120, 160, 120, 67, 42, 42]
    assert [_share(r) for r in rows] == [(60, 1), (80, 1), (60, 1), (25, 1), (0, 1), (0, 1)]


# ── probe removal and version ────────────────────────────────────────────────
def test_probe_module_is_removed():  # [RED]
    assert "XpProbe" not in (ADDON_DIR / "Ironledger_Capture.toc").read_text()
    assert not (ADDON_DIR / "XpProbe.lua").exists()
    a = load_addon()
    a.set_rested(450)
    _kill(a, "Boar", 100)
    _settle(a, 350)
    assert "xp" not in (a.db().get("probes") or {})


def test_schema_version_is_at_least_126():  # [RED]
    assert SCHEMA_VERSION >= 126
