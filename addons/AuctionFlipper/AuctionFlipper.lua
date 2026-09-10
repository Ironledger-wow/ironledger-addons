-- AuctionFlipper -- a first-party WoW Classic Era addon.
--
-- One job: turn AHDB's live in-memory scan into a shortlist of vendor-flip buyouts
-- (buy on the AH below the item's vendor sell price, sell to a vendor) and let the
-- operator buy the top one with a single keypress. CharacterTracker stays a passive
-- recorder -- this is a separate addon precisely so the recorder never gains a code
-- path that can spend the operator's gold.
--
-- Three-beat flow, each beat with a distinct job. ADR 0305 D1 deleted the old
-- Verify() beat outright (see the note above findBuyableIndex() for the incident that
-- forced that); ADR 0306 D1/D2 then added the row-click beat, which is the ONLY thing
-- in this addon that may ever issue a query:
--   Stage()      -- pure over AHDB's in-memory scan (AuctionDBSaved.ah / the itemDB /
--                   AuctionDB:AHGetAuctionInfoByLink). Issues NO query. Builds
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
--                   OnClick (a real key/mouse press -- PlaceAuctionBid is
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
local window, rowName, rowInfo, rowButton, emptyText = nil, {}, {}, {}, nil

-- ADR 0291 D15 -- the one-second repaint ticker for the scan-age indicator, started
-- (idempotently) by ShowWindow() and cancelled by HideWindow().
local scanAgeTicker = nil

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
    -- ADR 0306 D6 -- grown by 24px (390 -> 414) to make room for the new state line
    -- above the Buy button WITHOUT taking a row slot away from WINDOW_ROWS (14 stays
    -- 14; see test_window_rows_boundary_stays_fourteen).
    window:SetSize(360, 414)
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
    -- ADR 0306 D6 amendment -- an ADDITIONAL field reference onto this SAME
    -- FontString, exactly like window.scanAgeText/window.stateText: the private
    -- `emptyText` upvalue stays the addon's own handle, this is only what makes the
    -- empty-board message reachable from outside the file at all (it was pinned by no
    -- test anywhere before this ADR).
    window.emptyText = emptyText

    -- ADR 0306 D6 -- the state-line FontString, anchored ABOVE the Buy button (which
    -- sits at BOTTOM,0,14 with a 24px height, so its top edge is at y=38): 44 leaves a
    -- clear gap between the two rather than crowding the button's own label. Centred
    -- to match the button it sits above, small face since it is a status line, not the
    -- window's primary content.
    window.stateText = window:CreateFontString(nil, "ARTWORK", "GameFontNormalSmall")
    window.stateText:SetPoint("BOTTOM", window, "BOTTOM", 0, 44)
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
        row:SetPoint("TOPLEFT", window, "TOPLEFT", 16, -34 - (i - 1) * 22)
        row:SetSize(328, 20)
        row:RegisterForClicks("AnyUp")
        row:SetScript("OnClick", function(self) AuctionFlipper.OnRowClick(self.boardIndex) end)
        rowButton[i] = row

        -- The row's own text is parented to the CLICKABLE frame now (rather than the
        -- window directly), so the click region and the text it labels are literally
        -- the same object -- the text still renders in the exact same place, since the
        -- row itself sits at the position the text used to be anchored to directly.
        local face = (i == 1) and "GameFontNormal" or "GameFontHighlightSmall"
        local name = row:CreateFontString(nil, "ARTWORK", face)
        name:SetPoint("TOPLEFT", row, "TOPLEFT", 0, 0)
        name:SetJustifyH("LEFT")
        name:SetWidth(190)
        rowName[i] = name
        -- ADR 0306 D6 -- an ADDITIONAL field reference onto this SAME FontString, same
        -- pattern as window.emptyText/window.stateText above: the private `rowName[i]`
        -- array stays the addon's own handle for the repaint loop below, this is only
        -- what makes a row's rendered text/colour reachable from outside the file.
        row.nameText = name

        local info = row:CreateFontString(nil, "ARTWORK",
                                             (i == 1) and "GameFontNormal" or "GameFontHighlightSmall")
        info:SetPoint("TOPRIGHT", row, "TOPRIGHT", 0, 0)
        info:SetJustifyH("RIGHT")
        rowInfo[i] = info
    end

    local buy = CreateFrame("Button", "AuctionFlipperBuyButton", window,
                            "UIPanelButtonTemplate")
    buy:SetSize(160, 24)
    buy:SetPoint("BOTTOM", window, "BOTTOM", 0, 14)
    -- ADR 0306 D7/Ruling 4 -- "Buy top listing" stopped being true at 0305 D2 (a press
    -- buys the best LIVE-matching row, not necessarily the top one) and is now doubly
    -- untrue: a press may instead act on a clicked selection. "Buy marked listing" is
    -- true under BOTH branches Execute() can take, since both mark a row -- the row a
    -- click armed, or (with nothing clicked) the row 0305 D2's walk marks gold.
    buy:SetText("Buy marked listing")
    buy:SetScript("OnClick", function() AuctionFlipper.Execute() end)
    window.buyButton = buy

    return window
end

-- computeStateLine() (ADR 0306 D6) -- derives the state-line text/colour from
-- SelectionState() (the ALREADY-tested single definition of which of the four
-- selection states the window is in) rather than re-deriving that judgment inline:
-- duplicating "is the selection refused/ready/searching" here would be exactly the
-- kind of second copy this project treats as a bug. Returns `text, colorTable` where
-- `colorTable` is `nil` ONLY for the empty-board case (SetTextColor is not called at
-- all then; see the ORCHESTRATOR RULING in the red plan for why an empty board
-- renders no text and needs no colour judgment).
--
-- Priority, matching SelectionState()'s own priority plus the two board-level
-- conditions it does not cover: `refused` wins over EVERYTHING, including an empty
-- board, because SelectionState() checks its report flag first and unconditionally
-- (Ruling 1 -- a refusal is orthogonal to selectedIndex and to the board). Only once
-- `refused` is ruled out does an empty board win over the no-selection variants below
-- it: `emptyText` already reports "Nothing to flip.", and instructing a click on a
-- board with no rows is nonsense.
local function computeStateLine()
    local rows = AuctionFlipper.candidates or {}
    local state = AuctionFlipper.SelectionState()

    if state == "refused" then
        return STATE_LINE_REFUSED, STATE_LINE_COLOR_RED
    end
    if #rows == 0 then
        return "", nil
    end
    if state == "ready" then
        return STATE_LINE_READY, STATE_LINE_COLOR_GOLD
    end
    if state == "searching" then
        return STATE_LINE_SEARCHING, STATE_LINE_COLOR_GREY
    end
    -- state == "none": no selection at all. Collapses to the SAME text/colour as
    -- "ready" when the walk already has a buyable row (both mean "a press right now
    -- buys the marked row") -- the deliberate four-distinct-strings-across-five-
    -- conditions collapse the ADR's own red plan calls out by name.
    if AuctionFlipper.buyableIndex ~= nil then
        return STATE_LINE_READY, STATE_LINE_COLOR_GOLD
    end
    return STATE_LINE_NO_MATCH, STATE_LINE_COLOR_GREY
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
    -- ADR 0306 D4/D6 -- read ONCE and shared by the row-marker loop below and the Buy
    -- button gate further down, so the two can never read a different selection mid-
    -- repaint.
    local selIdx = AuctionFlipper.selectedIndex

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

            rowName[i]:SetText((marked and "> " or "   ") .. (c.name or "")
                                .. (c.quantity > 1 and (" x" .. c.quantity) or ""))
            rowInfo[i]:SetText(moneyString(c.buyoutTotal) .. "   |cff40ff40+"
                                .. moneyString(c.listingMargin) .. "|r")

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

-- ADR 0306 Ruling 1 -- the ONE place selectedIndex/searchRefused are ever reset
-- TOGETHER, so "is a selection active" and "was the last click refused" can never
-- drift out of sync with each other. Called by: a click that proceeds (selects or
-- toggles off), EVERY Stage() (Ruling 2 -- a selection outliving the board it indexes
-- into is a stale pointer), a completed purchase, and AUCTION_HOUSE_CLOSED.
local function clearSelection()
    AuctionFlipper.selectedIndex = nil
    AuctionFlipper.searchRefused = false
end

-- OnRowClick() -- the row widget's OnClick target (ADR 0306 D1/D2/D3), reading
-- `self.boardIndex` off the clicked frame (never a numeric literal captured at build
-- time -- boardIndex is reassigned every refreshWindow(), see there for why). Order
-- of operations matches the ADR's own D2/D3 sequencing EXACTLY; see each numbered
-- step below for why the order itself is load-bearing, not incidental.
function AuctionFlipper.OnRowClick(i)
    -- 1. nil (an empty slot, or an out-of-range visual row that was never even
    -- assigned a boardIndex) / an empty board all collapse to the SAME lookup: a safe
    -- no-op with no side effects at all.
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[i]
    if not c then return end

    -- 2. Re-clicking the ALREADY-selected row toggles it off. No query either
    -- direction: whether the row was armed or still searching, un-marking it costs
    -- nothing to search for.
    if i == AuctionFlipper.selectedIndex then
        clearSelection()
        refreshWindow()
        return
    end

    -- 3. THE CHEAP BRANCH (ADR 0306 D2), checked BEFORE the scan guard below on
    -- purpose: if the row is already sitting in the live "list" browse it can be
    -- armed for free, so a scan in flight must never be able to block something that
    -- needs no query at all.
    if findLiveIndex(c) then
        AuctionFlipper.selectedIndex = i
        AuctionFlipper.searchRefused = false
        refreshWindow()
        return
    end

    -- 4. THE GUARD (ADR 0306 D3, correcting 0305's Context). The danger this guards
    -- against is NOT throttle contention: AHDB's own `CanSendAuctionQuery()` returns
    -- `normalQueryOk, dumpOk` as two SEPARATE gates (installed AHDB's
    -- `MoLibAH.lua:186`), and an exact-match search never touches the dump cooldown
    -- at all -- gating on it here would be exactly the wrong lesson from 0304's
    -- incident. The REAL danger is a query racing AHDB's `getAll`: AHDB adopts the
    -- FIRST `AUCTION_ITEM_LIST_UPDATE` to arrive after starting a sweep as ground
    -- truth (`self.expectedCount = count`, `MoLibAH.lua:573`), so a search answer
    -- landing inside that window gets scanned as if it were the realm's entire
    -- listing set -- this is precisely how 0304's 0.5s retry loop turned a rare race
    -- into the incident that produced a corrupted 1-item AHDB scan.
    -- `waitingForAH`/`AHinDump` are AHDB's OWN published in-flight flags (set at
    -- `MoLibAH.lua:327`, cleared in `AHrestoreNormal`), so THESE, and never
    -- `CanSendAuctionQuery`, are the only correct guard. The refusal changes NO other
    -- state (Ruling 1 -- it does not touch selectedIndex, the board, or the ledger)
    -- and schedules NO timer, ever: a refused click is final until the operator
    -- clicks again. The self-rescheduling retry that turned this exact race into a
    -- certainty must never return in any form.
    if type(AuctionDB) == "table" and (AuctionDB.waitingForAH or AuctionDB.AHinDump) then
        AuctionFlipper.searchRefused = true
        addMessage("AuctionFlipper: cannot search while AHDB is scanning. Click again "
            .. "once the scan finishes.")
        refreshWindow()
        return
    end

    -- 5. Otherwise: exactly ONE exact-match query, tied to this one deliberate click
    -- and nothing else. Nothing here waits on the answer or reschedules itself -- the
    -- next AUCTION_ITEM_LIST_UPDATE (whenever the client delivers it) is what
    -- promotes this selection from "searching" to "ready" (Ruling 5), simply by
    -- recomputing findLiveIndex() fresh each time SelectionState() is asked.
    QueryAuctionItems(c.name, nil, nil, 0, false, 0, false, true, nil)
    AuctionFlipper.selectedIndex = i
    AuctionFlipper.searchRefused = false
    refreshWindow()
end

-- SelectionState() (ADR 0306 D6) -- PURE: reads no globals but AuctionDB/the live
-- browse via findLiveIndex, and asserts no state of its own. Exactly one of the four
-- states is always true, in priority order: a refused click's report flag wins first
-- (Ruling 1 -- it is orthogonal to selectedIndex, so it must be checked independently
-- of whether one happens to be set), then "nothing selected", then whether the
-- selected row is CURRENTLY live (recomputed fresh, never cached -- Ruling 5's "no
-- terminal not-found state" falls out of this for free: an unmatched answer simply
-- leaves this at "searching" forever, with no separate state to get stuck in).
function AuctionFlipper.SelectionState()
    if AuctionFlipper.searchRefused then return "refused" end
    local idx = AuctionFlipper.selectedIndex
    if idx == nil then return "none" end
    local c = AuctionFlipper.candidates and AuctionFlipper.candidates[idx]
    if c and findLiveIndex(c) then return "ready" end
    return "searching"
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
    -- ADR 0306 Ruling 2 -- EVERY Stage() clears the selection, including a restage
    -- from the exact same scan/ladder: a same-scan restage after a purchase shifts
    -- every remaining row's index, so a selection surviving it can silently come to
    -- mean a completely different listing. "Only a restage from a fresh sweep clears
    -- it" (D5's literal wording) is overruled by D5's OWN stated rationale -- a
    -- selection outliving the board it indexes into is a stale pointer, full stop.
    clearSelection()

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
        -- ADR 0306 D5 -- an AH close discards the client's OWN "list" browse results
        -- (this file's own history, ADR 0306's Context): a selection pointing at a
        -- row in that now-gone browse is a stale pointer the instant the window
        -- closes, exactly like a fresh restage.
        clearSelection()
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
