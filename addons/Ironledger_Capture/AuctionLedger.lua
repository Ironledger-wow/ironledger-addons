-- Ironledger_Capture auction ledger (ADR 0337: D1, D3 to D6, D9, D11, rulings R1 to R11; ADR 0389; ADR 0451).
--
-- Where no third-party addon records auction activity (Journalator is absent), Ironledger_Capture
-- writes its own per-character ["auctionLedger"] section: one dated row per auction posted,
-- cancelled, bought or sold, one row per sale notification, and one candidate row per mail shaped
-- like an auction expiry (ADR 0398). Bids are not captured here.
--
-- Measured (Forever 1.60.1.69913 `auction`, 69977 `auction_post`): none of the post or cancel
-- calls moves money or answers anything. A post is confirmed by AUCTION_HOUSE_AUCTION_CREATED
-- (auctionID) and its deposit leaves the balance in a PLAYER_MONEY after it; a refused post draws
-- AUCTION_HOUSE_SHOW_ERROR and nothing else. A cancel is confirmed by AUCTION_CANCELED, whose
-- argument is 111 on one build and the auction id on another, and which also fires after a
-- purchase, so its argument is never read.
--
-- One action QUEUE in call order (R7): each PostItem / PostCommodity / CancelAuction post-hook
-- appends a pending action stamped at the hook (PlaceBid arms a buyout, below). CREATED books the OLDEST pending post (the auction
-- id is the event's), AUCTION_CANCELED the oldest pending cancel, SHOW_ERROR drops the oldest
-- pending action of any kind. An action older than AUCTION_WINDOW_SEC is dropped unwritten
-- when the next event is handled; PLAYER_LOGOUT empties the queue.
--
-- The deposit (R8): a written post awaits its deposit for AUCTION_WINDOW_SEC after CREATED. A
-- PLAYER_MONEY whose balance is below the post call's balance sets `deposit` on that written
-- ring entry, only while exactly ONE written post awaits (with two or more the fall is
-- attributed to none). A rise, an unreadable balance or a late fall sets nothing.
--
-- A cancel's item and quantity come from the owner-list row of its auction, read in the hook
-- (R9); an auction not on the list arms nothing.
--
-- A purchase (ADR 0451) is recorded when it is bought, never read from the "Auction won" mail: a
-- buyer-invoice collection writes nothing. An item BUYOUT is armed at the C_AuctionHouse.PlaceBid
-- post-hook (the auction is looked up by id in the item search results the client holds, found
-- through the itemKeys ITEM_SEARCH_RESULTS_UPDATED announced; the amount must equal its buyout, a
-- bid arms nothing) into the action queue, and AUCTION_HOUSE_PURCHASE_COMPLETED books the oldest
-- pending buyout with the same auction id. A COMMODITY purchase is one at a time, held apart from
-- the queue: StartCommoditiesPurchase arms it (replacing an unconfirmed one), COMMODITY_PRICE_UPDATED
-- prices it, ConfirmCommoditiesPurchase (same item and quantity) commits it, and
-- COMMODITY_PURCHASE_SUCCEEDED writes it at the paid total of the quote; FAILED, a cancel,
-- AUCTION_HOUSE_CLOSED and PLAYER_LOGOUT drop it. The window runs from PlaceBid / from Confirm.
-- The row is stamped at the completion event.
--
-- An expiry (ADR 0398, 0337 D12) is read from the committed collection (ns.RegisterMailCollected): a mail whose
-- invoice was read and is absent, with money 0, COD 0, wasReturned false (the header's 10th
-- return) and exactly one attachment. Each of those must be readable; nil is not a candidate,
-- and neither is a countdown the header does not state. Sender and subject are never read, so a
-- cancellation return or a player's mail of this shape is a candidate too: the ingest matches it
-- to a posting that was not cancelled and has ended by the mail's arrival, or drops it.
--
-- A sale (ADR 0389) is two rows. AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION(notification, text,
-- auctionID) with notification 4 (AuctionSold) and a whole auction id appends a `sold` row; the
-- text is never read. The sale mail carries money and no attachment, so 0399's confirmed
-- collection never fires for it. Its `seller` row is built on the confirmed CASH collection
-- (ADR 0404 D4): Ironledger_Capture.lua arms a receipt at the TakeInboxMoney / AutoLootMailItem
-- post-hooks, books it on the PLAYER_MONEY rise equal to its money, and calls the
-- ns.RegisterMailMoneyCollected callbacks. A receipt whose invoice is a "seller" with readable
-- money, total, quantity, deposit, cut and countdown writes the row, stamped with the hook's ts.
-- There is no sales queue here any more. The time is paired at ingest (D4, D5).
--
-- Section entries (a nil field is omitted; name is the client's item name at that moment, R1):
--   post:   { kind = "post", ts, auctionId, itemId, name?, qty, buyout, duration, deposit?, link? }
--           buyout is the listed buyout TOTAL (a commodity's unit price times the quantity);
--           duration is the call's raw argument; link (ADR 0448 D7) is the posted item's hyperlink,
--           verbatim, read in the post-hook (a non-empty, non-secret string, else omitted).
--   cancel: { kind = "cancel", ts, auctionId, itemId, name?, qty }
--   purchase: { kind = "purchase", ts, itemId, name?, qty, paid, counterparty?, link?, vendorPrice?, flip }
--           flip (ADR 0623) is true when Ironledger_Market's Vendor Flipper made the buy (its marker read in the
--           PlaceBid / StartCommoditiesPurchase hook), else false; always present.
--           ts is the completion event's; paid is the total; a commodity has no counterparty;
--           link is an item buyout's search result itemLink (a commodity has no variant, none).
--           vendorPrice (ADR 0462 D7) is the vendor's per-unit price read at the arming hook (C_Item.GetItemInfo's
--           sellPrice, 11th return; on the link where the result has one, else the id), carried to
--           completion; omitted unless a whole positive answer.
--   expired: { kind = "expired", ts, daysLeft, itemId, name?, qty }
--           ts is the collection's; qty is the attachment's count.
--   sold:   { kind = "sold", ts, auctionId }
--           ts is the notification's.
--   seller: { kind = "seller", ts, daysLeft, name?, qty, total, deposit, cut, counterparty? }
--           ts is the collecting hook's; total = 4th, deposit = 6th, cut = 7th, qty = 11th,
--           counterparty = 3rd when a non-empty string (a commodity sale's is empty).
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent /
-- ns.onLedgerHook / ns.ledgerGated).

local _, ns = ...

local AUCTION_LEDGER_CAP = 500   -- ring-buffer rows per character (FIFO)
local AUCTION_WINDOW_SEC = 10    -- an event is attributed to an action only this soon after it

local onLedgerEvent = ns.onLedgerEvent
local onLedgerHook = ns.onLedgerHook

local actions = {}    -- pending posts, cancels and buyouts, oldest first
local awaiting = {}   -- written posts awaiting their deposit: { ts, balance, row }
local itemKeys = {}   -- itemKeys ITEM_SEARCH_RESULTS_UPDATED announced since the house opened
local commodity = nil -- the one commodity purchase: { itemId, qty, total?, ts? (set at Confirm) }

local readBalance = ns.readBalance   -- ADR 0404 D5: the one balance reader

-- A positive whole number that is not secret, else nil.
local function wholeCount(v)
    v = ns.cleanNumber(v)
    if not v or v <= 0 or v ~= math.floor(v) then return nil end
    return v
end

-- A non-empty, non-secret string, else nil.
local function cleanText(v)
    if type(v) ~= "string" or v == "" or ns.isSecret(v) then return nil end
    return v
end

-- ADR 0462 D7: the vendor's per-unit price for `key` (an item link or an item id), read from
-- C_Item.GetItemInfo's eleventh return, sellPrice. A whole, positive, non-secret answer, else
-- nil (absent is never 0); a client without the call, or one that raises, answers nil.
local function vendorPriceOf(key)
    if key == nil or not C_Item or not C_Item.GetItemInfo then return nil end
    local ok, _, _, _, _, _, _, _, _, _, _, sell = pcall(C_Item.GetItemInfo, key)
    if not ok then return nil end
    return wholeCount(sell)
end

local function itemName(itemId)
    return cleanText((ns.itemInfoByID(itemId)))
end

-- Drop the actions and awaiting posts older than the window.
local function dropStale(now)
    local live = {}
    for _, a in ipairs(actions) do
        if now - a.ts <= AUCTION_WINDOW_SEC then live[#live + 1] = a end
    end
    actions = live
    live = {}
    for _, w in ipairs(awaiting) do
        if now - w.ts <= AUCTION_WINDOW_SEC then live[#live + 1] = w end
    end
    awaiting = live
end

-- Remove and return the oldest pending action of `kind` (any kind when nil).
local function popOldest(kind)
    for i, a in ipairs(actions) do
        if kind == nil or a.kind == kind then return table.remove(actions, i) end
    end
    return nil
end

local function armPost(itemLocation, duration, quantity, total)
    local ok, id = pcall(C_Item.GetItemID, itemLocation)
    local itemId = ok and wholeCount(id) or nil
    local qty = wholeCount(quantity)
    duration = ns.cleanNumber(duration)
    if not itemId or not qty or not total or not duration or duration ~= math.floor(duration) then
        return
    end
    -- ADR 0448 D7: the posted item's hyperlink, read here (the item leaves the slot once the
    -- post is confirmed). C_Item.GetItemLink is outside the availability set: absent or
    -- raising it loses only the link.
    local okLink, link = pcall(C_Item.GetItemLink, itemLocation)
    actions[#actions + 1] = { kind = "post", ts = time(), itemId = itemId, name = itemName(itemId),
                              qty = qty, buyout = total, duration = duration,
                              link = okLink and cleanText(link) or nil,
                              balance = readBalance() }
end

onLedgerHook("C_AuctionHouse.PostItem", function(itemLocation, duration, quantity, _, buyout)
    armPost(itemLocation, duration, quantity, wholeCount(buyout))
end)

onLedgerHook("C_AuctionHouse.PostCommodity", function(itemLocation, duration, quantity, unitPrice)
    local unit, qty = wholeCount(unitPrice), wholeCount(quantity)
    armPost(itemLocation, duration, quantity, unit and qty and unit * qty or nil)
end)

onLedgerHook("C_AuctionHouse.CancelAuction", function(auctionId)
    auctionId = wholeCount(auctionId)
    if not auctionId then return end
    local ok, owned = pcall(C_AuctionHouse.GetOwnedAuctions)
    if not ok or type(owned) ~= "table" then return end
    for _, row in ipairs(owned) do
        if type(row) == "table" and ns.cleanNumber(row.auctionID) == auctionId then
            local key = row.itemKey
            local itemId = type(key) == "table" and wholeCount(key.itemID) or nil
            local qty = wholeCount(row.quantity)
            if not itemId or not qty then return end
            actions[#actions + 1] = { kind = "cancel", ts = time(), auctionId = auctionId,
                                      itemId = itemId, name = itemName(itemId), qty = qty }
            return
        end
    end
end)

onLedgerEvent("AUCTION_HOUSE_AUCTION_CREATED", function(auctionId)
    local now = time()
    dropStale(now)
    local p = popOldest("post")
    auctionId = wholeCount(auctionId)
    if not p or not auctionId then return end
    local row = { ["kind"] = "post", ["ts"] = p.ts, ["auctionId"] = auctionId,
                  ["itemId"] = p.itemId, ["name"] = p.name, ["qty"] = p.qty,
                  ["buyout"] = p.buyout, ["duration"] = p.duration, ["link"] = p.link }
    ns.ringAppend("auctionLedger", row, AUCTION_LEDGER_CAP)
    if p.balance then awaiting[#awaiting + 1] = { ts = now, balance = p.balance, row = row } end
end)

onLedgerEvent("AUCTION_CANCELED", function()
    dropStale(time())
    local c = popOldest("cancel")
    if not c then return end
    ns.ringAppend("auctionLedger", { ["kind"] = "cancel", ["ts"] = c.ts,
        ["auctionId"] = c.auctionId, ["itemId"] = c.itemId, ["name"] = c.name,
        ["qty"] = c.qty }, AUCTION_LEDGER_CAP)
end)

onLedgerEvent("AUCTION_HOUSE_SHOW_ERROR", function()
    dropStale(time())
    popOldest(nil)
end)

onLedgerEvent("PLAYER_MONEY", function()
    dropStale(time())
    if #awaiting ~= 1 then return end
    local balance = readBalance()
    local w = awaiting[1]
    if not balance or balance >= w.balance then return end
    w.row["deposit"] = w.balance - balance
    awaiting = {}
end)

onLedgerEvent("PLAYER_LOGOUT", function() actions = {}; awaiting = {}; commodity = nil end)

-- ── purchases (ADR 0451) ────────────────────────────────────────────────────

onLedgerEvent("ITEM_SEARCH_RESULTS_UPDATED", function(itemKey)
    if type(itemKey) ~= "table" or ns.isSecret(itemKey) then return end
    for _, k in ipairs(itemKeys) do
        if k == itemKey then return end
    end
    itemKeys[#itemKeys + 1] = itemKey
end)

-- The held search result for `auctionId`, or nil.
local function findResult(auctionId)
    for _, key in ipairs(itemKeys) do
        local okN, n = pcall(C_AuctionHouse.GetNumItemSearchResults, key)
        n = okN and ns.cleanNumber(n) or nil
        for i = 1, n or 0 do
            local ok, r = pcall(C_AuctionHouse.GetItemSearchResultInfo, key, i)
            if ok and type(r) == "table" and ns.cleanNumber(r.auctionID) == auctionId then
                return r
            end
        end
    end
    return nil
end

-- ADR 0623 D2: whether Ironledger_Market's Vendor Flipper marked the call being hooked. Read lazily,
-- strictly true; a raising read is false.
local function flipMarked()
    local ok, v = pcall(function()
        return type(Ironledger_Market) == "table" and Ironledger_Market.flipPurchase == true
    end)
    return ok and v == true
end

onLedgerHook("C_AuctionHouse.PlaceBid", function(auctionId, amount)
    auctionId, amount = wholeCount(auctionId), wholeCount(amount)
    if not auctionId or not amount then return end
    local r = findResult(auctionId)
    if not r or wholeCount(r.buyoutAmount) ~= amount then return end
    local key = r.itemKey
    local itemId = type(key) == "table" and wholeCount(key.itemID) or nil
    if not itemId then return end
    -- ADR 0451 I8: a buyout is one unit; a result's `quantity` counts a group of one-unit
    -- auctions (0322 R6), so it is never read.
    -- ADR 0462 D7: the vendor's price now, on the result's link when it has one (no second
    -- read by id when the link goes unanswered), else on the id.
    local link = cleanText(r.itemLink)
    actions[#actions + 1] = { kind = "buyout", ts = time(), auctionId = auctionId,
                              itemId = itemId, name = itemName(itemId), qty = 1, paid = amount,
                              link = link, vendorPrice = vendorPriceOf(link or itemId),
                              flip = flipMarked(),
                              counterparty = type(r.owners) == "table" and cleanText(r.owners[1])
                                  or nil }
end)

onLedgerEvent("AUCTION_HOUSE_PURCHASE_COMPLETED", function(auctionId)
    dropStale(time())
    auctionId = wholeCount(auctionId)
    if not auctionId then return end
    for i, a in ipairs(actions) do
        if a.kind == "buyout" and a.auctionId == auctionId then
            table.remove(actions, i)
            ns.ringAppend("auctionLedger", { ["kind"] = "purchase", ["ts"] = time(),
                ["itemId"] = a.itemId, ["name"] = a.name, ["qty"] = a.qty, ["paid"] = a.paid,
                ["counterparty"] = a.counterparty, ["link"] = a.link,
                ["vendorPrice"] = a.vendorPrice, ["flip"] = a.flip == true }, AUCTION_LEDGER_CAP)
            return
        end
    end
end)

onLedgerHook("C_AuctionHouse.StartCommoditiesPurchase", function(itemId, quantity)
    commodity = nil
    itemId, quantity = wholeCount(itemId), wholeCount(quantity)
    if itemId and quantity then
        commodity = { itemId = itemId, qty = quantity, vendorPrice = vendorPriceOf(itemId),
                      flip = flipMarked() }
    end
end)

onLedgerEvent("COMMODITY_PRICE_UPDATED", function(_, totalPrice)
    if not commodity or commodity.ts then return end
    commodity.total = wholeCount(totalPrice)
end)

onLedgerHook("C_AuctionHouse.ConfirmCommoditiesPurchase", function(itemId, quantity)
    if not commodity then return end
    if wholeCount(itemId) ~= commodity.itemId or wholeCount(quantity) ~= commodity.qty then
        commodity = nil
        return
    end
    if commodity.total then commodity.ts = time() end
end)

onLedgerHook("C_AuctionHouse.CancelCommoditiesPurchase", function() commodity = nil end)

onLedgerEvent("COMMODITY_PURCHASE_FAILED", function() commodity = nil end)

onLedgerEvent("COMMODITY_PURCHASE_SUCCEEDED", function()
    local c = commodity
    commodity = nil
    local now = time()
    if not c or not c.ts or now - c.ts > AUCTION_WINDOW_SEC then return end
    ns.ringAppend("auctionLedger", { ["kind"] = "purchase", ["ts"] = now,
        ["itemId"] = c.itemId, ["name"] = itemName(c.itemId), ["qty"] = c.qty,
        ["paid"] = c.total, ["vendorPrice"] = c.vendorPrice, ["flip"] = c.flip == true }, AUCTION_LEDGER_CAP)
end)

onLedgerEvent("AUCTION_HOUSE_CLOSED", function() itemKeys = {}; commodity = nil end)

-- An expiry candidate (ADR 0398): an invoice-less, money 0, COD 0, not-returned, one-attachment
-- mail with a stated countdown that also cannot be replied to (ADR 0429: a player's mail can be).
local function recordExpiry(record)
    if record.invoiceRead ~= true or record.invoice ~= nil or record.money ~= 0
        or record.cod ~= 0 or record.itemCount ~= 1 or record.wasReturned ~= false
        or record.canReply ~= false then
        return
    end
    local itemId, qty = wholeCount(record.itemId), wholeCount(record.qty)
    local daysLeft = ns.cleanNumber(record.daysLeft)
    if not itemId or not qty or not daysLeft then return end
    ns.ringAppend("auctionLedger", { ["kind"] = "expired", ["ts"] = record.ts,
        ["daysLeft"] = daysLeft, ["itemId"] = itemId, ["name"] = cleanText(record.name),
        ["qty"] = qty }, AUCTION_LEDGER_CAP)
end

ns.RegisterMailCollected(ns.ledgerGated(function(record)
    local inv = record.invoice
    if inv == nil then return recordExpiry(record) end
    -- ADR 0451 D6: a buyer-invoice collection writes nothing; the purchase was recorded when bought.
end))

-- ── sales (ADR 0389, ADR 0404 D4) ───────────────────────────────────────────

-- A whole number of at least 0 that is not secret, else nil.
local function wholeAmount(v)
    v = ns.cleanNumber(v)
    if not v or v < 0 or v ~= math.floor(v) then return nil end
    return v
end

onLedgerEvent("AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION", function(notification, _, auctionId)
    auctionId = wholeCount(auctionId)
    if ns.cleanNumber(notification) ~= 4 or not auctionId then return end
    ns.ringAppend("auctionLedger", { ["kind"] = "sold", ["ts"] = time(),
        ["auctionId"] = auctionId }, AUCTION_LEDGER_CAP)
end)

-- The seller row is built on the balance-confirmed cash collection (ns.RegisterMailMoneyCollected):
-- a receipt whose invoice is a seller's, read by position (name 2nd, buyer 3rd, total 4th,
-- deposit 6th, cut 7th, quantity 11th) with the header's money and countdown.
ns.RegisterMailMoneyCollected(ns.ledgerGated(function(receipt)
    local inv = receipt.invoice
    if type(inv) ~= "table" or inv[1] ~= "seller" then return end
    local money, daysLeft = wholeCount(receipt.money), ns.cleanNumber(receipt.daysLeft)
    local total, qty = wholeCount(inv[4]), wholeCount(inv[11])
    local deposit, cut = wholeAmount(inv[6]), wholeAmount(inv[7])
    if not money or not daysLeft or not total or not qty or not deposit or not cut then return end
    ns.ringAppend("auctionLedger", { ["kind"] = "seller", ["ts"] = receipt.ts,
        ["daysLeft"] = daysLeft, ["name"] = cleanText(inv[2]), ["qty"] = qty,
        ["total"] = total, ["deposit"] = deposit, ["cut"] = cut,
        ["counterparty"] = cleanText(inv[3]) }, AUCTION_LEDGER_CAP)
end))
