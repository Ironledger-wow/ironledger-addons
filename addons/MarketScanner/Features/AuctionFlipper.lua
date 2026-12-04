-- AuctionFlipper -- the first feature module of the MarketScanner addon (ADR 0323 D1,
-- moved here from its own retired addon).
--
-- One job: turn the foundation's latest market scan into a shortlist of vendor-flip
-- buyouts (buy on the AH below the item's vendor sell price, sell to a vendor) and let
-- the operator buy the top one with a single keypress. The foundation stays a passive
-- recorder -- the spend path is confined to THIS module (ADR 0323 D2, amending ADR
-- 0291 D1's addon-level split to module granularity) -- this file reads only
-- `MarketScanner.*` (D5/D1.7), never the foundation's SavedVariables or AHDB's globals
-- directly, on either client.
--
-- Three-beat flow, each beat with a distinct job. ADR 0305 D1 deleted the old
-- Verify() beat outright (see the note above findBuyableIndex() for the incident that
-- forced that); ADR 0306 D1/D2 then added the row-click beat, which is the ONLY thing
-- in this file that may ever issue a query:
--   Stage()      -- pure over the foundation's latest scan (`MarketScanner.GetItemIds`/
--                   `GetItemLink`/`GetVendorPrice`/`GetListings`). Issues NO query. Builds
--                   AuctionFlipper.candidates (qualifying, sorted by descending
--                   listingMargin) and AuctionFlipper.rejected (staging-time
--                   exclusions, with a reason), then computes buyableIndex/ready from
--                   the live "list" results already held (ADR 0305 D2/D3). Entry
--                   points: the /flip slash command and AUCTION_HOUSE_SHOW.
--   OnRowClick() -- the operator picks a row (ADR 0306 D1). If that row is ALREADY in
--                   the live browse it is armed with no query at all; only a row the
--                   client is not currently showing costs one exact-match query, and
--                   even that is refused outright while AHDB has a scan in flight.
--                   Never buys, never schedules a timer. This beat exists because
--                   PlaceAuctionBid can only buy a listing present in the client's
--                   CURRENT browse results, and those are discarded whenever the
--                   auction house closes -- see ADR 0306's Context.
--   Execute()    -- the ONLY caller of PlaceAuctionBid, reachable from the button's
--                   OnClick (a real mouse click -- PlaceAuctionBid is
--                   hardware-event gated and cannot be called any other way). Fully
--                   synchronous. With a row selected it buys THAT row or refuses,
--                   never substituting another (ADR 0306 Ruling 3); with nothing
--                   selected it walks candidates in board order and buys the first
--                   with a live match (ADR 0305 D2). Re-reads the CURRENT "list"
--                   results the client already holds rather than querying from inside
--                   the press. Buys at most once. No restage, no timer.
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

-- ADR 0323 R6: the summary line's own wording once a requested scan has run past
-- the foundation's 60s timeout with no answer.
local NO_ANSWER_SUMMARY = "The auction house did not answer. It refuses scans sent "
    .. "too soon after the last one; try again in a few minutes."

local MESSAGE_CAP = 50

-- ADR 0306 D6 -- the window's own state-line copy. FOUR distinct strings across FIVE
-- conditions on purpose: selected+ready and no-selection+buyable share the same text
-- ("Ready to buy the marked row."), since both mean exactly the same thing to the
-- operator -- a press right now buys the marked row. Kept as named constants (not
-- inlined at each call site) so the collapse is visible in one place rather than
-- something a reader has to notice by comparing two string literals far apart.
local STATE_LINE_READY = "Ready to buy the marked row."
local STATE_LINE_SEARCHING = "Searching for the marked row."
local STATE_LINE_NO_MATCH = "Nothing here matches the browse. Click a row to search for it."
local STATE_LINE_REFUSED = "Cannot search while a scan is running. Click again when it finishes."
-- ADR 0318 D5 (amending 0306 Ruling 5) -- exhaustion is now sayable rather than
-- masquerading as a search still in flight forever. A full sentence, not a variant of
-- STATE_LINE_SEARCHING: "not in the auction house" is a different claim than "still
-- searching".
local STATE_LINE_EXHAUSTED = "That listing is not in the auction house. Click to search again."
-- ADR 0323 D7 -- on the modern client the legacy search/buy calls are simply absent
-- (the browse-list buy is 0322's arm, not this file's), so neither "click a row" nor
-- "ready to buy" is a true statement there. Replaces STATE_LINE_READY/NO_MATCH (the
-- only two that invite a click or a buy) whenever the capability guard below finds
-- those calls missing; Era is unaffected.
local STATE_LINE_UNAVAILABLE = "Buying from this list is not available on this client."

-- The state line's own colour vocabulary -- deliberately NOT the scan-age indicator's
-- SCAN_AGE_COLOR_* strings above (those are inline "|cff..." escapes for a single
-- concatenated FontString), because the state line's colour is read back by
-- SetTextColor/GetTextColor as three separate numbers, never baked into the string
-- itself. Gold matches the existing buyable-row highlight below; grey and red are
-- unique to this line (no row marker is ever red -- a refusal never re-colours a row,
-- ADR 0306 Ruling 1).
local STATE_LINE_COLOR_GOLD = { 1, 0.82, 0 }
local STATE_LINE_COLOR_GREY = { 0.5, 0.5, 0.5 }
local STATE_LINE_COLOR_RED = { 1, 0.1, 0.1 }

-- ADR 0291 D15 -- the game's own colour vocabulary the scan-age indicator borrows,
-- rather than inventing a private one: fresh is the same green this window already
-- uses for a positive margin, aging is the gold already on the top row, stale is red,
-- and grey (the client's poor-quality colour) covers every case where no age judgment
-- can be asserted at all.
local SCAN_AGE_COLOR_FRESH = "|cff40ff40"
local SCAN_AGE_COLOR_AGING = "|cffffd100"
local SCAN_AGE_COLOR_STALE = "|cffff2020"
local SCAN_AGE_COLOR_GREY = "|cff9d9d9d"

-- ADR 0323 R13 -- the selected row's translucent background tint, modern arm only.
-- Reuses this file's OWN existing colour vocabulary wherever one already exists,
-- rather than inventing a fresh one next to it: gold/red are byte-identical to
-- STATE_LINE_COLOR_GOLD/STATE_LINE_COLOR_RED above. Green is the plain-fraction
-- equivalent of SCAN_AGE_COLOR_FRESH's hex (0x40/255 ~= 0.251); blue has no
-- existing constant to reuse (every one of this file's own colours is gold/grey/
-- red/green), so it is a plain, legible sky blue distinct from all three. One
-- alpha for every state, comfortably under "low enough that the text stays
-- readable".
local TINT_COLOR_BLUE = { 0.2, 0.6, 1.0 }
local TINT_COLOR_GOLD = STATE_LINE_COLOR_GOLD
local TINT_COLOR_GREEN = { 0.25, 1.0, 0.25 }
local TINT_COLOR_RED = STATE_LINE_COLOR_RED
local TINT_ALPHA = 0.3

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
    -- ADR 0306 D1 -- the 1-based position in `candidates` a row CLICK armed, or `nil`
    -- when nothing is selected. Assigned ONLY by OnRowClick() and cleared by
    -- clearSelection() (defined near recomputeBuyable() below) -- never poked at from
    -- anywhere else, so "what is selected" has exactly one writer, same discipline as
    -- buyableIndex above.
    selectedIndex = nil,
    -- ADR 0306 Ruling 1 -- a REPORT flag, not board state: it exists only so
    -- SelectionState()/the window can say "the last click was refused", and it never
    -- gates anything itself. Cleared by the next click that proceeds, by every
    -- Stage(), by a completed purchase, and by AUCTION_HOUSE_CLOSED -- see
    -- clearSelection() below, which is the ONLY place both this and selectedIndex are
    -- reset together.
    searchRefused = false,
    -- ADR 0318 D1/D8/D9 -- the 0-based page LAST REQUESTED for the current selection.
    -- `nil` whenever nothing is selected. Reset by clearSelection() (extended below)
    -- alongside selectedIndex/searchRefused -- a page cursor outliving the selection
    -- it pages for would be the same stale pointer 0306 Ruling 2 already refuses to
    -- let selectedIndex become.
    searchPage = nil,
    -- ADR 0318 D9 -- `totalAuctions` as reported by an answer that has landed FOR
    -- THIS SELECTION. `nil` until then: between the click that issues a query and
    -- that query's own answer, the live `total` still belongs to whatever the browse
    -- held before, so painting a count from it would name a page count that belongs
    -- to a different item -- a number the window cannot stand behind is not worth
    -- showing.
    searchTotal = nil,
    -- ADR 0318 D5 (amending 0306 Ruling 5) -- a STATEFUL terminal flag: every page of
    -- the current selection has been walked with no match. "I have walked every
    -- page" is history the live browse cannot re-derive on its own, so unlike
    -- ready/searching this is never recomputed from scratch -- only set by the
    -- last-page check when an answer lands (onAuctionItemListUpdate below), and
    -- cleared by every selection reset (clearSelection()).
    searchExhausted = false,
    lastAction = nil,
    messages = {},
}

-- ADR 0322 -- the modern (C_AuctionHouse) search/buy arm's own private bookkeeping.
-- Kept as a SEPARATE module-local table, never folded into AuctionFlipper's own
-- fields above: every one of those (selectedIndex, searchPage, searchTotal, …)
-- belongs to the legacy click/page/search machinery this arm never touches, and no
-- spec reaches into this table directly (it reads candidates/lastAction/the state
-- line instead), so there is nothing to keep byte-compatible here.
--   itemId          -- the row CLICKED (armed or still searching for), or nil
--   searchInFlight  -- true from the click's own SendSearchQuery until the first
--                      matching answer (R1/R4)
--   notReady        -- the LAST click was refused (throttle not ready, or a search
--                      already in flight) -- a report flag, same discipline as the
--                      legacy arm's own searchRefused
--   kind            -- "commodity" | "item" | nil, set by whichever answer landed
--   tiers           -- commodity: the answer's own price tiers (cheapest first),
--                      re-walked LIVE at every state-line render and at every press
--                      (D4a: money can move between the answer and a press)
--   itemKey         -- the MakeItemKey(itemId, itemLevel, itemSuffix) table (ADR 0607 D6) the in-flight search was sent
--                      with, reused to read the item arm's own results back
--   itemArmed       -- item: {auctionID, buyoutAmount, quantity} of the best live
--                      buyable result, or nil ("no profitable listing is up now")
--   itemReason      -- ADR 0322 R6 -- which rail refused EVERY live result when
--                      itemArmed is nil ("no buyout" | "below margin" | "unaffordable"),
--                      ranked the same way REASON_RANK already ranks
--                      the legacy per-listing rejection -- the reason closest to a
--                      buy wins). Only "unaffordable" gets its own
--                      named `lastAction.reason` at Execute() -- "no buyout"/"below
--                      margin" keep the existing generic "nothing armed" there, so
--                      the pre-existing margin-failure spec (which already pins
--                      "nothing armed") stays true.
--   quoteState      -- "none" | "awaiting" | "quoted" | "confirmed" (D4b's two-press
--                      state machine)
--   quoteItemId/quoteQty/quoteUnitPrice -- frozen at the Start() that opened the
--                      quote, so a later click/money change can never retarget it
--   quoteTotal      -- COMMODITY_PRICE_UPDATED's own total, once quoted
--   priceChangedNotice -- ADR 0323 R9.2 -- a REPORT flag, same discipline as
--                      notReady: the LAST press refused because the live vendor
--                      price (never the catalog's) was absent or no longer cleared
--                      margin. Read by the state line with top priority, cleared by
--                      the next click (onRowClickModern) or restage (Stage()).
--   searchSeq       -- ADR 0477 -- a counter bumped by every search start, right-click
--                      and AUCTION_HOUSE_CLOSED; the 10 second no-answer timer captures
--                      the value it was armed under and drops the search only if it
--                      still matches, so a later click's search is never dropped by an
--                      earlier click's timer.
--   searchTimedOut  -- ADR 0477 -- a REPORT flag of the notReady kind: the in-flight
--                      search got no answer in 10 seconds and was dropped. Read by the
--                      state line, cleared by the next click, a restage, a right-click
--                      or AUCTION_HOUSE_CLOSED.
--   rowKey / row    -- ADR 0607 D6 -- the current row's key ("<id>:<level>:<suffix>") and
--                      its descriptor {itemId, itemLevel, itemSuffix, rowKey, link}.
--                      `itemId` alone still names the commodity a purchase starts from.
--   queued          -- ADR 0322 R8 / 0607 D6 -- a click's row descriptor while the throttle was not
--                      ready, waiting to be searched on the next
--                      AUCTION_HOUSE_THROTTLED_SYSTEM_READY. Only the LATEST click
--                      survives: a further click (on any row) overwrites this
--                      outright, never queues a second one. Distinct from
--                      `notReady` (a report for the "search already in flight"
--                      refusal, which stays immediate and unqueued).
local modern = {
    itemId = nil, searchInFlight = false, notReady = false,
    searchSeq = 0, searchTimedOut = false,
    kind = nil, tiers = nil, itemKey = nil, itemArmed = nil, itemReason = nil,
    quoteState = "none", quoteItemId = nil, quoteQty = nil,
    quoteUnitPrice = nil, quoteTotal = nil, priceChangedNotice = false,
    queued = nil,
    rowKey = nil, row = nil, quoteRowKey = nil, selectedKey = nil,
    quoteScanTs = nil,  -- ADR 0456 R4 -- the staged scan a quote was started under
    -- ADR 0456 D1 -- a REPORT flag of the priceChangedNotice kind: {name, qty, total}
    -- of the quote that landed no longer profitable and whose row was removed.
    removedNotice = nil,
    -- ADR 0456 R3 -- item buyouts sent with PlaceBid and not yet confirmed, in call
    -- order: { auctionID, itemId, scanTs }.
    pending = {},
}

-- ADR 0322 R10 item 4 -- a row's KNOWN kind, keyed by item id: `true` (commodity),
-- `false` (item), or an absent entry ("not yet loaded", the real
-- `GetItemKeyInfo`'s own nil case). Resolved for every board row after each restage
-- (Stage()'s own tail, below) from `C_AuctionHouse.GetItemKeyInfo`, and filled in for
-- an absent entry when `ITEM_KEY_ITEM_INFO_RECEIVED(itemID)` reports that item's info
-- has arrived (onItemKeyItemInfoReceived, near the other modern-arm event handlers).
-- A row whose kind is still unknown at click time takes the item path's first step
-- (a search), whose own answer names the kind, exactly as R1 already provided.
local itemKind = {}

-- Forward-declared: onRowClickModern (immediately below, R10) performs a further
-- click's buy/quote step through this SAME function Execute() calls, rather than a
-- second copy of its judgment -- but executeModern's own definition sits later in
-- the file, next to the other action helpers it belongs with. Same reasoning as
-- findLiveIndex's own forward declaration above.
local executeModern

local function addMessage(msg)
    local m = AuctionFlipper.messages
    m[#m + 1] = msg
    while #m > MESSAGE_CAP do table.remove(m, 1) end
    if print then print(msg) end
end

-- ── the modern arm's PURE sizing helpers (ADR 0322 D4a) ──────────────────────────
-- Read live client state but assert nothing and issue no query -- shared by the
-- state line (a render-time preview) and Execute() (a press-time, possibly
-- different, final count): D4a requires the PRESS to recompute from money as
-- they stand AT THE PRESS, not whatever was true when the answer landed.

-- The state line a zero-quantity commodity plan names, one per limiting cap.
local LIMIT_LINES = {
    ["no profit"] = "No profitable units are listed now.",
    ["money"] = "Not enough money for one unit.",
}

-- D4a's whole quantity rule, LIVE over the answer's own stored tiers (cheapest
-- first, measured): the profitable run (unitPrice < vendor, stopping at the first
-- tier that is not), the largest count money affords filling cheapest-tier-first
-- across every staged tier -- `q` is the smaller of the two (ADR 0476: no bag
-- cap). Returns `q, marginalUnitPrice, reason` -- `reason` is set ONLY when
-- `q == 0`, naming whichever bound it (no profitable units at all beats an
-- affordability limit that would otherwise never be reached).
local function computeCommodityPlan(itemId, tiers)
    tiers = tiers or {}
    local vendorPrice = MarketScanner.GetVendorPrice(itemId)

    local profitableUnits = 0
    for i = 1, #tiers do
        local t = tiers[i]
        if vendorPrice and t.unitPrice and t.unitPrice < vendorPrice then
            profitableUnits = profitableUnits + (t.quantity or 0)
        else
            break
        end
    end

    local money = GetMoney and GetMoney() or 0
    local moneyCap, spent = 0, 0
    for i = 1, #tiers do
        local t = tiers[i]
        local price = t.unitPrice or 0
        local qty = t.quantity or 0
        if price <= 0 then
            moneyCap = moneyCap + qty
        else
            local affordable = math.floor((money - spent) / price)
            if affordable <= 0 then break end
            local take = math.min(affordable, qty)
            moneyCap = moneyCap + take
            spent = spent + take * price
            if take < qty then break end
        end
    end

    local q = math.min(profitableUnits, moneyCap)
    if q < 0 then q = 0 end

    if q == 0 then
        local reason
        if profitableUnits == 0 then
            reason = "no profit"
        else
            reason = "money"
        end
        return 0, nil, reason
    end

    -- The marginal unit price: the tier whose own units cover the point `q` lands
    -- on (the tier a press would need to ask the server to fill the LAST unit from).
    local marginal, remaining = nil, q
    for i = 1, #tiers do
        local t = tiers[i]
        local qty = t.quantity or 0
        if remaining <= qty then
            marginal = t.unitPrice
            break
        end
        remaining = remaining - qty
    end

    return q, marginal, nil
end

-- computeModernStateLine() (ADR 0322 -- the modern arm's own state line, replacing
-- STATE_LINE_UNAVAILABLE wholesale: buying exists on this arm, so every line below
-- names a REAL thing a click or a press would do). Priority: a just-refused click's
-- not-ready report wins first (same "report flag, not board state" discipline as the
-- legacy arm's searchRefused); then the two-press quote states (quoted's own line
-- already says whether it is still profitable); then "still searching"; then
-- whichever kind the last answer named -- ADR 0323 R8: a no-profit click's own
-- outcome line is read from `modern.kind`/`tiers`/`itemArmed`/`itemReason`, which a
-- removal (`removeModernRow`) deliberately leaves untouched, so the line still
-- names why for that click even once its row is gone and the board reads empty;
-- then an empty board shows nothing; then, with nothing ever clicked, an invitation
-- to click a row. A restage (`AuctionFlipper.Stage`) clears the pending kind, so a
-- stale click outcome never survives a fresh scan.
local function computeModernStateLine()
    local rows = AuctionFlipper.candidates or {}
    -- ADR 0322 R8 -- a queued click (the throttle was not ready) wins over every
    -- state below except nothing: the search has not been sent yet, so there is
    -- nothing else to report about it.
    if modern.queued ~= nil then
        return "Waiting for the auction house to be ready."
    end
    if modern.notReady then
        return "The auction house is not ready. Click the row again."
    end
    -- ADR 0477 -- the in-flight search got no answer and was dropped; same
    -- "report flag, not board state" discipline as notReady.
    if modern.searchTimedOut then
        return "No answer from the auction house. Click the row again."
    end
    -- ADR 0323 R9.2 -- the last press refused because the vendor price (read live,
    -- never the catalog's) moved out from under it; wins over every state below,
    -- same "report flag, not board state" discipline as notReady above.
    if modern.priceChangedNotice then
        return "The vendor price for this item changed. Click the row again."
    end
    -- ADR 0456 D1 -- an unprofitable quote was cancelled and its row removed.
    if modern.removedNotice then
        local n = modern.removedNotice
        return n.name .. ": quote " .. n.qty .. " for " .. moneyString(n.total)
            .. ", no longer profitable. Removed."
    end
    -- ADR 0456 R1 -- a quote is held only when it landed profitable (D1), so the
    -- quoted state has one form.
    if modern.quoteState == "quoted" then
        return "Quote: " .. modern.quoteQty .. " for " .. moneyString(modern.quoteTotal)
            .. ". Press again to buy."
    end
    if modern.quoteState == "awaiting" or modern.quoteState == "confirmed" then
        return "Waiting for the quote."
    end
    if modern.searchInFlight then
        return "Searching the auction house."
    end
    if modern.kind == "commodity" then
        local q, unitPrice, reason = computeCommodityPlan(modern.itemId, modern.tiers)
        if q and q > 0 then
            return "Press to get a quote for " .. q .. " at up to " .. moneyString(unitPrice)
                .. " each."
        end
        return LIMIT_LINES[reason] or "No profitable units are listed now."
    end
    if modern.kind == "item" then
        if modern.itemArmed then
            return "Press to buy for " .. moneyString(modern.itemArmed.buyoutAmount) .. "."
        end
        return "No profitable listing is up now."
    end
    if #rows == 0 then return "" end
    return "Click a row to search the auction house for it."
end

-- computeModernBuyButton() (ADR 0322 R5) -- the Buy button says what a press will
-- do, and is enabled exactly when it can. Same priority/branches as
-- computeModernStateLine() above (the single source of truth for which of these
-- states the window is in), but answering `enabled, label` for the button rather
-- than a sentence for the state line -- the two are deliberately NOT derived from
-- each other.
--   disabled "Buy"       -- an empty board, a just-refused click, a quote awaited/
--                           already confirmed, a search in flight, or nothing armed
--                           (no kind yet, or an answer that armed nothing)
--   "Get quote" (enabled) -- a commodity sized to a positive quantity, no quote yet
--   "Buy" (enabled)       -- a held quote (always profitable, ADR 0456 R1), or an
--                           armed item
local function computeModernBuyButton()
    local rows = AuctionFlipper.candidates or {}
    if #rows == 0 then return false, "Buy" end
    if modern.queued ~= nil then return false, "Buy" end
    if modern.notReady then return false, "Buy" end
    -- ADR 0456 R2 -- after D1 removes a row nothing is armed until the next click.
    if modern.removedNotice then return false, "Buy" end
    -- ADR 0456 R1 -- a held quote is always a profitable one (the "Cancel quote"
    -- state of 0322 R5 is retired).
    if modern.quoteState == "quoted" then
        return true, "Buy"
    end
    if modern.quoteState == "awaiting" or modern.quoteState == "confirmed" then
        return false, "Buy"
    end
    if modern.searchInFlight then
        return false, "Buy"
    end
    if modern.kind == "commodity" then
        local q = computeCommodityPlan(modern.itemId, modern.tiers)
        if q and q > 0 then
            return true, "Get quote"
        end
        return false, "Buy"
    end
    if modern.kind == "item" then
        if modern.itemArmed then
            return true, "Buy"
        end
        return false, "Buy"
    end
    return false, "Buy"
end

-- computeRowTintColor() (ADR 0323 R13) -- the ONE function the selected row's tint
-- colour is derived from, modern arm only. Named by `itemId` (never a board index,
-- which a restage/retirement can shift) so refreshWindow() below can ask "what
-- colour, if any, does THIS row's item currently carry" for every row in one pass
-- without a second copy of this judgment anywhere else. Priority mirrors
-- computeModernStateLine()/computeModernBuyButton() above (the same state
-- machine, read for a colour rather than a sentence/button): a queued click
-- (still waiting on the throttle) is blue even before `modern.itemId` itself
-- moves onto it; every other branch is read off `modern.itemId == itemId`, so a
-- row that is not the one this arm is currently tracking is never tinted at all --
-- "no other row is tinted" falls out of that equality check, not a second guard.
-- Returns `nil` for "no tint" (nothing tracked yet, a restage that cleared the
-- pending kind, or a resolved-but-removed state no row survives to show).
local function computeRowTintColor(rowKey)
    if rowKey == nil then return nil end
    -- ADR 0322 R8 -- a click queued behind the throttle is blue ("loads") even
    -- though `modern.itemId` itself has not moved onto it yet.
    if modern.queued ~= nil and modern.queued.rowKey == rowKey then return TINT_COLOR_BLUE end
    if modern.rowKey ~= rowKey then return nil end

    if modern.quoteState == "quoted" then
        -- ADR 0456 R1 -- a held quote is always profitable.
        return TINT_COLOR_GREEN
    end
    if modern.quoteState == "awaiting" or modern.quoteState == "confirmed" then
        return TINT_COLOR_GOLD
    end
    if modern.searchInFlight then
        return TINT_COLOR_BLUE
    end
    if modern.kind == "item" then
        if modern.itemArmed then return TINT_COLOR_GREEN end
        -- ADR 0322 R6/R5 -- the only item-branch reasons that leave a row ON THE
        -- BOARD at all (every other reason retires it outright, ADR 0323 R8's
        -- removeModernRow -- a retired row is never rendered, so it needs no
        -- colour here): unaffordable from a live search answer, or a
        -- vendor-price-changed refusal from the press itself.
        if modern.itemReason == "unaffordable"
                or modern.itemReason == "vendor price changed" then
            return TINT_COLOR_RED
        end
        return nil
    end
    -- `kind == "commodity"` with no quote yet is unreachable here in practice (a
    -- known commodity's first click goes straight to `executeModern()`, landing
    -- on `quoteState`), and `kind == nil` (a restage, or nothing ever clicked) has
    -- nothing to show.
    return nil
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
-- ADR 0453 -- the Buy/Scan/state-line strip sits between the summary line and the
-- grid (y -74 to -98), so the header row takes -106 (8px under the strip) and the
-- first row -126 (the header's own 20px band below it). Rows then pitch 22px.
local ROW_START_Y = -126
local HEADER_Y = -106
local ROW_PITCH = 22
local ROW_HEIGHT = 20
-- ADR 0453 -- the strip's own geometry: top edge, button height, and the gap kept
-- between the state line and each button.
local STRIP_Y = -74
local BUTTON_HEIGHT = 24
local STRIP_GAP = 8
local WINDOW_BOTTOM_MARGIN = 16

-- ADR 0323 R13 -- the fixed column grid, modern arm only: ONE right edge per
-- column, shared by its header and every row, rather than each row/header anchor
-- computing its own offset by hand (which is exactly how the first header row
-- overlapped "Count" and "Price each" -- the incident that forced this ADR).
-- Window width grows from 360 to 400; the left margin (16) stays even with a
-- matching 16px right margin, so the row frame itself grows to 368
-- (400 - 16 - 16) and lands its own right edge exactly on PROFIT_EDGE below.
-- ADR 0452 R3 adds a fifth 64px column, Total profit, right of Profit each: the window
-- widens a further 72px (400 -> 472), the row frame grows to 440 (472 - 16 - 16) and
-- lands its own right edge on TOTAL_EDGE instead; the other three edges are unchanged.
local WINDOW_WIDTH_MODERN = 472
local WINDOW_WIDTH_ERA = 360
local GRID_LEFT_MARGIN = 16
local ITEM_COLUMN_WIDTH = 190
local COUNT_EDGE = 250
local PRICE_EDGE = 320
local PROFIT_EDGE = 384
local TOTAL_EDGE = 456

-- ADR 0472 R5 -- the "Can't afford" section's own geometry, modern arm only. It sits under
-- the flips list's fourteenth row slot whatever the list holds: heading, then a header
-- row, then rows at the flips list's own pitch. Gold short is taken from the Item
-- column's right end (right-aligned on UNAFF_GOLD_SHORT_EDGE), so item names here end
-- where it begins. The window's base height is the flips list alone; with the section
-- shown it is always RECOMPUTED from that base, never grown by `+=`.
local WINDOW_BASE_HEIGHT = -ROW_START_Y + (WINDOW_ROWS - 1) * ROW_PITCH
    + ROW_HEIGHT + WINDOW_BOTTOM_MARGIN
local UNAFF_GAP = 8
local UNAFF_HEADING_HEIGHT = 14
local UNAFF_HEADING_Y = ROW_START_Y - (WINDOW_ROWS - 1) * ROW_PITCH - ROW_HEIGHT - UNAFF_GAP
local UNAFF_HEADER_Y = UNAFF_HEADING_Y - UNAFF_HEADING_HEIGHT - UNAFF_GAP
local UNAFF_ROW_START_Y = UNAFF_HEADER_Y - 20
local UNAFF_GOLD_SHORT_WIDTH = 56
local UNAFF_GOLD_SHORT_EDGE = GRID_LEFT_MARGIN + ITEM_COLUMN_WIDTH
local UNAFF_NAME_WIDTH = UNAFF_GOLD_SHORT_EDGE - UNAFF_GOLD_SHORT_WIDTH - GRID_LEFT_MARGIN
local UNAFF_RED = { 1, 0.1, 0.1 }

local window, rowName, rowInfo, rowCount, rowPrice, rowProfit, rowTotal, rowTint, rowButton, emptyText =
    nil, {}, {}, {}, {}, {}, {}, {}, {}, nil
-- ADR 0472 -- the "Can't afford" section's row frames, one per flips-list slot.
local unaffRows = {}

-- ADR 0291 D15 -- the one-second repaint ticker for the scan-age indicator, started
-- (idempotently) by ShowWindow() and cancelled by HideWindow().
local scanAgeTicker = nil

-- ADR 0323 R6 -- the on-screen Scan button's own request/timeout rendering state.
-- `pendingScanStartedAt` mirrors the foundation's own `requestStartedAt` (D5's
-- `MarketScanner.GetRequestState()`) for exactly as long as THIS file still
-- believes a request is outstanding -- it is what lets RepaintScanAge tell "the
-- request landed" (a fresh scan's `ts` is at or after it) apart from "the request
-- was abandoned" (timed out, or the auction house closed) once the foundation's own
-- `outstanding` flag drops. `scanRequestTimedOut` is sticky once set -- it stays
-- true, rendering "No answer", until the NEXT request (which clears it) -- never
-- re-derived from the age alone, since nothing else distinguishes "never asked" from
-- "asked and refused".
local pendingScanStartedAt, scanRequestTimedOut = nil, false
-- ADR 0388 D4: whether the request this file is waiting on was the schedule's own
-- (read off GetRequestState().automatic while it is outstanding). An abandoned
-- AUTOMATIC attempt is never a "No answer": that red state is for a press.
local pendingScanAutomatic = false
-- ADR 0388 R5: the summary's counts text (set when a scan lands), kept apart from the
-- rendered line so the per-second repaint never destroys it.
local scanSummaryBase = ""

-- Forward-declared: RepaintScanAge (immediately below) needs setScanSummaryText to
-- write the "No answer" summary wording, but setScanSummaryText's own definition
-- sits later in the file, next to the other summary-line helpers it belongs with
-- (formatThousands/pluralize/formatScanSummary) -- same reasoning as findLiveIndex's
-- own forward declaration below.
local setScanSummaryText

-- ADR 0388 R5: "Next scan in 4m 12s." At or under 60 seconds seconds only, above that
-- minutes and seconds, seconds always shown.
local function formatNextScanSentence(remaining)
    if remaining < 0 then remaining = 0 end
    if remaining <= 60 then
        return "Next scan in " .. remaining .. "s."
    end
    return "Next scan in " .. math.floor(remaining / 60) .. "m " .. (remaining % 60) .. "s."
end

-- ADR 0388 R5: draws the summary line: the pressed refusal wording exactly as pinned
-- (no countdown) while that state shows; otherwise the base counts text plus, when the
-- auction house is open and nothing is outstanding and a next attempt is due, the
-- countdown sentence.
local function renderScanSummary()
    if not window or not window.scanSummaryText then return end
    if scanRequestTimedOut then
        window.scanSummaryText:SetText(NO_ANSWER_SUMMARY)
        return
    end
    local text = scanSummaryBase
    local sched = MarketScanner.GetScheduleState and MarketScanner.GetScheduleState()
    if sched and sched.open and not sched.outstanding and sched.nextDue ~= nil then
        local sentence = formatNextScanSentence(sched.nextDue - GetServerTime())
        text = (text ~= "") and (text .. " " .. sentence) or sentence
    end
    window.scanSummaryText:SetText(text)
end

-- Forward-declared: refreshWindow() (immediately below) needs findLiveIndex() to
-- gate the Buy button on a SELECTED row's live state (ADR 0306 D4), but
-- findLiveIndex()'s own definition sits later in the file, next to the other live-
-- browse helpers it belongs with (findBuyableIndex/recomputeBuyable). A forward
-- declaration keeps that grouping intact instead of hoisting the whole helper up
-- here out of its natural home.
local findLiveIndex

local function buildWindow()
    if window then return window end

    window = CreateFrame("Frame", "AuctionFlipperWindow", UIParent,
                         "BasicFrameTemplateWithInset")
    -- ADR 0453 -- the height follows the grid: the last row's bottom plus a 16px
    -- margin (448), so nothing below the rows needs room for the old bottom strip.
    -- The width is the modern arm's fixed column grid (ADR 0323 R13); Era stays 360.
    local windowWidth = C_AuctionHouse and WINDOW_WIDTH_MODERN or WINDOW_WIDTH_ERA
    window:SetSize(windowWidth, WINDOW_BASE_HEIGHT)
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
    if C_AuctionHouse then
        -- ADR 0472 D3 -- centred in the flips list's area (the base height), not the
        -- window, which grows downward when the "Can't afford" section is shown.
        emptyText:SetPoint("CENTER", window, "TOP", 0, -WINDOW_BASE_HEIGHT / 2)
    else
        emptyText:SetPoint("CENTER", window, "CENTER", 0, 0)
    end
    emptyText:SetText(NO_FLIP_MESSAGE)
    -- ADR 0306 D6 amendment -- an ADDITIONAL field reference onto this SAME
    -- FontString, exactly like window.scanAgeText/window.stateText: the private
    -- `emptyText` upvalue stays the addon's own handle, this is only what makes the
    -- empty-board message reachable from outside the file at all (it was pinned by no
    -- test anywhere before this ADR).
    window.emptyText = emptyText

    -- ADR 0306 D6 -- the state-line FontString, small face since it is a status line,
    -- not the window's primary content. ADR 0453 anchors it between the Buy and Scan
    -- buttons once those exist (below).
    window.stateText = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
    window.stateText:SetJustifyH("CENTER")

    for i = 1, WINDOW_ROWS do
        -- ADR 0306 D1 -- a real clickable widget, never a FontString (which cannot
        -- take a click at all): 0305 left rows as plain text because nothing but a
        -- press ever acted on the board, but 0306 makes a CLICK search, so every row
        -- slot needs its own hardware-event target. `.boardIndex` is reassigned every
        -- refreshWindow() below (nil for a currently-empty slot) and read fresh off
        -- `self` in OnClick, exactly the same single-source-of-truth discipline
        -- buyableIndex/ready already follow above. A PLAIN button with no template
        -- (same reasoning as AuctionFlipperExecuteButton near the bottom of this
        -- file): this is a click TARGET, not a styled control, and an ordinary
        -- OnClick already satisfies PlaceAuctionBid's hardware-event gate two beats
        -- later in Execute().
        local row = CreateFrame("Button", "AuctionFlipperRow" .. i, window)
        row:SetPoint("TOPLEFT", window, "TOPLEFT", GRID_LEFT_MARGIN, ROW_START_Y - (i - 1) * ROW_PITCH)
        -- ADR 0323 R13 -- grown from 328 to 368 on the modern arm (400 - 16 - 16),
        -- ADR 0452 R3 to 440 (472 - 16 - 16), so the row frame's own right edge lands
        -- exactly on TOTAL_EDGE below and the margins either side of the whole grid
        -- stay even. Era's 328 (360 - 32)
        -- is unchanged.
        local rowWidth = C_AuctionHouse and (WINDOW_WIDTH_MODERN - 2 * GRID_LEFT_MARGIN)
            or (WINDOW_WIDTH_ERA - 2 * GRID_LEFT_MARGIN)
        row:SetSize(rowWidth, 20)
        -- "AnyUp" already covers BOTH mouse buttons (ADR 0318 D2 -- right-click
        -- clears a selection, so every row must hear it too, not just the left
        -- click 0306 registered for).
        row:RegisterForClicks("AnyUp")
        -- `button` passed straight through (ADR 0318 D2): OnRowClick() itself
        -- branches on it, never this callback.
        row:SetScript("OnClick", function(self, button) AuctionFlipper.OnRowClick(self.boardIndex, button) end)
        rowButton[i] = row

        -- ADR 0323 R13 -- the selection tint, modern arm only: one solid-colour
        -- BACKGROUND-layer texture per row, sized to the row itself (so its text
        -- stays readable on top), hidden until refreshWindow() below finds a
        -- colour for it via computeRowTintColor(). Created before the row's text
        -- (also ARTWORK-layer) so it never draws over it.
        if C_AuctionHouse then
            local tint = row:CreateTexture(nil, "BACKGROUND")
            tint:SetPoint("TOPLEFT", row, "TOPLEFT", 0, 0)
            tint:SetPoint("BOTTOMRIGHT", row, "BOTTOMRIGHT", 0, 0)
            tint:Hide()
            rowTint[i] = tint
            row.tintTexture = tint
        end

        -- The row's own text is parented to the CLICKABLE frame now (rather than the
        -- window directly), so the click region and the text it labels are literally
        -- the same object -- the text still renders in the exact same place, since the
        -- row itself sits at the position the text used to be anchored to directly.
        -- ADR 0323 R13 -- "every row uses one font, the small row font" on the
        -- modern arm, dropping R12's larger first-row emphasis there; Era keeps
        -- its existing row-1-is-bigger face, untouched.
        local nameFace
        if C_AuctionHouse then
            nameFace = "GameFontHighlightSmall"
        else
            nameFace = (i == 1) and "GameFontNormal" or "GameFontHighlightSmall"
        end
        local name = row:CreateFontString(nil, "ARTWORK", nameFace)
        name:SetPoint("TOPLEFT", row, "TOPLEFT", 0, 0)
        name:SetJustifyH("LEFT")
        name:SetWidth(ITEM_COLUMN_WIDTH)
        rowName[i] = name
        -- ADR 0306 D6 -- an ADDITIONAL field reference onto this SAME FontString, same
        -- pattern as window.emptyText/window.stateText above: the private `rowName[i]`
        -- array stays the addon's own handle for the repaint loop below, this is only
        -- what makes a row's rendered text/colour reachable from outside the file.
        row.nameText = name
        -- ADR 0478 -- an item name stays on one line; the column's width clips it.
        name:SetWordWrap(false)

        if C_AuctionHouse then
            -- ADR 0323 R12/R13 -- the row's own Count/Price each/Profit each
            -- columns, modern arm only (Era keeps its existing per-listing board,
            -- name suffix and combined info field, untouched). Each is anchored
            -- TOPRIGHT off the ROW ITSELF (never a hand-computed TOPLEFT+width),
            -- so its absolute right edge always lands on the fixed grid constant
            -- above regardless of the row's own width: the row's own right edge is
            -- TOTAL_EDGE by construction (see rowWidth above), so each offset
            -- below is simply `columnEdge - TOTAL_EDGE`.
            local count = row:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
            count:SetPoint("TOPRIGHT", row, "TOPRIGHT", COUNT_EDGE - TOTAL_EDGE, 0)
            count:SetWidth(40)
            count:SetJustifyH("RIGHT")
            rowCount[i] = count
            row.countText = count

            -- ADR 0323 R13 -- "Price and profit are separate texts", retiring
            -- R12's own design pin that kept them combined in `row.infoText`.
            local price = row:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
            price:SetPoint("TOPRIGHT", row, "TOPRIGHT", PRICE_EDGE - TOTAL_EDGE, 0)
            price:SetWidth(56)
            price:SetJustifyH("RIGHT")
            rowPrice[i] = price
            row.priceText = price

            local profit = row:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
            profit:SetPoint("TOPRIGHT", row, "TOPRIGHT", PROFIT_EDGE - TOTAL_EDGE, 0)
            profit:SetWidth(56)
            profit:SetJustifyH("RIGHT")
            rowProfit[i] = profit
            row.profitText = profit

            -- ADR 0452 R1 -- the fifth column, Total profit, right-aligned on the
            -- row's own right edge (TOTAL_EDGE).
            local total = row:CreateFontString(nil, "ARTWORK", "GameFontHighlightSmall")
            total:SetPoint("TOPRIGHT", row, "TOPRIGHT", 0, 0)
            total:SetWidth(64)
            total:SetJustifyH("RIGHT")
            rowTotal[i] = total
            row.totalProfitText = total
        else
            -- Era, unchanged: the combined price+margin field.
            local info = row:CreateFontString(nil, "ARTWORK",
                                                 (i == 1) and "GameFontNormal" or "GameFontHighlightSmall")
            info:SetPoint("TOPRIGHT", row, "TOPRIGHT", 0, 0)
            info:SetJustifyH("RIGHT")
            rowInfo[i] = info
            -- ADR 0323 R7 -- an ADDITIONAL field reference onto this SAME FontString,
            -- the info-half counterpart to row.nameText above: makes a row's rendered
            -- price/margin text reachable from outside the file.
            row.infoText = info
        end
    end

    local buy = CreateFrame("Button", "AuctionFlipperBuyButton", window,
                            "UIPanelButtonTemplate")
    buy:SetSize(160, BUTTON_HEIGHT)
    -- ADR 0453 -- the strip: Buy at the grid's left margin, between the summary line
    -- and the header row.
    buy:SetPoint("TOPLEFT", window, "TOPLEFT", GRID_LEFT_MARGIN, STRIP_Y)
    -- ADR 0306 D7/Ruling 4 -- "Buy top listing" stopped being true at 0305 D2 (a press
    -- buys the best LIVE-matching row, not necessarily the top one) and is now doubly
    -- untrue: a press may instead act on a clicked selection. "Buy marked listing" is
    -- true under BOTH branches Execute() can take, since both mark a row -- the row a
    -- click armed, or (with nothing clicked) the row 0305 D2's walk marks gold.
    buy:SetText("Buy marked listing")
    buy:SetScript("OnClick", function() AuctionFlipper.Execute() end)
    window.buyButton = buy

    -- ADR 0323 R4 -- the modern arm's on-screen Scan button, calling the SAME
    -- `MarketScanner.RequestScan()` the (now-removed) binding used to reach. Absent
    -- entirely on Era: that client's own scan is AHDB's, not something this window's
    -- button can trigger. ADR 0453 puts it on the Buy button's strip row, its right
    -- edge on the grid's right margin.
    local scan
    if C_AuctionHouse then
        scan = CreateFrame("Button", "AuctionFlipperScanButton", window,
                           "UIPanelButtonTemplate")
        scan:SetSize(80, BUTTON_HEIGHT)
        scan:SetPoint("TOPRIGHT", window, "TOPRIGHT", -GRID_LEFT_MARGIN, STRIP_Y)
        scan:SetText("Scan")
        scan:SetScript("OnClick", function()
            MarketScanner.RequestScan()
            -- ADR 0323 R6 -- a press renders "Scanning, 0s" and disables this
            -- button IMMEDIATELY, not up to a second late waiting on the 1s
            -- ticker (same synchronous-first-paint reasoning as ShowWindow()'s
            -- own call below).
            AuctionFlipper.RepaintScanAge()
        end)
        window.scanButton = scan

        -- ADR 0323 R6/R7 -- the scan-progress summary line, modern arm only (Era's
        -- own scan is AHDB's -- this window drives no request there, so it has no
        -- progress to summarize). Left-aligned under the title bar (matching the
        -- rows' own 16px left margin) and WHOLLY below it, never under its border
        -- art (R7): the title bar's own text/close button sit above y=-24, and R6's
        -- original -22 landed only 2px past that boundary, too shallow to count as
        -- clear of it. -32 keeps the SAME established 8px of clearance below that
        -- y=-24 boundary this file already reasons from elsewhere. Wide enough to
        -- wrap within the window (440px since ADR 0452, matching a row's own width, ADR 0323 R13)
        -- rather than run under the rows that start at ROW_START_Y below -- the
        -- longest message this line ever prints (the 30s-timeout sentence) wraps
        -- to at most three lines at this face/width, comfortably inside the 42px
        -- gap between this anchor and ROW_START_Y.
        window.scanSummaryText =
            window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
        window.scanSummaryText:SetPoint("TOPLEFT", window, "TOPLEFT", GRID_LEFT_MARGIN, -32)
        window.scanSummaryText:SetWidth(WINDOW_WIDTH_MODERN - 2 * GRID_LEFT_MARGIN)
        window.scanSummaryText:SetJustifyH("LEFT")
        window.scanSummaryText:SetText("")

        -- ADR 0323 R12, re-anchored to R13's own fixed grid -- the labelled header
        -- row, modern arm only (Era keeps its existing headerless, per-listing
        -- board untouched). Sits at HEADER_Y, the slot ROW_START_Y just vacated:
        -- below the scan summary line (-32) and above the first row (ROW_START_Y)
        -- -- see the module-level comment on HEADER_Y/ROW_START_Y above. Each
        -- column is anchored TOPRIGHT off the WINDOW ITSELF at `edge - windowWidth`
        -- (the "TOPRIGHT at the stated x" method), so every header shares the EXACT
        -- same right edge its own column's rows share (COUNT_EDGE/PRICE_EDGE/
        -- PROFIT_EDGE), independent of each other -- never one header anchored off
        -- another's position, which is what let the original header row overlap
        -- "Count" and "Price each" in the first place. Small gold label font, the
        -- window's existing face for a secondary label line.
        window.headerItem = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
        window.headerItem:SetPoint("TOPLEFT", window, "TOPLEFT", GRID_LEFT_MARGIN, HEADER_Y)
        window.headerItem:SetWidth(ITEM_COLUMN_WIDTH)
        window.headerItem:SetJustifyH("LEFT")
        window.headerItem:SetText("Item")

        window.headerCount = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
        window.headerCount:SetPoint("TOPRIGHT", window, "TOPRIGHT", COUNT_EDGE - windowWidth, HEADER_Y)
        window.headerCount:SetWidth(40)
        window.headerCount:SetJustifyH("RIGHT")
        window.headerCount:SetText("Count")

        window.headerPrice = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
        window.headerPrice:SetPoint("TOPRIGHT", window, "TOPRIGHT", PRICE_EDGE - windowWidth, HEADER_Y)
        window.headerPrice:SetWidth(56)
        window.headerPrice:SetJustifyH("RIGHT")
        window.headerPrice:SetText("Price each")

        window.headerProfit = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
        window.headerProfit:SetPoint("TOPRIGHT", window, "TOPRIGHT", PROFIT_EDGE - windowWidth, HEADER_Y)
        window.headerProfit:SetWidth(56)
        window.headerProfit:SetJustifyH("RIGHT")
        window.headerProfit:SetText("Profit each")

        -- ADR 0452 R1/R3 -- Total profit, right edge TOTAL_EDGE like its rows.
        window.headerTotalProfit = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
        window.headerTotalProfit:SetPoint("TOPRIGHT", window, "TOPRIGHT", TOTAL_EDGE - windowWidth, HEADER_Y)
        window.headerTotalProfit:SetWidth(64)
        window.headerTotalProfit:SetJustifyH("RIGHT")
        window.headerTotalProfit:SetText("Total profit")

        -- ADR 0472 D3/D4/R5 -- the "Can't afford" section: a heading, a header row
        -- sharing the flips list's column edges (Gold short in space taken from the
        -- Item column) and WINDOW_ROWS read-only row frames. Plain Frames, never Buttons:
        -- no click, no selection, no tint. Hidden until refreshWindow() has rows for it.
        window.unaffordableHeading =
            window:CreateFontString(nil, "ARTWORK", "GameFontNormal")
        window.unaffordableHeading:SetPoint("TOPLEFT", window, "TOPLEFT",
                                            GRID_LEFT_MARGIN, UNAFF_HEADING_Y)
        window.unaffordableHeading:SetHeight(UNAFF_HEADING_HEIGHT)
        window.unaffordableHeading:SetJustifyH("LEFT")
        window.unaffordableHeading:SetText("Can't afford")
        window.unaffordableHeading:Hide()

        local function uHeader(field, text, edge, width)
            local fs = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
            if edge then
                fs:SetPoint("TOPRIGHT", window, "TOPRIGHT", edge - windowWidth, UNAFF_HEADER_Y)
            else
                fs:SetPoint("TOPLEFT", window, "TOPLEFT", GRID_LEFT_MARGIN, UNAFF_HEADER_Y)
            end
            fs:SetWidth(width)
            fs:SetJustifyH(edge and "RIGHT" or "LEFT")
            fs:SetText(text)
            fs:Hide()
            window[field] = fs
        end
        uHeader("unaffordableHeaderItem", "Item", nil, UNAFF_NAME_WIDTH)
        uHeader("unaffordableHeaderGoldShort", "Gold short", UNAFF_GOLD_SHORT_EDGE,
                UNAFF_GOLD_SHORT_WIDTH)
        uHeader("unaffordableHeaderCount", "Count", COUNT_EDGE, 40)
        uHeader("unaffordableHeaderPrice", "Price each", PRICE_EDGE, 56)
        uHeader("unaffordableHeaderProfit", "Profit each", PROFIT_EDGE, 56)
        uHeader("unaffordableHeaderTotalProfit", "Total profit", TOTAL_EDGE, 64)

        window.unaffordableRows = unaffRows
        for i = 1, WINDOW_ROWS do
            local urow = CreateFrame("Frame", "AuctionFlipperUnaffordableRow" .. i, window)
            urow:SetPoint("TOPLEFT", window, "TOPLEFT", GRID_LEFT_MARGIN,
                          UNAFF_ROW_START_Y - (i - 1) * ROW_PITCH)
            urow:SetSize(WINDOW_WIDTH_MODERN - 2 * GRID_LEFT_MARGIN, ROW_HEIGHT)
            urow:Hide()
            local function uField(field, edge, width)
                local fs = urow:CreateFontString(nil, "ARTWORK", "GameFontDisableSmall")
                if edge then
                    fs:SetPoint("TOPRIGHT", urow, "TOPRIGHT", edge - TOTAL_EDGE, 0)
                    fs:SetJustifyH("RIGHT")
                else
                    fs:SetPoint("TOPLEFT", urow, "TOPLEFT", 0, 0)
                    fs:SetJustifyH("LEFT")
                end
                fs:SetWidth(width)
                urow[field] = fs
                return fs
            end
            uField("nameText", nil, UNAFF_NAME_WIDTH)
            -- ADR 0478 -- an item name stays on one line; the column's width clips it.
            urow.nameText:SetWordWrap(false)
            uField("goldShortText", UNAFF_GOLD_SHORT_EDGE, UNAFF_GOLD_SHORT_WIDTH)
                :SetTextColor(UNAFF_RED[1], UNAFF_RED[2], UNAFF_RED[3])
            uField("countText", COUNT_EDGE, 40)
            uField("priceText", PRICE_EDGE, 56)
            uField("profitText", PROFIT_EDGE, 56)
            uField("totalProfitText", TOTAL_EDGE, 64)
            unaffRows[i] = urow
        end
    end

    -- ADR 0453 -- the state line fills the strip between the two buttons: Buy's right
    -- edge + 8 to Scan's left edge - 8 (or the grid's right margin when Era has no Scan
    -- button), centre-justified and vertically centred on them.
    window.stateText:SetPoint("LEFT", buy, "RIGHT", STRIP_GAP, 0)
    if scan then
        window.stateText:SetPoint("RIGHT", scan, "LEFT", -STRIP_GAP, 0)
    else
        window.stateText:SetPoint("RIGHT", window, "TOPRIGHT", -GRID_LEFT_MARGIN,
                                  STRIP_Y - BUTTON_HEIGHT / 2)
    end

    return window
end

-- computeStateLine() (ADR 0306 D6, extended by ADR 0318 D9) -- derives the state-line
-- text/colour from SelectionState() (the ALREADY-tested single definition of which of
-- the five selection states the window is in) rather than re-deriving that judgment
-- inline: duplicating "is the selection refused/ready/searching/exhausted" here would
-- be exactly the kind of second copy this project treats as a bug. Returns `text,
-- colorTable` where `colorTable` is `nil` ONLY for the empty-board case (SetTextColor
-- is not called at all then; see the ORCHESTRATOR RULING in the red plan for why an
-- empty board renders no text and needs no colour judgment).
--
-- Priority, matching SelectionState()'s own priority plus the two board-level
-- conditions it does not cover: `refused` wins over EVERYTHING, including an empty
-- board, because SelectionState() checks its report flag first and unconditionally
-- (Ruling 1 -- a refusal is orthogonal to selectedIndex and to the board). Only once
-- `refused` is ruled out does an empty board win over the no-selection variants below
-- it: `emptyText` already reports "Nothing to flip.", and instructing a click on a
-- board with no rows is nonsense.
local function computeStateLine()
    -- ADR 0322 -- on the modern client the WHOLE state line is this arm's own
    -- (buying exists there; STATE_LINE_UNAVAILABLE below is retired for it).
    -- Returned with no colour: no spec pins one, and every modern-arm caller of
    -- this function (refreshWindow) already tolerates a nil colour (the existing
    -- empty-board case already returns one).
    if C_AuctionHouse ~= nil then
        return computeModernStateLine(), nil
    end

    local rows = AuctionFlipper.candidates or {}
    local state = AuctionFlipper.SelectionState()
    -- ADR 0323 D7 -- same arm selection as the capability guards above (existence of
    -- `C_AuctionHouse`, ADR 0322 D1): on that client the legacy search/buy calls are
    -- absent, so neither "ready to buy" nor "click a row to search" is a true
    -- statement there. Substituted in below at the two returns that would otherwise
    -- invite one. Dead on the modern client (the early return above already
    -- handles it), kept only because removing it would ripple into every return
    -- below for no behavioural gain.
    local buyingUnavailable = C_AuctionHouse ~= nil

    if state == "refused" then
        return STATE_LINE_REFUSED, STATE_LINE_COLOR_RED
    end
    if #rows == 0 then
        return "", nil
    end
    if state == "ready" then
        if buyingUnavailable then
            return STATE_LINE_UNAVAILABLE, STATE_LINE_COLOR_GREY
        end
        return STATE_LINE_READY, STATE_LINE_COLOR_GOLD
    end
    -- ADR 0318 D5 -- exhausted is grey, not red: it is not an error (a refusal is the
    -- only red state), it is a knowable, ordinary answer -- "this listing genuinely
    -- is not here" -- that Ruling 5 could not say before paging made it knowable.
    if state == "exhausted" then
        return STATE_LINE_EXHAUSTED, STATE_LINE_COLOR_GREY
    end
    if state == "searching" then
        -- ADR 0318 D9 -- the page NUMBER is always known (it is what the addon just
        -- asked for, 1-based here for the operator) and is always shown; the TOTAL is
        -- appended only once an answer for THIS selection has actually landed
        -- (searchTotal is nil until then, and reset by clearSelection() alongside the
        -- page cursor) -- see the struct comment on searchTotal above for why showing
        -- an unearned count would be worse than showing none. Page count is display
        -- arithmetic ONLY (never last-page detection, which is D4's batch check in
        -- onAuctionItemListUpdate below).
        local pageNumber = (AuctionFlipper.searchPage or 0) + 1
        local total = AuctionFlipper.searchTotal
        local pageSize = NUM_AUCTION_ITEMS_PER_PAGE
        if type(total) == "number" and type(pageSize) == "number" and pageSize > 0 then
            local totalPages = math.ceil(total / pageSize)
            return STATE_LINE_SEARCHING .. " Page " .. pageNumber .. " of " .. totalPages .. ".",
                   STATE_LINE_COLOR_GREY
        end
        return STATE_LINE_SEARCHING .. " Page " .. pageNumber .. ".", STATE_LINE_COLOR_GREY
    end
    -- state == "none": no selection at all. Collapses to the SAME text/colour as
    -- "ready" when the walk already has a buyable row (both mean "a press right now
    -- buys the marked row") -- the deliberate four-distinct-strings-across-five-
    -- conditions collapse the ADR's own red plan calls out by name.
    if AuctionFlipper.buyableIndex ~= nil then
        if buyingUnavailable then
            return STATE_LINE_UNAVAILABLE, STATE_LINE_COLOR_GREY
        end
        return STATE_LINE_READY, STATE_LINE_COLOR_GOLD
    end
    if buyingUnavailable then
        return STATE_LINE_UNAVAILABLE, STATE_LINE_COLOR_GREY
    end
    return STATE_LINE_NO_MATCH, STATE_LINE_COLOR_GREY
end

-- ADR 0472 D2/D4 -- paint the "Can't afford" section from AuctionFlipper.unaffordable
-- (the first WINDOW_ROWS rows) and size the window from its base height: no rows hides the
-- whole section at exactly the base height. Modern arm only (the widgets exist only there).
local function refreshUnaffordableSection()
    if not window or not C_AuctionHouse or not window.unaffordableHeading then return end
    local rows = AuctionFlipper.unaffordable or {}
    local shown = math.min(#rows, WINDOW_ROWS)
    for i = 1, WINDOW_ROWS do
        local urow, c = unaffRows[i], rows[i]
        if c then
            urow.nameText:SetText(c.name or "")
            urow.goldShortText:SetText(moneyString(c.goldShort))
            urow.countText:SetText(tostring(c.quantity or 0))
            urow.priceText:SetText(moneyString(c.buyoutTotal))
            urow.profitText:SetText("+" .. moneyString(c.listingMargin))
            urow.totalProfitText:SetText("+" .. moneyString(c.totalMargin or 0))
            urow:Show()
        else
            urow.nameText:SetText("")
            urow.goldShortText:SetText("")
            urow.countText:SetText("")
            urow.priceText:SetText("")
            urow.profitText:SetText("")
            urow.totalProfitText:SetText("")
            urow:Hide()
        end
    end
    local headers = { "unaffordableHeading", "unaffordableHeaderItem",
        "unaffordableHeaderGoldShort", "unaffordableHeaderCount",
        "unaffordableHeaderPrice", "unaffordableHeaderProfit",
        "unaffordableHeaderTotalProfit" }
    for _, field in ipairs(headers) do
        if shown > 0 then window[field]:Show() else window[field]:Hide() end
    end
    if shown > 0 then
        window:SetHeight(-UNAFF_ROW_START_Y + (shown - 1) * ROW_PITCH + ROW_HEIGHT
                         + WINDOW_BOTTOM_MARGIN)
    else
        window:SetHeight(WINDOW_BASE_HEIGHT)
    end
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
    refreshUnaffordableSection()
    local rows = AuctionFlipper.candidates or {}
    local buyableIndex = AuctionFlipper.buyableIndex
    -- ADR 0306 D4/D6 -- read ONCE and shared by the row-marker loop below and the Buy
    -- button gate further down, so the two can never read a different selection mid-
    -- repaint.
    -- ADR 0607: the modern arm's selection (a row key) never drives the legacy row
    -- marker or the legacy Buy gate.
    local selIdx = (not C_AuctionHouse) and AuctionFlipper.selectedIndex or nil

    for i = 1, WINDOW_ROWS do
        local c = rows[i]
        -- ADR 0306 D1 -- reassigned on EVERY repaint, nil for a currently-empty slot:
        -- this is what OnRowClick(self.boardIndex) reads, so a stale index from a
        -- board that has since shrunk (a purchase, a restage) can never survive past
        -- the very next refreshWindow() call.
        if rowButton[i] then rowButton[i].boardIndex = c and i or nil end
        if c then
            -- MARK_POSITION (ADR 0306 Ruling 3) -- POSITION and COLOUR are computed
            -- INDEPENDENTLY. With a selection, ONLY the selected row is marked: the
            -- walk's own buyableIndex marker is SUPPRESSED entirely, not merely
            -- re-coloured -- that is the ADR's own wording, "hides its marker
            -- outright". With no selection, the walk's buyableIndex marks exactly as
            -- it always has.
            local marked
            if selIdx ~= nil then
                marked = (i == selIdx)
            else
                marked = (i == buyableIndex)
            end

            -- ADR 0323 R12 -- modern arm only: the count no longer lives in the
            -- name's own text (the old " x<count>" suffix); it moves into its own
            -- `rowCount[i]` column, right-aligned under the header's "Count"
            -- label. Era keeps its existing combined "name x<count>" rendering,
            -- untouched.
            if C_AuctionHouse then
                rowName[i]:SetText((marked and "> " or "   ") .. (c.name or ""))
                if rowCount[i] then rowCount[i]:SetText(tostring(c.quantity or 0)) end
                -- ADR 0323 R13 -- "Price and profit are separate texts": the
                -- combined `row.infoText` rendering below is Era-only now.
                if rowPrice[i] then rowPrice[i]:SetText(moneyString(c.buyoutTotal)) end
                if rowProfit[i] then
                    rowProfit[i]:SetText("+" .. moneyString(c.listingMargin))
                    -- R12's own "the profit keeps its green '+'", reusing the
                    -- SAME green the selection tint uses (TINT_COLOR_GREEN), never
                    -- a second copy of that triple.
                    rowProfit[i]:SetTextColor(TINT_COLOR_GREEN[1], TINT_COLOR_GREEN[2],
                                               TINT_COLOR_GREEN[3])
                end
                -- ADR 0452 R1 -- the row's total profit, the same green "+" money text.
                if rowTotal[i] then
                    rowTotal[i]:SetText("+" .. moneyString(c.totalMargin or 0))
                    rowTotal[i]:SetTextColor(TINT_COLOR_GREEN[1], TINT_COLOR_GREEN[2],
                                              TINT_COLOR_GREEN[3])
                end
            else
                rowName[i]:SetText((marked and "> " or "   ") .. (c.name or "")
                                    .. (c.quantity > 1 and (" x" .. c.quantity) or ""))
                rowInfo[i]:SetText(moneyString(c.buyoutTotal) .. "   |cff40ff40+"
                                    .. moneyString(c.listingMargin) .. "|r")
            end

            -- MARK_COLOUR -- only consulted when `marked` is true. The walk's own
            -- buyableIndex is gold by definition (findBuyableIndex() only ever
            -- returns a row findLiveIndex() already confirmed live), but a CLICKED
            -- selection is not: it may still be searching, so it is gold only once
            -- that same live check passes, and grey otherwise (never red -- a
            -- refusal re-colours no row, Ruling 1). Guarded the same way the Buy
            -- button's own gate is (`c` here is already `rows[i]` with `i == selIdx`,
            -- never an unguarded `findLiveIndex(rows[sel])`), so a `selIdx` pointing
            -- past a shrunk board can never reach this line at all (the loop's own
            -- `if c then` already excludes it).
            --
            -- Reset every non-marked row to explicit white on every repaint, not just
            -- the newly-unmarked one: under D2 the buyable row moves around as the
            -- live browse changes, and a selection can suppress a row that was gold a
            -- moment ago -- a FontString's colour set by a PAST repaint sticks until
            -- something overwrites it, so without this an old highlight would stay
            -- forever once buyableIndex moved off it or a selection suppressed it.
            if marked then
                if selIdx == nil or findLiveIndex(c) then
                    rowName[i]:SetTextColor(1, 0.82, 0)
                else
                    rowName[i]:SetTextColor(0.5, 0.5, 0.5)
                end
            else
                rowName[i]:SetTextColor(1, 1, 1)
            end

            -- ADR 0323 R13 -- the selection tint, modern arm only: ONE function
            -- (computeRowTintColor() above) names the colour, if any, this row's
            -- own item currently carries; this is the only place that colour is
            -- ever painted onto the texture. "No other row is tinted" falls
            -- straight out of computeRowTintColor()'s own `modern.itemId ==
            -- itemId` check, so no further guard is needed here.
            if rowTint[i] then
                local tintColor = computeRowTintColor(c.rowKey)
                if tintColor then
                    rowTint[i]:SetColorTexture(tintColor[1], tintColor[2], tintColor[3], TINT_ALPHA)
                    rowTint[i]:Show()
                else
                    rowTint[i]:Hide()
                end
            end
        else
            rowName[i]:SetText("")
            if rowCount[i] then rowCount[i]:SetText("") end
            if rowPrice[i] then rowPrice[i]:SetText("") end
            if rowTotal[i] then rowTotal[i]:SetText("") end
            if rowProfit[i] then rowProfit[i]:SetText("") end
            if rowInfo[i] then rowInfo[i]:SetText("") end
            if rowTint[i] then rowTint[i]:Hide() end
        end
    end

    if #rows == 0 then
        emptyText:SetText(NO_FLIP_MESSAGE)
        emptyText:Show()
    else
        emptyText:Hide()
    end

    -- ADR 0306 D6 -- the state line, derived from SelectionState() (see
    -- computeStateLine() above for why this is not re-derived inline).
    if window.stateText then
        local stateLineText, stateLineColor = computeStateLine()
        window.stateText:SetText(stateLineText)
        if stateLineColor then
            window.stateText:SetTextColor(stateLineColor[1], stateLineColor[2],
                                           stateLineColor[3])
        end
    end

    if window.buyButton then
        -- ADR 0322 R5 -- on the modern arm the button's label AND its enable rule
        -- both come from the modern state machine (computeModernBuyButton() above),
        -- never from selectedIndex/buyableIndex (the legacy click/walk machinery that
        -- arm never touches). Era keeps its existing text ("Buy marked listing", set
        -- once at buildWindow()) and enable rule below, completely unchanged.
        if C_AuctionHouse then
            local enabled, label = computeModernBuyButton()
            window.buyButton:SetText(label)
            if enabled then
                window.buyButton:Enable()
            else
                window.buyButton:Disable()
            end
        else
            -- ADR 0306 D4 -- with a selection, the button is gated on THAT row's live
            -- index, never on buyableIndex/the walk: a selection pins Execute() to one
            -- row, so the button must promise exactly what a press will actually do
            -- (Ruling 3 -- never a substitute row, so never a substitute enable signal
            -- either). With no selection, 0305 D3's rule stands unchanged: gated on
            -- buyableIndex, the walk's own best live match.
            local enabled
            if selIdx ~= nil then
                local selected = rows[selIdx]
                enabled = selected ~= nil and findLiveIndex(selected) ~= nil
            else
                enabled = buyableIndex ~= nil
            end
            if enabled then
                window.buyButton:Enable()
            else
                window.buyButton:Disable()
            end
        end
    end
end

-- ADR 0323 R6 -- the Scan button's own "Scanning"/"Scan" label + enabled state,
-- read back nowhere but this one function (and the guard it already shares with
-- RepaintScanAge below: no window, or no button on Era, is a silent no-op).
local function setScanButtonState(scanning)
    if not window or not window.scanButton then return end
    if scanning then
        window.scanButton:SetText("Scanning")
        window.scanButton:Disable()
    else
        window.scanButton:SetText("Scan")
        window.scanButton:Enable()
    end
end

-- RepaintScanAge (ADR 0291 D15, re-plumbed onto the foundation by ADR 0323, extended
-- by R6's scan-progress rendering) -- reads the CAPTURED staging state (never
-- re-reads the foundation live) but the cadence LIVE off
-- `MarketScanner.GetIntervalSeconds()`, every time, since the ADR scopes "captured at
-- staging time" to the timestamp only and treats the cadence as an ongoing property
-- of the scanner's own configuration (D6: on Era this already reads straight through
-- to AHDB's own `tickerInterval`, unchanged). Public so a spec (or the ticker below)
-- can force a repaint without touching event plumbing. No-ops before the window/
-- FontString exists.
--
-- R6: while the foundation reports a request outstanding, this label and the Scan
-- button both answer to IT alone (`MarketScanner.GetRequestState()`), never to the
-- staged age -- that state is lazily self-abandoning past the foundation's own 60s
-- timeout (ADR 0323 R6's `REQUEST_TIMEOUT_SECONDS`), so this read can never show
-- "Scanning" past the deadline. Once it reports not-outstanding, this function makes
-- the ONE judgment the foundation cannot: did the request this file was waiting on
-- actually land (a fresh scan at or after `pendingScanStartedAt`), or was it
-- abandoned with nothing to show (timed out, or the auction house closed)? The
-- latter renders "No answer" and stays that way until the next request.
function AuctionFlipper.RepaintScanAge()
    if not window or not window.scanAgeText then return end
    local now = GetServerTime()

    local reqState = MarketScanner.GetRequestState and MarketScanner.GetRequestState()
        or { outstanding = false }

    if reqState.outstanding then
        pendingScanStartedAt = reqState.startedAt
        pendingScanAutomatic = reqState.automatic == true
        local elapsed = pendingScanStartedAt and (now - pendingScanStartedAt) or 0
        if elapsed < 0 then elapsed = 0 end
        setScanButtonState(true)
        window.scanAgeText:SetText(
            SCAN_AGE_COLOR_AGING .. "Scanning, " .. elapsed .. "s|r")
        renderScanSummary()
        return
    end

    if pendingScanStartedAt ~= nil then
        -- No longer outstanding: either the answer landed and Stage() already
        -- refreshed stagedScanState/stagedScanTs (the scan callback runs
        -- synchronously, strictly before this repaint -- ADR 0291 D15's own
        -- "completed sweep repaints immediately" call at the end of Stage()), or
        -- it was abandoned with nothing new to show.
        local scanState = MarketScanner.GetScanState()
        local landed = scanState.state == "ok" and scanState.ts
            and scanState.ts >= pendingScanStartedAt
        pendingScanStartedAt = nil
        scanRequestTimedOut = not landed and not pendingScanAutomatic
        pendingScanAutomatic = false
    end

    setScanButtonState(false)

    if scanRequestTimedOut then
        window.scanAgeText:SetText(SCAN_AGE_COLOR_STALE .. "No answer|r")
        renderScanSummary()
        return
    end

    local tickerInterval = MarketScanner.GetIntervalSeconds()
    local text, color = AuctionFlipper.FormatScanAge(
        AuctionFlipper.stagedScanState, AuctionFlipper.stagedScanTs, now, tickerInterval)
    window.scanAgeText:SetText(color .. text .. "|r")
    renderScanSummary()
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

-- ADR 0607 D2 -- a listing's auction house item key beyond its item id, from the listing's
-- own item link: (item level, suffix). The link's fields after the item id are enchant,
-- gem1-4, suffixID, uniqueID, linkLevel, specID, modifiersMask, itemContext, numBonusIDs
-- (the 12th), then that many bonus ids (the modifier pairs after them are not part of the
-- key). The suffix is the name description id every bonus id maps to in
-- `MarketScannerBonusSuffix` (read at call time); no bonus ids is suffix 0. The level is
-- what `C_Item.GetDetailedItemLevelInfo(link)` answers. Returns nil for an unknown variant
-- (no link, a bonus id the map lacks, bonus ids naming different suffixes, no level).
local function variantKeyOf(link)
    if type(link) ~= "string" then return nil end
    local payload = link:match("|Hitem:([^|]*)|h")
    if not payload then return nil end
    local fields = {}
    for field in (payload .. ":"):gmatch("([^:]*):") do fields[#fields + 1] = field end
    local numBonus = tonumber(fields[13]) or 0
    local suffix = 0
    if numBonus >= 1 then
        local map = MarketScannerBonusSuffix
        if type(map) ~= "table" then return nil end
        for k = 1, numBonus do
            local bonusId = tonumber(fields[13 + k])
            local named = bonusId and map[bonusId]
            if not named then return nil end
            if k == 1 then
                suffix = named
            elseif named ~= suffix then
                return nil
            end
        end
    end
    local level = C_Item and C_Item.GetDetailedItemLevelInfo
        and C_Item.GetDetailedItemLevelInfo(link)
    if type(level) ~= "number" or level <= 0 then return nil end
    return level, suffix
end

local function listingKey(itemId, quantity, buyoutTotal)
    if not itemId or not quantity or not buyoutTotal then return nil end
    return itemId .. ":" .. quantity .. ":" .. buyoutTotal
end

local function retireListing(c)
    local key = c and listingKey(c.itemId, c.quantity, c.buyoutTotal)
    if not key then return end
    consumed[key] = (consumed[key] or 0) + 1
end

-- Rank of each pinned rejected reason by how close it is to a buy -- higher
-- ranks a listing CLOSER to qualifying (R5: "unaffordable" over "below margin"
-- over "no buyout"), so the item's reported reason is its MOST PROMISING
-- listing's failure, never just the first listing to fail.
local REASON_RANK = { ["unaffordable"] = 3, ["below margin"] = 2,
                       ["no buyout"] = 1, ["unknown variant"] = 0.5 }

-- Evaluate every listing `MarketScanner.GetListings(itemId)` (D5) answers against the
-- D6 predicate + D7 affordability, and keep the qualifying listing with the greatest
-- `listingMargin` (one press buys one listing, so this maximizes gold per press).
-- Returns (candidateRow, nil) on success, (nil, reason) for a rail this addon can name
-- a reason for, or (nil, nil) to exclude the item silently (no live listings, or an
-- empty/malformed set -- none of those is one of the pinned rejected reasons). Reads
-- ONLY the foundation's public API (ADR 0323 D5/D1.7) -- never AHDB or MarketScannerDB
-- directly.
local function evaluateItemListings(itemId, itemLink, vendorPrice, money, budget)
    local listings = MarketScanner.GetListings(itemId)
    if type(listings) ~= "table" then return nil, nil end

    local rows, reason, reasonRank = {}, nil, 0
    -- ADR 0472 D1 -- the margin-passing listings the character cannot afford, kept in the
    -- same per-listing shape as `rows` so an item rejected as "unaffordable" can be rowed.
    local short = {}
    -- ADR 0607 D1 -- the modern arm judges each listing's own variant (its auction house
    -- item key); Era has no links and keeps one row set per item.
    local modernArm = C_AuctionHouse ~= nil
    local variantOf = {}
    for _, listing in ipairs(listings) do
        local itemCount = listing.quantity
        local buyoutPrice = listing.buyoutTotal
        local key = listingKey(itemId, itemCount, buyoutPrice)
        if key and budget and (budget[key] or 0) > 0 then
            -- Bought since the foundation's last landed scan (the only thing that
            -- retires a listing, ADR 0305 D4). Spend one unit of the retirement
            -- budget so identical duplicates still come through.
            budget[key] = budget[key] - 1
        elseif itemCount and itemCount > 0 then
            local listingLink, itemLevel, itemSuffix = itemLink, nil, nil
            local unknownVariant = false
            if modernArm then
                listingLink = listing.link
                local known = variantOf[listingLink]
                if known == nil then
                    local level, suffix = variantKeyOf(listingLink)
                    known = level and { level, suffix } or false
                    if listingLink ~= nil then variantOf[listingLink] = known end
                end
                if known then
                    itemLevel, itemSuffix = known[1], known[2]
                else
                    unknownVariant = true
                end
            end
            if unknownVariant then
                if REASON_RANK["unknown variant"] > reasonRank then
                    reason, reasonRank = "unknown variant", REASON_RANK["unknown variant"]
                end
            elseif not buyoutPrice or buyoutPrice <= 0 then
                if REASON_RANK["no buyout"] > reasonRank then
                    reason, reasonRank = "no buyout", REASON_RANK["no buyout"]
                end
            else
                local totalMargin = vendorPrice * itemCount - buyoutPrice
                if totalMargin <= 0 or totalMargin < MIN_UNIT_MARGIN * itemCount then
                    if REASON_RANK["below margin"] > reasonRank then
                        reason, reasonRank = "below margin", REASON_RANK["below margin"]
                    end
                else
                    local unitMargin = math.floor(totalMargin / itemCount)
                    -- The LISTING's margin is the exact integer, not the
                    -- per-unit figure multiplied back up: flooring first loses
                    -- the remainder, so a 67c stack of 2 displayed as 66c and
                    -- sorted a copper light.
                    local listingMargin = totalMargin
                    local affordable = (money or 0) >= buyoutPrice
                    if not affordable and REASON_RANK["unaffordable"] > reasonRank then
                        reason, reasonRank = "unaffordable", REASON_RANK["unaffordable"]
                    end
                    local target = affordable and rows or short
                    target[#target + 1] = {
                            itemId = itemId,
                            itemLevel = itemLevel,
                            itemSuffix = itemSuffix,
                            rowKey = itemLevel and (itemId .. ":" .. itemLevel .. ":" .. itemSuffix) or nil,
                            name = itemNameFromLink(listingLink) or "",
                            link = listingLink,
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

    if modernArm then
        -- ADR 0607 I6 -- a variant with an affordable margin-passing listing boards; one
        -- whose margin-passing listings are all unaffordable is its own Can't afford row.
        local boards = {}
        for _, r in ipairs(rows) do boards[r.rowKey] = true end
        local kept = {}
        for _, r in ipairs(short) do
            if not boards[r.rowKey] then kept[#kept + 1] = r end
        end
        short = kept
    end
    if #rows > 0 then return rows, nil, (modernArm and #short > 0) and short or nil end
    -- A third return (ADR 0472): the margin-passing listings the character cannot afford.
    return nil, reason, (#short > 0) and short or nil
end

-- ADR 0323 R7, counted in UNITS by R8 -- group one item's qualifying listings
-- (evaluateItemListings()'s own per-listing rows above) into the ONE board row the
-- modern arm boards for that item: named by its profitable UNIT count (the sum of
-- every qualifying listing's own `quantity`, never the listing count -- a 3-stack
-- plus a 6-stack is "x9", not "x2"), its cheapest listing's own per-unit price and
-- per-unit margin (reusing the per-listing `quantity`/`buyoutTotal`/`listingMargin`
-- field NAMES so the existing render loop in refreshWindow() needs no modern-arm
-- branch of its own), and the item's TOTAL margin across every qualifying listing in
-- a separate `totalMargin` field -- read only by Stage()'s own sort below, never
-- rendered (R7: "rows sort by the item's total margin ... descending", a distinct
-- quantity from any one listing's own margin).
--
-- ADR 0452 R2 -- the row KEEPS its qualifying listings (`listings`, in scan order, each
-- with its staged units, margin and per-unit figures and the units it still holds), so
-- a landed purchase can take units off the cheapest first and the row's Count, Price
-- each, Profit each and Total profit always describe the same remaining units.
local refreshModernRow

-- The listing a modern row still holds with the lowest per-unit buyout (first in scan
-- order on a tie), or nil when none has units left.
local function cheapestHeldListing(row)
    local cheapest
    for _, l in ipairs(row.listings) do
        if l.remaining > 0 and (not cheapest or l.buyoutPerUnit < cheapest.buyoutPerUnit) then
            cheapest = l
        end
    end
    return cheapest
end

-- ADR 0607 D1 -- split one item's per-listing rows into one group per row key, groups in
-- first-seen scan order.
local function splitRowsByKey(rows)
    local groups, byKey = {}, {}
    for _, r in ipairs(rows) do
        local g = byKey[r.rowKey]
        if not g then
            g = {}
            byKey[r.rowKey] = g
            groups[#groups + 1] = g
        end
        g[#g + 1] = r
    end
    return groups
end

local function groupItemRowsForModernBoard(rows)
    local listings = {}
    for _, r in ipairs(rows) do
        local units = r.quantity or 0
        listings[#listings + 1] = {
            stagedUnits = units,
            remaining = units,
            buyoutTotal = r.buyoutTotal,
            stagedMargin = r.listingMargin,
            buyoutPerUnit = r.buyoutPerUnit,
            unitMargin = r.unitMargin,
        }
    end
    local row = {
        itemId = rows[1].itemId,
        itemLevel = rows[1].itemLevel,
        itemSuffix = rows[1].itemSuffix,
        rowKey = rows[1].rowKey,
        name = rows[1].name,
        link = rows[1].link,
        vendorPrice = rows[1].vendorPrice,
        listings = listings,
    }
    refreshModernRow(row)
    return row
end

-- ADR 0452 R2/I1/I3 -- recompute a modern row's displayed figures from the listings it
-- still holds: Count is the remaining units, the total is the sum of each listing's
-- margin (a partly bought listing at floor(stagedMargin * remaining / stagedUnits),
-- always from the staged figures), and Price each / Profit each follow the cheapest
-- listing still held (first in scan order on a tie).
refreshModernRow = function(row)
    local units, total = 0, 0
    for _, l in ipairs(row.listings) do
        if l.remaining > 0 then
            units = units + l.remaining
            total = total + math.floor(l.stagedMargin * l.remaining / l.stagedUnits)
        end
    end
    row.quantity = units
    row.totalMargin = total
    local cheapest = cheapestHeldListing(row)
    if cheapest then
        row.buyoutTotal = cheapest.buyoutPerUnit
        row.listingMargin = cheapest.unitMargin
    end
end

-- Does the CURRENT live "list" browse still hold `candidate` at its staged
-- quantity/price? Shared by findBuyableIndex() below (staging time and every
-- AUCTION_ITEM_LIST_UPDATE), OnRowClick()/SelectionState() (ADR 0306 D2/D6, gating a
-- click and a report on the SAME live truth), and Execute()'s synchronous
-- re-derivation -- reading data the client ALREADY HOLDS, never issuing a query (ADR
-- 0305 D1: this addon must never be the thing that asks the server anything, full
-- stop, outside a deliberate row click's own guarded query -- see the incident
-- recorded at the top of this file's history in ADR 0305's Context, corrected by ADR
-- 0306's Context).
--
-- Assigned (not `local function`) to the forward declaration above: refreshWindow()
-- calls this before this point in the file.
findLiveIndex = function(candidate)
    local n = GetNumAuctionItems and GetNumAuctionItems("list") or 0
    for i = 1, n do
        local liveLink = GetAuctionItemLink("list", i)
        if MarketScanner.ItemIdFromLink(liveLink) == candidate.itemId then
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

-- ADR 0306 Ruling 1, extended by ADR 0318 D8 -- the ONE place selectedIndex/
-- searchRefused/searchPage/searchTotal/searchExhausted are ever reset TOGETHER, so
-- "is a selection active", "was the last click refused", and "where does its search
-- stand" can never drift out of sync with each other. D8: the page cursor (and its
-- total/exhausted flag) resets WHENEVER the selection does, and ONLY then -- a page
-- cursor outliving the selection it pages for is the same stale pointer Ruling 2
-- already refuses to let selectedIndex become. Called by: a click that proceeds
-- (selects, or -- via sendSearchQuery below -- advances/re-searches), EVERY Stage()
-- (Ruling 2 -- a selection outliving the board it indexes into is a stale pointer), a
-- completed purchase, and AUCTION_HOUSE_CLOSED.
local function clearSelection()
    modern.selectedKey = nil
    AuctionFlipper.selectedIndex = nil
    AuctionFlipper.searchRefused = false
    AuctionFlipper.searchPage = nil
    AuctionFlipper.searchTotal = nil
    AuctionFlipper.searchExhausted = false
end

-- ADR 0607 D6 -- the modern arm's selection is a ROW KEY (`modern.selectedKey`); the board
-- index `AuctionFlipper.selectedIndex` is derived from it, so it keeps naming the same row
-- when a purchase or a removal shifts the board, and drops with the row.
local function syncModernSelection()
    AuctionFlipper.selectedIndex = nil
    if modern.selectedKey == nil then return end
    for idx, row in ipairs(AuctionFlipper.candidates or {}) do
        if row.rowKey == modern.selectedKey then
            AuctionFlipper.selectedIndex = idx
            return
        end
    end
    modern.selectedKey = nil
end

local function setModernSelection(rowKey)
    modern.selectedKey = rowKey
    syncModernSelection()
end

-- armSelection() (ADR 0318 D1/D8/D9) -- the ONE place selectedIndex/searchRefused/
-- searchPage/searchTotal/searchExhausted are ever set TOGETHER to a FRESH selection,
-- the counterpart to clearSelection() above (which resets them together to nothing).
-- Shared by the two ways a row becomes selected at page 0: for free, when it is
-- already sitting in the live "list" browse (OnRowClick's cheap branch below, no
-- query involved), and after a successful query (sendSearchQuery's own tail,
-- below) -- both land on the SAME invariant, so it is asserted in one place rather
-- than kept in sync by hand at two call sites. A page ADVANCE (page > 0) is the
-- SAME search continuing, so it deliberately leaves searchTotal/searchExhausted
-- alone (D9 -- see the state-line test that pins the total staying on screen
-- through a page-advance click).
local function armSelection(i, page)
    AuctionFlipper.selectedIndex = i
    AuctionFlipper.searchRefused = false
    AuctionFlipper.searchPage = page
    if page == 0 then
        AuctionFlipper.searchTotal = nil
        AuctionFlipper.searchExhausted = false
    end
end

-- sendSearchQuery() (ADR 0318 D1/D3/D7/D8) -- the ONE place this addon ever issues
-- `QueryAuctionItems`, shared by every OnRowClick() branch below that needs a fresh
-- answer (a brand-new selection, a page advance, or D6's re-search from exhausted).
-- Every query traces to exactly one hardware event (the click that called this), no
-- timer, nothing reschedules -- a stricter rule than 0306 D3, deliberately so.
--
-- THE GUARD (ADR 0306 D3, correcting 0305's Context, now joined by ADR 0318 D7).
-- Two INDEPENDENT gate families, both of which must pass:
--   * `MarketScanner.IsScanInFlight()` (ADR 0323: re-plumbed onto the foundation,
--     which on Era reads AHDB's OWN published in-flight flags, set at
--     `MoLibAH.lua:327`, cleared in `AHrestoreNormal` -- this file never reads
--     `AuctionDB` directly, D1.7). The danger this guards against is NOT throttle
--     contention: it is a query racing AHDB's `getAll`. AHDB adopts the FIRST
--     `AUCTION_ITEM_LIST_UPDATE` to arrive after starting a sweep as ground truth
--     (`self.expectedCount = count`, `MoLibAH.lua:573`), so a search answer landing
--     inside that window gets scanned as if it were the realm's entire listing set
--     -- this is precisely how 0304's 0.5s retry loop turned a rare race into the
--     incident that produced a corrupted 1-item AHDB scan.
--   * `CanSendAuctionQuery()`'s FIRST return, `normalQueryOk` (ADR 0318 D7,
--     correcting 0306's own over-generalization: 0306 was right that gating on this
--     function would be "exactly the wrong lesson from 0304's incident" for the
--     SECOND return, `dumpOk` -- an exact-match search never touches the dump
--     cooldown -- but wrong to extend that to the first. `normalQueryOk` is the
--     client's own throttle on ordinary searches, and a `QueryAuctionItems` call
--     issued while it is false does nothing at all: a second, silent route to a
--     permanently stuck "searching". Destructured explicitly (never relied on via
--     Lua truthiness) so the SECOND return can never be read by accident -- `dumpOk`
--     is deliberately unused below.
-- Either family refusing reports EXACTLY ONCE and changes NO other state (Ruling 1 /
-- D7/D8 -- it does not touch selectedIndex, searchPage, searchExhausted, the board,
-- or the ledger): an operator refused mid-walk resumes the SAME walk once the scan
-- clears, rather than starting over. Schedules NO timer, ever -- a refused click is
-- final until the operator clicks again. The self-rescheduling retry that turned
-- this exact race into a certainty must never return in any form.
local function sendSearchQuery(c, i, page)
    -- ADR 0323 D7 capability guard: the legacy search arm (`QueryAuctionItems`,
    -- `CanSendAuctionQuery`, `SortAuctionSetSort`) is simply absent on the modern
    -- client -- the modern search/buy arm is 0322's, not this file's. Arm nothing,
    -- never error reaching for a nil global.
    if type(QueryAuctionItems) ~= "function" then return end

    local normalQueryOk = CanSendAuctionQuery()   -- dumpOk (2nd return) unused: D7
    local scanning = MarketScanner.IsScanInFlight()
    if not normalQueryOk or scanning then
        AuctionFlipper.searchRefused = true
        addMessage("AuctionFlipper: cannot search while AHDB is scanning. Click again "
            .. "once the scan finishes.")
        refreshWindow()
        return
    end

    -- ADR 0318 D3 -- rides the SAME query at no extra round trip, immediately before
    -- it, exactly as Auctionator does (`SortAuctionSetSort`, never
    -- `SortAuctionApplySort`). A flip candidate sits near the bottom of its item's
    -- price distribution by construction, so this is what keeps page 0 usually
    -- holding it -- an optimization never relied on for correctness, since D1 reaches
    -- the row whether or not the sort helped.
    SortAuctionSetSort("list", "unitprice")
    QueryAuctionItems(c.name, nil, nil, page, false, 0, false, true, nil)

    -- ADR 0318 D9 -- a page-0 query is a FRESH search (a brand-new selection, or D6's
    -- deliberate re-search from exhausted): armSelection() drops any total/exhausted
    -- flag left over from a DIFFERENT prior search rather than letting it bleed into
    -- this one. A page ADVANCE keeps whatever the search already knows.
    armSelection(i, page)
    refreshWindow()
end

-- ── the modern arm's action helpers (ADR 0322 D4b) ───────────────────────────────

-- Remove `itemId`'s row outright, found BY IDENTITY (never by a remembered index,
-- which the live browse's own churn could have shifted). ADR 0323 R8 -- a row whose
-- live search answer finds no profitable listing/result at all (bought out, or
-- priced up since the scan) leaves the board until the next scan restages it;
-- shared by retireModernRow below (a purchase that exhausts the row's units) and the
-- two live no-profit branches in onCommoditySearchResultsUpdated/
-- onItemSearchResultsUpdated further down.
local function removeModernRow(rowKey)
    local rows = AuctionFlipper.candidates
    if type(rows) ~= "table" then return end
    for idx = 1, #rows do
        if rows[idx] and rows[idx].rowKey == rowKey then
            table.remove(rows, idx)
            syncModernSelection()
            return
        end
    end
end

-- Take `units` off a modern row's cheapest listings first (ties in scan order) and
-- recompute its figures. ADR 0452 R2/I2; shared by retireModernRow below (a landed
-- purchase) and Stage() (a remembered purchase, ADR 0456 D3), so the two decrement
-- identically.
local function takeUnitsOffRow(row, units)
    for _ = 1, units do
        local pick = cheapestHeldListing(row)
        if not pick then break end
        pick.remaining = pick.remaining - 1
    end
    refreshModernRow(row)
end

-- Apply the remembered verdicts to one item's freshly built modern row (ADR 0456 D3; ADR
-- 0472 R2 for the "Can't afford" rows): a gone item, or a bought count covering the whole
-- row, removes it (nil); a partly bought row has the units taken off. The row's pre-take
-- total margin is stored in `sortKeys[row]` so a purchase never reorders it (0452 R2/R7).
local function applyRememberedVerdicts(row, rowKey, rememberedGone, rememberedBought, sortKeys)
    local bought = rememberedBought[rowKey]
    if rememberedGone[rowKey] then
        return nil
    elseif bought then
        -- Bought units beyond what the scan holds remove the row and nothing else (R5).
        if bought >= row.quantity then
            return nil
        end
        sortKeys[row] = row.totalMargin
        takeUnitsOffRow(row, bought)
    end
    return row
end

-- ── ADR 0456 D3/D4/R5 -- the remembered verdicts ─────────────────────────────────
-- One record per account in the feature-owned SavedVariables global, written in place
-- as each verdict lands and read only at Stage() (never at file load: a SavedVariable
-- is not yet set when the file runs). It is working state, never ingested.
local function currentRealmFaction()
    local faction = UnitFactionGroup and UnitFactionGroup("player") or nil
    local realmId, realm = MarketScanner.RealmIdentity()
    return realmId, faction, realm
end

-- Is `rec` a record for this realm, faction and scan? Anything else is no record.
local function recordMatches(rec, realmId, faction, ts)
    return type(rec) == "table" and realmId ~= nil and faction ~= nil and ts ~= nil
        and rec.realmId == realmId and rec.faction == faction and rec.ts == ts
end

-- The record for the scan `ts`, created (replacing any other) when absent. `ts` nil
-- (nothing staged from an ok scan) yields nil: there is nothing to remember against.
local function ensureRecord(ts)
    local realmId, faction, realm = currentRealmFaction()
    if ts == nil or realmId == nil or faction == nil then return nil end
    if type(AuctionFlipperDB) ~= "table" then AuctionFlipperDB = {} end
    local rec = AuctionFlipperDB.record
    if not recordMatches(rec, realmId, faction, ts) then
        rec = { realm = realm, realmId = realmId, faction = faction, ts = ts, bought = {}, gone = {} }
        AuctionFlipperDB.record = rec
    end
    if type(rec.bought) ~= "table" then rec.bought = {} end
    if type(rec.gone) ~= "table" then rec.gone = {} end
    return rec
end

-- D2/D3: `units` of `itemId` were bought (server-confirmed) under scan `ts`.
local function recordBought(rowKey, units, ts)
    local rec = ensureRecord(ts)
    if not rec then return end
    local prior = rec.bought[rowKey]
    if type(prior) ~= "number" or prior < 0 or prior ~= math.floor(prior) then prior = 0 end
    rec.bought[rowKey] = prior + units
end

-- D3: a live answer found nothing profitable for `itemId` under the staged scan.
local function recordGone(rowKey)
    local rec = ensureRecord(AuctionFlipper.stagedScanTs)
    if rec then rec.gone[rowKey] = true end
end

-- R6: a put-back clears only the item's gone mark, never its bought units. Never
-- creates a record.
local function clearGone(rowKey)
    local rec = type(AuctionFlipperDB) == "table" and AuctionFlipperDB.record or nil
    if type(rec) == "table" and type(rec.gone) == "table" then rec.gone[rowKey] = nil end
end

-- Retire a LANDED purchase off `itemId`'s row, found BY IDENTITY (never by a
-- remembered index, which the live browse's own churn could have shifted) -- the
-- same "retire by identity" discipline as the legacy arm's own
-- retireListing/table.remove(idx). ADR 0323 R7/R8 -- the modern board holds one row
-- per item grouping several profitable listings' UNITS (`quantity` is that group's
-- own unit count, never a listing count), so a landed purchase DECREMENTS that count
-- by `unitsBought` -- a commodity buy's confirmed quantity, an item buy one
-- auction's own units -- rather than always by one. The row disappears once its
-- count reaches zero (or below, defensively), with no rescan either way.
local function retireModernRow(rowKey, unitsBought)
    local rows = AuctionFlipper.candidates
    if type(rows) ~= "table" then return end
    local bought = unitsBought or 1
    for idx = 1, #rows do
        local row = rows[idx]
        if row and row.rowKey == rowKey then
            if type(row.quantity) == "number" and row.quantity - bought > 0 then
                takeUnitsOffRow(row, bought)
            else
                table.remove(rows, idx)
                syncModernSelection()
            end
            return
        end
    end
end

-- ADR 0322 R10 -- a row an earlier click on THIS item already retired (its scan-
-- staged units exhausted) is put back the instant a FURTHER live search answer for
-- the SAME still-current item finds another profitable result: "every later click
-- ... buys the next profitable auction ... the row's count falls" only holds across
-- repeat clicks if the row survives to be clicked again. A no-op when the row is
-- already there (onItemSearchResultsUpdated calls this unconditionally whenever it
-- armed a result) -- retireModernRow above remains the only thing that removes a
-- row, so this never fights it, only reverses a removal the live auction house has
-- since proven premature.
local function ensureModernItemRow(desc, best)
    local rows = AuctionFlipper.candidates
    if type(rows) ~= "table" or not best or not desc then return end
    local itemId = desc.itemId
    -- ADR 0456 R6 -- a profitable live answer overrules the row's remembered "gone".
    clearGone(desc.rowKey)
    for idx = 1, #rows do
        if rows[idx] and rows[idx].rowKey == desc.rowKey then return end
    end
    local itemLink = desc.link or MarketScanner.GetItemLink(itemId)
    local vendorPrice = MarketScanner.GetLiveVendorPrice(itemId)
        or MarketScanner.GetVendorPrice(itemId) or 0
    local margin = vendorPrice - best.buyoutAmount
    rows[#rows + 1] = {
        itemId = itemId,
        itemLevel = desc.itemLevel,
        itemSuffix = desc.itemSuffix,
        rowKey = desc.rowKey,
        name = itemNameFromLink(itemLink) or "",
        link = itemLink,
        quantity = 1,
        buyoutTotal = best.buyoutAmount,
        vendorPrice = vendorPrice,
        listingMargin = margin,
        -- ADR 0452 R2 -- the put-back row holds the one auction it was put back for.
        totalMargin = margin,
        listings = {{
            stagedUnits = 1,
            remaining = 1,
            stagedMargin = margin,
            buyoutPerUnit = best.buyoutAmount,
            unitMargin = margin,
        }},
    }
end

-- The quote fields' own reset, shared by cancelOutstandingQuote() below (a cancel)
-- and onCommodityPurchaseSucceeded() further down (a confirmed quote's own happy
-- path) -- both land on the exact same "nothing is quoted any more" state, so it is
-- asserted in one place rather than kept in sync by hand at two call sites.
local function clearQuoteFields()
    modern.quoteState = "none"
    modern.quoteItemId = nil
    modern.quoteRowKey = nil
    modern.quoteQty = nil
    modern.quoteUnitPrice = nil
    modern.quoteTotal = nil
end

-- D4b: cancel a quote that has not yet been CONFIRMED (awaiting the first quote, or
-- quoted but not yet acted on) -- a click on any row, AUCTION_HOUSE_CLOSED, or a
-- restage, each exactly once. A CONFIRMED purchase (already sent to the server,
-- only awaiting COMMODITY_PURCHASE_SUCCEEDED) is deliberately left alone: there is
-- nothing left to cancel, and clearing quoteItemId/quoteQty/quoteTotal here would
-- strand the eventual success/retire with nothing to act on.
local function cancelOutstandingQuote()
    if modern.quoteState ~= "awaiting" and modern.quoteState ~= "quoted" then return end
    if C_AuctionHouse then C_AuctionHouse.CancelCommoditiesPurchase() end
    clearQuoteFields()
end

-- ADR 0607 D6 -- the descriptor of a board row a click acts on (what the search, the
-- queue, the answer and the put-back need), and the one place the current row is dropped.
local function rowDescriptor(c)
    return { itemId = c.itemId, itemLevel = c.itemLevel, itemSuffix = c.itemSuffix,
             rowKey = c.rowKey, link = c.link }
end

local function setCurrentRow(desc)
    modern.itemId = desc.itemId
    modern.rowKey = desc.rowKey
    modern.row = desc
end

local function clearCurrentRow()
    modern.itemId = nil
    modern.rowKey = nil
    modern.row = nil
end

-- Shared by a live click and the queued click's own flush on
-- AUCTION_HOUSE_THROTTLED_SYSTEM_READY (ADR 0322 R8) -- arms the row `desc` and sends
-- its search. R9: separateOwnerItems is ALWAYS false, the value the client's own UI
-- sends -- a row's kind (commodity/item) is unknown until the answer names it, so
-- the argument can never differ by kind.
local function startModernSearch(desc)
    modern.notReady = false
    modern.searchTimedOut = false
    modern.priceChangedNotice = false
    modern.removedNotice = nil
    setCurrentRow(desc)
    setModernSelection(desc.rowKey)
    modern.kind = nil
    modern.tiers = nil
    modern.itemArmed = nil
    modern.itemReason = nil
    -- ADR 0607 D5 -- the search is for the row's own item key, the one the auction house
    -- itself hands back from a browse.
    modern.itemKey = C_AuctionHouse.MakeItemKey(desc.itemId, desc.itemLevel, desc.itemSuffix)
    modern.searchInFlight = true
    C_AuctionHouse.SendSearchQuery(modern.itemKey, {}, false)
    -- ADR 0477 -- a search with no answer in 10 seconds is dropped, so the row can
    -- be clicked again. The timer drops only the search it was armed for.
    modern.searchSeq = modern.searchSeq + 1
    local seq = modern.searchSeq
    C_Timer.After(10, function()
        if not modern.searchInFlight or modern.searchSeq ~= seq then return end
        modern.searchInFlight = false
        clearCurrentRow()
        clearSelection()
        modern.itemKey = nil
        modern.kind = nil
        modern.tiers = nil
        modern.itemArmed = nil
        modern.itemReason = nil
        modern.notReady = false  -- a refused second click's report yields to the timeout's
        modern.searchTimedOut = true
        refreshWindow()
    end)
end

-- R10 -- "the row is the button: click, buy, click, buy". A row's FIRST click
-- (or any click while its row is not yet current) takes that row's own first step
-- (a search, or -- R10 item 4 -- a direct commodity Start for a KNOWN commodity
-- kind); every FURTHER click on the SAME row, once its results are current, buys
-- or advances the quote directly through executeModern() -- the SAME judgment
-- Execute()/the Buy button already perform, never a second copy of it. Clicking a
-- DIFFERENT row retargets this arm onto it, cancelling a pending quote exactly
-- once first.
local function onRowClickModern(i, button)
    if button == "RightButton" then
        cancelOutstandingQuote()
        clearCurrentRow()
        clearSelection()
        modern.kind = nil
        modern.tiers = nil
        modern.itemArmed = nil
        modern.itemReason = nil
        modern.itemKey = nil
        modern.searchInFlight = false
        modern.searchSeq = modern.searchSeq + 1
        modern.searchTimedOut = false
        modern.notReady = false
        modern.priceChangedNotice = false
        modern.removedNotice = nil
        modern.queued = nil
        refreshWindow()
        return
    end

    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[i]
    if not c then
        cancelOutstandingQuote()
        return
    end

    -- R10 bullets 1-3: the SAME row, already current (a resolved kind, not
    -- mid-search, nothing queued) -- a further click buys/advances the quote
    -- directly, never searching again and never cancelling the very quote this
    -- click means to advance.
    if modern.rowKey == c.rowKey and modern.kind ~= nil
            and not modern.searchInFlight and modern.queued == nil then
        executeModern()
        return
    end

    -- Any other click (a different row, or this one still mid-search/queued)
    -- retargets this arm: a pending quote cancels exactly once (D4b) before the
    -- row takes its own first step.
    cancelOutstandingQuote()

    -- R4 (unchanged): a search already in flight refuses a further click outright
    -- -- there is no later event to flush a QUEUED click against here, only the
    -- in-flight search's own answer, so queuing would never be flushed.
    if modern.searchInFlight then
        modern.notReady = true
        refreshWindow()
        return
    end

    -- R10 item 4: a row with a KNOWN commodity kind skips the search entirely and
    -- starts the purchase straight from the scan's own profitable units (D4a),
    -- through the SAME commodity-start step executeModern() already performs --
    -- the single staged listing's own (per-unit price, unit count) stands in for
    -- the live price tiers a search answer would otherwise carry.
    if itemKind[c.itemId] == true then
        modern.notReady = false
        modern.priceChangedNotice = false
        modern.removedNotice = nil
        modern.queued = nil
        setCurrentRow(rowDescriptor(c))
        setModernSelection(c.rowKey)
        modern.kind = "commodity"
        modern.tiers = { { unitPrice = c.buyoutTotal, quantity = c.quantity } }
        modern.itemArmed = nil
        modern.itemReason = nil
        modern.itemKey = nil
        modern.searchInFlight = false
        executeModern()
        return
    end

    -- Every other row (a known-false kind, or still unknown) takes the item
    -- path's first step: search, exactly as R1/R4/R8 already provide. A row whose
    -- kind is still unknown learns it from this very search's own answer.
    if not C_AuctionHouse.IsThrottledMessageSystemReady() then
        modern.notReady = false
        modern.queued = rowDescriptor(c)
        setModernSelection(c.rowKey)
        refreshWindow()
        return
    end

    modern.queued = nil
    startModernSearch(rowDescriptor(c))
    refreshWindow()
end

-- ADR 0322 R8 -- flush a queued click's search once the throttle reports ready. A
-- stray/duplicate READY event with nothing queued (or a search already somehow in
-- flight) is a no-op.
local function onThrottleReady()
    if modern.queued == nil then return end
    if modern.searchInFlight then return end
    if not C_AuctionHouse.IsThrottledMessageSystemReady() then return end
    local desc = modern.queued
    modern.queued = nil
    startModernSearch(desc)
    refreshWindow()
end

-- ADR 0322 R10 item 4 -- the item whose `GetItemKeyInfo` answered nil at the last
-- restage has now loaded; re-read it and fill in `itemKind`. A row still unknown
-- (the event naming an item this board doesn't hold, or the client's own answer
-- still nil) is left untouched -- there is nothing further to learn here until the
-- next restage tries again.
local function onItemKeyItemInfoReceived(itemID)
    local info = C_AuctionHouse.GetItemKeyInfo(C_AuctionHouse.MakeItemKey(itemID))
    if info ~= nil then
        itemKind[itemID] = info.isCommodity and true or false
    end
end

-- R1, extended by R10 -- the shared guard the commodity and item answer handlers
-- below both open with: an answer matching the CURRENT row's own item id is read
-- when either this is the first answer to an in-flight search (`searchInFlight`),
-- or the row has no answer standing at all (`kind == nil`, R10's own post-buy case:
-- a landed row-click buy resets `kind` to nil while leaving `itemId` armed, so the
-- client's own follow-up push to that still-open search is read as a fresh live
-- update rather than a stray duplicate). A repeat of an ALREADY-answered search
-- (fires twice, measured) or an answer naming a different item is ignored outright.
local function beginModernAnswer(itemID, kind)
    if itemID ~= modern.itemId then return false end
    if modern.kind ~= nil and not modern.searchInFlight then return false end
    modern.searchInFlight = false
    modern.kind = kind
    return true
end

local function onCommoditySearchResultsUpdated(itemID)
    if not beginModernAnswer(itemID, "commodity") then return end
    local rowKey = modern.rowKey
    modern.itemArmed = nil
    local n = C_AuctionHouse.GetNumCommoditySearchResults(itemID)
    local tiers = {}
    for i = 1, n do
        local r = C_AuctionHouse.GetCommoditySearchResultInfo(itemID, i)
        -- ADR 0322 R9 -- a tier carrying the operator's own (or account-wide) stock
        -- is excluded from D4a's quantity/price computation entirely, never merely
        -- deprioritized: it is not this addon's to buy out from under itself.
        if r and not r.containsOwnerItem and not r.containsAccountItem then
            tiers[#tiers + 1] = { unitPrice = r.unitPrice, quantity = r.quantity }
        end
    end
    modern.tiers = tiers

    -- ADR 0323 R8 -- a live answer with no profitable tier at all (bought out, or
    -- priced up since the scan) retires the row outright; capped-to-zero by
    -- gold alone (computeCommodityPlan's "money" reason) leaves the row in place with
    -- its existing limit line.
    local _, _, reason = computeCommodityPlan(itemID, tiers)
    if reason == "no profit" then
        removeModernRow(rowKey)
        recordGone(rowKey)
    else
        clearGone(rowKey)
    end
    refreshWindow()
end

-- D4d, corrected by ADR 0322 R6 (measured: an item search result is a GROUP of
-- identical one-auction listings -- `buyoutAmount` is ONE auction's buyout,
-- `quantity` counts units across the whole group, never one auction's own units).
-- So the margin check below is judged on ONE auction, never scaled by the
-- group's `quantity`: a non-stacking item's auction is one unit, and a stacking
-- item's own per-auction unit count is unmeasured, so EVERY item's margin is judged
-- on a single unit -- `buyout < vendorPrice` -- the cautious formula for either case.
-- The window never checks the bags (ADR 0476): the client refuses a buy that does
-- not fit.
-- Pick the live result with the greatest one-auction margin that clears every
-- rail; `nil` when none qualifies, with `itemReason` naming the closest-to-a-buy
-- rail any result hit (R5's existing ranked-reason discipline, reused).
local function onItemSearchResultsUpdated(itemKey)
    -- ADR 0607 D5 -- read only when the answer names the row's own item key in all four
    -- fields (an absent species counts as 0); any other answer is ignored.
    if type(itemKey) ~= "table" or type(modern.itemKey) ~= "table" then return end
    local want = modern.itemKey
    if (itemKey.itemID or 0) ~= (want.itemID or 0)
            or (itemKey.itemLevel or 0) ~= (want.itemLevel or 0)
            or (itemKey.itemSuffix or 0) ~= (want.itemSuffix or 0)
            or (itemKey.battlePetSpeciesID or 0) ~= (want.battlePetSpeciesID or 0) then
        return
    end
    local itemID = itemKey.itemID
    if not beginModernAnswer(itemID, "item") then return end
    local rowDesc = modern.row
    modern.tiers = nil

    local vendorPrice = MarketScanner.GetVendorPrice(itemID)
    local money = GetMoney and GetMoney() or 0
    local n = C_AuctionHouse.GetNumItemSearchResults(modern.itemKey)
    local best, bestMargin, reason, reasonRank = nil, nil, nil, 0
    for i = 1, n do
        local r = C_AuctionHouse.GetItemSearchResultInfo(modern.itemKey, i)
        -- ADR 0322 R9 -- the client refuses "You can't buy your own auction": a
        -- result carrying the operator's own (or account-wide) stock is never
        -- buyable, excluded here before any rail below ever judges it.
        if r and not r.containsOwnerItem and not r.containsAccountItem then
            local buyout = r.buyoutAmount
            if not buyout or buyout <= 0 then
                if REASON_RANK["no buyout"] > reasonRank then
                    reason, reasonRank = "no buyout", REASON_RANK["no buyout"]
                end
            elseif not vendorPrice or buyout >= vendorPrice then
                if REASON_RANK["below margin"] > reasonRank then
                    reason, reasonRank = "below margin", REASON_RANK["below margin"]
                end
            elseif money < buyout then
                if REASON_RANK["unaffordable"] > reasonRank then
                    reason, reasonRank = "unaffordable", REASON_RANK["unaffordable"]
                end
            else
                local margin = vendorPrice - buyout
                if not bestMargin or margin > bestMargin then
                    best = { auctionID = r.auctionID, buyoutAmount = buyout,
                              quantity = r.quantity or 1 }
                    bestMargin = margin
                end
            end
        end
    end
    modern.itemArmed = best
    modern.itemReason = best and nil or reason
    -- ADR 0323 R8 -- no profitable result at all (bought out, priced up, or every
    -- listing failed on margin/no-buyout) retires the row outright; an answer whose
    -- only failure is gold ("unaffordable") leaves the row in place with its reason.
    if not best and reason ~= "unaffordable" then
        removeModernRow(modern.rowKey)
        recordGone(modern.rowKey)
    else
        -- ADR 0322 R10 -- a profitable live result puts the row back if an earlier
        -- click on this same (still current) item already retired it.
        ensureModernItemRow(rowDesc, best)
    end
    refreshWindow()
end

-- D4b -- the quote event carries NO item/quantity identity at all (measured): it is
-- read only while a quote is genuinely `awaiting`, and a repeat (or one landing
-- after a cancel already cleared the state) is ignored outright.
--
-- ADR 0456 D1 -- the landing judges the quote on the item's LIVE vendor price (0323
-- R9.2): not below price times quantity (equality is unprofitable) cancels it and
-- removes the row with no press; an unanswered live price cancels it and leaves the row,
-- since the market said nothing.
local function onCommodityPriceUpdated(unitPrice, totalPrice)
    if modern.quoteState ~= "awaiting" then return end
    local itemId, qty = modern.quoteItemId, modern.quoteQty
    local rowKey = modern.quoteRowKey
    local live = MarketScanner.GetLiveVendorPrice(itemId)
    if live == nil then
        C_AuctionHouse.CancelCommoditiesPurchase()
        clearQuoteFields()
        modern.priceChangedNotice = true
        refreshWindow()
        return
    end
    if totalPrice < live * qty then
        modern.quoteTotal = totalPrice
        modern.quoteState = "quoted"
        refreshWindow()
        return
    end
    C_AuctionHouse.CancelCommoditiesPurchase()
    clearQuoteFields()
    removeModernRow(rowKey)
    recordGone(rowKey)
    modern.removedNotice = {
        name = itemNameFromLink(modern.row and modern.row.link
            or MarketScanner.GetItemLink(itemId)) or "",
        qty = qty, total = totalPrice }
    clearCurrentRow()
    modern.kind = nil
    modern.tiers = nil
    refreshWindow()
end

-- D4b, the happy path's own tail -- only a `confirmed` quote (this addon's own
-- Confirm just sent) ever retires a row here; a stray/duplicate event is a no-op.
local function onCommodityPurchaseSucceeded()
    if modern.quoteState ~= "confirmed" then return end
    AuctionFlipper.lastAction = { ok = true, itemId = modern.quoteItemId,
                                  quantity = modern.quoteQty, totalPrice = modern.quoteTotal }
    -- ADR 0456 D3/R4 -- the confirmed units come off the board and into the record
    -- only under the scan the buy was sent under; a restage from another scan is
    -- ground truth and already reflects them.
    if modern.quoteScanTs == AuctionFlipper.stagedScanTs then
        retireModernRow(modern.quoteRowKey, modern.quoteQty)
        recordBought(modern.quoteRowKey, modern.quoteQty, modern.quoteScanTs)
    end
    clearQuoteFields()
    clearCurrentRow()
    modern.kind = nil
    modern.tiers = nil
    refreshWindow()
end

-- ADR 0456 D2/R3 -- the server confirmed the buyout PlaceBid was sent for. R8: an item
-- buy removes ONE auction's units -- an item search result's own `quantity` is the
-- GROUP's total across several identical auctions (D4d above) -- so the board
-- decrements by 1. A completion with no pending entry for its id, or a repeat, retires
-- nothing.
local function onItemPurchaseCompleted(auctionID)
    for i, p in ipairs(modern.pending) do
        if p.auctionID == auctionID then
            table.remove(modern.pending, i)
            if p.scanTs == AuctionFlipper.stagedScanTs then
                retireModernRow(p.rowKey, 1)
                recordBought(p.rowKey, 1, p.scanTs)
            end
            refreshWindow()
            return
        end
    end
end

-- ADR 0456 D2/R3 -- the server refused a buyout (the event names no auction): the
-- oldest pending one is dropped with nothing retired.
local function onItemPurchaseError()
    table.remove(modern.pending, 1)
end

-- Execute()'s own modern-arm body (ADR 0322 D4/D4a/D4b/D4c/D4d) -- branches on
-- whatever the LAST answer named (searching still in flight wins over either kind,
-- since neither can be trusted yet), then on that kind's own two/one-press flow.
executeModern = function()
    if modern.searchInFlight then
        AuctionFlipper.lastAction = { ok = false, reason = "searching" }
        refreshWindow()
        return
    end

    if modern.kind == "item" then
        if not modern.itemArmed then
            -- ADR 0322 R6 -- only "unaffordable" gets a granular,
            -- itemId-bearing reason (reusing this file's own REASON_RANK
            -- vocabulary); every other cause ("below margin", "no buyout", or no
            -- live results at all) keeps the existing generic "nothing armed",
            -- unchanged from before R6.
            if modern.itemReason == "unaffordable" then
                AuctionFlipper.lastAction = { ok = false, reason = modern.itemReason,
                                              itemId = modern.itemId }
            else
                AuctionFlipper.lastAction = { ok = false, reason = "nothing armed" }
            end
            refreshWindow()
            return
        end

        -- ADR 0323 R9.2 -- re-read the vendor price LIVE at the press: a stored
        -- (catalog) price is never enough on its own to spend gold. An absent
        -- answer, or one that no longer clears margin against this auction's own
        -- buyout, refuses the buy outright -- never a substitute PlaceBid.
        local liveVendorPrice = MarketScanner.GetLiveVendorPrice(modern.itemId)
        if liveVendorPrice == nil or modern.itemArmed.buyoutAmount >= liveVendorPrice then
            AuctionFlipper.lastAction = { ok = false, reason = "vendor price changed",
                                          itemId = modern.itemId }
            modern.itemArmed = nil
            modern.itemReason = "vendor price changed"
            modern.priceChangedNotice = true
            refreshWindow()
            return
        end

        C_AuctionHouse.PlaceBid(modern.itemArmed.auctionID, modern.itemArmed.buyoutAmount)
        AuctionFlipper.lastAction = { ok = true, itemId = modern.itemId,
                                      quantity = modern.itemArmed.quantity,
                                      totalPrice = modern.itemArmed.buyoutAmount }
        -- ADR 0456 D2/R3 -- the unit leaves the board when the server CONFIRMS the
        -- buyout (AUCTION_HOUSE_PURCHASE_COMPLETED, onItemPurchaseCompleted below),
        -- not at this call; the pending buyout is kept by auction id.
        modern.pending[#modern.pending + 1] = { auctionID = modern.itemArmed.auctionID,
            itemId = modern.itemId, rowKey = modern.rowKey,
            scanTs = AuctionFlipper.stagedScanTs }
        modern.kind = nil
        modern.itemArmed = nil
        modern.itemReason = nil
        -- ADR 0322 R10 -- `itemKey`/`itemId` deliberately survive this reset: the
        -- client's own search for this item is still open, and a further live
        -- answer for it (no addon-sent SendSearchQuery) must still be readable by
        -- beginModernAnswer()/onItemSearchResultsUpdated. Cleared only by a click
        -- on a different row (startModernSearch overwrites it) or a right-click.
        refreshWindow()
        return
    end

    if modern.kind == "commodity" then
        if modern.quoteState == "none" then
            -- D4a: recomputed LIVE, not the count the answer landed with -- money may
            -- have moved since.
            local q, unitPrice, reason = computeCommodityPlan(modern.itemId, modern.tiers)
            if not q or q == 0 then
                AuctionFlipper.lastAction = { ok = false, reason = reason or "no profit",
                                              itemId = modern.itemId }
                refreshWindow()
                return
            end
            C_AuctionHouse.StartCommoditiesPurchase(modern.itemId, q, unitPrice)
            modern.quoteState = "awaiting"
            modern.quoteItemId = modern.itemId
            modern.quoteRowKey = modern.rowKey
            modern.quoteQty = q
            modern.quoteUnitPrice = unitPrice
            modern.quoteTotal = nil
            modern.quoteScanTs = AuctionFlipper.stagedScanTs
            refreshWindow()
            return
        elseif modern.quoteState == "awaiting" then
            AuctionFlipper.lastAction = { ok = false, reason = "waiting for the quote" }
            refreshWindow()
            return
        elseif modern.quoteState == "quoted" then
            -- D4c: the STRICT inequality -- equal or above cancels and reports
            -- unprofitable, never a silent drop. ADR 0323 R9.2 -- the confirm press
            -- itself re-reads the vendor price LIVE, never the catalog's (possibly
            -- stale) figure, to decide whether to spend; the catalog price is kept
            -- ONLY to tell a genuine vendor-price move apart from a quote that was
            -- unprofitable from the start (that case keeps its existing
            -- "unprofitable" reason, unchanged by this ADR).
            local liveVendorPrice = MarketScanner.GetLiveVendorPrice(modern.quoteItemId)
            local catalogVendorPrice = MarketScanner.GetVendorPrice(modern.quoteItemId) or 0
            local priceMoved = liveVendorPrice == nil or liveVendorPrice ~= catalogVendorPrice
            local effectivePrice = liveVendorPrice or 0
            local profitable = modern.quoteTotal < effectivePrice * modern.quoteQty
            if profitable then
                C_AuctionHouse.ConfirmCommoditiesPurchase(modern.quoteItemId, modern.quoteQty)
                modern.quoteState = "confirmed"
            else
                C_AuctionHouse.CancelCommoditiesPurchase()
                AuctionFlipper.lastAction = {
                    ok = false,
                    reason = priceMoved and "vendor price changed" or "unprofitable",
                    itemId = modern.quoteItemId,
                    quantity = modern.quoteQty,
                    totalPrice = modern.quoteTotal }
                if priceMoved then modern.priceChangedNotice = true end
                modern.quoteState = "none"
                modern.quoteItemId = nil
                modern.quoteRowKey = nil
                modern.quoteQty = nil
                modern.quoteUnitPrice = nil
                modern.quoteTotal = nil
            end
            refreshWindow()
            return
        end
        -- `confirmed`: already sent to the server, nothing further a press can do.
        AuctionFlipper.lastAction = { ok = false, reason = "waiting for the quote" }
        refreshWindow()
        return
    end

    AuctionFlipper.lastAction = { ok = false, reason = "nothing armed" }
    refreshWindow()
end

-- OnRowClick() -- the row widget's OnClick target (ADR 0306 D1/D2/D3, D1/D2 amended
-- by ADR 0318). `button` is read straight off the real click (nil/"LeftButton" for
-- the ordinary case) since `Click()` defaults it, matching the WoW client's own
-- OnClick(self, button, ...) signature.
function AuctionFlipper.OnRowClick(i, button)
    button = button or "LeftButton"

    -- ADR 0322 D1 -- arm selection by existence of `C_AuctionHouse`: the modern arm
    -- owns row clicks entirely on that client (R1/R4), never falling through to any
    -- of the legacy branches below.
    if C_AuctionHouse then
        onRowClickModern(i, button)
        return
    end

    -- ADR 0318 D2 -- right-click clears WHATEVER selection exists, regardless of
    -- which row was right-clicked. Deliberately NOT narrowed to "right-click the
    -- SELECTED row": that would make the gesture's meaning depend on hitting the row
    -- already marked, leaving an operator who right-clicks the wrong row wondering
    -- why nothing happened. clearSelection() is already idempotent, so this is a safe
    -- no-op with nothing selected, and it is checked before the empty-slot lookup
    -- below on purpose -- a right-click needs no candidate row to act on at all.
    if button == "RightButton" then
        clearSelection()
        refreshWindow()
        return
    end

    -- 1. nil (an empty slot, or an out-of-range visual row that was never even
    -- assigned a boardIndex) / an empty board all collapse to the SAME lookup: a safe
    -- no-op with no side effects at all.
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[i]
    if not c then return end

    -- 2. Re-clicking the ALREADY-selected row (ADR 0318 D1, superseding 0306's
    -- toggle-off -- right-click now owns that gesture, see D2 above). What a left
    -- re-click does depends on where the search for THIS row currently stands:
    if i == AuctionFlipper.selectedIndex then
        if findLiveIndex(c) then
            -- Already `ready`: a press buys it right now, so there is nothing left
            -- to search for, and searching anyway would break 0306 D2's rule that a
            -- click searches only when it must. A no-op, no query.
            return
        end
        if AuctionFlipper.searchExhausted then
            -- ADR 0318 D6 -- the result set is LIVE and can change while the
            -- operator works, so a deliberate re-click always asks again from the
            -- top rather than staying stuck on a verdict that may already be stale.
            sendSearchQuery(c, i, 0)
        else
            -- Still searching, not yet exhausted: advance exactly one page, tied to
            -- this one click and no other (ADR 0318 D1) -- the addon itself never
            -- advances a page on its own.
            sendSearchQuery(c, i, (AuctionFlipper.searchPage or 0) + 1)
        end
        return
    end

    -- 3. THE CHEAP BRANCH (ADR 0306 D2), checked BEFORE the scan guard below on
    -- purpose: if the row is already sitting in the live "list" browse it can be
    -- armed for free, so a scan in flight must never be able to block something that
    -- needs no query at all. Selecting a DIFFERENT row is one of D8's two page-cursor
    -- reset triggers, so armSelection() (page 0, no total/exhausted carried over)
    -- runs even though no query follows.
    if findLiveIndex(c) then
        armSelection(i, 0)
        refreshWindow()
        return
    end

    -- 4/5. A genuinely new selection: the gated, sorted, page-0 search below (ADR
    -- 0318 D3/D7). Deliberately NOT preceded by clearSelection() here -- Ruling 1/D7
    -- require a REFUSAL to change no other state, and this row may still be refused
    -- by the guard inside sendSearchQuery(); pre-clearing would wipe out a perfectly
    -- valid EXISTING selection (a different, already-live row) on a click that never
    -- actually searched anything. sendSearchQuery() already sets selectedIndex/
    -- searchPage/searchTotal/searchExhausted atomically, and ONLY on success (D8's
    -- "page cursor starts fresh" falls out of its own page-0 branch), so a refusal
    -- here leaves whatever was selected before completely untouched.
    sendSearchQuery(c, i, 0)
end

-- SelectionState() (ADR 0306 D6, extended by ADR 0318 D5) -- PURE: reads no globals
-- but AuctionDB/the live browse via findLiveIndex, and asserts no state of its own.
-- Exactly one of the five states is always true, in priority order: a refused
-- click's report flag wins first (Ruling 1 -- it is orthogonal to selectedIndex, so
-- it must be checked independently of whether one happens to be set), then "nothing
-- selected", then whether the selected row is CURRENTLY live (recomputed fresh,
-- never cached). A LIVE MATCH IS CHECKED BEFORE `exhausted` -- D5 defines exhaustion
-- as "known absent", so evidence of presence overrules a stale walk: the result set
-- is live, and reporting a row the operator can see and buy as "not in the auction
-- house" would be the same lie in the opposite direction. Only once neither applies
-- does the stateful `searchExhausted` flag (set by onAuctionItemListUpdate below) get
-- to answer; otherwise this falls through to "searching" (0306 Ruling 5's original
-- "no terminal not-found state" now genuinely terminates via `exhausted`, rather than
-- looping forever, once paging makes absence knowable).
function AuctionFlipper.SelectionState()
    if AuctionFlipper.searchRefused then return "refused" end
    local idx = AuctionFlipper.selectedIndex
    if idx == nil then return "none" end
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[idx]
    if c and findLiveIndex(c) then return "ready" end
    if AuctionFlipper.searchExhausted then return "exhausted" end
    return "searching"
end

-- ── the scan-progress summary line (ADR 0323 R6) ────────────────────────────────
--
-- `formatThousands`/`pluralize` are the ONE helper each for the two small text jobs
-- the summary line needs across its three counts (listings/items/flips) plus the
-- "needs more gold" verb agreement -- never a fourth inline copy of either job.

local function formatThousands(n)
    local s = tostring(math.floor(n))
    local reversed = s:reverse():gsub("(%d%d%d)", "%1,"):reverse()
    return (reversed:gsub("^,", ""))
end

local function pluralize(n, singular, plural)
    if n == 1 then return singular end
    return plural
end

-- Pure over the counts Stage() already tallies in its own single pass (never a
-- second walk over the catalog at render time). `flipCount` is `#staged`'s own
-- count; `unaffordableCount` is how many items R5's own ranked rejection reason
-- named "unaffordable" -- the ONLY rejection reason this line calls out by name,
-- per the operator's ruling.
local function formatScanSummary(totalListings, totalItems, flipCount, unaffordableCount)
    local prefix = formatThousands(totalListings) .. " "
        .. pluralize(totalListings, "listing", "listings") .. ", "
        .. formatThousands(totalItems) .. " " .. pluralize(totalItems, "item", "items")
        .. ". "
    if flipCount > 0 then
        return prefix .. formatThousands(flipCount) .. " "
            .. pluralize(flipCount, "flip", "flips") .. "."
    end
    if unaffordableCount > 0 then
        return prefix .. "No flips you can afford (" .. formatThousands(unaffordableCount)
            .. " " .. pluralize(unaffordableCount, "needs more gold", "need more gold") .. ")."
    end
    return prefix .. "No flips in this scan."
end

-- Writes the summary FontString when it exists (modern arm only -- Era's window
-- never builds `window.scanSummaryText`, D1's own guard at buildWindow()). A no-op
-- everywhere else, same idiom as RepaintScanAge's own window/FontString guard.
setScanSummaryText = function(text)
    scanSummaryBase = text
    renderScanSummary()
end

-- Stage() -- pure over the foundation's in-memory scan (D5), issues NO query (D3).
-- Reads ONLY `MarketScanner.*` (ADR 0323 D1.7) -- never AHDB or MarketScannerDB
-- directly, on either client.
--
-- `quiet` (D10): when Stage() is driven by an AUTOMATIC trigger (AUCTION_HOUSE_SHOW
-- itself, or a restage from the foundation's after-scan callback) having no scan yet
-- is an ordinary startup state, not something to report, so the "no AHDB scan
-- available" message is suppressed. The manual /flip entry point always calls Stage()
-- with no argument (quiet is nil, i.e. vocal): the operator asked and deserves to know
-- why nothing happened.
function AuctionFlipper.Stage(quiet)
    AuctionFlipper.candidates = {}
    AuctionFlipper.rejected = {}
    -- ADR 0472 R4 -- rebuilt by every Stage(), never accumulated.
    AuctionFlipper.unaffordable = {}
    AuctionFlipper.buyableIndex = nil
    AuctionFlipper.ready = false
    -- ADR 0306 Ruling 2 -- EVERY Stage() clears the selection, including a restage
    -- from the exact same scan/ladder: a same-scan restage after a purchase shifts
    -- every remaining row's index, so a selection surviving it can silently come to
    -- mean a completely different listing. "Only a restage from a fresh sweep clears
    -- it" (D5's literal wording) is overruled by D5's OWN stated rationale -- a
    -- selection outliving the board it indexes into is a stale pointer, full stop.
    clearSelection()
    -- ADR 0322 D4b -- a restage is one of the three things that cancel an
    -- outstanding commodity quote (the other two are a row click and
    -- AUCTION_HOUSE_CLOSED, both below). A no-op on Era (quoteState never leaves
    -- "none" there) and on the modern client whenever nothing is outstanding.
    cancelOutstandingQuote()
    -- ADR 0323 R8 -- a restage clears any pending click outcome (the last answer's
    -- kind/tiers/armed result/reason): the next paint reflects the fresh scan, never
    -- a verdict from before it landed. `itemId`/`itemKey`/`searchInFlight` are left
    -- alone -- a search still in flight when a restage lands must still be matched
    -- to its own answer by beginModernAnswer() when it arrives.
    modern.kind = nil
    modern.tiers = nil
    modern.itemArmed = nil
    modern.itemReason = nil
    modern.priceChangedNotice = false
    modern.searchTimedOut = false
    modern.removedNotice = nil

    -- D5's scan state covers both the "AHDB/its accessor is missing entirely" and the
    -- "no scan has landed yet" cases alike (the foundation's own D2/D6 fail-loud rail)
    -- -- there is nothing further for this file to distinguish, since it never reads
    -- AuctionDB itself.
    local scanState = MarketScanner.GetScanState()
    local realmMismatch = scanState.state == "other_realm"

    -- ADR 0291 D15 -- the age is the SCAN's, captured HERE (never re-read live at
    -- render time): if a newer sweep lands before the next restage, the board's rows
    -- are still the older sweep's, and reporting the newer timestamp would understate
    -- how stale they actually are. stagedScanTs stays nil for every state but "ok" --
    -- a populated-but-never-rendered timestamp is a trap.
    AuctionFlipper.stagedScanState = scanState.state
    AuctionFlipper.stagedScanTs = (scanState.state == "ok") and scanState.ts or nil

    if scanState.state == "no_scan" then
        if not quiet then
            addMessage("AuctionFlipper: no AHDB scan available to stage from.")
        end
        setScanSummaryText("")
        refreshUnaffordableSection()
        return
    end

    -- A fresh sweep is ground truth: it already reflects whatever was bought, so the
    -- retirement records go with the stale data they were compensating for.
    if scanState.ts ~= consumedScanTs then
        consumed, consumedScanTs = {}, scanState.ts
    end
    local budget = {}
    for k, v in pairs(consumed) do budget[k] = v end

    -- ADR 0456 D3/R5 -- the modern arm's remembered verdicts about THIS scan. A
    -- record for any other scan, realm or faction is discarded before staging (a
    -- newer scan already reflects what was bought and taken); one that is not the
    -- expected shape is no record.
    local rememberedBought, rememberedGone = {}, {}
    if C_AuctionHouse and scanState.state == "ok" and type(AuctionFlipperDB) == "table" then
        local realmId, faction = currentRealmFaction()
        local rec = AuctionFlipperDB.record
        if recordMatches(rec, realmId, faction, scanState.ts) then
            if type(rec.bought) == "table" then
                for itemId, units in pairs(rec.bought) do
                    if type(units) == "number" and units > 0 and units == math.floor(units) then
                        rememberedBought[itemId] = units
                    end
                end
            end
            if type(rec.gone) == "table" then
                for itemId, flag in pairs(rec.gone) do
                    if flag == true then rememberedGone[itemId] = true end
                end
            end
        else
            AuctionFlipperDB.record = nil
        end
    end

    local money = GetMoney and GetMoney() or 0
    local staged = {}
    local sortMargin = {}
    local stagedSeq = {}   -- ADR 0607 I3: equal total margins keep first-seen order
    -- ADR 0472 -- the "Can't afford" rows, their sort keys and first-seen catalog order
    -- (R3: equal totals keep scan order), all from this same pass and the same `money`.
    local unaffordable, unaffordSort, unaffordSeq = {}, {}, {}
    -- ADR 0323 R6 -- the summary line's raw counts, tallied in this SAME pass (never a
    -- second walk over the catalog): every listing the latest scan actually holds for
    -- an item, and how many distinct items hold at least one.
    local totalListings, totalItems, unaffordableCount = 0, 0, 0

    -- The item UNIVERSE comes from the foundation's own catalog (D5), never a scan
    -- entry's `items` field (no such concept exists any more) -- identity is always
    -- the numeric item id, never AHDB's v4key.
    local itemIds = MarketScanner.GetItemIds()
    for _, itemId in ipairs(itemIds) do
        local itemLink = MarketScanner.GetItemLink(itemId)
        if itemLink then
            if realmMismatch then
                AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                    { itemId = itemId, reason = "scan realm mismatch" }
            else
                local listings = MarketScanner.GetListings(itemId)
                local listingCount = (type(listings) == "table") and #listings or 0
                if listingCount > 0 then
                    totalListings = totalListings + listingCount
                    totalItems = totalItems + 1
                end

                -- ADR 0323 R9.2 -- the modern arm judges margin against the
                -- client's CURRENT answer, never the recorded catalog (which this
                -- scan's own catalog rewrite, R9.1, may not have touched at all --
                -- the client can reprice an item with no rescan in between). Era is
                -- unaffected: its vendor prices come from AHDB's own catalog, which
                -- this file never had a live counterpart for.
                local vendorPrice
                if C_AuctionHouse then
                    vendorPrice = MarketScanner.GetLiveVendorPrice(itemId)
                else
                    vendorPrice = MarketScanner.GetVendorPrice(itemId)
                end
                if not vendorPrice then
                    AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                        { itemId = itemId, reason = "no vendor price" }
                else
                    local itemRows, reason, shortRows =
                        evaluateItemListings(itemId, itemLink, vendorPrice, money, budget)
                    if itemRows then
                        -- ADR 0607 D1 -- the modern arm boards ONE row per auction house
                        -- item key (ADR 0323 R7's grouping, per variant); Era keeps its
                        -- existing per-listing rows unchanged.
                        if C_AuctionHouse then
                            for _, group in ipairs(splitRowsByKey(itemRows)) do
                                local row = applyRememberedVerdicts(
                                    groupItemRowsForModernBoard(group), group[1].rowKey,
                                    rememberedGone, rememberedBought, sortMargin)
                                if row then
                                    staged[#staged + 1] = row
                                    stagedSeq[row] = #staged
                                end
                            end
                        else
                            for _, row in ipairs(itemRows) do staged[#staged + 1] = row end
                        end
                    elseif reason then
                        AuctionFlipper.rejected[#AuctionFlipper.rejected + 1] =
                            { itemId = itemId, reason = reason }
                    end
                    if C_AuctionHouse then
                        -- ADR 0472 D1/R1/R2 + 0607 I6 -- each variant whose margin-passing
                        -- listings are all unaffordable is its own "Can't afford" row,
                        -- built as a flips row is, with the same remembered verdicts.
                        for _, group in ipairs(splitRowsByKey(shortRows or {})) do
                            unaffordableCount = unaffordableCount + 1
                            local row = applyRememberedVerdicts(
                                groupItemRowsForModernBoard(group), group[1].rowKey,
                                rememberedGone, rememberedBought, unaffordSort)
                            if row then
                                row.goldShort = cheapestHeldListing(row).buyoutTotal - money
                                unaffordable[#unaffordable + 1] = row
                                unaffordSeq[row] = #unaffordable
                            end
                        end
                    elseif reason == "unaffordable" then
                        unaffordableCount = unaffordableCount + 1
                    end
                end
            end
        end
    end

    -- ADR 0323 R7 -- sort by the ITEM's total margin where one is known (the
    -- modern arm's grouped rows); a legacy per-listing row carries no
    -- `totalMargin` at all, so it falls back to its own `listingMargin`, exactly
    -- the pre-R7 order.
    table.sort(staged, function(x, y)
        local kx = sortMargin[x] or x.totalMargin or x.listingMargin
        local ky = sortMargin[y] or y.totalMargin or y.listingMargin
        if kx ~= ky then return kx > ky end
        return (stagedSeq[x] or 0) < (stagedSeq[y] or 0)
    end)
    AuctionFlipper.candidates = staged
    table.sort(unaffordable, function(x, y)
        local kx = unaffordSort[x] or x.totalMargin
        local ky = unaffordSort[y] or y.totalMargin
        if kx ~= ky then
            return kx > ky
        end
        return unaffordSeq[x] < unaffordSeq[y]
    end)
    AuctionFlipper.unaffordable = unaffordable

    -- ADR 0322 R10 item 4 -- after each restage, resolve every board row's kind
    -- (commodity or item) so a click on it can skip the search when the kind is
    -- already known. A nil answer (item info not loaded yet) is left unresolved
    -- here and filled in later by ITEM_KEY_ITEM_INFO_RECEIVED.
    if C_AuctionHouse then
        for _, c in ipairs(staged) do
            local info = C_AuctionHouse.GetItemKeyInfo(
                C_AuctionHouse.MakeItemKey(c.itemId, c.itemLevel, c.itemSuffix))
            if info ~= nil then
                itemKind[c.itemId] = info.isCommodity and true or false
            end
        end
    end

    addMessage(string.format(
        "AuctionFlipper: staged %d candidate(s), %d rejected.",
        #staged, #AuctionFlipper.rejected))

    -- ADR 0323 R6 -- the Vendor Flips window's own summary line, under the title.
    -- Blank on a realm mismatch: those counts are another realm's scan, not this
    -- one's, and the board is already emptied for the same reason.
    if realmMismatch then
        setScanSummaryText("")
    else
        setScanSummaryText(
            formatScanSummary(totalListings, totalItems, #staged, unaffordableCount))
    end

    -- ADR 0305 D2/D3 -- compute what a press would buy RIGHT NOW from the live "list"
    -- results already held (set by AHDB's own last browse, or by nothing at all): NO
    -- query is issued to answer this.
    recomputeBuyable()

    refreshWindow()
    -- ADR 0291 D15 -- a completed sweep or /flip updates the age immediately rather
    -- than waiting for the next 1-second ticker tick.
    AuctionFlipper.RepaintScanAge()
end

-- The AUCTION_ITEM_LIST_UPDATE handler (ADR 0305 D4/D6, extended by ADR 0318 D4/D5/D9)
-- -- an incidental live-browse refresh (the operator scrolling, AHDB's own sweep
-- landing, a search answer landing, anything at all) recomputes `buyableIndex`/`ready`
-- off whatever the live "list" results now hold and repaints. With `Verify()` gone
-- there is still no query THIS addon ever waits on an answer for in order to retire a
-- row -- retiring a row here (0304's whole mechanism) remains exactly the defect ADR
-- 0305 removed, so this handler NEVER retires a listing and NEVER issues a query of
-- its own (0304's ghost must never return, even bounded).
--
-- What IS new (0318): while a selection is mid-search (not live, not yet exhausted),
-- this update is also read for `total` (D9 -- display only, reset by clearSelection()
-- alongside the page cursor) and for whether the batch this browse now holds completes
-- the LAST page (D4/D5). Skipped entirely once already exhausted -- there is nothing
-- further to learn from an incidental refresh once the flag is set, and re-deriving it
-- every time would be the auto-requery ghost in slow motion even without a query.
local function onAuctionItemListUpdate()
    recomputeBuyable()

    local idx = AuctionFlipper.selectedIndex
    if idx ~= nil and not AuctionFlipper.searchExhausted then
        local c = AuctionFlipper.candidates and AuctionFlipper.candidates[idx]
        if c and not findLiveIndex(c) then
            local batch, total = 0, nil
            if GetNumAuctionItems then batch, total = GetNumAuctionItems("list") end
            if type(total) == "number" then
                AuctionFlipper.searchTotal = total
            end
            -- ADR 0318 D4 -- page size and the last page come from the CLIENT, never
            -- a constant: `batch < NUM_AUCTION_ITEMS_PER_PAGE`, never
            -- `ceil(total/50)` math and never a literal 50. If the global is absent
            -- or not a positive number the addon CANNOT know where a page ends, so it
            -- must never claim exhaustion -- degrading to "I do not know" is correct;
            -- degrading to a false "not in the auction house" would report a listing
            -- as gone on the strength of a global we failed to read.
            local pageSize = NUM_AUCTION_ITEMS_PER_PAGE
            if type(pageSize) == "number" and pageSize > 0 and batch < pageSize then
                AuctionFlipper.searchExhausted = true
            end
        end
    end

    refreshWindow()
end

-- Execute() -- the ONLY caller of PlaceAuctionBid, reachable ONLY from the button's
-- OnClick (a real hardware event). Fully synchronous, issues NO query (ADR 0305 D1).
--
-- ADR 0306 D4/Ruling 3 -- WITH a selection, this acts on THAT row and ONLY that row:
-- a click marked it, so a press substituting a different (even walk-buyable) row
-- would buy something other than what the window promised. WITHOUT a selection,
-- 0305 D2's walk stands completely unchanged (findBuyableIndex(), the first row in
-- board order with a live match) -- a plain press with nothing ever clicked keeps
-- working exactly as it did under 0305, which is what F1 in the selection spec
-- guards.
function AuctionFlipper.Execute()
    -- ADR 0322 D1 -- arm selection by existence of `C_AuctionHouse`: buying on the
    -- modern client is this arm's own D4/D4a/D4b/D4c/D4d flow, never the legacy
    -- PlaceAuctionBid branches below.
    if C_AuctionHouse then
        executeModern()
        return
    end

    -- ADR 0323 D7 capability guard: on the modern client, buying from the legacy
    -- browse list is 0322's arm, not this file's -- `PlaceAuctionBid` is simply absent
    -- there. Refuse up front with a distinct reason, never reaching for it. Dead on
    -- the modern client (the early return above already handles it).
    if type(PlaceAuctionBid) ~= "function" then
        AuctionFlipper.lastAction = { ok = false, reason = "buying unavailable on this client" }
        addMessage("AuctionFlipper: buying from the list is not available on this client.")
        return
    end

    -- `c` is resolved exactly once per branch below (never re-indexed afterward): both
    -- branches already hold the row they just decided on, so the shared tail (from the
    -- affordability check on) reads it straight off this local rather than re-fetching
    -- `AuctionFlipper.candidates[idx]` a second time.
    local idx, index, c

    if AuctionFlipper.selectedIndex ~= nil then
        idx = AuctionFlipper.selectedIndex
        c = AuctionFlipper.candidates[idx]
        index = c and findLiveIndex(c) or nil
        if not index then
            -- Ruling 3 -- refuse, never fall back to the walk's own pick. A selected
            -- row that has dropped out of the live browse names the operator's
            -- INTENT clearly enough that silently buying a different row (even one
            -- the walk would have bought on its own) would be a surprise purchase,
            -- exactly the class of bug 0305 D5 removed from the purchase path.
            AuctionFlipper.lastAction = { ok = false, reason = "selection not live" }
            addMessage("AuctionFlipper: the marked listing is no longer in the "
                .. "auction house's browse results, refusing.")
            return
        end
    else
        idx = findBuyableIndex()
        if not idx then
            -- Ruling 2 of the synthesized 0291 red plan (unchanged by 0306) -- the
            -- refusal is about the BOARD, not a row: no itemId/quantity/totalPrice is
            -- attached, because naming one would imply evidence this addon no longer
            -- gathers. Deliberately does NOT restage (unlike the unaffordable rail
            -- below): the rule is "changes no state at all", and 0291 D7's restage
            -- exists because the GOLD changed for every row, which does not apply to
            -- a refusal that names no row and no cause other than "the board and the
            -- live browse don't currently agree".
            AuctionFlipper.lastAction = { ok = false, reason = "no match" }
            addMessage("AuctionFlipper: no staged row matches what the auction house "
                .. "currently shows. A fresh scan or browse will change that.")
            return
        end
        c = AuctionFlipper.candidates[idx]
        index = findLiveIndex(c)
    end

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

    -- ADR 0306 D5 -- a completed purchase clears the selection unconditionally,
    -- whether the row bought was the selected one or (with no selection) the walk's
    -- own pick: the board just shifted under `idx`, so ANY prior selection is a stale
    -- pointer now regardless of which branch above set it.
    clearSelection()
    recomputeBuyable()
    refreshWindow()
end

-- D10 (ADR 0291), re-plumbed onto the foundation by ADR 0323 D1.7: AHDB's own
-- end-of-sweep extension point, `AuctionDB.AHendOfScanCB`, used to be wrapped HERE.
-- The foundation now owns that wrap on Era (D6) and the equivalent
-- `REPLICATE_ITEM_LIST_UPDATE` plumbing on the modern client (D3/D4), and runs every
-- registered callback once per landed scan on EITHER client (D5). Registering here,
-- once, at file load, is this file's whole half of D7's "restages after each scan on
-- both clients" -- never a direct reference to AuctionDB/MarketScannerDB.
MarketScanner.RegisterScanCallback(function() AuctionFlipper.Stage(true) end)

-- The event frame doubles as the D4 hardware-event target, so a click on the
-- window's Buy button (AuctionFlipperExecuteButton on Era, AuctionFlipperBuyButton
-- on the modern arm) lands on the same OnClick -> Execute path. A real mouse click is
-- a real hardware event, which is all PlaceAuctionBid requires.
--
-- ADR 0323 R4: actions are on-screen buttons; there are no key bindings at all --
-- this addon never grabs a key for itself, and the on-screen button is the ONLY
-- press. A PLAIN button, deliberately: PlaceAuctionBid is hardware-event gated but
-- NOT protected, so an ordinary OnClick handler already satisfies the gate. A secure
-- template buys nothing here (it routes protected actions through attributes, and
-- overriding its OnClick is exactly what breaks that) while adding taint surface.
local button = CreateFrame("Button", "AuctionFlipperExecuteButton", UIParent)
_G["AuctionFlipperExecuteButton"] = button
button:RegisterEvent("AUCTION_HOUSE_SHOW")
button:RegisterEvent("AUCTION_HOUSE_CLOSED")
-- ADR 0323 D3/D7 arm selection, same test as the foundation's own (existence of
-- `C_AuctionHouse`, ADR 0322 D1): AUCTION_ITEM_LIST_UPDATE is the legacy "list"
-- browse refreshing, an event the modern client simply does not have (measured on
-- the Forever beta, 2026-10-07: "Attempt to register unknown event"). Registering
-- it unconditionally crashed every Forever boot; this file's modern-arm work (a
-- replicate-driven restage, D7) is already fully served by the foundation's own
-- scan callback above, so there is nothing to lose by never registering it there.
if not C_AuctionHouse then
    button:RegisterEvent("AUCTION_ITEM_LIST_UPDATE")
else
    -- ADR 0322 -- the modern arm's own answer/quote/success events, registered
    -- only where `C_AuctionHouse` exists, same arm-selection idiom as the
    -- AUCTION_ITEM_LIST_UPDATE guard above.
    button:RegisterEvent("COMMODITY_SEARCH_RESULTS_UPDATED")
    button:RegisterEvent("ITEM_SEARCH_RESULTS_UPDATED")
    button:RegisterEvent("COMMODITY_PRICE_UPDATED")
    button:RegisterEvent("COMMODITY_PURCHASE_SUCCEEDED")
    -- ADR 0456 D2 -- the two events the client's own buyout dialog waits on
    -- (Blizzard_AuctionHouseFrame.lua:31).
    button:RegisterEvent("AUCTION_HOUSE_PURCHASE_COMPLETED")
    button:RegisterEvent("AUCTION_HOUSE_SHOW_ERROR")
    -- ADR 0322 R8 -- flushes a click queued while the throttle was not ready.
    button:RegisterEvent("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    -- ADR 0322 R10 item 4 -- fills in a row's kind once its item info, absent at
    -- the last restage, arrives.
    button:RegisterEvent("ITEM_KEY_ITEM_INFO_RECEIVED")
end
button:SetScript("OnEvent", function(self, event, ...)
    if event == "AUCTION_HOUSE_SHOW" then
        AuctionFlipper.Stage(true)
        AuctionFlipper.ShowWindow()
    elseif event == "AUCTION_HOUSE_CLOSED" then
        AuctionFlipper.HideWindow()
        -- ADR 0306 D5 -- an AH close discards the client's OWN "list" browse results
        -- (this file's own history, ADR 0306's Context): a selection pointing at a
        -- row in that now-gone browse is a stale pointer the instant the window
        -- closes, exactly like a fresh restage.
        clearSelection()
        -- ADR 0322 D4b -- the modern arm's own equivalent: an outstanding commodity
        -- quote cannot survive the auction house closing either.
        cancelOutstandingQuote()
        -- ADR 0322 R8 -- a click queued against the throttle cannot survive the
        -- auction house closing either; nothing is left to send it to.
        modern.queued = nil
        -- ADR 0477 -- a search still in flight cannot be answered once the auction
        -- house is closed: drop it silently and make its timer stale.
        modern.searchInFlight = false
        clearCurrentRow()
        modern.itemKey = nil
        modern.kind = nil
        modern.tiers = nil
        modern.itemArmed = nil
        modern.itemReason = nil
        modern.notReady = false
        modern.searchTimedOut = false
        modern.searchSeq = modern.searchSeq + 1
        -- ADR 0456 R3 -- a buyout still unconfirmed at the close is forgotten.
        modern.pending = {}
        -- ADR 0323 R6 -- closing the auction house abandons an outstanding scan
        -- request the same way the 60s timeout does, except the label reverts to
        -- the PREVIOUS landed scan's age rather than "No answer" (voluntarily
        -- abandoned, never refused), and the clock stops (HideWindow() above
        -- already cancelled the repaint ticker). Never leave this file believing a
        -- request is still outstanding once the window that would show its
        -- answer is gone.
        if pendingScanStartedAt ~= nil then
            pendingScanStartedAt = nil
            pendingScanAutomatic = false
            AuctionFlipper.RepaintScanAge()
        end
        -- ADR 0388 R5: closed, the summary is the base text only (no countdown).
        renderScanSummary()
    elseif event == "AUCTION_ITEM_LIST_UPDATE" then
        onAuctionItemListUpdate()
    elseif event == "COMMODITY_SEARCH_RESULTS_UPDATED" then
        onCommoditySearchResultsUpdated(...)
    elseif event == "ITEM_SEARCH_RESULTS_UPDATED" then
        onItemSearchResultsUpdated(...)
    elseif event == "COMMODITY_PRICE_UPDATED" then
        onCommodityPriceUpdated(...)
    elseif event == "COMMODITY_PURCHASE_SUCCEEDED" then
        onCommodityPurchaseSucceeded()
    elseif event == "AUCTION_HOUSE_PURCHASE_COMPLETED" then
        onItemPurchaseCompleted(...)
    elseif event == "AUCTION_HOUSE_SHOW_ERROR" then
        onItemPurchaseError()
    elseif event == "AUCTION_HOUSE_THROTTLED_SYSTEM_READY" then
        onThrottleReady()
    elseif event == "ITEM_KEY_ITEM_INFO_RECEIVED" then
        onItemKeyItemInfoReceived(...)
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
