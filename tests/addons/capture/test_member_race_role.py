"""Host-side specs for ADR 0449 D3: a run member (and a world group member) records the race
token, the race id and the group-assigned role.

RED phase (red-phase agent, ADR 0139). These drive the **real** addon through the mock WoW
client (`wow_addon_harness`, Forever by default per ADR 0424) and assert on the emitted
`Ironledger_CaptureDB`. The interface (ADR 0449 D3 and rulings 1 to 3):

  * a committed member in `["dungeons"][n].members` AND `["groupSessions"][n].members` carries
    `race` (UnitRace's 2nd return, the token), `raceId` (its 3rd return) and `role`
    (UnitGroupRolesAssigned: TANK, HEALER or DAMAGER); a field is ABSENT when not recorded,
    never "", false or "NONE";
  * each value is kept only if valid and not secret, each guarded independently, and an
    unreadable or raising accessor never blocks the member or the roster;
  * name, class and level stay last-seen wins; for the three new fields an answered valid
    read overwrites, a secret, absent or invalid read keeps the earlier value, and a role
    answered "NONE" clears the role;
  * the ADR 0136 write-through slot and its recovery carry the three keys;
  * D1: the Forever kill census stays empty and `dungeons.kills` stays reported unavailable;
  * `SCHEMA_VERSION` is 115.

Right-reason red: today no member carries `race`, `raceId` or `role`, so each positive
assertion on a recorded value fails against the absent key.
"""
from __future__ import annotations

from tests.suite_defaults import REALM, REALM_ID
from tests.wow_addon_harness import load_addon

PLAYER = f"Player-{REALM_ID}-0000A"  # the harness's default player
P1 = "Player-4395-B"
P2 = "Player-4395-C"
P3 = "Player-4395-D"
P4 = "Player-4395-E"
SHAPE_KEYS = {"guid", "name", "class", "level", "race", "raceId", "role"}
NEW_KEYS = {"race", "raceId", "role"}


def _list(raw):
    """A parse_file array ({1:…, 2:…}) or a plain list, as a list in key order."""
    if isinstance(raw, dict):
        return [raw[k] for k in sorted(raw)]
    return list(raw or [])


def _by_guid(members) -> dict:
    return {m["guid"]: m for m in _list(members)}


def _open(a, ts=1000, instance_id=43, name="Wailing Caverns"):
    a.set_time(ts)
    a.enter_instance(instance_id, name)
    a.fire("PLAYER_ENTERING_WORLD")


def _close(a, ts=1500):
    a.set_time(ts)
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")


def _dungeon_members(a, n=1) -> dict:
    return _by_guid(a.char()["dungeons"][n]["members"])


def _group_members(a, n=0) -> dict:
    return _by_guid(a.group_sessions()[n]["members"])


def _world_episode(a, start=100, end=200):
    """Open a world group episode with whatever is staged, then dissolve it to commit."""
    a.set_location("Elwynn Forest")
    a.set_time(start)
    a.group_roster_update()
    a.set_time(end)
    a.clear_group()
    a.group_roster_update()


def _stage_self(a, race="Human", race_id=1, role=None):
    a.add_unit("player", PLAYER, "Bob", "DRUID", 21, race=race, race_id=race_id, role=role)


def _full_dungeon(a):
    _open(a)
    _close(a)
    return _dungeon_members(a)


# ── 1. dungeon members carry race / raceId / role, self included ─────────────
def test_dungeon_members_carry_race_race_id_and_role_including_self():  # [RED]
    a = load_addon()
    _stage_self(a, race="NightElf", race_id=4, role="DAMAGER")
    a.add_unit("party1", P1, "Tank", "WARRIOR", 60, race="Dwarf", race_id=3, role="TANK")
    a.add_unit("party2", P2, "Heal", "PRIEST", 59, race="Human", race_id=1, role="HEALER")
    members = _full_dungeon(a)
    me, tank, heal = members[PLAYER], members[P1], members[P2]
    assert (me["self"], me["class"], me["level"]) == (True, "DRUID", 21)
    assert (me["race"], me["raceId"], me["role"]) == ("NightElf", 4, "DAMAGER")
    assert (tank["race"], tank["raceId"], tank["role"]) == ("Dwarf", 3, "TANK")
    assert (tank["name"], tank["class"], tank["level"]) == ("Tank", "WARRIOR", 60)
    assert (heal["race"], heal["raceId"], heal["role"]) == ("Human", 1, "HEALER")


# ── 2. world group members carry them ────────────────────────────────────────
def test_world_group_members_carry_race_race_id_and_role():  # [RED]
    a = load_addon()
    _stage_self(a, race="NightElf", race_id=4, role="DAMAGER")
    a.add_unit("party1", P1, "Friend", "MAGE", 20, race="Gnome", race_id=7, role="DAMAGER")
    a.add_unit("party2", P2, "Heal", "PRIEST", 59, race="Human", race_id=1, role="HEALER")
    _world_episode(a, 2000, 2600)
    row = a.group_sessions()[0]
    assert (row["startTs"], row["endTs"]) == (2000, 2600)
    members = _group_members(a)
    assert (members[P1]["race"], members[P1]["raceId"], members[P1]["role"]) == ("Gnome", 7, "DAMAGER")
    assert (members[P1]["name"], members[P1]["class"], members[P1]["level"]) == ("Friend", "MAGE", 20)
    assert (members[P2]["race"], members[P2]["raceId"], members[P2]["role"]) == ("Human", 1, "HEALER")
    assert (members[PLAYER]["race"], members[PLAYER]["raceId"], members[PLAYER]["role"]) == (
        "NightElf", 4, "DAMAGER")


# ── 3. identical member shape from both rosters ──────────────────────────────
def test_both_rosters_write_an_identical_member_shape_for_the_same_party():  # [RED]
    a = load_addon()
    _stage_self(a, race="Human", race_id=1, role="TANK")
    a.add_unit("party1", P1, "Friend", "DRUID", 40, race="Tauren", race_id=6, role="HEALER")
    a.add_unit("party2", P2, "Sec", "ROGUE", 55, race="Orc", race_id=2, role="DAMAGER")
    a.set_unit_secret("party2", "role")
    a.set_location("Elwynn Forest")
    a.set_time(100)
    a.group_roster_update()                    # the world episode opens
    _open(a, ts=200)                           # instance entry hands the episode off
    _close(a, ts=300)
    gm = _group_members(a)
    dm = _dungeon_members(a)
    assert a.group_sessions()[0]["endTs"] == 200
    assert set(gm) == set(dm) == {PLAYER, P1, P2}
    assert set(gm[P1]) == set(dm[P1]) == SHAPE_KEYS
    assert set(gm[P2]) == set(dm[P2]) == SHAPE_KEYS - {"role"}   # the secret role is omitted in both
    for guid in (PLAYER, P1, P2):
        assert gm[guid] == dm[guid], guid


# ── 4. role NONE is stored as nothing, in both rosters ───────────────────────
def test_role_none_is_stored_as_nothing_in_both_rosters():  # [RED]
    def stage(a):
        _stage_self(a, race="Human", race_id=1)                  # no role: the stub answers NONE
        a.add_unit("party1", P1, "Pal", "MAGE", 58, race="Gnome", race_id=7)
        a.set_unit_role("party1", "NONE")

    a = load_addon()
    stage(a)
    dm = _full_dungeon(a)
    b = load_addon()
    stage(b)
    _world_episode(b)
    gm = _group_members(b)
    for members in (dm, gm):
        assert "role" not in members[P1] and "role" not in members[PLAYER]
        assert (members[P1]["race"], members[P1]["raceId"]) == ("Gnome", 7)
        assert (members[P1]["class"], members[P1]["level"]) == ("MAGE", 58)
        assert (members[PLAYER]["race"], members[PLAYER]["raceId"]) == ("Human", 1)


# ── 5. absent race and role write a plain member ─────────────────────────────
def test_absent_race_and_role_write_a_plain_member():  # [GUARD as it falls: absence already holds]
    a = load_addon()
    a.add_unit("party1", P1, "NoRace", "HUNTER", 40)
    members = _full_dungeon(a)
    m = members[P1]
    assert not (NEW_KEYS & set(m))
    assert (m["guid"], m["name"], m["class"], m["level"]) == (P1, "NoRace", "HUNTER", 40)
    assert PLAYER in members


# ── 6. role whitelist ────────────────────────────────────────────────────────
def test_role_whitelist_keeps_tank_healer_damager_and_drops_anything_else():  # [RED]
    a = load_addon()
    _stage_self(a, race="Human", race_id=1)
    a.set_unit_role("player", 5)                                  # a number
    a.add_unit("party1", P1, "T", "WARRIOR", 60, race="Dwarf", race_id=3, role="TANK")
    a.add_unit("party2", P2, "H", "PRIEST", 60, race="Human", race_id=1, role="HEALER")
    a.add_unit("party3", P3, "D", "MAGE", 60, race="Gnome", race_id=7, role="DAMAGER")
    a.add_unit("party4", P4, "L", "ROGUE", 60, race="Orc", race_id=2, role="LEADER")
    members = _full_dungeon(a)
    assert members[P1]["role"] == "TANK"
    assert members[P2]["role"] == "HEALER"
    assert members[P3]["role"] == "DAMAGER"
    assert "role" not in members[P4] and "role" not in members[PLAYER]
    assert set(members) == {PLAYER, P1, P2, P3, P4}
    assert members[P4]["race"] == "Orc" and members[P4]["name"] == "L"
    a2 = load_addon()
    a2.add_unit("party1", P1, "E", "ROGUE", 60, race="Orc", race_id=2, role="")
    m = _full_dungeon(a2)[P1]
    assert "role" not in m and m["race"] == "Orc"


# ── 7. a secret role is omitted, the member still written ────────────────────
def test_secret_role_is_omitted_and_the_member_is_still_written():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3, role="HEALER")
    a.set_unit_secret("party1", "role")
    members = _full_dungeon(a)
    m = members[P1]
    assert "role" not in m
    assert (m["name"], m["class"], m["level"]) == ("Friend", "PRIEST", 29)
    assert (m["race"], m["raceId"]) == ("Dwarf", 3)
    assert len(a.char()["dungeons"]) == 1 and PLAYER in members


# ── 8. secret race token and race id are guarded independently ───────────────
def test_secret_race_token_and_race_id_are_guarded_independently():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "A", "TROLL", 60, race="Troll", race_id=8, role="TANK")
    a.add_unit("party2", P2, "B", "MAGE", 60, race="Dwarf", race_id=3, role="TANK")
    a.add_unit("party3", P3, "C", "MAGE", 60, race="Orc", race_id=2, role="TANK")
    a.set_unit_secret("party1", "race")                          # token secret, id readable
    a.set_unit_secret("party2", "raceId")                        # id secret, token readable
    a.set_unit_secret("party3", "race")
    a.set_unit_secret("party3", "raceId")
    members = _full_dungeon(a)
    assert "race" not in members[P1] and members[P1]["raceId"] == 8 and members[P1]["role"] == "TANK"
    assert members[P2]["race"] == "Dwarf" and "raceId" not in members[P2] and members[P2]["role"] == "TANK"
    assert "race" not in members[P3] and "raceId" not in members[P3] and members[P3]["role"] == "TANK"
    for guid, name in ((P1, "A"), (P2, "B"), (P3, "C")):
        assert members[guid]["name"] == name and members[guid]["level"] == 60
    b = load_addon()
    b.add_unit("party1", P1, "A", "TROLL", 60, race="Troll", race_id=8, role="TANK")
    b.set_unit_secret("party1", "race")
    _world_episode(b)
    gm = _group_members(b)[P1]
    assert "race" not in gm and gm["raceId"] == 8 and gm["role"] == "TANK"


# ── 9. a missing UnitGroupRolesAssigned global does not break the roster ─────
def test_missing_group_roles_accessor_does_not_break_either_roster():  # [RED]
    a = load_addon()
    a.drop_api("UnitGroupRolesAssigned")
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3)
    members = _full_dungeon(a)
    assert members[P1]["race"] == "Dwarf" and members[P1]["raceId"] == 3
    assert "role" not in members[P1] and PLAYER in members
    b = load_addon()
    b.drop_api("UnitGroupRolesAssigned")
    b.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3)
    _world_episode(b)
    gm = _group_members(b)
    assert gm[P1]["race"] == "Dwarf" and gm[P1]["raceId"] == 3
    assert "role" not in gm[P1] and PLAYER in gm


# ── 10. a raising UnitGroupRolesAssigned is contained ────────────────────────
def test_raising_group_roles_accessor_is_contained():  # [RED]
    a = load_addon()
    _stage_self(a, race="Human", race_id=1)
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3, role="__error__")
    members = _full_dungeon(a)
    assert "role" not in members[P1]
    assert (members[P1]["name"], members[P1]["class"], members[P1]["level"]) == ("Friend", "PRIEST", 29)
    assert members[P1]["race"] == "Dwarf"
    assert members[PLAYER]["self"] is True and members[PLAYER]["race"] == "Human"


# ── 11. non-string race / non-number raceId are dropped ──────────────────────
def test_non_string_race_and_non_number_race_id_are_dropped():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Bad", "MAGE", 30, race=7, race_id="3")
    a.add_unit("party2", P2, "Empty", "MAGE", 30, race="", race_id=3)
    a.add_unit("party3", P3, "Good", "MAGE", 30, race="Dwarf", race_id=3)   # control: recorded
    members = _full_dungeon(a)
    assert "race" not in members[P1] and "raceId" not in members[P1]
    assert "race" not in members[P2] and members[P2]["raceId"] == 3
    assert members[P3]["race"] == "Dwarf" and members[P3]["raceId"] == 3
    assert members[P1]["name"] == "Bad" and members[P2]["level"] == 30


# ── 12. a later answered read overwrites ─────────────────────────────────────
def test_a_later_answered_role_read_overwrites_the_earlier_one():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3, role="TANK")
    _open(a)
    a.set_unit_role("party1", "HEALER")
    a.set_unit_race("party1", "Human", 1)
    a.set_time(1200)
    a.group_roster_update()
    _close(a)
    members = _list(a.char()["dungeons"][1]["members"])
    assert [m["guid"] for m in members].count(P1) == 1
    m = _dungeon_members(a)[P1]
    assert (m["role"], m["race"], m["raceId"]) == ("HEALER", "Human", 1)


# ── 13. a later secret or absent read keeps the earlier value ────────────────
def test_a_later_secret_absent_or_invalid_read_keeps_the_earlier_values():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3, role="HEALER")
    a.add_unit("party2", P2, "Other", "MAGE", 30, race="Orc", race_id=2, role="TANK")
    _open(a)
    a.set_unit_secret("party1", "race")                          # secret later reads
    a.set_unit_secret("party1", "raceId")
    a.set_unit_secret("party1", "role")
    a.set_unit_race("party2", None, None)                        # absent later reads
    a.set_unit_role("party2", "LEADER")                          # an invalid later role
    a.g.MOCK_SET_LEVEL("party1", 30)
    a.set_time(1200)
    a.group_roster_update()
    _close(a)
    members = _dungeon_members(a)
    assert members[P1]["level"] == 30                            # the sweep itself applied
    assert (members[P1]["race"], members[P1]["raceId"], members[P1]["role"]) == ("Dwarf", 3, "HEALER")
    assert (members[P2]["race"], members[P2]["raceId"], members[P2]["role"]) == ("Orc", 2, "TANK")


# ── 14. a later role answered NONE clears the role ───────────────────────────
def test_a_later_role_answered_none_clears_the_role_and_keeps_the_race():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "WARRIOR", 60, race="Dwarf", race_id=3, role="TANK")
    _open(a)
    assert _list(a.open_run_slot()["members"])                   # the run is live
    a.set_unit_role("party1", "NONE")
    a.set_time(1200)
    a.group_roster_update()
    _close(a)
    m = _dungeon_members(a)[P1]
    assert "role" not in m
    assert (m["race"], m["raceId"]) == ("Dwarf", 3)


# ── 15. repeated roster updates give one row per guid, fields intact ─────────
def test_repeated_roster_updates_give_one_row_per_guid_with_fields_intact():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "ROGUE", 50, race="Scourge", race_id=5, role="DAMAGER")
    _open(a)
    for t in (1100, 1200, 1300):
        a.set_time(t)
        a.group_roster_update()
    live = _list(a.open_run_slot()["members"])
    assert len(live) == 2
    assert [m for m in live if m["guid"] == P1][0]["race"] == "Scourge"
    _close(a)
    committed = _list(a.char()["dungeons"][1]["members"])
    assert len(committed) == 2
    f = _dungeon_members(a)[P1]
    assert (f["race"], f["raceId"], f["role"]) == ("Scourge", 5, "DAMAGER")


# ── 16. a member who left mid-run keeps their fields in the union ────────────
def test_a_member_who_left_mid_run_keeps_their_fields_in_the_union():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "MAGE", 30, race="Gnome", race_id=7, role="DAMAGER")
    _open(a)
    a.clear_group()
    a.set_time(1200)
    a.group_roster_update()
    _close(a)
    m = _dungeon_members(a)[P1]
    assert (m["race"], m["raceId"], m["role"]) == ("Gnome", 7, "DAMAGER")


# ── 17. the write-through slot mirrors the fields while open ─────────────────
def test_the_open_run_write_through_slot_mirrors_the_member_fields():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "WARRIOR", 60, race="Orc", race_id=2, role="TANK")
    _open(a)
    slot = _by_guid(a.open_run_slot()["members"])
    assert (slot[P1]["race"], slot[P1]["raceId"], slot[P1]["role"]) == ("Orc", 2, "TANK")


# ── 18. a same-instance reload restores the fields and commits once ──────────
def test_same_instance_reload_restores_member_fields_and_commits_once():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Troll", race_id=8, role="HEALER")
    _open(a)
    a.set_unit_secret("party1", "race")                          # unreadable after the reload
    a.set_unit_secret("party1", "role")
    a.reload()
    a.login()
    _close(a, 1500)
    runs = a.char()["dungeons"]
    assert len(runs) == 1
    assert runs[1]["enteredTs"] == 1000
    m = _dungeon_members(a)[P1]
    assert (m["race"], m["raceId"], m["role"]) == ("Troll", 8, "HEALER")


# ── 19. orphaned-slot recovery commits members with the fields ───────────────
def test_orphaned_slot_recovery_commits_members_with_the_fields():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Troll", race_id=8, role="HEALER")
    _open(a)
    a.leave_instance()                                           # no entering-world edge: a crash
    a.reload()
    a.login()
    row = a.char()["dungeons"][1]
    assert "leftTs" not in row
    m = _dungeon_members(a)[P1]
    assert (m["race"], m["raceId"], m["role"]) == ("Troll", 8, "HEALER")
    assert a.open_run_slot() is None


# ── 20. a pre-change slot without the keys recovers ──────────────────────────
def test_a_pre_change_slot_without_the_keys_recovers():  # [GUARD]
    a = load_addon()
    a.seed_open_run({"id": 48, "name": "The Deadmines", "type": "party", "difficulty": "Normal",
                     "enteredTs": 2000,
                     "members": [{"guid": P1, "name": "Friend", "class": "MAGE", "level": 20}],
                     "kills": []})
    a.leave_instance()
    a.login()
    m = _dungeon_members(a)[P1]
    assert (m["guid"], m["name"], m["class"], m["level"]) == (P1, "Friend", "MAGE", 20)
    assert not (NEW_KEYS & set(m))
    assert a.open_run_slot() is None


# ── 21. a world episode open at instance entry closes with the fields ────────
def test_world_episode_open_at_instance_entry_closes_with_fields_then_the_run_opens_with_them():  # [RED]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "WARRIOR", 60, race="Human", race_id=1, role="TANK")
    a.set_location("Elwynn Forest")
    a.set_time(100)
    a.group_roster_update()
    _open(a, ts=200)
    ep = a.group_sessions()[0]
    assert ep["endTs"] == 200
    g = _group_members(a)[P1]
    assert (g["race"], g["raceId"], g["role"]) == ("Human", 1, "TANK")
    live = _by_guid(a.open_run_slot()["members"])
    assert (live[P1]["race"], live[P1]["raceId"], live[P1]["role"]) == ("Human", 1, "TANK")


# ── 22. D1: the Forever kill census stays empty and unavailable ──────────────
def test_forever_kill_census_stays_empty_and_reported_unavailable():  # [GUARD]
    a = load_addon()
    a.add_unit("party1", P1, "Friend", "PRIEST", 29, race="Dwarf", race_id=3, role="HEALER")
    _open(a)
    for _ in range(3):
        a.event_unit_died(a.SECRET)                              # UNIT_DIED with a secret unitGUID
        a.party_kill(attacker_guid=a.SECRET, target_guid=a.SECRET)
        a.xp_kill_line("Earthborer", 28, rested=None)
    a.event_unit_died("Creature-0-1-2-3-11520-0001")
    _close(a)
    run = a.char()["dungeons"][1]
    assert list(_list(run.get("kills"))) == []
    a.set_money(5000)
    a.set_time(2000)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    assert a.unavailable()["dungeons.kills"] == ["CombatLogGetCurrentEventInfo"]


# ── 23. SCHEMA_VERSION is at least 115 (later ADRs bump it) ──────────────────
def test_the_emitted_schema_version_is_at_least_115():
    a = load_addon()
    _full_dungeon(a)
    assert a.db().get("v") >= 115
