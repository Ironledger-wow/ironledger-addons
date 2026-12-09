-- Ironledger_Walk's own walk engine and its build-level walk kinds (ADR 0382).
--
-- Two engines, one walk at a time between them. The item tooltip walk (first below) reads
-- each item through the embedded tooltip library's completeness engine on its own 0.2 s
-- ticker, the step that library's attempt and NOT_LOADED_TICKS counts were measured
-- against. Every other kind runs on the frame-driven runner:
--
-- A native kind declares: id, title, shape (an integer, raised when its record changes),
-- available() -> bool, prepare() -> total (and builds any key list it needs),
-- read(i, store) for i = 1..total (store(key, record) writes one record), and an optional
-- batch (reads per frame). Records land in Ironledger_WalkDB.walks[id] = { build, shape, data },
-- holding the newest build only; a finished walk writes Ironledger_WalkDB.receipts[id].
-- One walk runs at a time, pauses in combat, and starts only from the window.

local W = {}
Ironledger_Walk.native = W

local function buildKey()
    local version, build = GetBuildInfo()
    return tostring(version) .. "." .. tostring(build)
end
Ironledger_Walk.buildKey = buildKey

-- ── value hygiene ─────────────────────────────────────────────────────────────
local hasSecretCheck = type(issecretvalue) == "function"
local function isSecret(v)
    if not hasSecretCheck then return false end
    local ok, s = pcall(issecretvalue, v)
    return ok and s and true or false
end

local function copy(v, depth)
    depth = depth or 0
    if isSecret(v) then return nil end
    local t = type(v)
    if t == "table" then
        if depth >= 5 then return nil end
        local out = {}
        for k, x in pairs(v) do
            local kt = type(k)
            if kt == "string" or kt == "number" then
                local c = copy(x, depth + 1)
                if c ~= nil then out[k] = c end
            end
        end
        return out
    elseif t == "string" or t == "number" or t == "boolean" then
        return v
    end
    return nil
end

local function resolve(path)
    local v = _G
    for part in string.gmatch(path, "[^%.]+") do
        if type(v) ~= "table" then return nil end
        v = v[part]
    end
    return v
end

local function has(path) return type(resolve(path)) == "function" end

-- First return of a guarded call, copied; nil on a missing function or an error.
local function first(path, ...)
    local fn = resolve(path)
    if type(fn) ~= "function" then return nil end
    local ok, v = pcall(fn, ...)
    if not ok then return nil end
    return copy(v)
end

-- One rank's tooltip answer mapped through the embedded library's `buildTooltipLines`
-- (resolved at call time), or nil -- a hole -- when the answer is missing, raises, is
-- malformed, is secret or maps to no line (ADR 0382 D8).
local function mappedLines(fn, ...)
    if type(fn) ~= "function" then return nil end
    local ok, d = pcall(fn, ...)
    if not ok or type(d) ~= "table" or type(d.lines) ~= "table" then return nil end
    local lib = LibStub and LibStub("LibCaptureTooltip-1.0", true)
    if not (lib and type(lib.buildTooltipLines) == "function") then return nil end
    local okM, lines, secret = pcall(lib.buildTooltipLines, d.lines)
    if not okM or secret or type(lines) ~= "table" or #lines == 0 then return nil end
    return lines
end

-- ── engine ────────────────────────────────────────────────────────────────────
local kinds = {}
local run = nil   -- { kind, i, total, state, started, active, banked, captured }

local function root()
    Ironledger_WalkDB = type(Ironledger_WalkDB) == "table" and Ironledger_WalkDB or {}
    Ironledger_WalkDB.walks = Ironledger_WalkDB.walks or {}
    Ironledger_WalkDB.receipts = Ironledger_WalkDB.receipts or {}
    return Ironledger_WalkDB
end

local function now() return GetTime and GetTime() or 0 end

local function bank()
    if run and run.segment then
        run.banked = run.banked + (now() - run.segment)
        run.segment = nil
    end
end

local runner = CreateFrame("Frame")
runner:Hide()

local function finish(state)
    bank()
    run.state = state
    if state == "done" then
        local db = root()
        -- ADR 0413 D4: an id-range walk replaces the held record only here, with its receipt.
        if run.buffer then
            db.walks[run.kind.id] = { build = run.buildKey, shape = run.kind.shape,
                startedAt = run.startedAt, data = run.buffer.data, count = run.buffer.count }
        end
        db.receipts[run.kind.id] = {
            build = buildKey(), shape = run.kind.shape, total = run.total,
            stored = run.captured, finishedAt = time(), seconds = run.banked,
            maxId = run.idRange and run.lastHit or nil,
            maxGap = run.idRange and run.maxGap or nil,
        }
    end
    runner:Hide()
end

runner:SetScript("OnUpdate", function()
    if not run or run.state ~= "running" then return end
    if InCombatLockdown and InCombatLockdown() then
        -- The open segment ends at the last frame walked, not at this one: the frame that
        -- finds combat may be long after the walk last advanced.
        if run.segment then
            run.banked = run.banked + math.max((run.frameAt or run.segment) - run.segment, 0)
            run.segment = nil
        end
        run.combat = true
        return
    end
    run.combat = false
    if not run.segment then run.segment = now() end
    run.frameAt = now()
    local kind = run.kind
    local batch = kind.batch or 25
    local walk = run.buffer or root().walks[kind.id]
    local function store(key, record)
        if record ~= nil then
            if walk.data[key] == nil then walk.count = (walk.count or 0) + 1 end
            walk.data[key] = record
            run.captured = run.captured + 1
        end
    end
    if run.idRange then
        -- ADR 0382 D17: an id is a hit when its read stored something. The walk never stops
        -- before the previous walk's highest id; past it, it stops once the run of misses
        -- exceeds the largest gap between hits (the previous walk's, or this walk's own).
        for i = run.i, run.i + batch - 1 do
            local before = run.captured
            local ok = pcall(kind.read, i, store)
            if not ok then run.errors = run.errors + 1 end
            if run.captured > before then
                if run.lastHit > 0 and i - run.lastHit > run.maxGap then
                    run.maxGap = i - run.lastHit
                end
                run.lastHit = i
            end
            run.i = i + 1
            -- ADR 0413 D1: with history and no hit, the walk stops at the bound, no receipt.
            if run.floor > 0 and run.lastHit == 0 and i > run.floor + run.gapLimit then
                run.total = i
                finish("no_answer")
                return
            end
            local limit = math.max(run.gapLimit, run.maxGap)
            if run.gapLimit == 0 then limit = math.max(limit, run.lastHit) end
            if i > run.floor and run.lastHit > 0 and i - run.lastHit > limit then
                run.total = i
                finish("done")
                return
            end
        end
        run.total = math.max(run.floor, run.lastHit) + math.max(run.gapLimit, run.maxGap)
        return
    end
    local last = math.min(run.i + batch - 1, run.total)
    for i = run.i, last do
        -- ADR 0582 D1/D2: a kind may hold an entry until it can be read ("wait", retried next
        -- frame, the entries after it held too) or skip it under a reason (no record stored).
        local verdict = "go"
        if kind.ready then
            local okR, v = pcall(kind.ready, i)
            if okR and v ~= nil then verdict = v end
        end
        if verdict == "wait" then
            run.i = i
            return
        elseif verdict == "go" then
            local ok = pcall(kind.read, i, store)
            if not ok then run.errors = run.errors + 1 end
        else
            run.skips[verdict] = (run.skips[verdict] or 0) + 1
        end
        run.i = i + 1
    end
    if run.i > run.total then finish("done") end
end)

function W.register(kind)
    kinds[#kinds + 1] = kind
    Ironledger_Walk.register({
        id = kind.id, title = kind.title, native = true, shape = kind.shape,
        unavailableText = kind.unavailableText, skipCounts = kind.skipCounts,
        list = function() return kind.available() and "native" or nil end,
        api = {
            start = function() W.start(kind) end,
            pause = function() if run and run.kind == kind then bank(); run.state = "paused" end end,
            resume = function() if run and run.kind == kind then run.state = "running"; runner:Show() end end,
            stop = function() if run and run.kind == kind then finish("stopped") end end,
            state = function() return W.state(kind) end,
        },
    })
end

-- ADR 0382 D17: (highest id, largest gap) of the previous walk of an id-range kind, from its
-- receipt, else from the walked data still held. With no history at all the gap allowed is
-- the highest id found so far, so a first walk on a fresh account cannot stop inside a real
-- gap: it waits out as many misses as the id space it has already seen.
function W.history(kind, prior)
    local receipt = root().receipts[kind.id]
    if type(receipt) == "table" and tonumber(receipt.maxId) and tonumber(receipt.maxGap) then
        return tonumber(receipt.maxId), tonumber(receipt.maxGap)
    end
    local ids = {}
    if type(prior) == "table" and type(prior.data) == "table" then
        for key in pairs(prior.data) do
            local n = tonumber(key)
            if n then ids[#ids + 1] = n end
        end
    end
    table.sort(ids)
    local maxGap = 0
    for i = 2, #ids do
        if ids[i] - ids[i - 1] > maxGap then maxGap = ids[i] - ids[i - 1] end
    end
    return ids[#ids] or 0, maxGap
end

-- Walking seconds of the running walk (banked time plus the open segment), combat and
-- operator pauses excluded; 0 with no walk.
function W.activeSeconds()
    if not run then return 0 end
    return run.banked + (run.segment and (now() - run.segment) or 0)
end

-- True while `kind` is the walk that is running or paused.
function W.isRunning(kind)
    return run ~= nil and run.kind == kind and (run.state == "running" or run.state == "paused")
end

-- One walk at a time across both engines: the item walk reports its own activity here.
function W.busy()
    if W.itemActive and W.itemActive() then return true end
    return run ~= nil and (run.state == "running" or run.state == "paused")
end

function W.start(kind)
    if W.busy() then return end
    local ok, total = pcall(kind.prepare)
    if not ok or type(total) ~= "number" then return end
    local db = root()
    local prior = db.walks[kind.id]
    if not kind.idRange and not (kind.accumulate and type(prior) == "table" and prior.build == buildKey()
            and type(prior.data) == "table") then
        db.walks[kind.id] = { build = buildKey(), shape = kind.shape, startedAt = time(),
            data = {}, count = 0 }
    end
    run = { kind = kind, i = 1, total = total, state = "running", banked = 0,
            captured = 0, errors = 0, skips = {} }
    if kind.idRange then
        local floor, gap = W.history(kind, prior)
        run.idRange, run.floor, run.gapLimit = true, floor, gap
        run.lastHit, run.maxGap = 0, 0
        run.buffer = { data = {}, count = 0 }
        run.buildKey, run.startedAt = buildKey(), time()
        run.total = floor + gap
        runner:Show()
        return
    end
    if total == 0 then finish("done") return end
    runner:Show()
end

-- The state of a kind no walk has run for this session, read from what Ironledger_WalkDB holds:
-- done (a receipt on this build at this shape), stopped (walked data on this build at this
-- shape) or idle.
local function persistedState(id, shape)
    local db = root()
    local walk, receipt = db.walks[id], db.receipts[id]
    local build = buildKey()
    local stored = (type(walk) == "table" and walk.build == build and walk.shape == shape
        and tonumber(walk.count)) or 0
    if type(receipt) == "table" and receipt.build == build and receipt.shape == shape then
        if stored == 0 then stored = tonumber(receipt.stored) or 0 end
        return { state = "done", alreadyStored = stored, skipped = {},
            total = tonumber(receipt.total) or 0, finished = tonumber(receipt.total) or 0,
            remaining = 0, captured = tonumber(receipt.stored) or stored,
            activeSeconds = tonumber(receipt.seconds) or 0 }
    end
    if stored > 0 then
        return { state = "stopped", alreadyStored = stored, skipped = {} }
    end
    return { state = "idle", alreadyStored = stored, skipped = {} }
end

function W.state(kind)
    if not run or run.kind ~= kind then return persistedState(kind.id, kind.shape) end
    local state = run.state
    if state == "running" and run.combat then state = "paused_combat" end
    local active = run.banked + (run.segment and (now() - run.segment) or 0)
    return {
        state = state, total = run.total, finished = math.min(run.i - 1, run.total),
        remaining = math.max(run.total - (run.i - 1), 0), captured = run.captured,
        alreadyStored = run.captured, activeSeconds = active, skipped = copy(run.skips) or {},
        errors = run.errors,
        noAnswer = run.idRange and run.floor == 0 and run.lastHit == 0 or false,
        lastId = run.i - 1,
    }
end

-- ── kind: item tooltips (ADR 0345, 0374, 0376; moved here by ADR 0382 D2) ──────
-- Walks the finished Item list walk's ids (`Ironledger_WalkDB.walks.item_list.data`, ADR 0412
-- D1), reading each item's rendered tooltip through the embedded library's completeness
-- engine once the client has cached the item's data. Its own 0.2 s C_Timer ticker drives it: each tick
-- re-checks the still-pending ids and requests up to BATCH_SIZE new ones. Out of combat and
-- not operator-paused only; combat ticks and paused ticks never advance the library's clock.
--
-- Storage: Ironledger_WalkDB.walks.item_tooltips = { build = "<version>.<build>", shape = 2,
-- count, data = { [itemID] = { lines, name, quality, icon, itemLevel, reqLevel, stack,
-- sellPrice } } (the four facts from C_Item.GetItemInfo, left out when it does not answer
-- a number, ADR 0412 D3), skipped = { [itemID] = reason },
-- strings = { values, missing } } (the client strings the checks compared against, written at
-- each Start). A Start on the same build resumes: an id already stored is neither requested
-- nor read again. A Start on a new build replaces the record. A finished whole list writes
-- the receipt; a stopped or paused walk writes none.
do
    local BATCH_SIZE = 10             -- ids requested per tick (0374 R6)
    local SHAPE = 2
    local SKIP_REASONS = { "placeholder", "spell", "unstable", "no_tooltip", "not_found",
                           "not_loaded" }
    local lib = LibStub and LibStub("LibCaptureTooltip-1.0", true) or nil

    -- mode: idle (nothing walked this session) | active | manual (operator paused) |
    -- stopped | done; 'paused_combat' is derived live from the lockdown, never stored.
    local mode = "idle"
    local catalogIds, cursor = {}, 1
    local pending, finished = {}, {}   -- itemID -> true: requested and waiting / finished
    local walkIds, counted = {}, {}    -- itemID -> true: in this walk / captured or skipped
    local capturedCount, alreadyCount = 0, 0
    local skipCount = {}
    local activeAcc, segStart = 0, nil   -- walking seconds banked, and the open segment's start
    local ticker = nil
    local runBuild = nil                 -- the "<version>.<build>" this walk writes under

    local function inCombat() return InCombatLockdown and InCombatLockdown() and true or false end

    local function resetSkips()
        for _, reason in ipairs(SKIP_REASONS) do skipCount[reason] = 0 end
    end
    resetSkips()

    local function spellApisPresent()
        return C_Item and C_Item.GetItemSpell and C_Spell
            and C_Spell.IsSpellDataCached and C_Spell.RequestLoadSpellData
    end

    -- The engine gate (0345 D2, 0321 D1): every API the walk needs, a way to recognise a
    -- product (0376 D7) and a build number.
    local function gate()
        if not (lib and C_TooltipInfo and C_TooltipInfo.GetItemByID
                and C_Item and C_Item.RequestLoadItemDataByID
                and C_Item.IsItemDataCachedByID and spellApisPresent()
                and C_Timer and C_Timer.NewTicker) then
            return false
        end
        if lib.itemDataType() == nil then return false end
        local _, buildNumber = GetBuildInfo()
        return buildNumber ~= nil
    end

    -- The item list (ADR 0412 D1): the ascending positive integer ids the Item list walk
    -- holds, once that walk has a receipt AND a record on the running build at its shape and
    -- the record names at least one id; otherwise nil (never a partial or another build's
    -- list, never a zero-read walk).
    local function itemListShape()
        for _, kind in ipairs(kinds) do
            if kind.id == "item_list" then return kind.shape end
        end
        return nil
    end

    local function itemList()
        local shape, build = itemListShape(), buildKey()
        local db = root()
        local receipt, walk = db.receipts.item_list, db.walks.item_list
        if type(receipt) ~= "table" or receipt.build ~= build or receipt.shape ~= shape then
            return nil
        end
        if type(walk) ~= "table" or walk.build ~= build or walk.shape ~= shape
                or type(walk.data) ~= "table" then
            return nil
        end
        local ids = {}
        for key in pairs(walk.data) do
            if type(key) == "number" and key > 0 and key == math.floor(key) then
                ids[#ids + 1] = key
            end
        end
        if #ids == 0 then return nil end
        table.sort(ids)
        return ids
    end

    -- The facts C_Item.GetItemInfo answers for an item (returns 4, 5, 8 and 11), a number
    -- each or absent: 0 is an answer, anything else is not (ADR 0412 D3).
    local function itemFacts(id)
        local fn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
        if type(fn) ~= "function" then return {} end
        local ok, _, _, _, level, minLevel, _, _, stack, _, _, sellPrice = pcall(fn, id)
        if not ok then return {} end
        local out = {}
        local function put(key, v)
            if not isSecret(v) and type(v) == "number" then out[key] = v end
        end
        put("itemLevel", level)
        put("reqLevel", minLevel)
        put("stack", stack)
        put("sellPrice", sellPrice)
        return out
    end

    -- A fresh walk record for this walk's build, replacing whatever the walk held.
    local function newRecord()
        local w = { build = runBuild, shape = SHAPE, count = 0, data = {}, skipped = {} }
        root().walks.item_tooltips = w
        return w
    end

    -- The walk record of this walk's build, its data and skipped tables made sound.
    local function record()
        local w = root().walks.item_tooltips
        if type(w) ~= "table" or w.build ~= runBuild then w = newRecord() end
        if type(w.data) ~= "table" then w.data, w.count = {}, 0 end
        if type(w.skipped) ~= "table" then w.skipped = {} end
        return w
    end

    local function alreadyStored(data, id)
        -- Only an entry in the 0374 D2 shape went through the completeness checks; a bare
        -- 0345 line array on the same build is walked again and replaced.
        local entry = data[id]
        return type(entry) == "table" and entry.lines ~= nil
    end

    -- A walk id that ended without a capture: count it once under its reason.
    -- ADR 0447 D1: a skipped key is counted under ONE reason; a later report under another
    -- (a late refusal) moves it. `counted[key]` holds the reason, or true for a capture.
    local function countSkip(key, reason)
        if not (walkIds[key] and skipCount[reason] ~= nil) then return end
        local prior = counted[key]
        if prior == reason or prior == true then return end
        if prior then skipCount[prior] = skipCount[prior] - 1 end
        counted[key] = reason
        skipCount[reason] = skipCount[reason] + 1
    end

    -- The library's onSkip: counted once, and recorded in the walk's `skipped`.
    local function onSkip(key, reason)
        countSkip(key, reason)
        record().skipped[key] = reason
    end

    local function storeItem(id, mapped)
        local meta, secret = lib.readMeta(id)
        if secret then return false end
        local w = record()
        if w.data[id] == nil then w.count = (tonumber(w.count) or 0) + 1 end
        local facts = itemFacts(id)
        w.data[id] = { lines = mapped, name = meta.name, quality = meta.quality, icon = meta.icon,
            itemLevel = facts.itemLevel, reqLevel = facts.reqLevel, stack = facts.stack,
            sellPrice = facts.sellPrice }
        w.skipped[id] = nil   -- a stored capture supersedes a skip recorded earlier this build
        if walkIds[id] and not counted[id] then
            counted[id] = true
            capturedCount = capturedCount + 1
        end
    end

    local function finishId(id)
        finished[id] = true
        pending[id] = nil
    end

    -- A walk id the client refused or never answered: record why and stop walking it.
    local function failWalkId(id, reason)
        lib.fail(id, reason, onSkip, id)
        finishId(id)
    end

    -- Capture one walk id if it is now cached; one call is one attempt.
    local function tryCapture(id)
        if finished[id] then pending[id] = nil; return end
        local why = lib.failedReason(id)
        if why then   -- refused or silent as a product of another item: its own entry too
            failWalkId(id, why)
            return
        end
        local done = lib.attempt(id, id,
            function() return C_TooltipInfo.GetItemByID(id) end,
            function(mapped) return storeItem(id, mapped) end, "walk", true,
            function() finishId(id) end, onSkip)
        if done then
            if not counted[id] then countSkip(id, "no_tooltip") end   -- finished with neither a capture nor a reason (secret)
            finishId(id)
        end
    end

    -- Walking seconds are banked in segments; a segment is open only while the walk is
    -- active (not operator-paused) and the client is out of combat.
    local function accrue()
        if segStart then activeAcc = activeAcc + (now() - segStart); segStart = nil end
    end
    local function beginSegment()
        if mode == "active" and segStart == nil and not inCombat() then segStart = now() end
    end

    local function cancelTicker()
        if ticker then ticker:Cancel(); ticker = nil end
    end

    -- The whole list is finished: the walk is done and its receipt written (ADR 0382 D5).
    local function finishWalk()
        accrue()
        mode = "done"
        cancelTicker()
        root().receipts.item_tooltips = { build = runBuild, shape = SHAPE,
            total = #catalogIds, stored = tonumber(record().count) or 0,
            finishedAt = time(), seconds = activeAcc }
    end

    local function tick()
        if mode ~= "active" or inCombat() then return end
        lib.tick("walk")
        for id in pairs(pending) do pcall(tryCapture, id) end
        local requested = 0
        -- ADR 0447 D3: a request goes out only while fewer than max(a batch, the answers of the
        -- last NOT_LOADED_TICKS ticks) are in flight, re-judged before each one.
        while cursor <= #catalogIds and requested < BATCH_SIZE
              and lib.inFlight("walk") < math.max(BATCH_SIZE, lib.answers("walk")) do
            local id = catalogIds[cursor]
            cursor = cursor + 1
            if not finished[id] then
                lib.requestOnce(id, "walk")
                requested = requested + 1
                pending[id] = true
                pcall(tryCapture, id)   -- may already be cached this same tick
            end
        end
        if cursor > #catalogIds and next(pending) == nil then finishWalk() end
    end

    local function isActiveMode() return mode == "active" or mode == "manual" end
    W.itemActive = isActiveMode

    local function start(ids)
        if type(ids) ~= "table" or W.busy() or not gate() then return end
        local listed, seen = {}, {}
        for i = 1, #ids do
            local n = ids[i]
            if type(n) == "number" and n > 0 and n == math.floor(n) and not seen[n] then
                seen[n] = true
                listed[#listed + 1] = n
            end
        end
        if #listed == 0 then return end
        runBuild = buildKey()
        -- the walk record: resumed on the same build and shape, replaced otherwise
        local prior = root().walks.item_tooltips
        local w
        if type(prior) == "table" and prior.build == runBuild and prior.shape == SHAPE
                and type(prior.data) == "table" then
            w = prior
            local n = 0
            for _ in pairs(w.data) do n = n + 1 end
            w.count = n
            if type(w.skipped) ~= "table" then w.skipped = {} end
        else
            w = newRecord()
        end
        local values, missing = lib.stringsReport()
        w.strings = { values = values, missing = missing }
        -- the resume check: ids already stored on this build are not walked again
        catalogIds, walkIds, counted, pending, finished = {}, {}, {}, {}, {}
        capturedCount, alreadyCount, cursor = 0, 0, 1
        resetSkips()
        for _, id in ipairs(listed) do
            if alreadyStored(w.data, id) then
                alreadyCount = alreadyCount + 1
            else
                catalogIds[#catalogIds + 1] = id
                walkIds[id] = true
                lib.forget(id)
            end
        end
        activeAcc, segStart = 0, nil
        cancelTicker()
        if #catalogIds == 0 then
            finishWalk()
            return
        end
        mode = "active"
        beginSegment()
        ticker = C_Timer.NewTicker(0.2, tick)
    end

    local function state()
        if mode == "idle" then return persistedState("item_tooltips", SHAPE) end
        local shown = mode
        if mode == "active" then
            shown = inCombat() and "paused_combat" or "running"
        elseif mode == "manual" then
            shown = "paused"
        end
        local skipped, skippedTotal = {}, 0
        for k, v in pairs(skipCount) do skipped[k] = v; skippedTotal = skippedTotal + v end
        local done = capturedCount + skippedTotal
        return {
            state = shown, total = #catalogIds, alreadyStored = alreadyCount,
            captured = capturedCount, finished = done, remaining = #catalogIds - done,
            activeSeconds = activeAcc + (segStart and (now() - segStart) or 0),
            skipped = skipped,
        }
    end

    Ironledger_Walk.register({
        id = "item_tooltips", title = "Item tooltips", shape = SHAPE, native = true,
        skipCounts = true, unavailableText = "Run the Item list walk first",
        list = function()
            if not gate() or itemList() == nil then return nil end
            return "native"
        end,
        engine = {
            start = function() pcall(start, itemList()) end,
            pause = function()
                if mode ~= "active" then return end
                accrue()
                mode = "manual"
            end,
            resume = function()
                if mode ~= "manual" then return end
                mode = "active"
                beginSegment()
            end,
            stop = function()
                if not isActiveMode() then return end
                accrue()
                mode = "stopped"
                cancelTicker()
            end,
            state = state,
        },
    })

    -- Combat boundaries close and reopen the walking segment; the client's answer to a
    -- request completes (or refuses) a pending id at once (0376 D3).
    local events = CreateFrame("Frame")
    for _, event in ipairs({ "PLAYER_REGEN_DISABLED", "PLAYER_REGEN_ENABLED",
                             "ITEM_DATA_LOAD_RESULT" }) do
        pcall(events.RegisterEvent, events, event)
    end
    events:SetScript("OnEvent", function(_, event, itemID, success)
        if event == "PLAYER_REGEN_DISABLED" then pcall(accrue) return end
        if event == "PLAYER_REGEN_ENABLED" then pcall(beginSegment) return end
        if isSecret(itemID) or type(itemID) ~= "number" or itemID <= 0 or not lib then return end
        if success == false then
            -- refused: finished for the session at once, and every host naming the refused
            -- product ends now under the product's reason
            local wasPending = pending[itemID]
            if not lib.refuse(itemID, wasPending) then return end
            if wasPending then failWalkId(itemID, "not_found") end
            return
        end
        if pending[itemID] then pcall(tryCapture, itemID) end
    end)
end

-- ── kind: Legacy trees and every node's text ──────────────────────────────────
-- Every node of the three Legacy trees (position, ranks, entries, edges) and, per entry,
-- its definition, spell, icon and tooltip text at every rank from 0 to its maximum, taken
-- or not (ADR 0382 D8; the in-game counterpart of the --legacy-trees extract). Shape 2: each
-- rank's text is the tooltip library's mapped lines, texts[rank + 1], a hole where the
-- answer was secret, empty or malformed.
-- ADR 0582: an entry is read once its definition spell is cached (the text of a trait tooltip
-- is the spell's description). `ready` holds an uncached entry, and the entries after it, for
-- up to SPELL_WAIT_SECONDS of walking time; a refused or silent spell skips the entry under
-- "spell".
do
    local SPELL_WAIT_SECONDS = 5
    local entries
    local requested, refused, hold = {}, {}, nil   -- hold = { spell, since }
    local kind

    -- Resolves the entry's trait entry, definition and spell once; `ready` and `read` share it.
    local function resolve(e)
        if e.resolved then return e end
        e.resolved = true
        e.entryInfo = first("C_Traits.GetEntryInfo", e.configId, e.entryId)
        if type(e.entryInfo) == "table" and e.entryInfo.definitionID then
            e.definition = first("C_Traits.GetDefinitionInfo", e.entryInfo.definitionID)
            if type(e.definition) == "table" then e.spellId = e.definition.spellID end
        end
        return e
    end

    local function definitionSpell(e)
        local spellId = resolve(e).spellId
        if type(spellId) == "number" then return spellId end
    end

    local function ready(i)
        if i == 1 then return "go" end
        local spell = definitionSpell(entries[i - 1])
        if not spell then return "go" end
        local okC, cached = pcall(C_Spell.IsSpellDataCached, spell)
        if okC and cached then hold = nil; return "go" end
        if refused[spell] then hold = nil; return "spell" end
        if not requested[spell] then
            requested[spell] = true
            pcall(C_Spell.RequestLoadSpellData, spell)
        end
        if not (hold and hold.spell == spell and hold.entry == i) then
            hold = { spell = spell, entry = i, since = W.activeSeconds() }
        end
        if W.activeSeconds() - hold.since >= SPELL_WAIT_SECONDS then hold = nil; return "spell" end
        return "wait"
    end

    local loads = CreateFrame("Frame")
    pcall(loads.RegisterEvent, loads, "SPELL_DATA_LOAD_RESULT")
    loads:SetScript("OnEvent", function(_, _, spell, success)
        if success ~= false or isSecret(spell) or type(spell) ~= "number" then return end
        if hold and hold.spell == spell and requested[spell] and W.isRunning(kind) then
            refused[spell] = true
        end
    end)

    kind = {
        id = "legacy_trees", title = "Legacy trees and node text", shape = 2, batch = 2,
        skipCounts = true, ready = ready,
        available = function()
            return type(Constants) == "table" and type(Constants.LegacyConsts) == "table"
                and has("C_Traits.GetTreeNodes") and has("C_TooltipInfo.GetTraitEntry")
                and has("C_Spell.IsSpellDataCached") and has("C_Spell.RequestLoadSpellData")
        end,
        prepare = function()
            entries = {}
            requested, refused, hold = {}, {}, nil
            local consts = Constants.LegacyConsts
            local walk = root().walks
            local nodes = {}
            for _, key in ipairs({ "LEGACY_TREE_PROFESSIONS_ID", "LEGACY_TREE_ADVENTURE_ID",
                                   "LEGACY_TREE_PROGRESSION_ID" }) do
                local treeId = consts[key]
                local configId = first("C_Traits.GetConfigIDByTreeID", treeId)
                local nodeIds = first("C_Traits.GetTreeNodes", treeId)
                if type(nodeIds) == "table" then
                    for _, nodeId in ipairs(nodeIds) do
                        local ni = first("C_Traits.GetNodeInfo", configId, nodeId)
                        if type(ni) == "table" then
                            nodes[#nodes + 1] = { tree = key, treeId = treeId, nodeId = nodeId,
                                info = ni }
                            if type(ni.entryIDs) == "table" then
                                for _, entryId in ipairs(ni.entryIDs) do
                                    entries[#entries + 1] = { configId = configId,
                                        entryId = entryId, nodeId = nodeId,
                                        maxRanks = tonumber(ni.maxRanks) or 1 }
                                end
                            end
                        end
                    end
                end
            end
            Ironledger_Walk.native.pendingNodes = nodes
            return #entries + 1
        end,
        read = function(i, store)
            if i == 1 then
                for _, n in ipairs(Ironledger_Walk.native.pendingNodes or {}) do
                    store("node:" .. n.nodeId, n)
                end
                return
            end
            local e = entries[i - 1]
            local ei, di, spellId = resolve(e).entryInfo, e.definition, e.spellId
            local maxRanks = (type(ei) == "table" and tonumber(ei.maxRanks)) or e.maxRanks
            local texts = {}
            for rank = 0, maxRanks do
                texts[rank + 1] = mappedLines(C_TooltipInfo.GetTraitEntry, e.entryId, rank)
            end
            store("entry:" .. e.entryId, {
                nodeId = e.nodeId, entryInfo = ei, definition = di, spellId = spellId,
                spellName = spellId and first("C_Spell.GetSpellName", spellId),
                icon = spellId and first("C_Spell.GetSpellTexture", spellId),
                maxRanks = maxRanks, texts = texts,
            })
        end,
    }
    W.register(kind)
end

-- ── kind: Legacy Challenge definitions ────────────────────────────────────────
-- Names, descriptions, icons, points and objective texts; never progress (ADR 0382 D8).
-- Shape 2: each category also records `order`, its position in GetCategoryList.
-- Shape 3 (ADR 0395 D7): each criterion also records `asset`, the 8th return of
-- GetAchievementCriteriaInfo (an achievement id for type 8, a WorldMapOverlay id for type 43).
do
    local list
    W.register({
        id = "legacy_challenges", title = "Legacy Challenge definitions", shape = 3, batch = 10,
        available = function()
            return type(Constants) == "table" and type(Constants.LegacyConsts) == "table"
                and has("GetCategoryList") and has("GetAchievementInfo")
        end,
        prepare = function()
            list = {}
            local cats = first("GetCategoryList")
            if type(cats) ~= "table" then return 0 end
            for order, cat in ipairs(cats) do
                local ok, name, parent = pcall(GetCategoryInfo, cat)
                list[#list + 1] = { category = cat, name = ok and name or nil,
                    parent = ok and parent or nil, order = order }
                local okN, n = pcall(GetCategoryNumAchievements, cat)
                for index = 1, (okN and tonumber(n)) or 0 do
                    list[#list + 1] = { category = cat, index = index }
                end
            end
            return #list
        end,
        read = function(i, store)
            local item = list[i]
            if not item.index then
                store("category:" .. item.category, { name = item.name, parent = item.parent,
                    order = item.order })
                return
            end
            local ok, id, name, _, _, _, _, _, description, flags, icon =
                pcall(GetAchievementInfo, item.category, item.index)
            if not ok or not id or isSecret(id) then return end
            local criteria = {}
            local okC, nc = pcall(GetAchievementNumCriteria, id)
            for j = 1, (okC and tonumber(nc)) or 0 do
                local okT, text, ctype, _, _, required, _, _, asset =
                    pcall(GetAchievementCriteriaInfo, id, j)
                if okT then criteria[j] = { text = copy(text), type = copy(ctype),
                    required = copy(required), asset = copy(asset) } end
            end
            local currencyId = Constants.LegacyConsts.LEGACY_POINTS_TRAIT_CURRENCY_ID
            store("challenge:" .. id, {
                category = item.category, index = item.index, name = copy(name),
                description = copy(description), flags = copy(flags), icon = copy(icon),
                points = first("C_Traits.GetTraitCurrencyForAchievement", currencyId, id),
                criteria = criteria,
            })
        end,
    })
end

-- ── kind: the client's item list ──────────────────────────────────────────────
-- Every item id the client knows locally (GetItemInfoInstant, no server round trip): the
-- in-game counterpart of the item catalog extract and the tooltip walk's list.
do
    local fn
    W.register({
        id = "item_list", title = "Item list", shape = 1, batch = 3000, idRange = true,
        available = function()
            return has("C_Item.GetItemInfoInstant") or has("GetItemInfoInstant")
        end,
        prepare = function()
            fn = (C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant
            return 0
        end,
        read = function(i, store)
            local ok, itemId, _, _, equipLoc, icon, classId, subClassId = pcall(fn, i)
            if ok and itemId then
                store(itemId, { classId = copy(classId), subClassId = copy(subClassId),
                    equipLoc = copy(equipLoc), icon = copy(icon) })
            end
        end,
    })
end

-- ── kind: the client's macro icon list ────────────────────────────────────────
-- The icons the macro window offers (ADR 0635, IconDataProvider.lua:9-21): a Spell list and an
-- Item list, each filled by two engine calls in order (loose, then macro). An entry is a
-- FileDataID or a texture name, stored exactly as the client returned it.
do
    local spell, item
    W.register({
        id = "macro_icons", title = "Macro icons", shape = 1,
        available = function()
            return type(GetLooseMacroIcons) == "function" and type(GetMacroIcons) == "function"
                and type(GetLooseMacroItemIcons) == "function"
                and type(GetMacroItemIcons) == "function"
        end,
        prepare = function()
            spell, item = {}, {}
            GetLooseMacroIcons(spell)
            GetMacroIcons(spell)
            GetLooseMacroItemIcons(item)
            GetMacroItemIcons(item)
            return #spell + #item
        end,
        read = function(i, store)
            if i <= #spell then
                store("spell:" .. i, { kind = "spell", position = i, icon = copy(spell[i]) })
            else
                local n = i - #spell
                store("item:" .. n, { kind = "item", position = n, icon = copy(item[n]) })
            end
        end,
    })
end

Ironledger_Walk.buildHostSteps()
