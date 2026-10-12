-- CharacterTracker vendor ledger (ADR 0337).
--
-- Where no third-party addon records vendor purchases and sales (Journalator is absent),
-- CharacterTracker writes its own per-character ["vendorLedger"] section: one dated row per item
-- bought, bought back or sold at a merchant.
--
-- Measured (Forever 1.60.1.69913, `vendor`): none of the calls below moves money; the balance
-- changes a moment later in a PLAYER_MONEY. GetMerchantItemInfo is absent, so a purchase is read
-- from C_MerchantFrame.GetItemInfo (a table: price per STACK, stackCount, hasExtendedCost).
-- C_Container.UseContainerItem does not remove the item, so the post-hook still sees the slot.
-- A sell-all-junk makes ONE money change for the whole batch.
--
-- Each post-hook pushes a pending element onto a balance-rise QUEUE (ns.newBalanceQueue, ADR 0404
-- D5) with a signed amount (-1 * amount for a purchase or buyback, +1 * amount for a sale). The
-- queue reads the balance (ns.readBalance) when the first element lands on an empty queue and refreshes it at
-- every PLAYER_MONEY. A PLAYER_MONEY drops the elements older than ns.LEDGER_WINDOW_SEC unwritten, then
-- books the OLDEST remaining element whose signed amount equals the balance change (the hook's
-- amount is stored, never the delta); failing that, a coalesced change books the consecutive run
-- of elements whose signed amounts sum to it, each in push order (ADR 0408). A change matching nothing books nothing and leaves the queue.
-- PLAYER_LOGOUT empties it; MERCHANT_CLOSED never touches it (it only clears the merchant-open flag).
--
-- A sell-all-junk is armed only when the junk it enumerates (quality 0, not hasNoValue, a
-- positive readable sell price) is non-empty and as many as GetNumJunkItems says; its one element
-- books one row per junk item, in bag-then-slot order, all sharing the hook's ts.
--
-- Section entry: { ts, kind, itemId, name?, count, copper }; ts is the hook's; name is the
-- client's display name at that moment (ADR 0337 R1), omitted when unreadable. Anything unreadable,
-- secret or not a positive whole number arms nothing.
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent /
-- ns.onLedgerHook).

local _, ns = ...

local VENDOR_LEDGER_CAP = 500        -- ring-buffer rows per character (FIFO)
local MAX_BAG = 4                    -- bags 0..4 hold the player's items

local onLedgerEvent = ns.onLedgerEvent
local onLedgerHook = ns.onLedgerHook

local queue = ns.newBalanceQueue()   -- pending elements, oldest first
local merchantOpen = false   -- MERCHANT_SHOW .. MERCHANT_CLOSED

-- A positive whole number that is not secret, else nil.
local function wholeCount(v)
    v = ns.cleanNumber(v)
    if not v or v <= 0 or v ~= math.floor(v) then return nil end
    return v
end

-- The client's display name for a row (ADR 0337 R1), or nil when unreadable.
local function cleanName(v)
    if type(v) ~= "string" or v == "" or ns.isSecret(v) then return nil end
    return v
end

-- Queue an element; the balance baseline is taken when the queue was empty.
local function arm(kind, direction, amount, rows)
    queue:push(direction * amount, function(element)
        for _, r in ipairs(rows) do
            ns.ringAppend("vendorLedger", { ["ts"] = element.ts, ["kind"] = r.kind,
                ["itemId"] = r.itemId, ["name"] = r.name, ["count"] = r.count,
                ["copper"] = r.copper },
                VENDOR_LEDGER_CAP)
        end
    end)
end

onLedgerEvent("MERCHANT_SHOW", function() merchantOpen = true end)
onLedgerEvent("MERCHANT_CLOSED", function() merchantOpen = false end)

-- A purchase: the total is the stack price scaled by quantity / stackCount, and must be a whole
-- copper amount. An extended-cost or free row is not copper spend.
onLedgerHook("BuyMerchantItem", function(index, quantity)
    local itemId = wholeCount(GetMerchantItemID(index))
    local info = C_MerchantFrame.GetItemInfo(index)
    local qty = wholeCount(quantity)
    if not itemId or not qty or type(info) ~= "table" then return end
    if info.hasExtendedCost then return end
    local price, stack = wholeCount(info.price), wholeCount(info.stackCount)
    if not price or not stack then return end
    local total = price * qty / stack
    if total ~= math.floor(total) or total <= 0 then return end
    arm("buy", -1, total, { { kind = "buy", itemId = itemId, name = cleanName(info.name),
                              count = qty, copper = total } })
end)

-- A sale of one stack at an open merchant: the vendor price is the item's sell price per unit.
onLedgerHook("C_Container.UseContainerItem", function(bag, slot)
    if not merchantOpen then return end
    local info = C_Container.GetContainerItemInfo(bag, slot)
    if type(info) ~= "table" then return end
    local itemId, count = wholeCount(info.itemID), wholeCount(info.stackCount)
    if not itemId or not count then return end
    local name, _, sell = ns.itemInfoByID(itemId)
    sell = wholeCount(sell)
    if not sell then return end
    local total = sell * count
    arm("sale", 1, total, { { kind = "sale", itemId = itemId, name = cleanName(name),
                              count = count, copper = total } })
end)

-- A buyback: a purchase at its stated price, the item id read from the buyback link.
onLedgerHook("BuybackItem", function(index)
    local name, _, price, quantity = GetBuybackItemInfo(index)
    price, quantity = wholeCount(price), wholeCount(quantity)
    if not price or not quantity then return end
    local link = GetBuybackItemLink(index)
    if type(link) ~= "string" or ns.isSecret(link) then return end
    local itemId = wholeCount(tonumber(link:match("item:(%d+)")))
    if not itemId then return end
    arm("buy", -1, price, { { kind = "buy", itemId = itemId, name = cleanName(name),
                              count = quantity, copper = price } })
end)

-- Sell all junk: one element for the whole batch, armed only when the enumerated junk agrees
-- with the client's own count and every junk price is readable.
onLedgerHook("C_MerchantFrame.SellAllJunkItems", function()
    local rows, sum = {}, 0
    for bag = 0, MAX_BAG do
        local slots = ns.cleanNumber(C_Container.GetContainerNumSlots(bag)) or 0
        for slot = 1, slots do
            local info = C_Container.GetContainerItemInfo(bag, slot)
            if type(info) == "table" and ns.cleanNumber(info.quality) == 0 and not info.hasNoValue then
                local itemId, count = wholeCount(info.itemID), wholeCount(info.stackCount)
                if not itemId or not count then return end
                local name, _, sell = ns.itemInfoByID(itemId)
                sell = wholeCount(sell)
                if not sell then return end
                rows[#rows + 1] = { kind = "sale", itemId = itemId, name = cleanName(name), count = count,
                                    copper = sell * count }
                sum = sum + sell * count
            end
        end
    end
    local numJunk = ns.cleanNumber(C_MerchantFrame.GetNumJunkItems())
    if #rows == 0 or numJunk ~= #rows then return end
    arm("sale", 1, sum, rows)
end)

onLedgerEvent("PLAYER_MONEY", function() queue:onPlayerMoney() end)

onLedgerEvent("PLAYER_LOGOUT", function() queue:clear() end)
