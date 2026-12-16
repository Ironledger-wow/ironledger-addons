-- Ironledger_Walk (ADRs 0377, 0382): walks what the game is at a build, from a small window.
--
-- Ironledger_Walk owns its walks end to end (ADR 0382 D2): the engine and the walk kinds live in
-- Walks.lua, every kind's records land in `Ironledger_WalkDB.walks[kind]` and a finished walk's
-- receipt in `Ironledger_WalkDB.receipts[kind]`. This file is the registry and the window: one
-- status row per kind, the Start / Pause / Stop buttons, a `/walk` slash command, a minimap
-- button, the freshness of each kind and the terminal steps. It depends on no other addon.
--
-- Globals only, never the vararg addon name.

-- issue #72: the real client assigns an addon's SavedVariables globals only AFTER its
-- files have finished executing, immediately before firing `ADDON_LOADED` -- so
-- `Ironledger_WalkDB` is still nil at THIS point in file load. This shell only keeps the
-- rest of the file (`createWindow()` below, run unconditionally at file load) from
-- indexing a nil global; it carries no data the client's own assignment doesn't
-- immediately overwrite. The minimapAngle default/repair -- the part that would
-- otherwise hide the actual saved value -- moves to the ADDON_LOADED handler near the
-- minimap button below, which re-applies this same table-shell guard to the REAL,
-- file-backed value.
Ironledger_WalkDB = type(Ironledger_WalkDB) == "table" and Ironledger_WalkDB or {}

Ironledger_Walk = { kinds = {}, ui = {} }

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
    no_answer = "No answer from this client",
}

local function isActive(state)
    return state == "running" or state == "paused" or state == "paused_combat"
end

-- A native kind gets the compact row; a kind that counts its skips by reason
-- (`skipCounts`) gets the row that lists them.
local function compactRow(kind)
    return kind.native and not kind.skipCounts
end

-- The controls a kind answers to: a foreign `api`, or the native engine's own controls.
local function controls(kind)
    return kind.api or kind.engine
end

local function findKind(id)
    for _, kind in ipairs(Ironledger_Walk.kinds) do
        if kind.id == id then return kind end
    end
    return nil
end

-- A csv of ids as an array of positive integers: once each, first-seen order.
function Ironledger_Walk.parseList(csv)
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
function Ironledger_Walk.formatDuration(sec)
    if type(sec) ~= "number" or sec ~= sec or sec < 0 or sec == math.huge then
        return "--:--:--"
    end
    sec = math.floor(sec)
    return string.format("%d:%02d:%02d", math.floor(sec / 3600), math.floor(sec / 60) % 60, sec % 60)
end

-- Everything the window shows for one kind, as plain data (no frames).
function Ironledger_Walk.viewModel(id)
    local kind = findKind(id)
    if not kind then return nil end
    local version = GetBuildInfo()
    local s = controls(kind).state()
    local available = type(kind.list(version)) == "string"
    local state = available and s.state or "unavailable"
    local skipped, skipText = {}, {}
    for _, pair in ipairs(SKIP_ORDER) do
        local n = (s.skipped and s.skipped[pair[1]]) or 0
        skipped[pair[1]] = n
        skipText[#skipText + 1] = { label = pair[2], count = n }
    end
    local active = isActive(state)
    local otherActive = false
    for _, other in ipairs(Ironledger_Walk.kinds) do
        if other ~= kind then
            local ok, os = pcall(controls(other).state)
            if ok and type(os) == "table" and isActive(os.state) then otherActive = true end
        end
    end
    local fresh = Ironledger_Walk.freshness(kind, available)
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
        stateText = (state == "unavailable" and kind.unavailableText)
            or (state == "running" and s.noAnswer
                and string.format("No answer yet (id %d)", s.lastId or 0))
            or STATE_TEXT[state] or "",
        alreadyStored = s.alreadyStored or 0,
        skipped = skipped, skipText = skipText, elapsed = elapsed, eta = eta,
        total = s.total or 0, captured = s.captured or 0, finished = finished,
        remaining = remaining,
        fresh = fresh, freshText = Ironledger_Walk.FRESH_TEXT[fresh] or "", native = kind.native,
        canStart = available and not otherActive
            and (state == "idle" or state == "stopped" or state == "done"
                or state == "no_answer"),
        canPause = active, canStop = active,
        pauseLabel = state == "paused" and "Resume" or "Pause",
    }
end

-- ── Freshness (ADR 0382 D5/D6) ────────────────────────────────────────────────
-- current: a finished walk on this build at this shape; out_of_date: a finished walk on
-- another build or shape; incomplete: started on this build at this shape, not finished;
-- never: no finished walk at all. Only a finished walk counts as current.
Ironledger_Walk.FRESH_TEXT = {
    current = "Current for this build", out_of_date = "Out of date: new build",
    incomplete = "Not finished on this build", never = "Never walked",
    unavailable = "",
}

-- The same two colours the Run in terminal section uses: green when current, orange when
-- something needs running.
local COLOUR_CURRENT, COLOUR_STALE = "|cff33ff33", "|cffff8800"
Ironledger_Walk.FRESH_COLOUR = {
    current = COLOUR_CURRENT, out_of_date = COLOUR_STALE, incomplete = COLOUR_STALE,
    never = COLOUR_STALE, unavailable = "",
}

local function currentBuild()
    local version, build = GetBuildInfo()
    return tostring(version) .. "." .. tostring(build)
end

function Ironledger_Walk.freshness(kind, available)
    if not available then return "unavailable" end
    local receipts = type(Ironledger_WalkDB.receipts) == "table" and Ironledger_WalkDB.receipts or {}
    local r = receipts[kind.id]
    local build = currentBuild()
    if type(r) == "table" and r.build == build and r.shape == kind.shape then
        return "current"
    end
    local walks = type(Ironledger_WalkDB.walks) == "table" and Ironledger_WalkDB.walks or {}
    local w = walks[kind.id]
    if type(w) == "table" and w.build == build and w.shape == kind.shape then
        return "incomplete"
    end
    if type(r) == "table" then return "out_of_date" end
    return "never"
end

-- ── Window ────────────────────────────────────────────────────────────────────
local ROW_HEIGHT = 200
local window
local refreshTicker = nil

local function setEnabled(button, flag)
    if flag then button:Enable() else button:Disable() end
end

function Ironledger_Walk.Refresh()
    for _, kind in ipairs(Ironledger_Walk.kinds) do
        local ui = Ironledger_Walk.ui[kind.id]
        local vm = Ironledger_Walk.viewModel(kind.id)
        if ui and vm then
            local stateLine = vm.stateText
            if vm.freshText ~= "" then
                stateLine = stateLine .. "  |  " .. Ironledger_Walk.FRESH_COLOUR[vm.fresh]
                    .. vm.freshText .. "|r"
            end
            ui.stateText:SetText(stateLine)
            if compactRow(kind) then
                ui.alreadyText:SetText("Stored on this build: " .. vm.alreadyStored)
            else
                ui.alreadyText:SetText("Already stored: " .. vm.alreadyStored)
                local lines = {}
                for _, row in ipairs(vm.skipText) do
                    lines[#lines + 1] = row.label .. ": " .. row.count
                end
                ui.skipsText:SetText(table.concat(lines, "\n"))
            end
            -- The read progress is the client's own coloured bar while a walk is active (ADR
            -- 0629); the stored-on-this-build line takes its place while it is not.
            if isActive(vm.state) then
                local p = 0
                if vm.total > 0 then p = math.min(1, math.max(0, vm.finished / vm.total)) end
                ui.bar:SetFillPercent(p)
                ui.bar:SetText(string.format("%d of %d", vm.finished, vm.total))
                ui.storedText:SetText("Stored " .. vm.captured)
                ui.bar:Show()
                ui.storedText:Show()
                ui.alreadyText:Hide()
            else
                ui.bar:Hide()
                ui.storedText:Hide()
                ui.alreadyText:Show()
            end
            ui.elapsedText:SetText("Elapsed: " .. Ironledger_Walk.formatDuration(vm.elapsed))
            ui.etaText:SetText("Time left: " .. Ironledger_Walk.formatDuration(vm.eta))
            setEnabled(ui.start, vm.canStart)
            setEnabled(ui.pause, vm.canPause)
            setEnabled(ui.stop, vm.canStop)
            ui.pause:SetText(vm.pauseLabel)
        end
    end
end

function Ironledger_Walk.startKind(id)
    local kind = findKind(id)
    if kind then
        local csv = kind.list((GetBuildInfo()))
        if type(csv) == "string" then
            controls(kind).start(Ironledger_Walk.parseList(csv))
        end
    end
    Ironledger_Walk.Refresh()
end

function Ironledger_Walk.pauseKind(id)
    local kind = findKind(id)
    if kind then
        local api = controls(kind)
        local state = api.state().state
        if state == "paused" then
            api.resume()
        elseif isActive(state) then
            api.pause()
        end
    end
    Ironledger_Walk.Refresh()
end

function Ironledger_Walk.stopKind(id)
    local kind = findKind(id)
    if kind then controls(kind).stop() end
    Ironledger_Walk.Refresh()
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

-- The rows, headings and command boxes live in the template's Inset (ADR 0629). Its top edge
-- is 60 below the frame top (PANEL_INSET_ATTIC_OFFSET, -60) and, with the button bar hidden,
-- its bottom edge is 4 above the frame bottom (PANEL_INSET_BOTTOM_OFFSET), both in
-- Blizzard_SharedXML/Mainline/SharedUIPanelTemplates.lua:6,9.
local INSET_TOP, INSET_BOTTOM = 60, 4
-- The gap between the Inset's edge and the first / last widget (the setup window's
-- INSET_MARGIN in addons/Ironledger_Capture/SetupChecklist.lua).
local INSET_MARGIN = 10

-- The read-progress bar: the client's ColoredProgressBarTemplate
-- (Blizzard_SharedXML/Mainline/ColoredProgressBar.xml, ColoredProgressBarMixin), built blue.
local function newBar(parent, x, y)
    local bar = CreateFrame("Frame", nil, parent, "ColoredProgressBarTemplate")
    bar:SetSize(160, 16)
    bar:SetPoint("TOPLEFT", parent, "TOPLEFT", x, y)
    bar:SetFillTextureByColorType(ColoredProgressBarMixin.ColorType.Blue)
    bar:Hide()
    return bar
end

-- One status row in the window for a registered kind (`compactRow` picks its layout).
local NATIVE_ROW_HEIGHT = 96
local nextRowY = -INSET_MARGIN
local function fitWindow()
    window:SetHeight(INSET_TOP - nextRowY + INSET_MARGIN + INSET_BOTTOM)
end

local function buildRow(kind, index)
    local y0 = nextRowY
    local inset = window.Inset
    local title = inset:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    title:SetPoint("TOPLEFT", inset, "TOPLEFT", 16, y0)
    title:SetText(kind.title)
    local id = kind.id
    if compactRow(kind) then
        Ironledger_Walk.ui[id] = {
            title = title,
            stateText = newText(inset, 16, y0 - 18, 300),
            alreadyText = newText(inset, 16, y0 - 34, 300),
            storedText = newText(inset, 184, y0 - 36, 120),
            bar = newBar(inset, 16, y0 - 34),
            elapsedText = newText(inset, 16, y0 - 50, 140),
            etaText = newText(inset, 160, y0 - 50, 140),
            start = newButton(inset, "Ironledger_WalkStart_" .. id, "Start", 16, y0 - 68,
                function() Ironledger_Walk.startKind(id) end),
            pause = newButton(inset, "Ironledger_WalkPause_" .. id, "Pause", 100, y0 - 68,
                function() Ironledger_Walk.pauseKind(id) end),
            stop = newButton(inset, "Ironledger_WalkStop_" .. id, "Stop", 184, y0 - 68,
                function() Ironledger_Walk.stopKind(id) end),
        }
        Ironledger_Walk.ui[id].storedText:Hide()
        nextRowY = y0 - NATIVE_ROW_HEIGHT
        fitWindow()
        return
    end
    Ironledger_Walk.ui[id] = {
        title = title,
        stateText = newText(inset, 16, y0 - 18, 260),
        alreadyText = newText(inset, 16, y0 - 34, 260),
        storedText = newText(inset, 184, y0 - 36, 120),
        bar = newBar(inset, 16, y0 - 34),
        skipsText = newText(inset, 16, y0 - 50, 260),
        elapsedText = newText(inset, 16, y0 - 130, 260),
        etaText = newText(inset, 16, y0 - 146, 260),
        start = newButton(inset, "Ironledger_WalkStart_" .. id, "Start", 16, y0 - 168,
            function() Ironledger_Walk.startKind(id) end),
        pause = newButton(inset, "Ironledger_WalkPause_" .. id, "Pause", 100, y0 - 168,
            function() Ironledger_Walk.pauseKind(id) end),
        stop = newButton(inset, "Ironledger_WalkStop_" .. id, "Stop", 184, y0 - 168,
            function() Ironledger_Walk.stopKind(id) end),
    }
    Ironledger_Walk.ui[id].storedText:Hide()
    nextRowY = y0 - ROW_HEIGHT
    fitWindow()
end

-- A kind is { id, title, list(version) -> csv or nil, and its controls }: a foreign `api`
-- table, or, for a native kind (`native = true`), the engine's own `engine` table. Both answer
-- start(ids) / pause() / resume() / stop() / state().
function Ironledger_Walk.register(kind)
    if type(kind) ~= "table" or type(kind.id) ~= "string" or kind.id == ""
        or type(kind.title) ~= "string" or type(kind.list) ~= "function"
        or not (type(kind.api) == "table"
                or (kind.native == true and type(kind.engine) == "table"))
        or findKind(kind.id) then
        return false
    end
    Ironledger_Walk.kinds[#Ironledger_Walk.kinds + 1] = kind
    buildRow(kind, #Ironledger_Walk.kinds)
    Ironledger_Walk.Refresh()
    return true
end

-- ── Terminal steps (ADR 0382) ─────────────────────────────────────────────────
-- Per-build work that cannot run in game. The generated HostSteps.lua (ironledger.ingest.client.host_steps)
-- names each step, its command and the build it last ran at, keyed by product code; the
-- window lists them under the walks and says which to run. The file is read when the addon
-- loads, so a step run in the terminal reads as current after a /reload.
Ironledger_Walk.hostSteps = {}

-- A step that follows addons (ADR 0427 D4) is judged by what the client reports for each
-- followed addon, never by the running build: Not installed, then Cannot be read, then Never
-- run (no addon has a recorded version), then Out of date, else Current. A client without
-- the C_AddOns calls cannot be asked, so it reads as Cannot be read.
local function addonStepStatus(addons)
    local api = C_AddOns
    local exists = type(api) == "table" and api.DoesAddOnExist
    local metadata = type(api) == "table" and api.GetAddOnMetadata
    local installed, unreadable, recorded, differs = true, false, false, false
    for _, addon in ipairs(addons) do
        local ok, found = false, nil
        if exists then ok, found = pcall(exists, addon.name) end
        if not (ok and found) then
            installed = false
        else
            local version
            if metadata then
                local okMeta, value = pcall(metadata, addon.name, "Version")
                if okMeta then version = value end
            end
            if type(version) ~= "string" or version == "" then
                unreadable = true
            elseif addon.version ~= version then
                differs = true
            end
        end
        if addon.version then recorded = true end
    end
    if not exists then
        return "Cannot be read", false
    end
    if not installed then return "Not installed", false end
    if unreadable then return "Cannot be read", false end
    if not recorded then return "Never run", true end
    if differs then return "Out of date", true end
    return "Current", false
end

-- A shown command is a read-only EditBox (ADR 0441): one click selects it whole, Ctrl+C copies
-- it, and focus is released right after so the game takes keys again. A field on Ironledger_Walk,
-- not a local, to stay clear of the main chunk's local limit.
Ironledger_Walk.commandBoxes = {}

-- How far the row after a command box moves down: room for two lines, as always, or the box's
-- own height when its command wraps to more. The client grows a multi-line box to fit its
-- wrapped text when it draws it, by its own line breaks (ironledger-addons #26), so the height is
-- the box's own, read again each time the rows are laid out. A grown box's text runs to its
-- bottom, so the next row starts below the border art (5 px outside the box, newCommandBox) and a
-- gap, not below the box itself (#29). A two-line box keeps the pitch it always had.
local COMMAND_WIDTH = 292
local TWO_LINE_HEIGHT, TWO_LINE_PITCH = 24, 26
local BOX_BORDER, BOX_GAP = 5, 4
function Ironledger_Walk.commandPitch(box)
    local height = box:GetHeight()
    if height <= TWO_LINE_HEIGHT then return TWO_LINE_PITCH end
    return height + BOX_BORDER + BOX_GAP
end

-- A new box starts two lines tall; when the client grows it, the host steps are laid out again
-- (Ironledger_Walk.layoutHostSteps).
function Ironledger_Walk.newCommandBox(x, y, command)
    local box = CreateFrame("EditBox", nil, window.Inset)
    box:SetMultiLine(true)
    box:SetAutoFocus(false)
    box:SetFontObject(GameFontHighlightSmall)
    box:SetTextColor(0.667, 0.667, 0.667)
    box:SetText(command)
    box:SetPoint("TOPLEFT", window.Inset, "TOPLEFT", x, y)
    box:SetWidth(COMMAND_WIDTH)
    box:SetHeight(24)
    -- The input-box frame art the client's InputScrollFrameTemplate draws
    -- (Blizzard_SharedXML/Shared/InputBox/InputBoxTemplates.xml:72): four corners, four edges and
    -- the middle fill, laid out around the box.
    local function border(piece)
        local t = box:CreateTexture(nil, "BACKGROUND")
        t:SetTexture("Interface\\Common\\Common-Input-Border-" .. piece)
        return t
    end
    local tl, tr, bl, br = border("TL"), border("TR"), border("BL"), border("BR")
    local top, bottom, left, right, mid = border("T"), border("B"), border("L"), border("R"), border("M")
    tl:SetSize(8, 8); tl:SetPoint("TOPLEFT", box, "TOPLEFT", -5, 5)
    tr:SetSize(8, 8); tr:SetPoint("TOPRIGHT", box, "TOPRIGHT", 5, 5)
    bl:SetSize(8, 8); bl:SetPoint("BOTTOMLEFT", box, "BOTTOMLEFT", -5, -5)
    br:SetSize(8, 8); br:SetPoint("BOTTOMRIGHT", box, "BOTTOMRIGHT", 5, -5)
    top:SetPoint("TOPLEFT", tl, "TOPRIGHT"); top:SetPoint("BOTTOMRIGHT", tr, "BOTTOMLEFT")
    bottom:SetPoint("TOPLEFT", bl, "TOPRIGHT"); bottom:SetPoint("BOTTOMRIGHT", br, "BOTTOMLEFT")
    left:SetPoint("TOPLEFT", tl, "BOTTOMLEFT"); left:SetPoint("BOTTOMRIGHT", bl, "TOPRIGHT")
    right:SetPoint("TOPLEFT", tr, "BOTTOMLEFT"); right:SetPoint("BOTTOMRIGHT", br, "TOPRIGHT")
    mid:SetPoint("TOPLEFT", tl, "BOTTOMRIGHT"); mid:SetPoint("BOTTOMRIGHT", br, "TOPLEFT")
    box:SetScript("OnEditFocusGained", function(self) self:HighlightText() end)
    box:SetScript("OnMouseUp", function(self) self:HighlightText() end)
    box:SetScript("OnEditFocusLost", function(self) self:HighlightText(0, 0) end)
    -- Read-only (D3): a typed change is undone; a change the addon makes is left alone.
    box:SetScript("OnTextChanged", function(self, userInput)
        if userInput == true then
            self:SetText(command)
            self:HighlightText()
        end
    end)
    box:SetScript("OnEscapePressed", function(self) self:ClearFocus() end)
    box:SetScript("OnKeyDown", function(self, key)
        if key == "C" and IsControlKeyDown() then
            C_Timer.After(0, function() self:ClearFocus() end)
        end
    end)
    box:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:SetText("Click, then press Ctrl+C to copy")
        GameTooltip:Show()
    end)
    box:SetScript("OnLeave", function() GameTooltip:Hide() end)
    box:SetScript("OnSizeChanged", function() Ironledger_Walk.layoutHostSteps() end)
    Ironledger_Walk.commandBoxes[#Ironledger_Walk.commandBoxes + 1] = box
    return box
end

function Ironledger_Walk.buildHostSteps()
    local catalog = Ironledger_WalkHostSteps
    -- The client's own product code (agentUID) names its entry; a client that cannot
    -- answer, or has no entry, shows nothing.
    local product
    if type(GetCVar) == "function" then
        local okCvar, value = pcall(GetCVar, "agentUID")
        if okCvar and type(value) == "string" and value ~= "" then product = value end
    end
    local entry = type(catalog) == "table" and product and catalog[product] or nil
    if type(entry) ~= "table" or type(entry.steps) ~= "table" then return end
    local build = currentBuild()
    local inset = window.Inset
    -- Each row in order: what it is, its x, and how far the next row moves down (a box: its pitch).
    local rows = {}
    local function add(region, x, step) rows[#rows + 1] = { region = region, x = x, step = step } end
    local heading = inset:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    heading:SetText("Run in terminal")
    add(heading, 16, 18)
    if type(entry.all) == "string" then
        local all = newText(inset, 16, 0, 300)
        all:SetText("All that are not current:")
        add(all, 16, 14)
        add(Ironledger_Walk.newCommandBox(24, 0, entry.all), 24, "box")
    end
    for _, step in ipairs(entry.steps) do
        local current, label, showCommand
        if type(step.addons) == "table" and #step.addons > 0 then
            label, showCommand = addonStepStatus(step.addons)
            current = label == "Current"
        else
            current = step.build == build
            label = current and "Current" or (step.build and "Out of date" or "Never run")
            showCommand = not current
        end
        local status = (current and COLOUR_CURRENT or COLOUR_STALE) .. label .. "|r"
        local line = newText(inset, 16, 0, 300)
        line:SetText(step.title .. ": " .. status)
        add(line, 16, 14)
        if showCommand then
            add(Ironledger_Walk.newCommandBox(24, 0, step.command), 24, "box")
        end
        Ironledger_Walk.hostSteps[#Ironledger_Walk.hostSteps + 1] = { title = step.title, current = current }
    end
    Ironledger_Walk.hostStepLayout = { top = nextRowY, rows = rows }
    Ironledger_Walk.layoutHostSteps()
end

-- Places the host steps' rows from the top down, each box by its height now, then fits the window
-- to them. Run when they are built, and again whenever the client resizes a box.
function Ironledger_Walk.layoutHostSteps()
    local layout = Ironledger_Walk.hostStepLayout
    if not layout then return end
    local y = layout.top
    for _, row in ipairs(layout.rows) do
        row.region:ClearAllPoints()
        row.region:SetPoint("TOPLEFT", window.Inset, "TOPLEFT", row.x, y)
        if row.step == "box" then
            y = y - Ironledger_Walk.commandPitch(row.region)
        else
            y = y - row.step
        end
    end
    nextRowY = y - 8
    fitWindow()
end

local function stopRefreshTicker()
    if refreshTicker then refreshTicker:Cancel(); refreshTicker = nil end
end

local function createWindow()
    -- The client's own framed window (ADR 0629): ButtonFrameTemplate,
    -- Blizzard_SharedXML/Mainline/SharedUIPanelTemplates.xml:711. It brings the portrait, the
    -- title container, the corner close button and the Inset the rows live in. Forever is the
    -- only client, so there is no fallback frame.
    local frame = CreateFrame("Frame", "Ironledger_WalkFrame", UIParent, "ButtonFrameTemplate")
    frame:SetSize(338, 250)
    -- the title is the template's own TitleContainer.TitleText (PortraitFrameMixin has no SetTitle)
    frame.TitleContainer.TitleText:SetText("Ironledger Walk")
    frame:SetPortraitToAsset("Interface\\Icons\\INV_Misc_Note_01")
    -- no button bar: the Inset runs to the frame's bottom edge
    ButtonFrameTemplate_HideButtonBar(frame)
    local saved = Ironledger_WalkDB.window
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
    -- #28: drawn above any other window when shown or clicked, children included (toplevel:
    -- the client raises it on a click; Raise on show, as Blizzard's own frames do, e.g.
    -- CinematicsMenu.lua:87). Two DIALOG windows at one level otherwise draw interleaved.
    frame:SetToplevel(true)
    frame:Hide()
    frame:SetScript("OnDragStart", function(self) self:StartMoving() end)
    frame:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, relativePoint, x, y = self:GetPoint(1)
        if point then
            Ironledger_WalkDB.window = { point = point, relativePoint = relativePoint, x = x, y = y }
        end
    end)
    frame:SetScript("OnShow", function(self)
        self:Raise()
        stopRefreshTicker()
        Ironledger_Walk.Refresh()
        refreshTicker = C_Timer.NewTicker(0.5, Ironledger_Walk.Refresh)
    end)
    frame:SetScript("OnHide", function()
        stopRefreshTicker()
        for _, box in ipairs(Ironledger_Walk.commandBoxes) do box:ClearFocus() end
    end)
    return frame
end

local function toggleWindow()
    if window:IsShown() then window:Hide() else window:Show() end
end

window = createWindow()

SLASH_IRONLEDGER_WALK1 = "/walk"
SlashCmdList["IRONLEDGER_WALK"] = toggleWindow

-- ── Minimap button (ADR 0639 D6: LibMinimapButton-1.0 owns the placement and the drag) ──
local mapButton = LibStub("LibMinimapButton-1.0"):New("Ironledger_WalkMinimapButton", {
    icon = "Interface\\Icons\\INV_Misc_Note_01",
    onClick = toggleWindow,
    getDB = function() return Ironledger_WalkDB end,
    key = "minimapAngle",
    default = 225,
    tooltip = function()
        GameTooltip:SetText("Ironledger Walk")
        local any = false
        for _, kind in ipairs(Ironledger_Walk.kinds) do
            local vm = Ironledger_Walk.viewModel(kind.id)
            if vm and isActive(vm.state) then
                any = true
                GameTooltip:AddLine(string.format("%s: %s, %d of %d", vm.title, vm.stateText,
                    vm.finished, vm.total))
            end
        end
        if not any then GameTooltip:AddLine("No walk running") end
    end,
})

-- issue #72: `Ironledger_WalkDB.minimapAngle` is still nil/absent at file-load time (the
-- real client assigns an addon's SavedVariables globals only AFTER its files finish
-- executing, immediately before firing `ADDON_LOADED`) -- so a top-level
-- `mapButton:Place()` here would always place the button at
-- the hardcoded default, never the saved angle. Ironledger_Walk depends on no other addon (ADR
-- 0382 D2), so another addon's ADDON_LOADED may arrive first: the handler waits for its own
-- name, then unregisters itself, so the saved angle is read and the shell repaired exactly
-- once. Every kind (Walks.lua registers them) exists by then.
local ironledgerWalkLoadFrame = CreateFrame("Frame")
ironledgerWalkLoadFrame:RegisterEvent("ADDON_LOADED")
ironledgerWalkLoadFrame:SetScript("OnEvent", function(self, _, name)
    if name ~= "Ironledger_Walk" then return end
    Ironledger_WalkDB = type(Ironledger_WalkDB) == "table" and Ironledger_WalkDB or {}
    if type(Ironledger_WalkDB.minimapAngle) ~= "number" then Ironledger_WalkDB.minimapAngle = 225 end
    -- A walk kind that no longer exists (the retired Recipes walk) leaves no data behind.
    for _, section in ipairs({ "walks", "receipts" }) do
        local t = Ironledger_WalkDB[section]
        if type(t) == "table" then
            for id in pairs(t) do
                if not findKind(id) then t[id] = nil end
            end
        end
    end
    mapButton:Place()
    self:UnregisterEvent("ADDON_LOADED")
end)

-- ── Open at login when a walk is not current (ADR 0382 D7) ───────────────────
-- Runs once, after the login UI settles. Never starts a walk.
local loginFrame = CreateFrame("Frame")
loginFrame:RegisterEvent("PLAYER_ENTERING_WORLD")
loginFrame:SetScript("OnEvent", function(self, _, isInitialLogin, isReloadingUi)
    self:UnregisterEvent("PLAYER_ENTERING_WORLD")
    C_Timer.After(3, function()
        local stale = {}
        for _, kind in ipairs(Ironledger_Walk.kinds) do
            local vm = Ironledger_Walk.viewModel(kind.id)
            if vm and vm.available and vm.fresh ~= "current" then
                stale[#stale + 1] = kind.title
            end
        end
        for _, step in ipairs(Ironledger_Walk.hostSteps) do
            if not step.current then stale[#stale + 1] = step.title .. " (terminal)" end
        end
        if #stale > 0 then
            window:Show()
            print("|cff33ff99Ironledger Walk:|r not current for this build: " .. table.concat(stale, ", "))
        end
    end)
end)
