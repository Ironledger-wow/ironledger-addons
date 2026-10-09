-- CharacterTracker trainer ledger (ADR 0336).
--
-- Where no third-party addon records trainer purchases (Journalator is absent), CharacterTracker
-- writes its own per-character ["trainerLedger"] section: one dated row per service learned.
--
-- Measured sequence (Forever, `trainer_spend`): TRAINER_SHOW, TRAINER_UPDATE, BuyTrainerService(i),
-- CHAT_MSG_SYSTEM, TRAINER_UPDATE x2, PLAYER_MONEY (the charge, a moment after the call),
-- TRAINER_CLOSED. The service is still at index i in a BuyTrainerService post-hook, so the name,
-- cost, skill line, trainer GUID and balance are all read there. The list re-indexes after a
-- purchase, so identity is the name read at the hook, never the index.
--
-- A free service (cost 0) commits at once. A paid one is QUEUED (never replaced: two buys can
-- land inside the money lag). A PLAYER_MONEY with a readable balance first drops queued purchases
-- older than TRAINER_WINDOW_SEC, then measures the fall from the OLDEST remaining entry's hook
-- balance and commits queued entries oldest first while their cumulative hook cost fits inside
-- that fall (copper is each entry's own hook cost, never the money delta). A rise or a smaller
-- fall commits nothing and keeps the queue. PLAYER_LOGOUT discards it; TRAINER_SHOW and
-- TRAINER_CLOSED never touch it.
--
-- Section entry: { ts, service, profession?, copper, npcId? }. ts is the hook's. A nil field is
-- omitted, never stored as 0 or "". An unreadable service name or cost, or (for a paid service)
-- an unreadable balance, records no purchase.
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent /
-- ns.onLedgerHook). The older ADR 0113 spell-learn hook in CharacterTracker.lua is separate.

local _, ns = ...

local TRAINER_LEDGER_CAP = 500   -- ring-buffer rows per character (FIFO)
local TRAINER_WINDOW_SEC = 10    -- a charge is attributed to a hook only this soon after it

local onLedgerEvent = ns.onLedgerEvent
local onLedgerHook = ns.onLedgerHook

local queue = {}   -- oldest first: { ts, service, profession, cost, npcId, balance }

-- A non-empty, non-secret string, else nil.
local function cleanString(v)
    if type(v) ~= "string" or v == "" or ns.isSecret(v) then return nil end
    return v
end

-- A Creature GUID's npc id (the 6th dash-separated part of a 7-part GUID), else nil.
local function creatureId(guid)
    if type(guid) ~= "string" or guid == "" or ns.isSecret(guid) then return nil end
    if not guid:match("^Creature%-") then return nil end
    local parts = {}
    for part in guid:gmatch("[^%-]+") do parts[#parts + 1] = part end
    local id = #parts >= 7 and tonumber(parts[6]) or nil
    if not id or id <= 0 or id ~= math.floor(id) then return nil end
    return id
end

local function readBalance()
    if not GetMoney then return nil end
    local ok, v = pcall(GetMoney)
    return ok and ns.cleanNumber(v) or nil
end

local function commit(p)
    ns.ringAppend("trainerLedger", {
        ["ts"] = p.ts, ["service"] = p.service, ["profession"] = p.profession,
        ["copper"] = p.cost, ["npcId"] = p.npcId,
    }, TRAINER_LEDGER_CAP)
end

onLedgerHook("BuyTrainerService", function(index)
    local okName, name = pcall(GetTrainerServiceInfo, index)
    local service = okName and cleanString(name) or nil
    if not service then return end
    local okCost, rawCost = pcall(GetTrainerServiceCost, index)
    local cost = okCost and ns.cleanNumber(rawCost) or nil
    if not cost or cost < 0 then return end

    local profession = nil
    if GetTrainerServiceSkillLine then
        local ok, line = pcall(GetTrainerServiceSkillLine, index)
        if ok then profession = cleanString(line) end
    end
    local npcId = nil
    if UnitGUID then
        local ok, guid = pcall(UnitGUID, "npc")
        if ok then npcId = creatureId(guid) end
    end

    local p = { ts = time(), service = service, profession = profession, cost = cost,
                npcId = npcId }
    if cost == 0 then
        commit(p)
        return
    end
    local balance = readBalance()
    if not balance then return end
    p.balance = balance
    queue[#queue + 1] = p
end)

onLedgerEvent("PLAYER_MONEY", function()
    if #queue == 0 then return end
    local balance = readBalance()
    if not balance then return end
    local now = time()
    local kept = {}
    for _, p in ipairs(queue) do
        if now - p.ts <= TRAINER_WINDOW_SEC then kept[#kept + 1] = p end
    end
    queue = kept
    if #queue == 0 then return end
    local fall = queue[1].balance - balance
    local spent = 0
    while queue[1] and spent + queue[1].cost <= fall do
        local p = table.remove(queue, 1)
        spent = spent + p.cost
        commit(p)
    end
end)

onLedgerEvent("PLAYER_LOGOUT", function() queue = {} end)
