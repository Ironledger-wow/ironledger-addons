-- ProbeKit 2.0: a throwaway, read-only measurement listener.
-- Gates: ADR 0402 (currency change payload), ADR 0378 (honorable kill), ADR 0464 Q1 (Hardcore pool).
-- Calls no action API. Every row: {wall time, character, realm, GetTime(), inCombat, tag, values...}.
-- A secret value is recorded as "<secret>" and never touched otherwise.

local ADDON = ...
local MAX_ROWS = 5000

local function isSecret(v)
    return type(issecretvalue) == "function" and issecretvalue(v) == true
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
    ProbeKitDB.rows = ProbeKitDB.rows or {}
    local rows = ProbeKitDB.rows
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

local function readStanding(why)
    safe("rank2800:" .. why, C_MajorFactions and C_MajorFactions.GetMajorFactionProgressionInfo, 2800)
    safe("pvpLifetime:" .. why, GetPVPLifetimeStats)
    safe("pvpSession:" .. why, GetPVPSessionStats)
    safe("pvpYesterday:" .. why, GetPVPYesterdayStats)
    safe("pvpThisWeek:" .. why, GetPVPThisWeekStats)
    safe("pvpLastWeek:" .. why, GetPVPLastWeekStats)
end

local function readCurrency(id, why)
    safe("currency:" .. id .. ":" .. why, C_CurrencyInfo and C_CurrencyInfo.GetCurrencyInfo, id)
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
    -- lifecycle
    "PLAYER_LOGIN", "PLAYER_ENTERING_WORLD", "PLAYER_REGEN_DISABLED", "PLAYER_REGEN_ENABLED",
}

local f = CreateFrame("Frame")
for _, ev in ipairs(EVENTS) do pcall(f.RegisterEvent, f, ev) end
f:RegisterEvent("ADDON_LOADED")

local function delayed(why, fn)
    if C_Timer and C_Timer.After then C_Timer.After(0.5, function() fn(why .. "+0.5s") end) end
end

f:SetScript("OnEvent", function(_, event, ...)
    if event == "ADDON_LOADED" then
        if ... == ADDON then
            ProbeKitDB = ProbeKitDB or {}
            ProbeKitDB.build = { pack(GetBuildInfo()) }
        end
        return
    end
    log("event:" .. event, pack(...), { secret = secretFlags(...) })

    if event == "PLAYER_LOGIN" or event == "PLAYER_ENTERING_WORLD" then
        readAll(event)
    elseif event == "GAME_RULES_CHANGED" then
        readHardcore(event); delayed(event, readHardcore)
    elseif event == "CURRENCY_DISPLAY_UPDATE" then
        local id = ...
        if type(id) == "number" and not isSecret(id) then
            readCurrency(id, event); delayed(event, function(w) readCurrency(id, w) end)
        end
    elseif event == "CHAT_MSG_COMBAT_HONOR_GAIN" or event == "HONOR_XP_UPDATE" or event == "UPDATE_FACTION"
        or event == "MAJOR_FACTION_RENOWN_LEVEL_CHANGED" or event == "PLAYER_PVP_KILLS_CHANGED"
        or event == "PLAYER_PVP_RANK_CHANGED" then
        readStanding(event); delayed(event, readStanding)
    elseif event == "PLAYER_REGEN_ENABLED" then
        readStanding(event)
    end
end)

-- On-screen button: a manual snapshot (hardcore, standing, currencies) --------

local b = CreateFrame("Button", "ProbeKitSnapshotButton", UIParent, "UIPanelButtonTemplate")
b:SetSize(130, 24)
b:SetPoint("TOP", UIParent, "TOP", 0, -120)
b:SetText("Probe snapshot")
b:SetMovable(true)
b:RegisterForDrag("LeftButton")
b:SetScript("OnDragStart", b.StartMoving)
b:SetScript("OnDragStop", b.StopMovingOrSizing)
b:SetScript("OnClick", function()
    readAll("button")
    print(string.format("|cff33ff99ProbeKit|r snapshot recorded (%d rows)", #(ProbeKitDB.rows or {})))
end)
