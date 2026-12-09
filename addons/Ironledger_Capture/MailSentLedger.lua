-- Ironledger_Capture sent-mail ledger (ADR 0337 D8, rulings M1 to M5).
--
-- Where no third-party addon records sent mail (Journalator is absent), Ironledger_Capture writes
-- its own per-character ["mailSentLedger"] section: one dated row per mail the character sent.
--
-- Measured (Forever 1.60.1.69913, `mail_sent`): SendMail is post-hooked and the send-frame
-- accessors (GetSendMailMoney, GetSendMailCOD, GetSendMailPrice, GetSendMailItem) still answer
-- inside the hook; the client clears the frame at the confirm, and MAIL_SEND_SUCCESS precedes the
-- PLAYER_MONEY. So every value is read in the SendMail post-hook into ONE pending send (the send
-- frame holds one mail, so a later hook replaces it, even a refused one). MAIL_SEND_SUCCESS within
-- MAIL_SENT_COMMIT_WINDOW_SEC of the hook books it; past the window it is dropped unwritten.
-- MAIL_FAILED and PLAYER_LOGOUT drop it. The money drop is not required (M2).
--
-- Attachment slots are read 1 .. ATTACHMENTS_MAX_SEND, the client's own constant (M1); an empty
-- slot is skipped, never the end of the scan, and a slot without a readable positive item id and
-- count is skipped alone, the mail kept. Without the constant the hook arms nothing.
--
-- Section entry: { ts, recipient, subject?, money, cod, postage, items? = {{itemId, qty}} }. ts is
-- the hook's; postage is the price less the money (COD is its own field, M5); the recipient is the
-- call's argument as typed (M4). A blank or secret subject, and an empty leg list, are omitted.
-- An unreadable money, COD or price, a price below the money, or a recipient that is not a
-- non-empty string arms nothing (M3, M4).
--
-- Every handler does nothing while the global `Journalator` exists (ns.onLedgerEvent /
-- ns.onLedgerHook).

local _, ns = ...

local MAIL_SENT_LEDGER_CAP = 500        -- ring-buffer rows per character (FIFO)
local MAIL_SENT_COMMIT_WINDOW_SEC = 10  -- a confirm is attributed to a hook only this soon after it

local onLedgerEvent = ns.onLedgerEvent
local onLedgerHook = ns.onLedgerHook

local pending = nil   -- { ts, recipient, subject, money, cod, postage, items }

-- A whole number >= 0 that is not secret, else nil.
local function wholeAmount(v)
    v = ns.cleanNumber(v)
    if not v or v < 0 or v ~= math.floor(v) then return nil end
    return v
end

-- A positive whole number that is not secret, else nil.
local function wholeCount(v)
    v = wholeAmount(v)
    if not v or v <= 0 then return nil end
    return v
end

-- A non-empty, non-secret string, else nil.
local function cleanText(v)
    if type(v) ~= "string" or ns.isSecret(v) or v == "" then return nil end
    return v
end

-- The answer of a no-argument send-frame accessor as a copper amount, or nil.
local function readAmount(fn)
    if type(fn) ~= "function" then return nil end
    local ok, v = pcall(fn)
    return ok and wholeAmount(v) or nil
end

-- The attachment legs in slot order, or nil when the slot count is unknown.
local function readLegs()
    local slots = wholeCount(ATTACHMENTS_MAX_SEND)
    if not slots or type(GetSendMailItem) ~= "function" then return nil end
    local legs = {}
    for i = 1, slots do
        local ok, _, itemId, _, count = pcall(GetSendMailItem, i)
        if ok then
            itemId, count = wholeCount(itemId), wholeCount(count)
            if itemId and count then legs[#legs + 1] = { ["itemId"] = itemId, ["qty"] = count } end
        end
    end
    return legs
end

onLedgerHook("SendMail", function(recipient, subject)
    pending = nil   -- the send frame holds one mail: a later hook replaces an earlier one
    recipient = cleanText(recipient)
    if not recipient then return end
    local money = readAmount(GetSendMailMoney)
    local cod = readAmount(GetSendMailCOD)
    local price = readAmount(GetSendMailPrice)
    if not money or not cod or not price or price < money then return end
    local legs = readLegs()
    if not legs then return end
    pending = { ts = time(), recipient = recipient, subject = cleanText(subject), money = money,
                cod = cod, postage = price - money, items = (#legs > 0) and legs or nil }
end)

onLedgerEvent("MAIL_SEND_SUCCESS", function()
    local p = pending
    pending = nil
    if not p or time() - p.ts > MAIL_SENT_COMMIT_WINDOW_SEC then return end
    ns.ringAppend("mailSentLedger", { ["ts"] = p.ts, ["recipient"] = p.recipient,
        ["subject"] = p.subject, ["money"] = p.money, ["cod"] = p.cod, ["postage"] = p.postage,
        ["items"] = p.items }, MAIL_SENT_LEDGER_CAP)
end)

onLedgerEvent("MAIL_FAILED", function() pending = nil end)
onLedgerEvent("PLAYER_LOGOUT", function() pending = nil end)
