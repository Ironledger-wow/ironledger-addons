"""Host-side RED specs for the Ironledger_Capture loot **coordinate-context stream** (ADR 0118
v1 capture). TDD red phase — these drive the real, unmodified addon through the mock WoW
client (`wow_addon_harness`) and MUST fail now: the `captureLootCoord` handler, the
per-character `["lootCoords"]` section, and the `CHAT_MSG_LOOT` fan-out to it do not exist
yet, so `loot_coords()` reads back empty and every "expect a coord" assertion reds.

Contract (ADR 0118, "v1 scope" part 1 — Capture). On a self CHAT_MSG_LOOT line a new
`captureLootCoord(msg)` handler, fanned out from `CHAT_MSG_LOOT` alongside `captureLoot`,
appends `{ts=time(), x, y, mapid}` from `currentLocation()` to an append-only per-character
`["lootCoords"]` stream, WHEN:

  * `lootSrc(msg) == "loot"` — the gathered/looted lines ("You receive loot:" and the pushed
    "You receive item:") that populate journal_loot. A `"create"` craft-output line records
    NO coord (crafts aren't in journal_loot); a non-self groupmate line records nothing.
  * `x`, `y`, `mapid` from `currentLocation()` are all non-nil — so instances (coords nil)
    and the far-corner (0,0) (which currentLocation collapses to nil) record NO coord. The
    stream is open-world-only by construction.
  * `mailOpen` is false (mail retrieval isn't a gather).
  * Coalesced to at most one entry per second (last entry's `ts == time()` → no second row).

Ring buffer: reuse `LOOT_BUFFER_CAP` (2000) — once the stream exceeds the cap, evict oldest-
first (`while #stream > CAP do table.remove(stream, 1) end`), exactly like the loot ledger.

Every test is designed to red on the MISSING feature (an empty `["lootCoords"]`), not on a
harness crash: each ends by asserting a NON-empty coord stream (a real self "loot" pickup at
a readable location), so the pure negatives (create / instance / origin / groupmate / mail-
gated) are paired with a positive control at a distinct second — the negative is isolated
(len stays at the control count) yet the whole test still reds now because that control coord
isn't captured yet. Expected values are derived from the ADR 0118 contract, not by copying
addon logic. The create-only `captureLoot` ledger is asserted UNCHANGED (regression).
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon

# Real-ish item ids (an item id is just an integer to the loot handlers).
SILK = 765         # Silk Cloth
LINEN = 2589       # Linen Cloth
COPPER_ORE = 2770

# An open-world readable location (0..1 map fractions + a uiMapID), the currentLocation()
# read the coord stamp mirrors (ADR 0097 coord APIs).
ZONE, SUB = "Durotar", "Valley of Trials"
X, Y, MAPID = 0.42, 0.61, 1411


def _at(a, zone=ZONE, sub=SUB, x=X, y=Y, mapid=MAPID):
    a.set_location(zone, sub, x, y, mapid)


# ── happy path: a self "loot" line at a readable location stamps one coord ───────────────
def test_self_loot_line_records_one_coord():
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")
    coords = a.loot_coords()
    assert len(coords) == 1


def test_self_loot_coord_carries_ts_x_y_mapid():
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")
    c = a.loot_coords()[0]
    assert c["ts"] == 1000
    assert c["mapid"] == MAPID
    assert c["x"] == pytest.approx(X)
    assert c["y"] == pytest.approx(Y)


def test_pushed_line_records_a_coord():
    """The PUSHED prefix ("You receive item:") is `lootSrc == "loot"` too, so it stamps a
    coord like a plain loot line (ADR 0118)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="pushed")
    assert len(a.loot_coords()) == 1


# ── create output: NO coord, but STILL in the loot ledger (regression) ───────────────────
def test_create_line_records_no_coord():
    """A "You create: …" craft line (`lootSrc == "create"`) is not in journal_loot, so it
    stamps NO coord. Isolated with a control "loot" coord at a DISTINCT second: if the create
    were wrongly captured the stream would hold 2 (different second → no coalesce); the
    contract says 1. REDS NOW (the control coord isn't captured yet → 0)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")          # control -> 1 coord
    a.set_time(1001)
    a.loot_self(LINEN, kind="create")       # craft output -> NO coord
    assert len(a.loot_coords()) == 1


def test_create_line_still_lands_in_the_loot_ledger():
    """Regression: `captureLoot` is unchanged (create-only, ADR 0160). The create pickup
    still files one `src='create'` row in the `["loot"]` ledger even though it stamps no
    coord. REDS NOW on the coord half; the ledger half is the create-only guard."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")          # control -> 1 coord, NO loot-ledger row (src='loot' retired)
    a.set_time(1001)
    a.loot_self(LINEN, kind="create")       # -> 1 loot-ledger row, NO coord
    ledger = a.loot()
    assert len(ledger) == 1
    assert (ledger[0]["id"], ledger[0]["src"]) == (LINEN, "create")
    assert len(a.loot_coords()) == 1        # only the control's coord


# ── nil coords: instances + far-corner (0,0) record NO coord ─────────────────────────────
def test_loot_with_no_readable_coords_records_no_coord():
    """An in-instance pickup: zone/subzone readable but x/y/mapid nil (currentLocation yields
    nil coords). No coord row. Isolated with a control coord at a distinct second — the
    nil-coord line must not add a second entry. REDS NOW (control not captured -> 0)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")          # control -> 1 coord
    a.set_time(1001)
    a.set_location(ZONE, SUB)               # x/y/mapid nil (in-instance case)
    a.loot_self(SILK, kind="loot")          # unreadable coords -> NO row
    assert len(a.loot_coords()) == 1


def test_loot_at_origin_records_no_coord():
    """(0,0) is the far map corner, which currentLocation() collapses to nil (not a place you
    stand). No coord row. Isolated with a control coord at a distinct second. REDS NOW."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")          # control -> 1 coord
    a.set_time(1001)
    a.set_location(ZONE, SUB, 0, 0, MAPID)  # (0,0) -> collapses to nil coords
    a.loot_self(SILK, kind="loot")          # -> NO row
    assert len(a.loot_coords()) == 1


# ── within-second coalescing (<=1 coord per second) ──────────────────────────────────────
def test_same_second_coalesces_to_one_coord():
    """Two self "loot" lines in the SAME second at the same location — multiple items off one
    corpse — record ONE coord (last entry ts == time() -> no second row). REDS NOW (0)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")
    a.loot_self(LINEN, kind="loot")         # same second -> coalesced away
    assert len(a.loot_coords()) == 1


def test_different_seconds_record_two_coords():
    """Two self "loot" lines in DIFFERENT seconds -> TWO coords, in ts order. REDS NOW (0)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")
    a.set_time(1001)
    a.loot_self(SILK, kind="loot")
    coords = a.loot_coords()
    assert len(coords) == 2
    assert [c["ts"] for c in coords] == [1000, 1001]


# ── self-only: a groupmate's loot line records nothing ───────────────────────────────────
def test_groupmate_loot_line_records_no_coord():
    """A groupmate's "X receives loot:" line has no SELF prefix (`lootSrc` is nil) -> no
    coord. Isolated with a control coord at a distinct second. REDS NOW (control -> 0)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.loot_self(SILK, kind="loot")          # control -> 1 coord
    a.set_time(1001)
    a.fire_loot("Someplayer receives loot: |Hitem:765:0|h[Silk Cloth]|h.")  # not self
    assert len(a.loot_coords()) == 1


# ── mail gate: blocked while a mailbox is open, allowed once it closes ────────────────────
def test_mail_open_blocks_coord_then_close_allows():
    """A self "loot" line WHILE a mailbox is open is mail retrieval, not a gather -> no coord.
    After MAIL_CLOSED a self "loot" line stamps a coord again. Asserting exactly one coord
    whose ts is the POST-mail second pins both halves: if the mail line weren't blocked the
    stream would hold two (ts 1000 and 1001). REDS NOW (0)."""
    a = load_addon()
    a.set_time(1000)
    _at(a)
    a.mail_show()
    a.loot_self(SILK, kind="loot")          # mail open -> blocked
    a.mail_closed()
    a.set_time(1001)
    a.loot_self(SILK, kind="loot")          # mail closed -> stamped
    coords = a.loot_coords()
    assert len(coords) == 1
    assert coords[0]["ts"] == 1001


# ── ring buffer: evict oldest beyond LOOT_BUFFER_CAP ─────────────────────────────────────
def test_ring_buffer_evicts_oldest_beyond_the_cap():
    """The coord stream reuses LOOT_BUFFER_CAP (2000, a published addon constant; we assert
    the invariant, not a magic number we own). Distinct seconds -> each pickup is its own
    coord (no coalescing): after CAP+overflow appends the stream holds exactly CAP rows and
    the oldest `overflow` were evicted oldest-first. REDS NOW (empty stream -> len 0)."""
    cap = 2000
    overflow = 5
    a = load_addon()
    _at(a)                                    # one readable location, held for all appends
    for i in range(cap + overflow):
        a.set_time(1000 + i)                  # distinct second -> never coalesces
        a.loot_self(100000 + i, kind="loot")
    coords = a.loot_coords()
    assert len(coords) == cap
    seen = {c["ts"] for c in coords}
    # oldest `overflow` seconds evicted, newest present
    assert 1000 not in seen
    assert (1000 + overflow - 1) not in seen
    assert (1000 + overflow) in seen
    assert (1000 + cap + overflow - 1) in seen
