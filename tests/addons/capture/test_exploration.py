"""ADR 0395 (map exploration is captured), addon side -- red phase (ADR 0139).

Ironledger_Capture reads every Zone UiMap and keeps each character's explored overlays in a new
accumulate-only section, driven through the REAL addon on the mock WoW client:

    c["exploration"] = {ts, maps = {[uiMapID] = {[firstFileDataID] = {fileDataIDs, offsetX,
                        offsetY, textureWidth, textureHeight, firstSeen, baseline = true|nil}}}}

Ratified rulings (red plan R4):
  * a full walk at PLAYER_ENTERING_WORLD (synchronous) and on MAP_EXPLORATION_UPDATED (one
    debounced walk per burst);
  * zones from `C_Map.GetMapChildrenInfo(C_Map.GetFallbackWorldMapID(), 3, true)`, one
    `GetExploredMapTextures` call per zone under pcall; a failed or secret zone read is
    skipped (accumulate-only makes that lossless); an EMPTY zone list writes nothing;
  * the baseline is PER ZONE: the first walk that answers a zone marks that zone's overlays
    `baseline = true` (an empty answer still consumes the zone's baseline); an overlay that
    appears later gets `firstSeen` = that walk's time and no `baseline`; a known overlay re-seen
    with changed geometry refreshes geometry and fileDataIDs and keeps firstSeen and baseline;
  * facet `exploration` (ADR 0353) is reported unavailable when any of the three calls or the
    event is missing, and is registered in `ironledger.query.layer.CAPTURE_FACETS`.

No exact `SCHEMA_VERSION` is pinned anywhere. Tags: [RED] fails today because the feature is
missing, [GUARD] passes today and must stay green. Lens origin in brackets (L1 contract, L2
adversarial, L3 stateful).
"""
from __future__ import annotations

import pytest

from tests.suite_defaults import REALM
from tests.wow_addon_harness import Addon, load_addon

DUROTAR = {"mapID": 1411, "name": "Durotar", "mapType": 3, "parentMapID": 1414}
MULGORE = {"mapID": 1412, "name": "Mulgore", "mapType": 3, "parentMapID": 1414}
TIRISFAL = {"mapID": 1413, "name": "Tirisfal Glades", "mapType": 3, "parentMapID": 1415}

ORGRIMMAR = {"fileDataIDs": [900001, 900002, 900003], "offsetX": 10, "offsetY": 20,
             "textureWidth": 256, "textureHeight": 128}
RAZOR_HILL = {"fileDataIDs": [900050, 900051], "offsetX": 1, "offsetY": 2,
              "textureWidth": 8, "textureHeight": 8}
VALLEY = {"fileDataIDs": [910001], "offsetX": 0, "offsetY": 5,
          "textureWidth": 64, "textureHeight": 64}
THUNDER = {"fileDataIDs": [910010, 910011], "offsetX": 7, "offsetY": 8,
           "textureWidth": 32, "textureHeight": 16}


def _boot(zones=(DUROTAR, MULGORE), textures=None, t=5000, **kw) -> Addon:
    """A booted Forever client with the zone list and per-zone explored overlays staged and
    the clock at `t`, NOT yet walked."""
    a = load_addon(client="forever", **kw)
    a.set_time(t)
    a.set_exploration_zones(list(zones), fallback_map_id=947)
    for ui_map, overlays in (textures or {}).items():
        a.set_explored_textures(ui_map, overlays)
    return a


def _walk(a: Addon, t: int | None = None) -> None:
    """Log in (once per booted addon) and fire PLAYER_ENTERING_WORLD, the synchronous walk."""
    if t is not None:
        a.set_time(t)
    if not getattr(a, "_explore_logged_in", False):
        a.login()
        a._explore_logged_in = True
    a.player_entering_world()


def _rewalk_via_event(a: Addon, t: int) -> None:
    """A discovery tick: MAP_EXPLORATION_UPDATED at time `t`, then the debounce settles."""
    a.set_time(t)
    a.fire("MAP_EXPLORATION_UPDATED")
    a.flush_timers()


def _refresh(a: Addon) -> None:
    """One `entry()` refresh through the debounced money path (as test_addon_capture_unavailable)."""
    a._refresh_n = getattr(a, "_refresh_n", 0) + 1
    a.set_time(1000 + a._refresh_n)
    a.set_money(1000 + a._refresh_n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _sec(a: Addon, realm=REALM, name="Bob") -> dict:
    sec = a.exploration(realm, name)
    assert sec is not None, "the character entry carries no `exploration` section"
    return sec


def _maps(a: Addon, realm=REALM, name="Bob") -> dict:
    return _sec(a, realm, name)["maps"]


# =============================================================================
# The section: shape, keys, verbatim copy, baseline (D1, D2, D3)
# =============================================================================
def test_entering_world_writes_one_entry_per_explored_overlay_keyed_by_first_file_data_id():
    """[RED] [L1] A walk at PLAYER_ENTERING_WORLD writes `exploration` with each staged overlay
    under its zone's uiMapID, keyed by its FIRST fileDataID, fields copied verbatim, baseline
    on the first walk and `ts` = the walk time."""
    a = _boot(textures={1411: [ORGRIMMAR], 1412: [VALLEY, THUNDER]})
    _walk(a)
    sec = _sec(a)
    assert sec["ts"] == 5000
    assert set(sec["maps"]) == {1411, 1412}
    assert sec["maps"][1411][900001] == {
        "fileDataIDs": [900001, 900002, 900003], "offsetX": 10, "offsetY": 20,
        "textureWidth": 256, "textureHeight": 128, "firstSeen": 5000, "baseline": True}
    assert set(sec["maps"][1412]) == {910001, 910010}
    assert sec["maps"][1412][910010]["fileDataIDs"] == [910010, 910011]
    assert sec["maps"][1412][910010]["baseline"] is True
    assert sec["maps"][1412][910010]["firstSeen"] == 5000


def test_zone_set_comes_from_the_fallback_map_zone_type_and_all_descendants():
    """[RED] [L1/L2/L3] The zones are requested as `GetMapChildrenInfo(fallback, 3, true)` and
    exactly one `GetExploredMapTextures` call is made per returned zone, no others."""
    a = _boot(textures={1411: [ORGRIMMAR], 1412: [VALLEY]})
    a.reset_exploration_api_calls()
    _walk(a)
    calls = a.exploration_api_calls()
    assert calls["children"] == [(947, 3, True)]
    assert sorted(calls["textures"]) == [1411, 1412]
    assert len(calls["textures"]) == 2


def test_a_zone_added_to_the_api_is_walked_without_a_code_change():
    """[RED] [L1/L2/L3] The zone set is not hardcoded: a zone id the addon has never seen is
    walked as soon as the API lists it."""
    a = _boot(zones=(DUROTAR,), textures={1411: [ORGRIMMAR]})
    _walk(a)
    a.set_exploration_zones([DUROTAR, {"mapID": 9999, "name": "NewZone", "mapType": 3,
                                       "parentMapID": 1414}])
    a.set_explored_textures(9999, [VALLEY])
    a.reset_exploration_api_calls()
    _rewalk_via_event(a, 6000)
    assert sorted(a.exploration_api_calls()["textures"]) == [1411, 9999]
    assert 910001 in _maps(a)[9999]


def test_non_zone_entries_the_api_leaks_are_not_walked():
    """[RED] [L2/L3] Dungeon and micro UiMaps are out of scope (D10): an entry whose mapType is
    not a Zone is never asked for its textures."""
    a = _boot(zones=(DUROTAR,
                     {"mapID": 8888, "name": "AMicro", "mapType": 5, "parentMapID": 1411},
                     {"mapID": 7777, "name": "ADungeon", "mapType": 4, "parentMapID": 1411}),
              textures={1411: [ORGRIMMAR], 8888: [VALLEY], 7777: [THUNDER]})
    _walk(a)
    assert a.exploration_api_calls()["textures"] == [1411]
    assert set(_maps(a)) == {1411}


def test_first_walk_is_baseline_and_a_later_discovery_is_not():
    """[RED] [L1/L3] An overlay present on the first walk is baseline with firstSeen = the
    capture time; an overlay first seen on a later walk has NO baseline key and firstSeen =
    that walk's time; the old overlay keeps both fields; `ts` advances."""
    a = _boot(zones=(DUROTAR,), textures={1411: [ORGRIMMAR]})
    _walk(a)
    a.set_explored_textures(1411, [ORGRIMMAR, RAZOR_HILL])
    _rewalk_via_event(a, 6000)
    m = _maps(a)[1411]
    assert m[900001]["baseline"] is True and m[900001]["firstSeen"] == 5000
    assert m[900050]["firstSeen"] == 6000
    assert "baseline" not in m[900050]
    assert _sec(a)["ts"] == 6000


def test_an_empty_first_walk_still_consumes_the_zones_baseline():
    """[RED] [L2/L3] A brand-new character with nothing explored: the first walk writes the
    section with empty maps, and the first real discovery afterwards is NOT baseline."""
    a = _boot(zones=(DUROTAR,), textures={1411: []}, t=1000)
    _walk(a)
    sec = _sec(a)
    assert sec is not None and sec["ts"] == 1000 and sec["maps"] == {}
    a.set_explored_textures(1411, [{"fileDataIDs": [9001, 9002], "offsetX": 1, "offsetY": 2,
                                    "textureWidth": 3, "textureHeight": 4}])
    _rewalk_via_event(a, 2000)
    entry = _maps(a)[1411][9001]
    assert entry == {"fileDataIDs": [9001, 9002], "offsetX": 1, "offsetY": 2,
                     "textureWidth": 3, "textureHeight": 4, "firstSeen": 2000}
    assert _sec(a)["ts"] == 2000


def test_baseline_is_per_zone_a_zone_first_answered_later_gets_its_own_baseline():
    """[RED] [L3, ruled by R4] The baseline is per zone: a zone the API lists only on a later
    walk has its already-explored overlays marked baseline, not fabricated as fresh
    discoveries, while the first zone's later discovery is a real one."""
    a = _boot(zones=(DUROTAR,), textures={1411: [ORGRIMMAR]})
    _walk(a)
    a.set_exploration_zones([DUROTAR, MULGORE])
    a.set_explored_textures(1412, [VALLEY])
    a.set_explored_textures(1411, [ORGRIMMAR, RAZOR_HILL])
    _rewalk_via_event(a, 7000)
    m = _maps(a)
    assert m[1412][910001]["baseline"] is True and m[1412][910001]["firstSeen"] == 7000
    assert m[1411][900050]["firstSeen"] == 7000 and "baseline" not in m[1411][900050]


@pytest.mark.parametrize("failure", ["nil", "error", "secret"])
def test_a_failed_zone_read_is_skipped_and_does_not_consume_that_zones_baseline(failure):
    """[RED] [L2/L3] A zone whose call answers nil, raises, or answers a secret value is skipped
    (the other zones are recorded, no Lua error), and since it was never ANSWERED its baseline is
    still open: when it answers on a later walk its overlays are baseline."""
    a = _boot(zones=(DUROTAR, MULGORE, TIRISFAL),
              textures={1411: [ORGRIMMAR], 1413: [THUNDER]})
    a.set_explored_textures(1412, failure)
    _walk(a)
    assert set(_maps(a)) == {1411, 1413}
    assert _sec(a)["ts"] == 5000
    a.set_explored_textures(1412, [VALLEY])
    _rewalk_via_event(a, 8000)
    entry = _maps(a)[1412][910001]
    assert entry["baseline"] is True and entry["firstSeen"] == 8000


def test_a_failing_zone_does_not_erase_the_other_zones_state_on_a_later_walk():
    """[RED] [L3] After a good walk, a zone that now errors and a zone that now answers nil keep
    their earlier entries untouched, and a discovery in a third zone is still recorded."""
    a = _boot(zones=(DUROTAR, MULGORE, TIRISFAL),
              textures={1411: [ORGRIMMAR], 1412: [VALLEY], 1413: [THUNDER]}, t=100)
    _walk(a)
    a.set_explored_textures(1412, "error")
    a.set_explored_textures(1413, "nil")
    a.set_explored_textures(1411, [ORGRIMMAR, RAZOR_HILL])
    _rewalk_via_event(a, 200)
    m = _maps(a)
    assert m[1411][900050]["firstSeen"] == 200 and "baseline" not in m[1411][900050]
    assert m[1412][910001]["firstSeen"] == 100 and m[1412][910001]["baseline"] is True
    assert m[1413][910010]["firstSeen"] == 100 and m[1413][910010]["baseline"] is True
    assert _sec(a)["ts"] == 200


def test_malformed_overlays_are_dropped_not_keyed_by_nil_zero_or_text():
    """[RED] [L2] Overlays with missing, empty, zero or non-numeric fileDataIDs cannot be keyed
    and are skipped; the valid one is kept with its list verbatim."""
    a = _boot(zones=(DUROTAR,), textures={1411: [
        {"fileDataIDs": []}, {"offsetX": 5}, {"fileDataIDs": ["x"]}, {"fileDataIDs": [0]},
        {"fileDataIDs": [6001, 6002], "offsetX": 5, "offsetY": 6, "textureWidth": 7,
         "textureHeight": 8}]})
    _walk(a)
    assert set(_maps(a)[1411]) == {6001}
    assert _maps(a)[1411][6001]["fileDataIDs"] == [6001, 6002]


def test_the_same_first_file_data_id_on_two_maps_does_not_collide():
    """[RED] [L2] The two-level key (uiMapID, firstFileDataID) is the identity."""
    a = _boot(textures={1411: [{"fileDataIDs": [5555]}], 1412: [{"fileDataIDs": [5555]}]})
    _walk(a)
    m = _maps(a)
    assert 5555 in m[1411] and 5555 in m[1412]


# =============================================================================
# Accumulate-only, idempotence, geometry refresh (D2)
# =============================================================================
def test_an_overlay_the_client_stops_answering_is_retained_with_its_first_sighting():
    """[RED] [L1/L2/L3] The section is never cleared: an overlay absent from a later walk (or a
    zone that now answers an empty list) stays with its original firstSeen and baseline, and a
    discovery in another zone is added; `ts` advances."""
    a = _boot(textures={1411: [ORGRIMMAR], 1412: [VALLEY]}, t=1000)
    _walk(a)
    a.set_explored_textures(1411, [])
    a.set_explored_textures(1412, [VALLEY, THUNDER])
    _rewalk_via_event(a, 2000)
    m = _maps(a)
    assert m[1411][900001]["firstSeen"] == 1000 and m[1411][900001]["baseline"] is True
    assert m[1412][910001]["baseline"] is True
    assert m[1412][910010]["firstSeen"] == 2000
    assert _sec(a)["ts"] == 2000


def test_an_empty_zone_list_on_a_later_walk_writes_nothing_and_leaves_ts_alone():
    """[RED] [L2/L3] When the zone enumeration answers an empty table, nil, or raises, the walk is
    a no-op: no texture calls, the existing section untouched (including `ts`)."""
    for mode in ("empty", "nil", "error"):
        a = _boot(zones=(DUROTAR,), textures={1411: [ORGRIMMAR]}, t=1000)
        _walk(a)
        before = _sec(a)
        if mode == "empty":
            a.set_exploration_zones([])
        elif mode == "nil":
            a.set_exploration_zones(None)
        else:
            a.set_exploration_zones([DUROTAR], error=True)
        a.reset_exploration_api_calls()
        _walk(a, t=5000)
        assert a.exploration() == before, mode
        assert a.exploration_api_calls()["textures"] == [], mode


def test_a_walk_before_the_zone_list_is_ready_writes_nothing_and_keeps_the_baseline_open():
    """[RED] [L2/L3] A fresh character whose first PLAYER_ENTERING_WORLD finds the zone list
    empty gets no section; the next walk with zones is the baseline walk."""
    a = _boot(zones=(), textures={1411: [ORGRIMMAR]}, t=100)
    a.set_exploration_zones([])
    _walk(a)
    assert a.exploration() is None
    assert a.exploration_api_calls()["textures"] == []
    a.set_exploration_zones([DUROTAR])
    _walk(a, t=200)
    entry = _maps(a)[1411][900001]
    assert entry["baseline"] is True and entry["firstSeen"] == 200


def test_rewalking_unchanged_state_changes_nothing_but_the_section_ts():
    """[RED] [L2/L3] PLAYER_ENTERING_WORLD double-fires and event ticks over identical API state
    never flip baseline or move firstSeen."""
    a = _boot(textures={1411: [ORGRIMMAR], 1412: [VALLEY]}, t=5000)
    _walk(a)
    snapshot = _sec(a)["maps"]
    a.set_time(6000)
    a.player_entering_world()
    _rewalk_via_event(a, 6000)
    assert _sec(a)["maps"] == snapshot
    assert _sec(a)["ts"] == 6000


def test_a_known_overlay_with_changed_geometry_refreshes_geometry_and_keeps_its_history():
    """[RED] [L2] The same first fileDataID re-answered with new offsets and a new tile list
    refreshes geometry and fileDataIDs but keeps firstSeen and baseline."""
    a = _boot(zones=(DUROTAR,), textures={1411: [{"fileDataIDs": [9001], "offsetX": 1}]},
              t=1000)
    _walk(a)
    a.set_explored_textures(1411, [{"fileDataIDs": [9001, 9002], "offsetX": 9, "offsetY": 3,
                                    "textureWidth": 40, "textureHeight": 50}])
    _rewalk_via_event(a, 3000)
    entry = _maps(a)[1411][9001]
    assert entry["offsetX"] == 9 and entry["offsetY"] == 3
    assert entry["textureWidth"] == 40 and entry["textureHeight"] == 50
    assert entry["fileDataIDs"] == [9001, 9002]
    assert entry["firstSeen"] == 1000 and entry["baseline"] is True
    _rewalk_via_event(a, 4000)
    assert _maps(a)[1411][9001] == entry
    assert _sec(a)["ts"] == 4000


# =============================================================================
# Triggers (D3)
# =============================================================================
def test_a_burst_of_map_exploration_updated_events_costs_one_walk():
    """[RED] [L1/L2/L3] The event has no payload and bursts; it arms one debounced walk. Before
    the timer settles nothing is walked; afterwards there is exactly one texture call per zone
    and the discovery is present, stamped with the current time."""
    a = _boot(textures={1411: [ORGRIMMAR], 1412: [VALLEY]})
    _walk(a)
    a.reset_exploration_api_calls()
    a.set_explored_textures(1411, [ORGRIMMAR, RAZOR_HILL])
    a.set_time(6000)
    for _ in range(25):
        a.fire("MAP_EXPLORATION_UPDATED")
    assert a.exploration_api_calls()["textures"] == []
    assert 900050 not in _maps(a)[1411]
    a.flush_timers()
    calls = a.exploration_api_calls()["textures"]
    assert sorted(calls) == [1411, 1412]
    assert _maps(a)[1411][900050]["firstSeen"] == 6000


def test_baseline_survives_a_second_login_and_a_reload():
    """[RED] [L1/L3] Baseline is a property of the persisted character, not of the session: a
    logout and login, and a /reload, never re-grant it to a later discovery."""
    a = _boot(zones=(DUROTAR,), textures={1411: [ORGRIMMAR]}, t=5000)
    _walk(a)
    a.set_time(9000)
    a.logout()
    a.login()
    a.player_entering_world()
    entry = _maps(a)[1411][900001]
    assert entry["firstSeen"] == 5000 and entry["baseline"] is True
    assert _sec(a)["ts"] == 9000
    a.reload()
    a.set_time(10000)
    a.set_explored_textures(1411, [ORGRIMMAR, RAZOR_HILL])
    a.login()
    a.player_entering_world()
    m = _maps(a)[1411]
    assert m[900050]["firstSeen"] == 10000 and "baseline" not in m[900050]
    assert m[900001]["firstSeen"] == 5000 and m[900001]["baseline"] is True


def test_each_character_has_its_own_section_and_its_own_baseline():
    """[RED] [L2/L3] Exploration is per logged-in character: a second character on the same
    account gets baseline on ITS first walk, the first character's section is untouched."""
    a = _boot(zones=(DUROTAR,), textures={1411: [ORGRIMMAR]}, t=5000)
    _walk(a)
    bob_before = _sec(a, REALM, "Bob")
    b = load_addon(client="forever", player_name="Cara", player_guid="Player-4395-0000B",
                   saved_vars=a.saved_vars())
    b.set_time(8000)
    b.set_exploration_zones([DUROTAR])
    b.set_explored_textures(1411, [VALLEY.copy() | {"fileDataIDs": [777001]}])
    b.login()
    b.player_entering_world()
    cara = _sec(b, REALM, "Cara")
    assert cara["maps"][1411][777001]["baseline"] is True
    assert cara["maps"][1411][777001]["firstSeen"] == 8000
    assert 900001 not in cara["maps"][1411]
    assert b.exploration(REALM, "Bob") == bob_before


# =============================================================================
# The facet (D4, ADR 0353)
# =============================================================================
def test_forever_does_not_report_the_exploration_facet():
    """[GUARD] [L1] On the Forever profile every requirement is present, so the facet is not
    reported (and never was: it does not exist yet)."""
    a = _boot(textures={1411: [ORGRIMMAR]})
    _walk(a)
    _refresh(a)
    assert "exploration" not in (a.unavailable() or {})


def test_forever_with_the_facet_walks_and_has_a_populated_section():
    """[RED] [L1] The positive half of the Forever control: capturable AND captured."""
    a = _boot(textures={1411: [ORGRIMMAR]})
    _walk(a)
    _refresh(a)
    assert "exploration" not in (a.unavailable() or {})
    assert a.exploration() is not None and 900001 in _sec(a)["maps"][1411]


_REQUIREMENTS = [
    ("C_MapExplorationInfo.GetExploredMapTextures", "api"),
    ("C_Map.GetMapChildrenInfo", "api"),
    ("C_Map.GetFallbackWorldMapID", "api"),
    ("MAP_EXPLORATION_UPDATED", "event"),
]


@pytest.mark.parametrize("missing,kind", _REQUIREMENTS)
def test_any_one_missing_requirement_reports_the_facet_naming_it_and_writes_no_section(
        missing, kind):
    """[RED] [L1/L2/L3] Removing any ONE of the three calls or the event reports `exploration`
    naming exactly that requirement and writes no section (never an empty one)."""
    kw = {"absent_api": (missing,)} if kind == "api" else {"absent_events": (missing,)}
    a = _boot(textures={1411: [ORGRIMMAR]}, **kw)
    _walk(a)
    _refresh(a)
    name = missing if kind == "api" else f"event:{missing}"
    assert (a.unavailable() or {}).get("exploration") == [name]
    assert a.exploration() is None


def test_capture_facets_registry_names_exploration():
    """[RED] [L1] `ironledger.query.layer.CAPTURE_FACETS` labels the new facet so the capture-health
    panel can say what is missing (if it is captured, it is shown)."""
    from ironledger.query.layer import CAPTURE_FACETS

    label = CAPTURE_FACETS.get("exploration")
    assert isinstance(label, str) and label.strip()
    assert "ADR" not in label and "—" not in label


# =============================================================================
# Scope (D10)
# =============================================================================
def test_the_exploration_xp_ledger_is_unchanged_and_not_the_exploration_capture():
    """[GUARD] [L3] The 0117 exploration XP leg still writes its `character_xp`-bound row from
    the discovery message, and the message does not touch the `exploration` section."""
    a = _boot(zones=(), t=5000)
    a.login()
    a.fire("CHAT_MSG_SYSTEM", "Discovered Northshire Abbey: 35 experience gained")
    gains = a.xp_gains()
    assert gains and gains[-1]["source"] == "exploration"
    assert a.exploration() is None
