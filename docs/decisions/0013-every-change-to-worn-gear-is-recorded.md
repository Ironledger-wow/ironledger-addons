# 0013. Every change to worn gear is recorded

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** the operator (2026-12-22, in chat, accepting it as proposed), Claude Code
- **Amends:** Ironledger ADR 0049 (when `gear` is read)
- **Issue:** #109, for Ironledger-wow/ironledger#105

## Context

`Ironledger_Capture`'s `gear` section holds what a character wears now (Ironledger ADR 0049). Each read
replaces the last, so nothing can say when an item was replaced or enchanted. A player wants that history,
and so does the daily play journal.

`gear` is read at login and on `PLAYER_EQUIPMENT_CHANGED`. Whether the client fires that event for an enchant
on a worn item is unmeasured. The client's own character window also redraws on the player's
`UNIT_INVENTORY_CHANGED`.

An item's link also changes when the item doesn't. Of the worn items two copies of the operator's data
share, 24 differed only in the link's level field, which follows the character.

Item swaps made before this ships can partly be rebuilt, from the item ids `durabilityLog` keeps for the slots
that have durability. Enchants, rings, necklaces, trinkets and cloaks can't, so the capture ships before the
page that shows it.

## Options Considered

- **A. Compute the differences at ingest.** It needs no addon change, but it misses everything between two
  ingests and gives no time for what it finds.
- **B. Record the client's events.** Each has its time, but a change made while the addon is off is missed,
  and an enchant is recorded only if its event is the one assumed.
- **C. Compare settled reads in the game (chosen).** An event only says when to read, so any event will do,
  and the first read of a session finds what changed while the addon was off.

## Decision

Option C.

- **D1. A change** is a worn slot whose item, enchant, gems, suffix, bonuses or item GUID differ from the
  last read, or a slot that fills or empties. The link's level and spec fields are ignored. Durability and
  temporary weapon enchants aren't changes: `durabilityLog` has the first, and the second aren't in the link.
- **D2. The reads.** Slots 1 to 19 are read one second after `PLAYER_EQUIPMENT_CHANGED` or the player's
  `UNIT_INVENTORY_CHANGED`, and six seconds after a session enters the world. There is no read at logout.
  A slot is empty only when its item id is nil too. An incomplete link is never recorded: the slot keeps its
  last reading and is read again when item info arrives. The same read refreshes `gear`.
- **D3. The row.** `gearLog` gets one row per changed slot, `{ts, slot, old, new, after}`. `old` and `new`
  each hold the whole link and, where the client gives it, the item's GUID; an empty slot is absent. `after`
  is there only on a slot's first reading of a session: the change happened between `after` and `ts`.
- **D4. The baseline.** `gearLogState` holds the last read, and `since`, when recording began. A character's
  first read writes no rows.
- **D5. Nothing is filtered.** Set swaps and an item tried on for a moment are recorded. What to hide is the
  reader's choice.
- **D6. The bound.** `gearLog` keeps the newest 2,000 rows per character.

## Consequences

- Enchants, armor kits and jewellery get a history, with times.
- A change undone within a second is lost, and several changes to a slot while the addon is off read as one.
- A character with a full log adds about 800 KB to the SavedVariables file, and an unchanged one about 3 KB
  (measured 2026-12-22: 402 bytes a row, with the operator's own links). The busiest day in
  `durabilityLog` had 16 swaps, so a full log takes months.
- A renamed or transferred character starts a new baseline under its new name.

## Implementation impact

- **ironledger-addons** (this repository): `addons/Ironledger_Capture/GearLedger.lua`, its `.toc` and
  `README.md`, and schema version 134. Specs: `tests/addons/capture/test_gear_ledger_0013.py`.
- **ironledger**: stores and shows the rows, by an ADR of its own (PLAT-0005 D3).
