-- Ironledger_Capture currencies beyond gold (ADR 0396).
--
-- A per-character, latest-wins ["currencies"] section: one entry per currency the client answers
-- for, in catalog order.
--
--   ["currencies"] = { ts, list = { { id, quantity, maxQuantity?, discovered?, isAccountWide?,
--       isAccountTransferable?, isTradeable?, totalEarned?, useTotalEarnedForMax?,
--       canEarnPerWeek?, earnedThisWeek?, maxWeekly?, iconFileId?, quality? }, ... } }
--
-- The client's own currency list is empty on Forever, so the read is by id:
-- C_CurrencyInfo.GetCurrencyInfo(id) over the running version's entry in the generated
-- Ironledger_CaptureCurrencyCatalog (CurrencyCatalog.lua, built from the client's CurrencyTypes by
-- `python -m ironledger.ingest.client.extract --currencies`; hidden categories are left out of it). A nil field
-- is omitted, never stored as 0. Each id is read under pcall; a raising, empty or secret answer
-- skips that id only (ADR 0332). A walk that yields no entry writes nothing, so held rows are
-- never erased. Triggers: PLAYER_LOGIN, a debounced CURRENCY_DISPLAY_UPDATE (its payload is
-- unused: the whole catalog is re-read), and PLAYER_LOGOUT.

local _, ns = ...

local CURRENCY_DEBOUNCE_SEC = 2   -- settle window after a CURRENCY_DISPLAY_UPDATE burst

-- CurrencyInfo field -> section field, numbers then booleans.
local NUMBER_FIELDS = {
    { "quantity", "quantity" }, { "maxQuantity", "maxQuantity" },
    { "totalEarned", "totalEarned" }, { "quantityEarnedThisWeek", "earnedThisWeek" },
    { "maxWeeklyQuantity", "maxWeekly" }, { "iconFileID", "iconFileId" },
    { "quality", "quality" },
}
local BOOLEAN_FIELDS = {
    { "discovered", "discovered" }, { "isAccountWide", "isAccountWide" },
    { "isAccountTransferable", "isAccountTransferable" }, { "isTradeable", "isTradeable" },
    { "useTotalEarnedForMax", "useTotalEarnedForMax" }, { "canEarnPerWeek", "canEarnPerWeek" },
}

-- The catalog's ids in order: malformed tokens skipped, duplicates dropped.
local function catalogIds()
    local csv = ns.currencyCatalogEntry()
    local ids, seen = {}, {}
    if not csv then return ids end
    for token in csv:gmatch("[^,]+") do
        local id = tonumber((token:gsub("^%s+", ""):gsub("%s+$", "")))
        if id and id > 0 and id == math.floor(id) and not seen[id] then
            seen[id] = true
            ids[#ids + 1] = id
        end
    end
    return ids
end

local function readEntry(id)
    local ok, info = pcall(C_CurrencyInfo.GetCurrencyInfo, id)
    if not ok or type(info) ~= "table" or ns.isSecret(info) then return nil end
    local entry = { ["id"] = id }
    for _, f in ipairs(NUMBER_FIELDS) do
        local raw = info[f[1]]
        if raw ~= nil then
            local v = ns.cleanNumber(raw)
            if v == nil then return nil end   -- a secret (or non-number) value skips the currency
            entry[f[2]] = v
        end
    end
    for _, f in ipairs(BOOLEAN_FIELDS) do
        local raw = info[f[1]]
        if raw ~= nil then
            if ns.isSecret(raw) then return nil end
            if type(raw) == "boolean" then entry[f[2]] = raw end
        end
    end
    return entry
end

local function captureCurrencies()
    if not ns.captureOk("currencies") then return end
    local list = {}
    for _, id in ipairs(catalogIds()) do
        local entry = readEntry(id)
        if entry then list[#list + 1] = entry end
    end
    if #list == 0 then return end
    ns.entry()["currencies"] = { ["ts"] = time(), ["list"] = list }
end

local arm = ns.debounce(CURRENCY_DEBOUNCE_SEC, captureCurrencies)

ns.on("PLAYER_LOGIN", captureCurrencies)
ns.on("PLAYER_LOGOUT", captureCurrencies)
ns.on("CURRENCY_DISPLAY_UPDATE", arm)
