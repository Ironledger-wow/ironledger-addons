"""ADR 0709 "Before acceptance" -- the temporary boss-encounter probe recorder, in Ironledger_ProbeKit
(ADR 0008 D3: moved from Ironledger_Capture).

On ENCOUNTER_START and ENCOUNTER_END the addon appends to `Ironledger_ProbeKitDB.probes.encounters`
(200 newest) the event, a sequence number, time(), GetTime(), the event's arguments, the instance,
and a secret marker. Nothing else is recorded (0593's measurement no longer needs kill lines, zone
entries or BOSS_KILL). Silent in chat. Removed when ADR 0709 is built or rejected.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon


def _boot():
    a = load_addon(probekit_only=True)
    a.set_level(25)
    a.set_xp(1000, 30000)
    return a


def _probe(a):
    raw = (a.probekit_db() or {}).get("probes", {}).get("encounters", {})
    return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else list(raw)


def _list(v):
    return [v[k] for k in sorted(v)] if isinstance(v, dict) else list(v or [])


def test_a_lost_fight_records_start_and_end_with_payload_and_instance():
    a = _boot()
    a.enter_instance(48, "Blackfathom Deeps")
    a.set_time(1796335000)
    a.set_gettime(812.5)
    a.fire("ENCOUNTER_START", 1667, "Ghamoo-ra", 1, 5)
    status = a.lua.table_from([a.lua.table_from({"unitToken": "boss1", "healthPercent": 40})])
    a.fire("ENCOUNTER_END", 1667, "Ghamoo-ra", 1, 5, 0, status)
    start, end = _probe(a)
    assert start["ev"] == "ENCOUNTER_START" and end["ev"] == "ENCOUNTER_END"
    assert start["seq"] < end["seq"]
    assert _list(start["args"]) == [1667, "Ghamoo-ra", 1, 5]
    assert start["ts"] == 1796335000 and start["t"] == 812.5
    assert start["inst"] == {"name": "Blackfathom Deeps", "type": "party", "difficultyID": 1,
                             "id": 48}
    end_args = _list(end["args"])
    assert end_args[:5] == [1667, "Ghamoo-ra", 1, 5, 0]
    assert _list(end_args[5]) == [{"unitToken": "boss1", "healthPercent": 40}]
    assert "secret" not in start and "secret" not in end


def test_nothing_but_the_two_encounter_events_is_recorded():
    a = _boot()
    a.fire("PLAYER_ENTERING_WORLD", False, True)
    a.enter_instance(48, "Blackfathom Deeps")
    a.fire("PLAYER_ENTERING_WORLD", False, False)
    a.xp_kill_line("Ghamoo-ra", 410)
    a.fire("BOSS_KILL", 1667, "Ghamoo-ra")
    assert _probe(a) == []


def test_a_secret_payload_is_left_absent_and_marked():
    a = _boot()
    a.enter_instance(48, "Blackfathom Deeps")
    S = a.g.MOCK.SECRET_VALUE
    a.fire("ENCOUNTER_START", S, "Ghamoo-ra", 1, 5)
    a.fire("ENCOUNTER_END", 1667, "Ghamoo-ra", 1, 5, S, S)
    start, end = _probe(a)
    assert start["secret"] is True and dict(start["args"]) == {2: "Ghamoo-ra", 3: 1, 4: 5}
    assert end["secret"] is True and dict(end["args"]) == {1: 1667, 2: "Ghamoo-ra", 3: 1, 4: 5}


def test_only_the_200_newest_are_kept():
    a = _boot()
    for _ in range(205):
        a.fire("ENCOUNTER_START", 1667, "Ghamoo-ra", 1, 5)
    rows = _probe(a)
    assert len(rows) == 200
    assert rows[-1]["seq"] - rows[0]["seq"] == 199


def test_nothing_is_printed_and_nothing_errors():
    a = _boot()
    a.enter_instance(48, "Blackfathom Deeps")
    a.fire("ENCOUNTER_START", 1667, "Ghamoo-ra", 1, 5)
    a.fire("ENCOUNTER_END", 1667, "Ghamoo-ra", 1, 5, 0, a.lua.table_from([]))
    assert _probe(a)
    assert a.print_calls() == []
    assert a.error_handler_calls() == []
