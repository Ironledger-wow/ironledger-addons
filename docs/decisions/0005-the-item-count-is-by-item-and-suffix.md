# 0005. The item count is by item and suffix, and a copy with no link joins its item

- **Status:** Accepted
- **Date:** 2026-12-15
- **Deciders:** the operator (2026-12-15, on counting by item and suffix only, with a copy that has no link
  joining its item: "yes"; on this ADR: "yes"), Claude Code
- **Amends:** ADR 0003 D1; replaces ADR 0004 D1
- **Issue:** #46

## Context

ADR 0003 counts the summary's items by the client's item key: item ID, item level and suffix. ADR 0004 lets a
copy whose level isn't read join the copies of its item and suffix. Release v0.1.4 counted the scan of
2026-12-15 22:35 (333,561 listings) twice:

| When | Items |
|---|---|
| right after the scan | 30,414 |
| the same scan after a `/reload` | 26,786 |
| by item and suffix only, a copy with no link joining its item | 25,307 |

Two things make the count wrong:

- **The level read is the seller's, not the auction house's.** A fresh scan keeps each copy's own link, and
  the link-level field holds the level of the character who listed it. For an item whose level scales,
  `C_Item.GetDetailedItemLevelInfo` follows that field, so copies the auction house shows as one row read
  different levels and count apart. After a `/reload` each v4key keeps one link (the v4key drops the link
  level), which is why the count falls. Even then the level read isn't the auction house's: the operator found
  "Medicine Staff of Fire Protection" at item level 14 in the auction house, while both its links answer 19.
- **A copy with no link counts twice.** A row read before the client loaded its item has no link and is saved
  under the bare item ID. That scan holds 19,627 such listings, of 1,479 item IDs, and every one of those item
  IDs also has linked copies. ADR 0003 and 0004 count the copy with no link by its item ID, beside its item's
  linked copies.

Asked in game after the `/reload`, no item ID had copies at more than one level, and every bonus ID was in
`Ironledger_MarketBonusSuffix`.

## Options Considered

### Option A: count by item ID and suffix only
- Pros: what the scan holds says it: item ID and suffix are read from the link alone, the same for every copy
  and every pass, fresh or after a `/reload`. No level is asked for, so nothing depends on what the client has
  loaded.
- Cons: an item that comes at two fixed levels with one suffix would count once where the auction house shows
  two rows. Nothing seen in the scans so far does this.

### Option B: keep the level, read from a link with the link-level field cleared
- Pros: keeps ADR 0003's key in its three parts.
- Cons: the level read still isn't the auction house's (the staff answers 19 where the auction house shows 14),
  and it still depends on what the client has loaded.

## Decision

Option A.

- **D1. The summary's item count is the number of distinct item IDs and suffixes with at least one listing**
  (amends ADR 0003 D1; replaces ADR 0004 D1). The suffix is the one the link's bonus IDs name (Ironledger ADR
  0607 D1), 0 with no bonus IDs. The item level is not part of the count.
- **D2. A copy whose suffix can't be read counts by its item ID and bonus IDs**, as ADR 0004 D2 says.
- **D3. A copy with no link joins its item ID's linked copies.** It counts as one item only when no listing
  of that item ID has a link.
- **D4. The count stays in the one pass** (ADR 0003 D3): the pass notes the item IDs with a link and those
  with a copy that has none, and adds the second that aren't in the first when it ends.
- **D5. The flips board's rows are unchanged here.** They are Ironledger ADR 0607's, keyed by the same level.
  Whether a fresh scan splits one auction house row into several flip rows is checked in game first; any
  change to the rows is its own decision (#46).

## Consequences

- **Positive:** the count is the same fresh and after a `/reload`: 25,307 for the 22:35 scan. It no longer
  calls `C_Item.GetDetailedItemLevelInfo` for each link.
- **Negative / cost:** an item at two fixed levels with one suffix would count once.

## Implementation impact

- **Repositories:** `ironledger-addons` only:
  - `addons/Ironledger_Market/Features/AuctionFlipper.lua`: `itemCountKey` keys by item ID and suffix, or by
    item ID and bonus IDs when the suffix can't be read, and reads no level; the summary pass keeps the item
    IDs of copies with no link apart and adds those with no linked copy at its end (D4);
  - specs:
    - copies of one item and suffix at different levels count as one item (D1);
    - a copy with no link joins a linked copy of its item ID (D3);
    - a copy with no link counts once when its item ID has no linked copy (D3);
    - ADR 0003's and ADR 0004's specs that counted levels apart, or a copy with no link apart, are migrated.
- **Reference documents:** ADR 0003's status reads "D1 amended by ADR 0005", ADR 0004's "D1 replaced by ADR
  0005", and the index lists 0005.
