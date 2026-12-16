# 0003. The summary's item count groups items as the auction house does

- **Status:** Accepted; D1 amended by [ADR 0005](0005-the-item-count-is-by-item-and-suffix.md), D2 amended by [ADR 0004](0004-an-item-whose-level-is-not-read-yet-counts-once.md)
- **Date:** 2026-12-15
- **Deciders:** the operator (2026-12-15, after comparing the copies of one pattern in game: "let's group the
  as the auction house does it"; on this ADR: "i accept 0003"), Claude Code
- **Amends:** Ironledger ADR 0323 R6 (the summary line's item count)
- **Issue:** #39

## Context

The Vendor Flips summary line reads "333,382 listings, 7,387 items. ..." for the release scan of 2026-12-15
20:27. Ironledger ADR 0323 R6 counts an item as a base item ID with at least one listing. The same scan's
record says `itemsCount` 37,784, which is AHDB's count of its v4keys (`groupOrder`), and that is the number
`ironledger` ingests as `ahdb_scan.items_count`.

Neither number is what the auction house shows:

| Counted by | Count |
|---|---|
| base item ID (the summary today) | 7,387 |
| item with the link's `:1:28:` modifier set aside | 26,331 |
| every v4key (the record's `itemsCount`) | 37,784 |

- **Base item IDs merge different items.** "Crystal Sword of the Eagle" and "Crystal Sword of the Monkey" are
  one item ID with different random suffixes and different stats. The auction house shows them as two rows.
- **v4keys split one item.** A v4key keeps everything in the link, including the modifier pairs after the bonus
  IDs. 16,497 of the scan's keys end in one modifier of type 28 (`1:28:NNNN`), the only modifier type in the
  scan. "Pattern: Red Mageweave Vest" has 4 keys that differ only in that value. In game, the operator searched
  for it: the auction house shows one row of 42, and every copy's tooltip is the same.

The client groups by its own item key: item ID, item level, item suffix and battle pet species
(`C_AuctionHouse.MakeItemKey`). The flipper already reads that key from a listing's link: Ironledger ADR 0607
D1 and `variantKeyOf` in `Features/AuctionFlipper.lua`. They take the suffix from the bonus IDs and the level
from `C_Item.GetDetailedItemLevelInfo(link)`, and ignore the modifier pairs after the bonus IDs.

## Options Considered

### Option A: count the client's item keys
- Pros: the count is what the auction house shows: one per row of its search results. It reuses the key the
  flipper already uses for its rows and searches (Ironledger ADR 0607), so the two can't disagree.
- Cons: a link whose key the flipper can't read (a bonus ID not in `Ironledger_MarketBonusSuffix`, or no item
  level yet) needs a fallback.

### Option B: count v4keys with the modifier pairs removed
- Pros: a text rule on the link, with nothing to look up. It gives 26,331 for this scan.
- Cons: it only approximates the client. A modifier type that does change the item, or two bonus IDs that give
  one suffix, would count wrongly. It's a second item identity beside Ironledger ADR 0607's.

### Option C: count every v4key
- Pros: matches the record's `itemsCount` and `ahdb_scan.items_count`.
- Cons: counts one item several times, as the pattern above shows. The operator rejected it for that reason.

## Decision

Option A.

- **D1. The summary's item count is the number of distinct client item keys with at least one listing**
  (amends Ironledger ADR 0323 R6). A listing's key is Ironledger ADR 0607 D1's: its item ID, the item level
  `C_Item.GetDetailedItemLevelInfo` answers for its link, and the suffix its bonus IDs name. The listing count
  and the flip count are unchanged.
- **D2. A listing whose key can't be read counts by its link up to its bonus IDs.** That is the link without
  its modifier pairs, the part of it the client's key comes from. A listing with no link counts by its item ID.
  So an unread key counts at least once and never merges with another item ID.
- **D3. The count is made in the same pass as today** (Ironledger ADR 0323 R6: no second walk over the
  catalog), with the key of each distinct link read once per pass.
- **D4. The scan record is unchanged.** `itemsCount` stays AHDB's v4key count, which `ironledger` ingests as
  `ahdb_scan.items_count`. The summary and the record count different things, and the summary is the one the
  operator reads.

## Consequences

- **Positive:** the summary's item count matches the rows the auction house shows, about 26,000 at today's size,
  not 7,387.
- **Negative / cost:** the summary no longer matches the record's `itemsCount` or the web app's count, if the
  web app shows `items_count`. A key whose level the client doesn't know yet may count by its link until it does.
  The count can then shift slightly between two passes over the same scan.

## Implementation impact

- **Repositories:** `ironledger-addons` only:
  - `addons/Ironledger_Market/Features/AuctionFlipper.lua`: the pass that tallies `totalItems` counts distinct
    item keys (D1, D2), with a per-pass cache of the key of each link (D3);
  - specs:
    - two suffixes of one item ID count as two items;
    - two links differing only in a type-28 modifier count as one;
    - an unread key counts by its link up to its bonus IDs (a listing with no link, counted by its item
      ID, has no spec: the mock client answers every replicate row with a link);
    - the record's `itemsCount` is unchanged;
    - two summary specs whose boards hold two suffixes of one item ID are migrated from 2 items to 3
      (`test_variant_rows_0607.py`) and from 1 to 2 (`test_tab_0613.py`).
- **Reference documents:** none.
