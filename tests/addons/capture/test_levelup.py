"""Host-side specs for the Ironledger_Capture `["levelups"]` ding capture (ADRs 0112/0110).

RED phase (test-designer): the `PLAYER_LEVEL_UP` handler does not exist yet. These drive
the **real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and
assert on what it writes to `Ironledger_CaptureDB["levelups"]` — the append-only ding log.

The ADR (0112) pins, for the addon, that on `PLAYER_LEVEL_UP` the handler is **fully
synchronous** and:
  * reads the args in the Classic Era order — newLevel(1), hpDelta(2), manaDelta(3),
    talentPts(4), strDelta(5), agiDelta(6), staDelta(7), intDelta(8), spiDelta(9). Note
    talentPts at arg 4, BEFORE the five stat deltas (gotcha 3).
  * reads `/played` synchronously from `currentPlayed()` (NULL in the cold-cache window)
    — NO async RequestTimePlayed.
  * reads location from `currentLocation()` (zone/subzone + C_Map coords; coords nil
    inside instances, gotcha 2).
  * appends a pure `log[#log+1]` entry — NEVER coalesced on equal ts (gotcha 1), unlike
    the session facet.
  * bumps `SCHEMA_VERSION` (0112 introduced v19; later facets advance it — see the
    version pin below, kept at the addon's live current value).

Emitted entry shape: {ts, lvl, played, zone, subzone, x, y, mapid, hpDelta, manaDelta,
strDelta, agiDelta, staDelta, intDelta, spiDelta, talentPts}.

Until the handler is added, a `PLAYER_LEVEL_UP` fire is a no-op (the event is not
registered, so the harness FIRE drops it like the live client) — so every assertion on an
emitted entry REDs because the section is empty / absent, and the is_registered assertion
RED against the un-bumped addon. The right-reason red.

(The SCHEMA_VERSION pin below tracks the addon's *live current* value, not 0112's original
v19 — later facet ADRs advance it; 0113 brought it to 20, 0133 to 21.)
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


def _boot():
    """Boot the addon with a player unit present (the minimum a capture path needs: entry()
    reads realm/name/class to key the SavedVariables row). Mirrors the session suite — we
    drive events directly rather than firing PLAYER_LOGIN, whose skills snapshot pulls in
    unrelated capture paths the harness doesn't mock."""
    return load_addon()


# ── schema version + registration ───────────────────────────────────────────

def test_schema_version_is_current_after_capture():
    """Case 1 — after any capture the emitted DB carries the addon's live SCHEMA_VERSION.
    0112 introduced v19; 0113 (spell-learn + trainer-spend) advanced it to 20; 0133
    (rested pool + rest state) to 21; 0117 (xp_gains section) to 22; 0145 (auction-link
    capture) to 23; 0114 (death capture) to 24; 0160 (narrow loot/quest) to 25, so this pin
    tracks the current value (25)."""
    a = _boot()
    a.set_time(1000)
    a.time_played(3600)              # any capture creates the DB
    a.level_up(10, hp_delta=12, mana_delta=8)
    assert a.db()["v"] == SCHEMA_VERSION   # derived from the addon SCHEMA_VERSION (single source of truth)


def test_player_level_up_handler_is_registered():
    """Case 8 — the addon registers PLAYER_LEVEL_UP at boot, so the harness FIRE dispatches
    it (an unregistered event is a no-op, like the live client)."""
    a = _boot()
    assert a.is_registered("PLAYER_LEVEL_UP") is True


# ── the arg-order contract (gotcha 3): talentPts at arg 4 ────────────────────

def test_ding_appends_one_entry_with_the_client_arg_order():
    """Case 2 — a PLAYER_LEVEL_UP fire appends ONE entry whose fields map to the client's
    arg positions: lvl=arg1, hpDelta=arg2, manaDelta=arg3, talentPts=arg4 (BEFORE the
    deltas), strDelta=arg5, agiDelta=arg6, staDelta=arg7, intDelta=arg8, spiDelta=arg9.
    Every arg is a DISTINCT value so a wrong-slot read is caught."""
    a = _boot()
    a.set_time(7777)
    # distinct values per slot: level 11, hp 22, mana 33, talent 4, then 5..9 deltas
    a.level_up(11, hp_delta=22, mana_delta=33, talent_pts=4,
               str_delta=5, agi_delta=6, sta_delta=7, int_delta=8, spi_delta=9)
    ups = a.levelups()
    assert len(ups) == 1
    e = ups[0]
    assert e["lvl"] == 11
    assert e["hpDelta"] == 22
    assert e["manaDelta"] == 33
    assert e["talentPts"] == 4          # arg 4, NOT arg 9 — the gotcha-3 pin
    assert e["strDelta"] == 5
    assert e["agiDelta"] == 6
    assert e["staDelta"] == 7
    assert e["intDelta"] == 8
    assert e["spiDelta"] == 9
    assert e["ts"] == 7777              # ts = current time()


# ── synchronous /played read (currentPlayed), incl. cold-cache NULL ──────────

def test_played_read_synchronously_from_current_played():
    """Case 3 — `played` is read synchronously from currentPlayed(): with /played anchored
    at 3600 at t=1000, advancing to t=1100 then dinging yields played == 3700 (3600 + 100
    elapsed). No async request; the value is exact mid-session."""
    a = _boot()
    a.set_time(1000)
    a.time_played(3600)                # anchor /played at t=1000
    a.set_time(1100)                   # 100s elapse
    a.level_up(15, hp_delta=10, mana_delta=5)
    assert a.levelups()[-1]["played"] == 3700


def test_played_is_nil_in_cold_cache_window():
    """Case 4 — a ding fired BEFORE any TIME_PLAYED_MSG (the cold-cache window) has no
    `played` (nil). This is the NULL-played case ingest test #2 mirrors — degraded TTL,
    not data loss."""
    a = _boot()
    a.set_time(1000)
    a.level_up(15, hp_delta=10, mana_delta=5)   # no time_played() first
    e = a.levelups()[-1]
    assert e.get("played") is None


# ── location capture via currentLocation() (gotcha 2) ────────────────────────

def test_location_captured_from_current_location():
    """Case 5 — after set_location, the ding entry carries zone/subzone/x/y/mapid read
    from currentLocation()."""
    a = _boot()
    a.set_location("Durotar", "Valley of Trials", 0.45, 0.62, 1411)
    a.set_time(1000)
    a.time_played(3600)
    a.level_up(15, hp_delta=10, mana_delta=5)
    e = a.levelups()[-1]
    assert e["zone"] == "Durotar"
    assert e["subzone"] == "Valley of Trials"
    assert e["x"] == 0.45
    assert e["y"] == 0.62
    assert e["mapid"] == 1411


def test_in_instance_ding_has_zone_but_nil_coords():
    """Case 6 — an in-instance ding (zone set, coords nil; gotcha 2) → entry has `zone`
    but x/y/mapid nil (coords are NULL inside instances)."""
    a = _boot()
    a.set_location("Wailing Caverns", "", None, None, None)
    a.set_time(1000)
    a.time_played(3600)
    a.level_up(18, hp_delta=9, mana_delta=4)
    e = a.levelups()[-1]
    assert e["zone"] == "Wailing Caverns"
    assert e.get("x") is None
    assert e.get("y") is None
    assert e.get("mapid") is None


# ── no same-second coalescing (gotcha 1) ─────────────────────────────────────

def test_double_ding_in_one_second_is_two_entries_not_coalesced():
    """Case 7 — gotcha 1: two dings (levels 14 then 15) at the SAME time() second are a
    pure append → two entries, NOT coalesced. Contrast the session facet, which overwrites
    on equal ts. This pins the no-coalesce append at the addon level."""
    a = _boot()
    a.set_time(1000)
    a.time_played(3600)
    a.level_up(14, hp_delta=8, mana_delta=3)
    a.level_up(15, hp_delta=9, mana_delta=4)   # same time() second, next frame
    ups = a.levelups()
    assert len(ups) == 2
    assert [e["lvl"] for e in ups] == [14, 15]
    assert [e["ts"] for e in ups] == [1000, 1000]   # shared ts, NOT collapsed
