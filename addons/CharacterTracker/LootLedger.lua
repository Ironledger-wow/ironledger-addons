-- CharacterTracker loot ledger (ADR 0336).
--
-- Where no third-party addon records loot (Journalator is absent), CharacterTracker writes its
-- own per-character ["lootLedger"] section: one dated row per loot SOURCE per loot window with
-- the items and coin actually taken from it.
--
-- Measured sequence (Forever 1.60.1.69913, `loot`): LOOT_READY twice, LOOT_OPENED,
-- LOOT_SLOT_CLEARED per slot taken, LOOT_CLOSED twice. Once a slot is cleared its accessors
-- answer nothing, so every slot is snapshotted at LOOT_OPENED and a CLEARED event only marks it
-- taken. GetLootSourceInfo answers FLATTENED (guid, quantity) pairs; the target is never the
-- source. LootSlot is neither hooked nor needed.
--
-- Window: LOOT_OPENED .. the FIRST LOOT_CLOSED (a second CLOSED and LOOT_READY are ignored). A
-- new LOOT_OPENED while a window is open, and PLAYER_LOGOUT, commit the open window first.
--
-- Section entry: { ts, sourceType? ("npc"|"world"|"item"), npcId?, objectId?, mapId?, money?,
-- items = { {itemId?, qty}, ... } }. A source the GUID does not identify leaves sourceType and
-- the ids ABSENT (one such row per window); `money` is present only when a taken coin amount
-- was readable; a nil field is omitted, never stored as 0 or "". No source NAME is stored.
--
-- Every handler returns immediately while the global `Journalator` exists (ns.onLedgerEvent).
-- Listeners go through `ns.on` only, so the existing ["loot"] and loot-coordinate facets are
-- untouched.

local _, ns = ...

local LOOT_LEDGER_CAP = 2000   -- ring-buffer rows per character (FIFO)
local SLOT_ITEM, SLOT_MONEY = 1, 2

local onLedgerEvent = ns.onLedgerEvent   -- the shared Journalator-gated ns.on (CharacterTracker.lua)

local win = nil   -- the open window: { ts, mapId, slots = { [i] = slot }, n, taken = { [i] = true } }

local function pack(...)
    return select("#", ...), { ... }
end

-- guid -> key, sourceType, id. A key of nil means the source is unidentified.
local function classify(guid)
    if type(guid) ~= "string" or ns.isSecret(guid) then return nil end
    local kind = guid:match("^(%a+)%-")
    if kind == "Item" then return "item", "item", nil end
    local sourceType, field
    if kind == "Creature" then sourceType, field = "npc", "npcId"
    elseif kind == "GameObject" then sourceType, field = "world", "objectId"
    else return nil end
    local parts = {}
    for part in guid:gmatch("[^%-]+") do parts[#parts + 1] = part end
    local id = #parts >= 7 and tonumber(parts[6]) or nil
    if not id then return nil end
    return sourceType .. ":" .. id, sourceType, id, field
end

-- The (guid, qty) pairs of one slot, as { {key, sourceType, id, field, qty}, ... }. An absent or
-- raising accessor, or nothing answered, gives no pairs.
local function readSources(i)
    local n, t = pack(pcall(GetLootSourceInfo, i))
    local pairsOut = {}
    if not t[1] then return pairsOut end
    for j = 2, n, 2 do
        local key, sourceType, id, field = classify(t[j])
        pairsOut[#pairsOut + 1] = {
            key = key, sourceType = sourceType, id = id, field = field,
            qty = ns.cleanNumber(t[j + 1]),
        }
    end
    return pairsOut
end

-- Snapshot slot `i`; returns nil for a slot that is neither an item nor coin. Errors from the
-- type/info/link accessors propagate (the caller fails the whole window).
local function readSlot(i)
    local slotType = ns.cleanNumber(GetLootSlotType(i))
    if slotType == SLOT_MONEY then
        return { kind = "coin", pairs = readSources(i) }
    elseif slotType == SLOT_ITEM then
        local _, _, quantity = GetLootSlotInfo(i)
        local link = nil
        if GetLootSlotLink then link = GetLootSlotLink(i) end
        return { kind = "item", qty = ns.positiveQty(quantity), link = link, pairs = readSources(i) }
    end
    return nil
end

local function openWindow()
    local ts, mapId = time(), ns.currentMapId()
    local count = ns.cleanNumber(GetNumLootItems())
    local w = { ts = ts, mapId = mapId, slots = {}, taken = {} }
    for i = 1, count or 0 do
        w.slots[i] = readSlot(i) or false
    end
    return w
end

-- The aggregate for a pair's source, created on first contribution (first-appearance order).
local function sourceFor(order, bySource, pair)
    local key = pair.key or "none"
    local src = bySource[key]
    if not src then
        src = { sourceType = pair.sourceType, id = pair.id, field = pair.field, items = {} }
        bySource[key] = src
        order[#order + 1] = src
    end
    return src
end

-- Add a taken item slot to each of its sources. A slot with no readable source pairs still
-- counts once, against the unidentified source; a slot shared by several sources splits by the
-- per-source quantity.
local function addItem(order, bySource, slot)
    if type(slot.link) ~= "string" or ns.isSecret(slot.link) then return end
    local itemId = tonumber(slot.link:match("Hitem:(%d+)"))
    local pairsList = slot.pairs
    if #pairsList == 0 then pairsList = { {} } end
    for _, pair in ipairs(pairsList) do
        local qty = slot.qty
        if #slot.pairs > 1 then qty = ns.positiveQty(pair.qty) end
        local src = sourceFor(order, bySource, pair)
        src.items[#src.items + 1] = { ["itemId"] = itemId, ["qty"] = qty }
    end
end

-- Add a taken coin slot's per-source amounts to their sources' money.
local function addCoin(order, bySource, slot)
    for _, pair in ipairs(slot.pairs) do
        if pair.qty and pair.qty > 0 then
            local src = sourceFor(order, bySource, pair)
            src.money = (src.money or 0) + pair.qty
        end
    end
end

-- Write one ring row per source that had a taken item or coin, in first-appearance order.
local function commit(w)
    local order, bySource = {}, {}
    for i = 1, #w.slots do
        local slot = w.slots[i]
        if slot and w.taken[i] then
            if slot.kind == "item" then
                addItem(order, bySource, slot)
            else
                addCoin(order, bySource, slot)
            end
        end
    end
    for _, src in ipairs(order) do
        if #src.items > 0 or src.money then
            local row = {
                ["ts"]         = w.ts,
                ["sourceType"] = src.sourceType,
                ["mapId"]      = w.mapId,
                ["money"]      = src.money,
                ["items"]      = src.items,
            }
            if src.field then row[src.field] = src.id end
            ns.ringAppend("lootLedger", row, LOOT_LEDGER_CAP)
        end
    end
end

-- Commit and clear the open window, if any. Safe to call when none is open.
local function closeWindow()
    local w = win
    win = nil
    if w then commit(w) end
end

onLedgerEvent("LOOT_OPENED", function()
    closeWindow()   -- a lost LOOT_CLOSED never loses or merges the earlier window
    local ok, w = pcall(openWindow)
    win = ok and w or nil
end)

onLedgerEvent("LOOT_SLOT_CLEARED", function(slot)
    slot = ns.cleanNumber(slot)
    if win and slot and win.slots[slot] then win.taken[slot] = true end
end)

onLedgerEvent("LOOT_CLOSED", closeWindow)

onLedgerEvent("PLAYER_LOGOUT", closeWindow)
