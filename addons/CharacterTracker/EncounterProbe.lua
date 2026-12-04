-- CharacterTracker boss-encounter probe recorder (ADR 0593, "Before acceptance").
--
-- TEMPORARY. This module exists only while ADR 0593 is Proposed and is removed (file, .toc line
-- and its spec) when 0593 is built or rejected. ADR 0449 measured that inside a Forever dungeon
-- every creature death's GUID is secret, and left boss kills from the encounter events
-- (`BOSS_KILL`, `ENCOUNTER_START`, `ENCOUNTER_END`, EncounterInfoDocumentation.lua, build 70338)
-- unmeasured. This recorder measures whether they fire in a Forever five-player dungeon and
-- whether their payload is readable there.
--
-- It appends to `CharacterTrackerDB.probes.encounters` (a ROOT section, the PROBE_CAP newest) one
-- entry on each ENCOUNTER_START, ENCOUNTER_END, BOSS_KILL and PLAYER_ENTERING_WORLD, and on each
-- CHAT_MSG_COMBAT_XP_GAIN while inside an instance (to pair a boss's kill line with its event):
-- the event, a per-load sequence number, time(), GetTime(), the event's arguments in order as
-- `args` (a table argument as a list of its elements' plain fields, one level deep), the
-- instance (GetInstanceInfo's name, type, difficulty id and instance id), and `secret = true`
-- when any read answered a secret value (the value itself is left absent). Nothing is ever
-- printed to chat. A failure records an `error` entry instead of vanishing.

local _, ns = ...

local PROBE_CAP = 200
local MAX_ARGS = 8

local seq = 0

local function plain(v, entry)
    if ns.isSecret(v) then entry["secret"] = true; return nil end
    local t = type(v)
    if t == "number" or t == "string" or t == "boolean" then return v end
    return nil
end

-- A table argument (ENCOUNTER_END's encounterUnitStatus): each element's plain fields.
local function shallow(tbl, entry)
    local out = {}
    for i, el in ipairs(tbl) do
        if ns.isSecret(el) then
            entry["secret"] = true
            out[i] = { ["secret"] = true }
        elseif type(el) == "table" then
            local row = {}
            for k, v in pairs(el) do
                if type(k) == "string" then row[k] = plain(v, entry) end
            end
            out[i] = row
        else
            out[i] = { ["value"] = plain(el, entry) }
        end
    end
    return out
end

local function readInstance(entry)
    if type(IsInInstance) ~= "function" or type(GetInstanceInfo) ~= "function" then return nil end
    local okIn, inInstance = pcall(IsInInstance)
    if not okIn or not inInstance or ns.isSecret(inInstance) then return nil end
    local ok, name, itype, difficultyID, _, _, _, _, instanceID = pcall(GetInstanceInfo)
    if not ok then return nil end
    return { ["name"] = plain(name, entry), ["type"] = plain(itype, entry),
             ["difficultyID"] = plain(difficultyID, entry), ["id"] = plain(instanceID, entry) }
end

local function record(event, n, ...)
    local entry = { ["ev"] = event }
    local args = { ... }
    local ok, err = pcall(function()
        entry["ts"] = time()
        local okT, t = pcall(GetTime)
        if okT then entry["t"] = t end
        local out = {}
        for i = 1, math.min(n, MAX_ARGS) do
            local v = args[i]
            if type(v) == "table" and not ns.isSecret(v) then
                out[i] = shallow(v, entry)
            else
                out[i] = plain(v, entry)
            end
        end
        entry["args"] = out
        entry["inst"] = readInstance(entry)
    end)
    if not ok then entry["error"] = tostring(err) end
    seq = seq + 1
    entry["seq"] = seq
    pcall(function()
        ns.entry()   -- guarantees CharacterTrackerDB exists
        local probes = CharacterTrackerDB["probes"]
        if type(probes) ~= "table" then probes = {}; CharacterTrackerDB["probes"] = probes end
        ns.ringAppendTo(probes, "encounters", entry, PROBE_CAP)
    end)
end

for _, event in ipairs({ "ENCOUNTER_START", "ENCOUNTER_END", "BOSS_KILL",
                         "PLAYER_ENTERING_WORLD" }) do
    ns.on(event, function(...) record(event, select("#", ...), ...) end)
end
ns.on("CHAT_MSG_COMBAT_XP_GAIN", function(msg)
    local ok, inInstance = pcall(IsInInstance)
    if ok and inInstance == true then record("CHAT_MSG_COMBAT_XP_GAIN", 1, msg) end
end)
