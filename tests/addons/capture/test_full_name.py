"""Host-side specs for ADR 0342: a character's name is the client's full name.

RED phase (ADR 0139): the addon reads `UnitName("player")`'s first value, which on the
70009 client is the first name only, so a character with a surname is keyed and stored
under a truncated name. Green routes every name read through a file-local
`unitName(unit)` == `GetUnitName(unit, false)` and bumps `SCHEMA_VERSION` to 62.

The harness models the split (`UnitName` -> first name, surname-or-realm) and the full
name (`GetUnitName`); see `tests/wow_addon_harness.py` (ADR 0342 harness additions).
"""
from __future__ import annotations

import re

from ironledger.ingest.capture.dungeon import dungeons_from_chars
from tests.addons.capture.test_guild import _install_guild, _stock_guild
from tests.suite_defaults import GAME, REALM, REALM_ID
from tests.wow_addon_harness import _ADDON, SCHEMA_VERSION, Addon, load_addon

PLAYER = f"Player-{REALM_ID}-0000A"
FRIEND = "Player-4395-B"


def _keys(a):
    return list(a.db().get("chars", {}))


def _only_char(a):
    """The single character table, whatever its key (so a wrong key fails the NAME assert
    of a member-writer test rather than erroring on a lookup)."""
    chars = a.db()["chars"]
    assert len(chars) == 1, list(chars)
    return next(iter(chars.values()))


def _flat(raw):
    raw = raw or {}
    return [raw[k] for k in sorted(raw)]


def _names(members):
    return {m["guid"]: m["name"] for m in members}


def _cabbage(**kw):
    return load_addon(player_name="Cabbage", player_surname="Supreme", **kw)


def _booted_with(db, name="Cabbage", surname="Supreme"):
    a = Addon(saved_vars={"Ironledger_CaptureDB": db})
    a.g.MOCK_SET_REALM(REALM)
    a.add_unit("player", PLAYER, name, "DRUID", 21, None, surname)
    return a


def _run(a, members=()):
    a.set_time(1000)
    a.enter_instance(43, "Wailing Caverns"); a.fire("PLAYER_ENTERING_WORLD")
    for unit, guid, name, kw in members:
        a.add_unit(unit, guid, name, "PRIEST", 22, None, kw.get("surname"), kw.get("realm"))
    a.fire("GROUP_ROSTER_UPDATE")
    a.set_time(1500)
    a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")
    return _flat(_only_char(a)["dungeons"][1]["members"])


def _episode(a, steps):
    """Open a world group episode, apply `steps` (each a roster mutation + update), close."""
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    for step in steps:
        step()
        a.group_roster_update()
    a.set_time(1600)
    a.clear_group(); a.group_roster_update()
    return _flat(_only_char(a)["groupSessions"][1]["members"])


# -- profile key and name -------------------------------------------------------------
def test_entry_key_and_name_are_the_full_name():
    a = _cabbage(); a.login()
    assert _keys(a) == [f"{REALM}.Cabbage Supreme"]
    assert a.db()["chars"][f"{REALM}.Cabbage Supreme"]["name"] == "Cabbage Supreme"


def test_key_stable_across_captures():
    a = load_addon(player_name="Lurch", player_surname="Addàms")
    a.login(); a.bag_update(); a.logout()
    assert _keys(a) == [f"{REALM}.Lurch Addàms"]
    assert a.db()["chars"][f"{REALM}.Lurch Addàms"]["name"] == "Lurch Addàms"


def test_player_without_surname_keeps_plain_key():
    a = load_addon(); a.login()
    assert _keys(a) == [f"{REALM}.Bob"]
    assert a.db()["chars"][f"{REALM}.Bob"]["name"] == "Bob"


def test_neighbouring_profile_fields_unaffected():
    a = _cabbage(player_class="WARRIOR", player_level=11, player_race="Orc"); a.login()
    c = a.db()["chars"].get(f"{REALM}.Cabbage Supreme", {})
    assert c.get("name") == "Cabbage Supreme"
    assert (c.get("class"), c.get("level"), c.get("race")) == ("WARRIOR", 11, "Orc")


def test_relogin_is_idempotent():
    a = _cabbage(); a.login()
    b = _booted_with(a.db()); b.login()
    assert _keys(b) == [f"{REALM}.Cabbage Supreme"]


# -- self-heal and no migration -------------------------------------------------------
def test_login_recipes_self_heal_uses_full_name_key():
    stale = {"UNKNOWN": {"ts": 1}}
    db = {"v": 61, "chars": {
        f"{REALM}.Cabbage Supreme": {"name": "Cabbage Supreme",
                                       "recipes": {**stale, "Tailoring": {"y": 2}}},
        f"{REALM}.Cabbage": {"name": "Cabbage", "recipes": dict(stale)},
    }}
    a = _booted_with(db); a.login()
    chars = a.db()["chars"]
    assert "UNKNOWN" not in chars[f"{REALM}.Cabbage Supreme"]["recipes"]
    assert chars[f"{REALM}.Cabbage Supreme"]["recipes"]["Tailoring"] == {"y": 2}
    assert "UNKNOWN" in chars[f"{REALM}.Cabbage"]["recipes"]


def test_stale_short_name_entry_is_not_migrated():
    seed = {"name": "Cabbage", "level": 9, "class": "DRUID"}
    a = _booted_with({"v": 61, "chars": {f"{REALM}.Cabbage": dict(seed)}})
    a.login(); a.bag_update(); a.logout()
    chars = a.db()["chars"]
    assert chars.get(f"{REALM}.Cabbage") == seed
    assert chars.get(f"{REALM}.Cabbage Supreme", {}).get("name") == "Cabbage Supreme"
    assert set(chars) == {f"{REALM}.Cabbage", f"{REALM}.Cabbage Supreme"}


# -- guild rank -----------------------------------------------------------------------
def _guild_roster(a, roster, info_rank=("Recruit", 4)):
    _install_guild(a)
    _stock_guild(a, name="Some Guild", rank=info_rank[0], rank_index=info_rank[1], roster=roster)
    a.login()
    a.fire("GUILD_ROSTER_UPDATE")
    return _only_char(a)["guild"]


def test_guild_rank_matches_self_row_by_full_name():
    g = _guild_roster(_cabbage(), [("Cabbage", "Peon", 3, 9, "Druid", 0),
                                   ("Cabbage Supreme", "Officer", 1, 21, "Druid", 0)])
    assert (g["rankName"], g["rankIndex"], g["guildName"]) == ("Officer", 1, "Some Guild")


def test_guild_rank_falls_back_when_no_full_name_row():
    g = _guild_roster(_cabbage(), [("Cabbage", "Peon", 3, 9, "Druid", 0)])
    assert (g["rankName"], g["rankIndex"]) == ("Recruit", 4)


def test_guild_rank_for_surnameless_player():
    g = _guild_roster(load_addon(), [("Bob", "Officer", 1, 21, "Druid", 0)])
    assert g["rankName"] == "Officer"


# -- member writers -------------------------------------------------------------------
def test_dungeon_run_member_names_are_full_names():
    a = _cabbage()
    members = _run(a, [("party1", FRIEND, "Lurch", {"surname": "Addàms"})])
    assert _names(members) == {PLAYER: "Cabbage Supreme", FRIEND: "Lurch Addàms"}
    assert {m["guid"]: m.get("self") for m in members}[PLAYER] is True


def test_dungeon_run_full_names_through_ingest_parser():
    a = _cabbage()
    _run(a, [("party1", FRIEND, "Lurch", {"surname": "Addàms"})])
    runs = dungeons_from_chars(a.db()["chars"], GAME)
    assert len(runs) == 1
    assert {m["member_name"] for m in runs[0]["members"]} == {"Cabbage Supreme", "Lurch Addàms"}


def test_group_episode_member_names_are_full_names():
    a = _cabbage()
    members = _episode(a, [lambda: a.add_unit("party1", FRIEND, "Tittee", "MAGE", 20, None, "Supreme")])
    assert _names(members) == {PLAYER: "Cabbage Supreme", FRIEND: "Tittee Supreme"}


def test_raid_member_names_are_full_names():
    a = _cabbage()
    a.set_raid(True)
    members = _episode(a, [lambda: (a.add_unit("raid1", FRIEND, "Ann", "MAGE", 20, None, "Supreme"),
                                    a.add_unit("raid2", "Player-4395-C", "Bo", "MAGE", 20))])
    assert {m["name"] for m in members if not m.get("self")} == {"Ann Supreme", "Bo"}


def test_member_name_last_seen_wins_by_guid():
    a = load_addon()
    members = _episode(a, [lambda: a.add_unit("party1", FRIEND, "Lurch", "MAGE", 20),
                           lambda: a.add_unit("party1", FRIEND, "Lurch", "MAGE", 20, None, "Addàms")])
    mine = [m for m in members if m["guid"] == FRIEND]
    assert len(mine) == 1 and mine[0]["name"] == "Lurch Addàms"


def test_group_member_without_surname_keeps_plain_name():
    a = _cabbage()
    members = _episode(a, [lambda: a.add_unit("party1", FRIEND, "Friend", "MAGE", 20)])
    assert _names(members)[FRIEND] == "Friend"


def test_cross_realm_member_has_no_realm_suffix():
    a = load_addon()
    members = _episode(a, [lambda: a.add_unit("party1", FRIEND, "Xaviera", "MAGE", 20,
                                              None, None, "Ravenholdt")])
    assert _names(members)[FRIEND] == "Xaviera"
    calls = a.get_unit_name_calls()
    assert len(calls) >= 1
    assert any(u == "party1" for u, _ in calls)
    assert all(show is False for _, show in calls)


def test_realm_and_surname_together_yield_surname_only():
    a = load_addon()
    members = _episode(a, [lambda: a.add_unit("party1", FRIEND, "Ann", "MAGE", 20,
                                              None, "Supreme", "Faerlina")])
    assert _names(members)[FRIEND] == "Ann Supreme"


def test_empty_party_slots_are_no_ops():
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.add_unit("party1", FRIEND, "Friend", "MAGE", 20)   # party2..4 absent
    a.group_roster_update()
    a.clear_group(); a.group_roster_update()
    members = _flat(_only_char(a)["groupSessions"][1]["members"])
    assert set(_names(members)) == {PLAYER, FRIEND}


# -- accessor contract ----------------------------------------------------------------
def test_every_name_read_passes_false():
    a = _cabbage(); a.login()
    calls = a.get_unit_name_calls()
    assert calls
    assert any(u == "player" for u, _ in calls)
    assert all(show is False for _, show in calls)


def _code():
    src = _ADDON.read_text()
    src = re.sub(r"--\[(=*)\[.*?\]\1\]", "", src, flags=re.S)
    return re.sub(r"--.*", "", src)


def test_no_direct_unitname_call_in_addon_source():
    code = _code()
    assert re.findall(r"(?<![A-Za-z0-9_])UnitName\s*\(", code) == []
    assert re.search(r"local\s+function\s+unitName\s*\(\s*unit\s*\)", code)
    assert re.search(r"GetUnitName\s*\(\s*unit\s*,\s*false\s*\)", code)


def test_schema_version_is_at_least_62():
    a = load_addon(); a.login()
    assert SCHEMA_VERSION >= 62
    assert a.db()["v"] == SCHEMA_VERSION


def test_harness_models_the_70009_split():
    a = _cabbage()
    assert tuple(a.g.UnitName("player")) == ("Cabbage", "Supreme")
    assert a.g.GetUnitName("player", False) == "Cabbage Supreme"
    a.add_unit("party1", FRIEND, "Bob", "MAGE", 20)
    assert a.g.UnitName("party1")[0] == "Bob" and a.g.GetUnitName("party1", False) == "Bob"
    a.add_unit("party2", "Player-4395-C", "Name", "MAGE", 20, None, None, "Realm")
    assert a.g.GetUnitName("party2", True) == "Name-Realm"
    assert a.g.GetUnitName("party2", False) == "Name"
