-- LibMinimapButton-1.0 (ADR 0639 D6): the one embedded library that builds a draggable minimap
-- button for the first-party addons. The behaviour is Ironledger_Walk's own button, lifted whole:
-- a 31 x 31 Button on the Minimap, placed on a ring of radius `Minimap:GetWidth() / 2 + 10` by an
-- angle in degrees, dragged by an OnUpdate that reads the cursor about the Minimap's centre, the
-- angle saved when the drag stops. It owns no storage of its own: the caller's `getDB` answers
-- the saved table (read lazily, because an addon's SavedVariables load after its files run).
--
-- Embedded by LibStub: every addon that lists it in its toc loads this same file; the highest
-- MINOR wins and an equal or lower one returns at the guard below. Bump MINOR on any change.
--
--   LibStub("LibMinimapButton-1.0"):New(globalName, {
--       icon    = texture path,
--       tooltip = a string, or function(button) that fills GameTooltip after the lib's SetOwner,
--       onClick = function(button),
--       getDB   = function() -> the saved table (or nil while it has not loaded),
--       key     = the field of that table holding the angle (default "minimapAngle"),
--       default = the angle in degrees when none is saved,
--   }) -> Button, with Button:Place() re-reading the saved angle.
local MINOR = 1
local lib = LibStub:NewLibrary("LibMinimapButton-1.0", MINOR)
if not lib then return end

local atan2 = math.atan2 or math.atan

-- A saved angle that is not a real number (nil, a string, NaN) reads as the default.
local function validAngle(a)
    return type(a) == "number" and a == a
end

function lib:New(globalName, opts)
    local key = opts.key or "minimapAngle"
    -- The look is 0629's: the client's own MiniMapButtonTemplate (its press nudge moves the
    -- icon named <name>Icon), a tracking ring, a dark disc and the caller's icon.
    local button = CreateFrame("Button", globalName, Minimap, "MiniMapButtonTemplate")
    button:SetSize(31, 31)
    button:SetFrameStrata("MEDIUM")
    button:SetFrameLevel(8)
    local ring = button:CreateTexture(nil, "OVERLAY")
    ring:SetTexture("Interface\\Minimap\\MiniMap-TrackingBorder")
    ring:SetSize(54, 54)
    ring:SetPoint("TOPLEFT", button, "TOPLEFT", 0, 0)
    local disc = button:CreateTexture(nil, "BACKGROUND")
    disc:SetTexture("Interface\\Minimap\\UI-Minimap-Background")
    disc:SetSize(20, 20)
    disc:SetPoint("CENTER", button, "CENTER", 0, 1)
    local icon = button:CreateTexture(globalName .. "Icon", "ARTWORK")
    icon:SetTexture(opts.icon)
    icon:SetPoint("CENTER", button, "CENTER", 0, 1)
    icon:SetSize(20, 20)
    button:SetHighlightTexture("Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight")

    local function place(angle)
        local radius = Minimap:GetWidth() / 2 + 10
        local rad = math.rad(angle)
        button:ClearAllPoints()
        button:SetPoint("CENTER", Minimap, "CENTER", math.cos(rad) * radius, math.sin(rad) * radius)
    end

    local function savedTable()
        return opts.getDB and opts.getDB() or nil
    end

    function button:Place()
        local db = savedTable()
        local angle = type(db) == "table" and db[key] or nil
        if not validAngle(angle) then angle = opts.default end
        place(angle)
    end

    local dragAngle = nil
    button:RegisterForDrag("LeftButton")
    button:SetScript("OnDragStart", function(self)
        dragAngle = nil
        self:SetScript("OnUpdate", function()
            local cx, cy = Minimap:GetCenter()
            local mx, my = GetCursorPosition()
            local scale = Minimap:GetEffectiveScale()
            if not (cx and cy and mx and my and scale and scale > 0) then return end
            mx, my = mx / scale, my / scale
            dragAngle = math.deg(atan2(my - cy, mx - cx)) % 360
            place(dragAngle)
        end)
    end)
    button:SetScript("OnDragStop", function(self)
        self:SetScript("OnUpdate", nil)
        local db = savedTable()
        if dragAngle and type(db) == "table" then db[key] = dragAngle end
    end)
    button:SetScript("OnClick", function(self)
        if opts.onClick then opts.onClick(self) end
    end)
    button:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_LEFT")
        if type(opts.tooltip) == "function" then
            opts.tooltip(self)
        elseif opts.tooltip then
            GameTooltip:SetText(opts.tooltip)
        end
        GameTooltip:Show()
    end)
    button:SetScript("OnLeave", function() GameTooltip:Hide() end)

    button:Place()
    return button
end
