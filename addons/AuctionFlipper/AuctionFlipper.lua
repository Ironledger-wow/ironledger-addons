-- AuctionFlipper -- a first-party WoW Classic Era addon.
--
-- One job: turn AHDB's live in-memory scan into a shortlist of vendor-flip buyouts
-- (buy on the AH below the item's vendor sell price, sell to a vendor) and let the
-- operator buy the top one with a single keypress. CharacterTracker stays a passive
-- recorder -- this is a separate addon precisely so the recorder never gains a code
-- path that can spend the operator's gold.
--
-- Three-beat flow, each beat with a distinct job:
--   Stage()   -- pure over AHDB's in-memory scan (AuctionDBSaved.ah / the itemDB /
--                AuctionDB:AHGetAuctionInfoByLink). Issues NO query. Builds
--                AuctionFlipper.candidates (qualifying, sorted by descending
--                listingMargin) and AuctionFlipper.rejected (staging-time exclusions,
--                with a reason). Entry points: the /flip slash command and
--                AUCTION_HOUSE_SHOW.
--   Verify()  -- issues ONE exact-match QueryAuctionItems for the top candidate,
--                guarded by CanSendAuctionQuery(). Never buys.
--   Execute() -- the ONLY caller of PlaceAuctionBid, reachable from the button's
--                OnClick (a real key/mouse press -- PlaceAuctionBid is hardware-event
--                gated and cannot be called any other way). Fully synchronous: derives
--                the live browse index by re-reading the CURRENT "list" results (data
--                the client already holds, no network wait) rather than trusting a
--                staged index or issuing a query from inside the press, then buys
--                exactly once and re-stages.
--
-- The margin predicate this addon evaluates is duplicated, on purpose, from
-- app/strategies/vendor_flip.py's assess(): Python evaluates history, this addon
-- evaluates live client state Python cannot see. Same expression, evaluated at this
-- surface's own threshold (fires on ANY positive margin -- the operator is already
-- standing at the auctioneer with the row verified, where even a few copper of margin
-- is free gold):
--
--   total_margin = vendorPrice * quantity - buyoutTotal
--   fires  iff    vendorPrice is KNOWN      (absent refuses; absent is not zero)
--          and    buyoutTotal > 0           (buyout side only)
--          and    total_margin > 0
--          and    total_margin >= MIN_UNIT_MARGIN * quantity

local MIN_UNIT_MARGIN = 0

local MESSAGE_CAP = 50

-- Identity is always the item id parsed from a hyperlink -- never the display name,
-- which collides ("Trickster's Leggings of the Owl" vs "... of the Bear").
local function itemIdFromLink(link)
    if not link then return nil end
    local id = link:match("|Hitem:(%d+)")
    return id and tonumber(id) or nil
end

local function itemNameFromLink(link)
    if not link then return nil end
    return link:match("%[(.-)%]")
end

-- Render copper as "Xg Ys Zc", omitting any leading zero unit entirely (never "0g").
local function moneyString(copper)
    copper = math.floor((copper or 0) + 0.5)
    if copper < 0 then copper = 0 end
    local g = math.floor(copper / 10000)
    local s = math.floor((copper % 10000) / 100)
    local c = copper % 100
    local parts = {}
    if g > 0 then parts[#parts + 1] = g .. "g" end
    if s > 0 or g > 0 then parts[#parts + 1] = s .. "s" end
    parts[#parts + 1] = c .. "c"
    return table.concat(parts, " ")
end

AuctionFlipper = {
    candidates = {},
    rejected = {},
    ready = false,
    lastAction = nil,
    messages = {},
}

local function addMessage(msg)
    local m = AuctionFlipper.messages
    m[#m + 1] = msg
    while #m > MESSAGE_CAP do table.remove(m, 1) end
    if print then print(msg) end
end

-- itemDB (`AuctionDBSaved["itemDB_" .. WOW_PROJECT_ID]`) is keyed by AHDB's v4key
-- (never a numeric item id) and its value is EITHER the resolved CSV+link AHDB's
-- `AddToItemDB` writes once `GetItemInfo` has cached the item --
-- "<sellPrice>,<stackCount>,<classID>,<subClassID>,<rarity>,<minLevel><itemLink>", no
-- separator before the link -- OR, when uncached, a BARE link (always starts with "|",
-- AHDB's own `HasItemInfo` discriminator). Returns (vendorPrice, itemLink) for a
-- resolved entry, or (nil, itemLink) for an uncached one (D7 "no vendor price" refusal
-- -- never coerced to 0), or (nil, nil) if `raw` doesn't match either real shape.
local function parseItemDBEntry(raw)
    if type(raw) ~= "string" or #raw == 0 then return nil, nil end
    if raw:sub(1, 1) == "|" then return nil, raw end
    local vendorPriceText, itemLink = raw:match("^(%d+),%d+,%d+,%d+,%d+,%d+(|.+)$")
    if not vendorPriceText or not itemLink then return nil, nil end
    return tonumber(vendorPriceText), itemLink
end

-- Evaluate every LISTING in `AuctionDB:AHGetAuctionInfoByLink(itemLink)`'s rawData
-- ladder against the D6 predicate + D7 affordability, and keep the qualifying listing
-- with the greatest `listingMargin` (one press buys one listing, so this maximizes
-- gold per press). Returns (candidateRow, nil) on success, (nil, reason) for a rail
-- this addon can name a reason for, or (nil, nil) to exclude the item silently (AHDB
-- itself erroring on it, reporting no live listings, or an empty/malformed ladder --
-- none of those is one of the pinned rejected reasons).
local function evaluateItem(itemId, itemLink, vendorPrice, money)
    local res = AuctionDB:AHGetAuctionInfoByLink(itemLink)
    if type(res) ~= "table" then return nil, nil end
    if res.error then return nil, nil end          -- AHDB errored on this item
    if res.found ~= true then return nil, nil end   -- not currently listed
    if type(res.rawData) ~= "table" then return nil, nil end

    local bestRow, reason = nil, nil
    for _seller, auctionsBySeller in pairs(res.rawData) do
        if type(auctionsBySeller) == "table" then
            for _, auctionStr in ipairs(auctionsBySeller) do
                local _timeLeft, itemCount, _minBid, buyoutPrice, _bidAmount =
                    AuctionDB:extractAuctionData(auctionStr)
                if itemCount and itemCount > 0 then
                    if not buyoutPrice or buyoutPrice <= 0 then
                        reason = reason or "no buyout"
                    else
                        local totalMargin = vendorPrice * itemCount - buyoutPrice
                        if totalMargin <= 0 or totalMargin < MIN_UNIT_MARGIN * itemCount then
                            reason = reason or "below margin"
                        elseif (money or 0) < buyoutPrice then
                            reason = reason or "unaffordable"
                        else
                            local unitMargin = math.floor(totalMargin / itemCount)
                            local listingMargin = unitMargin * itemCount
                            if not bestRow or listingMargin > bestRow.listingMargin then
                                bestRow = {
                                    itemId = itemId,
                                    name = itemNameFromLink(itemLink) or "",
                                    link = itemLink,
                                    quantity = itemCount,
                                    buyoutTotal = buyoutPrice,
                                    buyoutPerUnit = math.floor(buyoutPrice / itemCount),
                                    vendorPrice = vendorPrice,
                                    unitMargin = unitMargin,
                                    listingMargin = listingMargin,
                                }
                            end
                        end
                    end
                end
            end
        end
    end

    if bestRow then return bestRow, nil end
    return nil, reason
end

-- Stage() -- pure over AHDB's in-memory scan, issues NO query (D3).
--
-- `quiet` (D10): when Stage() is driven by an AUTOMATIC trigger (AUCTION_HOUSE_SHOW
-- itself, or a restage from the wrapped AHendOfScanCB below) having no scan yet is an
-- ordinary startup state, not something to report, so the "no AHDB scan available"
-- message is suppressed. The manual /flip entry point always calls Stage() with no
-- argument (quiet is nil, i.e. vocal): the operator asked and deserves to know why
-- nothing happened.
function AuctionFlipper.Stage(quiet)
    AuctionFlipper.candidates = {}
    AuctionFlipper.rejected = {}
    AuctionFlipper.ready = false

    if type(AuctionDB) ~= "table" then
        addMessage("AuctionFlipper: AHDB (AuctionDB) is not loaded, nothing to stage.")
        return
    end
    if type(AuctionDB.AHGetAuctionInfoByLink) ~= "function" then
        addMessage("AuctionFlipper: AHDB's item lookup is unavailable, nothing to stage.")
        return
    end

    -- A scan entry (`AuctionDBSaved.ah[i]`) carries scalar CONTEXT ONLY (realm/
    -- faction/ts) -- the item UNIVERSE lives in itemDB, walked below. No scan yet
    -- means nothing to stage from at all (the scan entry still supplies the strict
    -- realm gate no item can be judged without).
    local scans = AuctionDBSaved and AuctionDBSaved.ah
    local scan = scans and scans[#scans]
    if not scan then
        if not quiet then
            addMessage("AuctionFlipper: no AHDB scan available to stage from.")
        end
        return
    end

    -- D7: the scan's own realm must match the active character's -- closes the
    -- AHRestoreData "last scan entry regardless of realm" gap. Faction is
    -- deliberately NOT checked: AHDB's own faction field degrades to "Neutral"
    -- whenever the auctioneer isn't targeted, which is the common case.
    local realmMismatch = scan.realm ~= nil and GetRealmName and scan.realm ~= GetRealmName()

    local money = GetMoney and GetMoney() or 0
    local staged = {}

    -- The item UNIVERSE comes from itemDB, never the scan entry (which carries no
    -- `items` field at all). Keyed by AHDB's v4key, not a numeric item id -- walk
    -- VALUES, skipping AHDB's own `_count_`/`_infoCount_` housekeeping meta keys
    -- (any key starting with "_").
    local itemDB = AuctionDBSaved and AuctionDBSaved["itemDB_" .. tostring(WOW_PROJECT_ID)]
    if type(itemDB) == "table" then
        for v4key, raw in pairs(itemDB) do
            if type(v4key) == "string" and v4key:sub(1, 1) ~= "_" then
                local vendorPrice, itemLink = parseItemDBEntry(raw)
                local itemId = itemLink and itemIdFromLink(itemLink) or nil
                if itemId then
                    if realmMismatch then
                        AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                            { itemId = itemId, reason = "scan realm mismatch" }
                    elseif not vendorPrice then
                        AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                            { itemId = itemId, reason = "no vendor price" }
                    else
                        local row, reason = evaluateItem(itemId, itemLink, vendorPrice, money)
                        if row then
                            staged[#staged + 1] = row
                        elseif reason then
                            AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                                { itemId = itemId, reason = reason }
                        end
                    end
                end
            end
        end
    end

    table.sort(staged, function(x, y) return x.listingMargin > y.listingMargin end)
    AuctionFlipper.candidates = staged

    addMessage(string.format(
        "AuctionFlipper: staged %d candidate(s), %d rejected.",
        #staged, #AuctionFlipper.rejected))
end

-- Does the CURRENT live "list" browse still hold the top staged candidate at the
-- staged quantity/price? Shared by Verify()'s AUCTION_ITEM_LIST_UPDATE handling and
-- Execute()'s synchronous re-derivation.
local function findLiveIndex(candidate)
    local n = GetNumAuctionItems and GetNumAuctionItems("list") or 0
    for i = 1, n do
        local liveLink = GetAuctionItemLink("list", i)
        if itemIdFromLink(liveLink) == candidate.itemId then
            local _name, _texture, count, _quality, _canUse, _level, _levelColHeader,
                  _minBid, _minIncrement, buyoutPrice = GetAuctionItemInfo("list", i)
            if count == candidate.quantity and buyoutPrice == candidate.buyoutTotal then
                return i
            end
        end
    end
    return nil
end

-- Verify() -- issues ONE exact-match QueryAuctionItems for the top candidate,
-- guarded by CanSendAuctionQuery(). Never calls PlaceAuctionBid.
function AuctionFlipper.Verify()
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[1]
    if not c then AuctionFlipper.ready = false; return end
    if not (CanSendAuctionQuery and CanSendAuctionQuery()) then return end
    QueryAuctionItems(c.name, nil, nil, 0, false, 0, false, true, nil)
end

-- The AUCTION_ITEM_LIST_UPDATE handler: settle `ready` off the live results the
-- query above requested. Never buys.
local function onAuctionItemListUpdate()
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[1]
    AuctionFlipper.ready = c ~= nil and findLiveIndex(c) ~= nil
end

-- Execute() -- the ONLY caller of PlaceAuctionBid, reachable ONLY from the button's
-- OnClick (a real hardware event). Fully synchronous, no query (D3 refinement): the
-- index is derived from the CURRENT live "list" results the client already holds.
function AuctionFlipper.Execute()
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[1]
    if not c then
        AuctionFlipper.lastAction = { ok = false, reason = "nothing staged" }
        addMessage("AuctionFlipper: nothing staged to buy.")
        return
    end

    local index = findLiveIndex(c)
    if not index then
        AuctionFlipper.lastAction = { ok = false, reason = "no longer matches the live listing",
                                      itemId = c.itemId, quantity = c.quantity,
                                      totalPrice = c.buyoutTotal }
        addMessage("AuctionFlipper: " .. c.name .. " no longer matches the live listing, refusing.")
        AuctionFlipper.Stage()
        return
    end

    local money = GetMoney and GetMoney() or 0
    if money < c.buyoutTotal then
        AuctionFlipper.lastAction = { ok = false, reason = "unaffordable",
                                      itemId = c.itemId, quantity = c.quantity,
                                      totalPrice = c.buyoutTotal }
        addMessage("AuctionFlipper: not enough gold for " .. c.name .. " (needs "
                    .. moneyString(c.buyoutTotal) .. "), refusing.")
        AuctionFlipper.Stage()
        return
    end

    -- PlaceAuctionBid(type, index, bid): `type` is the auction LIST ("list" is the
    -- browse tab), never an action name. A buyout is expressed by bidding the
    -- listing's full buyout price, which is what makes this the buyout side (D9).
    PlaceAuctionBid("list", index, c.buyoutTotal)
    AuctionFlipper.lastAction = { ok = true, itemId = c.itemId, quantity = c.quantity,
                                  totalPrice = c.buyoutTotal }
    addMessage(string.format("AuctionFlipper: bought %dx %s for %s.",
        c.quantity, c.name, moneyString(c.buyoutTotal)))
    AuctionFlipper.Stage()
end

-- D10: AHDB publishes its own end-of-sweep extension point, `AuctionDB.AHendOfScanCB`
-- (MoLib's no-op override point, already overridden by AHDB itself) -- invoked once a
-- scan's entry has been written, which is exactly the instant staging becomes
-- possible. Installed on first AUCTION_HOUSE_SHOW, WRAPPING the pre-existing
-- implementation (call through to it first, then restage) rather than replacing it,
-- and guarded so it never stacks on repeated AH opens and never errors when AHDB (or
-- its accessor) is absent.
local ahEndOfScanWrapped = false

local function installAHendOfScanWrap()
    if ahEndOfScanWrapped then return end
    if type(AuctionDB) ~= "table" then return end
    if type(AuctionDB.AHendOfScanCB) ~= "function" then return end

    local original = AuctionDB.AHendOfScanCB
    AuctionDB.AHendOfScanCB = function(self, ...)
        original(self, ...)
        AuctionFlipper.Stage(true)
    end
    ahEndOfScanWrapped = true
end

-- One frame serves BOTH the event dispatch (AUCTION_HOUSE_SHOW to stage,
-- AUCTION_ITEM_LIST_UPDATE to settle `ready`) and the D4 hardware-event button
-- (OnClick -> Execute) -- deliberately never a second CreateFrame, so the button
-- never displaces the event frame.
--
-- This addon NEVER grabs a key for itself. It takes no override binding, so no key
-- changes meaning just because the auction house is open. The action is published in
-- Bindings.xml and the operator binds whatever key they want in the standard Key
-- Bindings panel, or clicks the button. Spending gold should require a key you chose.
-- A PLAIN button, deliberately: PlaceAuctionBid is hardware-event gated but NOT
-- protected, so an ordinary OnClick handler already satisfies the gate, whether the
-- click comes from the mouse or from a key the operator bound to it. A secure
-- template buys nothing here (it routes protected actions through attributes, and
-- overriding its OnClick is exactly what breaks that) while adding taint surface.
local button = CreateFrame("Button", "AuctionFlipperExecuteButton", UIParent)
_G["AuctionFlipperExecuteButton"] = button
button:RegisterEvent("AUCTION_HOUSE_SHOW")
button:RegisterEvent("AUCTION_ITEM_LIST_UPDATE")
button:SetScript("OnEvent", function(self, event, ...)
    if event == "AUCTION_HOUSE_SHOW" then
        installAHendOfScanWrap()
        AuctionFlipper.Stage(true)
    elseif event == "AUCTION_ITEM_LIST_UPDATE" then
        onAuctionItemListUpdate()
    end
end)
button:SetScript("OnClick", function() AuctionFlipper.Execute() end)

-- /flip stages only, never buys (D4: the slash command opens and stages, only the
-- hardware-event button buys).
SLASH_AUCTIONFLIPPER1 = "/flip"
SlashCmdList["AUCTIONFLIPPER"] = function()
    AuctionFlipper.Stage()
end
