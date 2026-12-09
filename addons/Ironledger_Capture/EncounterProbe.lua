-- Ironledger_Capture boss-encounter probe recorder (ADR 0709, "Before acceptance").
--
-- TEMPORARY. ADR 0593 used this recorder to measure boss kills in Forever dungeons (17 fights, all
-- won: ENCOUNTER_START and ENCOUNTER_END once each, readable, success = 1; BOSS_KILL never fired).
-- It stays only for ADR 0709, which needs one lost boss fight to see what the client sends for a
-- wipe, and is removed (file, .toc line and its spec) when 0709 is built or rejected.
--
-- It appends to `Ironledger_CaptureDB.probes.encounters` (a ROOT section, the PROBE_CAP newest) one
-- entry on each ENCOUNTER_START and ENCOUNTER_END: the event, a per-load sequence number, time(),
-- GetTime(), the event's arguments in order as `args` (a table argument as a list of its elements'
-- plain fields, one level deep), the instance (GetInstanceInfo's name, type, difficulty id and
-- instance id), and `secret = true` when any read answered a secret value (the value itself is
-- left absent). Nothing is ever printed to chat. A failure records an `error` entry instead of
-- vanishing.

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
        ns.entry()   -- guarantees Ironledger_CaptureDB exists
        local probes = Ironledger_CaptureDB["probes"]
        if type(probes) ~= "table" then probes = {}; Ironledger_CaptureDB["probes"] = probes end
        ns.ringAppendTo(probes, "encounters", entry, PROBE_CAP)
    end)
end

for _, event in ipairs({ "ENCOUNTER_START", "ENCOUNTER_END" }) do
    ns.on(event, function(...) record(event, select("#", ...), ...) end)
end
