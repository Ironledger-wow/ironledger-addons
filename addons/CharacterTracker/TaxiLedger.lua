-- CharacterTracker taxi ledger (ADR 0336).
--
-- Where no third-party addon records flights (Journalator is absent), CharacterTracker writes
-- its own per-character ["taxiLedger"] section: one dated row per flight actually taken.
--
-- Measured sequence (Forever, `taxi`): TAXIMAP_OPENED, TakeTaxiNode(slot), TAXIMAP_CLOSED x2,
-- PLAYER_CONTROL_LOST (the takeoff), PLAYER_MONEY, PLAYER_CONTROL_GAINED. The map closes right
-- after the call, so everything is read in a TakeTaxiNode post-hook (destination, origin = the
-- CURRENT slot, fare, node ids, map, zone) into ONE pending record. A later hook replaces it;
-- TAXIMAP_OPENED and PLAYER_LOGOUT discard it; only a PLAYER_CONTROL_LOST within
-- TAXI_TAKEOFF_WINDOW_SEC of the hook commits it (TAXIMAP_CLOSED never does, and a stun with
-- no pending flight writes nothing).
--
-- Section entry: { ts, origin?, target, copper?, originNodeId?, targetNodeId?, mapId?, zone? }.
-- A nil field is omitted, never stored as 0 or "". A readable fare of 0 is a real 0; an
-- unreadable one leaves `copper` absent. An unreadable destination name writes nothing. Node
-- ids come from C_TaxiMap.GetAllTaxiNodes(mapId), matched to a slot by the entry's `slotIndex`.
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent /
-- ns.onLedgerHook).

local _, ns = ...

local TAXI_LEDGER_CAP = 500        -- ring-buffer rows per character (FIFO)
local TAXI_TAKEOFF_WINDOW_SEC = 10 -- a hook is committed only by a control loss this soon after

local onLedgerEvent = ns.onLedgerEvent
local onLedgerHook = ns.onLedgerHook

local pending = nil   -- { ts, row }

-- A non-empty, non-secret string, else nil.
local function cleanString(v)
    if type(v) ~= "string" or v == "" or ns.isSecret(v) then return nil end
    return v
end

local function nodeName(i)
    local ok, name = pcall(TaxiNodeName, i)
    if not ok then return nil end
    return cleanString(name)
end

-- The slot whose type is CURRENT, or nil.
local function currentSlot()
    if not (NumTaxiNodes and TaxiNodeGetType) then return nil end
    local okN, n = pcall(NumTaxiNodes)
    n = okN and ns.cleanNumber(n) or nil
    if not n then return nil end
    for i = 1, n do
        local ok, kind = pcall(TaxiNodeGetType, i)
        if ok and kind == "CURRENT" then return i end
    end
    return nil
end

-- {[slotIndex] = nodeID} for the map, or {} when the list is unavailable.
local function nodeIdsBySlot(mapId)
    local ids = {}
    if not mapId or not (C_TaxiMap and C_TaxiMap.GetAllTaxiNodes) then return ids end
    local ok, list = pcall(C_TaxiMap.GetAllTaxiNodes, mapId)
    if not ok or type(list) ~= "table" or ns.isSecret(list) then return ids end
    for _, e in ipairs(list) do
        if type(e) == "table" and not ns.isSecret(e) then
            local slot, id = ns.cleanNumber(e.slotIndex), ns.cleanNumber(e.nodeID)
            if slot and id and ids[slot] == nil then ids[slot] = id end
        end
    end
    return ids
end

local function readFlight(slot)
    slot = ns.cleanNumber(slot)
    if not slot or slot < 1 or slot ~= math.floor(slot) then return nil end
    local target = nodeName(slot)
    if not target then return nil end
    local copper
    local okCost, cost = pcall(TaxiNodeCost, slot)
    cost = okCost and ns.cleanNumber(cost) or nil
    if cost and cost >= 0 then copper = cost end
    local fromSlot = currentSlot()
    local origin = fromSlot and nodeName(fromSlot) or nil
    local mapId = ns.currentMapId()
    local ids = nodeIdsBySlot(mapId)
    local okZone, zone = pcall(GetRealZoneText)
    return {
        ["ts"]           = time(),
        ["origin"]       = origin,
        ["target"]       = target,
        ["copper"]       = copper,
        ["originNodeId"] = fromSlot and ids[fromSlot] or nil,
        ["targetNodeId"] = ids[slot],
        ["mapId"]        = mapId,
        ["zone"]         = okZone and cleanString(zone) or nil,
    }
end

onLedgerHook("TakeTaxiNode", function(slot)
    pending = nil   -- a later hook replaces an earlier one, even a refused one
    local row = readFlight(slot)
    if row then pending = row end
end)

onLedgerEvent("PLAYER_CONTROL_LOST", function()
    local row = pending
    pending = nil
    if row and time() - row.ts <= TAXI_TAKEOFF_WINDOW_SEC then
        ns.ringAppend("taxiLedger", row, TAXI_LEDGER_CAP)
    end
end)

onLedgerEvent("TAXIMAP_OPENED", function() pending = nil end)

onLedgerEvent("PLAYER_LOGOUT", function() pending = nil end)
