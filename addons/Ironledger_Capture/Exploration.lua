-- Ironledger_Capture map exploration (ADR 0395).
--
-- A per-character, ACCUMULATE-ONLY ["exploration"] section (never cleared, like ["flightpoints"]:
-- exploration cannot be lost in game):
--
--   ["exploration"] = { ts, walked = { [uiMapID] = true }, maps = { [uiMapID] = {
--       [firstFileDataID] = { fileDataIDs, offsetX, offsetY, textureWidth, textureHeight,
--                             firstSeen, baseline? } } } }
--
-- Zones are not hardcoded: C_Map.GetMapChildrenInfo(C_Map.GetFallbackWorldMapID(), Zone, true),
-- one C_MapExplorationInfo.GetExploredMapTextures per zone under pcall. A raising, empty or secret
-- zone read is skipped (accumulate-only makes that lossless); a walk with no zones, or with no zone
-- answering, writes nothing. An overlay is keyed by its first fileDataID. The baseline is PER
-- ZONE: the first walk that ANSWERS a zone (an empty answer included, recorded in `walked`)
-- marks that zone's overlays `baseline = true`, because they were explored at an unknown earlier
-- time and their `firstSeen` is the capture time; an overlay that appears on a later walk gets
-- `firstSeen` = that walk's time and no baseline. A known overlay re-answered with other geometry
-- refreshes geometry and fileDataIDs and keeps `firstSeen` and `baseline`.
-- Triggers: PLAYER_ENTERING_WORLD (synchronous) and a debounced MAP_EXPLORATION_UPDATED, whose
-- payload is unused: the whole zone set is re-walked.

local _, ns = ...

local EXPLORATION_DEBOUNCE_SEC = 2   -- settle window after a MAP_EXPLORATION_UPDATED burst
local ZONE_MAP_TYPE = (Enum and Enum.UIMapType and Enum.UIMapType.Zone) or 3

-- The zone UiMap ids to walk, or nil when the enumeration is unavailable or answers none.
local function zoneIds()
    local okF, fallback = pcall(C_Map.GetFallbackWorldMapID)
    fallback = okF and ns.cleanNumber(fallback) or nil
    if not fallback then return nil end
    local ok, zones = pcall(C_Map.GetMapChildrenInfo, fallback, ZONE_MAP_TYPE, true)
    if not ok or type(zones) ~= "table" or ns.isSecret(zones) then return nil end
    local ids = {}
    for _, z in ipairs(zones) do
        if type(z) == "table" and not ns.isSecret(z) and ns.cleanNumber(z.mapType) == ZONE_MAP_TYPE then
            local id = ns.cleanNumber(z.mapID)
            if id then ids[#ids + 1] = id end
        end
    end
    if #ids == 0 then return nil end
    return ids
end

-- One answered overlay -> firstFileDataID, fields; nil when it cannot be keyed.
local function readOverlay(info)
    if type(info) ~= "table" or ns.isSecret(info) then return nil end
    local ids = info.fileDataIDs
    if type(ids) ~= "table" or ns.isSecret(ids) then return nil end
    local list = {}
    for _, v in ipairs(ids) do
        local n = ns.cleanNumber(v)
        if n == nil then break end
        list[#list + 1] = n
    end
    local first = list[1]
    if not first or first <= 0 or first ~= math.floor(first) then return nil end
    return first, {
        ["fileDataIDs"] = list,
        ["offsetX"] = ns.cleanNumber(info.offsetX), ["offsetY"] = ns.cleanNumber(info.offsetY),
        ["textureWidth"] = ns.cleanNumber(info.textureWidth),
        ["textureHeight"] = ns.cleanNumber(info.textureHeight),
    }
end

local function walkExploration()
    if not ns.captureOk("exploration") then return end
    local zones = zoneIds()
    if not zones then return end
    local now = time()
    local answered = {}
    for _, mapId in ipairs(zones) do
        local ok, overlays = pcall(C_MapExplorationInfo.GetExploredMapTextures, mapId)
        if ok and type(overlays) == "table" and not ns.isSecret(overlays) then
            answered[#answered + 1] = { mapId, overlays }
        end
    end
    if #answered == 0 then return end

    local c = ns.entry()
    local sec = c["exploration"]
    if type(sec) ~= "table" then sec = {}; c["exploration"] = sec end
    sec["maps"] = type(sec["maps"]) == "table" and sec["maps"] or {}
    sec["walked"] = type(sec["walked"]) == "table" and sec["walked"] or {}
    for _, pair in ipairs(answered) do
        local mapId, overlays = pair[1], pair[2]
        local baseline = not sec["walked"][mapId]
        sec["walked"][mapId] = true
        for _, info in ipairs(overlays) do
            local first, fields = readOverlay(info)
            if first then
                local zone = sec["maps"][mapId]
                if not zone then zone = {}; sec["maps"][mapId] = zone end
                local known = zone[first]
                if known then
                    for k, v in pairs(fields) do known[k] = v end
                else
                    fields["firstSeen"] = now
                    if baseline then fields["baseline"] = true end
                    zone[first] = fields
                end
            end
        end
    end
    sec["ts"] = now
end

local arm = ns.debounce(EXPLORATION_DEBOUNCE_SEC, walkExploration)

ns.on("PLAYER_ENTERING_WORLD", walkExploration)
ns.on("MAP_EXPLORATION_UPDATED", arm)
