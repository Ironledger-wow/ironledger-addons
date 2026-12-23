"""The quest-load probe in Ironledger_ProbeKit (QuestLoadProbe.lua), run by `/questprobe`.

It asks C_QuestLog.RequestLoadQuestByID for 200 sample quests at a low, stepped rate, retries once
what did not load, and records each request in `Ironledger_ProbeKitDB.probes.questLoad`. It is
silent until asked, and stops on `/questprobe stop`, on combat and when the server says nothing.
The harness has no mock server for quests, so each spec installs its own below. Temporary: goes
with the probe."""
from __future__ import annotations

from collections import Counter

from tests.wow_addon_harness import load_addon

# A server that answers each request 0.1 s later: MODE "yes" loads everything but quests in GONE,
# "drop" also ignores the first request for quest 754, "silent" never answers.
SERVER = """
ASKED, LOADED = {}, {}
MODE, GONE, SEEN = "yes", { [4119] = true, [92812] = true }, {}
C_QuestLog.RequestLoadQuestByID = function(id)
    ASKED[#ASKED + 1] = { id = id, t = GetTime() }
    local first = not SEEN[id]
    SEEN[id] = true
    if MODE == "silent" or (MODE == "drop" and id == 754 and first) then return end
    C_Timer.After(0.1, function()
        if not GONE[id] then LOADED[id] = true end
        FIRE("QUEST_DATA_LOAD_RESULT", id, not GONE[id])
    end)
end
C_QuestLog.GetTitleForQuestID = function(id) return LOADED[id] and ("Quest " .. id) or nil end
C_QuestLog.GetQuestDifficultyLevel = function(id) return LOADED[id] and 12 or 0 end
C_QuestLog.GetQuestObjectives = function(id)
    return { { text = "0/8 Claw", type = "item", numRequired = 8, numFulfilled = 0, finished = false } }
end
"""


def _boot(mode="yes"):
    a = load_addon(probekit_only=True)
    a.lua.execute(SERVER)
    a.lua.execute(f'MODE = "{mode}"')
    return a


def _plain(v):
    return {k: _plain(x) for k, x in v.items()} if hasattr(v, "items") else v


def _rows(a, kind=None):
    raw = (a.probekit_db() or {}).get("probes", {}).get("questLoad", {})
    rows = [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else list(raw)
    return [_plain(r) for r in rows if kind is None or r["kind"] == kind]


def _asked(a):
    return [(r["id"], r["t"]) for _, r in sorted(a.lua.globals().ASKED.items())]


def _advance(a, seconds, step=0.1):
    for _ in range(round(seconds / step)):
        a.advance(step)


def test_nothing_is_asked_until_the_command():
    a = _boot()
    a.fire("PLAYER_LOGIN")
    _advance(a, 5)
    assert _asked(a) == [] and _rows(a) == []


def test_a_run_asks_for_every_quest_once_and_retries_only_what_did_not_load():
    a = _boot()
    assert a.run_slash("/questprobe")
    _advance(a, 150)
    first = [r for r in _rows(a, "ask") if r["pass"] == 1]
    assert len(first) == len({r["id"] for r in first}) == 200
    assert Counter(r["group"] for r in first) == {
        "done": 40, "fresh": 40, "high": 40, "alliance": 40, "gone": 20, "unlisted": 20}
    assert sorted(r["id"] for r in _rows(a, "ask") if r["pass"] == 2) == [4119, 92812]
    end = _rows(a, "end")
    assert len(end) == 1 and end[0]["why"] == "done"
    assert (end[0]["asked"], end[0]["yes"], end[0]["no"]) == (202, 198, 4)
    assert a.error_handler_calls() == []


def test_the_rate_never_passes_five_a_second_and_every_group_meets_every_rate():
    a = _boot()
    a.run_slash("/questprobe")
    _advance(a, 150)
    times = [t for _, t in _asked(a)]
    assert min(b - c for c, b in zip(times, times[1:])) > 0.19
    first = [r for r in _rows(a, "ask") if r["pass"] == 1]
    assert Counter(r["rate"] for r in first) == {1: 40, 2: 60, 5: 100}
    groups = {r["group"] for r in first}
    for rate in (1, 2, 5):
        assert {r["group"] for r in first if r["rate"] == rate} == groups


def test_an_answer_records_its_wait_and_what_became_readable():
    a = _boot()
    a.run_slash("/questprobe")
    _advance(a, 150)
    rows = {(r["id"], r["pass"]): r for r in _rows(a, "ask")}
    row = rows[(754, 1)]
    assert row["before"] is False and row["ok"] is True and 0 < row["wait"] < 0.3
    assert row["f"]["title"] == "Quest 754" and row["f"]["level"] == 12
    objective = next(iter(row["f"]["objectives"].values())) if isinstance(
        row["f"]["objectives"], dict) else row["f"]["objectives"][0]
    assert objective == {"text": "0/8 Claw", "type": "item", "numRequired": 8}
    refused = rows[(4119, 1)]
    assert refused["ok"] is False and "f" not in refused


def test_a_dropped_request_is_told_from_a_refused_one_and_asked_again():
    a = _boot("drop")
    a.run_slash("/questprobe")
    _advance(a, 150)
    rows = {(r["id"], r["pass"]): r for r in _rows(a, "ask")}
    assert "ok" not in rows[(754, 1)] and "wait" not in rows[(754, 1)]
    assert rows[(754, 2)]["ok"] is True


def test_it_stops_itself_after_twenty_unanswered_requests():
    a = _boot("silent")
    a.run_slash("/questprobe")
    _advance(a, 150)
    assert len(_asked(a)) == 20
    assert [r["why"] for r in _rows(a, "end")] == ["no answers"]


def test_stop_combat_and_logout_each_end_the_run():
    for end, why in ((lambda a: a.run_slash("/questprobe stop"), "stopped"),
                     (lambda a: a.fire("PLAYER_REGEN_DISABLED"), "combat"),
                     (lambda a: a.fire("PLAYER_LOGOUT"), "logout")):
        a = _boot()
        a.run_slash("/questprobe")
        _advance(a, 3)
        asked = len(_asked(a))
        end(a)
        _advance(a, 30)
        assert len(_asked(a)) == asked
        assert [r["why"] for r in _rows(a, "end")] == [why]


def test_a_second_command_does_not_start_a_second_run():
    a = _boot()
    a.run_slash("/questprobe")
    a.run_slash("/questprobe")
    assert len(_rows(a, "start")) == 1


def test_another_addons_quest_load_is_ignored():
    a = _boot()
    a.run_slash("/questprobe")
    a.fire("QUEST_DATA_LOAD_RESULT", 999999, True)
    assert all(r["id"] != 999999 for r in _rows(a, "ask"))
    assert a.error_handler_calls() == []
