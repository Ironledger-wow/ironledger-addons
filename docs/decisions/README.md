# Decisions

This repository's own decisions, numbered from `ADR 0001`. The decisions that made it are `ironledger-platform`'s (PLAT-0005, which split it out; PLAT-0006, which specs are its
own; PLAT-0012, how it builds, installs, tests and releases), and the addons' design decisions made before
the split are `ironledger`'s, cited as "Ironledger ADR NNNN".

A decision about what the addons capture is made with `ironledger`, which ingests it (PLAT-0005 D3).

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-the-scan-window-says-when-the-server-will-not-answer.md) | The scan window says when the server will not answer: a press inside the 15 minutes is sent with a warning, a failed automatic scan shows "No answer", and the refusal sentence carries the countdown and fits its line | Accepted |
| [0002](0002-the-next-scan-waits-15-minutes-from-the-last-answer.md) | The next scan waits 15 minutes from when the last scan was recorded, not from its send; an unanswered send still waits 15 minutes from itself | Accepted |
| [0003](0003-the-item-count-groups-items-as-the-auction-house-does.md) | The Vendor Flips summary counts items as the auction house groups them (item ID, item level and suffix), not by base item ID or by v4key; the scan record's `itemsCount` is unchanged | Accepted; D1 amended by 0005, D2 amended by 0004 |
| [0004](0004-an-item-whose-level-is-not-read-yet-counts-once.md) | In the item count, a listing whose level isn't read yet joins the copies of its item ID and suffix, and one whose suffix can't be read counts by its item ID and bonus IDs | Accepted; D1 replaced by 0005 |
| [0005](0005-the-item-count-is-by-item-and-suffix.md) | The item count is by item ID and suffix, without the item level; a copy with no link joins its item's linked copies | Accepted |
| [0006](0006-a-scan-waits-while-its-answer-is-arriving.md) | A scan's request is abandoned 60 seconds after its send or after its answer's rows last changed, whichever is later, and at 600 seconds at most; amends Ironledger ADR 0475 D1 | Accepted |
| [0007](0007-a-row-request-with-no-answer-is-sent-once-more.md) | A Vendor Flips row request with no answer in 3 seconds is sent once more before "No answer" shows, and a click on the waiting row starts it again; amends Ironledger ADR 0477 D1 and D4 | Accepted |
| [0008](0008-measuring-tools-stay-out-of-a-release.md) | An addon marked `## X-Ironledger-Dev: true` is left out of the release zip and installed only by a dev build; `Ironledger_ProbeKit` is that addon, and the XP-buff and encounter recorders move into it from `Ironledger_Capture`; amends PLAT-0012 D4 | Accepted (amended by PLAT-0023) |
| [0009](0009-a-flip-margin-is-judged-per-unit.md) | A flip's margin is judged per unit: a commodity's tier is a unit price and a non-commodity's auction is one unit (measured 2026-12-16), so the one-unit judgement is exact; amends Ironledger ADR 0322 R6 | Accepted |
| [0010](0010-professions-follows-a-fixed-route.md) | Ironledger_Professions follows each profession's wow-professions guide as a fixed route, with both guides' alternatives shown, from a committed `Routes.lua` this repository renders from its own sources; progress from the client's skill and a shopping list net of every character's cached bags and bank; no prices, no planner, no dependency on Market or Capture; amends Ironledger ADRs 0639 and 0688 D5 | Accepted (D2.1, D2.2, D3.2 amended by 0011) |
| [0011](0011-the-professions-panes.md) | The Professions panes: the picker alone reads the rank or "(not trained)"; each step is coloured at the current skill, red below the recipe's minimum skill (exported as `min_skill`), starred when not learned, with no arrow and the recipe's spell tooltip on hover; the details show the recipe's and the product's icons with their tooltips, and up to five alternatives compactly with their details on hover, in a 300-high pane; the shopping list's items show their item tooltip; amends Ironledger ADR 0688 D1, D2, D4 and ADR 0010 D2.1, D2.2, D3.2 | Accepted |
