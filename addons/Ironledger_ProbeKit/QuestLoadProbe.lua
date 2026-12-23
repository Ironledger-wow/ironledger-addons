-- Ironledger_ProbeKit quest-load probe: does the server answer C_QuestLog.RequestLoadQuestByID for
-- quests a character never took, what is readable after an answer, and how fast can it be asked?
-- (Ironledger ADR 0670's replacement for the outside quest data of Zone Drops and Zone Quester.)
--
-- TEMPORARY. It has no decision of its own yet, so it is not in the Pending tests window (Tests.lua
-- lists tests of Proposed ADRs); it goes, file, .toc line and spec, once its reading is filed.
--
-- Nothing runs until `/questprobe`. One run asks for the 200 quests below, one at a time: 40 at 1 a
-- second, 60 at 2, 100 at 5, the groups taking turns so each meets every rate. It waits 10 s for late
-- answers, then asks once more, at 1 a second, for every quest not answered with success. It stops
-- itself after 20 requests in a row with no answer, on entering combat, and on `/questprobe stop`.
--
-- Each request is one entry of `Ironledger_ProbeKitDB.probes.questLoad` (saved at logout): the run,
-- quest id, group, rate, pass, `before` (the title was already readable), the answer (`ok`, `wait`
-- in seconds; both absent when none came) and `f`, what is readable 0.5 s after a success. Each run
-- starts with a `start` entry and ends with an `end` entry holding `why`.
-- What the client keeps after logout is read from Cache/WDB/enUS/questcache.wdb.

local _, ns = ...

local CAP = 1000
local STAGES = { { count = 40, perSecond = 1 }, { count = 60, perSecond = 2 }, { count = 100, perSecond = 5 } }
local RETRY_PER_SECOND = 1
local LATE_WAIT = 10
local READ_DELAY = 0.5
local MAX_SILENT = 20

-- The sample, taken 2026-12-22 at build 1.60.1.71542, from quests questcache.wdb did not hold.
-- `expect` is the answer if the server sends any existing quest to any character.
local GROUPS = {
    { id = "done", expect = "yes", ids = {   -- turned in by one of the operator's characters
        493, 754, 755, 756, 758, 769, 808, 816, 823, 825, 830, 842, 862, 879, 880, 1060, 1147, 1178, 3921, 5481,
        6384, 6385, 6386, 6561, 8427, 8429, 95494, 96628, 96638, 96987, 97223, 97249, 97277, 97287, 97922, 97949,
        97959, 97967, 98284, 99108 } },
    { id = "fresh", expect = "yes", ids = {  -- never taken, open to the Horde, level 1 to 37
        24, 103, 138, 190, 191, 195, 354, 357, 371, 374, 407, 430, 438, 443, 506, 532, 553, 701, 1198, 1487,
        3523, 3741, 6565, 6626, 78261, 92460, 92461, 92469, 92553, 92640, 92645, 92646, 93320, 94488, 94897,
        95883, 97328, 97558, 97952, 98093 } },
    { id = "high", expect = "yes", ids = {   -- never taken, open to the Horde, level 50 and up
        580, 969, 1004, 1446, 2744, 3444, 3561, 3562, 3565, 3761, 4063, 4504, 4509, 4787, 5405, 6031, 6042,
        6163, 6583, 7181, 7658, 7701, 7813, 7818, 8183, 8277, 8747, 8749, 8990, 9085, 9123, 94250, 94255, 94262,
        94268, 94301, 94312, 94337, 94340, 98908 } },
    { id = "alliance", expect = "yes", ids = {   -- never taken, Alliance races only
        162, 210, 219, 226, 250, 266, 385, 415, 432, 500, 693, 939, 940, 943, 1023, 1044, 1045, 1057, 1199,
        1259, 1264, 1265, 2399, 2459, 2925, 2941, 3368, 3790, 4286, 4733, 5248, 5249, 5803, 6661, 7168, 7803,
        79008, 91725, 94215, 97894 } },
    { id = "gone", expect = "no", ids = {    -- in QuestieDB, absent from the client's QuestV2: likely removed
        4119, 5218, 5407, 7002, 7423, 7672, 7888, 7901, 7929, 8353, 8467, 8623, 8806, 8848, 9036, 9040, 9050,
        9058, 9197, 92812 } },
    { id = "unlisted", expect = "unknown", ids = {   -- in QuestV2, absent from QuestieDB
        462, 534, 9031, 77652, 78653, 81735, 82001, 83947, 84192, 84207, 84377, 84416, 90107, 91881, 92345,
        93952, 95569, 96983, 97403, 97540 } },
}

local run   -- the run in progress, or nil

local function say(text) print("|cff33ff99Quest probe|r " .. text) end

local function plain(v)
    if ns.isSecret(v) then return "<secret>" end
    local t = type(v)
    if t == "number" or t == "string" or t == "boolean" then return v end
    return nil
end

local function call(name, ...)
    local fn = C_QuestLog and C_QuestLog[name]
    if type(fn) ~= "function" then return nil end
    local ok, v = pcall(fn, ...)
    if ok then return v end
    return nil
end

local function flat(t, keys)
    if ns.isSecret(t) then return "<secret>" end
    if type(t) ~= "table" then return nil end
    local out = {}
    for _, k in ipairs(keys) do out[k] = plain(t[k]) end
    return out
end

-- What the client answers about a quest it has just loaded; an absent field was nil.
local function readFields(id)
    local f = {
        title = plain(call("GetTitleForQuestID", id)),
        level = plain(call("GetQuestDifficultyLevel", id)),
        type = plain(call("GetQuestType", id)),
        repeatable = plain(call("IsRepeatableQuest", id)),
        group = plain(call("GetSuggestedGroupSize", id)),
        money = plain(call("GetRequiredMoney", id)),
        tag = flat(call("GetQuestTagInfo", id), { "tagID", "tagName" }),
    }
    local objectives = call("GetQuestObjectives", id)
    if ns.isSecret(objectives) then
        f.objectives = "<secret>"
    elseif type(objectives) == "table" then
        f.objectives = {}
        for i, o in ipairs(objectives) do
            f.objectives[i] = flat(o, { "text", "type", "numRequired", "objectiveType" })
        end
    end
    return f
end

-- The 200 quests with their groups taking turns: every group is spread over the whole order.
local function sample()
    local list = {}
    for g, group in ipairs(GROUPS) do
        for i, id in ipairs(group.ids) do
            list[#list + 1] = { id = id, group = group.id, expect = group.expect, at = (i - 0.5) / #group.ids, g = g }
        end
    end
    table.sort(list, function(a, b)
        if a.at ~= b.at then return a.at < b.at end
        return a.g < b.g
    end)
    return list
end

local function finish(why)
    local r = run
    if not r then return end
    run = nil
    ns.probeAppend("questLoad", { kind = "end", run = r.id, ts = time(), t = GetTime(), why = why,
                                  asked = r.asked, yes = r.yes, no = r.no }, CAP)
    say(string.format("%s. Asked %d times: %d loaded, %d refused, %d unanswered. Saved when you log out.",
                      why == "done" and "Finished" or ("Stopped (" .. why .. ")"),
                      r.asked, r.yes, r.no, r.asked - r.yes - r.no))
end

local function ask(r, quest, perSecond, pass)
    local entry = { kind = "ask", run = r.id, id = quest.id, group = quest.group, rate = perSecond, pass = pass,
                    t = GetTime(), before = call("GetTitleForQuestID", quest.id) ~= nil }
    ns.probeAppend("questLoad", entry, CAP)
    r.pending[quest.id] = entry
    r.asked = r.asked + 1
    r.silent = r.silent + 1
    local ok, err = pcall(C_QuestLog.RequestLoadQuestByID, quest.id)
    if not ok then entry.error = tostring(err) end
end

-- Asks for `list` from `index` on, `rateAt(index)` a second, then calls `after`.
local function askAll(r, list, index, rateAt, pass, after)
    if run ~= r then return end
    if r.silent >= MAX_SILENT then return finish("no answers") end
    if index > #list then return after() end
    local perSecond = rateAt(index)
    ask(r, list[index], perSecond, pass)
    C_Timer.After(1 / perSecond, function() askAll(r, list, index + 1, rateAt, pass, after) end)
end

local function stageRate(index)
    local last = 0
    for _, stage in ipairs(STAGES) do
        last = last + stage.count
        if index <= last then return stage.perSecond end
    end
    return RETRY_PER_SECOND
end

local function settle(r, fn)
    C_Timer.After(LATE_WAIT, function() if run == r then fn() end end)
end

local function start()
    if run then return say("already running; /questprobe stop ends it.") end
    if InCombatLockdown() then return say("leave combat first.") end
    if not (C_QuestLog and type(C_QuestLog.RequestLoadQuestByID) == "function") then
        return say("this client cannot load a quest by id.")
    end
    local list = sample()
    local r = { id = time(), pending = {}, loaded = {}, asked = 0, yes = 0, no = 0, silent = 0 }
    run = r
    local _, build, _, interface = GetBuildInfo()
    ns.probeAppend("questLoad", { kind = "start", run = r.id, ts = time(), t = GetTime(), quests = #list,
                                  build = plain(build), interface = plain(interface),
                                  faction = plain((UnitFactionGroup("player"))),
                                  level = plain(UnitLevel("player")) }, CAP)
    say(string.format("asking for %d quests; about 2 to 6 minutes. /questprobe stop ends it.", #list))
    askAll(r, list, 1, stageRate, 1, function()
        settle(r, function()
            local again = {}
            for _, quest in ipairs(list) do
                if not r.loaded[quest.id] then again[#again + 1] = quest end
            end
            r.silent = 0
            askAll(r, again, 1, function() return RETRY_PER_SECOND end, 2, function()
                settle(r, function() finish("done") end)
            end)
        end)
    end)
end

ns.on("QUEST_DATA_LOAD_RESULT", function(id, success)
    local r = run
    if not r or ns.isSecret(id) then return end
    local entry = r.pending[id]
    if not entry then return end   -- another addon's request
    r.pending[id] = nil
    r.silent = 0
    entry.wait = GetTime() - entry.t
    entry.ok = plain(success)
    if success ~= true then r.no = r.no + 1; return end
    r.yes = r.yes + 1
    r.loaded[id] = true
    C_Timer.After(READ_DELAY, function() entry.f = readFields(id) end)
end)
ns.on("PLAYER_REGEN_DISABLED", function() finish("combat") end)
ns.on("PLAYER_LOGOUT", function() finish("logout") end)

SLASH_QUESTPROBE1 = "/questprobe"
SlashCmdList["QUESTPROBE"] = function(msg)
    if type(msg) == "string" and msg:match("^%s*stop%s*$") then
        if run then finish("stopped") else say("not running.") end
        return
    end
    start()
end
