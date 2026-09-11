-- ChatWatcher -- a first-party WoW Classic Era addon (ADR 0319).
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

ChatWatcher = {}

-- Rule vocabulary (D2, D11) -- repo-authored, tuned against the real corpus
-- (tests/fixtures/chat_ad_cases.json). v1 ships exactly one rule; future
-- categories (GDKP, summon, enchant, port, lockbox, rogue-open) are future work,
-- not shipped here.
ChatWatcher.RULES = {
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
function ChatWatcher.normalizeBody(body)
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
-- every matching rule name, sorted; {} on none. Defaults to ChatWatcher.RULES,
-- but a caller-supplied table (even an empty one) is genuinely consulted, never
-- silently replaced by the default.
function ChatWatcher.matchRules(normalizedBody, rules)
    rules = rules or ChatWatcher.RULES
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

function ChatWatcher.labelIntent(normalizedBody)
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

-- checkCooldown (D9) -- rate-limits a repeat alert from the same (sender, rule)
-- pair inside a fixed 10-minute window. `now` is an explicit parameter (no
-- internal clock reads beyond what the caller passes), so a suppressed check
-- never touches the recorded time -- the window stays anchored to the last
-- SUCCESSFUL alert, never extended by a merely-suppressed attempt. Boundary:
-- elapsed >= COOLDOWN_SECONDS re-arms (half-open). Held in memory for the
-- process lifetime only -- a fresh chunk execution (a /reload) carries no
-- memory of a prior process's alerts, since `lastAlertTs` below is a file-local
-- re-initialized every time this file loads.
local COOLDOWN_SECONDS = 600

local lastAlertTs = {}

function ChatWatcher.checkCooldown(sender, rule, now)
    lastAlertTs[sender] = lastAlertTs[sender] or {}
    local last = lastAlertTs[sender][rule]
    if last == nil or (now - last) >= COOLDOWN_SECONDS then
        lastAlertTs[sender][rule] = now
        return true
    end
    return false
end

-- D7 opt-in enablement -- `ChatWatcherCharDB.activeRules` is an ARRAY of rule
-- name strings. An absent DB, an absent key, an empty array, or any non-table
-- value all mean nothing is active (fail CLOSED, never open): a notifier that
-- fires without being asked is worse than one that stays quiet. An unknown
-- rule name is skipped, valid siblings stay active.
--
-- `activeSet` is a file-local cache built ONCE per chunk execution (boot or
-- /reload) from the SavedVariables, NOT re-derived from ChatWatcherCharDB on
-- every event -- a hand-edit (or anything else) landing directly on the SV
-- table after boot has no effect until the next /reload re-executes this file
-- and rebuilds the cache (the ADR's own stated cost: "requires a /reload to
-- pick up rule changes"). The /cw slash command below is the one thing that
-- mutates `activeSet` AND persists to SV together, which is what lets a /cw
-- toggle take effect on the very next event with no reload needed.
local activeSet = {}

local function initActiveSetFromSavedVariables()
    activeSet = {}
    if type(ChatWatcherCharDB) ~= "table" then
        ChatWatcherCharDB = {}
    end
    local names = ChatWatcherCharDB.activeRules
    if type(names) == "table" then
        for _, name in ipairs(names) do
            if ChatWatcher.RULES[name] then
                activeSet[name] = true
            end
        end
    end
    -- Always leave a well-formed shell behind, even when the saved value was
    -- absent or malformed (a hand-edited SavedVariables file is operator-
    -- editable text and reachable in the real world) -- the next capture/read
    -- must see a valid empty array, never a stray non-table value or a crash.
    if type(ChatWatcherCharDB.activeRules) ~= "table" then
        ChatWatcherCharDB.activeRules = {}
    end
end

initActiveSetFromSavedVariables()

function ChatWatcher.activeRules()
    local names = {}
    for name in pairs(ChatWatcher.RULES) do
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
    for name, rule in pairs(ChatWatcher.RULES) do
        if activeSet[name] then
            subset[name] = rule
        end
    end
    return subset
end

local function persistActiveSet()
    ChatWatcherCharDB.activeRules = ChatWatcher.activeRules()
end

-- D12 -- `/cw` slash command. Enablement is toggled in-game, never by hand-
-- editing SavedVariables: `/cw` lists every shipped rule and whether it's on
-- for this character; `/cw <rule> on|off` flips one and persists it;
-- `/cw <unknown>` prints the valid names and changes nothing. Rule
-- *definitions* stay repo-authored (D7 unchanged) -- this only edits which
-- rules are active.
local function sortedRuleNames()
    local names = {}
    for name in pairs(ChatWatcher.RULES) do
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

SLASH_CHATWATCHER1 = "/cw"
SlashCmdList["CHATWATCHER"] = function(msg)
    msg = (msg or ""):match("^%s*(.-)%s*$")
    local names = sortedRuleNames()
    if msg == "" then
        print("ChatWatcher rules:")
        for _, name in ipairs(names) do
            print("  " .. name .. ": " .. (activeSet[name] and "on" or "off"))
        end
        return
    end
    if msg:lower() == "test" then
        -- D13 -- a self-test of the ALERT PATH, not of matching: fires in full
        -- (sound, flash, panel, chat line) with no rule active required, and
        -- never through checkCooldown (so it neither consumes nor sets a real
        -- (sender, rule) cooldown slot that could suppress a genuine later
        -- alert from the same sender).
        fireAlert("ChatWatcher", "test", "unknown", "test", nil,
            "Test alert fired. You should now hear a ping and see a panel near the top of the screen. If this line is the only thing that happened, the sound or the panel is broken, not the matching.",
            GetTime())
        return
    end
    local rule, toggle = msg:match("^(%S+)%s+(%S+)$")
    toggle = toggle and toggle:lower() or nil
    if not rule or not ChatWatcher.RULES[rule] or (toggle ~= "on" and toggle ~= "off") then
        print("ChatWatcher: usage /cw <rule> on|off. Valid rules: " .. table.concat(names, ", "))
        return
    end
    if toggle == "on" then
        activeSet[rule] = true
    else
        activeSet[rule] = nil
    end
    persistActiveSet()
    print("ChatWatcher: " .. rule .. " is now " .. toggle)
end

-- D10 alerting -- PlaySoundFile on the Master channel (audible with the client
-- unfocused), FlashClientIcon() (pulls an alt-tabbed operator back), and one
-- persistent CreateFrame panel, created lazily on the first alert and REUSED
-- (text updated in place) on every alert after -- never re-created per alert.
ChatWatcher.alerts = {}

-- Bundled with the addon rather than referenced from the client's own sound
-- archive. Every PlaySoundFile call site across the installed addons uses this
-- shape (DBM, TomTom, ThreatClassic2, Angleur all ship their own audio), and a
-- wrong client-internal path fails SILENTLY: no error, just no sound, which is
-- indistinguishable from the addon not firing at all. Shipping the file makes the
-- path true by construction.
local ALERT_SOUND_PATH = "Interface\\AddOns\\ChatWatcher\\alert.ogg"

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

local alertPanel = nil

local function ensureAlertPanel()
    if alertPanel then
        return alertPanel
    end
    local panel = CreateFrame("Frame", "ChatWatcherAlertPanel", UIParent)
    -- Cleared the default error/raid-warning band and the target frame.
    panel:SetSize(420, 92)
    panel:SetPoint("TOP", UIParent, "TOP", 0, -140)

    -- Near-black background at 88% -- a plain texture, deliberately never
    -- SetBackdrop/BackdropTemplate (that dependency is avoided entirely).
    panel.bg = panel:CreateTexture(nil, "BACKGROUND")
    panel.bg:SetPoint("TOPLEFT", panel, "TOPLEFT", 0, 0)
    panel.bg:SetPoint("BOTTOMRIGHT", panel, "BOTTOMRIGHT", 0, 0)
    panel.bg:SetColorTexture(0.02, 0.027, 0.039, 0.88)

    -- The 3px full-height source spine on the left edge, recoloured per alert
    -- in showAlertPanel below.
    panel.spine = panel:CreateTexture(nil, "ARTWORK")
    panel.spine:SetPoint("TOPLEFT", panel, "TOPLEFT", 0, 0)
    panel.spine:SetPoint("BOTTOMLEFT", panel, "BOTTOMLEFT", 0, 0)
    panel.spine:SetWidth(3)
    panel.spine:SetColorTexture(SOURCE_COLOR_DEFAULT[1], SOURCE_COLOR_DEFAULT[2], SOURCE_COLOR_DEFAULT[3], 1)

    -- senderText -- the HERO of the panel; the only actionable datum (you
    -- whisper this person). Coloured per-alert by source in showAlertPanel.
    -- Anchored to `panel`, like every other field: the whole panel moves as
    -- one, so repositioning it can never leave these two strings behind.
    panel.senderText = panel:CreateFontString(nil, "OVERLAY")
    panel.senderText:SetFontObject(GameFontNormalLarge)
    panel.senderText:SetPoint("TOPLEFT", panel, "TOPLEFT", 12, -10)

    -- intentText -- right-aligned on the same row as senderText.
    panel.intentText = panel:CreateFontString(nil, "OVERLAY")
    panel.intentText:SetFontObject(GameFontNormalSmall)
    panel.intentText:SetJustifyH("RIGHT")
    panel.intentText:SetPoint("TOPRIGHT", panel, "TOPRIGHT", -12, -12)

    -- rule + where -- a small second row, dim.
    panel.ruleText = panel:CreateFontString(nil, "OVERLAY")
    panel.ruleText:SetFontObject(GameFontNormalSmall)
    panel.ruleText:SetPoint("TOPLEFT", panel.senderText, "BOTTOMLEFT", 0, -6)
    panel.ruleText:SetTextColor(DIM_TEXT_COLOR[1], DIM_TEXT_COLOR[2], DIM_TEXT_COLOR[3])

    panel.whereText = panel:CreateFontString(nil, "OVERLAY")
    panel.whereText:SetFontObject(GameFontNormalSmall)
    panel.whereText:SetPoint("LEFT", panel.ruleText, "RIGHT", 8, 0)
    panel.whereText:SetTextColor(DIM_TEXT_COLOR[1], DIM_TEXT_COLOR[2], DIM_TEXT_COLOR[3])

    -- messageText -- below, wrapped, filling the rest of the panel. Explicit
    -- width so a long ad body wraps instead of overflowing.
    panel.messageText = panel:CreateFontString(nil, "OVERLAY")
    panel.messageText:SetFontObject(GameFontHighlightSmall)
    panel.messageText:SetPoint("TOPLEFT", panel.ruleText, "BOTTOMLEFT", 0, -8)
    panel.messageText:SetWidth(396)
    panel.messageText:SetWordWrap(true)
    panel.messageText:SetJustifyH("LEFT")
    panel.messageText:SetTextColor(MESSAGE_TEXT_COLOR[1], MESSAGE_TEXT_COLOR[2], MESSAGE_TEXT_COLOR[3])

    alertPanel = panel
    return alertPanel
end

-- Auto-dismiss (12s), guarded: a client build without C_Timer simply never
-- auto-dismisses. `dismissGeneration` stands in for a cancel handle -- the
-- harness's C_Timer.After returns none, so a fresh alert "cancels" a pending
-- dismiss by bumping the generation; the stale callback checks it and no-ops
-- rather than hiding a panel a newer alert just repopulated.
local dismissGeneration = 0

local function scheduleAutoDismiss(panel)
    dismissGeneration = dismissGeneration + 1
    local myGeneration = dismissGeneration
    if C_Timer and C_Timer.After then
        C_Timer.After(12, function()
            if dismissGeneration == myGeneration then
                panel:Hide()
            end
        end)
    end
end

local function showAlertPanel(sender, rule, intent, message, where, lineType, channelName)
    local panel = ensureAlertPanel()
    local color = sourceColor(lineType, channelName)
    panel.senderText:SetText(sender)
    panel.senderText:SetTextColor(color[1], color[2], color[3])
    panel.spine:SetColorTexture(color[1], color[2], color[3], 1)
    panel.ruleText:SetText(rule)
    panel.whereText:SetText(where)
    if intent == "sell" then
        panel.intentText:SetTextColor(INTENT_COLOR_SELL[1], INTENT_COLOR_SELL[2], INTENT_COLOR_SELL[3])
    else
        panel.intentText:SetTextColor(INTENT_COLOR_OTHER[1], INTENT_COLOR_OTHER[2], INTENT_COLOR_OTHER[3])
    end
    panel.intentText:SetText(intent)
    panel.messageText:SetText(message)
    panel:Show()
    scheduleAutoDismiss(panel)
end

-- D13 -- the one surface proven to render: a single chat line naming the
-- sender (led with, since whispering them is the only available action), the
-- matched rule, and the guessed intent. Only ever called from fireAlert, which
-- (via processMessage's checkCooldown gate) never runs for a suppressed
-- repeat -- so a suppressed alert prints nothing, by construction rather than
-- by a separate check here.
local function printAlertLine(sender, ruleName, intent, message)
    print(sender .. " (" .. ruleName .. ", " .. intent .. "): " .. message)
end

fireAlert = function(sender, ruleName, intent, lineType, channelName, message, now)
    ChatWatcher.alerts[#ChatWatcher.alerts + 1] = {
        sender = sender,
        rule = ruleName,
        intent = intent,
        lineType = lineType,
        channel = channelName,
        message = message,
        ts = now,
    }
    showAlertPanel(sender, ruleName, intent, message, channelName or lineType, lineType, channelName)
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
    local normalized = ChatWatcher.normalizeBody(message)
    local matched = ChatWatcher.matchRules(normalized, activeRuleSubset())
    if #matched == 0 then
        return
    end
    local intent = ChatWatcher.labelIntent(normalized)
    for _, ruleName in ipairs(matched) do
        if ChatWatcher.checkCooldown(sender, ruleName, now) then
            fireAlert(sender, ruleName, intent, lineType, channelName, message, now)
        end
    end
end

local watcherFrame = CreateFrame("Frame", "ChatWatcherEventFrame", UIParent)
watcherFrame:RegisterEvent("CHAT_MSG_CHANNEL")
watcherFrame:RegisterEvent("CHAT_MSG_YELL")
watcherFrame:SetScript("OnEvent", function(_, event, ...)
    if event == "CHAT_MSG_CHANNEL" then
        local message, sender = ...
        local channelName = select(9, ...)
        processMessage(message, sender, "channel", channelName, GetTime())
    elseif event == "CHAT_MSG_YELL" then
        local message, sender = ...
        processMessage(message, sender, "yell", nil, GetTime())
    end
end)
