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

-- Evaluate ONE scanned item id/link against AHDB's in-memory state + the D6
-- predicate + the D7 affordability rail. Returns (candidateRow, nil) on success,
-- (nil, reason) for a rail this addon can name a reason for, or (nil, nil) to
-- exclude the item silently (AHDB itself erroring on it, or reporting no live
-- listings -- neither is one of the pinned rejected reasons).
local function evaluateCandidate(itemId, itemLink, money)
    local itemDB = AuctionDBSaved and AuctionDBSaved["itemDB_" .. tostring(WOW_PROJECT_ID)]
    local raw = itemDB and itemDB[itemId]
    if not raw then return nil, "no vendor price" end

    local vendorPriceText = raw:match("^(%d+),")
    local vendorPrice = vendorPriceText and tonumber(vendorPriceText) or nil
    if not vendorPrice then return nil, "no vendor price" end

    local found, _ts, _quantity, _numAuctions, _numSellers, _minBid, _minBuyout, rawData =
        AuctionDB:AHGetAuctionInfoByLink(itemLink)
    if type(found) == "table" then return nil, nil end   -- AHDB errored on this item
    if found ~= true then return nil, nil end             -- not currently listed
    if type(rawData) ~= "table" or not rawData[1] then return nil, nil end

    local qty = rawData[1].count
    local buyoutTotal = rawData[1].buyout
    if not qty or qty <= 0 then return nil, nil end
    if not buyoutTotal or buyoutTotal <= 0 then return nil, "no buyout" end

    local totalMargin = vendorPrice * qty - buyoutTotal
    if totalMargin <= 0 or totalMargin < MIN_UNIT_MARGIN * qty then
        return nil, "below margin"
    end

    if (money or 0) < buyoutTotal then return nil, "unaffordable" end

    local unitMargin = math.floor(totalMargin / qty)
    return {
        itemId = itemId,
        name = itemNameFromLink(itemLink) or "",
        link = itemLink,
        quantity = qty,
        buyoutTotal = buyoutTotal,
        buyoutPerUnit = math.floor(buyoutTotal / qty),
        vendorPrice = vendorPrice,
        unitMargin = unitMargin,
        listingMargin = unitMargin * qty,
    }, nil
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

    local scans = AuctionDBSaved and AuctionDBSaved.ah
    local scan = scans and scans[#scans]
    if not scan or not scan.items then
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
    for _, itemLink in ipairs(scan.items) do
        local itemId = itemIdFromLink(itemLink)
        if itemId then
            if realmMismatch then
                AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                    { itemId = itemId, reason = "scan realm mismatch" }
            else
                local row, reason = evaluateCandidate(itemId, itemLink, money)
                if row then
                    staged[#staged + 1] = row
                elseif reason then
                    AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                        { itemId = itemId, reason = reason }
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
