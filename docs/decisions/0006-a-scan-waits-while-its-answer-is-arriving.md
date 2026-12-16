# 0006. A scan waits while its answer is arriving

- **Status:** Accepted
- **Date:** 2026-12-16
- **Deciders:** the operator (2026-12-16, on waiting while rows keep arriving: "yes"; on this ADR: "Accept"), Claude Code
- **Amends:** Ironledger ADR 0475 D1
- **Issue:** #55

## Context

Ironledger ADR 0475 D1 waits `REQUEST_TIMEOUT_SECONDS`, 60 seconds from the send, for a scan's answer, then
abandons the request and shows "No answer"; an answer that lands with nothing outstanding is never read
(Ironledger ADR 0323 R2). On 2026-12-16 every scan ended in "No answer". Measured in game, with watchers on
`C_AuctionHouse.ReplicateItems`, `REPLICATE_ITEM_LIST_UPDATE` and `C_AuctionHouse.GetNumReplicateItems()`
every 5 seconds:

| Time | What |
|---|---|
| 08:57:33 | the automatic scan sends `ReplicateItems`; the client held the last answer's 221,561 rows |
| 08:57:38 | 18,432 rows: the count starts again from the new answer |
| 08:57:38 to 08:58:33 | the rows arrive at about 3,700 a second, up to 220,160 |
| 08:58:34 | `REPLICATE_ITEM_LIST_UPDATE` fires with all 222,615 rows: 61 seconds after the send |

Only the wait for the answer's event is timed. Once it arrives, reading the rows in batches can take as long
again, and the "Scanning, Ns" label keeps counting through it, so scans that showed 120 seconds before landing
were ones whose event came inside 60 seconds.

The server answers every scan. The realm's auction house has grown until its answer takes longer than the
addon waits, so the addon stops waiting a second before the answer ends and drops it. The answer's length
grows with the auction house, so any fixed wait from the send fails again later.

## Options Considered

### Option A: wait while the rows keep arriving
The 60 seconds count from the send or from the last change in `GetNumReplicateItems()`, whichever is later.
- **Pro:** follows the server, however large the auction house grows; a request with no answer at all still
  ends at 60 seconds, as now.
- **Con:** reads one more client call each second while a request is outstanding.

### Option B: a longer fixed wait
For example 180 seconds from the send.
- **Pro:** one constant changes.
- **Con:** fails again when the answer outgrows it; a request with no answer shows "No answer" three times
  later than now.

## Decision

Option A.

- **D1.** While a request is outstanding and its answer is not being read, the addon notes
  `C_AuctionHouse.GetNumReplicateItems()` each time it checks the request (the 1-second ticker and the
  existing checks). Any change from the last value noted, up or down, is progress: the count falls when a
  new answer starts replacing the last one.
- **D2.** The request is abandoned, and "No answer" shown, when `REQUEST_TIMEOUT_SECONDS` (60) have passed
  since the later of the send and the last progress. A request whose count never changes ends 60 seconds
  after its send, as under ADR 0475 D1.
- **D3.** A request is abandoned 600 seconds after its send even while rows keep arriving, so a request can
  never stay outstanding into the next 15-minute slot (Ironledger ADR 0388 D2).
- **D4.** Nothing else changes: the "Scanning, Ns" label still counts from the send, the anchor still moves
  at the send (ADR 0475 D2), and once `REPLICATE_ITEM_LIST_UPDATE` arrives the read is on no clock.

## Consequences

- Scans land again on this realm, at today's size and larger.
- A scan with no answer reads the same as today.
- Specs: an answer whose rows keep arriving past 60 seconds is read and recorded; a request whose count never
  changes ends at 60 seconds; one whose rows stop arriving ends 60 seconds after the last change; one still
  receiving rows at 600 seconds ends then.
