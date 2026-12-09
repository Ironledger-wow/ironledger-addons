"""Host-side specs for the Ironledger_Capture `["zone_visits"]` capture (ADRs 0120/0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert on
what it writes to `Ironledger_CaptureDB[...][ "zone_visits"]` — the append-only movement
trail ADR 0120 pins.

Capture protocol under test (ADR 0120 "Capture protocol (addon)"):
  * Register the three zone events — `ZONE_CHANGED_NEW_AREA`, `ZONE_CHANGED`,
    `ZONE_CHANGED_INDOORS` (`ZONE_CHANGED_SUBZONE` is unknown to the Forever client).
  * On any of them, append `{ts=time(), zone, subzone, mapid, x, y}` read via the addon's
    existing `currentLocation()` — so empty-string zone/subzone collapse to nil, and coords
    (and mapid) collapse to nil inside instances / at (0,0), exactly as ADR 0097's reads do.
  * A bounded ring `ZONE_VISIT_CAP` (500) with FIFO prune — oldest entry evicted first.
  * `SCHEMA_VERSION` bumps in green-phase; specs assert against the harness's DERIVED
    constant, never a hardcoded int (single source of truth).

Until the wiring lands: the zone events are unregistered, so `fire()` is a no-op (the
harness dispatches only registered events, mirroring the live client), no `["zone_visits"]`
section is ever written, and no capture stamps the DB — every assertion below reds because
the feature is missing (a KeyError / empty section / False registration), the right reason.
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import REALM


def _visits(a, realm: str = REALM, name: str = "Bob") -> list[dict]:
    """The character's `["zone_visits"]` ring as a Python list in key order. parse_file
    yields a Lua array as {1:…, 2:…}; flatten to a list. Empty if the section is unwritten."""
    raw = a.char(realm, name).get("zone_visits")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


# ── registration: every zone event is subscribed ──────────────────────────────


# ── each zone event appends exactly one visit entry ───────────────────────────

def test_zone_changed_new_area_appends_one_visit():
    a = load_addon()
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_NEW_AREA")
    assert len(_visits(a)) == 1


def test_zone_changed_appends_one_visit():
    a = load_addon()
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED")
    assert len(_visits(a)) == 1


def test_zone_changed_indoors_appends_one_visit():
    a = load_addon()
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_INDOORS")
    assert len(_visits(a)) == 1


# ── field mapping: ts / zone / subzone / x / y / mapid ─────────────────────────

def test_visit_entry_maps_every_field():
    """One entry carries ts from set_time and zone/subzone/x/y/mapid from
    currentLocation() (ADR 0120 data shape `{ts, zone, subzone, mapid, x, y}`)."""
    a = load_addon()
    a.set_location("Stranglethorn Vale", "Grom'gol Base Camp", 0.31, 0.72, 1434)
    a.set_time(1781322600)
    a.fire("ZONE_CHANGED_NEW_AREA")
    v = _visits(a)[0]
    assert v["ts"] == 1781322600
    assert v["zone"] == "Stranglethorn Vale"
    assert v["subzone"] == "Grom'gol Base Camp"
    assert v["x"] == 0.31
    assert v["y"] == 0.72
    assert v["mapid"] == 1434


# ── nil handling: empty-string zone/subzone and coord-less reads ───────────────

def test_empty_string_zone_and_subzone_stored_as_nil():
    """currentLocation() collapses empty-string GetRealZoneText/GetSubZoneText to nil
    (ADR 0097). The stored entry carries None for both, not "" ."""
    a = load_addon()
    a.set_location("", "", 0.5, 0.5, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_NEW_AREA")
    v = _visits(a)[0]
    assert v.get("zone") is None
    assert v.get("subzone") is None


def test_nil_coords_inside_instance_store_null_x_y_mapid():
    """Inside an instance the position object is nil (ADR 0097 gotcha): x/y — and the
    mapid currentLocation() nils alongside them — are all None on the entry."""
    a = load_addon()
    a.set_location("Wailing Caverns", "", x=None, y=None, mapid=None)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_NEW_AREA")
    v = _visits(a)[0]
    assert v["zone"] == "Wailing Caverns"
    assert v.get("x") is None
    assert v.get("y") is None
    assert v.get("mapid") is None


# ── forward-only: section absent until the first zone change ───────────────────

def test_section_absent_until_first_zone_change_then_created():
    """Forward-only capture: a character with a live session but no zone crossing has NO
    `["zone_visits"]` section; the first zone event creates it with one entry."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)
    a.set_time(500)
    a.time_played(3600)              # a session sample exists — but no zone change yet
    assert a.char().get("zone_visits") is None

    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_NEW_AREA")
    assert len(_visits(a)) == 1      # section now created by the crossing


# ── FIFO ring cap: ZONE_VISIT_CAP == 500, oldest evicted ───────────────────────

def test_ring_caps_at_500_evicting_oldest_first():
    """The bounded ring holds at most ZONE_VISIT_CAP (500) entries; a 505th crossing has
    FIFO-pruned the five oldest (ADR 0120 `while #log > CAP do table.remove(log,1) end`)."""
    a = load_addon()
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    for i in range(505):
        a.set_time(1000 + i)         # distinct ts per crossing so eviction is observable
        a.fire("ZONE_CHANGED_NEW_AREA")
    visits = _visits(a)
    assert len(visits) == 500
    assert visits[0]["ts"] == 1005   # ts 1000..1004 evicted (the five oldest)
    assert visits[-1]["ts"] == 1504


# ── persistence surface: written under the SavedVariables char key ─────────────

def test_visit_stored_under_savedvars_char_key():
    """The trail lives in the persisted `Ironledger_CaptureDB["chars"][key]["zone_visits"]`
    (the thing that flushes to SavedVariables and gets ingested), not a transient local —
    reachable straight off db()."""
    a = load_addon()
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_NEW_AREA")
    section = a.db()["chars"][f"{REALM}.Bob"]["zone_visits"]
    assert isinstance(section, dict)
    assert len(section) == 1


# ── schema version stamped == derived SCHEMA_VERSION after capture ─────────────

def test_schema_version_stamped_after_zone_capture():
    """After a zone capture the emitted DB carries the addon's live SCHEMA_VERSION
    (derived from the addon source, the single source of truth — green-phase bumps it)."""
    a = load_addon()
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.58, 1411)
    a.set_time(1000)
    a.fire("ZONE_CHANGED_NEW_AREA")
    assert a.db()["v"] == SCHEMA_VERSION
