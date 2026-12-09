# Ironledger_Capture

First-party WoW Classic Era addon (ADRs
[0031](../../docs/decisions/0031-skills-tracker-addon.md) /
[0036](../../docs/decisions/0036-character-inventory-capture.md) /
[0038](../../docs/decisions/0038-known-recipe-capture.md) /
[0046](../../docs/decisions/0046-character-money-history.md) /
[0048](../../docs/decisions/0048-own-auction-capture.md) /
[0049](../../docs/decisions/0049-equipped-gear-capture.md) /
[0065](../../docs/decisions/0065-mail-in-transit.md) /
[0070](../../docs/decisions/0070-gathered-loot-capture.md) /
[0080](../../docs/decisions/0080-play-session-telemetry-repair-costs.md) /
[0096](../../docs/decisions/0096-quest-completion-capture-and-quest-catalog.md) /
[0100](../../docs/decisions/0100-reputation-capture-and-display.md) /
[0107](../../docs/decisions/0107-trade-window-capture.md) /
[0108](../../docs/decisions/0108-dungeon-run-capture.md) /
[0112](../../docs/decisions/0112-levelup-event-capture.md) /
[0113](../../docs/decisions/0113-spell-learn-and-trainer-spend.md) /
[0117](../../docs/decisions/0117-xp-gain-source-breakdown.md) /
[0121](../../docs/decisions/0121-crafting-reagent-consumption.md) /
[0124](../../docs/decisions/0124-pvp-record.md) /
[0128](../../docs/decisions/0128-group-formation-world.md) /
[0126](../../docs/decisions/0126-character-stat-sheet.md)). One addon snapshots
each character's **persistent state** into account-wide SavedVariables
(`Ironledger_CaptureDB`), refreshed just by playing. It began as SkillsTracker
(skills only) and was generalized into a single character-state snapshotter — new
facets are a schema-version bump, not a new addon.

Sections (each carries its own capture timestamp):

| Section     | Data                                  | Refreshed on                                            | Ingest                  |
| ----------- | ------------------------------------- | ------------------------------------------------------- | ----------------------- |
| `skills`    | professions + ranks                   | `PLAYER_LOGIN`, `SKILL_LINES_CHANGED`                   | `ironledger/ingest_skills.py`    |
| `bags`      | carried bags 0–4, qty by item id      | `PLAYER_LOGIN`, `BAG_UPDATE_DELAYED`                    | `ironledger/ingest_inventory.py` |
| `bank`      | bank −1 + 5–11, qty by item id        | while the bank frame is open (`BANKFRAME_OPENED`, …)    | `ironledger/ingest_inventory.py` |
| `recipes`   | learned recipes per profession        | while a profession window is open (`TRADE_SKILL_SHOW`, `CRAFT_SHOW`, …) | `ironledger/ingest_recipes.py`   |
| `money`     | liquid gold (copper), append-only history | `PLAYER_LOGIN`/`PLAYER_LOGOUT`, debounced `PLAYER_MONEY`, ~15-min heartbeat | `ironledger/ingest_money.py`     |
| `auctions`  | my own open auctions (per-auction)    | while the AH owner list is loaded (`AUCTION_OWNED_LIST_UPDATE`)         | `ironledger/ingest_auctions.py`  |
| `gear`      | equipped items per slot (id + link)   | `PLAYER_LOGIN` (+ delayed re-capture for link names), `PLAYER_EQUIPMENT_CHANGED`, `GET_ITEM_INFO_RECEIVED` | `ironledger/ingest_gear.py`      |
| `mail`      | uncollected inbox mail (sender/money/COD/items + expiry) | while a mailbox is open (`MAIL_SHOW`, `MAIL_INBOX_UPDATE`) | `ironledger/ingest_mail_inbox.py` |
| `loot`      | items gathered/created (id, qty, src, method), append-only history | `CHAT_MSG_LOOT` (self loot/create lines) + `UNIT_SPELLCAST_SUCCEEDED` (gather method) | `ironledger/ingest_loot.py` |
| `session`   | playtime/level/XP + resting location (zone + map coords) samples, append-only history | `PLAYER_LOGIN`/`PLAYER_LOGOUT`, `TIME_PLAYED_MSG`, ~15-min heartbeat | `ironledger/ingest_session.py` |
| `repairs`   | vendor repair-cost ledger (copper), append-only history | at a merchant (`MERCHANT_SHOW` baseline, `UPDATE_INVENTORY_DURABILITY` diff) | `ironledger/ingest_repairs.py` |
| `quests`    | lifetime completed-quest set (ids) + dated turn-ins (id, xp, money) | `C_QuestLog.GetAllCompletedQuestIDs` on `PLAYER_LOGIN` (the set, synchronous); `QUEST_TURNED_IN` (each dated turn-in) | `ironledger/ingest_quests.py` |
| `reputation`| faction standings (id, name, group, standing 1–8, bar min/max/value) | `PLAYER_LOGIN`, `UPDATE_FACTION` | `ironledger/ingest_reputation.py` |
| `trades`    | completed face-to-face trades (partner, both money legs, given/received item legs), append-only | both-accepted snapshot (`TRADE_ACCEPT_UPDATE`) committed on `ERR_TRADE_COMPLETE` (`UI_INFO_MESSAGE`) | `ironledger/ingest_trades.py` |
| `dungeons`  | completed instance runs (id/name/type/difficulty, entered/left, played class+spec, group roster, distinct-creature kill census), append-only | `PLAYER_ENTERING_WORLD` open/close edge; per-run `COMBAT_LOG_EVENT_UNFILTERED` (kills) + `GROUP_ROSTER_UPDATE` (roster); closed at `PLAYER_LOGOUT` | `ironledger/ingest_dungeon.py` |
| `talents`   | talent allocation (per-tab points + per-talent ranks) — the played-role source | `PLAYER_LOGIN`, `CHARACTER_POINTS_CHANGED`, `PLAYER_TALENT_UPDATE` | `ironledger/ingest_talents.py` |
| `levelups`  | level-up dings (new level, hp/mana + 5 stat deltas, `/played`, location, talent points), append-only | `PLAYER_LEVEL_UP` | `ironledger/ingest_levelup.py` |
| `spellLearns` | spell/ability learns (spell id, name, rank, source), append-only | `LEARNED_SPELL_IN_TAB` (`source='trainer'` while a trainer frame is open, else `'unknown'`) | `ironledger/ingest_training.py` |
| `trainerSpend` | trainer-session gold spend (copper, last service), append-only | `TRAINER_SHOW`/`TRAINER_CLOSED` `GetMoney()` bracket + `BuyTrainerService` hook | `ironledger/ingest_training.py` |
| `xp_gains`  | XP grants by source (kill/exploration, rested-bonus portion, mob name), append-only history | `CHAT_MSG_COMBAT_XP_GAIN` (each grant); `PLAYER_XP_UPDATE` keeps an in-memory running total for gap-detection only | `ironledger/ingest_xp.py` |
| `deaths`    | death events (location zone/subzone/coords, level, killer guid+name+spell from an in-memory self-damage ring, resurrection time), append-only history | `PLAYER_DEAD` (open) + `PLAYER_ALIVE`/`PLAYER_UNGHOST` (close) + `PLAYER_LOGOUT` (flush); always-on world-wide `COMBAT_LOG_EVENT_UNFILTERED` feeds the killer ring | `ironledger/ingest_death.py` |
| `crafts`    | craft-cast ledger keyed by the cast spell id (`{ts, spellId, profession}`), append-only history | `UNIT_SPELLCAST_SUCCEEDED` from the player; profession read live, `spellId` resolved against the seeded `craft_spell` map at ingest | `ironledger/ingest_craft.py` |
| `groupSessions` | world group-formation episodes (start/end ts, zone at formation, member roster `[{guid,name,class,level,self},…]`), append-only history | always-on `GROUP_ROSTER_UPDATE`, open-world only (not in any instance); closed on group dissolve, instance-entry handoff, or `PLAYER_LOGOUT` | `ironledger/ingest_group.py` |
| `zone_visits` | zone/subzone transition log — movement trail (ts, zone, subzone, mapid, x, y), append-only history | `ZONE_CHANGED_NEW_AREA`, `ZONE_CHANGED`, `ZONE_CHANGED_INDOORS`, `ZONE_CHANGED_SUBZONE` | `ironledger/ingest_zone.py` |
| `pvpKills`  | honor-kill event ledger (ts, victim, victimRank, honor), append-only history | `CHAT_MSG_COMBAT_HONOR_GAIN` (parsed from the combat-log message) | `ironledger/ingest_pvp.py` |
| `pvpStanding` | rank/honor standing snapshot (rank, rankName, rankProgress, honorThisWeek, honorLastWeek, honorCurrency, kills, killsToday, killsYesterday) | `PLAYER_LOGIN`, `HONOR_XP_UPDATE` (fallback `PLAYER_ENTERING_WORLD`); pcall-guarded — a missing core rank API skips without clobbering a prior snapshot | `ironledger/ingest_pvp.py` |
| `bgResults` | battleground result ledger (map, win, objectives, honorEarned, kills, deaths, healingDone, damageDone), append-only history | `UPDATE_BATTLEFIELD_SCORE` at confirmed BG end (`GetBattlefieldWinner() ~= nil`) | `ironledger/ingest_pvp.py` |
| `stats` | resolved stat sheet (str/agi/sta/int/spi, attack/ranged/spell power, crit/hit/defense, dodge/parry/block, armor, 5 resistances, HP/mana max), latest-wins | `PLAYER_LOGIN`, `PLAYER_EQUIPMENT_CHANGED`, `UNIT_STATS`, `COMBAT_RATING_UPDATE` (debounced ~0.5s — a burst collapses to one settled write) | `ironledger/ingest_stats.py` |

`bank`, `recipes`, `auctions`, and `mail` are **opportunistic**: their source is only
readable while the relevant window is open, so a section is overwritten only when
its data is live (a closed-bank login leaves the last-known bank snapshot intact;
recipes are captured per-profession as each window is opened; `auctions` are
captured while the AH is open, so they reflect "as of my last AH visit"; `mail` is
captured while a mailbox is open and shows only *delivered, uncollected* mail — mail
still in transit is withheld by the server, and its arrival is tracked sender-side
from the first-party sent-mail ledger, ADR 0337). Each section's own `ts` dates how stale it may
be — any surface that consumes them must label that.

`money` and `loot` are the **append-only** sections. `money` (ADR 0046) is an array
of `{ ts, copper }` samples, because money is the facet where a time series is the
point (net-worth-over-time; a coarse cross-check on realized P&L). "Current
gold" is derived (latest row). `loot` (ADR 0070) is an item-inflow ledger of `{ ts, id,
qty, src, m }` rows (`src` ∈ `loot`/`create`): `loot` rows answer **gathered vs. purchased**
(an item picked up but never bought was gathered), and `create` rows are craft production
from which material **consumption** is derived host-side (`produced × qty_per_craft /
yield`). `m` is the **method** (amendment) — skinning/herbalism/mining/fishing (tagged
when a gathering spell completes just before the loot, tracked via
`UNIT_SPELLCAST_SUCCEEDED`), a generic `loot` (kill/chest/quest), or `craft`; the
spell-name match is enUS and **needs in-game verification**, degrading to `loot` on any
unmatched name. Same-second pickups of one item are summed (a quantity flow, not a level),
and capture is suppressed while a mailbox is open so collecting attachments isn't
miscounted as looting (those belong to ADR 0065). Both are bounded ring buffers (money
~1000, loot ~2000 rows/character) since the read-only ingest can't prune the live file.

`session` and `repairs` (ADR 0080) are also **append-only**. `session` is a series of
`{ ts, played, lvl, xp, xpmax }` samples — `played` is Blizzard's authoritative
cumulative `/played` seconds, the **time denominator** that turns money/loot/journal
totals into per-hour rates; level/XP ride along as a leveling-velocity signal
(profession-unlock timing). `/played` is async (`RequestTimePlayed` → `TIME_PLAYED_MSG`),
so the addon caches the last authoritative value and carries it forward
(`cachedTotal + elapsed`, exact while online) for the logout and heartbeat samples,
re-anchoring on each `TIME_PLAYED_MSG`. The heartbeat never re-requests (so it adds no
recurring "time played" chat line). `repairs` is a `{ ts, copper }` cost ledger — a
repair is invisible to P&L otherwise (not an item transaction, so no auction or vendor ledger sees it;
the money series shows the drop but can't attribute it), so the addon captures it at
the merchant by diffing `GetRepairAllCost()` (durability-only, so same-visit purchases
don't contaminate it), within-second summed like loot. Both bounded ring buffers
(session ~1000, repairs ~500 rows/character). All append-only sections are CAPTURE only
and never an engine input (ADRs 0026/0034).

`quests` (ADR 0096) carries two shapes that merge into one host-side `character_quest`
ledger. `completed` is the **lifetime set** of completed quest ids (ids only — no date or
reward), read **synchronously on login** via `C_QuestLog.GetAllCompletedQuestIDs()` (modern
client core; legacy fallback `GetQuestsCompleted()`), snapshotted latest-wins and only when
**non-empty** (an empty read must never clobber a known set). The old async
`QueryQuestsCompleted()`/`QUEST_QUERY_COMPLETE` API was removed in 5.0.4 and registering that
dead event would brick the addon, so it's gone (and the event-registration loop is
`pcall`-guarded against any such API drift). `turnins` is an
append-only ring buffer (~2000 rows/character) of `{ ts, id, xp, money, choice }` — each
`QUEST_TURNED_IN` with the **exact** realized reward at the moment of completion. `choice`
is the picked reward item id when the quest offered a choice (the turn-in event carries no
choice, so it's observed via a `GetQuestReward` hook); nil for no-choice / fixed-only quests.
Host-side these merge: live turn-ins keep their real date + reward; set-only (backfilled)
quests are dated with a stable per-character anchor (so they cluster at the character's
first capture) and their money **derived** from the quest catalog. Capture only; never an
engine input.

`trades` (ADR 0107) is an **append-only** ledger of completed **face-to-face trades** — the
one transfer channel no other facet sees (an AH sale is the auction ledger, a mailed item is
ADR 0065, a gathered pickup is ADR 0070). A trade is **bidirectional** with a
**counterparty**: each entry is `{ ts, partner, gaveCopper, gotCopper, given=[{id,qty},…],
received=[{id,qty},…] }`, so both money legs and both item sides land as one linked event.
The trade frame is only readable while open and is gone on completion, so the addon
**snapshots both sides at the both-accepted instant** (the last safe moment; re-accepts
overwrite it) and **commits only on the `ERR_TRADE_COMPLETE` confirmation** — a cancel
records nothing. Host-side each entry's stable array position is the array-mirror key
(idempotent `INSERT OR IGNORE`); the ingest splits it into `character_trade` (one row per
trade) + `character_trade_item` (one row per item leg, `side` ∈ given/received). Bounded
ring buffer (~500 trades/character). **Attribution only** — the gold/items also move the
money/inventory snapshots, so it must never be summed into net worth, and like every facet
it is never an engine input (ADRs 0026/0034).

`levelups` (ADR 0112) is an **append-only** ledger of `PLAYER_LEVEL_UP` dings — the exact
ding moment, which the ~15-min `session` heartbeat is far too coarse to pin. The event
carries the only-now-readable stat deltas, so each entry is `{ ts, lvl, played, zone,
subzone, x, y, mapid, hpDelta, manaDelta, strDelta, agiDelta, staDelta, intDelta,
spiDelta, talentPts }`. The handler is **fully synchronous**: it reads `/played` from the
session facet's `currentPlayed()` carry-forward (nil in the cold-cache window) and the
location from `currentLocation()` (coords nil inside instances), with **no** async request
and **no** same-second coalescing — two dings in one `time()` second are two events
(gotcha 1). Host-side the array-mirror key is the **level** (PK `(realm, name, new_level)`,
`INSERT OR IGNORE`), since each level 2–60 is reached exactly once; a double-ding lands as
two rows. Bounded ring buffer (~60 dings/character — every level fits). **Attribution /
analysis only** (TTL between dings is `played` differences, derived at query) — never
summed into net worth, never an engine input (ADRs 0026/0034).

`crafts` (ADRs 0121/0268) is an **append-only** ledger of every tradeskill craft cast,
keyed by the cast **spell id** — the input side `character_loot` (`src=craft`) cannot see.
On `UNIT_SPELLCAST_SUCCEEDED` for the player the handler reads the profession live
(`GetTradeSkillLine()`, falling back to `GetCraftDisplaySkillLine()` for Enchanting, which
has no TradeSkill window of its own; both rejected on nil/`"UNKNOWN"`) and appends exactly
`{ ts, spellId, profession }` — no product, quantity or reagents. It performs **zero
craft-spell filtering** (ADR 0268 Option E): the seeded `craft_spell` map is the filter,
applied by `ironledger/ingest_craft.py`, so a spell id absent from that map is not a craft at all
(a heal, a bandage, the profession-open ability itself) and the entry is dropped at ingest.
Reading the open frame's SELECTED recipe — what the pre-0268 addon did — kept answering
long after the frame closed and fabricated ~75% of the ledger. Covers prospect/mill/disenchant
identically — those transforms' outputs are already captured by `loot`, so this ledger plus
the existing output events give the full input→output picture. Bounded ring buffer (~1000
crafts/character). **Attribution / analysis only** — reagents consumed already show up as a
decrease in the next `bags`/`bank` snapshot, so this is never an additive outflow term in
net-worth arithmetic, and like every facet it is never an engine input (ADRs 0026/0034).

`durability` and `durabilityLog` (ADR 0391, `Durability.lua`) record how worn each item is.
`durability` is the latest settled read: every worn slot with durability
(`GetInventoryItemDurability`) and every carried bag item (`C_Container.GetContainerItemDurability`;
the bank is never read), each as `{ item, cur, max, cost? }` where `cost` is the item's own tooltip
`repairCost`, plus `repairDisabled` (the realm's repair game rule) and `alerts` (the game's own
damaged/broken verdict per alert slot, non-zero only). `durabilityLog` is an append-only ring of
`{ ts, worn }` rows, one per settled read whose worn vector changed. Both are read on a debounced
settle after `UPDATE_INVENTORY_DURABILITY`, `UPDATE_INVENTORY_ALERTS`, `PLAYER_EQUIPMENT_CHANGED` and
`BAG_UPDATE_DELAYED`; there is no login or logout read, and a read in which no worn slot answers
writes nothing. A death carries `durBefore`/`durMax` (one read as it opens) and `durAfter` (the
first settled read after it closes), and a single-item repair is a `repairLedger` row with
`kind = "item"` (a repair-all row carries `kind = "all"`).

This addon **captures** only. Using the data to gate/annotate strategy signals
(ADR 0026) is done as a read-time overlay by separate ADRs (0034/0040 and a
deferred inventory-consumption ADR) — current-state data must never enter the
backtest/log path.

> **Recipe capture needs in-game verification (ADR 0038).** Classic Era 11508 may
> drive some professions through the unified `C_TradeSkillUI` and others (notably
> Enchanting) through the legacy Craft frame. The addon tries the unified API first
> and falls back to the legacy TradeSkill/Craft globals, degrading to a no-op rather
> than erroring. Confirm each profession captures by opening its window in the live
> client and re-ingesting.

## Setup checklist

At every login and every `/reload` (never a zone change), 6 seconds after entering the world,
Ironledger_Capture checks eight setup items against the client and, when at least one is missing,
shows a **Character setup** window in the client's own framed style (portrait, corner close button). The window has two lists, each
line bulleted: **To do** holds the items that fail and **Done** (in green) the ones that pass; a
list with nothing in it is left out with its heading. The checks are never stored to
SavedVariables, and the window does not update on its own while open: a fix shows at the next
login or reload, or at once on a press of the circular-arrow refresh button in the top-right
corner of the list pane (hover: "Check again"), which re-reads every check and leaves the bank-alt
mark alone. A check whose game call is unavailable or gives no usable answer is in neither list.

Drag the window with the left mouse button; it stays where you drop it, at every later login.

**Bank alt** checkbox: tick it on a character that only holds items and the window never opens
for that character at login or reload, whatever fails. Untick it to bring the window back.

**Main** checkbox, right of Bank alt: tick it on the character you play as your main. It is
stored as the `main` section (`{ ts, on }`) and never silences the window. The two boxes
exclude each other: ticking one unticks the other. The dashboard keeps one main per realm and
faction, the newest mark winning, and draws a main's name in its class colour with a leaf.

| Command | What it does |
| --- | --- |
| `/chartracker` or `/chartracker setup` (or `/ctrack`) | shows the setup window now, even when every check passes, and stops treating the character as a bank alt |
| `/chartracker help` (or anything else) | lists these commands in chat |

| Check | Fails when | To do line | Done line |
| --- | --- | --- | --- |
| Equipment set | no equipment set is saved | No equipment set saved | Equipment set saved | |
| Macro | this character has no macro of its own (account macros do not count) | No macro saved for this character | Macro saved for this character | |
| Edit Mode layout | the active layout is a preset | Edit Mode is on a preset layout | Edit Mode is on a saved layout | |
| Class talent points | the class talent pool has points to spend | N unspent talent points | No unspent talent points | |
| Legacy points | the Legacy pool has points to spend | N unspent Legacy points | No unspent Legacy points | |
| Camera distance | the max camera distance is below its 2.0 maximum | Max camera distance is not all the way out | Max camera distance is all the way out | |
| Auto loot | the auto loot default is off | Auto loot is off | Auto loot is on | |
| Damage meter | the damage meter is off | Damage meter is off | Damage meter is on | |

## Photo button

A camera button sits on the title bar of the character window, beside its close button
(hover: "Take photos"). One press covers the screen with a black overlay, draws the character's
own model and calls the client's screenshot twice: a head shot on its race's Dressing Room
painting, then a full-body shot on its race's select-screen scene (plain black where the race has
no painting or scene). Each shot waits until its backdrop has loaded. Click anywhere on
the overlay to cancel. Each answered shot adds a row to the character's `photos` ledger (kind,
press time, shot time and the crop as fractions of the screen); the ingest cuts the crop out of
the client's own screenshot file. The addon only draws and takes screenshots: no setting is
changed.

## Install (manual)

Symlink (preferred — edits here go live on `/reload`) or copy this folder into the
client's AddOns directory, then log each character in once:

```sh
ln -s "$PWD/addons/Ironledger_Capture" \
  "~/.wine/drive_c/Program Files (x86)/World of Warcraft/_classic_era_/Interface/AddOns/Ironledger_Capture"
```

A character contributes skills/bags after it logs in since install; bank contents
after it next visits a bank; a profession's recipes after that window is opened.

The addon embeds the shared tooltip library (`LibCaptureTooltip-1.0`, with LibStub) through
`Libs`, a relative symlink to `addons/Libs`; Ironledger_Walk embeds it the same way. A symlinked
install follows it as is. A **copy** install must dereference it, or the copy holds a dangling
link and the tooltip capture is unavailable:

```sh
cp -rL addons/Ironledger_Capture \
  "~/.wine/drive_c/Program Files (x86)/World of Warcraft/_classic_era_/Interface/AddOns/"
```

> **Migrating from SkillsTracker:** repoint the symlink to this folder, update the
> `[paths] character_savedvars` value in `config.toml`, and log each character in
> once to regenerate `SavedVariables/Ironledger_Capture.lua`. The old
> `SkillsTracker.lua` is orphaned and can be deleted — no DB migration is needed
> (re-ingest is idempotent and latest-wins).

## Ingest

WoW writes `SavedVariables/Ironledger_Capture.lua` on logout/`/reload`. The ingests
share that one file but own disjoint sub-tables and output tables (path is
`[paths] character_savedvars` in `config.toml`):

```sh
python -m ironledger.ingest_skills      # ["skills"]  -> character / character_skill
python -m ironledger.ingest_inventory   # ["bags"]/["bank"] -> character_inventory
python -m ironledger.ingest_recipes     # ["recipes"] -> character_recipe
python -m ironledger.ingest_money       # ["money"]   -> character_money (append-only)
python -m ironledger.ingest_auctions    # ["auctions"]-> character_auction (my own open auctions)
python -m ironledger.ingest_gear        # ["gear"]    -> character_gear (what each char is wearing)
python -m ironledger.ingest_loot        # ["loot"]    -> character_loot (gathered/created inflow, append-only)
python -m ironledger.ingest_session     # ["session"] -> character_session (playtime/level/XP, append-only)
python -m ironledger.ingest_repairs     # ["repairs"] -> character_repair (vendor repair costs, append-only)
python -m ironledger.ingest_quests      # ["quests"]  -> character_quest (completed set + dated turn-ins)
python -m ironledger.ingest_reputation  # ["reputation"] -> character_reputation (faction standings, latest-wins)
python -m ironledger.ingest_trades      # ["trades"]   -> character_trade / character_trade_item (completed trades, append-only)
python -m ironledger.ingest_dungeon     # ["dungeons"] -> character_dungeon / _member / _kill (instance runs, append-only)
python -m ironledger.ingest_talents     # ["talents"]  -> character_talent / _rank (talent allocation, latest-wins)
python -m ironledger.ingest_levelup     # ["levelups"] -> character_levelup (level-up dings, append-only)
python -m ironledger.ingest_training    # ["spellLearns"]/["trainerSpend"] -> character_spell_learn / character_training_spend (append-only)
python -m ironledger.ingest_xp          # ["xp_gains"] -> character_xp (kill/exploration/rested-bonus XP grants, append-only)
python -m ironledger.ingest_death       # ["deaths"]   -> character_death (death events: location/killer/rez, append-only)
python -m ironledger.ingest_craft       # ["crafts"]   -> character_craft / character_craft_reagent (reagent consumption, append-only)
python -m ironledger.ingest_group       # ["groupSessions"] -> character_group_session / _member (world group episodes, append-only)
python -m ironledger.ingest_stats       # ["stats"]    -> character_stats (resolved stat sheet, latest-wins)
# or the ironledger-ingest-* console scripts; /ingest-data runs them alongside the AHDB scan
```

Latest snapshot wins per section; re-running is idempotent. A character contributes
its open auctions only after it logs in under the v5+ addon and opens the Auction
House (the owner list is only readable then); its equipped gear lands on the next
login under the v6 addon (gear is always readable — no window needed). Session
telemetry and repair costs begin filling once a character logs in under the v10 addon
(playtime on login; repairs the first time it visits a merchant and repairs). Resting
location (zone + map coords on each session sample, the "Last seen" line) lands from
the v12 addon — always readable, no window; forward-only, so it fills as each character
re-logs. Quest completion (the lifetime completed-quest set + dated turn-ins) lands from
the v13 addon: unlike the forward-only facets, the **full completed set backfills on the
first login** (`C_QuestLog.GetAllCompletedQuestIDs`, no page-visit needed), and new turn-ins are dated
with their exact reward thereafter; the quest name/level/reward catalog is seeded
separately by `scripts/seed_quest_catalog.py`. Faction reputation (each character's
current standings, grouped as in-game) lands from the **v16** addon — always readable,
latest-wins like gear, captured on login and refreshed on `UPDATE_FACTION`; it fills as
each character re-logs. Completed face-to-face trades land from the **v17** addon —
forward-only (only trades completed under v17 are recorded), captured the moment a trade
completes (no window or page-visit needed). Dungeon runs and talent allocation land from
the **v18** addon (ADR 0108) — forward-only, captured the moment a run completes (instance
identity, entry/exit, the group roster, and a distinct-creature kill census from the
in-instance combat log, with the player's class + dominant spec stamped at close) and on
each talent point spent. Bosses (vs the kill census) and the played-role (tank/dps/healer,
vs the talent spec) are derived **host-side**, never in the addon. Level-up dings land from
the **v19** addon (ADR 0112) and spell/ability learns + trainer gold-spend from the **v20**
addon (ADR 0113) — all forward-only: a learn is recorded the instant `LEARNED_SPELL_IN_TAB`
fires (tagged `source='trainer'` when a trainer frame is open, else `'unknown'`), and a
trainer session is recorded on `TRAINER_CLOSED` when the `GetMoney()` bracket shows a spend
(zero-spend visits record nothing). Trainer copper is **attribution only** — it already moves
the money snapshots, so it is never summed into net worth.
