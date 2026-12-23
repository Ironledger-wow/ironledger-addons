# addons/: the first-party WoW addons

Lua addons for the World of Warcraft: Forever client (Ironledger ADR 0031), each named
`Ironledger_<Something>` (Ironledger ADR 0716); every addon is free and readable (Ironledger ADRs 0662,
0663). A map, under the same rule as the root [`CLAUDE.md`](../CLAUDE.md) (Ironledger ADR 0728): rules
live in the documents linked here. The ADR numbers below are `ironledger`'s.

## What is here

| Addon | What it does | Governing ADRs |
|---|---|---|
| `Ironledger_Capture/` | Snapshots each character's state and ledgers into account-wide SavedVariables; one module per facet, ingested by `ironledger`'s `ingest/capture/` | 0036, then each facet's own ADR |
| `Ironledger_Market/` | The market-data foundation: scans the realm's auction house with `ReplicateItems` into `Ironledger_MarketDB` in AHDB's record shape, read by `ironledger`'s `ingest.market.ahdb`. `Features/AuctionFlipper` is the execution part, and only a feature module may call a purchase API | 0323, 0291, 0305, this repository's 0012 |
| `Ironledger_Walk/` | What the game is at a build: walks of item tooltips, Legacy trees, challenges and items | 0377, 0382 |
| `Ironledger_Loadouts/` | Keeps each character's macros so another character can load them | 0417 |
| `Ironledger_Professions/` | A window that follows a fixed profession route from 1 to 300, with progress, each recipe coloured at the current skill, and a shopping list netted against every character's bags and bank | 0639, 0688, this repository's 0010 and 0011 |
| `Ironledger_ProbeKit/` | Read-only listener for the in-game tests still pending, with a window listing them, and the home of every measuring tool (the XP-buff and encounter recorders, and the quest-load probe that `/questprobe` runs); dev-only, never in a release (this repository's ADR 0008) | 0710 |
| `Libs/` | Shared libraries (LibStub, LibMinimapButton, LibCaptureTooltip, LibCharacterState) | |

Each addon's `.toc` names what it saves; some carry a `README.md`.

## Where to look

- **How the addons reach the game** (the desktop app installs a release; its Developer mode's "Link dev
  build" links a checkout; never a hand-made link or copy): [`README.md`](../README.md#develop-them).
- **Tests:** Lua specs are pytest, booting the real addon under a mock client in
  `tests/wow_addon_harness.py`: [`README.md`](../README.md#test-it). A spec that also ingests what the
  addon saved is `ironledger`'s (PLAT-0006 D1).
- **What each facet captures, on which trigger, into which table:** `ironledger`'s
  `docs/architecture/data_sources.yaml`, changed first, with the ingest (PLAT-0005 D3).
- **Rules for addons** (buttons not key bindings, free and readable, no capture that needs a window
  opened, first-party actions recorded when they happen, read the client's own UI code first, driving
  the client to look only): `ironledger`'s `docs/reference/ground-rules.md`.
- **Schema version caveats** of captured rows: `ironledger`'s `docs/reference/data-caveats.md`.
- **What still needs an in-game check:** `ironledger`'s `docs/reference/in-game-test-matrix.md`.
