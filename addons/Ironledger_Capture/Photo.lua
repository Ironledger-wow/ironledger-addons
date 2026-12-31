-- Ironledger_Capture photo button (ADR 0628).
--
-- A camera button on the client's character window photographs the character IN GAME: one press
-- covers the screen with a black overlay (the race's character-select scene behind, when the race
-- has one), draws the character's own model, and calls the client's Screenshot() twice, a head
-- shot and then a full-body shot. Each answered shot appends one row to the character entry's
-- ["photos"] ledger (append-only, absent until the first success):
--     {kind = "head" | "body", press = <head call's time()>, ts = <this call's time()>,
--      rect = {x =, y =, w =, h =}}
-- `rect` is the player model's rect over the overlay's, as raw fractions with the origin at the
-- bottom left (GetRect's), the crop the host-side ingest cuts out of the client's screenshot
-- file, matched to this row by `ts` (the file name carries the second the call was made).
--
-- The addon calls display APIs and Screenshot() only: no SetCVar, no gameplay call. Client facts
-- this file leans on (build 1.60.1.70338 UI source, Blizzard_APIDocumentationGenerated):
--   * PlayerModel:SetUnit / :SetPortraitZoom  FrameAPICharacterModelBaseDocumentation.lua:219,240
--   * Model:SetModel(asset)                   SimpleModelAPIDocumentation.lua:574
--   * Screenshot()                            ClientDocumentation.lua:95
--   * SCREENSHOT_SUCCEEDED / SCREENSHOT_FAILED  Blizzard_ActionStatus/Classic/ActionStatus.lua:5
--   * CharacterFrame exists at login on Forever (Blizzard_UIPanels_Game.toc:47 loads it eagerly)

local _, ns = ...

-- ChrRaces.SelectScreenFileDataID by race id (the creation screen's own scene for the race).
-- Mirrors backend/ironledger/seeds/race_select_scenes.json (a test pins the two equal). Looked up by the race
-- id only (UnitRace's third return); the token is shared by Skyborne 95/96.
local RACE_SCENES = {
    [1] = 131948, [2] = 132003, [3] = 131940, [4] = 131993, [5] = 132035,
    [6] = 132046, [7] = 131940, [8] = 132003, [95] = 8035354, [96] = 8035354,
}

-- The head is framed tight on the face (ADR 0634), measured on a Tauren and an Orc: portrait
-- zoom 0.85 with the view panned down 0.3 of the square keeps both crowns inside it.
local HEAD_ZOOM = 0.85        -- head portrait zoom
local HEAD_PAN = -0.3         -- head view pan, as a share of the square (negative: the model moves down)

-- Each race's face moved onto the Orc's (ADR 0638): {across, up} as shares of the head square,
-- measured from the Forever characters' headshots on 2026-12-04. Keyed by race id; a race with no
-- entry (Orc, and the races not yet measured) takes no shift.
local RACE_FACE_SHIFT = {
    [3] = { 0, 0.05 },        -- Dwarf
    [5] = { 0, 0.15 },        -- Undead
    [6] = { 0, 0.15 },        -- Tauren
    [8] = { 0, 0.10 },        -- Troll
    [95] = { -0.15, 0.10 },   -- Skyborne
    [96] = { -0.15, 0.10 },   -- Skyborne
}
local BODY_ZOOM = 0           -- full-body framing
local HEAD_SIDE = 0.6         -- head shot: a square of this x the overlay height
local BODY_HEIGHT = 0.9       -- body shot: this x the overlay height tall ...
local BODY_ASPECT = 0.72      -- ... and this x its height wide
local POLL_SEC = 0.25         -- how often the body waits to see the clock pass the head's answer

-- The Dressing Room's painting behind the head (ADR 0633), laid out as the client's Dressing Room
-- lays its four tiles (Blizzard_UIPanels_Game/Mainline/DressUpFrames.xml:324-349, a 434 x 523
-- area): the left column 349 of 434 wide, the top row 348 of 523 tall. Named by the race token, as
-- the Dressing Room names it (Mainline/DressUpFrames.lua:303).
local PAINTING = "Interface\\DressUpFrame\\DressUpBackground-"
local PAINT_W, PAINT_H = 434, 523
local PAINT_LEFT, PAINT_TOP = 349, 348

-- The client's own screenshot glyph, a UiTextureAtlasMember (id 4382, 32x32) set through
-- Button:SetNormalAtlas (Blizzard_APIDocumentationGenerated/SimpleButtonAPIDocumentation.lua:413).
local ICON_ATLAS = "WoWShare-ScreenshotIcon"

local overlay
local layPlate      -- sizes the painting plate (defined with the framing, below)
local sceneLoaded   -- the scene's OnModelLoaded answer (defined with the press, below)
-- nil when idle, else {phase = "load" | "head" | "wait" | "body", ts =, press =, rect =,
-- answered = (the second the head was answered in), sceneReady = (the body's backdrop is in)}
local state

-- UnitRace's third return, the race id; nil when unreadable.
local function raceId()
    if type(UnitRace) ~= "function" then return nil end
    local ok, _, _, id = pcall(UnitRace, "player")
    if not ok or type(id) ~= "number" or ns.isSecret(id) then return nil end
    return id
end

local function raceScene()
    local id = raceId()
    return id and RACE_SCENES[id]
end

-- UnitRace's second return, the token the Dressing Room names its painting by; nil if unreadable.
local function raceToken()
    if type(UnitRace) ~= "function" then return nil end
    local ok, _, token = pcall(UnitRace, "player")
    if not ok or type(token) ~= "string" or token == "" or ns.isSecret(token) then return nil end
    return token
end

local function endPress()
    state = nil
    if overlay then overlay:Hide() end
end

-- The overlay: made on the first press, reused. Scene is created before Player so it draws behind.
local function ensureOverlay()
    if overlay then return overlay end
    local o = CreateFrame("Frame", "Ironledger_CapturePhotoOverlay", UIParent)
    o:SetAllPoints(UIParent)
    o:SetFrameStrata("FULLSCREEN_DIALOG")
    o:EnableMouse(true)
    -- #123: the wheel stays here too, or it runs what the player bound to it
    o:EnableMouseWheel(true)
    o:SetScript("OnMouseWheel", function() end)
    o:SetScript("OnMouseDown", function() endPress() end)   -- a click ends the press at once
    o.Backdrop = o:CreateTexture(nil, "BACKGROUND")
    o.Backdrop:SetAllPoints(o)
    o.Backdrop:SetColorTexture(0, 0, 0, 1)
    local level = o:GetFrameLevel()
    o.Scene = CreateFrame("Model", nil, o)
    o.Scene:SetAllPoints(o)
    o.Scene:SetFrameLevel(level + 1)
    o.Scene:SetScript("OnModelLoaded", function() sceneLoaded() end)
    o.Scene:Hide()
    o.Player = CreateFrame("PlayerModel", nil, o)
    o.Player:SetPoint("CENTER", o, "CENTER", 0, 0)
    o.Player:SetFrameLevel(level + 3)
    -- The painting plate: between the scene and the player, top-aligned with the head square,
    -- black beneath its four tiles (a race without the painting shows the black).
    o.Plate = CreateFrame("Frame", nil, o)
    o.Plate:SetPoint("TOP", o.Player, "TOP", 0, 0)
    o.Plate:SetFrameLevel(level + 2)
    o.Plate.Fill = o.Plate:CreateTexture(nil, "BACKGROUND")
    o.Plate.Fill:SetAllPoints(o.Plate)
    o.Plate.Fill:SetColorTexture(0, 0, 0, 1)
    o.Plate.Tiles = {}
    for i = 1, 4 do o.Plate.Tiles[i] = o.Plate:CreateTexture(nil, "ARTWORK") end
    o.Plate:Hide()
    o:Hide()
    overlay = o
    return o
end

-- Size the plate and its tiles for a head square `side` wide (ADR 0633 D1).
function layPlate(side)
    local plate = overlay.Plate
    local w, h = side, side * PAINT_H / PAINT_W
    local lw, th = w * PAINT_LEFT / PAINT_W, h * PAINT_TOP / PAINT_H
    plate:SetSize(w, h)
    local cells = { { lw, th, 0, 0 }, { w - lw, th, lw, 0 }, { lw, h - th, 0, -th }, { w - lw, h - th, lw, -th } }
    for i, cell in ipairs(cells) do
        local t = plate.Tiles[i]
        t:ClearAllPoints()
        t:SetPoint("TOPLEFT", plate, "TOPLEFT", cell[3], cell[4])
        t:SetSize(cell[1], cell[2])
    end
end

-- Dress the tiles in the race's painting; false (tiles hidden, the plate black) when the client
-- lacks any of the four files or the race token is unreadable (ADR 0633 D2).
local function paintPlate()
    local tiles, token = overlay.Plate.Tiles, raceToken()
    local ok = token ~= nil
    for i = 1, 4 do
        if ok and not tiles[i]:SetTexture(PAINTING .. token .. i) then ok = false end
    end
    for i = 1, 4 do tiles[i]:SetShown(ok) end
    return ok
end

local function plateLoaded()
    for _, t in ipairs(overlay.Plate.Tiles) do
        if not t:IsObjectLoaded() then return false end
    end
    return true
end

-- Size and zoom the player model for one shot, from the overlay's own height.
local function frame(kind)
    local _, _, _, oh = overlay:GetRect()
    if type(oh) ~= "number" or oh <= 0 then return false end
    local w, h, zoom, panX, panY
    if kind == "head" then
        w, h, zoom = HEAD_SIDE * oh, HEAD_SIDE * oh, HEAD_ZOOM
        local id = raceId()
        local shift = id and RACE_FACE_SHIFT[id] or { 0, 0 }
        panX, panY = shift[1] * w, (HEAD_PAN + shift[2]) * h
        layPlate(w)
        overlay.Plate:Show()
    else
        h = BODY_HEIGHT * oh
        w, zoom, panX, panY = BODY_ASPECT * h, BODY_ZOOM, 0, 0
        overlay.Plate:Hide()
    end
    overlay.Player:SetSize(w, h)
    overlay.Player:SetPortraitZoom(zoom)
    overlay.Player:SetViewTranslation(panX, panY)
    return true
end

-- The player's rect over the overlay's as fractions, or nil when either is unreadable or empty.
local function readRect()
    local ol, ob, ow, oh = overlay:GetRect()
    local pl, pb, pw, ph = overlay.Player:GetRect()
    local vals = { ol, ob, ow, oh, pl, pb, pw, ph }
    for i = 1, 8 do   -- not ipairs: a nil rect leaves holes
        if type(vals[i]) ~= "number" then return nil end
    end
    if ow <= 0 or oh <= 0 or pw <= 0 or ph <= 0 then return nil end
    return { x = (pl - ol) / ow, y = (pb - ob) / oh, w = pw / ow, h = ph / oh }
end

-- Frame the model for `kind` and call Screenshot(); false (the press ended) when it cannot.
local function shoot(kind)
    if not frame(kind) then endPress(); return false end
    local rect = readRect()
    if not rect then endPress(); return false end
    local ts = time()
    local ok = pcall(Screenshot)
    if not ok then endPress(); return false end
    state.phase, state.ts, state.rect = kind, ts, rect
    if kind == "head" then state.press = ts end
    return true
end

local function appendRow(kind)
    local ok, c = pcall(ns.entry)
    if not ok or type(c) ~= "table" then return end
    if type(c["photos"]) ~= "table" then c["photos"] = {} end
    local rows = c["photos"]
    rows[#rows + 1] = { kind = kind, press = state.press, ts = state.ts, rect = state.rect }
end

-- The body shot is taken once time() is past the second the head was answered in (ADR 0632): the
-- client names a file when it writes it, before it answers, so an earlier body would share the
-- head's file name. Polls until then; abandons itself when the press has ended.
-- It also waits for the race's scene to load (ADR 0633 D4).
local function pollBody(mine)
    if state ~= mine or mine.phase ~= "wait" then return end
    if time() > mine.answered and mine.sceneReady then
        shoot("body")
        return
    end
    ns.after(POLL_SEC, pollBody, mine)
end

local function onSucceeded()
    if not state then return end
    if state.phase == "head" then
        appendRow("head")
        state.phase, state.answered = "wait", time()
        pollBody(state)
    elseif state.phase == "body" then
        appendRow("body")
        endPress()
    end
end

local function onFailed()
    if state and (state.phase == "head" or state.phase == "body") then endPress() end
end

-- The head is taken on the frame after the painting has loaded, so it has been drawn once
-- (ADR 0633 D3). Checked every frame; a press whose painting never loads ends on a click.
local function shootHead(mine)
    if state ~= mine or mine.phase ~= "load" then return end
    shoot("head")
end

local function waitPainting(mine)
    if state ~= mine or mine.phase ~= "load" then return end
    if mine.painted and not plateLoaded() then
        if not ns.after(0, waitPainting, mine) then shootHead(mine) end
        return
    end
    if not ns.after(0, shootHead, mine) then shootHead(mine) end
end

function sceneLoaded()
    if state then state.sceneReady = true end
end

local function press()
    if state then return end
    local ok, c = pcall(ns.entry)
    if not ok or type(c) ~= "table" then return end   -- identity unavailable: no shot
    local o = ensureOverlay()
    state = { phase = "load" }
    o.Player:SetUnit("player")
    o:Show()
    -- The body's scene starts loading now, behind the head's plate; the client answers
    -- OnModelLoaded when it has it (at once for one it holds). No scene: the body is on black.
    local scene = raceScene()
    if scene then
        o.Scene:Show()
        o.Scene:SetModel(scene)
    else
        o.Scene:Hide()
        state.sceneReady = true
    end
    if not frame("head") then endPress(); return end
    state.painted = paintPlate()
    waitPainting(state)
end

local function makeButton()
    if _G["Ironledger_CapturePhotoButton"] or not CharacterFrame then return end
    local b = CreateFrame("Button", "Ironledger_CapturePhotoButton", CharacterFrame)
    b:SetSize(22, 22)
    -- beside the window's close button, on its title bar (Camelot/CharacterFrame.xml:405)
    b:SetPoint("TOPRIGHT", CharacterFrame, "TOPRIGHT", -34, -4)
    -- The window's border art (its NineSlice, level 500 on Forever) draws over a plain child,
    -- so the button takes the close button's level and draws with the window's own controls.
    local close = CharacterFrame.CloseButton
    if close then b:SetFrameLevel(close:GetFrameLevel()) end
    b:SetNormalAtlas(ICON_ATLAS)
    b:SetHighlightTexture("Interface\\Buttons\\ButtonHilight-Square", "ADD")
    b:SetScript("OnClick", press)
    b:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:SetText("Take photos")
        GameTooltip:Show()
    end)
    b:SetScript("OnLeave", function() GameTooltip:Hide() end)
end

ns.on("PLAYER_LOGIN", makeButton)
ns.on("PLAYER_ENTERING_WORLD", makeButton)
ns.on("SCREENSHOT_SUCCEEDED", onSucceeded)
ns.on("SCREENSHOT_FAILED", onFailed)
ns.on("PLAYER_LOGOUT", endPress)
