# addons/: the first-party WoW addons

Lua addons for the World of Warcraft: Forever client (ADR 0031), each named `Ironledger_<Something>`
(ADR 0716); every addon is free and readable (ADRs 0662, 0663). A map, under the same rule as the root [`CLAUDE.md`](../CLAUDE.md) (ADR 0728): rules live in
the documents linked here.

## What is here

| Addon | What it does | Governing ADRs |
|---|---|---|
| `Ironledger_Capture/` | Snapshots each character's state and ledgers into account-wide SavedVariables; one module per facet, ingested by `backend/ironledger/ingest_*.py` | 0036, then each facet's own ADR |
| `Ironledger_Market/` | The market-data foundation: scans the realm's auction house with `ReplicateItems` into `Ironledger_MarketDB` in AHDB's record shape, read by `ingest.market.ahdb` (a `[[sources]]` block's `market` key in `config.toml` names the file). `Features/AuctionFlipper` is the execution part, and only a feature module may call a purchase API | 0323, 0291, 0305 |
| `Ironledger_Walk/` | What the game is at a build: walks of item tooltips, Legacy trees, challenges and items | 0377, 0382 |
| `Ironledger_Loadouts/` | Keeps each character's macros so another character can load them | 0417 |
| `Ironledger_Professions/` | A window that plans the character's profession route, priced from the latest scan | 0639, 0688 |
| `Ironledger_ProbeKit/` | Read-only listener for the in-game tests still pending, with a window listing them | 0710 |
| `Libs/` | Shared libraries (LibStub, LibMinimapButton, LibCaptureTooltip) | |

Each addon's `.toc` names what it saves; some carry a `README.md`.

## Where to look

- **How the addons reach the game** (`ironledger-addons install`, never a hand-made link or copy):
  [`docs/reference/driving-the-system.md`](../docs/reference/driving-the-system.md#install-the-addons-into-the-game).
- **What each facet captures, on which trigger, into which table:** add or change a row in
  [`docs/architecture/data_sources.yaml`](../docs/architecture/data_sources.yaml) first, never only the
  rendered `docs/DATA_SOURCES.md`.
- **Rules for addons** (buttons not key bindings, free and readable, no capture that needs a window
  opened, first-party actions recorded when they happen, read the client's own UI code first, driving
  the client to look only): [`docs/reference/ground-rules.md`](../docs/reference/ground-rules.md).
- **Tests:** Lua specs are pytest, booting the real addon under a mock client in
  `tests/wow_addon_harness.py`. See [`docs/reference/testing.md`](../docs/reference/testing.md).
- **Schema version caveats** of captured rows: [`docs/reference/data-caveats.md`](../docs/reference/data-caveats.md).
- **What still needs an in-game check:** [`docs/reference/in-game-test-matrix.md`](../docs/reference/in-game-test-matrix.md).
