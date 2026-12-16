# 0009. A flip's margin is judged per unit

- **Status:** Accepted
- **Date:** 2026-12-16
- **Deciders:** the operator (2026-12-16, merged PR #66 in answer to "Do you accept ADR 0009 as written?"), Claude Code
- **Amends:** Ironledger ADR 0322 R6 (what one auction of a stacking item holds)
- **Issue:** #51

## Context

Vendor Flips judges a live answer in one of two ways:

- **A commodity** answers price tiers. Each tier is judged per unit, the vendor price against the tier's
  unit price, and a buy takes units across tiers (Ironledger ADR 0322 D4b).
- **An item that is not a commodity** answers results, each a group of identical auctions. Each is
  judged on one unit: the result is a flip when one auction's buyout is below one unit's vendor price.
  Each auction in the group is then listed as a one-unit buy of its own.

Ironledger ADR 0322 R6 chose the one-unit judgement because how many units one auction of a stacking
non-commodity holds was not measured. That made the rule cautious: it could miss a stack sold below
vendor, never lose money on one. Issue #51 asked what a margin should be judged over instead: one unit,
the cheapest stack, or every copy below the vendor price.

The scan board reads `ReplicateItems`, which lists every auction with its own unit count, and already
judges each whole listing (the vendor price times the count, less the buyout).

### The measurement (2026-12-16, client build 71427)

ProbeKit's auction-stack recorder (#63) kept what the client answered while the operator searched
three stacking items, each listed in the scan as auctions of several sizes:

| Item | Stacks to | Answer | First tier | Scan, same morning |
|---|---|---|---|---|
| Lesser Healing Potion | 5 | commodity, 18 tiers | 1,784 units at 25c, 380 owners | 373 auctions of 1 to 15 units, 1,703 units, cheapest 25c a unit |
| Heavy Linen Bandage | 20 | commodity, 7 tiers | 5,663 units at 20c, 272 owners | 276 auctions of 4 to 20 units, 5,706 units, cheapest 20c a unit |
| Mutton Chop | 20 | commodity, 4 tiers | 774 units at 25c, 245 owners | 249 auctions of 1 to 9 units, 772 units, cheapest 25c a unit |

Every stacking item searched answered as a commodity, priced per unit. The two non-commodities measured
before (Greater Magic Wand and Minor Wizard Oil, Ironledger ADR 0322 R3 and R6) each stack to 1.

Across all 125 scans in the database, no item that stacks to 1 was ever listed with more than one unit.
The latest scan holds 105,652 listings of 1,374 stacking items, and none of them carries a suffix or
bonus IDs in its key.

## Options Considered

### Option A: judge per unit, as now, and record that it is exact
A commodity's tier is a unit price, and a non-commodity's auction is one unit, so the one-unit judgement
is the true margin of every buy the window can make.
- **Pro:** no change to what the window buys or shows; the rule rests on a measurement instead of
  caution.
- **Con:** an item that stacks and is not a commodity, none seen yet, would still be judged on one unit.

### Option B: match each live result to the scan listing with the same buyout
Gives a result its stack size from the scan.
- **Con:** solves a case the measurement did not find, and can pick the wrong size once the market has
  moved since the scan.

### Option C: judge every copy below the vendor price as one margin
- **Con:** already what a commodity buy does across tiers; for items, each auction is its own buy at
  its own buyout, so one summed margin would describe no single purchase.

## Decision

Option A.

- **D1. A commodity's margin is per unit**, the vendor price against each tier's unit price, as
  Ironledger ADR 0322 D4b has it.
- **D2. A non-commodity's auction is one unit**, so an item result is judged on one unit and each
  auction in its group is listed as a one-unit buy. The judgement is exact, not cautious.
- **D3. An item that stacks and is not a commodity keeps the one-unit judgement.** None has been seen.
  If one appears, the rule can miss a flip on it but never buy one at a loss.
- **D4. The board shows what it shows now.** Live rows show the margin per unit; scan rows show the
  margin of the whole listing. Both are the same buy measured two ways.
- **D5. The recorder goes when this is built.** The auction-stack recorder, its Pending tests entry
  and its spec are removed. The measurement is filed under `tests/client_profiles/measurements/`, and
  the flipper's comment that calls the stack size unmeasured is corrected.

## Consequences

- Ironledger ADR 0322 R6's open fact is closed: on Forever, a stacking item is a commodity, and a
  non-commodity's auction holds one unit.
- What the window buys does not change; #51's build is the removal and the corrected comment, with a
  spec that pins a non-commodity result being judged on one unit.
- Addons v0.2.0 can be released once it is built.
