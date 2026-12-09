"""ADR 0392 pass 1, part 1 -- group loot rolls, Lua addon side (red phase, ADR 0139).

Ironledger_Capture gains `addons/Ironledger_Capture/LootRolls.lua`, which reads the client's loot history
(`C_LootHistory`) and writes a per-character `["lootRolls"]` ARRAY: a ring of the 1,000 most recent
drops in first-seen order, one entry per drop, updated IN PLACE by the drop's identity
(encounterId, lootListKey, startTime). Specs drive the REAL addon through `tests/wow_addon_harness.py`
(client `forever`) and assert on the emitted `Ironledger_CaptureDB`.

Ground truth for every API shape and number is the in-game measurement
`tests/client_profiles/measurements/forever_beta_1.60.1.70338_loot_rolls.json` (two trash rolls in a
two-player party, encounter 0 "Miscellaneous", times in MILLISECONDS on the `GetTime()` clock).

Orchestrator rulings this file pins (R-numbers are the plan's):
  R1  `["lootRolls"]` is a 1-based array, cap `ns.LOOT_ROLLS_CAP = 1000`, FIFO eviction by position;
      a known identity is updated in place (position, ts, mapId kept), an unknown one appends; a drop
      re-seen after its entry was evicted appends as a new entry.
  R2  Booleans resolved/allPassed/isTied/isWinner/isSelf are always present; a nil or secret optional
      field is omitted; a real 0 is kept; `winnerGuid` is `drop.winner.playerGUID` (the API's `winner`
      is a roll-info TABLE); `resolved` = winner present or allPassed; `itemId` is parsed from
      `item:(%d+)`; an unparseable link keeps `itemLink` only.
  R3  `ts = floor(time() - elapsed + 0.5)`, `elapsed = (GetLootHistoryTime() - startTime) / 1000`
      clamped to >= 0, computed at first sight only. A nil, secret or non-numeric startTime or history
      time skips the drop.
  R4  `mapId` is the map at first sight only.
  R5  Rollers keep the client's order; a roller with no guid is dropped; a duplicate guid keeps the
      first; empty `rollInfos` still writes the drop with `rollers = {}`.
  R6  A secret field is omitted; a re-read replaces the whole entry except ts, mapId and position.
  R7  Immediate triggers: UPDATE_DROP reads only `GetSortedInfoForDrop`, UPDATE_ENCOUNTER reads
      `GetSortedDropsForEncounter`; a nil/empty answer or a raising getter writes nothing and erases
      nothing; CLEAR_HISTORY and PLAYER_LOGOUT are not listened to (every read is already written). START_LOOT_ROLL,
      LOOT_ITEM_ROLL_WON, LOOT_ROLLS_COMPLETE, CHAT_MSG_LOOT are not read.
  R8  Facet `lootRolls` (0353) with one alternative, not gated on a class or on Journalator.

Tags: [RED] fails today because `LootRolls.lua` does not exist; [GUARD] passes today and must stay
green. Lens origin in brackets: L1 contract, L2 adversarial, L3 stateful.
"""
from __future__ import annotations

import copy
import json
import re

import pytest

from tests.wow_addon_harness import Addon, addon_dir, load_addon

LUA_DIR = addon_dir()
MEASUREMENT = (LUA_DIR.parent.parent / "tests" / "client_profiles" / "measurements"
               / "forever_beta_1.60.1.70338_loot_rolls.json")

# -- measured fixtures ------------------------------------------------------------------------

SELF = "Player-4613-0001A0A0"
PARTNER = "Player-4613-0002B0B0"
THIRD = "Player-4613-0003C0C0"

L818 = "|cnIQ2:|Hitem:818::::::::6:1490:::::::::|h[Tigerseye]|h|r"
L774 = "|cnIQ2:|Hitem:774::::::::6:1490:::::::::|h[Malachite]|h|r"

KEY_A = 428646915
START_A = 1582155942
KEY_B = 160231937
START_B = 1582796335

T0 = 1791780000           # time() at the first (open) read of drop A
NOW_OPEN = 1582157698     # GetLootHistoryTime() at the open read (1756 ms after START_A)
NOW_DONE = 1582160963     # ... at the resolving read (5021 ms after START_A)
TS_A = 1791779998         # round(T0 - 1.756)

# Every read is written at once, so the clear and the logout leave nothing unwritten (D2, ruling 4):
# the facet listens to the two history updates only.
EVENTS = ("LOOT_HISTORY_UPDATE_DROP", "LOOT_HISTORY_UPDATE_ENCOUNTER")


def _roller(guid, name, klass, state=3, roll=None, win=False, me=False):
    r = {"guid": guid, "name": name, "class": klass, "is_self": me, "state": state,
         "is_winner": win}
    if roll is not None:
        r["roll"] = roll
    return r


def _open_rollers():
    """The measured open read: the partner chose Greed (3), the character has not (4)."""
    return [_roller(PARTNER, "Partner", "ROGUE", 3), _roller(SELF, "Me", "WARLOCK", 4, me=True)]


def _won_rollers():
    """The measured resolution: the character's Greed 11 beat the partner's 9 (order flips)."""
    return [_roller(SELF, "Me", "WARLOCK", 3, 11, True, True),
            _roller(PARTNER, "Partner", "ROGUE", 3, 9)]


def _drop(key=KEY_A, link=L818, start=START_A, own=4, rollers=None, enc=0, winner=None,
          duration=60000, **extra):
    d = {"encounter_id": enc, "loot_list_key": key, "item_link": link, "own_state": own,
         "start_time": start, "duration": duration, "winner_guid": winner,
         "rollers": _open_rollers() if rollers is None else rollers}
    d.update(extra)
    return d


def _won_drop(**kw):
    kw.setdefault("own", 3)
    kw.setdefault("winner", SELF)
    kw.setdefault("rollers", _won_rollers())
    return _drop(**kw)


def _boot(*, now_ms=NOW_OPEN, drops=None, t=T0, map_id=1411, **kw):
    """A Forever boot at `t` on `map_id` with the history staged (no event fired)."""
    a = load_addon(client="forever", **kw)
    a.set_time(t)
    a.set_map_id(map_id)
    if drops is not None:
        a.set_loot_history(drops, now_ms, encounters={0: "Miscellaneous"})
    return a


def _drop_event(a, key=KEY_A, enc=0):
    a.fire("LOOT_HISTORY_UPDATE_DROP", enc, key)


def _first(a):
    rows = a.loot_rolls()
    assert rows, "no lootRolls entry was written"
    return rows[0]


def _report(a):
    return a.unavailable() or {}


# -- registration ---------------------------------------------------------------------------

def test_loot_rolls_lua_is_toc_listed_after_core_and_four_listeners_register():
    """[RED] L1/L3: the file is listed after Ironledger_Capture.lua, takes the private namespace on its
    first line, and the four listeners register on Forever."""
    toc = (LUA_DIR / "Ironledger_Capture.toc").read_text()
    assert "LootRolls.lua" in toc and toc.index("LootRolls.lua") > toc.index("Ironledger_Capture.lua")
    assert re.search(r"^local _, ns = \.\.\.", (LUA_DIR / "LootRolls.lua").read_text(), re.M)
    a = load_addon(client="forever")
    for event in EVENTS:
        assert a.is_registered(event), event


def test_the_addon_schema_version_is_bumped_past_100():
    """[RED] L3 (D12): the capture ships in a SCHEMA_VERSION bump (no literal is pinned)."""
    a = load_addon(client="forever")
    a.login()
    assert a.db()["v"] > 100


def test_the_ring_cap_constant_is_one_thousand_not_the_loot_ledgers_two_thousand():
    """[RED] L2 (R1): `ns.LOOT_ROLLS_CAP` is the ADR's 1,000."""
    a = load_addon(client="forever")
    assert a._ns["LOOT_ROLLS_CAP"] == 1000


# -- a drop becomes one entry ---------------------------------------------------------------

def test_first_update_of_an_open_roll_writes_one_unresolved_entry_with_every_field():
    """[RED] L1/L3 (D3, D4): the measured open read. ts = round(T0 - 1.756); startTime, duration in ms
    verbatim; booleans explicit; no winnerGuid; no roll on either roller (nil until resolution)."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 1
    assert rows[0] == {
        "ts": TS_A, "startTime": START_A, "encounterId": 0, "encounterName": "Miscellaneous",
        "lootListKey": KEY_A, "itemId": 818, "itemLink": L818, "mapId": 1411, "ownState": 4,
        "resolved": False, "allPassed": False, "isTied": False, "duration": 60000,
        "rollers": [
            {"guid": PARTNER, "name": "Partner", "class": "ROGUE", "state": 3,
             "isWinner": False, "isSelf": False},
            {"guid": SELF, "name": "Me", "class": "WARLOCK", "state": 4,
             "isWinner": False, "isSelf": True}]}
    assert "winnerGuid" not in rows[0]
    assert all("roll" not in r for r in rows[0]["rollers"])


def test_the_resolving_update_rewrites_the_same_entry_in_place_keeping_ts_and_map():
    """[RED] L1/L2/L3 (D3): the second read replaces the entry's content, never its ts (a recompute
    would give 1791780004 - 5.021 = ...999), mapId, startTime or position; the roller order is the
    client's new one."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    a.set_time(T0 + 4)
    a.set_map_id(1412)
    a.set_loot_history([_won_drop()], NOW_DONE, encounters={0: "Miscellaneous"})
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 1
    e = rows[0]
    assert (e["ts"], e["mapId"], e["startTime"]) == (TS_A, 1411, START_A)
    assert (e["resolved"], e["ownState"], e["winnerGuid"]) == (True, 3, SELF)
    assert e["rollers"] == [
        {"guid": SELF, "name": "Me", "class": "WARLOCK", "state": 3, "roll": 11,
         "isWinner": True, "isSelf": True},
        {"guid": PARTNER, "name": "Partner", "class": "ROGUE", "state": 3, "roll": 9,
         "isWinner": False, "isSelf": False}]


def test_ts_is_fixed_at_first_sight_even_when_the_wall_clock_runs_ahead_of_the_history():
    """[RED] L3 (D3): 600 s of wall clock the history clock did not see must not move ts."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    a.set_time(T0 + 600)
    a.set_loot_history([_won_drop()], NOW_DONE, encounters={0: "Miscellaneous"})
    _drop_event(a)
    assert [e["ts"] for e in a.loot_rolls()] == [TS_A]
    assert _first(a)["resolved"] is True


@pytest.mark.parametrize("elapsed_ms, expected", [
    (1400, 999999), (1600, 999998), (5021, 999995), (1244, 999999), (500, 1000000), (0, 1000000)])
def test_ts_is_the_nearest_second_of_the_elapsed_milliseconds(elapsed_ms, expected):
    """[RED] L2/L3 (R3): time() 1,000,000 minus elapsed ms/1000, rounded to the nearest second (not
    floored, not ceiled, not treated as seconds)."""
    a = _boot(t=1000000, now_ms=2000000,
              drops=[_drop(start=2000000 - elapsed_ms)])
    _drop_event(a)
    assert [e["ts"] for e in a.loot_rolls()] == [expected]


def test_a_history_clock_behind_the_start_time_never_moves_ts_into_the_future():
    """[RED] L2 (R3): GetLootHistoryTime() 1000 < startTime 5000 clamps elapsed to 0, so ts == time()."""
    a = _boot(t=1000000000, now_ms=1000, drops=[_drop(start=5000)])
    _drop_event(a)
    assert [e["ts"] for e in a.loot_rolls()] == [1000000000]


def test_two_trash_rolls_in_encounter_zero_are_two_entries_in_arrival_order():
    """[RED] L1/L3 (D10): trash drops share encounter 0 and differ by lootListKey/startTime."""
    drop_b = _drop(key=KEY_B, link=L774, start=START_B, own=3, winner=PARTNER,
                   rollers=[_roller(PARTNER, "Partner", "ROGUE", 3, 83, True),
                            _roller(SELF, "Me", "WARLOCK", 3, 82, me=True)])
    a = _boot(t=T0 + 779, now_ms=1582818906, drops=[_won_drop(), drop_b])
    _drop_event(a, KEY_A)
    _drop_event(a, KEY_B)
    rows = a.loot_rolls()
    assert [(e["encounterId"], e["lootListKey"], e["itemId"]) for e in rows] == [
        (0, KEY_A, 818), (0, KEY_B, 774)]
    assert rows[1]["winnerGuid"] == PARTNER
    assert [r["roll"] for r in rows[1]["rollers"]] == [83, 82]
    assert rows[1]["ts"] == 1791780756   # 1791780779 - 22.571 = ...756.429


def test_a_double_fire_and_overlapping_triggers_are_idempotent():
    """[RED] L3: the same read three ways leaves one identical entry."""
    a = _boot(now_ms=NOW_DONE, drops=[_won_drop()])
    _drop_event(a)
    snapshot = copy.deepcopy(a.loot_rolls())
    assert len(snapshot) == 1
    _drop_event(a)
    _drop_event(a)
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    _drop_event(a)
    assert a.loot_rolls() == snapshot


# -- the encounter trigger ------------------------------------------------------------------

def test_update_encounter_rereads_every_drop_of_that_encounter_only():
    """[RED] L1/L2/L3 (D2): UPDATE_ENCOUNTER reads GetSortedDropsForEncounter and writes every drop
    with the encounter's name; a drop under another encounter is untouched."""
    drop_b = _drop(key=KEY_B, link=L774, start=START_B)
    other = _drop(key=99, link=L774, start=START_B + 1, enc=7)
    a = _boot(now_ms=1582818906, drops=[_drop(), drop_b, other])
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    rows = a.loot_rolls()
    assert [e["lootListKey"] for e in rows] == [KEY_A, KEY_B]
    assert [e["itemId"] for e in rows] == [818, 774]
    assert all(e["encounterName"] == "Miscellaneous" for e in rows)


def test_update_drop_reads_only_the_drop_getter_and_update_encounter_only_the_encounter_getter():
    """[RED] L3 (R7): the trigger decides which getter is read."""
    a = _boot(drops=[_drop(), _drop(key=KEY_B, link=L774, start=START_B)])
    a.reset_loot_history_calls()
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    calls = [c[0] for c in a.loot_history_calls()]
    assert "GetSortedDropsForEncounter" in calls and "GetSortedInfoForDrop" not in calls
    assert [e["lootListKey"] for e in a.loot_rolls()] == [KEY_A, KEY_B]

    b = _boot(drops=[_drop(), _drop(key=KEY_B, link=L774, start=START_B)])
    b.reset_loot_history_calls()
    _drop_event(b, KEY_A)
    calls = b.loot_history_calls()
    assert ("GetSortedInfoForDrop", 0, KEY_A) in calls
    assert "GetSortedDropsForEncounter" not in [c[0] for c in calls]
    assert [e["lootListKey"] for e in b.loot_rolls()] == [KEY_A]


def test_the_encounter_update_arriving_first_then_the_drop_update_reuses_the_entry():
    """[RED] L3 (D10 event order): UPDATE_ENCOUNTER at the roll's start, UPDATE_DROP when the first
    player chooses; one entry, ts fixed at the first sight."""
    a = _boot(now_ms=START_A, drops=[_drop(rollers=[_roller(SELF, "Me", "WARLOCK", 4, me=True),
                                                    _roller(PARTNER, "Partner", "ROGUE", 4)])])
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    first = copy.deepcopy(a.loot_rolls())
    assert len(first) == 1 and first[0]["ts"] == T0 and first[0]["resolved"] is False
    assert {r["state"] for r in first[0]["rollers"]} == {4}
    a.set_time(T0 + 2)
    a.set_loot_history([_drop()], NOW_OPEN, encounters={0: "Miscellaneous"})
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 1 and rows[0]["ts"] == T0
    assert [r["state"] for r in rows[0]["rollers"]] == [3, 4]


def test_an_encounter_update_with_an_empty_or_missing_list_changes_nothing():
    """[RED] L2 (R7): a nil/empty answer erases nothing and raises nothing."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    snapshot = copy.deepcopy(a.loot_rolls())
    assert len(snapshot) == 1
    a.clear_loot_history()
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    assert a.loot_rolls() == snapshot


def test_a_drop_the_history_no_longer_knows_leaves_its_entry_untouched():
    """[RED] L2/L3 (R7): the getter answers nothing for the key; the earlier entry survives."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    snapshot = copy.deepcopy(a.loot_rolls())
    assert len(snapshot) == 1
    a.remove_loot_history_drop(0, KEY_A)
    _drop_event(a)
    assert a.loot_rolls() == snapshot


# -- identity, reload, relog ----------------------------------------------------------------

def test_reload_with_the_history_surviving_does_not_duplicate_the_drop_or_restamp_it():
    """[RED] L1/L2/L3 (D3, D10): a /reload keeps the history; the same identity updates the entry in
    place, keeping its ts, and the listeners register once on the fresh frame."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    snapshot = copy.deepcopy(a.loot_rolls())
    a.reload()
    a.login()
    a.set_time(T0 + 10000)
    a.set_loot_history_time(NOW_OPEN + 10_000_000)
    _drop_event(a)
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    assert a.loot_rolls() == snapshot
    assert a.is_registered("LOOT_HISTORY_UPDATE_DROP")


def test_a_reload_mid_roll_keeps_the_entry_and_the_resolving_update_lands_on_it():
    """[RED] L3: open entry, /reload, then the resolution arrives for the same identity."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    a.reload()
    a.login()
    a.set_time(T0 + 600)
    a.set_loot_history([_won_drop()], NOW_DONE, encounters={0: "Miscellaneous"})
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 1 and rows[0]["ts"] == TS_A
    assert (rows[0]["resolved"], rows[0]["winnerGuid"]) == (True, SELF)


def test_the_same_key_with_a_different_start_time_is_a_new_entry():
    """[RED] L1/L2 (D3): a lootListKey reused later (new startTime) never overwrites the old drop."""
    other = _drop(link=L774, start=1700000000)
    a = _boot(drops=[_drop()])
    _drop_event(a)
    a.clear_loot_history()
    a.set_time(T0 + 20000)
    a.set_loot_history([other], 1700005000, encounters={0: "Miscellaneous"})
    _drop_event(a)
    rows = a.loot_rolls()
    assert [e["startTime"] for e in rows] == [START_A, 1700000000]
    assert [e["itemId"] for e in rows] == [818, 774]
    assert rows[1]["ts"] == T0 + 20000 - 5


def test_relog_with_a_reused_key_and_a_new_start_time_appends_beside_the_old_entry():
    """[RED] L2/L3: a new session over the same SavedVariables."""
    a = _boot(now_ms=NOW_DONE, drops=[_won_drop()])
    _drop_event(a)
    b = load_addon(client="forever", saved_vars=a.saved_vars())
    b.login()
    b.set_time(1791790000)
    b.set_loot_history([_drop(link=L774, start=499000, rollers=[
        _roller(SELF, "Me", "WARLOCK", 4, me=True)])], 500000, encounters={0: "Miscellaneous"})
    _drop_event(b)
    rows = b.loot_rolls()
    assert len(rows) == 2
    assert (rows[0]["startTime"], rows[0]["itemId"], rows[0]["winnerGuid"]) == (START_A, 818, SELF)
    assert (rows[1]["startTime"], rows[1]["itemId"], rows[1]["ts"]) == (499000, 774, 1791789999)


def test_relog_over_saved_variables_with_the_same_identity_updates_the_saved_entry():
    """[RED] L2 (R1): a fresh boot has no in-memory index; the same identity still finds the entry
    already in the saved section and resolves it in place."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    b = load_addon(client="forever", saved_vars=a.saved_vars())
    b.login()
    b.set_time(T0 + 5000)
    b.set_loot_history([_won_drop()], NOW_DONE, encounters={0: "Miscellaneous"})
    _drop_event(b)
    rows = b.loot_rolls()
    assert len(rows) == 1
    assert (rows[0]["resolved"], rows[0]["ts"]) == (True, TS_A)


# -- which drops, and what a drop is made of ------------------------------------------------

def test_every_drop_is_captured_including_never_rolled_and_all_passed():
    """[RED] L1/L3 (D1): a drop the character never rolled on (state 4, someone else won) and a drop
    everyone passed on are both written; all-passed is resolved with no winnerGuid."""
    never = _drop(key=1, start=1000, own=4, winner=PARTNER, rollers=[
        _roller(PARTNER, "Partner", "ROGUE", 3, 9, True)])
    passed = _drop(key=2, start=2000, own=5, all_passed=True, rollers=[
        _roller(SELF, "Me", "WARLOCK", 5, me=True), _roller(PARTNER, "Partner", "ROGUE", 5)])
    a = _boot(now_ms=3000, drops=[never, passed])
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    assert len(a.loot_rolls()) == 2
    by_key = {e["lootListKey"]: e for e in a.loot_rolls()}
    n = by_key[1]
    assert (n["ownState"], n["resolved"], n["winnerGuid"]) == (4, True, PARTNER)
    assert n["rollers"] == [{"guid": PARTNER, "name": "Partner", "class": "ROGUE", "state": 3,
                             "roll": 9, "isWinner": True, "isSelf": False}]
    p = by_key[2]
    assert (p["ownState"], p["resolved"], p["allPassed"]) == (5, True, True)
    assert "winnerGuid" not in p
    assert {r["state"] for r in p["rollers"]} == {5} and all("roll" not in r for r in p["rollers"])


def test_a_tied_drop_with_a_leader_but_no_winner_is_written_unresolved():
    """[RED] L2/L3 (D2): `currentLeader` is not the winner; isTied is recorded; rolls are stored."""
    tied = _drop(own=3, is_tied=True, current_leader_guid=SELF, rollers=[
        _roller(SELF, "Me", "WARLOCK", 3, 50, me=True), _roller(PARTNER, "Partner", "ROGUE", 3, 50)])
    a = _boot(drops=[tied])
    _drop_event(a)
    e = _first(a)
    assert (e["isTied"], e["resolved"], e["allPassed"]) == (True, False, False)
    assert "winnerGuid" not in e
    assert [r["roll"] for r in e["rollers"]] == [50, 50]


@pytest.mark.parametrize("link, item_id", [
    (L818, 818),
    ("|cff1eff00|Hitem:3000:0:0:0:0:0:-17:1234567890:60|h[Of Healing]|h|r", 3000),
    ("|cnIQ1:|Hitem:275717::::::::6:1490:::::::::|h[Raider's Shield]|h|r", 275717),
    ("|cnIQ3:|Hitem:15439:0:0:0:0:0:-12:1234567:60:0:0:0|h[Boots of the Whale]|h|r", 15439),
    ("not a link", None),
    ("|Hitem:|h[x]|h", None)])
def test_the_link_is_stored_whole_and_the_item_id_parsed_when_it_can_be(link, item_id):
    """[RED] L1/L2/L3 (R2): itemLink verbatim (the random suffix decides the item); itemId from
    `item:(%d+)`, omitted when unparseable."""
    a = _boot(drops=[_drop(link=link)])
    _drop_event(a)
    e = _first(a)
    assert e["itemLink"] == link
    if item_id is None:
        assert "itemId" not in e
    else:
        assert e["itemId"] == item_id


def test_map_id_is_taken_at_first_sight_and_never_rewritten():
    """[RED] L1/L2/L3 (R4): the second read in another zone keeps the first map."""
    a = _boot(map_id=1411, drops=[_drop()])
    _drop_event(a)
    a.set_map_id(1412)
    a.set_loot_history([_won_drop()], NOW_DONE, encounters={0: "Miscellaneous"})
    _drop_event(a)
    assert [e["mapId"] for e in a.loot_rolls()] == [1411]


def test_an_unknown_or_secret_map_at_first_sight_leaves_map_id_absent_for_good():
    """[RED] L2/L3 (R4): the first-sight snapshot is final; absent stays absent."""
    a = _boot(map_id=None, drops=[_drop()])
    _drop_event(a)
    assert "mapId" not in _first(a)
    a.set_map_id(1411)
    a.set_loot_history([_won_drop()], NOW_DONE, encounters={0: "Miscellaneous"})
    _drop_event(a)
    assert "mapId" not in _first(a)

    b = _boot(drops=[_drop()])
    b.set_map_secret(True)
    _drop_event(b)
    assert "mapId" not in _first(b)


def test_nil_optional_fields_are_omitted_never_zero_or_empty():
    """[RED] L2 (R2): nil own state, duration, winner, roller name/class/roll are omitted; the
    booleans are present and false."""
    d = _drop(own=None, duration=None, rollers=[{"guid": SELF, "state": 4, "is_self": True}])
    a = _boot(drops=[d])
    _drop_event(a)
    e = _first(a)
    assert not ({"ownState", "duration", "winnerGuid"} & set(e))
    assert (e["resolved"], e["allPassed"], e["isTied"]) == (False, False, False)
    r = e["rollers"][0]
    assert not ({"name", "class", "roll"} & set(r))
    assert (r["guid"], r["state"], r["isWinner"], r["isSelf"]) == (SELF, 4, False, True)


def test_a_real_zero_is_kept_for_state_roll_and_encounter_id():
    """[RED] L2 (R2): Need (state 0), a roll of 0 and encounter 0 are values, not absences."""
    a = _boot(drops=[_drop(own=0, rollers=[_roller(SELF, "Me", "WARLOCK", 0, 0, me=True)])])
    _drop_event(a)
    e = _first(a)
    assert e["encounterId"] == 0 and e["ownState"] == 0
    assert e["rollers"][0]["state"] == 0 and e["rollers"][0]["roll"] == 0


def test_an_encounter_name_the_client_does_not_give_is_omitted():
    """[RED] L2 (R2): GetInfoForEncounter answers nil."""
    a = _boot(now_ms=NOW_OPEN)
    a.set_loot_history([_drop()], NOW_OPEN, encounters={0: None})
    _drop_event(a)
    e = _first(a)
    assert "encounterName" not in e and e["encounterId"] == 0


def test_rollers_without_a_guid_are_dropped_never_kept_by_name():
    """[RED] L1/L2/L3 (R5, D4): a nil guid, an empty-string guid and a secret guid are all dropped."""
    rollers = [_roller(SELF, "Me", "WARLOCK", me=True),
               {"guid": None, "name": "Ghost", "class": "MAGE", "state": 3},
               {"guid": "", "name": "Empty", "class": "MAGE", "state": 3},
               {"guid": Addon.LH_SECRET, "name": "Sealed", "state": 3},
               _roller(PARTNER, "Partner", "ROGUE")]
    a = _boot(drops=[_drop(rollers=rollers)])
    _drop_event(a)
    assert [r["guid"] for r in _first(a)["rollers"]] == [SELF, PARTNER]
    text = a.saved_variables_text()
    assert "Ghost" not in text and "Empty" not in text and "Sealed" not in text


def test_a_duplicate_roller_guid_keeps_the_first_and_an_empty_roster_still_writes_the_drop():
    """[RED] L2 (R5)."""
    dup = [_roller(SELF, "Me", "WARLOCK", 3, 5, me=True), _roller(SELF, "Me", "WARLOCK", 3, 6, me=True),
           _roller(PARTNER, "Partner", "ROGUE")]
    a = _boot(drops=[_drop(rollers=dup)])
    _drop_event(a)
    rollers = _first(a)["rollers"]
    assert [r["guid"] for r in rollers] == [SELF, PARTNER] and rollers[0]["roll"] == 5

    for empty in (None, []):
        staged = {**_drop(), "rollers": empty}
        b = _boot(drops=[staged])
        b.set_loot_history([staged], NOW_OPEN)
        _drop_event(b)
        rows = b.loot_rolls()
        assert len(rows) == 1 and rows[0]["rollers"] == []


# -- secrets, failures ----------------------------------------------------------------------

def test_a_secret_start_time_writes_nothing_and_a_nil_or_non_numeric_one_too():
    """[RED] L2/L3 (R3): the drop's identity is unreadable, so it is skipped without error."""
    a = _boot(drops=[_drop()])
    a.set_loot_history_secret("start_time")
    _drop_event(a)
    assert a.char().get("lootRolls") is None
    assert "__secret__" not in a.saved_variables_text()
    a.set_loot_history_secret("start_time", flag=False)
    _drop_event(a)
    assert len(a.loot_rolls()) == 1   # positive control: the same drop reads once it is clean
    b = _boot(drops=[_drop(start=None)])
    _drop_event(b)
    assert b.char().get("lootRolls") is None


@pytest.mark.parametrize("now", [None, "abc", "secret"])
def test_a_history_clock_that_is_nil_secret_or_not_a_number_skips_the_write(now):
    """[RED] L2 (R3)."""
    a = _boot(drops=[_drop()])
    if now == "secret":
        a.set_loot_history_secret("now_ms")
    else:
        a.set_loot_history_time(now)
    _drop_event(a)
    assert a.char().get("lootRolls") is None
    a.set_loot_history_secret("now_ms", flag=False)
    a.set_loot_history_time(NOW_OPEN)
    _drop_event(a)
    assert len(a.loot_rolls()) == 1   # positive control: a numeric clock reads the same drop


def test_a_secret_link_writes_the_drop_without_it_and_a_clean_read_fills_it_in():
    """[RED] L2/L3 (R6): latest-wins whole-entry replacement, ts and position kept."""
    a = _boot(drops=[_drop()])
    a.set_loot_history_secret("item_link")
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 1 and "itemLink" not in rows[0] and "itemId" not in rows[0]
    assert rows[0]["lootListKey"] == KEY_A and rows[0]["startTime"] == START_A
    ts = rows[0]["ts"]
    a.set_loot_history_secret("item_link", flag=False)
    a.set_time(T0 + 9)
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 1 and rows[0]["itemLink"] == L818 and rows[0]["itemId"] == 818
    assert rows[0]["ts"] == ts


def test_secret_duration_own_state_and_roller_name_class_roll_are_omitted_not_crashing():
    """[RED] L2 (R2, R6)."""
    a = _boot(drops=[_won_drop()])
    a.set_loot_history_secret("duration", "own_state", "roller_name", "roller_class", "roller_roll")
    _drop_event(a)
    e = _first(a)
    assert not ({"duration", "ownState"} & set(e))
    for r in e["rollers"]:
        assert not ({"name", "class", "roll"} & set(r))
        assert r["guid"] in (SELF, PARTNER)
    assert "__secret__" not in a.saved_variables_text()


@pytest.mark.parametrize("getter, fire", [
    ("GetSortedInfoForDrop", lambda a: _drop_event(a)),
    ("GetSortedDropsForEncounter", lambda a: a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)),
    ("GetLootHistoryTime", lambda a: _drop_event(a))])
def test_a_raising_history_getter_leaves_earlier_entries_and_a_healthy_event_writes_again(getter, fire):
    """[RED] L2/L3 (R7): pcall-wrapped; nothing written, nothing erased, the next healthy event works."""
    a = _boot(drops=[_drop(), _drop(key=KEY_B, link=L774, start=START_B)])
    _drop_event(a, KEY_A)
    snapshot = copy.deepcopy(a.loot_rolls())
    a.set_loot_history_raises(getter)
    fire(a)
    assert a.loot_rolls() == snapshot
    a.set_loot_history_raises(getter, flag=False)
    a.set_loot_history([_won_drop(), _drop(key=KEY_B, link=L774, start=START_B)], NOW_DONE)
    fire(a)
    rows = a.loot_rolls()
    assert rows and rows[0]["resolved"] is True and rows[0]["ts"] == TS_A


def test_a_raising_getter_before_any_entry_writes_no_section_and_logout_completes():
    """[RED] L2 (R7)."""
    a = _boot(drops=[_drop()])
    a.set_loot_history_raises("GetSortedInfoForDrop")
    _drop_event(a)
    a.logout()
    assert a.char().get("lootRolls") is None
    a.set_loot_history_raises("GetSortedInfoForDrop", flag=False)
    _drop_event(a)
    assert len(a.loot_rolls()) == 1   # positive control: the next healthy read writes


def test_garbage_event_arguments_never_raise_and_write_nothing():
    """[GUARD] L2 (R7): no argument, strings, a nil encounter, a number key: nothing is written."""
    a = _boot(drops=[_drop()])
    a.fire("LOOT_HISTORY_UPDATE_DROP")
    a.fire("LOOT_HISTORY_UPDATE_DROP", "x", "y")
    a.fire("LOOT_HISTORY_UPDATE_DROP", None, 5)
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER")
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", "x")
    assert a.char().get("lootRolls") is None


def test_a_malformed_prior_section_is_replaced_not_crashing():
    """[RED] L2: a string or a list of junk in `lootRolls` is discarded; the new entry stands."""
    for junk in ("junk", {1: {}, 2: 5, 3: "x"}):
        a = _boot(drops=[_drop()])
        a.login()
        shell = a._char_shell("Whitemane", "Bob")
        shell["lootRolls"] = a._py_to_lua(junk)
        _drop_event(a)
        rows = a.loot_rolls()
        assert len(rows) == 1 and rows[0]["lootListKey"] == KEY_A


# -- the ring -------------------------------------------------------------------------------

def _many(n, start_key=1):
    return [_drop(key=k, start=1_000_000 + k, link=L818, rollers=[_roller(SELF, "Me", "WARLOCK", 4, me=True)])
            for k in range(start_key, start_key + n)]


def test_the_ring_caps_at_one_thousand_and_evicts_the_oldest_first():
    """[RED] L1/L2/L3 (R1, D4): 1001 drops leave 1000, key 1 gone, keys 2..1001 in order."""
    a = _boot(now_ms=2_000_000, drops=_many(1001))
    for k in range(1, 1002):
        _drop_event(a, k)
    rows = a.loot_rolls()
    assert len(rows) == 1000
    assert [e["lootListKey"] for e in rows] == list(range(2, 1002))


def test_exactly_one_thousand_drops_evict_nothing():
    """[RED] L2 (R1): the cap is inclusive."""
    a = _boot(now_ms=2_000_000, drops=_many(1000))
    for k in range(1, 1001):
        _drop_event(a, k)
    rows = a.loot_rolls()
    assert len(rows) == 1000 and rows[0]["lootListKey"] == 1


def test_updating_a_known_drop_at_the_cap_is_an_upsert_neither_evicting_nor_reordering():
    """[RED] L1/L2/L3 (R1): resolving the oldest keeps its position; a later new drop evicts it."""
    drops = _many(1001)
    a = _boot(now_ms=2_000_000, drops=drops[:1000])
    for k in range(1, 1001):
        _drop_event(a, k)
    a.update_loot_history_drop(0, 1, own_state=3, winner_guid=SELF)
    _drop_event(a, 1)
    rows = a.loot_rolls()
    assert len(rows) == 1000
    assert rows[0]["lootListKey"] == 1 and rows[0]["resolved"] is True
    assert rows[-1]["lootListKey"] == 1000
    a.set_loot_history(drops, 2_000_000)
    _drop_event(a, 1001)
    rows = a.loot_rolls()
    assert len(rows) == 1000 and rows[0]["lootListKey"] == 2 and rows[-1]["lootListKey"] == 1001


def test_an_evicted_drop_seen_again_is_appended_as_a_new_entry_never_resurrecting_its_slot():
    """[RED] L2 (R1)."""
    a = _boot(now_ms=2_000_000, drops=_many(1001))
    for k in range(1, 1002):
        _drop_event(a, k)
    _drop_event(a, 1)
    rows = a.loot_rolls()
    assert len(rows) == 1000
    keys = [e["lootListKey"] for e in rows]
    assert keys.count(1) == 1 and keys[-1] == 1 and keys[0] == 3


# -- clear and logout -----------------------------------------------------------------------

def test_clear_history_and_logout_keep_every_entry_without_rereading_or_restamping():
    """[RED] L1/L2/L3 (R7, D2): the held drops are written in their last state; the history is NOT
    read again; running them twice duplicates nothing."""
    a = _boot(drops=[_drop(), _drop(key=KEY_B, link=L774, start=START_B)])
    _drop_event(a, KEY_A)
    _drop_event(a, KEY_B)
    snapshot = copy.deepcopy(a.loot_rolls())
    a.clear_loot_history()
    a.reset_loot_history_calls()
    a.set_time(T0 + 100000)
    a.fire("LOOT_HISTORY_CLEAR_HISTORY")
    a.logout()
    a.logout()
    assert a.loot_rolls() == snapshot
    assert a.loot_history_calls() == []
    assert a.saved_variables_text().count(f"[\"lootListKey\"] = {KEY_A}") == 1


def test_logout_writes_what_was_last_seen_not_what_the_history_holds_now():
    """[RED] L3 (R7): the history changes without an event; logout does not re-read it."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    snapshot = copy.deepcopy(a.loot_rolls())
    a.set_loot_history([_won_drop()], NOW_DONE)
    a.set_time(T0 + 10000)
    a.logout()
    assert len(snapshot) == 1
    assert a.loot_rolls() == snapshot and snapshot[0]["resolved"] is False


def test_after_a_clear_a_vanished_drop_update_is_a_noop_and_a_reused_key_is_a_second_entry():
    """[RED] L3: the cleared history answers nothing; a new drop on the old key is its own entry."""
    a = _boot(drops=[_drop()])
    _drop_event(a)
    snapshot = copy.deepcopy(a.loot_rolls())
    a.clear_loot_history()
    a.fire("LOOT_HISTORY_CLEAR_HISTORY")
    _drop_event(a)
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    assert a.loot_rolls() == snapshot
    a.set_time(T0 + 15000)
    a.set_loot_history([_drop(link=L774, start=1600000000)], 1600000500)
    _drop_event(a)
    rows = a.loot_rolls()
    assert len(rows) == 2 and rows[1]["startTime"] == 1600000000 and rows[1]["itemId"] == 774
    assert rows[0] == snapshot[0]


# -- not read, not inflow, not gated --------------------------------------------------------

def test_the_roll_window_and_chat_events_are_not_read_and_create_no_section():
    """[GUARD] L3 (D1): START_LOOT_ROLL, the roll chat lines, LOOT_ITEM_ROLL_WON and
    LOOT_ROLLS_COMPLETE are not the source, even with a history staged."""
    a = _boot(drops=[_drop()])
    a.fire("START_LOOT_ROLL", 1, 60000, KEY_A)
    a.fire("CHAT_MSG_LOOT", f"Greed Roll - 11 for {L818} by Bob", "", "", "", "Bob")
    a.fire("LOOT_ITEM_ROLL_WON", L818, 1, 2, 11, False)
    a.fire("LOOT_ROLLS_COMPLETE", KEY_A)
    a.fire("LOOT_HISTORY_ONE_HUNDRED_ROLL")
    a.fire("LOOT_HISTORY_GO_TO_ENCOUNTER", 0)
    assert a.char().get("lootRolls") is None


# -- capture requirements (0353) ------------------------------------------------------------

@pytest.mark.parametrize("class_token, class_id", [("MAGE", 8), ("WARLOCK", 9), ("DRUID", 11)])
def test_a_default_forever_boot_reports_no_loot_rolls_gap_for_any_class(class_token, class_id):
    """[GUARD] L1/L3 (D11): every class rolls; the facet is capturable on the measured client."""
    a = load_addon(client="forever")
    a.set_class(class_token, class_id)
    a.login()
    assert "lootRolls" not in _report(a)


@pytest.mark.parametrize("absent", [
    "C_LootHistory.GetSortedInfoForDrop", "C_LootHistory.GetSortedDropsForEncounter",
    "C_LootHistory.GetInfoForEncounter", "C_LootHistory.GetLootHistoryTime"])
def test_each_missing_accessor_is_reported_under_loot_rolls(absent):
    """[RED] L1/L2/L3 (D11): exactly the missing name is listed."""
    a = load_addon(client="forever", absent_api=(absent,))
    a.set_class("MAGE", 8)
    a.login()
    assert _report(a).get("lootRolls") == [absent]


def test_the_missing_trigger_event_is_reported_as_an_event_requirement():
    """[RED] L1/L3 (D11)."""
    a = load_addon(client="forever", absent_events=("LOOT_HISTORY_UPDATE_DROP",))
    a.login()
    assert _report(a).get("lootRolls") == ["event:LOOT_HISTORY_UPDATE_DROP"]


def test_a_client_without_the_history_namespace_lists_all_four_accessors_sorted():
    """[RED] L3 (D11)."""
    a = load_addon(client="forever", absent_api=("C_LootHistory",))
    a.login()
    assert _report(a).get("lootRolls") == [
        "C_LootHistory.GetInfoForEncounter", "C_LootHistory.GetLootHistoryTime",
        "C_LootHistory.GetSortedDropsForEncounter", "C_LootHistory.GetSortedInfoForDrop"]


def test_an_unavailable_facet_writes_no_section_even_when_the_events_fire():
    """[RED] L2/L3 (R8): one required accessor missing disables the whole facet."""
    a = load_addon(client="forever", absent_api=("C_LootHistory.GetSortedDropsForEncounter",))
    a.set_time(T0)
    a.set_loot_history([_drop()], NOW_OPEN)
    a.login()
    assert "lootRolls" in _report(a)
    _drop_event(a)
    a.fire("LOOT_HISTORY_UPDATE_ENCOUNTER", 0)
    a.logout()
    assert a.char().get("lootRolls") is None


# -- the fixtures are the measurement -------------------------------------------------------

def test_measurement_fixture_constants_match_the_measurement_file():
    """[GUARD] L3: the keys, start times and item ids used here appear in the measured rows."""
    text = "\n".join(json.loads(MEASUREMENT.read_text())["rows"])
    for needle in (str(KEY_A), str(KEY_B), str(START_A), str(START_B), "Hitem:818", "Hitem:774",
                   "1582157.698", "1582160.963"):
        assert needle in text, needle
