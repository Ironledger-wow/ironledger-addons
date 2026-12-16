# Decisions

This repository's own decisions, numbered from `ADR 0001`. The decisions that made it are `ironledger-platform`'s (PLAT-0005, which split it out; PLAT-0006, which specs are its
own; PLAT-0012, how it builds, installs, tests and releases), and the addons' design decisions made before
the split are `ironledger`'s, cited as "Ironledger ADR NNNN".

A decision about what the addons capture is made with `ironledger`, which ingests it (PLAT-0005 D3).

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-the-scan-window-says-when-the-server-will-not-answer.md) | The scan window says when the server will not answer: a press inside the 15 minutes is sent with a warning, a failed automatic scan shows "No answer", and the refusal sentence carries the countdown and fits its line | Accepted |
| [0002](0002-the-next-scan-waits-15-minutes-from-the-last-answer.md) | The next scan waits 15 minutes from when the last scan was recorded, not from its send; an unanswered send still waits 15 minutes from itself | Accepted |
