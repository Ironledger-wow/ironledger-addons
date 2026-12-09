"""Host-side specs for the Ironledger_Capture ``["quests"]`` capture, NARROWED (ADRs 0096/0160).

ADR 0160 (the deferred remainder of ADR 0158's cutover) narrows the addon's quest capture to
the **backfill set only**: the lifetime ``GetAllCompletedQuestIDs`` completed-quest SET — which
Journalator cannot provide and the ``quest_log`` backfill arm still reads — is KEPT, while the
dated ``QUEST_TURNED_IN`` live turn-ins (now canonical in ``journal_quest``) and their
``GetQuestReward`` reward-choice hook are RETIRED.

These drive the **real, unmodified** addon through the mock WoW client (``wow_addon_harness``)
and assert on the emitted ``Ironledger_CaptureDB["…"]["quests"]`` — pinning BOTH halves of the
narrowing in one suite:

  * KEPT (green now AND after green-phase): the completed SET is captured to
    ``["quests"]["completed"]`` on login (queried/ts/ids), the empty-set guard never clobbers a
    known set, and the set materializes anchored rows through the real
    ``ironledger.ingest.capture.quests.to_rows``.
  * RETIRED (RED until green-phase deletes the live emission): a ``QUEST_TURNED_IN`` — with and
    without a preceding reward choice — must emit NOTHING to ``["quests"]["turnins"]``.

RED-for-the-right-reason: the current addon's ``appendQuestTurnin`` (Ironledger_Capture.lua ~1126)
still writes ``c["quests"]["turnins"]`` on QUEST_TURNED_IN, so the "no turn-ins" assertions red
NOW; green-phase removes the ``QUEST_TURNED_IN`` handler + the reward-choice hook and they flip
green. Every expected value is derived from the ADR 0096/0160 contract, not by copying addon
logic.
"""
from __future__ import annotations

from ironledger.ingest.capture.quests import to_rows
from tests.suite_defaults import GAME
from tests.wow_addon_harness import load_addon

# Real-ish lifetime quest ids (a quest id is just an integer to the capture).
Q_A, Q_B, Q_C = 83, 2, 99


# ── KEPT: the lifetime completed SET on login (ADR 0096, green now AND after) ────────────────
def test_completed_set_is_captured_on_login():
    a = load_addon()
    a.set_time(5000)
    a.set_completed_quests(Q_A, Q_B, Q_C)
    a.login()
    completed = a.quests_completed()
    assert completed is not None
    assert completed["queried"] is True
    assert completed["ts"] == 5000
    assert set(completed["ids"]) == {Q_A, Q_B, Q_C}


def test_completed_set_marks_each_id_present():
    a = load_addon()
    a.set_completed_quests(Q_A, Q_B)
    a.login()
    ids = a.quests_completed()["ids"]
    assert ids[Q_A] is True and ids[Q_B] is True


def test_empty_read_writes_no_completed_section():
    """Empty-set guard (ADR 0096 gotcha 2): an empty/early GetAllCompletedQuestIDs read must
    NEVER materialize a completed section (which would later clobber a real set)."""
    a = load_addon()
    a.set_completed_quests()                # empty array
    a.login()
    assert a.quests_completed() is None


def test_empty_read_does_not_clobber_a_known_set():
    """A real set captured on one login must survive a later empty read (no downgrade)."""
    a = load_addon()
    a.set_time(5000)
    a.set_completed_quests(Q_A, Q_B, Q_C)
    a.login()                               # captures {A,B,C}
    a.set_time(6000)
    a.set_completed_quests()                # later empty read
    a.login()
    completed = a.quests_completed()
    assert completed is not None
    assert set(completed["ids"]) == {Q_A, Q_B, Q_C}
    assert completed["ts"] == 5000          # the original (non-empty) capture is intact


# ── KEPT: the set feeds real backfill ingest (ADR 0096/0158, green now AND after) ───────────
def test_completed_set_materializes_backfill_rows_through_ingest():
    """Feed the emitted SavedVariables through the REAL ``ingest_quests.to_rows``: every
    completed id becomes a ``(realm, name, quest_id, turned_in_ts)`` row anchored at the
    captured ts (ADR 0158 set-only ingest)."""
    a = load_addon()
    a.set_time(5000)
    a.set_completed_quests(Q_A, Q_B, Q_C)
    a.login()
    rows = to_rows(a.db()["chars"], GAME)
    assert {r[2] for r in rows} == {Q_A, Q_B, Q_C}          # quest_id is element 2
    assert all(len(r) == 4 for r in rows)                   # no source or reward fields
    assert all(r[3] == 5000 for r in rows)                  # anchored at the capture ts (element 3)


def test_empty_read_yields_no_backfill_rows_through_ingest():
    a = load_addon()
    a.set_completed_quests()                # empty-set guard upstream
    a.login()
    assert to_rows(a.db()["chars"], GAME) == []


# ── RETIRED: live QUEST_TURNED_IN turn-ins (RED until green-phase) ──────────────────────────
def test_quest_turned_in_emits_no_turnins():
    """ADR 0160: a dated live turn-in must record NOTHING to ``["quests"]["turnins"]`` (live
    turn-ins are canonical in journal_quest). REDS NOW — the current addon's appendQuestTurnin
    writes the row; green-phase removes the QUEST_TURNED_IN handler."""
    a = load_addon()
    a.set_time(5000)
    a.quest_turned_in(Q_A, xp=250, money=465)
    assert a.quest_turnins() == []


def test_quest_turned_in_with_reward_choice_emits_no_turnins():
    """The reward-choice hook (GetQuestReward) only ever fed live turn-ins, so it is retired
    too: even a turn-in PRECEDED by a reward choice records nothing. REDS NOW (the current
    addon writes a row carrying ``choice``); green-phase removes both the handler and the hook."""
    a = load_addon()
    a.set_time(5000)
    a.choose_quest_reward(Q_A, 1, "|Hitem:1234|h[Reward]|h")
    a.quest_turned_in(Q_A, xp=0, money=100)
    assert a.quest_turnins() == []


def test_multiple_turn_ins_emit_no_turnins():
    """Several turn-ins in one session still record nothing — the retirement is total, not a
    per-event filter. REDS NOW (current addon appends each)."""
    a = load_addon()
    a.set_time(5000)
    a.quest_turned_in(Q_A, xp=100, money=50)
    a.quest_turned_in(Q_B, xp=0, money=200)
    a.quest_turned_in(Q_C, xp=250, money=0)
    assert a.quest_turnins() == []


# ── cross-pipeline backstop: the addon quest path never yields a live ingest row ────────────
def test_addon_quest_path_yields_no_live_rows_through_ingest():
    """End-to-end backstop: firing live turn-ins with no completed set, the addon→ingest path
    emits no row at all (ADR 0158 narrowed ``ingest_quests`` to the completed set): a turn-in
    alone never lands in ``character_quest``."""
    a = load_addon()
    a.set_time(5000)
    a.quest_turned_in(Q_A, xp=250, money=465)
    a.quest_turned_in(Q_B, xp=0, money=100)
    rows = to_rows(a.db().get("chars", {}), GAME)
    assert rows == []
