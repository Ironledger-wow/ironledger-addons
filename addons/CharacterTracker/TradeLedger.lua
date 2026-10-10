-- CharacterTracker trades ledger (ADR 0366, extending ADR 0336).
--
-- Where no third-party addon records player trades (Journalator is absent), CharacterTracker
-- writes its own per-character ["tradeLedger"] section: one dated row per completed trade.
--
-- Measured sequence (Forever 1.60.1.70338): TRADE_SHOW, then TRADE_PLAYER_ITEM_CHANGED /
-- TRADE_TARGET_ITEM_CHANGED / TRADE_MONEY_CHANGED / TRADE_UPDATE / TRADE_ACCEPT_UPDATE while the
-- offers are made, our side emptying one event before the partner's, TRADE_CLOSED x2 and only
-- THEN UI_INFO_MESSAGE(251, "Trade complete."). UnitGUID("NPC") is a Player- GUID from
-- TRADE_SHOW and nil from TRADE_CLOSED, so the partner is read at TRADE_SHOW.
--
-- A snapshot starts at TRADE_SHOW (discarding any earlier one). Each of the five trade events
-- reads BOTH sides (slots 1-6 only; our item id is the 8th return of GetTradePlayerItemInfo,
-- the partner's the 7th of GetTradeTargetItemInfo). Per side the "latest" reading is the latest
-- NON-EMPTY one, replaced whole; the "accepted" reading is both sides as read AT the last
-- TRADE_ACCEPT_UPDATE (empty included). UI_INFO_MESSAGE 251 commits the accepted reading when
-- any accept fired, else the latest readings; a trade where nothing moved writes nothing.
-- A new TRADE_SHOW, message 250, UI_ERROR_MESSAGE 276, PLAYER_LOGOUT, or a 251 later than
-- TRADE_COMMIT_WINDOW_SEC after the last TRADE_CLOSED discards the snapshot.
--
-- Section entry: { ts, partner?, partnerGuid?, moneyOut?, moneyIn?, items? = { {side, itemId,
-- qty}... } }, out legs then in legs. ts is the 251 message's. A nil field is omitted, never
-- stored as 0 or "".
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent).

local _, ns = ...

local TRADE_LEDGER_CAP = 500        -- ring-buffer rows per character (FIFO)
local TRADE_COMMIT_WINDOW_SEC = 10  -- a 251 is attributed to a window only this soon after its close
local MAX_SLOT = 6                  -- the seventh slot is "will not be traded", never a leg

local onLedgerEvent = ns.onLedgerEvent

local snap = nil   -- { partner, partnerGuid, latestOut, latestIn, accepted, lastClose }

-- A non-empty, non-secret string, else nil.
local function cleanString(v)
    if type(v) ~= "string" or v == "" or ns.isSecret(v) then return nil end
    return v
end

-- One side's reading: { copper = n|nil, items = { {itemId, qty}... } }, or nil when empty or
-- unreadable. `info` is GetTradePlayerItemInfo / GetTradeTargetItemInfo, `idSlot` the position
-- of the item id in its returns, `money` the side's copper accessor.
local function readSide(info, idSlot, money)
    local reading = { items = {} }
    if info then
        for i = 1, MAX_SLOT do
            local ok, r = pcall(function() return { info(i) } end)
            if ok and type(r) == "table" then
                local itemId = ns.cleanNumber(r[idSlot])
                if itemId and itemId > 0 then
                    reading.items[#reading.items + 1] = { itemId = itemId, qty = ns.positiveQty(r[3]) }
                end
            end
        end
    end
    if money then
        local ok, c = pcall(money)
        c = ok and ns.cleanNumber(c) or nil
        if c and c > 0 then reading.copper = c end
    end
    if #reading.items == 0 and not reading.copper then return nil end
    return reading
end

local function readBoth()
    return readSide(GetTradePlayerItemInfo, 8, GetPlayerTradeMoney),
           readSide(GetTradeTargetItemInfo, 7, GetTargetTradeMoney)
end

local function readPartner()
    local guid, name
    if UnitGUID then
        local ok, g = pcall(UnitGUID, "NPC")
        if ok and cleanString(g) and g:match("^Player%-") then guid = g end
    end
    if GetUnitName then
        local ok, n = pcall(GetUnitName, "NPC", false)
        if ok then name = cleanString(n) end
    end
    return name, guid
end

local function onTradeRead()
    if not snap then return end
    local out, inn = readBoth()
    if out then snap.latestOut = out end
    if inn then snap.latestIn = inn end
    return out, inn
end

onLedgerEvent("TRADE_SHOW", function()
    snap = {}
    snap.partner, snap.partnerGuid = readPartner()
end)

for _, event in ipairs({ "TRADE_PLAYER_ITEM_CHANGED", "TRADE_TARGET_ITEM_CHANGED",
                         "TRADE_MONEY_CHANGED", "TRADE_UPDATE" }) do
    onLedgerEvent(event, function() onTradeRead() end)
end

onLedgerEvent("TRADE_ACCEPT_UPDATE", function()
    if not snap then return end
    local out, inn = onTradeRead()
    snap.accepted = { out = out, inn = inn }
end)

onLedgerEvent("TRADE_CLOSED", function()
    if snap then snap.lastClose = time() end
end)

onLedgerEvent("UI_INFO_MESSAGE", function(code)
    code = ns.cleanNumber(code)
    if code == 250 then snap = nil; return end
    if code ~= 251 or not snap then return end
    local s = snap
    snap = nil
    local now = time()
    if s.lastClose and now - s.lastClose > TRADE_COMMIT_WINDOW_SEC then return end
    local out, inn
    if s.accepted then out, inn = s.accepted.out, s.accepted.inn
    else out, inn = s.latestOut, s.latestIn end
    if not out and not inn then return end
    local items = {}
    for _, side in ipairs({ { "out", out }, { "in", inn } }) do
        for _, leg in ipairs(side[2] and side[2].items or {}) do
            items[#items + 1] = { ["side"] = side[1], ["itemId"] = leg.itemId, ["qty"] = leg.qty }
        end
    end
    ns.ringAppend("tradeLedger", {
        ["ts"] = now,
        ["partner"] = s.partner,
        ["partnerGuid"] = s.partnerGuid,
        ["moneyOut"] = out and out.copper or nil,
        ["moneyIn"] = inn and inn.copper or nil,
        ["items"] = #items > 0 and items or nil,
    }, TRADE_LEDGER_CAP)
end)

onLedgerEvent("UI_ERROR_MESSAGE", function(code)
    if ns.cleanNumber(code) == 276 then snap = nil end
end)

onLedgerEvent("PLAYER_LOGOUT", function() snap = nil end)
