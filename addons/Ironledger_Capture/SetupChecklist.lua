-- Ironledger_Capture setup checklist (ADR 0555, amended by ADR 0557).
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
-- A check whose call is absent, errors or answers nothing usable lists nothing. The window is a
-- snapshot, read once and never updated while open (ADR 0557 amends three things):
--   * it lists what FAILS under "To do" and what PASSES under "Done", each line bulleted;
--   * it is movable by a left-button drag, and the place it is dropped is saved at the root of
--     Ironledger_CaptureDB (setupWindow), never inside a character entry;
--   * a "Bank alt" checkbox marks the character (entry ["bankAlt"] = {ts, on}); a marked
--     character never opens the window at login or reload. /capture setup clears the mark
--     and shows the window at once;
--   * a "Main" checkbox (ADR 0637) marks the character (entry ["main"] = {ts, on}); the two boxes
--     exclude each other, and a main mark never silences the window.

local _, ns = ...

local SETTLE_SEC = 6          -- the settle Ironledger_Capture already gives its equipment-set read (0359)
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
    if n then return nil, "Equipment set saved" end
end

local function checkMacro()
    if type(GetNumMacros) ~= "function" then return nil end
    local ok, _, mine = pcall(GetNumMacros)   -- 2nd return: this character's own macros
    mine = ok and ns.cleanNumber(mine) or nil
    if mine == 0 then return "No macro saved for this character" end
    if mine then return nil, "Macro saved for this character" end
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
    return nil, "Edit Mode is on a saved layout"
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
    if q then return nil, "No unspent talent points" end
end

local function checkLegacy()
    if not ns.legacyPoolQuantity then return nil end
    local ok, q = pcall(ns.legacyPoolQuantity)
    q = ok and ns.cleanNumber(q) or nil
    if q and q > 0 then return plural(q, "unspent Legacy point", "unspent Legacy points") end
    if q then return nil, "No unspent Legacy points" end
end

local function checkCamera()
    local v = cvarNumber("cameraDistanceMaxZoomFactor")
    if v ~= nil and v < CAMERA_MAX then return "Max camera distance is not all the way out" end
    if v ~= nil then return nil, "Max camera distance is all the way out" end
end

local function checkAutoLoot()
    local v = cvarNumber("autoLootDefault")
    if v == 0 then return "Auto loot is off" end
    if v ~= nil then return nil, "Auto loot is on" end
end

local function checkDamageMeter()
    local v = cvarNumber("damageMeterEnabled")
    if v == 0 then return "Damage meter is off" end
    if v ~= nil then return nil, "Damage meter is on" end
end

local CHECKS = { checkEquipmentSet, checkMacro, checkEditMode, checkTalents, checkLegacy,
                 checkCamera, checkAutoLoot, checkDamageMeter }

-- Both lists in check order: the lines that fail and the lines that pass. A check that did not
-- run (call absent, errored, no usable answer) is in neither.
local function evaluate()
    local failing, passing = {}, {}
    for _, check in ipairs(CHECKS) do
        local ok, line, pass = pcall(check)
        if ok and type(line) == "string" then
            failing[#failing + 1] = line
        elseif ok and type(pass) == "string" then
            passing[#passing + 1] = pass
        end
    end
    return failing, passing
end

local BULLET = "\226\128\162 "    -- U+2022 and a space, as UTF-8
local LINE_H = 14
-- ButtonFrameTemplate geometry (Blizzard_SharedXML/Mainline/SharedUIPanelTemplates.lua):
-- the Inset starts 60 below the top (PANEL_INSET_ATTIC_OFFSET) and the button bar along the
-- bottom is 26 high (PANEL_INSET_BOTTOM_BUTTON_OFFSET)
local INSET_ATTIC = 60
local BUTTON_BAR_H = 26
-- the margin the lists keep inside the Inset, so its top and bottom edges cost 2 * this
local INSET_MARGIN = 10

local function bulleted(lines)
    local out = {}
    for i, l in ipairs(lines) do out[i] = BULLET .. l end
    return table.concat(out, "\n")
end

-- The character's bank-alt mark (entry ["bankAlt"] = {ts, on}); false when never recorded.
-- One reader and one writer serve both marks, named by section key: "bankAlt" and "main"
-- (ADR 0637, entry ["main"] = {ts, on}).
local function readMark(key)
    local ok, c = pcall(ns.entry)
    local m = ok and type(c) == "table" and c[key] or nil
    return type(m) == "table" and type(m["ts"]) == "number" and m["on"] == true
end

local function writeMark(key, on, ts)
    local ok, c = pcall(ns.entry)
    if ok and type(c) == "table" then c[key] = { ts = ts or time(), on = on and true or false } end
end

local function isMarked() return readMark("bankAlt") end
local function setMark(on) writeMark("bankAlt", on) end

-- A click on one box (ADR 0637 D2): its own section is written, and ticking it ON while the
-- other box is ticked unticks the other and writes the other's section off with the same ts.
-- Unticking never touches the other.
local function onBoxClick(self, key, otherKey, other)
    local on = self:GetChecked() == true
    local ts = time()
    writeMark(key, on, ts)
    if on and readMark(otherKey) then
        writeMark(otherKey, false, ts)
        other:SetChecked(false)
    end
end

local frame
local refill   -- defined below ensureFrame; the refresh button's press calls it
local function ensureFrame()
    if frame then return frame end
    -- The client's own framed window (ADR 0630): ButtonFrameTemplate,
    -- Blizzard_SharedXML/Mainline/SharedUIPanelTemplates.xml:711 (a PortraitFrameTemplate with
    -- a button bar). It brings the portrait, the title container, the corner close button and
    -- the Inset the lists live in. Forever is the only client, so there is no fallback frame.
    local f = CreateFrame("Frame", "Ironledger_CaptureSetupFrame", UIParent, "ButtonFrameTemplate")
    f:SetWidth(338)
    -- the place the operator last dropped it (Ironledger_CaptureDB.setupWindow), else 0555's
    local saved = type(Ironledger_CaptureDB) == "table" and Ironledger_CaptureDB["setupWindow"] or nil
    if type(saved) == "table" and type(saved.point) == "string"
       and type(saved.relativePoint) == "string"
       and type(saved.x) == "number" and type(saved.y) == "number" then
        f:ClearAllPoints()
        f:SetPoint(saved.point, UIParent, saved.relativePoint, saved.x, saved.y)
    else
        f:SetPoint("CENTER", UIParent, "CENTER", 0, 80)
    end
    f:SetFrameStrata("DIALOG")
    -- #28: drawn above any other window when shown or clicked, children included (toplevel:
    -- the client raises it on a click; Raise on show, as Blizzard's own frames do, e.g.
    -- CinematicsMenu.lua:87). Two DIALOG windows at one level otherwise draw interleaved.
    f:SetToplevel(true)
    f:HookScript("OnShow", function(self) self:Raise() end)
    -- drag by the left button, the pattern Blizzard_RaidUI.xml (RegisterForDrag("LeftButton"),
    -- StartMoving in OnDragStart, StopMovingOrSizing in OnDragStop) and Blizzard_QuickKeybind.lua
    -- (StartMoving :248, StopMovingOrSizing :252) use
    f:SetMovable(true)
    f:EnableMouse(true)
    -- #123: the wheel stays in the window. A frame takes it apart from the clicks; one that does not
    -- lets it run what the player bound to it. Blizzard's menus do the same
    -- (<OnMouseWheel function="nop"/>, Blizzard_Menu/Menu.xml:17).
    f:EnableMouseWheel(true)
    f:SetScript("OnMouseWheel", function() end)
    f:RegisterForDrag("LeftButton")
    f:SetClampedToScreen(true)
    f:SetScript("OnDragStart", function(self) self:StartMoving() end)
    f:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, relativePoint, x, y = self:GetPoint(1)
        if type(point) == "string" and type(relativePoint) == "string"
           and type(x) == "number" and type(y) == "number" then
            Ironledger_CaptureDB = Ironledger_CaptureDB or { ["chars"] = {} }
            Ironledger_CaptureDB["setupWindow"] = { point = point, relativePoint = relativePoint,
                                                  x = x, y = y }
        end
    end)
    -- the template's own title text, TitleContainer.TitleText (PortraitFrameMixin has no
    -- SetTitle); f.Title stays an alias of that same FontString
    local title = f.TitleContainer.TitleText
    title:SetText("Character setup")
    f.Title = title

    -- the lists live in the template's Inset (the panel's content area)
    local inset = f.Inset
    local todo = inset:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    todo:SetPoint("TOPLEFT", inset, "TOPLEFT", INSET_MARGIN, -INSET_MARGIN)
    todo:SetJustifyH("LEFT")
    todo:SetText("To do")
    f.TodoHeading = todo
    f.Lines = inset:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    f.Lines:SetPoint("TOPLEFT", todo, "BOTTOMLEFT", 0, -4)
    f.Lines:SetPoint("RIGHT", inset, "RIGHT", -INSET_MARGIN, 0)
    f.Lines:SetJustifyH("LEFT")
    local done = inset:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    done:SetPoint("TOPLEFT", f.Lines, "BOTTOMLEFT", 0, -8)
    done:SetJustifyH("LEFT")
    done:SetText("Done")
    f.DoneHeading = done
    f.Passing = inset:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    f.Passing:SetPoint("TOPLEFT", done, "BOTTOMLEFT", 0, -4)
    f.Passing:SetPoint("RIGHT", inset, "RIGHT", -INSET_MARGIN, 0)
    f.Passing:SetJustifyH("LEFT")
    f.Passing:SetTextColor(0.1, 1.0, 0.1)    -- the client's own green

    -- "Bank alt": a CheckButton from UICheckButtonTemplate
    -- (Blizzard_SharedXML/Shared/Button/CheckButtonTemplates.xml); its template text sits at
    -- LEFT of RIGHT, -2, 0, so the label is one of our own anchored the same way
    local box = CreateFrame("CheckButton", nil, f, "UICheckButtonTemplate")
    box:SetSize(24, 24)
    box:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", 8, 2)   -- the button bar along the bottom edge
    local label = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    label:SetPoint("LEFT", box, "RIGHT", -2, 0)
    label:SetText("Bank alt")
    f.BankAlt = box
    f.BankAltLabel = label

    -- "Main" (ADR 0637): the same box, right of the Bank alt label
    local mainBox = CreateFrame("CheckButton", nil, f, "UICheckButtonTemplate")
    mainBox:SetSize(24, 24)
    mainBox:SetPoint("LEFT", label, "RIGHT", 8, 0)
    local mainLabel = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    mainLabel:SetPoint("LEFT", mainBox, "RIGHT", -2, 0)
    mainLabel:SetText("Main")
    f.Main = mainBox
    f.MainLabel = mainLabel
    box:SetScript("OnClick", function(self) onBoxClick(self, "bankAlt", "main", mainBox) end)
    mainBox:SetScript("OnClick", function(self) onBoxClick(self, "main", "bankAlt", box) end)

    -- no Close button of our own: f.CloseButton is the template's corner close
    -- (UIPanelCloseButtonDefaultAnchors), which hides the frame

    -- Refresh: the client's own circular-arrow button (RefreshButtonTemplate,
    -- Blizzard_SharedXML/Mainline/SharedUIPanelTemplates.xml:1332, a SquareIconButtonTemplate of
    -- Shared/Button/IconButtonTemplate.xml, 32x32 with a 16 icon), no text. Where the template
    -- will not build, a plain Button with the texture Blizzard_LFGVanilla_Browse.xml shows.
    local rok, rb = pcall(CreateFrame, "Button", nil, inset, "RefreshButtonTemplate")
    if not rok or not rb then
        rb = CreateFrame("Button", nil, inset)
        rb:SetNormalTexture("Interface\\Buttons\\UI-RefreshButton")
    end
    rb:SetText("")   -- an icon button: no text
    rb:SetSize(24, 24)
    rb:SetPoint("TOPRIGHT", inset, "TOPRIGHT", -6, -6)   -- level with the To do heading
    rb:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:SetText("Check again")
        GameTooltip:Show()
    end)
    rb:SetScript("OnLeave", function() GameTooltip:Hide() end)
    rb:SetScript("OnClick", function() refill() end)
    f.RefreshButton = rb
    f:Hide()
    frame = f
    return f
end

-- Fill one list: its heading and text shown, or both hidden and the text empty.
local function fill(heading, text, lines)
    if #lines == 0 then
        text:SetText("")
        text:Hide()
        heading:Hide()
    else
        text:SetText(bulleted(lines))
        text:Show()
        heading:Show()
    end
end

-- Re-run every check and redraw both lists and the height; never touches the bank-alt mark.
refill = function()
    local failing, passing = evaluate()
    local f = ensureFrame()
    fill(f.TodoHeading, f.Lines, failing)
    fill(f.DoneHeading, f.Passing, passing)
    -- with no To do list, Done takes its place at the top rather than sitting below the gap
    f.DoneHeading:ClearAllPoints()
    if #failing > 0 then
        f.DoneHeading:SetPoint("TOPLEFT", f.Lines, "BOTTOMLEFT", 0, -8)
    else
        f.DoneHeading:SetPoint("TOPLEFT", f.Inset, "TOPLEFT", INSET_MARGIN, -INSET_MARGIN)
    end
    f.BankAlt:SetChecked(isMarked())
    f.Main:SetChecked(readMark("main"))
    local rows = #failing + #passing
    local headings = (#failing > 0 and 1 or 0) + (#passing > 0 and 1 or 0)
    -- PortraitFrameMixin:SetPortraitToUnit (PortraitFrame.lua:51), on every fill
    f:SetPortraitToUnit("player")
    f:SetHeight(INSET_ATTIC + BUTTON_BAR_H + 2 * INSET_MARGIN + LINE_H * rows + 20 * headings)
    f:Show()
end

local function showChecklist(force)
    if not force then
        local failing = evaluate()
        if #failing == 0 or isMarked() then return end
    end
    refill()
end

ns.on("PLAYER_ENTERING_WORLD", function(isInitialLogin, isReloadingUi)
    if isInitialLogin ~= true and isReloadingUi ~= true then return end
    ns.after(SETTLE_SEC, function() showChecklist(false) end)
end)

-- /capture: the bare command and "setup" stop treating this character as a
-- bank alt and show the window now, even when every check passes; anything else lists the commands.
SLASH_IRONLEDGER_CAPTURE1 = "/capture"
SlashCmdList["IRONLEDGER_CAPTURE"] = function(msg)
    local word = string.lower((tostring(msg or ""):gsub("^%s+", ""):gsub("%s+$", "")))
    if word == "" or word == "setup" then
        setMark(false)
        showChecklist(true)
    else
        print("/capture setup: show the setup window, and stop treating this character as a bank alt")
        print("/capture help: list these commands")
    end
end
