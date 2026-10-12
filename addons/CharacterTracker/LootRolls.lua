-- CharacterTracker group loot rolls (ADR 0392).
--
-- One per-character ring, ["lootRolls"]: an ARRAY of drops in first-seen order, capped at
-- ns.LOOT_ROLLS_CAP (FIFO). A drop is a pair (encounterId, lootListKey) in the client's loot
-- history (C_LootHistory); it is identified by (encounterId, lootListKey, startTime) and updated
-- IN PLACE on every change (keeping its position, ts and mapId), so a /reload or a repeated
-- update never duplicates it:
--
--   { ts, startTime, encounterId, encounterName?, lootListKey, itemId?, itemLink?, mapId?,
--     ownState?, resolved, allPassed, isTied, winnerGuid?, duration?,
--     rollers = { { guid, name?, class?, state?, roll?, isWinner, isSelf }, ... } }
--
-- Read on LOOT_HISTORY_UPDATE_DROP (that one drop) and LOOT_HISTORY_UPDATE_ENCOUNTER (every drop
-- of the encounter), at once. Every write is eager, so nothing is left unwritten when the history
-- is cleared or the session ends, and neither event is listened to. `ts` is the
-- drop's start in unix seconds from the history clock (milliseconds), never in the future; a
-- drop whose start time or history clock is unreadable is not written. A nil or secret field is
-- omitted, a roller without a GUID is dropped, a GUID listed twice keeps its first row.
-- Not inflow (D6): nothing here counts as an item received.

local _, ns = ...

ns.LOOT_ROLLS_CAP = 1000

local SECTION = "lootRolls"

-- One roller, or nil when it carries no GUID.
local function readRoller(r)
    if not ns.plainTable(r) then return nil end
    local guid = ns.cleanString(r.playerGUID)
    if not guid then return nil end
    return {
        ["guid"] = guid, ["name"] = ns.cleanString(r.playerName), ["class"] = ns.cleanString(r.playerClass),
        ["state"] = ns.cleanNumber(r.state), ["roll"] = ns.cleanNumber(r.roll),
        ["isWinner"] = r.isWinner == true, ["isSelf"] = r.isSelf == true,
    }
end

local function readRollers(infos)
    local rollers, seen = {}, {}
    if ns.plainTable(infos) then
        for _, r in ipairs(infos) do
            local roller = readRoller(r)
            if roller and not seen[roller.guid] then
                seen[roller.guid] = true
                rollers[#rollers + 1] = roller
            end
        end
    end
    return rollers
end

local function encounterName(encounterId)
    local ok, info = pcall(C_LootHistory.GetInfoForEncounter, encounterId)
    if not ok or not ns.plainTable(info) then return nil end
    return ns.cleanString(info.encounterName)
end

-- The history clock (ms), or nil when unreadable.
local function historyNow()
    local ok, now = pcall(C_LootHistory.GetLootHistoryTime)
    if not ok then return nil end
    return ns.cleanNumber(now)
end

-- Write one drop's latest state. `info` is an EncounterLootDropInfo.
local function writeDrop(encounterId, lootListKey, info, nowMs)
    if not ns.plainTable(info) then return end
    local startTime = ns.cleanNumber(info.startTime)
    if startTime == nil or nowMs == nil then return end

    local itemLink = ns.cleanString(info.itemHyperlink)
    local winner = info.winner
    local winnerGuid = ns.plainTable(winner) and ns.cleanString(winner.playerGUID) or nil
    local allPassed = info.allPassed == true
    local fields = {
        ["startTime"] = startTime, ["encounterId"] = encounterId, ["lootListKey"] = lootListKey,
        ["encounterName"] = encounterName(encounterId),
        ["itemId"] = itemLink and tonumber(itemLink:match("item:(%d+)")) or nil,
        ["itemLink"] = itemLink, ["ownState"] = ns.cleanNumber(info.playerRollState),
        ["resolved"] = ns.plainTable(winner) or allPassed, ["allPassed"] = allPassed,
        ["isTied"] = info.isTied == true, ["winnerGuid"] = winnerGuid,
        ["duration"] = ns.cleanNumber(info.duration), ["rollers"] = readRollers(info.rollInfos),
    }
    ns.ringUpsertTo(ns.entry(), SECTION, function(e)
        return e.encounterId == encounterId and e.lootListKey == lootListKey and e.startTime == startTime
    end, function(existing)
        if existing then
            fields["ts"], fields["mapId"] = existing.ts, existing.mapId
        else
            local elapsed = math.max(0, (nowMs - startTime) / 1000)
            fields["ts"] = math.floor(time() - elapsed + 0.5)
            fields["mapId"] = ns.currentMapId()
        end
        return fields
    end, ns.LOOT_ROLLS_CAP)
end

ns.on("LOOT_HISTORY_UPDATE_DROP", function(encounterId, lootListKey)
    if not ns.captureOk(SECTION) then return end
    encounterId, lootListKey = ns.cleanNumber(encounterId), ns.cleanNumber(lootListKey)
    if encounterId == nil or lootListKey == nil then return end
    local ok, info = pcall(C_LootHistory.GetSortedInfoForDrop, encounterId, lootListKey)
    if not ok then return end
    writeDrop(encounterId, lootListKey, info, historyNow())
end)

ns.on("LOOT_HISTORY_UPDATE_ENCOUNTER", function(encounterId)
    if not ns.captureOk(SECTION) then return end
    encounterId = ns.cleanNumber(encounterId)
    if encounterId == nil then return end
    local ok, drops = pcall(C_LootHistory.GetSortedDropsForEncounter, encounterId)
    if not ok or not ns.plainTable(drops) then return end
    local nowMs = historyNow()
    for _, info in ipairs(drops) do
        local key = ns.plainTable(info) and ns.cleanNumber(info.lootListKey) or nil
        if key ~= nil then writeDrop(encounterId, key, info, nowMs) end
    end
end)

-- No clear or logout listener: every read above is written at once, so nothing is left unwritten
-- when the history is cleared or the session ends (D2, ruling 4).
