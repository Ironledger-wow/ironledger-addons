# ironledger-addons

The Ironledger addons for World of Warcraft: Forever. In the game they capture what happens to your
characters, scan the auction house, plan your professions and more; Ironledger reads what they save.

| Addon | What it does |
|---|---|
| `Ironledger_Capture` | Snapshots each character's state and ledgers into account-wide saved variables |
| `Ironledger_Market` | Scans the realm's auction house; `Features/AuctionFlipper` buys and sells from it |
| `Ironledger_Walk` | Walks what the game is at a build: item tooltips, Legacy trees, challenges and items |
| `Ironledger_Loadouts` | Keeps each character's macros so another character can load them |
| `Ironledger_Professions` | A window that plans the character's profession route, priced from the latest scan |
| `Ironledger_ProbeKit` | Lists the in-game tests still pending, and listens while you run them. Dev-only: never in a release (ADR 0008) |

## Install them

Install the addons with the Ironledger desktop app (PLAT-0023). It downloads a release's
`Ironledger-addons-<version>.zip` and `Ironledger-addons-<version>.zip.sha256`, which each release on clio
carries. It checks the zip against that SHA-256 and swaps each `Ironledger_*` folder in whole. It never
touches `WTF/`, saved variables or any other addon. Each addon works as it is unzipped: nothing writes into
an installed addon.

Each addon's `.toc` names its build, `## X-Ironledger-Build: <version>+<commit>`. A build is named by the
newest `v*` tag reachable from the checkout (or `0.0.0`) and the first 8 hex of its commit, with `.dirty`
when `addons/` holds uncommitted changes. The release zip leaves out every addon whose `.toc` carries
`## X-Ironledger-Dev: true`, the tools for measuring the client (ADR 0008).

## Develop them

Point the desktop app's Developer mode at your checkout, and its "Link dev build" links each addon in
`addons/` into the game folder, the dev-only ones too. An edit then shows in the game after a `/reload`.
Never make the links or copies by hand.

`ironledger-addons build` builds what a release holds into `build/addons/`: links resolved, `*.md` left
out, each root `.toc` stamped with the build, and the dev-only addons left out (`--dev` keeps them). With
`--zip FILE` it also zips them, each addon folder at the zip's root, and writes `FILE.sha256` beside it, as `sha256sum` does.
With `--src FILE` it also writes the repository's source archive, `git archive --format=tar.gz
--prefix=ironledger-addons/` of `HEAD` with git's built-in gzip, so two builds of a commit give the same bytes,
and its `FILE.sha256` the same way. The zip holds only the built addons (PLAT-0023 D2); the source archive is
for the repositories that pin this one, not for players:

```sh
scripts/dev python -m ironledger_addons build                                   # build/addons/ only
scripts/dev python -m ironledger_addons build --version 0.3.0 --zip dist/Ironledger-addons-0.3.0.zip
scripts/dev python -m ironledger_addons build --version 0.4.0 --src dist/ironledger-addons-0.4.0-src.tar.gz
```

The two files built from the game client, `Ironledger_Market/BonusSuffix.lua` and
`Ironledger_Capture/CurrencyCatalog.lua`, are committed here and ship in every build (PLAT-0014 D2).

## Test it

```sh
scripts/dev python -m pytest -q                   # the whole suite, about a minute
scripts/dev python -m pytest -q tests/addons/walk # one folder
```

The specs boot the real addon under a mock client in Lua (`lupa`), and need nothing of `ironledger`. The
specs that boot an addon and then ingest what it saved are `ironledger`'s, run against the addons release
it pins (PLAT-0006).

`tests/test_lua_copy.py` holds every string literal in the addons' Lua, comments aside, to the shared copy
rules: no em dash and no internal document reference (an ADR or PLAT- number) in what a player reads.

## Release it

The release workflow is `ironledger-platform`'s: a feature merges into `dev`; a release pull request
`dev` into `master`, in the release's milestone, merges by fast-forward; CI tags the version, and attaches
four files, built by `python3 -m ironledger_addons build --version <version> --zip <file> --src <file>`:

| File | What it is | Who reads it |
|---|---|---|
| `Ironledger-addons-<version>.zip` and its `.sha256` | the built addons, each folder at the zip's root (PLAT-0023 D2) | the desktop app, which installs it |
| `ironledger-addons-<version>-src.tar.gz` and its `.sha256` | the released commit's source, every path under `ironledger-addons/`, its `Libs` links kept | the repositories that pin this one, for the addons, the harness and its mocks, `tests/client_profiles/` and `data/professions/guides/` (#92) |

While the release pull request is open, each update of it publishes a dev build as a prerelease,
`v<newest release>-dev.<n>`, with the same four files, built with `build --dev` so the dev-only addons are in
its zip; the desktop app's Developer mode lists the newest five beside the releases (PLAT-0019). `ironledger`
and `ironledger-desktop` pin a release of this repository; this repository pins nothing (PLAT-0005 D2.3).
