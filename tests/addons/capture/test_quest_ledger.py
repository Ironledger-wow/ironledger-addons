"""ADR 0336 — the first-party QUEST TURN-IN ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures a dated row per quest turn-in into a new per-character
`["questTurnIns"]` section.
The capture lives in a NEW file, `addons/Ironledger_Capture/QuestLedger.lua`, listed in the toc
after `Ironledger_Capture.lua` and sharing the addon's private namespace `ns` (D10). Specs drive
the REAL addon through `tests/wow_addon_harness.py` (default boot = the toc's file list, one
shared `ns` per boot) and assert on the emitted `Ironledger_CaptureDB`.

Measured sequence (Forever 1.60.1.69913, `quest_turn_in`): QUEST_COMPLETE, [GetQuestReward],
chat XP, QUEST_TURNED_IN(questID, xp, money), QUEST_LOOT_RECEIVED(questID, link, qty) per item
(NOT strictly ordered against QUEST_TURNED_IN), the reputation chat/UPDATE_FACTION about 0.06s
AFTER the turn-in, QUEST_REMOVED. Hence the settle timer, the baseline at QUEST_COMPLETE, and
the by-questID loot grouping.

Section shape (binding): `{ts, questId, questName?, xp?, money?, mapId?, rewards={{itemId?,
qty}...}, rep={{factionId, change}...} | ABSENT}`. `rep` ABSENT = unknown (no baseline / the
walk failed); `{}` = a baseline existed and nothing moved. nil fields are omitted.

Every `[RED]` fails today because the ledger does not exist (no `questTurnIns` section, no
listener); every `[GUARD]` passes today and must stay green once it lands.
"""
from __future__ import annotations

import re


from tests.suite_defaults import REALM
from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()


# -- helpers -------------------------------------------------------------------

def _link(item_id: int) -> str:
    return f"|cnIQ1:|Hitem:{item_id}::::::::10:1484:::::::::|h[Item {item_id}]|h|r"


def _boot(client: str = "forever", **kw):
    """A booted addon on the Forever client."""
    a = load_addon(client=client, **kw)
    return a


def _complete(a):
    a.fire("QUEST_COMPLETE")


def _turn_in(a, qid, xp=0, money=0):
    a.fire("QUEST_TURNED_IN", qid, xp, money)


def _loot(a, qid, item_id, qty=1):
    a.fire("QUEST_LOOT_RECEIVED", qid, _link(item_id), qty)


def _stage(a, standings: dict, names: bool = True):
    """Stage a faction list whose `cur` / `currentStanding` are `standings` {factionID: n}."""
    a.set_reputation_factions([
        {"name": f"Faction {fid}", "factionID": fid, "standing": 4, "min": 0, "max": 42000,
         "cur": cur, "currentStanding": cur}
        for fid, cur in standings.items()])


def _rows(a, realm=REALM, name="Bob") -> list[dict]:
    """The `["questTurnIns"]` array as a Python list; nested Lua arrays flattened to lists
    (an empty table reads back as `[]`). `rep` stays ABSENT when the addon wrote no `rep`."""
    raw = a.char(realm, name).get("questTurnIns")
    if not isinstance(raw, dict):
        return []
    out = []
    for k in sorted(raw):
        row = dict(raw[k])
        for key in ("rewards", "rep"):
            v = row.get(key)
            if isinstance(v, dict):
                row[key] = [v[i] for i in sorted(v)]
        out.append(row)
    return out


def _rep(row) -> list[tuple]:
    return sorted((r["factionId"], r["change"]) for r in row["rep"])


def _xp_gains(a, realm=REALM, name="Bob") -> list[dict]:
    raw = a.char(realm, name).get("xp_gains")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(1000 + n)
    a.set_money(1000 + n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


# -- 1-3: the row and when it lands ------------------------------------------------------

def test_turn_in_writes_one_row_with_pinned_columns():
    """[RED] A plain turn-in writes ONE row with the measured scalars (92679, 390, 0)."""
    a = _boot()
    a.set_time(1781322600)
    a.set_map_id(2521)
    a.set_quest_log([{"id": 92679, "title": "Reach Out"}])
    _stage(a, {81: 1000})
    _complete(a)
    _turn_in(a, 92679, 390, 0)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1
    row = rows[0]
    assert row["questId"] == 92679
    assert row["xp"] == 390
    assert row["money"] == 0
    assert row["ts"] == 1781322600
    assert row["mapId"] == 2521
    assert row["questName"] == "Reach Out"
    assert row["rewards"] == []
    assert row["rep"] == []   # QUEST_COMPLETE fired, nothing moved: known-empty, not unknown


def test_full_measured_sequence_writes_exactly_one_complete_row():
    """[RED] COMPLETE, XP chat, TURNED_IN, LOOT x2, FACTION chat, REMOVED -> ONE row (92684)."""
    a = _boot()
    a.set_time(1788000000)
    a.set_map_id(2521)
    _stage(a, {81: 2000})
    _complete(a)
    a.choose_quest_reward(92684, 3)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 600 experience.")
    _turn_in(a, 92684, 600, 0)
    _loot(a, 92684, 252032, 5)
    _loot(a, 92684, 257334, 1)
    a.set_faction_standing(81, 2100)
    a.fire("CHAT_MSG_COMBAT_FACTION_CHANGE", "Reputation with High Order increased by 100.")
    a.fire("UPDATE_FACTION")
    a.fire("QUEST_REMOVED", 92684, False)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1
    row = rows[0]
    assert (row["ts"], row["questId"], row["xp"], row["money"], row["mapId"]) == (
        1788000000, 92684, 600, 0, 2521)
    assert row["rewards"] == [{"itemId": 252032, "qty": 5}, {"itemId": 257334, "qty": 1}]
    assert _rep(row) == [(81, 100)]
    assert "questName" not in row   # no quest log staged: no title, no invented one


def test_row_absent_before_settle_present_after_flush_timers():
    """[RED] Finalisation is deferred to the settle timer, not synchronous at the event."""
    a = _boot()
    _stage(a, {81: 1000})
    _complete(a)
    _turn_in(a, 92679, 390, 0)
    assert _rows(a) == []
    a.flush_timers()
    assert len(_rows(a)) == 1


# -- 4-5: time/map stamping and money ----------------------------------------------------

def test_ts_and_map_id_are_read_at_turn_in_not_at_commit():
    """[RED] ts and mapId are stamped at QUEST_TURNED_IN; advancing time / changing map before
    the settle timer fires must not move them."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(2521)
    _turn_in(a, 92679, 390, 0)
    a.set_time(1005)
    a.set_map_id(1412)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1
    assert rows[0]["ts"] == 1000
    assert rows[0]["mapId"] == 2521


def test_money_is_recorded_in_copper():
    """[RED] money is the QUEST_TURNED_IN third argument verbatim, in copper (92850: 700)."""
    a = _boot()
    _complete(a)
    _turn_in(a, 92850, 850, 700)
    a.flush_timers()
    _complete(a)
    _turn_in(a, 92849, 850, 0)
    a.flush_timers()
    rows = {r["questId"]: r for r in _rows(a)}
    assert rows[92850]["xp"] == 850 and rows[92850]["money"] == 700
    assert rows[92849]["xp"] == 850 and rows[92849]["money"] == 0   # a real 0 is kept


# -- 6-10: reward items ------------------------------------------------------------------

def test_reward_item_id_parsed_from_received_link_in_arrival_order():
    """[RED] The id comes from the RECEIVED link's Hitem (not a name), chosen + fixed rewards
    in arrival order (measured 92682 and 92684)."""
    a = _boot()
    _complete(a)
    _turn_in(a, 92682, 775, 0)
    _loot(a, 92682, 252032, 5)
    a.flush_timers()
    _complete(a)
    a.choose_quest_reward(92684, 3)
    _turn_in(a, 92684, 600, 0)
    _loot(a, 92684, 252032, 5)
    _loot(a, 92684, 257334, 1)
    a.flush_timers()
    rows = {r["questId"]: r for r in _rows(a)}
    assert rows[92682]["rewards"] == [{"itemId": 252032, "qty": 5}]
    assert rows[92684]["rewards"] == [{"itemId": 252032, "qty": 5}, {"itemId": 257334, "qty": 1}]
    assert all(r["itemId"] not in (257340, 257331) for r in rows[92684]["rewards"])   # unchosen


def test_loot_received_before_or_after_turned_in_joins_the_same_row():
    """[RED] QUEST_LOOT_RECEIVED is not strictly ordered against QUEST_TURNED_IN (measured):
    before it, and after it, both attach to the one row."""
    a = _boot()
    _complete(a)
    _loot(a, 92682, 252032, 5)             # before the turn-in
    _turn_in(a, 92682, 775, 0)
    a.flush_timers()
    _complete(a)
    _turn_in(a, 92683, 600, 0)
    _loot(a, 92683, 263329, 1)             # after the turn-in
    _loot(a, 92683, 2455, 5)
    a.flush_timers()
    rows = _rows(a)
    assert [r["questId"] for r in rows] == [92682, 92683]
    assert rows[0]["rewards"] == [{"itemId": 252032, "qty": 5}]
    assert rows[1]["rewards"] == [{"itemId": 263329, "qty": 1}, {"itemId": 2455, "qty": 5}]


def test_loot_for_another_quest_id_never_attaches_and_interleaved_turn_ins_stay_apart():
    """[RED] Rewards are grouped by questID, never by recency: a stray item for 999 does not
    land on quest 100, and two overlapping turn-ins keep their own rewards."""
    a = _boot()
    a.set_time(900)
    _turn_in(a, 100, 50, 0)
    _loot(a, 999, 5000, 1)
    a.flush_timers()
    a.set_time(1000)
    _turn_in(a, 92683, 600, 0)
    a.set_time(1001)
    _turn_in(a, 92684, 600, 0)
    _loot(a, 92683, 263329, 1)
    _loot(a, 92684, 257334, 1)
    _loot(a, 92683, 2455, 5)
    a.flush_timers()
    rows = _rows(a)
    assert [r["questId"] for r in rows] == [100, 92683, 92684]   # no row for 999
    assert rows[0]["rewards"] == []
    assert rows[1]["ts"] == 1000
    assert rows[1]["rewards"] == [{"itemId": 263329, "qty": 1}, {"itemId": 2455, "qty": 5}]
    assert rows[2]["ts"] == 1001
    assert rows[2]["rewards"] == [{"itemId": 257334, "qty": 1}]


def test_orphan_loot_is_dropped_at_quest_removed_and_never_adopted():
    """[RED] A QUEST_LOOT_RECEIVED with no turn-in writes no row, and once QUEST_REMOVED drops
    it, a LATER turn-in of the same id does not adopt it."""
    a = _boot()
    _loot(a, 999, 111, 1)
    _complete(a)
    _turn_in(a, 92679, 390, 0)
    a.flush_timers()
    _loot(a, 7, 111, 1)
    a.fire("QUEST_REMOVED", 7, False)
    _turn_in(a, 7, 10, 0)
    a.flush_timers()
    rows = _rows(a)
    assert [r["questId"] for r in rows] == [92679, 7]
    assert rows[0]["rewards"] == []              # 999's item did not leak into the next row
    assert rows[1]["rewards"] == []              # 7's item was dropped at QUEST_REMOVED
    assert all("111" not in repr(r["rewards"]) for r in rows)


def test_unparseable_link_keeps_entry_and_qty_nil_link_adds_nothing_qty_floor_one():
    """[RED] 'garbage' link -> {qty=3} with itemId absent; a nil link adds nothing; a nil or
    zero quantity becomes 1."""
    a = _boot()
    _complete(a)
    _turn_in(a, 9, 10, 0)
    a.fire("QUEST_LOOT_RECEIVED", 9, "garbage", 3)
    a.fire("QUEST_LOOT_RECEIVED", 9, None, 1)
    a.fire("QUEST_LOOT_RECEIVED", 9, _link(5), None)
    a.fire("QUEST_LOOT_RECEIVED", 9, _link(6), 0)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1
    assert rows[0]["rewards"] == [{"qty": 3}, {"itemId": 5, "qty": 1}, {"itemId": 6, "qty": 1}]


# -- 11-16: reputation -------------------------------------------------------------------

def test_reputation_is_the_standings_diff_not_the_offered_amount():
    """[RED] 96130's shape: Darnassus +50, four others +13 (the offer was 12.5 and 50.00);
    an unmoved faction is absent and no offered figure appears anywhere."""
    a = _boot()
    _stage(a, {81: 1000, 67: 500, 68: 500, 76: 500, 530: 500, 72: 300})
    _complete(a)
    _turn_in(a, 96130, 350, 110)
    a.set_faction_standing(81, 1050)
    for fid in (67, 68, 76, 530):
        a.set_faction_standing(fid, 513)
    a.fire("UPDATE_FACTION")
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1
    assert _rep(rows[0]) == [(67, 13), (68, 13), (76, 13), (81, 50), (530, 13)]
    assert "5000" not in repr(rows[0]) and "1250" not in repr(rows[0])


def test_reputation_landing_after_turn_in_or_before_it_is_included():
    """[RED] A change landing after QUEST_TURNED_IN but before the settle (771: +100 on the
    UPDATE_FACTION) AND one that already landed between COMPLETE and the turn-in (96130:
    +50) are both attributed: the diff runs from COMPLETE to the settle."""
    a = _boot()
    _stage(a, {81: 1000, 67: 500})
    _complete(a)
    a.set_faction_standing(81, 1050)               # moved BEFORE QUEST_TURNED_IN
    a.set_faction_standing(67, 513)
    _turn_in(a, 96130, 350, 110)
    a.flush_timers()
    _complete(a)
    _turn_in(a, 771, 625, 0)                       # no movement yet ...
    a.set_faction_standing(81, 1150)               # ... lands ~0.06s later
    a.fire("UPDATE_FACTION")
    a.flush_timers()
    rows = {r["questId"]: r for r in _rows(a)}
    assert _rep(rows[96130]) == [(67, 13), (81, 50)]
    assert _rep(rows[771]) == [(81, 100)]


def test_negative_delta_kept_signed_unmoved_absent_nothing_moved_is_empty_not_missing():
    """[RED] A loss is signed, an unmoved faction contributes nothing, and a baseline with no
    movement yields `rep == {}` with the key PRESENT (known-empty)."""
    a = _boot()
    _stage(a, {81: 2000, 67: 500, 68: 700})
    _complete(a)
    _turn_in(a, 5001, 100, 0)
    a.set_faction_standing(81, 2100)
    a.set_faction_standing(67, 475)
    a.fire("UPDATE_FACTION")
    a.flush_timers()
    _complete(a)
    _turn_in(a, 5002, 100, 0)
    a.flush_timers()
    rows = _rows(a)
    assert _rep(rows[0]) == [(67, -25), (81, 100)]
    assert "rep" in rows[1] and rows[1]["rep"] == []


def test_no_quest_complete_before_turn_in_means_rep_absent_and_baseline_is_consumed():
    """[RED] Without a QUEST_COMPLETE baseline `rep` is ABSENT (unknown), never the whole
    standing booked as a gain; and one baseline serves ONE record: a second turn-in with no
    new QUEST_COMPLETE is absent too."""
    a = _boot()
    _stage(a, {81: 1000})
    _turn_in(a, 8, 20, 0)
    a.set_faction_standing(81, 1100)
    a.fire("UPDATE_FACTION")
    a.flush_timers()
    _complete(a)
    _turn_in(a, 9, 20, 0)
    a.flush_timers()
    _turn_in(a, 10, 20, 0)                         # baseline already consumed by quest 9
    a.set_faction_standing(81, 1200)
    a.flush_timers()
    rows = {r["questId"]: r for r in _rows(a)}
    assert len(rows) == 3
    assert rows[8]["xp"] == 20 and "rep" not in rows[8]
    assert "rep" in rows[9] and rows[9]["rep"] == []
    assert "rep" not in rows[10]


def test_a_newer_quest_complete_replaces_a_stale_baseline():
    """[RED] An abandoned reward dialog (QUEST_COMPLETE, never turned in) must not make an
    unrelated kill's reputation look like the next quest's reward."""
    a = _boot()
    _stage(a, {81: 2000})
    _complete(a)                                    # quest 1, abandoned
    a.fire("QUEST_FINISHED")
    a.set_faction_standing(81, 2060)                # kill rep, belongs to no quest
    a.fire("UPDATE_FACTION")
    _complete(a)                                    # quest 2
    _turn_in(a, 748, 450, 0)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["questId"] == 748
    assert "rep" in rows[0] and rows[0]["rep"] == []


def test_reputation_walk_error_or_secret_standing_drops_rep_but_keeps_the_row():
    """[RED] A ledger that fails, fails alone: a faction read that raises (before the
    baseline, or between baseline and settle) or a secret standing leaves `rep` ABSENT and
    every other field intact."""
    # (a) the walk raises at QUEST_COMPLETE: no baseline
    a = _boot()
    _stage(a, {81: 1000})
    a.set_reputation_error(True)
    _complete(a)
    a.set_reputation_error(False)
    _turn_in(a, 3, 40, 10)
    a.flush_timers()
    # (b) a baseline exists, the walk raises at the settle
    b = _boot()
    _stage(b, {81: 1000})
    _complete(b)
    _turn_in(b, 3, 40, 10)
    b.set_reputation_error(True)
    b.flush_timers()
    # (c) a standing reads secret at the settle
    c = _boot()
    _stage(c, {81: 1000, 67: 500})
    _complete(c)
    _turn_in(c, 3, 40, 10)
    c.set_faction_standing(81, c.g.MOCK.SECRET_VALUE)
    c.set_faction_standing(67, 510)
    c.flush_timers()
    for addon in (a, b, c):
        rows = _rows(addon)
        assert len(rows) == 1
        assert (rows[0]["questId"], rows[0]["xp"], rows[0]["money"]) == (3, 40, 10)
        assert "rep" not in rows[0]


def test_baseline_snapshot_does_not_cascade_and_update_faction_still_feeds_reputation():
    """[RED + GUARD half] Snapshotting at QUEST_COMPLETE must not trigger the documented
    ExpandAllFactionHeaders -> UPDATE_FACTION re-entrancy storm (nor take that synchronous
    UPDATE_FACTION for the post-turn-in point). GUARD half: the existing ["reputation"]
    section is still fed by UPDATE_FACTION, identically to an addon without the ledger path."""
    control = _boot()
    _stage(control, {81: 2000})
    control.fire("UPDATE_FACTION")
    expected = dict(control.char()["reputation"])
    expected.pop("ts", None)
    assert expected["factions"], "the control must have produced a reputation snapshot"

    a = _boot()
    _stage(a, {81: 2000})
    _complete(a)                                    # must not raise MOCK_EXPAND_DEPTH_EXCEEDED
    _turn_in(a, 771, 625, 0)
    a.set_faction_standing(81, 2100)
    a.fire("UPDATE_FACTION")
    a.flush_timers()
    got = dict(a.char()["reputation"])
    got.pop("ts", None)
    assert got["factions"][1]["id"] == 81 and got["factions"][1]["cur"] == 2100
    assert a.g.MOCK_EXPAND_CALLS() <= 8, "header expansion cascaded"
    rows = _rows(a)
    assert len(rows) == 1 and _rep(rows[0]) == [(81, 100)]


# -- 18-20: payload robustness -----------------------------------------------------------

def test_nil_non_number_or_secret_quest_id_writes_no_row_and_no_error():
    """[RED] A garbage questID is un-keyable: no row, no error escaping; a following valid
    turn-in still writes ONE row (the ledger section exists only because of it)."""
    a = _boot()
    a.fire("QUEST_TURNED_IN", None, 10, 5)
    a.fire("QUEST_TURNED_IN", "abc", 10, 5)
    a.fire("QUEST_TURNED_IN", a.g.MOCK.SECRET_VALUE, 10, 5)
    a.flush_timers()
    assert _rows(a) == []
    _turn_in(a, 301, 550, 175)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["questId"] == 301


def test_secret_or_missing_payload_values_are_nil_and_the_row_is_kept():
    """[RED] A secret xp/money/map never reaches SavedVariables; a missing map accessor or a
    nil map leaves mapId absent; nil xp/money stay absent, never 0."""
    a = _boot()
    a.set_map_id(2521)
    a.set_map_secret(True)
    secret = a.g.MOCK.SECRET_VALUE
    a.fire("QUEST_TURNED_IN", 301, secret, secret)
    a.flush_timers()
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["questId"] == 301
    assert "xp" not in rows[0] and "money" not in rows[0] and "mapId" not in rows[0]
    text = a.saved_variables_text()
    assert "__secret__" not in text and "SECRET" not in text

    b = _boot(absent_api=("C_Map.GetBestMapForUnit",))
    _turn_in(b, 301, 100, 0)
    b.flush_timers()
    c = _boot()
    c.set_map_id(None)
    _turn_in(c, 301, 100, 0)
    c.flush_timers()
    d = _boot()
    d.fire("QUEST_TURNED_IN", 301)                  # no xp, no money in the payload
    d.flush_timers()
    for addon in (b, c):
        rows = _rows(addon)
        assert len(rows) == 1 and rows[0]["xp"] == 100 and "mapId" not in rows[0]
    rows = _rows(d)
    assert len(rows) == 1 and "xp" not in rows[0] and "money" not in rows[0]


def test_quest_name_comes_from_the_quest_log_else_nil_and_never_drops_the_row():
    """[RED] The title is read from the quest log at QUEST_TURNED_IN; an empty log, or a log
    walk that errors, leaves questName absent (never '') and the row is kept."""
    a = _boot()
    a.set_quest_log([{"id": 92679, "title": "Report to Rageroar"}])
    _complete(a)
    _turn_in(a, 92679, 1, 0)
    a.flush_timers()
    b = _boot()
    b.set_quest_log([])
    _turn_in(b, 92679, 1, 0)
    b.flush_timers()
    c = _boot()
    c.set_quest_log([{"id": 92682, "title": "Back to Basics"}])
    c.set_quest_enum_error()
    _turn_in(c, 92682, 775, 0)
    c.flush_timers()
    assert _rows(a)[0]["questName"] == "Report to Rageroar"
    for addon, qid in ((b, 92679), (c, 92682)):
        rows = _rows(addon)
        assert len(rows) == 1 and rows[0]["questId"] == qid
        assert "questName" not in rows[0]


# -- 21-23: duplicates, commit paths, reload ---------------------------------------------

def test_duplicate_turn_in_while_pending_collapses_but_a_later_repeat_is_a_second_row():
    """[RED] A re-delivered QUEST_TURNED_IN for a pending questID is one row; a genuine repeat
    after the first committed (a daily) is a second."""
    a = _boot()
    a.set_time(1000)
    _complete(a)
    _turn_in(a, 7001, 100, 0)
    _turn_in(a, 7001, 100, 0)
    a.flush_timers()
    assert [r["ts"] for r in _rows(a)] == [1000]
    a.set_time(90000)
    _complete(a)
    _turn_in(a, 7001, 100, 0)
    a.flush_timers()
    rows = _rows(a)
    assert [r["ts"] for r in rows] == [1000, 90000]
    assert {r["questId"] for r in rows} == {7001}


def test_commit_happens_exactly_once_across_removed_timer_and_logout():
    """[RED] Whichever of the settle timer, QUEST_REMOVED and PLAYER_LOGOUT comes first, the
    record is written once; a logout before the settle keeps the turn-in (with its rewards);
    the orphaned timer later does not write a second copy."""
    a = _boot()                                      # turn-in, REMOVED, then the timer
    _turn_in(a, 77, 10, 0)
    a.fire("QUEST_REMOVED", 77, False)
    a.flush_timers()
    assert len(_rows(a)) == 1

    b = _boot()                                      # logout BEFORE the settle
    _turn_in(b, 55, 99, 12)
    _loot(b, 55, 252032, 5)
    b.logout()
    rows = _rows(b)
    assert len(rows) == 1
    assert (rows[0]["questId"], rows[0]["xp"], rows[0]["money"]) == (55, 99, 12)
    assert rows[0]["rewards"] == [{"itemId": 252032, "qty": 5}]
    b.flush_timers()                                 # the orphaned timer fires late
    assert len(_rows(b)) == 1

    c = _boot()                                      # timer, REMOVED, logout
    _turn_in(c, 77, 10, 0)
    c.flush_timers()
    c.fire("QUEST_REMOVED", 77, False)
    c.logout()
    assert len(_rows(c)) == 1


def test_reload_mid_session_keeps_rows_and_registers_exactly_one_listener():
    """[RED] After Addon.reload() (every toc file re-executed, a fresh ns) earlier rows persist
    and a new turn-in writes exactly ONE row (no duplicate listener)."""
    a = _boot()
    _turn_in(a, 92679, 390, 0)
    a.flush_timers()
    a.reload()
    assert a.is_registered("QUEST_TURNED_IN")
    _turn_in(a, 92682, 775, 0)
    a.flush_timers()
    assert [r["questId"] for r in _rows(a)] == [92679, 92682]


def test_settle_window_covers_the_measured_update_faction_lag_and_is_bounded():
    """[RED] The measured reputation change lands 0.06s AFTER the turn-in: the settle timer
    armed at QUEST_TURNED_IN must be longer than that and bounded (0.5 <= settle <= 5)."""
    a = _boot()
    _stage(a, {81: 2000})
    _complete(a)
    before = a.pending_timer_delays()
    _turn_in(a, 771, 625, 0)
    armed = a.pending_timer_delays()[len(before):]
    # ADR 0444 D3: the XP ledger also arms one reconcile timer on every turn-in, so a turn-in
    # arms exactly two: that one and this ledger's settle.
    assert len(armed) == 2, "exactly one settle timer is armed per turn-in"
    assert all(0.5 <= d <= 5.0 for d in armed)
    a.set_faction_standing(81, 2100)
    a.fire("UPDATE_FACTION")
    a.flush_timers()
    assert _rep(_rows(a)[0]) == [(81, 100)]




# -- 28-32: D14, the XP ledger keeps working beside it ----------------------------------

def test_unnamed_xp_line_then_turn_in_is_suppressed_and_ledger_writes_one_row():
    """[RED] The measured order: the unnamed 'You gain N experience.' line, then
    QUEST_TURNED_IN. 0281's cancel still works AND the ledger fires (no 390 XP twice)."""
    a = _boot()
    a.set_time(2000)
    _complete(a)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 390 experience.")
    _turn_in(a, 92679, 390, 0)
    a.flush_timers()
    assert _xp_gains(a) == []
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["xp"] == 390


def test_turn_in_then_unnamed_xp_line_inside_the_window_is_suppressed():
    """[RED] The opposite order: the line arrives inside the suppression window."""
    a = _boot()
    a.set_time(2000)
    _complete(a)
    _turn_in(a, 92679, 390, 0)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 390 experience.")
    a.flush_timers()
    assert _xp_gains(a) == []
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["xp"] == 390


def test_guard_unnamed_kill_xp_and_named_kill_in_a_window_still_land():
    """[GUARD] Registering the ledger must not widen or break 0281: with no turn-in an
    unnamed grant settles as a kill row (and no ledger row exists); a NAMED kill inside a
    turn-in window is never suppressed."""
    a = _boot()
    a.set_time(5000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 54 experience. (+9 group bonus)")
    a.flush_timers()
    gains = _xp_gains(a)
    assert len(gains) == 1
    assert (gains[0]["amount"], gains[0]["groupBonus"], gains[0]["source"], gains[0]["mob"]) == (
        54, 9, "kill", "")
    assert _rows(a) == []
    _turn_in(a, 92679, 390, 0)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Boar dies, you gain 12 experience.")
    a.flush_timers()
    named = [g for g in _xp_gains(a) if g["mob"] == "Boar"]
    assert len(named) == 1 and named[0]["amount"] == 12 and named[0]["source"] == "kill"


def test_a_throwing_ledger_does_not_stop_the_xp_suppression_or_other_facets():
    """[RED] A fault inside the ledger (every faction read raises) fails alone: the unnamed
    line is still suppressed, a named kill still lands, nothing escapes FIRE, and the row is
    still written with `rep` absent."""
    a = _boot()
    a.set_time(5000)
    a.set_reputation_error(True)
    _complete(a)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "You gain 390 experience.")
    _turn_in(a, 92679, 390, 0)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Boar dies, you gain 12 experience.")
    a.flush_timers()
    gains = _xp_gains(a)
    assert [(g["mob"], g["amount"]) for g in gains] == [("Boar", 12)]
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["xp"] == 390 and "rep" not in rows[0]


# -- 33-35: files, events, version -------------------------------------------------------

def test_toc_lists_the_ledger_after_the_core_and_the_boot_loads_that_list():
    """[RED] D10: one file per ledger, toc-listed AFTER Ironledger_Capture.lua, both starting
    with the private-namespace line; the default harness boot executes the toc's list, so a
    row existing proves the ledger file received a shared, non-nil ns."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "QuestLedger.lua" in toc
    assert toc.index("QuestLedger.lua") > toc.index("Ironledger_Capture.lua")
    for name in ("Ironledger_Capture.lua", "QuestLedger.lua"):
        text = (LUA_DIR / name).read_text()
        assert re.search(r"^local _, ns = \.\.\.", text, re.M), name
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    assert "QuestLedger.lua" in [p.name for p in a._addon_files()]
    _turn_in(a, 92679, 390, 0)
    a.flush_timers()
    assert len(_rows(a)) == 1


def test_forever_profile_knows_the_measured_events_which_register_and_a_missing_one_is_reported():
    """[RED] The measured events are known to the Forever profile and register on login; a
    client lacking QUEST_TURNED_IN reports the facet unavailable (ADR 0353) without bricking
    the addon, while an unknown OPTIONAL event does not put the facet in the report."""
    profile = load_client_profile("forever")
    events = ["QUEST_COMPLETE", "QUEST_TURNED_IN", "QUEST_LOOT_RECEIVED", "QUEST_REMOVED"]
    assert not set(events + ["UPDATE_FACTION"]) & set(profile["unknown_events"])
    assert "C_Map.GetBestMapForUnit" in profile["api"]
    a = _boot()
    a.login()
    for event in events:
        assert a.is_registered(event), event
    assert "questTurnIns" not in (a.unavailable() or {})

    b = _boot(absent_events=("QUEST_TURNED_IN",))
    _refresh(b)
    assert b.db().get("chars"), "an unknown event must not brick the addon"
    assert "questTurnIns" in (b.unavailable() or {})

    c = _boot(absent_events=("QUEST_LOOT_RECEIVED", "UPDATE_FACTION"))
    _refresh(c)
    assert "questTurnIns" not in (c.unavailable() or {})
    assert c.is_registered("QUEST_TURNED_IN")


def test_schema_version_is_bumped_and_written():
    """[RED] SCHEMA_VERSION moves past the pre-ledger value (another session holds 69
    uncommitted, so >= 70) and is the version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 70
    assert a.db().get("v") >= 70
