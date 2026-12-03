-- CharacterTracker setup checklist (ADR 0555).
--
-- Once per login and once per /reload, 6 s after the PLAYER_ENTERING_WORLD that carries
-- isInitialLogin or isReloadingUi (never a zone change), eight checks read the client directly
-- and a window lists the ones that fail, in this order, under the title "Character setup":
--   1. no equipment set saved            C_EquipmentSet.GetNumEquipmentSets() == 0
--   2. no macro for this character       second return of GetNumMacros() == 0
--   3. Edit Mode on a preset layout      the active layout is a preset (or names no layout)
--   4. unspent class talent points       greatest class-group currency `quantity` above 0
--   5. unspent Legacy points             the Legacy pool's `quantity` above 0 (ns.legacyPoolQuantity)
--   6. max camera distance not at 2.0    cameraDistanceMaxZoomFactor CVar below 2.0
--   7. auto loot off                     autoLootDefault CVar is "0"
--   8. damage meter off                  damageMeterEnabled CVar is "0"
-- A check whose call is absent, errors or answers nothing usable lists nothing. Nothing is
-- written to SavedVariables; the window is a snapshot, read once and never updated while open.

local _, ns = ...

local SETTLE_SEC = 6          -- the settle CharacterTracker already gives its equipment-set read (0359)
local CAMERA_MAX = 2.0        -- the client's own Max Camera Distance slider maximum

-- A string/number CVar as a number, or nil when unset, unreadable or secret.
local function cvarNumber(name)
    if type(GetCVar) ~= "function" then return nil end
    local ok, v = pcall(GetCVar, name)
    if not ok or v == nil or ns.isSecret(v) then return nil end
    return tonumber(v)
end

local function plural(n, one, many)
    return n == 1 and (n .. " " .. one) or (n .. " " .. many)
end

local function checkEquipmentSet()
    if not (C_EquipmentSet and C_EquipmentSet.GetNumEquipmentSets) then return nil end
    local ok, n = pcall(C_EquipmentSet.GetNumEquipmentSets)
    n = ok and ns.cleanNumber(n) or nil
    if n == 0 then return "No equipment set saved" end
end

local function checkMacro()
    if type(GetNumMacros) ~= "function" then return nil end
    local ok, _, mine = pcall(GetNumMacros)   -- 2nd return: this character's own macros
    mine = ok and ns.cleanNumber(mine) or nil
    if mine == 0 then return "No macro saved for this character" end
end

local function checkEditMode()
    if not (C_EditMode and C_EditMode.GetLayouts) then return nil end
    local ok, raw = pcall(C_EditMode.GetLayouts)
    if not ok or type(raw) ~= "table" or ns.isSecret(raw) or type(raw.layouts) ~= "table" then
        return nil
    end
    local active = ns.cleanNumber(raw.activeLayout)
    local presets = ns.editModePresets and ns.editModePresets()
    if active == nil or presets == nil then return nil end
    local preset = Enum and Enum.EditModeLayoutType and Enum.EditModeLayoutType.Preset
    if preset == nil then return nil end
    local isPreset
    if active <= #presets then
        isPreset = true
    else
        local layout = raw.layouts[active - #presets]
        -- an active index that names no saved layout counts as a preset
        isPreset = type(layout) ~= "table" or layout.layoutType == preset
    end
    if isPreset then return "Edit Mode is on a preset layout" end
end

-- The class talent pool's unspent count: the greatest currencyInfos[1].quantity any of the
-- active config's class groups answers (the class trees share one pool).
local function classPoolQuantity()
    if not (C_ClassTalents and C_ClassTalents.GetActiveConfigID and C_Traits
            and C_Traits.GetConfigInfo and C_Traits.GetGroupDisplayInfoByTreeID
            and C_Traits.GetGroupCurrencyInfo
            and ns.classTraitGroups and ns.groupCurrencies) then
        return nil
    end
    local okC, config = pcall(C_ClassTalents.GetActiveConfigID)
    config = okC and ns.cleanNumber(config) or nil
    if config == nil then return nil end
    local tree, groups = ns.classTraitGroups(config)
    if tree == nil then return nil end
    local groupIds = {}
    for i, g in ipairs(groups) do groupIds[i] = g.id end
    local currencyOf = ns.groupCurrencies(config, groupIds)
    if currencyOf == nil then return nil end
    local best
    for _, ci in pairs(currencyOf) do
        local q = ns.cleanNumber(ci.quantity)
        if q and (best == nil or q > best) then best = q end
    end
    return best
end

local function checkTalents()
    local q = classPoolQuantity()
    if q and q > 0 then return plural(q, "unspent talent point", "unspent talent points") end
end

local function checkLegacy()
    if not ns.legacyPoolQuantity then return nil end
    local ok, q = pcall(ns.legacyPoolQuantity)
    q = ok and ns.cleanNumber(q) or nil
    if q and q > 0 then return plural(q, "unspent Legacy point", "unspent Legacy points") end
end

local function checkCamera()
    local v = cvarNumber("cameraDistanceMaxZoomFactor")
    if v ~= nil and v < CAMERA_MAX then return "Max camera distance is not all the way out" end
end

local function checkAutoLoot()
    if cvarNumber("autoLootDefault") == 0 then return "Auto loot is off" end
end

local function checkDamageMeter()
    if cvarNumber("damageMeterEnabled") == 0 then return "Damage meter is off" end
end

local CHECKS = { checkEquipmentSet, checkMacro, checkEditMode, checkTalents, checkLegacy,
                 checkCamera, checkAutoLoot, checkDamageMeter }

local function failingLines()
    local lines = {}
    for _, check in ipairs(CHECKS) do
        local ok, line = pcall(check)
        if ok and type(line) == "string" then lines[#lines + 1] = line end
    end
    return lines
end

local frame
local function ensureFrame()
    if frame then return frame end
    local ok, f = pcall(CreateFrame, "Frame", "CharacterTrackerSetupFrame", UIParent,
                        "BasicFrameTemplateWithInset")
    if not ok then f = CreateFrame("Frame", "CharacterTrackerSetupFrame", UIParent) end
    f:SetSize(320, 220)
    f:SetPoint("CENTER", UIParent, "CENTER", 0, 80)
    f:SetFrameStrata("DIALOG")
    -- the template's own title-bar text (BaseBasicFrameTemplate's TitleText,
    -- Blizzard_UIPanelTemplates/Mainline/UIPanelTemplates.xml), else one of our own
    local title = rawget(f, "TitleText")   -- a parentKey field; never an inherited lookup
    if not title then
        title = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
        title:SetPoint("TOP", f, "TOP", 0, -6)
    end
    title:SetText("Character setup")
    f.Title = title
    f.Lines = f:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    f.Lines:SetPoint("TOPLEFT", f, "TOPLEFT", 16, -36)
    f.Lines:SetPoint("RIGHT", f, "RIGHT", -16, 0)
    f.Lines:SetJustifyH("LEFT")
    f.CloseButton = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
    f.CloseButton:SetSize(80, 22)
    f.CloseButton:SetPoint("BOTTOM", f, "BOTTOM", 0, 12)
    f.CloseButton:SetText("Close")
    f.CloseButton:SetScript("OnClick", function() f:Hide() end)
    f:Hide()
    frame = f
    return f
end

local function showChecklist()
    local lines = failingLines()
    if #lines == 0 then return end
    local f = ensureFrame()
    f.Lines:SetText(table.concat(lines, "\n"))
    f:SetHeight(60 + 16 * #lines + 40)
    f:Show()
end

ns.on("PLAYER_ENTERING_WORLD", function(isInitialLogin, isReloadingUi)
    if isInitialLogin ~= true and isReloadingUi ~= true then return end
    ns.after(SETTLE_SEC, showChecklist)
end)
