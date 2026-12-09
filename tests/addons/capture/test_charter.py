"""Host-side specs for the Ironledger_Capture ``["charters"]`` guild/arena petition capture
(ADRs 0312/0110).

RED phase (red-phase writer, ADR 0139): the feature does not exist yet. These drive the
**real** addon through the mock WoW client (``wow_addon_harness``) and assert on what it
writes to ``Ironledger_CaptureDB``. Under ADR 0312 the addon:

  * bumps ``SCHEMA_VERSION`` 55 -> 56;
  * registers ``PETITION_SHOW``/``PETITION_CLOSED`` STATICALLY (at load, never dynamic);
  * on ``PETITION_SHOW``, reads ``GetPetitionInfo()`` (the verified-in-game legacy
    7-value multi-return: ``petitionType, title, bodyText, maxSigs, originator,
    isOriginator, minSigs``) and opens an in-memory ``pendingCharter`` -- there is NO
    persisted scratch slot, unlike ADR 0136's ``["openRun"]`` (gotcha 4: a hard disconnect
    loses the pending record, and that is accepted);
  * a ``hooksecurefunc`` on the global ``SignPetition`` stamps ``pending.signedTs = time()``
    -- the FIRST stamp wins, and a sign with nothing pending is a silent no-op that must
    never leak onto the next charter;
  * commits the pending record -- appending a FRESH table to ``entry()["charters"]`` and
    nulling the accumulator -- on ``PETITION_CLOSED`` or ``PLAYER_LOGOUT`` (idempotent close,
    mirroring ``closeGroupSession``/``commitRun``);
  * an identity-keyed re-show (same ``petitionType``/``title``/``originator``) refreshes the
    pending record in place, keeping the ORIGINAL ``shownTs``; a differently-identified show
    commits the pending record first, then opens fresh;
  * ``bodyText`` is never captured; there is no close timestamp; ``isOriginator`` is ALWAYS
    written as a real boolean (never absent) even when every other short-return field nils;
  * ring-caps ``["charters"]`` at ``CHARTER_BUFFER_CAP = 200`` (FIFO);
  * ``C_PetitionInfo`` must never appear in the addon source -- it is nil on this client
    (verified in-game 2026-08-28).

Every spec reds for the right reason: today ``PETITION_SHOW``/``PETITION_CLOSED`` are not
registered at all, so firing them is a client-faithful no-op (``FIRE`` honours event
registration) and no charter is ever written -- ``charters()`` stays ``[]`` and the version
stays 55. A0 pins the registration itself and is the precondition every other test in this
file rests on.

Two tests (A19, A22) are GUARD-shaped even though the synthesized plan tags them RED like
every other row here: both assertions already hold true today because the mechanisms they
guard (the petition API being read at all; a reach for ``C_PetitionInfo``) simply don't
exist yet, so there is nothing to make them fail. They are authored verbatim to the plan
and must stay green once the feature lands -- see this file's agent return note for the
full explanation.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

from pathlib import Path

from tests.suite_defaults import GAME
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

_ADDON_SOURCE = (REPO_ROOT / "addons" / "Ironledger_Capture"
                 / "Ironledger_Capture.lua")

# The canonical guild charter (ADR 0312 plan §3.1). minSigs == maxSigs here deliberately
# matches the ADR's own worked example, so a second fixture (ARENA, below) is the one that
# stages max_sigs != min_sigs to catch a swapped read of GetPetitionInfo return positions
# 4 (maxSigs) and 7 (minSigs) -- the single highest-risk detail on this surface.
CANON = dict(petition_type="guild", title="Ironforge Irregulars", body_text="...",
             max_sigs=9, originator="Dequan", is_originator=False, min_sigs=9)

# A second, distinctly-shaped petition: arena (not guild), the operator's OWN charter
# (isOriginator True), and max_sigs (5) != min_sigs (2).
ARENA = dict(petition_type="arena", title="Sunwalkers", body_text="...",
             max_sigs=5, originator="Bob", is_originator=True, min_sigs=2)


# ── static registration (precondition for everything below) ──────────────────
def test_petition_events_registered_at_load_and_survive_a_dungeon_run():
    """PETITION_SHOW/PETITION_CLOSED are STATIC events: registered at addon load, and still
    registered before, during, and after a dungeon run (mirrors the always-on
    GROUP_ROSTER_UPDATE registration proof in test_addon_group.py). FIRE no-ops on an
    unregistered event, so this is the precondition every other test here rests on."""
    a = load_addon()
    assert a.is_registered("PETITION_SHOW") is True
    assert a.is_registered("PETITION_CLOSED") is True
    a.enter_instance(43)
    a.fire("PLAYER_ENTERING_WORLD")
    assert a.is_registered("PETITION_SHOW") is True
    assert a.is_registered("PETITION_CLOSED") is True
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")
    assert a.is_registered("PETITION_SHOW") is True
    assert a.is_registered("PETITION_CLOSED") is True


def test_schema_version_is_current_after_a_charter_commits():
    """Ratchet pin on the addon's live SCHEMA_VERSION (ADR 0312 bumps 55 -> 56). A committed
    charter creates the DB so the top-level ["v"] is observable."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.petition_closed()
    assert a.db().get("v") == SCHEMA_VERSION


# ── open/commit shape ──────────────────────────────────────────────────────────
def test_open_edge_writes_nothing_to_savedvariables():
    """The accumulator holds the pending record in memory only; ``["charters"]`` gets the
    entry only at commit (close). The open edge writes nothing -- no ``charters`` key
    appears, no scratch key of any kind, the character's key set is byte-for-byte
    unchanged -- then close writes exactly one entry."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    before_keys = set(a.char().keys())
    a.petition_show()
    assert a.charters() == []
    assert set(a.char().keys()) == before_keys
    a.petition_closed()
    assert len(a.charters()) == 1


def test_show_sign_close_commits_one_signed_record():
    """show@1000, sign@1042, close@1100 -> exactly one entry, WHOLE-DICT equal to the
    canonical shape (proves no bodyText, no scratch keys, and positions 4/7 are not
    swapped)."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1042)
    a.sign_petition()
    a.set_time(1100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0] == {
        "shownTs": 1000, "signedTs": 1042, "petitionType": "guild",
        "title": "Ironforge Irregulars", "originator": "Dequan",
        "isOriginator": False, "minSigs": 9, "maxSigs": 9,
    }


def test_show_close_without_signing_commits_with_no_signed_ts():
    """An unsigned charter still commits at close, but ``signedTs`` is ABSENT (Lua cannot
    store nil in a table -- an unsigned record represents itself by omitting the key)."""
    a = load_addon()
    a.set_time(2000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(2100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0]["shownTs"] == 2000
    assert "signedTs" not in charters[0]


def test_logout_commits_a_signed_charter_left_open():
    """PLAYER_LOGOUT commits a still-open, signed charter (mirrors closeGroupSession's
    teardown anchor)."""
    a = load_addon()
    a.set_time(3000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(3030)
    a.sign_petition()
    a.set_time(3900)
    a.logout()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0]["signedTs"] == 3030


def test_logout_commits_an_unsigned_charter_left_open():
    """PLAYER_LOGOUT also commits a still-open, UNSIGNED charter -- no ``signedTs``."""
    a = load_addon()
    a.set_time(4000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(4600)
    a.logout()
    charters = a.charters()
    assert len(charters) == 1
    assert "signedTs" not in charters[0]


def test_logout_after_a_close_commits_nothing_more():
    """A normal close already committed the charter; a later PLAYER_LOGOUT is a no-op --
    idempotent teardown, like closeDeathWith/commitRun/closeGroupSession."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1010)
    a.sign_petition()
    a.set_time(1020)
    a.petition_closed()
    a.set_time(1500)
    a.logout()
    assert len(a.charters()) == 1


def test_close_after_a_logout_commit_writes_no_second_row():
    """The reverse ordering: PLAYER_LOGOUT commits first; a later PETITION_CLOSED (nothing
    pending) writes no second row."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1010)
    a.sign_petition()
    a.set_time(1500)
    a.logout()
    a.set_time(1600)
    a.petition_closed()
    assert len(a.charters()) == 1


def test_repeated_close_is_idempotent():
    """Firing PETITION_CLOSED repeatedly with nothing (re)opened commits exactly once."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    a.set_time(1101)
    a.petition_closed()
    a.set_time(1102)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0]["shownTs"] == 1000


def test_a_sign_after_the_close_does_not_mutate_the_committed_record():
    """``commit`` MUST null the accumulator before appending, and MUST append a FRESH
    table, so a post-commit sign cannot reach the already-committed row. Catches appending
    the accumulator table itself and then stamping it, which would corrupt an
    already-ingested row."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    a.set_time(1200)
    a.sign_petition()
    charters = a.charters()
    assert len(charters) == 1
    assert "signedTs" not in charters[0]


def test_a_sign_with_no_pending_record_writes_nothing_and_does_not_leak_forward():
    """A sign with no pending record is a NO-OP: PETITION_SHOW is the sole record-opening
    signal, so a hook firing with nothing open must not fabricate a record. The remembered
    stamp must also not leak onto the NEXT charter."""
    a = load_addon()
    a.set_time(500)
    a.sign_petition()
    assert a.charters() == []
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert "signedTs" not in charters[0]


def test_two_complete_cycles_produce_independent_records():
    """A signed guild cycle then an unsigned ARENA cycle (isOriginator True, min_sigs=2,
    max_sigs=5) -> two whole-dict-exact entries; the second must not inherit the first's
    signedTs, title, originator or flag."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1010)
    a.sign_petition()
    a.set_time(1020)
    a.petition_closed()
    a.set_time(2000)
    a.set_petition(**ARENA)
    a.petition_show()
    a.set_time(2100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 2
    first, second = charters
    assert first == {
        "shownTs": 1000, "signedTs": 1010, "petitionType": "guild",
        "title": "Ironforge Irregulars", "originator": "Dequan",
        "isOriginator": False, "minSigs": 9, "maxSigs": 9,
    }
    assert second == {
        "shownTs": 2000, "petitionType": "arena", "title": "Sunwalkers",
        "originator": "Bob", "isOriginator": True, "minSigs": 2, "maxSigs": 5,
    }


def test_a_re_shown_same_charter_refreshes_rather_than_opening_a_second():
    """Identity-keyed re-show: the SAME (petitionType, title, originator) shown again while
    still open refreshes in place, keeping the FIRST shownTs (0108/0128's own re-show
    resolution: key on the transition, not the raw event)."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1005)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1010)
    a.sign_petition()
    a.set_time(1020)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0]["shownTs"] == 1000
    assert charters[0]["signedTs"] == 1010


def test_a_different_charter_shown_before_close_commits_the_first_then_opens_the_second():
    """A DIFFERENTLY-identified charter shown before the first closes commits the first
    (unsigned) and opens the second fresh."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1500)
    a.set_petition(**ARENA)
    a.petition_show()
    a.set_time(1600)
    a.sign_petition()
    a.set_time(1700)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 2
    a_row, b_row = charters
    assert a_row["shownTs"] == 1000
    assert "signedTs" not in a_row
    assert b_row["shownTs"] == 1500
    assert b_row["signedTs"] == 1600


def test_a_second_sign_keeps_the_first_stamp():
    """First sign stamp wins: a double-click is a repeat of one act (D3)."""
    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1010)
    a.sign_petition()
    a.set_time(1013)
    a.sign_petition()
    a.set_time(1100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0]["signedTs"] == 1010


def test_own_charter_is_captured_and_flagged():
    """The player's own charter is captured faithfully and flagged True (gotcha 2) -- it is
    still not a signing, so no signedTs."""
    a = load_addon()
    own = dict(CANON, is_originator=True)
    a.set_time(1000)
    a.set_petition(**own)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    assert charters[0]["isOriginator"] is True
    assert "signedTs" not in charters[0]


# ── defensive: unreadable / degraded GetPetitionInfo ──────────────────────────
def test_petition_show_with_unreadable_info_writes_nothing():
    """GetPetitionInfo() returning nil (no petition staged) at PETITION_SHOW writes
    nothing -- no error, no phantom entry.

    NOTE (right-reason-red discovery): this also already passes today for the same
    reason as test_petition_api_absent_is_a_silent_no_op above -- PETITION_SHOW isn't
    registered yet, so firing it is a no-op regardless of what GetPetitionInfo would
    return. GUARD-shaped; must remain true once PETITION_SHOW is handled."""
    a = load_addon()
    a.set_time(1000)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    assert a.charters() == []


def test_petition_show_with_a_short_return_nils_the_missing_fields():
    """A SHORT GetPetitionInfo() multi-return (only petitionType/title populated) leaves the
    rest of the fields ABSENT -- never 0, never ''."""
    a = load_addon()
    a.set_petition_arity(2)
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    charters = a.charters()
    assert len(charters) == 1
    entry = charters[0]
    assert entry["petitionType"] == "guild"
    assert entry["title"] == "Ironforge Irregulars"
    for key in ("originator", "maxSigs", "minSigs", "isOriginator"):
        assert key not in entry


def test_petition_api_absent_is_a_silent_no_op():
    """A client build lacking the petition-read API entirely: show/close/logout all no-op
    silently -- no error, nothing written.

    NOTE (right-reason-red discovery): with today's addon this holds even before ADR 0312
    lands, because PETITION_SHOW/PETITION_CLOSED are not yet registered at all -- the same
    "no-op, nothing written" outcome the plan asks for is already the observed behaviour.
    Authored verbatim to the plan; this is a GUARD-shaped assertion (must remain true once
    the API-absent guard is implemented) rather than one that reds today. See this file's
    module docstring and the agent return note."""
    a = load_addon()
    a.petition_api_absent()
    a.set_time(1000)
    a.petition_show()
    a.set_time(1100)
    a.petition_closed()
    a.set_time(1200)
    a.logout()
    assert a.charters() == []


def test_committed_array_is_append_only_in_commit_order():
    """Three cycles at 1000/2000/3000 (the middle one signed) append in commit order with
    raw 1-based keys {1,2,3}."""
    a = load_addon()
    for show_ts, sign_ts in ((1000, None), (2000, 2010), (3000, None)):
        a.set_time(show_ts)
        a.set_petition(**CANON)
        a.petition_show()
        if sign_ts is not None:
            a.set_time(sign_ts)
            a.sign_petition()
        a.set_time(show_ts + 100)
        a.petition_closed()
    raw = a.char()["charters"]
    assert set(raw.keys()) == {1, 2, 3}
    assert [raw[k]["shownTs"] for k in sorted(raw)] == [1000, 2000, 3000]


def test_ring_evicts_the_oldest_at_charter_buffer_cap():
    """``["charters"]`` is a bounded ring (CHARTER_BUFFER_CAP = 200, FIFO): the 201st
    committed charter evicts the oldest."""
    a = load_addon()
    t = 1000
    last_shown = None
    for _ in range(201):
        a.set_time(t)
        a.set_petition(**CANON)
        a.petition_show()
        a.set_time(t + 10)
        a.petition_closed()
        last_shown = t
        t += 100
    charters = a.charters()
    assert len(charters) == 200
    assert charters[0]["shownTs"] == 1100          # 1000 (the oldest) evicted
    assert charters[-1]["shownTs"] == last_shown   # the newest


# ── GUARD: the modern namespace this client lacks must never be reached for ──
def test_addon_never_reaches_for_C_PetitionInfo():
    """[GUARD] C_PetitionInfo is nil on this client (ADR 0312, verified in-game
    2026-08-28). Strip `--` line comments and assert the addon source never reaches for
    it, so a later refactor cannot "modernize" into a namespace this client does not have
    -- the ADR 0300 defect, made executable and permanent.

    NOTE (right-reason-red discovery): this already passes today, since the addon has no
    petition code of any shape yet. It is a standing invariant (mirrors
    test_addon_source_contains_no_forbidden_write_calls in test_addon_actionbars.py) and
    must stay green after green-phase lands it, not a test that reds now."""
    stripped_lines = []
    for line in _ADDON_SOURCE.read_text().splitlines():
        idx = line.find("--")
        stripped_lines.append(line[:idx] if idx != -1 else line)
    source = "\n".join(stripped_lines)
    assert "C_PetitionInfo" not in source


# ── cross-pipeline: addon emit -> real ingest parser ──────────────────────────
def test_addon_output_feeds_the_real_ingest_parser():
    """The addon's ``["charters"]`` emit shape feeds ``charters_from_chars`` directly
    (addon-logic + ingest pinned together, mirroring the group/dungeon cross-pipeline
    specs). Lazy import so this test reds with ImportError while every other spec in this
    file reds on the absent feature."""
    from ironledger.ingest.capture.charter import charters_from_chars

    a = load_addon()
    a.set_time(1000)
    a.set_petition(**CANON)
    a.petition_show()
    a.set_time(1010)
    a.sign_petition()
    a.set_time(1020)
    a.petition_closed()
    a.set_time(2000)
    a.set_petition(**ARENA)
    a.petition_show()
    a.set_time(2100)
    a.petition_closed()

    rows = charters_from_chars(a.db()["chars"], GAME)
    assert len(rows) == 2
    signed, unsigned = rows
    assert signed["scan_ts"] == 1000
    assert signed["signed_ts"] == 1010
    assert unsigned["scan_ts"] == 2000
    assert unsigned["signed_ts"] is None
    for r in rows:
        assert isinstance(r["is_originator"], int)
    assert signed["is_originator"] == 0
    assert unsigned["is_originator"] == 1
    assert signed["petition_type"] == "guild"
    assert unsigned["petition_type"] == "arena"
