-- CharacterTracker quest turn-in ledger (ADR 0336).
--
-- Where no third-party addon records quest turn-ins (Journalator is absent), CharacterTracker
-- writes its own per-character ["questTurnIns"] section: one dated row per turn-in with the
-- quest, its xp and money, the map, the reward items, and the reputation it moved.
--
-- Measured sequence (Forever 1.60.1.69913, `quest_turn_in`): QUEST_COMPLETE, XP chat,
-- QUEST_TURNED_IN(questID, xp, money), QUEST_LOOT_RECEIVED(questID, link, qty) per item (NOT
-- strictly ordered against QUEST_TURNED_IN), the reputation change about 0.06s AFTER the
-- turn-in, QUEST_REMOVED. Hence a reputation baseline at QUEST_COMPLETE, rewards grouped by
-- questID, and a settle timer before a record is written.
--
-- Section entry: { ts, questId, questName?, xp?, money?, mapId?, rewards = { {itemId?, qty} },
-- rep = { {factionId, change} } | ABSENT }. `rep` ABSENT means unknown (no baseline, or the
-- reputation walk failed); `{}` means a baseline existed and nothing moved. A nil field is
-- omitted, never stored as 0 or "".
--
-- Every handler returns immediately while the global `Journalator` exists, tested at event
-- time (addon load order is not guaranteed). The core's QUEST_TURNED_IN handler (ADR 0281's
-- unnamed-XP suppression) is untouched: this file only adds listeners through `ns.on`.

local _, ns = ...

local QUEST_TURNIN_CAP = 500          -- ring-buffer turn-in rows per character (FIFO)
local QUEST_TURNIN_SETTLE_SEC = 1.0   -- covers the measured ~0.06s reputation lag

local baseline = nil   -- { [factionId] = cur } taken at QUEST_COMPLETE, consumed by a turn-in
local pending = {}     -- open records, keyed by questId
local pendingSeq = 0   -- turn-in order, so a logout commits oldest first
local buffered = {}    -- { [questID] = { reward, ... } } loot seen before its turn-in

local onLedgerEvent = ns.onLedgerEvent   -- the shared Journalator-gated ns.on (CharacterTracker.lua)

-- { [factionId] = cur }, plus the faction ids in walk order; nil when the walk raises or any
-- standing is unreadable or secret, or when the list is empty (a character always has
-- factions, so an empty list means the client has not loaded them: the answer is unknown).
local function standings()
    local ok, factions = pcall(ns.snapshotReputation)
    if not ok or type(factions) ~= "table" then return nil end
    if #factions == 0 then return nil end
    local map, order = {}, {}
    for _, f in ipairs(factions) do
        local id, cur = ns.cleanNumber(f.id), ns.cleanNumber(f.cur)
        if not id or not cur then return nil end
        map[id] = cur
        order[#order + 1] = id
    end
    return map, order
end

local function pendingFor(questID)
    return pending[questID]
end

local function commit(rec)
    if rec.done then return end
    rec.done = true
    if pending[rec.questId] == rec then pending[rec.questId] = nil end

    local rep = nil
    if rec.baseline then
        local after, order = standings()
        if after then
            rep = {}
            for _, id in ipairs(order) do
                local before = rec.baseline[id]
                if before ~= nil and after[id] ~= before then
                    rep[#rep + 1] = { ["factionId"] = id, ["change"] = after[id] - before }
                end
            end
        end
    end

    ns.ringAppend("questTurnIns", {
        ["ts"]        = rec.ts,
        ["questId"]   = rec.questId,
        ["questName"] = rec.questName,
        ["xp"]        = rec.xp,
        ["money"]     = rec.money,
        ["mapId"]     = rec.mapId,
        ["rewards"]   = rec.rewards,
        ["rep"]       = rep,
    }, QUEST_TURNIN_CAP)
end

local function addReward(list, itemLink, quantity)
    if type(itemLink) ~= "string" or ns.isSecret(itemLink) then return end
    list[#list + 1] = {
        ["itemId"] = tonumber(itemLink:match("Hitem:(%d+)")),
        ["qty"]    = ns.positiveQty(quantity),
    }
end

onLedgerEvent("QUEST_COMPLETE", function()
    baseline = standings()   -- replaces any stale baseline; nil when the walk failed
end)

onLedgerEvent("QUEST_TURNED_IN", function(questID, xp, money)
    questID = ns.cleanNumber(questID)
    if not questID or pendingFor(questID) then return end

    local rec = {
        ts        = time(),
        questId   = questID,
        xp        = ns.cleanNumber(xp),
        money     = ns.cleanNumber(money),
        mapId     = ns.currentMapId(),
        questName = ns.questTitle(questID),
        baseline  = baseline,
        rewards   = buffered[questID] or {},
        done      = false,
    }
    baseline = nil
    buffered[questID] = nil
    pendingSeq = pendingSeq + 1
    rec.seq = pendingSeq
    pending[questID] = rec

    if C_Timer and C_Timer.After then
        C_Timer.After(QUEST_TURNIN_SETTLE_SEC, function() ns.guarded(commit, rec) end)
    else
        commit(rec)
    end
end)

onLedgerEvent("QUEST_LOOT_RECEIVED", function(questID, itemLink, quantity)
    questID = ns.cleanNumber(questID)
    if not questID then return end
    local rec = pendingFor(questID)
    if rec then
        addReward(rec.rewards, itemLink, quantity)
    else
        local list = buffered[questID]
        if not list then list = {}; buffered[questID] = list end
        addReward(list, itemLink, quantity)
    end
end)

onLedgerEvent("QUEST_REMOVED", function(questID)
    questID = ns.cleanNumber(questID)
    if questID and not pendingFor(questID) then buffered[questID] = nil end
end)

onLedgerEvent("PLAYER_LOGOUT", function()
    local open = {}
    for _, rec in pairs(pending) do open[#open + 1] = rec end
    table.sort(open, function(a, b) return a.seq < b.seq end)
    for _, rec in ipairs(open) do ns.guarded(commit, rec) end
end)
