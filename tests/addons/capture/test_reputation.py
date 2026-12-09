"""Host-side specs for a LIVE reputation-capture recursion bug (ADR 0100/0110).

The operator hit a C-stack-overflow crash in game (4 occurrences). Root cause, confirmed
from the in-game error report:

  `handlers["UPDATE_FACTION"] = captureReputation`
      -> `captureReputation()` `pcall`s `snapshotReputation`
      -> `snapshotReputation()` calls `C_Reputation.ExpandAllFactionHeaders()`
      -> **`ExpandAllFactionHeaders()` itself fires `UPDATE_FACTION` SYNCHRONOUSLY**
      -> back to `captureReputation()` -> ... until the real C stack overflows.

`pcall` does not help: it only catches the error AFTER the stack is already gone.

Harness support (`tests/wow_addon_harness.py`):
  * `C_Reputation.GetNumFactions()`/`GetFactionDataByIndex(index)` backed by a settable
    `MOCK.factions` list.
  * A mock `C_Reputation.ExpandAllFactionHeaders()` that, by DEFAULT, re-fires
    `UPDATE_FACTION` synchronously, modelling the real client exactly. A depth limit
    (`MOCK.expandDepthLimit`) makes it `error()` past 25 re-entries rather than recursing
    forever, so an unguarded addon fails a plain call-count assertion instead of blowing
    the real stack or hanging pytest.
  * Python accessors: `set_reputation_factions`, `set_reputation_expand_refire`,
    `reputation_expand_calls` (how many times the mock header-expansion function was
    called), `reputation_snapshot_reads` (how many times `GetNumFactions` was actually
    reached, a completed snapshot CYCLE), and `reputation()`.

RED (today, the live bug — must fail for the right reason, never by hanging/crashing):
  * `test_update_faction_recursion_terminates_and_expands_exactly_once`
  * `test_recursion_guard_holds_on_player_login_seed`
  * `test_nested_reentrant_call_writes_exactly_one_snapshot`

GUARD/ratchet (pass today, must stay green once the fix lands):
  * `test_reputation_captured_correctly_on_update_faction`
  * `test_c_reputation_expands_and_captures`
  * `test_empty_faction_list_does_not_clobber_prior_snapshot` (pins the addon's own
    documented invariant at ~line 946: an empty/not-ready read must never clobber a known
    snapshot)
"""
from __future__ import annotations

from ironledger.ingest.capture.reputation import to_records
from tests.wow_addon_harness import load_addon
from tests.suite_defaults import GAME, REALM

# A representative two-group roster, matching the shape `tests/ironledger/ingest/capture/test_reputation.py`
# expects out the other end of `to_records`: two organizational headers, each grouping one
# real faction (a header itself carries no factionID/standing and is skipped from the
# emitted array — only its name is remembered as the running "group").
_ROSTER = [
    {"name": "Horde", "isHeader": True},
    {"name": "Orgrimmar", "factionID": 76, "standing": 5, "min": 3000, "max": 6000, "cur": 4200},
    {"name": "Steamwheedle Cartel", "isHeader": True},
    {"name": "Booty Bay", "factionID": 21, "standing": 6, "min": 12000, "max": 21000, "cur": 15000},
]

_EXPECTED_FACTIONS = [
    (76, "Orgrimmar", "Horde", 5, 3000, 6000, 4200, 1),
    (21, "Booty Bay", "Steamwheedle Cartel", 6, 12000, 21000, 15000, 2),
]


def test_update_faction_recursion_terminates_and_expands_exactly_once():
    """THE BUG. `ExpandAllFactionHeaders` re-fires `UPDATE_FACTION` synchronously (the mock
    default, matching the real client) — a correctly guarded addon reads it exactly ONCE
    per genuine `UPDATE_FACTION`. Must fail SAFELY: the mock's depth limit turns a runaway
    cascade into a bounded, plain call-count mismatch, never a hang or a crash."""
    a = load_addon()
    a.set_reputation_factions(_ROSTER)
    a.fire("UPDATE_FACTION")
    assert a.reputation_expand_calls() == 1


def test_recursion_guard_holds_on_player_login_seed():
    """The same guard must hold on the `PLAYER_LOGIN` seed path (`captureReputation()` is
    called directly there too, ADR 0100) — not just on a live `UPDATE_FACTION` dispatch."""
    a = load_addon()
    a.set_reputation_factions(_ROSTER)
    a.login()
    assert a.reputation_expand_calls() == 1


def test_nested_reentrant_call_writes_exactly_one_snapshot():
    """A nested re-entrant call must capture nothing extra: exactly ONE completed snapshot
    cycle (`GetNumFactions` reached), not one per level of the re-entrant cascade."""
    a = load_addon()
    a.set_reputation_factions(_ROSTER)
    a.fire("UPDATE_FACTION")
    assert a.reputation_snapshot_reads() == 1


def test_reputation_captured_correctly_on_update_faction():
    """Reputation is still captured correctly end-to-end (addon capture -> real
    `to_records` ingest parser) on a genuine `UPDATE_FACTION`, in the shape
    `tests/ironledger/ingest/capture/test_reputation.py` pins: id/name/group/standing/min/max/cur/seq, group
    inherited from the running header, seq assigned only to real (non-header) factions."""
    a = load_addon()
    a.set_reputation_factions(_ROSTER)
    a.set_time(1749760000)
    a.fire("UPDATE_FACTION")

    records = to_records(a.db()["chars"], GAME)
    assert len(records) == 1
    realm, name, ts, factions = records[0]
    assert (realm, name, ts) == (REALM, "Bob", 1749760000)
    assert factions == _EXPECTED_FACTIONS


def test_c_reputation_expands_and_captures():
    """`C_Reputation.ExpandAllFactionHeaders`/`GetNumFactions` expand and capture. Isolated
    from the recursion bug (`expand_refire=False`) since this pins the read, not the crash."""
    a = load_addon()
    a.set_reputation_expand_refire(False)
    a.set_reputation_factions(_ROSTER)
    a.fire("UPDATE_FACTION")
    assert a.reputation_expand_calls() == 1
    assert a.reputation()["factions"] == [
        {"id": 76, "name": "Orgrimmar", "group": "Horde", "standing": 5,
         "min": 3000, "max": 6000, "cur": 4200, "seq": 1},
        {"id": 21, "name": "Booty Bay", "group": "Steamwheedle Cartel", "standing": 6,
         "min": 12000, "max": 21000, "cur": 15000, "seq": 2},
    ]


def test_empty_faction_list_does_not_clobber_prior_snapshot():
    """Pins the addon's own documented invariant (comment at ~line 946): an empty
    enumeration (API not ready) must never clobber a previously captured snapshot — every
    character has at least its race/city factions, so zero factions means "not readable",
    not "none". Isolated from the recursion bug (`expand_refire=False`) since this pins the
    empty-guard, not the crash."""
    a = load_addon()
    a.set_reputation_expand_refire(False)
    a.set_reputation_factions(_ROSTER)
    a.fire("UPDATE_FACTION")
    prior = a.reputation()
    assert prior is not None and prior["factions"]

    a.set_reputation_factions([])
    a.fire("UPDATE_FACTION")
    assert a.reputation() == prior
