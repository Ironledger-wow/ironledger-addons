"""Host-side specs for the Ironledger_Capture spell-learn capture (ADRs 0113/0110/0158).

ADR 0158 cutover (test-designer RED): the `["trainerSpend"]` SECTION is RETIRED — trainer
spend is now ingested from Journalator's richer `TrainingCosts` (trainer/service identity),
so the addon must STOP emitting `["trainerSpend"]`. The **spell-learn** ledger
(`["spellLearns"]`) STAYS WHOLE (it captures quest/item learns Journalator's spend log can't),
INCLUDING the trainer-frame-open source heuristic — so the `TRAINER_SHOW`/`TRAINER_CLOSED`
bracket (the `trainerOpen` flag) must SURVIVE to keep `source="trainer"` working; only the
trainerSpend money-diff write goes. These specs drive the **real, unmodified** addon through
the mock WoW client (`wow_addon_harness`) and assert that, after the same trainer-purchase
scenario the old spend tests fired, NO `["trainerSpend"]` section is emitted, while every
spell-learn assertion still holds.

RED against the CURRENT addon: it STILL writes `["trainerSpend"]` on a money-diff trainer
session (Ironledger_Capture.lua `onTrainerClosed`), so each "no trainerSpend section" assertion
reds now; green-phase deletes the trainerSpend write (keeping the bracket flag + the whole
spell-learn ledger) and they flip green.

Original ADR 0113 pins, for the addon (spell-learn half UNCHANGED by 0158):

  * **Spell learns** — register `LEARNED_SPELL_IN_SKILL_LINE` (ADR 0358 retired
    `LEARNED_SPELL_IN_TAB`, which no measured client knows). On each fire, resolve name+rank
    synchronously via the addon's spell resolver (`C_Spell.GetSpellInfo(id)`'s name and
    `C_Spell.GetSpellSubtext(id)`'s rank), and stamp `source = "trainer"` IF a trainer frame is currently open
    (between `TRAINER_SHOW` and `TRAINER_CLOSED`), else `"unknown"`. Append a pure
    `log[#log+1]` entry `{ts, spellId, name, rank, source}` — NEVER coalesced on equal ts
    (gotcha 2: a multi-service session fires several in one second; each is its own entry).
  * **Trainer-frame bracket (kept for the spell-learn source heuristic ONLY)** — the
    `TRAINER_SHOW`/`TRAINER_CLOSED` handlers still set/clear the `trainerOpen` flag so a learn
    fired inside the bracket stamps `source="trainer"`. ADR 0158 retires only the
    `["trainerSpend"]` money-diff WRITE inside `TRAINER_CLOSED`; the bracket flag stays.

This file ALSO closes the loop end-to-end (ADR 0110): it feeds the addon-emitted char
section straight into the real ingest parser `spell_learns_from_chars`, asserting
addon-logic + ingest agree. (The sibling `training_spend_from_chars` round-trip was
retired by ADR 0158 along with the character_training_spend table — see the note where
Case 15 used to be.)
"""
from __future__ import annotations

import pytest

from tests.suite_defaults import GAME
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


def _stage_spell(a, spell_id, name, rank):
    """Stage a spell on the resolver's C_Spell accessors (ADR 0334 D3)."""
    a.set_spell_modern(spell_id, name)
    a.set_spell_subtext_modern(spell_id, rank)


def _boot():
    """Boot the addon with a player unit present (the minimum a capture path needs: entry()
    reads realm/name/class to key the SavedVariables row). Mirrors the levelup/session
    suites — drive events directly rather than firing PLAYER_LOGIN."""
    return load_addon()


# ── schema version + registration ───────────────────────────────────────────

def test_schema_version_is_current_after_capture():
    """Case 1 — after any capture the emitted DB carries the addon's live SCHEMA_VERSION.
    This ADR (0113) bumped 19→20; later facet ADRs advance it further (0133 → 21,
    0117 → 22, 0145 → 23, 0114 death capture → 24, 0160 narrow loot/quest → 25), so this pin
    tracks the current value (25)."""
    a = _boot()
    a.set_time(1000)
    _stage_spell(a, 1180, "Daggers", "")
    a.learn_spell(1180)              # any capture creates the DB
    assert a.db()["v"] == SCHEMA_VERSION   # derived from the addon SCHEMA_VERSION (single source of truth)


@pytest.mark.parametrize("client", ["forever"])
def test_learned_spell_in_skill_line_is_registered_and_the_tab_event_is_not(client):
    """Case 2 (ADR 0358 D1) - the addon registers LEARNED_SPELL_IN_SKILL_LINE on every
    client and no longer registers the retired LEARNED_SPELL_IN_TAB."""
    a = load_addon(client=client)
    assert a.is_registered("LEARNED_SPELL_IN_SKILL_LINE") is True
    assert a.is_registered("LEARNED_SPELL_IN_TAB") is False


def test_schema_version_is_bumped_past_79_for_adr_0358():
    """ADR 0358 D5: the trigger change bumps the addon SCHEMA_VERSION (HEAD at plan time: 79)."""
    assert SCHEMA_VERSION >= 80


def test_trainer_show_and_closed_handlers_are_registered():
    """Case 3 — the addon registers both ends of the trainer-spend bracket."""
    a = _boot()
    assert a.is_registered("TRAINER_SHOW") is True
    assert a.is_registered("TRAINER_CLOSED") is True


# ── spell learns: name/rank resolution + source heuristic ────────────────────

def test_learn_outside_trainer_appends_one_entry_source_unknown():
    """Case 4 — a learn with NO trainer frame open appends ONE entry with the resolved
    name+rank and source="unknown" (gotcha 1: trainer-frame-open is the only reliable
    source signal; otherwise unknown)."""
    a = _boot()
    a.set_time(7777)
    _stage_spell(a, 1349, "Sinister Strike", "Rank 2")
    a.learn_spell(1349)
    learns = a.spell_learns()
    assert len(learns) == 1
    e = learns[0]
    assert e["spellId"] == 1349
    assert e["name"] == "Sinister Strike"
    assert e["rank"] == "Rank 2"
    assert e["source"] == "unknown"
    assert e["ts"] == 7777              # ts = current time()


def test_learn_while_trainer_open_stamps_source_trainer():
    """Case 5 — a learn fired BETWEEN TRAINER_SHOW and TRAINER_CLOSED stamps
    source="trainer" (the frame-open heuristic; gotcha 1)."""
    a = _boot()
    a.set_time(1000)
    a.set_money(1000)
    _stage_spell(a, 1180, "Daggers", "")
    a.trainer_show()                   # frame open
    a.learn_spell(1180)
    e = a.spell_learns()[-1]
    assert e["source"] == "trainer"


def test_learn_after_trainer_closed_reverts_to_unknown():
    """Case 5b — once the trainer frame closes, a subsequent learn is no longer attributed
    to the trainer (the bracket is closed) → source="unknown". Pins that the frame-open
    flag is cleared on TRAINER_CLOSED."""
    a = _boot()
    a.set_time(1000)
    a.set_money(1000)
    _stage_spell(a, 1180, "Daggers", "")
    _stage_spell(a, 2018, "Blacksmithing", "")
    a.trainer_show()
    a.trainer_closed()                 # bracket closes
    a.learn_spell(2018)                # learned later, not at this trainer
    e = a.spell_learns()[-1]
    assert e["source"] == "unknown"


def test_two_distinct_learns_same_second_are_two_entries_not_coalesced():
    """Case 6 — gotcha 2: two learns (distinct spellIds) at the SAME time() second are a
    PURE append → two entries, NOT coalesced (the host-side PK is on spell_id, so both
    must survive as distinct entries). Contrast the session facet's same-ts overwrite."""
    a = _boot()
    a.set_time(1000)
    a.set_money(1000)
    _stage_spell(a, 1349, "Sinister Strike", "Rank 2")
    _stage_spell(a, 1776, "Gouge", "Rank 1")
    a.trainer_show()
    a.learn_spell(1349)
    a.learn_spell(1776)                # same time() second, next frame
    learns = a.spell_learns()
    assert len(learns) == 2
    assert [e["spellId"] for e in learns] == [1349, 1776]
    assert [e["ts"] for e in learns] == [1000, 1000]   # shared ts, NOT collapsed


def test_learn_with_empty_rank_resolves_empty_string():
    """Case 7 — a rankless ability (GetSpellSubtext returns "") carries rank "" in the
    entry, distinct from a nil rank (the resolver passes the subtext through)."""
    a = _boot()
    a.set_time(1000)
    _stage_spell(a, 1180, "Daggers", "")
    a.learn_spell(1180)
    assert a.spell_learns()[-1]["rank"] == ""


# ── trainerSpend section RETIRED (ADR 0158): the money-diff bracket no longer writes ──
# These drive the EXACT trainer-purchase scenarios the old spend tests fired, and assert
# the addon emits NO `["trainerSpend"]` section. Each REDs against the CURRENT addon (it
# still writes the section in `onTrainerClosed`); green-phase deletes that write and they
# flip green. The trainer-frame bracket flag SURVIVES — proven by the spell-learn source
# tests above (`test_learn_while_trainer_open_stamps_source_trainer`), which stay green.

def test_trainer_purchase_emits_no_trainer_spend_section():
    """Case 8 (flipped) — the motivating capture: money 1000 at TRAINER_SHOW, buy a service,
    money drops to 800, TRAINER_CLOSED. Under ADR 0158 this records NOTHING: no
    `["trainerSpend"]` section, no spend rows. Reds now (the current addon writes one
    {copper=200} row)."""
    a = _boot()
    a.set_time(2000)
    a.set_money(1000)
    a.set_trainer_service(1, "Sinister Strike")
    a.trainer_show()                   # openMoney = 1000
    a.buy_trainer_service(1)           # service hook (if still installed) is harmless
    a.set_money(800)                   # the purchase moved money
    a.trainer_closed()                 # OLD: copper = 200 row; NEW: nothing
    assert a.trainer_spends() == []
    assert "trainerSpend" not in a.char()


def test_zero_and_real_spend_neither_emits_trainer_spend_section():
    """Case 9/9b/10/12 (flipped + consolidated) — a zero-spend visit, a bare close, a
    real-money-drop visit, and a no-service-hook visit: NONE of these now produce a
    `["trainerSpend"]` row. Drives the full mix the retired spend logic distinguished, then
    asserts the section never appears. Reds now (the real-spend visits each wrote a row)."""
    a = _boot()
    a.set_money(1000)

    # zero-spend visit (money unchanged)
    a.set_time(2000)
    a.trainer_show()
    a.trainer_closed()

    # bare close, no preceding show
    a.set_time(2500)
    a.trainer_closed()

    # real 100-copper spend visit
    a.set_time(3000)
    a.trainer_show()
    a.set_money(900)
    a.trainer_closed()

    # a second real spend visit, no BuyTrainerService hook fired (service unknown)
    a.set_time(4000)
    a.trainer_show()
    a.set_money(700)
    a.trainer_closed()

    assert a.trainer_spends() == []
    assert "trainerSpend" not in a.char()


# ── multi-service session: NO spend row, every learn STILL captured (gotcha 2) ────

def test_multi_service_session_no_spend_section_but_every_learn_captured():
    """Case 11 (flipped) — a session that trains TWO services (two BuyTrainerService + two
    LEARNED_SPELL_IN_SKILL_LINE in the SAME mock second) now records NO `["trainerSpend"]` row,
    but STILL captures BOTH spellLearns (the kept ledger). This pins ADR 0158's split: the
    spend write is gone, the learn ledger is untouched. Reds now (the current addon also
    writes one trainerSpend row)."""
    a = _boot()
    a.set_time(3000)
    a.set_money(1000)
    a.set_trainer_service(1, "Sinister Strike")
    a.set_trainer_service(2, "Gouge")
    _stage_spell(a, 1349, "Sinister Strike", "Rank 2")
    _stage_spell(a, 1776, "Gouge", "Rank 1")

    a.trainer_show()                   # openMoney = 1000
    a.buy_trainer_service(1)
    a.learn_spell(1349)
    a.buy_trainer_service(2)
    a.learn_spell(1776)
    a.set_money(400)                   # total session cost 600 — but no longer recorded
    a.trainer_closed()

    # trainerSpend section is gone …
    assert a.trainer_spends() == []
    assert "trainerSpend" not in a.char()

    # … while the spell-learn ledger is fully intact (BOTH learns, source="trainer").
    learns = a.spell_learns()
    assert [e["spellId"] for e in learns] == [1349, 1776]
    assert all(e["source"] == "trainer" for e in learns)


# ── append-only ring is bounded; no same-second coalescing ───────────────────

def test_spell_learn_log_is_append_only_no_same_second_coalesce():
    """Case 13 — the section is a pure-append ring: two distinct learns in one second are
    TWO entries (no coalescing). A CAP exists conceptually (the addon bounds the ring) but
    we deliberately do NOT pin the constant — only the pure-append, no-coalesce contract."""
    a = _boot()
    a.set_time(5000)
    _stage_spell(a, 100, "A", "Rank 1")
    _stage_spell(a, 200, "B", "Rank 1")
    a.learn_spell(100)
    a.learn_spell(200)
    learns = a.spell_learns()
    assert len(learns) == 2
    assert [e["spellId"] for e in learns] == [100, 200]


# ── round-trip: addon emission feeds the real ingest parsers (ADR 0110) ──────

def test_round_trip_spell_learns_into_ingest_parser():
    """Case 14 — feed the addon-emitted char section straight into the real ingest parser
    `spell_learns_from_chars` and assert the parsed rows match what the addon wrote (addon
    logic + ingest pinned together). The import REDs with ImportError until the implementer
    writes backend/ironledger/ingest/capture/training.py — the right-reason red, exactly like test_addon_levelup."""
    from ironledger.ingest.capture.training import spell_learns_from_chars

    a = _boot()
    a.set_time(1000)
    a.set_money(1000)
    _stage_spell(a, 1349, "Sinister Strike", "Rank 2")
    _stage_spell(a, 1776, "Gouge", "Rank 1")
    a.trainer_show()
    a.learn_spell(1349)
    a.learn_spell(1776)

    rows = spell_learns_from_chars(a.db().get("chars", {}), GAME)
    assert [(r["spell_id"], r["spell_name"], r["spell_rank"], r["source"]) for r in rows] == [
        (1349, "Sinister Strike", "Rank 2", "trainer"),
        (1776, "Gouge", "Rank 1", "trainer"),
    ]
    assert all(r["scan_ts"] == 1000 for r in rows)


# Case 15 (round-trip of the addon-emitted trainerSpend into `training_spend_from_chars`)
# was REMOVED by ADR 0158: that ingest parser is retired with the character_training_spend
# table. The addon still EMITS the ["trainerSpend"] section (its Lua is untouched by this
# slice); its emission is covered by the trainerSpend addon-capture tests above. The spend
# query now sources journal_training (see tests/ironledger/query/layer/character/test_training.py).


# ── ADR 0358: the learn is read from LEARNED_SPELL_IN_SKILL_LINE ─────────────

ENTRY_KEYS = {"ts", "spellId", "name", "rank", "source"}
CLIENTS = ["forever"]


@pytest.mark.parametrize("client", CLIENTS)
def test_payload_maps_onto_the_existing_entry_without_the_extra_arguments(client):
    """Case 3 (D3) - skillLineIndex and isGuildPerkSpell are not stored."""
    a = load_addon(client=client)
    a.set_time(4000)
    _stage_spell(a, 1455, "Mark of the Wild", "Rank 2")
    a.learn_spell(1455, 3, False)
    learns = a.spell_learns()
    assert len(learns) == 1
    assert set(learns[0]) == ENTRY_KEYS
    assert learns[0]["spellId"] == 1455
    assert learns[0]["source"] == "unknown"


def test_a_guild_perk_learn_is_still_recorded_with_the_same_shape():
    """Case 4 (R1) - isGuildPerkSpell true is not a filter."""
    a = _boot()
    _stage_spell(a, 1455, "Mark of the Wild", "Rank 2")
    a.learn_spell(1455, 2, True)
    learns = a.spell_learns()
    assert len(learns) == 1
    assert set(learns[0]) == ENTRY_KEYS


@pytest.mark.parametrize("make", [
    lambda a: None,
    lambda a: "1455",
    lambda a: a.lua.table(),
    lambda a: True,
], ids=["nil", "numeric-string", "table", "boolean"])
def test_a_non_number_spell_id_writes_nothing_and_raises_nothing(make):
    """Case 5 (R2 / D3) - a nil or non-number spellID is ignored."""
    a = _boot()
    a.learn_spell(make(a))
    assert a.spell_learns() == []
    assert a.error_handler_calls() == []


def test_two_trainer_shows_then_one_close_leave_the_bracket_closed():
    """Case 6 (R4) - the bracket is a flag, not a counter."""
    a = _boot()
    _stage_spell(a, 1180, "Daggers", "")
    a.trainer_show()
    a.trainer_show()
    a.trainer_closed()
    a.learn_spell(1180)
    assert a.spell_learns()[-1]["source"] == "unknown"


def test_trainer_closed_without_show_is_harmless():
    """Case 6b - TRAINER_CLOSED with no SHOW leaves the next learn "unknown", no error."""
    a = _boot()
    _stage_spell(a, 1180, "Daggers", "")
    a.trainer_closed()
    a.learn_spell(1180)
    assert a.spell_learns()[-1]["source"] == "unknown"
    assert a.error_handler_calls() == []


def test_measured_druid_session_is_three_trainer_entries_not_coalesced():
    """Case 7 - Forever 69913: three rank-2 learns in one second inside one trainer visit."""
    a = load_addon(client="forever", player_level=9)
    a.set_time(5000)
    _stage_spell(a, 5232, "Mark of the Wild", "Rank 2")
    _stage_spell(a, 8924, "Moonfire", "Rank 2")
    _stage_spell(a, 1058, "Rejuvenation", "Rank 2")
    a.trainer_show()
    for sid in (5232, 8924, 1058):
        a.learn_spell(sid, 2, False)
    a.trainer_closed()
    learns = a.spell_learns()
    assert [e["spellId"] for e in learns] == [5232, 8924, 1058]
    assert all(e["source"] == "trainer" for e in learns)
    assert [e["ts"] for e in learns] == [5000, 5000, 5000]


def test_a_talent_granted_learn_outside_a_trainer_is_recorded_unknown():
    """Case 8 - measured: Amplify Curse (18288) granted by a talent point."""
    a = load_addon(client="forever")
    _stage_spell(a, 18288, "Amplify Curse", "")
    a.learn_spell(18288, 2, False)
    learns = a.spell_learns()
    assert len(learns) == 1
    assert learns[0]["spellId"] == 18288
    assert learns[0]["source"] == "unknown"


@pytest.mark.parametrize("client", CLIENTS)
def test_login_reload_and_ding_never_synthesize_a_learn(client):
    """Case 9 - the addon writes a learn only from the learn event."""
    a = load_addon(client=client)
    a.login()
    a.player_entering_world()
    a.level_up(22)
    a.flush_timers()
    assert a.spell_learns() == []


def test_name_and_rank_resolve_from_the_modern_c_spell_arm_on_forever():
    """Case 10 - synchronous C_Spell resolution; an empty subtext is rank ""."""
    a = load_addon(client="forever")
    a.set_spell_modern(5187, "Healing Touch", icon_id=136048)
    a.set_spell_subtext_modern(5187, "Rank 2")
    a.set_spell_modern(5188, "Rejuvenation")
    a.set_spell_subtext_modern(5188, "")
    a.learn_spell(5187)
    a.learn_spell(5188)
    learns = a.spell_learns()
    assert (learns[0]["name"], learns[0]["rank"]) == ("Healing Touch", "Rank 2")
    assert (learns[1]["name"], learns[1]["rank"]) == ("Rejuvenation", "")


def test_round_trip_on_forever_feeds_the_unchanged_ingest_parser():
    """Case 12 - entries written on Forever parse into the expected rows."""
    from ironledger.ingest.capture.training import spell_learns_from_chars

    a = load_addon(client="forever")
    a.set_time(1000)
    _stage_spell(a, 5232, "Mark of the Wild", "Rank 2")
    _stage_spell(a, 8924, "Moonfire", "Rank 2")
    a.trainer_show()
    a.learn_spell(5232)
    a.learn_spell(8924)
    rows = spell_learns_from_chars(a.db().get("chars", {}), GAME)
    assert [(r["spell_id"], r["spell_name"], r["spell_rank"], r["source"]) for r in rows] == [
        (5232, "Mark of the Wild", "Rank 2", "trainer"),
        (8924, "Moonfire", "Rank 2", "trainer"),
    ]
