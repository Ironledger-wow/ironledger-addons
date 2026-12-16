# 0002. The next scan waits 15 minutes from the last answer, not the last send

- **Status:** Accepted
- **Date:** 2026-12-15
- **Deciders:** the operator (2026-12-15, after an automatic scan 15 minutes from a send went unanswered: "we
  need to ensure we start scanning *after* the AH has responded. I don't care about a 1-2 minute window of
  potential missed time to scan when the risk is a much large 15+ minute window"; on this ADR: "Yes accept"), Claude Code
- **Amends:** Ironledger ADR 0475 D2 and D4
- **Issue:** #34

## Context

Ironledger ADR 0475 D2 counts the 15 minutes the server allows between `ReplicateItems` calls from our send.
The anchor (`Ironledger_MarketDB.scanAnchor[realmId]`) is written at every send, and the automatic attempt is
due at anchor + 900 s. That choice followed Auctionator and AHDB, which both count from their last send. AHDB
also allows one immediate retry after an unanswered request.

On 2026-12-15, with release v0.1.3:

- a scan sent at about 20:25 was answered and recorded at 20:27:24, after a read of about two minutes;
- the automatic attempt at about 20:40, 900 s after that send, got no answer;
- the window then counted down to about 20:55, so there was a 30-minute gap between scans. In v0.1.3 the
  failure was silent (ADR 0001 D2 makes it show "No answer").

The server's 15 minutes evidently do not start at our send. They start at its answer, or later, as it
delivers that answer. A send at exactly 900 s from our own send is early, and when the server refuses it, the
refused send costs 15 more minutes. Waiting a minute or two longer costs almost nothing beside that.

What the client sees:

- **the send**, `C_AuctionHouse.ReplicateItems()`;
- **the answer**, `REPLICATE_ITEM_LIST_UPDATE`, after which the rows can be read;
- **the end of the read**, when the scan is recorded (Ironledger ADR 0475 D1: a read of 333,382 rows took about
  two minutes).

## Options Considered

### Option A: from the answer's arrival
- Pros: the earliest moment that is surely after the server's own.
- Cons: the read that follows still asks the server for item data. We do not know that the server's clock is
  not still running while the answer is delivered.

### Option B: from the end of the read, when the scan is recorded
- Pros: the latest moment the client knows of. Nothing about the scan is still happening, and "after the last
  scan" means exactly that.
- Cons: the next scan comes about two minutes later than under A, the window the operator accepted.

### Option C: from the send, plus a fixed margin
- Pros: no change to when the anchor is written.
- Cons: the margin is a guess, and a long read can outlast it.

## Decision

Option B.

- **D1. A recorded scan moves the anchor to when it was recorded.** When a requested scan is recorded at the end
  of its read, `scanAnchor[realmId]` is set to that time (the scan's `ts`). The next automatic attempt is due 900 s
  after it. The countdown "Next scan in" counts to it (amends Ironledger ADR 0475 D4).
- **D2. A send still writes the anchor** (Ironledger ADR 0475 D2, unchanged). An unanswered send therefore
  waits 900 s from itself, and an answered one is moved forward by D1 when its scan is recorded.
- **D3. A press inside the 15 minutes is measured the same way.** ADR 0001 D1's warning ("Sent 4m after the last
  scan, inside the server's 15 minutes") compares the press with the anchor it replaces. That is now the last
  scan recorded, or the last unanswered send.

## Consequences

- **Positive:** an automatic attempt is never sent while the server is still inside its 15 minutes from the
  last answer. A long read no longer eats into the wait.
- **Negative / cost:** scans come about 15 minutes plus the length of the read apart, not 15 minutes. That's
  about 17 minutes at today's auction house size.

## Implementation impact

- **Repositories:** `ironledger-addons` only:
  - `addons/Ironledger_Market/Ironledger_Market.lua`: where a scan is recorded, write the anchor;
  - specs:
    - the countdown after a long read counts from the read's end;
    - an unanswered send still counts from the send;
    - the early-press warning measures from the recorded scan.
- **Reference documents:** none. The specs that pin "countdown measured from send, not finish" (Ironledger ADR
  0475) are migrated to this ADR.
