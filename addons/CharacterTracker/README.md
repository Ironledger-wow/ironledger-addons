# CharacterTracker

First-party WoW Classic Era addon (ADRs
[0031](../../docs/decisions/0031-skills-tracker-addon.md) /
[0036](../../docs/decisions/0036-character-inventory-capture.md) /
[0038](../../docs/decisions/0038-known-recipe-capture.md) /
[0046](../../docs/decisions/0046-character-money-history.md) /
[0048](../../docs/decisions/0048-own-auction-capture.md) /
[0049](../../docs/decisions/0049-equipped-gear-capture.md) /
[0065](../../docs/decisions/0065-mail-in-transit.md) /
[0070](../../docs/decisions/0070-gathered-loot-capture.md)). One addon snapshots
each character's **persistent state** into account-wide SavedVariables
(`CharacterTrackerDB`), refreshed just by playing. It began as SkillsTracker
(skills only) and was generalized into a single character-state snapshotter — new
facets are a schema-version bump, not a new addon.

Sections (each carries its own capture timestamp):

| Section     | Data                                  | Refreshed on                                            | Ingest                  |
| ----------- | ------------------------------------- | ------------------------------------------------------- | ----------------------- |
| `skills`    | professions + ranks                   | `PLAYER_LOGIN`, `SKILL_LINES_CHANGED`                   | `app/ingest_skills.py`    |
| `bags`      | carried bags 0–4, qty by item id      | `PLAYER_LOGIN`, `BAG_UPDATE_DELAYED`                    | `app/ingest_inventory.py` |
| `bank`      | bank −1 + 5–11, qty by item id        | while the bank frame is open (`BANKFRAME_OPENED`, …)    | `app/ingest_inventory.py` |
| `recipes`   | learned recipes per profession        | while a profession window is open (`TRADE_SKILL_SHOW`, `CRAFT_SHOW`, …) | `app/ingest_recipes.py`   |
| `money`     | liquid gold (copper), append-only history | `PLAYER_LOGIN`/`PLAYER_LOGOUT`, debounced `PLAYER_MONEY`, ~15-min heartbeat | `app/ingest_money.py`     |
| `auctions`  | my own open auctions (per-auction)    | while the AH owner list is loaded (`AUCTION_OWNED_LIST_UPDATE`)         | `app/ingest_auctions.py`  |
| `gear`      | equipped items per slot (id + link)   | `PLAYER_LOGIN` (+ delayed re-capture for link names), `PLAYER_EQUIPMENT_CHANGED`, `GET_ITEM_INFO_RECEIVED` | `app/ingest_gear.py`      |
| `mail`      | uncollected inbox mail (sender/money/COD/items + expiry) | while a mailbox is open (`MAIL_SHOW`, `MAIL_INBOX_UPDATE`) | `app/ingest_mail_inbox.py` |
| `loot`      | items gathered/created (id, qty, src, method), append-only history | `CHAT_MSG_LOOT` (self loot/create lines) + `UNIT_SPELLCAST_SUCCEEDED` (gather method) | `app/ingest_loot.py` |

`bank`, `recipes`, `auctions`, and `mail` are **opportunistic**: their source is only
readable while the relevant window is open, so a section is overwritten only when
its data is live (a closed-bank login leaves the last-known bank snapshot intact;
recipes are captured per-profession as each window is opened; `auctions` are
captured while the AH is open, so they reflect "as of my last AH visit"; `mail` is
captured while a mailbox is open and shows only *delivered, uncollected* mail — mail
still in transit is withheld by the server, and its arrival is tracked sender-side
from the Journalator log, ADR 0065). Each section's own `ts` dates how stale it may
be — any surface that consumes them must label that.

`money` and `loot` are the **append-only** sections. `money` (ADR 0046) is an array
of `{ ts, copper }` samples, because money is the facet where a time series is the
point (net-worth-over-time; a coarse cross-check on the Journalator P&L track). "Current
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

## Install (manual)

Symlink (preferred — edits here go live on `/reload`) or copy this folder into the
client's AddOns directory, then log each character in once:

```sh
ln -s "$PWD/addons/CharacterTracker" \
  "~/.wine/drive_c/Program Files (x86)/World of Warcraft/_classic_era_/Interface/AddOns/CharacterTracker"
```

A character contributes skills/bags after it logs in since install; bank contents
after it next visits a bank; a profession's recipes after that window is opened.

> **Migrating from SkillsTracker:** repoint the symlink to this folder, update the
> `[paths] character_savedvars` value in `config.toml`, and log each character in
> once to regenerate `SavedVariables/CharacterTracker.lua`. The old
> `SkillsTracker.lua` is orphaned and can be deleted — no DB migration is needed
> (re-ingest is idempotent and latest-wins).

## Ingest

WoW writes `SavedVariables/CharacterTracker.lua` on logout/`/reload`. The four
ingests share that one file but own disjoint sub-tables and output tables (path is
`[paths] character_savedvars` in `config.toml`):

```sh
python -m app.ingest_skills      # ["skills"]  -> character / character_skill
python -m app.ingest_inventory   # ["bags"]/["bank"] -> character_inventory
python -m app.ingest_recipes     # ["recipes"] -> character_recipe
python -m app.ingest_money       # ["money"]   -> character_money (append-only)
python -m app.ingest_auctions    # ["auctions"]-> character_auction (my own open auctions)
python -m app.ingest_gear        # ["gear"]    -> character_gear (what each char is wearing)
python -m app.ingest_loot        # ["loot"]    -> character_loot (gathered/created inflow, append-only)
# or the wow-ingest-* console scripts; /ingest-data runs them alongside the AHDB scan
```

Latest snapshot wins per section; re-running is idempotent. A character contributes
its open auctions only after it logs in under the v5+ addon and opens the Auction
House (the owner list is only readable then); its equipped gear lands on the next
login under the v6 addon (gear is always readable — no window needed).
