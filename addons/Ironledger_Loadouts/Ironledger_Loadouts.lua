-- Ironledger_Loadouts (ADR 0417): keeps every character's macros in its own SavedVariables file and
-- puts a "Load macros" button on the macro window that creates another character's macros
-- on this one. Capture and load are one addon so the file the dashboard reads and the file
-- the button reads are the same.
--
--   Ironledger_LoadoutsDB = { v = 1, products = { [agentUID] = {
--       account = { ts, macros = { {name, icon, body}, ... } },
--       chars   = { ["<realm>.<name>"] = { realm, name, ts, macros = { ... } } } } } }
--
-- The product bucket (the `agentUID` CVar, e.g. wow_classic_beta) keeps one client's sets
-- apart from another's (D9): the account macros of one product are never loaded under another.
-- This addon never reads C_EditMode and never touches Ironledger_CaptureDB (D5: Ironledger_Capture
-- is the one Edit Mode reader).

Ironledger_Loadouts = Ironledger_Loadouts or {}
local Ironledger_Loadouts = Ironledger_Loadouts

local DB_VERSION = 1
local DEBOUNCE_SEC = 1.0
local LOAD_TEXT = "Load macros"

-- ── Saved file ──────────────────────────────────────────────────────────────
-- The client assigns SavedVariables globals after the files run, so the table is reached
-- through the global each time rather than captured at file load.
local function db()
    if type(Ironledger_LoadoutsDB) ~= "table" then Ironledger_LoadoutsDB = {} end
    Ironledger_LoadoutsDB.v = DB_VERSION
    if type(Ironledger_LoadoutsDB.products) ~= "table" then Ironledger_LoadoutsDB.products = {} end
    return Ironledger_LoadoutsDB
end

local function bucketFor(product)
    local products = db().products
    if type(products[product]) ~= "table" then products[product] = {} end
    local b = products[product]
    if type(b.chars) ~= "table" then b.chars = {} end
    return b
end

local function currentProduct()
    local uid = GetCVar and GetCVar("agentUID")
    if type(uid) ~= "string" or uid == "" then return nil end
    return uid
end

-- ADR 0481 D1: the one realm helper. Answers (realm id from the player's GUID or nil,
-- the realm name verbatim: blank on Forever 71037, nil if the client answers nil).
local function realmIdentity()
    local id
    local guid = UnitGUID and UnitGUID("player")
    if type(guid) == "string" then
        local m = guid:match("^Player%-(%d+)%-")
        if m then id = tonumber(m) end
    end
    return id, GetRealmName()
end

local function currentIdentity()
    -- the client's full name (ADR 0342), the same key Ironledger_Capture files the character under
    local name = GetUnitName and GetUnitName("player", false) or UnitName("player")
    local realmId, realm = realmIdentity()
    return realm or "", name, realmId
end

-- ── Reading the live macro list ─────────────────────────────────────────────
-- Account macros are indexes 1..numAccount, character macros MAX_ACCOUNT_MACROS+1 ..
-- MAX_ACCOUNT_MACROS+numCharacter (the client's own layout, MacroFrame's macroBase).
local function maxAccount() return MAX_ACCOUNT_MACROS or 120 end
local function maxCharacter() return MAX_CHARACTER_MACROS or 30 end

local function readRange(first, count)
    local out = {}
    for i = first, first + count - 1 do
        local name, icon, body = GetMacroInfo(i)
        -- a nil answer or an answer with no name is skipped; the walk continues
        if type(name) == "string" and name ~= "" then
            out[#out + 1] = { ["name"] = name, ["icon"] = icon, ["body"] = body or "" }
        end
    end
    return out
end

local function readMacros()
    local numAccount, numCharacter = GetNumMacros()
    numAccount, numCharacter = numAccount or 0, numCharacter or 0
    return readRange(1, numAccount), readRange(maxAccount() + 1, numCharacter)
end

-- ── Capture ─────────────────────────────────────────────────────────────────
function Ironledger_Loadouts.capture()
    local product = currentProduct()
    if not product then return end            -- an unstamped set could never be ingested
    local ok, account, character = pcall(readMacros)
    if not ok then return end                 -- an error is not an empty read: prior set stands
    local realm, name, realmId = currentIdentity()
    if type(name) ~= "string" then return end
    local now = time()
    local b = bucketFor(product)
    b.account = { ["ts"] = now, ["macros"] = account }
    b.chars[realm .. "." .. name] = { ["realm"] = realm, ["name"] = name, ["ts"] = now,
                                     ["realmId"] = realmId, ["macros"] = character }
end

local capturePending = false
local function scheduleCapture()
    if capturePending then return end
    capturePending = true
    C_Timer.After(DEBOUNCE_SEC, function()
        capturePending = false
        Ironledger_Loadouts.capture()
    end)
end

-- ── The menu entries ────────────────────────────────────────────────────────
local function macroCount(n)
    return n .. (n == 1 and " macro" or " macros")
end

local function countOf(macros)
    local n = 0
    for _ in ipairs(type(macros) == "table" and macros or {}) do n = n + 1 end
    return n
end

function Ironledger_Loadouts.menuEntries()
    local out = {}
    local curRealm, curName = currentIdentity()
    local products = type(Ironledger_LoadoutsDB) == "table" and Ironledger_LoadoutsDB.products
    if type(products) ~= "table" then return out end
    for product, b in pairs(products) do
        for key, set in pairs(type(b) == "table" and b.chars or {}) do
            if type(set) == "table" and type(set.name) == "string" and type(set.realm) == "string"
               and not (set.realm == curRealm and set.name == curName) then
                local n = countOf(set.macros)
                out[#out + 1] = { ["key"] = key, ["product"] = product, ["count"] = n,
                                  ["name"] = set.name, ["realm"] = set.realm,
                                  ["label"] = set.name .. " - " .. set.realm
                                              .. " (" .. macroCount(n) .. ")" }
            end
        end
    end
    table.sort(out, function(a, b)
        local an, bn = a.name:lower(), b.name:lower()
        if an ~= bn then return an < bn end
        local ar, br = a.realm:lower(), b.realm:lower()
        if ar ~= br then return ar < br end
        return a.product < b.product
    end)
    return out
end

-- ── Load ────────────────────────────────────────────────────────────────────
local SKIP_TEXT = { exists = "already present", limit = "limit reached", failed = "not created" }

local function liveNames(first, count)
    local names = {}
    for i = first, first + count - 1 do
        local name = GetMacroInfo(i)
        if type(name) == "string" then names[name] = true end
    end
    return names
end

-- Creates `macros` in one scope. A name is checked against the live list at each macro (a
-- duplicate inside a set is skipped); the scope's limit is checked against the live count.
-- CreateMacro(name, icon, body, isCharacterMacro) is Blizzard_MacroUI/Blizzard_MacroIconSelector.lua:109.
local function createScope(macros, perCharacter, created, skipped)
    for _, mac in ipairs(type(macros) == "table" and macros or {}) do
        local numAccount, numCharacter = GetNumMacros()
        local first, count, limit
        if perCharacter then
            first, count, limit = maxAccount() + 1, numCharacter or 0, maxCharacter()
        else
            first, count, limit = 1, numAccount or 0, maxAccount()
        end
        local name = mac.name
        if liveNames(first, count)[name] then
            skipped[#skipped + 1] = { ["name"] = name, ["reason"] = "exists" }
        elseif count >= limit then
            skipped[#skipped + 1] = { ["name"] = name, ["reason"] = "limit" }
        else
            local ok, made = pcall(CreateMacro, name, mac.icon, mac.body or "", perCharacter)
            if ok and made then
                created = created + 1
            else
                skipped[#skipped + 1] = { ["name"] = name, ["reason"] = "failed" }
            end
        end
    end
    return created
end

function Ironledger_Loadouts.load(product, key)
    if InCombatLockdown() then
        print("Ironledger_Loadouts: cannot load macros in combat.")
        return 0, {}
    end
    local products = type(Ironledger_LoadoutsDB) == "table" and Ironledger_LoadoutsDB.products
    local b = type(products) == "table" and products[product]
    local set = type(b) == "table" and type(b.chars) == "table" and b.chars[key]
    if type(set) ~= "table" then
        print("Ironledger_Loadouts: that character's macros are not saved.")
        return 0, {}
    end
    local created, skipped = 0, {}
    local ok, err = pcall(function()
        created = createScope(set.macros, true, created, skipped)
        created = createScope(type(b.account) == "table" and b.account.macros, false, created, skipped)
    end)
    local parts = { "Ironledger_Loadouts: created " .. macroCount(created) .. "." }
    for _, s in ipairs(skipped) do
        parts[#parts + 1] = " Skipped " .. s.name .. " (" .. SKIP_TEXT[s.reason] .. ")."
    end
    if not ok then parts[#parts + 1] = " Stopped early: the macro list could not be read." end
    print(table.concat(parts))
    return created, skipped
end

-- ── The button on the macro window ──────────────────────────────────────────
local loadButton

local function refreshButton()
    if not loadButton then return end
    if InCombatLockdown() then loadButton:Disable() else loadButton:Enable() end
end

local function openMenu(owner)
    local entries = Ironledger_Loadouts.menuEntries()
    -- MenuUtil.CreateContextMenu(owner, generator): Blizzard_Menu/MenuUtil.lua:151; each row is
    -- rootDescription:CreateButton(text, callback): Blizzard_Menu/MenuUtil.lua:209.
    MenuUtil.CreateContextMenu(owner, function(_, rootDescription)
        for _, e in ipairs(entries) do
            rootDescription:CreateButton(e.label, function() Ironledger_Loadouts.load(e.product, e.key) end)
        end
    end)
end

local function ensureButton()
    if loadButton or not MacroFrame then return end
    loadButton = CreateFrame("Button", "Ironledger_LoadoutsLoadButton", MacroFrame, "UIPanelButtonTemplate")
    loadButton:SetText(LOAD_TEXT)
    -- In the gap between MacroDeleteButton (BOTTOMLEFT 4,4, 80 wide: x 4..84,
    -- Blizzard_MacroUI.xml:213-218) and MacroNewButton (BOTTOMRIGHT -82,4, 80 wide, in a
    -- 338-wide frame: x 176..256, :26 and :225-228). The gap is 92, so 88 wide at x 86.
    loadButton:SetSize(88, 22)
    loadButton:SetPoint("BOTTOMLEFT", MacroFrame, "BOTTOMLEFT", 86, 4)
    loadButton:SetScript("OnClick", function(self) openMenu(self) end)
    MacroFrame:HookScript("OnShow", refreshButton)
    refreshButton()
end

-- ── Events ──────────────────────────────────────────────────────────────────
local frame = CreateFrame("Frame")
frame:RegisterEvent("PLAYER_LOGIN")
frame:RegisterEvent("UPDATE_MACROS")
frame:RegisterEvent("ADDON_LOADED")
frame:RegisterEvent("PLAYER_REGEN_DISABLED")
frame:RegisterEvent("PLAYER_REGEN_ENABLED")
frame:SetScript("OnEvent", function(_, event, arg1)
    if event == "PLAYER_LOGIN" then
        ensureButton()                -- MacroFrame already exists when Blizzard_MacroUI loaded first
        scheduleCapture()
    elseif event == "UPDATE_MACROS" then
        scheduleCapture()
    elseif event == "ADDON_LOADED" then
        if arg1 == "Blizzard_MacroUI" then ensureButton() end   -- load-on-demand
    else
        refreshButton()
    end
end)
