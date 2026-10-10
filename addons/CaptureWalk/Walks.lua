-- CaptureWalk's own walk engine and its build-level walk kinds (ADR 0382, Proposed; built
-- ahead of acceptance by operator direction 2026-10-09 so the new Forever build could test
-- it, tests to follow).
--
-- A native kind declares: id, title, shape (an integer, raised when its record changes),
-- available() -> bool, prepare() -> total (and builds any key list it needs),
-- read(i, store) for i = 1..total (store(key, record) writes one record), and an optional
-- batch (reads per frame). Records land in CaptureWalkDB.walks[id] = { build, shape, data },
-- holding the newest build only; a finished walk writes CaptureWalkDB.receipts[id].
-- One walk runs at a time, pauses in combat, and starts only from the window.

local W = {}
CaptureWalk.native = W

local function buildKey()
    local version, build = GetBuildInfo()
    return tostring(version) .. "." .. tostring(build)
end
CaptureWalk.buildKey = buildKey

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

local function tooltipLines(fn, ...)
    if type(fn) ~= "function" then return nil end
    local ok, d = pcall(fn, ...)
    if not ok or type(d) ~= "table" or type(d.lines) ~= "table" then return nil end
    local out = {}
    for i, line in ipairs(d.lines) do out[i] = copy(line) end
    return out
end

-- ── engine ────────────────────────────────────────────────────────────────────
local kinds = {}
local run = nil   -- { kind, i, total, state, started, active, banked, captured }

local function root()
    CaptureWalkDB = type(CaptureWalkDB) == "table" and CaptureWalkDB or {}
    CaptureWalkDB.walks = CaptureWalkDB.walks or {}
    CaptureWalkDB.receipts = CaptureWalkDB.receipts or {}
    return CaptureWalkDB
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
        bank()
        run.combat = true
        return
    end
    run.combat = false
    if not run.segment then run.segment = now() end
    local kind = run.kind
    local batch = kind.batch or 25
    local walk = root().walks[kind.id]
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
        local ok = pcall(kind.read, i, store)
        if not ok then run.errors = run.errors + 1 end
    end
    run.i = last + 1
    if run.i > run.total then finish("done") end
end)

function W.register(kind)
    kinds[#kinds + 1] = kind
    CaptureWalk.register({
        id = kind.id, title = kind.title, native = true, shape = kind.shape,
        unavailableText = kind.unavailableText,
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

function W.busy()
    return run ~= nil and (run.state == "running" or run.state == "paused")
end

function W.start(kind)
    if W.busy() then return end
    local ok, total = pcall(kind.prepare)
    if not ok or type(total) ~= "number" then return end
    local db = root()
    local prior = db.walks[kind.id]
    if not (kind.accumulate and type(prior) == "table" and prior.build == buildKey()
            and type(prior.data) == "table") then
        db.walks[kind.id] = { build = buildKey(), shape = kind.shape, startedAt = time(),
            data = {}, count = 0 }
    end
    run = { kind = kind, i = 1, total = total, state = "running", banked = 0,
            captured = 0, errors = 0 }
    if kind.idRange then
        local floor, gap = W.history(kind, prior)
        run.idRange, run.floor, run.gapLimit = true, floor, gap
        run.lastHit, run.maxGap = 0, 0
        run.total = floor + gap
        runner:Show()
        return
    end
    if total == 0 then finish("done") return end
    runner:Show()
end

function W.state(kind)
    if not run or run.kind ~= kind then
        local db = root()
        local walk, receipt = db.walks[kind.id], db.receipts[kind.id]
        local build = buildKey()
        local stored = (walk and walk.build == build and tonumber(walk.count)) or 0
        if type(receipt) == "table" and receipt.build == build and receipt.shape == kind.shape then
            if stored == 0 then stored = tonumber(receipt.stored) or 0 end
            return { state = "done", alreadyStored = stored, skipped = {},
                total = receipt.total or 0, finished = receipt.total or 0, remaining = 0,
                captured = receipt.stored or stored, activeSeconds = receipt.seconds or 0 }
        end
        if stored > 0 then
            return { state = "stopped", alreadyStored = stored, skipped = {} }
        end
        return { state = "idle", alreadyStored = stored, skipped = {} }
    end
    local state = run.state
    if state == "running" and run.combat then state = "paused_combat" end
    local active = run.banked + (run.segment and (now() - run.segment) or 0)
    return {
        state = state, total = run.total, finished = math.min(run.i - 1, run.total),
        remaining = math.max(run.total - (run.i - 1), 0), captured = run.captured,
        alreadyStored = run.captured, activeSeconds = active, skipped = {},
        errors = run.errors,
    }
end

-- ── kind: Legacy trees and every node's text ──────────────────────────────────
-- Every node of the three Legacy trees (position, ranks, entries, edges) and, per entry,
-- its definition, spell, icon and tooltip text at every rank from 0 to its maximum, taken
-- or not (ADR 0382 D8; the in-game counterpart of the --legacy-trees extract).
do
    local entries
    W.register({
        id = "legacy_trees", title = "Legacy trees and node text", shape = 1, batch = 2,
        available = function()
            return type(Constants) == "table" and type(Constants.LegacyConsts) == "table"
                and has("C_Traits.GetTreeNodes") and has("C_TooltipInfo.GetTraitEntry")
        end,
        prepare = function()
            entries = {}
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
            CaptureWalk.native.pendingNodes = nodes
            return #entries + 1
        end,
        read = function(i, store)
            if i == 1 then
                for _, n in ipairs(CaptureWalk.native.pendingNodes or {}) do
                    store("node:" .. n.nodeId, n)
                end
                return
            end
            local e = entries[i - 1]
            local ei = first("C_Traits.GetEntryInfo", e.configId, e.entryId)
            local di, spellId
            if type(ei) == "table" and ei.definitionID then
                di = first("C_Traits.GetDefinitionInfo", ei.definitionID)
                if type(di) == "table" then spellId = di.spellID end
            end
            local maxRanks = (type(ei) == "table" and tonumber(ei.maxRanks)) or e.maxRanks
            local texts = {}
            for rank = 0, maxRanks do
                texts[rank + 1] = tooltipLines(C_TooltipInfo.GetTraitEntry, e.entryId, rank)
            end
            store("entry:" .. e.entryId, {
                nodeId = e.nodeId, entryInfo = ei, definition = di, spellId = spellId,
                spellName = spellId and first("C_Spell.GetSpellName", spellId),
                icon = spellId and first("C_Spell.GetSpellTexture", spellId),
                maxRanks = maxRanks, texts = texts,
            })
        end,
    })
end

-- ── kind: Legacy Challenge definitions ────────────────────────────────────────
-- Names, descriptions, icons, points and objective texts; never progress (ADR 0382 D8).
do
    local list
    W.register({
        id = "legacy_challenges", title = "Legacy Challenge definitions", shape = 1, batch = 10,
        available = function()
            return type(Constants) == "table" and type(Constants.LegacyConsts) == "table"
                and has("GetCategoryList") and has("GetAchievementInfo")
        end,
        prepare = function()
            list = {}
            local cats = first("GetCategoryList")
            if type(cats) ~= "table" then return 0 end
            for _, cat in ipairs(cats) do
                local ok, name, parent = pcall(GetCategoryInfo, cat)
                list[#list + 1] = { category = cat, name = ok and name or nil,
                    parent = ok and parent or nil }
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
                store("category:" .. item.category, { name = item.name, parent = item.parent })
                return
            end
            local ok, id, name, _, _, _, _, _, description, flags, icon =
                pcall(GetAchievementInfo, item.category, item.index)
            if not ok or not id or isSecret(id) then return end
            local criteria = {}
            local okC, nc = pcall(GetAchievementNumCriteria, id)
            for j = 1, (okC and tonumber(nc)) or 0 do
                local okT, text, ctype, _, _, required = pcall(GetAchievementCriteriaInfo, id, j)
                if okT then criteria[j] = { text = copy(text), type = copy(ctype),
                    required = copy(required) } end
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

CaptureWalk.buildHostSteps()
