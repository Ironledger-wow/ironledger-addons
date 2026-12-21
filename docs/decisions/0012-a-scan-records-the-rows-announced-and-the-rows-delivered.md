# 0012. A scan records the rows its answer announced and the rows it delivered

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the operator (2026-12-21, in chat, choosing option C of #75: "the addon records
  `firstCount` (the rows announced at the event) and `count` (the rows actually delivered, with nil rows
  counted, not dropped). Skip `itemDBcount`, `newItems`, `missingSellers` and `testScan`"), Claude Code
- **Amends:** Ironledger ADR 0323 R11 (the listing count a scan reports and records)
- **Issue:** #75

## Context

`ironledger` rejects a corrupt auction scan at ingest under Ironledger ADR 0307, with two rules. D1
compares a scan's item count with the median of the realm's last accepted scans, so it can't judge a
realm's first scans. D1b rejects a scan whose `count / firstCount` is below 0.5. It needs no history, and
it's the rule meant for the cold start. ADR 0307 measured both on AHDB, whose `firstCount` is its own
expected count at the start of a sweep.

`Ironledger_Market` writes no `firstCount`, so D1b has never fired on a Forever scan. All 125 wowf
`ahdb_scan` rows hold NULL in the five columns of ADR 0307 D7.

The addon reads the replicate answer, not a browse sweep. It starts reading at the first
`REPLICATE_ITEM_LIST_UPDATE` after its own request, takes `GetNumReplicateItems()` at that moment as
the answer's size, and reads it in batches of 250 on later frames (Ironledger ADR 0323 R10). This
repository's ADR 0006 measured that a new replicate answer restarts the client's list: the count falls
and climbs again. If that happens mid-read, the rows past the new count come back with no item id.
Until now, such a row was dropped without being counted, and the record's `count` was the announced
size less the skipped rows. A read cut short then still claimed every row.

## Options Considered

- **A. Measure in game first** whether a browse query or another addon's replicate request can cut a
  read short, then choose. It leaves the cold start open until the test is done.
- **B. Declare that a Market scan can't be cut short**, and have `ironledger` record that D1b and the
  D7 columns don't apply. That's only true if A shows nothing can, and the cold start stays unjudged.
- **C. Record a real completeness check (chosen).** The answer's announced size and the rows actually
  delivered. A read cut short for any reason then fails D1b at ingest, with no history needed.

## Decision

Option C.

- **D1. `firstCount` is the rows the answer announced:** `GetNumReplicateItems()` as the answer's
  event lands, the number the read runs to.
- **D2. `count` is the rows actually recorded.** A row that comes back with no item id, in a batch or
  at the grace read of a row that was waiting on its item's data, is counted missing and never reaches
  `count`. A row whose item the client says doesn't exist is skipped as before (Ironledger ADR 0323
  R11). It is in `firstCount` and not in `count`, and it isn't missing.
- **D3. The finish line names the missing rows**, as `, <n> missing`, after the skipped and late
  clauses, only when there are any.
- **D4. The record writes none of `itemDBcount`, `newItems`, `missingSellers` and `testScan`.** No
  rule reads them, and none has a meaning on the replicate read that the rows above don't already
  give.

## Consequences

- A read cut short records `count / firstCount` well under 1, so `ironledger`'s D1b rejects it at
  ingest, on a realm's first scan too.
- A whole read records `count == firstCount`, less the rare skipped row.
- The scans already recorded keep no `firstCount`, so D1b doesn't judge them. Nothing can fill it
  afterwards.
- `ironledger` records what the two fields mean on a Market scan, in an ADR amending 0307 (PLAT-0005
  D3).

## Implementation impact

- **ironledger-addons** (this repository):
  - `addons/Ironledger_Market/Ironledger_Market.lua`: the read counts the recorded and missing rows,
    the record carries `firstCount` and the recorded `count`, and the finish line names the missing
    rows.
  - Specs: `tests/addons/market/test_first_count_0012.py`. The mid-read guard of
    `test_answer_wait_0475.py` now expects the rows it never got to be missing, and the record's key
    set in `test_listing_links_0607.py` gains `firstCount`.
- **ironledger**: an ADR amending 0307 (ironledger #202), and its docs. The ingest already reads
  `firstCount` from any scan record (`five_new_scan_fields`, `is_scan_rejected`).
