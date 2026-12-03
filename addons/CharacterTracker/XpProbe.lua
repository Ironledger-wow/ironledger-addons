-- CharacterTracker XP / rested-pool probe recorder (ADR 0579, "Before acceptance").
--
-- TEMPORARY. This module exists only while ADR 0579 is Proposed and is removed (file, .toc line
-- and its spec) when 0579 is built. The Forever client prints no rested suffix on a kill line
-- (4,146 kill lines in its chat log, not one "Rested bonus"), so a kill's rested share has to be
-- read off the rested pool instead. That needs two facts this recorder measures:
--   * the ORDER in which CHAT_MSG_COMBAT_XP_GAIN, PLAYER_XP_UPDATE and UPDATE_EXHAUSTION arrive
--     for one kill, and whether the pool has already dropped when the chat line arrives;
--   * whether the pool's drop over one kill equals that kill's rested share.
-- It also records what the bar and pool read at PLAYER_LOGOUT (ADR 0580's teardown read).
--
-- On each of those events (plus PLAYER_UPDATE_RESTING and PLAYER_LEVEL_UP) it appends to
-- `CharacterTrackerDB.probes.xp` (a ROOT section, the PROBE_CAP newest) one entry: the event, a
-- per-load sequence number (orders events that share one GetTime() frame), time(), GetTime(),
-- UnitLevel/UnitXP/UnitXPMax("player"), GetXPExhaustion(), GetRestState()'s state id,
-- IsResting(), and the chat text for a chat event. A nil answer is stored as an ABSENT field.
-- Nothing is ever printed to chat. A failure records an `error` entry instead of vanishing.

local _, ns = ...

local PROBE_CAP = 200

local seq = 0

local function read(fn, ...)
    if type(fn) ~= "function" then return nil end
    local ok, v = pcall(fn, ...)
    if ok then return v end
    return nil
end

local function record(event, msg)
    seq = seq + 1
    local entry = { ["ev"] = event, ["seq"] = seq }
    local ok, err = pcall(function()
        entry["ts"] = time()
        entry["t"] = read(GetTime)
        entry["lvl"] = read(UnitLevel, "player")
        entry["xp"] = read(UnitXP, "player")
        entry["max"] = read(UnitXPMax, "player")
        entry["rested"] = read(GetXPExhaustion)
        entry["state"] = read(GetRestState)
        entry["resting"] = read(IsResting) and true or false
        if type(msg) == "string" then entry["msg"] = msg end
    end)
    if not ok then entry["error"] = tostring(err) end
    pcall(function()
        ns.entry()   -- guarantees CharacterTrackerDB exists
        local probes = CharacterTrackerDB["probes"]
        if type(probes) ~= "table" then probes = {}; CharacterTrackerDB["probes"] = probes end
        ns.ringAppendTo(probes, "xp", entry, PROBE_CAP)
    end)
end

ns.on("CHAT_MSG_COMBAT_XP_GAIN", function(msg) record("CHAT_MSG_COMBAT_XP_GAIN", msg) end)
ns.on("PLAYER_XP_UPDATE", function(unit)
    if unit ~= nil and unit ~= "player" then return end
    record("PLAYER_XP_UPDATE")
end)
ns.on("UPDATE_EXHAUSTION", function() record("UPDATE_EXHAUSTION") end)
ns.on("PLAYER_UPDATE_RESTING", function() record("PLAYER_UPDATE_RESTING") end)
ns.on("PLAYER_LEVEL_UP", function() record("PLAYER_LEVEL_UP") end)
ns.on("PLAYER_LOGOUT", function() record("PLAYER_LOGOUT") end)
