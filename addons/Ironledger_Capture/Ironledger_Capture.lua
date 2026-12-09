-- Ironledger_Capture — a first-party WoW Classic Era addon (ADRs 0031/0036/0038).
--
-- `ns` is the addon's private namespace (ADR 0336 D10): the second vararg the client passes
-- every toc file. This file publishes the core helpers a ledger file (QuestLedger.lua, listed
-- after this file in the toc) needs: ns.entry, ns.guarded, ns.snapshotReputation,
-- ns.questTitle, ns.isSecret and ns.on.
local _, ns = ...

-- The one shared timer wrapper (ADR 0439): every C_Timer call in the addon goes through
-- these two, so a callback that errors fails alone (ns.guarded, looked up when it FIRES).
-- `ns.after(seconds, fn, ...)` returns true when scheduled, false (running nothing) when the
-- client has no C_Timer.After. `ns.ticker(seconds, fn)` returns the ticker handle, or nil.
ns.after = function(seconds, fn, ...)
    if not (C_Timer and C_Timer.After) then return false end
    local n, args = select("#", ...), { ... }
    C_Timer.After(seconds, function() ns.guarded(fn, unpack(args, 1, n)) end)
    return true
end
ns.ticker = function(seconds, fn)
    if not (C_Timer and C_Timer.NewTicker) then return nil end
    return C_Timer.NewTicker(seconds, function(handle) ns.guarded(fn, handle) end)
end

-- The one shared debounce (CLAUDE.md: a missing shared helper is never a licence for another
-- inline copy). `local arm = ns.debounce <seconds, fn>`: `arm()` schedules ONE `fn()` after
-- `seconds` via C_Timer.After; further arms before it fires coalesce; without C_Timer.After
-- `fn()` runs synchronously. `fn` runs through ns.guarded, looked up when it FIRES (guarded
-- is assigned later in this file). Extra arguments to arm are ignored. `arm.pending()` is
-- true between a scheduling arm and the timer firing.
ns.debounce = function(seconds, fn)
    local armed = false
    local function fire() armed = false; ns.guarded(fn) end
    local arm = {}
    arm.pending = function() return armed end
    return setmetatable(arm, { __call = function()
        if armed then return end
        if ns.after(seconds, fire) then armed = true else ns.guarded(fn) end
    end })
end
--
-- One job: snapshot THIS character's persistent state into an account-wide
-- SavedVariables table (`Ironledger_CaptureDB`), refreshed just by playing. It
-- started life as SkillsTracker (skills only, ADR 0031) and was generalized into a
-- single character-state snapshotter (ADR 0036): one addon, one install, one
-- capture frame, one SavedVariables table with a sub-table per FACET. New facets
-- are a `["v"]` bump, not a new addon.
--
-- Sections (each carries its OWN capture `ts`, because each refreshes on its own
-- events and the bank/recipes are only readable opportunistically):
--   ["skills"]  — professions + ranks            (ADR 0031; PLAYER_LOGIN + SKILL_LINES_CHANGED)
--   ["bags"]    — carried bags, numbered per client (ADR 0333: Era 0–4, Forever 0–5
--                 including its profession bag slot): qty by itemID + per-(bag,slot)
--                 layout (ADRs 0036/0099; PLAYER_LOGIN + BAG_UPDATE_DELAYED)
--   ["bank"]    — bank, numbered per client (ADR 0333: Era -1/5–11, Forever 6–14): qty
--                 by itemID + per-(bag,slot) layout (ADRs 0036/0099; only while the bank
--                 frame is open)
--   ["recipes"] — learned recipes per profession  (ADR 0038; only while a profession window is open;
--                 ADR 0443: each read is MERGED by name into the stored list, a window that is not
--                 the character's own writes nothing, and a profession dropped from ["skills"] is cleared)
--   ["money"]   — liquid gold (copper) over time   (ADR 0046; login/logout + debounced change + heartbeat)
--   ["auctions"]— my own open auctions             (ADR 0048; only while the AH owner list is loaded)
--   ["bids"]    — auctions I have an active BID on   (ADR 0175; only while the AH bidder list is loaded)
--   ["auctionEndings"]— my auctions that VANISHED from the owner list, with the price
--                 they last carried (ADR 0288; diffed against the prior owner snapshot)
--   ["unavailable"] — facets this client cannot capture, {facetKey = {missing names}} (ADR 0353; every refresh, wholesale)
--   ["gear"]    — what each character is wearing     (ADR 0049; PLAYER_LOGIN + PLAYER_EQUIPMENT_CHANGED)
--   ["mail"]    — uncollected inbox mail            (ADR 0065; only while a mailbox is open)
--   ["loot"]    — crafted items only (create rows)    (ADRs 0070/0160; CHAT_MSG_LOOT "You create:", append-only)
--   ["session"] — playtime/level/XP + resting location (ADRs 0080/0097; login/logout + heartbeat, append-only)
--   ["repairs"] — vendor repair-cost ledger           (ADR 0080; merchant GetRepairAllCost diff, append-only)
--   ["quests"]  — completed-quest set only (backfill)   (ADRs 0096/0160; GetAllCompletedQuestIDs on login)
--   ["reputation"] — faction standings (latest-wins)  (ADR 0100; PLAYER_LOGIN + UPDATE_FACTION)
--   ["trades"]  — completed face-to-face trades        (ADR 0107; TRADE_ACCEPT_UPDATE snapshot + ERR_TRADE_COMPLETE commit, append-only)
--   ["dungeons"]— completed instance runs               (ADR 0108; PLAYER_ENTERING_WORLD open/close edge; per-run combat-log kill census + group roster, append-only)
--   ["openRun"] — write-through open-run scratch slot (latest-wins, sibling of ["dungeons"]) (ADR 0136; mirrors the live in-memory run synchronously on open/roster-refresh/kill-census so a crash/reload/disconnect before the normal close edge is recoverable at the NEXT PLAYER_LOGIN — same instance -> restore into memory and keep the slot; elsewhere -> commit as a ["dungeons"] row with `leftTs` omitted (NULL close) and clear the slot; cleared on every normal close too)
--   ["talents"] — talent allocation (played-role source) (ADR 0108; PLAYER_LOGIN + CHARACTER_POINTS_CHANGED + PLAYER_TALENT_UPDATE, latest-wins; ADR 0115 adds a `gold` field stamped at write time; ADR 0356 adds TRAIT_CONFIG_UPDATED + TRAIT_CONFIG_LIST_UPDATED + ACTIVE_COMBAT_CONFIG_CHANGED and a trait-tree arm: {ts, gold, activeSpecGroup, specGroups={{specGroup, fingerprint, tabs={{name, spent, traitGroupId, talents={{name, rank, max, nodeId, entryId, definitionId, spellId}}}}}}}, the legacy arm {ts, gold, tabs, fingerprint}; a not-ready/staged/unreadable read writes nothing)
--   ["talentBuilds"] — append-only build store keyed by the D13 fingerprint            (ADR 0356 D14; {fingerprint, arm="T"|"E", firstSeen, lastSeen, ranks}; never pruned; ranks are the allocation that defines the fingerprint)
--   ["levelups"]— level-up ding ledger                  (ADR 0112; PLAYER_LEVEL_UP; ts/lvl/played/location/stat-deltas/talentPts, append-only)
--   ["spellLearns"]— spell/ability learn ledger          (ADR 0113; LEARNED_SPELL_IN_SKILL_LINE; ts/spellId/name/rank/source, append-only)
--   ["trainerSpend"]— RETIRED, no longer written         (ADR 0158: Journalator's TrainingCosts is the canonical training-spend source. The TRAINER_SHOW/TRAINER_CLOSED bracket survives only to stamp ["spellLearns"] source="trainer"; rows written before 0158 may still sit in older saved files)
--   ["xp_gains"]  — XP-grant event ledger                (ADR 0117; CHAT_MSG_COMBAT_XP_GAIN; ts/amount/restedBonus/restedRule/source/mob, append-only; ADR 0579: a kill's restedBonus is half the rested pool's fall across the kill (GetXPExhaustion at the chat line vs the next PLAYER_XP_UPDATE), restedRule = 1 marks a pool-read row, absent = unknown; the chat's rested suffix is no longer read; ADR 0281 D1/D2/D3 adds the unnamed party-kill shape, deferred behind a QUEST_TURNED_IN suppression window, source='kill'/mob=''; ADR 0444 books the bar-ledger remainder the chat never labelled as source='unattributed' (negative: 'overcount'), and a multi-level movement as an amount-less span row carrying fromLevel/fromXp/fromMax/toLevel/toXp/labelled)
--   ["xpBar"]     — last valid XP-bar reading (latest-wins)            (ADR 0444; { level, xp, max } from UnitLevel/UnitXP/UnitXPMax at PLAYER_LOGIN + every PLAYER_XP_UPDATE; the baseline the next session reconciles against; never written for an invalid read (max 0/nil))
--   ["deaths"]    — death-event ledger                   (ADR 0114; PLAYER_DEAD open + PLAYER_ALIVE/PLAYER_UNGHOST close at the first event with the character alive again (ADR 0383: rezTs, plus releaseTs when released, rezRule = 1) + PLAYER_LOGOUT flush; always-on self-damage ring, or on a client with no combat log the death recap's first entry by GUID (ADR 0355); ts/level/zone/subzone/x/y/mapid/killerGuid/killerName/spellId/spellName/releaseTs/rezTs/rezRule, append-only)
--   ["equipmentSets"]  — saved equipment sets (latest-wins)      (ADR 0359; C_EquipmentSet read 6 s after the session's first PLAYER_ENTERING_WORLD, then EQUIPMENT_SETS_CHANGED + EQUIPMENT_SWAP_FINISHED + PLAYER_EQUIPMENT_CHANGED; {ts, canUse, equipped={set, since}, lastSwap={set, since}, sets={{set, since, name, icon, assignedSpec, numLost, present, equipped, items, ignored}}}, every generation kept, a set is identified by its id plus `since`)
--   ["equipmentSwaps"] — equipment-set swap ledger               (ADR 0359; EQUIPMENT_SWAP_FINISHED; ts/set/since/ok/build, append-only, uncapped)
--   a nested ["loadout"] stamp {build, set, setSince} rides each ["deaths"] entry (PLAYER_DEAD) and each kill ["xp_gains"] entry (ADR 0359 D5)
--   ["world_kills"]— open-world mob-kill census (flat dict keyed by "npcID:zoneID") (ADR 0119; PARTY_KILL outside a dungeon run, player/pet source only; {npc,name,zone,n,firstTs,lastTs}, cap-bounded; uses PARTY_KILL not UNIT_DIED because Era UNIT_DIED carries no source; ADR 0355: on a client with no combat log (Forever) a UNIT_DIED victim credited by a player PARTY_KILL or a kill XP line within 1 s)
--   ["lootCoords"] — loot coordinate-context stream (ADR 0118; CHAT_MSG_LOOT self "loot" lines, open-world only; {ts, x, y, mapid}, coalesced ≤1/sec, append-only)
--   ["consumables"]— consumable-use ledger                   (ADR 0122, trigger rewritten by ADR 0352; UNIT_SPELLCAST_SUCCEEDED from player, spellId→candidate-list cache-hit, a shared spell resolved by which candidate's bag count fell at the next BAG_UPDATE_DELAYED; {ts, itemId, itemName, spellId}, ring capped CONSUMABLE_BUFFER_CAP, append-only)
--   ["destroyed"] — item-destroy event ledger                (ADR 0125/0268 D2; stashed on DELETE_ITEM_CONFIRM, committed on the DeleteCursorItem hook; {ts, itemId, name, qty}, ring capped DESTROY_BUFFER_CAP, append-only)
--   ["bankAlt"]   — the bank-alt mark                          (ADR 0557; the setup window's "Bank alt" checkbox and /chartracker setup; {ts, on}, latest-wins, written only on a change)
--   ["main"]      — the main mark                              (ADR 0637; the setup window's "Main" checkbox; {ts, on}, latest-wins, written on every click)
--   ["crafts"]    — craft-cast ledger, spell id keyed          (ADR 0121/0268 D1; UNIT_SPELLCAST_SUCCEEDED from player; {ts, spellId, profession} — profession read live, spellId resolved against the seeded craft_spell map by INGEST, not the addon; ring capped CRAFT_BUFFER_CAP, append-only; v50 PLAYER_LOGIN prunes pre-0268 poisoned entries)
--   ["groupSessions"]— world group-formation episode ledger    (ADR 0128; always-on GROUP_ROSTER_UPDATE, open-world only (not in any instance); {startTs, endTs, zone, members=[{guid,name,class,level,self}]}, ring capped GROUP_SESSION_CAP, append-only)
--   ["skill_events"]— per-point skill-up event stream            (ADR 0116; CHAT_MSG_SKILL primary + SKILL_LINES_CHANGED diff safety net; {ts, skill, level}, ring capped SKILL_EVENT_CAP, append-only)
--   ["flightpoints"]— known flight-point set (latest-wins, accumulate-by-name MAP)  (ADR 0127; TAXIMAP_OPENED, merge-accumulate — never cleared; taxi SPEND is intentionally NOT captured here, it is canonical in Journalator's journal_taxi, ADR 0158)
--   ["mailReceived"]— received-mail item-inflow ledger              (ADR 0129/0243/0399/0404; TakeInboxItem/AutoLootMailItem post-hooks arm a pending collection and the carried-bag count rise at BAG_UPDATE_DELAYED commits it (oldest first, against a per-item baseline), an entry older than ns.LEDGER_WINDOW_SEC/PLAYER_LOGOUT/MAIL_FAILED(itemID) drops it, MAIL_CLOSED and MAIL_INBOX_UPDATE neither commit nor drop; {ts, sender, itemId, name, qty, subject, daysLeft, wasRead}, ring capped MAIL_RECEIVED_CAP, append-only)
--   ["mailMoney"]— received-mail cash-receipt ledger                 (ADR 0202/0404; TakeInboxMoney and AutoLootMailItem post-hooks arm a pending receipt that a PLAYER_MONEY rise equal to its money, or to the sum of a coalesced consecutive run of receipts, books it (ns.newBalanceQueue, ADR 0408); {ts, sender, money, subject, cod, daysLeft, wasRead}, ring capped MAIL_MONEY_CAP, append-only)
--   ["respecs"]      — talent-respec history (abandoned build + cost)  (ADR 0115; ADR 0356 D6/R2: one entry per REGRESSED SPEC GROUP carrying `specGroup`, moneyAfter re-read at the first PLAYER_MONEY within 2 s of detection; fires INSIDE the CHARACTER_POINTS_CHANGED/PLAYER_TALENT_UPDATE handler, BEFORE the ["talents"] latest-wins overwrite, whenever total spent points regress; {ts, moneyBefore, moneyAfter, priorBuild={tabs={…}}}, unbounded-enough ring — respec_index is a STABLE position, never renumbered, append-only)
--   ["guild"]        — own guild affiliation (latest-wins)             (ADR 0123; always-on PLAYER_GUILD_UPDATE + PLAYER_LOGIN call GuildRoster(), snapshotted in GUILD_ROSTER_UPDATE; {ts, guildName, rankName, rankIndex}, nil-safe: unguilded writes no block)
--   ["guildRoster"]  — full guild-roster snapshot (latest-wins)        (ADR 0123; written in the SAME GUILD_ROSTER_UPDATE callback; array of {name, rankName, rankIndex, level, classStr, lastOnline}, overwrites the prior snapshot each flush; roster API calls pcall-guarded)
--   ["zone_visits"]  — zone/subzone transition log (movement trail)      (ADR 0120; ZONE_CHANGED_NEW_AREA + ZONE_CHANGED + ZONE_CHANGED_INDOORS + ZONE_CHANGED_SUBZONE; {ts, zone, subzone, mapid, x, y} via currentLocation(), ring capped ZONE_VISIT_CAP, append-only)
--   ["pvpKills"]     — honor-kill event ledger (append-only)              (ADR 0124; CHAT_MSG_COMBAT_HONOR_GAIN, parsed from the combat-log message; {ts, victim, victimRank, honor}, ring capped PVP_KILL_CAP, append-only)
--   ["pvpStanding"]  — rank/honor standing snapshot (latest-wins)         (ADR 0124; PLAYER_LOGIN + HONOR_XP_UPDATE, fallback PLAYER_ENTERING_WORLD; {ts, rank, rankName, rankProgress, honorThisWeek, honorLastWeek, honorCurrency, kills, killsToday, killsYesterday}; all Era honor API reads pcall-guarded — a missing/erroring core rank read skips the write without clobbering a prior snapshot; ADR 0357: on Forever the row is read from C_MajorFactions.GetMajorFactionProgressionInfo(2800) and carries {ts, rank, rankName, rankPoints, rankPointsNeeded, weekRankCap, seasonRankCap, season, kills, killsToday, killsYesterday} with no honor keys; also refreshed on UPDATE_FACTION once PLAYER_LOGIN has fired)
--   ["bgResults"]    — battleground result ledger (append-only)          (ADR 0124; UPDATE_BATTLEFIELD_SCORE at confirmed BG end (GetBattlefieldWinner() ~= nil); {ts, map, win, objectives, honorEarned, kills, deaths, healingDone, damageDone}, ring capped BG_RESULT_CAP, append-only)
--   ["stats"]        — resolved stat-sheet snapshot (latest-wins)          (ADR 0126, corrected by ADR 0300; DEBOUNCED — a single shared one-shot ~0.5s timer collapses PLAYER_LOGIN/PLAYER_EQUIPMENT_CHANGED/UNIT_STATS/COMBAT_RATING_UPDATE bursts into one settled write; {ts, str, agi, sta, int, spi, ap, rap, meleeCritPct, rangedCritPct, meleeHitPct, spellHitPct, defense, dodgePct, parryPct, blockPct, armor, fireRes, frostRes, arcaneRes, shadowRes, natureRes, hpMax, manaMax, schools = { [1..7] = {sp=, critPct=} }, degraded = { accessor names that pcall-failed this capture }}, wholesale overwrite, no ring; reads through the real Classic Era 1.15.9 accessors — GetCritChance/GetRangedCritChance/GetHitModifier/GetSpellHitModifier/GetDodgeChance/GetParryChance/GetBlockChance/GetSpellBonusDamage(school)/GetSpellCritChance(school) — never the TBC+ combat-rating or pre-8.0 unit accessors)
--   ["weapon_skills"] — weapon-proficiency training + ranks (latest-wins)   (ADR 0169; PLAYER_LOGIN + SKILL_LINES_CHANGED, same one-walk header expansion as ["skills"]; { [weaponType] = {rank=, max=} }, sibling facet — extends, not replaces, ["skills"])
--   ["questlog"]     — active quest log snapshot (latest-wins)               (ADR 0211; DEBOUNCED — a single shared one-shot ~1s timer collapses PLAYER_LOGIN/PLAYER_ENTERING_WORLD/QUEST_ACCEPTED/QUEST_REMOVED/QUEST_LOG_UPDATE/UNIT_QUEST_LOG_CHANGED(player) bursts into one settled write; { captured=bool, ts=, quests = { [questID] = {title=, level=, frequency=, complete=bool, failed=bool, objectives = { {text=, type=, fulfilled=, required=, finished=bool}, … }}, … } }, wholesale overwrite; arm chosen by existence per capture (ADR 0350): C_QuestLog.GetNumQuestLogEntries/GetInfo/IsComplete/IsFailed/GetQuestObjectives on Forever, else the legacy GetNumQuestLogEntries/GetQuestLogTitle + C_QuestLog.GetQuestObjectives on Era; header rows set zone and are skipped; sibling of ["quests"] — the lifetime completed SET — not nested under it)
--   ["actionbars"]   — action-bar slot contents (latest-wins)                  (ADR 0260, extended by ADR 0334 D1/D2; DEBOUNCED — shares ONE one-shot timer with ["uiframes"] (amendment A1), same `ts`; PLAYER_LOGIN/ACTIONBAR_SLOT_CHANGED/UPDATE_MACROS/UPDATE_BINDINGS; { ts=, bars = { [barName] = {first=, n=} }, slots = { [slot] = {t=, id=, name=, rank=, icon=, link=, body=, key=, keyShort=, keyText=, tooltip=} } } — bars lists every WALKED bar frame (main bar + MultiBarBottomLeft/BottomRight/Right/Left/5/6/7, the main bar resolving to the FIRST of MainMenuBar/MainActionBar that exists — D1), slots carries OCCUPIED slots only over 1..120 PLUS every slot a walked button's `.action` names (D2, no second ceiling constant); bar->{first,n} DERIVED from real button frames (D3), never a hardcoded slot-range; name/rank/icon/link resolved through the shared spellInfoByID/itemInfoByID helpers, modern C_Spell/C_Item preferred over legacy — ADR 0334 D3)
--   ["uiframes"]     — resolved action-bar/button geometry (latest-wins)       (ADR 0260; DEBOUNCED on the SAME shared timer as ["actionbars"] (amendment A1); PLAYER_LOGIN/PLAYER_LOGOUT/UI_SCALE_CHANGED/DISPLAY_SIZE_CHANGED (amendment A3, supersedes the original Edit-Mode-exit trigger); { ts=, screen={w=,h=,scale=}, bars = { [barName] = {shown=, scale=, rect={l,b,w,h}} }, buttons = { [slot] = {l,b,w,h} }, systems = { {system=, systemIndex=, part=, name=, shown=, scale=, rect={l,b,w,h}} ... } } — every walked button gets a rect, occupied or not (D6/amendment A2); `systems` (ADR 0587 D4) is every Edit Mode registered frame in registry order, rewritten whole each pass and omitted when the walk cannot complete)
--   ["editmode"]     — Edit Mode layout metadata (latest-wins)                 (ADR 0260, re-read FLAT by ADR 0334 D4-D6; independent clock — PLAYER_LOGIN + EDIT_MODE_LAYOUTS_UPDATED ONLY, never polled (D8); every C_EditMode read pcall-guarded behind an existence check; { ts=, activeLayout=, presetCount= (KEY ABSENT when the preset manager is absent/errors), activePreset={name=,type=} (ONLY when activeLayout indexes a known preset), layouts = { [i] = {name=, type=, exportString=(ADR 0417: the client's share string from C_EditMode.ConvertLayoutInfoToString, pcall per layout, ABSENT unless a non-empty string), systems = { [j] = {system=, systemIndex=(nil for a single-instance system), systemName=(reverse Enum.EditModeSystem lookup, absent if unknown), isInDefaultPosition=} } } } — `anchorInfo`/`settings` are NEVER emitted; OMITTED ENTIRELY — never partial — when C_EditMode is absent, lacks a `layouts` key, or a read errors; an explicit EMPTY `layouts` still writes the section)
--   ["charters"]     — guild/arena charter petition encounters (append-only)        (ADR 0312; PETITION_SHOW opens an in-memory pending record from GetPetitionInfo(), a SignPetition hooksecurefunc stamps signedTs (first stamp wins), PETITION_CLOSED/PLAYER_LOGOUT commits; identity-keyed re-show refreshes in place; {shownTs, signedTs, petitionType, title, originator, isOriginator, minSigs, maxSigs}, ring capped CHARTER_BUFFER_CAP, append-only; NO persisted scratch slot -- a hard disconnect loses the pending record, unlike ["openRun"])
--   ["durability"]   — item durability snapshot (latest-wins)                        (ADR 0391; written by Durability.lua; GetInventoryItemDurability over the worn slots and C_Container.GetContainerItemDurability over the carried bags, read on a debounced settle after UPDATE_INVENTORY_DURABILITY/UPDATE_INVENTORY_ALERTS/PLAYER_EQUIPMENT_CHANGED/BAG_UPDATE_DELAYED; {ts, repairDisabled?, worn={[invSlot]={item,cur,max,cost?}}, carried?={{bag,slot,item,cur,max,cost?}}, alerts?={[alertIndex]=1|2}})
--   ["durabilityLog"] — worn durability history (append-only ring, change-deduped)   (ADR 0391; {ts, worn={[invSlot]={item,cur,max}}}, one row per settled read whose worn vector differs from the last, capped ns.DURABILITY_LOG_CAP; a death carries durBefore/durAfter/durMax)
--   ["hearth"]       — hearthstone cooldown (latest-wins)                           (ADR 0393; written by Hearthstone.lua; C_Container.GetItemCooldown(6948) read on BAG_UPDATE_COOLDOWN and HEARTHSTONE_BOUND only, stored as an ABSOLUTE ready time; {ts, item, ready? (absent = ready or on hold), duration, enabled, bind?}, rewritten only when ready (>1 s), enabled or bind differs from the stored section)
--
--   ["questTurnIns"] — quest turn-in ledger (append-only)                (ADR 0336; written by QuestLedger.lua, ONLY while the global `Journalator` is nil; QUEST_TURNED_IN opens a record, QUEST_LOOT_RECEIVED rewards join it by questID, a QUEST_COMPLETE reputation baseline is diffed at a ~1s settle; {ts, questId, questName, xp, money, mapId, rewards={{itemId, qty}}, rep={{factionId, change}} | ABSENT = unknown}, ring capped QUEST_TURNIN_CAP, append-only)
--   ["taxiLedger"]   — flight ledger (append-only)                       (ADR 0336; written by TaxiLedger.lua, ONLY while the global `Journalator` is nil; a TakeTaxiNode post-hook reads the flight and a PLAYER_CONTROL_LOST within TAXI_TAKEOFF_WINDOW_SEC commits it: {ts, origin?, target, copper?, originNodeId?, targetNodeId?, mapId?, zone?}, ring capped TAXI_LEDGER_CAP)
--   ["repairLedger"] — repair ledger (append-only)                      (ADR 0336; written by RepairLedger.lua, ONLY while the global `Journalator` is nil; a RepairAllItems post-hook reads the cost and balance and a PLAYER_MONEY fall within REPAIR_COMMIT_WINDOW_SEC commits it: {ts, copper, npcId?}, copper is the hook cost never the money delta, npcId from the Creature GUID seen at MERCHANT_SHOW, ring capped REPAIR_LEDGER_CAP)
--   ["trainerLedger"] — trainer ledger (append-only)                    (ADR 0336; written by TrainerLedger.lua, ONLY while the global `Journalator` is nil; a BuyTrainerService post-hook reads the service, cost, skill line, trainer GUID and balance; a free service commits at once, a paid one is queued and committed by a PLAYER_MONEY fall within TRAINER_WINDOW_SEC: {ts, service, profession?, copper, npcId?}, copper is the hook cost never the money delta, ring capped TRAINER_LEDGER_CAP)
--   ["trainerRecipes"] — a profession trainer's recipes (ROOT-level, account-wide, keyed by spell id, latest read wins)  (ADR 0578; written by TrainerCatalog.lua on TRAINER_SHOW/TRAINER_UPDATE while IsTradeskillTrainer() is true, whether or not Journalator is loaded; the spell id is C_TooltipInfo.GetTrainerService(i).id when its type is Enum.TooltipDataType.Spell; {cost, skill?, level?, npcId?, ts, by}, by is the reading character's "<realm>.<name>"; a read replaces the whole entry, nothing is ever removed)
--   ["tradeLedger"]  — trades ledger (append-only)                      (ADR 0366; written by TradeLedger.lua, ONLY while the global `Journalator` is nil; TRADE_SHOW starts a snapshot of the partner (Player- GUID, full name) and both sides, and UI_INFO_MESSAGE 251 commits the reading taken at the last TRADE_ACCEPT_UPDATE (else the latest non-empty readings): {ts, partner?, partnerGuid?, moneyOut?, moneyIn?, items?={{side, itemId, qty}}}, ring capped TRADE_LEDGER_CAP)
--   ["vendorLedger"] — vendor ledger (append-only)                      (ADR 0337; written by VendorLedger.lua, ONLY while the global `Journalator` is nil; BuyMerchantItem / BuybackItem / C_Container.UseContainerItem (merchant open) / C_MerchantFrame.SellAllJunkItems post-hooks queue a pending element and a PLAYER_MONEY change whose signed amount equals it, or that equals the sum of a coalesced consecutive run of them (ADR 0408), within ns.LEDGER_WINDOW_SEC, books it: {ts, kind = "sale"|"buy", itemId, name?, count, copper}, copper is the hook's amount never the money delta, ring capped VENDOR_LEDGER_CAP)
--   ["mailSentLedger"] — sent-mail ledger (append-only)                 (ADR 0337 D8; written by MailSentLedger.lua, ONLY while the global `Journalator` is nil; a SendMail post-hook reads the recipient, subject, money, COD, price and the GetSendMailItem slots 1..ATTACHMENTS_MAX_SEND into ONE pending send (a later hook replaces it) and MAIL_SEND_SUCCESS within MAIL_SENT_COMMIT_WINDOW_SEC books it, MAIL_FAILED / PLAYER_LOGOUT drop it: {ts, recipient, subject?, money, cod, postage, items?={{itemId, qty}}}, postage is price less money, the sender is the owning character, ring capped MAIL_SENT_LEDGER_CAP)
--   ["auctionLedger"] — auction ledger (append-only)                  (ADR 0337; written by AuctionLedger.lua, ONLY while the global `Journalator` is nil; C_AuctionHouse.PostItem / PostCommodity / CancelAuction post-hooks queue pending actions in call order, AUCTION_HOUSE_AUCTION_CREATED books the oldest pending post, AUCTION_CANCELED the oldest pending cancel (within AUCTION_WINDOW_SEC), AUCTION_HOUSE_SHOW_ERROR drops the oldest action, PLAYER_LOGOUT empties them; a PLAYER_MONEY fall within the window, with exactly one written post awaiting, sets that row's deposit; a purchase is recorded when bought (ADR 0451: a C_AuctionHouse.PlaceBid at the auction's buyout, booked by AUCTION_HOUSE_PURCHASE_COMPLETED with the same auction id; or Start/ConfirmCommoditiesPurchase priced by COMMODITY_PRICE_UPDATED and written at COMMODITY_PURCHASE_SUCCEEDED) and a buyer-invoice mail writes nothing; an invoice-less, money 0, COD 0, not-returned, one-attachment one is an expiry candidate (ADR 0398; matched to its posting at ingest); AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION type 4 is a sale notification, and a seller-invoice cash receipt confirmed through ns.RegisterMailMoneyCollected (ADR 0404, ADR 0389; paired with its notification at ingest): {kind = "post", ts, auctionId, itemId, name?, qty, buyout, duration, deposit?, link?} | {kind = "cancel", ts, auctionId, itemId, name?, qty} | {kind = "purchase", ts, itemId, name?, qty, paid, counterparty?, link?} | {kind = "expired", ts, daysLeft, itemId, name?, qty} | {kind = "sold", ts, auctionId} | {kind = "seller", ts, daysLeft, name?, qty, total, deposit, cut, counterparty?}, ring capped AUCTION_LEDGER_CAP)
--   ["lootLedger"]   — loot ledger (append-only)                         (ADR 0336; written by LootLedger.lua, ONLY while the global `Journalator` is nil; a window runs LOOT_OPENED..first LOOT_CLOSED, slots snapshotted at open and marked taken by LOOT_SLOT_CLEARED; one row per source GUID with a taken item or coin; a slot a running group roll claims (START_LOOT_ROLL, matched by item id) is left out of its window and held until LOOT_ROLLS_COMPLETE, booked as its own row only when the LOOT_ITEM_ROLL_WON kept before that completion is for its item (ADR 0430; a won roll with no claimed slot books a sourceless row): {ts, sourceType = "npc"|"world"|"item" | ABSENT, npcId?, objectId?, mapId?, money?, items={{itemId?, qty}}}, ring capped LOOT_LEDGER_CAP, never a sourceName)
--   ["pets"]        — a Warlock's demons and a Hunter's pets (latest-wins)  (ADR 0394, ADR 0397; written by Pets.lua; {activeKey?, stableSlots? (Hunter: GetNumStableSlots), pets = { ["family:<id>"] (Warlock) | ["petNumber:<n>"] (Hunter, the slot 1 PetInfo.petNumber) = {kind, key, familyName, creatureId?, name, level, hpMax, powerMax, powerType, firstSeen, lastSeen, spells = {{spellId, actionId, name, subName, passive}} (a stabled pet's: {spellId} from petAbilities), bar = { [1..10] = {} | {name, isToken?, spellId?, autoCastAllowed, autoCastEnabled} }, stats = {armor, apBase, apPos, apNeg, dmgMin, dmgMax, dmgSpeed, spellPower, meleeHit, spellHit, meleeHaste, spellHaste, res = { [2..6] = n }, degraded}, Hunter only: stableSlot (1..3, the slot a walk answered), hunter = {loyaltyName?, loyaltyLevel, happiness, damagePct, loyaltyRate, xp, xpNeeded, trainingTotal, trainingUsed, diet = {food types}} (a stabled pet's: loyaltyLevel, happiness, xp, xpNeeded only)} }}; one debounced read on UNIT_PET/PET_BAR_UPDATE/SPELLS_CHANGED and friends, plus UNIT_PET_EXPERIENCE/PET_STABLE_SHOW/PET_STABLE_UPDATE for a Hunter, which also walks C_StableInfo.GetStablePetInfo(1..3); pet crit is never captured, the client's pet sheet shows the player's)
--
--   ["legacyPoints"]    — ROOT (account-wide), the Legacy System's account points reading (append-only)   (ADR 0375; written by Legacy.lua, Forever only -- D1 arm: Constants.LegacyConsts + C_Traits.GetConfigIDByTreeID both exist; one row whenever the (earned, outOf, cap) triple changes, read at PLAYER_LOGIN, the filtered TRAIT_CONFIG_UPDATED and every settled challenge walk; {ts, earned, outOf, cap, currencyId, factionId, realm, name} -- realm/name is the OBSERVING character; ring capped LEGACY_POINTS_CAP, append-only)
--   ["legacyBuild"]     — per character, the Legacy System's committed trait-tree spend (latest-wins)      (ADR 0375/0380; written by Legacy.lua; ids read fresh from Constants.LegacyConsts each capture; withheld whole (prior kept) on any missing id, a nil/disagreeing per-tree config, staged (uncommitted) changes, or a tree with no nodes; {ts, ids={professions,adventure,progression,currency,faction}, config, pool={quantity,maxQuantity,spent} (one shared pool, read once), trees={[treeId]={nodes=ns.readTraitNodes(config,treeId), states={[nodeId]={activeRank,currentRank,ranksPurchased,ranksIncreased,maxRanks,canPurchaseRank,isAvailable,meetsEdgeRequirements,isVisible,isDisplayError,isCascadeRepurchasable,cost?=[{id,amount},...]}} (ADR 0380 D3 -- EVERY node C_Traits.GetTreeNodes answers, not only taken ones; a node whose GetNodeInfo fails/is secret is omitted, an unreadable GetNodeCost omits only that node's cost), hideSingleRankNumbers?=<bool from C_Traits.GetTreeInfo> (absent on an unreadable GetTreeInfo)}}} -- a tree's own spend is DERIVED from its nodes' ranks, never stored as a second figure; wholesale overwrite)
--   ["legacyChallenges"]— PER CHARACTER (chars[<realm>.<name>]; ADR 0418 moved it off the root), that character's Legacy Challenge PROGRESS (latest-wins)    (ADR 0375, cut to progress by ADR 0382 D10; written by Legacy.lua; also earnedBy? (14th GetAchievementInfo return, non-empty string only); the generic, un-gated achievement API (GetCategoryList/GetAchievementInfo/GetAchievementCriteriaInfo), read under pcall per call -- an empty/nil category list is "not loaded yet", writes nothing; refreshed on RECEIVED_ACHIEVEMENT_LIST/ACHIEVEMENT_EARNED/CRITERIA_UPDATE through ONE shared debounce (LEGACY_CHALLENGE_DEBOUNCE_SEC), which also re-reads ["legacyPoints"]; {ts, challenges={[achievementId]={completed,month?,day?,year?,wasEarnedByMe,criteria={[n]={completed,quantity,text?,asset?}}}}} -- text (1st return, non-empty string) and asset (8th, number) since ADR 0431, kept per faction at ingest -- criteria by the client's 1-based ordinal, the order Ironledger_Walk's definitions walk records; the definitions (name, description, icon, points, category, objective texts) are Ironledger_Walk's legacy_challenges walk; a duplicate achievement id across categories keeps the LATER category's row; wholesale overwrite)
--
-- ["money"], ["loot"], ["session"], ["repairs"], ["trades"], ["dungeons"], ["levelups"],
-- ["spellLearns"], ["xp_gains"], ["deaths"], ["consumables"], ["destroyed"],
-- ["crafts"], ["groupSessions"], ["skill_events"], ["mailReceived"], ["mailMoney"], ["respecs"],
-- ["auctionEndings"], ["charters"], ["questTurnIns"], ["lootLedger"],
-- ["zone_visits"], ["pvpKills"], and ["bgResults"] are the append-only sections: an ARRAY of samples/events, not a
-- latest-wins overwrite like the others. ["money"] ({ ts=, copper= }) is the facet
-- where a time series is the point (net-worth-over-time; a coarse cross-check on
-- Journalator realized P&L, ADR 0033). ["loot"] ({ ts=, id=, qty=, src='create', m='craft' })
-- is the craft-production ledger (ADR 0070, narrowed by ADR 0160): only "You create: …" lines
-- are captured; gathered/looted inflow is canonical in Journalator journal_loot. Bounded ring
-- buffer (oldest dropped past a cap), since the Python ingest is read-only on this file.
--
-- The Python side parses this one file into the SQLite system of record (ADR 0003)
-- via decoupled ingests that own disjoint sub-tables and disjoint output tables:
-- ironledger/ingest_skills.py (["skills"] -> character/character_skill),
-- ironledger/ingest_inventory.py (["bags"]/["bank"] -> character_inventory),
-- ironledger/ingest_recipes.py (["recipes"] -> character_recipe),
-- ironledger/ingest_money.py (["money"] -> character_money),
-- ironledger/ingest_auctions.py (["auctions"] -> character_auction),
-- ironledger/ingest_bids.py (["bids"] -> character_bid, ADR 0175: self-bid suppression),
-- ironledger/ingest_auction_endings.py (["auctionEndings"] -> character_auction_ending,
--   ADR 0288: the price an expiry/cancellation ended at),
-- ironledger/ingest_gear.py (["gear"] -> character_gear),
-- ironledger/ingest_mail_inbox.py (["mail"] -> character_mail),
-- ironledger/ingest_loot.py (["loot"] -> character_loot),
-- ironledger/ingest_session.py (["session"] -> character_session),
-- ironledger/ingest_repairs.py (["repairs"] -> character_repair),
-- ironledger/ingest_quests.py (["quests"] -> character_quest),
-- ironledger/ingest_reputation.py (["reputation"] -> character_reputation),
-- ironledger/ingest_trades.py (["trades"] -> character_trade/character_trade_item),
-- ironledger/ingest_dungeon.py (["dungeons"] -> character_dungeon/_member/_kill),
-- ironledger/ingest_talents.py (["talents"] -> character_talent/_rank),
-- ironledger/ingest_levelup.py (["levelups"] -> character_levelup),
-- ironledger/ingest_training.py (["spellLearns"]/["trainerSpend"] -> character_spell_learn/character_training_spend),
-- ironledger/ingest_xp.py (["xp_gains"] -> character_xp),
-- ironledger/ingest_death.py (["deaths"] -> character_death),
-- ironledger/ingest_equipment_sets.py (["equipmentSets"] -> character_equipment_set/_item/character_loadout, ADR 0359),
-- ironledger/ingest_equipment_swaps.py (["equipmentSwaps"] -> character_equipment_swap, ADR 0359).
-- ironledger/ingest_consumables.py (["consumables"] -> character_consumable_use),
-- ironledger/ingest_craft.py (["crafts"] -> character_craft/character_craft_reagent),
-- ironledger/ingest_group.py (["groupSessions"] -> character_group_session/character_group_member),
-- ironledger/ingest_skill_events.py (["skill_events"] -> character_skill_event).
-- ironledger/ingest_flightpoints.py (["flightpoints"] -> character_flightpoint).
-- ironledger/ingest_mail_received.py (["mailReceived"] -> character_mail_received_item).
-- ironledger/ingest_mail_money.py (["mailMoney"] -> character_mail_money).
-- ironledger/ingest_respec.py (["respecs"] -> character_respec/character_respec_prior_talent).
-- ironledger/ingest_guild.py (["guild"]/["guildRoster"] -> character_guild/guild_member).
-- ironledger/ingest_pvp.py (["pvpKills"]/["pvpStanding"]/["bgResults"] -> character_pvp_kill/character_pvp_standing/character_bg_result).
-- ironledger/ingest_stats.py (["stats"] -> character_stats, the resolved stat-sheet snapshot).
-- ironledger/ingest_pets.py (["pets"] -> character_pet/character_pet_spell/character_pet_action_slot/
--   character_pet_stats, ADR 0394).
-- ironledger/ingest_currency.py (["currencies"] -> character_currency/account_currency, ADR 0396).
-- ironledger/ingest_exploration.py (["exploration"] -> character_map_exploration, ADR 0395).
-- ironledger/ingest_loot_rolls.py (["lootRolls"] -> character_loot_roll/character_loot_roll_entry, ADR 0392).
-- ironledger/ingest_weapon_skills.py (["weapon_skills"] -> character_weapon_skill).
-- ironledger/ingest_actionbars.py (["actionbars"]/["uiframes"]/["editmode"] -> character_action_slot/
--   character_action_bar/character_ui_viewport/character_editmode_system, ADR 0260).
-- ironledger/ingest_quest_turnins.py (["questTurnIns"] -> journal_quest/journal_quest_reward, ADR 0336).
-- ironledger/ingest_item_tooltips.py (["linkTooltips"] -> item_link_tooltip, ADR 0374 D9 -- ACCOUNT-WIDE,
--   a sibling of ["chars"], not nested under any one character; the item tooltip walk itself
--   is Ironledger_Walk's since ADR 0382, and its retired sections are deleted at ADDON_LOADED).
-- We own this schema, so it is shaped for a clean line-oriented parse (mirrors how we
-- parse AHDB).
--
-- Scope (ADRs 0031/0036/0038): CAPTURE only. Nothing here consumes the data; the
-- strategy engine (ADR 0026) does that as a read-time overlay via separate ADRs
-- (0034/0040 and the deferred inventory-consumption ADR) — current-state data must
-- never enter the backtest/log path (ADR 0026 Invariant #1).

local SCHEMA_VERSION = 132  -- ADR 0637: a character can be marked a main (the "main" section, the setup window's "Main" checkbox, excluding the bank-alt box). Before that: ADR 0628: the photos ledger (Photo.lua), one head and one body row per press of the camera button on the character window, each {kind, press, ts, rect} with the crop as fractions of the screen. Before that: ADR 0623: an auction purchase carries flip, whether Ironledger_Market's Vendor Flipper made it. Before that: ADR 0603: uiframes.buttonShown, whether each walked button's box (its container) is drawn. Before that: ADR 0587: the UI tab's capture -- every Edit Mode frame's rect/scale/shown (uiframes.systems), each action slot's tooltip and binding texts, a subtype macro's body
-- (130) ADR 0623: an auctionLedger purchase entry carries flip = true|false (the Vendor Flipper's marker read at the buy hook)
-- (127) ADR 0583: an action-bar slot's icon is the texture the client draws, a macro slot records its subtype and what it resolves to, an equipment-set slot its name
-- (126) ADR 0579: a kill's rested share is read from the rested pool (xp_gains restedRule); the XpProbe is removed
-- (125) ADR 0578: a profession trainer's recipes are recorded when its window opens (the "trainerRecipes" section)
-- (124) ADR 0580: the logout session sample carries the live XP reading (xpBar triple + newest rest reading)
-- (132) ADR 0637: a character can be marked a main (the "main" section)
-- (123) ADR 0557: a character can be marked a bank alt (the "bankAlt" section)
-- (122) ADR 0487: each disenchant is recorded when it happens (the "disenchants" section)
-- (121) ADR 0481: each capture carries the realm id (a blank realm name is still written)
-- (120) ADR 0465: each Legacy reading records the pool it was read in (hardcore)
-- (119) ADR 0462 D7: an auction purchase records the vendor's price at the moment of the buy (vendorPrice)
-- (118) ADR 0397: a Hunter's pets are captured in ["pets"] (kind petNumber) with the stable
-- (117) ADR 0448 D7: an auction post and an item buyout carry the link they were made from
-- (116) ADR 0451: an auction purchase is recorded when it is bought (kind purchase), not read from the mail
-- (115) ADR 0449: a run/group member carries race, race id and assigned role
-- (113) ADR 0429: an auction expiry is a mail that cannot be replied to
-- (112) ADR 0443: a profession keeps every recipe it has shown
-- (111) ADR 0440: the logout capture keeps the action-bar contents
-- (110) ADR 0431: a Legacy objective's text is kept per faction
-- (109) ADR 0430: a rolled loot slot is booked to the roll's winner
-- (108) ADR 0418: Legacy challenge progress is captured per character
-- (107) ADR 0419: the profile also keeps UnitRace's race id
-- (106) ADR 0417: each saved Edit Mode layout also keeps its export string
-- (105) ADR 0415: defense is read from UnitDefenseSkill (UnitDefense is absent on Forever)
-- (104) ADR 0408 D5: a gold change may settle a run of pending collections
-- (103) ADR 0394 ruling 8: the pet bar keeps the icon and label the client draws
-- (102) ADR 0404: a mail collection is confirmed by the bag/balance rise
-- (100) ADR 0395: map exploration is captured in ["exploration"]
-- (99) ADR 0396: currencies beyond gold are captured in ["currencies"]
-- (98) ADR 0394: Warlock demons are captured in ["pets"]
-- (97) ADR 0391: item durability is captured in ["durability"] and ["durabilityLog"]
-- (96) ADR 0389: auction sales are captured in ["auctionLedger"]
-- (95) ADR 0393: the hearthstone cooldown is captured in ["hearth"]
-- (94) ADR 0398: auction expiries are captured in ["auctionLedger"]
-- (93) ADR 0382: the item walk, Legacy node text and challenge definitions move to Ironledger_Walk
-- (92) ADR 0337: the ["auctionLedger"] auction ledger (AuctionLedger.lua)
-- (91) ADR 0399: a mail collection is recorded when the server confirms it; the file holds one entry per confirmed collection
-- (89) ADR 0337: the ["mailSentLedger"] sent-mail ledger (MailSentLedger.lua)
-- (88) ADR 0337: the vendor ledger
-- (87) ADR 0366: the ["tradeLedger"] trades ledger (TradeLedger.lua)
-- (86) ADR 0383: a death ends when the character is alive again; deaths carry releaseTs and rezRule
-- (85) ADR 0359: the equipment sets, the swap ledger and the loadout stamp on deaths and kill XP
-- (84) ADR 0355: kills and the death killer are read from the client's own kill and death events
-- (83) ADR 0380 D3: legacyBuild records every node's drawing inputs (states, hideSingleRankNumbers)
-- (82) ADR 0356: talents are read from the trait tree by id (specGroups, fingerprint, ["talentBuilds"])
-- (81) ADR 0357: pvpStanding reads the rank-points system on Forever (rankPoints, caps, season)
-- (80) ADR 0358: spell learns are read from LEARNED_SPELL_IN_SKILL_LINE (the event the client fires)
-- (79) ADR 0379: the ["legacyTraitTooltips"] Legacy-node tooltip-text table (Legacy.lua)
-- (78) ADR 0336: the ["trainerLedger"] trainer-purchase ledger (TrainerLedger.lua)
-- (77) ADR 0336: the ["repairLedger"] repair ledger (RepairLedger.lua)
-- (76) ADR 0336: the ["taxiLedger"] flight ledger (TaxiLedger.lua)
-- (75) ADR 0375: the Legacy System is captured (points/build/challenges, Legacy.lua)
-- (74) ADR 0374: a captured tooltip is complete (D5) + carries meta; bag/gear links are captured (D9)
-- (73) ADR 0373: a profession row carries its skill category (modern arm)
-- (72) ADR 0369: the profile carries UnitSex (c["sex"])
-- (71) ADR 0336: the ["lootLedger"] loot ledger (LootLedger.lua)
-- (70) ADR 0336: the ["questTurnIns"] quest turn-in ledger (QuestLedger.lua)
-- (69) ADR 0365: a profession row carries its skill-line id (modern arm)
-- (68) ADR 0352: a consumable use is read from the player's own cast
-- (67) ADR 0351: a destroy's quantity comes from the call that loaded the cursor
-- (66) ADR 0349 D1: a craft's profession is read from its own spell id
-- (65) ADR 0353 D3: the character entry reports each facet this client cannot capture.
-- (64) ADR 0348 D1: a recreated character (same Realm.Name, new guid)
-- starts a fresh entry instead of inheriting the old one's sections.
-- (63) ADR 0345: account-wide ["itemTooltips"] section (in-client captured item tooltips)
-- (the generated item list this entry once needed is retired, ADR 0412).

-- ADR 0342: a character's name is the client's FULL name (given name plus any surname),
-- never UnitName's first return, which drops the surname. showServer=false keeps the
-- realm suffix off, since the key is already realm-qualified. No fallback to UnitName.
local function unitName(unit)
    return GetUnitName(unit, false)
end

-- ── capture requirements (ADR 0353 D1) ───────────────────────────────────────
-- ONE table states what each facet needs from the client; every facet-level skip point asks
-- it (capture.ok) instead of naming accessors itself, and entry() reports the facets it
-- says are not capturable (capture.report), so a facet cannot be skipped without being
-- reported. A facet key is the SavedVariables section name, or `section.field` where only
-- part of a section depends on a missing source. `alts` is an ordered list of alternatives
-- (modern before legacy, except the kill and death facets of ADR 0355 D1, where the combat
-- log stays first); each alternative is a list of requirement names: a dotted `_G`
-- path (satisfied when it resolves to a function or table) or `event:NAME` (satisfied when
-- the static registration at load succeeded). A facet is capturable when at least one
-- alternative is fully satisfied. `feeds` is a field of an ALTERNATIVE (ADR 0355 D1) and
-- names the shared event whose handler serves the facet through that alternative: the event
-- registers iff some facet's selected alternative (the first satisfied one on its global
-- requirements) feeds it (this replaces ADR 0331 D4's separate event->accessor list). One local keeps
-- the main chunk under Lua's 200-local cap (ADR 0331).
local capture = { events = {} }
do
    local COMBAT_LOG = "COMBAT_LOG_EVENT_UNFILTERED"
    local clog = { "CombatLogGetCurrentEventInfo", feeds = COMBAT_LOG }
    -- ADR 0355 D1: the second alternative of the kill facets, read from the client's own kill
    -- events (the world census also names the victim, so it needs UnitName; the mob level
    -- needs UnitLevel).
    local killEvents = { "event:UNIT_DIED", "event:PARTY_KILL", "event:CHAT_MSG_COMBAT_XP_GAIN",
                         "GetTime", "UnitGUID" }
    local function killAlt(extra)
        local alt = {}
        for i, name in ipairs(killEvents) do alt[i] = name end
        alt[#alt + 1] = extra
        return alt
    end
    -- ADR 0394 R3: the pet facets belong to a Warlock only (UnitClass("player")'s third return,
    -- classID 9). A class without pets, or a class id that is absent or secret, has nothing to
    -- report, so its pet facets are neither written nor listed in ["unavailable"].
    local WARLOCK_CLASS_ID = 9
    local function playerIsWarlock()
        if type(UnitClass) ~= "function" then return false end
        local ok, _, _, classId = pcall(UnitClass, "player")
        return ok and not ns.isSecret(classId) and classId == WARLOCK_CLASS_ID
    end
    ns.playerIsWarlock = playerIsWarlock
    -- ADR 0397 R1: a Hunter (classID 3) has pets too; the pet read and its requirements widen to
    -- Warlock-or-Hunter, while the Hunter-only facets (pets.hunter, petStable) gate on this alone.
    local HUNTER_CLASS_ID = 3
    local function playerIsHunter()
        if type(UnitClass) ~= "function" then return false end
        local ok, _, _, classId = pcall(UnitClass, "player")
        return ok and not ns.isSecret(classId) and classId == HUNTER_CLASS_ID
    end
    ns.playerIsHunter = playerIsHunter
    local function playerHasPets() return playerIsWarlock() or playerIsHunter() end
    -- ADR 0396 D5: the currency catalog entry for the RUNNING client version (the first return
    -- of GetBuildInfo, "1.60.1"). The generated CurrencyCatalog.lua is a requirement of the
    -- currencies facet, named `Ironledger_CaptureCurrencyCatalog[<version>]` in the report. An
    -- entry that exists but is the empty string is available (the run found nothing visible).
    local CATALOG_GLOBAL = "Ironledger_CaptureCurrencyCatalog"
    local currencyVersion = type(GetBuildInfo) == "function" and (GetBuildInfo()) or nil
    ns.currencyCatalogEntry = function()
        local catalog = _G[CATALOG_GLOBAL]
        local entry = type(catalog) == "table" and catalog[currencyVersion] or nil
        if type(entry) == "string" then return entry end
        return nil
    end
    local FACETS = {
        ["questlog"] = { alts = {
            { "C_QuestLog.GetNumQuestLogEntries", "C_QuestLog.GetInfo", "C_QuestLog.IsComplete",
              "C_QuestLog.IsFailed", "C_QuestLog.GetQuestObjectives" },
            { "GetNumQuestLogEntries", "GetQuestLogTitle", "C_QuestLog.GetQuestObjectives" },
        } },
        ["skills"] = { alts = {
            { "C_SkillInfo.GetNumSkillLines", "C_SkillInfo.GetSkillLineInfo" },
            { "GetNumSkillLines", "GetSkillLineInfo" },
        } },
        ["questsCompleted"] = { alts = {
            { "C_QuestLog.GetAllCompletedQuestIDs" },
            { "GetQuestsCompleted" },
        } },
        ["consumables"] = { alts = {   -- ADR 0352 R6: no item-info, no combat-log accessor
            { "C_Container.GetContainerNumSlots", "C_Container.GetContainerItemInfo",
              "C_Item.GetItemSpell" },
            { "C_Container.GetContainerNumSlots", "C_Container.GetContainerItemInfo",
              "GetItemSpell" },
        } },
        ["crafts"] = { alts = {
            { "C_TradeSkillUI.GetProfessionInfoByRecipeID" },   -- ADR 0349 D1
            { "GetTradeSkillLine" },
            { "GetCraftDisplaySkillLine" },
        } },
        ["talents"] = { alts = {
            -- ADR 0356 D1: the trait-tree arm (Forever) ahead of the legacy globals (Era).
            -- `GetNumSpecGroups` is the GLOBAL: C_SpecializationInfo.GetNumSpecGroups is absent.
            { "C_ClassTalents.GetActiveConfigID", "C_Traits.GetConfigInfo", "C_Traits.GetTreeNodes",
              "C_Traits.GetNodeInfo", "C_Traits.GetEntryInfo", "C_Traits.GetDefinitionInfo",
              "C_Traits.GetGroupDisplayInfoByTreeID", "C_Traits.GetGroupCurrencyInfo",
              "C_Traits.ConfigHasStagedChanges", "C_Spell.GetSpellName", "GetNumSpecGroups",
              "C_SpecializationInfo.GetActiveSpecGroup",
              "C_SpecializationInfo.GetCombatConfigIDForSpecGroup" },
            { "GetNumTalentTabs", "GetTalentTabInfo", "GetTalentInfo" },
        } },
        -- ADR 0396 D5: currencies beyond gold. The by-id read and the generated catalog entry
        -- for the running version are both required (the catalog is the host step's output).
        ["currencies"] = { alts = {
            { "C_CurrencyInfo.GetCurrencyInfo",
              CATALOG_GLOBAL .. "[" .. tostring(currencyVersion) .. "]" },
        } },
        -- ADR 0392 D11: group loot rolls (LootRolls.lua). Not Journalator-gated, no class gate.
        ["lootRolls"] = { alts = {
            { "event:LOOT_HISTORY_UPDATE_DROP", "C_LootHistory.GetSortedInfoForDrop",
              "C_LootHistory.GetSortedDropsForEncounter", "C_LootHistory.GetInfoForEncounter",
              "C_LootHistory.GetLootHistoryTime" },
        } },
        -- ADR 0395 D4: map exploration (Exploration.lua). The zone enumeration, the explored-overlay
        -- read and the discovery event are all required.
        ["exploration"] = { alts = {
            { "C_MapExplorationInfo.GetExploredMapTextures", "C_Map.GetMapChildrenInfo",
              "C_Map.GetFallbackWorldMapID", "event:MAP_EXPLORATION_UPDATED" },
        } },
        ["pvpStanding"] = { alts = {
            { "C_MajorFactions.GetMajorFactionProgressionInfo" },   -- ADR 0357 D1: Forever rank points
            { "UnitPVPRank", "GetPVPRankInfo" },
        } },
        ["spellLearns"] = { alts = {
            { "event:LEARNED_SPELL_IN_SKILL_LINE" },
        } },
        -- ADR 0336: reputation, map and title accessors degrade to absent and are not
        -- requirements; the Journalator gate is not a capability gap either.
        ["questTurnIns"] = { alts = {
            { "event:QUEST_TURNED_IN" },
        } },
        -- ADR 0336 (loot): the window events and the three slot/source accessors are required;
        -- the link, map, LOOT_READY and CHAT_MSG_MONEY degrade to absent and are not.
        ["lootLedger"] = { alts = {
            { "event:LOOT_OPENED", "event:LOOT_SLOT_CLEARED", "event:LOOT_CLOSED",
              "GetLootSlotInfo", "GetLootSlotType", "GetLootSourceInfo" },
        } },
        -- ADR 0336 (taxi): the takeoff event and the three hook-time accessors are required;
        -- the slot-type, node-list and map accessors degrade to absent fields and are not.
        ["taxiLedger"] = { alts = {
            { "event:PLAYER_CONTROL_LOST", "TakeTaxiNode", "TaxiNodeName", "TaxiNodeCost" },
        } },
        -- ADR 0336 (repair): the charge and merchant events and the cost/balance accessors are
        -- required; UnitGUID (the merchant id) degrades to an absent npcId and is not.
        ["repairLedger"] = { alts = {
            { "event:PLAYER_MONEY", "event:MERCHANT_SHOW", "RepairAllItems", "GetRepairAllCost",
              "GetMoney" },
        } },
        -- ADR 0336 (trainer): the charge event and the service/cost/balance accessors are
        -- required; the skill line and UnitGUID (the trainer id) degrade to absent fields.
        ["trainerLedger"] = { alts = {
            { "event:PLAYER_MONEY", "BuyTrainerService", "GetTrainerServiceInfo",
              "GetTrainerServiceCost", "GetMoney" },
        } },
        -- ADR 0578 (trainer recipes, R2): the tradeskill test, the list and its spell, cost and
        -- info accessors are required; the skill requirement and UnitGUID degrade to absent fields.
        ["trainerRecipes"] = { alts = {
            { "event:TRAINER_SHOW", "IsTradeskillTrainer", "GetNumTrainerServices",
              "GetTrainerServiceInfo", "GetTrainerServiceCost", "C_TooltipInfo.GetTrainerService" },
        } },
        -- ADR 0366 (trades): the window and commit events and the four trade accessors are
        -- required; UnitGUID and GetUnitName (the partner) degrade to absent fields.
        ["tradeLedger"] = { alts = {
            { "event:TRADE_SHOW", "event:UI_INFO_MESSAGE", "GetTradePlayerItemInfo",
              "GetTradeTargetItemInfo", "GetPlayerTradeMoney", "GetTargetTradeMoney" },
        } },
        -- ADR 0337 (vendor): the charge and merchant events, the five hooked calls and the
        -- accessors each reads are required; the sell price rides the item-info arms, which
        -- every client has.
        ["vendorLedger"] = { alts = {
            { "event:PLAYER_MONEY", "event:MERCHANT_SHOW", "GetMoney", "BuyMerchantItem",
              "GetMerchantItemID", "C_MerchantFrame", "C_MerchantFrame.GetItemInfo",
              "C_MerchantFrame.SellAllJunkItems", "C_MerchantFrame.GetNumJunkItems",
              "BuybackItem", "GetBuybackItemInfo", "GetBuybackItemLink",
              "C_Container.UseContainerItem", "C_Container.GetContainerNumSlots",
              "C_Container.GetContainerItemInfo" },
        } },
        -- ADR 0337 (sent mail, D8): the hooked send call, its four frame accessors and the confirm
        -- event are required; MAIL_FAILED only drops a pending send early (the window does too),
        -- so a client without it still captures.
        ["mailSentLedger"] = { alts = {
            { "event:MAIL_SEND_SUCCESS", "SendMail", "GetSendMailMoney", "GetSendMailCOD",
              "GetSendMailPrice", "GetSendMailItem" },
        } },
        -- ADR 0337 (auctions): the three hooked calls and the accessors the ledger reads (the
        -- posted location's item id, the owner list, and the mail invoice the 0399 collection
        -- record carries). `absentSystemWhenNoneExist`: a client without the modern auction
        -- house (Classic Era) has none of them, which is the system being absent, not a
        -- capture gap. GetMoney degrades to an absent deposit and is not a requirement.
        -- ADR 0389 adds the sale's readers: the two money-collecting calls the seller invoice is
        -- read on, the mail header, and the sale notification. Those mail calls exist on every
        -- client, so `systemNames` names the auction house itself: the system is absent when
        -- none of THOSE exist.
        ["auctionLedger"] = { absentSystemWhenNoneExist = true,
            systemNames = { "C_AuctionHouse.PostItem", "C_AuctionHouse.PostCommodity",
                            "C_AuctionHouse.CancelAuction", "C_AuctionHouse.GetOwnedAuctions" },
            alts = {
            { "C_AuctionHouse.PostItem", "C_AuctionHouse.PostCommodity",
              "C_AuctionHouse.CancelAuction", "C_AuctionHouse.GetOwnedAuctions",
              "C_Item.GetItemID", "GetInboxInvoiceInfo", "TakeInboxMoney", "AutoLootMailItem",
              "GetInboxHeaderInfo", "event:AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION" },
        } },
        -- ADR 0391 D10: item durability (Durability.lua). The alert and game-rule readers degrade
        -- to absent fields and are not requirements; the per-item repair cost is its own facet.
        ["durability"] = { alts = {
            { "GetInventoryItemDurability", "C_Container.GetContainerItemDurability",
              "event:UPDATE_INVENTORY_DURABILITY" },
        } },
        ["durability.cost"] = { alts = {
            { "C_TooltipInfo.GetInventoryItem", "C_TooltipInfo.GetBagItem" },
        } },
        -- ADR 0394 D8: a Warlock's demons (Pets.lua). `gate`: only a character the facet applies
        -- to is reported. HasPetUI is the read's own gate; the stat accessors are their own entry
        -- so a client missing one still records the pet book and bar, naming the gap per field.
        ["pets"] = { gate = playerHasPets, alts = {
            { "UnitCreatureFamily", "C_SpellBook.HasPetSpells", "C_SpellBook.GetSpellBookItemInfo",
              "GetPetActionInfo", "HasPetUI", "event:UNIT_PET" },
        } },
        ["pets.stats"] = { gate = playerHasPets, alts = {
            { "UnitArmor", "UnitAttackPower", "UnitDamage", "UnitAttackSpeed", "GetPetSpellBonusDamage",
              "GetPetHitChanceModifier", "GetPetSpellHitChanceModifier", "GetPetMeleeHaste",
              "UnitSpellHaste", "UnitResistance" },
        } },
        -- ADR 0397 D7: a Hunter's pet state and stable (Pets.lua). Hunter only. A missing pets.hunter
        -- accessor drops the `hunter` sub-table, not the pet (R3); a missing GetStablePetInfo leaves
        -- no pet identifiable, so nothing is written.
        ["pets.hunter"] = { gate = playerIsHunter, alts = {
            { "C_PetInfo.GetPetLoyalty", "C_PetInfo.GetPetHappiness", "C_PetInfo.GetPetTrainingPoints",
              "C_PetInfo.GetPetFoodTypes", "GetPetExperience" },
        } },
        ["petStable"] = { gate = playerIsHunter, alts = {
            { "C_StableInfo.GetStablePetInfo", "C_StableInfo.GetNumStableSlots", "event:PET_STABLE_SHOW" },
        } },
        -- ADR 0393 D5: the hearthstone cooldown. GetBindLocation and HEARTHSTONE_BOUND lower to an
        -- absent `bind` and are not requirements.
        ["hearth"] = { alts = {
            { "C_Container.GetItemCooldown", "GetTime", "event:BAG_UPDATE_COOLDOWN" },
        } },
        -- ADR 0375 D1: the Legacy System (account points, per-character build and the
        -- Legacy Challenges walk, all gated together by Legacy.lua's own `legacyArmed()`),
        -- chosen by existence (ADR 0321). `absentSystemWhenNoneExist`: Classic Era has
        -- NEITHER requirement at all -- D1's "Classic Era has neither and writes nothing" --
        -- which is the client simply not having the Legacy System, never a capture gap to
        -- report; capture.report() (below) omits a facet entirely when none of its
        -- requirement names exist, rather than listing both as missing.
        ["legacy"] = { absentSystemWhenNoneExist = true, alts = {
            { "Constants.LegacyConsts", "C_Traits.GetConfigIDByTreeID" },
        } },
        -- ADR 0355 D1: the combat log first (Option E), the kill and death events second.
        ["xp_gains.mobLevel"] = { alts = { clog, killAlt("UnitLevel") } },
        ["world_kills"]       = { alts = { clog, killAlt("UnitName") } },
        ["dungeons.kills"]    = { alts = { clog } },   -- ADR 0449: no second alternative on Forever
        ["deaths.killer"]     = { alts = { clog,
                                           { "C_DeathRecap.GetRecapEvents", "C_Spell.GetSpellName" } } },
        -- ADR 0359 D1: the saved equipment sets, their swap ledger and the two stamp fields.
        ["equipmentSets"] = { alts = {
            { "C_EquipmentSet.CanUseEquipmentSets", "C_EquipmentSet.GetEquipmentSetIDs",
              "C_EquipmentSet.GetEquipmentSetInfo", "C_EquipmentSet.GetItemIDs",
              "C_EquipmentSet.GetIgnoredSlots", "C_EquipmentSet.GetEquipmentSetAssignedSpec",
              "event:EQUIPMENT_SETS_CHANGED" },
        } },
        ["equipmentSwaps"] = { alts = { { "event:EQUIPMENT_SWAP_FINISHED" } } },
        ["loadout.equipmentSet"] = { alts = {
            { "C_EquipmentSet.GetEquipmentSetIDs", "C_EquipmentSet.GetEquipmentSetInfo" },
        } },
    }
    -- the stamp's build half needs exactly what the talents row needs (either alternative)
    FACETS["loadout.build"] = { alts = FACETS["talents"].alts }

    -- Resolve a dotted path through _G one segment at a time; a missing namespace, a missing
    -- field, or a value that is neither function nor table is simply unsatisfied.
    local function satisfied(name, ignoreEvents)
        local event = name:match("^event:(.+)$")
        if event then
            return ignoreEvents or capture.events[event] == true
        end
        if name:sub(1, #CATALOG_GLOBAL + 1) == CATALOG_GLOBAL .. "[" then
            return ns.currencyCatalogEntry() ~= nil
        end
        local v = _G
        for segment in name:gmatch("[^%.]+") do
            if type(v) ~= "table" then return false end
            v = v[segment]
        end
        local t = type(v)
        return t == "function" or t == "table"
    end

    local function facetOk(facet, ignoreEvents)
        for _, alt in ipairs(facet.alts) do
            local all = true
            for _, name in ipairs(alt) do
                if not satisfied(name, ignoreEvents) then all = false; break end
            end
            if all then return true end
        end
        return false
    end

    -- Is facet `key` capturable on this client right now? (globals live, events as judged at load)
    function capture.ok(key)
        local facet = FACETS[key]
        return facet ~= nil and facetOk(facet)
    end

    -- Which alternative of facet `key` is the first satisfied one (ADR 0356 D1: the arm the
    -- facet reads through), or nil when none is.
    function capture.firstAlt(key)
        local facet = FACETS[key]
        if not facet then return nil end
        for i, alt in ipairs(facet.alts) do
            local all = true
            for _, name in ipairs(alt) do
                if not satisfied(name) then all = false; break end
            end
            if all then return i end
        end
        return nil
    end

    -- Should `event` be registered? Only a shared event has a say: it registers iff some
    -- facet's SELECTED alternative (its first one satisfied on global requirements) feeds it
    -- (ADR 0355 D1), so an event arm that answers never re-registers the combat log.
    function capture.wants(event)
        local fed = false
        for _, facet in pairs(FACETS) do
            local selected = nil
            for _, alt in ipairs(facet.alts) do
                if alt.feeds == event then fed = true end
                if selected == nil then
                    local all = true
                    for _, name in ipairs(alt) do
                        if not satisfied(name, true) then all = false; break end
                    end
                    if all then selected = alt end
                end
            end
            if selected ~= nil and selected.feeds == event then return true end
        end
        return not fed
    end

    -- {facetKey = {sorted, de-duplicated names unsatisfied across ALL alternatives}} for every
    -- facet that is not capturable; {} when everything is. A facet flagged
    -- `absentSystemWhenNoneExist` (ADR 0375 D1) is OMITTED entirely when NONE of its
    -- requirement names exist anywhere -- that client simply lacks the whole system, not a
    -- capture gap -- but still reported normally the moment at least one name exists (a
    -- genuine partial-requirement gap on a client that does have the system). A facet that
    -- also lists `systemNames` judges "the system exists" on those names alone (ADR 0389), for
    -- a facet whose requirements include calls every client has.
    function capture.report()
        local out = {}
        for key, facet in pairs(FACETS) do
            if not facetOk(facet) and not (facet.gate and not facet.gate()) then
                local seen, names = {}, {}
                local anySatisfied = false
                for _, alt in ipairs(facet.alts) do
                    for _, name in ipairs(alt) do
                        if satisfied(name) then
                            anySatisfied = true
                        elseif not seen[name] then
                            seen[name] = true
                            names[#names + 1] = name
                        end
                    end
                end
                if facet.systemNames then
                    anySatisfied = false
                    for _, name in ipairs(facet.systemNames) do
                        if satisfied(name) then anySatisfied = true; break end
                    end
                end
                local wholeSystemAbsent = facet.absentSystemWhenNoneExist and not anySatisfied
                if not wholeSystemAbsent then
                    table.sort(names)
                    out[key] = names
                end
            end
        end
        return out
    end
end

-- money history tuning (ADR 0046)
local MONEY_BUFFER_CAP = 1000      -- ring-buffer rows kept per character (~16 KB; ingest before eviction)
local MONEY_DEBOUNCE_SEC = 5       -- settle window after a PLAYER_MONEY burst before appending
local MONEY_HEARTBEAT_SEC = 900    -- ~15-min liveness tick: append even when unchanged

-- loot ledger tuning (ADR 0070)
local LOOT_BUFFER_CAP = 2000       -- ring-buffer rows kept per character (~24 KB; ingest before eviction)

-- session telemetry / repairs tuning (ADR 0080)
local SESSION_BUFFER_CAP = 1000    -- ring-buffer session samples per character
local SESSION_HEARTBEAT_SEC = 900  -- ~15-min liveness tick: append the carry-forward playtime

-- trade-window ledger (ADR 0107)
local MAX_TRADE_SLOTS = 6          -- slots 1–6 actually transfer; slot 7 is the "will not be traded" slot

-- dungeon-run capture (ADR 0108)
local DUNGEON_BUFFER_CAP = 200     -- ring-buffer completed run rows per character (each carries members + kills)
local RUN_KILL_CAP = 300           -- distinct creature npcIDs recorded per run (dedup, then capped)

-- open-world mob-kill census (ADR 0119)
local WORLD_KILL_CAP = 2000        -- distinct (npc,zone) buckets per character; new keys dropped past cap, existing keep incrementing

-- level-up ding ledger (ADR 0112)
local LEVELUP_BUFFER_CAP = 60      -- levels 2–60 ding once each; cap holds them all and never wraps in practice

-- spell-learn + trainer-spend ledger (ADR 0113)
local SPELL_LEARN_CAP = 500        -- ring-buffer spell-learn entries per character (learns are infrequent)

-- XP-gain ledger (ADR 0117)
local XP_GAIN_CAP = 3000           -- ring-buffer XP-grant rows per character (kill XP is the highest-frequency capture)
-- Unnamed party-kill XP suppression window (ADR 0281 D2): the unnamed "You gain N
-- experience." shape is ALSO exactly what a quest turn-in emits, so a capture of it is
-- held for this long before settling, and dropped outright if a QUEST_TURNED_IN lands
-- within it (either order — see scheduleUnnamedXpGain/onQuestTurnedInForXp below).
local QUEST_XP_SUPPRESS_SEC = 1.0

-- death-event capture (ADR 0114)
local DEATH_RING_SLOTS = 5         -- in-memory self-damage ring (never written to SavedVariables)
local DEATH_BUFFER_CAP = 200       -- ring-buffer death rows per character (FIFO, matches dungeon cap)

-- consumable-use ledger (ADR 0122)
local CONSUMABLE_BUFFER_CAP = 2000 -- ring-buffer use-event rows per character (FIFO; ingest before eviction)

-- item-destroy ledger (ADR 0125)
local DESTROY_BUFFER_CAP = 500     -- ring-buffer destroy-event rows per character (FIFO; ingest before eviction)

-- craft reagent-consumption ledger (ADR 0121)
local CRAFT_BUFFER_CAP = 1000      -- ring-buffer craft-event rows per character (FIFO; ingest before eviction)

-- world group-formation episode capture (ADR 0128)
local GROUP_SESSION_CAP = 300      -- ring-buffer completed world-episode rows per character (FIFO)

-- skill-up event stream (ADR 0116)
local SKILL_EVENT_CAP = 1000       -- ring-buffer per-point skill-up rows per character (FIFO; ingest before eviction)

-- received-mail item-inflow ledger (ADR 0129)
local MAIL_RECEIVED_CAP = 1000     -- ring-buffer collected-attachment rows per character (FIFO; ingest before eviction)

-- received-mail cash receipt ledger (ADR 0202)
local MAIL_MONEY_CAP = 1000        -- ring-buffer collected-cash-receipt rows per character (FIFO; ingest before eviction)

-- zone/subzone transition log (ADR 0120)
local ZONE_VISIT_CAP = 500         -- ring-buffer zone-crossing rows per character (FIFO; ingest before eviction)

-- PvP record: honor kills + battlegrounds (ADR 0124)
local PVP_KILL_CAP = 500           -- ring-buffer honor-kill rows per character (FIFO; ingest before eviction)
local BG_RESULT_CAP = 200          -- ring-buffer completed-BG rows per character (FIFO; ingest before eviction)

-- own-auction endings ledger (ADR 0288)
local AUCTION_ENDING_CAP = 1000    -- ring-buffer ended-auction rows per character (FIFO; ingest before eviction)

-- guild/arena charter petition capture (ADR 0312)
local CHARTER_BUFFER_CAP = 200     -- ring-buffer charter-encounter rows per character (FIFO; matches dungeon/death cap)

-- resolved stat-sheet snapshot (ADR 0126): settle window shared by all four triggers
-- (PLAYER_LOGIN/PLAYER_EQUIPMENT_CHANGED/UNIT_STATS/COMBAT_RATING_UPDATE) so a burst of
-- per-stat updates during one equip swap collapses into a single settled write.
local STAT_DEBOUNCE_SEC = 0.5

-- action-bar contents + resolved UI geometry (ADR 0260): settle window shared by BOTH
-- ["actionbars"] and ["uiframes"] (amendment A1 — one coupled capture pass, one clock) across
-- PLAYER_LOGIN/ACTIONBAR_SLOT_CHANGED/UPDATE_MACROS/UPDATE_BINDINGS/PLAYER_LOGOUT/
-- UI_SCALE_CHANGED/DISPLAY_SIZE_CHANGED (amendment A3).
local ACTIONBAR_DEBOUNCE_SEC = 1

-- active quest log snapshot (ADR 0211): settle window shared by all six triggers
-- (PLAYER_LOGIN/PLAYER_ENTERING_WORLD/QUEST_ACCEPTED/QUEST_REMOVED/QUEST_LOG_UPDATE/
-- UNIT_QUEST_LOG_CHANGED) so a burst of quest-log churn collapses into one settled write.
local QUESTLOG_DEBOUNCE_SEC = 1

-- "only overwrite what's currently readable": a section is rewritten only when its
-- source is live. So a normal login (bank closed, no profession window) refreshes
-- skills + bags and leaves the last-known bank/recipes snapshots intact.

-- ── skills (ADR 0031) ───────────────────────────────────────────────────────
-- `snapshotSkills` is the ONE public entry point (still called by name elsewhere
-- in the file); PROFESSION_HEADERS/WEAPON_HEADERS, which only its legacy arm
-- reads, are scoped inside this `do` block rather than added as more top-level
-- main-chunk locals — Lua 5.1 caps a function (the main chunk included) at 200
-- ACTIVE locals (ADR 0331). A `do...end` block, unlike a function wrapper, costs
-- no upvalues and its locals stop counting at `end`.
local snapshotSkills
do
    -- Trade skills only here (armor/language skills stay out of scope; weapon
    -- skills are a sibling facet just below, ADR 0169). WoW groups the skill list
    -- under localized headers; on this single enUS account these are the two that
    -- hold professions. Header-based selection means we never enumerate individual
    -- profession names — a newly trained profession is captured for free.
    local PROFESSION_HEADERS = {
        ["Professions"] = true,       -- primary: Mining, Tailoring, Enchanting, ...
        ["Secondary Skills"] = true,  -- Cooking, First Aid, Fishing
    }

    -- Weapon-proficiency skills (ADR 0169), collected into the sibling ["weapon_skills"]
    -- facet by the SAME header-walk below. Header-based selection (not a hand-maintained
    -- weapon-name list) means a newly TRAINED weapon type is captured for free, the same
    -- rationale as PROFESSION_HEADERS above. Armor proficiencies / languages / class
    -- skills stay out of scope (ADR 0169 Decision) — everything under any OTHER header is
    -- simply not walked into either facet.
    local WEAPON_HEADERS = {
        ["Weapon Skills"] = true,
    }

    -- Walk the skill lines and return TWO tables: professions
    -- ({ [profession] = { rank=, max= } }) and weapon trainings
    -- ({ [weaponType] = { rank=, max= } }, ADR 0169), for the current character. Two
    -- arms, nested here:
    --
    --   * MODERN (ADR 0331 D3): C_SkillInfo, preferred wherever it exists.
    --     GetSkillLineInfo(index) returns ONE STRUCT (unlike the legacy multi-return
    --     walk below), classified by `skillLineCategoryID` rather than by header name
    --     or position — 11 (Professions) and 9 (Secondary Skills) feed ["skills"], 6
    --     (Weapon Skills) feeds ["weapon_skills"], anything else is ignored. Each
    --     profession/weapon is listed TWICE (a parent line plus a child whose
    --     `parentSkillLineID` names the parent); the child is skipped so the parent's
    --     value always wins, regardless of walk order or a differing child rank.
    --   * LEGACY: the original header-name walk, unchanged.
    --
    -- Both arms expand collapsed headers bottom-up first so every skill is visible;
    -- iterating from the end avoids the index shift ExpandSkillHeader causes.
    --
    -- ADR 0331 D2: every accessor the chosen arm needs is checked BEFORE any of them are
    -- called. When NEITHER arm's accessors are present (a client build with no skill API
    -- at all, or one that has lost it mid-session) this returns nil so the caller writes
    -- nothing and the previous snapshot — if any — is left untouched, rather than the {}
    -- an existing-but-empty API would legitimately produce.
    function snapshotSkills()
        -- Row shape is identical for skills and weapon skills, modern and legacy arm alike:
        -- {rank, max}, with an unset rank/max coerced to zero. Shared here so the coercion is
        -- stated once instead of re-derived at each of the four call sites below.
        local function skillRow(rank, max)
            return { ["rank"] = rank or 0, ["max"] = max or 0 }
        end

        if not capture.ok("skills") then return nil, nil end

        if C_SkillInfo and C_SkillInfo.GetNumSkillLines and C_SkillInfo.GetSkillLineInfo then
            for i = C_SkillInfo.GetNumSkillLines(), 1, -1 do
                local info = C_SkillInfo.GetSkillLineInfo(i)
                if info and info.isHeader and info.isCollapsed and C_SkillInfo.ExpandSkillHeader then
                    C_SkillInfo.ExpandSkillHeader(i)
                end
            end

            local skills = {}
            local weaponSkills = {}
            for i = 1, C_SkillInfo.GetNumSkillLines() do
                local info = C_SkillInfo.GetSkillLineInfo(i)
                if info and not info.isHeader and (info.parentSkillLineID or 0) == 0 then
                    local row = skillRow(info.rank, info.maxRank)
                    if info.skillLineCategoryID == 11 or info.skillLineCategoryID == 9 then
                        -- ADR 0365 D1: the skill-line id rides beside rank/max (no key when nil).
                        row["id"] = info.skillID
                        -- ADR 0373 D1: the client's own category (11 primary, 9 secondary).
                        row["category"] = info.skillLineCategoryID
                        skills[info.name] = row
                    elseif info.skillLineCategoryID == 6 then
                        weaponSkills[info.name] = row
                    end
                end
            end
            return skills, weaponSkills
        end

        if not (GetNumSkillLines and GetSkillLineInfo) then return nil, nil end

        for i = GetNumSkillLines(), 1, -1 do
            local _, isHeader, isExpanded = GetSkillLineInfo(i)
            if isHeader and not isExpanded and ExpandSkillHeader then
                ExpandSkillHeader(i)
            end
        end

        local skills = {}
        local weaponSkills = {}
        local currentHeader = nil
        for i = 1, GetNumSkillLines() do
            local name, isHeader, _, rank, _, _, maxRank = GetSkillLineInfo(i)
            if isHeader then
                currentHeader = name
            elseif name and PROFESSION_HEADERS[currentHeader] then
                skills[name] = skillRow(rank, maxRank)
            elseif name and WEAPON_HEADERS[currentHeader] then
                weaponSkills[name] = skillRow(rank, maxRank)
            end
        end
        return skills, weaponSkills
    end
end

-- ── inventory: bags + bank (ADRs 0036/0099/0333) ────────────────────────────
-- One walk over a set of containers returns BOTH outputs (ADR 0099): the summed
-- quantity-by-itemID map (the ADR 0036 aggregate, unchanged use) AND the per-(bag,
-- slot) LAYOUT, derived from the same pass so the two can never disagree. A bank
-- container only ever reports real slots while the bank frame is open (a closed
-- bank returns 0 slots, which is why bank capture is gated on it).
--
-- layout = { [bag] = { ["size"] = N, ["bagid"] =, ["baglink"] =,        -- bagid/baglink:
--                      ["slots"] = { [slot] = { ["id"]=, ["n"]=, ["link"]= } } } }
-- the container ITEM itself (a Bottomless Bag, …), nil for the backpack 0 / base bank
-- -1, which aren't items. OCCUPIED slots only; an empty-but-sized bag still records its
-- size so the paperdoll draws the right grid. The full item ["link"] keeps random-suffix
-- /enchant fidelity (ADR 0021), exactly like gear — that's what the slot hover resolves.
--
-- ADR 0333: a container NUMBER's meaning is per client, not universal — the legacy
-- lists below are the Classic Era client's own numbering (bags 0–4, bank -1/5–11) and
-- are read UNTOUCHED on that arm. A client whose own `Enum.BagIndex` names
-- `CharacterBankTab_1` (D1) numbers containers differently (Forever: bags 0–5 including
-- its profession bag slot, bank 6–14) and is read LIVE from that client's own published
-- numbering instead (`carriedContainers`/`bankContainers` below), never from a second
-- hardcoded list.
local BAG_CONTAINERS  = { 0, 1, 2, 3, 4 }
local BANK_CONTAINERS = { -1, 5, 6, 7, 8, 9, 10, 11 }

-- D1: the arm is chosen by EXISTENCE, keyed specifically on `CharacterBankTab_1` —
-- Era ships its own `Enum.BagIndex` too, but it never names that key (it calls
-- container 6 `BankBag_1` instead), so the legacy arm above still wins there with no
-- further check. Never dereference `Enum` beyond this one test on the legacy arm.
local function modernContainerArm()
    return Enum and Enum.BagIndex and Enum.BagIndex.CharacterBankTab_1 ~= nil
end

-- D2: the live carried set. Legacy arm: the literal BAG_CONTAINERS above. Modern arm:
-- 0..NUM_TOTAL_EQUIPPED_BAG_SLOTS, read fresh on every call (never cached) so a live
-- client value — or a fresh derivation after /reload — is always reflected. ONE shared
-- set feeds both captureBags and buildConsumableCache.
local function carriedContainers()
    if not modernContainerArm() then return BAG_CONTAINERS end
    local set = {}
    for bag = 0, NUM_TOTAL_EQUIPPED_BAG_SLOTS do set[#set + 1] = bag end
    return set
end

-- D3: the live bank set. Legacy arm: the literal BANK_CONTAINERS above, unchanged.
-- Modern arm: every `Enum.BagIndex` entry whose
-- key matches `CharacterBankTab_N` — never -1 (the keyring there, D4) and never an
-- `AccountBankTab_N` (the account bank is not offered, D4) — sorted ascending so the
-- emitted section never depends on `pairs()` order.
local function bankContainers()
    if not modernContainerArm() then return BANK_CONTAINERS end
    local set = {}
    for key, bag in pairs(Enum.BagIndex) do
        if type(key) == "string" and key:match("^CharacterBankTab_%d+$") then
            set[#set + 1] = bag
        end
    end
    table.sort(set)
    return set
end

-- ADR 0332 D1: the ONE answer to "is this value secret", shared by every capture that
-- reads a possibly-secret value (captureStats, the item-tooltip walk, ADR 0345).
-- Detection is by EXISTENCE of the global `issecretvalue`: a client that lacks it
-- (Classic Era) has no secret-value system, so this always answers false there.
local function isSecretValue(v)
    return type(issecretvalue) == "function" and issecretvalue(v) == true
end

-- The ONE item-id-from-hyperlink parser (published as `ns.itemIdFromLink` for the ledger
-- files): the id of the first `|Hitem:<id>` in `link` (a bare link or a chat line carrying
-- one), nil for a non-string, a secret value or a string with no item link.
local function itemIdFromLink(link)
    if type(link) ~= "string" or isSecretValue(link) then return nil end
    local id = link:match("|Hitem:(%d+)")
    return id and tonumber(id) or nil
end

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
                    if ns.enqueueLink then ns.enqueueLink(info.hyperlink) end   -- ADR 0374 D9
                end
            end
            local box = { ["size"] = size, ["slots"] = slots }
            -- The bag's own item (its icon/name for the bag header). Skip the backpack
            -- (0) and base bank (-1) — not items — and read the equipped bag's link via
            -- its inventory slot. Best-effort: a nil read just leaves bagid/baglink unset.
            if bag > 0 and C_Container.ContainerIDToInventoryID then
                local invSlot = C_Container.ContainerIDToInventoryID(bag)
                local link = invSlot and GetInventoryItemLink("player", invSlot)
                local bid = itemIdFromLink(link)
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
-- Verified in-game on Classic Era 11508 (2026-06-12, re-verified 2026-08-04 per ADR
-- 0269): the legacy TradeSkill frame drives most professions (C_TradeSkillUI.GetAllRecipeIDs
-- is absent), and it reliably exposes each recipe's PRODUCT item link + name but NOT a
-- recipe/spell link (GetTradeSkillRecipeLink is defined but always returns nil to addon
-- callers). So `spell` stays 0 for this frame and the ingest keys recipes by product item
-- id + name instead (ADR 0038 amendment, 2026-06-12). We still populate `spell` best-effort
-- for any client that exposes it (e.g. C_TradeSkillUI, where the recipe id IS the spell id).
--
-- The legacy Craft frame (Enchanting et al.) is DIFFERENT (ADR 0269): its own
-- GetCraftRecipeLink is likewise always nil, but GetCraftItemLink returns an
-- `|Henchant:<spellId>|h` link for EVERY entry (even the ones that create an item), so the
-- spell id is read from there instead. That same link can never be parsed as an item link
-- (`|Hitem:`), so this frame's `item` stays 0 too — a real product, where one exists, is
-- resolved at query-read time via the `craft_spell` seed map, not captured here.


-- A profession-name read is untrustworthy in three ways: the API can answer nil
-- (no window open), the literal string "UNKNOWN" (a frame still loading/
-- transitioning between selections, ADR 0038/0268), or (ADR 0331 D3, measured on
-- C_TradeSkillUI.GetBaseProfessionInfo() with no window open) an empty string.
-- Every profession read in this file rejects all three the same way; shared here so
-- the predicate is stated once instead of re-derived at each call site.
local function unknownProfession(name)
    return name == nil or name == "UNKNOWN" or name == ""
end

-- `snapshotOpenProfession` is the ONE public entry point below (still called by
-- name elsewhere in the file); everything it alone depends on
-- (spellIdFromLink/snapshotTradeSkillUI/snapshotLegacyTradeSkill/snapshotLegacyCraft)
-- is scoped inside this `do` block rather than added as more top-level main-chunk
-- locals — Lua 5.1 caps a function (the main chunk included) at 200 ACTIVE locals
-- (ADR 0331). A `do...end` block, unlike a function wrapper, costs no upvalues and
-- its locals stop counting at `end`.
local snapshotOpenProfession
do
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
    --
    -- Open-profession NAME (ADR 0331 D3): GetTradeSkillLine() when it exists (unchanged
    -- -- and it wins even where GetBaseProfessionInfo also exists); otherwise, where
    -- Forever has no GetTradeSkillLine at all, GetBaseProfessionInfo().professionName.
    -- Both accessors are checked before either is called (D2) -- with neither present,
    -- or GetBaseProfessionInfo itself absent, profName stays nil and this returns nil
    -- exactly as an unknown profession does today, no error.
    local function snapshotTradeSkillUI()
        if not (C_TradeSkillUI and C_TradeSkillUI.GetAllRecipeIDs) then return nil end
        local profName
        local baseInfo
        if C_TradeSkillUI.GetBaseProfessionInfo then
            baseInfo = C_TradeSkillUI.GetBaseProfessionInfo()
        end
        if C_TradeSkillUI.GetTradeSkillLine then
            local _, name = C_TradeSkillUI.GetTradeSkillLine()
            profName = name
        elseif baseInfo then
            profName = baseInfo.professionName
        end
        if unknownProfession(profName) then return nil end
        -- ADR 0443 D1: a linked, guild or NPC crafting window shows recipes that are not
        -- this character's own; write nothing. Each accessor is presence-checked, and an
        -- absent one counts as "own window". Only the FIRST return is read.
        for _, kind in ipairs({ "IsTradeSkillLinked", "IsTradeSkillGuild", "IsNPCCrafting" }) do
            local fn = C_TradeSkillUI[kind]
            if fn and fn() then return nil end
        end
        -- ADR 0331 D3 amendment: measured on Forever that TRADE_SKILL_SHOW can name the
        -- NEW profession (above) while GetAllRecipeIDs still serves the PREVIOUS one's
        -- stale list -- opening Cooking right after Fishing answered Cooking/185 with
        -- Fishing's three ids. IsRecipeInSkillLine(recipeID, professionID) is the id-
        -- ownership source of truth; it only has a professionID to test against where
        -- GetBaseProfessionInfo supplied one, so the GetTradeSkillLine/Era path (no id)
        -- keeps filtering off and behaves exactly as before. IsRecipeInBaseSkillLine was
        -- measured false for every recipe and is deliberately never called.
        local baseProfessionID = baseInfo and baseInfo.professionID
        local known = {}
        for _, recipeID in ipairs(C_TradeSkillUI.GetAllRecipeIDs() or {}) do
            local info = C_TradeSkillUI.GetRecipeInfo(recipeID)
            if info and info.learned then
                local owned = true
                if C_TradeSkillUI.IsRecipeInSkillLine and baseProfessionID then
                    owned = C_TradeSkillUI.IsRecipeInSkillLine(recipeID, baseProfessionID)
                end
                if owned then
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
        end
        -- ADR 0443 D2: the base profession id stamps the section (0, the client's empty
        -- answer, counts as none).
        local sectionID = baseProfessionID
        if sectionID == 0 then sectionID = nil end
        return profName, known, sectionID
    end

    -- Legacy TradeSkill frame (GetNumTradeSkills / GetTradeSkillInfo / *Link).
    local function snapshotLegacyTradeSkill()
        if not (GetNumTradeSkills and GetTradeSkillInfo) then return nil end
        local profName = GetTradeSkillLine and GetTradeSkillLine() or nil
        -- GetTradeSkillLine() transiently returns the literal "UNKNOWN" while the frame
        -- is still loading; treat that as not-ready (a *_UPDATE event re-fires with the
        -- real name) so recipes are never filed under a bogus "UNKNOWN" profession.
        if unknownProfession(profName) then return nil end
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
        if unknownProfession(profName) then return nil end
        local n = GetNumCrafts()
        if not n or n == 0 then return nil end
        local known = {}
        for i = 1, n do
            local name, _, craftType = GetCraftInfo(i)
            if name and craftType ~= "header" then
                known[#known + 1] = {
                    ["spell"] = spellIdFromLink(GetCraftItemLink and GetCraftItemLink(i)) or 0,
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
    function snapshotOpenProfession()
        local prof, known, professionID = snapshotTradeSkillUI()
        if prof then return prof, known, professionID end
        prof, known = snapshotLegacyTradeSkill()
        if prof then return prof, known end
        return snapshotLegacyCraft()
    end
end

-- ── own auctions, modern arm (ADR 0322 D2) ───────────────────────────────────
-- `Enum.AuctionHouseTimeLeftBand` is a NAME -> int table whose names (not its
-- numeric ids, which the client could renumber) are the stable fact; mapped onto
-- the legacy 1-4 scale `ironledger/ingest_auctions.py` already expects (ADR 0323 D4's own
-- rule, reused here rather than invented fresh). 0 ("unknown") is the same default
-- the legacy arm's own missing GetAuctionItemTimeLeft already falls back to.
local TIMELEFT_BAND_NAME_TO_LEGACY = { Short = 1, Medium = 2, Long = 3, VeryLong = 4 }

-- `GetTimeLeftBandInfo(band)` answers that band's own lower/upper bound in
-- seconds (an unbounded top band answers a `nil` upper); a `timeLeftSeconds` maps
-- onto whichever band's bounds hold it (lo <= s < hi), by NAME. 0 when the enum is
-- missing entirely or no band's bounds hold the given seconds.
local function timeLeftBandFromSeconds(seconds)
    if type(seconds) ~= "number" then return 0 end
    local enum = Enum and Enum.AuctionHouseTimeLeftBand
    if type(enum) ~= "table" then return 0 end
    for name, band in pairs(enum) do
        local lo, hi = C_AuctionHouse.GetTimeLeftBandInfo(band)
        if type(lo) == "number" and seconds >= lo and (hi == nil or seconds < hi) then
            return TIMELEFT_BAND_NAME_TO_LEGACY[name] or 0
        end
    end
    return 0
end

-- Snapshot MY currently-posted auctions from `C_AuctionHouse.GetOwnedAuctions()`
-- (the modern arm's owner tab, read wholesale rather than by index like the legacy
-- GetNumAuctionItems("owner") walk below). Emits the SAME ["auctions"] row shape
-- (ADR 0048/0288) so ironledger/ingest_auctions.py needs no change at all: identity is
-- itemKey.itemID; count is quantity; buyout is the STACK total -- buyoutAmount is
-- already the stack total on an item row (one that carries an itemLink) but a
-- PER-UNIT price on a commodity row (never carries one), measured on both shapes;
-- link is the row's own itemLink, or (a commodity row has none to carry) whatever
-- C_Item.GetItemInfo resolves, nil if uncached; name likewise, ALWAYS read from
-- C_Item.GetItemInfo (never parsed out of a link, since a commodity row may have
-- none to parse); bid is always absent (bids are out of scope for the Forever
-- launch, ADR 0337 D10); timeleft is the legacy band position above.
local function snapshotOwnerAuctionsModern()
    local rows = C_AuctionHouse.GetOwnedAuctions()
    if type(rows) ~= "table" then return nil end
    local list = {}
    for _, row in ipairs(rows) do
        local key = row.itemKey
        local itemId = key and key.itemID
        if itemId then
            local quantity = row.quantity or 1
            local isCommodity = row.itemLink == nil
            local buyout = (row.buyoutAmount or 0) * (isCommodity and quantity or 1)
            local infoName, infoLink
            if C_Item and C_Item.GetItemInfo then
                infoName, infoLink = C_Item.GetItemInfo(itemId)
            end
            list[#list + 1] = {
                ["item"]     = itemId,
                ["link"]     = row.itemLink or infoLink,
                ["name"]     = infoName or "",
                ["count"]    = quantity,
                ["buyout"]   = buyout,
                ["bid"]      = nil,
                ["timeleft"] = timeLeftBandFromSeconds(row.timeLeftSeconds),
            }
        end
    end
    return list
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
--
-- ADR 0322 D1 -- arm selection by existence of `C_AuctionHouse`: the modern arm
-- (above) owns this snapshot entirely on a client that has it.
local function snapshotOwnerAuctions()
    if C_AuctionHouse and C_AuctionHouse.GetOwnedAuctions then
        return snapshotOwnerAuctionsModern()
    end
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

-- ── bidder-tab auctions (ADR 0175) ───────────────────────────────────────────
-- Snapshot auctions THIS character has an active BID on, from the "bidder" list — a
-- mirror of snapshotOwnerAuctions above but reading GetNumAuctionItems("bidder") /
-- GetAuctionItemInfo("bidder", i). highBidder (12th return) is truthy exactly when THIS
-- character currently holds the leading bid — the fact the suppression semantics (ADR
-- 0175 §3) need to distinguish "I lead" from "I was outbid".
local function snapshotBidderAuctions()
    if not GetNumAuctionItems then return nil end
    local n = GetNumAuctionItems("bidder")
    if not n then return nil end
    local list = {}
    for i = 1, n do
        -- Classic returns (name, texture, count, quality, canUse, level, levelColHeader,
        -- minBid, minIncrement, buyoutPrice, bidAmount, highBidder, bidderFullName,
        -- owner, ownerFullName, saleStatus, itemId, hasAllInfo).
        local name, _, count, _, _, _, _, minBid, _, buyout, bidAmount, highBidder = GetAuctionItemInfo("bidder", i)
        local link = GetAuctionItemLink and GetAuctionItemLink("bidder", i)
        local itemId = itemIdFromLink(link)
        local timeLeft = GetAuctionItemTimeLeft and GetAuctionItemTimeLeft("bidder", i) or 0
        if itemId then
            list[#list + 1] = {
                ["item"]        = itemId,
                ["link"]        = link,
                ["name"]        = name or "",
                ["count"]       = count or 1,
                ["buyout"]      = buyout or 0,
                ["bid"]         = (bidAmount and bidAmount > 0) and bidAmount or (minBid or 0),
                ["high_bidder"] = highBidder and true or false,
                ["timeleft"]    = timeLeft,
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
            if ns.enqueueLink then ns.enqueueLink(link) end   -- ADR 0374 D9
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
-- `snapshotReputation` is the ONE export the auction/gear/reputation capture cluster
-- below needs; `reputationRow` is private to it (ADR 0331: a `do...end` block costs no
-- upvalues, so its locals stop counting as active locals once `end` is reached).
local snapshotReputation
do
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

    snapshotReputation = function()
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
end

-- ── client identity stamp (ADR 0321 D3) ──────────────────────────────────────
-- Every capture stamps the client build it ran on, so a captured row's provenance
-- is never guessed after the fact. Existence-guarded throughout (ADR 0321 D1: never
-- branch on WOW_PROJECT_ID, only detect whether the accessor exists at all) — a
-- client build that lacks WOW_PROJECT_ID/GetBuildInfo entirely, or whose
-- GetBuildInfo returns fewer than 4 values, degrades field-by-field rather than
-- erroring or omitting the whole stamp.
local function clientStamp()
    local version, build, toc
    if GetBuildInfo then
        version, build, _, toc = GetBuildInfo()
    end
    return {
        ["project"] = WOW_PROJECT_ID,
        ["version"] = version,
        ["build"] = build,
        ["toc"] = toc,
    }
end

-- ADR 0481 D1: the one realm helper. Answers (realm id, realm name verbatim). The id is
-- the one embedded in the player's own GUID (ADR 0182's `Player-<realmId>-<serial>`
-- shape); `0` is a valid id and must not be treated as absent, and only a missing or
-- unmatched GUID yields nil, never an error. A nil name stays nil here; callers key it as "".
local function realmIdentity()
    local id
    local okGuid, guid = pcall(UnitGUID, "player")
    if okGuid and type(guid) == "string" then
        local m = guid:match("^Player%-(%d+)%-")
        if m then id = tonumber(m) end
    end
    return id, GetRealmName()
end

-- ADR 0578 R6: the key a character's entry is stored under, "<realm>.<name>" (a nil realm keys
-- as ""). The one builder; entry() and the account-wide sections that name their author use it.
ns.characterKey = function()
    local _, realm = realmIdentity()
    return (realm or "") .. "." .. unitName("player")
end

-- ── SavedVariables write ─────────────────────────────────────────────────────
-- Keyed by "Realm.Name" so one account-wide file holds every alt; the latest
-- snapshot for a character overwrites its own entry (ingest is idempotent and
-- latest-wins per section). The event dispatch decides WHICH sections refresh, so
-- a section is only overwritten when its source is currently readable.
local function entry()
    if not Ironledger_CaptureDB then
        Ironledger_CaptureDB = { ["v"] = SCHEMA_VERSION, ["chars"] = {} }
    end
    Ironledger_CaptureDB["v"] = SCHEMA_VERSION
    Ironledger_CaptureDB["chars"] = Ironledger_CaptureDB["chars"] or {}

    local realmId, realm = realmIdentity()
    realm = realm or ""
    local name = unitName("player")
    local key = ns.characterKey()

    local c = Ironledger_CaptureDB["chars"][key]
    -- ADR 0348 D1: a name reused by a NEW character (different guid) must not inherit the
    -- deleted one's sections or its monotonic level clamp; start from an empty entry.
    -- An entry with no stored guid (pre-guid capture) is reused as before.
    if type(c) == "table" and c["guid"] ~= nil and c["guid"] ~= UnitGUID("player") then
        c = nil
    end
    c = c or {}
    c["realm"] = realm
    c["name"] = name
    c["faction"] = UnitFactionGroup("player") or "Neutral"
    -- Guard the logout/reload stale read (ADR 0315): UnitLevel returns the login-time
    -- level during teardown (PLAYER_LOGOUT), one or more dings below the true current
    -- level. Level is monotonic in Classic Era (you cannot de-level), so the profile
    -- facet carries the previously stored level forward whenever the fresh read would
    -- regress it -- the same reason appendSession's own "lvl" clamp exists, extended
    -- here so EVERY facet capture (not just the session ring) inherits it.
    c["level"] = math.max(UnitLevel("player") or 0, c["level"] or 0)
    -- Class token, e.g. "PALADIN" (locale-independent, for color/crest; ADR 0054).
    -- UnitClass returns (localizedName, englishToken, classID); keep the token.
    c["class"] = select(2, UnitClass("player"))
    -- Race token, e.g. "Orc" (locale-independent, ADR 0339 D1). UnitRace returns
    -- (localizedName, englishToken, raceID); keep the token, unguarded like its
    -- neighbours -- it's a core unit accessor on every client (ADR 0321's registry).
    c["race"] = select(2, UnitRace("player"))
    -- Race id, UnitRace's 3rd return verbatim (ADR 0419 D1, amends 0339 D1): the token
    -- cannot tell Skyborne's two variants apart (95 High Order, 96 Windshaper). Unguarded,
    -- so a client with no third return removes a stored key (latest-wins).
    c["race_id"] = select(3, UnitRace("player"))
    -- Sex, the client's own integer verbatim (ADR 0369 D1: 1 unknown, 2 male, 3 female),
    -- unguarded like race -- a core unit accessor on every client (ADR 0321's registry).
    -- It picks the race portrait; only 2 and 3 do.
    c["sex"] = UnitSex("player")
    -- Rename-stable self GUID (ADR 0182): Player-<realmID>-<hexSerial>, assigned at
    -- character creation and unchanged by a display-name rename (though NOT stable across a
    -- realm transfer). Read dynamically each capture, not cached, so it always reflects the
    -- current unit.
    c["guid"] = UnitGUID("player")
    -- Client stamp + realm id (ADR 0321 D3): replaced WHOLESALE on every refresh,
    -- never merged, so a stale field from a previous client build can't survive a
    -- later one that no longer publishes it.
    c["client"] = clientStamp()
    -- Facets this client cannot capture (ADR 0353 D3): replaced wholesale on every refresh, in
    -- the same pass as the stamp, so it always describes the client the stamp names.
    c["unavailable"] = capture.report()
    c["realmId"] = realmId
    c["ts"] = time()
    Ironledger_CaptureDB["chars"][key] = c
    return c
end

-- ── Read API for other first-party addons (ADR 0639 D1/D4) ───────────────────
-- `Ironledger_Capture` is a global, read-only table: another addon (Ironledger_Professions) asks through
-- it and never reads `Ironledger_CaptureDB` itself. Neither call writes anything.
Ironledger_Capture = Ironledger_Capture or {}

local function isPositiveInteger(n)
    return type(n) == "number" and n == math.floor(n) and n > 0
end

-- Every captured character table on the logged-in character's realm id and faction, in no order.
local function sameScopeCharacters()
    local out = {}
    local chars = Ironledger_CaptureDB and Ironledger_CaptureDB["chars"]
    if type(chars) ~= "table" then return out end
    local realmId = (realmIdentity())
    local faction = UnitFactionGroup("player")
    for _, c in pairs(chars) do
        if type(c) == "table" and c["realmId"] == realmId and c["faction"] == faction then
            out[#out + 1] = c
        end
    end
    return out
end

-- GetHolders(itemId, exclude) -> array of { name =, qty = }: every character on the logged-in
-- character's realm id and faction (the dashboard's `item_holders` scope) whose name is not a key
-- of the `exclude` set and who holds the item in bags or bank (summed, qty > 0), most first then
-- by name. Always a fresh table, empty for no holder or a nil / non-number / non-positive id.
-- The logged-in character's entry is its latest bag capture (retaken on every bag change).
function Ironledger_Capture.GetHolders(itemId, exclude)
    local out = {}
    if not isPositiveInteger(itemId) then return out end
    local me = unitName("player")
    for _, c in ipairs(sameScopeCharacters()) do
        if c["name"] == me or not (exclude and exclude[c["name"]]) then
            local qty = 0
            for _, section in ipairs({ "bags", "bank" }) do
                local items = type(c[section]) == "table" and c[section]["items"]
                if type(items) == "table" then qty = qty + (tonumber(items[itemId]) or 0) end
            end
            if qty > 0 then out[#out + 1] = { name = c["name"], qty = qty } end
        end
    end
    table.sort(out, function(a, b)
        if a.qty ~= b.qty then return a.qty > b.qty end
        return a.name < b.name
    end)
    return out
end

-- GetSkill(skillLineId) -> the character's rank in the profession skill line with that id, or
-- nil when it has none. Answered from `snapshotSkills()`'s rows (their `id` is the client's
-- `skillID`, ADR 0365 D1), matched on the id and never on the name.
function Ironledger_Capture.GetSkill(skillLineId)
    local skills = snapshotSkills()
    if type(skills) ~= "table" then return nil end
    for _, row in pairs(skills) do
        if row["id"] ~= nil and row["id"] == skillLineId then return row["rank"] end
    end
    return nil
end

-- AnyHasSkill(skillLineId, exclude) -> true when a character of the logged-in realm id and faction
-- not named in the `exclude` set has a captured skills row with that `id` (rank irrelevant). The
-- logged-in character is read live and never excluded. Junk ids and junk rows answer false.
function Ironledger_Capture.AnyHasSkill(skillLineId, exclude)
    if not isPositiveInteger(skillLineId) then return false end
    if Ironledger_Capture.GetSkill(skillLineId) ~= nil then return true end
    local me = unitName("player")
    for _, c in ipairs(sameScopeCharacters()) do
        if c["name"] ~= me and not (exclude and exclude[c["name"]])
           and type(c["skills"]) == "table" then
            for _, row in pairs(c["skills"]) do
                if type(row) == "table" and row["id"] == skillLineId then return true end
            end
        end
    end
    return false
end

-- GetCrafters(skillLineId, spellId, productId, exclude) -> array of { name =, rank =, known = }
-- (ADR 0682 D5): every character of the logged-in realm id and faction, other than the logged-in
-- one and not named in the `exclude` set, with a captured skills row whose `id` is the line (a
-- skill-line id, never a name). `known` is true when its captured `recipes` hold the spell id or
-- the product id (a nil or non-positive one is not looked for) in a section whose `professionID`
-- is the line. Sorted by name; always a fresh table, empty for a non-positive-integer line. Reads
-- only, never writes.
function Ironledger_Capture.GetCrafters(skillLineId, spellId, productId, exclude)
    local out = {}
    if not isPositiveInteger(skillLineId) then return out end
    local me = unitName("player")
    for _, c in ipairs(sameScopeCharacters()) do
        if c["name"] ~= me and not (exclude and exclude[c["name"]])
           and type(c["skills"]) == "table" then
            local rank
            for _, row in pairs(c["skills"]) do
                if type(row) == "table" and row["id"] == skillLineId then rank = row["rank"]; break end
            end
            if rank ~= nil then
                local known = false
                if type(c["recipes"]) == "table" then
                    for _, section in pairs(c["recipes"]) do
                        if type(section) == "table" and section["professionID"] == skillLineId
                           and type(section["known"]) == "table" then
                            for _, r in ipairs(section["known"]) do
                                if type(r) == "table"
                                   and ((isPositiveInteger(spellId) and r["spell"] == spellId)
                                        or (isPositiveInteger(productId) and r["item"] == productId)) then
                                    known = true
                                    break
                                end
                            end
                        end
                        if known then break end
                    end
                end
                out[#out + 1] = { name = c["name"], rank = rank, known = known }
            end
        end
    end
    table.sort(out, function(a, b) return a.name < b.name end)
    return out
end

local function captureSkills()
    local skills, weaponSkills = snapshotSkills()
    -- ADR 0331 D2: neither skill API is present (or has become unavailable
    -- mid-session) — write nothing, leaving the prior snapshot (if any) intact.
    if skills == nil then return end
    local c = entry()
    c["skills"] = skills
    c["weapon_skills"] = weaponSkills   -- ADR 0169: same event, same latest-wins overwrite
    -- ADR 0443 D4: a profession that left the snapshot has its recipe section cleared.
    -- Only id-bearing rows count; a snapshot with none proves nothing.
    local ids, any = {}, false
    for _, row in pairs(skills) do
        if row["id"] then ids[row["id"]] = true; any = true end
    end
    if any and c["recipes"] then
        for _, section in pairs(c["recipes"]) do
            local pid = section["professionID"]
            if pid and not ids[pid] and section["known"] and #section["known"] > 0 then
                section["known"] = {}
                section["ts"] = time()
            end
        end
    end
end

-- ── skill-up event stream (ADR 0116) ────────────────────────────────────────
-- Extends (does not replace) the latest-wins ["skills"] snapshot above with a
-- per-point, append-only ["skill_events"] ring ({ts, skill, level}), FIFO-capped
-- at SKILL_EVENT_CAP. Two capture paths feed it:
--   * PRIMARY — CHAT_MSG_SKILL: parse the enUS skill-up line synchronously and
--     append one event per message.
--   * SAFETY NET — SKILL_LINES_CHANGED: diff the current skill snapshot against
--     the last-known ranks (seeded WITHOUT emitting on PLAYER_LOGIN, forward-
--     only) and append one event, at the new rank, for any skill that increased.
-- Cross-handler duplicates (both paths firing for the same tick) are dedup'd at
-- ingest via the content key (realm, name, ts, skill), not here — the addon may
-- append freely from both paths.
-- `captureSkillMsg`/`seedSkillRanks`/`diffSkillRanks` are the exports the event handlers
-- below call; `appendSkillEvent`/`lastSkillRanks` are private to this stream (ADR 0331: a
-- `do...end` block costs no upvalues, so its locals stop counting once `end` is reached).
local captureSkillMsg
local seedSkillRanks
local diffSkillRanks
do
    local function appendSkillEvent(skill, level)
        ns.ringAppend("skill_events", { ["ts"] = time(), ["skill"] = skill, ["level"] = level }, SKILL_EVENT_CAP)
        -- FIFO ring: evict the oldest entry past the cap.
    end

    -- CHAT_MSG_SKILL primary path: the enUS pattern is "Your skill in X has increased
    -- to N." A non-matching (non-enUS) line appends nothing and falls through to the
    -- SKILL_LINES_CHANGED safety net below (ADR 0116 gotcha 1). Skill-agnostic by
    -- design: no profession-type filter (secondary skills captured too, gotcha 2).
    captureSkillMsg = function(msg)
        local skill, level = msg:match("Your skill in (.+) has increased to (%d+)")
        if not skill then return end
        appendSkillEvent(skill, tonumber(level))
    end

    -- Forward-only last-known-ranks baseline (ADR 0116 Decision). Populated on
    -- PLAYER_LOGIN WITHOUT emitting events, so pre-existing ranks are never
    -- back-filled as skill-ups; the SKILL_LINES_CHANGED safety net below diffs
    -- against this table and updates it after each diff.
    local lastSkillRanks = {}
    seedSkillRanks = function()
        -- ADR 0331 D2: no skill API at all yet -- seed an empty baseline rather than nil,
        -- so diffSkillRanks below never indexes a nil table.
        lastSkillRanks = snapshotSkills() or {}
    end

    -- SKILL_LINES_CHANGED safety net: diff the current skill snapshot against the
    -- last-known ranks and append one event, at the NEW rank, for each skill whose
    -- rank increased (not already captured by the chat handler this tick). A skill
    -- with no prior known rank (never seeded) is recorded as a new baseline, not
    -- emitted — same forward-only rule as the login seed.
    diffSkillRanks = function()
        local current = snapshotSkills()
        -- ADR 0331 D2: neither skill API is present -- nothing to diff, and the prior
        -- baseline is left in place for whenever the API comes back.
        if current == nil then return end
        for name, info in pairs(current) do
            local prior = lastSkillRanks[name]
            if prior and info.rank and prior.rank and info.rank > prior.rank then
                appendSkillEvent(name, info.rank)
            end
        end
        lastSkillRanks = current
    end
end

local function captureBags()
    local items, containers = snapshotContainers(carriedContainers())
    entry()["bags"] = { ["ts"] = time(), ["items"] = items, ["containers"] = containers }
end

-- Only write the bank section when the bank frame is open (otherwise the prior,
-- possibly-stale snapshot is left intact, as ADR 0036 requires).
local bankOpen = false
local function captureBank()
    if not bankOpen then return end
    local items, containers = snapshotContainers(bankContainers())
    entry()["bank"] = { ["ts"] = time(), ["items"] = items, ["containers"] = containers }
end

-- Replace only the open profession's sub-entry; other professions' last-known
-- lists are left untouched until their own windows are opened (ADR 0038).
local function captureRecipes()
    local profName, known, professionID = snapshotOpenProfession()
    -- Skip an empty/not-ready capture: TRADE_SKILL_SHOW can fire before the recipe
    -- list is populated, and every openable profession knows at least its starter
    -- recipes — so an empty list means "not ready", not "knows nothing". The
    -- matching *_LIST_UPDATE/*_UPDATE event re-fires once the data is loaded.
    if not profName or not known or #known == 0 then return end
    local c = entry()
    c["recipes"] = c["recipes"] or {}
    -- ADR 0443 D3: merge the read into the stored list by recipe name (a read entry
    -- replaces the stored entry of that name, stored-only names are kept, a repeated
    -- name keeps its last entry, a nameless entry is dropped).
    local section = c["recipes"][profName]
    local merged, index = {}, {}
    local function put(r)
        local name = r["name"]
        if name == nil or name == "" then return end
        local at = index[name]
        if at then merged[at] = r else merged[#merged + 1] = r; index[name] = #merged end
    end
    if section and section["known"] then
        for _, r in ipairs(section["known"]) do put(r) end
    end
    for _, r in ipairs(known) do put(r) end
    local out = { ["ts"] = time(), ["known"] = merged }
    -- ADR 0443 D2: stamp the profession id; a pre-v112 section without one gets it now.
    out["professionID"] = professionID or (section and section["professionID"])
    c["recipes"][profName] = out
end

-- ── auction endings ledger (ADR 0288) ────────────────────────────────────────
-- Group a list of owner-auction rows by the stable identity item:count:buyout — the
-- same key captureBids already uses (ADR 0187 §1) — preserving each group's DOCUMENT
-- order (the order the rows appear in `list`).
-- `ahOpen`/`captureAuctions`/`captureBids`/`captureGear`/`captureReputation` are the
-- exports this cluster's handlers touch directly; everything else here (the auction-
-- endings diff helpers, the reputation re-entry guard) is private to it (ADR 0331: a
-- `do...end` block costs no upvalues, so its locals stop counting once `end` is reached).
local ahOpen
-- ADR 0322 D2 -- caps the modern arm's own proactive QueryOwnedAuctions request at
-- one per open: sent either right away (AUCTION_HOUSE_SHOW, throttle already ready)
-- or deferred to the first AUCTION_HOUSE_THROTTLED_SYSTEM_READY while still open --
-- never both, and never a second time off a later READY in the same open.
local aucOwnedQueriedThisOpen = false
-- ADR 0322 R7 -- a post (AUCTION_HOUSE_AUCTION_CREATED) asks for the owner list
-- AGAIN, independent of the once-per-open flag above: ready now sends immediately,
-- not ready marks this pending so the NEXT AUCTION_HOUSE_THROTTLED_SYSTEM_READY (while
-- still open) flushes it. Several posts before the flush set the same flag more than
-- once, so they coalesce into exactly one pending (hence one flushed) request.
local aucOwnedPostQueryPending = false
local captureAuctions
local captureBids
local captureGear
local captureReputation
do
    local function groupAuctionsByIdentity(list)
        local groups = {}
        for _, row in ipairs(list) do
            local key = row["item"] .. ":" .. row["count"] .. ":" .. row["buyout"]
            local g = groups[key]
            if not g then g = {}; groups[key] = g end
            g[#g + 1] = row
        end
        return groups
    end

    -- D3: within each identity group, sort BOTH the prior and the fresh members by
    -- timeleft DESCENDING and greedily match each prior member to the LARGEST not-yet-
    -- consumed fresh member whose timeleft is at most the prior member's own (an
    -- auction's timeleft only ever falls across its life, so a freshly reposted stack —
    -- band 4 — can never absorb an about-to-expire one — band 1). Prior members left
    -- unmatched are the endings, returned in the ORIGINAL prior-list document order (never
    -- the sorted order) — a plain count subtraction (max(0, prior_n - now_n)) would
    -- silently lose an ending whenever a same-price repost masks it.
    local function byTimeleftDescending(a, b) return a["timeleft"] > b["timeleft"] end

    local function findAuctionEndings(priorList, freshList)
        local priorGroups = groupAuctionsByIdentity(priorList)
        local freshGroups = groupAuctionsByIdentity(freshList)

        local matched = {}   -- set: matched[priorRow] = true (keyed by table identity)
        for key, priorMembers in pairs(priorGroups) do
            local freshMembers = freshGroups[key] or {}
            -- priorMembers/freshMembers are per-group arrays freshly built by
            -- groupAuctionsByIdentity above and read nowhere else, so sorting them
            -- in place is safe: it never reorders priorList itself, whose OWN
            -- document order the endings result below is read back in.
            table.sort(priorMembers, byTimeleftDescending)
            table.sort(freshMembers, byTimeleftDescending)

            local consumed = {}
            for _, priorRow in ipairs(priorMembers) do
                for fi, freshRow in ipairs(freshMembers) do
                    if not consumed[fi] and freshRow["timeleft"] <= priorRow["timeleft"] then
                        consumed[fi] = true
                        matched[priorRow] = true
                        break
                    end
                end
            end
        end

        local endings = {}
        for _, row in ipairs(priorList) do
            if not matched[row] then
                endings[#endings + 1] = row
            end
        end
        return endings
    end

    -- Append one row per ending to the lazily-created, FIFO-capped ["auctionEndings"] ring
    -- (the captureMailMoney idiom): every payload field is copied VERBATIM from the
    -- unmatched PRIOR row (its last observed state), never from a fresh row.
    local function appendAuctionEndings(c, endings, ts, prevTs)
        if #endings == 0 then return end
        for _, row in ipairs(endings) do
            local ringRow = {
                ["ts"] = ts, ["prevTs"] = prevTs, ["item"] = row["item"], ["link"] = row["link"],
                ["name"] = row["name"], ["count"] = row["count"], ["buyout"] = row["buyout"],
                ["bid"] = row["bid"], ["timeleft"] = row["timeleft"],
            }
            ns.ringAppendTo(c, "auctionEndings", ringRow, AUCTION_ENDING_CAP)
        end
    end

    -- Only write the auctions section while the AH is open (otherwise the prior,
    -- possibly-stale snapshot is left intact, as ADR 0048 requires — bank-style). An
    -- empty owner list while the AH IS open is a genuine "nothing posted" and clears it.
    --
    -- D2: BEFORE replacing ["auctions"], diff the fresh owner list against the PRIOR
    -- ["auctions"]["list"] still in SavedVariables (persists across a reload/relog, so an
    -- ending is caught across a logout the same way it is caught across a mailbox trip) and
    -- append a row per disappeared auction. D5: a phantom ending (the owner list reporting
    -- short while still streaming) is recorded raw, never guarded against here — capture
    -- stays faithful to what the API reported (ADR 0007); a phantom ending never matches a
    -- classifying mail downstream, so it is inert by construction.
    ahOpen = false
    captureAuctions = function()
        if not ahOpen then return end
        local list = snapshotOwnerAuctions()
        if not list then return end  -- owner list not readable yet

        -- One `now` for both writes (the captureBids idiom): an ending's `ts` MUST equal
        -- the `ts` of the snapshot that observed it, because the NEXT diff reads that same
        -- value back as its `prevTs` — two separate time() calls could straddle a second
        -- and leave a one-second hole between consecutive observation windows.
        local now = time()
        local c = entry()
        local prior = c["auctions"]
        if type(prior) == "table" and type(prior["list"]) == "table" then
            -- findAuctionEndings only READS priorList (via groupAuctionsByIdentity's
            -- ipairs walk); it never mutates it, so the prior snapshot can be passed
            -- straight through with no defensive copy.
            local endings = findAuctionEndings(prior["list"], list)
            appendAuctionEndings(c, endings, now, prior["ts"])
        end

        c["auctions"] = { ["ts"] = now, ["list"] = list }
    end

    -- Only write the bids section while the AH is open — mirror of captureAuctions/ADR 0175.
    -- A stale prior snapshot is left intact while the AH is closed; an empty bidder list
    -- while the AH IS open is a genuine "no active bids" and clears it.
    --
    -- placed_ts carry-forward (ADR 0187 §1): stamp each row with a first-seen client
    -- timestamp so "how long has my bid led" is derivable later. Match each new row to the
    -- PREVIOUS saved snapshot by the stable auction identity item:count:buyout; inherit the
    -- prior placed_ts only when that prior entry existed, WAS leading, and the new row is
    -- STILL leading (an unbroken streak) — otherwise stamp a fresh time() now. That covers a
    -- brand-new bid, a bid currently outbid, and a reclaim after Classic drops an outbid
    -- bidder off the list entirely (reappearance is a genuine reset, not a continuation).
    captureBids = function()
        if not ahOpen then return end
        local list = snapshotBidderAuctions()
        if not list then return end  -- bidder list not readable yet

        local priorList = entry()["bids"]
        local priorByKey = {}
        if type(priorList) == "table" and type(priorList["list"]) == "table" then
            for _, row in pairs(priorList["list"]) do
                local key = row["item"] .. ":" .. row["count"] .. ":" .. row["buyout"]
                priorByKey[key] = row
            end
        end

        local now = time()
        for _, row in ipairs(list) do
            local key = row["item"] .. ":" .. row["count"] .. ":" .. row["buyout"]
            local prior = priorByKey[key]
            if row["high_bidder"] and prior and prior["high_bidder"] and prior["placed_ts"] then
                row["placed_ts"] = prior["placed_ts"]
            else
                row["placed_ts"] = now
            end
        end

        entry()["bids"] = { ["ts"] = now, ["list"] = list }
    end

    -- Gear is always readable, so (unlike bank/auctions) capture is unconditional.
    captureGear = function()
        entry()["gear"] = { ["ts"] = time(), ["items"] = snapshotGear() }
    end

    -- Reputation is always readable; latest-wins overwrite like gear (ADR 0100). The walk
    -- is pcall-guarded so any reputation-API drift skips the capture rather than erroring,
    -- and an empty result (API not ready) never clobbers a known snapshot — every character
    -- has at least its race/city factions, so zero factions means "not readable", not "none".
    --
    -- Re-entry guard (GitHub #29): snapshotReputation() calls ExpandAllFactionHeaders(),
    -- and the real client fires UPDATE_FACTION SYNCHRONOUSLY from inside that call — the
    -- handler table below routes UPDATE_FACTION straight back into captureReputation. With
    -- no guard that is captureReputation -> snapshotReputation -> ExpandAllFactionHeaders ->
    -- UPDATE_FACTION -> captureReputation -> ... until the real C stack overflows; the pcall
    -- here only observes the error AFTER the stack is already gone, so it cannot substitute
    -- for one. The flag is set BEFORE snapshotReputation can reach ExpandAllFactionHeaders,
    -- so a nested re-entry (from either the UPDATE_FACTION handler or the PLAYER_LOGIN seed
    -- call) returns immediately instead of recursing, and it is cleared unconditionally
    -- right after the pcall — on the success path and the caught-error path alike — so one
    -- bad walk can never wedge reputation capture off for the rest of the session.
    local reputationCaptureInProgress = false
    captureReputation = function()
        if reputationCaptureInProgress then return end
        reputationCaptureInProgress = true
        local ok, factions = pcall(snapshotReputation)
        reputationCaptureInProgress = false
        if not ok or type(factions) ~= "table" or #factions == 0 then return end
        entry()["reputation"] = { ["ts"] = time(), ["factions"] = factions }
    end
end

-- ── guild membership + roster (ADR 0123) ─────────────────────────────────────
-- Own guild affiliation is GetGuildInfo("player") -> guildName, rankName, rankIndex
-- (all nil when unguilded). The full roster is read via GetNumGuildMembers() +
-- GetGuildRosterInfo(i) (name, rankName, rankIndex, level, classStr at slots 1-5;
-- classStr is the LOCALE display string, not the class token — the token is not
-- exposed for guild members) plus the dedicated GetGuildRosterLastOnline(i) for
-- lastOnline. Both ["guild"] and ["guildRoster"] are latest-wins, written together
-- in the SAME GUILD_ROSTER_UPDATE callback (triggered by GuildRoster(), called on
-- PLAYER_GUILD_UPDATE + PLAYER_LOGIN, since the roster download is asynchronous).
-- The roster walk is pcall-guarded so a not-yet-downloaded / erroring roster API
-- degrades to "no roster captured this flush" rather than crashing the addon — the
-- guild block (from the separate, synchronous GetGuildInfo call) still lands.
-- `captureGuild`/`captureFlightpoints`/`captureGearOnItemInfo` are the exports this
-- cluster's handlers call directly; `snapshotGuildRoster`/`gearIncomplete`/
-- `gearInfoPending` are private to it (ADR 0331: a `do...end` block costs no upvalues,
-- so its locals stop counting once `end` is reached). `scheduleGearRecapture` is exported
-- too, since PLAYER_LOGIN calls it inline.
local captureGuild
local captureFlightpoints
local scheduleGearRecapture
local captureGearOnItemInfo
do
    local function snapshotGuildRoster()
        local num = GetNumGuildMembers()
        local list = {}
        for i = 1, (num or 0) do
            local name, rankName, rankIndex, level, classStr = GetGuildRosterInfo(i)
            if name then
                local lastOnline = GetGuildRosterLastOnline and GetGuildRosterLastOnline(i)
                list[#list + 1] = { ["name"] = name, ["rankName"] = rankName,
                                    ["rankIndex"] = rankIndex, ["level"] = level,
                                    ["classStr"] = classStr, ["lastOnline"] = lastOnline }
            end
        end
        return list
    end

    -- Written in GUILD_ROSTER_UPDATE: refresh ["guild"] (nil-safe skip when unguilded)
    -- then, best-effort, wholesale-overwrite ["guildRoster"] with the current roster
    -- (latest-wins — the guild-mate who left is gone, not appended-to; ADR 0123).
    -- The just-downloaded roster's OWN entry (matched by player name) is the freshest
    -- rank source when available — GetGuildInfo's cached rank return can lag one
    -- roster refresh behind a same-tick promotion/demotion — falling back to
    -- GetGuildInfo's rank fields when the roster is unreadable (pcall-guard tripped).
    captureGuild = function()
        local guildName, rankName, rankIndex = GetGuildInfo("player")
        if not guildName then return end   -- unguilded: nil-safe skip (ADR 0123)

        local ok, roster = pcall(snapshotGuildRoster)
        if ok and type(roster) == "table" then
            local playerName = unitName("player")
            for _, m in ipairs(roster) do
                if m["name"] == playerName then
                    rankName, rankIndex = m["rankName"], m["rankIndex"]
                    break
                end
            end
        end

        local c = entry()
        c["guild"] = { ["ts"] = time(), ["guildName"] = guildName, ["rankName"] = rankName,
                       ["rankIndex"] = rankIndex }
        if ok and type(roster) == "table" then
            c["guildRoster"] = roster
        end
    end

    -- Known flight points (ADR 0127, flight-points half). The taxi-map node API
    -- (NumTaxiNodes/TaxiNodeName/TaxiNodeGetType) is only valid WHILE the map is open, and
    -- only exposes the character's CURRENT continent's nodes with per-open, unstable indices
    -- — so this MERGES each visible node into an accumulate-by-name MAP rather than wholesale-
    -- replacing (a Kalimdor open must not drop the previously-learned Eastern Kingdoms nodes).
    -- A zero-node read (map closed / API dark) is a harmless no-op: it must NEVER clear the
    -- accumulated set. Taxi SPEND is deliberately NOT captured here — it is canonical in
    -- Journalator's journal_taxi (ADR 0158); building a ["taxispend"] facet would duplicate it.
    captureFlightpoints = function()
        local num = NumTaxiNodes and NumTaxiNodes() or 0
        if not num or num == 0 then return end  -- map not open / dark API: no-op, never clears

        local c = entry()
        c["flightpoints"] = c["flightpoints"] or { ["nodes"] = {} }
        c["flightpoints"]["nodes"] = c["flightpoints"]["nodes"] or {}
        local nodes = c["flightpoints"]["nodes"]
        local now = time()
        c["flightpoints"]["ts"] = now

        for i = 1, num do
            local name = TaxiNodeName(i)
            local ntype = TaxiNodeGetType(i)
            if name and name ~= "" then
                nodes[name] = { ["type"] = ntype, ["ts"] = now }
            end
        end
    end

    -- Equipped-item links are usually UNCACHED at PLAYER_LOGIN: the client has the item
    -- id but not the full item record yet, so GetInventoryItemLink returns a link with an
    -- empty "[]" name (and no random-suffix/enchant detail). The full record streams in a
    -- moment later (GET_ITEM_INFO_RECEIVED), so re-capture on a short delay AND when item
    -- info arrives, by which point links come through complete. captureGear wholesale-
    -- overwrites, so the latest (fullest) capture wins (ADR 0049/0054 link-fidelity fix).
    scheduleGearRecapture = function()
        ns.after(2, captureGear)
        ns.after(6, captureGear)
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
    local armGearInfo = ns.debounce(1, function() captureGear() end)
    captureGearOnItemInfo = function()
        if not gearIncomplete() then return end
        armGearInfo()
    end
end

-- Only write the mail section while a mailbox is open (otherwise the prior, possibly
-- stale snapshot is left intact, bank/auction-style). An empty inbox while the mailbox
-- IS open is a genuine "nothing to collect" and clears the section.
local mailOpen = false
-- The current open dungeon/raid run, if any (ADR 0108). Forward-declared here, above
-- captureLoot, because the loot handler stamps the run's instanceID onto each pickup
-- (dungeon-attributed loot). The run state machine that owns it is defined far below.
local openRun = nil
local function captureMail()
    if not mailOpen then return end
    local mails = snapshotInbox()
    if not mails then return end  -- inbox API not readable yet
    entry()["mail"] = { ["ts"] = time(), ["list"] = mails }
end

-- ── received-mail item inflow (ADR 0129) ─────────────────────────────────────
-- Append-only per-item collect ledger: one entry per ATTACHMENT actually collected,
-- {ts, sender, itemId, name, qty}. Populated by SECURE POST-HOOKS on the two calls the
-- UI (or any auto-loot addon) makes to collect mail — TakeInboxItem(index, itemIndex)
-- (one attachment) and AutoLootMailItem(index) (ALL of one mail's attachments; the
-- caller below iterates the slots, gotcha 2). hooksecurefunc runs the post-hook
-- SYNCHRONOUSLY right after the original call; the local inbox cache is NOT cleared
-- until the server acks later (MAIL_INBOX_UPDATE), so GetInboxItem/GetInboxHeaderInfo
-- still read the attachment at hook time — the reliability note this ADR relies on.
--
-- Money-only mail has no item slot: GetInboxItem returns a nil itemID and no link, so
-- itemId resolves nil and NO row is appended (gotcha 1). The cash leg of a collect is no
-- longer delegated to Journalator (ADR 0202 retracts that delegation — it was silently
-- losing receipts): it is captured first-party below by armMailCash, a sibling hook
-- on TakeInboxMoney. `ts` defaults to time() but may be passed explicitly so every item
-- collected by one AutoLootMailItem call shares the SAME timestamp (gotcha 2).
-- `armMailReceived`/`armMailCash` are called only by the hook installers inside the
-- `do...end` block below, so neither needs to escape it (ADR 0331: a `do...end` block
-- costs no upvalues, so its locals stop counting once `end` is reached).
-- ── shared helpers (ADR 0404 D5, D6, D7) ─────────────────────────────────────────
-- One balance reader, one balance-rise queue, one carried-count walk and one window
-- constant, on the namespace so the mail block below and every ledger file share them.
-- (No locals: ADR 0331's cap.) Nothing here is ledger-gated; each caller keeps its own gate.
ns.LEDGER_WINDOW_SEC = 10   -- D7: an element is attributed to a hook only this soon after it

-- The elements of `list` no older than the window as of `now`, oldest first. `stamp(el)`
-- is the element's time; by default the element's own `ts`.
ns.freshWithin = function(list, now, stamp)
    local live = {}
    for _, el in ipairs(list) do
        local ts = stamp and stamp(el) or el.ts
        if now - ts <= ns.LEDGER_WINDOW_SEC then live[#live + 1] = el end
    end
    return live
end

-- The player's copper as a clean number, or nil when GetMoney is absent, raises or is secret.
ns.readBalance = function()
    if not GetMoney then return nil end
    local ok, v = pcall(GetMoney)
    return ok and ns.cleanNumber(v) or nil
end

-- D5: a queue of pending money changes. `q:push(amount, book)` queues an element with a
-- signed amount (the baseline balance is read when it lands on an empty queue);
-- `q:onPlayerMoney()` refreshes the baseline, drops elements older than the window, then
-- books the OLDEST element whose amount equals the change (D1) or, when none does, the
-- consecutive run of two or more live elements (earliest start, shortest there) whose
-- signed amounts sum to it, each booked in push order (ADR 0408 D2); one booking per
-- event. `q:clear()` empties it. Each caller owns its own instance.
ns.newBalanceQueue = function()
    local q = { elements = {}, baseline = nil }
    function q:push(amount, book)
        if #self.elements == 0 then self.baseline = ns.readBalance() end
        local element = { ts = time(), amount = amount, book = book }
        self.elements[#self.elements + 1] = element
        return element
    end
    function q:onPlayerMoney()
        local balance = ns.readBalance()
        local previous = self.baseline
        if balance then self.baseline = balance end
        if #self.elements == 0 then return end
        self.elements = ns.freshWithin(self.elements, time())
        if not balance or not previous then return end
        local change = balance - previous
        if change == 0 then return end
        local els = self.elements
        for i, el in ipairs(els) do
            if el.amount == change then
                table.remove(els, i)
                if el.book then el.book(el) end
                return
            end
        end
        -- ADR 0408 D2: no single element equals the change, so a coalesced event may be a
        -- consecutive run: earliest start, shortest there, booked together in push order.
        for first = 1, #els - 1 do
            local sum = els[first].amount
            for last = first + 1, #els do
                sum = sum + els[last].amount
                if sum == change then
                    local run = {}
                    for k = first, last do run[#run + 1] = els[k] end
                    for _ = first, last do table.remove(els, first) end
                    for _, el in ipairs(run) do
                        if el.book then el.book(el) end
                    end
                    return
                end
            end
        end
    end
    function q:clear()
        self.elements = {}
        self.baseline = nil
    end
    return q
end

-- D6: `visit(itemId, count)` is called once per occupied carried slot (ADR 0352); nothing
-- is visited when this client lacks the container accessors.
ns.walkCarried = function(visit)
    if type(C_Container) ~= "table" or not C_Container.GetContainerNumSlots
        or not C_Container.GetContainerItemInfo then
        return
    end
    for _, bag in ipairs(carriedContainers()) do
        local size = C_Container.GetContainerNumSlots(bag)
        if size and size > 0 then
            for slot = 1, size do
                local info = C_Container.GetContainerItemInfo(bag, slot)
                if info and info.itemID then visit(info.itemID, info.stackCount or 1) end
            end
        end
    end
end

do
    -- ADR 0404: a hook-time read is a PENDING collection, committed only when what it
    -- delivered shows: the carried-bag count rises (items, D1), the balance rises (cash,
    -- D3). The inbox cache is never the confirmation (Open All re-indexes it). Pending
    -- entries live in memory and are never written to Ironledger_CaptureDB.
    local armSeq = 0
    local itemState = {}      -- itemId -> { base = carried count when armed, committed = qty, list = {entries} }
    local recentItems = {}    -- committed entries still inside the retry window (R1)
    local mailCollectedFns = {}
    local mailMoneyFns = {}
    local cashQueue = ns.newBalanceQueue()
    local cashRecent = {}     -- receipts armed (pending or booked) inside the retry window (R1)

    local function packN(...) return { n = select("#", ...), ... } end

    -- R4: the invoice is nil when the accessor is absent or its first return (the invoice
    -- type) is nil. The second return (ADR 0398) is true iff the accessor exists and answered
    -- without error, so an invoice-less mail is told apart from an unread invoice.
    local function readInvoice(index)
        if type(GetInboxInvoiceInfo) ~= "function" then return nil, false end
        local ok, r = pcall(function() return packN(GetInboxInvoiceInfo(index)) end)
        if not ok then return nil, false end
        if r[1] == nil then return nil, true end
        return r, true
    end

    local function sameInvoice(a, b)
        if a == nil or b == nil then return a == b end
        if a.n ~= b.n then return false end
        for i = 1, a.n do
            if a[i] ~= b[i] then return false end
        end
        return true
    end

    -- Carried counts per item id, or nil when the container accessors are unreadable (R3).
    local function carriedCounts()
        if type(C_Container) ~= "table" or not C_Container.GetContainerNumSlots
            or not C_Container.GetContainerItemInfo then
            return nil
        end
        local counts = {}
        local ok = pcall(ns.walkCarried, function(iid, n) counts[iid] = (counts[iid] or 0) + n end)
        if not ok then return nil end
        return counts
    end

    -- R1: every row field but ts and wasRead, the slot number, and the invoice. The mail
    -- index is never compared.
    local function sameItemEntry(p, q)
        local a, b = p.row, q.row
        return a.sender == b.sender and a.itemId == b.itemId and a.name == b.name
            and a.qty == b.qty and a.subject == b.subject and a.daysLeft == b.daysLeft
            and p.itemIndex == q.itemIndex and sameInvoice(p.invoice, q.invoice)
    end

    local function rowTs(p) return p.row.ts end

    local function dropStaleItems(now)
        for itemId, st in pairs(itemState) do
            st.list = ns.freshWithin(st.list, now, rowTs)
            if #st.list == 0 then itemState[itemId] = nil end
        end
        recentItems = ns.freshWithin(recentItems, now, rowTs)
    end

    local function armMailReceived(index, itemIndex, ts)
        local name, itemID, _, count = GetInboxItem(index, itemIndex)
        local _, _, sender, subject, money, cod, daysLeft, itemCount, wasRead, wasReturned, _,
            canReply = GetInboxHeaderInfo(index)
        local link = GetInboxItemLink and GetInboxItemLink(index, itemIndex)
        local itemId = itemID or itemIdFromLink(link)
        if itemId == nil then return end  -- money-only slot: no attachment to record (gotcha 1)
        local invoice, invoiceRead = readInvoice(index)
        armSeq = armSeq + 1
        local p = {
            index = index, itemIndex = itemIndex, seq = armSeq,
            money = money, cod = cod, itemCount = itemCount, wasReturned = wasReturned,
            canReply = canReply,
            invoice = invoice, invoiceRead = invoiceRead,
            row = { ["ts"] = ts or time(), ["sender"] = sender, ["itemId"] = itemId,
                    ["name"] = name, ["qty"] = count, ["subject"] = subject,
                    ["daysLeft"] = daysLeft, ["wasRead"] = wasRead },
        }
        dropStaleItems(time())
        -- R1: a hook equal to a pending or recently committed entry is the client's retry.
        local st = itemState[itemId]
        if st then
            for _, q in ipairs(st.list) do
                if sameItemEntry(p, q) then return end
            end
        end
        for _, q in ipairs(recentItems) do
            if sameItemEntry(p, q) then return end
        end
        if not st then
            local counts = carriedCounts()
            st = { base = counts and (counts[itemId] or 0) or nil, committed = 0, list = {} }
            itemState[itemId] = st
        end
        st.list[#st.list + 1] = p
    end

    -- Append the confirmed collection to the ledger and notify the D4 callbacks.
    local function commitCollection(p)
        local row = p.row
        local ringRow = { ["ts"] = row.ts, ["sender"] = row.sender, ["itemId"] = row.itemId,
                          ["name"] = row.name, ["qty"] = row.qty, ["subject"] = row.subject,
                          ["daysLeft"] = row.daysLeft, ["wasRead"] = row.wasRead }
        ns.ringAppend("mailReceived", ringRow, MAIL_RECEIVED_CAP)
        for _, fn in ipairs(mailCollectedFns) do
            pcall(fn, { index = p.index, itemIndex = p.itemIndex, ts = row.ts,
                        sender = row.sender, subject = row.subject, itemId = row.itemId,
                        name = row.name, qty = row.qty, daysLeft = row.daysLeft,
                        wasRead = row.wasRead, money = p.money, cod = p.cod,
                        itemCount = p.itemCount, wasReturned = p.wasReturned, canReply = p.canReply,
                        invoice = p.invoice, invoiceRead = p.invoiceRead })
        end
    end

    -- D1/D2/R2: BAG_UPDATE_DELAYED. Stale entries drop first; per item the rise over its
    -- baseline (less what it already committed) confirms entries oldest first while their
    -- cumulative qty fits, stopping at the first that does not; the confirmed entries of all
    -- items commit in arming order. Reachable from the event table via ns.
    ns.mailPendingCommit = function()
        if next(itemState) == nil then return end
        dropStaleItems(time())
        if next(itemState) == nil then return end
        local counts = carriedCounts()
        if not counts then return end
        local ready = {}
        for itemId, st in pairs(itemState) do
            if st.base ~= nil then
                local rise = (counts[itemId] or 0) - st.base - st.committed
                local done = 0
                for i, p in ipairs(st.list) do
                    local qty = p.row.qty or 1
                    if qty > rise then break end
                    rise = rise - qty
                    st.committed = st.committed + qty
                    ready[#ready + 1] = p
                    done = i
                end
                for _ = 1, done do table.remove(st.list, 1) end
                if #st.list == 0 then itemState[itemId] = nil end
            end
        end
        table.sort(ready, function(x, y) return x.seq < y.seq end)
        for _, p in ipairs(ready) do
            recentItems[#recentItems + 1] = p
            commitCollection(p)
        end
    end
    -- PLAYER_LOGOUT: nothing can confirm a pending entry any more. MAIL_CLOSED drops nothing.
    ns.mailPendingDropAll = function()
        itemState = {}
        recentItems = {}
        cashQueue:clear()
        cashRecent = {}
    end
    -- MAIL_FAILED(itemID): the client refused the take; drop that item's pending entries.
    ns.mailPendingDropItem = function(itemId)
        if itemId == nil then return end
        itemState[itemId] = nil
    end
    -- D4: ledger files register a callback run once per committed collection.
    ns.RegisterMailCollected = function(fn)
        if type(fn) ~= "function" then return end
        for _, f in ipairs(mailCollectedFns) do if f == fn then return end end
        mailCollectedFns[#mailCollectedFns + 1] = fn
    end
    -- D3/D4: the same for a balance-confirmed cash receipt.
    ns.RegisterMailMoneyCollected = function(fn)
        if type(fn) ~= "function" then return end
        for _, f in ipairs(mailMoneyFns) do if f == fn then return end end
        mailMoneyFns[#mailMoneyFns + 1] = fn
    end

    -- ── received-mail cash receipt (ADR 0202, confirmed by ADR 0404 D3) ───────────
    -- Append-only per-collect cash ledger: one entry per mail whose cash the balance showed,
    -- {ts, sender, money, subject, cod, daysLeft, wasRead}. The TakeInboxMoney and
    -- AutoLootMailItem post-hooks read the header at hook time (the local inbox cache is not
    -- cleared until the server acks) and arm a pending receipt in a balance-rise queue; the
    -- PLAYER_MONEY rise equal to its money books it. `ts` is the hook's.
    local function sameReceipt(a, b)
        return a.sender == b.sender and a.money == b.money and a.subject == b.subject
            and a.cod == b.cod and a.daysLeft == b.daysLeft and sameInvoice(a.invoice, b.invoice)
    end

    local function bookReceipt(r)
        local ringRow = { ["ts"] = r.ts, ["sender"] = r.sender, ["money"] = r.money,
                          ["subject"] = r.subject, ["cod"] = r.cod,
                          ["daysLeft"] = r.daysLeft, ["wasRead"] = r.wasRead }
        ns.ringAppend("mailMoney", ringRow, MAIL_MONEY_CAP)
        for _, fn in ipairs(mailMoneyFns) do pcall(fn, r) end
    end

    local function armMailCash(index, ts)
        local _, _, sender, subject, money, cod, daysLeft, _, wasRead = GetInboxHeaderInfo(index)
        money = ns.cleanNumber(money)
        if not money or money <= 0 or money ~= math.floor(money) then return end
        -- D3: the invoice is snapshotted at the hook, whatever Journalator does; by the rise
        -- the inbox may have re-indexed, so it is never read later (R8 gates the callback).
        local invoice = readInvoice(index)
        local now = time()
        local r = { index = index, ts = ts or now, sender = sender, money = money,
                    subject = subject, cod = cod, daysLeft = daysLeft, wasRead = wasRead,
                    invoice = invoice }
        cashRecent = ns.freshWithin(cashRecent, now)
        for _, o in ipairs(cashRecent) do
            if sameReceipt(r, o) then return end  -- R1: the client's retry
        end
        cashRecent[#cashRecent + 1] = r
        cashQueue:push(money, function() bookReceipt(r) end)
    end
    ns.mailCashOnPlayerMoney = function() cashQueue:onPlayerMoney() end

    -- Hook TakeInboxItem/AutoLootMailItem/TakeInboxMoney to snapshot the attachment BEFORE
    -- the server moves it. Guarded exactly like the BuyTrainerService hook (only installs if
    -- both the global function and hooksecurefunc exist).
    if TakeInboxItem and hooksecurefunc then
        hooksecurefunc("TakeInboxItem", function(index, itemIndex)
            armMailReceived(index, itemIndex)
        end)
    end
    if AutoLootMailItem and hooksecurefunc then
        hooksecurefunc("AutoLootMailItem", function(index)
            -- AutoLootMailItem takes only (index) and collects ALL of that mail's
            -- attachments and cash at once, so iterate the attachment slots, bounded by
            -- ATTACHMENTS_MAX_RECEIVE (the SAME bound snapshotInbox uses). Every item
            -- shares ONE ts; nil-item slots are skipped by armMailReceived's itemId gate.
            local ts = time()
            local maxAttach = ATTACHMENTS_MAX_RECEIVE or 16
            for a = 1, maxAttach do
                armMailReceived(index, a, ts)
            end
            armMailCash(index, ts)
        end)
    end
    if TakeInboxMoney and hooksecurefunc then
        hooksecurefunc("TakeInboxMoney", function(index)
            armMailCash(index)
        end)
    end
end

-- ── money (ADR 0046/0200) ─────────────────────────────────────────────────────
-- Append-only history, not overwrite. GetMoney() is always readable, so money is a
-- "fresh" facet — but we don't append on every PLAYER_MONEY (it fires per copper).
-- Three capture paths feed one bounded ring buffer:
--   * login/logout anchors + the heartbeat append unconditionally (liveness),
--   * the debounced PLAYER_MONEY path appends only when the value actually changed.
-- ADR 0200: appendMoney takes an optional cached VALUE (what the debounce path already
-- read at PLAYER_MONEY) in place of a live GetMoney() read. A live read at PLAYER_LOGOUT
-- teardown is unreliable (usually 0, occasionally a stale repeat of the prior sample — the
-- account can never trust it), so the debounce timer and the logout flush both pass their
-- cached value here instead of re-reading; login/heartbeat still read live (no value arg).
local function appendMoney(force, value)
    local c = entry()
    local log = c["money"]
    if type(log) ~= "table" then log = {}; c["money"] = log end
    local copper = value or GetMoney()
    local last = log[#log]
    -- Guard the unreliable-zero read: a real drain to *exactly* 0 copper is implausible,
    -- and the next login/heartbeat re-reads the true value anyway — so skip a 0 (whether a
    -- live GetMoney() or a cached value) whenever we already have a non-zero balance on
    -- record (query_layer derives "current gold" as the latest sample, so an inactive
    -- character would otherwise read as broke).
    if copper == 0 and last and (last["copper"] or 0) > 0 then return end
    -- Change-gate the noisy path; anchors/heartbeat pass force=true to record liveness
    -- even when the balance is unchanged. Coalesce to <=1 row per second (PK granularity).
    if last and not force and last["copper"] == copper then return end
    if last and last["ts"] == time() then last["copper"] = copper; return end
    ns.ringAppend("money", { ["ts"] = time(), ["copper"] = copper }, MONEY_BUFFER_CAP)
    -- Ring buffer: drop oldest beyond the cap (ingest mirrors what's present).
end

-- Debounce a PLAYER_MONEY burst: cache the fresh GetMoney() read FIRST, before the
-- moneyPending throttle guard below (ADR 0200) — every PLAYER_MONEY refreshes the cache,
-- so a burst caches its NEWEST value rather than freezing on the first. Then (re)arm a
-- one-shot timer that flushes that cached value when it fires (or, without C_Timer,
-- append it immediately, change-gated as usual).
local pendingMoney = 0
local moneyArm = ns.debounce(MONEY_DEBOUNCE_SEC, function() appendMoney(false, pendingMoney) end)
local function captureMoneyDebounced()
    pendingMoney = GetMoney()
    moneyArm()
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
-- `lootSrc` (read by captureLootCoord, further below) and `captureLoot` (a handler
-- export) are this block's exports; `SELF_LOOT_PREFIXES`/`addLootPrefix` are private to
-- it (ADR 0331: a `do...end` block costs no upvalues, so its locals stop counting once
-- `end` is reached).
local lootSrc
local captureLoot
do
    local SELF_LOOT_PREFIXES = {}   -- ordered { prefix=, src= }
    local function addLootPrefix(fmt, src, fallback)
        local p = fmt and fmt:match("^(.-)%%")          -- text before the first %s/%d
        if not p or p == "" then p = fallback end
        if p then SELF_LOOT_PREFIXES[#SELF_LOOT_PREFIXES + 1] = { ["prefix"] = p, ["src"] = src } end
    end
    addLootPrefix(LOOT_ITEM_CREATED_SELF, "create", "You create: ")
    addLootPrefix(LOOT_ITEM_SELF,        "loot",   "You receive loot: ")
    addLootPrefix(LOOT_ITEM_PUSHED_SELF, "loot",   "You receive item: ")

    lootSrc = function(msg)
        for _, e in ipairs(SELF_LOOT_PREFIXES) do
            if msg:find(e.prefix, 1, true) then return e.src end
        end
        return nil
    end

    -- Record one self create line (ADR 0070, narrowed by ADR 0160: create-only). Quantity is
    -- the trailing "xN" of the _MULTIPLE formats (default 1 for a single item). Within-second
    -- coalescing (ADR 0070 gotcha 2): a quantity flow must SUM, not dedupe, so two pickups of
    -- the same (id, src) in the same 1-second time() bucket merge into one entry — and we scan
    -- the whole current second (not just the last row) so interleaved items don't split a pair
    -- that ingest's INSERT OR REPLACE on (…, item_id, source) would then collapse and lose.
    -- Gathered/looted inflow (src='loot'/'pushed') is now canonical in Journalator journal_loot
    -- (ADR 0160); the src filter below drops everything that isn't a craft output.
    captureLoot = function(msg)
        if type(msg) ~= "string" then return end
        local src = lootSrc(msg)
        if src ~= "create" then return end     -- only "You create: …" lines captured (ADR 0160)
        local id = itemIdFromLink(msg)
        if not id then return end               -- no item link (money/currency) -> skip
        local qty = tonumber(msg:match("x(%d+)%.?$")) or 1
        local method = "craft"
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
        local ringRow = { ["ts"] = now, ["id"] = id, ["qty"] = qty, ["src"] = src, ["m"] = method,
                          ["instanceId"] = openRun and openRun.id or nil }
        ns.ringAppend("loot", ringRow, LOOT_BUFFER_CAP)
    end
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

-- Loot coordinate-context stream (ADR 0118): for each self open-world "loot" pickup
-- (lootSrc == "loot" — the gathered/looted lines that populate journal_loot host-side),
-- stamp {ts, x, y, mapid} from currentLocation(). Open-world-only by construction:
-- nil coords (instances, or the (0,0) far-corner that currentLocation collapses to nil)
-- produce NO row. Blocked while mailOpen (mail retrieval is not a gather). Coalesced to
-- <=1 entry per second (last entry ts == time() guard). Ring buffer reuses LOOT_BUFFER_CAP.
-- Joined tolerantly to journal_loot host-side by (character, ts, coord bucket).
local function captureLootCoord(msg)
    if type(msg) ~= "string" then return end
    if lootSrc(msg) ~= "loot" then return end
    if mailOpen then return end
    local _, _, x, y, mapid = currentLocation()
    if not x or not y or not mapid then return end
    local c = entry()
    local log = c["lootCoords"]
    if type(log) ~= "table" then log = {}; c["lootCoords"] = log end
    local now = time()
    local last = log[#log]
    if last and last["ts"] == now then return end
    ns.ringAppend("lootCoords", { ["ts"] = now, ["x"] = x, ["y"] = y, ["mapid"] = mapid }, LOOT_BUFFER_CAP)
end

-- The newest LIVE rest reading of this load (ADR 0580 D1): { rested, resting, reststate },
-- overwritten by every valid session sample and by the rest/XP events below, but only while
-- UnitXPMax("player") > 0 (a teardown-time event never poisons it). In memory only; nil
-- until a reading is taken this load.
local liveRest = nil

-- The rest triple, with appendSession's own coercions.
local function readRest()
    return {
        ["rested"]    = (GetXPExhaustion and GetXPExhaustion()) or 0,
        ["resting"]   = (IsResting and IsResting()) and 1 or 0,
        ["reststate"] = GetRestState and GetRestState(),
    }
end

-- Record a live rest reading from an event, only when the XP bar is readable right now.
local function recordLiveRest()
    if (UnitXPMax and UnitXPMax("player") or 0) > 0 then liveRest = readRest() end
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
    -- Guard the logout/reload zero read (ADR 0093, restated by ADR 0580): UnitXP/UnitXPMax
    -- return 0 during teardown (the PLAYER_LOGOUT anchor). At the level cap xpmax is
    -- legitimately 0, so the guard acts only BELOW the cap. On such an invalid read the
    -- level/xp/xpmax come as ONE triple from the persisted xpBar (the newest live XP-bar
    -- reading, ADR 0444), never from the previous session sample, which can be hours stale.
    local maxLevel = (GetMaxPlayerLevel and GetMaxPlayerLevel()) or 60
    local rest = readRest()
    local rested, resting, reststate = rest["rested"], rest["resting"], rest["reststate"]
    if xpmax == 0 and lvl < maxLevel then
        local bar = c["xpBar"]
        if type(bar) == "table" and type(bar["level"]) == "number" and type(bar["xp"]) == "number"
           and type(bar["max"]) == "number" and bar["max"] > 0 then
            lvl, xp, xpmax = bar["level"], bar["xp"], bar["max"]
        end
        -- The rest fields come from the newest live reading of this load, so the logout
        -- row is internally consistent; no reading this load -> the raw reads stand.
        if liveRest then
            rested, resting, reststate = liveRest["rested"], liveRest["resting"], liveRest["reststate"]
        end
    else
        liveRest = rest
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
    ns.ringAppend("session", sample, SESSION_BUFFER_CAP)
end

-- TIME_PLAYED_MSG(totalTime, levelTime): re-anchor the cache to the authoritative value
-- and append a fresh sample. This is the login/heartbeat anchor (and a manual /played).
local function onTimePlayed(totalTime)
    if not totalTime then return end
    cachedPlayed, cachedPlayedAt = totalTime, GetTime()
    appendSession()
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
    local ringRow = {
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
    ns.ringAppend("levelups", ringRow, LEVELUP_BUFFER_CAP)
    -- pure append; NEVER coalesced on equal ts (two dings in one second are two events, gotcha 1)
end

-- ── shared spell/item lookup helpers (ADR 0334 D3) ───────────────────────────
-- ONE resolver per kind, used by BOTH the spell-learn ledger below and the
-- action-bar slot entry further down the file — neither call site keeps its own
-- inline copy. The modern arm (`C_Spell`/`C_Item`) is tried first wherever it
-- exists; a modern CACHE MISS (the accessor exists but answers nil for this id,
-- Era's dual-arm case) falls through to the legacy global rather than stopping —
-- only a client that genuinely lacks the modern arm skips straight to legacy.
-- Every read is individually `pcall`-guarded (ADR 0124 honor-API posture); total
-- absence of both arms leaves every field nil, never fabricated. These two names
-- are the ONLY locals this cluster spends at top-level scope (ADR 0331: everywhere
-- else a shared local is needed only within one `do...end` block, which costs no
-- top-level headroom) — they must stay visible to the action-bar `do...end` block
-- textually far below, which a `do...end`-local `spellInfoByID` could not reach.
local spellInfoByID
local itemInfoByID
do
    -- name, rankText, icon — modern: C_Spell.GetSpellInfo(id) (a TABLE: .name/.iconID)
    -- + C_Spell.GetSpellSubtext(id); else legacy GetSpellInfo(id) (name, rank, icon) +
    -- GetSpellSubtext(id), preferring the SEPARATE GetSpellSubtext call (GetSpellInfo's
    -- own rank return is always nil live, verified in-game) and falling back to
    -- GetSpellInfo's own rank return only when GetSpellSubtext itself answers nothing
    -- (e.g. a build that never defines it) — never a fabricated rank either way.
    spellInfoByID = function(id)
        if not id then return nil, nil, nil end
        if C_Spell and C_Spell.GetSpellInfo then
            local ok, info = pcall(C_Spell.GetSpellInfo, id)
            if ok and info then
                local rank = nil
                if C_Spell.GetSpellSubtext then
                    local okR, r = pcall(C_Spell.GetSpellSubtext, id)
                    if okR then rank = r end
                end
                return info.name, rank, info.iconID
            end
        end
        if GetSpellInfo then
            local ok, name, legacyRank, icon = pcall(GetSpellInfo, id)
            if ok then
                local rank = nil
                if GetSpellSubtext then
                    local okR, r = pcall(GetSpellSubtext, id)
                    if okR then rank = r end
                end
                if rank == nil then rank = legacyRank end
                return name, rank, icon
            end
        end
        return nil, nil, nil
    end

    -- name, link, sellPrice — modern: C_Item.GetItemInfo(id) (the same positional shape as the
    -- legacy global, from a namespace); else legacy GetItemInfo(id). sellPrice is the 11th
    -- return (ADR 0337: the vendor ledger's per-unit sale value), nil while uncached.
    itemInfoByID = function(id)
        if not id then return nil, nil, nil end
        if C_Item and C_Item.GetItemInfo then
            local ok, name, link, _, _, _, _, _, _, _, _, sell = pcall(C_Item.GetItemInfo, id)
            if ok and (name ~= nil or sell ~= nil) then return name, link, sell end
        end
        if GetItemInfo then
            local ok, name, link, _, _, _, _, _, _, _, _, sell = pcall(GetItemInfo, id)
            if ok then return name, link, sell end
        end
        return nil, nil, nil
    end
    ns.itemInfoByID = itemInfoByID
end

-- ── spell-learn ledger (ADR 0113; its trainer-spend half retired by ADR 0158) ─
-- One append-only section:
--   ["spellLearns"] — one entry per LEARNED_SPELL_IN_SKILL_LINE (ADR 0358): { ts, spellId, name, rank, source }
-- ["trainerSpend"] is NO LONGER WRITTEN (ADR 0158: Journalator's TrainingCosts is the
-- canonical training-spend source), so its absence from a saved file is by design.
--
-- Spell learns: synchronous resolver via the shared `spellInfoByID` above (ADR 0334
-- D3 — modern C_Spell preferred, legacy GetSpellInfo fallback); source heuristic:
-- "trainer" when the trainer frame bracket is open, "unknown" otherwise (gotcha 1:
-- best-effort). PURE log[#log+1] append — NO same-second coalescing (gotcha 2: a
-- multi-service session fires several LEARNED_SPELL_IN_SKILL_LINE in one second; each is
-- its own entry).
--
-- Trainer bracket: TRAINER_SHOW/TRAINER_CLOSED still set `trainerOpen`, which is all
-- the source heuristic above needs. The money diff and the BuyTrainerService
-- service-name hook are leftovers of the retired spend write and feed nothing.
--
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034 backtest purity).

-- `onSpellLearned`/`onTrainerShow`/`onTrainerClosed` are the handler exports; the
-- trainer-bracket state is private to this cluster (ADR 0331: a `do...end` block
-- costs no upvalues, so its locals stop counting once `end` is reached). The spell
-- resolver itself is the shared top-level `spellInfoByID` above, not a local copy.
local onSpellLearned
local onTrainerShow
local onTrainerClosed
do
    -- Trainer-bracket state (shared with onSpellLearned for the source heuristic).
    local trainerOpen = false
    local trainerOpenMoney = nil
    local trainerPendingService = nil

    -- ADR 0358: args are (spellID, skillLineIndex, isGuildPerkSpell); only the spellID
    -- is stored. A non-number spellID writes nothing.
    onSpellLearned = function(spellID, skillLineIndex, isGuildPerkSpell)
        if type(spellID) ~= "number" then return end
        local name, rank = spellInfoByID(spellID)
        local source = trainerOpen and "trainer" or "unknown"
        -- PURE append — NEVER coalesced on equal ts (gotcha 2: multi-service same-second)
        local ringRow = { ["ts"] = time(), ["spellId"] = spellID,
                          ["name"] = name, ["rank"] = rank, ["source"] = source }
        ns.ringAppend("spellLearns", ringRow, SPELL_LEARN_CAP)
    end

    onTrainerShow = function()
        trainerOpen = true
        trainerOpenMoney = GetMoney()
        trainerPendingService = nil
    end

    onTrainerClosed = function()
        -- ADR 0158: trainerSpend write retired (Journalator's TrainingCosts is canonical).
        -- Keep the bracket flag so onSpellLearned's source="trainer" heuristic still works.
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
end

-- ── XP-gain ledger (ADR 0117) ────────────────────────────────────────────────
-- Append-only XP-grant ledger. A chat row records one CHAT_MSG_COMBAT_XP_GAIN event:
-- { ts, amount, restedBonus, groupBonus, source, mob }.
--   source = "kill"        — mob-kill XP (COMBATLOG_XPGAIN_FIRSTPERSON format)
--   source = "exploration" — zone/area discovery (distinct prefix format)
--   source = "unattributed"/"overcount" — a bar-ledger booking (ADR 0444, below), mob = ""
--   restedBonus            — the "of which was rested" figure (ADR 0579: half the rested pool's
--                            fall across the kill, settled at the next PLAYER_XP_UPDATE; 0 until then)
--   restedRule             — 1 when restedBonus was read from the pool; ABSENT = unknown
--   mob                    — creature name for kills, "" otherwise
-- `amount` is the TOTAL grant including the rested portion; `restedBonus` is the
-- fraction that was rested (so the consumer can show "rested as % of kill XP").
--
-- ADR 0444: the client's XP bar is the XP ledger and the chat only labels it. Every valid
-- PLAYER_XP_UPDATE reading is differenced against the previous one; the rows above (and a
-- QUEST_TURNED_IN xpReward) are the labels; the unlabelled remainder is booked once XP events
-- go quiet as source = "unattributed" (a negative remainder as "overcount"). A movement across
-- more than one level is an amount-less span row the ingest closes (fromLevel/fromXp/fromMax/
-- toLevel/toXp/labelled). The last valid reading persists at c["xpBar"].
--
-- enUS message patterns matched:
--   Kill:              "<Mob> dies, you gain <N> experience."  (+ optional "(+G group bonus)")
--   Exploration:       "Discovered <Area>: <N> experience gained"
-- ADR 0579: the chat's rested suffix is NOT read (the Forever client never prints it).
-- Never an engine input (ADR 0026/0034) — pure capture.
-- ADR 0143: short-lived kill context for mob-level stamping. Stashed on PARTY_KILL
-- (player/pet source, target GUID matches); consumed by the next matching kill XP line
-- within the 5-second recency window. In-memory only — never written to SavedVariables.
-- Uses PARTY_KILL (not UNIT_DIED) because real Era UNIT_DIED carries no source fields.
-- Kept a top-level local (not scoped below): onCombatLogEvent, far below, writes it too.
local lastKill = nil      -- { name=, level=, t= } or nil

-- `onQuestTurnedInForXp`/`settleXpAtLogout`/`captureXpGain`/`captureExplorationXp`/
-- `onPlayerXpUpdate` are the handler exports; the append helper and the D2 suppression
-- state are private to this ledger (ADR 0331: a `do...end` block costs no upvalues, so
-- its locals stop counting once `end` is reached).
local onQuestTurnedInForXp
local settleXpAtLogout
local captureXpGain
local captureExplorationXp
local onPlayerXpUpdate
do
    -- Append one XP-grant row to the bounded ring, shared by the kill and exploration legs.
    -- `ts` is the event's ARRIVAL time — passed in rather than read live here, because the
    -- unnamed-shape leg below (ADR 0281 D2) defers its append past a suppression window, and
    -- a `time()` read at that later, settled moment would corrupt the row with the FLUSH
    -- time instead of when the grant actually happened.
    -- ADR 0143: only kill rows carry mobLevel, stamped iff the lastKill context is fresh
    -- (≤5 s) AND the mob name matches AND the captured level is a number (nil = unreadable
    -- at the kill instant). Exploration rows never carry one; nor do unnamed kill rows
    -- (ADR 0281 D3) — `mob` is always `''` there, which can never equal a real lastKill name.
    local addLabel   -- ADR 0444: defined below (the reconciliation block needs appendXpGain first)

    
    local function appendXpGain(amount, restedBonus, groupBonus, source, mob, ts, isBooking, restedRule)
        local newEntry = {
            ["ts"]          = ts,
            ["amount"]      = amount,
            ["restedBonus"] = restedBonus,
            ["groupBonus"]  = groupBonus,
            ["source"]      = source,
            ["mob"]         = mob,
        }
        if restedRule then newEntry["restedRule"] = restedRule end   -- ADR 0579
        if source == "kill" and lastKill and lastKill.name == mob
           and type(lastKill.level) == "number"
           and (ts - lastKill.t) <= 5 then
            newEntry["mobLevel"] = lastKill.level
        end
        -- ADR 0359 D5: a kill row records the loadout it happened under; an exploration row
        -- records discovering a place, not something the loadout did. The stamp is contained:
        -- a fault in it costs the stamp, never the row.
        if source == "kill" and ns.loadoutStamp then
            local okStamp, stamp = pcall(ns.loadoutStamp)
            if okStamp and stamp then newEntry["loadout"] = stamp end
        end
        ns.ringAppend("xp_gains", newEntry, XP_GAIN_CAP)
        if not isBooking then addLabel(amount) end
        return newEntry
    end

    -- ── ADR 0444: the XP bar reconciliation ────────────────────────────────────────────
    -- Window model: `baseline` is the reading at the last reconciliation; `windowMoved` the
    -- bar movement and `windowLabelled` the labelled XP since then; `multiLevel` is set when
    -- one update crossed more than one level (the span is closed at ingest); `lastBarTs` is the
    -- time of the last valid bar update in the window. `lastReading` is the previous valid
    -- reading (nil until the first, which loads the saved c["xpBar"]).
    local baseline, lastReading = nil, nil
    local windowMoved, windowLabelled, multiLevel, lastBarTs = 0, 0, false, nil
    local reconcileGen = 0
    local pendingXpAppends = {}
    local xpSuppressUntil = nil
    -- ADR 0579: kill grants awaiting the next PLAYER_XP_UPDATE (in memory only). Each is
    -- { amount, before = pool at its chat line, row = its written ring row or nil }.
    local pendingGrants = {}
    local function readRestedPool()
        if type(GetXPExhaustion) ~= "function" then return 0 end
        local ok, v = pcall(GetXPExhaustion)
        if ok and type(v) == "number" and v > 0 then return v end
        return 0
    end
    local function dropPendingGrant(grant)
        for i, g in ipairs(pendingGrants) do
            if g == grant then table.remove(pendingGrants, i); return end
        end
    end
    -- ADR 0579 D1: spend the pool's fall (from the OLDEST pending line's reading) on the
    -- pending grants in arrival order, half of what each takes is its rested share.
    local function settlePendingGrants()
        if #pendingGrants == 0 then return end
        local after = readRestedPool()
        local left = math.max(0, pendingGrants[1].before - after)
        local settled = pendingGrants
        pendingGrants = {}
        for _, g in ipairs(settled) do
            local taken = math.min(g.amount, left)
            left = left - taken
            g.restedBonus, g.settled = math.floor(taken / 2), true
            if g.row then
                g.row["restedBonus"] = g.restedBonus
                g.row["restedRule"] = 1
            end
        end
    end
    local reconcileXpWindow

    -- (Re)start the one settle timer. A superseded timer is a no-op; if a 0281 append is
    -- still unsettled when it fires it re-arms rather than reconciling. Without C_Timer the
    -- window reconciles at once.
    local armReconcile
    armReconcile = function()
        reconcileGen = reconcileGen + 1
        local mine = reconcileGen
        local function fire()
            if mine ~= reconcileGen then return end
            if #pendingXpAppends > 0 then armReconcile(); return end
            reconcileXpWindow()
        end
        if not ns.after(QUEST_XP_SUPPRESS_SEC, fire) then reconcileXpWindow() end
    end

    -- A label counted at the moment its row is appended (or a turn-in's xpReward arrives).
    addLabel = function(amount)
        windowLabelled = windowLabelled + (tonumber(amount) or 0)
        armReconcile()
    end

    reconcileXpWindow = function()
        local moved, labelled, multi, ts = windowMoved, windowLabelled, multiLevel, lastBarTs
        local from, to = baseline, lastReading
        windowMoved, windowLabelled, multiLevel, lastBarTs = 0, 0, false, nil
        if not (from and to) then return end   -- no valid reading yet: nothing to reconcile
        baseline = to
        ts = ts or time()
        if multi then
            local ringRow = {
                ["ts"] = ts, ["restedBonus"] = 0, ["groupBonus"] = 0,
                ["source"] = "unattributed", ["mob"] = "",
                ["fromLevel"] = from.level, ["fromXp"] = from.xp, ["fromMax"] = from.max,
                ["toLevel"] = to.level, ["toXp"] = to.xp, ["labelled"] = labelled,
            }
            ns.ringAppend("xp_gains", ringRow, XP_GAIN_CAP)
            return
        end
        local remainder = moved - labelled
        if remainder > 0 then
            appendXpGain(remainder, 0, 0, "unattributed", "", ts, true)
        elseif remainder < 0 then
            appendXpGain(remainder, 0, 0, "overcount", "", ts, true)
        end
    end

    -- ── ADR 0281 D2: unnamed party-kill XP is deferred behind a quest-turn-in suppression
    -- window, order-agnostic in either direction ─────────────────────────────────────────
    -- The unnamed "You gain N experience." shape is ALSO exactly what a quest turn-in emits
    -- (no mob name to disambiguate at the addon layer — that's D6's job, at ingest, against
    -- journal_quest), so a capture of it never appends synchronously. Two structures share
    -- the work:
    --   * pendingXpAppends — records for lines seen so far whose settle timer hasn't fired
    --     yet. A `QUEST_TURNED_IN` arriving first cancels every one of them (amount-agnostic;
    --     "was this THE turn-in" is D6's problem, not the addon's).
    --   * xpSuppressUntil   — set by `QUEST_TURNED_IN` to `time() + QUEST_XP_SUPPRESS_SEC`;
    --     an unnamed line ARRIVING within that window is dropped outright rather than even
    --     being deferred (the turn-in-first ordering, which an empty pendingXpAppends cancel
    --     cannot reach — see the ADR's 2026-08-14 amendment).
    -- Cancellation is never retroactive: `rec.done` guards a record whose timer already fired
    -- (the row is already written) against a later turn-in undoing it.
    local function scheduleUnnamedXpGain(ts, amount, groupBonus, before)
        armReconcile()   -- ADR 0444: an unnamed-line arrival restarts the reconcile timer, kept or dropped
        if xpSuppressUntil and ts <= xpSuppressUntil then
            return   -- turn-in-first half of D2: dropped outright, never deferred
        end
        local grant = { amount = amount, before = before }
        pendingGrants[#pendingGrants + 1] = grant
        local rec = { cancelled = false, done = false, grant = grant }
        pendingXpAppends[#pendingXpAppends + 1] = rec
        rec.settle = function()
            if rec.done then return end
            rec.done = true
            for i, r in ipairs(pendingXpAppends) do
                if r == rec then table.remove(pendingXpAppends, i); break end
            end
            if rec.cancelled then return end
            grant.row = appendXpGain(amount, grant.settled and grant.restedBonus or 0, groupBonus,
                "kill", "", ts, false, grant.settled and 1 or nil)
        end
        if not ns.after(QUEST_XP_SUPPRESS_SEC, rec.settle) then rec.settle() end
    end

    -- QUEST_TURNED_IN (re-registered here — ADR 0160 retired its LEDGER, not the event; the
    -- dated live turn-in row itself stays canonical in Journalator's journal_quest). Both
    -- halves of D2, order-agnostic: cancel whatever's currently pending, then arm the marker
    -- that catches an unnamed line still to arrive.
    onQuestTurnedInForXp = function(_, xpReward)
        for _, r in ipairs(pendingXpAppends) do
            r.cancelled = true
            if r.grant then dropPendingGrant(r.grant) end   -- ADR 0579: a quest grant takes nothing
        end
        pendingXpAppends = {}
        xpSuppressUntil = time() + QUEST_XP_SUPPRESS_SEC
        addLabel(xpReward)   -- ADR 0444 D1: the turn-in's own xpReward labels the bar (no xp_gains row)
    end

    -- PLAYER_LOGOUT settle (ADR 0268 D3 precedent): a still-queued `C_Timer.After` closure
    -- never fires once the client is writing SavedVariables and exiting, so settle whatever
    -- unnamed-kill appends remain pending right now (`rec.settle` re-applies the cancel check
    -- itself, so a record already cancelled by an in-window turn-in stays dropped), then
    -- reconcile the open bar window.
    settleXpAtLogout = function()
        local snapshot = {}
        for i, r in ipairs(pendingXpAppends) do snapshot[i] = r end
        for _, r in ipairs(snapshot) do r.settle() end
        -- ADR 0444 D3: reconcile from the last valid reading (never a teardown read: the bar
        -- is not read here at all).
        pendingGrants = {}   -- ADR 0579: an unsettled grant keeps its unknown share
        reconcileXpWindow()
    end

    -- Group bonus suffix, shared by both captureXpGain branches below. ADR 0579: the rested
    -- clause "(+N exp Rested bonus)" is not read (the Forever client never prints it; the
    -- rested share comes from the pool). The group clause "(+G group bonus)" carries no "exp"
    -- and stays the source of groupBonus, also when a rested clause precedes it.
    local function parseXpBonusSuffix(msg)
        return tonumber(msg:match("%+(%d+) group bonus")) or 0
    end

    captureXpGain = function(msg)
        if type(msg) ~= "string" then return end

        -- Try kill formats first: "<Mob> dies, you gain <N> experience[. (<R> exp <Type> bonus | rested bonus: <R>)]"
        -- Pattern: mob name, then the kill phrase, then optional rested suffix.
        local killMob, killAmt = msg:match("^(.+) dies, you gain (%d+) experience%.")
        if killMob and killAmt then
            local amount = tonumber(killAmt)
            local groupBonus = parseXpBonusSuffix(msg)
            local before = readRestedPool()   -- ADR 0579: the pool this kill is paid from
            -- Named kills are UNCHANGED (ADR 0281): still synchronous, never suppressed or
            -- deferred — a named kill is never a quest grant.
            local row = appendXpGain(amount, 0, groupBonus, "kill", killMob, time())
            pendingGrants[#pendingGrants + 1] = { amount = amount, before = before, row = row }
            -- ADR 0355 D2: on a client with no combat log, a named kill line is a credit
            -- signal for the kill step below (it only confirms credit; the row is its handle).
            if ns.onNamedKillXp then ns.onNamedKillXp(row) end
            return
        end

        -- ADR 0281 D1: the unnamed party-kill shape — credited for a kill the player neither
        -- witnessed nor tagged (a groupmate's kill outside view). Reuses the SAME suffix
        -- grammar verbatim. D2: NOT appended synchronously — see scheduleUnnamedXpGain above.
        local unnamedAmt = msg:match("^You gain (%d+) experience%.")
        if unnamedAmt then
            local amount = tonumber(unnamedAmt)
            local groupBonus = parseXpBonusSuffix(msg)
            scheduleUnnamedXpGain(time(), amount, groupBonus, readRestedPool())
        end
    end

    -- Zone/area discovery XP (ADR 0117's exploration leg), on CHAT_MSG_SYSTEM.
    --   ERR_ZONE_EXPLORED_XP = "Discovered %s: %d experience gained"
    -- This is a SYSTEM message, NOT a CHAT_MSG_COMBAT_XP_GAIN one — that event carries kill
    -- XP only. The leg shipped subscribed to the kill event and therefore never once fired:
    -- the operator's own client chat log (ADR 0193) holds 108 discovery lines that the very
    -- pattern below would have matched, against 0 exploration rows ever captured. Blizzard's
    -- own chat consumers split the two events the same way (ChatCleaner's Experience.lua
    -- matches ERR_ZONE_EXPLORED_XP under its CHAT_MSG_SYSTEM branch).
    -- CHAT_MSG_SYSTEM carries plenty besides discoveries (offline notices, /afk, skill-ups),
    -- so the pattern must anchor on the full "Discovered <area>: <N> experience gained"
    -- shape, not merely on a trailing number.
    captureExplorationXp = function(msg)
        if type(msg) ~= "string" then return end
        local amount = tonumber(msg:match("^Discovered .+: (%d+) experience gained"))
        if not amount then return end
        appendXpGain(amount, 0, 0, "exploration", "", time())
    end

    -- PLAYER_XP_UPDATE (and the login reading, ADR 0444 D4): difference the bar against the
    -- previous valid reading. An invalid reading (a level with no bar, teardown) is skipped
    -- whole; a LOWER reading re-baselines and books nothing.
    onPlayerXpUpdate = function(unit)
        if unit ~= "player" then return end
        -- ADR 0579: the pool's fall across the kill(s) pays their rested share. The measured
        -- client sends no PLAYER_XP_UPDATE in the logout teardown (probe, build 71139).
        settlePendingGrants()
        local level, xp, mx = UnitLevel("player"), UnitXP("player"), UnitXPMax("player")
        if not (type(level) == "number" and type(xp) == "number"
                and type(mx) == "number" and mx > 0) then return end
        local c = entry()
        local cur = { level = level, xp = xp, max = mx }
        local function persist() c["xpBar"] = { ["level"] = level, ["xp"] = xp, ["max"] = mx } end
        if not lastReading then
            local saved = c["xpBar"]
            if type(saved) == "table" and type(saved["level"]) == "number"
               and type(saved["xp"]) == "number" and type(saved["max"]) == "number" then
                lastReading = { level = saved["level"], xp = saved["xp"], max = saved["max"] }
                baseline = lastReading
            else
                baseline, lastReading = cur, cur   -- no saved reading: only sets the baseline
                persist()
                return
            end
        end
        local prev = lastReading
        if level < prev.level or (level == prev.level and xp < prev.xp) then
            baseline, lastReading = cur, cur
            persist()
            return
        end
        if level == prev.level then
            windowMoved = windowMoved + (xp - prev.xp)
        elseif level == prev.level + 1 then
            windowMoved = windowMoved + (prev.max - prev.xp) + xp
        else
            multiLevel = true
        end
        lastReading = cur
        lastBarTs = time()
        persist()
        armReconcile()
    end
end

-- ── quest completion (ADR 0096, narrowed by ADR 0160) ────────────────────────────────────────
-- Backfill-only: only the lifetime completed-quest SET is captured here (the dated
-- QUEST_TURNED_IN live turn-ins are now canonical in Journalator journal_quest and retired).
--   ["completed"] — the lifetime SET of completed quest ids, captured latest-wins on login
--      and only when NON-EMPTY (the empty-set guard, ADR 0096 gotcha 2 — never clobber a
--      known set with an empty read). Classic Era 1.15 runs on the MODERN client core, so
--      the set reads SYNCHRONOUSLY: C_QuestLog.GetAllCompletedQuestIDs() (modern; an array
--      of ids) or legacy GetQuestsCompleted() (a {qid=true} map). The old async
--      QueryQuestsCompleted()/QUEST_QUERY_COMPLETE dance was removed in 5.0.4 — and
--      RegisterEvent-ing that dead event throws and bricks the whole addon, so it is gone.
--      Backfilled (set-only) quests are dated host-side with a stable per-character anchor.
local function captureQuestsCompleted()
    if not capture.ok("questsCompleted") then return end   -- ADR 0353: neither arm exists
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

-- ── active quest log (ADR 0211) ───────────────────────────────────────────────
-- Latest-wins snapshot of the character's ACTIVE quest log — current, mutable state
-- (in-progress quests + per-objective k/N progress), a sibling of ["quests"]'
-- lifetime completed-quest SET above, NOT nested under it. Two arms chosen by existence
-- (ADR 0350): the C_QuestLog namespace walk (GetNumQuestLogEntries/GetInfo(i), Forever) or
-- the legacy GetQuestLogTitle walk (Era, ADR 0211 amendment). Skip isHeader rows / an unreadable
-- (nil) slot, and for each real quest read IsComplete/IsFailed/GetQuestObjectives,
-- renaming the API's numFulfilled/numRequired -> fulfilled/required. An empty active
-- log is a LEGITIMATE state (gotcha 1): ["captured"]=true is written on EVERY
-- successful walk, including a zero-quest one, and is NEVER written false.
--
-- Each quest's objectives/status reads are individually pcall-guarded (mirrors
-- captureStats) so ONE erroring read (e.g. GetQuestObjectives throwing) degrades
-- only that read — objectives=[] on an objectives failure — while the quest's
-- already-read GetInfo scalars and its OTHER status reads still land, and every
-- other quest in the log is unaffected.
-- `armQuestLogSnapshot` is the ONE export this cluster needs (called inline elsewhere and
-- by the handlers below); the walk helpers and the debounce flag are private to it (ADR
-- 0331: a `do...end` block costs no upvalues, so its locals stop counting once `end` is
-- reached).
local armQuestLogSnapshot
do
    local function questObjectives(questID)
        local ok, raw = pcall(C_QuestLog.GetQuestObjectives, questID)
        if not ok or type(raw) ~= "table" then return {} end
        local objs = {}
        for idx, o in ipairs(raw) do
            objs[idx] = {
                ["text"]      = o.text,
                ["type"]      = o.type,
                ["fulfilled"] = o.numFulfilled or 0,
                ["required"]  = o.numRequired or 0,
                ["finished"]  = o.finished and true or false,
            }
        end
        return objs
    end

    -- Classic Era 1.15 frequency enum -> our stored string. GetQuestLogTitle returns an INT
    -- (1 default / 2 daily / 3 weekly); an unknown value maps to nil (free-form passthrough).
    local QUESTLOG_FREQ = { [1] = "default", [2] = "daily", [3] = "weekly" }

    -- The walk itself: NOT pcall-guarded here (the caller wraps the whole settle-capture in an
    -- outer pcall as a total-failure backstop, mirroring captureGuild's nested pcall shape).
    --
    -- Classic Era 1.15 API (VERIFIED IN-GAME — ADR 0211 amendment): the quest-log ENUMERATION
    -- and per-quest title/status live in the LEGACY GLOBAL functions, NOT C_QuestLog. Only
    -- GetQuestObjectives was modernized into C_QuestLog. The original modern-core guess
    -- (C_QuestLog.GetNumQuestLogEntries/GetInfo/IsComplete/IsFailed) does not exist on this
    -- client, so the up-front guard bailed and nothing was ever captured.
    --   GetNumQuestLogEntries()  -> numEntries (headers + quests), numQuests
    --   GetQuestLogTitle(index)  -> title, level, suggestedGroup, isHeader, isCollapsed,
    --                               isComplete, frequency, questID, …   (positional)
    --     isComplete: 1 = complete/ready-to-turn-in · -1 = failed · nil = in progress
    --     frequency : 1 = default · 2 = daily · 3 = weekly
    local function snapshotQuestLog()
        local quests = {}
        local num = GetNumQuestLogEntries()
        local zone = nil   -- the quest log groups quests under zone HEADER rows; each quest
                           -- belongs to the most-recent header seen while walking (ADR 0211
                           -- amendment). nil for a quest that precedes any header.
        for i = 1, num do
            local title, level, _, isHeader, _, isComplete, frequency, questID = GetQuestLogTitle(i)
            if isHeader then
                zone = title
            elseif questID then
                quests[questID] = {
                    ["title"]      = title,
                    ["level"]      = level or 0,
                    ["zone"]       = zone,
                    ["frequency"]  = QUESTLOG_FREQ[frequency],
                    ["complete"]   = isComplete == 1,
                    ["failed"]     = isComplete == -1,
                    ["objectives"] = questObjectives(questID),
                }
            end
        end
        return quests
    end

    -- Forever beta 1.60.1 namespace arm (ADR 0350): C_QuestLog.GetNumQuestLogEntries/GetInfo/
    -- IsComplete/IsFailed exist there and the legacy globals do not. QuestInfo.frequency is
    -- Enum.QuestFrequency, ZERO-based (Default 0 / Daily 1 / Weekly 2 / ResetByScheduler 3),
    -- so this arm cannot share the Era table above. Anything else stores nil.
    local QUESTLOG_NS_FREQ = { [0] = "default", [1] = "daily", [2] = "weekly", [3] = "resetbyscheduler" }

    local function questStatus(fn, questID)
        local ok, v = pcall(fn, questID)
        return ok and v == true
    end

    local function snapshotQuestLogNamespace()
        local quests = {}
        local num = C_QuestLog.GetNumQuestLogEntries()   -- first return bounds the walk
        if type(num) ~= "number" then error("quest log count unreadable") end
        local zone = nil
        for i = 1, num do
            local info = C_QuestLog.GetInfo(i)
            if type(info) == "table" then
                if info.isHeader then
                    zone = info.title
                else
                    local questID = info.questID
                    if type(questID) == "number" and questID > 0 then
                        local complete = questStatus(C_QuestLog.IsComplete, questID)
                        -- the client's own QuestLogQuests_ShouldShowQuestButton predicate
                        if not info.isTask and not info.isHidden
                           and (not info.isBounty or complete) then
                            quests[questID] = {
                                ["title"]      = info.title,
                                ["level"]      = info.level or 0,
                                ["zone"]       = zone,
                                ["frequency"]  = QUESTLOG_NS_FREQ[info.frequency],
                                ["complete"]   = complete,
                                ["failed"]     = questStatus(C_QuestLog.IsFailed, questID),
                                ["objectives"] = questObjectives(questID),
                            }
                        end
                    end
                end
            end
        end
        return quests
    end

    -- The arm both the snapshot and the title lookup walk, chosen by EXISTENCE (ADR 0350 D1):
    -- the namespace arm when all five C_QuestLog accessors exist, else the Era legacy arm,
    -- else nil.
    local function questLogArm()
        local q = C_QuestLog
        if q and q.GetNumQuestLogEntries and q.GetInfo and q.IsComplete
           and q.IsFailed and q.GetQuestObjectives then
            return "namespace"
        elseif GetNumQuestLogEntries and GetQuestLogTitle
               and q and q.GetQuestObjectives then
            return "legacy"
        end
        return nil
    end

    -- ADR 0336: the title of a quest currently in the log, read through the same arm the
    -- snapshot uses. nil when the quest is not in the log, the log cannot be read, or the
    -- title is secret/empty (the ledger stores nothing rather than an invented name).
    ns.questTitle = function(questID)
        if type(questID) ~= "number" then return nil end
        local arm = questLogArm()
        if not arm then return nil end
        local ok, title = pcall(function()
            if arm == "namespace" then
                local num = C_QuestLog.GetNumQuestLogEntries()
                if type(num) ~= "number" then return nil end
                for i = 1, num do
                    local info = C_QuestLog.GetInfo(i)
                    if type(info) == "table" and not info.isHeader and info.questID == questID then
                        return info.title
                    end
                end
            else
                for i = 1, GetNumQuestLogEntries() do
                    local title, _, _, isHeader, _, _, _, id = GetQuestLogTitle(i)
                    if not isHeader and id == questID then return title end
                end
            end
            return nil
        end)
        if not ok or type(title) ~= "string" or title == "" or ns.isSecret(title) then
            return nil
        end
        return title
    end

    -- Settle-capture: arm chosen by EXISTENCE per capture (ADR 0350 D1): the namespace arm
    -- when all five C_QuestLog accessors exist, else the Era legacy arm, else NO write (never
    -- clobbering a prior snapshot). The outer pcall backstops a total failure of the walk.
    -- `ts` is stamped at settle time (mirrors captureStats), not at the arming trigger.
    local function captureQuestLog()
        if not capture.ok("questlog") then return end   -- ADR 0353: neither arm's accessors exist
        local arm = questLogArm()
        local walk
        if arm == "namespace" then
            walk = snapshotQuestLogNamespace
        elseif arm == "legacy" then
            walk = snapshotQuestLog
        else
            return
        end
        local ok, quests = pcall(walk)
        if not ok or type(quests) ~= "table" then return end
        entry()["questlog"] = { ["captured"] = true, ["ts"] = time(), ["quests"] = quests }
    end

    -- Debounce the six quest-log-change triggers: (re)arm ONE shared one-shot timer;
    -- unconditional overwrite on settle (no change-gate), exactly like armStatsSnapshot.
    -- Falls back to an immediate synchronous capture without C_Timer.
    armQuestLogSnapshot = ns.debounce(QUESTLOG_DEBOUNCE_SEC, function() captureQuestLog() end)
end

-- ── trade-window (ADR 0158: capture retired) ─────────────────────────────────
-- Face-to-face trades are now ingested from Journalator's Trades section (richer:
-- includes item contents, ADR 0158). The ["trades"] section is no longer written.
-- UI_INFO_MESSAGE is kept so the addon still seeds the character identity section when
-- a trade completes — the regression guard (test_completed_trade_keeps_character_identity_section)
-- verifies this. TRADE_SHOW/TRADE_ACCEPT_UPDATE/TRADE_CLOSED handlers are removed.
local function onTradeComplete(arg1, arg2)
    if arg1 ~= ERR_TRADE_COMPLETE and arg2 ~= ERR_TRADE_COMPLETE then return end
    entry()  -- seed character identity; no ["trades"] write (ADR 0158)
end

-- ── talent allocation (ADR 0108, ADR 0356) ───────────────────────────────────────
-- Latest-wins snapshot of THIS character's full talent build(s) — per-tab points spent
-- plus every SPENT talent's rank. Always readable (no window), so it's a "fresh" facet
-- captured on login + on each point spent, like gear/skills. The dominant tab (most
-- points) is the spec, from which the host side derives the played-ROLE (tank/dps/healer);
-- other players' talents are unreadable, which is why role is self-only.
--
-- Two arms, chosen by existence (ADR 0356 D1, the first satisfied alternative of the
-- requirement row):
--   trait arm (Forever): the build is a trait config per SPEC GROUP; tabs are the class
--     tree's trait groups, talents its nodes (read through the shared `ns.readTraitNodes`).
--     ["talents"] = { ts=, gold=, activeSpecGroup=, specGroups = { { specGroup=, fingerprint=,
--       tabs = { { name=, spent=, traitGroupId=, talents = { { name=, rank=, max=, nodeId=,
--       entryId=, definitionId=, spellId= }, … } }, … } }, … } }
--   legacy arm (Era): the 0108 shape plus the fingerprint:
--     ["talents"] = { ts=, gold=, tabs = { { name=, spent=, talents = { { name=, rank=, max=, tier=, col= }, … } }, … },
--       fingerprint= }
-- Only rank>0 talents are recorded (the allocation is where points WENT); talent_index is
-- host-derived from array position. A read returns nil — and so writes nothing, keeping the
-- prior snapshot — when the API is not ready (empty-guard), a config has staged changes
-- (staged ranks already show in activeRank), or the structure is unreadable (D3): one
-- failing group withholds every group. A spent node the shared reader cannot read is
-- skipped, not fatal (R1). `gold` (ADR 0115) is GetMoney() stamped at write time, so a LATER
-- respec's moneyBefore reading is reliable.
--
-- ["talentBuilds"] (D13/D14) is the append-only build store, keyed by the allocation's
-- FINGERPRINT: { [fp] = { fingerprint=, arm="T"|"E", firstSeen=, lastSeen=, ranks={…} } }.
-- `ns.talentFingerprint(str)` is the exported hash.
-- `captureTalents` (a handler export) and `dominantSpec` (called from the dungeon-run
-- capture below) are this cluster's exports; everything else is private to it (ADR 0331: a
-- `do...end` block costs no upvalues, so its locals stop counting once `end` is reached).
local captureTalents
local dominantSpec
do
    -- D13: h = fmod(h * 257 + byte, 17592186044399), the largest prime below 2^44, so every
    -- intermediate stays below 2^53 and is exact in a double (math.fmod, never %).
    local FP_PRIME = 17592186044399
    local function fingerprintOf(canonical)
        local h = 0
        for i = 1, #canonical do
            h = math.fmod(h * 257 + canonical:byte(i), FP_PRIME)
        end
        return h
    end
    ns.talentFingerprint = fingerprintOf

    -- R2: a paid reset's fee lands after the regression is detected (measured 0.376 s later);
    -- the first PLAYER_MONEY within this window re-reads the entry's moneyAfter.
    local FEE_WINDOW_SEC = 2
    local pendingFee = nil   -- { rows = { respec entry, … }, at = GetTime() at detection }

    local LEGACY_TREE_KEYS = { "LEGACY_TREE_PROFESSIONS_ID", "LEGACY_TREE_ADVENTURE_ID",
                               "LEGACY_TREE_PROGRESSION_ID" }

    -- The pcall'd first return, or nil when the call raises.
    local function try(fn, ...)
        local ok, v = pcall(fn, ...)
        if ok then return v end
        return nil
    end

    -- D2 item 6: the character's Legacy allocation, for the fingerprint and build store only.
    -- Returns { { treeId=, ranks = { {nodeId=, rank=}, … } }, … } in ascending tree id (empty
    -- when the client has no Legacy System), or nil when a piece of it is unreadable (D3).
    local function readLegacyAllocation()
        if not (type(Constants) == "table" and type(Constants.LegacyConsts) == "table"
                and C_Traits and C_Traits.GetConfigIDByTreeID) then
            return {}
        end
        local ids, seen = {}, {}
        for _, key in ipairs(LEGACY_TREE_KEYS) do
            local id = ns.cleanNumber(Constants.LegacyConsts[key])
            if id == nil then return nil end
            if not seen[id] then seen[id] = true; ids[#ids + 1] = id end
        end
        table.sort(ids)
        local out = {}
        for _, treeId in ipairs(ids) do
            local config = ns.cleanNumber(try(C_Traits.GetConfigIDByTreeID, treeId))
            if config == nil then return nil end
            local okStaged, staged = pcall(C_Traits.ConfigHasStagedChanges, config)
            if not okStaged or staged then return nil end
            -- an empty node list is "not loaded" (D3, R4); readTraitNodes answers {} for it
            -- and for "nothing spent" alike, so the id list itself is asked
            local all = try(C_Traits.GetTreeNodes, treeId)
            if not ns.plainTable(all) or #all == 0 then return nil end
            local rows = ns.readTraitNodes(config, treeId)
            if rows == nil then return nil end
            local ranks = {}
            for _, r in ipairs(rows) do
                ranks[#ranks + 1] = { ["nodeId"] = r.nodeId, ["rank"] = r.rank }
            end
            table.sort(ranks, function(a, b) return a.nodeId < b.nodeId end)
            out[#out + 1] = { ["treeId"] = treeId, ["ranks"] = ranks }
        end
        return out
    end

    -- A config's class trait tree and its trait groups: returns tree, groups (each
    -- { id, order, name }, ascending orderIndex then id), or nil when any read is unusable.
    function ns.classTraitGroups(config)
        local info = try(C_Traits.GetConfigInfo, config)
        if not ns.plainTable(info) or not ns.plainTable(info.treeIDs) then return nil end
        local tree = ns.cleanNumber(info.treeIDs[1])
        if tree == nil then return nil end
        local display = try(C_Traits.GetGroupDisplayInfoByTreeID, tree)
        if not ns.plainTable(display) then return nil end
        local groups = {}
        for _, row in ipairs(display) do
            if ns.plainTable(row) then
                local gid, order = ns.cleanNumber(row.groupID), ns.cleanNumber(row.orderIndex)
                if gid and order then
                    local nm = row.displayName
                    if type(nm) ~= "string" or ns.isSecret(nm) then nm = nil end
                    groups[#groups + 1] = { id = gid, order = order, name = nm }
                end
            end
        end
        if #groups == 0 then return nil end
        table.sort(groups, function(a, b)
            if a.order ~= b.order then return a.order < b.order end
            return a.id < b.id
        end)
        return tree, groups
    end

    -- The client's currency answer for trait groups: a map of trait group id to that row's
    -- first currencyInfos table, or nil when the call fails or answers a non-table.
    function ns.groupCurrencies(config, groupIds)
        local currency = try(C_Traits.GetGroupCurrencyInfo, config, groupIds)
        if not ns.plainTable(currency) then return nil end
        local byGroup = {}
        for _, row in ipairs(currency) do
            if ns.plainTable(row) and ns.plainTable(row.currencyInfos) then
                local gid = ns.cleanNumber(row.traitNodeGroupID)
                local ci = row.currencyInfos[1]
                if gid and ns.plainTable(ci) then byGroup[gid] = ci end
            end
        end
        return byGroup
    end

    -- D2: one spec group's class build, or nil when any read is unready/staged/unreadable.
    local function readClassGroup(group, legacy)
        local config = ns.cleanNumber(try(C_SpecializationInfo.GetCombatConfigIDForSpecGroup, group))
        if config == nil then return nil end
        local okStaged, staged = pcall(C_Traits.ConfigHasStagedChanges, config)
        if not okStaged or staged then return nil end

        local tree, groups = ns.classTraitGroups(config)
        if tree == nil then return nil end
        local tabOf, groupIds = {}, {}
        for i, g in ipairs(groups) do tabOf[g.id] = i; groupIds[i] = g.id end

        -- the ONE node walk of this config (R3): every spent node, once
        local rows = ns.readTraitNodes(config, tree)
        if rows == nil then return nil end
        local perTab = {}
        for i = 1, #groups do perTab[i] = {} end
        local classRanks = {}
        for _, r in ipairs(rows) do
            -- R1: a node whose entry or definition id could not be read is skipped
            if r.entryId ~= nil and r.definitionId ~= nil then
                -- D2 item 5: a spent node names exactly one trait group (a duplicate id counts once)
                local hit, hits, seen = nil, 0, {}
                if type(r.groupIDs) == "table" then
                    for _, id in ipairs(r.groupIDs) do
                        local ti = tabOf[id]
                        if ti and not seen[ti] then seen[ti] = true; hits = hits + 1; hit = ti end
                    end
                end
                if hits ~= 1 then return nil end
                local list = perTab[hit]
                list[#list + 1] = r
                classRanks[#classRanks + 1] = { ["nodeId"] = r.nodeId, ["traitGroupId"] = groups[hit].id,
                                                ["rank"] = r.rank }
            end
        end

        -- D2 item 2: a tab's spent is the client's own figure; an empty answer is 0
        local currencyOf = ns.groupCurrencies(config, groupIds)
        if currencyOf == nil then return nil end
        local spentBy = {}
        for gid, ci in pairs(currencyOf) do
            local spent = ns.cleanNumber(ci.spent)
            if spent then spentBy[gid] = spent end
        end

        local tabs = {}
        for i, g in ipairs(groups) do
            local list = perTab[i]
            -- D2 item 4: the client's layout order, ascending posY, posX, then node id
            table.sort(list, function(a, b)
                local ay, by = a.posY or 0, b.posY or 0
                if ay ~= by then return ay < by end
                local ax, bx = a.posX or 0, b.posX or 0
                if ax ~= bx then return ax < bx end
                return a.nodeId < b.nodeId
            end)
            local talents = {}
            for _, r in ipairs(list) do
                talents[#talents + 1] = {
                    ["name"] = r.name, ["rank"] = r.rank, ["max"] = r.maxRanks,
                    ["nodeId"] = r.nodeId, ["entryId"] = r.entryId,
                    ["definitionId"] = r.definitionId, ["spellId"] = r.spellId,
                }
            end
            tabs[i] = { ["name"] = g.name, ["spent"] = spentBy[g.id] or 0,
                        ["traitGroupId"] = g.id, ["talents"] = talents }
        end

        -- D13: the canonical string, class part then one segment per Legacy tree with a rank
        table.sort(classRanks, function(a, b) return a.nodeId < b.nodeId end)
        local parts = {}
        for i, r in ipairs(classRanks) do parts[i] = r.nodeId .. ":" .. r.rank end
        local canonical = "T|" .. table.concat(parts, ",")
        local ranks = {}
        for _, r in ipairs(classRanks) do ranks[#ranks + 1] = r end
        for _, tree in ipairs(legacy) do
            if #tree.ranks > 0 then
                local lp = {}
                for i, r in ipairs(tree.ranks) do
                    lp[i] = r.nodeId .. ":" .. r.rank
                    ranks[#ranks + 1] = { ["legacyTreeId"] = tree.treeId, ["nodeId"] = r.nodeId,
                                          ["rank"] = r.rank }
                end
                canonical = canonical .. ";L" .. tree.treeId .. "=" .. table.concat(lp, ",")
            end
        end
        return { specGroup = group, tabs = tabs, ranks = ranks, arm = "T",
                 fingerprint = fingerprintOf(canonical) }
    end

    -- The trait arm: every spec group's build, or nil (D3: the whole read is withheld).
    local function readTraitArm()
        if ns.cleanNumber(try(C_ClassTalents.GetActiveConfigID)) == nil then return nil end   -- not ready
        local n = ns.cleanNumber(try(GetNumSpecGroups))
        if n == nil or n < 1 then return nil end
        local active = ns.cleanNumber(try(C_SpecializationInfo.GetActiveSpecGroup))
        if active == nil or active < 1 or active > n then return nil end
        local legacy = readLegacyAllocation()
        if legacy == nil then return nil end
        local groups = {}
        for g = 1, n do
            local built = readClassGroup(g, legacy)
            if built == nil then return nil end
            groups[#groups + 1] = built
        end
        return { arm = "T", active = active, groups = groups }
    end

    -- The legacy arm (Era): the 0108 reads, unchanged, plus the D13 fingerprint over the
    -- client's own (tab, index) of each spent talent.
    local function readLegacyArm()
        local nTabs = GetNumTalentTabs() or 0
        if nTabs == 0 then return nil end
        local tabs, ranks, parts = {}, {}, {}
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
                    parts[#parts + 1] = tab .. "." .. i .. ":" .. rank
                    ranks[#ranks + 1] = { ["tab"] = tab, ["index"] = i, ["rank"] = rank }
                end
            end
            tabs[#tabs + 1] = { ["name"] = name, ["spent"] = spent or 0, ["talents"] = talents }
        end
        local group = { specGroup = 1, tabs = tabs, ranks = ranks, arm = "E",
                        fingerprint = fingerprintOf("E|" .. table.concat(parts, ",")) }
        return { arm = "E", active = 1, groups = { group } }
    end

    -- {arm, active, groups = { {specGroup, tabs, ranks, arm, fingerprint}, … }} or nil.
    local function snapshotTalents()
        local alt = capture.firstAlt("talents")
        if alt == 1 then return readTraitArm() end
        if alt == 2 then return readLegacyArm() end
        return nil
    end

    -- Sum spent points across a tabs array/table (either a fresh read or a stored
    -- `tabs` table read back from SavedVariables).
    local function totalSpent(tabs)
        local total = 0
        for _, t in pairs(tabs) do total = total + (t["spent"] or 0) end
        return total
    end

    -- The tabs a stored ["talents"] section holds for each spec group: a trait-shaped
    -- section by its specGroups, a legacy-shaped one (D4) as group 1.
    local function storedTabsByGroup(section)
        local out = {}
        if type(section) ~= "table" then return out end
        if type(section["specGroups"]) == "table" then
            for _, g in ipairs(section["specGroups"]) do
                if type(g) == "table" and type(g["tabs"]) == "table" and g["specGroup"] ~= nil then
                    out[g["specGroup"]] = g["tabs"]
                end
            end
        elseif type(section["tabs"]) == "table" then
            out[1] = section["tabs"]
        end
        return out
    end

    -- D14: upsert each group's build into the append-only store, `firstSeen` set once.
    local function upsertBuilds(c, snap, ts)
        local store = c["talentBuilds"]
        if type(store) ~= "table" then store = {}; c["talentBuilds"] = store end
        for _, g in ipairs(snap.groups) do
            local e = store[g.fingerprint]
            if type(e) == "table" then
                e["lastSeen"] = ts
            else
                store[g.fingerprint] = { ["fingerprint"] = g.fingerprint, ["arm"] = g.arm,
                                         ["firstSeen"] = ts, ["lastSeen"] = ts, ["ranks"] = g.ranks }
            end
        end
    end

    captureTalents = function()
        local snap = snapshotTalents()
        if not snap then return end   -- empty-guard: talent API not ready / staged / unreadable

        local c = entry()
        local prior = c["talents"]
        local ts = time()

        -- ADR 0115 / 0356 D6: BEFORE the latest-wins overwrite below destroys it, check per
        -- spec group whether the new total spent points REGRESSED against the prior build —
        -- the class-trainer respec signature. A regressed group snapshots its prior tabs into
        -- the append-only ["respecs"] ring alongside both money readings. A group present in
        -- only one of the two snapshots is not compared; a switch of the active group changes
        -- no total.
        local priorTabs = storedTabsByGroup(prior)
        local fresh = {}
        for _, g in ipairs(snap.groups) do
            local pt = priorTabs[g.specGroup]
            if pt and totalSpent(g.tabs) < totalSpent(pt) then
                local log = c["respecs"]
                if type(log) ~= "table" then log = {}; c["respecs"] = log end
                -- Do NOT compact/renumber: respec_index (this array position) is the
                -- stable ingest identity key. Respecs are rare, so an unbounded-enough
                -- ring is fine — no table.remove(1) eviction here.
                local row = {
                    ["ts"]          = ts,
                    ["specGroup"]   = g.specGroup,
                    ["moneyBefore"] = prior["gold"] or GetMoney(),
                    ["moneyAfter"]  = GetMoney(),
                    ["priorBuild"]  = { ["tabs"] = pt },
                }
                log[#log + 1] = row
                fresh[#fresh + 1] = row
            end
        end
        -- R2: the fee is taken a moment after the detection; remember where to re-read it.
        if #fresh > 0 then
            pendingFee = { rows = fresh, at = GetTime and GetTime() or nil }
        end

        -- The latest-wins overwrite proceeds, stamping `gold` at write time (ADR 0115).
        if snap.arm == "T" then
            local groups = {}
            for _, g in ipairs(snap.groups) do
                groups[#groups + 1] = { ["specGroup"] = g.specGroup, ["fingerprint"] = g.fingerprint,
                                        ["tabs"] = g.tabs }
            end
            c["talents"] = { ["ts"] = ts, ["gold"] = GetMoney(), ["activeSpecGroup"] = snap.active,
                             ["specGroups"] = groups }
        else
            local g = snap.groups[1]
            c["talents"] = { ["ts"] = ts, ["gold"] = GetMoney(), ["tabs"] = g.tabs,
                             ["fingerprint"] = g.fingerprint }
        end
        upsertBuilds(c, snap, ts)
    end

    -- R2: the first PLAYER_MONEY within FEE_WINDOW_SEC of a detected regression re-reads
    -- the entry's moneyAfter (the fee); any other PLAYER_MONEY just closes the window.
    ns.talentFeeWindow = function()
        local p = pendingFee
        if not p then return end
        pendingFee = nil
        local now = GetTime and GetTime() or nil
        if now == nil or p.at == nil or now - p.at > FEE_WINDOW_SEC then return end
        for _, row in ipairs(p.rows) do row["moneyAfter"] = GetMoney() end
    end

    -- The character's current spec = the talent tab with the most points spent. Returns
    -- (tabName, points), or (nil, nil) when talents aren't readable. Stamped onto each run at
    -- close so the played-role is correct even if the character later respecs. On the trait
    -- arm it reads the ACTIVE spec group's tabs of the last snapshot written (R7), nil when
    -- none was written; the legacy arm reads the client live, as before.
    dominantSpec = function()
        local tabs
        if capture.firstAlt("talents") == 1 then
            local section = entry()["talents"]
            if type(section) ~= "table" then return nil, nil end
            local byGroup = storedTabsByGroup(section)
            tabs = byGroup[section["activeSpecGroup"] or 1]
        else
            local snap = snapshotTalents()
            tabs = snap and snap.groups[1].tabs or nil
        end
        if type(tabs) ~= "table" then return nil, nil end
        local bestName, bestPts = nil, -1
        for _, t in ipairs(tabs) do
            if (t["spent"] or 0) > bestPts then bestName, bestPts = t["name"], t["spent"] end
        end
        if bestPts < 0 then return nil, nil end
        return bestName, bestPts
    end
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
-- (ADR 0331 D4: registered only where CombatLogGetCurrentEventInfo exists; on a client
-- without it, everything this section feeds captures nothing.)
-- COMBAT_LOG_EVENT_UNFILTERED is now a STATIC, always-on, world-wide subscription
-- (ADR 0114 "Reconciliation with ADR 0108") so the self-damage ring is fed in the open world;
-- 0108's dungeon kill-tracking still self-gates on an open run, so always-on delivery is a
-- no-op for it outside instances. GROUP_ROSTER_UPDATE is now ALSO STATIC (ADR 0128 —
-- previously it was the sole DYNAMIC_EVENTS member, registered only while a run was open):
-- the world group-formation episode capture (below) needs it live outside instances too,
-- so it is now registered at load and stays registered before/during/after a run. This
-- leaves DYNAMIC_EVENTS empty; openNewRun/commitRun's register/unregister loops over it
-- become harmless no-ops, kept for shape symmetry should a future facet need per-run
-- dynamic registration again. `frame` is forward-declared here and created with the main
-- dispatch frame below.
local frame
local DYNAMIC_EVENTS = {}
-- Forward-declared (ADR 0124): onEnteringWorld below calls it as a PLAYER_ENTERING_WORLD
-- fallback refresh, but the PvP section (which defines it) lives further down the file
-- alongside the other append-only ledgers it shares tuning with.
local captureStanding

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

-- Read one unit into a member record (ADR 0449 D3), shared by the dungeon run roster and the
-- world group roster so both keep ONE member shape. name/class/level are last-seen wins;
-- race (token), raceId and role are merged per field over `prev`: a read that answers
-- overwrites, a secret/absent/invalid/erroring read keeps the earlier value, and a role
-- answered NONE clears it. Every value passes isSecretValue (ADR 0332).
local MEMBER_ROLES = { ["TANK"] = true, ["HEALER"] = true, ["DAMAGER"] = true }
local function readMember(unit, isSelf, prev)
    local m = {
        ["name"]   = unitName(unit),
        ["class"]  = select(2, UnitClass(unit)),   -- class token (ADR 0054)
        ["level"]  = UnitLevel(unit),
        ["self"]   = isSelf or nil,
        ["race"]   = prev and prev["race"] or nil,
        ["raceId"] = prev and prev["raceId"] or nil,
        ["role"]   = prev and prev["role"] or nil,
    }
    if type(UnitRace) == "function" then
        local ok, _, token, id = pcall(UnitRace, unit)
        if ok then
            if type(token) == "string" and token ~= "" and not isSecretValue(token) then
                m["race"] = token
            end
            if type(id) == "number" and not isSecretValue(id) then m["raceId"] = id end
        end
    end
    if type(UnitGroupRolesAssigned) == "function" then
        local ok, role = pcall(UnitGroupRolesAssigned, unit)
        if ok and type(role) == "string" and not isSecretValue(role) then
            if MEMBER_ROLES[role] then
                m["role"] = role
            elseif role == "NONE" then
                m["role"] = nil
            end
        end
    end
    return m
end

-- Add/refresh one unit in the open run's member set, keyed by GUID (last-seen class/level
-- wins). A nil GUID (empty party slot) is a no-op, so we can blindly sweep party1..4 / raid1..N.
local function addRunMember(unit, isSelf)
    if not openRun then return end
    local guid = UnitGUID and UnitGUID(unit)
    if not guid then return end
    openRun.members[guid] = readMember(unit, isSelf, openRun.members[guid])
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

-- Serialize the open run's GUID-/npcID-keyed member/kill MAPS into the ARRAYS the
-- committed ["dungeons"] row (and the ADR 0136 write-through slot) store — shared by
-- commitRun's close write, writeThroughOpenRun's live mirror, and the login-recovery
-- commit path (recoverOpenRun), so all three agree on one shape.
local function serializeRunMembers(membersMap)
    local out = {}
    for guid, m in pairs(membersMap) do
        out[#out + 1] = { ["guid"] = guid, ["name"] = m["name"], ["class"] = m["class"],
                          ["level"] = m["level"], ["self"] = m["self"],
                          ["race"] = m["race"], ["raceId"] = m["raceId"], ["role"] = m["role"] }
    end
    return out
end

local function serializeRunKills(killsMap)
    local out = {}
    for npc, k in pairs(killsMap) do
        out[#out + 1] = { ["npc"] = npc, ["name"] = k["name"], ["n"] = k["n"],
                          ["firstTs"] = k["firstTs"], ["lastTs"] = k["lastTs"] }
    end
    return out
end

-- Deserialize a write-through slot's ARRAY-shaped members/kills back into the GUID-/
-- npcID-keyed MAPS the live `openRun` uses (ADR 0136 same-instance restore) — the inverse
-- of serializeRunMembers/serializeRunKills. Returns the kills map plus the running
-- killCount (so a restored run's cap bookkeeping picks up where it left off). Tolerant of
-- a missing/malformed array (nil or non-table) — yields an empty map rather than erroring.
local function deserializeRunMembers(arr)
    local out = {}
    if type(arr) == "table" then
        for _, m in pairs(arr) do
            if type(m) == "table" and m["guid"] then
                out[m["guid"]] = { ["name"] = m["name"], ["class"] = m["class"],
                                   ["level"] = m["level"], ["self"] = m["self"],
                                   ["race"] = m["race"], ["raceId"] = m["raceId"],
                                   ["role"] = m["role"] }
            end
        end
    end
    return out
end

local function deserializeRunKills(arr)
    local out, count = {}, 0
    if type(arr) == "table" then
        for _, k in pairs(arr) do
            if type(k) == "table" and k["npc"] then
                out[k["npc"]] = { ["name"] = k["name"], ["n"] = k["n"],
                                  ["firstTs"] = k["firstTs"], ["lastTs"] = k["lastTs"] }
                count = count + 1
            end
        end
    end
    return out, count
end

-- Write-through the live `openRun` into the per-character SV scratch slot (ADR 0136), so a
-- disconnect/reload/crash-after-flush doesn't silently lose the run. SYNCHRONOUS — no timer:
-- called directly at every mutation point (open, roster refresh, kill census), never on a
-- debounce. Commit-shaped: the SAME member/kill array serialization commitRun uses, so a
-- PLAYER_LOGIN recovery can promote the slot straight into a ["dungeons"] row, or restore it
-- back into memory, with no extra shape work. A no-op when no run is open.
local function writeThroughOpenRun()
    if not openRun then return end
    entry()["openRun"] = {
        ["id"] = openRun.id, ["name"] = openRun.name, ["type"] = openRun.type,
        ["difficulty"] = openRun.difficulty, ["enteredTs"] = openRun.enteredTs,
        ["members"] = serializeRunMembers(openRun.members),
        ["kills"] = serializeRunKills(openRun.kills),
    }
end

-- Snapshot the whole group into the run's member set (union over the run, ADR 0108 gotcha
-- 6). Always includes the player; a solo run records just the self row.
local function refreshRunRoster()
    if not openRun then return end
    forEachGroupUnit(addRunMember)
    writeThroughOpenRun()   -- ADR 0136: mirror the refreshed roster into the SV slot
end

-- ── world group-formation episode capture (ADR 0128) ────────────────────────────
-- Questing partners, grind parties, outdoor-raid members — invisible to the dungeon-run
-- facet above (0108 only captures membership *while inside* a party/raid instance). The
-- world episode brackets group membership seen OUTSIDE any instance: it opens on the
-- first non-self roster member, unions members by GUID (last-seen wins, mirroring
-- addRunMember), and closes/commits when the group dissolves, on instance entry
-- (handoff — the two legs are disjoint), or at logout. `openGroupSession` holds the open
-- accumulator in memory; nil when none is open. Attribution/display only — NEVER an
-- engine input (ADRs 0026/0034).
local openGroupSession = nil   -- { startTs, zone, members = { [guid] = {name,class,level,self} } } or nil

-- Add/refresh one unit in the open world episode's member set, keyed by GUID (last-seen
-- name/class/level wins). Mirrors addRunMember exactly, just against openGroupSession.
local function addGroupMember(unit, isSelf)
    if not openGroupSession then return end
    local guid = UnitGUID and UnitGUID(unit)
    if not guid then return end
    openGroupSession.members[guid] = readMember(unit, isSelf, openGroupSession.members[guid])
end

-- The open/close driver is the count of NON-SELF units that resolve a GUID in the
-- forEachGroupUnit roster walk — NOT the raw GetNumGroupMembers() integer (its
-- self-inclusion semantics are an ambiguous seam we must not depend on; ADR 0128).
local function countNonSelfGroupUnits()
    local n = 0
    forEachGroupUnit(function(unit, isSelf)
        if not isSelf and UnitGUID and UnitGUID(unit) then n = n + 1 end
    end)
    return n
end

-- Close (commit) the open world episode: stamp endTs, serialize the member map to an
-- ARRAY, append {startTs, endTs, zone, members} to ["groupSessions"], clear the
-- accumulator, FIFO-cap at GROUP_SESSION_CAP. A no-op when nothing is open (idempotent
-- close, like closeDeathWith/commitRun).
local function closeGroupSession()
    if not openGroupSession then return end
    local g = openGroupSession
    openGroupSession = nil
    local endTs = time()

    local members = serializeRunMembers(g.members)

    local ringRow = {
        ["startTs"] = g.startTs, ["endTs"] = endTs, ["zone"] = g.zone, ["members"] = members,
    }
    ns.ringAppend("groupSessions", ringRow, GROUP_SESSION_CAP)
end

-- Drive the world-episode state machine from a GROUP_ROSTER_UPDATE fire (ADR 0128).
-- OPEN-WORLD ONLY: gated on the player being in NO instance at all (IsInInstance() false)
-- — not merely "not a party/raid instance". Any instance (dungeon/raid AND pvp/arena)
-- suppresses the world episode: party/raid is owned by the dungeon facet (0108), and
-- pvp/arena is excluded entirely (0128 gotcha 3, ADR 0108 precedent). Solo guard: never
-- opens with only self present (nonSelf == 0 never opens).
local function refreshWorldGroupRoster()
    local inInstance = IsInInstance and IsInInstance() or false
    if inInstance then
        closeGroupSession()
        return
    end
    local nonSelf = countNonSelfGroupUnits()
    if nonSelf == 0 then
        closeGroupSession()
        return
    end
    if not openGroupSession then
        openGroupSession = { ["startTs"] = time(),
                             ["zone"] = GetRealZoneText and GetRealZoneText() or nil,
                             ["members"] = {} }
    end
    forEachGroupUnit(addGroupMember)
end

-- Parse a WoW GUID string and return the npcID for Creature/Vehicle units, else nil.
-- The 6th dash-field of "Creature-0-<server>-<inst>-<zoneUID>-<npcID>-<spawnUID>" is
-- the npcID; Vehicle GUIDs share the same layout. Reusable seam for always-on
-- combat-log subscriptions (ADRs 0119/0128) that must parse GUIDs outside a run gate.
local function npcIDFromGUID(guid)
    local kind, id = ns.parseGuid(guid)
    if not (kind == "Creature" or kind == "Vehicle") then return nil end
    return id
end

-- ADR 0119's open-world kill census bucket, shared by the combat-log arm (PARTY_KILL) and
-- the event arm (ADR 0355). Counts one kill of `npcID` in `zoneID` at `ts`; a new
-- (npc,zone) key past WORLD_KILL_CAP is dropped silently, an existing one keeps counting.
local function recordWorldKill(npcID, name, zoneID, ts)
    local c = entry()
    if type(c["world_kills"]) ~= "table" then c["world_kills"] = {} end
    local wk = c["world_kills"]
    local key = npcID .. ":" .. zoneID
    local bucket = wk[key]
    if bucket then
        bucket["n"]      = bucket["n"] + 1
        bucket["lastTs"] = ts
    else
        local count = 0
        for _ in pairs(wk) do count = count + 1 end
        if count < WORLD_KILL_CAP then
            wk[key] = { ["npc"] = npcID, ["name"] = name, ["zone"] = zoneID, ["n"] = 1,
                        ["firstTs"] = ts, ["lastTs"] = ts }
        end
    end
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

-- ── consumable-use ledger (ADR 0122, trigger and lookup rewritten by ADR 0352) ──
-- consumableCache[spellId] = a LIST of candidates { itemId, itemName, count }, one per
-- item id, `count` summed over every carried slot at the last rebuild (ADR 0352 D3). A
-- cast whose spell id has no candidate writes nothing: that is the whole non-item filter.
-- In-memory ONLY: rebuilt on PLAYER_LOGIN and BAG_UPDATE_DELAYED, never saved.
-- `consumableUse` (one top-level local, ADR 0331's local cap) carries the rest:
--   .pending   uses of a spell shared by several candidates, awaiting the next bag update
--   .spellOf   the item -> use-spell resolver (modern C_Item arm, then legacy; R5)
--   .settle    BAG_UPDATE_DELAYED step 1: resolve + clear every pending use (D4, R2)
--   .onCast    UNIT_SPELLCAST_SUCCEEDED step (defined beside the craft handler)
local consumableCache = {}
local consumableUse = { pending = {} }

-- ADR 0352 D2/R5: modern arm first, each arm under pcall; an error or no answer moves to
-- the next arm; no arm answering means the item is not a candidate.
function consumableUse.spellOf(itemId)
    if C_Item and C_Item.GetItemSpell then
        local ok, _, spellID = pcall(C_Item.GetItemSpell, itemId)
        if ok and spellID then return spellID end
    end
    if GetItemSpell then
        local ok, _, spellID = pcall(GetItemSpell, itemId)
        if ok and spellID then return spellID end
    end
    return nil
end

-- Rebuild the spell -> candidates cache from the carried bags (ADR 0352 D2/D3). ADR 0331
-- D2: the accessors it walks with are checked first via the requirements table; absent,
-- the cache stays empty and the caller's sweep moves on.
local function buildConsumableCache()
    consumableCache = {}
    if not capture.ok("consumables") then return end
    local counts, order = {}, {}
    ns.walkCarried(function(iid, n)
        if counts[iid] == nil then counts[iid] = 0; order[#order + 1] = iid end
        counts[iid] = counts[iid] + n
    end)
    for _, iid in ipairs(order) do
        local spellID = consumableUse.spellOf(iid)
        if spellID then
            local itemName = itemInfoByID(iid)
            local list = consumableCache[spellID]
            if not list then list = {}; consumableCache[spellID] = list end
            list[#list + 1] = { itemId = iid, itemName = itemName, count = counts[iid] }
        end
    end
end

-- Append one use to the ring (FIFO, capped). R4: a nil name omits itemName.
function consumableUse.append(ts, cand, spellId)
    local ringRow = { ["ts"] = ts, ["itemId"] = cand.itemId,
                      ["itemName"] = cand.itemName, ["spellId"] = spellId }
    ns.ringAppend("consumables", ringRow, CONSUMABLE_BUFFER_CAP)
end

-- ADR 0352 D4/R2/R3: runs on BAG_UPDATE_DELAYED BEFORE the cache is rebuilt. Every
-- pending use is settled and cleared whatever is found; exactly one candidate whose
-- count fell (a missing candidate is 0; a rise is not a fall) claims the use.
function consumableUse.settle()
    local pending = consumableUse.pending
    consumableUse.pending = {}
    if #pending == 0 then return end
    local live = {}
    ns.walkCarried(function(iid, n) live[iid] = (live[iid] or 0) + n end)
    for _, p in ipairs(pending) do
        local faller, falls = nil, 0
        for _, cand in ipairs(p.cands) do
            if (live[cand.itemId] or 0) < cand.count then faller = cand; falls = falls + 1 end
        end
        if falls == 1 then consumableUse.append(p.ts, faller, p.spellId) end
    end
end

-- Fan-out combat-log handler (ADR 0114 reconciliation with 0108/0119/0143/0122):
--   1. Always-on self-damage ring: updates on every damage event destined for the player.
--   2. Player/pet PARTY_KILL block (one GUID lookup shared across both sub-legs):
--      PARTY_KILL is the only subevent that carries srcGUID (the killer); real Era
--      UNIT_DIED carries NO source (srcGUID/srcName are always nil), so kill attribution
--      (world census + mob-level context) MUST come from PARTY_KILL, not UNIT_DIED.
--      a. Open-world kill census (ADR 0119): when NO run is open; coalesces into
--         ["world_kills"] by (npc,zone).
--      b. Mob-level kill context (ADR 0143): always-on; stashes lastKill so the
--         next matching CHAT_MSG_COMBAT_XP_GAIN line can stamp mobLevel.
--   (The consumable-use ledger left this handler in ADR 0352: it rides
--      UNIT_SPELLCAST_SUCCEEDED, which every client delivers.)
--   3. Run-gated kill census: 0108's UNIT_DIED kill dedup, self-gated on an open run.
-- Called for EVERY COMBAT_LOG_EVENT_UNFILTERED (now registered statically, not dynamically).
local function onCombatLogEvent()
    -- ADR 0353: read from the requirements table, never restated here. Every facet the
    -- combat log feeds names CombatLogGetCurrentEventInfo, so a wanted event has the accessor.
    if not capture.wants("COMBAT_LOG_EVENT_UNFILTERED") then return end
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

    -- ── 2. Player/pet PARTY_KILL block — GUIDs computed once for both sub-legs ──
    -- PARTY_KILL carries srcGUID (killer) + destGUID/destName (victim). Real Era
    -- UNIT_DIED carries NO source, so attribution (world census, mob-level) rides here.
    if subevent == "PARTY_KILL" and type(destGUID) == "string" then
        local playerGUID = UnitGUID("player")
        local petGUID    = UnitGUID("pet")
        if srcGUID == playerGUID or (petGUID and srcGUID == petGUID) then

            -- ── 2a. Open-world kill census (ADR 0119) — open-world only, PARTY_KILL source ──
            if not openRun then
                local npcID = npcIDFromGUID(destGUID)
                if npcID then
                    local zoneID = (C_Map and C_Map.GetBestMapForUnit and
                                    C_Map.GetBestMapForUnit("player")) or 0
                    recordWorldKill(npcID, destName, zoneID, time())
                end
            end

            -- ── 2b. Mob-level kill context (ADR 0143) — always-on, PARTY_KILL source ──
            -- Stash { name, level, t } so the next matching CHAT_MSG_COMBAT_XP_GAIN
            -- line can stamp mobLevel. Level is read from the current target ONLY when
            -- its GUID matches the dying unit (derivable); otherwise level is nil and
            -- the XP entry degrades gracefully to 0117's name-only shape.
            -- Runs regardless of openRun (kill XP fires in dungeons too).
            -- Note: PARTY_KILL carries destGUID, so the UnitGUID("target") == destGUID
            -- check works identically here as it would on UNIT_DIED.
            local mobLvl = nil
            if UnitGUID("target") == destGUID then
                mobLvl = UnitLevel("target")
            end
            lastKill = { name = destName, level = mobLvl, t = time() }
        end
    end

    -- ── 3. Kill census (ADR 0108) — run-gated ───────────────────────────────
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
    writeThroughOpenRun()   -- ADR 0136: mirror the updated kill census into the SV slot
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

    local members = serializeRunMembers(r.members)
    local kills = serializeRunKills(r.kills)

    local c = entry()
    local ringRow = {
        ["id"] = r.id, ["name"] = r.name, ["type"] = r.type, ["difficulty"] = r.difficulty,
        ["enteredTs"] = r.enteredTs, ["leftTs"] = r.leftTs,
        ["pclass"] = r.pclass, ["pspec"] = r.pspec, ["pspecPts"] = r.pspecPts,
        ["members"] = members, ["kills"] = kills,
    }
    ns.ringAppend("dungeons", ringRow, DUNGEON_BUFFER_CAP)
    c["openRun"] = nil   -- ADR 0136: every clean close clears the write-through slot (no orphan)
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
    writeThroughOpenRun()   -- ADR 0136: seed the SV slot the instant the run opens
end

-- PLAYER_ENTERING_WORLD edge handler (ADR 0108 gotcha 1): open on entering a party/raid id
-- that differs from the open run; close on leaving party/raid instances; a same-id re-entry
-- (reload inside the instance) is no edge.
--
-- ADR 0128 handoff (gotcha 2): entering ANY instance (party/raid AND pvp/arena) closes an
-- open world group episode FIRST, before the dungeon-run open edge below fires, so the
-- world leg and the instance leg are disjoint time windows — no member is double-counted
-- across the two facets.
local function onEnteringWorld()
    if IsInInstance and IsInInstance() then
        closeGroupSession()
    end
    local inst = currentPartyRaidInstance()
    if inst and inst.id then
        if not openRun or openRun.id ~= inst.id then
            commitRun()
            openNewRun(inst)
        end
    else
        commitRun()
    end
    captureStanding()      -- ADR 0124: PLAYER_ENTERING_WORLD fallback refresh
    armQuestLogSnapshot()  -- ADR 0211: active quest-log snapshot (debounced)
end

-- ── open-run recovery across disconnect (ADR 0136) ───────────────────────────────
-- A leftover write-through ["openRun"] slot at PLAYER_LOGIN means the prior run never
-- reached its normal close (a crash, a disconnect, or a reload that raced the close edge —
-- WoW only flushes SavedVariables on a clean logout/reload, so this is the recoverable
-- subset gotcha 7 describes). Guard the "no usable id" case FIRST, before comparing
-- against the current instance: a malformed slot's nil id must never be compared against a
-- nil currentPartyRaidInstance() id (both "nil" would wrongly read as "same instance" and
-- wedge the garbage slot onto every future login instead of dropping it).
local function recoverOpenRun()
    local c = entry()
    local slot = c["openRun"]
    if type(slot) ~= "table" or slot["id"] == nil then
        if slot ~= nil then c["openRun"] = nil end   -- drop a malformed/unusable leftover
        return
    end

    local here = currentPartyRaidInstance()
    if here and here.id == slot["id"] then
        -- Still inside the SAME instance: RESTORE into memory, KEEP the slot, commit
        -- nothing. The run continues and closes once, later, through the normal edges,
        -- with its ORIGINAL enteredTs and pre-crash roster/kills.
        local kills, killCount = deserializeRunKills(slot["kills"])
        openRun = { ["id"] = slot["id"], ["name"] = slot["name"], ["type"] = slot["type"],
                    ["difficulty"] = slot["difficulty"], ["enteredTs"] = slot["enteredTs"],
                    ["members"] = deserializeRunMembers(slot["members"]),
                    ["kills"] = kills, ["killCount"] = killCount }
        if frame then
            for e in pairs(DYNAMIC_EVENTS) do pcall(frame.RegisterEvent, frame, e) end
        end
        return
    end

    -- Elsewhere (a different instance) or nowhere at all: the run is orphaned. Commit it as
    -- a closed ["dungeons"] row with the `leftTs` key OMITTED (unknown close -> NULL
    -- duration, the same shape gotcha 7 already models for a logout race), then clear the
    -- slot. members/kills are already ARRAY-shaped (the write-through's commit-shaped
    -- mirror), so they carry straight through with no re-serialization.
    local pspec, pspecPts = dominantSpec()
    local ringRow = {
        ["id"] = slot["id"], ["name"] = slot["name"], ["type"] = slot["type"],
        ["difficulty"] = slot["difficulty"], ["enteredTs"] = slot["enteredTs"],
        ["pclass"] = select(2, UnitClass("player")),
        ["pspec"] = pspec, ["pspecPts"] = pspecPts,
        ["members"] = slot["members"] or {}, ["kills"] = slot["kills"] or {},
    }
    ns.ringAppend("dungeons", ringRow, DUNGEON_BUFFER_CAP)
    c["openRun"] = nil
end

-- ── death-event capture (ADR 0114) ───────────────────────────────────────────
-- Append-only death ledger: one entry per completed death cycle (PLAYER_DEAD → close).
-- The always-on selfDmgRing (above) provides the killing-blow candidate at PLAYER_DEAD.
-- State machine:
--   openDeath  — holds the open death record between PLAYER_DEAD and its close; nil otherwise.
--   PLAYER_DEAD → snapshot location/level/killer into openDeath (held in memory, not yet committed).
--   PLAYER_ALIVE / PLAYER_UNGHOST → (ADR 0383) each reads whether the character is dead or a
--     ghost: still a ghost stamps releaseTs once, alive again stamps rezTs and appends to
--     ["deaths"]; with no open death both are no-ops (login and /reload fire PLAYER_ALIVE).
--   PLAYER_LOGOUT → flushes any open death with rezTs=nil (died then logged out before rezzing).
--   Every row the closer writes carries rezRule = 1; a row without it predates ADR 0383.
-- The ring is in-memory ONLY — nothing in this section writes the ring to SavedVariables.
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034).
local openDeath = nil    -- the open death record, or nil

-- Close the open death record: stamp rezTs (nil for a logout flush), append to ["deaths"],
-- clear openDeath. A no-op when no death is open (idempotent close — gotcha 2).
local function closeDeathWith(rezTs)
    if not openDeath then return end
    local d = openDeath
    openDeath = nil
    d["rezTs"] = rezTs          -- nil means logged out before rezzing; otherwise alive-again time
    d["rezRule"] = 1            -- ADR 0383 R1: this row's rezTs follows the alive-again rule
    ns.ringAppend("deaths", d, DEATH_BUFFER_CAP)
    -- ADR 0391 D5/R1: a real close (not the logout flush) arms the settled read that stamps durAfter
    if rezTs ~= nil and ns.durabilityAfterClose then pcall(ns.durabilityAfterClose, d) end
end

-- PLAYER_DEAD (`onPlayerDead`, defined after `isSecretValue` below, ADR 0355 D5).

-- ── zone-visit capture (ADR 0120) ────────────────────────────────────────────
-- Append-only movement-trail ledger filling the gaps between the coarse session
-- heartbeat (ADR 0097/0080): ZONE_CHANGED_NEW_AREA (zone-boundary crossing) plus the
-- three sub-transition events (ZONE_CHANGED, ZONE_CHANGED_INDOORS, ZONE_CHANGED_SUBZONE)
-- each append one entry {ts, zone, subzone, mapid, x, y} read straight from
-- currentLocation() — empty-string zone/subzone already collapse to nil there, and
-- coords + mapid already nil together inside instances / at the (0,0) far corner
-- (ADR 0097 gotcha, reused as-is; no separate guard needed here). FIFO ring capped at
-- ZONE_VISIT_CAP; ingest cadence keeps the DB ahead of pruning.
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034).
local function captureZoneVisit()
    local zone, subzone, x, y, mapid = currentLocation()
    local ringRow = {
        ["ts"]      = time(),
        ["zone"]    = zone,
        ["subzone"] = subzone,
        ["mapid"]   = mapid,
        ["x"]       = x,
        ["y"]       = y,
    }
    ns.ringAppend("zone_visits", ringRow, ZONE_VISIT_CAP)
end

-- ── PvP record: honor kills, rank standing, battlegrounds (ADR 0124) ─────────
-- Three independent capture shapes, all pcall-guarded (Classic Era honor/BG APIs are not
-- present on every client build; a missing/erroring API skips capture WITHOUT clobbering
-- any existing snapshot):
--   ["pvpKills"]    — append-only ring (PVP_KILL_CAP), one entry per
--                     CHAT_MSG_COMBAT_HONOR_GAIN, parsed straight from the combat-log
--                     message text (no API call needed to name victim/rank/honor).
--   ["pvpStanding"] — latest-wins wholesale overwrite, refreshed on PLAYER_LOGIN /
--                     HONOR_XP_UPDATE (fallback PLAYER_ENTERING_WORLD). The CORE rank
--                     read (UnitPVPRank/GetPVPRankInfo) is the pcall gate: if it fails, or
--                     the character has no rank yet (rankName nil — the "never PvP'd"
--                     signal), the write is skipped and any prior snapshot survives
--                     untouched. Every other field is read individually pcall-guarded so
--                     one absent stat API degrades gracefully instead of losing the whole
--                     row.
--   ["bgResults"]   — append-only ring (BG_RESULT_CAP), one entry per completed BG.
--                     End-state is confirmed via GetBattlefieldWinner() ~= nil (nil = BG
--                     still in progress / the /reload-mid-BG no-op); personal stats come
--                     from GetBattlefieldScore(1), the map from GetBattlefieldStatus(1)'s
--                     2nd return, objectives from GetBattlefieldStatData(1,1). The
--                     UPDATE_BATTLEFIELD_SCORE double-fire on /reload inside a still-open
--                     BG is a no-op here (winner nil); a genuine double END fire is deduped
--                     at INGEST time by the (realm,name,scan_ts,map) primary key, not here.
-- ATTRIBUTION / DISPLAY only — NEVER an engine input (ADRs 0026/0034).

-- Parse a CHAT_MSG_COMBAT_HONOR_GAIN message into (victim, victimRank, honor). Returns
-- nil victim when the message matches neither the ranked nor rankless honor-kill shape
-- (e.g. a level-up line riding the same event) — the caller appends nothing in that case.
-- The rank capture is non-greedy but anchored on the literal " (Estimated Honor Points:"
-- tail, so a multi-word rank ("Knight-Lieutenant") parses in full, not just its first word.
local function parseHonorKillMessage(msg)
    if type(msg) ~= "string" then return nil end
    local victim, rank, honor = msg:match(
        "^(.-) dies, honorable kill Rank: (.-) %(Estimated Honor Points: (%d+)%)$")
    if victim then return victim, rank, tonumber(honor) end
    victim, honor = msg:match(
        "^(.-) dies, honorable kill %(Estimated Honor Points: (%d+)%)$")
    if victim then return victim, nil, tonumber(honor) end
    return nil
end

-- CHAT_MSG_COMBAT_HONOR_GAIN(msg): append one parsed kill to the ["pvpKills"] ring.
-- A rankless kill has rank == nil; assigning nil to ["victimRank"] simply omits the field
-- (a Lua table can't hold a nil value), exactly like every other optional field in this
-- addon — the ingest reads it back as None via .get (ADR 0124: victimRank nil when absent).
local function onHonorGain(msg)
    local victim, rank, honor = parseHonorKillMessage(msg)
    if not victim then return end   -- not an honor-kill line (e.g. "You have gained a level!")

    local ringRow = { ["ts"] = time(), ["victim"] = victim, ["victimRank"] = rank,
                      ["honor"] = honor }
    ns.ringAppend("pvpKills", ringRow, PVP_KILL_CAP)
end

-- Latest-wins standing snapshot (rank, weekly honor, honor currency, kill tallies). The
-- CORE rank read gates the whole write: if UnitPVPRank/GetPVPRankInfo error (pcall guard,
-- absent-API client) or resolve to no rank name at all (never engaged in PvP), nothing is
-- written and any prior snapshot is left exactly as it was. Every subsequent stat read is
-- pcall-guarded on its own so one absent stat API doesn't lose the whole row.
do  -- ADR 0357: own scope, the main chunk is at Lua's local limit (ADR 0331)
    local RANK_POINTS_FACTION_ID = 2800   -- the Forever rank-points "major faction" (measured)

    -- Era arm (ADR 0124), unchanged.
    local function captureEraStanding()
        local okRank, rank = pcall(UnitPVPRank, "player")
        if not okRank or rank == nil then return end
        local okName, rankName = pcall(GetPVPRankInfo, rank, "player")
        if not okName or not rankName then return end   -- pcall-guard: skip, preserve prior

        local rankProgress
        local okProgress, v = pcall(GetPVPRankProgress)
        if okProgress then rankProgress = v end

        local honorCurrency
        local okCurrency, vc = pcall(GetHonorCurrency)
        if okCurrency then honorCurrency = vc end

        local honorThisWeek
        local okWeek, _, hw = pcall(GetPVPThisWeekStats)
        if okWeek then honorThisWeek = hw end

        local honorLastWeek
        local okLastWeek, _, hlw = pcall(GetPVPLastWeekStats)
        if okLastWeek then honorLastWeek = hlw end

        local killsToday
        local okToday, kt = pcall(GetPVPSessionStats)
        if okToday then killsToday = kt end

        local killsYesterday
        local okYesterday, ky = pcall(GetPVPYesterdayStats)
        if okYesterday then killsYesterday = ky end

        local kills
        local okLifetime, kl = pcall(GetPVPLifetimeStats)
        if okLifetime then kills = kl end

        entry()["pvpStanding"] = {
            ["ts"]              = time(),
            ["rank"]            = rank,
            ["rankName"]        = rankName,
            ["rankProgress"]    = rankProgress,
            ["honorThisWeek"]   = honorThisWeek,
            ["honorLastWeek"]   = honorLastWeek,
            ["honorCurrency"]   = honorCurrency,
            ["kills"]           = kills,
            ["killsToday"]      = killsToday,
            ["killsYesterday"]  = killsYesterday,
        }
    end

    local function numberOrNil(v)
        if type(v) == "number" then return v end
        return nil
    end

    -- Guarded first return of a tally accessor; nil on error or a non-number.
    local function tally(fn)
        if type(fn) ~= "function" then return nil end
        local ok, v = pcall(fn)
        if ok then return numberOrNil(v) end
        return nil
    end

    -- Forever arm (ADR 0357 D1-D4): rank points from the major-faction progression record.
    -- renownLevel is the core read; every other field is individually guarded and omitted
    -- on failure, never 0.
    local function captureForeverStanding()
        local okInfo, info = pcall(C_MajorFactions.GetMajorFactionProgressionInfo,
                                   RANK_POINTS_FACTION_ID)
        if not okInfo or type(info) ~= "table" then return end
        local renown = info["renownLevel"]
        if type(renown) ~= "number" then return end

        local earned = numberOrNil(info["renownReputationEarned"])
        local kills = tally(GetPVPLifetimeStats)

        local c = entry()
        if c["pvpStanding"] == nil then   -- D4: the first row waits for a signal (R1)
            if not (renown > 0 or (earned or 0) > 0 or (kills or 0) > 0) then return end
        end

        local rank
        if renown == 0 then
            rank = 0
        elseif type(Enum) == "table" and type(Enum.PvPRanks) == "table"
               and type(Enum.PvPRanks.Rank_1) == "number" then
            rank = Enum.PvPRanks.Rank_1 + renown - 1
        end

        local rankName
        if rank == 0 then
            if type(PVP_RANK_0_NAME) == "string" then rankName = PVP_RANK_0_NAME end
        elseif rank and GetText then
            local suffix = 1
            local okF, faction = pcall(UnitFactionGroup, "player")
            if okF and faction == "Horde" then suffix = 0 end
            local okSex, sex = pcall(UnitSex, "player")
            if not okSex then sex = nil end
            local okT, title = pcall(GetText, "PVP_RANK_" .. rank .. "_" .. suffix, sex)
            if okT and type(title) == "string" then rankName = title end
        end

        local season
        if GetCurrentArenaSeason then
            local okS, v = pcall(GetCurrentArenaSeason)
            if okS then season = numberOrNil(v) end
        end

        c["pvpStanding"] = {
            ["ts"]              = time(),
            ["rank"]            = rank,
            ["rankName"]        = rankName,
            ["rankPoints"]      = earned,
            ["rankPointsNeeded"] = numberOrNil(info["renownLevelThreshold"]),
            ["weekRankCap"]     = numberOrNil(info["currentWeekProgressiveMaxLevel"]),
            ["seasonRankCap"]   = numberOrNil(info["maxLevel"]),
            ["season"]          = season,
            ["kills"]           = kills,
            ["killsToday"]      = tally(GetPVPSessionStats),
            ["killsYesterday"]  = tally(GetPVPYesterdayStats),
        }
    end

    captureStanding = function()
        if not capture.ok("pvpStanding") then return end   -- ADR 0353: no rank system here
        local mf = C_MajorFactions
        if type(mf) == "table" and type(mf.GetMajorFactionProgressionInfo) == "function" then
            return captureForeverStanding()
        end
        return captureEraStanding()
    end

    -- ADR 0357 D5: the UPDATE_FACTION handler also refreshes the standing, in its own guard
    -- beside the reputation capture, ignored until PLAYER_LOGIN has fired (this flag).
    capture.loginFired = false
end

-- UPDATE_BATTLEFIELD_SCORE: append one completed BG row when the scoreboard shows an
-- END state (GetBattlefieldWinner() ~= nil). A mid-BG fire (winner nil — includes the
-- /reload-inside-a-live-BG case) is a no-op: nothing is appended.
local function captureBgResult()
    local okWinner, winner = pcall(GetBattlefieldWinner)
    if not okWinner or winner == nil then return end   -- still in progress / no BG: no-op

    local okStatus, _, map = pcall(GetBattlefieldStatus, 1)
    if not okStatus then map = nil end

    local okScore, _name, killingBlows, _honorableKills, deaths, honorGained, _faction,
          _race, _class, _classToken, damageDone, healingDone = pcall(GetBattlefieldScore, 1)
    if not okScore then return end   -- no readable scoreboard: skip

    local objectives
    local okObj, o = pcall(GetBattlefieldStatData, 1, 1)
    if okObj then objectives = o end

    local okFaction, playerFaction = pcall(UnitFactionGroup, "player")
    local win
    if okFaction and playerFaction == "Horde" then
        win = (winner == 0)
    else
        win = (winner == 1)   -- Alliance (default assumption when the faction read fails)
    end

    local ringRow = {
        ["ts"]          = time(),
        ["map"]         = map,
        ["win"]         = win,
        ["objectives"]  = objectives or 0,
        ["honorEarned"] = honorGained or 0,
        ["kills"]       = killingBlows or 0,
        ["deaths"]      = deaths or 0,
        ["healingDone"] = healingDone or 0,
        ["damageDone"]  = damageDone or 0,
    }
    ns.ringAppend("bgResults", ringRow, BG_RESULT_CAP)
end

-- ── resolved stat-sheet snapshot (ADR 0126) ──────────────────────────────────
-- The game's own computed stat sheet — no offline derivation (ADR 0021: prefer the
-- authoritative value). Wholesale latest-wins overwrite of ["stats"], refreshed by a
-- DEBOUNCED handler on PLAYER_LOGIN / PLAYER_EQUIPMENT_CHANGED / UNIT_STATS /
-- COMBAT_RATING_UPDATE (armStatsSnapshot below) so a burst of rapid-fire stat updates
-- during one equip swap collapses into a single settled write at STAT_DEBOUNCE_SEC.
--
-- Every read is individually pcall-guarded (mirrors the PvP standing capture) so one
-- absent/erroring stat API on a given client build degrades that one field to nil
-- rather than skipping the whole snapshot. Resistance school indices are WoW's
-- standard mapping: 2=Fire, 3=Nature, 4=Frost, 5=Shadow, 6=Arcane (0=Armor, 1=Holy) —
-- a SEPARATE mapping from the spell-school index (1=Physical … 7=Arcane) the new
-- per-school reads below use; the two must never be conflated (ADR 0300).
-- Multi-return APIs each need their OWN slot rule — "the first return" is not one, and the
-- "base/effective" shorthand that used to stand here conflated two different numbers and cost
-- `armor` -275 and `attack_power` -63 against what the client draws (GitHub #24). ADR 0126
-- chose the game's own authoritative value, so each read below resolves to the number the
-- paperdoll shows. Measured in-game on a buffed level 28 Paladin, not taken from the docs
-- (ADR 0300's lesson):
--   UnitArmor          -> base, EFFECTIVE, armor, posBuff, negBuff   (958 1233 1233 275 0)
--   UnitAttackPower    -> base, posBuff, negBuff; no effective slot  (235 63 0)
--   UnitDefenseSkill   -> skill, modifier                            (53 1)
--     (measured on the Forever beta, build 1.60.1.69913; UnitDefense is absent there, ADR 0415)
--   UnitStat           -> slot 1 ALREADY carries the buffed total    (100 100 48 0)
-- UnitStat is therefore left reading slot 1 deliberately: adding its posBuff would double
-- count (100 + 48 = 148 for a stat the game shows as 100).
--
-- ADR 0300 D1/D2/D8: crit/hit/dodge/parry/block/spell-power are read through the real
-- Classic Era 1.15.9 accessors (GetCritChance/GetRangedCritChance/GetHitModifier/
-- GetSpellHitModifier/GetDodgeChance/GetParryChance/GetBlockChance and, per school,
-- GetSpellBonusDamage/GetSpellCritChance) rather than the TBC+ combat-rating API or the
-- pre-8.0 Unit* accessors this client never had. Every failing accessor's NAME (or
-- "Name(school)" for a per-school read) is appended to ["degraded"] so an absent API is
-- visible on the first ingest rather than silently NULL forever.
--
-- ADR 0332 D3: true while a snapshot was skipped for being secret and no successful
-- retake has happened since. Declared here (ahead of captureStats, which sets it, and
-- armStatsSnapshot/the PLAYER_REGEN_ENABLED handler further below, which read/arm off
-- it) as the ONE new persistent top-level local this ADR needs — Lua 5.1 caps a
-- function (the main chunk included) at 200 active locals (ADR 0331), so `noteRead`
-- stays nested inside captureStats itself instead (it costs nothing against the main
-- chunk's budget).
local statsSecretPending = false
-- `armStatsSnapshot` is the ONE export the handlers below call; `captureStats` (and its
-- own debounce flag, right below it) is private to it (ADR 0331: a `do...end` block costs
-- no upvalues, so its locals stop counting once `end` is reached). `statsSecretPending`
-- above stays a top-level local: the PLAYER_REGEN_ENABLED handler, far below, reads it
-- directly as an upvalue.
local armStatsSnapshot
do
    local function captureStats()
        local degraded = {}
        -- ADR 0332 D1: every read below checks through the shared `isSecretValue`.
        local isSecret = isSecretValue
        -- ADR 0332 D2: the sheet is all or nothing. A secret is noted here, never acted
        -- on immediately — every value this function would USE gets read and checked
        -- BEFORE any arithmetic is attempted (apBase+apPos-apNeg, the ranged equivalent,
        -- defBase+defMod all raise on a secret operand), so the sums stay deferred to
        -- the end of this function, after the gate below.
        local secretFound = false
        -- ADR 0300 D8 + ADR 0332 D1/D2 share ONE core, off the boolean `ok` alone (never
        -- the value, which may be secret and untestable before the gate): on failure,
        -- record the accessor's NAME into ["degraded"] (D8); on success, secrecy-check
        -- every value the caller will actually use, flipping secretFound for D2's
        -- whole-sheet skip below. Never both — a secret is a DIFFERENT client condition
        -- from absent/failing (the call itself succeeded), so it is never recorded into
        -- ["degraded"]. `readStat()` (single-value reads, below) and the sixteen raw
        -- `pcall`s further down (multi-value reads whose `ok`/value locals must survive
        -- past this point for the deferred arithmetic, since `readStat()` itself returns
        -- only the value) both funnel through this one naming path and one secrecy path.
        -- Previously each of those sixteen reads made two separate bookkeeping calls
        -- (issue #44) — exactly the shape that let one obligation get remembered and the
        -- other forgotten.
        local function noteRead(ok, accessorName, ...)
            if not ok then
                table.insert(degraded, accessorName)
                return
            end
            for i = 1, select("#", ...) do
                if isSecret((select(i, ...))) then secretFound = true end
            end
        end
        -- Read one accessor and nil only the field it feeds on failure (D1/D2's per-read
        -- pcall guarantee, unchanged).
        local function readStat(accessorName, fn, ...)
            local ok, value = pcall(fn, ...)
            noteRead(ok, accessorName, value)
            if not ok then return nil end
            return value
        end

        local okStr, str = pcall(UnitStat, "player", 1)
        local okAgi, agi = pcall(UnitStat, "player", 2)
        local okSta, sta = pcall(UnitStat, "player", 3)
        local okInt, int = pcall(UnitStat, "player", 4)
        local okSpi, spi = pcall(UnitStat, "player", 5)
        noteRead(okStr, "UnitStat(1)", str); noteRead(okAgi, "UnitStat(2)", agi)
        noteRead(okSta, "UnitStat(3)", sta); noteRead(okInt, "UnitStat(4)", int)
        noteRead(okSpi, "UnitStat(5)", spi)

        -- No effective slot: the displayed value IS base + posBuff - negBuff. The sum
        -- itself is deferred past the secrecy gate below (ADR 0332 D2) — today's crash
        -- was exactly this arithmetic running on a secret operand.
        local okAp, apBase, apPos, apNeg = pcall(UnitAttackPower, "player")
        noteRead(okAp, "UnitAttackPower", apBase, apPos, apNeg)
        local okRap, rapBase, rapPos, rapNeg = pcall(UnitRangedAttackPower, "player")
        noteRead(okRap, "UnitRangedAttackPower", rapBase, rapPos, rapNeg)

        local meleeCritPct = readStat("GetCritChance", GetCritChance)
        local rangedCritPct = readStat("GetRangedCritChance", GetRangedCritChance)
        local meleeHitPct = readStat("GetHitModifier", GetHitModifier)
        local spellHitPct = readStat("GetSpellHitModifier", GetSpellHitModifier)

        -- base + modifier; the modifier is what +defense gear contributes. Sum deferred
        -- past the secrecy gate below, same reason as ap/rap above.
        local okDef, defBase, defMod = pcall(UnitDefenseSkill, "player")
        noteRead(okDef, "UnitDefenseSkill", defBase, defMod)
        local dodgePct = readStat("GetDodgeChance", GetDodgeChance)
        local parryPct = readStat("GetParryChance", GetParryChance)
        local blockPct = readStat("GetBlockChance", GetBlockChance)
        -- Slot 2 (effectiveArmor) is what the paperdoll draws; slot 1 excludes every aura, and
        -- vanilla implements item enchants AS auras, so an armor kit lives entirely in the gap.
        local okArmor, _armorBase, armor = pcall(UnitArmor, "player")
        noteRead(okArmor, "UnitArmor", armor)

        local okFire, fireRes = pcall(UnitResistance, "player", 2)
        local okNature, natureRes = pcall(UnitResistance, "player", 3)
        local okFrost, frostRes = pcall(UnitResistance, "player", 4)
        local okShadow, shadowRes = pcall(UnitResistance, "player", 5)
        local okArcane, arcaneRes = pcall(UnitResistance, "player", 6)
        noteRead(okFire, "UnitResistance(2)", fireRes); noteRead(okNature, "UnitResistance(3)", natureRes)
        noteRead(okFrost, "UnitResistance(4)", frostRes); noteRead(okShadow, "UnitResistance(5)", shadowRes)
        noteRead(okArcane, "UnitResistance(6)", arcaneRes)

        local okHp, hpMax = pcall(UnitHealthMax, "player")
        local okMana, manaMax = pcall(UnitPowerMax, "player", 0)
        noteRead(okHp, "UnitHealthMax", hpMax); noteRead(okMana, "UnitPowerMax(0)", manaMax)

        -- Per-school spell power / spell crit (ADR 0300 D2), all seven spell schools
        -- including Physical. Each accessor is read INDEPENDENTLY per school so one
        -- school's failure never touches another school's, or the sibling accessor's,
        -- value (R4).
        local schools = {}
        for school = 1, 7 do
            schools[school] = {
                ["sp"]      = readStat("GetSpellBonusDamage(" .. school .. ")", GetSpellBonusDamage, school),
                ["critPct"] = readStat("GetSpellCritChance(" .. school .. ")", GetSpellCritChance, school),
            }
        end

        -- ADR 0332 D2: any value read above being secret means the WHOLE sheet is
        -- skipped — no arithmetic on any of it, ["stats"] keeps its previous snapshot
        -- (or stays absent, since we simply never reach the write below), no error. D3:
        -- leave a pending flag so PLAYER_REGEN_ENABLED retakes the snapshot once combat
        -- ends; a capture that DOES complete clears whatever was pending, since the
        -- values it just wrote are current.
        if secretFound then
            statsSecretPending = true
            return
        end
        statsSecretPending = false

        -- Arithmetic on the read values happens only now, past the secrecy gate above.
        local ap = okAp and ((apBase or 0) + (apPos or 0) - (apNeg or 0)) or nil
        local rap = okRap and ((rapBase or 0) + (rapPos or 0) - (rapNeg or 0)) or nil
        -- ADR 0415 D1: both slots must be numbers; a call that answered without one is a
        -- failing read (named in degraded), never a zero.
        local defense = nil
        if okDef then
            if type(defBase) == "number" and type(defMod) == "number" then
                defense = defBase + defMod
            else
                degraded[#degraded + 1] = "UnitDefenseSkill"
            end
        end

        entry()["stats"] = {
            ["ts"]            = time(),
            ["str"]           = okStr and str or nil,
            ["agi"]           = okAgi and agi or nil,
            ["sta"]           = okSta and sta or nil,
            ["int"]           = okInt and int or nil,
            ["spi"]           = okSpi and spi or nil,
            ["ap"]            = okAp and ap or nil,
            ["rap"]           = okRap and rap or nil,
            ["meleeCritPct"]  = meleeCritPct,
            ["rangedCritPct"] = rangedCritPct,
            ["meleeHitPct"]   = meleeHitPct,
            ["spellHitPct"]   = spellHitPct,
            ["defense"]       = defense,
            ["dodgePct"]      = dodgePct,
            ["parryPct"]      = parryPct,
            ["blockPct"]      = blockPct,
            ["armor"]         = okArmor and armor or nil,
            ["fireRes"]       = okFire and fireRes or nil,
            ["frostRes"]      = okFrost and frostRes or nil,
            ["arcaneRes"]     = okArcane and arcaneRes or nil,
            ["shadowRes"]     = okShadow and shadowRes or nil,
            ["natureRes"]     = okNature and natureRes or nil,
            ["hpMax"]         = okHp and hpMax or nil,
            ["manaMax"]       = okMana and manaMax or nil,
            ["schools"]       = schools,
            ["degraded"]      = degraded,
        }
    end

    -- Debounce the four stat-change triggers: (re)arm ONE shared one-shot timer; the
    -- settled snapshot is captured only once it quiets (mirrors captureMoneyDebounced).
    -- Falls back to an immediate synchronous capture without C_Timer.
    --
    -- ADR 0332: the settle-time secrecy check now lives entirely INSIDE captureStats
    -- (statsSecretPending above), so this callback no longer needs its own guard against
    -- the arithmetic crash the ADR's Context measured — captureStats never reaches that
    -- arithmetic on a secret operand any more. ns.debounce runs the callback through
    -- ns.guarded (ADR 0439), so a capture that still throws fails alone.
    armStatsSnapshot = ns.debounce(STAT_DEBOUNCE_SEC, function() captureStats() end)
end

-- ── action bars, resolved UI geometry, Edit Mode metadata (ADR 0260) ─────────
-- Requirement 1 (standing invariant): this facet NEVER writes to the game — no
-- PlaceAction/PickupSpell/PickupItem/PickupMacro/SetBinding/C_EditMode.SaveLayouts, ever.
--
-- D3: the slot->bar mapping is DERIVED at runtime by walking real button FRAMES (never a
-- hardcoded slot-range convention) and reading each button's `action` attribute. Era has
-- no frame-enumeration API, so a candidate frame-NAME list is necessary — but the mapping
-- itself (which slot a given button actually holds) always comes from the live
-- GetAttribute("action") read, not from the candidate list's position. `bindPrefix` is a
-- SEPARATE, supplementary concern (D9 keybinding lookup only) — it plays no part in D3's
-- bar/slot derivation.
-- `bar` is the LOGICAL name captured data keys off (ingest/query layer contract); `frames`
-- is an ORDERED list of REAL candidate frame names in `_G` — the FIRST one that exists
-- supplies the bar's rect/shown/scale (ADR 0334 D1: a bar can be measured under more than
-- one container across clients/builds). Era's main bar has no frame literally named
-- "ActionBar1" — its container is "MainMenuBar", with "MainActionBar" as the fallback the
-- Forever beta actually answers (MainMenuBar is nil there); every MultiBar* row's single
-- candidate frame matches its logical name. Expressed as a per-row field, never a special
-- case in the walk below.
-- `armActionBarsSnapshot`/`captureActionBarsAndUiFrames`/`captureEditMode` are the
-- exports the handlers below call directly; the candidate table, the walk helpers, and
-- the debounce flag are private to this cluster (ADR 0331: a `do...end` block costs no
-- upvalues, so its locals stop counting once `end` is reached).
local armActionBarsSnapshot
local captureActionBarsAndUiFrames
local captureEditMode
do
    local ACTIONBAR_CANDIDATES = {
        { bar = "ActionBar1",           frames = { "MainMenuBar", "MainActionBar" }, buttonPrefix = "ActionButton",             n = 12, bindPrefix = "ACTIONBUTTON" },
        { bar = "MultiBarBottomLeft",   frames = { "MultiBarBottomLeft" },   buttonPrefix = "MultiBarBottomLeftButton", n = 12, bindPrefix = "MULTIACTIONBAR1BUTTON" },
        { bar = "MultiBarBottomRight",  frames = { "MultiBarBottomRight" },  buttonPrefix = "MultiBarBottomRightButton", n = 12, bindPrefix = "MULTIACTIONBAR2BUTTON" },
        { bar = "MultiBarRight",        frames = { "MultiBarRight" },        buttonPrefix = "MultiBarRightButton",      n = 12, bindPrefix = "MULTIACTIONBAR3BUTTON" },
        { bar = "MultiBarLeft",         frames = { "MultiBarLeft" },         buttonPrefix = "MultiBarLeftButton",       n = 12, bindPrefix = "MULTIACTIONBAR4BUTTON" },
        -- ADR 0334 D1: measured on both clients (Era and the Forever beta), owning slots
        -- 145-180 — previously uncaptured and unnamed (D2 lets the contents walk reach them).
        { bar = "MultiBar5",            frames = { "MultiBar5" },            buttonPrefix = "MultiBar5Button",          n = 12, bindPrefix = "MULTIACTIONBAR5BUTTON" },
        { bar = "MultiBar6",            frames = { "MultiBar6" },            buttonPrefix = "MultiBar6Button",          n = 12, bindPrefix = "MULTIACTIONBAR6BUTTON" },
        { bar = "MultiBar7",            frames = { "MultiBar7" },            buttonPrefix = "MultiBar7Button",          n = 12, bindPrefix = "MULTIACTIONBAR7BUTTON" },
    }
    -- D10: possession slots (121-132) and the pet/stance bars are out of scope. Possession
    -- slots are excluded by construction: the contents walk below reads 1..120 plus only the
    -- slots a walked button's `.action` names (ADR 0334 D2), and no possession-slot button is
    -- ever a candidate; the pet/stance bars are excluded by construction too (their frame
    -- names are not in the candidate list above).
    local ACTIONBAR_MAX_SLOT = 120

    -- Walk every candidate bar/button frame ONCE. Returns:
    --   bars       — { [barName] = {first=, n=, shown=, scale=, rect={l,b,w,h}} }, one entry per
    --                 WALKED bar (a bar frame that actually exists in _G), even one with zero
    --                 occupied slots (R5).
    --   buttonMap  — { [slot] = {rect={l,b,w,h}, bindCmd=<string|nil>} }, one entry per walked
    --                 button whose `action` attribute resolved to a real slot number (D6:
    --                 occupied or not — geometry coverage is independent of contents coverage).
    -- Not pcall-guarded here (the two settle-capture callers below wrap the whole walk).
    local function walkActionBars()
        local bars, buttonMap = {}, {}
        for _, cand in ipairs(ACTIONBAR_CANDIDATES) do
            -- Buttons are walked regardless of whether the BAR container frame itself is
            -- present — contents/geometry coverage for a button is independent of the bar's own
            -- geometry (a spec may seed only a button, or only a bar, in isolation).
            local n, first = 0, nil
            for i = 1, cand.n do
                local btn = _G[cand.buttonPrefix .. i]
                if btn then
                    n = n + 1
                    -- The plain FIELD `button.action` is the authoritative slot source live —
                    -- `GetAttribute("action")` is nil on every real action button. Fall back to
                    -- GetAttribute only when the field itself is absent (costs nothing).
                    local slot = btn.action
                    if slot == nil then slot = btn:GetAttribute("action") end
                    local l, b, w, h = btn:GetRect()
                    if slot then
                        if first == nil or slot < first then first = slot end
                        local bindCmd = cand.bindPrefix and (cand.bindPrefix .. i) or nil
                        -- ADR 0603: whether the button's box is drawn (the container, not the
                        -- icon). Its own pcall; no container or a raise leaves it nil.
                        local boxShown = nil
                        local cont = btn.container
                        if cont then
                            local okS, shown = pcall(function() return cont:IsShown() end)
                            if okS and type(shown) == "boolean" then boxShown = shown end
                        end
                        buttonMap[slot] = { rect = { l, b, w, h }, bindCmd = bindCmd, shown = boxShown }
                    end
                end
            end
            -- D1: the FIRST candidate frame that exists in `_G` supplies the bar row
            -- (e.g. MainMenuBar over MainActionBar when both are present).
            local barFrame = nil
            for _, fname in ipairs(cand.frames) do
                barFrame = _G[fname]
                if barFrame then break end
            end
            if barFrame then
                bars[cand.bar] = {
                    first = first, n = n,
                    shown = barFrame:IsShown(), scale = barFrame:GetEffectiveScale(),
                    rect = { barFrame:GetRect() },
                }
            end
        end
        return bars, buttonMap
    end

    -- One occupied slot's contents (D2/D4/D5/R7). Contents are keyed by the flat slot id ALONE
    -- (GetActionInfo/HasAction need no button frame — D2), independent of `walkActionBars`
    -- above. Every read is individually pcall-guarded so a resolver hiccup degrades one field
    -- to nil rather than dropping the row (mirrors captureStats). Never fabricates an absent
    -- rank/link/key (R7) — a missing value is left nil, never a synthesized default.
    -- ADR 0583 D1: the texture and label the client draws on a button, through one accessor
    -- resolver each (modern C_ActionBar preferred, the legacy global otherwise), pcall-guarded
    -- like spellInfoByID. A client lacking both answers nil.
    local function actionAccessor(name)
        return function(slot)
            -- One read per slot: the namespace arm where it exists, else the legacy global.
            local fn = (C_ActionBar and C_ActionBar[name]) or _G[name]
            if not fn then return nil end
            local ok, v = pcall(fn, slot)
            if ok then return v end
            return nil
        end
    end
    local actionTextureOf = actionAccessor("GetActionTexture")
    local actionTextOf = actionAccessor("GetActionText")

    local function slotContentEntry(slot, buttonMap)
        if not HasAction(slot) then return nil end
        local okInfo, atype, aid, subType = pcall(GetActionInfo, slot)
        if not okInfo or not atype then return nil end
        local out = { ["t"] = atype, ["id"] = aid }
        -- ADR 0583 D1: a slot's icon has exactly one source, the texture the client draws,
        -- kept only when it is a positive number; nothing else is read in its place.
        local tex = actionTextureOf(slot)
        if type(tex) == "number" and tex > 0 then out["icon"] = tex end
        if atype == "spell" then
            -- ADR 0334 D3: the shared spellInfoByID resolver (modern C_Spell preferred,
            -- legacy fallback) — no inline copy here. A nil field is simply never assigned
            -- (Lua's own no-fabrication behavior — R7).
            local name, rank = spellInfoByID(aid)
            out["name"] = name
            out["rank"] = rank
        elseif atype == "item" then
            -- ADR 0334 D3/D2/ADR 0021: the shared itemInfoByID resolver; full item link,
            -- never a bare id; nil (uncached or absent) is never fabricated.
            local name, link = itemInfoByID(aid)
            out["name"] = name
            out["link"] = link
        elseif atype == "macro" then
            if type(subType) == "string" and subType ~= "" then
                -- ADR 0583 D2: with a subtype the id is what the macro resolves to, never a
                -- macro index, so GetMacroInfo is not called; the name is the action text.
                out["subType"] = subType
                local text = actionTextOf(slot)
                if text ~= nil and text ~= "" then out["name"] = text end
                local resolved
                if subType == "spell" then
                    resolved = spellInfoByID(aid)
                elseif subType == "item" then
                    resolved = itemInfoByID(aid)
                end
                if resolved ~= nil and resolved ~= "" then out["resolvesTo"] = resolved end
                -- ADR 0587 D11: the macro's own body, found by the name the action text gave.
                if type(out["name"]) == "string" and GetMacroIndexByName then
                    local okI, idx = pcall(GetMacroIndexByName, out["name"])
                    if okI and type(idx) == "number" and idx > 0 then
                        local okB, _, _, body = pcall(GetMacroInfo, idx)
                        if okB and type(body) == "string" and body ~= "" then out["body"] = body end
                    end
                end
            else
                -- D4: durable name+body identity, re-read through the CURRENT (unstable)
                -- macro index every capture — never cached across a renumber.
                local okM, name, _, body = pcall(GetMacroInfo, aid)
                if okM then
                    out["name"] = name
                    out["body"] = body
                end
            end
        elseif atype == "equipmentset" then
            -- ADR 0583 D3: the client's id for the slot is the set's name.
            if type(aid) == "string" and aid ~= "" then out["name"] = aid end
        end
        -- D9: one GetBindingKey per button during the walk already done above. A missing
        -- binding resolves to nil (GetBindingKey's own contract), never an empty string.
        local m = buttonMap[slot]
        if m and m.bindCmd then
            local okKey, key = pcall(GetBindingKey, m.bindCmd)
            if okKey and key and key ~= "" then out["key"] = key end
        end
        -- ADR 0587 D10: the client's own display texts for the bound key, each read on its own.
        if out["key"] and GetBindingText then
            local okS, short = pcall(GetBindingText, out["key"], 1)
            if okS and type(short) == "string" and short ~= "" then out["keyShort"] = short end
            local okL, long = pcall(GetBindingText, out["key"])
            if okL and type(long) == "string" and long ~= "" then out["keyText"] = long end
        end
        -- ADR 0587 D9: the tooltip the client draws for the slot, mapped through the shared
        -- tooltip library (looked up at use time). Absent whenever any step does not answer.
        if C_TooltipInfo and C_TooltipInfo.GetAction then
            local lib = LibStub and LibStub("LibCaptureTooltip-1.0", true)
            if lib and type(lib.buildTooltipLines) == "function" then
                local okT, d = pcall(C_TooltipInfo.GetAction, slot)
                if okT and type(d) == "table" and type(d.lines) == "table" and #d.lines > 0 then
                    local okM, lines, secret = pcall(lib.buildTooltipLines, d.lines)
                    if okM and not secret and type(lines) == "table" and #lines > 0 then
                        out["tooltip"] = lines
                    end
                end
            end
        end
        return out
    end

    -- ADR 0587 D4: every frame Edit Mode registers, in registry order, as
    -- {system, systemIndex?, name?, shown, scale, rect?}; the target unit frame is followed by
    -- its `totFrame` child ({..., part="totFrame"}). Only the name read has its own pcall; any
    -- other raise (or a frame lacking a method) fails the whole walk, which answers nil so the
    -- caller omits the key: a partial list is never written.
    local function walkEditModeSystems()
        local mgr = _G.EditModeManagerFrame
        if type(mgr) ~= "table" or type(mgr.registeredSystemFrames) ~= "table" then return nil end
        local function geometry(f, e)
            e["shown"] = f:IsShown()
            e["scale"] = f:GetEffectiveScale()
            local l, b, w, h = f:GetRect()
            if l ~= nil then e["rect"] = { l, b, w, h } end
            return e
        end
        local ok, list = pcall(function()
            local enum = Enum
            local unitFrame = enum and enum.EditModeSystem and enum.EditModeSystem.UnitFrame
            local targetIdx = enum and enum.EditModeUnitFrameSystemIndices
                and enum.EditModeUnitFrameSystemIndices.Target
            local out = {}
            for _, f in ipairs(mgr.registeredSystemFrames) do
                local e = { ["system"] = f.system }
                if f.systemIndex ~= nil then e["systemIndex"] = f.systemIndex end
                local okN, nm = pcall(f.GetSystemName, f)
                if okN and type(nm) == "string" and nm ~= "" then e["name"] = nm end
                out[#out + 1] = geometry(f, e)
                if unitFrame ~= nil and targetIdx ~= nil and f.system == unitFrame
                        and f.systemIndex == targetIdx and f.totFrame then
                    out[#out + 1] = geometry(f.totFrame,
                        { ["system"] = f.system, ["systemIndex"] = f.systemIndex, ["part"] = "totFrame" })
                end
            end
            return out
        end)
        if ok then return list end
        return nil
    end

    -- Settle-capture: ONE coupled pass writes BOTH ["actionbars"] and ["uiframes"] off the SAME
    -- walk, stamping the SAME `ts` (amendment A1) — they describe one instant (a slot's icon and
    -- the box it sits in), so capturing them together is the honest thing. `["actionbars"]["slots"]`
    -- carries OCCUPIED slots only (R2); `["uiframes"]["buttons"]` carries a rect for EVERY walked
    -- button, occupied or not (D6/amendment A2) — geometry coverage is independent of contents.
    -- ADR 0440: `atLogout` walks geometry only. The client answers no action contents during
    -- PLAYER_LOGOUT (measured), so contents are never read there; an existing ["actionbars"]
    -- keeps its bars and slots and only takes the shared ts, and none is created when absent.
    captureActionBarsAndUiFrames = function(atLogout)
        local bars, buttonMap = walkActionBars()
        local ts = time()

        if atLogout then
            local ab = entry()["actionbars"]
            if ab then ab["ts"] = ts end
        else
            local abBars = {}
            for name, info in pairs(bars) do
                abBars[name] = { first = info.first, n = info.n }
            end
            -- ADR 0334 D2: 1..120 unconditionally, PLUS every slot a walked button's `.action`
            -- names (the MultiBar5-7 range, 145-180, on both measured clients) — no second
            -- ceiling constant. A slot above 120 with no owning walked button (the excluded
            -- transient possession range, D10) is never read.
            local slots = {}
            for slot = 1, ACTIONBAR_MAX_SLOT do
                local e = slotContentEntry(slot, buttonMap)
                if e then slots[slot] = e end
            end
            for slot in pairs(buttonMap) do
                if slot > ACTIONBAR_MAX_SLOT then
                    local e = slotContentEntry(slot, buttonMap)
                    if e then slots[slot] = e end
                end
            end
            entry()["actionbars"] = { ["ts"] = ts, ["bars"] = abBars, ["slots"] = slots }
        end

        local ufBars = {}
        for name, info in pairs(bars) do
            ufBars[name] = { ["shown"] = info.shown, ["scale"] = info.scale, ["rect"] = info.rect }
        end
        local buttons = {}
        local buttonShown = {}
        for slot, m in pairs(buttonMap) do
            buttons[slot] = m.rect
            if m.shown ~= nil then buttonShown[slot] = m.shown end
        end
        entry()["uiframes"] = {
            ["ts"] = ts,
            ["screen"] = { ["w"] = GetScreenWidth(), ["h"] = GetScreenHeight(),
                           ["scale"] = UIParent:GetEffectiveScale() },
            ["bars"] = ufBars,
            ["buttons"] = buttons,
            ["buttonShown"] = buttonShown,
            ["systems"] = walkEditModeSystems(),
        }
    end

    -- Debounce the seven contents/geometry triggers onto ONE shared one-shot timer (amendment
    -- A1): PLAYER_LOGIN/ACTIONBAR_SLOT_CHANGED/UPDATE_MACROS/UPDATE_BINDINGS (contents) and
    -- PLAYER_LOGIN/PLAYER_LOGOUT/UI_SCALE_CHANGED/DISPLAY_SIZE_CHANGED (geometry, amendment A3)
    -- all arm the SAME timer, exactly like armStatsSnapshot/armQuestLogSnapshot. Falls back to
    -- an immediate synchronous capture without C_Timer.
    armActionBarsSnapshot = ns.debounce(ACTIONBAR_DEBOUNCE_SEC, function() captureActionBarsAndUiFrames() end)

    -- D8: Edit Mode is supplementary metadata only — geometry (above) no longer depends on it.
    -- Read ONLY on PLAYER_LOGIN + EDIT_MODE_LAYOUTS_UPDATED (never polled, never debounced — its
    -- own independent clock, sibling of ["actionbars"]/["uiframes"] per D1). Every C_EditMode
    -- read is pcall-guarded behind an existence check; a missing or erroring read OMITS the
    -- ["editmode"] key entirely — never partial, never throwing (the ADR 0124 honor-API posture).
    --
    -- ADR 0334 D4: `GetLayouts()` is read FLAT — `{layouts, activeLayout}` — never the
    -- retired nested `raw.layoutInfo` wrapper no client has ever been measured to answer.
    -- A flat table with no `layouts` key omits the section; an explicit EMPTY `layouts`
    -- still writes it (zero layouts is a captured state, not an absence).
    -- ADR 0334 D5: reverse-lookup a system id's display name in `Enum.EditModeSystem`, at
    -- capture, display text only — an id the enum lacks yields no `systemName` key, never
    -- a crash or a fabricated label. `anchorInfo`/`settings` are never read, so they can
    -- never leak into the emitted section.
    local function systemNameFor(systemId)
        for name, id in pairs(Enum and Enum.EditModeSystem or {}) do
            if id == systemId then return name end
        end
        return nil
    end

    -- The client's preset layout list (ADR 0334 D6), or nil when the manager is absent or
    -- answers no table. Shared with SetupChecklist.lua (ADR 0555 D1 check 3).
    ns.editModePresets = function()
        if EditModePresetLayoutManager and EditModePresetLayoutManager.GetCopyOfPresetLayouts then
            local presets = EditModePresetLayoutManager:GetCopyOfPresetLayouts()
            if type(presets) == "table" then return presets end
        end
        return nil
    end

    local function snapshotEditMode()
        local raw = C_EditMode.GetLayouts()
        if type(raw) ~= "table" or type(raw.layouts) ~= "table" then return nil end
        local layouts = {}
        for i, l in ipairs(raw.layouts) do
            local systems = {}
            for j, s in ipairs(l.systems or {}) do
                local sysOut = { ["system"] = s.system,
                                 ["isInDefaultPosition"] = s.isInDefaultPosition }
                -- `systemIndex` is genuinely nil for single-instance systems (the cast bar,
                -- the chat frame) — pass the absence through honestly rather than fabricate 0.
                if s.systemIndex ~= nil then sysOut["systemIndex"] = s.systemIndex end
                local sysName = systemNameFor(s.system)
                if sysName ~= nil then sysOut["systemName"] = sysName end
                systems[j] = sysOut
            end
            local entry = { ["name"] = l.layoutName, ["type"] = l.layoutType, ["systems"] = systems }
            -- ADR 0417 D5: the client's own share string (the "Share" button's export), kept so
            -- a layout can be pasted back through Edit Mode's Import. pcall per layout; only a
            -- non-empty string is kept, anything else leaves the key absent.
            if C_EditMode.ConvertLayoutInfoToString then
                local okS, str = pcall(C_EditMode.ConvertLayoutInfoToString, l)
                if okS and type(str) == "string" and str ~= "" then entry["exportString"] = str end
            end
            layouts[i] = entry
        end
        local out = { ["activeLayout"] = raw.activeLayout, ["layouts"] = layouts }

        -- ADR 0334 D6: preset count + (only when the active index IS a preset) the
        -- preset's own identity. Presets are 1-based, so activeLayout=0 never indexes a
        -- real preset even when presetCount is 0 (arithmetically 0 <= 0 but there is no
        -- preset at position 0). No presetCount key at all when the manager is absent —
        -- never a guessed 0.
        local presets = ns.editModePresets()
        if presets ~= nil then
            local presetCount = #presets
            out["presetCount"] = presetCount
            if type(raw.activeLayout) == "number" and raw.activeLayout >= 1
               and raw.activeLayout <= presetCount then
                local preset = presets[raw.activeLayout]
                if preset then
                    out["activePreset"] = { ["name"] = preset.layoutName,
                                            ["type"] = preset.layoutType }
                end
            end
        end
        return out
    end

    captureEditMode = function()
        if not (C_EditMode and C_EditMode.GetLayouts) then return end
        local ok, result = pcall(snapshotEditMode)
        if not ok or type(result) ~= "table" then return end
        local out = { ["ts"] = time(), ["activeLayout"] = result.activeLayout,
                     ["layouts"] = result.layouts }
        if result.presetCount ~= nil then out["presetCount"] = result.presetCount end
        if result.activePreset ~= nil then out["activePreset"] = result.activePreset end
        entry()["editmode"] = out
    end
end

-- ── item-destroy capture (ADR 0125/0268 D2, quantity source rebuilt by ADR 0351) ──
-- The quantity of a destroy comes from the call that LOADED the cursor, never from the
-- confirmation popup or a fourth GetCursorInfo return (both structurally empty on the
-- measured client). Four pieces, all private to this block (ADR 0331: a `do...end` block
-- costs no upvalues once `end` is reached; only the one `destroyCapture` export remains):
--   * post-hooks on C_Container.PickupContainerItem / SplitContainerItem write a cursor-load
--     RECORD {itemId, bag, slot, qty} -- but only when a CURSOR_CHANGED(false, 1, 0, 0) (an item
--     loaded onto an EMPTY cursor) fired in the SAME frame (identical GetTime) just before it.
--     A split's qty is the call's amount (an integer 1..source stack); a pickup's is the
--     source slot's live stack (C_Item.GetStackCount, under pcall: it raises on a nil location).
--   * every CURSOR_CHANGED clears the record. One that EMPTIES the cursor stamps the pending
--     destroy with its frame; one that loads the cursor discards the pending destroy.
--   * DELETE_ITEM_CONFIRM promotes the record to the pending destroy only when the cursor's
--     item id and GetCursorItem():GetBagAndSlot() match it; otherwise it discards any pending.
--   * a DeleteCursorItem post-hook commits iff the pending destroy was stamped in this same
--     frame, and clears it either way. The row is {ts=time() at commit, itemId, name, qty}.
-- Each hook is installed only if its function exists at load. Cancelling never commits.
-- FIFO ring capped at DESTROY_BUFFER_CAP. Never an engine input (ADRs 0026/0034).
local destroyCapture = {}
do
    local record = nil        -- cursor-load record {itemId, bag, slot, qty}
    local pending = nil       -- promoted destroy {itemId, name, qty, stamp}
    local loadEvent = nil     -- {gt} of the last CURSOR_CHANGED that loaded an item onto an empty cursor

    local function frameNow()
        if GetTime then return GetTime() end
        return nil
    end

    -- Source bag/slot of the cursor's item, or nil.
    local function cursorSource()
        if not (C_Cursor and C_Cursor.GetCursorItem) then return nil end
        local ok, loc = pcall(C_Cursor.GetCursorItem)
        if not ok or type(loc) ~= "table" or not loc.GetBagAndSlot then return nil end
        local ok2, bag, slot = pcall(loc.GetBagAndSlot, loc)
        if not ok2 or type(bag) ~= "number" or type(slot) ~= "number" then return nil end
        return bag, slot, loc
    end

    local function stackOf(loc)
        if not (C_Item and C_Item.GetStackCount) then return nil end
        local ok, n = pcall(C_Item.GetStackCount, loc)
        if ok and type(n) == "number" and n >= 1 and n % 1 == 0 then return n end
        return nil
    end

    -- Write the record after a hooked pickup/split. `amount` is the split amount, or nil.
    local function writeRecord(isSplit, amount)
        record = nil
        local ev = loadEvent
        loadEvent = nil
        if not ev then return end
        local now = frameNow()
        if now == nil or ev.gt ~= now then return end
        local infoType, itemId = GetCursorInfo()
        if infoType ~= "item" or type(itemId) ~= "number" then return end
        local bag, slot, loc = cursorSource()
        if not bag then return end
        local stack = stackOf(loc)
        if not stack then return end
        local qty = stack
        if isSplit then
            if type(amount) ~= "number" or amount < 1 or amount % 1 ~= 0 or amount > stack then
                return
            end
            qty = amount
        end
        record = { ["itemId"] = itemId, ["bag"] = bag, ["slot"] = slot, ["qty"] = qty }
    end

    function destroyCapture.onCursorChanged(_, newType, oldType)
        record = nil
        loadEvent = nil
        local empty
        if type(newType) == "number" then
            empty = (newType == 0)
        else
            empty = (GetCursorInfo() == nil)
        end
        if empty then
            if pending then pending.stamp = frameNow() end
        else
            pending = nil
            if newType == 1 and oldType == 0 then loadEvent = { ["gt"] = frameNow() } end
        end
    end

    function destroyCapture.onConfirm()
        local infoType, itemId, itemLink = GetCursorInfo()
        local r = record
        pending = nil
        if infoType ~= "item" or not itemId or not r then return end
        local bag, slot = cursorSource()
        if itemId ~= r.itemId or bag ~= r.bag or slot ~= r.slot then return end
        local name = itemLink and itemLink:match("|h%[(.-)%]|h") or nil
        pending = { ["itemId"] = itemId, ["name"] = name, ["qty"] = r.qty }
    end

    if hooksecurefunc then
        if type(C_Container) == "table" then
            if C_Container.PickupContainerItem then
                hooksecurefunc(C_Container, "PickupContainerItem", function()
                    writeRecord(false)
                end)
            end
            if C_Container.SplitContainerItem then
                hooksecurefunc(C_Container, "SplitContainerItem", function(_, _, amount)
                    writeRecord(true, amount)
                end)
            end
        end
        if DeleteCursorItem then
            hooksecurefunc("DeleteCursorItem", function()
                local d = pending
                pending = nil
                if not d or d.stamp == nil or d.stamp ~= frameNow() then return end
                ns.ringAppend("destroyed", { ["ts"] = time(), ["itemId"] = d.itemId, ["name"] = d.name, ["qty"] = d.qty }, DESTROY_BUFFER_CAP)
                -- FIFO ring: evict the oldest entry past the cap.
            end)
        end
    end
end

-- ── crafting spell-id capture (ADR 0121, rewritten by ADR 0268 D1) ───────────
-- Append-only craft-event ledger: on UNIT_SPELLCAST_SUCCEEDED for the player, the
-- handler identifies the cast from the EVENT'S OWN PAYLOAD (`spellID`) rather than
-- reading a selected-recipe frame — the frame-read gave a stale "UNKNOWN" profession
-- and a stale selection index equal footing with a real craft, fabricating ~75% of the
-- historical ledger (ADR 0268 Context). `spellID` is stored verbatim and resolved
-- against the seeded `craft_spell` map by INGEST, never validated here — the addon
-- performs zero craft-spell filtering (ADR 0268 Option E: a non-craft spell cast while
-- a real profession frame is open still writes a row; the map is the filter, not this
-- handler). Profession is still read LIVE at cast time: GetTradeSkillLine() first,
-- falling back to GetCraftDisplaySkillLine() when that is nil/"UNKNOWN" (Enchanting has
-- no TradeSkill window of its own) — both rejected on nil/"UNKNOWN". Appends
-- {ts=time(), spellId=spellID, profession} to ["crafts"] — EXACTLY these three keys, no
-- productId/productQty/reagents (ingest resolves those from the seeded map). FIFO ring
-- capped at CRAFT_BUFFER_CAP, append-only, never coalesced. Never an engine input (ADRs
-- 0026/0034 backtest purity) — attribution/analysis only.
local function onCraftSpellcastSucceeded(unit, castGUID, spellID)
    if unit ~= "player" then return end
    if not capture.ok("crafts") then return end   -- ADR 0353: no profession read exists

    local profession
    local byRecipe = C_TradeSkillUI and C_TradeSkillUI.GetProfessionInfoByRecipeID
    if type(byRecipe) == "function" then
        -- ADR 0349 D1: the cast spell id names its own profession; the answer is final
        -- (no open-window fallback), and a non-recipe id answers a struct without a
        -- parentProfessionName.
        if not spellID then return end
        local ok, info = pcall(byRecipe, spellID)
        if not ok or type(info) ~= "table" then return end
        profession = info.parentProfessionName
        if type(profession) ~= "string" then return end
    else
        profession = GetTradeSkillLine and GetTradeSkillLine()
        if unknownProfession(profession) then
            profession = GetCraftDisplaySkillLine and GetCraftDisplaySkillLine()
        end
    end
    if unknownProfession(profession) then return end

    if not spellID then return end

    ns.ringAppend("crafts", { ["ts"] = time(), ["spellId"] = spellID, ["profession"] = profession }, CRAFT_BUFFER_CAP)
    -- FIFO ring: evict the oldest entry past the cap.
end

-- ── consumable-use step (ADR 0352 D1/D4/D5) ─────────────────────────────────
-- The second guarded step of UNIT_SPELLCAST_SUCCEEDED. Player casts only; a secret spell
-- id identifies nothing. One candidate for the spell: written now. Several: held as a
-- pending use (cast ts + the cache's candidates, whose counts are the baseline, R1) and
-- settled on the next BAG_UPDATE_DELAYED. Pending is never saved: logout drops it.
function consumableUse.onCast(unit, castGUID, spellID)
    if unit ~= "player" then return end
    if spellID == nil or isSecretValue(spellID) then return end
    local cands = consumableCache[spellID]
    if not cands or #cands == 0 then return end
    if #cands == 1 then
        consumableUse.append(time(), cands[1], spellID)
    else
        local p = consumableUse.pending
        p[#p + 1] = { ts = time(), spellId = spellID, cands = cands }
    end
end

-- ── guild/arena charter petition capture (ADR 0312) ──────────────────────────
-- Append-only ledger: one entry per PETITION_SHOW..close cycle, signed or not. The
-- operator buys signatures on the market (leaving a guild, signing, taking payment),
-- and the payment shows up as an ordinary journal_trade row with nothing to explain it
-- (the trade-proximity marker that reads this facet lives in ironledger/query_layer.py).
--
-- State machine (ADR 0312 D1):
--   pendingCharter  -- the open record between PETITION_SHOW and its commit; nil
--                       otherwise. IN-MEMORY ONLY -- no persisted scratch slot, unlike
--                       ["openRun"] (ADR 0136): a hard disconnect loses it (gotcha 4,
--                       accepted).
--   PETITION_SHOW   -- reads GetPetitionInfo() (legacy 7-value multi-return:
--                       petitionType, title, bodyText, maxSigs, originator,
--                       isOriginator, minSigs). Unreadable (petitionType nil) is a
--                       no-op. A re-show with the SAME (petitionType, title,
--                       originator) as the open pending record refreshes it in place,
--                       keeping the ORIGINAL shownTs (0108/0128's own re-show
--                       resolution: key on the transition, not the raw event) --
--                       committing on every show would inflate the very
--                       market-frequency count this facet exists to collect. A
--                       DIFFERENTLY-identified show commits whatever is pending, then
--                       opens fresh.
--   SignPetition hook -- hooksecurefunc stamps pendingCharter.signedTs = time() ONLY
--                       when something is pending and not already signed (first stamp
--                       wins, D3: a double-click is a repeat of one act). A sign with
--                       nothing pending is a silent no-op that must not fabricate a
--                       record or leak a stamp onto the NEXT charter.
--   PETITION_CLOSED / PLAYER_LOGOUT -- commit (idempotent -- a no-op when nothing is
--                       pending, mirroring closeDeathWith/commitRun/closeGroupSession).
--
-- bodyText is never captured; there is no close timestamp (nothing downstream reads
-- one, and under the re-show rule a superseded charter never had its own close event).
-- isOriginator is assigned RAW from GetPetitionInfo (never the `x or nil` idiom used
-- elsewhere in this file) so a real `false` is written as `false`, not collapsed to an
-- absent key -- it is a load-bearing read-side discriminator (gotcha 2).
--
-- C_PetitionInfo (the modern namespace) is deliberately never referenced: it is nil on
-- this client (verified in-game 2026-08-28, ADR 0312). ATTRIBUTION / DISPLAY only --
-- NEVER an engine input (ADRs 0026/0034 backtest purity).
-- `commitCharter`/`onPetitionShow`/`onPetitionClosed` are the exports the PLAYER_LOGOUT
-- flush and the handlers below call directly; `pendingCharter`/`samePetitionIdentity` are
-- private to this facet (ADR 0331: a `do...end` block costs no upvalues, so its locals
-- stop counting once `end` is reached).
local commitCharter
local onPetitionShow
local onPetitionClosed
do
    local pendingCharter = nil   -- { shownTs, signedTs, petitionType, title, originator, isOriginator, minSigs, maxSigs } or nil

    -- Same (petitionType, title, originator) triple as the currently-pending record.
    local function samePetitionIdentity(pending, petitionType, title, originator)
        return pending.petitionType == petitionType and pending.title == title
            and pending.originator == originator
    end

    -- Commit the pending charter: null the accumulator BEFORE appending, and append a
    -- FRESH table (never the accumulator itself), so a post-commit SignPetition cannot
    -- reach and mutate the already-committed row. A no-op when nothing is pending
    -- (idempotent close).
    commitCharter = function()
        if not pendingCharter then return end
        local p = pendingCharter
        pendingCharter = nil
        local ringRow = {
            ["shownTs"] = p.shownTs, ["signedTs"] = p.signedTs,
            ["petitionType"] = p.petitionType, ["title"] = p.title,
            ["originator"] = p.originator, ["isOriginator"] = p.isOriginator,
            ["minSigs"] = p.minSigs, ["maxSigs"] = p.maxSigs,
        }
        ns.ringAppend("charters", ringRow, CHARTER_BUFFER_CAP)
    end

    onPetitionShow = function()
        if not GetPetitionInfo then return end
        local petitionType, title, bodyText, maxSigs, originator, isOriginator, minSigs =
            GetPetitionInfo()
        if not petitionType then return end   -- unreadable: nothing staged (A17)

        if pendingCharter and samePetitionIdentity(pendingCharter, petitionType, title, originator) then
            -- Identity-keyed re-show: refresh in place, keep the ORIGINAL shownTs.
            pendingCharter.petitionType = petitionType
            pendingCharter.title = title
            pendingCharter.originator = originator
            pendingCharter.isOriginator = isOriginator
            pendingCharter.minSigs = minSigs
            pendingCharter.maxSigs = maxSigs
            return
        end

        commitCharter()   -- a differently-identified (or no) pending record commits first
        pendingCharter = {
            ["shownTs"] = time(),
            ["petitionType"] = petitionType,
            ["title"] = title,
            ["originator"] = originator,
            ["isOriginator"] = isOriginator,
            ["minSigs"] = minSigs,
            ["maxSigs"] = maxSigs,
        }
    end

    onPetitionClosed = function()
        commitCharter()
    end

    -- Hook SignPetition to stamp the signing instant. Guarded exactly like the
    -- BuyTrainerService hook (only installs if both the global function and
    -- hooksecurefunc exist).
    if SignPetition and hooksecurefunc then
        hooksecurefunc("SignPetition", function()
            if not pendingCharter then return end     -- no-op: never fabricates a record
            if pendingCharter.signedTs then return end -- first stamp wins (D3)
            pendingCharter.signedTs = time()
        end)
    end
end

-- ── event wiring (ADR 0331 D1/D4) ────────────────────────────────────────────

-- ── error isolation guard (ADR 0331 D1) ─────────────────────────────────────
-- ONE helper, used everywhere a capture runs: calls `fn(...)` under `xpcall` with
-- `geterrorhandler()` as the message handler, so a caught error reaches the client
-- exactly as an uncaught one does today (file, line, stack) WITHOUT unwinding the
-- caller. Where `geterrorhandler` doesn't exist -- or exists but answers no handler
-- -- the message is printed to chat instead, so it is never silently dropped. A
-- message handler that itself raises can't escape either: `xpcall` absorbs an error
-- raised inside its own message handler (Lua's own "error in error handling"), so the
-- doubly-broken case still returns normally. The event dispatcher below runs every
-- handler through this, and a handler with more than one capture step runs EACH step
-- through it too, so the unit of failure is always one capture, never the whole
-- handler (issue #42) -- no call site writes its own pcall/xpcall for this.
local function guarded(fn, ...)
    local handler = geterrorhandler and geterrorhandler()
    if handler then
        return xpcall(fn, handler, ...)
    end
    local ok, err = pcall(fn, ...)
    if not ok then print(err) end
    return ok
end

-- PLAYER_ALIVE / PLAYER_UNGHOST (ADR 0383 D1/D2/R3): with a death open, read whether the player
-- is dead or a ghost (a plain boolean on Forever; never UnitHealth, which is secret). Not dead
-- or ghost closes the death; a ghost stamps releaseTs once; an unreadable answer does nothing.
local onLifeEvent
do
    local function readBool(fn)
        if type(fn) ~= "function" then return nil end
        local ok, v = pcall(fn, "player")
        if not ok or isSecretValue(v) or type(v) ~= "boolean" then return nil end
        return v
    end
    onLifeEvent = function()
        if not openDeath then return end
        local deadOrGhost = readBool(UnitIsDeadOrGhost)
        if deadOrGhost == nil then return end
        if deadOrGhost == false then
            closeDeathWith(time())
        elseif openDeath["releaseTs"] == nil and readBool(UnitIsGhost) == true then
            openDeath["releaseTs"] = time()
        end
    end
end

-- PLAYER_DEAD: snapshot location, level, and the killer into openDeath. Where the combat log
-- is the selected source the killer is the ring tail (ADR 0114, unchanged); where the death
-- recap is (ADR 0355 D5) it is the recap's first entry, identified by its GUID only.
-- Does NOT commit to SavedVariables yet — the record is held in memory until closed.
-- `lastRecapDeath` (the newest recap entry's timestamp of the last death written, in memory
-- only) makes a death that fires PLAYER_DEAD twice with one recap a single row (D5).
local onPlayerDead
do
    local lastRecapDeath = nil

    -- A recap field read as a clean value of `kind`, else nil (D6: a secret is stored as nil).
    local function clean(v, kind)
        if v == nil or isSecretValue(v) or type(v) ~= kind then return nil end
        return v
    end

    -- {killerGuid, killerName, spellId, spellName, identity} from the recap's first entry; every
    -- field nil for an empty, absent, raising or secret recap (R6).
    local function readRecap()
        local ok, events = pcall(C_DeathRecap.GetRecapEvents)
        if not ok or isSecretValue(events) or type(events) ~= "table" then return {} end
        local first = events[1]
        if isSecretValue(first) or type(first) ~= "table" then return {} end
        local out = { identity = clean(first.timestamp, "number") }
        local event = clean(first.event, "string")
        if event == "ENVIRONMENTAL_DAMAGE" then
            -- no source: the marker the deaths reader classifies, a kind and not a recap name
            out.killerName = "Environment"
            return out
        end
        out.killerGuid = clean(first.sourceGUID, "string")
        if event and (event == "RANGE_DAMAGE" or (event:find("^SPELL_") and event:find("DAMAGE"))) then
            out.spellId = clean(first.spellId, "number")
            if out.spellId then
                -- the name is read from the id; the recap's own name field is never used
                local okName, name = pcall(C_Spell.GetSpellName, out.spellId)
                if okName then out.spellName = clean(name, "string") end
            end
        end
        return out
    end

    onPlayerDead = function()
        local killer = {}
        if openDeath then return end   -- 0114: a second PLAYER_DEAD while a death is open
        if capture.firstAlt("deaths.killer") == 2 then
            killer = readRecap()
            if killer.identity ~= nil and killer.identity == lastRecapDeath then
                return   -- the same death fired again (measured: 0.26 s apart)
            end
            lastRecapDeath = killer.identity
        else
            local ring = selfDmgRing[selfDmgIdx]   -- most recent self-damage (nil if ring is empty)
            if ring then
                killer = { killerGuid = ring["srcGUID"], killerName = ring["srcName"],
                           spellId = ring["spellId"], spellName = ring["spellName"] }
            end
        end
        local zone, subzone, x, y, mapid = currentLocation()
        -- ADR 0359 D5: the loadout stamp is taken as the row opens (contained, as on a kill row)
        local loadout
        if ns.loadoutStamp then
            local okStamp, stamp = pcall(ns.loadoutStamp)
            if okStamp then loadout = stamp end
        end
        -- ADR 0391 D5/R2: durBefore and durMax are ONE live read taken as the death opens, which
        -- also cancels the previous death's pending durAfter (R3); nil when nothing answers
        local durBefore, durMax
        if ns.durabilityOnDeathOpen then
            local okDur, before, mx = pcall(ns.durabilityOnDeathOpen)
            if okDur then durBefore, durMax = before, mx end
        end
        openDeath = {
            ["durBefore"]  = durBefore,
            ["durMax"]     = durMax,
            ["loadout"]    = loadout,
            ["ts"]         = time(),
            ["level"]      = UnitLevel("player"),
            ["zone"]       = zone,
            ["subzone"]    = subzone,
            ["x"]          = x,
            ["y"]          = y,
            ["mapid"]      = mapid,
            ["killerGuid"] = killer.killerGuid,
            ["killerName"] = killer.killerName,
            ["spellId"]    = killer.spellId,
            ["spellName"]  = killer.spellName,
        }
    end
end

-- ── the kill step on the event arm (ADR 0355 D2-D6) ─────────────────────────────────────
-- On a client with no combat log (Forever), the open-world census (0119) and the kill XP mob
-- level (0143) are read from the client's own events. A `UNIT_DIED` of a creature ANCHORS a
-- pending victim (its GUID, npcID, frame time, the zone and run state, and, when it is the
-- target, the name and level read from that unit then). The character's CREDIT comes from a
-- signal: a `PARTY_KILL` whose attacker is the player's own GUID, or a named kill XP line
-- with no player `PARTY_KILL` in its frame (R3). A signal pairs with the victims within
-- WINDOW seconds either side (inclusive, R2) and settles on its own timer WINDOW seconds
-- after it arrives, when every `UNIT_DIED` that can fall in its window has arrived:
--   * a player PARTY_KILL pairs with the victim whose GUID is its target;
--   * a line's candidates are the victims in its window that no player PARTY_KILL names;
--     exactly one is credited, more than one credits none (never the wrong death);
--   * a victim is credited at most once, by GUID.
-- The combat-log arm keeps the sole say where it exists (Option E): both legs are inert
-- unless the facet's selected alternative is the event arm. Pending state is memory only
-- (R5): logout settles nothing. Every GUID is secrecy-checked before it is compared or
-- parsed (D6). A `do...end` block so none of this counts against the main chunk's locals.
do
    local WINDOW = 1.0         -- seconds either side of a signal that a UNIT_DIED still pairs
    local RETAIN = 3.0         -- seconds a settled victim/signal is remembered (GC only)
    local victims, signals = {}, {}
    local generation = 0       -- bumped by logout so an in-flight timer settles nothing

    local function usable(v)
        return type(v) == "string" and not isSecretValue(v)
    end

    local function prune(now)
        local keptV, keptS = {}, {}
        for _, v in ipairs(victims) do
            if v.t >= now - RETAIN then keptV[#keptV + 1] = v end
        end
        for _, s in ipairs(signals) do
            if not s.done or s.t >= now - RETAIN then keptS[#keptS + 1] = s end
        end
        victims, signals = keptV, keptS
    end

    local function inWindow(v, s)
        return math.abs(v.t - s.t) <= WINDOW
    end

    -- Is `v` the target of some player PARTY_KILL that has arrived?
    local function namedByPartyKill(v)
        for _, s in ipairs(signals) do
            if s.kind == "pk" and s.target == v.guid then return true end
        end
        return false
    end

    local function frameHasPartyKill(t)
        for _, s in ipairs(signals) do
            if s.kind == "pk" and s.t == t then return true end
        end
        return false
    end

    -- The victims a line could have killed: in its window, named by no player PARTY_KILL.
    -- nil for a line that shares its frame with a player PARTY_KILL (not a signal, R3).
    local function lineCandidates(line)
        if frameHasPartyKill(line.t) then return nil end
        local out = {}
        for _, v in ipairs(victims) do
            if inWindow(v, line) and not namedByPartyKill(v) then out[#out + 1] = v end
        end
        return out
    end

    -- ADR 0119's census bucket, from the victim's own reads at its UNIT_DIED (R4).
    local function recordCensus(v)
        recordWorldKill(v.npc, v.name, v.zone, v.ts)
    end

    -- Credit `v` once. Returns true when this call credited it.
    local function credit(v)
        if v.credited then return false end
        v.credited = true
        if v.census and not v.inRun then recordCensus(v) end
        return true
    end

    local function stampLevel(row, v)
        if v.level and v.levelArm and type(row) == "table" then row["mobLevel"] = v.level end
    end

    local function settle(sig, gen)
        if gen ~= generation or sig.done then return end
        sig.done = true
        if sig.kind == "pk" then
            local victim
            for _, v in ipairs(victims) do
                if v.guid == sig.target and inWindow(v, sig) then victim = v; break end
            end
            if not victim or not credit(victim) then return end
            -- the mob level pairs one to one: this frame holds exactly one player PARTY_KILL
            -- and exactly one kill XP line
            local pks, lines, theLine = 0, 0, nil
            for _, s in ipairs(signals) do
                if s.t == sig.t then
                    if s.kind == "pk" then pks = pks + 1
                    elseif s.kind == "line" then lines = lines + 1; theLine = s end
                end
            end
            if pks == 1 and lines == 1 then stampLevel(theLine.row, victim) end
            return
        end
        local cands = lineCandidates(sig)
        if not cands or #cands ~= 1 then return end
        local victim = cands[1]
        if victim.credited then return end
        -- a victim that is the sole candidate of another line is credited once, with no level
        local shared = false
        for _, other in ipairs(signals) do
            if other.kind == "line" and other ~= sig then
                local oc = lineCandidates(other)
                if oc and #oc == 1 and oc[1] == victim then shared = true; break end
            end
        end
        credit(victim)
        if not shared then stampLevel(sig.row, victim) end
    end

    local function arm(sig)
        signals[#signals + 1] = sig
        local gen = generation
        if not ns.after(WINDOW, settle, sig, gen) then guarded(settle, sig, gen) end
    end

    -- Which legs read the event arm right now? (Each facet's selected alternative.)
    local function arms()
        return capture.firstAlt("world_kills") == 2, capture.firstAlt("xp_gains.mobLevel") == 2
    end

    ns.onUnitDied = function(unitGUID)
        local census, level = arms()
        if not (census or level) then return end
        if not usable(unitGUID) then return end
        local npc = npcIDFromGUID(unitGUID)
        if not npc then return end
        local now = GetTime()
        prune(now)
        for _, v in ipairs(victims) do
            if v.guid == unitGUID then return end   -- a repeated UNIT_DIED is one candidate
        end
        local v = {
            guid = unitGUID, npc = npc, t = now, ts = time(),
            zone = ns.currentMapId() or 0, inRun = openRun ~= nil,
            census = census, levelArm = level,
        }
        local target = UnitGUID("target")
        if usable(target) and target == unitGUID then
            local name = unitName("target")
            if type(name) == "string" and not isSecretValue(name) and name ~= "" then
                v.name = name
            end
            local lvl = UnitLevel("target")
            if type(lvl) == "number" and not isSecretValue(lvl) then v.level = lvl end
        end
        victims[#victims + 1] = v
    end

    ns.onPartyKill = function(attackerGUID, targetGUID)
        local census, level = arms()
        if not (census or level) then return end
        if not (usable(attackerGUID) and usable(targetGUID)) then return end
        local player = UnitGUID("player")
        if not usable(player) or attackerGUID ~= player then return end
        local now = GetTime()
        prune(now)
        arm({ kind = "pk", t = now, target = targetGUID })
    end

    ns.onNamedKillXp = function(row)
        local census, level = arms()
        if not (census or level) then return end
        local now = GetTime()
        prune(now)
        arm({ kind = "line", t = now, row = row })
    end

    -- PLAYER_LOGOUT / reload: pending state is memory only and settles nothing (R5).
    ns.resetEventKill = function()
        generation = generation + 1
        victims, signals = {}, {}
    end
end

-- ADR 0347 D2: announce an out-of-date interface at PLAYER_LOGIN. The client answers
-- GetAddOnInterfaceVersion with the toc entry it matched against its own interface
-- number, so any answer other than GetBuildInfo's fourth return means no entry matched
-- (the addon only loaded under the "load out of date addons" toggle). The toc stays the
-- single home of the list. Existence-guarded per ADR 0321 D1; prints nothing when either
-- number is unavailable. Writes nothing to Ironledger_CaptureDB.
local function warnInterfaceMismatch()
    if not (GetBuildInfo and C_AddOns and C_AddOns.GetAddOnInterfaceVersion) then return end
    -- Parenthesised: select(4, ...) answers EVERY return from the 4th on, and the client's
    -- trailing localizedVersion string would otherwise reach tonumber as its base argument.
    local client = tonumber((select(4, GetBuildInfo())))
    local listed = tonumber((C_AddOns.GetAddOnInterfaceVersion("Ironledger_Capture")))
    if client and listed and client ~= listed then
        print("|cffff0000Ironledger_Capture: this client's interface (" .. client
            .. ") is not in the addon's supported list. Capture is running, but a later "
            .. "patch may stop the addon from loading.|r")
    end
end

-- The query itself, plus the once-per-open flag it trips: the one tail shared by
-- both the show-time and ready-time attempts below, so "one request per open" is
-- asserted in a single place rather than at two call sites by hand.
local function sendOwnedAuctionsQueryModern()
    aucOwnedQueriedThisOpen = true
    C_AuctionHouse.QueryOwnedAuctions({})
end

-- ADR 0322 D2 -- the modern arm's own proactive owner-list query: GetOwnedAuctions()
-- must be ASKED for before it answers anything, same as GetOwnerAuctionItems() on
-- the legacy arm above, but gated on IsThrottledMessageSystemReady() (R4) rather
-- than a blind delayed retry. Ready now sends immediately, from AUCTION_HOUSE_SHOW.
local function requestOwnedAuctionsModernOnShow()
    if aucOwnedQueriedThisOpen then return end
    if not (C_AuctionHouse and C_AuctionHouse.QueryOwnedAuctions
            and C_AuctionHouse.IsThrottledMessageSystemReady) then return end
    if not C_AuctionHouse.IsThrottledMessageSystemReady() then return end
    sendOwnedAuctionsQueryModern()
end

-- Not ready at open: deferred to the FIRST AUCTION_HOUSE_THROTTLED_SYSTEM_READY
-- while still open -- that event IS the readiness signal (never re-checked against
-- the gate a second time; it is what just became true), capped at one request per
-- open by the same aucOwnedQueriedThisOpen flag the show-time attempt above uses.
local function requestOwnedAuctionsModernOnReady()
    -- ADR 0322 R7: a coalesced post-query pending from while the throttle was not
    -- ready takes priority over (and satisfies) the once-per-open initial request --
    -- this IS a QueryOwnedAuctions, so there is nothing further to send below.
    if ahOpen and aucOwnedPostQueryPending
            and (C_AuctionHouse and C_AuctionHouse.QueryOwnedAuctions) then
        aucOwnedPostQueryPending = false
        sendOwnedAuctionsQueryModern()
        return
    end
    if aucOwnedQueriedThisOpen or not ahOpen then return end
    if not (C_AuctionHouse and C_AuctionHouse.QueryOwnedAuctions) then return end
    sendOwnedAuctionsQueryModern()
end

-- ADR 0322 R7 -- a listing posted while the auction house is open is never picked up
-- by GetOwnedAuctions() until it's asked for again (measured: the Era client sends
-- this query itself after a post; this one does not). Gated the same way as the
-- show-time request (R4's throttle rule), but via the independent pending flag above
-- so it can fire even after the once-per-open request has already gone out. No-ops
-- outright while the auction house is closed (never even sets the pending flag), so a
-- stray event after close plus a later READY never sends anything.
local function requestOwnedAuctionsModernOnPost()
    if not ahOpen then return end
    if not (C_AuctionHouse and C_AuctionHouse.QueryOwnedAuctions
            and C_AuctionHouse.IsThrottledMessageSystemReady) then return end
    if C_AuctionHouse.IsThrottledMessageSystemReady() then
        sendOwnedAuctionsQueryModern()
    else
        aucOwnedPostQueryPending = true
    end
end

-- One frame, dispatch by event so each section recomputes only when its data
-- changed. PLAYER_LOGIN seeds every currently-readable section.
local handlers = {
    PLAYER_LOGIN = function()
        -- Self-heal a stale "UNKNOWN" recipes entry written by an earlier build
        -- before the not-ready guard existed (harmless one-time cleanup).
        local _, healRealm = realmIdentity()
        local c = Ironledger_CaptureDB and Ironledger_CaptureDB["chars"]
            and Ironledger_CaptureDB["chars"][(healRealm or "") .. "." .. unitName("player")]
        if c and c["recipes"] then c["recipes"]["UNKNOWN"] = nil end

        -- v50 self-heal (ADR 0268): prune poisoned ["crafts"] entries — an old-shape
        -- entry (no spellId, from before the D1 rewrite) would abort ingest's new
        -- raise-on-unresolvable-spell-id path, and an "UNKNOWN"/nil-profession entry was
        -- fabricated by the pre-fix phantom-craft defect. Keep ONLY entries that carry
        -- BOTH a spellId AND a real (non-nil, non-"UNKNOWN") profession. Compacts in
        -- place, preserving order (no nil holes); idempotent across repeated logins —
        -- an already-clean array survives unchanged.
        --
        -- ACCOUNT-WIDE, not per-character (ADR 0268 amendment): Ironledger_CaptureDB is
        -- account-wide and ingest reads EVERY character's ["crafts"] array, so a prune
        -- scoped to only the logging-in character leaves poisoned entries on every other
        -- character in the file, and a single one aborts the whole craft ingest. Walk
        -- every character; skip one with no ["crafts"] section without erroring.
        if Ironledger_CaptureDB and Ironledger_CaptureDB["chars"] then
            for _, other in pairs(Ironledger_CaptureDB["chars"]) do
                if other["crafts"] then
                    local kept = {}
                    for _, craft in ipairs(other["crafts"]) do
                        if craft["spellId"] and not unknownProfession(craft["profession"]) then
                            kept[#kept + 1] = craft
                        end
                    end
                    other["crafts"] = kept
                end
            end
        end

        -- ADR 0331 D1: the login sweep is the addon's own motivating production bug
        -- (issue #42) -- every step below runs through the guard so one throwing
        -- capture (a missing accessor on an unmeasured client) costs only itself,
        -- never the rest of the sweep. Each step is independent of every other's
        -- locals/return values, so this changes nothing on the success path.
        guarded(warnInterfaceMismatch)  -- ADR 0347 D2: red chat line when the client's interface is not in the toc list
        guarded(recoverOpenRun)    -- ADR 0136: recover (or drop) a leftover open-run slot first

        guarded(captureSkills)
        guarded(seedSkillRanks)    -- ADR 0116: forward-only baseline for the SKILL_LINES_CHANGED safety net
        guarded(captureBags)
        guarded(captureBank)       -- no-op unless the bank frame is somehow already open
        guarded(captureRecipes)    -- no-op unless a profession window is open
        guarded(captureGear)       -- always readable (ADR 0049)
        guarded(scheduleGearRecapture)  -- re-capture once item records cache (links → full)
        guarded(appendMoney, true)   -- login anchor (ADR 0046)
        -- Session telemetry (ADR 0080): the client auto-fires TIME_PLAYED_MSG once at a
        -- FRESH login, anchoring /played for free (and printing the usual "time played"
        -- line). A /reload does NOT, so request it ourselves — but only if still
        -- un-anchored a few seconds later, to avoid a duplicate chat line on normal login.
        if not ns.after(5, function() if not cachedPlayed and RequestTimePlayed then RequestTimePlayed() end end)
            and RequestTimePlayed then
            RequestTimePlayed()
        end
        guarded(onPlayerXpUpdate, "player")  -- ADR 0444 D4: the session's first XP-bar reading
        guarded(captureQuestsCompleted)  -- ADR 0096: lifetime completed-quest set (synchronous; see above)
        guarded(captureReputation)       -- ADR 0100: faction standings (always readable)
        guarded(captureTalents)          -- ADR 0108: talent allocation (always readable; empty-guarded)
        guarded(buildConsumableCache)    -- ADR 0122: seed spellId→itemId cache from current bag contents
        -- Guild membership + roster (ADR 0123): the guild block / roster are not
        -- guaranteed populated synchronously at login (the server must send the
        -- guild block), so trigger the async download here and snapshot in the
        -- GUILD_ROSTER_UPDATE callback once it lands.
        if GuildRoster then GuildRoster() end
        -- Native chat logging (ADR 0193): /chatlog resets every session, so re-enable it on
        -- every login. Writes nothing to Ironledger_CaptureDB — its only output is the client's
        -- own Logs/WoWChatLog.txt, kept live for the out-of-client whisper notifier.
        if LoggingChat then LoggingChat(true) end
        capture.loginFired = true        -- ADR 0357 D5: UPDATE_FACTION refreshes the standing from here on
        guarded(captureStanding)         -- ADR 0124: PvP rank/honor standing snapshot
        guarded(armStatsSnapshot)        -- ADR 0126: resolved stat-sheet snapshot (debounced)
        guarded(armQuestLogSnapshot)     -- ADR 0211: active quest-log snapshot (debounced)
        guarded(armActionBarsSnapshot)   -- ADR 0260: action-bar contents + resolved geometry (debounced)
        guarded(captureEditMode)         -- ADR 0260/D8: Edit Mode metadata (synchronous, own clock)
    end,
    -- Logout/zone-out anchor: SavedVariables flush on logout, so this lands (ADR 0046/0080).
    -- closeDeathWith(nil) flushes any open death with rezTs=nil (ADR 0114); commitRun closes
    -- any dungeon run open at logout (ADR 0108 gotcha 7); closeGroupSession closes any open
    -- world group episode with endTs = logout time (ADR 0128, the same teardown anchor).
    -- ADR 0200: this REPLACES the old teardown appendMoney(true) live read rather than
    -- running alongside it — GetMoney() at teardown is unreliable, so there is no live
    -- read left in the logout path. Flush the PLAYER_MONEY cache only when moneyPending is
    -- still set (a burst the 5s timer hasn't drained yet); when nothing is pending, the last
    -- debounce/heartbeat sample already landed, so logout appends no money row at all.
    -- ADR 0331 D1: same isolation as the login sweep -- each teardown step runs through
    -- the guard, so one throwing facet doesn't cost the rest of the flush.
    PLAYER_LOGOUT = function()
        ns.mailPendingDropAll()      -- ADR 0404 D2: an unconfirmed collection is never written at logout
        consumableUse.pending = {}   -- ADR 0352 D4: a pending use is never written at logout
        ns.resetEventKill()          -- ADR 0355 R5: a pending kill signal settles nothing
        guarded(closeDeathWith, nil)
        guarded(commitRun)
        guarded(closeGroupSession)
        guarded(commitCharter)
        if moneyArm.pending() then guarded(appendMoney, true, pendingMoney) end
        guarded(appendSession)
        -- ADR 0268 D3: SYNCHRONOUS at logout — armActionBarsSnapshot()'s C_Timer.After(1s)
        -- never fires before the client writes SavedVariables and exits, so the logout
        -- geometry trigger silently never ran. Every other trigger keeps the debounced arm.
        guarded(captureActionBarsAndUiFrames, true)  -- ADR 0440: geometry only; contents stay as last settled
        -- ADR 0281 D2, same ADR 0268 D3 precedent: settle any still-pending unnamed-kill-XP
        -- append rather than lose it to a C_Timer.After that will never fire; ADR 0444 D3 then
        -- reconciles the XP bar window.
        guarded(settleXpAtLogout)
    end,
    TIME_PLAYED_MSG = onTimePlayed,                       -- /played anchor (ADR 0080)
    PLAYER_MONEY = function() guarded(captureMoneyDebounced); guarded(ns.mailCashOnPlayerMoney) end,
    -- ADR 0126: equipment changes also arm the debounced stat-sheet snapshot. ADR 0331
    -- D1: two independent capture steps, each guarded.
    PLAYER_EQUIPMENT_CHANGED = function() guarded(captureGear); guarded(armStatsSnapshot) end,  -- ADR 0049/0126
    GET_ITEM_INFO_RECEIVED = captureGearOnItemInfo,  -- fill login-uncached links (ADR 0054)
    -- SKILL_LINES_CHANGED: refresh the latest-wins ["skills"] snapshot (unchanged), then
    -- run the ADR 0116 safety-net diff to catch rank increases CHAT_MSG_SKILL missed.
    -- ADR 0331 D1: each step guarded independently -- a failing snapshot must not also
    -- swallow the diff step (or vice versa).
    SKILL_LINES_CHANGED = function() guarded(captureSkills); guarded(diffSkillRanks) end,
    -- captureBank no-ops unless the bank frame is open, so pairing it with the bag
    -- refresh harmlessly catches bank-bag contents settling after a bank visit.
    -- ADR 0331 D1: three independent capture steps, each guarded.
    BAG_UPDATE_DELAYED = function()
        guarded(captureBags)
        guarded(captureBank)
        guarded(ns.mailPendingCommit)   -- ADR 0404 D1: the bag rise confirms a mail item take
        guarded(consumableUse.settle)   -- ADR 0352 D4: settle + clear pending BEFORE the rebuild
        guarded(buildConsumableCache)
    end,
    BANKFRAME_OPENED = function()
        bankOpen = true
        guarded(captureBank)
        -- The main bank's slot contents stream in a frame or two AFTER the frame
        -- opens, so an open-time read can catch only the already-cached slots
        -- (missing most items). Re-capture shortly after so the full bank lands.
        ns.after(0.3, captureBank)
    end,
    BANKFRAME_CLOSED = function() bankOpen = false end,
    PLAYERBANKSLOTS_CHANGED = captureBank,
    PLAYERBANKBAGSLOTS_CHANGED = captureBank,
    -- ADR 0333 D8: the bank's main grid reports its true size only after this event
    -- fires (measured: 0 slots at BANKFRAME_OPENED, the real size a beat later, in the
    -- same second as BANK_TABS_CHANGED) — captureBank's own bankOpen gate applies, so
    -- this is a no-op while the bank is closed, same as every other bank trigger.
    -- Registration below is pcall-guarded, so this is safe to register unconditionally
    -- even though Era's own client never sends the event.
    BANK_TABS_CHANGED = captureBank,
    TRADE_SKILL_SHOW = captureRecipes,
    TRADE_SKILL_LIST_UPDATE = captureRecipes,
    -- ADR 0331 D3 amendment: measured on Forever that TRADE_SKILL_SHOW names the newly
    -- opened profession while GetAllRecipeIDs still answers the PREVIOUS profession's
    -- list; the correct list arrives on this event instead. The static registration
    -- loop below already pcall-guards an event a client doesn't know, so a client
    -- without this event (Era) is unaffected.
    TRADE_SKILL_DATA_SOURCE_CHANGED = captureRecipes,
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
        -- ADR 0322 D2 -- the modern arm's own proactive owner-list request, capped
        -- at one per open; a client with no C_AuctionHouse (Era) no-ops here, same
        -- as every other modern-only guard in this cluster.
        aucOwnedQueriedThisOpen = false
        aucOwnedPostQueryPending = false
        requestOwnedAuctionsModernOnShow()
        if GetOwnerAuctionItems then
            local function requestOwn()
                if not (ahOpen and GetOwnerAuctionItems) then return end
                if CanSendAuctionQuery and not CanSendAuctionQuery() then return end
                GetOwnerAuctionItems()  -- fires AUCTION_OWNED_LIST_UPDATE -> captureAuctions
            end
            if not ns.after(0.5, requestOwn) then requestOwn() end
        end
        -- Bids (ADR 0175): proactively request the bidder list too, same delayed +
        -- CanSendAuctionQuery-guarded one-shot pattern, so capture never depends on the
        -- player visiting the "Bids" tab.
        if GetBidderAuctionItems then
            local function requestBids()
                if not (ahOpen and GetBidderAuctionItems) then return end
                if CanSendAuctionQuery and not CanSendAuctionQuery() then return end
                GetBidderAuctionItems()  -- fires AUCTION_BIDDER_LIST_UPDATE -> captureBids
            end
            if not ns.after(0.5, requestBids) then requestBids() end
        end
    end,
    AUCTION_HOUSE_CLOSED = function() ahOpen = false end,
    AUCTION_OWNED_LIST_UPDATE = captureAuctions,
    -- ADR 0322 D2 -- the modern arm's own answer event, read through the SAME
    -- captureAuctions (snapshotOwnerAuctions branches on C_AuctionHouse's own
    -- existence) -- there is exactly one writer of ["auctions"] either way.
    OWNED_AUCTIONS_UPDATED = captureAuctions,
    -- ADR 0322 D2 -- the deferred half of the proactive query above; a no-op
    -- (requestOwnedAuctionsModernOnReady's own guards) on every client that never
    -- fires this event at all (Era) or has nothing outstanding to send.
    AUCTION_HOUSE_THROTTLED_SYSTEM_READY = requestOwnedAuctionsModernOnReady,
    -- ADR 0322 R7 -- a post while the auction house is open asks for the owner list
    -- again (see requestOwnedAuctionsModernOnPost); a no-op on every client that
    -- never fires this event (Era) or has the auction house closed.
    AUCTION_HOUSE_AUCTION_CREATED = requestOwnedAuctionsModernOnPost,
    AUCTION_BIDDER_LIST_UPDATE = captureBids,
    -- Inbox mail (ADR 0065): gate on a mailbox being open; CheckInbox() requests the
    -- list (fires MAIL_INBOX_UPDATE), then capture on that update + a short delay so the
    -- attachments stream in (bank-style). MAIL_CLOSED stops capturing.
    -- ADR 0331 D1: two independent capture attempts (immediate + delayed re-read), each guarded.
    MAIL_SHOW = function()
        mailOpen = true
        if CheckInbox then CheckInbox() end
        guarded(captureMail)
        ns.after(0.3, captureMail)
    end,
    -- ADR 0404: the inbox is never the confirmation. A collection commits on the bag-count
    -- rise (BAG_UPDATE_DELAYED) or the balance rise (PLAYER_MONEY); MAIL_CLOSED and
    -- MAIL_INBOX_UPDATE drop and commit nothing; MAIL_FAILED(itemID) drops that item's pending
    -- entries (no argument, the send-failure path, drops nothing).
    MAIL_CLOSED = function() mailOpen = false end,
    MAIL_INBOX_UPDATE = function() guarded(captureMail) end,
    MAIL_FAILED = function(itemId) ns.mailPendingDropItem(itemId) end,
    -- XP-gain ledger (ADR 0117): each XP grant (kill or exploration) appends to
    -- ["xp_gains"]; PLAYER_XP_UPDATE maintains the in-memory running total only.
    CHAT_MSG_COMBAT_XP_GAIN = captureXpGain,
    -- ADR 0355 D1/D2: the client's own kill events, registered on every client; each is inert
    -- unless a facet's selected alternative is the event arm (Option E: the combat log first).
    PARTY_KILL = ns.onPartyKill,
    UNIT_DIED  = ns.onUnitDied,
    -- ADR 0117's exploration leg lives on CHAT_MSG_SYSTEM, not on the kill event above.
    CHAT_MSG_SYSTEM = captureExplorationXp,
    PLAYER_XP_UPDATE = onPlayerXpUpdate,   -- ADR 0444: also the login reading, from PLAYER_LOGIN
    -- ADR 0281 D2: re-registered — ADR 0160 retired QUEST_TURNED_IN's own LEDGER (the
    -- dated turn-in row is canonical in Journalator journal_quest), not the event itself.
    -- Here it drives the unnamed-kill-XP suppression window, nothing else.
    QUEST_TURNED_IN = onQuestTurnedInForXp,
    -- Loot ledger (ADR 0070/0160): create-only ("You create: …"). captureLoot takes the
    -- message text, so the dispatch must forward the event's payload (below).
    -- Fan-out: captureLootCoord (ADR 0118) co-subscribes the same event; captureLoot
    -- remains byte-for-byte create-only (ADR 0160) — neither handler touches the other.
    -- ADR 0331 D1: two independent capture steps sharing one payload, each guarded.
    CHAT_MSG_LOOT = function(msg) guarded(captureLoot, msg); guarded(captureLootCoord, msg) end,
    -- Skill-up event stream (ADR 0116): the PRIMARY capture path — parse the enUS
    -- "Your skill in X has increased to N." line. Forward the message payload like
    -- CHAT_MSG_LOOT above.
    CHAT_MSG_SKILL = function(msg) captureSkillMsg(msg) end,
    -- Quest completion (ADR 0096/0160): the completed SET only — captured on login (above).
    -- QUEST_TURNED_IN live turn-ins retired (ADR 0160; canonical in Journalator journal_quest).
    -- Active quest log (ADR 0211): all four log-change events feed the ONE shared debounced
    -- snapshot (armQuestLogSnapshot); PLAYER_LOGIN/PLAYER_ENTERING_WORLD arm it inline above.
    -- UNIT_QUEST_LOG_CHANGED fires for whichever unit's log changed — only "player" is ours.
    QUEST_ACCEPTED = armQuestLogSnapshot,
    QUEST_REMOVED = armQuestLogSnapshot,
    QUEST_LOG_UPDATE = armQuestLogSnapshot,
    UNIT_QUEST_LOG_CHANGED = function(unit) if unit == "player" then armQuestLogSnapshot() end end,
    -- Reputation (ADR 0100): standings refresh on UPDATE_FACTION (and the login seed).
    UPDATE_FACTION = function()   -- ADR 0357 D5: reputation + standing, each in its own guard
        guarded(captureReputation)
        if capture.loginFired then guarded(captureStanding) end
    end,
    -- Trade completion (ADR 0158: retired capture): seeds the character identity section
    -- so the addon still produces a well-formed character row when a trade completes;
    -- no ["trades"] write. TRADE_SHOW/TRADE_ACCEPT_UPDATE/TRADE_CLOSED handlers removed.
    UI_INFO_MESSAGE = onTradeComplete,
    -- Level-up ding (ADR 0112): synchronous PLAYER_LEVEL_UP capture — appends one entry to
    -- ["levelups"] with the Classic Era arg order (talentPts at arg4, stat deltas at args5–9).
    PLAYER_LEVEL_UP = onLevelUp,
    -- Spell-learn (ADR 0113/0358): LEARNED_SPELL_IN_SKILL_LINE fires on every learn; TRAINER_SHOW/
    -- TRAINER_CLOSED bracket the trainer window so a learn inside it is stamped
    -- source="trainer". The trainer-spend write itself is retired (ADR 0158).
    LEARNED_SPELL_IN_SKILL_LINE = onSpellLearned,
    TRAINER_SHOW = onTrainerShow,
    TRAINER_CLOSED = onTrainerClosed,
    -- Death-event capture (ADR 0114): PLAYER_DEAD opens; PLAYER_ALIVE / PLAYER_UNGHOST close
    -- at the first one with the character alive again (ADR 0383); PLAYER_LOGOUT flushes via closeDeathWith(nil) above.
    -- The always-on COMBAT_LOG_EVENT_UNFILTERED maintains the self-damage ring (see below).
    PLAYER_DEAD    = onPlayerDead,
    PLAYER_ALIVE   = onLifeEvent,
    PLAYER_UNGHOST = onLifeEvent,
    -- Dungeon runs (ADR 0108): the entering-world edge opens/closes runs; while a run is open
    -- GROUP_ROSTER_UPDATE refreshes the member set. Talents (login seed above) also refresh
    -- on each point spent / talent update.
    -- COMBAT_LOG_EVENT_UNFILTERED is now STATIC (always-on, ADR 0114) — no longer in DYNAMIC_EVENTS.
    -- Registered only where its payload accessor exists (ADR 0331 D4; ADR 0353: the requirements table).
    PLAYER_ENTERING_WORLD = onEnteringWorld,
    COMBAT_LOG_EVENT_UNFILTERED = onCombatLogEvent,   -- STATIC: always-on (ADR 0114); fans out to ring + kill census
    -- GROUP_ROSTER_UPDATE is now STATIC (ADR 0128, previously the sole DYNAMIC_EVENTS member):
    -- refresh the dungeon-run roster when a run is open (0108 preserved), THEN always drive the
    -- world group-formation episode state machine (0128) — the two are independent consumers
    -- of the same event, never mutually exclusive.
    -- ADR 0331 D1: two independent capture steps, each guarded.
    GROUP_ROSTER_UPDATE = function()
        if openRun then guarded(refreshRunRoster) end
        guarded(refreshWorldGroupRoster)
    end,
    CHARACTER_POINTS_CHANGED = captureTalents,
    PLAYER_TALENT_UPDATE = captureTalents,   -- modern-core event; pcall-guarded registration if absent
    -- ADR 0356 D5: any trait config update (the class config's or the Legacy config's; the
    -- argument is never read) re-snapshots the build; a change of active group lands through
    -- whichever of these fires. Legacy.lua's own TRAIT_CONFIG_UPDATED listener runs after.
    TRAIT_CONFIG_UPDATED = function() captureTalents() end,
    TRAIT_CONFIG_LIST_UPDATED = function() captureTalents() end,
    ACTIVE_COMBAT_CONFIG_CHANGED = function() captureTalents() end,
    -- Item-destroy capture (ADR 0125): DELETE_ITEM_CONFIRM fires when the player
    -- confirms the destroy popup. The handler reads the cursor FIRST (gotcha 2).
    DELETE_ITEM_CONFIRM = destroyCapture.onConfirm,
    -- ADR 0351: every cursor change scopes the cursor-load record / pending destroy.
    CURSOR_CHANGED = destroyCapture.onCursorChanged,
    -- Craft reagent-consumption capture (ADR 0121): UNIT_SPELLCAST_SUCCEEDED fires for
    -- the player when any spell (including a tradeskill craft) finishes; the handler
    -- reads the open TradeSkill/Craft frame's SELECTED recipe at that instant.
    -- ADR 0352 D1: two independent guarded steps (the craft step and the consumable step).
    UNIT_SPELLCAST_SUCCEEDED = function(...)
        guarded(onCraftSpellcastSucceeded, ...)
        guarded(consumableUse.onCast, ...)
    end,
    -- Known flight points (ADR 0127): merge-accumulate the visible taxi nodes by name on
    -- every map open. Taxi SPEND is NOT captured here (canonical in Journalator journal_taxi,
    -- ADR 0158).
    TAXIMAP_OPENED = captureFlightpoints,
    -- Guild membership + roster (ADR 0123): PLAYER_GUILD_UPDATE fires on join/leave/
    -- rank-change — trigger the async roster (re)download; GUILD_ROSTER_UPDATE fires
    -- once that download completes, which is where the snapshot is actually written.
    PLAYER_GUILD_UPDATE = function() if GuildRoster then GuildRoster() end end,
    GUILD_ROSTER_UPDATE = captureGuild,
    -- Zone/subzone transition log (ADR 0120): the zone-boundary crossing event plus the
    -- three sub-transition events, all funneling into the same append.
    ZONE_CHANGED_NEW_AREA = captureZoneVisit,
    ZONE_CHANGED = captureZoneVisit,
    ZONE_CHANGED_INDOORS = captureZoneVisit,
    ZONE_CHANGED_SUBZONE = captureZoneVisit,
    -- PvP record (ADR 0124): honor-kill ledger, standing snapshot, battleground results.
    -- CHAT_MSG_COMBAT_HONOR_GAIN carries the honor-kill combat-log line as its payload, so
    -- forward it like CHAT_MSG_LOOT/CHAT_MSG_SKILL above.
    CHAT_MSG_COMBAT_HONOR_GAIN = function(msg) onHonorGain(msg) end,
    HONOR_XP_UPDATE = captureStanding,
    UPDATE_BATTLEFIELD_SCORE = captureBgResult,
    -- Resolved stat-sheet snapshot (ADR 0126): UNIT_STATS/COMBAT_RATING_UPDATE fire
    -- per-stat during an equip swap; both arm the same debounced timer as
    -- PLAYER_LOGIN/PLAYER_EQUIPMENT_CHANGED above so the burst settles to one write.
    UNIT_STATS = armStatsSnapshot,
    COMBAT_RATING_UPDATE = armStatsSnapshot,
    -- ADR 0332 D3: a stat-sheet snapshot skipped for being secret is retaken once
    -- combat ends. Registered on every client — PLAYER_REGEN_ENABLED itself is
    -- universal, not accessor-gated, so it registers on Classic Era too, where it is
    -- simply always inert (statsSecretPending never gets set there, D1). Arms the
    -- ORDINARY debounced snapshot; if that attempt is itself still secret,
    -- statsSecretPending stays set (captureStats sets it again) and the next
    -- PLAYER_REGEN_ENABLED retries. With nothing pending this is a no-op.
    PLAYER_REGEN_ENABLED = function()
        if statsSecretPending then armStatsSnapshot() end
    end,
    -- Action-bar contents + resolved UI geometry (ADR 0260): all seven triggers arm the SAME
    -- shared debounced settle-capture (armActionBarsSnapshot); PLAYER_LOGIN/PLAYER_LOGOUT are
    -- wired inline above (alongside their other teardown/seed work). D8's Edit Mode metadata
    -- has its own independent, non-debounced trigger below.
    ACTIONBAR_SLOT_CHANGED = armActionBarsSnapshot,
    UPDATE_MACROS = armActionBarsSnapshot,
    UPDATE_BINDINGS = armActionBarsSnapshot,
    UI_SCALE_CHANGED = armActionBarsSnapshot,
    DISPLAY_SIZE_CHANGED = armActionBarsSnapshot,
    EDIT_MODE_LAYOUTS_UPDATED = captureEditMode,
    -- Guild/arena charter petitions (ADR 0312): STATIC, registered at load, never in
    -- DYNAMIC_EVENTS -- the charter market runs in the open world just as often as
    -- inside a party, so the frame must stay live before/during/after a dungeon run.
    PETITION_SHOW = onPetitionShow,
    PETITION_CLOSED = onPetitionClosed,
}

-- ── Held-item link tooltips (ADR 0374 D9, 0381 D6, 0382 D10) ─────────────────
-- A held item's tooltip with its enchant and suffix is character data, so it stays here:
-- every item link the bag/bank/gear capture writes is read once per session through the
-- embedded LibCaptureTooltip-1.0 completeness engine (C_TooltipInfo.GetHyperlink) and stored
-- in the account-wide `linkTooltips[<build number>][<item string>]`. A link that never
-- completes is simply not stored: its skip and the client strings are recorded nowhere
-- (ADR 0382 D10). The plain item tooltip walk is Ironledger_Walk's (ADR 0382 D2); this addon no
-- longer walks.
--
-- Hung ENTIRELY off `handlers`/`ns` (EXISTING top-level locals) rather than adding a new
-- persistent top-level local of its own: the main chunk sits near Lua 5.1's 200-active-local
-- ceiling (#48, ADR 0331), so every local this facet needs lives inside this one function
-- scope and stops counting the moment it ends.
;(function()  -- own function scope: its locals do not count against the main chunk's 200
    -- ADR 0381: the tooltip reading lives in the embedded library. Absent (a load order or
    -- install fault), link capture is unavailable and every other capture still runs.
    local lib = LibStub and LibStub("LibCaptureTooltip-1.0", true) or nil

    local build = nil
    local linkPending = {}      -- item string -> { link =, id = }
    local linkSeen = {}         -- item string -> true: enqueued this session
    local linkTicker = nil

    -- The per-build table `Ironledger_CaptureDB.linkTooltips[build]`, created on demand.
    local function linkSection()
        if type(Ironledger_CaptureDB) ~= "table" then
            Ironledger_CaptureDB = { ["v"] = SCHEMA_VERSION, ["chars"] = {} }
        end
        if type(Ironledger_CaptureDB["linkTooltips"]) ~= "table" then
            Ironledger_CaptureDB["linkTooltips"] = {}
        end
        local section = Ironledger_CaptureDB["linkTooltips"]
        if type(section[build]) ~= "table" then section[build] = {} end
        return section[build]
    end

    local function spellApisPresent()
        return C_Item and C_Item.GetItemSpell and C_Spell
            and C_Spell.IsSpellDataCached and C_Spell.RequestLoadSpellData
    end

    local function linkTick()
        if InCombatLockdown() then return end
        lib.tick("link")
        for s, q in pairs(linkPending) do
            local ok, done = pcall(lib.attempt, s, q.id,
                function() return C_TooltipInfo.GetHyperlink(q.link) end,
                function(mapped) linkSection()[s] = mapped end, "link", false,
                function() linkPending[s] = nil end, nil)
            if ok and done then linkPending[s] = nil end
        end
        if next(linkPending) == nil and linkTicker then
            linkTicker:Cancel()
            linkTicker = nil
        end
    end

    -- Hung off `ns` (no new top-level local): snapshotContainers / snapshotGear call it
    -- for every link they write. Once per distinct item string per session.
    ns.enqueueLink = function(link)
        pcall(function()
            if not lib or type(link) ~= "string" or isSecretValue(link) then return end
            if lib.itemDataType() == nil then return end   -- 0376 D7 gate
            local s = link:match("|H(item:%d[^|]*)")
            if not s or linkSeen[s] then return end
            if not (C_TooltipInfo and C_TooltipInfo.GetHyperlink
                    and C_Item and C_Item.IsItemDataCachedByID and spellApisPresent()) then
                return
            end
            local id = tonumber(s:match("^item:(%d+)"))
            if not id then return end
            local _, buildNumber = GetBuildInfo()
            if buildNumber == nil then return end
            build = build or buildNumber
            linkSeen[s] = true
            linkPending[s] = { ["link"] = link, ["id"] = id }
            if not linkTicker then linkTicker = ns.ticker(0.2, linkTick) end
        end)
    end

    -- 0376 D3: a refused item ends every link awaiting it as a product, at once. (A link's
    -- own item is never requested here, so a success answer needs nothing: the tick polls.)
    handlers.ITEM_DATA_LOAD_RESULT = function(itemID, success)
        if isSecretValue(itemID) or type(itemID) ~= "number" or itemID <= 0 then return end
        if success == false and lib then lib.refuse(itemID, false) end
    end
end)()

-- ── The ADR 0382 cutover sweep (D10, D11) ─────────────────────────────────────
-- What the game is at a build moved to Ironledger_Walk: the item tooltip walk's sections, the
-- Legacy node text and the Legacy Challenge definitions. At every ADDON_LOADED (not gated by
-- the version stamp, so a db already stamped current that still holds one is cleaned too) the
-- retired sections are deleted, and so is a ROOT `legacyChallenges` (ADR 0418 D1: Legacy
-- progress is per character now, under `chars[<realm>.<name>].legacyChallenges`, which this
-- sweep never touches). Idempotent.
handlers.ADDON_LOADED = function()
    local db = Ironledger_CaptureDB
    if type(db) ~= "table" then return end
    for _, section in ipairs({ "itemTooltips", "itemTooltipSkipped", "itemTooltipStrings",
                               "legacyTraitTooltips", "legacyChallenges" }) do
        db[section] = nil
    end
end

-- `frame` is forward-declared in the dungeon section (the run state machine registers the
-- dynamic events on it); assign it here.
frame = CreateFrame("Frame")
for event in pairs(handlers) do
    -- pcall so an event THIS client doesn't know (API drift across Classic Era patches)
    -- is skipped rather than erroring out the whole file load — a dead QUEST_QUERY_COMPLETE
    -- registration silently bricked the addon (kept it at the prior schema) before this guard.
    -- DYNAMIC_EVENTS (roster, ADR 0108) are NOT registered here — the run state machine
    -- registers/unregisters them per run. COMBAT_LOG_EVENT_UNFILTERED is now STATIC (ADR 0114):
    -- it is NOT in DYNAMIC_EVENTS, so it registers here at load, world-wide -- PROVIDED at least one
    -- facet it feeds is capturable (ADR 0331 D4, now read from the requirements table:
    -- a client flagging the event restricted would otherwise show a blocked-action popup).
    -- Whether each static registration took is recorded for the `event:` requirements.
    if not DYNAMIC_EVENTS[event] and capture.wants(event) then
        local ok = pcall(frame.RegisterEvent, frame, event)
        local okRegistered, registered = pcall(frame.IsEventRegistered, frame, event)
        capture.events[event] = ok and okRegistered and registered == true or false
    end
end
-- Forward the event payload (…) to handlers. Most sections ignore it (their data is
-- pulled fresh from the API), but CHAT_MSG_LOOT (ADR 0070) needs the message text.
-- ADR 0331 D1: every handler runs through the SAME guard the multi-step handlers above use
-- their steps through, so an unguarded single-step handler still can't unwind the dispatcher
-- or corrupt a LATER event's dispatch in the same session.
--
-- ADR 0336 D10: a ledger file registers through `ns.on`. Its listeners run AFTER the core
-- handler for the event (if any), each through `guarded`, so a throwing listener fails
-- alone and never displaces or breaks the core handler (ADR 0281's QUEST_TURNED_IN
-- suppression stays where it is). An event no core handler registered is registered here,
-- recording `capture.events` exactly as the load-time loop does.
do
    local listeners = {}
    ns.entry = entry
    ns.guarded = guarded
    ns.snapshotReputation = snapshotReputation
    ns.isSecret = isSecretValue
    ns.itemIdFromLink = itemIdFromLink
    ns.carriedContainers = carriedContainers   -- ADR 0391 R13: the walked bags, never the bank
    ns.captureOk = capture.ok   -- ADR 0393: a separate file asks the facet table, never names accessors
    -- ADR 0375 D4, shared with ADR 0356: the ONE trait-node read, published here so either
    -- ADR reuses the other's implementation rather than a second copy. Walks
    -- `C_Traits.GetTreeNodes(treeId)` in order; for each node, `GetNodeInfo(configId, nodeId)`,
    -- emitting a row ONLY when `activeRank > 0`: {nodeId, entryId, definitionId, spellId,
    -- name=?, rank, maxRanks} -- `entryId` from `info.activeEntry.entryID`, `definitionId`
    -- from `GetEntryInfo(configId, entryId).definitionID`, `spellId` from
    -- `GetDefinitionInfo(definitionId).spellID`, `name` from a non-empty `overrideName` else
    -- `C_Spell.GetSpellName(spellId)`. Returns `nil` (never `{}`) when the accessors are
    -- absent or `GetTreeNodes` raises/answers nil (the tree isn't ready -- 0356 D3); `{}`
    -- when `GetTreeNodes` answers a real (possibly EMPTY) array -- zero node ids and zero
    -- spent nodes both read as ready-but-empty, never "not ready". A single node whose GetNodeInfo/
    -- GetEntryInfo/GetDefinitionInfo read raises or answers secret is DROPPED (a field-level
    -- fault), never fatal to the rest of the tree.
    ns.readTraitNodes = function(configId, treeId)
        if not (C_Traits and C_Traits.GetTreeNodes and C_Traits.GetNodeInfo
                and C_Traits.GetEntryInfo and C_Traits.GetDefinitionInfo) then
            return nil
        end
        local okIds, nodeIds = pcall(C_Traits.GetTreeNodes, treeId)
        -- A real (possibly empty) array means the tree IS ready -- "zero node ids" and
        -- "zero spent" both answer `{}`; only a raise/absent-accessor/nil answer is "not
        -- ready" (measured: `test_build_skipped_when_a_tree_has_no_nodes` stages ONE tree as
        -- nil specifically to distinguish it from its two siblings staged `{}`).
        if not okIds or type(nodeIds) ~= "table" then return nil end

        local out = {}
        local seenNode = {}
        for _, nodeId in ipairs(nodeIds) do
            -- ADR 0356 R5: a node id GetTreeNodes repeats is read (and emitted) once
            local okInfo, info
            if not seenNode[nodeId] then
                seenNode[nodeId] = true
                okInfo, info = pcall(C_Traits.GetNodeInfo, configId, nodeId)
            end
            if okInfo and type(info) == "table" and not isSecretValue(info) then
                local activeRank = ns.cleanNumber(info.activeRank)
                if activeRank and activeRank > 0 then
                    local entryId = info.activeEntry and info.activeEntry.entryID
                    local definitionId, spellId, name
                    if entryId ~= nil and not isSecretValue(entryId) then
                        local okEntry, entryInfo = pcall(C_Traits.GetEntryInfo, configId, entryId)
                        if okEntry and type(entryInfo) == "table" then
                            definitionId = entryInfo.definitionID
                        end
                    end
                    if definitionId ~= nil and not isSecretValue(definitionId) then
                        local okDef, defInfo = pcall(C_Traits.GetDefinitionInfo, definitionId)
                        if okDef and type(defInfo) == "table" then
                            spellId = defInfo.spellID
                            local override = defInfo.overrideName
                            if type(override) == "string" and override ~= "" then
                                name = override
                            elseif spellId ~= nil and C_Spell and C_Spell.GetSpellName then
                                local okName, spellName = pcall(C_Spell.GetSpellName, spellId)
                                if okName and type(spellName) == "string" then name = spellName end
                            end
                        end
                    end
                    -- ADR 0356 R3: groupIDs/posX/posY are additive (0375's callers ignore them)
                    local groupIDs
                    if type(info.groupIDs) == "table" and not isSecretValue(info.groupIDs) then
                        groupIDs = {}
                        for _, gid in ipairs(info.groupIDs) do
                            local g = ns.cleanNumber(gid)
                            if g ~= nil then groupIDs[#groupIDs + 1] = g end
                        end
                    end
                    out[#out + 1] = {
                        ["nodeId"] = nodeId, ["entryId"] = entryId,
                        ["definitionId"] = definitionId, ["spellId"] = spellId,
                        ["name"] = name, ["rank"] = activeRank, ["maxRanks"] = info.maxRanks,
                        ["groupIDs"] = groupIDs, ["posX"] = ns.cleanNumber(info.posX),
                        ["posY"] = ns.cleanNumber(info.posY),
                    }
                end
            end
        end
        return out
    end
    -- ADR 0336 LR10: the helpers every first-party ledger file shares (one definition each).
    -- A number that is not secret, else nil.
    ns.cleanNumber = function(v)
        if isSecretValue(v) then return nil end
        if type(v) == "number" then return v end
        return nil
    end
    -- A non-empty string that is not secret, else nil.
    ns.cleanString = function(v)
        if type(v) ~= "string" or v == "" or isSecretValue(v) then return nil end
        return v
    end
    -- A table answer that is neither nil nor a secret value.
    ns.plainTable = function(v)
        return type(v) == "table" and not isSecretValue(v)
    end
    -- ADR 0394: the ONE GUID parser. `kind, id`: kind is the leading token (Creature, Pet,
    -- GameObject, Item, Player, Vehicle ...); id is the 6th dash-separated part when the GUID
    -- has at least 7 parts and that part is numeric, else nil. Kind-agnostic: each caller keeps
    -- its own kind filter. A non-string, empty or secret value, or a string with no `Kind-`
    -- prefix, answers nil.
    ns.parseGuid = function(guid)
        if type(guid) ~= "string" or guid == "" or isSecretValue(guid) then return nil end
        local kind = guid:match("^(%a+)%-")
        if not kind then return nil end
        local parts = {}
        for part in guid:gmatch("[^%-]+") do parts[#parts + 1] = part end
        local id = nil
        if #parts >= 7 and parts[6]:match("^%d+$") then id = tonumber(parts[6]) end
        return kind, id
    end
    -- A stack quantity: the clean number when it is positive, else 1.
    ns.positiveQty = function(v)
        local qty = ns.cleanNumber(v)
        if not qty or qty <= 0 then return 1 end
        return qty
    end
    -- The player's current map id, or nil when the accessor is absent, raises, or answers
    -- something unreadable.
    ns.currentMapId = function()
        if not (C_Map and C_Map.GetBestMapForUnit) then return nil end
        local ok, m = pcall(C_Map.GetBestMapForUnit, "player")
        if not ok then return nil end
        return ns.cleanNumber(m)
    end
    -- Append `row` to `target[sectionName]` (any table -- a character entry OR the
    -- account-wide root), evicting the oldest rows (FIFO) beyond `cap`. `ns.ringAppend`
    -- (below) is the character-scoped caller every existing ledger file uses; ADR 0375's
    -- ROOT-level ["legacyPoints"] reuses this same eviction logic rather than a second copy.
    ns.ringAppendTo = function(target, sectionName, row, cap)
        local log = target[sectionName]
        if type(log) ~= "table" then log = {}; target[sectionName] = log end
        log[#log + 1] = row
        local excess = #log - cap
        if excess > 0 then
            local n = #log
            for i = 1, n - excess do log[i] = log[i + excess] end
            for i = n, n - excess + 1, -1 do log[i] = nil end
        end
    end
    -- ADR 0392: upsert into a ring section of `target`. The first row `match(row)` accepts is
    -- REPLACED in place by `build(row)` (position kept); with none, `build(nil)` is appended
    -- through ns.ringAppendTo (FIFO beyond `cap`). A section that is not a clean array of tables
    -- is discarded first.
    ns.ringUpsertTo = function(target, sectionName, match, build, cap)
        local log = target[sectionName]
        if type(log) == "table" then
            local n = 0
            for _ in pairs(log) do n = n + 1 end
            local clean = n == #log
            for i = 1, #log do
                if type(log[i]) ~= "table" then clean = false end
            end
            if not clean then log = nil end
        else
            log = nil
        end
        if log == nil then target[sectionName] = {} ; log = target[sectionName] end
        for i = 1, #log do
            if match(log[i]) then
                log[i] = build(log[i])
                return
            end
        end
        ns.ringAppendTo(target, sectionName, build(nil), cap)
    end
    -- Append `row` to the character's ring section `sectionName`, evicting the oldest rows
    -- (FIFO) beyond `cap`.
    ns.ringAppend = function(sectionName, row, cap)
        ns.ringAppendTo(entry(), sectionName, row, cap)
    end
    ns.on = function(event, fn)
        local list = listeners[event]
        if not list then list = {}; listeners[event] = list end
        list[#list + 1] = fn
        if capture.events[event] == nil and capture.wants(event) then
            local ok = pcall(frame.RegisterEvent, frame, event)
            local okRegistered, registered = pcall(frame.IsEventRegistered, frame, event)
            capture.events[event] = ok and okRegistered and registered == true or false
        end
    end
    -- ADR 0336 D4: the ONE Journalator gate. Wraps `fn` so it does nothing while the global
    -- `Journalator` exists, tested at event time because addon load order is not guaranteed.
    local function ledgerGated(fn)
        return function(...)
            if Journalator ~= nil then return end
            fn(...)
        end
    end
    ns.ledgerGated = ledgerGated   -- ADR 0337: the gate for a ledger callback that is neither an event nor a hook
    ns.onLedgerEvent = function(event, fn)
        ns.on(event, ledgerGated(fn))
    end
    -- ADR 0430 D7: did the client accept this event's registration? (nil/false for an event it
    -- does not know, or one a facet requirement left unregistered.)
    ns.eventRegistered = function(event)
        return capture.events[event] == true
    end
    -- ADR 0356 R2: a paid talent reset's fee, re-read into the respec entry.
    ns.on("PLAYER_MONEY", ns.talentFeeWindow)
    -- The hooksecurefunc counterpart: `fn` runs after the global function `globalName`
    -- (which still runs first), behind the same gate, contained by `guarded` so a fault in the
    -- ledger never reaches the caller of the hooked function. Installed only when both the
    -- global and hooksecurefunc exist.
    -- ADR 0337 V6: a dotted name ("C_Container.UseContainerItem") hooks the namespace's field
    -- through the table form of hooksecurefunc; a global name behaves exactly as before.
    ns.onLedgerHook = function(globalName, fn)
        if type(hooksecurefunc) ~= "function" then return end
        local tbl, field = nil, globalName
        local nsName, fieldName = globalName:match("^([%w_]+)%.([%w_]+)$")
        if nsName then
            tbl, field = _G[nsName], fieldName
            if type(tbl) ~= "table" or type(tbl[field]) ~= "function" then return end
        elseif type(_G[globalName]) ~= "function" then
            return
        end
        local gated = ledgerGated(fn)
        local post = function(...) guarded(gated, ...) end
        if tbl then hooksecurefunc(tbl, field, post) else hooksecurefunc(globalName, post) end
    end
    frame:SetScript("OnEvent", function(_, event, ...)
        local h = handlers[event]
        if h then guarded(h, ...) end
        local list = listeners[event]
        if list then
            for _, fn in ipairs(list) do guarded(fn, ...) end
        end
    end)
end

-- ── the active loadout: equipment sets, the swap ledger and the stamp (ADR 0359) ───────────
-- A loadout is the pair (exact talent allocation, gear set). Three things live here:
--   ["equipmentSets"]  latest-wins snapshot of every saved set, each identified by its
--                      GENERATION (the client's setID plus `since`, because the client reuses a
--                      deleted set's id, D2). The first write waits GATE_SEC after the session's
--                      first PLAYER_ENTERING_WORLD: on a fresh login the bag-held items read as
--                      lost earlier and nothing marks that read as not ready (measured).
--   ["equipmentSwaps"] append-only ledger, one row per EQUIPMENT_SWAP_FINISHED (D3).
--   ns.loadoutStamp()  the `{build, set, setSince}` stamp a death and a kill XP row carry (D5);
--                      the worn set is decided by `equippedSet` ONLY (D4).
-- Capture only: the addon never calls a mutating C_EquipmentSet function (D13). Every read goes
-- through `isSecret` before it is compared or stored (D6). Own function scope: the main chunk
-- sits at Lua 5.1's local limit (ADR 0331).
;(function()
    local GATE_SEC = 6
    local isSecret = ns.isSecret
    local armed = false        -- the session's first PLAYER_ENTERING_WORLD has started the gate
    local loginRead = false    -- the gated first read has run: events may now write the section
    local swapMem = nil        -- { set =, since = } of the latest successful swap, until a write lands it

    -- v when it is a plain value of `kind`, else nil.
    local function clean(v, kind)
        if v == nil or isSecret(v) or type(v) ~= kind then return nil end
        return v
    end

    -- The ids GetEquipmentSetIDs answers (a secret id dropped), and whether any id was secret;
    -- nil when the list itself cannot be read.
    local function readIds()
        local ok, list = pcall(C_EquipmentSet.GetEquipmentSetIDs)
        if not ok or isSecret(list) or type(list) ~= "table" then return nil end
        local ids, secretSeen = {}, false
        for _, id in ipairs(list) do
            if isSecret(id) then
                secretSeen = true
            elseif type(id) == "number" then
                ids[#ids + 1] = id
            end
        end
        return ids, secretSeen
    end

    -- id -> { set =, since = } for the present generation of each id in a stored section.
    local function presentGens(section)
        local out = {}
        if type(section) == "table" and type(section["sets"]) == "table" then
            for _, s in ipairs(section["sets"]) do
                if type(s) == "table" and s["present"] == true and type(s["set"]) == "number" then
                    local prev = out[s["set"]]
                    if prev == nil or (s["since"] or 0) > prev.since then
                        out[s["set"]] = { set = s["set"], since = s["since"] or 0 }
                    end
                end
            end
        end
        return out
    end

    -- D4: the worn set, as a generation { set =, since = } or nil. Exactly one equipped set is
    -- the worn one; several (overlapping sets): the last swap's generation when it is among
    -- them, else none; none equipped: none. `gens` maps id -> generation, `lastSwap` is a
    -- generation or nil. A worn set with no generation yet cannot be named, so it answers nil.
    local function equippedSet(gens, lastSwap)
        local okUse, canUse = pcall(C_EquipmentSet.CanUseEquipmentSets)
        if okUse and clean(canUse, "boolean") == false then return nil end
        local ids = readIds()
        if not ids then return nil end
        local worn = {}
        for _, id in ipairs(ids) do
            local ok, _, _, _, isEquipped = pcall(C_EquipmentSet.GetEquipmentSetInfo, id)
            if ok and clean(isEquipped, "boolean") == true then worn[#worn + 1] = id end
        end
        if #worn == 0 then return nil end
        if #worn == 1 then return gens[worn[1]] end
        if lastSwap then
            for _, id in ipairs(worn) do
                local g = gens[id]
                if g and g.set == lastSwap.set and g.since == lastSwap.since then return g end
            end
        end
        return nil
    end

    -- The fingerprint of the ACTIVE spec group's build in the latest ["talents"] snapshot written
    -- (the Era arm's single build when the section has no spec groups), or nil.
    local function activeBuild()
        local section = ns.entry()["talents"]
        if type(section) ~= "table" then return nil end
        if type(section["specGroups"]) == "table" then
            local active = section["activeSpecGroup"] or 1
            for _, g in ipairs(section["specGroups"]) do
                if type(g) == "table" and g["specGroup"] == active then return g["fingerprint"] end
            end
            return nil
        end
        return section["fingerprint"]
    end

    -- The generation a stored section names as the last successful swap (the in-memory one wins
    -- until a write lands it).
    local function currentLastSwap(section)
        if swapMem then return swapMem end
        if type(section) == "table" and type(section["lastSwap"]) == "table" then
            return section["lastSwap"]
        end
        return nil
    end

    -- D5: the stamp for a row opening now. Each field is written when its 0353 key is capturable
    -- and the read answers a plain value; the table is nil when no field is.
    ns.loadoutStamp = function()
        local out = {}
        if capture.ok("loadout.build") then
            local build = activeBuild()
            if build ~= nil then out["build"] = build end
        end
        if capture.ok("loadout.equipmentSet") then
            local section = ns.entry()["equipmentSets"]
            local gen = equippedSet(presentGens(section), currentLastSwap(section))
            if gen then
                out["set"] = gen.set
                out["setSince"] = gen.since
            end
        end
        if next(out) == nil then return nil end
        return out
    end

    -- One set's fields as the client answers them now; a field the client will not state
    -- plainly is omitted. `prev` is the generation's previous entry (its items are kept when
    -- the item read is unreadable).
    local function readSet(id, prev)
        local s = { ["present"] = true }
        local ok, name, icon, _, isEquipped, _, _, _, numLost =
            pcall(C_EquipmentSet.GetEquipmentSetInfo, id)
        if ok then
            s["name"] = clean(name, "string")
            s["icon"] = clean(icon, "number")
            s["numLost"] = clean(numLost, "number")
            s["equipped"] = clean(isEquipped, "boolean") == true
        else
            s["equipped"] = false
        end

        local items, readable = {}, false
        local okItems, raw = pcall(C_EquipmentSet.GetItemIDs, id)
        if okItems and not isSecret(raw) and type(raw) == "table" then
            readable = true
            for slot, item in pairs(raw) do
                local sl, it = clean(slot, "number"), clean(item, "number")
                if sl and it and it > 0 then items[sl] = it end
            end
        elseif prev and type(prev["items"]) == "table" then
            items = prev["items"]
        end
        s["items"] = items

        local ignored = {}
        local okIgn, rawIgn = pcall(C_EquipmentSet.GetIgnoredSlots, id)
        if okIgn and not isSecret(rawIgn) and type(rawIgn) == "table" then
            for slot, flag in pairs(rawIgn) do
                local sl = clean(slot, "number")
                if sl and clean(flag, "boolean") == true then ignored[#ignored + 1] = sl end
            end
            table.sort(ignored)
        elseif prev and type(prev["ignored"]) == "table" then
            ignored = prev["ignored"]
        end
        s["ignored"] = ignored

        local okSpec, spec = pcall(C_EquipmentSet.GetEquipmentSetAssignedSpec, id)
        if okSpec then s["assignedSpec"] = clean(spec, "number") end
        return s
    end

    -- D2: rewrite the ["equipmentSets"] section.
    local function captureEquipmentSets()
        if not capture.ok("equipmentSets") then return end
        local c = ns.entry()
        local prior = c["equipmentSets"]
        local priorSets = (type(prior) == "table" and type(prior["sets"]) == "table") and prior["sets"] or {}
        local ts = time()

        local okUse, canUse = pcall(C_EquipmentSet.CanUseEquipmentSets)
        if okUse then canUse = clean(canUse, "boolean") else canUse = nil end

        local sets, equipped
        local lastSwap = currentLastSwap(prior)
        if canUse == false then
            -- R4: the sets are carried forward unchanged, and no set is worn as far as we know
            sets = priorSets
        else
            local ids, secretSeen = readIds()
            if not ids then return end   -- an unreadable list writes nothing, keeping the prior section

            -- every stored generation, indexed; the present one of each id continues
            local presentOf, maxSince, others = {}, {}, {}
            for _, s in ipairs(priorSets) do
                if type(s) == "table" and type(s["set"]) == "number" then
                    local since = s["since"] or 0
                    if maxSince[s["set"]] == nil or since > maxSince[s["set"]] then
                        maxSince[s["set"]] = since
                    end
                    if s["present"] == true then
                        presentOf[s["set"]] = s
                    else
                        others[#others + 1] = s
                    end
                end
            end

            local readable = {}
            sets = {}
            for _, id in ipairs(ids) do
                readable[id] = true
                local prev = presentOf[id]
                local s = readSet(id, prev)
                s["set"] = id
                if prev then
                    s["since"] = prev["since"]
                else
                    -- a new generation: strictly later than any earlier one of this id (R2)
                    local since = ts
                    if maxSince[id] ~= nil and since <= maxSince[id] then since = maxSince[id] + 1 end
                    s["since"] = since
                end
                sets[#sets + 1] = s
            end
            for id, prev in pairs(presentOf) do
                if not readable[id] then
                    if secretSeen then
                        -- a secret id could be this one: carry the generation forward unchanged (D6)
                        sets[#sets + 1] = prev
                    else
                        prev["present"] = false
                        sets[#sets + 1] = prev
                    end
                end
            end
            for _, s in ipairs(others) do sets[#sets + 1] = s end
            table.sort(sets, function(a, b)
                local pa, pb = a["present"] == true, b["present"] == true
                if pa ~= pb then return pa end
                if a["set"] ~= b["set"] then return a["set"] < b["set"] end
                return (a["since"] or 0) > (b["since"] or 0)
            end)

            -- a swap seen before any generation existed lands on the generation now present
            if lastSwap and lastSwap["since"] == nil then
                local g = presentGens({ ["sets"] = sets })[lastSwap["set"]]
                lastSwap = { set = lastSwap["set"], since = g and g.since or nil }
            end
            equipped = equippedSet(presentGens({ ["sets"] = sets }), lastSwap)
        end

        local section = { ["ts"] = ts, ["canUse"] = canUse, ["sets"] = sets }
        if equipped then section["equipped"] = { ["set"] = equipped.set, ["since"] = equipped.since } end
        if lastSwap and lastSwap["since"] ~= nil then
            section["lastSwap"] = { ["set"] = lastSwap["set"], ["since"] = lastSwap["since"] }
        end
        c["equipmentSets"] = section
        swapMem = nil
    end

    -- D3: EQUIPMENT_SWAP_FINISHED(result, setID) appends one ledger row (a duplicate fire
    -- included); only a successful swap with a plain set id moves `lastSwap`.
    local function onSwapFinished(result, setID)
        local c = ns.entry()
        local row = { ["ts"] = time() }
        local id = clean(setID, "number")
        local gen = nil
        if id ~= nil then
            row["set"] = id
            gen = presentGens(c["equipmentSets"])[id]
            if gen then row["since"] = gen.since end
        end
        local ok = clean(result, "boolean")
        if ok ~= nil then row["ok"] = ok end
        if capture.ok("loadout.build") then
            local build = activeBuild()
            if build ~= nil then row["build"] = build end
        end
        local log = c["equipmentSwaps"]
        if type(log) ~= "table" then log = {}; c["equipmentSwaps"] = log end
        log[#log + 1] = row
        if ok == true and id ~= nil then
            swapMem = { set = id, since = gen and gen.since or nil }
        end
        if loginRead then captureEquipmentSets() end
    end

    local function snapshotOnEvent()
        if loginRead then captureEquipmentSets() end
    end

    ns.on("PLAYER_ENTERING_WORLD", function()
        if armed then return end
        armed = true
        -- no clock, no readiness gate (ns.after schedules nothing)
        ns.after(GATE_SEC, function()
            loginRead = true
            captureEquipmentSets()
        end)
    end)
    ns.on("EQUIPMENT_SETS_CHANGED", snapshotOnEvent)
    ns.on("PLAYER_EQUIPMENT_CHANGED", snapshotOnEvent)
    ns.on("EQUIPMENT_SWAP_FINISHED", onSwapFinished)
end)()

-- Money liveness heartbeat (ADR 0046): append the current balance on a ~15-min tick
-- even when unchanged, so a quiet session still leaves anchors (the net-worth series
-- isn't a long flat gap indistinguishable from "logged off"). force=true bypasses the
-- change-gate; the ring buffer caps the volume.
do
    ns.ticker(MONEY_HEARTBEAT_SEC, function() appendMoney(true) end)
    -- Session liveness heartbeat (ADR 0080): append the carry-forward playtime even when
    -- nothing else fired, so a quiet session still densifies the playtime series. Uses the
    -- cached /played + elapsed (no RequestTimePlayed → no recurring "time played" chat spam).
    ns.ticker(SESSION_HEARTBEAT_SEC, function() appendSession() end)
    -- ADR 0580 D1: the live rest readings the logout sample falls back on.
    ns.on("PLAYER_XP_UPDATE", function(unit)
        if unit ~= nil and unit ~= "player" then return end
        recordLiveRest()
    end)
    ns.on("UPDATE_EXHAUSTION", recordLiveRest)
    ns.on("PLAYER_UPDATE_RESTING", recordLiveRest)
end
