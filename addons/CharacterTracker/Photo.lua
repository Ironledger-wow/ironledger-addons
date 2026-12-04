-- CharacterTracker photo button (ADR 0628).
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
-- Mirrors app/seeds/race_select_scenes.json (a test pins the two equal). Looked up by the race
-- id only (UnitRace's third return); the token is shared by Skyborne 95/96.
local RACE_SCENES = {
    [1] = 131948, [2] = 132003, [3] = 131940, [4] = 131993, [5] = 132035,
    [6] = 132046, [7] = 131940, [8] = 132003, [95] = 8035354, [96] = 8035354,
}

local HEAD_ZOOM = 0.55        -- head portrait zoom: the largest that held a Tauren's horns and crown (ADR 0632)
local BODY_ZOOM = 0           -- full-body framing
local HEAD_SIDE = 0.6         -- head shot: a square of this x the overlay height
local BODY_HEIGHT = 0.9       -- body shot: this x the overlay height tall ...
local BODY_ASPECT = 0.72      -- ... and this x its height wide
local POLL_SEC = 0.25         -- how often the body waits to see the clock pass the head's answer

-- The client's own screenshot glyph, a UiTextureAtlasMember (id 4382, 32x32) set through
-- Button:SetNormalAtlas (Blizzard_APIDocumentationGenerated/SimpleButtonAPIDocumentation.lua:413).
local ICON_ATLAS = "WoWShare-ScreenshotIcon"

local overlay
local backdropReady   -- the scene's OnModelLoaded answer (defined with the press, below)
local state    -- nil when idle, else {phase = "load" | "head" | "wait" | "body", ts =, press =, rect =, answered =}

local function raceScene()
    if type(UnitRace) ~= "function" then return nil end
    local ok, _, _, id = pcall(UnitRace, "player")
    if not ok or type(id) ~= "number" or ns.isSecret(id) then return nil end
    return RACE_SCENES[id]
end

local function endPress()
    state = nil
    if overlay then overlay:Hide() end
end

-- The overlay: made on the first press, reused. Scene is created before Player so it draws behind.
local function ensureOverlay()
    if overlay then return overlay end
    local o = CreateFrame("Frame", "CharacterTrackerPhotoOverlay", UIParent)
    o:SetAllPoints(UIParent)
    o:SetFrameStrata("FULLSCREEN_DIALOG")
    o:EnableMouse(true)
    o:SetScript("OnMouseDown", function() endPress() end)   -- a click ends the press at once
    o.Backdrop = o:CreateTexture(nil, "BACKGROUND")
    o.Backdrop:SetAllPoints(o)
    o.Backdrop:SetColorTexture(0, 0, 0, 1)
    o.Scene = CreateFrame("Model", nil, o)
    o.Scene:SetAllPoints(o)
    o.Scene:SetScript("OnModelLoaded", function() backdropReady() end)
    o.Scene:Hide()
    o.Player = CreateFrame("PlayerModel", nil, o)
    o.Player:SetPoint("CENTER", o, "CENTER", 0, 0)
    o:Hide()
    overlay = o
    return o
end

-- Size and zoom the player model for one shot, from the overlay's own height.
local function frame(kind)
    local _, _, _, oh = overlay:GetRect()
    if type(oh) ~= "number" or oh <= 0 then return false end
    local w, h, zoom
    if kind == "head" then
        w, h, zoom = HEAD_SIDE * oh, HEAD_SIDE * oh, HEAD_ZOOM
    else
        h = BODY_HEIGHT * oh
        w, zoom = BODY_ASPECT * h, BODY_ZOOM
    end
    overlay.Player:SetSize(w, h)
    overlay.Player:SetPortraitZoom(zoom)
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
local function pollBody(mine)
    if state ~= mine or mine.phase ~= "wait" then return end
    if time() > mine.answered then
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

-- The head is taken on the frame after the backdrop is ready, so the scene has been drawn once.
local function shootHead(mine)
    if state ~= mine or mine.phase ~= "load" then return end
    shoot("head")
end

function backdropReady()
    if not state or state.phase ~= "load" or state.ready then return end
    state.ready = true
    if not ns.after(0, shootHead, state) then shootHead(state) end
end

local function press()
    if state then return end
    local ok, c = pcall(ns.entry)
    if not ok or type(c) ~= "table" then return end   -- identity unavailable: no shot
    local o = ensureOverlay()
    state = { phase = "load" }
    o.Player:SetUnit("player")
    o:Show()
    -- The client reads a scene it does not hold yet and answers OnModelLoaded when it has (at
    -- once for one it holds): the head waits for it, or the backdrop is plain black (D4).
    local scene = raceScene()
    if scene then
        o.Scene:Show()
        o.Scene:SetModel(scene)
    else
        o.Scene:Hide()
        backdropReady()
    end
end

local function makeButton()
    if _G["CharacterTrackerPhotoButton"] or not CharacterFrame then return end
    local b = CreateFrame("Button", "CharacterTrackerPhotoButton", CharacterFrame)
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
