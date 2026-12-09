-- Ironledger_Market -- a first-party WoW addon: the market-data foundation.
--
-- ADR 0323 D1: one job, scan the auction house (or, on a client that has no modern
-- scan API, read AHDB's own scan) and expose the result through one small lookup API
-- (D5 below). Feature modules -- AuctionFlipper is the first, moved in from its own
-- retired addon -- read ONLY that API, never the recorded SavedVariables or AHDB's
-- globals directly. A spend path never lives in this file (D2): only a `Features/`
-- module may call a purchase API.
--
-- Client selection mirrors the sibling AuctionFlipper's own history: the existence of
-- `C_AuctionHouse` picks the arm, exactly as the modern-client ADRs this one amends
-- already do.
--   MODERN arm (C_AuctionHouse present) -- D3/D4, as amended by the operator's
--   "Rulings at implementation" (R1/R2/R3): this file itself scans, via
--   `C_AuctionHouse.ReplicateItems()`/`REPLICATE_ITEM_LIST_UPDATE`, ONLY on request
--   (never automatically -- no on-open request, no periodic timer), reads and records
--   only the first answer to its own outstanding request (every further firing is
--   ignored until the next request, and an answer nobody here asked for is never
--   read), and announces the request's start and its answer's finish in chat. It
--   records the result in its own SavedVariables, `Ironledger_MarketDB`, in AHDB's own
--   record shape (D4) so the existing ingest reads it unchanged.
--   LEGACY arm (no `C_AuctionHouse`) -- D6: this file never scans and writes nothing;
--   it serves the SAME lookup API by reading straight through AHDB's own public
--   accessors (`AuctionDBSaved`, `AuctionDB:AHGetAuctionInfoByLink`), and it installs
--   the same non-stacking, call-through wrap over `AuctionDB.AHendOfScanCB` the old
--   AuctionFlipper used to (moved here, 0291 D10's contract), so every registered
--   `RegisterScanCallback` still runs once per AHDB sweep.

local PROJECT_ID = tostring(WOW_PROJECT_ID)
local ITEMDB_KEY = "itemDB_" .. PROJECT_ID

local isModern = C_AuctionHouse ~= nil

Ironledger_Market = Ironledger_Market or {}

-- ── shared state ────────────────────────────────────────────────────────────────
local scanCallbacks = {}          -- D5: RegisterScanCallback registrants, in order.
local latestScan = nil            -- modern arm only: { ts, realm, listingsByItemId }.
local ahOpen = false              -- modern arm only: is the auction house open now.
local requestOutstanding = false  -- modern arm only (ADR 0323 R2/R10): set by
                                   -- RequestScan when it actually calls ReplicateItems;
                                   -- stays true across the WHOLE batched read (R10) so
                                   -- the Vendor Flips window's "Scanning, Ns" label keeps
                                   -- counting up while a large answer is still being
                                   -- read, and only drops once the scan truly finishes
                                   -- (or is abandoned by the 60s answer timeout/AH close). An
                                   -- answer that lands with nothing outstanding --
                                   -- another addon's own request -- is never read.
local requestStartedAt = nil      -- modern arm only (ADR 0323 R6): GetServerTime() when
                                   -- the CURRENTLY outstanding request was sent; nil
                                   -- whenever nothing is outstanding. Drives the Vendor
                                   -- Flips window's "Scanning, Ns" label.
local readState = nil             -- modern arm only (ADR 0323 R10/R11): the active
                                   -- batched-read accumulator, nil whenever no answer is
                                   -- currently being read. Its presence is what refuses a
                                   -- further RequestScan() while one is mid-read (R10),
                                   -- and every deferred callback (a later batch, a late
                                   -- ITEM_DATA_LOAD_RESULT, the grace timeout) checks it
                                   -- is STILL the active session (by identity) before
                                   -- acting, so an abandoned read's stale closures are
                                   -- harmless no-ops.

-- ADR 0475 D1 (amending 0323 R6/R10): how long the Vendor Flips window waits for an
-- ANSWER before reporting "No answer" and abandoning the request, so a later answer is
-- never recorded (R2). Once the answer arrives the read is on no clock.
local REQUEST_TIMEOUT_SECONDS = 60

-- ADR 0388 D2 (measured 2026-10-11): the server accepts one ReplicateItems call per
-- 900 seconds. The operator stood at the auction house pressing Scan about once a
-- minute after a scan landed at 04:22:26; every press was refused until the one at
-- 04:37:28, 902 seconds later, which landed. Auctionator assumes 15 minutes as well.
local SCAN_INTERVAL_SECONDS = 900
-- ADR 0475 D2: the anchor is the last SEND, answered or not; there is no minute retry.

local requestAutomatic = false    -- modern arm only (ADR 0388): the outstanding request
                                   -- was sent by the schedule, not by a press.
local scheduleTicker = nil        -- modern arm only: the one 1s ticker, open to close.

-- ADR 0323 R10 (operator ruling, 2026-10-09): a requested scan's answer is read this
-- many rows per frame, each next batch scheduled on a LATER frame (C_Timer.After),
-- never the whole ~90,000-row snapshot in one pass -- what "script ran too long"
-- warned of.
local REPLICATE_BATCH_SIZE = 250

-- ADR 0323 R11 (operator ruling, 2026-10-09): matches what Auctionator ships on this
-- client. How long a batched read waits, after its last scheduled batch, for every
-- still-pending row's item data (requested via C_Item.RequestLoadItemDataByID) to
-- finish loading before giving up and recording whatever each one currently answers.
local REPLICATE_GRACE_SECONDS = 2

-- D5's "the item universe", in FIRST-DISCOVERED order (never re-sorted): the order a
-- v4key's item id was first seen across every scan this addon load has processed,
-- deduplicated -- several v4keys sharing one item id (random-property suffixes) note
-- the SAME id only once.
local itemIdOrder, itemIdSeen = {}, {}

local function noteItemId(itemId)
    if itemId and not itemIdSeen[itemId] then
        itemIdSeen[itemId] = true
        itemIdOrder[#itemIdOrder + 1] = itemId
    end
end

local function say(msg)
    if print then print(msg) end
end

-- ── identity helpers (shared by both arms) ───────────────────────────────────────
-- Identity is always the numeric item id parsed from a hyperlink -- never the
-- display name, which collides.
local function itemIdFromLink(link)
    if type(link) ~= "string" then return nil end
    local id = link:match("|Hitem:(%d+)")
    return id and tonumber(id) or nil
end
-- Published for the feature modules, which call it instead of keeping a copy.
Ironledger_Market.ItemIdFromLink = itemIdFromLink

-- GetListings' row shape (D5), built identically by all three producers below: the
-- legacy arm's eraListingsForItem, the modern arm's handleReplicateUpdate, and the
-- modern arm's post-/reload decodeDataBlobToListings. A missing field defaults to 0
-- rather than nil, matching AHDB's own zero-to-empty encoding (`ze`/`parse_auction`
-- elsewhere in this pipeline treat an absent field as zero, never nil).
local function listingRow(quantity, buyoutTotal, minBid, curBid, timeLeft, link)
    return {
        -- ADR 0607 D4: the link recorded for this listing's v4key (modern arm), else nil.
        link = link,
        quantity = quantity or 0,
        buyoutTotal = buyoutTotal or 0,
        minBid = minBid or 0,
        curBid = curBid or 0,
        timeLeft = timeLeft or 0,
    }
end

-- itemDB (`<itemDB_<project>>["<v4key>"]`) is keyed by AHDB's v4key (never a numeric
-- item id) and its value is EITHER the resolved CSV+link AHDB's `AddToItemDB` writes
-- once the item is cached -- "<sellPrice>,<stackCount>,<classID>,<subClassID>,
-- <rarity>,<minLevel><itemLink>", no separator before the link -- OR, uncached, a
-- BARE link (always starts with "|", AHDB's own `HasItemInfo` discriminator).
-- Returns (vendorPrice, itemLink) for a resolved entry, (nil, itemLink) for an
-- uncached one (never coerced to 0, ADR 0289), or (nil, nil) for anything else.
local function parseItemDBEntry(raw)
    if type(raw) ~= "string" or #raw == 0 then return nil, nil end
    if raw:sub(1, 1) == "|" then return nil, raw end
    local vendorPriceText, itemLink = raw:match("^(%d+),%d+,%d+,%d+,%d+,%d+(|.+)$")
    if not vendorPriceText or not itemLink then return nil, nil end
    return tonumber(vendorPriceText), itemLink
end

-- The itemDB table for THIS client's arm -- modern reads/writes its own
-- `Ironledger_MarketDB[ITEMDB_KEY]`; legacy only ever reads AHDB's own
-- `AuctionDBSaved[ITEMDB_KEY]` (D6: never written here).
local function currentItemDB()
    if isModern then
        return Ironledger_MarketDB and Ironledger_MarketDB[ITEMDB_KEY]
    end
    return AuctionDBSaved and AuctionDBSaved[ITEMDB_KEY]
end

-- ── AHDB's own v4key algorithm, reproduced exactly (ADR 0323 D4) ─────────────────
-- `ItemLinkToId` (MoLibAH.lua:24): compress a hyperlink down to a short catalog key.
-- Several random-property variants of the same base item collapse to v4keys that
-- differ only past the base id, but a link with NO link at all never reaches this at
-- all -- the caller falls back to `"i" .. itemID`.
local function itemLinkToV4Key(itemLink)
    if type(itemLink) ~= "string" then return nil end
    local short = itemLink:match("^|[^|]+|H([^|]+)|")
    if not short then return nil end
    short = short:gsub("^(.)[^:]+:", "%1", 1)
    short = short:gsub(
        "^(i[%-%d]+:[%-%d]*:[%-%d]*:[%-%d]*:[%-%d]*:[%-%d]*:[%-%d]*):"
        .. "[%-%d]*:[%-%d]*:[%-%d]*:[%-%d]*:[%-%d]*(.*)$",
        "%1%2", 1)
    short = short:gsub(":[:0]*$", "", 1)
    short = short:gsub("::+", function(run) return string.char(57 + #run) end)
    return short
end

-- ADR 0421 D1: the replicate call answers the legacy 1-4 scale directly (1 = under
-- 30 min ... 4 = over 12 h), so a raw 1, 2, 3 or 4 passes through unchanged. Anything
-- else (nil, 0, an out-of-range or non-number answer) encodes as 0, an empty data-blob
-- field. No `Enum.AuctionHouseTimeLeftBand` read: that enum names a different scale.
local function replicateTimeLeftToLegacy(raw)
    if type(raw) == "number" and (raw == 1 or raw == 2 or raw == 3 or raw == 4) then
        return raw
    end
    return 0
end

-- AHDB's own zero-to-empty encoding rule: a 0 or nil field packs as the empty
-- string, never a literal "0" -- the parser on the other end turns an empty field
-- back into 0, never a fabricated non-zero value. A number is written as its plain
-- integer digits ("%.0f"), never through `tostring`: that formats with %.14g, so an
-- amount at or past 1e14 copper (a real Forever listing, 2026-12-04) came out in
-- exponent notation with its last digits lost.
local function ze(v)
    if v == nil or v == 0 then return "" end
    if type(v) == "number" then return string.format("%.0f", v) end
    return tostring(v)
end

-- Resolve an item's CSV catalog line through `C_Item.GetItemInfo` (the global
-- `GetItemInfo` is measured nil on the modern client; fall back to it only where
-- `C_Item` itself is absent). `nil` means uncached (rarity, slot 3, answers nil).
local function resolveItemInfo(link)
    if not link then return nil end
    local name, _link, rarity, _level, minLevel, _itemType, _subType, stackCount,
          _equipLoc, _icon, sellPrice, classID, subClassID
    if C_Item and C_Item.GetItemInfo then
        name, _link, rarity, _level, minLevel, _itemType, _subType, stackCount,
            _equipLoc, _icon, sellPrice, classID, subClassID = C_Item.GetItemInfo(link)
    elseif GetItemInfo then
        name, _link, rarity, _level, minLevel, _itemType, _subType, stackCount,
            _equipLoc, _icon, sellPrice, classID, subClassID = GetItemInfo(link)
    end
    if rarity == nil then return nil end
    return string.format("%d,%d,%d,%d,%d,%d%s",
        sellPrice or 0, stackCount or 0, classID or 0, subClassID or 0, rarity or 0,
        minLevel or 0, link)
end

-- AHDB's own `AddToItemDB` (MoLibAH.lua:68-92), as AMENDED by ADR 0323 R9.1: a
-- resolved (CSV) entry's own never-downgrade rule survives (an uncached answer --
-- a client cache quirk -- still never overwrites it with a bare link), but it is no
-- longer frozen at its first sighting. Each scan REWRITES an already-resolved entry
-- from the client's CURRENT `C_Item.GetItemInfo` answer whenever that answer
-- genuinely differs from the stored one (latest wins -- measured incident: Minor
-- Wizard Oil's catalog entry stayed pinned at a 500c sell price the client itself had
-- long since repriced to 100c). `_count_` is every distinct v4key ever seen;
-- `_infoCount_` is however many of those are currently resolved -- a rewrite of an
-- already-resolved entry changes neither.
local function updateItemDBEntry(v4key, link)
    if not link then return end
    Ironledger_MarketDB = Ironledger_MarketDB or {}
    Ironledger_MarketDB[ITEMDB_KEY] = Ironledger_MarketDB[ITEMDB_KEY] or { _count_ = 0, _infoCount_ = 0 }
    local db = Ironledger_MarketDB[ITEMDB_KEY]
    local existing = db[v4key]
    local wasResolved = type(existing) == "string" and existing:sub(1, 1) ~= "|"

    local resolved = resolveItemInfo(link)

    if wasResolved then
        -- ADR 0323 R9.1: latest wins, but an uncached answer (resolved == nil) still
        -- never downgrades a resolved entry back to a bare link -- the entry is left
        -- exactly as it was.
        if resolved and resolved ~= existing then
            db[v4key] = resolved
        end
        return
    end

    local isNewKey = existing == nil
    if isNewKey then
        db._count_ = (db._count_ or 0) + 1
    end

    if resolved then
        db[v4key] = resolved
        db._infoCount_ = (db._infoCount_ or 0) + 1
    elseif isNewKey then
        db[v4key] = link
    end
end

-- ── the catalog index: one pass over itemDB per restage, never one per item ─────
-- Bugfix, measured on the Forever beta (2026-10-07): GetItemLink/GetVendorPrice
-- (via bestItemDBEntry) and eraListingsForItem each used to walk the WHOLE itemDB
-- table independently for EVERY item id Stage() asked about, so one restage over a
-- realm's catalog was quadratic in item count (181 catalog walks for 60 items) --
-- the client killed it ("script ran too long" inside GetItemLink) and the addon
-- became unresponsive.
--
-- This index is built in exactly ONE pass over itemDB, preserving
-- bestItemDBEntry's own smallest-v4key tie-break rule exactly -- for both the link
-- and the vendor-price answers, which can land on different v4keys when the
-- smallest-keyed variant of an item has no resolved price yet -- plus, for Era, the
-- full list of links sharing that item id (several random-property v4keys can share
-- one item id), which eraListingsForItem needs to query every one of them, not just
-- the smallest.
--
-- Cached across lookups within one restage, and invalidated (never eagerly
-- rebuilt -- the next lookup rebuilds it lazily) at the three points the catalog can
-- actually change: GetItemIds() (the start of every restage, both arms) and
-- runScanCallbacks() (a modern scan landing, or Era's AHDB end-of-scan, both of
-- which update the catalog just before running the registered restage) -- so no
-- lookup inside the restage that follows either one can ever see a stale table.
local catalogIndex = nil

local function invalidateCatalogIndex()
    catalogIndex = nil
end

local function buildCatalogIndex()
    local itemDB = currentItemDB()
    local index = {}
    if type(itemDB) == "table" then
        for v4key, raw in pairs(itemDB) do
            if type(v4key) == "string" and v4key:sub(1, 1) ~= "_" then
                local vendorPrice, itemLink = parseItemDBEntry(raw)
                local itemId = itemLink and itemIdFromLink(itemLink) or nil
                if itemId then
                    local entry = index[itemId]
                    if not entry then
                        entry = { links = {} }
                        index[itemId] = entry
                    end
                    if not entry.linkKey or v4key < entry.linkKey then
                        entry.linkKey = v4key
                        entry.link = itemLink
                    end
                    if vendorPrice and (not entry.priceKey or v4key < entry.priceKey) then
                        entry.priceKey = v4key
                        entry.vendorPrice = vendorPrice
                    end
                    entry.links[#entry.links + 1] = itemLink
                end
            end
        end
    end
    return index
end

local function catalogIndexEntry(itemId)
    if not catalogIndex then
        catalogIndex = buildCatalogIndex()
    end
    return catalogIndex[itemId]
end

-- ── D5: the foundation's lookup API -- the ONLY thing a feature reads ───────────
-- Modern arm: `itemIdOrder` (first-discovered order, the pinned behaviour) -- Era
-- never runs `handleReplicateUpdate`, so that list stays empty there; Era instead
-- walks AHDB's own persistent itemDB catalog fresh every call (no pinned order).
function Ironledger_Market.GetItemIds()
    invalidateCatalogIndex()
    if isModern then
        local out = {}
        for i = 1, #itemIdOrder do out[i] = itemIdOrder[i] end
        return out
    end
    local itemDB = currentItemDB()
    local out, seen = {}, {}
    if type(itemDB) == "table" then
        for v4key, raw in pairs(itemDB) do
            if type(v4key) == "string" and v4key:sub(1, 1) ~= "_" then
                local _vendorPrice, itemLink = parseItemDBEntry(raw)
                local id = itemLink and itemIdFromLink(itemLink) or nil
                if id and not seen[id] then
                    seen[id] = true
                    out[#out + 1] = id
                end
            end
        end
    end
    return out
end

function Ironledger_Market.GetItemLink(itemId)
    local entry = catalogIndexEntry(itemId)
    return entry and entry.link or nil
end

-- ADR 0491 D1-D2: an item a vendor will buy is one whose tooltip shows a sell price.
-- One gate, shared by both vendor-price accessors. It reads the client's own tooltip
-- data (`C_TooltipInfo.GetItemByID`, through the global table on every call, exactly
-- once) and decides on the PRESENCE of a `Enum.TooltipDataLineType.SellPrice` line
-- (Blizzard_APIDocumentationGenerated/TooltipInfoSharedDocumentation.lua:45), never
-- on that line's price. Answers:
--   "pass"  -- API absent (client without it) or a SellPrice line present: the caller
--              gives today's answer
--   nil     -- no tooltip data yet (nil, or no lines): unknown, never coerced to 0
--   0       -- tooltip data present with no SellPrice line: the vendor will not buy it
local function vendorSellGate(itemId)
    if not (C_TooltipInfo and C_TooltipInfo.GetItemByID) then
        return "pass"
    end
    local data = C_TooltipInfo.GetItemByID(itemId)
    local lines = data and data.lines
    if type(lines) ~= "table" or #lines == 0 then
        return nil
    end
    local sellPriceType = Enum.TooltipDataLineType.SellPrice
    for i = 1, #lines do
        if lines[i].type == sellPriceType then
            return "pass"
        end
    end
    return 0
end

-- ADR 0491: gated by the tooltip's sell-price line (see `vendorSellGate`).
function Ironledger_Market.GetVendorPrice(itemId)
    local gate = vendorSellGate(itemId)
    if gate ~= "pass" then return gate end
    local entry = catalogIndexEntry(itemId)
    return entry and entry.vendorPrice or nil
end

-- ADR 0323 R9.2: "a vendor price is the client's current answer, never a remembered
-- one." `GetVendorPrice` above answers the recorded catalog -- accurate at scan time,
-- but stale on a client whose item data is rebalanced while it runs (the measured
-- incident: the client, its tooltip and Auctionator all answered 100c for an item the
-- catalog still held at its first-sighting 500c). This is the live counterpart a
-- feature consults when it is about to spend gold: the item's own known link (so a
-- scan-time catalog entry survives even if it is later rewritten) resolved through
-- `C_Item.GetItemInfo` (the global `GetItemInfo` only where `C_Item` is absent) RIGHT
-- NOW, never the stored figure. Falls back to the bare item id when the catalog holds
-- no link for it at all (an item never seen on a scan) -- the real client's
-- `GetItemInfo` already accepts either. `nil` whenever the client has no answer
-- (uncached), never coerced to 0 (ADR 0289's "absent is not zero" discipline).
-- ADR 0491: first gated by the tooltip's sell-price line (`vendorSellGate`), so an
-- item the vendor will not buy answers 0 and one with no tooltip data yet answers nil.
function Ironledger_Market.GetLiveVendorPrice(itemId)
    local gate = vendorSellGate(itemId)
    if gate ~= "pass" then return gate end
    local entry = catalogIndexEntry(itemId)
    local target = (entry and entry.link) or itemId
    local sellPrice
    if C_Item and C_Item.GetItemInfo then
        local _n, _l, _r, _lv, _ml, _it, _st, _sc, _eq, _ic, sp = C_Item.GetItemInfo(target)
        sellPrice = sp
    elseif GetItemInfo then
        local _n, _l, _r, _lv, _ml, _it, _st, _sc, _eq, _ic, sp = GetItemInfo(target)
        sellPrice = sp
    end
    return sellPrice
end

local function eraListingsForItem(itemId)
    local out = {}
    if type(AuctionDB) ~= "table" or type(AuctionDB.AHGetAuctionInfoByLink) ~= "function" then
        return out
    end
    local entry = catalogIndexEntry(itemId)
    if not entry then return out end
    for _, itemLink in ipairs(entry.links) do
        local res = AuctionDB:AHGetAuctionInfoByLink(itemLink)
        if type(res) == "table" and not res.error and res.found == true
                and type(res.rawData) == "table" then
            for _seller, auctionsBySeller in pairs(res.rawData) do
                if type(auctionsBySeller) == "table" then
                    for _, auctionStr in ipairs(auctionsBySeller) do
                        local timeLeft, itemCount, minBid, buyoutPrice, bidAmount =
                            AuctionDB:extractAuctionData(auctionStr)
                        if itemCount and itemCount > 0 then
                            out[#out + 1] = listingRow(
                                itemCount, buyoutPrice, minBid, bidAmount, timeLeft)
                        end
                    end
                end
            end
        end
    end
    return out
end

function Ironledger_Market.GetListings(itemId)
    if isModern then
        return (latestScan and latestScan.listingsByItemId[itemId]) or {}
    end
    return eraListingsForItem(itemId)
end

-- Not part of the ratified §1.2 surface -- a narrow, necessary addition so
-- `Features/AuctionFlipper.lua` can keep ADR 0306 D3's search-query guard (never race
-- AHDB's own `getAll` sweep) without referencing `AuctionDB` directly, which D5/D1.7
-- forbid outright. The modern client's own `ReplicateItems` throttle is silent and
-- unobservable (this ADR's own Context), so there is no equivalent "in flight" fact to
-- report there -- always false.
function Ironledger_Market.IsScanInFlight()
    if isModern then return false end
    return type(AuctionDB) == "table"
        and (AuctionDB.waitingForAH == true or AuctionDB.AHinDump == true)
end

local function requestReplicateScan()
    if C_AuctionHouse and C_AuctionHouse.ReplicateItems then
        C_AuctionHouse.ReplicateItems()
    end
end

-- ADR 0323 R1 removed the `interval` setting; ADR 0388 D2 gives the modern arm its
-- cadence back as the server's own limit, SCAN_INTERVAL_SECONDS, which the age label
-- colours against. On Era it still passes AHDB's own `AuctionDB.tickerInterval` through
-- unchanged (preserving 0291 D15's age colouring exactly).
function Ironledger_Market.GetIntervalSeconds()
    if isModern then
        return SCAN_INTERVAL_SECONDS
    end
    local t = AuctionDB and AuctionDB.tickerInterval
    if type(t) == "number" then return t end
    return nil
end

function Ironledger_Market.RegisterScanCallback(fn)
    if type(fn) ~= "function" then return end
    for i = 1, #scanCallbacks do
        if scanCallbacks[i] == fn then return end   -- idempotent by identity.
    end
    scanCallbacks[#scanCallbacks + 1] = fn
end

local function runScanCallbacks()
    -- ADR 0323 D5 bugfix: a landed scan (modern replicate update, or Era's AHDB
    -- end-of-scan -- both call this right after the catalog is updated) is one of
    -- the three points the catalog index above must drop, so the restage this
    -- triggers never reads a stale table.
    invalidateCatalogIndex()
    for i = 1, #scanCallbacks do
        scanCallbacks[i]()
    end
end

-- ADR 0639 R8: the one age formatter (the largest whole unit), public so a feature module and
-- Ironledger_Professions's foot use it instead of each keeping the unit ladder.
local function formatAgeSeconds(age)
    if age < 60 then return age .. "s" end
    if age < 3600 then return math.floor(age / 60) .. "m" end
    if age < 86400 then return math.floor(age / 3600) .. "h" end
    return math.floor(age / 86400) .. "d"
end
Ironledger_Market.FormatAge = formatAgeSeconds

-- ADR 0481 D1: the one realm helper for Ironledger_Market and its AuctionFlipper feature.
-- Answers (realm id from the player's GUID or nil, the realm name verbatim: blank on
-- Forever 71037, nil when the client has no such call). `0` is a valid id.
local function realmIdentity()
    local id
    local guid = UnitGUID and UnitGUID("player")
    if type(guid) == "string" then
        local m = guid:match("^Player%-(%d+)%-")
        if m then id = tonumber(m) end
    end
    return id, GetRealmName and GetRealmName() or nil
end
Ironledger_Market.RealmIdentity = realmIdentity

-- ADR 0388: the one request path. Both a press (RequestScan) and the schedule land
-- here; returns true only when ReplicateItems was actually called. ADR 0323 R2: this
-- is the ONLY place that sets `requestOutstanding`, so `handleReplicateUpdate` can tell
-- its own request's answer apart from one nobody here asked for; R6: it also stamps
-- `requestStartedAt`, the clock `GetRequestState()` below counts up against.
local function sendRequest(automatic)
    if not ahOpen then return false end
    if requestOutstanding then return false end
    requestReplicateScan()
    requestOutstanding = true
    requestAutomatic = automatic
    requestStartedAt = GetServerTime and GetServerTime() or nil
    -- ADR 0475 D2/R6: the anchor moves at every actual send, answered or not, so the
    -- 15 minutes hold through a reopen, /reload and a relog. A non-table scanAnchor
    -- is replaced; Ironledger_MarketDB itself may not exist yet.
    local realmId = realmIdentity()
    if requestStartedAt and realmId then
        if type(Ironledger_MarketDB) ~= "table" then Ironledger_MarketDB = {} end
        if type(Ironledger_MarketDB.scanAnchor) ~= "table" then Ironledger_MarketDB.scanAnchor = {} end
        Ironledger_MarketDB.scanAnchor[realmId] = requestStartedAt
    end
    return true
end

-- ADR 0323 R3: a request announces its start in chat, naming the scan and the
-- existing last-answer age (D1.4's wording).
function Ironledger_Market.RequestScan()
    if not isModern then
        say("Ironledger_Market: this client scans through AHDB. Open the auction house "
            .. "and let AHDB sweep as usual.")
        return
    end
    if not ahOpen then
        say("Ironledger_Market: open the auction house to request a scan.")
        return
    end
    -- ADR 0323 R10 / ADR 0388 R2: a request made while the last one is still
    -- outstanding (automatic or pressed) is a no-op.
    if not sendRequest(false) then
        return
    end
    local state = Ironledger_Market.GetScanState()
    if state.state == "ok" and state.ts then
        local now = GetServerTime and GetServerTime() or state.ts
        local age = now - state.ts
        if age < 0 then age = 0 end
        say("Ironledger_Market: scan began. Last answer landed "
            .. formatAgeSeconds(age) .. " ago.")
    else
        say("Ironledger_Market: scan began. No answer has landed yet.")
    end
end

-- ADR 0323 R6 / ADR 0475 D1: abandon an outstanding request once it has run past
-- `REQUEST_TIMEOUT_SECONDS` with no answer, never one whose answer is being read. It
-- clears the SAME flag `handleReplicateUpdate` gates on, so a late answer after this
-- fires is never recorded (R2).
local function abandonTimedOutRequest()
    if requestOutstanding and requestStartedAt and readState == nil then
        local now = GetServerTime and GetServerTime() or requestStartedAt
        if now - requestStartedAt >= REQUEST_TIMEOUT_SECONDS then
            requestOutstanding = false
            requestStartedAt = nil
            requestAutomatic = false
        end
    end
end

-- ADR 0323 R6: the Vendor Flips window's "Scanning, Ns"/"No answer" rendering reads
-- this -- the one place that answers whether a request is still genuinely
-- outstanding, lazily abandoning one that has run past the timeout above first, so a
-- caller can never observe a request as outstanding past its own deadline. Always
-- "not outstanding" on the legacy arm, which has no request/answer round trip at all.
function Ironledger_Market.GetRequestState()
    if not isModern then
        return { outstanding = false, startedAt = nil }
    end
    abandonTimedOutRequest()
    return {
        outstanding = requestOutstanding,
        startedAt = requestStartedAt,
        automatic = requestOutstanding and requestAutomatic or false,
    }
end

-- ADR 0388 R3 / 0475 D2: this realm's anchor (server time the last request was sent),
-- read defensively: not a positive number -> absent; later than now -> now.
local futureAnchor = nil
local function readAnchor()
    local realmId = realmIdentity()
    if not (realmId and type(Ironledger_MarketDB) == "table"
            and type(Ironledger_MarketDB.scanAnchor) == "table") then
        return nil
    end
    local v = Ironledger_MarketDB.scanAnchor[realmId]
    if type(v) ~= "number" or v <= 0 then return nil end
    local now = GetServerTime and GetServerTime() or v
    if v > now then
        -- Read as the server time it was first seen at, and held there (not rewritten
        -- in the saved table, and not drifting with the clock).
        if not (futureAnchor and futureAnchor.realmId == realmId and futureAnchor.raw == v) then
            futureAnchor = { realmId = realmId, raw = v, value = now }
        end
        return futureAnchor.value
    end
    return v
end

-- ADR 0388 R1/R4: when the next automatic attempt is due; nil while closed or while a
-- request is outstanding.
local function computeNextDue()
    if not ahOpen or requestOutstanding then return nil end
    local anchor = readAnchor()
    local due = anchor and (anchor + SCAN_INTERVAL_SECONDS) or nil
    return due
end

function Ironledger_Market.GetScheduleState()
    if not isModern then return nil end
    abandonTimedOutRequest()
    return {
        open = ahOpen,
        outstanding = requestOutstanding,
        automatic = requestOutstanding and requestAutomatic or false,
        anchor = readAnchor(),
        nextDue = computeNextDue(),
    }
end

-- ADR 0388 D1: one 1s ticker while the auction house is open (never an After: the
-- retry and due times are server-clock comparisons, not delays).
local function scheduleTick()
    abandonTimedOutRequest()
    if not ahOpen or requestOutstanding then return end
    local due = computeNextDue()
    local now = GetServerTime and GetServerTime() or nil
    if due and now and now >= due then
        sendRequest(true)
    end
end

local function startSchedule()
    if scheduleTicker or not (C_Timer and C_Timer.NewTicker) then return end
    scheduleTicker = C_Timer.NewTicker(1, scheduleTick)
end

local function stopSchedule()
    if scheduleTicker then
        scheduleTicker:Cancel()
        scheduleTicker = nil
    end
end

local function eraScanState()
    if type(AuctionDB) ~= "table" or type(AuctionDB.AHGetAuctionInfoByLink) ~= "function" then
        return { state = "no_scan", ts = nil }
    end
    local scans = AuctionDBSaved and AuctionDBSaved.ah
    local scan = scans and scans[#scans]
    if not scan then
        return { state = "no_scan", ts = nil }
    end
    local _, realmName = realmIdentity()
    if scan.realm ~= nil and realmName ~= nil and scan.realm ~= realmName then
        return { state = "other_realm", ts = nil }
    end
    return { state = "ok", ts = scan.ts }
end

function Ironledger_Market.GetScanState()
    if isModern then
        if not latestScan then return { state = "no_scan", ts = nil } end
        if latestScan.realmId ~= (realmIdentity()) then
            return { state = "other_realm", ts = nil }
        end
        return { state = "ok", ts = latestScan.ts }
    end
    return eraScanState()
end

-- ── decode a recorded data blob back into GetListings' row shape ────────────────
-- Needed only to restore `latestScan` after `/reload` (D4): the in-memory state is
-- gone, but the just-recorded `Ironledger_MarketDB.ah` entry carries everything needed
-- to rebuild it without a new scan. The blob's tokens are written in first-seen
-- v4key order (`groupOrder`, see `handleReplicateUpdate`), so replaying each token's
-- itemId through the SAME `noteItemId()` a fresh scan uses rebuilds `itemIdOrder`
-- (hence `GetItemIds()`) to match the pre-/reload board, not just `latestScan`.
local function decodeDataBlobToListings(blob)
    local out = {}
    if type(blob) ~= "string" or blob == "" then return out end
    local function num(s)
        if s == nil or s == "" then return 0 end
        return tonumber(s) or 0
    end
    for token in blob:gmatch("%S+") do
        local v4key, rest = token:match("^(.-)!(.*)$")
        if v4key and rest then
            local itemId = tonumber(v4key:match("^i(%d+)"))
            if itemId then
                noteItemId(itemId)
                -- ADR 0607 D4: the v4key's link comes back from the itemDB entry the
                -- scan wrote (nil when none was recorded).
                local itemDB = currentItemDB()
                local _price, groupLink = parseItemDBEntry(
                    type(itemDB) == "table" and itemDB[v4key] or nil)
                for sellerGroup in rest:gmatch("[^!]+") do
                    local _seller, aucs = sellerGroup:match("^(.-)/(.*)$")
                    if aucs then
                        for auc in aucs:gmatch("[^&]+") do
                            local tl, cnt, mb, bo, ba = auc:match("^(.*),(.*),(.*),(.*),(.*)$")
                            out[itemId] = out[itemId] or {}
                            out[itemId][#out[itemId] + 1] =
                                listingRow(num(cnt), num(bo), num(mb), num(ba), num(tl), groupLink)
                        end
                    end
                end
            end
        end
    end
    return out
end

-- ── MODERN arm: the scan itself (D3/D4) ──────────────────────────────────────────
local DATA_FORMAT_INFO = "v4key!seller1/timeleft,itemCount,minBid,buyoutPrice,curBid"
    .. "&auction2&auction3!seller2/a1&a2 ...\\n(grouped by itemKey, seller) with "
    .. "auction units being timeleft,itemCount,minBid,buyoutPrice,curBid"

-- Record one fully-read row (its item's data loaded, or -- at the grace timeout --
-- whatever it currently answers regardless) into the read session's accumulators.
-- Shared by the normal batch walk, the late re-read after ITEM_DATA_LOAD_RESULT, and
-- the grace timeout's own "record whatever it answers" sweep (ADR 0323 R10/R11).
local function recordReplicateRow(rs, i, itemID, count, buyoutPrice, minBid, bidAmount)
    local link = C_AuctionHouse.GetReplicateItemLink and C_AuctionHouse.GetReplicateItemLink(i) or nil
    local rawTimeLeft = C_AuctionHouse.GetReplicateItemTimeLeft and C_AuctionHouse.GetReplicateItemTimeLeft(i) or nil
    local v4key = (link and itemLinkToV4Key(link)) or ("i" .. tostring(itemID))

    if not rs.groupAuctions[v4key] then
        rs.groupAuctions[v4key] = {}
        rs.groupOrder[#rs.groupOrder + 1] = v4key
        rs.groupLink[v4key] = link
    end

    local legacyTimeLeft = replicateTimeLeftToLegacy(rawTimeLeft)
    rs.groupAuctions[v4key][#rs.groupAuctions[v4key] + 1] = table.concat({
        ze(legacyTimeLeft), ze(count), ze(minBid), ze(buyoutPrice), ze(bidAmount),
    }, ",")

    rs.listingsByItemId[itemID] = rs.listingsByItemId[itemID] or {}
    rs.listingsByItemId[itemID][#rs.listingsByItemId[itemID] + 1] =
        listingRow(count, buyoutPrice, minBid, bidAmount, legacyTimeLeft, link)

    noteItemId(itemID)
end

-- Read one row by index (ADR 0323 R11): a row whose `hasAllInfo` (18th return) is
-- false is neither recorded nor skipped yet -- its item's data is requested (once
-- per item id) and the row is parked in `rs.pending`, to be read again by index once
-- `ITEM_DATA_LOAD_RESULT` reports that item loaded (`onItemDataLoadResult` below).
-- `C_Item.DoesItemExistByID` false skips the row outright: the client says that item
-- id does not exist at all, so it is counted and never recorded, never requested.
local function readRowAtIndex(rs, i)
    local _name, _texture, count, _qualityID, _usable, _level, _levelType, minBid,
          _minIncrement, buyoutPrice, bidAmount, _highBidder, _bidderFullName,
          _owner, _ownerFullName, _saleStatus, itemID, hasAllInfo =
        C_AuctionHouse.GetReplicateItemInfo(i)
    if itemID == nil then return end

    if not hasAllInfo then
        local exists = true
        if C_Item and C_Item.DoesItemExistByID then
            exists = C_Item.DoesItemExistByID(itemID)
        end
        if not exists then
            rs.skippedCount = rs.skippedCount + 1
            return
        end
        if not rs.requestedItemIds[itemID] then
            rs.requestedItemIds[itemID] = true
            if C_Item and C_Item.RequestLoadItemDataByID then
                C_Item.RequestLoadItemDataByID(itemID)
            end
        end
        rs.pending[#rs.pending + 1] = { index = i, itemID = itemID }
        return
    end

    recordReplicateRow(rs, i, itemID, count, buyoutPrice, minBid, bidAmount)
end

-- Land the record/in-memory scan/callbacks ONCE, after the last batch -- exactly as
-- one scan did before batching existed (ADR 0323 R10). Idempotent by identity
-- (`readState == rs`): a stale closure from an abandoned read is a no-op.
local function finishScanRead(rs)
    if readState ~= rs then return end
    readState = nil
    requestOutstanding = false
    requestStartedAt = nil
    requestAutomatic = false

    local tokens = {}
    for i = 1, #rs.groupOrder do
        local v4key = rs.groupOrder[i]
        tokens[#tokens + 1] = v4key .. "!/" .. table.concat(rs.groupAuctions[v4key], "&")
    end
    local dataBlob = table.concat(tokens, " ")

    Ironledger_MarketDB = Ironledger_MarketDB or {}
    Ironledger_MarketDB.ah = Ironledger_MarketDB.ah or {}
    local ah = Ironledger_MarketDB.ah

    for i = 1, #rs.groupOrder do
        local v4key = rs.groupOrder[i]
        updateItemDBEntry(v4key, rs.groupLink[v4key])
    end

    local realmId, realm = realmIdentity()
    local faction = UnitFactionGroup and UnitFactionGroup("player") or nil
    -- ADR 0471: the scanner is named by the client's full name (surname included),
    -- not UnitName's first return, which drops the surname on build 70009+.
    local charName = GetUnitName and GetUnitName("player", false) or nil
    -- ADR 0323 R11: a skipped row never lands in the record at all, so the listing
    -- count reported (and recorded) is the total MINUS whatever was skipped -- every
    -- other row ends up recorded, late or not.
    local recordedCount = rs.total - rs.skippedCount
    local record = {
        ts = GetServerTime and GetServerTime() or 0,
        realm = realm,
        realmId = realmId,
        faction = faction,
        region = tostring(GetCurrentRegion and GetCurrentRegion() or ""),
        char = (charName and realm) and (charName .. "-" .. realm) or charName,
        shortChar = charName,
        count = recordedCount,
        itemsCount = #rs.groupOrder,
        timeLeftRule = 1,   -- ADR 0421 D2: time left is the legacy band the call answers
        dataFormatVersion = 6,
        dataFormatInfo = DATA_FORMAT_INFO,
        data = dataBlob,
    }
    ah[#ah + 1] = record

    latestScan = {
        ts = record.ts,
        realm = record.realm,
        realmId = record.realmId,
        listingsByItemId = rs.listingsByItemId,
    }

    runScanCallbacks()

    -- ADR 0323 R3/R11: the finish line, naming the listing count and the distinct
    -- item (v4key) count -- gaining ", <n> skipped"/", <n> late" clauses, each only
    -- when its count is non-zero, before the trailing period. The absence of this
    -- line entirely (a silent refusal, or an ignored further firing) is itself the
    -- report that no answer came/was recorded.
    local msg = "Ironledger_Market: scan finished. " .. tostring(recordedCount)
        .. " listings, " .. tostring(#rs.groupOrder) .. " items"
    if rs.skippedCount > 0 then
        msg = msg .. ", " .. tostring(rs.skippedCount) .. " skipped"
    end
    if rs.lateCount > 0 then
        msg = msg .. ", " .. tostring(rs.lateCount) .. " late"
    end
    say(msg .. ".")
end

-- ADR 0323 R11: once the last batch has landed, finish immediately if nothing is
-- still pending, or arm the 2s grace timer (once) if something is. Called both right
-- after the last batch lands and whenever a pending row resolves early (so a scan
-- whose last pending row loads before the grace timer fires finishes right then,
-- never waiting out the rest of the window).
local function checkReadProgress(rs)
    if rs.nextIndex <= rs.total then return end
    if #rs.pending == 0 then
        finishScanRead(rs)
        return
    end
    if rs.graceArmed then return end
    rs.graceArmed = true
    C_Timer.After(REPLICATE_GRACE_SECONDS, function()
        if readState ~= rs then return end
        for _, entry in ipairs(rs.pending) do
            local _name, _texture, count, _qualityID, _usable, _level, _levelType,
                  minBid, _minIncrement, buyoutPrice, bidAmount, _highBidder,
                  _bidderFullName, _owner, _ownerFullName, _saleStatus, itemID =
                C_AuctionHouse.GetReplicateItemInfo(entry.index)
            if itemID ~= nil then
                recordReplicateRow(rs, entry.index, itemID, count, buyoutPrice,
                    minBid, bidAmount)
                rs.lateCount = rs.lateCount + 1
            end
        end
        rs.pending = {}
        finishScanRead(rs)
    end)
end

-- ADR 0323 R10: read at most REPLICATE_BATCH_SIZE rows, then -- if more remain --
-- schedule the next batch on a LATER frame (C_Timer.After) rather than looping
-- through the whole answer in one pass.
local function readNextBatch(rs)
    if readState ~= rs then return end
    local endIndex = math.min(rs.nextIndex + REPLICATE_BATCH_SIZE - 1, rs.total)
    for i = rs.nextIndex, endIndex do
        readRowAtIndex(rs, i)
    end
    rs.nextIndex = endIndex + 1

    if rs.nextIndex <= rs.total then
        C_Timer.After(0, function() readNextBatch(rs) end)
        return
    end
    checkReadProgress(rs)
end

-- ADR 0323 R11: a pending row's item finished loading (or definitively failed to) --
-- re-read it by index. Only a report of SUCCESS retries the read (a failure leaves
-- it pending for the grace timeout to record whatever it answers); an item id with
-- no pending row at all (a different item, or already resolved) is a no-op.
local function onItemDataLoadResult(itemID, success)
    local rs = readState
    if not rs or not success then return end

    local toRetry, remaining = {}, {}
    for _, entry in ipairs(rs.pending) do
        if entry.itemID == itemID then
            toRetry[#toRetry + 1] = entry
        else
            remaining[#remaining + 1] = entry
        end
    end
    if #toRetry == 0 then return end
    rs.pending = remaining

    for _, entry in ipairs(toRetry) do
        readRowAtIndex(rs, entry.index)
    end
    checkReadProgress(rs)
end

-- ADR 0323 R2/R10: `REPLICATE_ITEM_LIST_UPDATE` carries no requester, and the game
-- fires it MANY times per snapshot (measured on the Forever beta). Only the FIRST
-- firing that follows this addon's own outstanding request starts a read at all --
-- every further firing (another addon's own request, or one landing mid-read/after
-- this one already finished) is ignored outright, never even calling
-- `GetNumReplicateItems`.
local function handleReplicateUpdate()
    if readState ~= nil then return end
    if not requestOutstanding then return end
    -- ADR 0475 R2: the deadline is inclusive and applies here too, so an answer past
    -- it is never read, whether or not a tick ran in between.
    abandonTimedOutRequest()
    if not requestOutstanding then return end

    local n = C_AuctionHouse.GetNumReplicateItems and C_AuctionHouse.GetNumReplicateItems() or 0
    local rs = {
        total = n, nextIndex = 1,
        groupOrder = {}, groupAuctions = {}, groupLink = {}, listingsByItemId = {},
        pending = {}, requestedItemIds = {}, skippedCount = 0, lateCount = 0,
        graceArmed = false,
    }
    readState = rs
    readNextBatch(rs)
end

-- ── LEGACY arm: AHDB's own end-of-scan hook, wrapped (moved from AuctionFlipper,
-- ADR 0291 D10's contract) ────────────────────────────────────────────────────────
local ahEndOfScanWrapped = false

local function installAHendOfScanWrap()
    if ahEndOfScanWrapped then return end
    if type(AuctionDB) ~= "table" then return end
    if type(AuctionDB.AHendOfScanCB) ~= "function" then return end

    local original = AuctionDB.AHendOfScanCB
    AuctionDB.AHendOfScanCB = function(self, ...)
        original(self, ...)
        runScanCallbacks()
    end
    ahEndOfScanWrapped = true
end

-- ── restore the latest scan after /reload (D4, modern arm only) ─────────────────
-- issue #72: the real client assigns an addon's SavedVariables globals only AFTER its
-- files have finished executing, immediately before firing `ADDON_LOADED` for that
-- addon's own folder name -- so `Ironledger_MarketDB` is still nil at this point in file
-- load, and a top-level read here always misses. The restore now runs from the
-- ADDON_LOADED handler below (foundationFrame's OnEvent), which fires once
-- SavedVariables genuinely hold their file-backed value. It runs the scan callbacks
-- right after restoring so a feature module (AuctionFlipper) restages from the
-- restored scan exactly as it would from a freshly landed one.
local function restoreLatestScanFromSavedVariables()
    if not (isModern and Ironledger_MarketDB and type(Ironledger_MarketDB.ah) == "table") then
        return
    end
    local ah = Ironledger_MarketDB.ah
    local last = ah[#ah]
    if last then
        latestScan = {
            ts = last.ts,
            realm = last.realm,
            realmId = last.realmId,
            listingsByItemId = decodeDataBlobToListings(last.data),
        }
        runScanCallbacks()
    end
end

-- ── events ────────────────────────────────────────────────────────────────────
local foundationFrame = CreateFrame("Frame")
foundationFrame:RegisterEvent("AUCTION_HOUSE_SHOW")
foundationFrame:RegisterEvent("AUCTION_HOUSE_CLOSED")
if isModern then
    foundationFrame:RegisterEvent("REPLICATE_ITEM_LIST_UPDATE")
    -- ADR 0323 R11: a pending row's item data finishing (or failing to) load.
    foundationFrame:RegisterEvent("ITEM_DATA_LOAD_RESULT")
end
-- issue #72 -- the real client's own signal that Ironledger_MarketDB now holds its final,
-- file-backed value (or is genuinely absent on a first-ever login).
foundationFrame:RegisterEvent("ADDON_LOADED")

-- ADR 0323 R1: AUCTION_HOUSE_SHOW tracks whether the AH is open (so RequestScan's
-- guard and Era's AHDB wrap keep working). On the modern arm it also starts the 1s
-- schedule ticker (ADR 0388 D1) and may send the automatic attempt, but only when the
-- interval allows it (ADR 0455 D1, below).
foundationFrame:SetScript("OnEvent", function(self, event, ...)
    if event == "AUCTION_HOUSE_SHOW" then
        if isModern then
            ahOpen = true
            readAnchor()   -- pin a future-dated stored anchor to this moment (ADR 0388 R3)
            startSchedule()
            -- ADR 0455 D1 (amending 0388 D1): the quiet automatic attempt on open is
            -- sent only when the realm has no valid anchor or the interval has run out;
            -- inside the interval the ticker alone sends it, when the anchor allows.
            -- computeNextDue() is the one due computation (nil = no anchor, send).
            local due = computeNextDue()
            if due == nil or (GetServerTime and GetServerTime() >= due) then
                sendRequest(true)
            end
        else
            installAHendOfScanWrap()
        end
    elseif event == "AUCTION_HOUSE_CLOSED" then
        if isModern then
            ahOpen = false
            -- ADR 0323 R6: closing the auction house abandons an outstanding
            -- request the same way the answer timeout does, so a late answer after
            -- the close is never recorded either (R2).
            requestOutstanding = false
            requestStartedAt = nil
            requestAutomatic = false
            stopSchedule()
            -- ADR 0323 R10 / 0475 R4: a batched read still mid-flight when the AH
            -- closes is abandoned; its stale scheduled batches and grace timer
            -- become no-ops (checked by identity against readState).
            readState = nil
        end
    elseif event == "REPLICATE_ITEM_LIST_UPDATE" then
        handleReplicateUpdate()
    elseif event == "ITEM_DATA_LOAD_RESULT" then
        onItemDataLoadResult(...)
    elseif event == "ADDON_LOADED" then
        local addonName = ...
        if addonName == "Ironledger_Market" then
            restoreLatestScanFromSavedVariables()
        end
    end
end)

-- ── the on-request entry points (D1.4, amended by ADR 0323 R4): a slash command and
-- the Vendor Flips window's own on-screen Scan button (`Features/AuctionFlipper.lua`,
-- modern arm only), both landing on Ironledger_Market.RequestScan() -- the ONLY way a
-- scan ever happens (R1). There are no key bindings of any kind (R4): actions are
-- on-screen buttons. The `interval` subcommand is removed outright (R1): an
-- unrecognized subcommand (including the old "interval") falls through to the usage
-- line, which names `scan` only.
SLASH_MARKETSCANNER1 = "/marketscanner"
SlashCmdList["MARKETSCANNER"] = function(msg)
    msg = msg or ""
    local sub = msg:match("^(%S*)") or ""
    if sub == "scan" then
        Ironledger_Market.RequestScan()
    else
        say("Ironledger_Market: usage - /marketscanner scan.")
    end
end
