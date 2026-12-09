"""Host-side RED specs for the Ironledger_Capture active quest-log capture (ADR 0211).

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on the single ``["questlog"]`` **latest-wins** section ADR
0211 says it must emit:

  * ``["questlog"]`` — ``{ captured, ts, quests }``. ``captured`` is written ``true`` on
    EVERY successful walk (including an empty log) and NEVER written ``false`` — an absent
    key means "never captured". ``ts`` is ``time()`` at the moment the debounce timer
    fires. ``quests`` is keyed by INTEGER questID; each quest is
    ``{ title, level, frequency, complete, failed, objectives }`` where ``objectives`` is a
    1-based array of ``{ text, type, fulfilled, required, finished }`` — the WoW API's
    ``numFulfilled``/``numRequired`` RENAMED to ``fulfilled``/``required``.
  * The walk iterates ``1..C_QuestLog.GetNumQuestLogEntries()``, reading ``GetInfo(i)`` and
    skipping header rows / a nil ``GetInfo`` return; for each real quest it reads
    ``IsComplete``/``IsFailed``/``GetQuestObjectives``.
  * Nil coercion: explicitly-typed booleans (``complete``/``failed``/objective
    ``finished``) coerce nil -> ``False``; numeric fields (``level``/``fulfilled``/
    ``required``) coerce nil -> ``0``; free-form text (``title``/``frequency``/``text``/
    ``type``) PASSES THROUGH nil (stays absent, no sentinel).
  * Resilience: an up-front guard skips the whole capture (writing nothing, never
    clobbering a prior snapshot) when ``C_QuestLog`` or any of the 5 needed functions is
    absent; an inner per-quest guard degrades ONLY the erroring quest to
    ``objectives=[]``/``complete=False``/``failed=False``, leaving every other quest intact.
  * Debounce: ONE shared pending flag + ONE ``C_Timer.After`` one-shot timer, armed by SIX
    sources (``QUEST_ACCEPTED``, ``QUEST_REMOVED``, ``QUEST_LOG_UPDATE``,
    ``UNIT_QUEST_LOG_CHANGED`` only when ``unit == "player"``, and the inline arms already
    inside ``PLAYER_LOGIN``/``onEnteringWorld``). Unconditional overwrite on settle (no
    change-gate); a client build lacking ``C_Timer`` captures SYNCHRONOUSLY instead.
  * ``SCHEMA_VERSION`` bumps 45 -> 46.

At authoring time the addon has NO quest-log capture at all (no ``["questlog"]`` section is
ever written, none of the four new events are registered), so every RED test here fails
because the feature is MISSING — `a.questlog()` stays `None` (or the walk/coercion/debounce
behavior it pins never happens). GREEN once the implementer adds the debounced walk. The
harness quest-log mocks (`tests/wow_addon_harness.py`) import + boot cleanly, so the red is
the missing capture, never a broken mock.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon


# ── registration / version ──────────────────────────────────────────────────────
def test_quest_log_events_registered():
    """The addon must subscribe to all four NEW quest-log-change triggers (ADR 0211). Reds
    now because none of them are registered yet."""
    a = load_addon()
    assert a.is_registered("QUEST_ACCEPTED")
    assert a.is_registered("QUEST_REMOVED")
    assert a.is_registered("UNIT_QUEST_LOG_CHANGED")
    assert a.is_registered("QUEST_LOG_UPDATE")


# NOTE: this file used to carry a bare `assert SCHEMA_VERSION == <literal>` ratchet
# (named test_schema_version_is_46, docstring "45 -> 46", asserting 49 — hand-bumped
# twice without renaming). Removed as duplication, not coverage: the live ratchet for
# any given bump belongs in that ADR's own facet spec, exactly once (currently
# test_addon_craft.py, ADR 0268's 49 -> 50). Nothing here exercised the constant.


# ── contract / happy path ────────────────────────────────────────────────────────
def test_single_monster_quest_written_exact_shape_on_login():
    """Pins the numFulfilled/numRequired -> fulfilled/required rename and the settle-after-
    flush timing, against the EXACT emitted shape."""
    a = load_addon()
    a.set_time(5000)
    a.add_quest(83, "Kobold Camp Cleanup", 5, "default", False, False)
    a.add_quest_objective(83, "Kobold Vermin slain: 3/10", "monster", 3, 10, False)
    a.login()
    a.flush_timers()
    assert a.questlog() == {
        "captured": True,
        "ts": 5000,
        "quests": {
            83: {
                "title": "Kobold Camp Cleanup",
                "level": 5,
                "frequency": "default",
                "complete": False,
                "failed": False,
                "objectives": [
                    {"text": "Kobold Vermin slain: 3/10", "type": "monster",
                     "fulfilled": 3, "required": 10, "finished": False},
                ],
            },
        },
    }


def test_scalar_fields_and_frequency_weekly_verbatim():
    a = load_addon()
    a.add_quest(100, "Kill Kobolds", 12, "weekly", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100] == {
        "title": "Kill Kobolds", "level": 12, "frequency": "weekly",
        "complete": False, "failed": False, "objectives": [],
    }


def test_multi_objective_order_and_types_and_no_swap():
    a = load_addon()
    a.add_quest(100, "Defias Cleanup", 10, "default", False, False)
    a.add_quest_objective(100, "Defias Thugs defeated: 2/5", "monster", 2, 5, False)
    a.add_quest_objective(100, "Wanted Poster: 0/3", "item", 0, 3, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["objectives"] == [
        {"text": "Defias Thugs defeated: 2/5", "type": "monster",
         "fulfilled": 2, "required": 5, "finished": False},
        {"text": "Wanted Poster: 0/3", "type": "item",
         "fulfilled": 0, "required": 3, "finished": False},
    ]


def test_multiple_quests_keyed_by_id_all_frequencies():
    a = load_addon()
    a.add_quest(11, "Quest Eleven", 10, "default", False, False)
    a.add_quest(22, "Quest Twenty Two", 15, "daily", False, False)
    a.add_quest(33, "Quest Thirty Three", 20, "weekly", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {11, 22, 33}
    assert ql["quests"][11]["frequency"] == "default"
    assert ql["quests"][22]["frequency"] == "daily"
    assert ql["quests"][33]["frequency"] == "weekly"


def test_complete_and_failed_flags_independent():
    a = load_addon()
    a.add_quest(1, "Complete Quest", 10, "default", True, False)
    a.add_quest(2, "Failed Quest", 10, "default", False, True)
    a.add_quest(3, "Neither Quest", 10, "default", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][1]["complete"] is True and ql["quests"][1]["failed"] is False
    assert ql["quests"][2]["complete"] is False and ql["quests"][2]["failed"] is True
    assert ql["quests"][3]["complete"] is False and ql["quests"][3]["failed"] is False


@pytest.mark.parametrize("trigger, arg, ts", [
    ("quest_accepted", 55, 7001),
    ("quest_removed", 55, 7002),
    ("unit_quest_log_changed", "player", 7003),
    ("quest_log_update", None, 7004),
])
def test_snapshot_arms_on_each_trigger(trigger, arg, ts):
    """Each of the four new events must independently arm the shared debounce snapshot."""
    a = load_addon()
    a.add_quest(55, "Trigger Quest", 10, "default", False, False)
    a.set_time(ts)
    if arg is None:
        getattr(a, trigger)()
    else:
        getattr(a, trigger)(arg)
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["ts"] == ts
    assert 55 in ql["quests"]


# ── empty / boundary ─────────────────────────────────────────────────────────────
def test_never_captured_reads_as_absent():
    """[GUARD] A fresh boot with no quest event fired must never have written the section —
    passes now (nothing writes ``questlog`` yet) and must stay green after green-phase."""
    a = load_addon()
    assert a.questlog() is None


def test_empty_log_on_login_captured_true_empty_quests():
    """Gotcha-1: an empty active log is a LEGITIMATE captured state, not "invalid"."""
    a = load_addon()
    a.set_time(1000)
    a.login()
    a.flush_timers()
    assert a.questlog() == {"captured": True, "ts": 1000, "quests": {}}


def test_header_only_log_captured_true_empty_quests():
    a = load_addon()
    a.add_quest_header("Westfall")
    a.add_quest_header("Duskwood")
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["captured"] is True
    assert ql["quests"] == {}


def test_zone_captured_from_preceding_header():
    # ADR 0211 amendment: the quest log groups quests under zone HEADER rows; each quest
    # is captured with the most-recent header as its `zone`.
    a = load_addon()
    a.add_quest_header("Redridge Mountains")
    a.add_quest(100, "The People's Militia", 17, "default", False, False)
    a.add_quest_header("Duskwood")
    a.add_quest(200, "Deaths in the Family", 25, "default", False, False)
    a.login()
    a.flush_timers()
    q = a.questlog()["quests"]
    assert q[100]["zone"] == "Redridge Mountains"
    assert q[200]["zone"] == "Duskwood"


def test_quest_before_any_header_has_no_zone():
    # A quest that precedes any header carries no zone (nil -> the key is absent, not None).
    a = load_addon()
    a.add_quest(300, "Orphan Quest", 5, "default", False, False)
    a.login()
    a.flush_timers()
    assert a.questlog()["quests"][300].get("zone") is None


def test_progressbar_objective_passthrough():
    a = load_addon()
    a.add_quest(300, "Escort Quest", 10, "default", False, False)
    a.add_quest_objective(300, "Progress", "progressbar", 45, 100, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][300]["objectives"][0] == {
        "text": "Progress", "type": "progressbar", "fulfilled": 45,
        "required": 100, "finished": False,
    }


def test_missing_fulfilled_required_coerce_zero():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.add_quest_objective(100, "Objective", "monster", None, None, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    obj = ql["quests"][100]["objectives"][0]
    assert obj["fulfilled"] == 0
    assert obj["required"] == 0


def test_missing_type_and_text_passthrough_nil():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.add_quest_objective(100, None, None, 5, 10, True)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    obj = ql["quests"][100]["objectives"][0]
    assert obj.get("text") is None
    assert obj.get("type") is None
    assert obj["fulfilled"] == 5
    assert obj["required"] == 10


def test_iscomplete_isfailed_nil_coerce_false():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", None, None)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    quest = ql["quests"][100]
    assert quest["complete"] is False
    assert quest["failed"] is False


def test_finished_nil_coerces_false():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.add_quest_objective(100, "Objective", "monster", 1, 2, None)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["objectives"][0]["finished"] is False


def test_getinfo_nil_title_level_no_crash():
    a = load_addon()
    a.add_quest(100, None, None, "default", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["captured"] is True
    quest = ql["quests"][100]
    assert quest["level"] == 0
    assert quest.get("title") is None


def test_getinfo_nil_slot_mid_walk_skipped():
    a = load_addon()
    a.add_quest(100, "Before", 10, "default", False, False)
    a.add_unreadable_quest_slot()
    a.add_quest(200, "After", 10, "default", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {100, 200}
    assert ql["captured"] is True


def test_objectives_error_degrades_that_quest_only():
    a = load_addon()
    a.add_quest(100, "Good Quest", 10, "default", False, False)
    a.add_quest_objective(100, "Kobold slain: 1/5", "monster", 1, 5, False)
    a.add_quest(200, "Bad Quest", 10, "default", True, False)
    a.set_quest_objectives_error(200)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["captured"] is True
    assert ql["quests"][100]["objectives"] == [
        {"text": "Kobold slain: 1/5", "type": "monster", "fulfilled": 1,
         "required": 5, "finished": False},
    ]
    assert ql["quests"][200]["title"] == "Bad Quest"
    assert ql["quests"][200]["complete"] is True
    assert ql["quests"][200]["objectives"] == []


def test_questlog_api_absent_writes_nothing():
    """[GUARD] The up-front guard must skip the WHOLE capture when C_QuestLog's walk surface
    is absent — passes now (nothing writes questlog yet regardless) and must stay green."""
    a = load_addon()
    a.set_questlog_api_absent(True)
    a.login()
    a.flush_timers()
    assert a.questlog() is None


def test_api_absent_does_not_clobber_prior_snapshot():
    """Modeled on test_addon_quests.py's empty-read-no-clobber test: a real capture must
    survive a later API-absent read untouched."""
    a = load_addon()
    a.set_time(1000)
    a.add_quest(100, "Kept", 10, "default", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["title"] == "Kept"

    a.set_time(2000)
    a.set_questlog_api_absent(True)
    a.quest_log_update()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["title"] == "Kept"
    assert ql["ts"] == 1000


def test_unit_quest_log_changed_non_player_no_capture():
    """[GUARD] UNIT_QUEST_LOG_CHANGED for a unit OTHER than "player" must never arm the
    snapshot — passes now (nothing arms yet regardless) and must stay green."""
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.unit_quest_log_changed("party1")
    a.flush_timers()
    assert a.questlog() is None


# ── C_Timer / debounce ────────────────────────────────────────────────────────────
def test_no_c_timer_captures_synchronously():
    a = load_addon(absent_api=("C_Timer",))
    a.add_quest(100, "Q", 10, "default", False, False)
    a.login()          # NO flush_timers — a client without C_Timer must capture inline
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["title"] == "Q"


def test_c_timer_defers_until_flush():
    a = load_addon()
    a.add_quest(100, "Q", 10, "default", False, False)
    a.login()
    assert a.questlog() is None
    a.flush_timers()
    assert a.questlog() is not None


def test_burst_settles_to_one_snapshot_of_final_state():
    a = load_addon()
    a.set_time(100)
    a.set_quest_log([{
        "id": 100, "title": "Q", "objectives": [
            {"text": "Kobold slain: 1/10", "type": "monster",
             "fulfilled": 1, "required": 10, "finished": False},
        ],
    }])
    a.quest_log_update()
    a.set_quest_log([{
        "id": 100, "title": "Q", "objectives": [
            {"text": "Kobold slain: 5/10", "type": "monster",
             "fulfilled": 5, "required": 10, "finished": False},
        ],
    }])
    a.quest_log_update()
    a.set_quest_log([{
        "id": 100, "title": "Q", "objectives": [
            {"text": "Kobold slain: 9/10", "type": "monster",
             "fulfilled": 9, "required": 10, "finished": False},
        ],
    }])
    a.set_time(101)
    a.quest_log_update()
    assert a.questlog() is None       # nothing settled yet — still burst-in-progress
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["objectives"][0]["fulfilled"] == 9
    assert ql["ts"] == 101


def test_burst_of_all_triggers_queues_one_timer():
    """Structurally identical to `test_schema_version_is_46`'s "GUARD until the addon
    exists" case: with NONE of the four events registered yet (`test_quest_log_events_
    registered` proves that), firing all four is a no-op through the harness' real
    registration gate, so `pending_timer_count()` is 0 now, not 1. Kept RED (not GUARD, as
    the synthesized plan first tagged it) — see the red-phase report's Flags section."""
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.quest_accepted(100)
    a.quest_removed(100)
    a.unit_quest_log_changed("player")
    a.quest_log_update()
    assert a.pending_timer_count() == 1
    a.flush_timers()
    assert a.questlog() is not None


def test_ts_stamped_at_settle_not_trigger():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.set_time(1000)
    a.quest_accepted(100)          # armed at t=1000
    a.set_time(1050)               # …settles later
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["ts"] == 1050


def test_login_alone_arms_and_settles():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {100}


def test_entering_world_alone_arms_and_settles():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.player_entering_world()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {100}


def test_login_and_quest_event_share_one_debounce():
    a = load_addon()
    a.add_quest(100, "A", 10, "default", False, False)
    a.login()                                    # arms the shared debounce
    a.set_quest_log([
        {"id": 100, "title": "A"},
        {"id": 200, "title": "B"},
    ])
    a.quest_accepted(200)                         # a second arm source before settle
    assert a.questlog() is None                   # still unsettled
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {100, 200}


# ── mutation / stateful ────────────────────────────────────────────────────────────
def test_unchanged_refire_same_content_ts_advances():
    a = load_addon()
    a.add_quest(100, "Quest", 10, "default", False, False)
    a.set_time(500)
    a.quest_log_update()
    a.flush_timers()
    s1 = a.questlog()
    assert s1 is not None

    a.set_time(1500)
    a.quest_log_update()
    a.flush_timers()
    s2 = a.questlog()
    assert s2 is not None
    assert s2["quests"] == s1["quests"]
    assert s2["ts"] == 1500


def test_quest_leaving_log_disappears_wholesale():
    a = load_addon()
    a.set_quest_log([
        {"id": 2000, "title": "A"},
        {"id": 2050, "title": "B"},
    ])
    a.unit_quest_log_changed("player")
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {2000, 2050}

    a.set_quest_log([{"id": 2000, "title": "A"}])
    a.quest_removed(2050)
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert set(ql["quests"]) == {2000}
    assert 2050 not in ql["quests"]


def test_objective_progress_updates_in_place():
    a = load_addon()
    a.set_quest_log([{
        "id": 100, "title": "Kill Quest", "objectives": [
            {"text": "Kobold slain: 3/10", "type": "monster",
             "fulfilled": 3, "required": 10, "finished": False},
        ],
    }])
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"][100]["objectives"][0]["fulfilled"] == 3

    a.set_quest_log([{
        "id": 100, "title": "Kill Quest", "objectives": [
            {"text": "Kobold slain: 7/10", "type": "monster",
             "fulfilled": 7, "required": 10, "finished": False},
        ],
    }])
    a.unit_quest_log_changed("player")
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    obj = ql["quests"][100]["objectives"][0]
    assert obj["fulfilled"] == 7
    assert obj["required"] == 10
    assert ql["quests"][100]["title"] == "Kill Quest"


def test_last_quest_turned_in_empty_but_captured():
    a = load_addon()
    a.set_quest_log([{"id": 2000, "title": "A"}])
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["quests"] != {}

    a.set_quest_log([])
    a.quest_removed(2000)
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert ql["captured"] is True
    assert ql["quests"] == {}


def test_objectives_array_shrinks_no_stale_trailing():
    a = load_addon()
    a.set_quest_log([{
        "id": 100, "title": "Multi Objective Quest", "objectives": [
            {"text": "Kobolds slain: 1/5", "type": "monster",
             "fulfilled": 1, "required": 5, "finished": False},
            {"text": "Wanted Poster: 0/1", "type": "item",
             "fulfilled": 0, "required": 1, "finished": False},
        ],
    }])
    a.login()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    assert len(ql["quests"][100]["objectives"]) == 2

    a.set_quest_log([{
        "id": 100, "title": "Multi Objective Quest", "objectives": [
            {"text": "Kobolds slain: 5/5", "type": "monster",
             "fulfilled": 5, "required": 5, "finished": True},
        ],
    }])
    a.quest_log_update()
    a.flush_timers()
    ql = a.questlog()
    assert ql is not None
    objs = ql["quests"][100]["objectives"]
    assert len(objs) == 1
    assert objs[0]["fulfilled"] == 5
