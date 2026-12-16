-- Ironledger_ProbeKit 2.4: a read-only measurement listener (ADR 0710), and the home of the "Pending tests"
-- window (Window.lua, listing Tests.lua). It records for ADR 0402 (currency change payload),
-- ADR 0378 (honorable kill), ADR 0464 Q1 (Hardcore pool) and ADR 0736 (a merchant's stock), and only
-- what those need (0710 D2).
-- Calls no action API. Every row: {wall time, character, realm, GetTime(), inCombat, tag, values...}.
-- A secret value is recorded as "<secret>" and never touched otherwise.

local ADDON, ns = ...
ns = ns or {}
local MAX_ROWS = 5000

local function isSecret(v)
    return issecretvalue(v) == true
end

-- This repository's ADR 0008: ProbeKit is the dev-only home of every measuring tool, and never
-- ships in a release. Its recorders (XpBuffProbe.lua for ADR 0588, EncounterProbe.lua for ADR
-- 0709, AhStackProbe.lua for this repository's issue #51) use these: `ns.on` registers an event handler, `ns.probeAppend` keeps the `cap` newest
-- entries of `Ironledger_ProbeKitDB.probes[section]`.
ns.isSecret = isSecret
local listeners = {}
local probeFrame = CreateFrame("Frame")
probeFrame:SetScript("OnEvent", function(_, event, ...)
    for _, fn in ipairs(listeners[event] or {}) do pcall(fn, ...) end
end)
function ns.on(event, fn)
    if listeners[event] == nil then
        listeners[event] = {}
        pcall(probeFrame.RegisterEvent, probeFrame, event)
    end
    table.insert(listeners[event], fn)
end
function ns.probeAppend(section, entry, cap)
    Ironledger_ProbeKitDB = Ironledger_ProbeKitDB or {}
    local probes = Ironledger_ProbeKitDB.probes
    if type(probes) ~= "table" then probes = {}; Ironledger_ProbeKitDB.probes = probes end
    local log = probes[section]
    if type(log) ~= "table" then log = {}; probes[section] = log end
    log[#log + 1] = entry
    while #log > cap do table.remove(log, 1) end
end

local function clean(v, depth)
    if isSecret(v) then return "<secret>" end
    local t = type(v)
    if t == "nil" then return "<nil>" end
    if t == "string" or t == "number" or t == "boolean" then return v end
    if t == "table" and (depth or 0) < 2 then
        local out = {}
        for k, x in pairs(v) do
            local key = isSecret(k) and "<secretkey>" or k
            if type(key) ~= "string" and type(key) ~= "number" then key = tostring(key) end
            out[key] = clean(x, (depth or 0) + 1)
        end
        return out
    end
    return "<" .. t .. ">"
end

local function pack(...)
    local n = select("#", ...)
    local out = { n = n }
    for i = 1, n do out[i] = clean((select(i, ...))) end
    return out
end

local function secretFlags(...)
    local n = select("#", ...)
    local out = {}
    for i = 1, n do out[i] = isSecret((select(i, ...))) end
    return out
end

-- The Forever client answers GetRealmName() with "" since about 2026-11-20 (ADR 0481), so the
-- realm is identified by the id in the player's GUID (`Player-<realmId>-<serial>`), as the
-- project's addons do; the name is kept verbatim beside it.
local function who()
    local ok, name = pcall(GetUnitName, "player", false)
    local realmId
    local guid = UnitGUID("player")
    if type(guid) == "string" and not isSecret(guid) then
        realmId = tonumber(guid:match("^Player%-(%d+)%-"))
    end
    return (ok and not isSecret(name)) and name or "?", GetRealmName and GetRealmName() or "?", realmId
end

local function log(tag, values, extra)
    Ironledger_ProbeKitDB.rows = Ironledger_ProbeKitDB.rows or {}
    local rows = Ironledger_ProbeKitDB.rows
    local name, realm, realmId = who()
    rows[#rows + 1] = {
        wall = date("%Y-%m-%d %H:%M:%S"),
        char = name, realm = realm, realmId = realmId,
        t = GetTime(),
        combat = InCombatLockdown() and true or false,
        tag = tag, v = values, x = extra,
    }
    while #rows > MAX_ROWS do table.remove(rows, 1) end
end

local function safe(tag, fn, ...)
    if type(fn) ~= "function" then log(tag, { "<missing>" }); return end
    local res = { pcall(fn, ...) }
    if not res[1] then log(tag, { "<error>", tostring(res[2]) }); return end
    log(tag, pack(unpack(res, 2)), { secret = secretFlags(unpack(res, 2)) })
end

-- Reads -------------------------------------------------------------------

local KNOWN_CURRENCIES = { 515, 1792, 3402, 3468, 3469, 3473, 3485, 3498, 3499 }

local function readHardcore(why)
    safe("hardcore:" .. why, C_GameRules and C_GameRules.IsHardcoreActive)
end

local lastRank             -- the previous rank-faction (2800) answer read this session

local function rankAnswer()
    local fn = C_MajorFactions and C_MajorFactions.GetMajorFactionProgressionInfo
    if type(fn) ~= "function" then return nil end
    local res = { pcall(fn, 2800) }
    if not res[1] then return nil end
    return clean(res[2])
end

local function sameValue(a, b)
    if type(a) ~= "table" or type(b) ~= "table" then return a == b end
    for k, v in pairs(a) do if not sameValue(v, b[k]) then return false end end
    for k in pairs(b) do if a[k] == nil then return false end end
    return true
end

local function readRank(why)
    safe("rank2800:" .. why, C_MajorFactions and C_MajorFactions.GetMajorFactionProgressionInfo, 2800)
    lastRank = rankAnswer()
end

local function readPvp(why)
    safe("pvpLifetime:" .. why, GetPVPLifetimeStats)
    safe("pvpSession:" .. why, GetPVPSessionStats)
    safe("pvpYesterday:" .. why, GetPVPYesterdayStats)
    safe("pvpThisWeek:" .. why, GetPVPThisWeekStats)
    safe("pvpLastWeek:" .. why, GetPVPLastWeekStats)
end

-- The six standing reads, the rank first; its answer is the baseline UPDATE_FACTION compares
-- against.
local function readStanding(why)
    readRank(why)
    readPvp(why)
end

local function readCurrency(id, why)
    safe("currency:" .. id .. ":" .. why, C_CurrencyInfo and C_CurrencyInfo.GetCurrencyInfo, id)
end

-- ADR 0736: each merchant row's stock, read as the client's merchant frame reads it
-- (Blizzard_UIPanels_Game/Mainline/MerchantFrame.lua:278-300): one row per item,
-- {npc guid, index, item id, numAvailable, name}.
local function readStock(why)
    local tag = "stock:" .. why
    local okN, n = pcall(GetMerchantNumItems)
    if not okN then log(tag, { "<error>", tostring(n) }); return end
    if type(n) ~= "number" or isSecret(n) then return end
    local npc = UnitGUID("npc")
    for i = 1, n do
        local okId, id = pcall(GetMerchantItemID, i)
        local okInfo, info = pcall(C_MerchantFrame.GetItemInfo, i)
        if not okId then
            log(tag, { "<error>", tostring(id) })
        elseif not okInfo then
            log(tag, { "<error>", tostring(info) })
        else
            local t = type(info) == "table" and info or {}
            log(tag, pack(npc, i, id, t.numAvailable, t.name))
        end
    end
end

local function readAll(why)
    readHardcore(why)
    readStanding(why)
    for _, id in ipairs(KNOWN_CURRENCIES) do readCurrency(id, why) end
end

-- Listeners ---------------------------------------------------------------

local EVENTS = {
    -- 0402
    "CURRENCY_DISPLAY_UPDATE",
    -- 0378
    "CHAT_MSG_COMBAT_HONOR_GAIN", "HONOR_XP_UPDATE", "UPDATE_FACTION",
    "MAJOR_FACTION_RENOWN_LEVEL_CHANGED", "PLAYER_PVP_KILLS_CHANGED", "PLAYER_PVP_RANK_CHANGED",
    -- 0464
    "GAME_RULES_CHANGED",
    -- 0736
    "MERCHANT_SHOW",
    -- lifecycle
    "PLAYER_LOGIN", "PLAYER_REGEN_ENABLED",
}

-- The events that bear on an honorable kill: logged, standing read now and 0.5 s later.
local STANDING_EVENTS = {
    CHAT_MSG_COMBAT_HONOR_GAIN = true, HONOR_XP_UPDATE = true,
    MAJOR_FACTION_RENOWN_LEVEL_CHANGED = true, PLAYER_PVP_KILLS_CHANGED = true,
    PLAYER_PVP_RANK_CHANGED = true,
}

local f = CreateFrame("Frame")
for _, ev in ipairs(EVENTS) do pcall(f.RegisterEvent, f, ev) end
f:RegisterEvent("ADDON_LOADED")

local function delayed(why, fn)
    if C_Timer and C_Timer.After then C_Timer.After(0.5, function() fn(why .. "+0.5s") end) end
end

local armedRegen = false   -- a standing event is waiting for the next end of combat
f:SetScript("OnEvent", function(_, event, ...)
    if event == "ADDON_LOADED" then
        if ... == ADDON then
            Ironledger_ProbeKitDB = Ironledger_ProbeKitDB or {}
            Ironledger_ProbeKitDB.build = { pack(GetBuildInfo()) }
        end
        return
    end

    if event == "PLAYER_REGEN_ENABLED" then
        if not armedRegen then return end
        armedRegen = false
        readStanding(event)
        return
    end

    if event == "CURRENCY_DISPLAY_UPDATE" then
        local id = ...
        if type(id) ~= "number" or isSecret(id) then return end
        log("event:" .. event, pack(...), { secret = secretFlags(...) })
        readCurrency(id, event); delayed(event, function(w) readCurrency(id, w) end)
        return
    end

    log("event:" .. event, pack(...), { secret = secretFlags(...) })

    if event == "PLAYER_LOGIN" then
        readAll(event)
    elseif event == "MERCHANT_SHOW" then
        readStock(event); delayed(event, readStock)
    elseif event == "GAME_RULES_CHANGED" then
        readHardcore(event); delayed(event, readHardcore)
    elseif STANDING_EVENTS[event] then
        armedRegen = true
        readStanding(event); delayed(event, readStanding)
    elseif event == "UPDATE_FACTION" then
        local before = lastRank
        readRank(event)
        if lastRank ~= nil and before ~= nil and sameValue(before, lastRank) then return end
        readPvp(event)
    end
end)

-- On-screen button: a manual snapshot (hardcore, standing, currencies) --------

local b = CreateFrame("Button", "Ironledger_ProbeKitSnapshotButton", UIParent, "UIPanelButtonTemplate")
b:SetSize(130, 24)
b:SetPoint("TOP", UIParent, "TOP", 0, -120)
b:SetText("Probe snapshot")
b:SetMovable(true)
b:RegisterForDrag("LeftButton")
b:SetScript("OnDragStart", b.StartMoving)
b:SetScript("OnDragStop", b.StopMovingOrSizing)
b:SetScript("OnClick", function()
    readAll("button")
    print(string.format("|cff33ff99Ironledger_ProbeKit|r snapshot recorded (%d rows)", #(Ironledger_ProbeKitDB.rows or {})))
end)
