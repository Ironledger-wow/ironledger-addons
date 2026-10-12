-- CharacterTracker item durability (ADR 0391).
--
-- Two per-character sections:
--
--   ["durability"]    latest-wins: { ts, repairDisabled?, worn = { [invSlot] = { item, cur, max,
--                     cost? } }, carried? = { { bag, slot, item, cur, max, cost? } }, alerts? =
--                     { [alertIndex] = 1|2 } }
--   ["durabilityLog"] append-only ring of { ts, worn = { [invSlot] = { item, cur, max } } }, one row
--                     per settled read whose worn vector differs from the last logged row.
--
-- Read on a DEBOUNCED settle after UPDATE_INVENTORY_DURABILITY, UPDATE_INVENTORY_ALERTS,
-- PLAYER_EQUIPMENT_CHANGED and BAG_UPDATE_DELAYED, so a burst is one read. There is no login or
-- logout read: at login every slot answers nil until the client loads durability, and the first
-- UPDATE_INVENTORY_DURABILITY afterwards is the login read. A read in which no worn slot answers
-- is not a reading: it writes and replaces nothing. A secret or non-number value is absent, never
-- 0; a real cur of 0 (a broken item) is a reading. Carried bag items are read (the bank never is)
-- but do not wear into the log. `cost` is the item's own tooltip `repairCost` (D6); a real 0 is
-- kept, an unreadable one is omitted.
--
-- Three consumers ride the settled read:
--   * the death record (D5): `durBefore`/`durMax` are ONE live read taken when the death opens;
--     `durAfter` is the first settled read after the death closes (the close ARMS a settle, it
--     never reads); a new death opening cancels the previous death's pending `durAfter`.
--   * the repair ledger (D7): ns.onDurabilitySettled(fn) is called after every settled read.

local _, ns = ...

local DURABILITY_DEBOUNCE_SEC = 0.5
ns.DURABILITY_LOG_CAP = 1000       -- ring rows per character (FIFO), as the other sampled series
local FIRST_EQUIP_SLOT = 1
local LAST_EQUIP_SLOT = 19
local NUM_ALERT_SLOTS = 11         -- DurabilityFrame.lua's INVENTORY_ALERT_STATUS_SLOTS

local function cleanInt(v)
    local n = ns.cleanNumber(v)
    return n
end

local function wornItemId(slot)
    if GetInventoryItemID then
        local ok, v = pcall(GetInventoryItemID, "player", slot)
        local id = ok and cleanInt(v) or nil
        if id then return id end
    end
    if GetInventoryItemLink then
        local ok, link = pcall(GetInventoryItemLink, "player", slot)
        if ok and type(link) == "string" and not ns.isSecret(link) then
            return tonumber(link:match("item:(%d+)"))
        end
    end
    return nil
end

-- The item's own repairCost from the tooltip data, or nil (absent field, secret, missing reader).
local function repairCost(reader, ...)
    if not ns.captureOk("durability.cost") then return nil end
    local ok, tip = pcall(reader, ...)
    if not ok or ns.isSecret(tip) or type(tip) ~= "table" then return nil end
    return cleanInt(tip.repairCost)
end

-- (cur, max) as clean numbers with max > 0 and cur >= 0, else nil.
local function readable(cur, mx)
    cur, mx = cleanInt(cur), cleanInt(mx)
    if cur == nil or mx == nil or mx <= 0 or cur < 0 then return nil end
    return cur, mx
end

-- Every worn slot with durability: { [slot] = { item, cur, max, cost? } }, plus the sums.
local function readWorn(withCost)
    local worn, sumCur, sumMax, n = {}, 0, 0, 0
    for slot = FIRST_EQUIP_SLOT, LAST_EQUIP_SLOT do
        local okRead, cur, mx = pcall(GetInventoryItemDurability, slot)
        if okRead then
            cur, mx = readable(cur, mx)
            if cur then
                local item = wornItemId(slot)
                if item then
                    local e = { ["item"] = item, ["cur"] = cur, ["max"] = mx }
                    if withCost then
                        e["cost"] = repairCost(C_TooltipInfo.GetInventoryItem, "player", slot)
                    end
                    worn[slot] = e
                    sumCur, sumMax, n = sumCur + cur, sumMax + mx, n + 1
                end
            end
        end
    end
    return worn, sumCur, sumMax, n
end

-- Every carried item with durability: a list of { bag, slot, item, cur, max, cost? }.
local function readCarried()
    local carried = {}
    for _, bag in ipairs(ns.carriedContainers()) do
        local okSize, size = pcall(C_Container.GetContainerNumSlots, bag)
        size = okSize and cleanInt(size) or nil
        for slot = 1, size or 0 do
            local okInfo, info = pcall(C_Container.GetContainerItemInfo, bag, slot)
            local item = okInfo and type(info) == "table" and not ns.isSecret(info) and cleanInt(info.itemID) or nil
            if item then
                local okRead, cur, mx = pcall(C_Container.GetContainerItemDurability, bag, slot)
                if okRead then
                    cur, mx = readable(cur, mx)
                    if cur then
                        carried[#carried + 1] = {
                            ["bag"] = bag, ["slot"] = slot, ["item"] = item, ["cur"] = cur,
                            ["max"] = mx, ["cost"] = repairCost(C_TooltipInfo.GetBagItem, bag, slot),
                        }
                    end
                end
            end
        end
    end
    return carried
end

-- { [alertIndex] = status } for the non-zero statuses, or nil when the reader is unavailable.
local function readAlerts()
    if type(GetInventoryAlertStatus) ~= "function" then return nil end
    local alerts = {}
    for index = 1, NUM_ALERT_SLOTS do
        local ok, v = pcall(GetInventoryAlertStatus, index)
        v = ok and cleanInt(v) or nil
        if v and v ~= 0 then alerts[index] = v end
    end
    return alerts
end

-- The game rule that switches repairs off: true / false, or nil when the client cannot say.
local function readRepairDisabled()
    if type(C_GameRules) ~= "table" or type(C_GameRules.IsGameRuleActive) ~= "function" then return nil end
    if not (Enum and Enum.GameRule and Enum.GameRule.RepairArmorDisabled) then return nil end
    local ok, v = pcall(C_GameRules.IsGameRuleActive, Enum.GameRule.RepairArmorDisabled)
    if not ok or ns.isSecret(v) or type(v) ~= "boolean" then return nil end
    return v
end

-- The log row's vector: item, cur and max per slot (no cost).
local function vectorOf(worn)
    local v = {}
    for slot, e in pairs(worn) do
        v[slot] = { ["item"] = e.item, ["cur"] = e.cur, ["max"] = e.max }
    end
    return v
end

local function sameVector(a, b)
    for slot, e in pairs(a) do
        local o = b[slot]
        if not o or o.item ~= e.item or o.cur ~= e.cur or o.max ~= e.max then return false end
    end
    for slot in pairs(b) do
        if not a[slot] then return false end
    end
    return true
end

local settleListeners = {}
ns.onDurabilitySettled = function(fn) settleListeners[#settleListeners + 1] = fn end

local awaitingAfter = nil   -- the closed death row still waiting for its durAfter

local function settle()
    if not ns.captureOk("durability") then return end
    local worn, sumCur, _, n = readWorn(true)
    if n > 0 then
        local c = ns.entry()
        local section = {
            ["ts"] = time(),
            ["repairDisabled"] = readRepairDisabled(),
            ["worn"] = worn,
            ["alerts"] = readAlerts(),
        }
        local carried = readCarried()
        if #carried > 0 then section["carried"] = carried end
        c["durability"] = section

        local vector = vectorOf(worn)
        local log = c["durabilityLog"]
        local last = type(log) == "table" and log[#log] or nil
        if not (last and type(last["worn"]) == "table" and sameVector(vector, last["worn"])) then
            ns.ringAppend("durabilityLog", { ["ts"] = section["ts"], ["worn"] = vector },
                ns.DURABILITY_LOG_CAP)
        end

        if awaitingAfter then
            awaitingAfter["durAfter"] = sumCur
            awaitingAfter = nil
        end
    end
    for _, fn in ipairs(settleListeners) do ns.guarded(fn, n > 0) end
end

local pending = false
local function arm()
    if not (C_Timer and C_Timer.After) then settle(); return end
    if pending then return end
    pending = true
    C_Timer.After(DURABILITY_DEBOUNCE_SEC, function()
        pending = false
        ns.guarded(settle)
    end)
end

-- D5: ONE live read when a death opens; also cancels the previous death's pending durAfter (R3).
-- Returns durBefore, durMax (both nil when no worn slot answers).
ns.durabilityOnDeathOpen = function()
    awaitingAfter = nil
    if not ns.captureOk("durability") then return nil, nil end
    local _, sumCur, sumMax, n = readWorn(false)
    if n == 0 then return nil, nil end
    return sumCur, sumMax
end

-- D5/R1: a death closed alive again; its durAfter is the first settled read from now. The close
-- arms the settle and never reads.
ns.durabilityAfterClose = function(row)
    if not ns.captureOk("durability") then return end
    awaitingAfter = row
    arm()
end

ns.on("UPDATE_INVENTORY_DURABILITY", arm)
ns.on("UPDATE_INVENTORY_ALERTS", arm)
ns.on("PLAYER_EQUIPMENT_CHANGED", arm)
ns.on("BAG_UPDATE_DELAYED", arm)
