-- Ironledger_ProbeKit's "Pending tests" window: every in-game test still pending (ns.tests, Tests.lua),
-- the same on every character. It opens itself at each login and /reload while the list holds
-- a test, and /probekit opens it at any time.

local _, ns = ...

local LINE_GAP = 4
local ENTRY_GAP = 14
local INSET_MARGIN = 10
local SCROLL_BAR_W = 24
local FRAME_W = 420
-- the width every line wraps at: the frame, less the Inset's margins and the scroll bar, with
-- room to spare so a line never runs under the bar
local CONTENT_W = FRAME_W - 2 * INSET_MARGIN - SCROLL_BAR_W - 20

local frame

local function db()
    Ironledger_ProbeKitDB = Ironledger_ProbeKitDB or {}
    return Ironledger_ProbeKitDB
end

local function stepsText(steps)
    local out = {}
    for i, s in ipairs(steps or {}) do out[i] = i .. ". " .. s end
    return table.concat(out, "\n")
end

local function countText(n)
    return n == 1 and "1 test pending" or (n .. " tests pending")
end

local function hasTests()
    return type(ns.tests) == "table" and #ns.tests > 0
end

local function build()
    -- ButtonFrameTemplate: Blizzard_SharedXML/Mainline/SharedUIPanelTemplates.xml:711
    local ok, f = pcall(CreateFrame, "Frame", "Ironledger_ProbeKitTestsFrame", UIParent, "ButtonFrameTemplate")
    if not ok or not f then return nil end
    f:SetSize(FRAME_W, 460)
    local saved = db().window
    if type(saved) == "table" and type(saved.point) == "string"
       and type(saved.relativePoint) == "string"
       and type(saved.x) == "number" and type(saved.y) == "number" then
        f:ClearAllPoints()
        f:SetPoint(saved.point, UIParent, saved.relativePoint, saved.x, saved.y)
    else
        f:SetPoint("CENTER", UIParent, "CENTER", 0, 40)
    end
    f:SetFrameStrata("DIALOG")
    -- #28: drawn above any other window when shown or clicked, children included (toplevel:
    -- the client raises it on a click; Raise on show, as Blizzard's own frames do, e.g.
    -- CinematicsMenu.lua:87). Two DIALOG windows at one level otherwise draw interleaved.
    f:SetToplevel(true)
    f:HookScript("OnShow", function(self) self:Raise() end)
    f:SetMovable(true)
    f:EnableMouse(true)
    f:RegisterForDrag("LeftButton")
    f:SetClampedToScreen(true)
    f:SetScript("OnDragStart", function(self) self:StartMoving() end)
    f:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, relativePoint, x, y = self:GetPoint(1)
        if type(point) == "string" and type(relativePoint) == "string"
           and type(x) == "number" and type(y) == "number" then
            db().window = { point = point, relativePoint = relativePoint, x = x, y = y }
        end
    end)

    local title = f.TitleContainer and f.TitleContainer.TitleText
    if title then title:SetText("Pending tests") end
    f.Title = title

    local inset = f.Inset or f
    -- UIPanelScrollFrameTemplate: Blizzard_SharedXML/SecureScrollTemplates.xml:44
    local sok, scroll = pcall(CreateFrame, "ScrollFrame", nil, inset, "UIPanelScrollFrameTemplate")
    local parent = inset
    if sok and scroll then
        scroll:SetPoint("TOPLEFT", inset, "TOPLEFT", INSET_MARGIN, -INSET_MARGIN)
        scroll:SetPoint("BOTTOMRIGHT", inset, "BOTTOMRIGHT", -INSET_MARGIN - SCROLL_BAR_W, INSET_MARGIN)
        local child = CreateFrame("Frame", nil, scroll)
        child:SetSize(CONTENT_W, 10)
        scroll:SetScrollChild(child)
        f.Scroll = scroll
        f.Content = child
        parent = child
    end

    local entries = {}
    local previous
    local height = 0
    for i, t in ipairs(ns.tests) do
        local e = {}
        local function line(font, text)
            local fs = parent:CreateFontString(nil, "OVERLAY", font)
            if previous then
                -- a test's heading sits ENTRY_GAP below the test before it; its other lines
                -- LINE_GAP below the line above
                local gap = (e.Heading == nil) and ENTRY_GAP or LINE_GAP
                fs:SetPoint("TOPLEFT", previous, "BOTTOMLEFT", 0, -gap)
                height = height + gap
            else
                fs:SetPoint("TOPLEFT", parent, "TOPLEFT", 0, 0)
            end
            -- a fixed width, so the text wraps there and its height is known before it is drawn
            fs:SetWidth(CONTENT_W)
            fs:SetJustifyH("LEFT")
            fs:SetText(text)
            local h = fs.GetStringHeight and fs:GetStringHeight()
            height = height + (type(h) == "number" and h or 14)
            previous = fs
            return fs
        end
        e.Heading = line("GameFontNormal", t.name)
        e.Who = line("GameFontHighlight", t.who)
        e.Steps = line("GameFontHighlight", stepsText(t.steps))
        e.Saves = line("GameFontDisableSmall", t.saves)
        entries[i] = e
        previous = e.Saves
    end
    f.Entries = entries
    if f.Content then
        f.Content:SetHeight(math.max(height + INSET_MARGIN, 10))
        -- once drawn, measure the real extent: from the content's top to the last line's bottom
        local last = previous
        f:HookScript("OnShow", function()
            local top = f.Content.GetTop and f.Content:GetTop()
            local bottom = last and last.GetBottom and last:GetBottom()
            if type(top) == "number" and type(bottom) == "number" and top > bottom then
                f.Content:SetHeight(top - bottom + INSET_MARGIN)
            end
        end)
    end

    -- the count sits in the button bar along the bottom edge
    local count = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    count:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", 12, 8)
    count:SetText(countText(#ns.tests))
    f.Count = count

    f:Hide()
    return f
end

local function show()
    if not hasTests() then return false end
    if not frame then frame = build() end
    if not frame then return false end
    frame:Show()
    return true
end

local ev = CreateFrame("Frame")
ev:RegisterEvent("PLAYER_ENTERING_WORLD")
ev:SetScript("OnEvent", function(_, _, isInitialLogin, isReloadingUi)
    if isInitialLogin ~= true and isReloadingUi ~= true then return end
    show()
end)

SLASH_PROBEKIT1 = "/probekit"
SlashCmdList["PROBEKIT"] = function()
    if not show() then print("No tests pending.") end
end
