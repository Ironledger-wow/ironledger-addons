-- CharacterTracker disenchant ledger (ADR 0487).
--
-- Each disenchant is recorded when it happens: a per-character append-only ["disenchants"]
-- section, one entry per disenchant, holding the time, the disenchanted item (link and id) and
-- every item the loot window offered (item id and quantity).
--
-- A disenchant is a LOOT_OPENED whose first slot's loot source is an item GUID ("Item-...",
-- GetLootSourceInfo(1)) while the player's last successful cast (UNIT_SPELLCAST_SUCCEEDED,
-- unit "player") was Disenchant (spell 13262). `isFromItem` is not used: Forever sends false
-- for a disenchant (measured 2026-12-02). The item resolves from that GUID through
-- C_Item.GetItemLinkByGUID at the moment the window opens (measured).
--
-- The matched cast is consumed, so one cast writes at most one entry. The entry is written
-- from the open-time snapshot; taking the loot never alters it (the loot ledger books the same
-- window as loot independently). A window whose item cannot be resolved, or any of whose item
-- slots is unreadable, writes nothing: a partial yield would bias the odds. Nothing is printed.
-- Listeners go through `ns.on` (not Journalator-gated).
--
-- Entry: { ts, link? , itemId, items = { {itemId, qty}, ... } }.

local _, ns = ...

local DISENCHANT_CAP = 2000   -- ring-buffer rows per character (FIFO)
local DISENCHANT_SPELL = 13262
local SLOT_ITEM = 1

local lastCast = nil   -- spell id of the player's last successful cast

ns.on("UNIT_SPELLCAST_SUCCEEDED", function(unit, _, spellId)
    if unit ~= "player" then return end
    spellId = ns.cleanNumber(spellId)
    if not spellId then return end
    lastCast = spellId
end)

local function itemIdOfLink(link)
    return tonumber(link:match("Hitem:(%d+)"))
end

-- The disenchanted item's (link, itemId) from its GUID (the id accessor first, else the link's); both nil when neither resolves.
local function resolveItem(guid)
    local link, itemId
    if C_Item and C_Item.GetItemLinkByGUID then
        local ok, l = pcall(C_Item.GetItemLinkByGUID, guid)
        if ok then link = ns.cleanString(l) end
    end
    if C_Item and C_Item.GetItemIDByGUID then
        local ok, id = pcall(C_Item.GetItemIDByGUID, guid)
        if ok then itemId = ns.cleanNumber(id) end
    end
    if not itemId and link then itemId = itemIdOfLink(link) end
    return link, itemId
end

-- Every item slot of the open window in slot order, or nil when any is unreadable.
local function readMaterials()
    local items = {}
    local count = ns.cleanNumber(GetNumLootItems())
    for i = 1, count or 0 do
        if ns.cleanNumber(GetLootSlotType(i)) == SLOT_ITEM then
            local _, _, quantity = GetLootSlotInfo(i)
            local link = GetLootSlotLink and GetLootSlotLink(i)
            link = ns.cleanString(link)
            local itemId = link and itemIdOfLink(link)
            if not itemId then return nil end
            items[#items + 1] = { ["itemId"] = itemId, ["qty"] = ns.positiveQty(quantity) }
        end
    end
    return items
end

ns.on("LOOT_OPENED", function()
    local cast = lastCast
    lastCast = nil   -- consumed: one cast, at most one entry
    if cast ~= DISENCHANT_SPELL then return end
    pcall(function()
        local okSrc, guid = pcall(GetLootSourceInfo, 1)
        if not okSrc or type(guid) ~= "string" or ns.cleanString(guid) == nil
            or guid:sub(1, 5) ~= "Item-" then
            return
        end
        local link, itemId = resolveItem(guid)
        if not itemId then return end
        local items = readMaterials()
        if not items then return end
        local entry = { ["ts"] = time(), ["itemId"] = itemId, ["items"] = items }
        if link then entry["link"] = link end
        ns.ringAppend("disenchants", entry, DISENCHANT_CAP)
    end)
end)
