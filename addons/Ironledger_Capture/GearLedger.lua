-- Ironledger_Capture worn gear history (ADR 0013).
--
-- Two per-character sections:
--
--   ["gearLog"]      append-only ring of { ts, slot, old?, new?, after? }, one row per worn slot
--                    (1-19) whose item changed. `old` and `new` are { link, guid? }: the whole link,
--                    and the item's GUID where the client gives it; an empty slot is absent.
--                    `after` marks a slot's first read of a session: the change happened between
--                    `after`, the last session's last read, and `ts`.
--   ["gearLogState"] { since, ts, worn = { [slot] = { link, guid? } }, unread? = { [slot] = true } }:
--                    the last settled read, which the next one is compared with, and `since`, when
--                    recording began. `unread` names a slot not readable since then; its first
--                    reading joins the baseline and is no change.
--
-- Settled reads are compared, so it does not matter which event the client fires for a change:
-- PLAYER_EQUIPMENT_CHANGED or the player's UNIT_INVENTORY_CHANGED arms one read a second later, and a
-- session's first read is GATE_SEC after it enters the world. There is no logout read: what a
-- pending read would have found, the next session's first read finds.
--
-- A change is another item, enchant, gem, suffix or bonus, another copy of the item (its GUID), or a
-- slot filled or emptied. The link's level and spec fields follow the character, not the item, and are
-- ignored. A link the client has not loaded, or will not say, is not a reading: the slot keeps its
-- last one, and is read again when item info arrives.

local _, ns = ...

local GEAR_LOG_CAP = 2000    -- ring rows per character (FIFO), ADR 0013 D6
local GATE_SEC = 6           -- the wait after entering the world, as the equipment sets' (Ironledger ADR 0359)
local SETTLE_SEC = 1
local FIRST_EQUIP_SLOT = 1
local LAST_EQUIP_SLOT = 19
local LEVEL_FIELD, SPEC_FIELD = 9, 10   -- in item:<id>:<enchant>:<gem x4>:<suffix>:<unique>:<level>:<spec>

local entered = false        -- the session's first PLAYER_ENTERING_WORLD has started the gate
local reading = false        -- the gate has passed: events may read
local waiting = false        -- the last read left a slot unread
local lastSessionTs = nil    -- the last session's last read
local seen = {}              -- [slot] = true: read in this session

local function readGuid(slot)
    if not (ItemLocation and ItemLocation.CreateFromEquipmentSlot and C_Item and C_Item.GetItemGUID) then
        return nil
    end
    local ok, guid = pcall(function()
        return C_Item.GetItemGUID(ItemLocation:CreateFromEquipmentSlot(slot))
    end)
    return ok and ns.cleanString(guid) or nil
end

-- Whether the slot answers, then its item { link, guid? }, nil for an empty slot.
local function readSlot(slot)
    local okLink, raw = pcall(GetInventoryItemLink, "player", slot)
    if not okLink then return false end
    local link = ns.cleanString(raw)
    if link then
        if not link:find("|Hitem:%d") or link:find("|h[]|h", 1, true) then return false end
        return true, { ["link"] = link, ["guid"] = readGuid(slot) }
    end
    if ns.isSecret(raw) or raw ~= nil then return false end
    local okId, id = pcall(GetInventoryItemID, "player", slot)
    if not okId or ns.isSecret(id) or id ~= nil then return false end
    return true, nil
end

-- What the link says of the item itself: its fields without the level and the spec.
local function itemFields(link)
    local fields, n = {}, 0
    for field in (link:match("|Hitem:([^|]*)") .. ":"):gmatch("([^:]*):") do
        n = n + 1
        if field == "0" or n == LEVEL_FIELD or n == SPEC_FIELD then field = "" end
        fields[n] = field
    end
    return (table.concat(fields, ":"):gsub(":+$", ""))
end

local function differs(old, new)
    if not (old and new) then return old ~= new end
    if old["guid"] and new["guid"] and old["guid"] ~= new["guid"] then return true end
    return itemFields(old["link"]) ~= itemFields(new["link"])
end

local function settle()
    local now = time()
    local c = ns.entry()
    local state = c["gearLogState"]
    local baseline = type(state) ~= "table"
    if baseline then
        state = { ["since"] = now, ["worn"] = {} }
        c["gearLogState"] = state
    end
    if not reading then
        reading = true
        lastSessionTs = state["ts"]
    end

    waiting = false
    local worn, unread = state["worn"], state["unread"] or {}
    for slot = FIRST_EQUIP_SLOT, LAST_EQUIP_SLOT do
        local ok, item = readSlot(slot)
        if not ok then
            waiting = true
            if baseline then unread[slot] = true end
        else
            local old = worn[slot]
            if not baseline and not unread[slot] and differs(old, item) then
                ns.ringAppend("gearLog", { ["ts"] = now, ["slot"] = slot, ["old"] = old, ["new"] = item,
                    ["after"] = not seen[slot] and lastSessionTs or nil }, GEAR_LOG_CAP)
            elseif old and item and not item["guid"] then
                item = { ["link"] = item["link"], ["guid"] = old["guid"] }
            end
            worn[slot] = item
            unread[slot] = nil
            seen[slot] = true
        end
    end
    state["unread"] = next(unread) and unread or nil
    state["ts"] = now
    ns.captureGear()
end

local arm = ns.debounce(SETTLE_SEC, settle)

ns.on("PLAYER_ENTERING_WORLD", function()
    if entered then return end
    entered = true
    ns.after(GATE_SEC, settle)
end)
ns.on("PLAYER_EQUIPMENT_CHANGED", function() if reading then arm() end end)
ns.on("UNIT_INVENTORY_CHANGED", function(unit)
    if reading and not ns.isSecret(unit) and unit == "player" then arm() end
end)
ns.on("GET_ITEM_INFO_RECEIVED", function() if waiting then arm() end end)
