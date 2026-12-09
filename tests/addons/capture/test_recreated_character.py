"""Host-side specs for ADR 0348 D1: a recreated character starts fresh.

``entry()`` discards a stored ``chars["Realm.Name"]`` entry whose ``guid`` differs from the
live ``UnitGUID("player")`` (same name reused by a brand-new character) and starts from an
EMPTY table. An entry with no stored guid is reused; account-wide sections are untouched.
"""
from __future__ import annotations

from tests.suite_defaults import REALM, REALM_ID
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

LIVE_GUID = f"Player-{REALM_ID}-0000A"  # the harness's default player
OLD_GUID = "Player-4395-0000OLD"
KEY = f"{REALM}.Bob"


def _bob(**extra):
    c = {
        "realm": REALM, "name": "Bob", "level": 6,
        "deaths": {1: {"ts": 111, "level": 6, "zone": "STALE-ROW"}},
        "stale": True,
    }
    c.update(extra)
    return c


def _boot(db, level=1):
    a = load_addon(player_level=level, saved_vars={"Ironledger_CaptureDB": db})
    a.login()
    return a


def test_guid_change_discards_prior_entry():
    a = _boot({"v": 63, "chars": {KEY: _bob(guid=OLD_GUID)}})
    c = a.char()
    assert c["guid"] == LIVE_GUID
    assert c["level"] == 1
    assert "stale" not in c
    assert "STALE-ROW" not in repr(c.get("deaths"))


def test_same_guid_reuses_entry():
    a = _boot({"v": 63, "chars": {KEY: _bob(guid=LIVE_GUID)}})
    c = a.char()
    assert c["stale"] is True
    assert c["level"] == 6


def test_entry_without_stored_guid_is_reused():
    a = _boot({"v": 63, "chars": {KEY: _bob()}})
    c = a.char()
    assert c["stale"] is True
    assert c["guid"] == LIVE_GUID


def test_guid_change_leaves_account_wide_sections():
    # An account-wide section (ADR 0382 D10: linkTooltips stays in Ironledger_Capture; the
    # retired itemTooltips is deleted at load, so it cannot stand in here).
    tooltips = {"build-1": {"item:1234": "tip"}}
    alice = {"realm": REALM, "name": "Alice", "level": 9, "guid": "Player-4395-0000ALICE",
             "stale": True}
    a = _boot({"v": 63, "linkTooltips": tooltips,
               "chars": {KEY: _bob(guid=OLD_GUID), f"{REALM}.Alice": alice}})
    db = a.db()
    assert db["linkTooltips"] == tooltips
    assert db["chars"][f"{REALM}.Alice"] == alice


def test_schema_version_is_current_and_post_0348():
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
    assert a.db()["v"] > 63
