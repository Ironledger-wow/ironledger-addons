"""ADR 0351 end to end on the Forever profile (red phase, ADR 0139).

  S10  three real destroys (whole, split, split-place-pickup) through the REAL addon, serialized
       the way the client writes SavedVariables, ingested with ``ingest_destroyed.main`` into
       ``character_item_destroyed`` with exact rows; a re-ingest is idempotent.
  S11  every recorded ``cursor_event_order`` sequence of the Forever 70205 measurement replayed
       verbatim onto the mocks (every ``GetTime()`` exact; the two standalone
       ``CURSOR_CHANGED(true, 0, 0, 0)`` no-op events fired as recorded): the ring holds exactly
       the accepted destroys, the cancelled one is absent, and the same file ingests.

All [RED]: the addon has no cursor-load record today, so no row is ever written.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import json
import sqlite3
from pathlib import Path

import pytest

import ironledger.ingest.capture.destroyed as ingest_destroyed
from tests.wow_addon_harness import load_addon

from tests.suite_defaults import GAME
WATER, MUFFIN = 5350, 5349
NAMES = {WATER: "Conjured Water", MUFFIN: "Conjured Muffin"}
from tests.suite_defaults import REALM
NAME = "Bob"
GT0 = 882443.831

MEASUREMENT = ((REPO_ROOT / "tests") / "client_profiles" / "measurements"
               / "forever_beta_1.60.1.70205_capture_probe.json")

# Per measured sequence: (item, qty) of every confirm accepted by DeleteCursorItem in the
# frame the cursor emptied. Sequence 1's confirm of 12 muffins was cancelled (ClearCursor).
EXPECTED_REPLAY = [
    [(WATER, 20), (WATER, 3), (MUFFIN, 9), (MUFFIN, 11), (MUFFIN, 4)],
    [(WATER, 10)],
]


def _boot():
    a = load_addon(client="forever")
    a.set_gettime(GT0)
    return a


def _destroy(a, bag, slot, *, split=None):
    if split is None:
        a.pickup(bag, slot)
    else:
        a.split(bag, slot, split)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    a.advance_frame()


def _session_text():
    a = _boot()
    a.set_time(1000)                                  # S1: whole stack of 20
    a.put_in_bag(0, 4, WATER, NAMES[WATER], 20)
    _destroy(a, 0, 4)
    a.set_time(1010)                                  # S2: split 10 off 20
    a.put_in_bag(0, 4, WATER, NAMES[WATER], 20)
    _destroy(a, 0, 4, split=10)
    a.set_time(1020)                                  # S3: split 3 of 12, place, pick up whole
    a.put_in_bag(1, 8, MUFFIN, NAMES[MUFFIN], 12)
    a.split(1, 8, 3)
    a.advance_frame()
    a.place(2, 2)
    a.advance_frame()
    _destroy(a, 2, 2)
    return a.saved_variables_text()


def _ingest(tmp_path, capsys, text):
    lua = tmp_path / "Ironledger_Capture.lua"
    lua.write_text(text, encoding="latin-1")
    ingest_destroyed.main(["--path", str(lua), "--game", GAME])
    return json.loads(capsys.readouterr().out)


def _rows(db_file):
    conn = sqlite3.connect(db_file)
    try:
        return conn.execute(
            "SELECT game, realm, name, scan_ts, item_id, item_name, qty "
            "FROM character_item_destroyed ORDER BY scan_ts, item_id").fetchall()
    finally:
        conn.close()


def test_s10_real_session_round_trips_into_character_item_destroyed(isolated_db, tmp_path, capsys):
    """[RED] S10: whole 20, split 10, placed 3 land as three exact rows."""
    _ingest(tmp_path, capsys, _session_text())
    assert _rows(isolated_db) == [
        (GAME, REALM, NAME, 1000, WATER, "Conjured Water", 20),
        (GAME, REALM, NAME, 1010, WATER, "Conjured Water", 10),
        (GAME, REALM, NAME, 1020, MUFFIN, "Conjured Muffin", 3),
    ]


def test_s10_reingest_is_idempotent(isolated_db, tmp_path, capsys):
    """[RED] S10: a second ingest of the same SavedVariables adds nothing."""
    text = _session_text()
    _ingest(tmp_path, capsys, text)
    first = _rows(isolated_db)
    second = _ingest(tmp_path, capsys, text)
    assert len(first) == 3
    assert _rows(isolated_db) == first
    assert second["rows_inserted"] == 0


@pytest.mark.parametrize("idx", [0, 1])
def test_s11_measured_sequence_replay_records_exactly_the_accepted_destroys(
        idx, isolated_db, tmp_path, capsys):
    """[RED] S11: the recorded sequence replays to the accepted destroys only (no row for the
    cancel, none poisoned by the standalone no-op events) and the file ingests to match."""
    a = _boot()
    a.set_time(5000)
    seqs = json.loads(MEASUREMENT.read_text())["cursor_event_order"]
    a.replay_cursor_events(seqs[idx]["events"], NAMES)
    assert [(r["itemId"], r["qty"]) for r in a.destroyed()] == EXPECTED_REPLAY[idx]
    _ingest(tmp_path, capsys, a.saved_variables_text())
    # time() is frozen through the replay, so rows sharing (scan_ts, item_id) collapse to the
    # first under the table's primary key; the ingest must hold exactly those first rows.
    first = {}
    for r in a.destroyed():
        first.setdefault((r["ts"], r["itemId"]), r["qty"])
    assert sum(r[6] for r in _rows(isolated_db)) == sum(first.values())
