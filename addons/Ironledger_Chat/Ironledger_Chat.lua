-- Ironledger_Chat -- a first-party WoW Classic Era addon (ADR 0319).
--
-- Alerts, in-client and on receipt, when someone advertises a category of trade you're
-- watching for (a Stockades boost, etc.) via CHAT_MSG_CHANNEL or CHAT_MSG_YELL. Reverses
-- ADR 0316's log-tailer design: the client buffers WoWChatLog.txt and flushes it in
-- unpredictable batches, so any file-reading approach is unboundedly, unmeasurably late
-- (see the ADR's own "Context" section, measured at 10+ minutes stale). This addon reads
-- the chat event directly instead -- zero latency by construction.
--
-- Notification only (D4, re-adopted from 0316 D4): it sends no chat, replies to nothing,
-- and automates no gameplay. D2-D9 port unchanged in substance from the now-deleted
-- scripts/chat_ad_notify.py -- that module's docstrings are the specification these
-- functions realize, never code copied verbatim (Lua has no regex; this port uses Lua's
-- own plain-substring string.find, which is exactly the case D2's substring-over-regex
-- rationale was built for).

Ironledger_Chat = {}

-- Rule vocabulary (D2, D11) -- repo-authored, tuned against the real corpus
-- (tests/fixtures/chat_ad_cases.json). v1 ships exactly one rule; future
-- categories (GDKP, summon, enchant, port, lockbox, rogue-open) are future work,
-- not shipped here.
Ironledger_Chat.RULES = {
    stockade_boost = {
        groups = {
            subject = { "stock" },
            activity = { "boost", "run", "carry" },
        },
    },
}

-- normalizeBody (D2) -- strip {icon}/{rtN} tokens entirely (case-insensitive,
-- via a balanced-brace match that doesn't care what's inside), lowercase, and
-- collapse every run of non-alphanumeric characters to a single separating
-- space. Total: never errors, never returns nil; "" -> "".
function Ironledger_Chat.normalizeBody(body)
    if not body or body == "" then
        return ""
    end
    local text = body:gsub("%b{}", " ")
    text = text:lower()
    text = text:gsub("[^%a%d]+", " ")
    text = text:match("^%s*(.-)%s*$")
    return text
end

-- matchRules (D2) -- AND across groups, OR within a group, plain substring
-- containment (string.find(s, needle, 1, true) -- NOT a pattern search).
-- Substring, not whole-word, is deliberate: rule keywords are domain nouns
-- where absorbing a typo class ("stock" also catching "stockade"/"stockades")
-- is the whole point -- the opposite tradeoff from labelIntent below. Returns
-- every matching rule name, sorted; {} on none. Defaults to Ironledger_Chat.RULES,
-- but a caller-supplied table (even an empty one) is genuinely consulted, never
-- silently replaced by the default.
function Ironledger_Chat.matchRules(normalizedBody, rules)
    rules = rules or Ironledger_Chat.RULES
    local matched = {}
    for name, rule in pairs(rules) do
        local allGroupsHit = true
        for _, groupKeywords in pairs(rule.groups) do
            local groupHit = false
            for _, keyword in ipairs(groupKeywords) do
                if normalizedBody:find(keyword, 1, true) then
                    groupHit = true
                    break
                end
            end
            if not groupHit then
                allGroupsHit = false
                break
            end
        end
        if allGroupsHit then
            matched[#matched + 1] = name
        end
    end
    table.sort(matched)
    return matched
end

-- escapePipes (D16) -- doubles every `|` so untrusted text can never inject a
-- WoW escape sequence (`|c` colour, `|r` reset, `|H...|h` hyperlink, `|T`
-- texture) when rendered into the chat frame or a card FontString. Applied at
-- every render boundary, to every untrusted string (message body, sender,
-- channel/where), and never to anything matchRules/labelIntent/normalizeBody
-- see or to the raw body stored in Ironledger_Chat.alerts -- escaping is
-- DISPLAY-ONLY. The parenthesized call is mandatory: a bare gsub tail-call
-- returns two values (string, count), and this must return exactly one, like
-- every other public function here.
local function escapePipes(s)
    return (tostring(s):gsub("|", "||"))
end

-- labelIntent (D3) -- "buy" | "sell" | "unknown". Never suppresses a
-- matchRules() result; the two are computed independently. BUY markers are
-- checked FIRST and win outright when both fire ("anyone selling stock boost?"
-- is a BUYER). Markers match as WHOLE TOKENS via space-padding, never as
-- substrings -- deliberately the opposite tradeoff from matchRules: intent
-- markers are short function words ("any", "sell") that false-hit as
-- substrings ("anything", "reseller"), where matchRules' domain nouns must
-- absorb typos instead.
local BUY_MARKERS = { "wtb", "any", "anyone", "lf", "lfg", "looking for", "buying" }
local SELL_MARKERS = { "wts", "selling", "sell" }

function Ironledger_Chat.labelIntent(normalizedBody)
    local padded = " " .. (normalizedBody or "") .. " "
    for _, marker in ipairs(BUY_MARKERS) do
        if padded:find(" " .. marker .. " ", 1, true) then
            return "buy"
        end
    end
    for _, marker in ipairs(SELL_MARKERS) do
        if padded:find(" " .. marker .. " ", 1, true) then
            return "sell"
        end
    end
    return "unknown"
end

-- checkCooldown (D9, D14) -- rate-limits a repeat alert from the same (sender, rule)
-- pair inside an OPERATOR-TUNABLE window (D14 supersedes D9's fixed 600s constant):
-- `Ironledger_ChatCharDB.cooldownMinutes`, read LIVE on every call (never cached at
-- file-load time) so a `/cw cooldown <n>` takes effect on the very next check with no
-- `/reload`, exactly like D12's rule toggles. Defaults to 0 (off) when unset or not a
-- number -- a window of 0 means "always alert": with `window == 0`, `(now - last) >= 0`
-- is true for any non-decreasing clock, so every check re-arms and updates the ledger,
-- with no special-case branch and no division. `now` is an explicit parameter (no
-- internal clock reads beyond what the caller passes), so a suppressed check never
-- touches the recorded time -- the window stays anchored to the last SUCCESSFUL alert,
-- never extended by a merely-suppressed attempt. Boundary: elapsed >= window re-arms
-- (half-open). Held in memory for the process lifetime only -- a fresh chunk execution
-- (a /reload) carries no memory of a prior process's alerts, since `lastAlertTs` below
-- is a file-local re-initialized every time this file loads.
local function cooldownWindowSeconds()
    local db = Ironledger_ChatCharDB
    local minutes = type(db) == "table" and db.cooldownMinutes or 0
    if type(minutes) ~= "number" then
        minutes = 0
    end
    return minutes * 60
end

local lastAlertTs = {}

function Ironledger_Chat.checkCooldown(sender, rule, now)
    lastAlertTs[sender] = lastAlertTs[sender] or {}
    local last = lastAlertTs[sender][rule]
    if last == nil or (now - last) >= cooldownWindowSeconds() then
        lastAlertTs[sender][rule] = now
        return true
    end
    return false
end

-- D7 opt-in enablement -- `Ironledger_ChatCharDB.activeRules` is an ARRAY of rule
-- name strings. An absent DB, an absent key, an empty array, or any non-table
-- value all mean nothing is active (fail CLOSED, never open): a notifier that
-- fires without being asked is worse than one that stays quiet. An unknown
-- rule name is skipped, valid siblings stay active.
--
-- `activeSet` is a file-local cache built ONCE per chunk execution (boot or
-- /reload) from the SavedVariables, NOT re-derived from Ironledger_ChatCharDB on
-- every event -- a hand-edit (or anything else) landing directly on the SV
-- table after boot has no effect until the next /reload re-executes this file
-- and rebuilds the cache (the ADR's own stated cost: "requires a /reload to
-- pick up rule changes"). The /cw slash command below is the one thing that
-- mutates `activeSet` AND persists to SV together, which is what lets a /cw
-- toggle take effect on the very next event with no reload needed.
local activeSet = {}

local function initActiveSetFromSavedVariables()
    activeSet = {}
    if type(Ironledger_ChatCharDB) ~= "table" then
        Ironledger_ChatCharDB = {}
    end
    local names = Ironledger_ChatCharDB.activeRules
    if type(names) == "table" then
        for _, name in ipairs(names) do
            if Ironledger_Chat.RULES[name] then
                activeSet[name] = true
            end
        end
    end
    -- Always leave a well-formed shell behind, even when the saved value was
    -- absent or malformed (a hand-edited SavedVariables file is operator-
    -- editable text and reachable in the real world) -- the next capture/read
    -- must see a valid empty array, never a stray non-table value or a crash.
    if type(Ironledger_ChatCharDB.activeRules) ~= "table" then
        Ironledger_ChatCharDB.activeRules = {}
    end
end

-- issue #72: the real client assigns an addon's SavedVariables globals only AFTER its
-- files have finished executing, immediately before firing `ADDON_LOADED` for that
-- addon's own folder name -- so `Ironledger_ChatCharDB` is still nil at this point in file
-- load, and a top-level call here would always build `activeSet` from nothing. The
-- actual initialization now runs from the ADDON_LOADED handler below (watcherFrame's
-- OnEvent), which fires once SavedVariables genuinely hold their file-backed value.

function Ironledger_Chat.activeRules()
    local names = {}
    for name in pairs(Ironledger_Chat.RULES) do
        if activeSet[name] then
            names[#names + 1] = name
        end
    end
    table.sort(names)
    return names
end

-- The RULES subset actually active right now, keyed the way matchRules wants
-- it -- {} (never nil) when nothing is opted in, which matchRules then
-- genuinely consults (never matching anything), gating D7 for free.
local function activeRuleSubset()
    local subset = {}
    for name, rule in pairs(Ironledger_Chat.RULES) do
        if activeSet[name] then
            subset[name] = rule
        end
    end
    return subset
end

local function persistActiveSet()
    Ironledger_ChatCharDB.activeRules = Ironledger_Chat.activeRules()
end

-- D15 -- the addon says when the client itself cannot deliver the sound. Reads
-- (never writes -- no SetCVar call anywhere in this file) `Sound_EnableSoundWhenGameIsInBG`;
-- when it is off ("0"), names the setting plainly on PLAYER_LOGIN, in `/cw`, and in
-- `/cw test` -- being tabbed out is precisely the case this addon exists to serve, and a
-- silent alert is indistinguishable from a missed match. When it is on, stays quiet.
local BACKGROUND_SOUND_CVAR = "Sound_EnableSoundWhenGameIsInBG"

local function warnIfBackgroundSoundOff()
    if GetCVar and GetCVar(BACKGROUND_SOUND_CVAR) == "0" then
        print("Ironledger_Chat: " .. BACKGROUND_SOUND_CVAR .. " is off, so WoW plays no sound "
            .. "at all while the game is in the background. Turn it on in the Sound options "
            .. "so an alert is audible while you're tabbed out.")
    end
end

-- D14(c) -- the current cooldown window, in minutes, for `/cw`'s report and the
-- `/cw cooldown <n>` setter below. Mirrors `cooldownWindowSeconds` above (read live,
-- never cached), kept as a separate minutes-unit reader since the command and its own
-- report both speak minutes, never seconds.
local function currentCooldownMinutes()
    local db = Ironledger_ChatCharDB
    local minutes = type(db) == "table" and db.cooldownMinutes or 0
    if type(minutes) ~= "number" then
        minutes = 0
    end
    return minutes
end

-- D12 -- `/cw` slash command. Enablement is toggled in-game, never by hand-
-- editing SavedVariables: `/cw` lists every shipped rule and whether it's on
-- for this character (plus the D14 cooldown window and the D15 sound warning);
-- `/cw <rule> on|off` flips one and persists it; `/cw cooldown <minutes>` sets the
-- D14 repeat window; `/cw <unknown>` prints the valid names and changes nothing. Rule
-- *definitions* stay repo-authored (D7 unchanged) -- this only edits which
-- rules are active.
local function sortedRuleNames()
    local names = {}
    for name in pairs(Ironledger_Chat.RULES) do
        names[#names + 1] = name
    end
    table.sort(names)
    return names
end

-- Forward-declared: D13's `/cw test` fires a synthetic alert through the same
-- `fireAlert` the real event path uses (defined further down, in the D10
-- alerting section). Assigned there (`fireAlert = function(...)`, no `local`)
-- rather than declared there, so this upvalue resolves correctly instead of
-- the slash handler capturing an unrelated global of the same name.
local fireAlert

-- NEVER a one-or-two-letter token: `/cw` is one of the CLIENT's own whisper
-- aliases, and registering it here shadowed Blizzard's handler, breaking every
-- whisper path in the game (clicking a name in chat, and the portrait right-click
-- menu, both build their text from SLASH_WHISPER1, whose value is "/cw").
SLASH_CHATWATCHER1 = "/chatwatcher"
SLASH_CHATWATCHER2 = "/cwatch"
SlashCmdList["CHATWATCHER"] = function(msg)
    msg = (msg or ""):match("^%s*(.-)%s*$")
    local names = sortedRuleNames()
    if msg == "" then
        print("Ironledger_Chat rules:")
        for _, name in ipairs(names) do
            print("  " .. name .. ": " .. (activeSet[name] and "on" or "off"))
        end
        local minutes = currentCooldownMinutes()
        print("  cooldown window: " .. minutes .. " minute(s)" .. (minutes == 0 and " (off)" or ""))
        warnIfBackgroundSoundOff()
        return
    end
    if msg:lower() == "test" then
        -- D13 -- a self-test of the ALERT PATH, not of matching: fires in full
        -- (sound, flash, panel, chat line) with no rule active required, and
        -- never through checkCooldown (so it neither consumes nor sets a real
        -- (sender, rule) cooldown slot that could suppress a genuine later
        -- alert from the same sender).
        fireAlert("Ironledger_Chat", "test", "unknown", "test", nil,
            "Test alert fired. You should now hear a ping and see a card near the top of the screen. If this line is the only thing that happened, the sound or the card is broken, not the matching.",
            GetTime())
        warnIfBackgroundSoundOff()
        return
    end
    local cooldownArg = msg:lower():match("^cooldown%s+(%d+)$")
    if cooldownArg then
        local minutes = tonumber(cooldownArg)
        Ironledger_ChatCharDB.cooldownMinutes = minutes
        print("Ironledger_Chat: cooldown window set to " .. minutes .. " minute(s)"
            .. (minutes == 0 and " (off)" or "") .. ".")
        return
    end
    local rule, toggle = msg:match("^(%S+)%s+(%S+)$")
    toggle = toggle and toggle:lower() or nil
    if not rule or not Ironledger_Chat.RULES[rule] or (toggle ~= "on" and toggle ~= "off") then
        print("Ironledger_Chat: usage /chatwatcher <rule> on / off, or /chatwatcher cooldown <minutes>. Valid rules: "
            .. table.concat(names, ", "))
        return
    end
    if toggle == "on" then
        activeSet[rule] = true
    else
        activeSet[rule] = nil
    end
    persistActiveSet()
    print("Ironledger_Chat: " .. rule .. " is now " .. toggle)
end

-- D10/D14 alerting -- PlaySoundFile on the Master channel (audible with the client
-- unfocused), FlashClientIcon() (pulls an alt-tabbed operator back), and a STACK of
-- persistent, dismissible cards (D14 supersedes D10's single reused panel). A card
-- persists until clicked, so an operator who is away from the screen still finds it
-- there when they return.
Ironledger_Chat.alerts = {}

-- Bundled with the addon rather than referenced from the client's own sound
-- archive. Every PlaySoundFile call site across the installed addons uses this
-- shape (DBM, TomTom, ThreatClassic2, Angleur all ship their own audio), and a
-- wrong client-internal path fails SILENTLY: no error, just no sound, which is
-- indistinguishable from the addon not firing at all. Shipping the file makes the
-- path true by construction.
local ALERT_SOUND_PATH = "Interface\\AddOns\\Ironledger_Chat\\alert.ogg"

-- D13 -- the panel reads as "the chat line you missed, pulled out and held
-- still", so its left-edge spine is coloured by the SOURCE CHANNEL (structural,
-- not decorative: it encodes where the line came from). Trade and General are
-- named explicitly; anything else (including a yell, which carries no channel
-- bracket at all) falls back to the same slate as General.
local SOURCE_COLOR_TRADE = { 0.949, 0.627, 0.627 }
local SOURCE_COLOR_YELL = { 1, 0.333, 0.251 }
local SOURCE_COLOR_DEFAULT = { 0.784, 0.847, 0.941 }
local SOURCE_COLORS_BY_CHANNEL = {
    Trade = SOURCE_COLOR_TRADE,
    General = SOURCE_COLOR_DEFAULT,
}

-- intentText colour: gold for a SELL (an offer you can take), muted slate for
-- a BUY or an UNKNOWN (a competitor, deliberately quiet).
local INTENT_COLOR_SELL = { 1, 0.820, 0 }
local INTENT_COLOR_OTHER = { 0.498, 0.549, 0.600 }

local DIM_TEXT_COLOR = { 0.431, 0.463, 0.506 }
local MESSAGE_TEXT_COLOR = { 0.910, 0.894, 0.863 }

local function sourceColor(lineType, channelName)
    if lineType == "yell" then
        return SOURCE_COLOR_YELL
    end
    if channelName and SOURCE_COLORS_BY_CHANNEL[channelName] then
        return SOURCE_COLORS_BY_CHANNEL[channelName]
    end
    return SOURCE_COLOR_DEFAULT
end

-- D14 -- a BOUNDED POOL of at most 5 card frames, `Ironledger_ChatAlertCard1` ..
-- `Ironledger_ChatAlertCard5` (unique names, so `/framestack` stays legible in game). A
-- WoW frame can never be destroyed, only hidden and reused, so a naive
-- one-CreateFrame-per-alert design would leak a frame every time a spammer posts --
-- unbounded over a session. `CreateFrame` therefore runs AT MOST 5 times for cards,
-- ever, no matter how many alerts fire: `cardOrder` tracks which pool slots are
-- currently in play, oldest first; once all 5 exist, the newest alert recycles the
-- OLDEST slot (repoints its content, moves it to the newest stack position) instead
-- of creating a 6th frame.
local MAX_CARDS = 5
local cardPool = {}
local cardOrder = {}

local function ensureCardFrame(poolIndex)
    if cardPool[poolIndex] then
        return cardPool[poolIndex]
    end
    -- A BUTTON, not a Frame. Only Button widgets define OnClick; calling
    -- SetScript("OnClick", ...) on a plain Frame raises "Attempted to set
    -- nonexistent script 'OnClick'" and aborts card construction mid-build.
    -- This shipped as a Frame and errored on the operator's first live alert.
    -- AuctionFlipper's clickable rows are the house precedent: Button plus
    -- RegisterForClicks.
    local card = CreateFrame("Button", "Ironledger_ChatAlertCard" .. poolIndex, UIParent)
    card:SetSize(420, 100)
    card:EnableMouse(true)
    card:RegisterForClicks("AnyUp")

    -- Near-black background at 88% -- a plain texture, deliberately never
    -- SetBackdrop/BackdropTemplate (that dependency is avoided entirely).
    card.bg = card:CreateTexture(nil, "BACKGROUND")
    card.bg:SetPoint("TOPLEFT", card, "TOPLEFT", 0, 0)
    card.bg:SetPoint("BOTTOMRIGHT", card, "BOTTOMRIGHT", 0, 0)
    card.bg:SetColorTexture(0.02, 0.027, 0.039, 0.88)

    -- The 3px full-height source spine on the left edge, recoloured per alert
    -- in showAlertCard below.
    card.spine = card:CreateTexture(nil, "ARTWORK")
    card.spine:SetPoint("TOPLEFT", card, "TOPLEFT", 0, 0)
    card.spine:SetPoint("BOTTOMLEFT", card, "BOTTOMLEFT", 0, 0)
    card.spine:SetWidth(3)
    card.spine:SetColorTexture(SOURCE_COLOR_DEFAULT[1], SOURCE_COLOR_DEFAULT[2], SOURCE_COLOR_DEFAULT[3], 1)

    -- senderText -- the HERO of the card; the only actionable datum (you
    -- whisper this person). Coloured per-alert by source in showAlertCard.
    -- Anchored to `card`, like every other field: the whole card moves as
    -- one, so repositioning it can never leave these strings behind.
    card.senderText = card:CreateFontString(nil, "OVERLAY")
    card.senderText:SetFontObject(GameFontNormalLarge)
    card.senderText:SetPoint("TOPLEFT", card, "TOPLEFT", 12, -10)

    -- intentText -- right-aligned on the same row as senderText.
    card.intentText = card:CreateFontString(nil, "OVERLAY")
    card.intentText:SetFontObject(GameFontNormalSmall)
    card.intentText:SetJustifyH("RIGHT")
    card.intentText:SetPoint("TOPRIGHT", card, "TOPRIGHT", -12, -12)

    -- rule + where -- a small second row, dim.
    card.ruleText = card:CreateFontString(nil, "OVERLAY")
    card.ruleText:SetFontObject(GameFontNormalSmall)
    card.ruleText:SetPoint("TOPLEFT", card.senderText, "BOTTOMLEFT", 0, -6)
    card.ruleText:SetTextColor(DIM_TEXT_COLOR[1], DIM_TEXT_COLOR[2], DIM_TEXT_COLOR[3])

    card.whereText = card:CreateFontString(nil, "OVERLAY")
    card.whereText:SetFontObject(GameFontNormalSmall)
    card.whereText:SetPoint("LEFT", card.ruleText, "RIGHT", 8, 0)
    card.whereText:SetTextColor(DIM_TEXT_COLOR[1], DIM_TEXT_COLOR[2], DIM_TEXT_COLOR[3])

    -- messageText -- below, wrapped, filling the rest of the card. Explicit
    -- width so a long ad body wraps instead of overflowing.
    card.messageText = card:CreateFontString(nil, "OVERLAY")
    card.messageText:SetFontObject(GameFontHighlightSmall)
    card.messageText:SetPoint("TOPLEFT", card.ruleText, "BOTTOMLEFT", 0, -8)
    card.messageText:SetWidth(396)
    card.messageText:SetWordWrap(true)
    card.messageText:SetJustifyH("LEFT")
    card.messageText:SetTextColor(MESSAGE_TEXT_COLOR[1], MESSAGE_TEXT_COLOR[2], MESSAGE_TEXT_COLOR[3])

    -- whenText (D14(b)) -- the arrival time, a small dim footer row. Anchored to
    -- the card (never the screen), fonted, like every other field.
    card.whenText = card:CreateFontString(nil, "OVERLAY")
    card.whenText:SetFontObject(GameFontDisableSmall)
    card.whenText:SetPoint("BOTTOMLEFT", card, "BOTTOMLEFT", 12, 8)
    card.whenText:SetTextColor(DIM_TEXT_COLOR[1], DIM_TEXT_COLOR[2], DIM_TEXT_COLOR[3])

    -- D14(a) -- clicking a card dismisses THAT card and leaves its siblings
    -- alone. No auto-dismiss timer: a card persists until this fires.
    card:SetScript("OnClick", function(self)
        self:Hide()
    end)

    cardPool[poolIndex] = card
    return card
end

-- Re-anchor every currently-tracked card so the newest sits at the top of the
-- stack and older cards are pushed down -- `cardOrder` is oldest-first, so the
-- LAST entry is the newest.
local CARD_TOP_OFFSET = -140
local CARD_STACK_GAP = 108

local function repositionCards()
    local n = #cardOrder
    for i = 1, n do
        local card = cardPool[cardOrder[i]]
        local rank = n - i  -- 0 for the newest, growing for each older card
        card:ClearAllPoints()
        card:SetPoint("TOP", UIParent, "TOP", 0, CARD_TOP_OFFSET - rank * CARD_STACK_GAP)
    end
end

-- The card frame for the NEXT alert: a fresh pool slot while the pool has room,
-- else the OLDEST slot recycled and moved to the newest stack position.
local function nextCardFrame()
    if #cardOrder < MAX_CARDS then
        local poolIndex = #cardOrder + 1
        cardOrder[#cardOrder + 1] = poolIndex
        return ensureCardFrame(poolIndex)
    end
    local poolIndex = table.remove(cardOrder, 1)
    cardOrder[#cardOrder + 1] = poolIndex
    return cardPool[poolIndex]
end

-- `date` is the real client's global (WoW's Lua sandbox exposes it as an alias for
-- `os.date`, unlike the `os` table itself); falls back to `os.date` on a build (or
-- test harness) that only defines the standard-library form.
local function formatArrivalTime(epochSeconds)
    local fn = date or os.date
    return fn("%H:%M:%S", epochSeconds)
end

local function showAlertCard(sender, rule, intent, message, where, lineType, channelName, arrivedAt)
    local card = nextCardFrame()
    local color = sourceColor(lineType, channelName)
    card.senderText:SetText(escapePipes(sender))
    card.senderText:SetTextColor(color[1], color[2], color[3])
    card.spine:SetColorTexture(color[1], color[2], color[3], 1)
    card.ruleText:SetText(rule)
    card.whereText:SetText(escapePipes(where))
    if intent == "sell" then
        card.intentText:SetTextColor(INTENT_COLOR_SELL[1], INTENT_COLOR_SELL[2], INTENT_COLOR_SELL[3])
    else
        card.intentText:SetTextColor(INTENT_COLOR_OTHER[1], INTENT_COLOR_OTHER[2], INTENT_COLOR_OTHER[3])
    end
    card.intentText:SetText(intent)
    card.messageText:SetText(escapePipes(message))
    card.whenText:SetText(formatArrivalTime(arrivedAt))
    card:Show()
    repositionCards()
end

-- D13 -- the one surface proven to render: a single chat line naming the
-- sender (led with, since whispering them is the only available action), the
-- matched rule, and the guessed intent. Only ever called from fireAlert, which
-- (via processMessage's checkCooldown gate) never runs for a suppressed
-- repeat -- so a suppressed alert prints nothing, by construction rather than
-- by a separate check here.
local function printAlertLine(sender, ruleName, intent, message)
    print(escapePipes(sender) .. " (" .. ruleName .. ", " .. intent .. "): " .. escapePipes(message))
end

fireAlert = function(sender, ruleName, intent, lineType, channelName, message, now)
    Ironledger_Chat.alerts[#Ironledger_Chat.alerts + 1] = {
        sender = sender,
        rule = ruleName,
        intent = intent,
        lineType = lineType,
        channel = channelName,
        message = message,
        ts = now,
    }
    -- The arrival time (D14(b)) is captured from the wall clock (`time()`, the real
    -- client's UNIX-epoch accessor) AT RECEIPT, independent of `now` (`GetTime()`,
    -- an uptime counter used for the D9/D14 cooldown math above) -- the mock ties
    -- both to the same settable clock, but only `time()` is meaningful as a wall time
    -- on the live client.
    showAlertCard(sender, ruleName, intent, message, channelName or lineType, lineType,
        channelName, time())
    PlaySoundFile(ALERT_SOUND_PATH, "Master")
    FlashClientIcon()
    printAlertLine(sender, ruleName, intent, message)
end

-- Event wiring (D5, D6) -- registers CHAT_MSG_CHANNEL and CHAT_MSG_YELL only,
-- and UNCONDITIONALLY (D7 gates matching, not registration). A channel is
-- identified by the event's channel NAME (arg9), never its per-player ordinal
-- (arg8) -- identity is by the stable name, never a coincidental positional
-- join. CHAT_MSG_YELL carries no channel bracket at all, so its channelName is
-- always nil and the alert's "where" degrades to the line type ("yell").
local function processMessage(message, sender, lineType, channelName, now)
    local normalized = Ironledger_Chat.normalizeBody(message)
    local matched = Ironledger_Chat.matchRules(normalized, activeRuleSubset())
    if #matched == 0 then
        return
    end
    local intent = Ironledger_Chat.labelIntent(normalized)
    for _, ruleName in ipairs(matched) do
        if Ironledger_Chat.checkCooldown(sender, ruleName, now) then
            fireAlert(sender, ruleName, intent, lineType, channelName, message, now)
        end
    end
end

local watcherFrame = CreateFrame("Frame", "Ironledger_ChatEventFrame", UIParent)
watcherFrame:RegisterEvent("CHAT_MSG_CHANNEL")
watcherFrame:RegisterEvent("CHAT_MSG_YELL")
-- D15 -- PLAYER_LOGIN is the one-time hook this addon uses to warn (if needed) that
-- background sound is off; unrelated to D5/D6's chat-event scope above.
watcherFrame:RegisterEvent("PLAYER_LOGIN")
-- issue #72 -- the real client's own signal that Ironledger_ChatCharDB now holds its final,
-- file-backed value (or is genuinely absent on a first-ever login). Reading it any
-- earlier always sees nil, which is exactly the production bug: a previously opted-in
-- rule stopped alerting after every login/reload.
watcherFrame:RegisterEvent("ADDON_LOADED")
watcherFrame:SetScript("OnEvent", function(_, event, ...)
    if event == "CHAT_MSG_CHANNEL" then
        local message, sender = ...
        local channelName = select(9, ...)
        processMessage(message, sender, "channel", channelName, GetTime())
    elseif event == "CHAT_MSG_YELL" then
        local message, sender = ...
        processMessage(message, sender, "yell", nil, GetTime())
    elseif event == "PLAYER_LOGIN" then
        warnIfBackgroundSoundOff()
    elseif event == "ADDON_LOADED" then
        local addonName = ...
        if addonName == "Ironledger_Chat" then
            initActiveSetFromSavedVariables()
        end
    end
end)
