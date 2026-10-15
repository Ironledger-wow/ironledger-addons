-- LibCaptureTooltip-1.0 (ADR 0381): the one embedded library that reads a game tooltip for
-- the first-party addons. It owns the line mapping, the client strings, the completeness
-- checks, the session's item-request set and clocks, and the completeness engine (`attempt`).
-- It owns NO storage: it writes no SavedVariables, creates no frame and registers no event.
-- Callers hand it a `store` and an `onSkip` and keep their own walk loop and ledger.
--
-- Embedded by LibStub: every addon that lists it in its toc loads this same file; the highest
-- MINOR wins and an equal or lower one returns at the guard below. Bump MINOR on any change.
local MINOR = 3
local lib = LibStub:NewLibrary("LibCaptureTooltip-1.0", MINOR)
if not lib then return end

-- State survives a higher-minor upgrade of the registered table (ADR 0381 D2/D5).
lib.requestSet = lib.requestSet or {}     -- itemID -> { at = { [owner] = owner tick } }
lib.failedSet = lib.failedSet or {}       -- itemID -> "not_found" | "not_loaded"
lib.awaited = lib.awaited or {}           -- product itemID -> { [host key] = { onFail, onSkip } }
lib.clocks = lib.clocks or { walk = 0, link = 0 }
lib.tracks = lib.tracks or {}             -- key -> { n = attempts, prev = lines, done = bool, products = }
lib.spellRequested = lib.spellRequested or {}
lib.notLoaded = lib.notLoaded or {}       -- itemID -> { [key] = onSkip } ended under its not_loaded (0447 D1)
lib.answerLog = lib.answerLog or {}       -- owner -> { owner clock of each answer } (0447 D3)
lib.flight = lib.flight or {}             -- owner -> { [itemID] = true } candidates for inFlight (0447 D3)

local requestSet, failedSet, awaited = lib.requestSet, lib.failedSet, lib.awaited
local notLoaded, answerLog, flight = lib.notLoaded, lib.answerLog, lib.flight
local clocks, tracks, spellRequested = lib.clocks, lib.tracks, lib.spellRequested

lib.MAX_TOOLTIP_ATTEMPTS = 25   -- reads per key before it is skipped (ADR 0374 D5)
lib.NOT_LOADED_TICKS = 25       -- ticks an unanswered, uncached request waits (ADR 0376 D3)
local MAX_TOOLTIP_ATTEMPTS = lib.MAX_TOOLTIP_ATTEMPTS
local NOT_LOADED_TICKS = lib.NOT_LOADED_TICKS

-- The seven client strings the completeness checks and the D7 filter compare against
-- (ADR 0374 D6), sorted so `missing` is deterministic.
lib.STRING_NAMES = {
    "ITEM_SPELL_TRIGGER_ONEQUIP", "ITEM_SPELL_TRIGGER_ONPROC", "ITEM_SPELL_TRIGGER_ONUSE",
    "RETRIEVING_ITEM_INFO", "TRANSMOGRIFY_TOOLTIP_APPEARANCE_KNOWN",
    "TRANSMOGRIFY_TOOLTIP_APPEARANCE_UNKNOWN",
    "TRANSMOGRIFY_TOOLTIP_ITEM_UNKNOWN_APPEARANCE_KNOWN",
}
local STRING_NAMES = lib.STRING_NAMES
local APPEARANCE_NAMES = {
    "TRANSMOGRIFY_TOOLTIP_APPEARANCE_UNKNOWN", "TRANSMOGRIFY_TOOLTIP_APPEARANCE_KNOWN",
    "TRANSMOGRIFY_TOOLTIP_ITEM_UNKNOWN_APPEARANCE_KNOWN",
}

-- ADR 0332 D1: detection is by EXISTENCE of the client's `issecretvalue`; a client without it
-- has no secret-value system, so this always answers false there.
local function isSecretValue(v)
    return type(issecretvalue) == "function" and issecretvalue(v) == true
end

-- The client's item tooltip-data type (D7), or nil when the client has no such enum
-- (the capture then does nothing: an embedded item could not be recognised).
local function itemDataType()
    local e = Enum and Enum.TooltipDataType
    local v = type(e) == "table" and e.Item or nil
    if type(v) == "number" then return v end
    return nil
end

-- One line field, falling back to the older raw-args shape (R4):
-- `line.args[k].field == fieldName`, whose value sits under `sub`
-- ("stringVal"/"intVal"/"colorVal").
local function fieldRaw(line, fieldName, sub)
    local v = line[fieldName]
    if v ~= nil then return v end
    local args = line.args
    if type(args) ~= "table" then return nil end
    for i = 1, #args do
        local a = args[i]
        if type(a) == "table" and a.field == fieldName then
            return a[sub]
        end
    end
    return nil
end

-- rrggbb (lowercase, zero-padded) from a ColorMixin (:GetRGB()) or a plain
-- {r=,g=,b=} table (R3); returns (hex, secret) -- secret true means ANY
-- component answered the ADR 0332 sentinel, never partially rendered.
local function colourHex(raw)
    if raw == nil then return nil, false end
    if isSecretValue(raw) then return nil, true end
    local r, g, b
    if type(raw) == "table" and type(raw.GetRGB) == "function" then
        r, g, b = raw:GetRGB()
    elseif type(raw) == "table" then
        r, g, b = raw.r, raw.g, raw.b
    else
        return nil, false
    end
    if isSecretValue(r) or isSecretValue(g) or isSecretValue(b) then return nil, true end
    local function chan(x)
        local n = math.floor((x or 0) * 255 + 0.5)
        if n < 0 then n = 0 elseif n > 255 then n = 255 end
        return n
    end
    return string.format("%02x%02x%02x", chan(r), chan(g), chan(b)), false
end

-- D7: the item id a line embeds (a positive integer tooltipID whose tooltipType is the
-- client's Item type), else nil. Secret or malformed values name nothing.
local function productId(line)
    local itemType = itemDataType()
    if itemType == nil then return nil end
    local tid = fieldRaw(line, "tooltipID", "intVal")
    local tt = fieldRaw(line, "tooltipType", "intVal")
    if tid == nil or tt == nil or isSecretValue(tid) or isSecretValue(tt) then return nil end
    if type(tid) ~= "number" or type(tt) ~= "number" then return nil end
    if tid <= 0 or tid ~= math.floor(tid) or tt ~= itemType then return nil end
    return tid
end

-- The raw captured lines (R2), or (nil, true) the instant ANY value anywhere
-- (text, colour or price) answers secret -- the whole item is dropped, never
-- partially stored (0332 D1).
local function buildTooltipLines(rawLines)
    local out = {}
    for i = 1, #rawLines do
        local line = rawLines[i]
        local left = fieldRaw(line, "leftText", "stringVal")
        if isSecretValue(left) then return nil, true end
        -- D7: the nested block that embeds a product carries no text of its own.
        local blank = (left == nil or left == "") and productId(line) ~= nil
        local right = fieldRaw(line, "rightText", "stringVal")
        if isSecretValue(right) then return nil, true end
        local price = fieldRaw(line, "price", "intVal")
        if isSecretValue(price) then return nil, true end
        local leftColor, secretL = colourHex(fieldRaw(line, "leftColor", "colorVal"))
        if secretL then return nil, true end
        local rightColor, secretR = colourHex(fieldRaw(line, "rightColor", "colorVal"))
        if secretR then return nil, true end
        if not blank then
            out[#out + 1] = {
                ["left"] = left, ["right"] = right,
                ["leftColor"] = leftColor, ["rightColor"] = rightColor,
                ["price"] = price,
            }
        end
    end
    return out, false
end

-- D7: the distinct product ids a raw line list names, in line order.
local function collectProducts(rawLines)
    local out, seen = {}, {}
    for i = 1, #rawLines do
        local pid = productId(rawLines[i])
        if pid and not seen[pid] then
            seen[pid] = true
            out[#out + 1] = pid
        end
    end
    return out
end

-- A client string global as a non-empty string, else nil (ADR 0374 D6: nil,
-- non-string and "" all count as MISSING).
local function clientString(name)
    local v = _G[name]
    if type(v) == "string" and v ~= "" and not isSecretValue(v) then return v end
    return nil
end

-- D6: the strings the checks compare against: ({ name = string }, { absent names }).
local function stringsReport()
    local values, missing = {}, {}
    for _, name in ipairs(STRING_NAMES) do
        local v = clientString(name)
        if v then values[name] = v else missing[#missing + 1] = name end
    end
    return values, missing
end

-- D7: drop the transmog-appearance lines (exact equality on the left text, present
-- globals only) and renumber the survivors.
local function filterAppearance(lines)
    local drop = {}
    for _, name in ipairs(APPEARANCE_NAMES) do
        local v = clientString(name)
        if v then drop[v] = true end
    end
    local out = {}
    for i = 1, #lines do
        local l = lines[i]
        if not (l.left ~= nil and drop[l.left]) then out[#out + 1] = l end
    end
    return out
end

local function linesEqual(a, b)
    if a == nil or b == nil or #a ~= #b then return false end
    for i = 1, #a do
        local x, y = a[i], b[i]
        if x.left ~= y.left or x.right ~= y.right or x.leftColor ~= y.leftColor
            or x.rightColor ~= y.rightColor or x.price ~= y.price then
            return false
        end
    end
    return true
end

local function hasPlaceholder(lines)
    local ph = clientString("RETRIEVING_ITEM_INFO")
    if not ph then return false end
    for i = 1, #lines do
        if lines[i].left == ph or lines[i].right == ph then return true end
    end
    return false
end

-- D5.2: an item that carries a use spell is complete only once that spell's data is
-- cached; the load is requested at most once per spell id per session. Returns true
-- when the check passes. A raising API counts as "cannot confirm" (fails).
local function spellComplete(id)
    local ok, _, spellID = pcall(C_Item.GetItemSpell, id)
    if not ok then return false end
    if spellID == nil or isSecretValue(spellID) then return true end
    local okC, cached = pcall(C_Spell.IsSpellDataCached, spellID)
    if okC and cached then return true end
    if not spellRequested[spellID] then
        spellRequested[spellID] = true
        pcall(C_Spell.RequestLoadSpellData, spellID)
    end
    return false
end

-- Name/quality/icon at store time (D2); (nil, true) when any answers secret.
local function readMeta(id)
    local meta = {}
    local function one(fn, want)
        if not fn then return nil, false end
        local ok, v = pcall(fn, id)
        if not ok or v == nil then return nil, false end
        if isSecretValue(v) then return nil, true end
        if type(v) ~= want then return nil, false end
        return v, false
    end
    local name, s1 = one(C_Item.GetItemNameByID, "string")
    local quality, s2 = one(C_Item.GetItemQualityByID, "number")
    local icon, s3 = one(C_Item.GetItemIconByID, "number")
    if s1 or s2 or s3 then return nil, true end
    if name ~= "" then meta.name = name end
    meta.quality = quality
    meta.icon = icon
    return meta, false
end

-- Advance `owner`'s clock by one non-combat tick of its ticker.
local function tick(owner)
    clocks[owner] = (clocks[owner] or 0) + 1
end

-- ADR 0447 D3: remember that `id` has a request timed on `owner`'s clock, so inFlight walks
-- only the requests that can still be in flight and not every id requested this session.
local function trackFlight(owner, id)
    local set = flight[owner]
    if not set then set = {}; flight[owner] = set end
    set[id] = true
end

-- Request an item's data at most once per session (walk ids, products and links share
-- the set); its age is counted in `owner` ticks.
local function requestOnce(id, owner)
    if id == nil or requestSet[id] then return false end
    -- A request for an item already cached is answered from the start; one for an uncached
    -- item stays pending until the item is seen cached (a later eviction is then a new need).
    local okC, cached = pcall(C_Item.IsItemDataCachedByID, id)
    requestSet[id] = { ["at"] = { [owner] = clocks[owner] }, ["answered"] = okC and cached == true }
    if not requestSet[id].answered then trackFlight(owner, id) end
    pcall(C_Item.RequestLoadItemDataByID, id)
    return true
end

-- ADR 0447 D3: a request in flight is answered by being seen cached or by a refusal. Each is
-- logged once per request at the owner's clock, but only while the request is younger than
-- NOT_LOADED_TICKS on that clock; an expiry is not an answer.
local function answer(id, flag)
    local r = requestSet[id]
    if not r then return end
    local fresh = not (r.answered or r.refused)
    r[flag] = true
    if not fresh then return end
    for owner, at in pairs(r.at) do
        local c = clocks[owner] or 0
        if c - at < NOT_LOADED_TICKS then
            local log = answerLog[owner]
            if not log then log = {}; answerLog[owner] = log end
            log[#log + 1] = c
        end
    end
end

-- ADR 0447 D3: requests timed on `owner`'s clock that are unanswered, not failed and younger
-- than NOT_LOADED_TICKS there (age, not an evaluated expiry, so an orphaned product ages out).
local function inFlight(owner)
    local set = flight[owner]
    if not set then return 0 end
    local c, n = clocks[owner] or 0, 0
    for id in pairs(set) do
        local r = requestSet[id]
        local at = r and r.at[owner]
        if at and not r.answered and not r.refused and not failedSet[id] and c - at < NOT_LOADED_TICKS then
            n = n + 1
        else
            set[id] = nil   -- answered, refused, failed or aged out: none of these comes back
        end
    end
    return n
end

-- ADR 0447 D3: the answers `owner` has seen in the last NOT_LOADED_TICKS of its clock.
local function answers(owner)
    local log, c = answerLog[owner], clocks[owner] or 0
    if not log then return 0 end
    local kept = 0
    for i = 1, #log do
        if c - log[i] < NOT_LOADED_TICKS then kept = kept + 1; log[kept] = log[i] end
    end
    for i = #log, kept + 1, -1 do log[i] = nil end
    return kept
end

local function requested(id)
    if id == nil then return false end
    return requestSet[id] ~= nil
end

-- D3: true once an uncached request has gone NOT_LOADED_TICKS owner ticks unanswered.
local function expired(id, owner)
    local r = requestSet[id]
    if not r then return false end
    local at = r.at[owner]
    if not at then r.at[owner] = clocks[owner]; trackFlight(owner, id); return false end
    return clocks[owner] - at >= NOT_LOADED_TICKS
end

-- D7: "ok" (cached), "wait" (uncached, unanswered) or the failure reason of a product.
local function productState(pid, owner, justRequested)
    if failedSet[pid] then return failedSet[pid] end
    local okC, cached = pcall(C_Item.IsItemDataCachedByID, pid)
    if okC and cached then
        awaited[pid] = nil
        answer(pid, "answered")
        return "ok"
    end
    if not awaited[pid] then
        -- Nobody is awaiting it: a fresh request, timed from now on this owner's clock (ADR 0376
        -- D3/D7). A host that arrives while another awaits joins that request and its deadline.
        awaited[pid] = {}
        local r = requestSet[pid]
        if not justRequested and (not r or r.answered) then
            requestSet[pid] = { ["at"] = { [owner] = clocks[owner] }, ["answered"] = false }
            trackFlight(owner, pid)
            pcall(C_Item.RequestLoadItemDataByID, pid)
        end
        return "wait"
    end
    if expired(pid, owner) then failedSet[pid] = "not_loaded"; return "not_loaded" end
    return "wait"
end

local function failedReason(id)
    return failedSet[id]
end

-- Finish `key` for the session under `reason`, reporting it once through `onSkip`. `id` is the
-- item whose failure this is; a not_loaded key is remembered under it, by key, so a later
-- refusal of that item can correct the report (ADR 0447 D1).
local function fail(key, reason, onSkip, id)
    local st = tracks[key]
    if not st then st = { n = 0 }; tracks[key] = st end
    st.done = true
    if reason == "not_loaded" and id ~= nil and onSkip then
        local m = notLoaded[id]
        if not m then m = {}; notLoaded[id] = m end
        m[key] = onSkip
    end
    if onSkip then onSkip(key, reason) end
end

-- The client refused `itemID` (ITEM_DATA_LOAD_RESULT success=false): memoise "not_found" and
-- end every host awaiting it as a product, each through its own onSkip and onFail. A refusal
-- nobody is waiting on is ignored unless the caller says its own walk id was pending
-- (`ownPending`). Returns false when the item had already failed or nothing cared.
-- ADR 0447 D1: a refusal that arrives after the item was given up as not_loaded flips it to
-- not_found and re-reports each remembered key once, through its own onSkip (never onFail).
local function refuse(itemID, ownPending)
    if type(itemID) ~= "number" or itemID <= 0 or itemID ~= math.floor(itemID) then return false end
    answer(itemID, "refused")
    if failedSet[itemID] == "not_loaded" then
        failedSet[itemID] = "not_found"
        awaited[itemID] = nil
        local mem = notLoaded[itemID]
        notLoaded[itemID] = nil
        for key, onSkip in pairs(mem or {}) do pcall(onSkip, key, "not_found") end
        return true
    end
    if failedSet[itemID] then return false end
    local hosts = awaited[itemID]
    if not (ownPending or hosts) then return false end
    failedSet[itemID] = "not_found"
    awaited[itemID] = nil
    for key, h in pairs(hosts or {}) do
        local st = tracks[key]
        if not (st and st.done) then
            fail(key, "not_found", h.onSkip)
            if h.onFail then pcall(h.onFail) end
        end
    end
    return true
end

local function isDone(key)
    local st = tracks[key]
    return st ~= nil and st.done == true
end

local function forget(key)
    tracks[key] = nil
end

-- The ONE completeness engine for item ids and links (ADR 0374 D5, 0376). One attempt =
-- one read; stores the passing read, or after MAX_TOOLTIP_ATTEMPTS counted failing reads
-- reports the last failed check through onSkip. A read made while a named product is still
-- uncached and unanswered is not counted, and a refused or silent product ends the host
-- under the product's reason. Returns true once the key is finished.
--   key    : item id (walk) or item string (link)
--   id     : the numeric item id (cache / spell / meta lookups)
--   read   : function() -> tooltip answer
--   store  : function(mapped) writes the passing read; false = declined (finished, nothing written)
--   owner  : "walk" | "link" (whose ticks time the requests)
--   timed  : true when the host's own id is requested here (walk): D3 not_loaded applies
--   onFail : function() run when a refused product ends the host between its ticks
--   onSkip : function(key, reason) run once when the key finishes under a reason
local function attempt(key, id, read, store, owner, timed, onFail, onSkip)
    local st = tracks[key]
    if st and st.done then return true end
    if st and st.products then
        for _, pid in ipairs(st.products) do
            local s = productState(pid, owner)
            if s ~= "ok" and s ~= "wait" then fail(key, s, onSkip, pid); return true end
        end
    end
    if not C_Item.IsItemDataCachedByID(id) then
        if timed and expired(id, owner) then
            -- an item the client already refused keeps that reason (ADR 0447 D1)
            local why = failedSet[id] or "not_loaded"
            failedSet[id] = why
            fail(key, why, onSkip, id)
            return true
        end
        return false
    end
    answer(id, "answered")
    if not st then st = { n = 0 }; tracks[key] = st end
    local okR, data = pcall(read)
    if not okR then data = nil end
    local lines = type(data) == "table" and data.lines or nil
    local mapped, failedCheck
    local waiting = false
    if type(lines) ~= "table" then
        failedCheck = "no_tooltip"
    else
        local secret
        mapped, secret = buildTooltipLines(lines)
        if secret then st.n = st.n + 1; st.done = true; return true end
        st.products = collectProducts(lines)
        for _, pid in ipairs(st.products) do
            local s = productState(pid, owner, requestOnce(pid, owner))
            if s == "wait" then
                waiting = true
                awaited[pid][key] = { onFail = onFail, onSkip = onSkip }
            elseif s ~= "ok" then
                fail(key, s, onSkip, pid)
                return true
            end
        end
        mapped = filterAppearance(mapped)
        if #mapped == 0 then failedCheck = "no_tooltip" end
    end
    if not waiting then st.n = st.n + 1 end
    if not failedCheck then
        if waiting then
            failedCheck = "product"
        elseif not spellComplete(id) then
            failedCheck = "spell"
        elseif hasPlaceholder(mapped) then
            failedCheck = "placeholder"
        elseif not linesEqual(mapped, st.prev) then
            failedCheck = "unstable"
        end
    end
    st.prev = mapped
    if not failedCheck then
        store(mapped)
        st.done = true
        return true
    end
    if not waiting and st.n >= MAX_TOOLTIP_ATTEMPTS then
        fail(key, failedCheck, onSkip)
        return true
    end
    return false
end

lib.fieldRaw, lib.colourHex, lib.productId, lib.itemDataType = fieldRaw, colourHex, productId, itemDataType
lib.buildTooltipLines, lib.collectProducts = buildTooltipLines, collectProducts
lib.clientString, lib.stringsReport = clientString, stringsReport
lib.filterAppearance, lib.linesEqual, lib.hasPlaceholder = filterAppearance, linesEqual, hasPlaceholder
lib.spellComplete, lib.readMeta = spellComplete, readMeta
lib.tick, lib.requestOnce, lib.requested, lib.expired = tick, requestOnce, requested, expired
lib.productState, lib.failedReason = productState, failedReason
lib.inFlight, lib.answers = inFlight, answers
lib.attempt, lib.fail, lib.refuse, lib.isDone, lib.forget = attempt, fail, refuse, isDone, forget
