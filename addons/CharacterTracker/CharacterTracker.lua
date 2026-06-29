-- CharacterTracker — a first-party WoW Classic Era addon (ADRs 0031/0036/0038).
--
-- One job: snapshot THIS character's persistent state into an account-wide
-- SavedVariables table (`CharacterTrackerDB`), refreshed just by playing. It
-- started life as SkillsTracker (skills only, ADR 0031) and was generalized into a
-- single character-state snapshotter (ADR 0036): one addon, one install, one
-- capture frame, one SavedVariables table with a sub-table per FACET. New facets
-- are a `["v"]` bump, not a new addon.
--
-- Sections (each carries its OWN capture `ts`, because each refreshes on its own
-- events and the bank/recipes are only readable opportunistically):
--   ["skills"]  — professions + ranks            (ADR 0031; PLAYER_LOGIN + SKILL_LINES_CHANGED)
--   ["bags"]    — carried bags 0–4: qty by itemID + per-(bag,slot) layout (ADRs 0036/0099; PLAYER_LOGIN + BAG_UPDATE_DELAYED)
--   ["bank"]    — bank -1 + 5–11: qty by itemID + per-(bag,slot) layout (ADRs 0036/0099; only while the bank frame is open)
--   ["recipes"] — learned recipes per profession  (ADR 0038; only while a profession window is open)
--   ["money"]   — liquid gold (copper) over time   (ADR 0046; login/logout + debounced change + heartbeat)
--   ["auctions"]— my own open auctions             (ADR 0048; only while the AH owner list is loaded)
--   ["gear"]    — what each character is wearing     (ADR 0049; PLAYER_LOGIN + PLAYER_EQUIPMENT_CHANGED)
--   ["mail"]    — uncollected inbox mail            (ADR 0065; only while a mailbox is open)
--   ["loot"]    — items gathered/created over time   (ADR 0070; CHAT_MSG_LOOT, append-only)
--   ["session"] — playtime/level/XP + resting location (ADRs 0080/0097; login/logout + heartbeat, append-only)
--   ["repairs"] — vendor repair-cost ledger           (ADR 0080; merchant GetRepairAllCost diff, append-only)
--   ["quests"]  — completed-quest set + dated turn-ins (ADR 0096; GetAllCompletedQuestIDs on login + QUEST_TURNED_IN)
--   ["reputation"] — faction standings (latest-wins)  (ADR 0100; PLAYER_LOGIN + UPDATE_FACTION)
--   ["trades"]  — completed face-to-face trades        (ADR 0107; TRADE_ACCEPT_UPDATE snapshot + ERR_TRADE_COMPLETE commit, append-only)
--   ["dungeons"]— completed instance runs               (ADR 0108; PLAYER_ENTERING_WORLD open/close edge; per-run combat-log kill census + group roster, append-only)
--   ["talents"] — talent allocation (played-role source) (ADR 0108; PLAYER_LOGIN + CHARACTER_POINTS_CHANGED + PLAYER_TALENT_UPDATE, latest-wins)
--   ["levelups"]— level-up ding ledger                  (ADR 0112; PLAYER_LEVEL_UP; ts/lvl/played/location/stat-deltas/talentPts, append-only)
--   ["spellLearns"]— spell/ability learn ledger          (ADR 0113; LEARNED_SPELL_IN_TAB; ts/spellId/name/rank/source, append-only)
--   ["trainerSpend"]— trainer-session spend ledger       (ADR 0113; TRAINER_SHOW/TRAINER_CLOSED bracket + BuyTrainerService hook; ts/copper/service, append-only)
--   ["xp_gains"]  — XP-grant event ledger                (ADR 0117; CHAT_MSG_COMBAT_XP_GAIN; ts/amount/restedBonus/source/mob, append-only)
--   ["deaths"]    — death-event ledger                   (ADR 0114; PLAYER_DEAD open + PLAYER_ALIVE/PLAYER_UNGHOST close + PLAYER_LOGOUT flush; always-on self-damage ring; ts/level/zone/subzone/x/y/mapid/killerGuid/killerName/spellId/spellName/rezTs, append-only)
--
-- ["money"], ["loot"], ["session"], ["repairs"], ["trades"], ["dungeons"], ["levelups"],
-- ["spellLearns"], ["trainerSpend"], ["xp_gains"], and ["deaths"] are the
-- append-only sections: an ARRAY of samples/events, not a latest-wins overwrite like the others. ["money"] ({ ts=, copper= }) is the facet
-- where a time series is the point (net-worth-over-time; a coarse cross-check on
-- Journalator realized P&L, ADR 0033). ["loot"] ({ ts=, id=, qty=, src= }, src ∈
-- "loot"/"create") is an item-INFLOW ledger (ADR 0070): "loot" rows answer gathered-
-- vs-purchased (an item picked up but never bought was gathered); "create" rows are
-- craft production, from which material consumption is derived host-side. Both are
-- bounded ring buffers (oldest dropped past a cap), since the Python ingest is
-- read-only on this file and can't prune it.
--
-- The Python side parses this one file into the SQLite system of record (ADR 0003)
-- via decoupled ingests that own disjoint sub-tables and disjoint output tables:
-- app/ingest_skills.py (["skills"] -> character/character_skill),
-- app/ingest_inventory.py (["bags"]/["bank"] -> character_inventory),
-- app/ingest_recipes.py (["recipes"] -> character_recipe),
-- app/ingest_money.py (["money"] -> character_money),
-- app/ingest_auctions.py (["auctions"] -> character_auction),
-- app/ingest_gear.py (["gear"] -> character_gear),
-- app/ingest_mail_inbox.py (["mail"] -> character_mail),
-- app/ingest_loot.py (["loot"] -> character_loot),
-- app/ingest_session.py (["session"] -> character_session),
-- app/ingest_repairs.py (["repairs"] -> character_repair),
-- app/ingest_quests.py (["quests"] -> character_quest),
-- app/ingest_reputation.py (["reputation"] -> character_reputation),
-- app/ingest_trades.py (["trades"] -> character_trade/character_trade_item),
-- app/ingest_dungeon.py (["dungeons"] -> character_dungeon/_member/_kill),
-- app/ingest_talents.py (["talents"] -> character_talent/_rank),
-- app/ingest_levelup.py (["levelups"] -> character_levelup),
-- app/ingest_training.py (["spellLearns"]/["trainerSpend"] -> character_spell_learn/character_training_spend),
-- app/ingest_xp.py (["xp_gains"] -> character_xp),
-- app/ingest_death.py (["deaths"] -> character_death). We own this
-- schema, so it is shaped for a clean line-oriented parse (mirrors how we parse AHDB).
--
-- Scope (ADRs 0031/0036/0038): CAPTURE only. Nothing here consumes the data; the
-- strategy engine (ADR 0026) does that as a read-time overlay via separate ADRs
-- (0034/0040 and the deferred inventory-consumption ADR) — current-state data must
-- never enter the backtest/log path (ADR 0026 Invariant #1).

local SCHEMA_VERSION = 24

-- money history tuning (ADR 0046)
local MONEY_BUFFER_CAP = 1000      -- ring-buffer rows kept per character (~16 KB; ingest before eviction)
local MONEY_DEBOUNCE_SEC = 5       -- settle window after a PLAYER_MONEY burst before appending
local MONEY_HEARTBEAT_SEC = 900    -- ~15-min liveness tick: append even when unchanged

-- loot ledger tuning (ADR 0070)
local LOOT_BUFFER_CAP = 2000       -- ring-buffer rows kept per character (~24 KB; ingest before eviction)
local GATHER_WINDOW_SEC = 2        -- loot within this long after a gather cast is that gather's (ADR 0070 amendment)

-- session telemetry / repairs tuning (ADR 0080)
local SESSION_BUFFER_CAP = 1000    -- ring-buffer session samples per character
local SESSION_HEARTBEAT_SEC = 900  -- ~15-min liveness tick: append the carry-forward playtime
local REPAIR_BUFFER_CAP = 500      -- ring-buffer repair-cost rows per character

-- quest completion (ADR 0096)
local QUEST_BUFFER_CAP = 2000      -- ring-buffer live turn-in rows per character

-- trade-window ledger (ADR 0107)
local TRADE_BUFFER_CAP = 500       -- ring-buffer completed-trade rows per character
local MAX_TRADE_SLOTS = 6          -- slots 1–6 actually transfer; slot 7 is the "will not be traded" slot

-- dungeon-run capture (ADR 0108)
local DUNGEON_BUFFER_CAP = 200     -- ring-buffer completed run rows per character (each carries members + kills)
local RUN_KILL_CAP = 300           -- distinct creature npcIDs recorded per run (dedup, then capped)

-- level-up ding ledger (ADR 0112)
local LEVELUP_BUFFER_CAP = 60      -- levels 2–60 ding once each; cap holds them all and never wraps in practice

-- spell-learn + trainer-spend ledger (ADR 0113)
local SPELL_LEARN_CAP = 500        -- ring-buffer spell-learn entries per character (learns are infrequent)
local TRAINER_SPEND_CAP = 200      -- ring-buffer trainer-session spend rows per character

-- XP-gain ledger (ADR 0117)
local XP_GAIN_CAP = 3000           -- ring-buffer XP-grant rows per character (kill XP is the highest-frequency capture)

-- death-event capture (ADR 0114)
local DEATH_RING_SLOTS = 5         -- in-memory self-damage ring (never written to SavedVariables)
local DEATH_BUFFER_CAP = 200       -- ring-buffer death rows per character (FIFO, matches dungeon cap)

-- "only overwrite what's currently readable": a section is rewritten only when its
-- source is live. So a normal login (bank closed, no profession window) refreshes
-- skills + bags and leaves the last-known bank/recipes snapshots intact.

-- ── skills (ADR 0031) ───────────────────────────────────────────────────────
-- We capture only trade skills, not weapon/armor/language skills. WoW groups the
-- skill list under localized headers; on this single enUS account these are the
-- two that hold professions. Header-based selection means we never enumerate
-- individual profession names — a newly trained profession is captured for free.
local PROFESSION_HEADERS = {
    ["Professions"] = true,       -- primary: Mining, Tailoring, Enchanting, ...
    ["Secondary Skills"] = true,  -- Cooking, First Aid, Fishing
}

-- Walk the skill lines and return a { [profession] = { rank=, max= } } table for
-- the current character. Headers are expanded bottom-up first so every skill is
-- visible; iterating from the end avoids the index shift ExpandSkillHeader causes.
local function snapshotSkills()
    for i = GetNumSkillLines(), 1, -1 do
        local _, isHeader, isExpanded = GetSkillLineInfo(i)
        if isHeader and not isExpanded then
            ExpandSkillHeader(i)
        end
    end

    local skills = {}
    local currentHeader = nil
    for i = 1, GetNumSkillLines() do
        local name, isHeader, _, rank, _, _, maxRank = GetSkillLineInfo(i)
        if isHeader then
            currentHeader = name
        elseif name and PROFESSION_HEADERS[currentHeader] then
            skills[name] = { ["rank"] = rank or 0, ["max"] = maxRank or 0 }
        end
    end
    return skills
end

-- ── inventory: bags + bank (ADRs 0036/0099) ─────────────────────────────────
-- One walk over a set of containers returns BOTH outputs (ADR 0099): the summed
-- quantity-by-itemID map (the ADR 0036 aggregate, unchanged use) AND the per-(bag,
-- slot) LAYOUT, derived from the same pass so the two can never disagree. Bag ids
-- 0–4 are always readable; bank ids -1 and 5–11 only while the bank frame is open
-- (a closed bank returns 0 slots, which is why bank capture is gated on it).
--
-- layout = { [bag] = { ["size"] = N, ["bagid"] =, ["baglink"] =,        -- bagid/baglink:
--                      ["slots"] = { [slot] = { ["id"]=, ["n"]=, ["link"]= } } } }
-- the container ITEM itself (a Bottomless Bag, …), nil for the backpack 0 / base bank
-- -1, which aren't items. OCCUPIED slots only; an empty-but-sized bag still records its
-- size so the paperdoll draws the right grid. The full item ["link"] keeps random-suffix
-- /enchant fidelity (ADR 0021), exactly like gear — that's what the slot hover resolves.
local BAG_CONTAINERS  = { 0, 1, 2, 3, 4 }
local BANK_CONTAINERS = { -1, 5, 6, 7, 8, 9, 10, 11 }

local function snapshotContainers(containers)
    local items = {}
    local layout = {}
    for _, bag in ipairs(containers) do
        local size = C_Container.GetContainerNumSlots(bag)
        if size and size > 0 then
            local slots = {}
            for slot = 1, size do
                local info = C_Container.GetContainerItemInfo(bag, slot)
                if info and info.itemID then
                    local id = info.itemID
                    local n = info.stackCount or 1
                    items[id] = (items[id] or 0) + n
                    slots[slot] = { ["id"] = id, ["n"] = n, ["link"] = info.hyperlink }
                end
            end
            local box = { ["size"] = size, ["slots"] = slots }
            -- The bag's own item (its icon/name for the bag header). Skip the backpack
            -- (0) and base bank (-1) — not items — and read the equipped bag's link via
            -- its inventory slot. Best-effort: a nil read just leaves bagid/baglink unset.
            if bag > 0 and C_Container.ContainerIDToInventoryID then
                local invSlot = C_Container.ContainerIDToInventoryID(bag)
                local link = invSlot and GetInventoryItemLink("player", invSlot)
                local bid = link and tonumber(link:match("|Hitem:(%d+)"))
                if bid then box["bagid"] = bid; box["baglink"] = link end
            end
            layout[bag] = box
        end
    end
    return items, layout
end

-- ── recipes (ADR 0038) ──────────────────────────────────────────────────────
-- Capture the learned recipes of the CURRENTLY OPEN profession only. Classic-Era
-- API wrinkle (ADR 0038): interface 11508 exposes the unified C_TradeSkillUI for
-- trade-skill professions; Enchanting (and a few others) historically drive the
-- separate legacy Craft frame. We try the unified API first and fall back to the
-- legacy TradeSkill / Craft globals, so each profession is captured by whichever
-- API its window actually uses. Returns (professionName, knownList) or nil.
--
-- Verified in-game on Classic Era 11508 (2026-06-12): the legacy TradeSkill frame
-- drives professions (C_TradeSkillUI.GetAllRecipeIDs is absent), and it reliably
-- exposes each recipe's PRODUCT item link + name but NOT a recipe/spell link
-- (GetTradeSkillRecipeLink returns nil). So `spell` stays 0 on this client and the
-- ingest keys recipes by product item id + name instead (ADR 0038 amendment,
-- 2026-06-12). We still populate `spell` best-effort for any client that exposes
-- it (e.g. C_TradeSkillUI, where the recipe id IS the spell id). Enchanting's Craft
-- frame is unverified — its recipe-link availability may differ.

-- itemID from an item hyperlink (|Hitem:12345:...|h[..]|h); nil if not an item link.
local function itemIdFromLink(link)
    if not link then return nil end
    local id = link:match("|Hitem:(%d+)")
    return id and tonumber(id) or nil
end

-- spell/recipe id from a recipe hyperlink. Classic recipe links vary by tag
-- (|Henchant:7411|h, |Hspell:7411|h, |Htrade:…), so pull the id after ANY
-- |H<tag>: rather than hard-coding one tag. (Only ever called on recipe links,
-- never item links, so matching the first |H id is safe.)
local function spellIdFromLink(link)
    if not link then return nil end
    local id = link:match("|H%a+:(%d+)")
    return id and tonumber(id) or nil
end

-- Unified C_TradeSkillUI path (Classic Era 11508). recipeID == spell id.
local function snapshotTradeSkillUI()
    if not (C_TradeSkillUI and C_TradeSkillUI.GetAllRecipeIDs) then return nil end
    local _, profName = C_TradeSkillUI.GetTradeSkillLine()
    if not profName then return nil end
    local known = {}
    for _, recipeID in ipairs(C_TradeSkillUI.GetAllRecipeIDs() or {}) do
        local info = C_TradeSkillUI.GetRecipeInfo(recipeID)
        if info and info.learned then
            local productId = 0
            if C_TradeSkillUI.GetRecipeItemLink then
                productId = itemIdFromLink(C_TradeSkillUI.GetRecipeItemLink(recipeID)) or 0
            end
            known[#known + 1] = {
                ["spell"] = recipeID,
                ["item"]  = productId,
                ["name"]  = info.name or "",
            }
        end
    end
    return profName, known
end

-- Legacy TradeSkill frame (GetNumTradeSkills / GetTradeSkillInfo / *Link).
local function snapshotLegacyTradeSkill()
    if not (GetNumTradeSkills and GetTradeSkillInfo) then return nil end
    local profName = GetTradeSkillLine and GetTradeSkillLine() or nil
    -- GetTradeSkillLine() transiently returns the literal "UNKNOWN" while the frame
    -- is still loading; treat that as not-ready (a *_UPDATE event re-fires with the
    -- real name) so recipes are never filed under a bogus "UNKNOWN" profession.
    if not profName or profName == "UNKNOWN" then return nil end
    local n = GetNumTradeSkills()
    if not n or n == 0 then return nil end
    local known = {}
    for i = 1, n do
        local name, skillType = GetTradeSkillInfo(i)
        if name and skillType ~= "header" then
            known[#known + 1] = {
                ["spell"] = spellIdFromLink(GetTradeSkillRecipeLink and GetTradeSkillRecipeLink(i)) or 0,
                ["item"]  = itemIdFromLink(GetTradeSkillItemLink and GetTradeSkillItemLink(i)) or 0,
                ["name"]  = name,
            }
        end
    end
    return profName, known
end

-- Legacy Craft frame (Enchanting et al.: GetNumCrafts / GetCraftInfo / GetCraftItemLink).
local function snapshotLegacyCraft()
    if not (GetNumCrafts and GetCraftInfo) then return nil end
    local profName = GetCraftDisplaySkillLine and GetCraftDisplaySkillLine() or nil
    local n = GetNumCrafts()
    if not n or n == 0 then return nil end
    local known = {}
    for i = 1, n do
        local name, _, craftType = GetCraftInfo(i)
        if name and craftType ~= "header" then
            known[#known + 1] = {
                ["spell"] = spellIdFromLink(GetCraftRecipeLink and GetCraftRecipeLink(i)) or 0,
                ["item"]  = itemIdFromLink(GetCraftItemLink and GetCraftItemLink(i)) or 0,
                ["name"]  = name,
            }
        end
    end
    return profName, known
end

-- Capture whichever profession window is open via whichever API drives it.
-- NOTE: must NOT use `a() or b()` here — Lua truncates the left operand of `or`
-- to a single value, which would discard each snapshot's second return (the
-- `known` list). Branch explicitly so both return values survive.
local function snapshotOpenProfession()
    local prof, known = snapshotTradeSkillUI()
    if prof then return prof, known end
    prof, known = snapshotLegacyTradeSkill()
    if prof then return prof, known end
    return snapshotLegacyCraft()
end

-- ── own auctions (ADR 0048) ──────────────────────────────────────────────────
-- Snapshot MY currently-posted auctions from the "owner" list. Classic Era 11508
-- uses the legacy auction API (no C_AuctionHouse): GetNumAuctionItems("owner") +
-- GetAuctionItemInfo/GetAuctionItemLink/GetAuctionItemTimeLeft. The owner list is
-- only populated while the AH is open and the client has loaded it (it fires
-- AUCTION_OWNED_LIST_UPDATE then), so capture is gated on the AH being open — like
-- the bank, a non-AH context must not clobber the last snapshot. An empty list while
-- the AH IS open is a real "0 auctions posted" and correctly clears the section.
-- Per-auction rows (one entry per posted auction, NOT summed by item) so undercut
-- exposure and an honest net-worth value are both derivable downstream.
local function snapshotOwnerAuctions()
    if not GetNumAuctionItems then return nil end
    local n = GetNumAuctionItems("owner")
    if not n then return nil end
    local list = {}
    for i = 1, n do
        -- Classic returns (name, texture, count, quality, canUse, level, levelColHeader,
        -- minBid, minIncrement, buyoutPrice, bidAmount, highBidder, bidderFullName,
        -- owner, ownerFullName, saleStatus, itemId, hasAllInfo).
        local name, _, count, _, _, _, _, minBid, _, buyout, bidAmount = GetAuctionItemInfo("owner", i)
        local link = GetAuctionItemLink and GetAuctionItemLink("owner", i)
        local itemId = itemIdFromLink(link)
        local timeLeft = GetAuctionItemTimeLeft and GetAuctionItemTimeLeft("owner", i) or 0
        if itemId then
            list[#list + 1] = {
                ["item"]     = itemId,
                ["link"]     = link,
                ["name"]     = name or "",
                ["count"]    = count or 1,
                ["buyout"]   = buyout or 0,
                ["bid"]      = (bidAmount and bidAmount > 0) and bidAmount or (minBid or 0),
                ["timeleft"] = timeLeft,
            }
        end
    end
    return list
end

-- ── equipped gear (ADR 0049) ─────────────────────────────────────────────────
-- Snapshot what THIS character is wearing: GetInventoryItemLink("player", slot) over
-- the equipment slots 1–19 (INVSLOT_HEAD … INVSLOT_TABARD). Always readable (no
-- window needed), so gear is a "fresh" facet captured on login + equip change. Store
-- the full link (not just the id) so the random suffix / enchant survives (ADR 0021);
-- the id is parsed back out for the catalog join. Only equipped slots get an entry.
local FIRST_EQUIP_SLOT = 1
local LAST_EQUIP_SLOT = 19

local function snapshotGear()
    local items = {}
    for slot = FIRST_EQUIP_SLOT, LAST_EQUIP_SLOT do
        local link = GetInventoryItemLink("player", slot)
        local id = itemIdFromLink(link)
        if id then
            items[slot] = { ["item"] = id, ["link"] = link }
        end
    end
    return items
end

-- ── inbox mail (ADR 0065) ─────────────────────────────────────────────────────
-- Snapshot the UNCOLLECTED mail in this character's mailbox: GetInboxHeaderInfo per
-- mail (sender/subject/money/COD/daysLeft/itemCount) + each attachment's link & count
-- via GetInboxItem/GetInboxItemLink. Readable only while a mailbox is open (the server
-- withholds in-transit mail, and the inbox API is dark otherwise), so capture is gated
-- on the mail frame being open — bank/auction-style; an open-but-empty inbox is a real
-- "nothing to collect" and clears the section. The full item link is kept (random
-- suffix / enchant fidelity, ADR 0021); the id is parsed back out for the catalog join.
-- daysLeft is the EXPIRY countdown, NEVER arrival (arrival is sender-side, ADR 0065).
local function snapshotInbox()
    if not (GetInboxNumItems and GetInboxHeaderInfo) then return nil end
    local num = GetInboxNumItems()
    if not num then return nil end
    local maxAttach = ATTACHMENTS_MAX_RECEIVE or 16
    local mails = {}
    for i = 1, num do
        local _, _, sender, subject, money, cod, daysLeft, itemCount = GetInboxHeaderInfo(i)
        local items = {}
        if itemCount and itemCount > 0 then
            for a = 1, maxAttach do
                local link = GetInboxItemLink and GetInboxItemLink(i, a)
                if link then
                    -- Classic: GetInboxItem -> name, itemID, texture, count, quality, canUse.
                    local name, itemID, _, count = GetInboxItem(i, a)
                    items[#items + 1] = {
                        ["item"]  = itemID or itemIdFromLink(link) or 0,
                        ["name"]  = name or "",
                        ["link"]  = link,
                        ["count"] = count or 1,
                    }
                end
            end
        end
        mails[#mails + 1] = {
            ["sender"]    = sender or "",
            ["subject"]   = subject or "",
            ["money"]     = money or 0,
            ["cod"]       = cod or 0,
            ["itemCount"] = itemCount or 0,
            ["daysLeft"]  = daysLeft,
            ["items"]     = items,
        }
    end
    return mails
end

-- ── reputation (ADR 0100) ────────────────────────────────────────────────────
-- Snapshot THIS character's faction standings: standing (1..8 Hated..Exalted), the
-- progress bar within the current standing (min/max/value), and the in-game GROUP
-- HEADER each faction sits under. Latest-wins like gear/skills (always readable — no
-- window). The faction NAME comes straight from the API, so (unlike quests, ADR 0096)
-- there is no id->name catalog. As with the skills list, collapsed HEADERS hide their
-- child factions from the index walk, so we expand all headers first (mirrors
-- snapshotSkills's ExpandSkillHeader — a benign UI side-effect) and track the running
-- header as each faction's group. The legacy GetFactionInfo(index) is the Classic-Era-
-- native API; C_Reputation.GetFactionDataByIndex(index) is a forward-compat fallback for
-- a future modern-core build. The whole walk is pcall-guarded at the call site, so an API
-- a given patch lacks degrades to "no rep captured" rather than erroring (ADR 0096 drift
-- lesson). NEEDS in-game verification (recipe/quest-style), recorded in ADR 0100.

-- Pull one faction-list row by index from whichever reputation API this client exposes
-- (legacy first). Returns name, factionID, standingID, barMin, barMax, barValue, isHeader;
-- nil when the index is unreadable.
local function reputationRow(i)
    if GetFactionInfo then
        local name, _, standingID, barMin, barMax, barValue, _, _, isHeader,
              _, _, _, _, factionID = GetFactionInfo(i)
        if name ~= nil then
            return name, factionID, standingID, barMin, barMax, barValue, isHeader
        end
    end
    if C_Reputation and C_Reputation.GetFactionDataByIndex then
        local d = C_Reputation.GetFactionDataByIndex(i)
        if d then
            return d.name, d.factionID, d.reaction, d.currentReactionThreshold,
                   d.nextReactionThreshold, d.currentStanding, d.isHeader
        end
    end
    return nil
end

local function snapshotReputation()
    -- Expand all headers so every faction is visible (whichever API the client has).
    if C_Reputation and C_Reputation.ExpandAllFactionHeaders then
        C_Reputation.ExpandAllFactionHeaders()
    elseif ExpandAllFactionHeaders then
        ExpandAllFactionHeaders()
    end

    local num = (GetNumFactions and GetNumFactions())
        or (C_Reputation and C_Reputation.GetNumFactions and C_Reputation.GetNumFactions())
        or 0
    local factions = {}
    local currentHeader = nil
    local seq = 0
    for i = 1, num do
        local name, factionID, standing, barMin, barMax, barValue, isHeader = reputationRow(i)
        if isHeader then currentHeader = name end
        -- A real faction row has a non-zero factionID and a standing; a pure
        -- organizational header (no factionID/standing) only sets the running group.
        -- A header that ALSO has rep (rare in Era) is recorded too, grouped under itself.
        if factionID and factionID ~= 0 and standing then
            seq = seq + 1
            factions[#factions + 1] = {
                ["id"]       = factionID,
                ["name"]     = name or "",
                ["group"]    = currentHeader,
                ["standing"] = standing,
                ["min"]      = barMin or 0,
                ["max"]      = barMax or 0,
                ["cur"]      = barValue or 0,
                ["seq"]      = seq,
            }
        end
    end
    return factions
end

-- ── SavedVariables write ─────────────────────────────────────────────────────
-- Keyed by "Realm.Name" so one account-wide file holds every alt; the latest
-- snapshot for a character overwrites its own entry (ingest is idempotent and
-- latest-wins per section). The event dispatch decides WHICH sections refresh, so
-- a section is only overwritten when its source is currently readable.
local function entry()
    if not CharacterTrackerDB then
        CharacterTrackerDB = { ["v"] = SCHEMA_VERSION, ["chars"] = {} }
    end
    CharacterTrackerDB["v"] = SCHEMA_VERSION
    CharacterTrackerDB["chars"] = CharacterTrackerDB["chars"] or {}

    local realm = GetRealmName()
    local name = UnitName("player")
    local key = realm .. "." .. name

    local c = CharacterTrackerDB["chars"][key] or {}
    c["realm"] = realm
    c["name"] = name
    c["faction"] = UnitFactionGroup("player") or "Neutral"
    c["level"] = UnitLevel("player")
    -- Class token, e.g. "PALADIN" (locale-independent, for color/crest; ADR 0054).
    -- UnitClass returns (localizedName, englishToken, classID); keep the token.
    c["class"] = select(2, UnitClass("player"))
    c["ts"] = time()
    CharacterTrackerDB["chars"][key] = c
    return c
end

local function captureSkills()
    entry()["skills"] = snapshotSkills()
end

local function captureBags()
    local items, containers = snapshotContainers(BAG_CONTAINERS)
    entry()["bags"] = { ["ts"] = time(), ["items"] = items, ["containers"] = containers }
end

-- Only write the bank section when the bank frame is open (otherwise the prior,
-- possibly-stale snapshot is left intact, as ADR 0036 requires).
local bankOpen = false
local function captureBank()
    if not bankOpen then return end
    local items, containers = snapshotContainers(BANK_CONTAINERS)
    entry()["bank"] = { ["ts"] = time(), ["items"] = items, ["containers"] = containers }
end

-- Replace only the open profession's sub-entry; other professions' last-known
-- lists are left untouched until their own windows are opened (ADR 0038).
local function captureRecipes()
    local profName, known = snapshotOpenProfession()
    -- Skip an empty/not-ready capture: TRADE_SKILL_SHOW can fire before the recipe
    -- list is populated, and every openable profession knows at least its starter
    -- recipes — so an empty list means "not ready", not "knows nothing". The
    -- matching *_LIST_UPDATE/*_UPDATE event re-fires once the data is loaded.
    if not profName or not known or #known == 0 then return end
    local c = entry()
    c["recipes"] = c["recipes"] or {}
    c["recipes"][profName] = { ["ts"] = time(), ["known"] = known }
end

-- Only write the auctions section while the AH is open (otherwise the prior,
-- possibly-stale snapshot is left intact, as ADR 0048 requires — bank-style). An
-- empty owner list while the AH IS open is a genuine "nothing posted" and clears it.
local ahOpen = false
local function captureAuctions()
    if not ahOpen then return end
    local list = snapshotOwnerAuctions()
    if not list then return end  -- owner list not readable yet
    entry()["auctions"] = { ["ts"] = time(), ["list"] = list }
end

-- Gear is always readable, so (unlike bank/auctions) capture is unconditional.
local function captureGear()
    entry()["gear"] = { ["ts"] = time(), ["items"] = snapshotGear() }
end

-- Reputation is always readable; latest-wins overwrite like gear (ADR 0100). The walk
-- is pcall-guarded so any reputation-API drift skips the capture rather than erroring,
-- and an empty result (API not ready) never clobbers a known snapshot — every character
-- has at least its race/city factions, so zero factions means "not readable", not "none".
local function captureReputation()
    local ok, factions = pcall(snapshotReputation)
    if not ok or type(factions) ~= "table" or #factions == 0 then return end
    entry()["reputation"] = { ["ts"] = time(), ["factions"] = factions }
end

-- Equipped-item links are usually UNCACHED at PLAYER_LOGIN: the client has the item
-- id but not the full item record yet, so GetInventoryItemLink returns a link with an
-- empty "[]" name (and no random-suffix/enchant detail). The full record streams in a
-- moment later (GET_ITEM_INFO_RECEIVED), so re-capture on a short delay AND when item
-- info arrives, by which point links come through complete. captureGear wholesale-
-- overwrites, so the latest (fullest) capture wins (ADR 0049/0054 link-fidelity fix).
local function scheduleGearRecapture()
    if not (C_Timer and C_Timer.After) then return end
    C_Timer.After(2, captureGear)
    C_Timer.After(6, captureGear)
end

-- True while any equipped slot's link still has an empty "[]" name (record not cached
-- yet). Lets the item-info handler re-capture only WHILE gear is incomplete and stop
-- once every link has resolved — so it doesn't re-capture all session (item info
-- arrives constantly during play).
local function gearIncomplete()
    for slot = FIRST_EQUIP_SLOT, LAST_EQUIP_SLOT do
        local link = GetInventoryItemLink("player", slot)
        if link and link:match("|h%[%]|h") then return true end
    end
    return false
end

-- Debounced re-capture when an item record arrives (GET_ITEM_INFO_RECEIVED), but only
-- while gear is still incomplete — guarantees full links even on a cold cache that the
-- fixed login timers miss, then goes quiet.
local gearInfoPending = false
local function captureGearOnItemInfo()
    if not gearIncomplete() then return end
    if not (C_Timer and C_Timer.After) then captureGear(); return end
    if gearInfoPending then return end
    gearInfoPending = true
    C_Timer.After(1, function() gearInfoPending = false; captureGear() end)
end

-- Only write the mail section while a mailbox is open (otherwise the prior, possibly
-- stale snapshot is left intact, bank/auction-style). An empty inbox while the mailbox
-- IS open is a genuine "nothing to collect" and clears the section.
local mailOpen = false
-- The current open dungeon/raid run, if any (ADR 0108). Forward-declared here, above
-- captureLoot, because the loot handler stamps the run's instanceID onto each pickup
-- (dungeon-attributed loot). The run state machine that owns it is defined far below.
local openRun = nil
-- Set while a merchant frame is open (MERCHANT_SHOW/CLOSED). Hoisted here (above
-- captureLoot) because a VENDOR PURCHASE fires CHAT_MSG_LOOT "You receive item: …x10",
-- byte-identical to a gathered pickup — without this flag the buy is double-counted as
-- gathered loot (it's already a vendor_buy in Journalator, ADR 0033). The repair logic
-- below reuses the same flag.
local merchantOpen = false
local function captureMail()
    if not mailOpen then return end
    local mails = snapshotInbox()
    if not mails then return end  -- inbox API not readable yet
    entry()["mail"] = { ["ts"] = time(), ["list"] = mails }
end

-- ── money (ADR 0046) ─────────────────────────────────────────────────────────
-- Append-only history, not overwrite. GetMoney() is always readable, so money is a
-- "fresh" facet — but we don't append on every PLAYER_MONEY (it fires per copper).
-- Three capture paths feed one bounded ring buffer:
--   * login/logout anchors + the heartbeat append unconditionally (liveness),
--   * the debounced PLAYER_MONEY path appends only when the value actually changed.
local function appendMoney(force)
    local c = entry()
    local log = c["money"]
    if type(log) ~= "table" then log = {}; c["money"] = log end
    local copper = GetMoney()
    local last = log[#log]
    -- Guard the unreliable-zero read: GetMoney() returns 0 during the logout/`/reload`
    -- teardown (the PLAYER_LOGOUT anchor), which would otherwise append a spurious 0 that
    -- masquerades as the current balance (query_layer derives "current gold" as the latest
    -- sample, so an inactive character would read as broke). A real drain to *exactly* 0
    -- copper is implausible, and the next login/heartbeat re-reads the true value anyway —
    -- so skip a 0 read whenever we already have a non-zero balance on record.
    if copper == 0 and last and (last["copper"] or 0) > 0 then return end
    -- Change-gate the noisy path; anchors/heartbeat pass force=true to record liveness
    -- even when the balance is unchanged. Coalesce to <=1 row per second (PK granularity).
    if last and not force and last["copper"] == copper then return end
    if last and last["ts"] == time() then last["copper"] = copper; return end
    log[#log + 1] = { ["ts"] = time(), ["copper"] = copper }
    -- Ring buffer: drop oldest beyond the cap (ingest mirrors what's present).
    while #log > MONEY_BUFFER_CAP do table.remove(log, 1) end
end

-- Debounce a PLAYER_MONEY burst: (re)arm a one-shot timer; append the settled balance
-- when it quiets. Falls back to an immediate change-gated append without C_Timer.
local moneyPending = false
local function captureMoneyDebounced()
    if not (C_Timer and C_Timer.After) then appendMoney(false); return end
    if moneyPending then return end
    moneyPending = true
    C_Timer.After(MONEY_DEBOUNCE_SEC, function() moneyPending = false; appendMoney(false) end)
end

-- ── loot ledger (ADR 0070) ────────────────────────────────────────────────────
-- Append-only item-INFLOW history from CHAT_MSG_LOOT. The same event carries both
-- "You receive loot/item: …" (gathered/looted -> src="loot") and "You create: …"
-- (crafted -> src="create"); we file each self pickup as one entry { ts, id, qty, src, m }.
-- "loot" rows feed gathered-vs-purchased (an item we picked up but never bought on the
-- AH was gathered); "create" rows feed host-side BOM consumption derivation. `m` is the
-- METHOD (ADR 0070 amendment): how the item came in — a gathering profession
-- (skinning/herbalism/mining/fishing), a generic "loot" (kill/chest/quest), or "craft".
-- Never an engine input (ADR 0026/0034) — pure capture.
--
-- Self-only: CHAT_MSG_LOOT also fires for OTHER players' loot in a group ("X receives
-- loot: …"), which must NOT be captured. We detect a SELF pickup by the message's
-- leading prefix, built from the *_SELF global strings (locale-correct) so a non-self
-- or non-item message (currency, a groupmate's drop) is ignored.
local SELF_LOOT_PREFIXES = {}   -- ordered { prefix=, src= }
local function addLootPrefix(fmt, src, fallback)
    local p = fmt and fmt:match("^(.-)%%")          -- text before the first %s/%d
    if not p or p == "" then p = fallback end
    if p then SELF_LOOT_PREFIXES[#SELF_LOOT_PREFIXES + 1] = { ["prefix"] = p, ["src"] = src } end
end
addLootPrefix(LOOT_ITEM_CREATED_SELF, "create", "You create: ")
addLootPrefix(LOOT_ITEM_SELF,        "loot",   "You receive loot: ")
addLootPrefix(LOOT_ITEM_PUSHED_SELF, "loot",   "You receive item: ")

local function lootSrc(msg)
    for _, e in ipairs(SELF_LOOT_PREFIXES) do
        if msg:find(e.prefix, 1, true) then return e.src end
    end
    return nil
end

-- Gather-method tagging (ADR 0070 amendment): skinning/herbing/mining/fishing loot
-- arrives via CHAT_MSG_LOOT as the SAME "You receive loot:" line as a mob drop, so the
-- only way to tell them apart is CONTEXT — a gathering spell that just succeeded. We
-- track the last gather cast by spell NAME (constant across ranks; enUS like the rest of
-- the addon) and, when loot lands within GATHER_WINDOW_SEC, credit it to that method;
-- otherwise it's a generic kill/chest/quest pickup ("loot"). Spell names NEED in-game
-- verification (ADR 0038-style) — an unmatched name simply leaves loot as "loot", never
-- a wrong method.
local GATHER_SPELL_METHOD = {
    ["Mining"]         = "mining",
    ["Herb Gathering"] = "herbalism",
    ["Herbalism"]      = "herbalism",   -- alias (client-dependent name)
    ["Skinning"]       = "skinning",
    ["Fishing"]        = "fishing",
}
local lastGatherMethod, lastGatherAt = nil, 0

local function spellNameByID(id)
    if not id then return nil end
    if C_Spell and C_Spell.GetSpellInfo then
        local info = C_Spell.GetSpellInfo(id)
        return info and info.name
    end
    if GetSpellInfo then return (GetSpellInfo(id)) end   -- legacy returns name first
    return nil
end

-- A gathering spell completed: remember which + when. GetTime() is sub-second (unlike
-- time()), so the loot it yields a beat later is attributed correctly.
local function noteSpellSucceeded(unit, _castGUID, spellID)
    if unit ~= "player" then return end
    local method = GATHER_SPELL_METHOD[spellNameByID(spellID) or ""]
    if method then lastGatherMethod = method; lastGatherAt = GetTime() end
end

-- Method to credit the CURRENT loot to: the last gather cast if recent (a node yields
-- several lines over ~1s; the window spans them), else a plain kill/chest/quest pickup.
local function currentLootMethod()
    if lastGatherMethod and (GetTime() - lastGatherAt) <= GATHER_WINDOW_SEC then
        return lastGatherMethod
    end
    return "loot"
end

-- Record one self loot/create line. Quantity is the trailing "xN" of the _MULTIPLE
-- formats (default 1 for a single item). Within-second coalescing (ADR 0070 gotcha 2):
-- a quantity flow must SUM, not dedupe, so two pickups of the same (id, src) in the
-- same 1-second time() bucket merge into one entry — and we scan the whole current
-- second (not just the last row) so interleaved items don't split a pair that ingest's
-- INSERT OR REPLACE on (…, item_id, source) would then collapse and lose.
local function captureLoot(msg)
    if mailOpen then return end             -- mail attachments belong to ADR 0065 (gotcha 3)
    if merchantOpen then return end         -- vendor buys fire CHAT_MSG_LOOT too -> Journalator vendor_buy owns them, not the gathered ledger
    if type(msg) ~= "string" then return end
    local src = lootSrc(msg)
    if not src then return end              -- not a self item pickup
    local id = itemIdFromLink(msg)
    if not id then return end               -- no item link (money/currency) -> skip
    local qty = tonumber(msg:match("x(%d+)%.?$")) or 1
    local method = (src == "create") and "craft" or currentLootMethod()
    local c = entry()
    local log = c["loot"]
    if type(log) ~= "table" then log = {}; c["loot"] = log end
    local now = time()
    for j = #log, 1, -1 do
        local e = log[j]
        if e["ts"] ~= now then break end    -- entries are append-ordered by ts
        if e["id"] == id and e["src"] == src then
            e["qty"] = (e["qty"] or 0) + qty
            return
        end
    end
    -- Dungeon attribution (ADR 0108): stamp the open party/raid run's instanceID onto the
    -- pickup, or nil outside instances. Descriptive context on the existing loot row — never
    -- a new row, so there is no loot double-count.
    log[#log + 1] = { ["ts"] = now, ["id"] = id, ["qty"] = qty, ["src"] = src, ["m"] = method,
                      ["instanceId"] = openRun and openRun.id or nil }
    while #log > LOOT_BUFFER_CAP do table.remove(log, 1) end
end

-- ── session telemetry (ADR 0080) ──────────────────────────────────────────────
-- Append-only playtime/level/XP history, mirroring ["money"]. `played` is Blizzard's
-- authoritative cumulative /played seconds, the TIME DENOMINATOR that turns money/loot/
-- journal totals into per-hour rates. But /played is ASYNC: RequestTimePlayed() returns
-- nothing, the value arrives on TIME_PLAYED_MSG. So we cache the last authoritative
-- (total, GetTime()) pair and derive a synchronous value as carry-forward —
-- played = cachedTotal + (GetTime() - cachedAt) — exact within a continuously-online
-- session, re-anchored to ground truth whenever TIME_PLAYED_MSG fires (login + heartbeat
-- request it; a manual /played re-anchors too). level/xp/xpmax read synchronously.
-- Never an engine input (ADR 0026/0034) — pure capture.
local cachedPlayed, cachedPlayedAt = nil, nil

-- The current /played in seconds: the last authoritative total plus the real time
-- elapsed since (1:1 with played while online). nil until the first TIME_PLAYED_MSG.
local function currentPlayed()
    if not cachedPlayed then return nil end
    return math.floor(cachedPlayed + (GetTime() - (cachedPlayedAt or GetTime())))
end

-- The character's current RESTING location (ADR 0097): real zone + subzone text (always
-- readable) plus the C_Map 0..1 map position and its uiMapID. Coords are nil inside
-- instances and during the logout teardown, so x/y/mapid travel as a unit (a real 0,0 is
-- the far map corner, not a place you stand — treated as "no coords"). zone is nil only
-- when even the zone text is unreadable (rare teardown).
local function currentLocation()
    local zone = GetRealZoneText and GetRealZoneText() or nil
    if zone == "" then zone = nil end
    local sub = GetSubZoneText and GetSubZoneText() or nil
    if sub == "" then sub = nil end
    local x, y, mapid
    if C_Map and C_Map.GetBestMapForUnit then
        mapid = C_Map.GetBestMapForUnit("player")
        if mapid and C_Map.GetPlayerMapPosition then
            local pos = C_Map.GetPlayerMapPosition(mapid, "player")
            if pos then x, y = pos:GetXY() end
        end
    end
    if not x or not y or (x == 0 and y == 0) then x, y, mapid = nil, nil, nil end
    return zone, sub, x, y, mapid
end

-- Append one session sample. No-op until /played is known (the login request fills it
-- a beat later). Coalesce to <=1 row per second (PK granularity), last value wins.
local function appendSession()
    local played = currentPlayed()
    if not played then return end
    local c = entry()
    local log = c["session"]
    if type(log) ~= "table" then log = {}; c["session"] = log end
    local last = log[#log]
    local lvl   = UnitLevel("player") or 0
    local xp    = UnitXP("player") or 0
    local xpmax = UnitXPMax("player") or 0
    -- Guard the logout/reload stale read: UnitLevel returns the login-time level during
    -- teardown (PLAYER_LOGOUT), one below the true current level after a ding. Level is
    -- monotonic in Classic Era (you cannot de-level), so carry the previous sample's level
    -- forward whenever the fresh read would regress it.
    if last and (last["lvl"] or 0) > lvl then
        lvl = last["lvl"]
    end
    -- Guard the logout/reload zero read: UnitXP/UnitXPMax return 0 during teardown (the
    -- PLAYER_LOGOUT anchor) — the same spurious-0 the money facet guards in appendMoney.
    -- At the level cap xpmax is legitimately 0, so only carry the last real xp/xpmax
    -- forward BELOW the cap, and only when a non-zero xpmax is already on record.
    local maxLevel = (GetMaxPlayerLevel and GetMaxPlayerLevel()) or 60
    -- Rested-XP pool + rest state (ADR 0133). Read before the carry-forward guard so
    -- the guard can overwrite them from `last` when it fires (teardown zero-read).
    local rested    = (GetXPExhaustion and GetXPExhaustion()) or 0
    local resting   = (IsResting and IsResting()) and 1 or 0
    local reststate = GetRestState and GetRestState()
    if xpmax == 0 and lvl < maxLevel and last and (last["xpmax"] or 0) > 0 then
        xp, xpmax = last["xp"], last["xpmax"]
        -- Also carry the rested fields forward so the logout row is internally consistent.
        rested   = last["rested"]   or rested
        resting  = last["resting"]  or resting
        reststate = last["reststate"] or reststate
    end
    -- Resting location (ADR 0097) with a carry-forward guard mirroring the xp guard
    -- above: the logout sample is the "last seen" anchor, but coords read nil during
    -- teardown though the zone is still the resting zone — so inherit the last sample's
    -- coords when it's the SAME zone (a valid pin on the logout row). If even the zone
    -- read failed, carry the whole prior location block forward.
    local zone, subzone, x, y, mapid = currentLocation()
    if last then
        if zone and not x and last["zone"] == zone and last["x"] then
            x, y, mapid = last["x"], last["y"], last["mapid"]
        elseif not zone then
            zone, subzone = last["zone"], last["subzone"]
            x, y, mapid = last["x"], last["y"], last["mapid"]
        end
    end
    local sample = {
        ["ts"]       = time(),
        ["played"]   = played,
        ["lvl"]      = lvl,
        ["xp"]       = xp,
        ["xpmax"]    = xpmax,
        ["zone"]     = zone,
        ["subzone"]  = subzone,
        ["x"]        = x,
        ["y"]        = y,
        ["mapid"]    = mapid,
        ["rested"]   = rested,
        ["resting"]  = resting,
        ["reststate"] = reststate,
    }
    if last and last["ts"] == sample["ts"] then log[#log] = sample; return end
    log[#log + 1] = sample
    while #log > SESSION_BUFFER_CAP do table.remove(log, 1) end
end

-- TIME_PLAYED_MSG(totalTime, levelTime): re-anchor the cache to the authoritative value
-- and append a fresh sample. This is the login/heartbeat anchor (and a manual /played).
local function onTimePlayed(totalTime)
    if not totalTime then return end
    cachedPlayed, cachedPlayedAt = totalTime, GetTime()
    appendSession()
end

-- ── repair-cost ledger (ADR 0080) ─────────────────────────────────────────────
-- Append-only copper-flow ledger of vendor repair spend, mirroring ["loot"]. Repairs
-- are a real gold leak invisible to P&L otherwise (not an item txn → Journalator misses
-- them; money series shows the drop but can't attribute it). Captured at the merchant by
-- diffing GetRepairAllCost() — which reflects ONLY durability, so same-visit item
-- purchases never masquerade as repairs (the clean attribution a money-delta approach
-- lacks). A repair drops the all-cost (to 0 for repair-all, or by an item's share for a
-- single-item repair), and that drop is the spend. Never an engine input (ADR 0026/0034).
local repairBaseline = nil

-- Record copper spent on a repair, within-second SUMMED (a flow, like loot) so multiple
-- UPDATE_INVENTORY_DURABILITY events for one repair-all action merge into one row.
local function appendRepair(copper)
    if not copper or copper <= 0 then return end
    local c = entry()
    local log = c["repairs"]
    if type(log) ~= "table" then log = {}; c["repairs"] = log end
    local now = time()
    local last = log[#log]
    if last and last["ts"] == now then last["copper"] = (last["copper"] or 0) + copper; return end
    log[#log + 1] = { ["ts"] = now, ["copper"] = copper }
    while #log > REPAIR_BUFFER_CAP do table.remove(log, 1) end
end

-- A durability change while the merchant is open: if the all-repair cost DROPPED, the
-- difference was just spent on a repair. Re-baseline either way (a rise means an item
-- lost durability, not a repair — no spend recorded).
local function onDurabilityChanged()
    if not (merchantOpen and GetRepairAllCost) then return end
    local cost = GetRepairAllCost()
    if repairBaseline and cost and cost < repairBaseline then
        appendRepair(repairBaseline - cost)
    end
    repairBaseline = cost
end

-- ── level-up ding ledger (ADR 0112) ───────────────────────────────────────────
-- Append-only ding ledger: one entry per PLAYER_LEVEL_UP event, capturing the ding
-- instant and the event's ephemeral stat deltas. The handler is FULLY SYNCHRONOUS —
-- no async callback, no cross-facet coupling:
--   * /played read from currentPlayed() (nil in the cold-cache window: a ding in
--     the first ~5s of login before the first TIME_PLAYED_MSG degrades to NULL TTL,
--     not data loss).
--   * location read from currentLocation() (zone/subzone always available; coords
--     nil inside instances, ADR 0097 gotcha 2 — stored as-is, no carry-forward).
--   * arg order (Classic Era gotcha 3): talentPts at arg 4, BEFORE the five stat
--     deltas at args 5–9. 0 below level 10 / may be absent on early builds.
--   * PURE log[#log+1] append — NO same-second coalescing (contrast appendSession):
--     two dings in one second are two events (gotcha 1, big low-level quest turn-in).
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034).
local function onLevelUp(newLevel, hpDelta, manaDelta, talentPts, strDelta, agiDelta, staDelta, intDelta, spiDelta)
    local zone, subzone, x, y, mapid = currentLocation()
    local c = entry()
    local log = c["levelups"]
    if type(log) ~= "table" then log = {}; c["levelups"] = log end
    log[#log + 1] = {
        ["ts"]        = time(),
        ["lvl"]       = newLevel,
        ["played"]    = currentPlayed(),          -- nil in the cold-cache window (gotcha)
        ["zone"]      = zone, ["subzone"] = subzone,
        ["x"] = x, ["y"] = y, ["mapid"] = mapid,  -- coords nil inside instances (gotcha 2)
        ["hpDelta"]   = hpDelta, ["manaDelta"] = manaDelta,
        ["strDelta"]  = strDelta, ["agiDelta"] = agiDelta, ["staDelta"] = staDelta,
        ["intDelta"]  = intDelta, ["spiDelta"] = spiDelta,
        ["talentPts"] = talentPts or 0,           -- 0 below level 10 / absent on early builds (gotcha 3)
    }
    -- pure append; NEVER coalesced on equal ts (two dings in one second are two events, gotcha 1)
    while #log > LEVELUP_BUFFER_CAP do table.remove(log, 1) end
end

-- ── spell-learn + trainer-spend ledger (ADR 0113) ────────────────────────────
-- Two new append-only sections:
--   ["spellLearns"] — one entry per LEARNED_SPELL_IN_TAB: { ts, spellId, name, rank, source }
--   ["trainerSpend"] — one entry per trainer session with spend > 0: { ts, copper, service }
--
-- Spell learns: synchronous GetSpellInfo resolver; source heuristic: "trainer" when
-- the trainer frame bracket is open, "unknown" otherwise (gotcha 1: best-effort).
-- PURE log[#log+1] append — NO same-second coalescing (gotcha 2: a multi-service
-- session fires several LEARNED_SPELL_IN_TAB in one second; each is its own entry).
--
-- Trainer spend: TRAINER_SHOW/TRAINER_CLOSED bracket with GetMoney() diff. Service
-- name captured by a BuyTrainerService hook reading GetTrainerServiceInfo(index).
-- Zero-spend sessions (copper <= 0) are discarded.
--
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034 backtest purity).

-- Resolve spell name + rank for a spellID, using the legacy GetSpellInfo fallback
-- (C_Spell.GetSpellInfo is tried first for modern clients; the harness leaves it
-- undefined so the legacy path exercises the actual multi-return).
local function spellInfoByID(id)
    if not id then return nil, nil end
    if C_Spell and C_Spell.GetSpellInfo then
        local info = C_Spell.GetSpellInfo(id)
        if info then
            local rank = C_Spell.GetSpellSubtext and C_Spell.GetSpellSubtext(id) or nil
            return info.name, rank
        end
    end
    if GetSpellInfo then
        local name, rank = GetSpellInfo(id)  -- legacy: (name, rank, icon, ...)
        return name, rank
    end
    return nil, nil
end

-- Trainer-bracket state (shared with onSpellLearned for the source heuristic).
local trainerOpen = false
local trainerOpenMoney = nil
local trainerPendingService = nil

local function onSpellLearned(spellID)
    if not spellID then return end
    local name, rank = spellInfoByID(spellID)
    local source = trainerOpen and "trainer" or "unknown"
    local c = entry()
    local log = c["spellLearns"]
    if type(log) ~= "table" then log = {}; c["spellLearns"] = log end
    -- PURE append — NEVER coalesced on equal ts (gotcha 2: multi-service same-second)
    log[#log + 1] = { ["ts"] = time(), ["spellId"] = spellID,
                      ["name"] = name, ["rank"] = rank, ["source"] = source }
    while #log > SPELL_LEARN_CAP do table.remove(log, 1) end
end

local function onTrainerShow()
    trainerOpen = true
    trainerOpenMoney = GetMoney()
    trainerPendingService = nil
end

local function onTrainerClosed()
    if trainerOpenMoney then
        local copper = trainerOpenMoney - GetMoney()
        if copper > 0 then
            local c = entry()
            local log = c["trainerSpend"]
            if type(log) ~= "table" then log = {}; c["trainerSpend"] = log end
            log[#log + 1] = { ["ts"] = time(), ["copper"] = copper,
                              ["service"] = trainerPendingService }
            while #log > TRAINER_SPEND_CAP do table.remove(log, 1) end
        end
    end
    trainerOpen = false
    trainerOpenMoney = nil
    trainerPendingService = nil
end

-- Hook BuyTrainerService to capture the service name before money moves.
-- Guarded exactly like the GetQuestReward hook (only installs if both exist).
if BuyTrainerService and hooksecurefunc then
    hooksecurefunc("BuyTrainerService", function(index)
        local name = GetTrainerServiceInfo and (GetTrainerServiceInfo(index)) or nil
        trainerPendingService = name or trainerPendingService
    end)
end

-- ── XP-gain ledger (ADR 0117) ────────────────────────────────────────────────
-- Append-only kill / exploration / rested-bonus XP-grant ledger. Each entry records
-- one CHAT_MSG_COMBAT_XP_GAIN event: { ts, amount, restedBonus, source, mob }.
--   source = "kill"        — mob-kill XP (COMBATLOG_XPGAIN_FIRSTPERSON format)
--   source = "exploration" — zone/area discovery (distinct prefix format)
--   restedBonus            — the "of which was rested" figure (0 when absent)
--   mob                    — creature name for kills, "" for exploration
-- `amount` is the TOTAL grant including the rested portion; `restedBonus` is the
-- fraction that was rested (so the consumer can show "rested as % of kill XP").
--
-- PLAYER_XP_UPDATE maintains an in-memory running total ONLY — no SavedVariables row —
-- so ingest can detect gaps without doubling table volume.
--
-- enUS Classic Era message patterns matched:
--   Kill (no rested):  "<Mob> dies, you gain <N> experience."
--   Kill (rested):     "<Mob> dies, you gain <N> experience. (<R> exp Rested bonus)"
--   Kill (rested alt): "<Mob> dies, you gain <N> experience. (rested bonus: <R>)"
--   Exploration:       "Discovered <Area>: <N> experience gained"
-- The rested wording is matched flexibly to cover both the Blizzard global string
-- format ("(%s exp %s bonus)") and the ADR prose variant ("(rested bonus: N)").
-- Never an engine input (ADR 0026/0034) — pure capture.
local lastXpTotal = nil   -- in-memory running total for gap detection (no SV write)

local function captureXpGain(msg)
    if type(msg) ~= "string" then return end

    local amount, restedBonus, source, mob

    -- Try kill formats first: "<Mob> dies, you gain <N> experience[. (<R> exp <Type> bonus | rested bonus: <R>)]"
    -- Pattern: mob name, then the kill phrase, then optional rested suffix.
    local killMob, killAmt = msg:match("^(.+) dies, you gain (%d+) experience%.")
    if killMob and killAmt then
        mob = killMob
        amount = tonumber(killAmt)
        source = "kill"
        -- Parse rested bonus: two alternate wordings
        -- Primary format (Blizzard global): "(<R> exp Rested bonus)"
        local r1 = msg:match("%((%d+) exp %a+ bonus%)")
        -- Alt format (ADR prose): "(rested bonus: <R>)"
        local r2 = msg:match("%(rested bonus: (%d+)%)")
        restedBonus = tonumber(r1 or r2) or 0
    end

    -- Try exploration format: "Discovered <Area>: <N> experience gained"
    if not amount then
        local explAmt = msg:match(": (%d+) experience gained")
        if explAmt then
            amount = tonumber(explAmt)
            restedBonus = 0
            source = "exploration"
            mob = ""
        end
    end

    if not amount then return end   -- unrecognised format → ignore

    local c = entry()
    local log = c["xp_gains"]
    if type(log) ~= "table" then log = {}; c["xp_gains"] = log end
    log[#log + 1] = {
        ["ts"]          = time(),
        ["amount"]      = amount,
        ["restedBonus"] = restedBonus,
        ["source"]      = source,
        ["mob"]         = mob,
    }
    while #log > XP_GAIN_CAP do table.remove(log, 1) end
end

-- PLAYER_XP_UPDATE: maintain the in-memory running total for gap detection only.
-- The total XP at this moment is UnitXP("player") + (level-based cumulative XP),
-- but gap detection only needs the raw UnitXP delta per level — store just UnitXP.
local function onPlayerXpUpdate()
    lastXpTotal = UnitXP("player") or 0
end

-- ── quest completion (ADR 0096) ────────────────────────────────────────────────
-- Two shapes in one section, both feeding the host-side character_quest ledger:
--   ["completed"] — the lifetime SET of completed quest ids, captured latest-wins on login
--      and only when NON-EMPTY (the empty-set guard, ADR 0096 gotcha 2 — never clobber a
--      known set with an empty read). Classic Era 1.15 runs on the MODERN client core, so
--      the set reads SYNCHRONOUSLY: C_QuestLog.GetAllCompletedQuestIDs() (modern; an array
--      of ids) or legacy GetQuestsCompleted() (a {qid=true} map). The old async
--      QueryQuestsCompleted()/QUEST_QUERY_COMPLETE dance was removed in 5.0.4 — and
--      RegisterEvent-ing that dead event throws and bricks the whole addon, so it is gone.
--      Backfilled (set-only) quests are dated host-side with a stable per-character anchor.
--   ["turnins"] — append-only QUEST_TURNED_IN events { ts, id, xp, money, choice } (the EXACT
--      realized reward at completion; `choice` = the picked reward item id when the quest
--      offered a choice, observed via the GetQuestReward hook below — the turn-in event
--      itself carries no choice), a bounded ring buffer like loot/repairs.
local function captureQuestsCompleted()
    local ids = {}
    if C_QuestLog and C_QuestLog.GetAllCompletedQuestIDs then
        local arr = C_QuestLog.GetAllCompletedQuestIDs()   -- modern core: array of quest ids
        if type(arr) == "table" then
            for _, qid in ipairs(arr) do ids[qid] = true end
        end
    elseif GetQuestsCompleted then
        local ret = GetQuestsCompleted(ids)                -- legacy: fills `ids` as {qid=true}
        if type(ret) == "table" then ids = ret end         -- some builds RETURN the table
    end
    if next(ids) == nil then return end                    -- empty-set guard
    local c = entry()
    c["quests"] = c["quests"] or {}
    c["quests"]["completed"] = { ["queried"] = true, ["ts"] = time(), ["ids"] = ids }
end

-- The reward CHOICE a player picks is NOT in the QUEST_TURNED_IN payload (only
-- questID/xp/money). So we observe GetQuestReward — the function the "Complete Quest"
-- button calls with the chosen index — resolve that choice to an item id, and stash it
-- for the QUEST_TURNED_IN that fires immediately after for the SAME quest (ADR 0096
-- amendment). nil for quests with no choice (or fixed-only rewards).
local pendingQuestChoice = nil   -- { questID=, itemID= }

local function appendQuestTurnin(questID, xp, money)
    if not questID then return end
    local choice
    if pendingQuestChoice and pendingQuestChoice.questID == questID then
        choice = pendingQuestChoice.itemID
    end
    pendingQuestChoice = nil
    local c = entry()
    c["quests"] = c["quests"] or {}
    local log = c["quests"]["turnins"]
    if type(log) ~= "table" then log = {}; c["quests"]["turnins"] = log end
    log[#log + 1] = { ["ts"] = time(), ["id"] = questID, ["xp"] = xp or 0,
                      ["money"] = money or 0, ["choice"] = choice }
    while #log > QUEST_BUFFER_CAP do table.remove(log, 1) end
end

-- Observe the reward-choice selection (see note above). Guarded: only hook if the
-- function exists on this client; a 0/absent index (no choice) leaves itemID nil. The
-- hook fires when the player clicks Complete, just before QUEST_TURNED_IN consumes it.
if GetQuestReward and hooksecurefunc then
    hooksecurefunc("GetQuestReward", function(choiceIndex)
        local qid = GetQuestID and GetQuestID() or nil
        local itemID
        if qid and choiceIndex and choiceIndex > 0 and GetQuestItemLink then
            itemID = itemIdFromLink(GetQuestItemLink("choice", choiceIndex))
        end
        pendingQuestChoice = { ["questID"] = qid, ["itemID"] = itemID }
    end)
end

-- ── trade-window ledger (ADR 0107) ─────────────────────────────────────────────
-- Append-only ledger of completed FACE-TO-FACE trades — the one transfer channel no
-- other facet sees (an AH sale is Journalator, a mailed item is ADR 0065, a gathered
-- pickup is ADR 0070; a trade is none of these). A trade is BIDIRECTIONAL and carries a
-- COUNTERPARTY: items and copper can move both ways in one event { ts, partner,
-- gaveCopper, gotCopper, given=[{id,qty},…], received=[{id,qty},…] }. Each entry's stable
-- array position is the host-side array-mirror key (ingest is INSERT OR IGNORE, ADR 0107).
-- Never an engine input (ADR 0026/0034) — pure capture; attribution only (the gold/items
-- also move money/inventory snapshots, so the ledger must not be summed into net worth).
--
-- Capture protocol (ADR 0107 gotchas 1–2): the trade frame is only readable while OPEN,
-- and on completion it's gone — so we SNAPSHOT both sides at the both-accepted instant
-- (the last safe moment; re-accepts overwrite the snapshot) and COMMIT it only when the
-- server confirms with UI_INFO_MESSAGE == ERR_TRADE_COMPLETE. A cancel (TRADE_CLOSED with
-- no completion) leaves the snapshot uncommitted, discarded when the next trade opens —
-- so a cancelled trade records nothing.
local tradePartner = nil    -- counterparty name, read at TRADE_SHOW (UnitName("NPC") is live then)
local pendingTrade = nil    -- the both-accepted snapshot awaiting an ERR_TRADE_COMPLETE commit

-- Snapshot one side's occupied trade slots into {id, qty} legs. linkFn/infoFn are the
-- player- or target-side getters; quantity is GetTrade*ItemInfo's 3rd return.
local function snapshotTradeSide(linkFn, infoFn)
    local legs = {}
    for i = 1, MAX_TRADE_SLOTS do
        local id = itemIdFromLink(linkFn and linkFn(i))
        if id then
            local _, _, qty = infoFn(i)
            legs[#legs + 1] = { ["id"] = id, ["qty"] = qty or 1 }
        end
    end
    return legs
end

-- Snapshot the full readable trade (both sides' items + both money legs + partner) into
-- pendingTrade. Called at both-accepted, the last instant the contents are readable.
local function captureTradeSnapshot()
    if not (GetTradePlayerItemLink and GetTradeTargetItemLink) then return end
    pendingTrade = {
        ["partner"]    = UnitName("NPC") or tradePartner or "",
        ["gaveCopper"] = (GetPlayerTradeMoney and GetPlayerTradeMoney()) or 0,
        ["gotCopper"]  = (GetTargetTradeMoney and GetTargetTradeMoney()) or 0,
        ["given"]      = snapshotTradeSide(GetTradePlayerItemLink, GetTradePlayerItemInfo),
        ["received"]   = snapshotTradeSide(GetTradeTargetItemLink, GetTradeTargetItemInfo),
    }
end

-- A both-accepted edge: snapshot now (re-accepts overwrite the last snapshot, ADR 0107
-- gotcha 2). TRADE_ACCEPT_UPDATE passes (playerAccepted, targetAccepted) as 0/1.
local function onTradeAccept(playerAccepted, targetAccepted)
    if playerAccepted == 1 and targetAccepted == 1 then captureTradeSnapshot() end
end

-- The server confirmed the trade went through — commit the both-accepted snapshot to the
-- append-only ledger, stamped with the completion time. UI_INFO_MESSAGE's args vary by
-- client (msg, or messageType+msg), so match ERR_TRADE_COMPLETE in either position.
local function onTradeComplete(arg1, arg2)
    if arg1 ~= ERR_TRADE_COMPLETE and arg2 ~= ERR_TRADE_COMPLETE then return end
    if not pendingTrade then return end
    local t = pendingTrade
    pendingTrade = nil
    t["ts"] = time()
    local c = entry()
    local log = c["trades"]
    if type(log) ~= "table" then log = {}; c["trades"] = log end
    log[#log + 1] = t
    while #log > TRADE_BUFFER_CAP do table.remove(log, 1) end
end

-- ── talent allocation (ADR 0108) ──────────────────────────────────────────────
-- Latest-wins snapshot of THIS character's full talent build — per-tab points spent
-- plus every SPENT talent's rank. Always readable (no window), so it's a "fresh" facet
-- captured on login + on each point spent, like gear/skills. The dominant tab (most
-- points) is the spec, from which the host side derives the played-ROLE (tank/dps/healer);
-- other players' talents are unreadable, which is why role is self-only. enUS tab/talent
-- names like the rest of the addon. NEEDS in-game verification (recipe/quest-style): the
-- Classic-Era GetTalentTabInfo/GetTalentInfo return shapes are verified below.
--   ["talents"] = { ts=, tabs = { { name=, spent=, talents = { { name=, rank=, max=, tier=, col= }, … } }, … } }
-- Only rank>0 talents are recorded (the allocation is where points WENT — a full
-- zero-rank dump would be hundreds of noise rows); talent_index is host-derived from
-- array position. Returns the tabs array, or nil when the talent API isn't ready (a
-- pre-level-10 character has no tabs yet) — the empty-guard, so a not-ready read never
-- clobbers a known snapshot.
local function snapshotTalents()
    if not (GetNumTalentTabs and GetTalentTabInfo and GetTalentInfo) then return nil end
    local nTabs = GetNumTalentTabs() or 0
    if nTabs == 0 then return nil end
    local tabs = {}
    for tab = 1, nTabs do
        -- Classic Era (Anniversary 4.4.0+): GetTalentTabInfo(tab) ->
        --   id, name, description, icon, pointsSpent, background, previewPointsSpent, isUnlocked
        local _, name, _, _, spent = GetTalentTabInfo(tab)
        local talents = {}
        local nT = (GetNumTalents and GetNumTalents(tab)) or 0
        for i = 1, nT do
            -- Classic Era: GetTalentInfo(tab, i) -> name, iconTexture, tier, column, rank, maxRank, …
            local tname, _, tier, col, rank, maxRank = GetTalentInfo(tab, i)
            if rank and rank > 0 then
                talents[#talents + 1] = { ["name"] = tname, ["rank"] = rank,
                                          ["max"] = maxRank, ["tier"] = tier, ["col"] = col }
            end
        end
        tabs[#tabs + 1] = { ["name"] = name, ["spent"] = spent or 0, ["talents"] = talents }
    end
    return tabs
end

local function captureTalents()
    local tabs = snapshotTalents()
    if not tabs then return end   -- empty-guard: talent API not ready / no tabs yet
    entry()["talents"] = { ["ts"] = time(), ["tabs"] = tabs }
end

-- The character's current spec = the talent tab with the most points spent. Returns
-- (tabName, points), or (nil, nil) when talents aren't readable. Stamped onto each run at
-- close so the played-role is correct even if the character later respecs (the ["talents"]
-- facet itself is latest-wins with no history).
local function dominantSpec()
    local tabs = snapshotTalents()
    if not tabs then return nil, nil end
    local bestName, bestPts = nil, -1
    for _, t in ipairs(tabs) do
        if (t["spent"] or 0) > bestPts then bestName, bestPts = t["name"], t["spent"] end
    end
    if bestPts < 0 then return nil, nil end
    return bestName, bestPts
end

-- ── dungeon-run capture (ADR 0108) ─────────────────────────────────────────────
-- A run is the contiguous interval the player is inside ONE party/raid instance. The
-- open/close state machine keys on the (inInstance, instanceType, instanceID) TRANSITION
-- (not the raw, noisy PLAYER_ENTERING_WORLD), so a reload inside the same instance is no
-- edge. While a run is open we record the group ROSTER (union over the run) and a distinct-
-- creature KILL CENSUS (from in-instance combat-log UNIT_DIED, deduped by npcID) — bosses
-- are derived host-side from that census, so the addon stays dumb about which mobs are
-- bosses. On close the player's class + dominant spec are stamped (host derives role).
-- Each completed run appends to the ["dungeons"] append-only array:
--   { id, name, type, difficulty, enteredTs, leftTs, pclass, pspec, pspecPts,
--     members = { { guid, name, class, level, self }, … },     -- array (host array-mirror)
--     kills   = { { npc, name, n, firstTs, lastTs }, … } }
-- Never an engine input (ADR 0026/0034) — pure capture/attribution; carries no item
-- quantities (loot stays the single character_loot row, merely instanceId-stamped).
--
-- COMBAT_LOG_EVENT_UNFILTERED is now a STATIC, always-on, world-wide subscription
-- (ADR 0114 "Reconciliation with ADR 0108") so the self-damage ring is fed in the open world;
-- 0108's dungeon kill-tracking still self-gates on an open run, so always-on delivery is a
-- no-op for it outside instances. GROUP_ROSTER_UPDATE stays DYNAMIC — registered only while
-- a run is open. `frame` is forward-declared here and created with the main dispatch frame below.
local frame
local DYNAMIC_EVENTS = { ["GROUP_ROSTER_UPDATE"] = true }

-- The party/raid instance the player is currently in, or nil (not in one, or in a
-- pvp/arena instance — battlegrounds/arenas are excluded, only dungeons and raids count).
-- GetInstanceInfo() -> name, instanceType, difficultyID, difficultyName, …, instanceID, …
local function currentPartyRaidInstance()
    if not (IsInInstance and GetInstanceInfo) then return nil end
    local inInstance, instanceType = IsInInstance()
    if not inInstance or (instanceType ~= "party" and instanceType ~= "raid") then return nil end
    local name, itype, _, difficultyName, _, _, _, instanceID = GetInstanceInfo()
    return { ["id"] = instanceID, ["name"] = name, ["type"] = itype or instanceType,
             ["difficulty"] = difficultyName }
end

-- Add/refresh one unit in the open run's member set, keyed by GUID (last-seen class/level
-- wins). A nil GUID (empty party slot) is a no-op, so we can blindly sweep party1..4 / raid1..N.
local function addRunMember(unit, isSelf)
    if not openRun then return end
    local guid = UnitGUID and UnitGUID(unit)
    if not guid then return end
    openRun.members[guid] = {
        ["name"]  = UnitName(unit),
        ["class"] = select(2, UnitClass(unit)),   -- class token (ADR 0054)
        ["level"] = UnitLevel(unit),
        ["self"]  = isSelf or nil,
    }
end

-- Visit each present group unit, calling fn(unit, isSelf) for "player" and every
-- populated raidN/partyN slot. Empty slots (nil GUID) reach fn but addRunMember
-- ignores them — callers need not filter. Reusable seam for always-on roster
-- subscriptions (ADRs 0119/0128) that must walk the group outside a run gate.
local function forEachGroupUnit(fn)
    fn("player", true)
    if IsInRaid and IsInRaid() then
        for i = 1, 40 do fn("raid" .. i) end
    else
        for i = 1, 4 do fn("party" .. i) end
    end
end

-- Snapshot the whole group into the run's member set (union over the run, ADR 0108 gotcha
-- 6). Always includes the player; a solo run records just the self row.
local function refreshRunRoster()
    if not openRun then return end
    forEachGroupUnit(addRunMember)
end

-- Parse a WoW GUID string and return the npcID for Creature/Vehicle units, else nil.
-- The 6th dash-field of "Creature-0-<server>-<inst>-<zoneUID>-<npcID>-<spawnUID>" is
-- the npcID; Vehicle GUIDs share the same layout. Reusable seam for always-on
-- combat-log subscriptions (ADRs 0119/0128) that must parse GUIDs outside a run gate.
local function npcIDFromGUID(guid)
    local kind, rawID = guid:match("^(%a+)%-%d+%-%d+%-%d+%-%d+%-(%d+)%-")
    if not (kind == "Creature" or kind == "Vehicle") then return nil end
    return tonumber(rawID)
end

-- The set of combat-log subevents that represent incoming damage (used by the self-damage
-- ring, ADR 0114). The ring ignores all other subevents (kills, heals, buffs, etc.).
local DEATH_DAMAGE_SUBEVENTS = {
    ["SWING_DAMAGE"]       = true,
    ["SPELL_DAMAGE"]       = true,
    ["RANGE_DAMAGE"]       = true,
    ["ENVIRONMENTAL_DAMAGE"] = true,
}

-- Self-damage ring (in-memory ONLY — never written to SavedVariables). Rotates on every
-- incoming-damage event to the player; the ring tail at PLAYER_DEAD is the killing-blow
-- candidate. selfDmgIdx is the current slot pointer (0 at boot, wraps with modulo).
local selfDmgRing = {}
local selfDmgIdx  = 0

-- Fan-out combat-log handler (ADR 0114 reconciliation with 0108):
--   1. Always-on self-damage ring: updates on every damage event destined for the player.
--   2. Run-gated kill census: 0108's UNIT_DIED kill dedup, self-gated on an open run.
-- Called for EVERY COMBAT_LOG_EVENT_UNFILTERED (now registered statically, not dynamically).
local function onCombatLogEvent()
    if not CombatLogGetCurrentEventInfo then return end
    local ts, subevent, _, srcGUID, srcName, _, _, destGUID, destName, _, _,
          arg12, arg13 = CombatLogGetCurrentEventInfo()
    if not subevent then return end   -- nil when MOCK.clog is nil (no event set)

    -- ── 1. Self-damage ring (ADR 0114) — always-on, self-filtered ──────────
    if DEATH_DAMAGE_SUBEVENTS[subevent] and destGUID == UnitGUID("player") then
        selfDmgIdx = (selfDmgIdx % DEATH_RING_SLOTS) + 1
        local spellId, spellName
        -- SPELL_DAMAGE and RANGE_DAMAGE carry spellId + spellName at positions 12+13.
        -- SWING_DAMAGE (arg12 = amount) and ENVIRONMENTAL_DAMAGE (arg12 = envType string)
        -- do NOT carry spell fields; leave spellId/spellName nil for those (ADR 0114).
        if subevent == "SPELL_DAMAGE" or subevent == "RANGE_DAMAGE" then
            spellId, spellName = arg12, arg13
        end
        selfDmgRing[selfDmgIdx] = {
            ["ts"]        = ts,
            ["srcGUID"]   = srcGUID,
            ["srcName"]   = srcName,
            ["spellId"]   = spellId,
            ["spellName"] = spellName,
        }
    end

    -- ── 2. Kill census (ADR 0108) — run-gated ───────────────────────────────
    if not openRun then return end
    if subevent ~= "UNIT_DIED" or type(destGUID) ~= "string" then return end
    local npcID = npcIDFromGUID(destGUID)
    if not npcID then return end
    local now = time()
    local e = openRun.kills[npcID]
    if e then
        e["n"] = (e["n"] or 0) + 1
        e["lastTs"] = now
    elseif openRun.killCount < RUN_KILL_CAP then
        openRun.kills[npcID] = { ["name"] = destName, ["n"] = 1, ["firstTs"] = now, ["lastTs"] = now }
        openRun.killCount = openRun.killCount + 1
    end
end

-- Close the open run: stamp leftTs + the played class/spec, serialize the member/kill maps
-- to arrays, append to ["dungeons"], and tear down the per-run combat-log/roster subscriptions.
local function commitRun()
    if not openRun then return end
    local r = openRun
    openRun = nil
    if frame then
        for e in pairs(DYNAMIC_EVENTS) do pcall(frame.UnregisterEvent, frame, e) end
    end
    r.leftTs = time()
    r.pclass = select(2, UnitClass("player"))   -- class token (ADR 0054)
    r.pspec, r.pspecPts = dominantSpec()

    local members = {}
    for guid, m in pairs(r.members) do
        members[#members + 1] = { ["guid"] = guid, ["name"] = m["name"], ["class"] = m["class"],
                                  ["level"] = m["level"], ["self"] = m["self"] }
    end
    local kills = {}
    for npc, k in pairs(r.kills) do
        kills[#kills + 1] = { ["npc"] = npc, ["name"] = k["name"], ["n"] = k["n"],
                              ["firstTs"] = k["firstTs"], ["lastTs"] = k["lastTs"] }
    end

    local c = entry()
    local log = c["dungeons"]
    if type(log) ~= "table" then log = {}; c["dungeons"] = log end
    log[#log + 1] = {
        ["id"] = r.id, ["name"] = r.name, ["type"] = r.type, ["difficulty"] = r.difficulty,
        ["enteredTs"] = r.enteredTs, ["leftTs"] = r.leftTs,
        ["pclass"] = r.pclass, ["pspec"] = r.pspec, ["pspecPts"] = r.pspecPts,
        ["members"] = members, ["kills"] = kills,
    }
    while #log > DUNGEON_BUFFER_CAP do table.remove(log, 1) end
end

-- Open a new run for `inst`, seed its roster, and register the per-run combat-log/roster events.
local function openNewRun(inst)
    openRun = { ["id"] = inst.id, ["name"] = inst.name, ["type"] = inst.type,
                ["difficulty"] = inst.difficulty, ["enteredTs"] = time(),
                ["members"] = {}, ["kills"] = {}, ["killCount"] = 0 }
    if frame then
        for e in pairs(DYNAMIC_EVENTS) do pcall(frame.RegisterEvent, frame, e) end
    end
    refreshRunRoster()
end

-- PLAYER_ENTERING_WORLD edge handler (ADR 0108 gotcha 1): open on entering a party/raid id
-- that differs from the open run; close on leaving party/raid instances; a same-id re-entry
-- (reload inside the instance) is no edge.
local function onEnteringWorld()
    local inst = currentPartyRaidInstance()
    if inst and inst.id then
        if not openRun or openRun.id ~= inst.id then
            commitRun()
            openNewRun(inst)
        end
    else
        commitRun()
    end
end

-- ── death-event capture (ADR 0114) ───────────────────────────────────────────
-- Append-only death ledger: one entry per completed death cycle (PLAYER_DEAD → close).
-- The always-on selfDmgRing (above) provides the killing-blow candidate at PLAYER_DEAD.
-- State machine:
--   openDeath  — holds the open death record between PLAYER_DEAD and its close; nil otherwise.
--   PLAYER_DEAD → snapshot location/level/killer into openDeath (held in memory, not yet committed).
--   PLAYER_ALIVE / PLAYER_UNGHOST → whichever fires first closes the record (stamps rezTs,
--     appends to ["deaths"]); the second is a no-op (openDeath already nil — gotcha 2).
--   PLAYER_LOGOUT → flushes any open death with rezTs=nil (died then logged out before rezzing).
-- The ring is in-memory ONLY — nothing in this section writes the ring to SavedVariables.
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034).
local openDeath = nil    -- the open death record, or nil

-- Close the open death record: stamp rezTs (nil for a logout flush), append to ["deaths"],
-- clear openDeath. A no-op when no death is open (idempotent close — gotcha 2).
local function closeDeathWith(rezTs)
    if not openDeath then return end
    local d = openDeath
    openDeath = nil
    d["rezTs"] = rezTs          -- nil means logged out before rezzing; otherwise close time
    local c = entry()
    local log = c["deaths"]
    if type(log) ~= "table" then log = {}; c["deaths"] = log end
    log[#log + 1] = d
    while #log > DEATH_BUFFER_CAP do table.remove(log, 1) end
end

-- PLAYER_DEAD: snapshot location, level, and ring-tail killer candidate into openDeath.
-- Does NOT commit to SavedVariables yet — the record is held in memory until closed.
local function onPlayerDead()
    local killer = selfDmgRing[selfDmgIdx]   -- most recent self-damage (nil if ring is empty)
    local zone, subzone, x, y, mapid = currentLocation()
    openDeath = {
        ["ts"]         = time(),
        ["level"]      = UnitLevel("player"),
        ["zone"]       = zone,
        ["subzone"]    = subzone,
        ["x"]          = x,
        ["y"]          = y,
        ["mapid"]      = mapid,
        ["killerGuid"] = killer and killer["srcGUID"],
        ["killerName"] = killer and killer["srcName"],
        ["spellId"]    = killer and killer["spellId"],
        ["spellName"]  = killer and killer["spellName"],
    }
end

-- ── event wiring ─────────────────────────────────────────────────────────────
-- One frame, dispatch by event so each section recomputes only when its data
-- changed. PLAYER_LOGIN seeds every currently-readable section.
local handlers = {
    PLAYER_LOGIN = function()
        -- Self-heal a stale "UNKNOWN" recipes entry written by an earlier build
        -- before the not-ready guard existed (harmless one-time cleanup).
        local c = CharacterTrackerDB and CharacterTrackerDB["chars"]
            and CharacterTrackerDB["chars"][GetRealmName() .. "." .. UnitName("player")]
        if c and c["recipes"] then c["recipes"]["UNKNOWN"] = nil end

        captureSkills()
        captureBags()
        captureBank()       -- no-op unless the bank frame is somehow already open
        captureRecipes()    -- no-op unless a profession window is open
        captureGear()       -- always readable (ADR 0049)
        scheduleGearRecapture()  -- re-capture once item records cache (links → full)
        appendMoney(true)   -- login anchor (ADR 0046)
        -- Session telemetry (ADR 0080): the client auto-fires TIME_PLAYED_MSG once at a
        -- FRESH login, anchoring /played for free (and printing the usual "time played"
        -- line). A /reload does NOT, so request it ourselves — but only if still
        -- un-anchored a few seconds later, to avoid a duplicate chat line on normal login.
        if C_Timer and C_Timer.After then
            C_Timer.After(5, function() if not cachedPlayed and RequestTimePlayed then RequestTimePlayed() end end)
        elseif RequestTimePlayed then
            RequestTimePlayed()
        end
        captureQuestsCompleted()  -- ADR 0096: lifetime completed-quest set (synchronous; see above)
        captureReputation()       -- ADR 0100: faction standings (always readable)
        captureTalents()          -- ADR 0108: talent allocation (always readable; empty-guarded)
    end,
    -- Logout/zone-out anchor: SavedVariables flush on logout, so this lands (ADR 0046/0080).
    -- closeDeathWith(nil) flushes any open death with rezTs=nil (ADR 0114); commitRun closes
    -- any dungeon run open at logout (ADR 0108 gotcha 7), bounding it at logout.
    PLAYER_LOGOUT = function() closeDeathWith(nil); commitRun(); appendMoney(true); appendSession() end,
    TIME_PLAYED_MSG = onTimePlayed,                       -- /played anchor (ADR 0080)
    -- Repairs (ADR 0080): baseline the all-repair cost when the merchant opens, then any
    -- durability change while it's open that DROPS the cost is a repair spend.
    MERCHANT_SHOW = function()
        merchantOpen = true
        repairBaseline = GetRepairAllCost and GetRepairAllCost() or nil
    end,
    MERCHANT_CLOSED = function() merchantOpen = false; repairBaseline = nil end,
    UPDATE_INVENTORY_DURABILITY = onDurabilityChanged,
    PLAYER_MONEY = captureMoneyDebounced,
    PLAYER_EQUIPMENT_CHANGED = captureGear,  -- ADR 0049
    GET_ITEM_INFO_RECEIVED = captureGearOnItemInfo,  -- fill login-uncached links (ADR 0054)
    SKILL_LINES_CHANGED = captureSkills,
    -- captureBank no-ops unless the bank frame is open, so pairing it with the bag
    -- refresh harmlessly catches bank-bag contents settling after a bank visit.
    BAG_UPDATE_DELAYED = function() captureBags(); captureBank() end,
    BANKFRAME_OPENED = function()
        bankOpen = true
        captureBank()
        -- The main bank's slot contents stream in a frame or two AFTER the frame
        -- opens, so an open-time read can catch only the already-cached slots
        -- (missing most items). Re-capture shortly after so the full bank lands.
        if C_Timer and C_Timer.After then C_Timer.After(0.3, captureBank) end
    end,
    BANKFRAME_CLOSED = function() bankOpen = false end,
    PLAYERBANKSLOTS_CHANGED = captureBank,
    PLAYERBANKBAGSLOTS_CHANGED = captureBank,
    TRADE_SKILL_SHOW = captureRecipes,
    TRADE_SKILL_LIST_UPDATE = captureRecipes,
    CRAFT_SHOW = captureRecipes,
    CRAFT_UPDATE = captureRecipes,
    -- Own auctions (ADR 0048): gate capture on the AH being open; the owner list
    -- streams in and fires AUCTION_OWNED_LIST_UPDATE once loaded — capture then.
    -- Proactively REQUEST the owner list on open (GetOwnerAuctionItems) so capture
    -- doesn't depend on the player visiting the "Auctions" tab; otherwise a player
    -- who only browses leaves the owner list unqueried and we capture an empty list.
    -- Guarded + slightly delayed (the query can be throttled right at open).
    AUCTION_HOUSE_SHOW = function()
        ahOpen = true
        if not GetOwnerAuctionItems then return end
        local function requestOwn()
            if not (ahOpen and GetOwnerAuctionItems) then return end
            if CanSendAuctionQuery and not CanSendAuctionQuery() then return end
            GetOwnerAuctionItems()  -- fires AUCTION_OWNED_LIST_UPDATE -> captureAuctions
        end
        if C_Timer and C_Timer.After then C_Timer.After(0.5, requestOwn) else requestOwn() end
    end,
    AUCTION_HOUSE_CLOSED = function() ahOpen = false end,
    AUCTION_OWNED_LIST_UPDATE = captureAuctions,
    -- Inbox mail (ADR 0065): gate on a mailbox being open; CheckInbox() requests the
    -- list (fires MAIL_INBOX_UPDATE), then capture on that update + a short delay so the
    -- attachments stream in (bank-style). MAIL_CLOSED stops capturing.
    MAIL_SHOW = function()
        mailOpen = true
        if CheckInbox then CheckInbox() end
        captureMail()
        if C_Timer and C_Timer.After then C_Timer.After(0.3, captureMail) end
    end,
    MAIL_CLOSED = function() mailOpen = false end,
    MAIL_INBOX_UPDATE = captureMail,
    -- XP-gain ledger (ADR 0117): each XP grant (kill or exploration) appends to
    -- ["xp_gains"]; PLAYER_XP_UPDATE maintains the in-memory running total only.
    CHAT_MSG_COMBAT_XP_GAIN = captureXpGain,
    PLAYER_XP_UPDATE = onPlayerXpUpdate,
    -- Loot ledger (ADR 0070): every self loot/create line. captureLoot takes the
    -- message text, so the dispatch must forward the event's payload (below).
    CHAT_MSG_LOOT = captureLoot,
    -- Gather-method context (ADR 0070 amendment): a gathering spell completing just
    -- before loot is what tags it skinning/herbalism/mining/fishing vs a plain drop.
    UNIT_SPELLCAST_SUCCEEDED = noteSpellSucceeded,
    -- Quest completion (ADR 0096): the completed SET is captured synchronously on login
    -- (above); each QUEST_TURNED_IN forwards its questID/xpReward/moneyReward payload (via
    -- the OnEvent `...` dispatch, like loot) to append a dated turn-in.
    QUEST_TURNED_IN = appendQuestTurnin,
    -- Reputation (ADR 0100): standings refresh on UPDATE_FACTION (and the login seed).
    UPDATE_FACTION = captureReputation,
    -- Trade window (ADR 0107): read the counterparty on open, snapshot both sides at the
    -- both-accepted instant, commit only on the ERR_TRADE_COMPLETE confirmation. A
    -- cancel (TRADE_CLOSED without completion) records nothing; the next open resets it.
    TRADE_SHOW = function() tradePartner = UnitName("NPC"); pendingTrade = nil end,
    TRADE_ACCEPT_UPDATE = onTradeAccept,
    UI_INFO_MESSAGE = onTradeComplete,
    TRADE_CLOSED = function() tradePartner = nil end,  -- keep pendingTrade: completion fires alongside close
    -- Level-up ding (ADR 0112): synchronous PLAYER_LEVEL_UP capture — appends one entry to
    -- ["levelups"] with the Classic Era arg order (talentPts at arg4, stat deltas at args5–9).
    PLAYER_LEVEL_UP = onLevelUp,
    -- Spell-learn + trainer-spend (ADR 0113): LEARNED_SPELL_IN_TAB fires on every learn;
    -- TRAINER_SHOW/TRAINER_CLOSED bracket the trainer-spend money diff. The BuyTrainerService
    -- hook (installed above at file-load time) captures the service name into trainerPendingService.
    LEARNED_SPELL_IN_TAB = onSpellLearned,
    TRAINER_SHOW = onTrainerShow,
    TRAINER_CLOSED = onTrainerClosed,
    -- Death-event capture (ADR 0114): PLAYER_DEAD opens; PLAYER_ALIVE / PLAYER_UNGHOST close
    -- (whichever fires first — gotcha 2); PLAYER_LOGOUT flushes via closeDeathWith(nil) above.
    -- The always-on COMBAT_LOG_EVENT_UNFILTERED maintains the self-damage ring (see below).
    PLAYER_DEAD    = onPlayerDead,
    PLAYER_ALIVE   = function() closeDeathWith(time()) end,
    PLAYER_UNGHOST = function() closeDeathWith(time()) end,
    -- Dungeon runs (ADR 0108): the entering-world edge opens/closes runs; while a run is open
    -- the GROUP_ROSTER_UPDATE (dynamically-registered) refreshes the member set. Talents
    -- (login seed above) also refresh on each point spent / talent update.
    -- COMBAT_LOG_EVENT_UNFILTERED is now STATIC (always-on, ADR 0114) — no longer in DYNAMIC_EVENTS.
    PLAYER_ENTERING_WORLD = onEnteringWorld,
    COMBAT_LOG_EVENT_UNFILTERED = onCombatLogEvent,   -- STATIC: always-on (ADR 0114); fans out to ring + kill census
    GROUP_ROSTER_UPDATE = function() refreshRunRoster() end,  -- DYNAMIC: only while a run is open
    CHARACTER_POINTS_CHANGED = captureTalents,
    PLAYER_TALENT_UPDATE = captureTalents,   -- modern-core event; pcall-guarded registration if absent
}

-- `frame` is forward-declared in the dungeon section (the run state machine registers the
-- dynamic events on it); assign it here.
frame = CreateFrame("Frame")
for event in pairs(handlers) do
    -- pcall so an event THIS client doesn't know (API drift across Classic Era patches)
    -- is skipped rather than erroring out the whole file load — a dead QUEST_QUERY_COMPLETE
    -- registration silently bricked the addon (kept it at the prior schema) before this guard.
    -- DYNAMIC_EVENTS (roster, ADR 0108) are NOT registered here — the run state machine
    -- registers/unregisters them per run. COMBAT_LOG_EVENT_UNFILTERED is now STATIC (ADR 0114):
    -- it is NOT in DYNAMIC_EVENTS, so it IS registered here at load, world-wide.
    if not DYNAMIC_EVENTS[event] then pcall(frame.RegisterEvent, frame, event) end
end
-- Forward the event payload (…) to handlers. Most sections ignore it (their data is
-- pulled fresh from the API), but CHAT_MSG_LOOT (ADR 0070) needs the message text.
frame:SetScript("OnEvent", function(_, event, ...)
    local h = handlers[event]
    if h then h(...) end
end)

-- Money liveness heartbeat (ADR 0046): append the current balance on a ~15-min tick
-- even when unchanged, so a quiet session still leaves anchors (the net-worth series
-- isn't a long flat gap indistinguishable from "logged off"). force=true bypasses the
-- change-gate; the ring buffer caps the volume.
if C_Timer and C_Timer.NewTicker then
    C_Timer.NewTicker(MONEY_HEARTBEAT_SEC, function() appendMoney(true) end)
    -- Session liveness heartbeat (ADR 0080): append the carry-forward playtime even when
    -- nothing else fired, so a quiet session still densifies the playtime series. Uses the
    -- cached /played + elapsed (no RequestTimePlayed → no recurring "time played" chat spam).
    C_Timer.NewTicker(SESSION_HEARTBEAT_SEC, function() appendSession() end)
end
