# 0007. A row request with no answer is sent once more

- **Status:** Accepted
- **Date:** 2026-12-16
- **Deciders:** the operator (2026-12-16, on issue #58: "Yes, move forward with 58"; on the wait:
  "don't wait for the scan to drop, just assume after 2-3 seconds it is failing, usually the clicks
  update within 1 second"; on this ADR: "accept"), Claude Code
- **Amends:** Ironledger ADR 0477 D1 and D4
- **Issue:** #58

## Context

A click on a Vendor Flips row sends the row's first request: a browse for its name, or, for a known
commodity, the item search itself (Ironledger ADRs 0613 D4 and 0621 D1). Ironledger ADR 0477 D1 drops a
request with no answer 10 seconds after its send ("No answer from the auction house. Click the row
again."). While it waits, a further click on the same row does nothing; a click on another row replaces
it (Ironledger ADR 0613 D6: the newest click wins).

The first click after a scan has long filled nothing. Measured in game on 2026-12-16, after a scan on
v0.1.6:

| Time | What |
|---|---|
| 09:45:27 | the scan's answer lands |
| 09:45:38 | one browse answer and one item search answer, with no request from the addon |
| 09:46:12 to 13 | the click on a commodity row; the throttle reports ready; `SendSearchQuery` is sent |
| after | no answer to that search; "No answer" 10 seconds later |

A second click on the same row, once "No answer" showed, filled the pane at once. So the request the
server drops is the first one after a scan, not the row or the item, and sending it again is answered.
Why the server drops it is not measured. Players work around it with three clicks: another row, which
replaces the stuck request, then the first row again.

## Options Considered

### Option A: send an unanswered request once more, and let a same-row click start the row again
- **Pro:** the first click after a scan fills the pane without another click; a click on the waiting row
  does what a click on another row already does.
- **Con:** a first click after a scan takes about 4 seconds to fill, not 1.

### Option B: only let a same-row click start the row again
- **Pro:** one rule changes; the player's second click is answered at once.
- **Con:** the first click still fills nothing; the player must know to click again.

### Option C: send nothing for a while after a scan
- **Con:** the drop was 45 seconds after the scan landed, so the wait has no measured length.

## Decision

Option A.

- **D1. A row request with no answer 3 seconds after its send is sent once more**, the same request for
  the same row, through the throttle as any request is (sent when it is ready, otherwise queued,
  Ironledger ADR 0322 R8). An answer usually comes within a second, so 3 seconds without one is taken as
  dropped. The resend has 0477 D1's 10 seconds; only when it too has no answer does 0477 D1's drop happen
  and "No answer" show. This holds for each request of a lookup (browse, next page, search), and each
  request of a lookup gets one resend. Both deadlines are inclusive, as 0477 D1's is. While a scan
  runs nothing is sent for a row (Ironledger ADR 0619), so a request due its resend then is not sent
  again; it waits the resend's 10 seconds all the same.
- **D2. A click on the row whose lookup is waiting starts that row again**, as a click on another row does
  (Ironledger ADR 0613 D6): the waiting request is abandoned and the row's first request is sent, with its
  own resend under D1. This replaces 0477 D4's "a click during an in-flight search is still refused" for
  the same row.
- **D3. Nothing else changes.** An answer is read whether it answers the first send or the resend; both
  ask the same thing for the same row. 0477 D2 and D3 stand: an answer after the drop is ignored, and
  closing the auction house drops the lookup.

## Consequences

- The first click after a scan fills the pane by itself, about 3 seconds late.
- A player who clicks the waiting row again is answered at once.
- A request the server never answers shows "No answer" after 13 seconds, not 10.
- An answer slower than 3 seconds to the first send costs one needless resend; whichever answer comes
  first is read.
- Specs: an unanswered request is sent once more at 3 seconds and its answer read; an unanswered resend
  drops 10 seconds after it with "No answer"; a resend while the throttle is not ready queues; a same-row
  click while a request waits sends the row's first request again; Ironledger ADR 0477's specs that drop
  at 10 seconds move to 13.
