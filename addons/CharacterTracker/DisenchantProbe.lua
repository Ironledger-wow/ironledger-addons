-- CharacterTracker disenchant probe recorder (ADR 0487, "Before acceptance").
--
-- TEMPORARY. This module exists only while ADR 0487 is Proposed and is removed (file, .toc line
-- and its spec) when 0487 is built. It records ONE measurement for the operator to file:
-- on EVERY LOOT_OPENED (isFromItem recorded as sent; revised 2026-12-02) it appends to
-- `CharacterTrackerDB.probes.disenchant` (a ROOT section, the 20 newest) the time, the player's
-- last successful cast (UNIT_SPELLCAST_SUCCEEDED, unit "player": spell id and the client's
-- spell name), isFromItem, the first slot's loot source GUID (GetLootSourceInfo(1)) and what
-- C_Item.GetItemLinkByGUID / C_Item.GetItemIDByGUID answer for that GUID at that moment.
-- Nothing is ever printed to chat. A nil answer is stored as an ABSENT field.

local _, ns = ...

local PROBE_CAP = 20

local lastCast = nil   -- { spellId, spellName } of the player's last successful cast

ns.on("UNIT_SPELLCAST_SUCCEEDED", function(unit, _, spellId)
    if unit ~= "player" then return end
    spellId = ns.cleanNumber(spellId)
    if not spellId then return end
    local name
    if C_Spell and C_Spell.GetSpellName then
        local ok, n = pcall(C_Spell.GetSpellName, spellId)
        if ok and type(n) == "string" then name = n end
    end
    if name == nil and GetSpellInfo then
        local ok, n = pcall(GetSpellInfo, spellId)
        if ok and type(n) == "string" then name = n end
    end
    lastCast = { spellId = spellId, spellName = name }
end)

ns.on("LOOT_OPENED", function(autoLoot, isFromItem)
    -- Every loot window is recorded, with isFromItem exactly as the client sends it (true, false,
    -- or absent): the first in-game disenchant recorded nothing while this filtered on true.
    local ok, err = pcall(function()
        local entry = { ["ts"] = time() }
        if type(isFromItem) == "boolean" then entry["from_item"] = isFromItem end
        if type(autoLoot) == "boolean" then entry["auto_loot"] = autoLoot end
        if lastCast then
            entry["spell_id"] = lastCast.spellId
            entry["spell_name"] = lastCast.spellName
        end
        local okSrc, guid = pcall(GetLootSourceInfo, 1)
        if okSrc and type(guid) == "string" then
            entry["source_guid"] = guid
            if C_Item and C_Item.GetItemLinkByGUID then
                local ok, link = pcall(C_Item.GetItemLinkByGUID, guid)
                if ok and type(link) == "string" then entry["link_by_guid"] = link end
            end
            if C_Item and C_Item.GetItemIDByGUID then
                local ok, id = pcall(C_Item.GetItemIDByGUID, guid)
                if ok then entry["item_id_by_guid"] = ns.cleanNumber(id) end
            end
        end
        ns.entry()   -- guarantees CharacterTrackerDB exists
        local probes = CharacterTrackerDB["probes"]
        if type(probes) ~= "table" then probes = {}; CharacterTrackerDB["probes"] = probes end
        ns.ringAppendTo(probes, "disenchant", entry, PROBE_CAP)
    end)
    if not ok then
        -- A failure is recorded too, so an empty probe can never hide an error again.
        pcall(function()
            local probes = CharacterTrackerDB and CharacterTrackerDB["probes"]
            if type(probes) ~= "table" and CharacterTrackerDB then
                probes = {}; CharacterTrackerDB["probes"] = probes
            end
            if probes then
                ns.ringAppendTo(probes, "disenchant", { ["ts"] = time(), ["error"] = tostring(err) },
                                PROBE_CAP)
            end
        end)
    end
end)
