-- Ironledger_Capture hearthstone cooldown (ADR 0393).
--
-- A per-character, latest-wins ["hearth"] section: the Hearthstone's (item 6948) cooldown as an
-- ABSOLUTE ready time, so a page drawn while the character is offline can work out the time left.
--
--   ["hearth"] = { ts, item = 6948, ready? = epoch seconds, duration = whole seconds,
--                  enabled = bool, bind? = display name }
--
-- Read with C_Container.GetItemCooldown(6948) -> startTime, duration, enable, on
-- BAG_UPDATE_COOLDOWN and HEARTHSTONE_BOUND ONLY: the first fires within a second of every login
-- carrying the server's reading, so no login/entering-world read (it could land first and store
-- a stale "ready") and no logout read (teardown accessors misreport). startTime is on the
-- GetTime() clock, so ready = time() + (startTime + duration - GetTime()), rounded; the two
-- clocks' zeros never enter. A missing, secret or non-number answer, or a negative duration,
-- skips the write (ADR 0332); duration 0 is "ready" (no `ready` key); enable 0 is "on hold".
-- The bind is display text, never a key; an unreadable bind is absent and never costs the
-- cooldown. BAG_UPDATE_COOLDOWN fires for any bag item, so the section is rewritten only when
-- ready (more than 1 s), enabled or bind differs from the STORED section.

local _, ns = ...

local HEARTHSTONE_ITEM_ID = 6948   -- the facet's own definition, not a tuning constant
local READY_TOLERANCE_SEC = 1      -- two clocks read at different moments round apart by this much

local function readBind()
    if type(GetBindLocation) ~= "function" then return nil end
    local ok, v = pcall(GetBindLocation)
    if not ok or type(v) ~= "string" or v == "" or ns.isSecret(v) then return nil end
    return v
end

local function captureHearth()
    if not ns.captureOk("hearth") then return end
    local ok, start, duration, enable = pcall(C_Container.GetItemCooldown, HEARTHSTONE_ITEM_ID)
    if not ok then return end
    start, duration, enable = ns.cleanNumber(start), ns.cleanNumber(duration), ns.cleanNumber(enable)
    if not start or not duration or not enable or duration < 0 then return end

    local enabled = enable ~= 0
    local now = time()
    local ready
    if enabled and duration > 0 then
        ready = math.floor(now + (start + duration - GetTime()) + 0.5)
    end
    local bind = readBind()

    local c = ns.entry()
    local old = c["hearth"]
    if type(old) == "table" then
        local sameReady
        if old.ready == nil or ready == nil then
            sameReady = old.ready == ready
        else
            sameReady = math.abs(ready - old.ready) <= READY_TOLERANCE_SEC
        end
        if sameReady and old.enabled == enabled and old.bind == bind then return end
    end

    ns.noteItemIcon(HEARTHSTONE_ITEM_ID)   -- Ironledger ADR 0785 D1
    c["hearth"] = {
        ["ts"] = now,
        ["item"] = HEARTHSTONE_ITEM_ID,
        ["ready"] = ready,
        ["duration"] = math.floor(duration + 0.5),
        ["enabled"] = enabled,
        ["bind"] = bind,
    }
end

ns.on("BAG_UPDATE_COOLDOWN", captureHearth)
ns.on("HEARTHSTONE_BOUND", captureHearth)
