-- CharacterTracker auction ledger (ADR 0337: D1, D3 to D6, D9, D11, rulings R1 to R11; ADR 0389).
--
-- Where no third-party addon records auction activity (Journalator is absent), CharacterTracker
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
-- appends a pending action stamped at the hook. CREATED books the OLDEST pending post (the auction
-- id is the event's), AUCTION_CANCELED the oldest pending cancel, SHOW_ERROR drops the oldest
-- pending action of either kind. An action older than AUCTION_WINDOW_SEC is dropped unwritten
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
-- A purchase (R2, R4, R11) is read from the collection CharacterTracker.lua commits once the
-- server confirms it (ADR 0399, ns.RegisterMailCollected): a mail whose hook-time invoice type is
-- the literal "buyer", read by position: total paid = 4th, quantity = 11th (never the 5th, the
-- buyout), seller = 3rd when a non-empty string. The quantity must equal the attachment's count.
-- One committed collection is one row; a dropped collection writes nothing. The subject is
-- never read.
--
-- An expiry (ADR 0398, 0337 D12) is read from the same committed collection: a mail whose
-- invoice was read and is absent, with money 0, COD 0, wasReturned false (the header's 10th
-- return) and exactly one attachment. Each of those must be readable; nil is not a candidate,
-- and neither is a countdown the header does not state. Sender and subject are never read, so a
-- cancellation return or a player's mail of this shape is a candidate too: the ingest matches it
-- to a posting that was not cancelled and has ended by the mail's arrival, or drops it.
--
-- A sale (ADR 0389) is two rows. AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION(notification, text,
-- auctionID) with notification 4 (AuctionSold) and a whole auction id appends a `sold` row; the
-- text is never read. The sale mail carries money and no attachment, so 0399's confirmed
-- collection never fires for it: the TakeInboxMoney and AutoLootMailItem post-hooks read the
-- header (money 5th, countdown 7th) and the invoice by position, and a "seller" invoice with
-- readable money, total, quantity, deposit, cut and countdown arms a pending sale. Pending sales
-- form a SALES QUEUE in VendorLedger.lua's idiom: the balance is read when the first is queued
-- onto an empty queue and refreshed at every PLAYER_MONEY; a PLAYER_MONEY drops the sales older
-- than AUCTION_WINDOW_SEC, then books the OLDEST one whose header money equals that event's rise
-- (a change matching nothing books nothing). One mail hooked by both calls arms once (R1).
-- MAIL_FAILED and PLAYER_LOGOUT empty the queue; closing the mailbox does not (R2: the open mail
-- closes before its PLAYER_MONEY arrives). The time is paired at ingest (D4, D5).
--
-- Section entries (a nil field is omitted; name is the client's item name at that moment, R1):
--   post:   { kind = "post", ts, auctionId, itemId, name?, qty, buyout, duration, deposit? }
--           buyout is the listed buyout TOTAL (a commodity's unit price times the quantity);
--           duration is the call's raw argument.
--   cancel: { kind = "cancel", ts, auctionId, itemId, name?, qty }
--   buyer:  { kind = "buyer", ts, daysLeft?, itemId, name?, qty, paid, counterparty? }
--           ts is the collection's; paid is the total.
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

local actions = {}    -- pending posts and cancels, oldest first
local awaiting = {}   -- written posts awaiting their deposit: { ts, balance, row }

local function readBalance()
    if not GetMoney then return nil end
    local ok, v = pcall(GetMoney)
    return ok and ns.cleanNumber(v) or nil
end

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
    actions[#actions + 1] = { kind = "post", ts = time(), itemId = itemId, name = itemName(itemId),
                              qty = qty, buyout = total, duration = duration,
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
                  ["buyout"] = p.buyout, ["duration"] = p.duration }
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

onLedgerEvent("PLAYER_LOGOUT", function() actions = {}; awaiting = {} end)

-- An expiry candidate (ADR 0398): an invoice-less, money 0, COD 0, not-returned, one-attachment
-- mail with a stated countdown.
local function recordExpiry(record)
    if record.invoiceRead ~= true or record.invoice ~= nil or record.money ~= 0
        or record.cod ~= 0 or record.itemCount ~= 1 or record.wasReturned ~= false then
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
    if type(inv) ~= "table" or inv[1] ~= "buyer" then return end
    local itemId = wholeCount(record.itemId)
    local paid, qty = wholeCount(inv[4]), wholeCount(inv[11])
    if not itemId or not paid or not qty or wholeCount(record.qty) ~= qty then return end
    ns.ringAppend("auctionLedger", { ["kind"] = "buyer", ["ts"] = record.ts,
        ["daysLeft"] = ns.cleanNumber(record.daysLeft), ["itemId"] = itemId,
        ["name"] = cleanText(inv[2]) or cleanText(record.name), ["qty"] = qty, ["paid"] = paid,
        ["counterparty"] = cleanText(inv[3]) }, AUCTION_LEDGER_CAP)
end))

-- ── sales (ADR 0389) ──────────────────────────────────────────────────────────

local sales = {}            -- pending sales, oldest first
local lastBalance = nil     -- the balance as of the last queued sale / PLAYER_MONEY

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

-- Arm a pending sale from the mail at `index` when its invoice is a seller's (D2, D3).
local function armSale(index)
    local okH, _, _, _, _, money, _, daysLeft = pcall(GetInboxHeaderInfo, index)
    local okI, invType, name, buyer, total, _, deposit, cut, _, _, _, qty =
        pcall(GetInboxInvoiceInfo, index)
    if not okH or not okI or invType ~= "seller" then return end
    money, daysLeft = wholeCount(money), ns.cleanNumber(daysLeft)
    total, qty = wholeCount(total), wholeCount(qty)
    deposit, cut = wholeAmount(deposit), wholeAmount(cut)
    if not money or not daysLeft or not total or not qty or not deposit or not cut then return end
    local sale = { ts = time(), index = index, money = money, daysLeft = daysLeft,
                   name = cleanText(name), qty = qty, total = total, deposit = deposit, cut = cut,
                   counterparty = cleanText(buyer) }
    -- R1: one mail reached by both calls arms once.
    for _, p in ipairs(sales) do
        if p.index == index and p.money == money and p.daysLeft == daysLeft and p.name == sale.name
            and p.qty == qty and p.total == total and p.deposit == deposit and p.cut == cut
            and p.counterparty == sale.counterparty then
            return
        end
    end
    if #sales == 0 then lastBalance = readBalance() end
    sales[#sales + 1] = sale
end

onLedgerHook("TakeInboxMoney", armSale)
onLedgerHook("AutoLootMailItem", armSale)

onLedgerEvent("PLAYER_MONEY", function()
    local balance = readBalance()
    local previous = lastBalance
    if balance then lastBalance = balance end
    if #sales == 0 then return end
    local now = time()
    local live = {}
    for _, p in ipairs(sales) do
        if now - p.ts <= AUCTION_WINDOW_SEC then live[#live + 1] = p end
    end
    sales = live
    if not balance or not previous then return end
    local rise = balance - previous
    for i, p in ipairs(sales) do
        if p.money == rise then
            table.remove(sales, i)
            ns.ringAppend("auctionLedger", { ["kind"] = "seller", ["ts"] = p.ts,
                ["daysLeft"] = p.daysLeft, ["name"] = p.name, ["qty"] = p.qty,
                ["total"] = p.total, ["deposit"] = p.deposit, ["cut"] = p.cut,
                ["counterparty"] = p.counterparty }, AUCTION_LEDGER_CAP)
            return
        end
    end
end)

onLedgerEvent("MAIL_FAILED", function() sales = {}; lastBalance = nil end)
onLedgerEvent("PLAYER_LOGOUT", function() sales = {}; lastBalance = nil end)
