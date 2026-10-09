-- CharacterTracker repair ledger (ADR 0336).
--
-- Where no third-party addon records vendor repairs (Journalator is absent), CharacterTracker
-- writes its own per-character ["repairLedger"] section: one dated row per repair-all.
--
-- Measured sequence (Forever, `repair`): MERCHANT_SHOW, RepairAllItems(), UPDATE_INVENTORY_
-- DURABILITY x5, PLAYER_MONEY (the charge, a moment after the call), MERCHANT_CLOSED x2.
-- GetRepairAllCost() still answers in the post-hook, so the cost and the balance are read in a
-- RepairAllItems post-hook into ONE pending record. A later hook replaces it; PLAYER_LOGOUT
-- discards it; MERCHANT_CLOSED never touches it (it only forgets the remembered merchant).
-- A PLAYER_MONEY that finds the balance LOWER than the hook's balance, within
-- REPAIR_COMMIT_WINDOW_SEC of the hook, commits the hook's cost (never the money delta); a fall
-- after the window clears the pending record and writes nothing.
--
-- The merchant is the npc id of the Creature GUID seen at MERCHANT_SHOW (UnitGUID("npc") is not
-- reliable at the hook); MERCHANT_CLOSED forgets it.
--
-- Section entry: { ts, copper, npcId? }. ts is the hook's. A nil field is omitted, never stored
-- as 0 or "". A cost that is unreadable, secret or not positive, or an unreadable balance,
-- arms nothing.
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent /
-- ns.onLedgerHook).

local _, ns = ...

local REPAIR_LEDGER_CAP = 500        -- ring-buffer rows per character (FIFO)
local REPAIR_COMMIT_WINDOW_SEC = 10  -- a charge is attributed to a hook only this soon after it

local onLedgerEvent = ns.onLedgerEvent
local onLedgerHook = ns.onLedgerHook

local pending = nil      -- { ts, cost, balance, npcId }
local merchantId = nil   -- npc id remembered from MERCHANT_SHOW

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

local function readCost()
    local ok, cost = pcall(GetRepairAllCost)
    cost = ok and ns.cleanNumber(cost) or nil
    if cost and cost > 0 then return cost end
    return nil
end

onLedgerEvent("MERCHANT_SHOW", function()
    merchantId = nil
    if not UnitGUID then return end
    local ok, guid = pcall(UnitGUID, "npc")
    if ok then merchantId = creatureId(guid) end
end)

onLedgerEvent("MERCHANT_CLOSED", function() merchantId = nil end)

onLedgerHook("RepairAllItems", function()
    pending = nil   -- a later hook replaces an earlier one, even a refused one
    local cost = readCost()
    local balance = readBalance()
    if not cost or not balance then return end
    pending = { ts = time(), cost = cost, balance = balance, npcId = merchantId }
end)

onLedgerEvent("PLAYER_MONEY", function()
    if not pending then return end
    local balance = readBalance()
    if not balance or balance >= pending.balance then return end
    local p = pending
    pending = nil
    if time() - p.ts <= REPAIR_COMMIT_WINDOW_SEC then
        ns.ringAppend("repairLedger", { ["ts"] = p.ts, ["copper"] = p.cost, ["npcId"] = p.npcId },
            REPAIR_LEDGER_CAP)
    end
end)

onLedgerEvent("PLAYER_LOGOUT", function() pending = nil end)
