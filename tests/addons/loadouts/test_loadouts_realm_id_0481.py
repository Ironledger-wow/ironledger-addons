"""ADR 0481 (the addons record the realm id on everything they key by realm), Ironledger_Loadouts half.
Red phase (ADR 0139), authored from the synthesized plan `0481_red_plan.md`.

A Ironledger_Loadouts character entry gains `realmId` (a number, read from the player GUID at WRITE time;
absent when the GUID is unavailable) and keeps its `"<realm>.<name>"` key, which is `.Bob`
when the client answers a blank realm name. A write is never refused for a blank or nil name.
Tags: [RED] fails until the feature lands, [GUARD] passes today and must stay green.
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon

BETA = "wow_classic_beta"
GUID_6923 = "Player-6923-01DF5496"
GUID_6924 = "Player-6924-01DF5496"


def m(name, icon=1, body=""):
    return {"name": name, "icon": icon, "body": body}


def _boot(realm="", guid=GUID_6923, saved=None):
    a = load_addon(loadouts_only=True, player_name="Bob", realm=realm, player_guid=guid,
                   cvars={"agentUID": BETA}, saved_vars=saved)
    a.set_time(1000)
    a.set_macros(character=[m("Heal", 132, "/cast Heal")])
    return a


def _chars(a):
    return ((a.loadouts_db() or {}).get("products") or {}).get(BETA, {}).get("chars", {})


def test_loadouts_capture_on_71037_writes_blank_realm_entry_with_realm_id():
    """[RED] D2: the blank-realm entry keeps its `.Bob` key and carries the GUID's id."""
    a = _boot()
    a.stage_realm_71037()
    a.login()
    a.flush_timers()
    assert list(_chars(a)) == [".Bob"]
    assert a.loadouts_set(BETA, realm="", name="Bob") == {
        "realm": "", "name": "Bob", "realmId": 6923, "ts": 1000,
        "macros": [m("Heal", 132, "/cast Heal")]}


def test_loadouts_named_realm_entry_keeps_key_and_adds_id():
    """[RED] D2/D3: a named realm keeps `<realm>.Bob` and `realm`, and gains the id."""
    a = _boot(realm=REALM)
    a.login()
    a.flush_timers()
    s = a.loadouts_set(BETA, realm=REALM, name="Bob")
    assert s["realm"] == REALM
    assert s.get("realmId") == 6923


def test_loadouts_realm_id_is_read_at_write_time_not_schedule_time():
    """[RED] D2: the debounced capture reads the id when it writes, not when it was scheduled."""
    a = _boot()
    a.login()
    a.flush_timers()
    a.set_macros(character=[m("Heal", 132, "/cast Heal"), m("Pull")])
    a.update_macros()   # schedules the debounced capture

    a.set_player_guid(GUID_6924)
    a.flush_timers()

    assert _chars(a)[".Bob"].get("realmId") == 6924


def test_loadouts_existing_entry_gains_realm_id_on_next_write():
    """[RED] An entry written before this change gains `realmId` on the next write, under
    the same key (no second key)."""
    saved = {"Ironledger_LoadoutsDB": {"v": 1, "products": {BETA: {"chars": {".Bob": {
        "realm": "", "name": "Bob", "ts": 50, "macros": [m("Old")]}}}}}}
    a = _boot(saved=saved)
    a.login()
    a.flush_timers()
    assert list(_chars(a)) == [".Bob"]
    assert _chars(a)[".Bob"].get("realmId") == 6923


def test_loadouts_nil_guid_still_writes_without_realm_id():
    """[GUARD] D4: no GUID at write time: the entry is written under `.Bob`, no `realmId`."""
    a = _boot()
    a.set_player_guid(None)
    a.login()
    a.flush_timers()
    s = a.loadouts_set(BETA, realm="", name="Bob")
    assert s is not None
    assert "realmId" not in s


def test_loadouts_nil_realm_name_still_writes():
    """[RED] D4: `GetRealmName()` answering nil is a blank name: the entry is written under
    `.Bob` with `realm == ""` and the id."""
    a = _boot(realm=None)
    a.login()
    a.flush_timers()
    assert list(_chars(a)) == [".Bob"]
    assert _chars(a)[".Bob"]["realm"] == ""
    assert _chars(a)[".Bob"].get("realmId") == 6923


def test_loadouts_blank_realm_current_set_is_excluded_from_menu_but_others_listed():
    """[GUARD] The load menu leaves out the current set when the realm is blank (name only
    decides) and lists the others."""
    saved = {"Ironledger_LoadoutsDB": {"v": 1, "products": {BETA: {"chars": {
        ".Bob": {"realm": "", "name": "Bob", "realmId": 6923, "ts": 50, "macros": [m("A")]},
        ".Zed": {"realm": "", "name": "Zed", "realmId": 6923, "ts": 50, "macros": [m("B")]},
    }}}}}
    a = _boot(saved=saved)
    a.stage_realm_71037()

    entries = a.loadouts_menu_entries()

    assert [e["label"].split(" - ")[0] for e in entries] == ["Zed"]
    assert entries[0]["key"] == ".Zed"
