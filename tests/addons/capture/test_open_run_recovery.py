"""Host-side specs for persisting the open dungeon run across disconnect (ADR 0136).

ADR 0136 extends the ADR 0108 dungeon-run state machine so a run that was open when the
client crashed / reloaded / raced its close logic is not silently LOST. The addon mirrors
the live ``openRun`` into a write-through ``["openRun"]`` SavedVariables scratch slot as it
mutates (open / roster refresh / kill census), clears that slot on any clean close, and at
the NEXT ``PLAYER_LOGIN`` recovers a leftover slot:

  * still inside the SAME instance  -> RESTORE the run into memory and let it close normally
    later, keeping its ORIGINAL enteredTs + pre-crash roster/kills;
  * elsewhere / not in that instance -> commit it as a closed ``["dungeons"]`` row with the
    ``leftTs`` key OMITTED (unknown close -> ``duration_sec`` NULL), then clear the slot.

These drive the REAL, unmodified addon through the ADR 0110 lupa harness (``wow_addon_harness``)
and assert on what it writes to ``Ironledger_CaptureDB`` — a run is only proven "survived" by
booting the addon, opening a run, calling ``reload()`` (which resets every addon file-local,
dropping the in-memory ``openRun``, while the SavedVariables + world state persist exactly as
a real reload leaves them), and reading back the recovered run. Recovered rows are also fed
through the real ingest parser (``dungeons_from_chars``) so addon-logic + ingest stay pinned
together (the NULL-``left_ts`` / NULL-``duration_sec`` shape ADR 0108 already models).

Reuses the ADR 0108 dungeon spec's helpers (``_members`` / ``_kills``) and the same ingest parser, so the two specs agree on shape.
"""
from __future__ import annotations


from tests.addons.capture.test_dungeon import _members, _kills
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import REALM, REALM_ID

# The player load_addon() seats as "player" — its GUID is the self-member in every run.
SELF_GUID = f"Player-{REALM_ID}-0000A"  # the harness's default player
PRIEST_GUID = "Player-4395-B"


def _runs(a, realm: str = REALM, name: str = "Bob") -> dict:
    """The committed ``["dungeons"]`` runs as a 1-indexed dict, or ``{}`` when the section is
    unwritten. Returning ``{}`` (never raising) keeps a feature-missing red a clean *assertion*
    failure — ``len(_runs(a)) == 1`` fails loudly rather than a NoneType subscript error."""
    raw = a.char(realm, name).get("dungeons")
    return raw if isinstance(raw, dict) else {}


def _open(a, instance_id: int = 43, name: str = "Wailing Caverns", ts: int = 1000) -> None:
    """Open a dungeon run: set the clock, enter the instance, and fire the entering-world edge
    the ADR 0108 state machine opens the run on (mirrors the dungeon spec's ``_full_run``)."""
    a.set_time(ts)
    a.enter_instance(instance_id, name)
    a.fire("PLAYER_ENTERING_WORLD")


def _clean_close(a, ts: int) -> None:
    """The clean-close edge: leave the instance and fire the entering-world edge that commits
    the open run (the normal ADR 0108 close path)."""
    a.set_time(ts)
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")


# ── A. write-through populates a recoverable slot (black-box: reload -> recover) ──
def test_write_through_seeds_slot_on_open():  # [RED]
    a = load_addon()
    _open(a, 43, "Wailing Caverns", ts=1000)     # PEW opens the run; write-through seeds the slot
    a.reload()                                    # in-memory openRun lost; only the SV slot can save it
    a.leave_instance()                            # MOCK now out of the instance
    a.login()                                     # PLAYER_LOGIN recovers the orphan
    runs = _runs(a)
    assert len(runs) == 1                         # the recovered run
    r = runs[1]
    assert (r["id"], r["name"], r["enteredTs"]) == (43, "Wailing Caverns", 1000)
    assert "leftTs" not in r                      # unknown close -> left_ts NULL
    assert [m["guid"] for m in _members(r)] == [SELF_GUID]   # just self
    assert _kills(r) == []
    assert a.open_run_slot() is None              # slot cleared after recovery


def test_write_through_captures_mid_run_roster_join():  # [RED]
    a = load_addon()
    _open(a, 43, ts=1000)
    a.add_unit("party1", PRIEST_GUID, "Friend", "PRIEST", 22)
    a.fire("GROUP_ROSTER_UPDATE")                 # a mid-run joiner, mirrored into the slot
    a.reload(); a.leave_instance(); a.login()
    runs = _runs(a)
    assert len(runs) == 1
    members = {m["guid"]: m for m in _members(runs[1])}
    assert set(members) == {SELF_GUID, PRIEST_GUID}
    assert members[PRIEST_GUID]["class"] == "PRIEST"


def test_open_run_slot_present_mid_run():  # [RED]
    a = load_addon()
    _open(a, 43, ts=1000)
    a.set_time(1100)
    slot = a.open_run_slot()                      # the live write-through marker, mid-run
    assert slot is not None
    assert slot["id"] == 43


# ── B. commit clears the slot ────────────────────────────────────────────────
def test_clean_close_clears_slot_and_no_re_recover():  # [GUARD]
    a = load_addon()
    _open(a, 43, "Wailing Caverns", ts=1000)
    _clean_close(a, ts=1500)                      # a clean close commits the run
    runs = _runs(a)
    assert len(runs) == 1 and runs[1]["leftTs"] == 1500
    assert a.open_run_slot() is None              # no orphan slot left behind
    a.reload(); a.login()                         # a later relogin must NOT re-recover a ghost
    runs = _runs(a)
    assert len(runs) == 1                          # STILL exactly one run


def test_logout_close_clears_slot():  # [GUARD]
    a = load_addon()
    _open(a, 43, ts=1000)
    a.set_time(1450); a.fire("PLAYER_LOGOUT")     # logout commits the open run (gotcha 7)
    runs = _runs(a)
    assert len(runs) == 1 and runs[1]["leftTs"] == 1450
    assert a.open_run_slot() is None              # commitRun cleared the slot


def test_login_with_no_leftover_slot_is_noop():  # [GUARD]
    a = load_addon()
    a.login()                                     # nothing pending -> a plain no-op
    assert a.char().get("dungeons") is None
    assert a.open_run_slot() is None


# ── D. recovery — adversarial / boundary ─────────────────────────────────────
def test_orphan_recovered_when_now_in_a_different_instance():  # [RED]
    a = load_addon()
    _open(a, 43, "Wailing Caverns", ts=1000)
    a.set_time(1100)
    a.reload()
    a.enter_instance(48, "The Deadmines")         # now inside a DIFFERENT instance
    a.login()
    runs = _runs(a)
    assert len(runs) == 1
    r = runs[1]
    assert r["id"] == 43                          # the orphan (43), an id compare — not a bare IsInInstance bool
    assert "leftTs" not in r
    assert a.open_run_slot() is None


def test_login_still_in_same_instance_does_not_commit_a_closed_run():  # [RED]
    a = load_addon()
    _open(a, 43, "Wailing Caverns", ts=1000)
    a.set_time(1100)
    a.reload()                                    # MOCK still inside instance 43
    a.login()                                     # login ONLY — no entering-world edge yet
    assert a.char().get("dungeons") is None       # same-instance reconnect must NOT commit a premature closed run
    assert a.open_run_slot() is not None          # ...it RESTORES + KEEPS the slot (cleared only on the eventual real close)


def test_second_login_after_recovery_is_idempotent():  # [RED]
    a = load_addon()
    _open(a, 43, "Wailing Caverns", ts=1000)
    a.add_unit("party1", PRIEST_GUID, "Friend", "PRIEST", 22); a.fire("GROUP_ROSTER_UPDATE")
    a.set_time(1100)
    a.reload(); a.leave_instance(); a.set_time(5000); a.login()   # first recovery -> one run
    assert len(_runs(a)) == 1
    a.reload(); a.leave_instance(); a.login()                     # a second relogin
    assert len(_runs(a)) == 1                                     # must NOT re-recover / duplicate


def test_history_but_no_slot_fabricates_nothing():  # [GUARD]
    a = load_addon()
    _open(a, 43, "Wailing Caverns", ts=500)       # a full clean run: commits one row, leaves NO slot
    _clean_close(a, ts=900)
    assert len(_runs(a)) == 1
    a.reload()                                    # nothing on disk to recover (true-crash analogue)
    a.login()
    runs = _runs(a)
    assert len(runs) == 1                          # the 1 committed row — nothing fabricated, nothing re-derived
    assert a.open_run_slot() is None


def test_recovered_empty_run_is_well_formed():  # [RED]
    a = load_addon()
    a.seed_open_run({"id": 48, "name": "The Deadmines", "type": "party",
                     "difficulty": "Normal", "enteredTs": 2000,
                     "members": [], "kills": []})
    a.leave_instance()                            # ensure not in any instance -> commit path
    a.login()
    runs = _runs(a)
    assert 1 in runs                              # an empty-but-valid slot must still be recovered
    r = runs[1]
    assert _members(r) == []                      # gate recovery on validity, not "has a kill"
    assert _kills(r) == []
    assert "leftTs" not in r


def test_malformed_slot_missing_id_is_dropped_not_wedged():  # [RED]
    a = load_addon()
    a.seed_open_run({"id": None, "name": "Unknown", "type": "party",
                     "difficulty": "Normal", "enteredTs": 3000,
                     "members": [], "kills": []})
    a.leave_instance()                            # not in any instance
    a.login()
    assert a.open_run_slot() is None              # malformed slot cleared, not wedged onto every future login
    assert a.char().get("dungeons") is None       # garbage not promoted to a run


def test_orphan_is_scoped_per_character():  # [RED]
    a = load_addon(player_name="Bob")
    _open(a, 43, "Wailing Caverns", ts=1000)
    a.set_time(1100)
    a.reload()
    a.add_unit("player", "Player-4395-ALICE", "Alice", "MAGE", 10)   # a DIFFERENT char logs in (same account SV)
    a.leave_instance()
    a.login()
    assert a.char(name="Bob").get("dungeons") is None       # Bob's history untouched by Alice's login
    assert a.open_run_slot(name="Bob") is not None          # still pending for Bob's OWN next login
    assert a.char(name="Alice").get("dungeons") is None     # Alice gets nothing


# ── E. schema ────────────────────────────────────────────────────────────────
def test_schema_version_is_current():  # [GUARD] (ratchet)
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION          # bumps to 45 at green time (derived from source)
