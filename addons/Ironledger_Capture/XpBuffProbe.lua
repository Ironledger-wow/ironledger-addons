-- Ironledger_Capture XP-buff probe recorder (ADR 0588, "Before acceptance").
--
-- TEMPORARY. This module exists only while ADR 0588 is Proposed and is removed (file, .toc line
-- and its spec) when 0588 is built. Buff food ("experience gained from kills is increased by 5%")
-- and the Cozy Sleeping Bag ("a bonus to experience earned, stacking up to 3 times") raise a
-- kill's XP, but the Forever kill line prints no suffix for them and they drain no pool. Before a
-- capture can be designed, this recorder measures:
--   * what the client's buff data says about each buff (spell id, stacks, duration and the
--     `points` array the client's own AuraUtil.UnpackAuraData unpacks, AuraUtil.lua:44-60), and
--     whether any of it reads as a secret value;
--   * how much each buff adds to a kill, alone, stacked, together, and beside rested XP.
--
-- It appends to `Ironledger_CaptureDB.probes.xpBuffs` (a ROOT section, the PROBE_CAP newest) one
-- entry on each CHAT_MSG_COMBAT_XP_GAIN, PLAYER_XP_UPDATE (player), PLAYER_LOGOUT, and on
-- UNIT_AURA (player) only when the set of buffs or their stacks changed: the event, a per-load
-- sequence number, time(), GetTime(), UnitLevel/UnitXP/UnitXPMax("player"), GetXPExhaustion(),
-- the chat line for a chat event, and `buffs`, a list of the player's buffs read through
-- C_UnitAuras.GetBuffDataByIndex. A nil answer is stored as an ABSENT field; a secret one is
-- absent too, and its buff carries `secret = true`. Nothing is ever printed to chat. A failure
-- records an `error` entry instead of vanishing.

local _, ns = ...

local PROBE_CAP = 300
local MAX_BUFFS = 40

local seq = 0
local lastSignature = nil

local function read(fn, ...)
    if type(fn) ~= "function" then return nil end
    local ok, v = pcall(fn, ...)
    if ok then return v end
    return nil
end

-- A plain number, string or boolean as is; anything else (a table, a secret value) as nil.
local function plain(v, buff)
    if ns.isSecret(v) then buff["secret"] = true; return nil end
    local t = type(v)
    if t == "number" or t == "string" or t == "boolean" then return v end
    return nil
end

local function readBuffs()
    local list = {}
    local api = type(C_UnitAuras) == "table" and C_UnitAuras.GetBuffDataByIndex or nil
    if type(api) ~= "function" then return list end
    for i = 1, MAX_BUFFS do
        local ok, aura = pcall(api, "player", i)
        if not ok or aura == nil then break end
        local buff = {}
        if ns.isSecret(aura) or type(aura) ~= "table" then
            buff["secret"] = true
        else
            buff["id"] = plain(aura.spellId, buff)
            buff["name"] = plain(aura.name, buff)
            buff["n"] = plain(aura.applications, buff)
            buff["dur"] = plain(aura.duration, buff)
            buff["exp"] = plain(aura.expirationTime, buff)
            local points = aura.points
            if ns.isSecret(points) then
                buff["secret"] = true
            elseif type(points) == "table" then
                local out = {}
                for k, p in ipairs(points) do out[k] = plain(p, buff) end
                buff["points"] = out
            end
        end
        list[#list + 1] = buff
    end
    return list
end

local function signature(buffs)
    local parts = {}
    for _, b in ipairs(buffs) do
        parts[#parts + 1] = tostring(b["id"]) .. "x" .. tostring(b["n"])
    end
    table.sort(parts)
    return table.concat(parts, ",")
end

local function record(event, msg, onlyIfChanged)
    local entry = { ["ev"] = event }
    local ok, err = pcall(function()
        local buffs = readBuffs()
        local sig = signature(buffs)
        if onlyIfChanged and sig == lastSignature then entry = nil; return end
        lastSignature = sig
        entry["ts"] = time()
        entry["t"] = read(GetTime)
        entry["lvl"] = read(UnitLevel, "player")
        entry["xp"] = read(UnitXP, "player")
        entry["max"] = read(UnitXPMax, "player")
        entry["rested"] = read(GetXPExhaustion)
        entry["buffs"] = buffs
        if type(msg) == "string" then entry["msg"] = msg end
    end)
    if entry == nil then return end
    if not ok then entry["error"] = tostring(err) end
    seq = seq + 1
    entry["seq"] = seq
    pcall(function()
        ns.entry()   -- guarantees Ironledger_CaptureDB exists
        local probes = Ironledger_CaptureDB["probes"]
        if type(probes) ~= "table" then probes = {}; Ironledger_CaptureDB["probes"] = probes end
        ns.ringAppendTo(probes, "xpBuffs", entry, PROBE_CAP)
    end)
end

ns.on("CHAT_MSG_COMBAT_XP_GAIN", function(msg) record("CHAT_MSG_COMBAT_XP_GAIN", msg) end)
ns.on("PLAYER_XP_UPDATE", function(unit)
    if unit ~= nil and unit ~= "player" then return end
    record("PLAYER_XP_UPDATE")
end)
ns.on("UNIT_AURA", function(unit)
    if unit ~= "player" then return end
    record("UNIT_AURA", nil, true)
end)
ns.on("PLAYER_LOGOUT", function() record("PLAYER_LOGOUT") end)
