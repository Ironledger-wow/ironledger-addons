-- CaptureWalk (ADR 0377): the operator-facing front of CharacterTracker's capture walks.
--
-- CharacterTracker owns the walk engine (`CharacterTrackerWalkAPI`: start / pause / resume /
-- stop / state) and never starts one on its own. This addon registers walk "kinds" (today:
-- item tooltips), shows one status row per kind in a small window, and offers the Start /
-- Pause / Stop buttons, a `/walk` slash command and a minimap button.
--
-- The generated `ItemCatalog.lua` (loaded before this file, and absent on a fresh clone)
-- stages `CharacterTrackerItemCatalog[<client version>] = "id,id,..."`; a missing catalog just
-- makes the kind unavailable. `CaptureWalkDB` holds settings only (minimap angle, window
-- position): captured data stays in CharacterTrackerDB. Globals only, never the vararg addon
-- name.

-- issue #72: the real client assigns an addon's SavedVariables globals only AFTER its
-- files have finished executing, immediately before firing `ADDON_LOADED` -- so
-- `CaptureWalkDB` is still nil at THIS point in file load. This shell only keeps the
-- rest of the file (`createWindow()` below, run unconditionally at file load) from
-- indexing a nil global; it carries no data the client's own assignment doesn't
-- immediately overwrite. The minimapAngle default/repair -- the part that would
-- otherwise hide the actual saved value -- moves to the ADDON_LOADED handler near the
-- minimap button below, which re-applies this same table-shell guard to the REAL,
-- file-backed value.
CaptureWalkDB = type(CaptureWalkDB) == "table" and CaptureWalkDB or {}

CaptureWalk = { kinds = {}, ui = {} }

-- ── Registry and pure helpers ─────────────────────────────────────────────────
local SKIP_ORDER = {
    { "placeholder", "Placeholder never cleared" },
    { "spell",       "Spell not loaded" },
    { "unstable",    "Never stable" },
    { "no_tooltip",  "No tooltip" },
    { "not_found",   "Not on this server" },
    { "not_loaded",  "No answer" },
}

local STATE_TEXT = {
    idle = "Not started", running = "Running", paused = "Paused",
    paused_combat = "Paused (combat)", stopped = "Stopped", done = "Done",
    unavailable = "Unavailable on this client",
}

local function isActive(state)
    return state == "running" or state == "paused" or state == "paused_combat"
end

local function findKind(id)
    for _, kind in ipairs(CaptureWalk.kinds) do
        if kind.id == id then return kind end
    end
    return nil
end

-- A csv of ids as an array of positive integers: once each, first-seen order.
function CaptureWalk.parseList(csv)
    local out, seen = {}, {}
    if type(csv) ~= "string" then return out end
    for token in string.gmatch(csv, "[^,]+") do
        local n = tonumber(token)
        if n and n > 0 and n == math.floor(n) and not seen[n] then
            seen[n] = true
            out[#out + 1] = n
        end
    end
    return out
end

-- H:MM:SS, floored; anything that is not a finite non-negative number reads '--:--:--'.
function CaptureWalk.formatDuration(sec)
    if type(sec) ~= "number" or sec ~= sec or sec < 0 or sec == math.huge then
        return "--:--:--"
    end
    sec = math.floor(sec)
    return string.format("%d:%02d:%02d", math.floor(sec / 3600), math.floor(sec / 60) % 60, sec % 60)
end

-- Everything the window shows for one kind, as plain data (no frames).
function CaptureWalk.viewModel(id)
    local kind = findKind(id)
    if not kind then return nil end
    local version = GetBuildInfo()
    local s = kind.api.state()
    local available = type(kind.list(version)) == "string"
    local state = available and s.state or "unavailable"
    local skipped, skipText = {}, {}
    for _, pair in ipairs(SKIP_ORDER) do
        local n = (s.skipped and s.skipped[pair[1]]) or 0
        skipped[pair[1]] = n
        skipText[#skipText + 1] = { label = pair[2], count = n }
    end
    local active = isActive(state)
    local remaining, finished = s.remaining or 0, s.finished or 0
    local elapsed = s.activeSeconds or 0
    local eta = nil
    if state == "done" then
        eta = 0
    elseif active then
        if remaining == 0 and (s.total or 0) > 0 then
            eta = 0
        elseif finished > 0 and remaining > 0 then
            eta = remaining * elapsed / finished
        end
    end
    return {
        title = kind.title, available = available, state = state,
        stateText = STATE_TEXT[state] or "", alreadyStored = s.alreadyStored or 0,
        skipped = skipped, skipText = skipText, elapsed = elapsed, eta = eta,
        total = s.total or 0, captured = s.captured or 0, finished = finished,
        remaining = remaining,
        canStart = available and (state == "idle" or state == "stopped" or state == "done"),
        canPause = active, canStop = active,
        pauseLabel = state == "paused" and "Resume" or "Pause",
    }
end

-- ── Window ────────────────────────────────────────────────────────────────────
local ROW_HEIGHT = 200
local window
local refreshTicker = nil

local function setEnabled(button, flag)
    if flag then button:Enable() else button:Disable() end
end

function CaptureWalk.Refresh()
    for _, kind in ipairs(CaptureWalk.kinds) do
        local ui = CaptureWalk.ui[kind.id]
        local vm = CaptureWalk.viewModel(kind.id)
        if ui and vm then
            ui.stateText:SetText(vm.stateText)
            ui.alreadyText:SetText("Already stored: " .. vm.alreadyStored)
            local lines = {}
            for _, row in ipairs(vm.skipText) do
                lines[#lines + 1] = row.label .. ": " .. row.count
            end
            ui.skipsText:SetText(table.concat(lines, "\n"))
            ui.elapsedText:SetText("Elapsed: " .. CaptureWalk.formatDuration(vm.elapsed))
            ui.etaText:SetText("Time left: " .. CaptureWalk.formatDuration(vm.eta))
            setEnabled(ui.start, vm.canStart)
            setEnabled(ui.pause, vm.canPause)
            setEnabled(ui.stop, vm.canStop)
            ui.pause:SetText(vm.pauseLabel)
        end
    end
end

function CaptureWalk.startKind(id)
    local kind = findKind(id)
    if kind then
        local csv = kind.list((GetBuildInfo()))
        if type(csv) == "string" then
            kind.api.start(CaptureWalk.parseList(csv))
        end
    end
    CaptureWalk.Refresh()
end

function CaptureWalk.pauseKind(id)
    local kind = findKind(id)
    if kind then
        local state = kind.api.state().state
        if state == "paused" then
            kind.api.resume()
        elseif isActive(state) then
            kind.api.pause()
        end
    end
    CaptureWalk.Refresh()
end

function CaptureWalk.stopKind(id)
    local kind = findKind(id)
    if kind then kind.api.stop() end
    CaptureWalk.Refresh()
end

local function newText(parent, x, y, width)
    local fs = parent:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    fs:SetPoint("TOPLEFT", parent, "TOPLEFT", x, y)
    fs:SetJustifyH("LEFT")
    if width then fs:SetWidth(width) end
    return fs
end

local function newButton(parent, name, label, x, y, onClick)
    local b = CreateFrame("Button", name, parent, "UIPanelButtonTemplate")
    b:SetSize(76, 22)
    b:SetPoint("TOPLEFT", parent, "TOPLEFT", x, y)
    b:SetText(label)
    b:SetScript("OnClick", onClick)
    return b
end

-- One status row in the window for a registered kind.
local function buildRow(kind, index)
    local y0 = -34 - (index - 1) * ROW_HEIGHT
    local title = window:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    title:SetPoint("TOPLEFT", window, "TOPLEFT", 16, y0)
    title:SetText(kind.title)
    local id = kind.id
    CaptureWalk.ui[id] = {
        title = title,
        stateText = newText(window, 16, y0 - 18, 260),
        alreadyText = newText(window, 16, y0 - 34, 260),
        skipsText = newText(window, 16, y0 - 50, 260),
        elapsedText = newText(window, 16, y0 - 130, 260),
        etaText = newText(window, 16, y0 - 146, 260),
        start = newButton(window, "CaptureWalkStart_" .. id, "Start", 16, y0 - 168,
            function() CaptureWalk.startKind(id) end),
        pause = newButton(window, "CaptureWalkPause_" .. id, "Pause", 100, y0 - 168,
            function() CaptureWalk.pauseKind(id) end),
        stop = newButton(window, "CaptureWalkStop_" .. id, "Stop", 184, y0 - 168,
            function() CaptureWalk.stopKind(id) end),
    }
    window:SetHeight(50 + index * ROW_HEIGHT)
end

function CaptureWalk.register(kind)
    if type(kind) ~= "table" or type(kind.id) ~= "string" or kind.id == ""
        or type(kind.title) ~= "string" or type(kind.list) ~= "function"
        or type(kind.api) ~= "table" or findKind(kind.id) then
        return false
    end
    CaptureWalk.kinds[#CaptureWalk.kinds + 1] = kind
    buildRow(kind, #CaptureWalk.kinds)
    CaptureWalk.Refresh()
    return true
end

local function stopRefreshTicker()
    if refreshTicker then refreshTicker:Cancel(); refreshTicker = nil end
end

local function createWindow()
    local ok, frame = pcall(CreateFrame, "Frame", "CaptureWalkFrame", UIParent,
        "BasicFrameTemplateWithInset")
    if not ok then frame = CreateFrame("Frame", "CaptureWalkFrame", UIParent) end
    frame:SetSize(300, 250)
    local saved = CaptureWalkDB.window
    if type(saved) == "table" and saved.point then
        frame:SetPoint(saved.point, UIParent, saved.relativePoint or saved.point,
            saved.x or 0, saved.y or 0)
    else
        frame:SetPoint("CENTER", UIParent, "CENTER", 0, 0)
    end
    frame:SetMovable(true)
    frame:EnableMouse(true)
    frame:RegisterForDrag("LeftButton")
    frame:SetFrameStrata("DIALOG")
    local heading = frame:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    heading:SetPoint("TOP", frame, "TOP", 0, -6)
    heading:SetText("Capture Walk")
    frame:Hide()
    frame:SetScript("OnDragStart", function(self) self:StartMoving() end)
    frame:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, relativePoint, x, y = self:GetPoint(1)
        if point then
            CaptureWalkDB.window = { point = point, relativePoint = relativePoint, x = x, y = y }
        end
    end)
    frame:SetScript("OnShow", function()
        stopRefreshTicker()
        CaptureWalk.Refresh()
        refreshTicker = C_Timer.NewTicker(0.5, CaptureWalk.Refresh)
    end)
    frame:SetScript("OnHide", stopRefreshTicker)
    return frame
end

local function toggleWindow()
    if window:IsShown() then window:Hide() else window:Show() end
end

window = createWindow()

SLASH_CAPTUREWALK1 = "/walk"
SlashCmdList["CAPTUREWALK"] = toggleWindow

-- ── Minimap button ────────────────────────────────────────────────────────────
local mapButton = CreateFrame("Button", "CaptureWalkMinimapButton", Minimap)
mapButton:SetSize(31, 31)
mapButton:SetFrameStrata("MEDIUM")
mapButton:SetFrameLevel(8)
local mapIcon = mapButton:CreateTexture(nil, "ARTWORK")
mapIcon:SetTexture("Interface\\Icons\\INV_Misc_Note_01")
mapIcon:SetPoint("CENTER", mapButton, "CENTER", 0, 0)
mapIcon:SetSize(20, 20)
mapButton:SetHighlightTexture("Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight")

local function placeMapButton(angle)
    local radius = Minimap:GetWidth() / 2 + 10
    local rad = math.rad(angle)
    mapButton:ClearAllPoints()
    mapButton:SetPoint("CENTER", Minimap, "CENTER", math.cos(rad) * radius, math.sin(rad) * radius)
end

local atan2 = math.atan2 or math.atan
local dragAngle = nil
mapButton:RegisterForDrag("LeftButton")
mapButton:SetScript("OnDragStart", function(self)
    self:SetScript("OnUpdate", function()
        local cx, cy = Minimap:GetCenter()
        local mx, my = GetCursorPosition()
        local scale = Minimap:GetEffectiveScale()
        if not (cx and cy and mx and my and scale and scale > 0) then return end
        mx, my = mx / scale, my / scale
        dragAngle = math.deg(atan2(my - cy, mx - cx)) % 360
        placeMapButton(dragAngle)
    end)
end)
mapButton:SetScript("OnDragStop", function(self)
    self:SetScript("OnUpdate", nil)
    if dragAngle then CaptureWalkDB.minimapAngle = dragAngle end
end)
mapButton:SetScript("OnClick", toggleWindow)
mapButton:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_LEFT")
    GameTooltip:SetText("Capture Walk")
    local any = false
    for _, kind in ipairs(CaptureWalk.kinds) do
        local vm = CaptureWalk.viewModel(kind.id)
        if vm and isActive(vm.state) then
            any = true
            GameTooltip:AddLine(string.format("%s: %s, %d of %d", vm.title, vm.stateText,
                vm.finished, vm.total))
        end
    end
    if not any then GameTooltip:AddLine("No walk running") end
    GameTooltip:Show()
end)
mapButton:SetScript("OnLeave", function() GameTooltip:Hide() end)

-- issue #72: `CaptureWalkDB.minimapAngle` is still nil/absent at file-load time (the
-- real client assigns an addon's SavedVariables globals only AFTER its files finish
-- executing, immediately before firing `ADDON_LOADED`) -- so a top-level
-- `placeMapButton(CaptureWalkDB.minimapAngle)` here would always place the button at
-- the hardcoded default, never the saved angle. CaptureWalk's own toc declares
-- `## Dependencies: CharacterTracker`, so CharacterTracker has always finished loading
-- (and fired its own ADDON_LOADED already) by the time this frame is even created --
-- the first ADDON_LOADED this frame ever observes is therefore always this addon's own
-- load, with no addon-name check needed. Unregisters itself right after, so the saved
-- angle is read and the shell repaired exactly once.
local capturewalkLoadFrame = CreateFrame("Frame")
capturewalkLoadFrame:RegisterEvent("ADDON_LOADED")
capturewalkLoadFrame:SetScript("OnEvent", function(self)
    CaptureWalkDB = type(CaptureWalkDB) == "table" and CaptureWalkDB or {}
    if type(CaptureWalkDB.minimapAngle) ~= "number" then CaptureWalkDB.minimapAngle = 225 end
    placeMapButton(CaptureWalkDB.minimapAngle)
    self:UnregisterEvent("ADDON_LOADED")
end)

-- ── Built-in kind: item tooltips ──────────────────────────────────────────────
CaptureWalk.register({
    id = "item_tooltips",
    title = "Item tooltips",
    list = function(version)
        local catalog = CharacterTrackerItemCatalog
        if type(catalog) ~= "table" then return nil end
        local csv = catalog[version]
        if type(csv) == "string" then return csv end
        return nil
    end,
    api = CharacterTrackerWalkAPI,
})
