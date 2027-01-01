# 0008. Measuring tools stay out of a release

- **Status:** Superseded by PLAT-0039: the measuring tools are in `ironledger-game-data`, and no addon here is
  dev-only (#113)
- **Date:** 2026-12-16
- **Deciders:** the operator (2026-12-16, on issue #49: "sure lets do 49"; on this ADR: "acept"), Claude Code
- **Amends:** PLAT-0012 D4 (what the release zip holds)
- **Issue:** #49

## Context

Every release zip holds every addon in `addons/`, and some of them are tools for measuring the client,
not features for a player:

- **`Ironledger_ProbeKit`** (Ironledger ADR 0710) records only for decisions still Proposed: 0378 (an
  honorable kill), 0402 (currency changes), 0464 (the Hardcore pool) and 0736 (a merchant's stock). Its
  "Pending tests" window opens itself at login and lists six tests, all for Proposed decisions.
- **Two recorders in `Ironledger_Capture`:** `XpBuffProbe.lua` (Ironledger ADR 0588) and `EncounterProbe.lua`
  (Ironledger ADR 0709). They are marked TEMPORARY, to be removed when their decision is built, and write
  `Ironledger_CaptureDB.probes`.

Nothing in `ironledger` or the desktop app reads `Ironledger_ProbeKitDB` or `Ironledger_CaptureDB.probes`:
the operator reads them by hand.

The six decisions still need their readings, so the tools must still reach the operator's game. A dev
build (`ironledger-addons install` from a checkout, or the desktop app's Install dev build) and a release
(the zip `ironledger-addons build` makes, which the desktop app installs) are already two paths.

## Options Considered

### Option A: a measuring tool is a dev-only addon, and only a dev build installs it
An addon whose `.toc` carries `## X-Ironledger-Dev: true` is left out of the release zip. The two recorders
move from `Ironledger_Capture` into `Ironledger_ProbeKit`, so every measuring tool lives in the one dev-only
addon.
- **Pro:** one rule, on whole addons; `Ironledger_Capture` holds only what it captures; a new measuring tool
  has one place to go.
- **Con:** the recorders' readings move from `Ironledger_CaptureDB.probes` to `Ironledger_ProbeKitDB`; the
  readings already taken stay where they are.

### Option B: mark single files as dev-only
The recorders stay in `Ironledger_Capture`; the build drops marked files and their `.toc` lines.
- **Con:** the build edits a `.toc`'s file list, and a dropped file another file calls breaks only in a
  release.

### Option C: remove the tools now
- **Con:** the six decisions lose their way to a reading.

## Decision

Option A.

- **D1. A dev-only addon carries `## X-Ironledger-Dev: true` in its root `.toc`.** `Ironledger_ProbeKit` is
  the one dev-only addon, and every tool that measures the client for a decision not yet built lives in it.
- **D2. The release zip leaves out every dev-only addon** (amends PLAT-0012 D4). `ironledger-addons build`
  leaves them out when it makes a release; `ironledger-addons install` from a checkout, a dev build,
  installs them as now.

  *Amended by PLAT-0023 (2026-12-17):* `ironledger-addons install` is gone; the desktop app is the one
  installer. A dev build still holds every dev-only addon: the app's "Link dev build" links them from a
  checkout (D6), and the dev builds CI publishes are built with them (D5). Only a release zip leaves them
  out.
- **D3. `XpBuffProbe` and `EncounterProbe` move into `Ironledger_ProbeKit`**, recording what they record now
  into `Ironledger_ProbeKitDB.probes.xpBuffs` and `.encounters`, with their specs. Each still goes when its
  decision is built or rejected.
- **D4. A spec pins the release zip's file list:** no dev-only addon, no file named `*Probe*.lua`, and
  `Ironledger_ProbeKit` absent.

## Consequences

- A player's release holds only the addons meant for players. Installing it removes an `Ironledger_ProbeKit`
  left by an earlier release, as the installer removes any `Ironledger_` addon a release does not hold
  (Ironledger ADR 0716). Its SavedVariables stay in `WTF/`, unread.
- The operator measures with a dev build. A release installed over it removes ProbeKit until the next dev
  build.
- `Ironledger_Capture` loses two files; its version goes up.
- The desktop app's copy of the installer's rules (desktop ADR 0001 D3.4) needs no change: it installs what
  the zip holds.
