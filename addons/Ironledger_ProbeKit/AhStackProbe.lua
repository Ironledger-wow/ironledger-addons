-- Ironledger_ProbeKit auction-stack probe recorder (this repository's issue #51: what a vendor
-- flip's margin is judged over). Dev-only like all of ProbeKit (ADR 0008).
--
-- TEMPORARY. This module exists only while #51 is undecided and is removed (file, .toc line, its
-- Tests.lua entry and its spec) when #51's decision is built. Ironledger ADR 0322 R6 measured that
-- an item search result groups identical auctions, but only for one-unit auctions; how many units
-- one auction of a stacking non-commodity item holds, and so whether `buyoutAmount` and `quantity`
-- are per auction, per unit or per group, is unmeasured. This recorder keeps each answer as the
-- client gives it, to compare against the scan's own listings of the same item.
--
-- It appends to `Ironledger_ProbeKitDB.probes.ahStacks` (a ROOT section, the PROBE_CAP newest) one
-- entry on each ITEM_SEARCH_RESULTS_UPDATED and COMMODITY_SEARCH_RESULTS_UPDATED: the event ("item"
-- or "commodity"), a per-load sequence number, time(), the item key, `commodity` (GetItemKeyInfo's
-- isCommodity), `stack` and `vendor` (C_Item.GetItemInfo's stack count and sell price), `n` (the
-- number of results) and `rows`, the first MAX_ROWS results field by field. Owners are kept as a
-- count, never names. A nil answer is an ABSENT field; a secret one is absent too, and its row
-- carries `secret = true`. Nothing is ever printed to chat. A failure records an `error` entry.

local _, ns = ...

local PROBE_CAP = 200
local MAX_ROWS = 50

local seq = 0

local function plain(v, row)
    if ns.isSecret(v) then row["secret"] = true; return nil end
    local t = type(v)
    if t == "number" or t == "string" or t == "boolean" then return v end
    return nil
end

-- Result field -> saved name, for each kind of answer.
local ITEM_FIELDS = {
    { "auctionID", "auction" }, { "buyoutAmount", "buyout" }, { "bidAmount", "bid" },
    { "minBid", "minBid" }, { "quantity", "qty" }, { "timeLeft", "band" },
    { "totalNumberOfOwners", "owners" }, { "containsOwnerItem", "own" },
    { "containsAccountItem", "account" }, { "itemLink", "link" },
}
local COMMODITY_FIELDS = {
    { "auctionID", "auction" }, { "unitPrice", "unit" }, { "quantity", "qty" },
    { "timeLeftSeconds", "secs" }, { "totalNumberOfOwners", "owners" },
    { "numOwnerItems", "ownQty" }, { "containsOwnerItem", "own" },
    { "containsAccountItem", "account" },
}

local function readRow(r, fields)
    local row = {}
    if ns.isSecret(r) or type(r) ~= "table" then
        row["secret"] = true
        return row
    end
    for _, f in ipairs(fields) do row[f[2]] = plain(r[f[1]], row) end
    return row
end

local function readItem(entry, itemID, itemKey)
    local kinfo = C_AuctionHouse.GetItemKeyInfo
    if type(kinfo) == "function" then
        local ok, info = pcall(kinfo, itemKey)
        if ok and type(info) == "table" and not ns.isSecret(info) then
            entry["commodity"] = plain(info.isCommodity, entry)
        end
    end
    local getInfo = type(C_Item) == "table" and C_Item.GetItemInfo or nil
    if type(getInfo) == "function" then
        local ok, _, _, _, _, _, _, _, stack, _, _, sell = pcall(getInfo, itemID)
        if ok then
            entry["stack"] = plain(stack, entry)
            entry["vendor"] = plain(sell, entry)
        end
    end
end

local function record(kind, build)
    local entry = { ["ev"] = kind, ["ts"] = time() }
    local ok, err = pcall(build, entry)
    if not ok then entry["error"] = tostring(err) end
    seq = seq + 1
    entry["seq"] = seq
    pcall(ns.probeAppend, "ahStacks", entry, PROBE_CAP)
end

local function readRows(entry, n, get, fields)
    entry["n"] = plain(n, entry)
    local rows = {}
    if type(entry["n"]) == "number" then
        for i = 1, math.min(entry["n"], MAX_ROWS) do
            rows[#rows + 1] = readRow(get(i), fields)
        end
    end
    entry["rows"] = rows
end

ns.on("ITEM_SEARCH_RESULTS_UPDATED", function(itemKey)
    record("item", function(entry)
        if ns.isSecret(itemKey) or type(itemKey) ~= "table" then
            entry["secret"] = true
            return
        end
        local key = {}
        key["id"] = plain(itemKey.itemID, key)
        key["lvl"] = plain(itemKey.itemLevel, key)
        key["sfx"] = plain(itemKey.itemSuffix, key)
        entry["key"] = key
        readItem(entry, itemKey.itemID, itemKey)
        readRows(entry, C_AuctionHouse.GetNumItemSearchResults(itemKey),
            function(i) return C_AuctionHouse.GetItemSearchResultInfo(itemKey, i) end, ITEM_FIELDS)
    end)
end)

ns.on("COMMODITY_SEARCH_RESULTS_UPDATED", function(itemID)
    record("commodity", function(entry)
        if ns.isSecret(itemID) or type(itemID) ~= "number" then
            entry["secret"] = true
            return
        end
        entry["key"] = { ["id"] = itemID }
        readItem(entry, itemID, C_AuctionHouse.MakeItemKey(itemID))
        readRows(entry, C_AuctionHouse.GetNumCommoditySearchResults(itemID),
            function(i) return C_AuctionHouse.GetCommoditySearchResultInfo(itemID, i) end,
            COMMODITY_FIELDS)
    end)
end)
