"""ADR 0336 -- the first-party TAXI ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per flight into a new per-character `["taxiLedger"]`
section. The capture lives in a NEW
file, `addons/Ironledger_Capture/TaxiLedger.lua`, listed in the toc after `LootLedger.lua` and
sharing the private namespace `ns`. Specs drive the REAL addon through
`tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69977, `tests/client_profiles/measurements/
forever_beta_1.60.1.69977_ledger_pass.json` `taxi`): TAXIMAP_OPENED, `TakeTaxiNode(2)`,
TAXIMAP_CLOSED x2, PLAYER_CONTROL_LOST, PLAYER_MONEY, PLAYER_CONTROL_GAINED. Everything is read
in the `TakeTaxiNode` post-hook (the map closes right after); `C_TaxiMap.GetAllTaxiNodes(mapId)`
answers entries carrying `slotIndex`, `nodeID`, `name`, `state`.

Binding rulings (R1-R10, orchestrator plan): node ids matched BY SLOT; origin = the CURRENT slot;
one pending record committed ONLY by a PLAYER_CONTROL_LOST within TAXI_TAKEOFF_WINDOW_SEC = 10 of
its hook; TAXIMAP_OPENED and PLAYER_LOGOUT discard it; TAXIMAP_CLOSED never triggers; fare 0 is a
row, an unreadable fare is a row WITHOUT `copper`, an unreadable destination name writes nothing;
ring `TAXI_LEDGER_CAP = 500`; the hook
is installed through the shared `ns.onHook`. SCHEMA_VERSION above the 75 the concurrent Legacy capture took.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and
must stay green once it lands.
"""
from __future__ import annotations

import re


from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
TAXI_API = ("TakeTaxiNode", "TaxiNodeName", "TaxiNodeCost", "TaxiNodeGetType", "NumTaxiNodes",
            "C_TaxiMap", "C_TaxiMap.GetAllTaxiNodes")
T0 = 1790000000
TB = "Thunder Bluff, Mulgore"
ORG = "Orgrimmar, Durotar"
XROADS = "Crossroads, The Barrens"
ROW = {"ts": T0, "origin": TB, "target": ORG, "copper": 48, "originNodeId": 22,
       "targetNodeId": 23, "mapId": 1456, "zone": "Thunder Bluff"}


# -- helpers -------------------------------------------------------------------

def _nodes(cost2=48, name2=ORG, current=1):
    """The measured Thunder Bluff map: slot 1 CURRENT (id 22), slot 2 Orgrimmar (id 23), slot 3
    Crossroads (id 25, fare 30)."""
    types = ["REACHABLE"] * 3
    if current:
        types[current - 1] = "CURRENT"
    return [{"name": TB, "type": types[0], "node_id": 22, "cost": 0},
            {"name": name2, "type": types[1], "node_id": 23, "cost": cost2},
            {"name": XROADS, "type": types[2], "node_id": 25, "cost": 30}]


def _world(a, *, nodes=None, **kw):
    """Stage the measured location (zone, map 1456, time) and the 3-node taxi map."""
    a.set_time(T0)
    a.set_location("Thunder Bluff")          # set_location clears the map id: set it after
    a.set_map_id(1456)
    a.set_taxi_nodes(nodes if nodes is not None else _nodes(**kw))
    return a


def _boot(client: str = "forever", world=True, **kw):
    """A booted addon on the Forever client."""
    a = load_addon(client=client, **kw)
    a.set_map_id(None)
    return _world(a) if world else a


def _fly(a, slot=2):
    """The measured sequence, hook to takeoff."""
    a.taximap_opened()
    a.take_taxi_node(slot)
    a.taxi_closed(2)
    a.control_lost()


def _then_a_healthy_flight_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal flight books exactly
    ONE row (and the earlier rejection left nothing behind)."""
    a.set_time(T0 + 500)
    _world(a)
    a.set_time(T0 + 500)
    a.take_taxi_node(2)
    a.control_lost()
    assert [(r["ts"], r["target"], r["copper"]) for r in a.taxi_ledger()] == [(T0 + 500, ORG, 48)]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(1000 + n)
    a.set_money(1000 + n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


# -- 1-5: the row and when it lands ------------------------------------------------------

def test_measured_thunder_bluff_to_orgrimmar_flight_writes_exactly_one_row():
    """[RED] The measured sequence (OPENED, TakeTaxiNode(2), CLOSED x2, CONTROL_LOST, PLAYER_MONEY,
    CONTROL_GAINED) yields ONE fully populated row; the money delta is not the source of the fare
    and the base TakeTaxiNode still ran (the hook is a post-hook)."""
    a = _boot()
    a.set_money(244)
    _fly(a)
    a.set_money(196)
    a.fire("PLAYER_MONEY")
    a.control_gained()
    a.flush_timers()
    assert a.taxi_ledger() == [ROW]
    assert a.taxi_take_calls() == [2]


def test_nothing_is_written_until_takeoff_and_taximap_closed_is_never_the_trigger():
    """[RED] The hook only arms a pending flight; TAXIMAP_CLOSED (which fires twice per flight and
    again at /reload and logout) never commits; PLAYER_CONTROL_LOST does."""
    a = _boot()
    a.taximap_opened()
    a.take_taxi_node(2)
    assert a.taxi_ledger() == [] and "taxiLedger" not in a.char()
    a.taxi_closed(2)
    assert a.taxi_ledger() == [] and "taxiLedger" not in a.char()
    a.control_lost()
    rows = a.taxi_ledger()
    assert len(rows) == 1 and rows[0]["target"] == ORG and rows[0]["copper"] == 48


def test_closed_and_control_loss_with_no_hook_write_nothing_and_no_section():
    """[RED] A stray TAXIMAP_CLOSED pair, a stun (CONTROL_LOST) and a logout with no hook create
    neither a row nor the section."""
    a = _boot()
    a.taxi_closed(2)
    a.control_lost()
    a.control_lost()
    a.logout()
    assert a.taxi_ledger() == [] and "taxiLedger" not in a.char()
    b = _boot()
    b.taxi_closed(1)
    b.reload()
    b.taxi_closed(1)
    assert b.taxi_ledger() == [] and "taxiLedger" not in b.char()
    _then_a_healthy_flight_lands_alone(a)
    _then_a_healthy_flight_lands_alone(b)


def test_a_new_hook_replaces_the_pending_flight_and_one_takeoff_writes_one_row():
    """[RED] Two hooks before one takeoff: only the second flight is booked (its own fare and
    ids), and further control losses (a stun mid-flight, a re-fired event) add nothing."""
    a = _boot()
    a.take_taxi_node(2)
    a.set_time(T0 + 1)
    a.take_taxi_node(3)
    a.control_lost()
    a.control_lost()
    a.control_gained()
    a.control_lost()
    assert a.taxi_ledger() == [{"ts": T0 + 1, "origin": TB, "target": XROADS, "copper": 30,
                                "originNodeId": 22, "targetNodeId": 25, "mapId": 1456,
                                "zone": "Thunder Bluff"}]


def test_two_identical_flights_in_one_second_are_two_rows():
    """[RED] The addon never dedups: two completed flights with the same ts, origin and target are
    two ring rows (the ingest tail ordinal tells them apart)."""
    a = _boot()
    _fly(a)
    a.control_gained()
    _fly(a)
    rows = a.taxi_ledger()
    assert len(rows) == 2 and rows[0] == rows[1] == ROW


# -- 6-9: what discards or expires a pending flight --------------------------------------

def test_taximap_reopened_discards_an_unflown_hook():
    """[RED] Reopening the taxi map abandons a hook that never took off: a later stun books
    nothing."""
    a = _boot()
    a.take_taxi_node(2)
    a.taximap_opened()
    a.control_lost()
    assert a.taxi_ledger() == []
    assert a.flightpoints() is not None      # the 0127 facet still ran on the same event
    _then_a_healthy_flight_lands_alone(a)


def test_a_hook_with_no_takeoff_is_lost_at_logout_and_at_reload():
    """[RED] PLAYER_LOGOUT and a reload drop the pending flight; a control loss afterwards
    writes nothing."""
    a = _boot()
    a.take_taxi_node(2)
    a.logout()
    a.control_lost()
    assert a.taxi_ledger() == [] and "taxiLedger" not in a.char()
    b = _boot()
    b.take_taxi_node(2)
    b.reload()
    b.control_lost()
    assert b.taxi_ledger() == []
    _then_a_healthy_flight_lands_alone(a)
    _then_a_healthy_flight_lands_alone(b)


def test_takeoff_window_a_prompt_loss_commits_and_a_stale_one_does_not():
    """[RED] R3: a CONTROL_LOST 2 s after the hook commits the row stamped at the hook; 11 s after
    (outside TAXI_TAKEOFF_WINDOW_SEC = 10) writes nothing."""
    a = _boot()
    a.set_time(1000)
    a.take_taxi_node(2)
    a.set_time(1002)
    a.control_lost()
    rows = a.taxi_ledger()
    assert len(rows) == 1 and rows[0]["ts"] == 1000
    b = _boot()
    b.set_time(1000)
    b.take_taxi_node(2)
    b.set_time(1011)
    b.control_lost()
    assert b.taxi_ledger() == [] and "taxiLedger" not in b.char()


def test_a_stale_pending_does_not_leak_into_a_later_real_flight():
    """[RED] A refused hook at t=1000 then a fresh hook and takeoff at t=2000 books only the second
    (its ts, its fare)."""
    a = _boot()
    a.set_time(1000)
    a.take_taxi_node(3)
    a.set_time(2000)
    a.take_taxi_node(2)
    a.control_lost()
    rows = a.taxi_ledger()
    assert [(r["ts"], r["target"], r["copper"]) for r in rows] == [(2000, ORG, 48)]


# -- 10-14: reads, identity, origin ------------------------------------------------------

def test_everything_is_read_in_the_hook_not_at_takeoff():
    """[RED] R2: after the hook the map closes (accessors blank), the clock and the map move on;
    the row is still the hook-time snapshot."""
    a = _boot()
    a.taximap_opened()
    a.take_taxi_node(2)
    a.taxi_closed(2)
    a.set_taxi_nodes([])                    # the closed map: every accessor answers nothing
    a.set_time(T0 + 5)
    a.set_location("Orgrimmar")
    a.set_map_id(1411)
    a.control_lost()
    assert a.taxi_ledger() == [ROW]


def test_origin_is_the_current_node_wherever_it_sits_in_the_list():
    """[RED] R1: origin is the slot whose type is CURRENT (slot 3 here), not slot 1, with its own
    node id; the destination keeps its slot's id."""
    a = _boot(world=False)
    _world(a, nodes=[{"name": ORG, "type": "REACHABLE", "node_id": 23, "cost": 48},
                     {"name": XROADS, "type": "REACHABLE", "node_id": 25, "cost": 60},
                     {"name": "Sen'jin Village, Durotar", "type": "CURRENT", "node_id": 17,
                      "cost": 0}])
    a.take_taxi_node(1)
    a.control_lost()
    row = a.taxi_ledger()[0]
    assert (row["origin"], row["originNodeId"]) == ("Sen'jin Village, Durotar", 17)
    assert (row["target"], row["targetNodeId"], row["copper"]) == (ORG, 23, 48)


def test_no_current_node_leaves_origin_and_its_id_absent():
    """[RED] R1/D8: with no CURRENT slot the origin is not guessed from the zone or slot 1."""
    a = _boot(world=False)
    _world(a, nodes=_nodes(current=0))
    a.take_taxi_node(2)
    a.control_lost()
    row = a.taxi_ledger()[0]
    assert "origin" not in row and "originNodeId" not in row
    assert (row["target"], row["targetNodeId"], row["copper"]) == (ORG, 23, 48)


def test_node_ids_are_matched_by_slot_not_by_list_position_or_name():
    """[RED] R1: the modern list is permuted and holds a second entry that shares the destination's
    NAME; the ids come from the entries whose slotIndex equals the slot."""
    a = _boot(world=False)
    _world(a, nodes=_nodes())
    a.set_taxi_modern([{"nodeID": 900, "name": ORG, "slotIndex": 7},
                       {"nodeID": 25, "name": XROADS, "slotIndex": 3},
                       {"nodeID": 23, "name": ORG, "slotIndex": 2},
                       {"nodeID": 22, "name": TB, "slotIndex": 1}])
    a.take_taxi_node(2)
    a.control_lost()
    row = a.taxi_ledger()[0]
    assert (row["originNodeId"], row["targetNodeId"]) == (22, 23)
    b = _boot(world=False)
    _world(b)
    b.set_taxi_nodes(_nodes(), modern_order=[3, 2, 1])
    b.take_taxi_node(2)
    b.control_lost()
    row = b.taxi_ledger()[0]
    assert (row["originNodeId"], row["targetNodeId"]) == (22, 23)


def test_the_node_list_is_asked_for_the_current_map_and_a_missing_map_drops_the_ids():
    """[RED] R1: GetAllTaxiNodes is called with ns.currentMapId() (1456); with a nil map no id and
    no mapId is stored while names and fare still are."""
    a = _boot()
    _fly(a)
    assert a.taxi_map_args() and set(a.taxi_map_args()) == {1456}
    b = _boot()
    b.set_map_id(None)
    b.take_taxi_node(2)
    b.control_lost()
    row = b.taxi_ledger()[0]
    assert "mapId" not in row and "originNodeId" not in row and "targetNodeId" not in row
    assert (row["origin"], row["target"], row["copper"]) == (TB, ORG, 48)


# -- 15-19: degraded and unreadable values -----------------------------------------------

def test_node_id_degradation_keeps_the_flight_and_drops_only_the_affected_ids():
    """[RED] R1/D8: no node-list accessor, a raising one, an empty list, a missing slot entry and
    secret / non-numeric ids all keep names, fare, zone and map; only the unreadable ids are
    absent; the facet is not reported unavailable."""
    base = {"ts": T0, "origin": TB, "target": ORG, "copper": 48, "mapId": 1456,
            "zone": "Thunder Bluff"}
    absent = _boot(absent_api=("C_TaxiMap.GetAllTaxiNodes",))
    raising = _boot()
    raising.set_taxi_api_error("GetAllTaxiNodes")
    empty = _boot()
    empty.set_taxi_modern([])
    partial = _boot()
    partial.set_taxi_modern([{"nodeID": 22, "name": TB, "slotIndex": 1}])
    garbage = _boot()
    garbage.set_taxi_modern([{"nodeID": "secret", "name": TB, "slotIndex": 1},
                             {"nodeID": "x", "name": ORG, "slotIndex": 2}])
    for a in (absent, raising, empty, partial, garbage):
        a.take_taxi_node(2)
        a.control_lost()
    for a in (absent, raising, empty):
        assert a.taxi_ledger() == [base]
    assert partial.taxi_ledger() == [dict(base, originNodeId=22)]
    assert garbage.taxi_ledger() == [base]
    assert "__secret__" not in garbage.saved_variables_text()
    _refresh(absent)
    assert "taxiLedger" not in (absent.unavailable() or {})


def test_unreadable_map_and_zone_are_omitted_and_the_flight_is_kept():
    """[RED] A nil map, a secret map and an absent map accessor leave `mapId` absent; a nil zone
    leaves `zone` absent; the rest of the row stays."""
    nil = _boot()
    nil.set_map_id(None)
    secret = _boot()
    secret.set_map_secret(True)
    gone = _boot(absent_api=("C_Map.GetBestMapForUnit",))
    nozone = _boot()
    nozone.set_location(None)
    nozone.set_map_id(1456)
    for a in (nil, secret, gone, nozone):
        a.take_taxi_node(2)
        a.control_lost()
    for a in (nil, secret, gone):
        row = a.taxi_ledger()[0]
        assert "mapId" not in row and row["zone"] == "Thunder Bluff" and row["copper"] == 48
    row = nozone.taxi_ledger()[0]
    assert "zone" not in row and row["mapId"] == 1456 and row["target"] == ORG
    assert "__secret__" not in secret.saved_variables_text()


def test_a_free_flight_is_a_row_with_copper_zero():
    """[RED] R4: a fare read as 0 is a real zero (key present, int 0), not an absent value."""
    a = _boot(world=False)
    _world(a, cost2=0)
    a.take_taxi_node(2)
    a.control_lost()
    row = a.taxi_ledger()[0]
    assert row["copper"] == 0 and row["target"] == ORG and row["targetNodeId"] == 23


def test_an_unreadable_fare_is_a_row_without_copper():
    """[RED] R4: a nil, secret, non-numeric, negative or raising fare keeps the flight (names, ids,
    zone, map) and stores NO `copper` key (NULL at ingest, never 0); nothing secret is stored."""
    for bad in (None, "secret", "abc", -5):
        a = _boot(world=False)
        _world(a, cost2=bad)
        a.take_taxi_node(2)
        a.control_lost()
        rows = a.taxi_ledger()
        assert len(rows) == 1, bad
        assert "copper" not in rows[0], bad
        assert (rows[0]["target"], rows[0]["targetNodeId"]) == (ORG, 23), bad
        assert "__secret__" not in a.saved_variables_text() and "abc" not in repr(rows), bad
    b = _boot()
    b.set_taxi_api_error("TaxiNodeCost")
    b.take_taxi_node(2)
    b.control_lost()
    rows = b.taxi_ledger()
    assert len(rows) == 1 and "copper" not in rows[0] and rows[0]["target"] == ORG


def test_an_unreadable_destination_name_writes_nothing():
    """[RED] R4: a nil or secret TaxiNodeName for the hooked slot writes no row and no section."""
    for bad in (None, "secret"):
        a = _boot(world=False)
        _world(a, name2=bad)
        a.take_taxi_node(2)
        a.control_lost()
        assert a.taxi_ledger() == [] and "taxiLedger" not in a.char(), bad
        assert "__secret__" not in a.saved_variables_text()
        _then_a_healthy_flight_lands_alone(a)


def test_garbage_slot_arguments_write_nothing_and_never_raise():
    """[RED] hooksecurefunc sees every caller: a nil, zero, negative, out-of-range, string,
    fractional or secret slot books no flight and raises nothing out of the hook."""
    a = _boot()
    for slot in (None, 0, -1, 4, 99, "abc", 2.5, "secret"):
        a.take_taxi_node(slot)
        a.control_lost()
    assert a.taxi_ledger() == [] and "taxiLedger" not in a.char()
    _then_a_healthy_flight_lands_alone(a)


def test_a_raising_accessor_is_contained_and_the_next_flight_still_captures():
    """[RED] A TaxiNodeName that raises inside the hook writes nothing and leaves no half-built
    pending for the next stun; the following healthy flight writes ONE row."""
    a = _boot()
    a.set_taxi_api_error("TaxiNodeName")
    a.take_taxi_node(2)                        # must not raise
    a.control_lost()
    assert a.taxi_ledger() == []
    a.set_taxi_api_error("TaxiNodeName", flag=False)
    a.set_time(T0 + 100)
    a.take_taxi_node(3)
    a.control_lost()
    rows = a.taxi_ledger()
    assert [(r["ts"], r["target"], r["copper"]) for r in rows] == [(T0 + 100, XROADS, 30)]


def test_money_events_do_not_change_the_recorded_fare():
    """[RED] copper is TaxiNodeCost at the hook: PLAYER_MONEY deltas of other sizes change nothing
    and add no row."""
    a = _boot()
    a.set_money(1000)
    a.take_taxi_node(2)
    a.control_lost()
    a.set_money(1000)
    a.fire("PLAYER_MONEY")
    a.set_money(900)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    rows = a.taxi_ledger()
    assert len(rows) == 1 and rows[0]["copper"] == 48


# -- the existing facets ---------------------------------------------------------


def test_guard_flightpoints_facet_and_the_original_takeoff_call_are_unchanged():
    """[GUARD] The ledger adds listeners and a post-hook only: the 0127 flight-points snapshot
    still records the map's nodes and the base TakeTaxiNode still runs."""
    a = _boot()
    _fly(a)
    assert set(a.flightpoints()["nodes"]) == {TB, ORG, XROADS}
    assert a.taxi_take_calls() == [2]
    assert a.is_registered("TAXIMAP_OPENED")


# -- 24-25: reload and the ring ----------------------------------------------------------

def test_reload_keeps_rows_installs_one_hook_and_drops_a_pending_flight():
    """[RED] After Addon.reload() earlier rows persist, an armed flight is dropped, and a new
    flight writes exactly ONE row (no doubled hook or listener)."""
    a = _boot()
    a.set_time(100)
    a.take_taxi_node(2)
    a.control_lost()
    a.set_time(200)
    a.take_taxi_node(2)
    a.reload()
    assert a.is_registered("PLAYER_CONTROL_LOST")
    a.control_lost()                               # the dropped pending books nothing
    a.set_time(300)
    a.take_taxi_node(2)
    a.control_lost()
    assert [r["ts"] for r in a.taxi_ledger()] == [100, 300]


def test_ring_is_capped_at_500_and_evicts_the_oldest_first():
    """[RED] TAXI_LEDGER_CAP = 500, FIFO: 501 flights leave 500 rows, the first evicted."""
    a = _boot()
    for ts in range(1, 502):
        a.set_time(ts)
        a.take_taxi_node(2)
        a.control_lost()
    rows = a.taxi_ledger()
    assert len(rows) == 500
    assert rows[0]["ts"] == 2 and rows[-1]["ts"] == 501


# -- 26-28: files, events, version -------------------------------------------------------

def test_toc_lists_the_taxi_ledger_after_the_other_ledgers_and_uses_the_shared_helpers():
    """[RED] One file per ledger, toc-listed AFTER Ironledger_Capture.lua, QuestLedger.lua and
    LootLedger.lua, starting with the private-namespace line; it uses ns.on / ns.onHook /
    ns.ringAppend / ns.currentMapId / ns.cleanNumber and keeps no inline copy (no
    hooksecurefunc, no table.remove); the default boot executes the toc's list."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "TaxiLedger.lua" in toc
    assert toc.index("TaxiLedger.lua") > toc.index("LootLedger.lua") \
        > toc.index("QuestLedger.lua") > toc.index("Ironledger_Capture.lua")
    text = (LUA_DIR / "TaxiLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    for name in ("on", "onHook", "ringAppend", "currentMapId", "cleanNumber"):
        assert re.search(rf"ns\.{name}\(", text), name
        assert not re.search(rf"function\s+ns\.{name}\b|ns\.{name}\s*=", text), name
    assert "hooksecurefunc" not in text
    assert "table.remove(" not in text
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _fly(a)
    assert len(a.taxi_ledger()) == 1


def test_forever_profile_knows_the_taxi_api_and_a_missing_required_one_is_reported():
    """[RED] The measured names are in the Forever profile and PLAYER_CONTROL_LOST is a known
    event; a client lacking a REQUIRED event or accessor reports `taxiLedger` unavailable (ADR
    0353) without bricking the addon, while missing OPTIONAL names (TaxiNodeGetType, the node
    list, the map accessor) do not."""
    profile = load_client_profile("forever")
    assert "PLAYER_CONTROL_LOST" not in profile["unknown_events"]
    assert set(TAXI_API) <= set(profile["api"])
    a = _boot()
    a.login()
    assert a.is_registered("PLAYER_CONTROL_LOST")
    _refresh(a)
    assert "taxiLedger" not in (a.unavailable() or {})

    b = _boot(absent_events=("PLAYER_CONTROL_LOST",))
    _refresh(b)
    assert b.db().get("chars"), "an unknown event must not brick the addon"
    assert "taxiLedger" in (b.unavailable() or {})
    for accessor in ("TakeTaxiNode", "TaxiNodeName", "TaxiNodeCost"):
        c = _boot(absent_api=(accessor,))
        _refresh(c)
        assert "taxiLedger" in (c.unavailable() or {}), accessor

    d = _boot(absent_api=("TaxiNodeGetType", "C_TaxiMap.GetAllTaxiNodes",
                          "C_Map.GetBestMapForUnit"))
    _refresh(d)
    assert "taxiLedger" not in (d.unavailable() or {})


def test_schema_version_is_bumped_and_written():
    """[RED] SCHEMA_VERSION moves past the 75 the concurrent Legacy System capture (ADR 0375)
    took (74 at plan time) and is the version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 76
    assert a.db().get("v") == SCHEMA_VERSION
