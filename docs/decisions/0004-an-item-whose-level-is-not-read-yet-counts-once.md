# 0004. An item whose level isn't read yet counts once in the item count

- **Status:** Accepted; D1 replaced by [ADR 0005](0005-the-item-count-is-by-item-and-suffix.md)
- **Date:** 2026-12-15
- **Deciders:** the operator (2026-12-15, after the summary read 33,824 items: "Yes change ADR 0003 D2 for
  the count"; on this ADR: "accept"), Claude Code
- **Amends:** ADR 0003 D2
- **Issue:** #43

## Context

ADR 0003 counts the summary's items by the client's item key: item ID, item level and suffix. Its D2 counts a
listing whose key can't be read "by its link up to its bonus IDs".

The first scan after it, recorded 2026-12-15 21:44, gave "337,886 listings, 33,824 items". Counted from the
same scan in the database:

| Counted by | Count |
|---|---|
| every v4key (the record's `itemsCount`) | 39,178 |
| the summary, ADR 0003 | 33,824 |
| item ID and suffix, the level set aside | about 27,300 |

Every bonus ID in that scan is in `Ironledger_MarketBonusSuffix`, so every suffix was read. The keys that went
unread were the ones whose level the client didn't know yet: `C_Item.GetDetailedItemLevelInfo` answers nil for
an item it hasn't loaded. D2 then counted each of those copies by its link up to its bonus IDs. That part of the
link still holds fields that differ from copy to copy and that the client's key doesn't use: the link level, the
spec, the modifier mask and the item context.

In game, the operator searched for "Medicine Staff of Fire Protection". The auction house shows one row at
item level 14, with 6 available. The scan holds it under 3 v4keys:

- `item:4575::::::::1:1489:::1:12741`
- `item:4575::::::::1:1489:::1:12741:1:28:5254`
- `item:4575::::::::1:1489::1:1:12741:1:28:5240` (the item context is set)

D2 counts the first two as one item and the third as another, so one row counted as two.

## Options Considered

### Option A: a copy with no level joins the copies of its item ID and suffix
- Pros: the count reads the parts of the key it does know (item ID and suffix) and doesn't guess at the level.
  The Medicine Staff counts once. A copy whose level isn't read only adds to the count when no copy of the same
  item and suffix has been counted.
- Cons: two levels of one item and suffix, both unread, count as one until the client loads the item. The count
  can then be slightly low, where today it's high.

### Option B: keep D2, with the per-copy fields of the link set aside
- Pros: a text rule on the link, as today.
- Cons: copies at one level would still count apart whenever their links differ in any other field; it doesn't
  read the client's key, it approximates it again.

### Option C: ask the client to load each unread item and count it on the next pass
- Pros: the count would come to the client's own key every time.
- Cons: the pass would need a second walk or a deferred count (against Ironledger ADR 0323 R6 and ADR 0003 D3),
  and the summary would change on its own after it's shown. It can be added later, on top of A.

## Decision

Option A. ADR 0003 D2 is replaced by D1 to D3 below; ADR 0003 D1, D3 and D4 stand.

- **D1. A listing whose suffix is read and whose level isn't counts under its item ID and suffix.** It counts as
  one item only when no listing of the same item ID and suffix has a read level in the same pass. Otherwise it
  is one of the copies already counted. All copies of one item ID and suffix with no read level count as one
  item between them.
- **D2. A listing whose suffix can't be read** (a bonus ID not in `Ironledger_MarketBonusSuffix`, or bonus IDs
  that name two suffixes) **counts by its item ID and its bonus IDs**, with the rest of the link set aside: the
  link level, the spec, the modifier mask, the item context and the modifier pairs. A listing with no link
  counts by its item ID, as in ADR 0003.
- **D3. The count stays in the one pass** (ADR 0003 D3). The pass tallies the read keys and the item ID and
  suffix of each listing with no read level, and adds the second to the first once, when the pass ends.

## Consequences

- **Positive:** a copy no longer counts apart from the others of its row because of a field the auction house
  doesn't group by. For the 21:44 scan the count falls from 33,824 to about 27,300 or a little more: one per
  item ID and suffix, plus one for each further level the client has read.
- **Negative / cost:** an item with two levels of one suffix counts once while neither level is read, so the
  count can be slightly low until the client loads the item. It can still change a little between two passes
  over the same scan, as ADR 0003 said.

## Implementation impact

- **Repositories:** `ironledger-addons` only:
  - `addons/Ironledger_Market/Features/AuctionFlipper.lua`: `itemCountKey` tells a read key, an unread level
    (by item ID and suffix) and an unread suffix (by item ID and bonus IDs) apart; the summary pass keeps the
    unread item-and-suffix pairs apart and adds those with no read key at its end (D3);
  - specs:
    - copies whose level isn't read and whose links differ in the item context count as one item (D1);
    - a copy whose level isn't read joins a read copy of the same item ID and suffix (D1);
    - a copy whose level isn't read counts on its own when no copy of its suffix is read (D1);
    - copies with an unmapped bonus ID whose links differ in the item context count as one item (D2);
    - ADR 0003's spec "an unread key counts by its link up to its bonus IDs" is migrated to D2.
- **Reference documents:** ADR 0003's status reads "Accepted; D2 amended by ADR 0004", and the index lists 0004.
