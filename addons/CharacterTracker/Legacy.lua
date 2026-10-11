-- CharacterTracker Legacy System capture (ADR 0375).
--
-- World of Warcraft: Forever's Legacy System: an account-wide points reading (renown-backed
-- trait currency), each character's OWN committed trait-tree spend (its "build"), and the
-- account-wide Legacy Challenges set (achievements). Classic Era has none of it (D1/D7).
--
-- D1: the WHOLE arm -- points, build AND the challenge walk -- runs only when BOTH
-- `Constants.LegacyConsts` and `C_Traits.GetConfigIDByTreeID` exist (the same existence
-- condition as the FACETS["legacy"] row in CharacterTracker.lua, which separately drives the
-- ["unavailable"] report); `legacyArmed()` below checks it directly, since the achievement API
-- itself is a generic, client-wide surface that answers on every client (Era included) and so
-- cannot be the gate. D5's "not gating" is about each individual achievement/currency CALL
-- (GetAchievementInfo, GetTraitCurrencyForAchievement, ...), each under its own pcall -- never
-- about this arm check; an empty/nil category list is a SEPARATE "not loaded yet" signal,
-- checked only once the arm is already confirmed armed.
--
-- Measured (Forever beta 1.60.1.70291, `forever_beta_1.60.1.70291_legacy.json`): ids
-- 1187/1188/1189/4225/2802 (professions/adventure/progression trees, points currency,
-- reward-track faction); one committed config answers `GetConfigIDByTreeID` for all three
-- trees; one shared pool (`GetTreeCurrencyInfo`) answers regardless of which tree is asked
-- (D4); `TRAIT_CONFIG_UPDATED` also fires for an unrelated class-talent config in the same
-- session, so the build capture it triggers filters on the Legacy config id; a full respec
-- (purchase, refund or tree reset) arrives as a single committed `TRAIT_CONFIG_UPDATED` with
-- none of the mutating `C_Traits` entry points (PurchaseRank/RefundRank/ResetTree/
-- RollbackConfig/CommitConfig) having actually run through this addon -- it never calls any
-- of them. Each challenge's points come from `C_Traits.GetTraitCurrencyForAchievement`, never
-- the achievement's own points (always 0) or its reward text (D5).
--
-- Sections (ADR 0375 D3/D4/D5/D8):
--   `CharacterTrackerDB.legacyPoints` -- ROOT, append-only array, one row per CHANGED account
--     reading: { ts, earned, outOf, cap, currencyId, factionId, realm, name }. Read on every
--     capture pass (login, the filtered TRAIT_CONFIG_UPDATED, and each settled challenge
--     walk); appended only when the (earned, outOf, cap) triple differs from the last row.
--   `CharacterTrackerDB.chars[<realm>.<name>].legacyBuild` -- per character, latest-wins,
--     wholesale overwrite: { ts, ids={professions,adventure,progression,currency,faction},
--     config, pool={quantity,maxQuantity,spent},
--     trees={[treeId]={nodes=..., states={[nodeId]={activeRank,currentRank,ranksPurchased,
--     ranksIncreased,maxRanks,canPurchaseRank,isAvailable,meetsEdgeRequirements,isVisible,
--     isDisplayError,isCascadeRepurchasable,cost?=[{id,amount},...]}}, hideSingleRankNumbers?}}
--     }. `config` is ONE scalar (all three trees must agree); `pool` is read ONCE
--     (excludeStagedChanges); each tree's nodes come from the shared `ns.readTraitNodes`; a
--     tree's own spend is DERIVED from its nodes at read time, never stored here as a second
--     figure. ADR 0380 D3 (Stage B) adds `states`, keyed by EVERY node id
--     `C_Traits.GetTreeNodes` answers (untaken included, unlike `nodes`) -- a node whose
--     GetNodeInfo is nil/raises/secret is omitted; `cost` (GetNodeCost) is omitted
--     independently on its own nil/raise/secret, kept as `{}` when genuinely free -- and
--     `hideSingleRankNumbers` (GetTreeInfo), omitted on a nil/raising/keyless/secret answer,
--     scoped to the one tree it failed for.
--   `CharacterTrackerDB.legacyChallenges` -- ROOT, latest-wins, wholesale overwrite:
--     { ts, categories=[{id,name,parent}], challenges={[achievementId]={category, index,
--     name, description, icon, points, completed, month?, day?, year?, wasEarnedByMe,
--     criteria=[{text,completed,quantity,required}]}} }.
--
-- Triggers: PLAYER_LOGIN captures points + build + challenges synchronously and ALSO arms the
-- shared challenge debounce, as a backstop for achievement data still streaming in just after
-- login (measured: RECEIVED_ACHIEVEMENT_LIST ~1.8s later);
-- TRAIT_CONFIG_UPDATED(configId) re-captures points + build ONLY when configId matches the
-- Legacy config (read fresh), otherwise nothing; RECEIVED_ACHIEVEMENT_LIST/ACHIEVEMENT_EARNED/
-- CRITERIA_UPDATE share ONE one-shot debounce whose settled walk writes challenges, then
-- re-reads points. `MAJOR_FACTION_RENOWN_LEVEL_CHANGED` is deliberately NOT subscribed (Q1):
-- an off-cycle earn waits for the next subscribed trigger.

local _, ns = ...

local LEGACY_POINTS_CAP = 200          -- ring-buffer rows for the account points series
local LEGACY_CHALLENGE_DEBOUNCE_SEC = 2   -- settle window shared by every challenge-refresh event

-- D1: the SAME existence gate as the FACETS["legacy"] row (CharacterTracker.lua) -- the whole
-- Legacy arm, including the challenge walk, runs only where the Legacy System itself exists.
local function legacyArmed()
    return type(Constants) == "table" and type(Constants.LegacyConsts) == "table"
       and C_Traits ~= nil and C_Traits.GetConfigIDByTreeID ~= nil
end

-- The five named ids `Constants.LegacyConsts` carries, read fresh on every capture (D2) --
-- { professions=, adventure=, progression=, currency=, faction= }, or nil the instant ANY one
-- is missing, non-numeric or secret (the whole capture pass -- points AND build -- is skipped,
-- never clobbering a prior good snapshot).
local LEGACY_ID_FIELDS = {
    { "professions",  "LEGACY_TREE_PROFESSIONS_ID" },
    { "adventure",    "LEGACY_TREE_ADVENTURE_ID" },
    { "progression",  "LEGACY_TREE_PROGRESSION_ID" },
    { "currency",     "LEGACY_POINTS_TRAIT_CURRENCY_ID" },
    { "faction",      "LEGACY_REWARD_TRACK_FACTION_ID" },
}
local function readIds()
    local src = Constants and Constants.LegacyConsts
    if type(src) ~= "table" then return nil end
    local ids = {}
    for i = 1, #LEGACY_ID_FIELDS do
        local key, constName = LEGACY_ID_FIELDS[i][1], LEGACY_ID_FIELDS[i][2]
        local v = ns.cleanNumber(src[constName])
        if v == nil then return nil end
        ids[key] = v
    end
    return ids
end

-- D3: the account's (earned, outOf, cap) triple, or nil the instant any one read is missing,
-- non-numeric or secret (an all-or-nothing reading -- D3/L2: a real zero is never conflated
-- with "unreadable").
local function readAccountTriple(ids)
    if not (C_MajorFactions and C_MajorFactions.GetCurrentRenownLevel
            and C_Traits and C_Traits.GetMaxAvailableTraitCurrency) then
        return nil
    end
    local okE, earned = pcall(C_MajorFactions.GetCurrentRenownLevel, ids.faction)
    if not okE or ns.cleanNumber(earned) == nil then return nil end
    local okO, outOf = pcall(C_Traits.GetMaxAvailableTraitCurrency, ids.currency, false)
    if not okO or ns.cleanNumber(outOf) == nil then return nil end
    local okC, cap = pcall(C_Traits.GetMaxAvailableTraitCurrency, ids.currency, true)
    if not okC or ns.cleanNumber(cap) == nil then return nil end
    return earned, outOf, cap
end

-- Append the account points row at the ROOT (D8: an account fact, outside any one
-- character's record) iff the triple changed from the last stored row.
local function capturePoints()
    local ids = readIds()
    if not ids then return end
    local earned, outOf, cap = readAccountTriple(ids)
    if earned == nil then return end

    local c = ns.entry()   -- guarantees CharacterTrackerDB exists; c.realm/c.name = observer
    local log = CharacterTrackerDB["legacyPoints"]
    local last = type(log) == "table" and log[#log] or nil
    if last and last["earned"] == earned and last["outOf"] == outOf and last["cap"] == cap then
        return
    end
    ns.ringAppendTo(CharacterTrackerDB, "legacyPoints", {
        ["ts"] = time(), ["earned"] = earned, ["outOf"] = outOf, ["cap"] = cap,
        ["currencyId"] = ids.currency, ["factionId"] = ids.faction,
        ["realm"] = c["realm"], ["name"] = c["name"],
    }, LEGACY_POINTS_CAP)
end

-- D4: the ONE config shared by all three trees, or nil on any nil/raising read or any
-- disagreement across trees (never picked arbitrarily).
local function readBuildConfig(ids)
    if not (C_Traits and C_Traits.GetConfigIDByTreeID) then return nil end
    local ok1, c1 = pcall(C_Traits.GetConfigIDByTreeID, ids.professions)
    local ok2, c2 = pcall(C_Traits.GetConfigIDByTreeID, ids.adventure)
    local ok3, c3 = pcall(C_Traits.GetConfigIDByTreeID, ids.progression)
    if not (ok1 and ok2 and ok3) then return nil end
    if ns.cleanNumber(c1) == nil then return nil end
    if c1 ~= c2 or c1 ~= c3 then return nil end
    return c1
end

-- D4: the one shared pool `{quantity, maxQuantity, spent}`, read ONCE (`excludeStagedChanges`
-- true) -- or nil on any missing/malformed read.
local function readBuildPool(config, professionsTreeId)
    if not (C_Traits and C_Traits.GetTreeCurrencyInfo) then return nil end
    local ok, info = pcall(C_Traits.GetTreeCurrencyInfo, config, professionsTreeId, true)
    if not ok or type(info) ~= "table" then return nil end
    local p = info[1]
    if type(p) ~= "table" then return nil end
    -- ns.cleanNumber, like every sibling read here: a secret value is never stored (ADR 0332)
    local quantity = ns.cleanNumber(p.quantity)
    local maxQuantity = ns.cleanNumber(p.maxQuantity)
    local spent = ns.cleanNumber(p.spent)
    if not (quantity and maxQuantity and spent) then return nil end
    return quantity, maxQuantity, spent
end

-- ADR 0379 D1: `GetBuildInfo()`'s 2nd return (a build-number STRING), the item-tooltip
-- walk's own idiom -- or nil when the client exposes none / the read raises.
local function clientBuildNumber()
    if type(GetBuildInfo) ~= "function" then return nil end
    local ok, _, buildNumber = pcall(GetBuildInfo)
    if not ok then return nil end
    return buildNumber
end

-- ADR 0379 D1: one taken node's tooltip at `rank`, stored into the ROOT, account-wide
-- `legacyTraitTooltips[entryId][rank]` ONLY when the embedded library's `buildTooltipLines` (the SAME helper
-- the item-tooltip walk uses -- never a second copy) returns a non-empty, non-secret
-- lines array. A nil/raising/malformed/secret/empty answer leaves that (entryId, rank)
-- without an entry and never blocks the caller; latest-wins on every write.
local function captureTraitEntryTooltip(entryId, rank, buildNumber)
    if not (C_TooltipInfo and C_TooltipInfo.GetTraitEntry) then return end
    local ok, data = pcall(C_TooltipInfo.GetTraitEntry, entryId, rank)
    if not ok or type(data) ~= "table" then return end
    local rawLines = data.lines
    if type(rawLines) ~= "table" then return end
    -- ADR 0381: resolved at call time, so an absent library captures no trait text (never an error).
    local tooltipLib = LibStub and LibStub("LibCaptureTooltip-1.0", true)
    if not (tooltipLib and tooltipLib.buildTooltipLines) then return end
    local lines, secret = tooltipLib.buildTooltipLines(rawLines)
    if secret or type(lines) ~= "table" or #lines == 0 then return end

    local root = CharacterTrackerDB
    if type(root) ~= "table" then return end
    local byEntry = root["legacyTraitTooltips"]
    if type(byEntry) ~= "table" then
        byEntry = {}
        root["legacyTraitTooltips"] = byEntry
    end
    local byRank = byEntry[entryId]
    if type(byRank) ~= "table" then
        byRank = {}
        byEntry[entryId] = byRank
    end
    byRank[rank] = { ["build"] = buildNumber, ["lines"] = lines }
end

-- ADR 0379 D1/Q3: for every taken node (rank > 0, the only shape `ns.readTraitNodes`
-- ever emits) across the build's own trees, read its current-rank tooltip and, when
-- not maxed, its next rank too -- the two reads are independent, neither skipped when
-- the other fails. Only ever reached as part of an ACTUAL legacyBuild write: D4's
-- withhold rule in `captureBuild` runs first, so a withheld build issues zero reads.
local function captureTraitTooltips(trees)
    local buildNumber = clientBuildNumber()
    for _, tree in pairs(trees) do
        local nodes = tree["nodes"]
        for i = 1, #nodes do
            local node = nodes[i]
            local entryId, rank = node["entryId"], node["rank"]
            if entryId ~= nil and rank ~= nil then
                captureTraitEntryTooltip(entryId, rank, buildNumber)
                local maxRanks = node["maxRanks"]
                if type(maxRanks) == "number" and rank < maxRanks then
                    captureTraitEntryTooltip(entryId, rank + 1, buildNumber)
                end
            end
        end
    end
end

-- ADR 0380 D3 (Stage B): a boolean GetNodeInfo field, or nil when it came back secret (the
-- whole node's state row is dropped by the caller) -- never fabricated when merely absent.
local function readStateBool(v)
    if ns.isSecret(v) then return nil end
    return v and true or false
end

-- ADR 0380 D3 (Stage B): one node's GetNodeCost answer, stored VERBATIM as a list of
-- {id, amount} rows in order -- nil (key absent) on a nil/raising/secret answer or a
-- malformed row, `{}` (present, empty) on a genuinely free node. A secondary, independently
-- faultable read: never cascades to drop the node itself.
local function readLegacyNodeCost(configId, nodeId)
    if not (C_Traits and C_Traits.GetNodeCost) then return nil end
    local ok, cost = pcall(C_Traits.GetNodeCost, configId, nodeId)
    if not ok or type(cost) ~= "table" or ns.isSecret(cost) then return nil end
    local out = {}
    for _, row in ipairs(cost) do
        if type(row) == "table" and not ns.isSecret(row) then
            local id = ns.cleanNumber(row.id)
            local amount = ns.cleanNumber(row.amount)
            if id ~= nil and amount ~= nil then
                out[#out + 1] = { ["id"] = id, ["amount"] = amount }
            end
        end
    end
    return out
end

-- ADR 0380 D3 (Stage B): the eleven GetNodeInfo-derived state fields, read via
-- `ns.cleanNumber` for the numeric ones and `readStateBool` for the boolean ones -- mirrors
-- `LEGACY_ID_FIELDS`/`readIds`' own data-driven field list, the file's existing idiom for
-- "read N named fields, bail the whole thing on the first unreadable one."
local LEGACY_NODE_NUMBER_FIELDS = {
    "activeRank", "currentRank", "ranksPurchased", "ranksIncreased", "maxRanks",
}
local LEGACY_NODE_BOOL_FIELDS = {
    "canPurchaseRank", "isAvailable", "meetsEdgeRequirements", "isVisible",
    "isDisplayError", "isCascadeRepurchasable",
}

-- ADR 0380 D3 (Stage B): one node's eleven-field state row from an already-validated
-- (non-nil, non-secret table) GetNodeInfo answer, or nil the instant any one of the eleven
-- is missing, non-numeric/non-boolean or secret -- the whole node is OMITTED by the caller,
-- never a partial row.
local function readLegacyNodeState(info)
    local state = {}
    for i = 1, #LEGACY_NODE_NUMBER_FIELDS do
        local key = LEGACY_NODE_NUMBER_FIELDS[i]
        local v = ns.cleanNumber(info[key])
        if v == nil then return nil end
        state[key] = v
    end
    for i = 1, #LEGACY_NODE_BOOL_FIELDS do
        local key = LEGACY_NODE_BOOL_FIELDS[i]
        local v = readStateBool(info[key])
        if v == nil then return nil end
        state[key] = v
    end
    return state
end

-- ADR 0380 D3 (Stage B): every node's drawing-state input, keyed by nodeId, for EVERY node id
-- `C_Traits.GetTreeNodes(treeId)` answers (untaken included) -- a strict superset of the
-- sibling, taken-only `ns.readTraitNodes`. A single node whose GetNodeInfo answer is nil,
-- raises, or carries ANY secret field is OMITTED from the result (field-level/node-level
-- fault, never fatal to the tree or its siblings); `GetTreeNodes` answering a real (possibly
-- empty) array answers an empty, present table. Callers only reach this once the SAME tree's
-- `ns.readTraitNodes` has already proven it ready (D4's whole-build withhold gate runs
-- first), so a nil/raising `GetTreeNodes` here would be a mock inconsistency, not a real
-- client state -- handled defensively (empty table), never by crashing or withholding again.
local function readLegacyNodeStates(configId, treeId)
    if not (C_Traits and C_Traits.GetTreeNodes and C_Traits.GetNodeInfo) then return {} end
    local okIds, nodeIds = pcall(C_Traits.GetTreeNodes, treeId)
    if not okIds or type(nodeIds) ~= "table" then return {} end

    local out = {}
    for _, nodeId in ipairs(nodeIds) do
        local okInfo, info = pcall(C_Traits.GetNodeInfo, configId, nodeId)
        if okInfo and type(info) == "table" and not ns.isSecret(info) then
            local state = readLegacyNodeState(info)
            if state ~= nil then
                local cost = readLegacyNodeCost(configId, nodeId)
                if cost ~= nil then state["cost"] = cost end
                out[nodeId] = state
            end
        end
    end
    return out
end

-- ADR 0380 D3 (Stage B): one tree's `hideSingleRankNumbers` flag, or nil (the key left
-- absent) on a nil/raising `GetTreeInfo`, a table genuinely lacking the field, or a secret
-- answer -- scoped to the ONE tree it failed for, never fabricated as `false`.
local function readLegacyTreeInfo(configId, treeId)
    if not (C_Traits and C_Traits.GetTreeInfo) then return nil end
    local ok, info = pcall(C_Traits.GetTreeInfo, configId, treeId)
    if not ok or type(info) ~= "table" or ns.isSecret(info) then return nil end
    local hide = info.hideSingleRankNumbers
    if hide == nil or ns.isSecret(hide) then return nil end
    return hide and true or false
end

-- D4: the character's whole build -- one config, one pool, each tree's taken nodes -- written
-- wholesale, or withheld entirely (prior kept) on any nil/disagreeing config, staged
-- (uncommitted) changes, a malformed pool, or any tree answering "not ready" (nil nodes).
local function captureBuild()
    local ids = readIds()
    if not ids then return end
    local config = readBuildConfig(ids)
    if not config then return end
    if not (C_Traits and C_Traits.ConfigHasStagedChanges) then return end
    local okStaged, staged = pcall(C_Traits.ConfigHasStagedChanges, config)
    if not okStaged or staged then return end
    local quantity, maxQuantity, spent = readBuildPool(config, ids.professions)
    if quantity == nil then return end

    local treeOrder = { ids.professions, ids.adventure, ids.progression }
    local trees = {}
    for i = 1, #treeOrder do
        local treeId = treeOrder[i]
        local nodes = ns.readTraitNodes(config, treeId)
        if nodes == nil then return end   -- D4: a tree that isn't ready withholds the WHOLE build
        -- ADR 0380 D3 (Stage B): every node's drawing-state input, additive beside `nodes` --
        -- reached only once the SAME tree's `nodes` read has already proven it ready, so a
        -- withheld build (any earlier `return` above) issues zero of these new reads.
        local tree = { ["nodes"] = nodes, ["states"] = readLegacyNodeStates(config, treeId) }
        local hideSingleRankNumbers = readLegacyTreeInfo(config, treeId)
        if hideSingleRankNumbers ~= nil then
            tree["hideSingleRankNumbers"] = hideSingleRankNumbers
        end
        trees[treeId] = tree
    end

    local c = ns.entry()
    c["legacyBuild"] = {
        ["ts"] = time(),
        ["ids"] = { ["professions"] = ids.professions, ["adventure"] = ids.adventure,
                    ["progression"] = ids.progression, ["currency"] = ids.currency,
                    ["faction"] = ids.faction },
        ["config"] = config,
        ["pool"] = { ["quantity"] = quantity, ["maxQuantity"] = maxQuantity, ["spent"] = spent },
        ["trees"] = trees,
    }
    captureTraitTooltips(trees)
end

-- D5: one challenge row, or nil for an unreadable index (GetAchievementInfo answering nil
-- mid-walk is skipped, not fatal).
local function readChallenge(categoryId, index)
    local ok, id, name, _points0, completed, month, day, year, description, _flags, icon,
          _rewardText, _isGuild, wasEarnedByMe =
        pcall(GetAchievementInfo, categoryId, index)
    if not ok or id == nil then return nil end
    completed = completed and true or false
    local row = {
        ["id"] = id, ["name"] = name, ["completed"] = completed,
        ["description"] = description, ["icon"] = icon,
        ["wasEarnedByMe"] = wasEarnedByMe and true or false,
    }
    if completed then
        row["month"], row["day"], row["year"] = month, day, year
    end
    return row
end

-- D5: a challenge's criteria, `{}` (never an absent key) when there are none or the read
-- raises (criteria-read errors never abort the achievement's other fields).
local function readCriteria(id)
    local out = {}
    if not GetAchievementNumCriteria then return out end
    local okN, n = pcall(GetAchievementNumCriteria, id)
    if not okN then return out end
    n = tonumber(n) or 0
    for k = 1, n do
        local okC, text, _ctype, completed, quantity, required =
            pcall(GetAchievementCriteriaInfo, id, k)
        if okC and text ~= nil then
            out[#out + 1] = {
                ["text"] = text, ["completed"] = completed and true or false,
                ["quantity"] = quantity, ["required"] = required,
            }
        end
    end
    return out
end

-- D5: a challenge's Legacy points come ONLY from `GetTraitCurrencyForAchievement`, never the
-- achievement's own points or reward text; a per-achievement read failure OMITS the key
-- (never fabricated, never cascades to a sibling). A real zero is kept.
local function readChallengePoints(currencyId, achievementId)
    if not (C_Traits and C_Traits.GetTraitCurrencyForAchievement) then return nil, false end
    local ok, pts = pcall(C_Traits.GetTraitCurrencyForAchievement, currencyId, achievementId)
    if not ok or ns.cleanNumber(pts) == nil then return nil, false end
    return pts, true
end

-- D5: the whole Legacy Challenges set -- categories (ALL of them, including zero-challenge
-- and "Do Not Display" ones; the hide rule belongs to the query layer/dashboard) and every
-- challenge, keyed by achievement id (a duplicate id across categories keeps the row from the
-- LATER category, the natural result of overwriting in walk order). An empty/nil category
-- list is "not loaded yet" -- writes nothing, prior kept. D1: gated by `legacyArmed()` first --
-- the achievement API itself answers on every client (Era included), so without this check a
-- client with no Legacy System at all would still capture its OWN, unrelated achievements.
local function captureChallenges()
    if not legacyArmed() then return end
    if type(GetCategoryList) ~= "function" then return end
    local okList, catIds = pcall(GetCategoryList)
    if not okList or type(catIds) ~= "table" or #catIds == 0 then return end

    local ids = readIds()
    local currencyId = ids and ids.currency or nil

    local categories = {}
    local challenges = {}
    for i = 1, #catIds do
        local categoryId = catIds[i]
        local okInfo, name, parent = pcall(GetCategoryInfo, categoryId)
        categories[#categories + 1] = {
            ["id"] = categoryId,
            ["name"] = okInfo and name or nil,
            ["parent"] = okInfo and parent or nil,
        }

        local okN, n = pcall(GetCategoryNumAchievements, categoryId)
        n = (okN and tonumber(n)) or 0
        for index = 1, n do
            local row = readChallenge(categoryId, index)
            if row then
                row["category"] = categoryId
                row["index"] = index
                row["criteria"] = readCriteria(row["id"])
                local pts, havePts = readChallengePoints(currencyId, row["id"])
                if havePts then row["points"] = pts end
                local id = row["id"]
                row["id"] = nil
                challenges[id] = row
            end
        end
    end

    ns.entry()   -- guarantees CharacterTrackerDB exists
    CharacterTrackerDB["legacyChallenges"] = {
        ["ts"] = time(), ["categories"] = categories, ["challenges"] = challenges,
    }
end

-- RECEIVED_ACHIEVEMENT_LIST / ACHIEVEMENT_EARNED / CRITERIA_UPDATE share ONE shared one-shot
-- debounce (a timer already armed is not re-armed); the settled walk writes challenges, then
-- re-reads points (D5/D8: a changed account triple at walk time appends its own row).
local challengeWalkPending = false
local function armChallengeWalk()
    if not (C_Timer and C_Timer.After) then
        ns.guarded(captureChallenges)
        ns.guarded(capturePoints)
        return
    end
    if challengeWalkPending then return end
    challengeWalkPending = true
    C_Timer.After(LEGACY_CHALLENGE_DEBOUNCE_SEC, function()
        challengeWalkPending = false
        ns.guarded(captureChallenges)
        ns.guarded(capturePoints)
    end)
end

ns.on("PLAYER_LOGIN", function()
    ns.guarded(capturePoints)
    ns.guarded(captureBuild)
    -- The achievement API is readable synchronously at login (measured: the Legacy
    -- Challenges set does not depend on the Legacy window ever opening), so capture it
    -- immediately -- ALSO arming the shared debounce as a backstop for the achievement data
    -- that keeps streaming in after login (measured: RECEIVED_ACHIEVEMENT_LIST ~1.8s later).
    ns.guarded(captureChallenges)
    ns.guarded(armChallengeWalk)
end)

-- D4: the measured commit trigger -- synchronous, no debounce -- filtered on the Legacy
-- (professions-tree) config id, read FRESH at event time; TRAIT_CONFIG_UPDATED also fires for
-- the unrelated class-talent config in the same session, so a non-matching id touches nothing
-- (not even a points read).
ns.on("TRAIT_CONFIG_UPDATED", function(configId)
    local ids = readIds()
    if not ids then return end
    if not (C_Traits and C_Traits.GetConfigIDByTreeID) then return end
    local ok, professionsConfig = pcall(C_Traits.GetConfigIDByTreeID, ids.professions)
    if not ok or professionsConfig == nil or professionsConfig ~= configId then return end
    ns.guarded(capturePoints)
    ns.guarded(captureBuild)
end)

ns.on("RECEIVED_ACHIEVEMENT_LIST", armChallengeWalk)
ns.on("ACHIEVEMENT_EARNED", armChallengeWalk)
ns.on("CRITERIA_UPDATE", armChallengeWalk)

-- Q1 (operator ruling): `MAJOR_FACTION_RENOWN_LEVEL_CHANGED` is deliberately NOT subscribed --
-- a mid-session renown change sits uncaptured until the next trigger this file DOES subscribe
-- to (no listener registered here at all).
