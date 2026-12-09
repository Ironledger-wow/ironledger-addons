-- Ironledger_Capture trainer catalog (ADR 0578).
--
-- A profession trainer states each recipe's fee and the skill it is taught at, but only while its
-- window is open. This file records them into the account-wide ROOT section ["trainerRecipes"],
-- keyed by spell id, whenever a profession trainer's list is read (any character, any trainer).
-- It is reference data, not a ledger: it runs whether or not Journalator is loaded (R1).
--
-- Client calls (Forever beta build 1.60.1.70338, Blizzard_TrainerUI.lua): GetNumTrainerServices()
-- (:473), GetTrainerServiceInfo(i) -> name, type, texture, level, subtext, category (:634),
-- GetTrainerServiceCost(i) (:708), GetTrainerServiceSkillReq(i) -> skill name, rank, met (:653),
-- IsTradeskillTrainer() (:882). None names the recipe's spell id: it is read from
-- C_TooltipInfo.GetTrainerService(i) (TooltipDataHandler.lua:583), whose data is a spell
-- (`type` == Enum.TooltipDataType.Spell, TooltipUtil.lua:25-29) carrying the spell id as `id`.
--
-- Read on TRAINER_SHOW and every TRAINER_UPDATE while IsTradeskillTrainer() answers true. The
-- addon never changes the list's filters: it reads what the window lists. A service whose spell
-- id or cost is unreadable is skipped (the others in the list are still read). A read replaces
-- the spell's WHOLE entry (the most recent read wins, R5); nothing is ever removed.
--
-- Section entry: { cost, skill?, level?, npcId?, ts, by }. `by` is the reading character's
-- "<realm>.<name>" key. cost is a non-negative integer (0 is a free recipe); a nil, zero or
-- otherwise unreadable skill, level or npc id is omitted, never stored as 0 (R3).

local _, ns = ...

-- A clean (non-secret) integer-valued number, else nil.
local function wholeNumber(v)
    local n = ns.cleanNumber(v)
    if not n or n ~= math.floor(n) then return nil end
    return n
end

local function positive(v)
    local n = wholeNumber(v)
    if n and n > 0 then return n end
    return nil
end

-- The trainer's npc id from the Creature GUID of "npc", else nil.
local function trainerNpcId()
    if type(UnitGUID) ~= "function" then return nil end
    local ok, guid = pcall(UnitGUID, "npc")
    if not ok then return nil end
    local kind, id = ns.parseGuid(guid)
    if kind ~= "Creature" then return nil end
    return positive(id)
end

-- The spell id a service teaches, from its tooltip data, else nil.
local function serviceSpellId(index)
    if type(C_TooltipInfo) ~= "table" or type(C_TooltipInfo.GetTrainerService) ~= "function" then
        return nil
    end
    local ok, data = pcall(C_TooltipInfo.GetTrainerService, index)
    if not ok or not ns.plainTable(data) then return nil end
    local spellType = type(Enum) == "table" and type(Enum.TooltipDataType) == "table"
        and Enum.TooltipDataType.Spell or nil
    local okType, dataType = pcall(function() return data.type end)
    if not okType or spellType == nil or ns.cleanNumber(dataType) ~= spellType then return nil end
    local okId, id = pcall(function() return data.id end)
    return okId and positive(id) or nil
end

-- One service's entry (without ts/by), else nil when it is a header or unreadable.
local function readService(index, npcId)
    local okInfo, _, kind, _, level = pcall(function()
        local name, k, tex, lvl = GetTrainerServiceInfo(index)
        return name, k, tex, lvl
    end)
    if not okInfo then return nil end
    if ns.cleanString(kind) == "header" then return nil end

    local spellId = serviceSpellId(index)
    if not spellId then return nil end
    local okCost, rawCost = pcall(GetTrainerServiceCost, index)
    local cost = okCost and wholeNumber(rawCost) or nil
    if not cost or cost < 0 then return nil end

    local skill = nil
    if type(GetTrainerServiceSkillReq) == "function" then
        local ok, _, rank = pcall(GetTrainerServiceSkillReq, index)
        if ok then skill = positive(rank) end
    end
    return spellId, { ["cost"] = cost, ["skill"] = skill, ["level"] = positive(level),
                      ["npcId"] = npcId }
end

local function read()
    if type(IsTradeskillTrainer) ~= "function" or type(GetNumTrainerServices) ~= "function"
        or type(GetTrainerServiceInfo) ~= "function" or type(GetTrainerServiceCost) ~= "function" then
        return
    end
    local okTrainer, isTrainer = pcall(IsTradeskillTrainer)
    if not okTrainer or isTrainer ~= true then return end
    local okNum, rawNum = pcall(GetNumTrainerServices)
    local num = okNum and wholeNumber(rawNum) or nil
    if not num or num < 1 then return end

    local okKey, by = pcall(ns.characterKey)
    if not okKey or type(by) ~= "string" then return end
    local npcId = trainerNpcId()
    local now = time()

    for i = 1, num do
        local spellId, e = readService(i, npcId)
        if spellId then
            e["ts"], e["by"] = now, by
            if type(Ironledger_CaptureDB) ~= "table" then
                Ironledger_CaptureDB = { ["chars"] = {} }   -- the shape entry() starts from
            end
            local section = Ironledger_CaptureDB["trainerRecipes"]
            if type(section) ~= "table" then
                section = {}
                Ironledger_CaptureDB["trainerRecipes"] = section
            end
            section[spellId] = e
        end
    end
end

ns.on("TRAINER_SHOW", read)
ns.on("TRAINER_UPDATE", read)
