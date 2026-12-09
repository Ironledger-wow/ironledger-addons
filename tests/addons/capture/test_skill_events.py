"""Host-side specs for the Ironledger_Capture ``["skill_events"]`` skill-up event stream
(ADRs 0116/0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert on
what it writes to ``Ironledger_CaptureDB``. Under ADR 0116 the addon:

  * bumps ``SCHEMA_VERSION`` 31 → 32;
  * adds a new append-only ``["skill_events"]`` ring buffer, each entry ``{ts, skill, level}``,
    FIFO-capped at ``SKILL_EVENT_CAP = 1000``;
  * registers ``CHAT_MSG_SKILL`` (PRIMARY): on the enUS pattern
    ``"Your skill in (.+) has increased to (%d+)"`` it parses skill name + new level and
    appends one event. A non-matching (non-enUS) line appends nothing (falls to the net);
  * extends ``SKILL_LINES_CHANGED`` (SAFETY NET): diffs the current skill snapshot against
    last-known ranks and appends one event, at the new rank, for any skill that increased and
    wasn't already captured by the chat handler this tick — **forward-only**: the login seed
    records last-known ranks WITHOUT emitting events.

Why every spec reds for the right reason (feature absent):
  * CHAT_MSG_SKILL is not registered today, so ``fire("CHAT_MSG_SKILL", …)`` is a
    client-faithful no-op → ``skill_events()`` stays ``[]`` (the chat-path + ring + parse +
    cross-pipeline asserts red on the empty stream).
  * SKILL_LINES_CHANGED today only refreshes the ``["skills"]`` snapshot (no diff-append), so
    the safety-net / forward-only asserts red on the empty stream too.
  * ``SCHEMA_VERSION`` is still 31, so the version assert reds.
  * ``ironledger.ingest.capture.skill_events`` does not exist, so the cross-pipeline lazy import reds with
    ImportError.

Interface FORMALIZED for the implementer (binding — see the agent return note):
  * addon entry shape: an append-only ``["skill_events"]`` array of ``{ts, skill, level}``
    (``ts`` = ``time()``, ``skill`` = the parsed/diffed skill name, ``level`` = the new rank).
  * ``SKILL_EVENT_CAP = 1000`` FIFO ring on ``["skill_events"]``.
"""
from __future__ import annotations

from tests.suite_defaults import GAME, REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

SKILL_EVENT_CAP = 1000   # ADR 0116 addon cap constant (FIFO ring on ["skill_events"])


# ── schema version ────────────────────────────────────────────────────────────
def test_schema_version_is_36():
    """ADR 0129 (mailReceived facet) bumped SCHEMA_VERSION 33 → 34; ADR 0115 (respec
    history) advanced it to 35; ADR 0123 (guild membership + roster) advances it
    further, 35 → 36. login() writes the DB (via the capture cascade), so the
    top-level ["v"] is observable; bumped by each new facet's green phase alongside
    the sibling pins."""
    a = load_addon()
    a.login()                                   # runs entry() → creates/stamps the DB
    assert a.db().get("v") == SCHEMA_VERSION


# ── CHAT_MSG_SKILL: primary capture path ──────────────────────────────────────
def test_chat_msg_skill_appends_one_event():
    """A single CHAT_MSG_SKILL skill-up line appends exactly one {ts,skill,level} entry to
    ``["skill_events"]``. Reds now: CHAT_MSG_SKILL is unregistered → the fire is a no-op."""
    a = load_addon()
    a.set_time(5000)
    a.skill_up_message("Mining", 75)
    events = a.skill_events()
    assert len(events) == 1
    assert events[0]["skill"] == "Mining"
    assert events[0]["level"] == 75
    assert events[0]["ts"] == 5000              # stamped with time() at capture


def test_chat_msg_skill_parses_multi_word_skill_name_and_level():
    """The enUS pattern captures the full (multi-word) skill name and the numeric new level —
    e.g. "Your skill in First Aid has increased to 150." → skill "First Aid", level 150."""
    a = load_addon()
    a.skill_up_message("First Aid", 150)
    events = a.skill_events()
    assert len(events) == 1
    assert events[0]["skill"] == "First Aid"
    assert events[0]["level"] == 150


def test_multiple_skill_ups_append_in_document_order():
    """Successive skill-ups append (append-only): three messages produce three entries in the
    order fired, each at its own new level."""
    a = load_addon()
    a.skill_up_message("Mining", 73)
    a.skill_up_message("Mining", 74)
    a.skill_up_message("Mining", 75)
    levels = [e["level"] for e in a.skill_events()]
    assert levels == [73, 74, 75]


def test_secondary_skill_captured_skill_agnostic():
    """Secondary skills (Cooking, First Aid, Fishing) also emit CHAT_MSG_SKILL and are
    captured — the event stream is skill-agnostic; no profession-type filter in the addon
    (ADR 0116 gotcha 2)."""
    a = load_addon()
    a.skill_up_message("Cooking", 40)
    events = a.skill_events()
    assert len(events) == 1
    assert events[0]["skill"] == "Cooking"
    assert events[0]["level"] == 40


def test_non_enus_message_ignored_by_chat_path():
    """A non-matching (non-enUS) CHAT_MSG_SKILL line appends nothing via the chat path
    (ADR 0116 gotcha 1). Paired with a matching line so the test reds for the RIGHT reason
    when the feature is absent (0 events) rather than passing vacuously: exactly one event
    total — the matching line — and the German line adds none."""
    a = load_addon()
    a.skill_up_message("Mining", 75)                                   # matches → +1
    a.fire("CHAT_MSG_SKILL", "Fertigkeit Bergbau auf 76 erhöht.")     # non-enUS → +0
    events = a.skill_events()
    assert len(events) == 1
    assert events[0]["skill"] == "Mining"
    assert events[0]["level"] == 75


# ── SKILL_LINES_CHANGED: safety net + forward-only seed ────────────────────────
def test_skill_lines_changed_diff_appends_gain_without_chat_message():
    """SAFETY NET (ADR 0116): a rank increase seen only via the skill snapshot — no
    CHAT_MSG_SKILL fired — still appends one event, at the NEW rank, on SKILL_LINES_CHANGED.
    The login seed establishes the baseline (74); the diff on the +1 emits."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=300, category_id=11)
    a.login()                                   # forward-only seed: last-known Mining = 74
    a.set_time(6000)
    a.set_modern_skill_line(186, "Mining", rank=75, max_rank=300, category_id=11)  # ding, no chat message
    a.skill_lines_changed()                     # diff detects 74 → 75 → append
    events = a.skill_events()
    assert len(events) == 1
    assert events[0]["skill"] == "Mining"
    assert events[0]["level"] == 75
    assert events[0]["ts"] == 6000


def test_login_seed_is_forward_only_pre_existing_ranks_not_emitted():
    """FORWARD-ONLY (ADR 0116 Decision): the login seed records last-known ranks WITHOUT
    emitting events, so pre-existing ranks are never back-filled as skill-ups. Proof: two
    pre-existing skills seeded at login emit nothing; a later +1 on ONE of them emits exactly
    ONE event (the delta) — if the seed had leaked we'd see the pre-existing ranks too."""
    a = load_addon()
    a.set_modern_skill_line(186, "Mining", rank=74, max_rank=300, category_id=11)
    a.set_modern_skill_line(182, "Herbalism", rank=20, max_rank=300, category_id=11)
    a.login()                                   # seed both; MUST NOT emit
    assert a.skill_events() == []               # no back-fill of the seeded ranks
    a.set_modern_skill_line(186, "Mining", rank=75, max_rank=300, category_id=11)  # only Mining dings
    a.skill_lines_changed()
    events = a.skill_events()
    assert len(events) == 1                     # exactly the delta, not the seeded baseline
    assert events[0]["skill"] == "Mining"
    assert events[0]["level"] == 75


def test_secondary_skill_gain_captured_via_safety_net():
    """The safety-net diff is also skill-agnostic: a secondary-skill ding (Cooking, under the
    "Secondary Skills" header) with no chat message is captured on SKILL_LINES_CHANGED."""
    a = load_addon()
    a.set_modern_skill_line(185, "Cooking", rank=39, max_rank=300, category_id=9)
    a.login()                                   # seed Cooking = 39
    a.set_modern_skill_line(185, "Cooking", rank=40, max_rank=300, category_id=9)
    a.skill_lines_changed()
    events = a.skill_events()
    assert len(events) == 1
    assert events[0]["skill"] == "Cooking"
    assert events[0]["level"] == 40


# ── ring eviction ──────────────────────────────────────────────────────────────
def test_ring_evicts_oldest_at_skill_event_cap():
    """``["skill_events"]`` is a bounded FIFO ring (``SKILL_EVENT_CAP = 1000``): committing
    one past the cap evicts the oldest, so the array holds exactly the cap and the first
    event's level is the SECOND one fired (the oldest dropped)."""
    a = load_addon()
    for level in range(1, SKILL_EVENT_CAP + 2):      # 1001 skill-ups (cap + 1)
        a.skill_up_message("Mining", level)
    events = a.skill_events()
    assert len(events) == SKILL_EVENT_CAP            # capped at 1000
    assert events[0]["level"] == 2                   # level 1 (oldest) evicted
    assert events[-1]["level"] == SKILL_EVENT_CAP + 1


# ── cross-pipeline: addon emit → real ingest parser ───────────────────────────
def test_addon_output_feeds_the_real_ingest_parser():
    """The addon's ``["skill_events"]`` emit shape feeds ``skill_events_from_chars`` directly
    (addon-logic + ingest pinned together, mirroring the group/dungeon cross-pipeline specs).
    Lazy import so this test reds with ImportError while the other specs red on the absent
    (unregistered) capture. Pins the ingest row contract: realm/name/scan_ts/skill_name/
    new_level (scan_ts == the event ts)."""
    from ironledger.ingest.capture.skill_events import skill_events_from_chars

    a = load_addon()
    a.set_time(7000)
    a.skill_up_message("Mining", 75)

    rows = skill_events_from_chars(a.db()["chars"], GAME)
    assert len(rows) == 1
    r = rows[0]
    assert (r["realm"], r["name"]) == (REALM, "Bob")
    assert r["scan_ts"] == 7000
    assert r["skill_name"] == "Mining"
    assert r["new_level"] == 75
