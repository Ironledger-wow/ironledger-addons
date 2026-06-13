-- CharacterTracker — a first-party WoW Classic Era addon (ADRs 0031/0036/0038).
--
-- One job: snapshot THIS character's persistent state into an account-wide
-- SavedVariables table (`CharacterTrackerDB`), refreshed just by playing. It
-- started life as SkillsTracker (skills only, ADR 0031) and was generalized into a
-- single character-state snapshotter (ADR 0036): one addon, one install, one
-- capture frame, one SavedVariables table with a sub-table per FACET. New facets
-- are a `["v"]` bump, not a new addon.
--
-- Sections (each carries its OWN capture `ts`, because each refreshes on its own
-- events and the bank/recipes are only readable opportunistically):
--   ["skills"]  — professions + ranks            (ADR 0031; PLAYER_LOGIN + SKILL_LINES_CHANGED)
--   ["bags"]    — carried bags 0–4, qty by itemID (ADR 0036; PLAYER_LOGIN + BAG_UPDATE_DELAYED)
--   ["bank"]    — bank -1 + 5–11, qty by itemID   (ADR 0036; only while the bank frame is open)
--   ["recipes"] — learned recipes per profession  (ADR 0038; only while a profession window is open)
--
-- The Python side parses this one file into the SQLite system of record (ADR 0003)
-- via three decoupled ingests that own disjoint sub-tables and disjoint output
-- tables: app/ingest_skills.py (["skills"] -> character/character_skill),
-- app/ingest_inventory.py (["bags"]/["bank"] -> character_inventory),
-- app/ingest_recipes.py (["recipes"] -> character_recipe). We own this schema, so
-- it is shaped for a clean line-oriented parse (mirrors how we parse AHDB).
--
-- Scope (ADRs 0031/0036/0038): CAPTURE only. Nothing here consumes the data; the
-- strategy engine (ADR 0026) does that as a read-time overlay via separate ADRs
-- (0034/0040 and the deferred inventory-consumption ADR) — current-state data must
-- never enter the backtest/log path (ADR 0026 Invariant #1).

local SCHEMA_VERSION = 3

-- "only overwrite what's currently readable": a section is rewritten only when its
-- source is live. So a normal login (bank closed, no profession window) refreshes
-- skills + bags and leaves the last-known bank/recipes snapshots intact.

-- ── skills (ADR 0031) ───────────────────────────────────────────────────────
-- We capture only trade skills, not weapon/armor/language skills. WoW groups the
-- skill list under localized headers; on this single enUS account these are the
-- two that hold professions. Header-based selection means we never enumerate
-- individual profession names — a newly trained profession is captured for free.
local PROFESSION_HEADERS = {
    ["Professions"] = true,       -- primary: Mining, Tailoring, Enchanting, ...
    ["Secondary Skills"] = true,  -- Cooking, First Aid, Fishing
}

-- Walk the skill lines and return a { [profession] = { rank=, max= } } table for
-- the current character. Headers are expanded bottom-up first so every skill is
-- visible; iterating from the end avoids the index shift ExpandSkillHeader causes.
local function snapshotSkills()
    for i = GetNumSkillLines(), 1, -1 do
        local _, isHeader, isExpanded = GetSkillLineInfo(i)
        if isHeader and not isExpanded then
            ExpandSkillHeader(i)
        end
    end

    local skills = {}
    local currentHeader = nil
    for i = 1, GetNumSkillLines() do
        local name, isHeader, _, rank, _, _, maxRank = GetSkillLineInfo(i)
        if isHeader then
            currentHeader = name
        elseif name and PROFESSION_HEADERS[currentHeader] then
            skills[name] = { ["rank"] = rank or 0, ["max"] = maxRank or 0 }
        end
    end
    return skills
end

-- ── inventory: bags + bank (ADR 0036) ───────────────────────────────────────
-- Sum stackCount by itemID across a set of containers. Bag ids 0–4 are always
-- readable; bank ids -1 and 5–11 only while the bank frame is open (a closed bank
-- returns 0 slots, which is why bank capture is gated on the bank being open).
local BAG_CONTAINERS  = { 0, 1, 2, 3, 4 }
local BANK_CONTAINERS = { -1, 5, 6, 7, 8, 9, 10, 11 }

local function snapshotContainers(containers)
    local items = {}
    for _, bag in ipairs(containers) do
        local slots = C_Container.GetContainerNumSlots(bag)
        if slots and slots > 0 then
            for slot = 1, slots do
                local info = C_Container.GetContainerItemInfo(bag, slot)
                if info and info.itemID then
                    local id = info.itemID
                    items[id] = (items[id] or 0) + (info.stackCount or 1)
                end
            end
        end
    end
    return items
end

-- ── recipes (ADR 0038) ──────────────────────────────────────────────────────
-- Capture the learned recipes of the CURRENTLY OPEN profession only. Classic-Era
-- API wrinkle (ADR 0038): interface 11508 exposes the unified C_TradeSkillUI for
-- trade-skill professions; Enchanting (and a few others) historically drive the
-- separate legacy Craft frame. We try the unified API first and fall back to the
-- legacy TradeSkill / Craft globals, so each profession is captured by whichever
-- API its window actually uses. Returns (professionName, knownList) or nil.
--
-- Verified in-game on Classic Era 11508 (2026-06-12): the legacy TradeSkill frame
-- drives professions (C_TradeSkillUI.GetAllRecipeIDs is absent), and it reliably
-- exposes each recipe's PRODUCT item link + name but NOT a recipe/spell link
-- (GetTradeSkillRecipeLink returns nil). So `spell` stays 0 on this client and the
-- ingest keys recipes by product item id + name instead (ADR 0038 amendment,
-- 2026-06-12). We still populate `spell` best-effort for any client that exposes
-- it (e.g. C_TradeSkillUI, where the recipe id IS the spell id). Enchanting's Craft
-- frame is unverified — its recipe-link availability may differ.

-- itemID from an item hyperlink (|Hitem:12345:...|h[..]|h); nil if not an item link.
local function itemIdFromLink(link)
    if not link then return nil end
    local id = link:match("|Hitem:(%d+)")
    return id and tonumber(id) or nil
end

-- spell/recipe id from a recipe hyperlink. Classic recipe links vary by tag
-- (|Henchant:7411|h, |Hspell:7411|h, |Htrade:…), so pull the id after ANY
-- |H<tag>: rather than hard-coding one tag. (Only ever called on recipe links,
-- never item links, so matching the first |H id is safe.)
local function spellIdFromLink(link)
    if not link then return nil end
    local id = link:match("|H%a+:(%d+)")
    return id and tonumber(id) or nil
end

-- Unified C_TradeSkillUI path (Classic Era 11508). recipeID == spell id.
local function snapshotTradeSkillUI()
    if not (C_TradeSkillUI and C_TradeSkillUI.GetAllRecipeIDs) then return nil end
    local _, profName = C_TradeSkillUI.GetTradeSkillLine()
    if not profName then return nil end
    local known = {}
    for _, recipeID in ipairs(C_TradeSkillUI.GetAllRecipeIDs() or {}) do
        local info = C_TradeSkillUI.GetRecipeInfo(recipeID)
        if info and info.learned then
            local productId = 0
            if C_TradeSkillUI.GetRecipeItemLink then
                productId = itemIdFromLink(C_TradeSkillUI.GetRecipeItemLink(recipeID)) or 0
            end
            known[#known + 1] = {
                ["spell"] = recipeID,
                ["item"]  = productId,
                ["name"]  = info.name or "",
            }
        end
    end
    return profName, known
end

-- Legacy TradeSkill frame (GetNumTradeSkills / GetTradeSkillInfo / *Link).
local function snapshotLegacyTradeSkill()
    if not (GetNumTradeSkills and GetTradeSkillInfo) then return nil end
    local profName = GetTradeSkillLine and GetTradeSkillLine() or nil
    -- GetTradeSkillLine() transiently returns the literal "UNKNOWN" while the frame
    -- is still loading; treat that as not-ready (a *_UPDATE event re-fires with the
    -- real name) so recipes are never filed under a bogus "UNKNOWN" profession.
    if not profName or profName == "UNKNOWN" then return nil end
    local n = GetNumTradeSkills()
    if not n or n == 0 then return nil end
    local known = {}
    for i = 1, n do
        local name, skillType = GetTradeSkillInfo(i)
        if name and skillType ~= "header" then
            known[#known + 1] = {
                ["spell"] = spellIdFromLink(GetTradeSkillRecipeLink and GetTradeSkillRecipeLink(i)) or 0,
                ["item"]  = itemIdFromLink(GetTradeSkillItemLink and GetTradeSkillItemLink(i)) or 0,
                ["name"]  = name,
            }
        end
    end
    return profName, known
end

-- Legacy Craft frame (Enchanting et al.: GetNumCrafts / GetCraftInfo / GetCraftItemLink).
local function snapshotLegacyCraft()
    if not (GetNumCrafts and GetCraftInfo) then return nil end
    local profName = GetCraftDisplaySkillLine and GetCraftDisplaySkillLine() or nil
    local n = GetNumCrafts()
    if not n or n == 0 then return nil end
    local known = {}
    for i = 1, n do
        local name, _, craftType = GetCraftInfo(i)
        if name and craftType ~= "header" then
            known[#known + 1] = {
                ["spell"] = spellIdFromLink(GetCraftRecipeLink and GetCraftRecipeLink(i)) or 0,
                ["item"]  = itemIdFromLink(GetCraftItemLink and GetCraftItemLink(i)) or 0,
                ["name"]  = name,
            }
        end
    end
    return profName, known
end

-- Capture whichever profession window is open via whichever API drives it.
-- NOTE: must NOT use `a() or b()` here — Lua truncates the left operand of `or`
-- to a single value, which would discard each snapshot's second return (the
-- `known` list). Branch explicitly so both return values survive.
local function snapshotOpenProfession()
    local prof, known = snapshotTradeSkillUI()
    if prof then return prof, known end
    prof, known = snapshotLegacyTradeSkill()
    if prof then return prof, known end
    return snapshotLegacyCraft()
end

-- ── SavedVariables write ─────────────────────────────────────────────────────
-- Keyed by "Realm.Name" so one account-wide file holds every alt; the latest
-- snapshot for a character overwrites its own entry (ingest is idempotent and
-- latest-wins per section). The event dispatch decides WHICH sections refresh, so
-- a section is only overwritten when its source is currently readable.
local function entry()
    if not CharacterTrackerDB then
        CharacterTrackerDB = { ["v"] = SCHEMA_VERSION, ["chars"] = {} }
    end
    CharacterTrackerDB["v"] = SCHEMA_VERSION
    CharacterTrackerDB["chars"] = CharacterTrackerDB["chars"] or {}

    local realm = GetRealmName()
    local name = UnitName("player")
    local key = realm .. "." .. name

    local c = CharacterTrackerDB["chars"][key] or {}
    c["realm"] = realm
    c["name"] = name
    c["faction"] = UnitFactionGroup("player") or "Neutral"
    c["level"] = UnitLevel("player")
    c["ts"] = time()
    CharacterTrackerDB["chars"][key] = c
    return c
end

local function captureSkills()
    entry()["skills"] = snapshotSkills()
end

local function captureBags()
    entry()["bags"] = { ["ts"] = time(), ["items"] = snapshotContainers(BAG_CONTAINERS) }
end

-- Only write the bank section when the bank frame is open (otherwise the prior,
-- possibly-stale snapshot is left intact, as ADR 0036 requires).
local bankOpen = false
local function captureBank()
    if not bankOpen then return end
    entry()["bank"] = { ["ts"] = time(), ["items"] = snapshotContainers(BANK_CONTAINERS) }
end

-- Replace only the open profession's sub-entry; other professions' last-known
-- lists are left untouched until their own windows are opened (ADR 0038).
local function captureRecipes()
    local profName, known = snapshotOpenProfession()
    -- Skip an empty/not-ready capture: TRADE_SKILL_SHOW can fire before the recipe
    -- list is populated, and every openable profession knows at least its starter
    -- recipes — so an empty list means "not ready", not "knows nothing". The
    -- matching *_LIST_UPDATE/*_UPDATE event re-fires once the data is loaded.
    if not profName or not known or #known == 0 then return end
    local c = entry()
    c["recipes"] = c["recipes"] or {}
    c["recipes"][profName] = { ["ts"] = time(), ["known"] = known }
end

-- ── event wiring ─────────────────────────────────────────────────────────────
-- One frame, dispatch by event so each section recomputes only when its data
-- changed. PLAYER_LOGIN seeds every currently-readable section.
local handlers = {
    PLAYER_LOGIN = function()
        -- Self-heal a stale "UNKNOWN" recipes entry written by an earlier build
        -- before the not-ready guard existed (harmless one-time cleanup).
        local c = CharacterTrackerDB and CharacterTrackerDB["chars"]
            and CharacterTrackerDB["chars"][GetRealmName() .. "." .. UnitName("player")]
        if c and c["recipes"] then c["recipes"]["UNKNOWN"] = nil end

        captureSkills()
        captureBags()
        captureBank()       -- no-op unless the bank frame is somehow already open
        captureRecipes()    -- no-op unless a profession window is open
    end,
    SKILL_LINES_CHANGED = captureSkills,
    -- captureBank no-ops unless the bank frame is open, so pairing it with the bag
    -- refresh harmlessly catches bank-bag contents settling after a bank visit.
    BAG_UPDATE_DELAYED = function() captureBags(); captureBank() end,
    BANKFRAME_OPENED = function()
        bankOpen = true
        captureBank()
        -- The main bank's slot contents stream in a frame or two AFTER the frame
        -- opens, so an open-time read can catch only the already-cached slots
        -- (missing most items). Re-capture shortly after so the full bank lands.
        if C_Timer and C_Timer.After then C_Timer.After(0.3, captureBank) end
    end,
    BANKFRAME_CLOSED = function() bankOpen = false end,
    PLAYERBANKSLOTS_CHANGED = captureBank,
    PLAYERBANKBAGSLOTS_CHANGED = captureBank,
    TRADE_SKILL_SHOW = captureRecipes,
    TRADE_SKILL_LIST_UPDATE = captureRecipes,
    CRAFT_SHOW = captureRecipes,
    CRAFT_UPDATE = captureRecipes,
}

local frame = CreateFrame("Frame")
for event in pairs(handlers) do
    frame:RegisterEvent(event)
end
frame:SetScript("OnEvent", function(_, event)
    local h = handlers[event]
    if h then h() end
end)
