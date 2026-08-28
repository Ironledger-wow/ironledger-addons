-- AuctionFlipper -- a first-party WoW Classic Era addon.
--
-- One job: turn AHDB's live in-memory scan into a shortlist of vendor-flip buyouts
-- (buy on the AH below the item's vendor sell price, sell to a vendor) and let the
-- operator buy the top one with a single keypress. CharacterTracker stays a passive
-- recorder -- this is a separate addon precisely so the recorder never gains a code
-- path that can spend the operator's gold.
--
-- Two-beat flow, each beat with a distinct job (ADR 0305 D1 removed the third beat,
-- Verify(), entirely -- see the note above findBuyableIndex() below for why):
--   Stage()   -- pure over AHDB's in-memory scan (AuctionDBSaved.ah / the itemDB /
--                AuctionDB:AHGetAuctionInfoByLink). Issues NO query. Builds
--                AuctionFlipper.candidates (qualifying, sorted by descending
--                listingMargin) and AuctionFlipper.rejected (staging-time exclusions,
--                with a reason), then computes AuctionFlipper.buyableIndex/ready from
--                the live "list" results already held (ADR 0305 D2/D3). Entry points:
--                the /flip slash command and AUCTION_HOUSE_SHOW.
--   Execute() -- the ONLY caller of PlaceAuctionBid, reachable from the button's
--                OnClick (a real key/mouse press -- PlaceAuctionBid is hardware-event
--                gated and cannot be called any other way). Fully synchronous: walks
--                candidates in board order and buys the first one with a live match
--                (ADR 0305 D2), re-reading the CURRENT "list" results (data the client
--                already holds, no network wait) rather than issuing a query from
--                inside the press, then buys at most once. No restage, no timer.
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

local NO_FLIP_MESSAGE = "Nothing to flip."

local MESSAGE_CAP = 50

-- ADR 0291 D15 -- the game's own colour vocabulary the scan-age indicator borrows,
-- rather than inventing a private one: fresh is the same green this window already
-- uses for a positive margin, aging is the gold already on the top row, stale is red,
-- and grey (the client's poor-quality colour) covers every case where no age judgment
-- can be asserted at all.
local SCAN_AGE_COLOR_FRESH = "|cff40ff40"
local SCAN_AGE_COLOR_AGING = "|cffffd100"
local SCAN_AGE_COLOR_STALE = "|cffff2020"
local SCAN_AGE_COLOR_GREY = "|cff9d9d9d"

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
    -- ADR 0305 D3 -- the 1-based position in `candidates` a press would buy, or `nil`
    -- when no row on the board matches what the live "list" browse currently shows.
    -- `ready` below is LITERALLY `buyableIndex ~= nil`, and both are assigned ONLY by
    -- recomputeBuyable() (defined near findBuyableIndex() below), so the two can never
    -- disagree -- there is exactly one source of truth for "is there anything to buy
    -- right now".
    buyableIndex = nil,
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

-- FormatScanAge (ADR 0291 D15) -- PURE: reads no globals, touches no frame. Dot-
-- declared (not colon) so it takes exactly the four listed arguments.
--
-- `state` short-circuits first: "no_scan"/"other_realm" ignore ts/tickerInterval
-- entirely and read grey, since no age can be asserted either way. Otherwise the age
-- is `now - ts`, clamped to zero on clock skew (never rendered as a scan from the
-- future).
--
-- Returns TWO values on purpose: the display text is floored to its largest whole
-- unit ("1m ago"), but the colour judgment is made on the clamped-but-NOT-floored age,
-- so a 119-second age can print "1m ago" while still being judged aging rather than
-- fresh. A fused pre-coloured string could not keep those two facts independently
-- pinnable.
--
-- `tickerInterval` must be checked with `type(...) == "number"`, not a bare
-- truthiness/relational test: Lua 5.1's relational operators (`<=`) RAISE on a
-- number-vs-string comparison, unlike the arithmetic operators which coerce, so a
-- malformed third-party `AuctionDB.tickerInterval` must not be able to error out of a
-- 1-second ticker callback.
function AuctionFlipper.FormatScanAge(state, ts, now, tickerInterval)
    if state == "no_scan" then return "no scan", SCAN_AGE_COLOR_GREY end
    if state == "other_realm" then return "other realm", SCAN_AGE_COLOR_GREY end

    local age = now - ts
    if age < 0 then age = 0 end

    local text
    if age < 60 then
        text = age .. "s ago"
    elseif age < 3600 then
        text = math.floor(age / 60) .. "m ago"
    elseif age < 86400 then
        text = math.floor(age / 3600) .. "h ago"
    else
        text = math.floor(age / 86400) .. "d ago"
    end

    local t = tickerInterval
    local color
    if type(t) ~= "number" or t <= 0 then
        color = SCAN_AGE_COLOR_GREY
    elseif age <= t then
        color = SCAN_AGE_COLOR_FRESH
    elseif age <= 2 * t then
        color = SCAN_AGE_COLOR_AGING
    else
        color = SCAN_AGE_COLOR_STALE
    end

    return text, color
end

-- ── The window ───────────────────────────────────────────────────────────────
--
-- Native Blizzard chrome (BasicFrameTemplateWithInset + UIPanelButtonTemplate) so it
-- reads as part of the auction house rather than something bolted on. Chat is not a
-- usable surface for this: a shortlist you must read BEFORE spending gold cannot live
-- somewhere Trade spam buries it within seconds.
--
-- The BUYABLE row (ADR 0305 D3 -- the first row, in board order, that matches the live
-- browse; not necessarily row 1) is the one a press buys, so it is the only emphasized
-- thing on the panel: gold and prefixed. Every other row is quiet by comparison. That
-- single emphasis IS the interface -- it answers "what am I about to buy" at a glance,
-- and the Buy button disables itself entirely rather than ever inviting a press that
-- cannot succeed.

local WINDOW_ROWS = 14
local window, rowName, rowInfo, emptyText = nil, {}, {}, nil

-- ADR 0291 D15 -- the one-second repaint ticker for the scan-age indicator, started
-- (idempotently) by ShowWindow() and cancelled by HideWindow().
local scanAgeTicker = nil

local function buildWindow()
    if window then return window end

    window = CreateFrame("Frame", "AuctionFlipperWindow", UIParent,
                         "BasicFrameTemplateWithInset")
    window:SetSize(360, 390)
    window:SetPoint("CENTER", UIParent, "CENTER", 300, 0)
    window:SetFrameStrata("HIGH")
    window:SetMovable(true)
    window:EnableMouse(true)
    window:RegisterForDrag("LeftButton")
    window:SetScript("OnDragStart", window.StartMoving)
    window:SetScript("OnDragStop", window.StopMovingOrSizing)
    window:SetClampedToScreen(true)
    window:Hide()

    if window.TitleText then window.TitleText:SetText("Vendor Flips") end

    -- ADR 0291 D15 -- the scan-age indicator. Right-anchored in the title bar clear of
    -- the close button, deliberately its own FontString rather than appended to
    -- TitleText: TitleText keeps saying "Vendor Flips" so the window's name does not
    -- slide sideways every repaint as the age's width changes.
    window.scanAgeText = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
    window.scanAgeText:SetPoint("TOPRIGHT", window, "TOPRIGHT", -34, -6)

    emptyText = window:CreateFontString(nil, "ARTWORK", "GameFontDisableLarge")
    emptyText:SetPoint("CENTER", window, "CENTER", 0, 10)
    emptyText:SetText(NO_FLIP_MESSAGE)

    for i = 1, WINDOW_ROWS do
        local face = (i == 1) and "GameFontNormal" or "GameFontHighlightSmall"
        local name = window:CreateFontString(nil, "ARTWORK", face)
        name:SetPoint("TOPLEFT", window, "TOPLEFT", 16, -34 - (i - 1) * 22)
        name:SetJustifyH("LEFT")
        name:SetWidth(190)
        rowName[i] = name

        local info = window:CreateFontString(nil, "ARTWORK",
                                             (i == 1) and "GameFontNormal" or "GameFontHighlightSmall")
        info:SetPoint("TOPRIGHT", window, "TOPRIGHT", -16, -34 - (i - 1) * 22)
        info:SetJustifyH("RIGHT")
        rowInfo[i] = info
    end

    local buy = CreateFrame("Button", "AuctionFlipperBuyButton", window,
                            "UIPanelButtonTemplate")
    buy:SetSize(160, 24)
    buy:SetPoint("BOTTOM", window, "BOTTOM", 0, 14)
    buy:SetText("Buy top listing")
    buy:SetScript("OnClick", function() AuctionFlipper.Execute() end)
    window.buyButton = buy

    return window
end

-- Repaint from AuctionFlipper.candidates. Called at the end of every Stage() and
-- AUCTION_ITEM_LIST_UPDATE, so the panel always shows what a press would actually buy
-- right now.
--
-- ADR 0305 D3 -- under D2's walk the buyable row need not be row 1, so the emphasis
-- (the "> " prefix and the gold highlight) moves to `AuctionFlipper.buyableIndex`
-- instead of always painting row 1. The Buy button is gated on the SAME field, not on
-- `#rows == 0`: a non-empty board with every row unmatched must still disable the
-- button (D3: "the window never invites a press that cannot succeed"), which the old
-- "any candidates at all" test could not express.
local function refreshWindow()
    if not window then return end
    local rows = AuctionFlipper.candidates or {}
    local buyableIndex = AuctionFlipper.buyableIndex

    for i = 1, WINDOW_ROWS do
        local c = rows[i]
        if c then
            local isBuyable = (i == buyableIndex)
            rowName[i]:SetText((isBuyable and "> " or "   ") .. (c.name or "")
                                .. (c.quantity > 1 and (" x" .. c.quantity) or ""))
            rowInfo[i]:SetText(moneyString(c.buyoutTotal) .. "   |cff40ff40+"
                                .. moneyString(c.listingMargin) .. "|r")
            -- Reset every non-buyable row back to white on every repaint, not just the
            -- newly-buyable one: under D2 the buyable row moves around as the live
            -- browse changes, and a FontString's colour set by a PAST repaint sticks
            -- until something overwrites it, so without this an old highlighted row
            -- would stay gold forever once buyableIndex moved off it.
            if isBuyable then
                rowName[i]:SetTextColor(1, 0.82, 0)
            else
                rowName[i]:SetTextColor(1, 1, 1)
            end
        else
            rowName[i]:SetText("")
            rowInfo[i]:SetText("")
        end
    end

    if #rows == 0 then
        emptyText:SetText(NO_FLIP_MESSAGE)
        emptyText:Show()
    else
        emptyText:Hide()
    end

    if window.buyButton then
        if buyableIndex ~= nil then
            window.buyButton:Enable()
        else
            window.buyButton:Disable()
        end
    end
end

-- RepaintScanAge (ADR 0291 D15) -- reads the CAPTURED staging state (never re-reads
-- AuctionDBSaved.ah live) but the cadence LIVE off AuctionDB.tickerInterval, every
-- time, since the ADR scopes "captured at staging time" to the timestamp only and
-- treats the cadence as an ongoing property of AHDB's own configuration. Public so a
-- spec (or the ticker below) can force a repaint without touching event plumbing.
-- No-ops before the window/FontString exists.
function AuctionFlipper.RepaintScanAge()
    if not window or not window.scanAgeText then return end
    local now = GetServerTime()
    local tickerInterval = AuctionDB and AuctionDB.tickerInterval
    local text, color = AuctionFlipper.FormatScanAge(
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs, now, tickerInterval)
    window.scanAgeText:SetText(color .. text .. "|r")
end

function AuctionFlipper.ShowWindow()
    buildWindow()
    refreshWindow()
    window:Show()
    -- Synchronous first paint (ADR 0291 D15): an alt-tab back in must read the true
    -- age immediately, not up to a second stale while waiting on the ticker below.
    AuctionFlipper.RepaintScanAge()
    -- Idempotent: a second ShowWindow() while a live ticker handle already exists
    -- (e.g. /flip while the auction house is already open) must not stack a second
    -- one -- same non-stacking rule as the AHendOfScanCB wrap below, for the same
    -- reason (a leaked repeating timer, not a visible behaviour change).
    if not scanAgeTicker and C_Timer and C_Timer.NewTicker then
        scanAgeTicker = C_Timer.NewTicker(1, AuctionFlipper.RepaintScanAge)
    end
end

function AuctionFlipper.HideWindow()
    if window then window:Hide() end
    if scanAgeTicker then
        scanAgeTicker:Cancel()
        scanAgeTicker = nil
    end
end

-- ── Listings this session has already resolved ───────────────────────────────
--
-- AHDB's cached scan cannot know about a purchase until its next sweep, so without
-- this the addon re-offers the listing it just bought, forever: buy Silk Cloth, and
-- Stage() puts the same Silk Cloth straight back on top. ONE thing retires a listing
-- and the addon witnesses it directly: a completed purchase (ADR 0305 D4, restoring
-- 0291 D14 in full -- 0304's second writer, which retired a listing on an answered
-- QueryAuctionItems proving it gone, is withdrawn along with Verify(), the only thing
-- that ever produced that answer). A press that merely refuses because the CURRENT
-- live browse doesn't hold the row proves nothing by itself and retires nothing --
-- with no query sent, there is no evidence a listing is actually gone rather than
-- simply not in the current browse yet.
--
-- COUNTED, never a flag: several identical listings can share
-- (item id, quantity, buyout), and buying one must leave the others buyable.
-- Cleared whenever a fresh sweep lands, because a new scan IS ground truth.

local consumed, consumedScanTs = {}, nil

local function listingKey(itemId, quantity, buyoutTotal)
    if not itemId or not quantity or not buyoutTotal then return nil end
    return itemId .. ":" .. quantity .. ":" .. buyoutTotal
end

local function retireListing(c)
    local key = c and listingKey(c.itemId, c.quantity, c.buyoutTotal)
    if not key then return end
    consumed[key] = (consumed[key] or 0) + 1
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
local function evaluateItemListings(itemId, itemLink, vendorPrice, money, budget)
    local res = AuctionDB:AHGetAuctionInfoByLink(itemLink)
    if type(res) ~= "table" then return nil, nil end
    if res.error then return nil, nil end          -- AHDB errored on this item
    if res.found ~= true then return nil, nil end   -- not currently listed
    if type(res.rawData) ~= "table" then return nil, nil end

    local rows, reason = {}, nil
    for _seller, auctionsBySeller in pairs(res.rawData) do
        if type(auctionsBySeller) == "table" then
            for _, auctionStr in ipairs(auctionsBySeller) do
                local _timeLeft, itemCount, _minBid, buyoutPrice, _bidAmount =
                    AuctionDB:extractAuctionData(auctionStr)
                local key = listingKey(itemId, itemCount, buyoutPrice)
                if key and budget and (budget[key] or 0) > 0 then
                    -- Bought since AHDB last swept (the only thing that retires a
                    -- listing, ADR 0305 D4). Spend one unit of the retirement budget so
                    -- identical duplicates still come through.
                    budget[key] = budget[key] - 1
                elseif itemCount and itemCount > 0 then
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
                            -- The LISTING's margin is the exact integer, not the
                            -- per-unit figure multiplied back up: flooring first loses
                            -- the remainder, so a 67c stack of 2 displayed as 66c and
                            -- sorted a copper light.
                            local listingMargin = totalMargin
                            rows[#rows + 1] = {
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

    if #rows > 0 then return rows, nil end
    return nil, reason
end

-- Does the CURRENT live "list" browse still hold `candidate` at its staged
-- quantity/price? Shared by findBuyableIndex() below (staging time and every
-- AUCTION_ITEM_LIST_UPDATE) and Execute()'s synchronous re-derivation -- reading data
-- the client ALREADY HOLDS, never issuing a query (ADR 0305 D1: this addon must never
-- be the thing that asks the server anything, full stop -- see the incident recorded
-- at the top of this file's history in ADR 0305's Context).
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

-- ADR 0305 D2 -- the ONE shared walk. `Stage()`, `onAuctionItemListUpdate()` and
-- `Execute()` all resolve "what would a press buy right now" through this SAME
-- function, so there is exactly one definition of "buyable" in the whole file.
-- Board order is unchanged (descending margin, set by Stage()'s table.sort), so the
-- first live match found while walking front-to-back is always the best-margin row
-- that can actually be bought -- a single unmatchable row above it no longer blocks
-- every row beneath it (the operator-reported defect 0304 tried, and failed, to fix
-- by querying).
--
-- Deliberately selects on LIVE MATCH ONLY, ignoring affordability (Ruling 1 of the
-- synthesized red plan): affordability is re-checked by Execute() against the ONE row
-- this function names, on 0291 D7's existing rail, and a press refuses there rather
-- than this function silently skipping to a cheaper row below. Falling through here
-- would buy a row other than the one the window marks, which breaks D3's whole
-- promise that the emphasis means "this is what a press buys".
local function findBuyableIndex()
    local rows = AuctionFlipper.candidates or {}
    for i = 1, #rows do
        if findLiveIndex(rows[i]) then return i end
    end
    return nil
end

-- ADR 0305 D2/D3 -- the ONE place `buyableIndex`/`ready` are ever assigned, so the
-- struct comment's promise above ("the two can never disagree") is actually true
-- rather than merely true by three call sites staying in sync by hand. Every
-- recomputation point -- Stage()'s tail, every AUCTION_ITEM_LIST_UPDATE, and a
-- purchase that just removed a row (so the buyable one may have moved) -- calls this
-- instead of assigning the two fields inline.
local function recomputeBuyable()
    AuctionFlipper.buyableIndex = findBuyableIndex()
    AuctionFlipper.ready = AuctionFlipper.buyableIndex ~= nil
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
    AuctionFlipper.buyableIndex = nil
    AuctionFlipper.ready = false

    if type(AuctionDB) ~= "table" then
        addMessage("AuctionFlipper: AHDB (AuctionDB) is not loaded, nothing to stage.")
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs = "no_scan", nil
        return
    end
    if type(AuctionDB.AHGetAuctionInfoByLink) ~= "function" then
        addMessage("AuctionFlipper: AHDB's item lookup is unavailable, nothing to stage.")
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs = "no_scan", nil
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
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs = "no_scan", nil
        return
    end

    -- D7: the scan's own realm must match the active character's -- closes the
    -- AHRestoreData "last scan entry regardless of realm" gap. Faction is
    -- deliberately NOT checked: AHDB's own faction field degrades to "Neutral"
    -- whenever the auctioneer isn't targeted, which is the common case.
    local realmMismatch = scan.realm ~= nil and GetRealmName and scan.realm ~= GetRealmName()

    -- ADR 0291 D15 -- the age is the SCAN's, captured HERE (never re-read live from
    -- AuctionDBSaved.ah[#ah] at render time): if a newer sweep lands before the next
    -- restage, the board's rows are still the older sweep's, and reporting the newer
    -- timestamp would understate how stale they actually are. stagedScanTs stays nil
    -- for every state but "ok" -- a populated-but-never-rendered timestamp is a trap.
    if realmMismatch then
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs = "other_realm", nil
    else
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs = "ok", scan.ts
    end

    -- A fresh sweep is ground truth: it already reflects whatever was bought, so the
    -- retirement records go with the stale data they were compensating for.
    if scan.ts ~= consumedScanTs then
        consumed, consumedScanTs = {}, scan.ts
    end
    local budget = {}
    for k, v in pairs(consumed) do budget[k] = v end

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
                        local itemRows, reason =
                            evaluateItemListings(itemId, itemLink, vendorPrice, money, budget)
                        if itemRows then
                            for _, row in ipairs(itemRows) do staged[#staged + 1] = row end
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

    -- ADR 0305 D2/D3 -- compute what a press would buy RIGHT NOW from the live "list"
    -- results already held (set by AHDB's own last browse, or by nothing at all): NO
    -- query is issued to answer this.
    recomputeBuyable()

    refreshWindow()
    -- ADR 0291 D15 -- a completed sweep or /flip updates the age immediately rather
    -- than waiting for the next 1-second ticker tick.
    AuctionFlipper.RepaintScanAge()
end

-- The AUCTION_ITEM_LIST_UPDATE handler (ADR 0305 D4/D6) -- an incidental live-browse
-- refresh (the operator scrolling, AHDB's own sweep landing, anything at all) recomputes
-- `buyableIndex`/`ready` off whatever the live "list" results now hold and repaints.
-- That is ALL it does. With `Verify()` gone there is no query this addon ever sent and
-- therefore no answer to read as evidence -- retiring a row here (0304's whole
-- mechanism) is exactly the defect this ADR exists to remove, so this handler retires
-- NOTHING, reads no `total`, and clears no pending record (there is none left to clear).
local function onAuctionItemListUpdate()
    recomputeBuyable()
    refreshWindow()
end

-- Execute() -- the ONLY caller of PlaceAuctionBid, reachable ONLY from the button's
-- OnClick (a real hardware event). Fully synchronous, issues NO query (ADR 0305 D1):
-- walks `candidates` in board order via findBuyableIndex() and buys the first row with
-- a live match, rather than trusting only `candidates[1]` (D2).
function AuctionFlipper.Execute()
    local idx = findBuyableIndex()
    if not idx then
        -- Ruling 2 of the synthesized red plan -- the refusal is about the BOARD, not
        -- a row: no itemId/quantity/totalPrice is attached, because naming one would
        -- imply evidence this addon no longer gathers. Deliberately does NOT restage
        -- (unlike the unaffordable rail below): D4's rule is "changes no state at all",
        -- and 0291 D7's restage exists because the GOLD changed for every row, which
        -- does not apply to a refusal that names no row and no cause other than "the
        -- board and the live browse don't currently agree".
        AuctionFlipper.lastAction = { ok = false, reason = "no match" }
        addMessage("AuctionFlipper: no staged row matches what the auction house "
            .. "currently shows. A fresh scan or browse will change that.")
        return
    end

    local c = AuctionFlipper.candidates[idx]
    local index = findLiveIndex(c)

    local money = GetMoney and GetMoney() or 0
    if money < c.buyoutTotal then
        AuctionFlipper.lastAction = { ok = false, reason = "unaffordable",
                                      itemId = c.itemId, quantity = c.quantity,
                                      totalPrice = c.buyoutTotal }
        addMessage("AuctionFlipper: not enough gold for " .. c.name .. " (needs "
                    .. moneyString(c.buyoutTotal) .. "), refusing.")
        -- The ONE refusal that genuinely warrants a full restage (0291 D7 UNCHANGED):
        -- the gold changed, so every row's affordability changed with it, not just this
        -- one's. Ruling 1 -- this refusal does NOT fall through to a cheaper matching
        -- row below `c`: falling through would buy a row other than the one the window
        -- marked, breaking D3's whole promise.
        AuctionFlipper.Stage()
        return
    end

    -- PlaceAuctionBid(type, index, bid): `type` is the auction LIST ("list" is the
    -- browse tab), never an action name. A buyout is expressed by bidding the
    -- listing's full buyout price, which is what makes this the buyout side (D9).
    PlaceAuctionBid("list", index, c.buyoutTotal)
    AuctionFlipper.lastAction = { ok = true, itemId = c.itemId, quantity = c.quantity,
                                  totalPrice = c.buyoutTotal }
    retireListing(c)   -- bought: AHDB will not know until its next sweep

    -- ADR 0305 D5 -- drop the bought row BY IDENTITY (its actual position in
    -- `candidates`, `idx`), never by assuming position 1: under D2's walk the row a
    -- press buys need not be the top of the board. No timer, no re-verify, no restage
    -- (0291 D14's freeze, restored in full now that Verify() is gone).
    table.remove(AuctionFlipper.candidates, idx)
    addMessage(string.format("AuctionFlipper: bought %dx %s for %s.",
        c.quantity, c.name, moneyString(c.buyoutTotal)))

    recomputeBuyable()
    refreshWindow()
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

-- The event frame doubles as the D4 hardware-event target, so a key bound to
-- AuctionFlipperExecuteButton and a click on the window's Buy button both land on the
-- same OnClick -> Execute path. Either is a real hardware event, which is all
-- PlaceAuctionBid requires.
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
button:RegisterEvent("AUCTION_HOUSE_CLOSED")
button:RegisterEvent("AUCTION_ITEM_LIST_UPDATE")
button:SetScript("OnEvent", function(self, event, ...)
    if event == "AUCTION_HOUSE_SHOW" then
        installAHendOfScanWrap()
        AuctionFlipper.Stage(true)
        AuctionFlipper.ShowWindow()
    elseif event == "AUCTION_HOUSE_CLOSED" then
        AuctionFlipper.HideWindow()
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
    AuctionFlipper.ShowWindow()
end
