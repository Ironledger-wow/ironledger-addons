"""Host-side RED specs for ADR 0350 -- the active quest log is walked through the API the
client has (the `C_QuestLog` namespace).

These drive the REAL, unmodified Ironledger_Capture addon through the mock WoW client
(`wow_addon_harness`) and assert on the emitted `["questlog"]` section, whose shape is
UNCHANGED by 0350: `{captured, ts, quests={[id]={title, level, zone, frequency, complete,
failed, objectives[]}}}`.

Harness model (ADR 0350 D5): the booted client profile decides which accessors exist;
`forever` defines the four `C_QuestLog` names (+ GetQuestObjectives).

Specs that passed at authoring time are GUARDs and are named so in their docstrings.

Note on settle helpers: `settle()` = login at a given mock time + flush the debounce
timer; `retrigger()` = a QUEST_LOG_UPDATE at a later mock time + flush.
"""
from __future__ import annotations

import sqlite3

import pytest

from ironledger.store.paths import SCHEMA_PATH
from tests.suite_defaults import GAME
from tests.wow_addon_harness import load_addon

FOREVER = "forever"
BOTH = [FOREVER]

NS_NAMES = ["C_QuestLog.GetNumQuestLogEntries", "C_QuestLog.GetInfo",
            "C_QuestLog.IsComplete", "C_QuestLog.IsFailed"]
NS_ARM_FIVE = NS_NAMES + ["C_QuestLog.GetQuestObjectives"]


# ── helpers ─────────────────────────────────────────────────────────────────────
def snap(a):
    """The `questlog()` section; fails (right reason: feature missing) when never written."""
    s = a.questlog()
    assert s is not None, "no ['questlog'] section was written (capture arm missing)"
    return s


def settle(a, t=1000):
    """Login at mock time `t`, settle the debounce, return the section (asserting written)."""
    a.set_time(t)
    a.login()
    a.flush_timers()
    return snap(a)


def retrigger(a, t):
    """A later QUEST_LOG_UPDATE at mock time `t`, settled. Returns the raw `questlog()`."""
    a.set_time(t)
    a.quest_log_update()
    a.flush_timers()
    return a.questlog()


def ids(section):
    return set(section["quests"])


def Q(qid, title=None, **kw):
    d = {"id": qid, "title": title if title is not None else f"Quest {qid}"}
    d.update(kw)
    return d


def H(title, **kw):
    d = {"header": title}
    d.update(kw)
    return d


def OBJ(text, typ, fulfilled, required, finished):
    return {"text": text, "type": typ, "fulfilled": fulfilled,
            "required": required, "finished": finished}


def OBJ_OUT(text, typ, fulfilled, required, finished):
    """The stored objective: exactly these five keys."""
    return {"text": text, "type": typ, "fulfilled": fulfilled,
            "required": required, "finished": finished}


def EXP(title, level=10, zone=None, freq="default", complete=False, failed=False, objs=()):
    d = {"title": title, "level": level, "frequency": freq, "complete": complete,
         "failed": failed, "objectives": list(objs)}
    if zone is not None:
        d["zone"] = zone
    if freq is None:
        del d["frequency"]
    return d


def booted(client=FOREVER):
    return load_addon(client=client)


# The measured Forever facet-pass log (forever_beta_1.60.1.69913_facet_pass.json, questlog).
MEASURED_LOG = [
    H("Zephras Isle", collapsed=True),
    Q(92550, "Havoc in the Highlands", level=8, objectives=[
        {**OBJ("5/6 Al'Aketh Stormcaller slain", "monster", 5, 6, False), "objective_type": 0},
        {**OBJ("0/1 Al'Aketh Scout slain", "monster", 0, 1, False), "objective_type": 0},
        {**OBJ("0/1 Al'Aketh Elder slain", "monster", 0, 1, False), "objective_type": 0},
    ], collapsed=True),
    Q(92551, "Stolen Supplies", level=8, objectives=[
        {**OBJ("2/10 Stolen Shen'dar Supplies", "item", 2, 10, False), "objective_type": 1},
    ], collapsed=True),
    H("Camping", collapsed=True),
    Q(97968, "Camping 101: Herbalism", level=6, complete=True, objectives=[
        {**OBJ("Raise your herbalism skill to 20", "object", 1, 1, True), "objective_type": 3},
    ], collapsed=True),
]


# ═══ A. Arm selection / profiles ═════════════════════════════════════════════════
@pytest.mark.parametrize("client,present", [(FOREVER, NS_NAMES)])
def test_profile_surfaces_match_measurement(client, present):
    """GUARD (passes once the harness is wired): the measured profile defines its client's
    quest-log accessors, and GetQuestObjectives."""
    a = booted(client)
    for n in present:
        assert a.api_exists(n), n
    assert a.api_exists("C_QuestLog.GetQuestObjectives")


def test_forever_captures_measured_log():
    """The namespace arm over the measured five-entry log: headers carry zones across
    collapsed sections, objectives keep exactly five keys (no objectiveType)."""
    a = booted(FOREVER)
    a.set_quest_log(MEASURED_LOG)
    s = settle(a, 1000)
    assert s["captured"] is True
    assert s["ts"] == 1000
    assert s["quests"] == {
        92550: EXP("Havoc in the Highlands", 8, "Zephras Isle", objs=[
            OBJ_OUT("5/6 Al'Aketh Stormcaller slain", "monster", 5, 6, False),
            OBJ_OUT("0/1 Al'Aketh Scout slain", "monster", 0, 1, False),
            OBJ_OUT("0/1 Al'Aketh Elder slain", "monster", 0, 1, False)]),
        92551: EXP("Stolen Supplies", 8, "Zephras Isle", objs=[
            OBJ_OUT("2/10 Stolen Shen'dar Supplies", "item", 2, 10, False)]),
        97968: EXP("Camping 101: Herbalism", 6, "Camping", complete=True, objs=[
            OBJ_OUT("Raise your herbalism skill to 20", "object", 1, 1, True)]),
    }


@pytest.mark.parametrize("dropped", NS_ARM_FIVE)
def test_partial_namespace_on_forever_writes_nothing(dropped):
    """Dropping any one of the five namespace-arm names leaves the prior snapshot intact."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    first = settle(a, 1000)
    assert ids(first) == {1}
    a.drop_api(dropped)
    a.set_quest_log([Q(1), Q(2)])
    a.set_time(2000)
    a.quest_accepted(2)
    a.flush_timers()
    assert a.questlog() == first


@pytest.mark.parametrize("client,present", [(FOREVER, NS_NAMES)])
def test_absent_surface_writes_nothing_and_recovers(client, present):
    """With the whole quest-log surface absent nothing is written and the prior snapshot is
    intact; restoring brings back only the booted profile's names and the capture resumes."""
    a = booted(client)
    a.set_quest_log([Q(1)])
    first = settle(a, 1000)
    a.set_questlog_api_absent(True)
    a.set_quest_log([Q(1), Q(2)])
    assert retrigger(a, 2000) == first
    a.set_questlog_api_absent(False)
    for n in present:
        assert a.api_exists(n), n
    again = retrigger(a, 3000)
    assert again is not None and ids(again) == {1, 2} and again["ts"] == 3000


def test_arm_reevaluated_at_each_capture():
    """The arm is picked per capture, never memoized: after a good capture, losing
    C_QuestLog.GetInfo makes the next trigger a no-write."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    first = settle(a, 1000)
    a.drop_api("C_QuestLog.GetInfo")
    a.set_time(2000)
    a.quest_accepted(1)
    a.flush_timers()
    assert a.questlog() == first


# ═══ B. Headers / zone ═══════════════════════════════════════════════════════════
def test_header_rows_never_stored():
    a = booted(FOREVER)
    a.set_quest_log([H("Zephras Isle"), Q(1), H("Camping"), Q(2)])
    assert 0 not in settle(a)["quests"]


@pytest.mark.parametrize("client", BOTH)
def test_zone_carries_across_collapsed_sections(client):
    a = booted(client)
    a.set_quest_log([H("A", collapsed=True), Q(1), Q(2), H("Camping", collapsed=True), Q(3),
                     H("Duskwood", collapsed=True), Q(4)])
    q = settle(a)["quests"]
    assert [q[i].get("zone") for i in (1, 2, 3, 4)] == ["A", "A", "Camping", "Duskwood"]


def test_zone_survives_unreadable_and_filtered_rows():
    a = booted(FOREVER)
    a.clear_quest_log()
    a.add_quest_header("A")
    a.add_quest(1)
    a.add_unreadable_quest_slot()
    a.add_quest(2, hidden=True)
    a.add_quest(3)
    a.add_quest_header("B")
    a.add_quest(4)
    q = settle(a)["quests"]
    assert set(q) == {1, 3, 4}
    assert (q[1]["zone"], q[3]["zone"], q[4]["zone"]) == ("A", "A", "B")


@pytest.mark.parametrize("client", BOTH)
def test_quest_before_any_header_has_no_zone(client):
    a = booted(client)
    a.set_quest_log([Q(1), H("A"), Q(2)])
    q = settle(a)["quests"]
    assert "zone" not in q[1]
    assert q[2]["zone"] == "A"


def test_consecutive_headers_last_wins():
    a = booted(FOREVER)
    a.set_quest_log([H("A"), H("B"), Q(1)])
    assert settle(a)["quests"][1]["zone"] == "B"


def test_header_only_log_is_captured_empty():
    a = booted(FOREVER)
    a.set_quest_log([H("A"), H("B")])
    s = settle(a)
    assert s["captured"] is True and s["quests"] == {}


def test_header_with_nonzero_questid_is_still_a_header():
    """R1: a header is recognised by isHeader, never by questID == 0."""
    a = booted(FOREVER)
    a.set_quest_log([H("A", info_overrides={"questID": 555}), Q(1)])
    q = settle(a)["quests"]
    assert set(q) == {1}
    assert q[1]["zone"] == "A"


def test_header_with_filter_flags_still_sets_zone():
    """R1: headers are exempt from D3's filter."""
    a = booted(FOREVER)
    a.set_quest_log([H("A", info_overrides={"isTask": True, "isHidden": True,
                                            "isBounty": True}), Q(1)])
    q = settle(a)["quests"]
    assert set(q) == {1}
    assert q[1]["zone"] == "A"


def test_header_with_nil_title_sets_zone_nil():
    """R2: a header with no title resets the zone to nil."""
    a = booted(FOREVER)
    a.set_quest_log([H("A"), Q(1), H(None), Q(2)])
    q = settle(a)["quests"]
    assert q[1]["zone"] == "A"
    assert "zone" not in q[2]


@pytest.mark.parametrize("client", BOTH)
def test_zone_moves_when_log_restructures(client):
    a = booted(client)
    a.set_quest_log([H("A"), Q(1), H("B"), Q(2)])
    q = settle(a, 1000)["quests"]
    assert (q[1]["zone"], q[2]["zone"]) == ("A", "B")
    a.set_quest_log([H("C"), Q(1), H("A"), Q(2)])
    q = retrigger(a, 2000)["quests"]
    assert (q[1]["zone"], q[2]["zone"]) == ("C", "A")


@pytest.mark.parametrize("client", BOTH)
def test_capture_never_expands_or_collapses_headers(client):
    a = booted(client)
    a.set_quest_log([H("A", collapsed=True), Q(1, collapsed=True), H("B", collapsed=True), Q(2)])
    settle(a)
    assert snap(a) is not None
    assert a.quest_header_toggle_calls() == 0


# ═══ C. Quest id (R3) ════════════════════════════════════════════════════════════
@pytest.mark.parametrize("bad", [0, None, -5])
def test_nonheader_questid_zero_nil_negative_skipped(bad):
    a = booted(FOREVER)
    a.set_quest_log([Q(999, info_overrides={"questID": bad}), Q(100)])
    assert ids(settle(a)) == {100}


@pytest.mark.parametrize("bad", ["123", True])
def test_nonheader_questid_string_or_boolean_skipped(bad):
    a = booted(FOREVER)
    a.set_quest_log([Q(999, info_overrides={"questID": bad}), Q(100)])
    assert ids(settle(a)) == {100}


def test_duplicate_questid_last_row_wins():
    a = booted(FOREVER)
    a.set_quest_log([H("A"), Q(100, "First", level=5), H("B"), Q(100, "Second", level=7)])
    q = settle(a)["quests"]
    assert set(q) == {100}
    assert (q[100]["title"], q[100]["level"], q[100]["zone"]) == ("Second", 7, "B")


# ═══ D. Filtering (D3) ═══════════════════════════════════════════════════════════
def test_task_row_not_captured():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, task=True), Q(2)])
    assert ids(settle(a)) == {2}


def test_hidden_row_not_captured():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, hidden=True), Q(2)])
    assert ids(settle(a)) == {2}


def test_hidden_or_task_with_complete_still_dropped():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, hidden=True, complete=True), Q(2, task=True, complete=True), Q(3)])
    assert ids(settle(a)) == {3}


def test_incomplete_bounty_dropped():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, bounty=True), Q(2)])
    assert ids(settle(a)) == {2}


def test_complete_bounty_captured_complete():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, bounty=True, complete=True), Q(2)])
    q = settle(a)["quests"]
    assert set(q) == {1, 2}
    assert q[1]["complete"] is True


def test_bounty_task_complete_dropped():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, bounty=True, task=True, complete=True), Q(2)])
    assert ids(settle(a)) == {2}


def test_bounty_filter_uses_the_iscomplete_read():
    """The bounty clause uses the SAME IsComplete read D2 stores, not the staged flag."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1, bounty=True, complete=False), Q(2, bounty=True, complete=True)])
    a.set_quest_status_raw(1, complete=True)
    a.set_quest_status_raw(2, complete=False)
    q = settle(a)["quests"]
    assert set(q) == {1}
    assert q[1]["complete"] is True


def test_bounty_with_iscomplete_error_dropped_rest_intact():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, bounty=True, complete=True), Q(2, complete=True, level=9)])
    a.set_quest_status_error(1, "IsComplete")
    q = settle(a)["quests"]
    assert set(q) == {2}
    assert q[2]["complete"] is True and q[2]["level"] == 9


def test_absent_filter_flags_are_captured():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, info_overrides={"isTask": None, "isHidden": None,
                                          "isBounty": None})])
    assert ids(settle(a)) == {1}


def test_collapsed_quest_row_is_captured():
    a = booted(FOREVER)
    a.set_quest_log([H("A", collapsed=True), Q(1, collapsed=True)])
    assert ids(settle(a)) == {1}


def test_bounty_row_appears_only_once_complete():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, bounty=True, complete=False), Q(2)])
    assert ids(settle(a, 1000)) == {2}
    a.set_quest_log([Q(1, bounty=True, complete=True), Q(2)])
    s = retrigger(a, 2000)
    assert ids(s) == {1, 2} and s["quests"][1]["complete"] is True
    a.set_quest_log([Q(1, bounty=True, complete=False), Q(2)])
    assert ids(retrigger(a, 3000)) == {2}


def test_task_and_hidden_flip_sequence():
    a = booted(FOREVER)
    a.set_quest_log([Q(2001, task=True), Q(2002, hidden=True), Q(2003)])
    assert ids(settle(a, 1000)) == {2003}
    a.set_quest_log([Q(2001), Q(2002, hidden=True), Q(2003)])
    assert ids(retrigger(a, 2000)) == {2001, 2003}
    a.set_quest_log([Q(2001), Q(2002), Q(2003)])
    assert ids(retrigger(a, 3000)) == {2001, 2002, 2003}


# ═══ E. Frequency ════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("staged,expected", [
    ("default", "default"), ("daily", "daily"), ("weekly", "weekly"),
    ("resetbyscheduler", "resetbyscheduler"),
    (0, "default"), (1, "daily"), (2, "weekly"), (3, "resetbyscheduler"),
])
def test_namespace_frequency_mapping(staged, expected):
    a = booted(FOREVER)
    a.set_quest_log([Q(1, frequency=staged)])
    assert settle(a)["quests"][1]["frequency"] == expected


@pytest.mark.parametrize("raw", [4, -1, 99, 0.5, "0", None])
def test_namespace_unlisted_frequency_is_nil(raw):
    """R6: outside the arm's table (including non-integer / string / absent) stores nil."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1, info_overrides={"frequency": raw})])
    assert settle(a)["quests"][1].get("frequency") is None


# ═══ F. Complete / failed (D2) ═══════════════════════════════════════════════════
def test_complete_and_failed_flags_independent():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, complete=True), Q(2, failed=True), Q(3, complete=True, failed=True),
                     Q(4)])
    q = settle(a)["quests"]
    assert [(q[i]["complete"], q[i]["failed"]) for i in (1, 2, 3, 4)] == [
        (True, False), (False, True), (True, True), (False, False)]


@pytest.mark.parametrize("val", [1, "yes"])
def test_non_boolean_truthy_status_is_false(val):
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    a.set_quest_status_raw(1, complete=val, failed=val)
    q = settle(a)["quests"][1]
    assert q["complete"] is False and q["failed"] is False


def test_nil_status_returns_are_false():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, complete=True, failed=True)])
    a.set_quest_status_raw(1, complete=None, failed=None)
    q = settle(a)["quests"][1]
    assert q["complete"] is False and q["failed"] is False


def test_iscomplete_error_degrades_only_complete():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, "One", complete=True, failed=True), Q(2, "Two", complete=True)])
    a.set_quest_status_error(1, "IsComplete")
    q = settle(a)["quests"]
    assert q[1]["complete"] is False and q[1]["failed"] is True
    assert q[1]["title"] == "One"
    assert q[2]["complete"] is True


def test_isfailed_error_degrades_only_failed():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, "One", complete=True, failed=True), Q(2, "Two", failed=True)])
    a.set_quest_status_error(1, "IsFailed")
    q = settle(a)["quests"]
    assert q[1]["complete"] is True and q[1]["failed"] is False
    assert q[1]["title"] == "One"
    assert q[2]["failed"] is True


def test_both_status_errors_walk_continues():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, "One", level=4, complete=True, failed=True,
                       objectives=[OBJ("x 1/2", "item", 1, 2, False)]),
                     Q(2, "Two", complete=True)])
    a.set_quest_status_error(1, "IsComplete")
    a.set_quest_status_error(1, "IsFailed")
    q = settle(a)["quests"]
    assert (q[1]["complete"], q[1]["failed"]) == (False, False)
    assert q[1]["title"] == "One" and q[1]["level"] == 4
    assert q[1]["objectives"] == [OBJ_OUT("x 1/2", "item", 1, 2, False)]
    assert q[2]["complete"] is True


def test_status_keyed_by_questid_not_slot():
    a = booted(FOREVER)
    a.set_quest_log([Q(3002, complete=True), Q(3001)])
    a.set_quest_status_raw(3001, failed=True)
    q = settle(a)["quests"]
    assert (q[3002]["complete"], q[3002]["failed"]) == (True, False)
    assert (q[3001]["complete"], q[3001]["failed"]) == (False, True)


@pytest.mark.parametrize("client", BOTH)
def test_complete_failed_flip_sequence(client):
    a = booted(client)
    seen = []
    plan = [dict(), dict(complete=True), dict(failed=True), dict()]
    for i, flags in enumerate(plan):
        a.set_quest_log([Q(1, **flags)])
        s = settle(a, 1000) if i == 0 else retrigger(a, 1000 + 100 * i)
        seen.append((s["quests"][1]["complete"], s["quests"][1]["failed"]))
    assert seen == [(False, False), (True, False), (False, True), (False, False)]


# ═══ G. Objectives ═══════════════════════════════════════════════════════════════
def test_objective_text_verbatim_and_exact_key_set():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, objectives=[
        {**OBJ("5/6 Al'Aketh Stormcaller slain", "monster", 5, 6, False), "objective_type": 0}])])
    objs = settle(a)["quests"][1]["objectives"]
    assert objs == [{"text": "5/6 Al'Aketh Stormcaller slain", "type": "monster",
                     "fulfilled": 5, "required": 6, "finished": False}]
    assert set(objs[0]) == {"text", "type", "fulfilled", "required", "finished"}


def test_multiple_objectives_keep_order():
    a = booted(FOREVER)
    objs = [OBJ("a 0/1", "monster", 0, 1, False), OBJ("b 1/1", "item", 1, 1, True),
            OBJ("c 50%", "progressbar", 50, 100, False)]
    a.set_quest_log([Q(1, objectives=objs)])
    assert settle(a)["quests"][1]["objectives"] == [OBJ_OUT(**{
        "text": o["text"], "typ": o["type"], "fulfilled": o["fulfilled"],
        "required": o["required"], "finished": o["finished"]}) for o in objs]


def test_objectives_error_degrades_that_quest_only():
    a = booted(FOREVER)
    a.set_quest_log([
        Q(1, objectives=[OBJ("a", "item", 1, 2, False)]),
        Q(2, "Two", level=7, objectives=[OBJ("b", "item", 1, 2, False)]),
        Q(3, objectives=[OBJ("c", "item", 1, 2, False)])])
    a.set_quest_objectives_error(2)
    q = settle(a)["quests"]
    assert set(q) == {1, 2, 3}
    assert q[2]["objectives"] == []
    assert (q[2]["title"], q[2]["level"]) == ("Two", 7)
    assert q[1]["objectives"] == [OBJ_OUT("a", "item", 1, 2, False)]
    assert q[3]["objectives"] == [OBJ_OUT("c", "item", 1, 2, False)]


def test_quest_with_no_objectives_is_empty_list():
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    assert settle(a)["quests"][1]["objectives"] == []


def test_nil_objective_fields_coerce():
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    a.add_quest_objective(1)
    assert settle(a)["quests"][1]["objectives"] == [
        {"fulfilled": 0, "required": 0, "finished": False}]


# ═══ H. Boundaries ═══════════════════════════════════════════════════════════════
@pytest.mark.parametrize("client", BOTH)
def test_empty_log_is_captured_empty(client):
    a = booted(client)
    a.set_quest_log([])
    s = settle(a, 1000)
    assert s["captured"] is True and s["quests"] == {} and s["ts"] == 1000


def test_all_rows_filtered_is_captured_empty():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, task=True), Q(2, hidden=True), Q(3, bounty=True)])
    s = settle(a)
    assert s["captured"] is True and s["quests"] == {}


@pytest.mark.parametrize("client", BOTH)
def test_unreadable_slots_leading_mid_trailing_skipped(client):
    a = booted(client)
    a.clear_quest_log()
    a.add_unreadable_quest_slot()
    a.add_quest(1)
    a.add_unreadable_quest_slot()
    a.add_quest(2)
    a.add_unreadable_quest_slot()
    assert ids(settle(a)) == {1, 2}


def test_count_larger_than_log_reads_only_what_exists():
    a = booted(FOREVER)
    a.set_quest_log([Q(1), Q(2)])
    a.set_quest_count_override(10)
    assert ids(settle(a)) == {1, 2}


def test_first_return_bounds_the_walk():
    """R5: only the first return of the count bounds the walk."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1), Q(2), Q(3)])
    a.set_quest_count_override(1)
    assert ids(settle(a)) == {1}


def test_count_zero_captures_empty():
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    a.set_quest_count_override(0)
    s = settle(a)
    assert s["captured"] is True and s["quests"] == {}


def test_count_nil_writes_nothing_prior_intact():
    """R4: a count that is not a number is an unreadable log, not an empty one."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    first = settle(a, 1000)
    a.set_quest_count_override(None, nil_count=True)
    assert retrigger(a, 2000) == first


def test_second_return_is_ignored():
    a = booted(FOREVER)
    a.set_quest_log([H("A"), Q(1), Q(2), Q(3)])
    a.set_quest_count_override(4, 99)
    assert ids(settle(a)) == {1, 2, 3}


def test_getinfo_error_aborts_walk_prior_intact():
    """R4."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1), Q(2), Q(3)])
    first = settle(a, 1000)
    a.set_quest_enum_error(2)
    assert retrigger(a, 2000) == first


def test_count_read_error_aborts_walk_prior_intact():
    """R4."""
    a = booted(FOREVER)
    a.set_quest_log([Q(1), Q(2)])
    first = settle(a, 1000)
    a.set_quest_enum_error(None)
    assert retrigger(a, 2000) == first


def test_thirty_quests_under_five_headers_all_captured():
    a = booted(FOREVER)
    log = []
    expected_zone = {}
    for h in range(5):
        log.append(H(f"Zone {h}"))
        for k in range(6):
            qid = 5000 + h * 10 + k
            log.append(Q(qid))
            expected_zone[qid] = f"Zone {h}"
    a.set_quest_log(log)
    q = settle(a)["quests"]
    assert len(q) == 30
    assert {i: v["zone"] for i, v in q.items()} == expected_zone


def test_nil_level_is_zero_and_nil_title_absent():
    a = booted(FOREVER)
    a.clear_quest_log()
    a.add_quest(1, None, None)
    q = settle(a)["quests"][1]
    assert q["level"] == 0
    assert "title" not in q


@pytest.mark.parametrize("title", ["Ärgernis der Königin: 影の山", "x" * 200])
def test_unicode_and_long_titles_verbatim(title):
    a = booted(FOREVER)
    a.set_quest_log([Q(1, title)])
    assert settle(a)["quests"][1]["title"] == title


def test_prior_snapshot_replaced_wholesale():
    a = booted(FOREVER)
    a.set_quest_log([Q(1, "A", level=5), Q(2, "B")])
    settle(a, 1000)
    a.set_quest_log([Q(1, "A prime", level=6)])
    s = retrigger(a, 2000)
    assert s["ts"] == 2000
    assert s["quests"] == {1: EXP("A prime", 6)}


# ═══ I. Event sequences ══════════════════════════════════════════════════════════
@pytest.mark.parametrize("client", BOTH)
def test_login_then_accepted_then_removed_sequence(client):
    a = booted(client)
    a.set_quest_log([Q(1)])
    assert ids(settle(a, 1000)) == {1}
    a.set_quest_log([Q(1), Q(2)])
    a.set_time(1100)
    a.quest_accepted(2)
    a.flush_timers()
    s = snap(a)
    assert ids(s) == {1, 2} and s["ts"] == 1100
    a.set_quest_log([Q(2)])
    a.set_time(1200)
    a.quest_removed(1)
    a.flush_timers()
    s = snap(a)
    assert ids(s) == {2} and s["ts"] == 1200


@pytest.mark.parametrize("client", BOTH)
def test_abandoned_quest_vanishes_wholesale(client):
    a = booted(client)
    a.set_quest_log([Q(1), Q(2)])
    settle(a, 1000)
    a.set_quest_log([Q(2)])
    a.set_time(1100)
    a.fire("QUEST_REMOVED", 1, False)
    a.flush_timers()
    assert ids(snap(a)) == {2}
    a.set_quest_log([])
    a.set_time(1200)
    a.fire("QUEST_REMOVED", 2, False)
    a.flush_timers()
    s = snap(a)
    assert s["captured"] is True and s["quests"] == {} and s["ts"] == 1200


@pytest.mark.parametrize("client", BOTH)
def test_progress_event_updates_objective_in_place(client):
    a = booted(client)
    a.set_quest_log([Q(1, objectives=[OBJ("Wolves: 3/10", "monster", 3, 10, False)])])
    settle(a, 1000)
    a.set_quest_log([Q(1, objectives=[OBJ("Wolves: 4/10", "monster", 4, 10, False)])])
    a.set_time(1100)
    a.unit_quest_log_changed("player")
    a.flush_timers()
    q = snap(a)["quests"]
    assert set(q) == {1}
    assert q[1]["objectives"] == [OBJ_OUT("Wolves: 4/10", "monster", 4, 10, False)]
    a.set_quest_log([Q(1)])
    a.set_time(1200)
    a.unit_quest_log_changed("player")
    a.flush_timers()
    q = snap(a)["quests"]
    assert set(q) == {1} and q[1]["objectives"] == []


def _trig_accepted(a): a.quest_accepted(1)
def _trig_removed(a): a.quest_removed(1)
def _trig_unit(a): a.unit_quest_log_changed("player")
def _trig_log_update(a): a.quest_log_update()
def _trig_login(a): a.login()
def _trig_entering_world(a): a.fire("PLAYER_ENTERING_WORLD")


@pytest.mark.parametrize("trigger", [
    _trig_accepted, _trig_removed, _trig_unit, _trig_log_update, _trig_login,
    _trig_entering_world], ids=lambda f: f.__name__[6:])
def test_every_trigger_arms_the_shared_debounce_on_forever(trigger):
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    a.set_time(1500)
    trigger(a)
    a.flush_timers()
    s = snap(a)
    assert ids(s) == {1} and s["ts"] == 1500


def test_other_unit_quest_log_changed_does_not_capture_on_forever():
    a = booted(FOREVER)
    a.set_quest_log([Q(1)])
    a.set_time(1500)
    a.unit_quest_log_changed("party1")
    a.flush_timers()
    assert a.questlog() is None


def test_quest_events_registered_on_forever():
    a = booted(FOREVER)
    for ev in ("QUEST_ACCEPTED", "QUEST_REMOVED", "UNIT_QUEST_LOG_CHANGED",
               "QUEST_LOG_UPDATE"):
        assert a.is_registered(ev), ev


@pytest.mark.parametrize("client", BOTH)
def test_burst_one_timer_final_state_wins(client):
    a = booted(client)
    a.set_time(1000)
    a.set_quest_log([Q(1)])
    a.quest_accepted(1)
    a.set_quest_log([Q(1), Q(2)])
    a.quest_log_update()
    a.set_quest_log([Q(2), Q(3)])
    a.quest_removed(1)
    a.unit_quest_log_changed("player")
    assert a.pending_timer_count() == 1
    a.flush_timers()
    assert ids(snap(a)) == {2, 3}


@pytest.mark.parametrize("client", BOTH)
def test_read_at_settle_not_at_trigger(client):
    a = booted(client)
    a.set_quest_log([Q(1)])
    a.set_time(1000)
    a.quest_accepted(1)
    a.set_quest_log([Q(1), Q(2)])
    a.flush_timers()
    assert ids(snap(a)) == {1, 2}


@pytest.mark.parametrize("client", BOTH)
def test_unchanged_refire_advances_ts(client):
    a = booted(client)
    a.set_quest_log([Q(1)])
    first = settle(a, 1000)
    again = retrigger(a, 2000)
    assert again["quests"] == first["quests"]
    assert (first["ts"], again["ts"]) == (1000, 2000)


# ═══ J. Round trip through the real (unchanged) ingest ═══════════════════════════
def _schema_db():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA_PATH.read_text())
    return db


def _ingest(a, db, game):
    from ironledger.ingest.capture.questlog import _apply_questlog, to_sections
    for realm, name, ts, quests in to_sections(a.db()["chars"], GAME):
        _apply_questlog(db, game, realm, name, ts, quests)
    db.commit()


def _log_rows(db):
    return db.execute(
        "SELECT quest_id, title, quest_level, frequency, zone, is_complete, is_failed, "
        "scan_ts FROM character_quest_log ORDER BY quest_id").fetchall()


def _obj_rows(db):
    return db.execute(
        "SELECT quest_id, obj_index, obj_type, text, num_fulfilled, num_required, finished "
        "FROM character_quest_objective ORDER BY quest_id, obj_index").fetchall()


def test_forever_questlog_round_trips_through_real_ingest():
    a = booted(FOREVER)
    a.set_quest_log(MEASURED_LOG + [Q(99001, "Seasonal Rite", level=6,
                                      frequency="resetbyscheduler")])
    settle(a, 1000)
    db = _schema_db()
    _ingest(a, db, GAME)
    assert _log_rows(db) == [
        (92550, "Havoc in the Highlands", 8, "default", "Zephras Isle", 0, 0, 1000),
        (92551, "Stolen Supplies", 8, "default", "Zephras Isle", 0, 0, 1000),
        (97968, "Camping 101: Herbalism", 6, "default", "Camping", 1, 0, 1000),
        (99001, "Seasonal Rite", 6, "resetbyscheduler", "Camping", 0, 0, 1000),
    ]
    objs = _obj_rows(db)
    assert [(r[0], r[1]) for r in objs if r[0] == 92550] == [(92550, 1), (92550, 2), (92550, 3)]
    assert (92550, 1, "monster", "5/6 Al'Aketh Stormcaller slain", 5, 6, 0) in objs
    assert (97968, 1, "object", "Raise your herbalism skill to 20", 1, 1, 1) in objs


def test_round_trip_wholesale_replace_and_stale_snapshot():
    from ironledger.ingest.capture.questlog import _apply_questlog, to_sections
    a = booted(FOREVER)
    a.set_quest_log([H("A"), Q(1, "One"), Q(2, "Two")])
    settle(a, 1000)
    old_sections = to_sections(a.db()["chars"], GAME)
    db = _schema_db()
    _ingest(a, db, GAME)
    assert {r[0] for r in _log_rows(db)} == {1, 2}
    a.set_quest_log([H("A"), Q(1, "One prime")])
    retrigger(a, 2000)
    _ingest(a, db, GAME)
    assert [(r[0], r[1], r[7]) for r in _log_rows(db)] == [(1, "One prime", 2000)]
    for realm, name, ts, quests in old_sections:
        _apply_questlog(db, GAME, realm, name, ts, quests)
    db.commit()
    assert [(r[0], r[1], r[7]) for r in _log_rows(db)] == [(1, "One prime", 2000)]


