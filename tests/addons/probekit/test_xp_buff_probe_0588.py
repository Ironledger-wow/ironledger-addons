"""ADR 0588 "Before acceptance" -- the temporary XP-buff probe recorder, in Ironledger_ProbeKit
(ADR 0008 D3: moved from Ironledger_Capture).

On CHAT_MSG_COMBAT_XP_GAIN, PLAYER_XP_UPDATE (player), PLAYER_LOGOUT, and UNIT_AURA (player) when
the buffs or their stacks changed, the addon appends to `Ironledger_ProbeKitDB.probes.xpBuffs` (300
newest) the event, a sequence number, time(), GetTime(), the bar, the rested pool, the chat line
and the player's buffs (spell id, name, stacks, duration, expiry, points). Silent in chat. Removed
when ADR 0588 is built.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon

WELL_FED = {"spellId": 1234, "name": "Well Fed", "applications": 0, "duration": 900,
            "expirationTime": 1400.5, "points": [3, 5]}
BAG = {"spellId": 5678, "name": "Cozy Sleeping Bag", "applications": 1, "duration": 0,
       "expirationTime": 0, "points": [1]}


def _boot():
    a = load_addon(probekit_only=True)
    a.set_level(35)
    a.set_xp(1000, 80000)
    a.set_rested(10836, resting=False, reststate=1)
    return a


def _probe(a):
    raw = (a.probekit_db() or {}).get("probes", {}).get("xpBuffs", {})
    return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else list(raw)


def _list(v):
    return [v[k] for k in sorted(v)] if isinstance(v, dict) else list(v or [])


def test_a_kill_records_the_bar_the_pool_and_every_buff():
    a = _boot()
    a.set_buffs([WELL_FED, BAG])
    a.set_time(1796335000)
    a.set_gettime(500.25)
    a.xp_kill_line("Zhevra Runner", 400)
    a.set_xp(1400, 80000)
    a.set_rested(10646, resting=False, reststate=1)
    a.fire("PLAYER_XP_UPDATE", "player")
    rows = _probe(a)
    assert [r["ev"] for r in rows] == ["CHAT_MSG_COMBAT_XP_GAIN", "PLAYER_XP_UPDATE"]
    chat, bar = rows
    assert chat["msg"] == "Zhevra Runner dies, you gain 400 experience."
    assert chat["xp"] == 1000 and chat["rested"] == 10836 and chat["lvl"] == 35
    assert chat["ts"] == 1796335000 and chat["t"] == 500.25
    assert bar["xp"] == 1400 and bar["rested"] == 10646 and bar["max"] == 80000
    buffs = _list(chat["buffs"])
    assert [b["id"] for b in buffs] == [1234, 5678]
    fed, bag = buffs
    assert fed["name"] == "Well Fed" and fed["n"] == 0 and fed["dur"] == 900
    assert fed["exp"] == 1400.5 and _list(fed["points"]) == [3, 5]
    assert bag["n"] == 1 and _list(bag["points"]) == [1]
    assert "secret" not in fed and "msg" not in bar


def test_unit_aura_records_only_when_the_buffs_or_stacks_change():
    a = _boot()
    a.set_buffs([BAG])
    a.fire("UNIT_AURA", "player")
    a.fire("UNIT_AURA", "player")          # same buffs: nothing
    a.set_buffs([dict(BAG, applications=2)])
    a.fire("UNIT_AURA", "player")          # a new stack
    a.fire("UNIT_AURA", "target")          # another unit: nothing
    a.set_buffs([])
    a.fire("UNIT_AURA", "player")          # the buff fell off
    rows = _probe(a)
    assert [r["ev"] for r in rows] == ["UNIT_AURA"] * 3
    assert [[b["n"] for b in _list(r["buffs"])] for r in rows] == [[1], [2], []]


def test_a_secret_value_is_left_absent_and_marked():
    a = _boot()
    a.set_buffs([dict(BAG, applications="secret", points=["secret"]), "secret"])
    a.xp_kill_line("Zhevra Runner", 400)
    buffs = _list(_probe(a)[0]["buffs"])
    assert len(buffs) == 2
    assert buffs[0]["secret"] is True and "n" not in buffs[0] and buffs[0]["id"] == 5678
    assert buffs[1] == {"secret": True}


def test_another_units_xp_update_is_ignored():
    a = _boot()
    a.fire("PLAYER_XP_UPDATE", "party1")
    assert _probe(a) == []


def test_logout_records_the_buffs_held():
    a = _boot()
    a.set_buffs([WELL_FED])
    a.fire("PLAYER_LOGOUT")
    e = _probe(a)[-1]
    assert e["ev"] == "PLAYER_LOGOUT" and _list(e["buffs"])[0]["name"] == "Well Fed"


def test_only_the_300_newest_are_kept():
    a = _boot()
    for i in range(305):
        a.fire("PLAYER_XP_UPDATE", "player")
    rows = _probe(a)
    assert len(rows) == 300
    assert rows[-1]["seq"] - rows[0]["seq"] == 299


def test_nothing_is_printed_and_nothing_errors():
    a = _boot()
    a.set_buffs([WELL_FED])
    a.xp_kill_line("Zhevra Runner", 400)
    a.fire("UNIT_AURA", "player")
    assert _probe(a)
    assert a.print_calls() == []
    assert a.error_handler_calls() == []
