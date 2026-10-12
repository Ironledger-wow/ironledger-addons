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
-- ADR 0391 D7: a single-item repair is a row too. While a merchant is open and no RepairAllItems
-- record is pending, the baseline is the first SETTLED durability read after MERCHANT_SHOW whose
-- GetRepairAllCost() answers with canRepair true (a quote read with no merchant open is 0 and is
-- never a baseline). A settled read whose quote fell below the baseline, paired with a
-- PLAYER_MONEY fall within REPAIR_COMMIT_WINDOW_SEC on either side (the measured client sends the
-- money event first, in the same frame), books ONE row: copper = the quote fall, kind = "item",
-- ts = the PLAYER_MONEY time. The baseline re-bases after each booked row; an unpaired fall
-- expires after the window and the baseline re-bases to the current quote. MERCHANT_CLOSED
-- clears the baseline. A pending repair-all record suppresses item booking.
--
-- Section entry: { ts, copper, npcId?, kind? }. ts is the hook's. A nil field is omitted, never stored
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

-- ADR 0391 D7 state, all in memory only
local merchantOpen = false
local baseline = nil     -- the repair quote the next fall is measured against
local lastCost = nil     -- the latest settled quote
local lastBalance = nil  -- the balance as of the last merchant-time reading
local costFall = nil     -- { ts }: the quote fell below the baseline at this settle, unpaired
local moneyFall = nil    -- { ts }: a PLAYER_MONEY fall not yet paired with a quote fall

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

-- The quote with canRepair true (0 is a real quote), else nil.
local function readQuote()
    if not GetRepairAllCost then return nil end
    local ok, cost, can = pcall(GetRepairAllCost)
    cost = ok and ns.cleanNumber(cost) or nil
    if cost == nil or can ~= true then return nil end
    return cost
end

local function readCost()
    local ok, cost = pcall(GetRepairAllCost)
    cost = ok and ns.cleanNumber(cost) or nil
    if cost and cost > 0 then return cost end
    return nil
end

local function resetItemState()
    baseline, lastCost, costFall, moneyFall = nil, nil, nil, nil
end

-- An unpaired fall whose window has passed: forget it and re-base to the current quote.
local function expireFall(now)
    if costFall and now - costFall.ts > REPAIR_COMMIT_WINDOW_SEC then
        costFall = nil
        baseline = lastCost
    end
    if moneyFall and now - moneyFall.ts > REPAIR_COMMIT_WINDOW_SEC then moneyFall = nil end
end

local function bookItemRow(ts)
    ns.ringAppend("repairLedger", { ["ts"] = ts, ["copper"] = baseline - lastCost,
        ["npcId"] = merchantId, ["kind"] = "item" }, REPAIR_LEDGER_CAP)
    baseline, costFall, moneyFall = lastCost, nil, nil
end

onLedgerEvent("MERCHANT_SHOW", function()
    merchantOpen = true
    resetItemState()
    lastBalance = readBalance()
    merchantId = nil
    if not UnitGUID then return end
    local ok, guid = pcall(UnitGUID, "npc")
    if ok then merchantId = creatureId(guid) end
end)

onLedgerEvent("MERCHANT_CLOSED", function()
    merchantId = nil
    merchantOpen = false
    resetItemState()
end)

-- ADR 0391 D7: every settled durability read at an open merchant.
ns.onDurabilitySettled(ns.ledgerGated(function()
    if not merchantOpen then return end
    local cost = readQuote()
    if cost == nil then return end
    local now = time()
    expireFall(now)
    lastCost = cost
    if baseline == nil or pending then
        baseline = cost   -- the first settled read is the baseline; a repair-all accounts for its fall
        costFall = nil
        return
    end
    if cost > baseline then baseline = cost; costFall = nil; return end
    if cost == baseline then return end
    if moneyFall and math.abs(now - moneyFall.ts) <= REPAIR_COMMIT_WINDOW_SEC then
        bookItemRow(moneyFall.ts)
    elseif not costFall then
        costFall = { ts = now }
    end
end))

onLedgerHook("RepairAllItems", function()
    pending = nil   -- a later hook replaces an earlier one, even a refused one
    local cost = readCost()
    local balance = readBalance()
    if not cost or not balance then return end
    pending = { ts = time(), cost = cost, balance = balance, npcId = merchantId }
end)

onLedgerEvent("PLAYER_MONEY", function()
    if not pending then
        -- ADR 0391 D7: a balance fall at an open merchant, to be paired with a quote fall
        if merchantOpen then
            local now = time()
            expireFall(now)
            local balance = readBalance()
            if balance and lastBalance and balance < lastBalance then
                moneyFall = { ts = now }
                if costFall and lastCost and baseline and lastCost < baseline
                    and math.abs(now - costFall.ts) <= REPAIR_COMMIT_WINDOW_SEC then
                    bookItemRow(now)
                end
            end
            if balance then lastBalance = balance end
        end
        return
    end
    local balance = readBalance()
    if merchantOpen and balance then lastBalance = balance end
    if not balance or balance >= pending.balance then return end
    local p = pending
    pending = nil
    if time() - p.ts <= REPAIR_COMMIT_WINDOW_SEC then
        ns.ringAppend("repairLedger", { ["ts"] = p.ts, ["copper"] = p.cost, ["npcId"] = p.npcId,
            ["kind"] = "all" }, REPAIR_LEDGER_CAP)
    end
end)

onLedgerEvent("PLAYER_LOGOUT", function() pending = nil end)
