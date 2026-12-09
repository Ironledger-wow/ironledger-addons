"""Host-side specs for ADR 0331 D1 ("every capture runs through one guard, and a caught
error goes to the client's error handler") and D2 ("an accessor is checked where the
capture that needs it begins").

RED phase (red-phase agent, ADR 0089/0139): the feature does not exist yet. These drive
the **real, unmodified** addon (`addons/Ironledger_Capture/Ironledger_Capture.lua`) through
the mock WoW client (`tests/wow_addon_harness.py`) and assert on the emitted
`Ironledger_CaptureDB` plus the new error/print spies (`Addon.error_handler_calls()`,
`Addon.print_calls()`).

Today `frame:SetScript("OnEvent", function(_, event, ...) local h = handlers[event]; if h
then h(...) end end)` calls each handler with NO `xpcall`/`pcall` at all (Ironledger_Capture.lua
~3654), and multi-step handlers (`SKILL_LINES_CHANGED = function() captureSkills();
diffSkillRanks() end`) likewise call each step bare. So every [RED] test below that injects a
fault into an accessor a capture calls unconditionally reds because the Lua error PROPAGATES
uncaught, out through `FIRE`/`login()`/`fire()` and into a `lupa.LuaError` (or equivalent)
raised straight into the Python test — never a harness slip: it is precisely "the error
propagates" that the Proof section calls out as a valid right-reason red for this ADR.

The [GUARD] test (error handler present -> no print fallback) already passes today, for the
SAME reason inverted: today's addon reports geterrorhandler-less errors to nobody (there is no
guard to print through in the first place, and nothing to print unless geterrorhandler is
absent) — no print call happens on the happy path either, so the "no double report" property
holds vacuously today and must keep holding once the guard exists.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon


# ── D1: the whole-handler-unwinds-on-first-error production bug (issue #42) ───────────────
def test_login_sweep_survives_skill_capture_error():
    """D1: the PLAYER_LOGIN handler's later capture steps (gear, money, completed quests)
    still write even though captureSkills() — the FIRST call in the handler — raises. This is
    the addon's own motivating production bug (issue #42), reproduced host-side."""
    a = load_addon()
    a.set_completed_quests(11, 22)
    a.break_accessor("C_SkillInfo.GetNumSkillLines", "boom-skills")

    a.login()  # must return normally — today this raises, unwinding the whole handler

    assert isinstance(a.char().get("gear"), dict) and "ts" in a.char()["gear"]
    money = a.char().get("money")
    assert isinstance(money, dict) and money
    assert a.char().get("quests", {}).get("completed", {}).get("ids") == {11: True, 22: True}
    # the broken facet legitimately never wrote — not a false pass
    assert a.char().get("skills") is None


# ── D1: the guard's core promise — original message, exactly once ─────────────────────────
def test_error_reaches_error_handler_exactly_once_with_original_message():
    """D1: a caught error is handed to geterrorhandler()'s handler with the ORIGINAL message,
    exactly once per failing capture call."""
    a = load_addon()
    a.lua.execute('C_SkillInfo.GetNumSkillLines = function() error("skill accessor exploded", 0) end')

    a.fire("SKILL_LINES_CHANGED")

    calls = a.error_handler_calls()
    assert "skill accessor exploded" in calls
    assert all(c == "skill accessor exploded" for c in calls)


# ── D1: fallback when geterrorhandler doesn't exist ────────────────────────────────────────
def test_geterrorhandler_absent_falls_back_to_print_and_still_isolates():
    """D1: 'Where geterrorhandler does not exist the message is printed to chat instead; it
    is never dropped.' A client that lacks the accessor entirely is exactly an L2
    absent-API boundary."""
    a = load_addon()
    a.set_error_handler("absent")
    a.set_completed_quests(11, 22)   # something for the later capture step to write (ADR 0096's empty-set guard writes nothing otherwise)
    a.break_accessor("C_SkillInfo.GetNumSkillLines", "GetNumSkillLines fault-injected")

    a.login()

    assert a.error_handler_calls() == []
    assert any("GetNumSkillLines fault-injected" in c for c in a.print_calls())
    # isolation still holds under the fallback path
    assert set(a.quests_completed()["ids"]) == {11, 22}


def test_geterrorhandler_returns_nil_falls_back_to_print_and_still_isolates():
    """Orchestrator ruling (ADR 0331 red plan): `geterrorhandler()` existing but ANSWERING
    nil (no handler) is treated exactly like the accessor being absent outright — same
    print-fallback, same isolation guarantee. Same assertions as the absent case, mode
    'returns_nil'."""
    a = load_addon()
    a.set_error_handler("returns_nil")
    a.set_completed_quests(11, 22)   # something for the later capture step to write (ADR 0096's empty-set guard writes nothing otherwise)
    a.break_accessor("C_SkillInfo.GetNumSkillLines", "GetNumSkillLines fault-injected")

    a.login()

    assert a.error_handler_calls() == []
    assert any("GetNumSkillLines fault-injected" in c for c in a.print_calls())
    assert set(a.quests_completed()["ids"]) == {11, 22}


# ── [GUARD] positive control: a real handler never ALSO triggers print ────────────────────
def test_geterrorhandler_present_never_triggers_print_fallback():
    """RETAGGED [RED] (plan tagged this [GUARD], with the instruction to retag if it cannot
    pass today because the error propagates — it cannot: there is no guard at all yet, so the
    injected error raises straight out of `fire()` before either assertion is reached; once
    the D1 guard exists this becomes the positive control it was designed as. Positive
    control for the two tests above: when geterrorhandler DOES exist, the guard must not ALSO
    print (no double-reporting) — proves the print fallback is CONDITIONAL on geterrorhandler's
    absence, not an always-on belt-and-suspenders that would double-report every real error."""
    a = load_addon()
    a.lua.execute('C_SkillInfo.GetNumSkillLines = function() error("reported once", 0) end')

    a.fire("SKILL_LINES_CHANGED")

    assert a.print_calls() == []
    calls = a.error_handler_calls()
    assert calls and all(c == "reported once" for c in calls)


# ── D1 robustness: a broken error handler must not crash the addon either ─────────────────
def test_error_inside_the_error_handler_itself_does_not_crash_the_addon():
    """D1 robustness: even a geterrorhandler whose OWN returned handler raises must not
    propagate out of the guard, and later independent guarded steps must still run."""
    a = load_addon()
    a.set_error_handler("raises")
    a.lua.execute('C_SkillInfo.GetNumSkillLines = function() error("original failure", 0) end')

    a.login()  # must return normally even though BOTH the capture and its handler raised

    assert a.char().get("gear") is not None  # a LATER independent guarded step still ran


# ── D1: "the unit of failure is one capture, never one handler" ───────────────────────────
def test_two_step_handler_each_step_reported_independently():
    """D1: 'a handler that performs more than one capture step calls each step through
    it' — SKILL_LINES_CHANGED's two-line body (captureSkills(); diffSkillRanks()) must guard
    EACH call separately, not the handler as one unit."""
    a = load_addon()
    a.lua.execute('C_SkillInfo.GetNumSkillLines = function() error("shared accessor breaks both steps", 0) end')

    a.fire("SKILL_LINES_CHANGED")

    calls = a.error_handler_calls()
    assert len(calls) == 2  # one xpcall per step, not one for the whole handler
    assert all(c == "shared accessor breaks both steps" for c in calls)


# ── D1 idempotency: a repeated failure reports once per call, never swallowed/compounded ──
def test_repeated_failing_capture_reports_once_per_call_not_cumulative():
    """D1 idempotency: firing the SAME failing capture twice reports the error twice (once
    per call), never zero (swallowed) and never a growing/compounding count beyond
    one-per-fire."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=10, max_rank=50)  # a staged line so the walk actually calls GetSkillLineInfo
    a.lua.execute('C_SkillInfo.GetSkillLineInfo = function() error("always broken", 0) end')

    a.fire("SKILL_LINES_CHANGED")
    a.set_time(2000)
    a.fire("SKILL_LINES_CHANGED")

    calls = a.error_handler_calls()
    assert len(calls) == 4  # 2 fires x 2 guarded steps each (captureSkills + diffSkillRanks)
    assert all(c == "always broken" for c in calls)


# ── D1 cross-event ordering: a guarded failure must not corrupt LATER dispatch ────────────
def test_dispatcher_survives_error_and_later_different_event_still_dispatches():
    """D1 cross-event ordering: an error guarded during one event's dispatch must not
    corrupt the frame's OnEvent for a LATER, unrelated event in the same session."""
    a = load_addon()
    a.lua.execute('C_SkillInfo.GetNumSkillLines = function() error("boom", 0) end')

    a.fire("SKILL_LINES_CHANGED")  # errors internally, guarded, no exception to Python
    a.set_time(5000)
    a.equipment_changed()  # PLAYER_EQUIPMENT_CHANGED -> captureGear(), unrelated accessor

    assert a.char()["gear"]["ts"] == 5000  # captureGear() ran fresh on the SECOND event


# ── D1+D2 composed: a later failing refresh must not clobber the prior snapshot ───────────
def test_capture_error_leaves_prior_snapshot_intact():
    """D1+D2 composed: a capture that fails on a LATER refresh must not clobber the facet's
    PRIOR successful snapshot — restore/recover semantics across two logins."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=150, category_id=11)
    a.login()
    assert a.char()["skills"] == {"Mining": {"rank": 74, "max": 150, "id": 186, "category": 11}}

    a.lua.execute('C_SkillInfo.GetNumSkillLines = function() error("second read fails", 0) end')
    a.set_time(2000)
    a.fire("SKILL_LINES_CHANGED")

    assert a.char()["skills"] == {"Mining": {"rank": 74, "max": 150, "id": 186, "category": 11}}  # unchanged


# ── D2: absent-accessor guard, both skill APIs missing ─────────────────────────────────────
def test_snapshot_skills_api_absent_writes_neither_facet_key_at_all():
    """D2: absent-accessor guard at capture start, for a FRESH character (no prior snapshot
    to preserve). Key absent, NOT {} — {} is reserved for 'the API ran and found zero
    matching lines', per the existing sibling-facet convention."""
    a = load_addon(absent_api=("C_SkillInfo",))

    a.login()

    assert a.char().get("skills") is None
    assert a.weapon_skills() is None


def test_snapshot_skills_api_absent_preserves_a_prior_snapshot():
    """D2: absent-accessor guard preserves a REAL prior snapshot (the bank-capture
    precedent, generalized) — a client that stops exposing the API mid-session must not
    blank data it already had."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=150, category_id=11)
    a.login()
    assert a.char()["skills"] == {"Mining": {"rank": 74, "max": 150, "id": 186, "category": 11}}

    # Simulate the same character losing the skill API mid-session.
    a.g.C_SkillInfo = None
    a.set_time(2000)
    a.fire("SKILL_LINES_CHANGED")

    assert a.char().get("skills") == {"Mining": {"rank": 74, "max": 150, "id": 186, "category": 11}}
