# 0001. The scan window says when the server will not answer

- **Status:** Accepted
- **Date:** 2026-12-15
- **Deciders:** the operator (2026-12-15, after two scans got no answer: a pressed scan inside the 15
  minutes "Keep it, allow early tries", with a warning; a failed automatic scan "Yes, say it"; on this ADR:
  "Yes", then the warning's wording "Inside 15 minutes"), Claude Code
- **Amends:** Ironledger ADR 0475 D3 and R5, Ironledger ADR 0388 D4
- **Issue:** #31

## Context

The server answers one `ReplicateItems` call per 15 minutes (Ironledger ADR 0388 D2, measured in game).
The scanner sends its automatic attempt when the auction house opens and at the last send + 15 minutes,
and it times that from the last send, answered or not (Ironledger ADR 0475 D2). A press of **Scan** sends
whenever no request is outstanding, inside the 15 minutes too (Ironledger ADRs 0455 D2 and 0475 D3): a
press is the operator's own decision to try.

On 2026-12-15 the operator opened the auction house and the automatic scan got no answer. As Ironledger
ADR 0388 D4 decided, the window said nothing: an abandoned automatic attempt is never "No answer". The
operator then pressed Scan, inside the 15 minutes of that send. The server did not answer, and after 60
seconds the window read "The auction house did not answer. It refuses scans sent too soon after the last
one; try again in...", cut off at the window's edge. A later scan, sent at the 15-minute mark, landed: 322,141
listings.

So the scan itself works. What failed is what the window says:
- a failed automatic scan is silent;
- a press inside the 15 minutes is sent with no word that the server will likely refuse it;
- the refusal's wording is too long for its line and says "a few minutes" where the window knows the time.

## Decision

- **D1. A press inside the 15 minutes still sends, and says first that the server may not answer.**
  Amends Ironledger ADR 0475 D3.
  - The press sends as today, and moves the anchor (Ironledger ADR 0475 D2).
  - While it waits for the answer, the summary line reads "Sent 4m after the last scan, inside the
    server's 15 minutes. It may not answer." The time is the press's send time minus the anchor it
    replaced, in the window's own age format.
  - A press with no anchor, or at or after anchor + 15 minutes, reads as today.
  - The `/market scan` command is the same request and prints the same sentence in chat.
- **D2. A failed automatic scan says so.** Amends Ironledger ADR 0388 D4.
  - It shows the same red "No answer" state as a press, after the same 60 seconds (Ironledger ADR 0475
    D1).
  - The automatic send itself stays quiet, as before.
- **D3. One refusal sentence, for a press and an automatic scan, with the countdown and no cut-off.**
  Amends Ironledger ADR 0475 R5.
  - The summary line reads "No answer. The server answers one scan every 15 minutes. Next scan in
    11m 2s." The countdown is to the anchor + 15 minutes (Ironledger ADR 0388 R5's format) and ticks as
    the countdown does today.
  - Every summary sentence fits its line at the window's default width. In game on 2026-12-15 the line
    held 97 characters beside the "No answer" label before it was cut off. "Scanning, 101s" is wider, so a
    spec pins every sentence of D1 and D3, at its longest values, to 85 characters or fewer.
  - The red state stays until the next request, as today.

## Consequences

- **Positive:** the window says which scans the server will likely refuse, and when the next one goes;
  nothing fails in silence; the operator can still try early.
- **Negative / cost:** a press inside the 15 minutes still costs the next automatic scan its timing:
  the anchor moves to the press, so the next automatic attempt waits 15 minutes from it (Ironledger ADR
  0475 D2, unchanged).

## Implementation impact

- **Addons:** `addons/Ironledger_Market/Ironledger_Market.lua`:
  - the request state also gives the anchor the send replaced, so a press can say how long after it the
    send was;
  - `/market scan`'s chat line.

  `addons/Ironledger_Market/Features/AuctionFlipper.lua`:
  - `NO_ANSWER_SUMMARY` becomes D3's sentence with the countdown;
  - the abandoned automatic attempt sets the same red state as a press (D2);
  - the waiting sentence of D1.
- **Tests:** `tests/addons/market/auction_flipper/`. The specs that pin today's wording and the silent
  automatic abandon (`test_schedule_window.py`, `test_answer_wait_0475.py`, `test_scan_progress.py`) change
  to this decision's.
- **Docs:** `README.md` (the market scanner's lines, if any), and this folder's index.
