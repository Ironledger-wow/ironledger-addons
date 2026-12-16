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

Players install the addons through the Ironledger desktop app, which installs the release's
`Ironledger-addons-<version>.zip` into the game. Each release on clio carries that zip. Each addon's
`.toc` names its build, `## X-Ironledger-Build: <version>+<commit>`. The zip leaves out every addon
whose `.toc` carries `## X-Ironledger-Dev: true`, the tools for measuring the client (ADR 0008).

## Install from a checkout (developers)

`ironledger-addons install` is for developing the addons: it installs from a checkout, never from a
release. It builds every addon, the dev-only ones too (links resolved, `*.md` left out, the build stamped in each
`.toc`) and swaps it whole into each game folder you declare, in
`~/.config/ironledger-addons/installs.toml`:

```toml
[[installs]]
product = "wowf"                                  # the second line of the folder's .flavor.info
path = "~/Games/World of Warcraft/_forever_"
```

```sh
scripts/dev python -m pip install -e .            # once; or pip install -e . on the host
ironledger-addons install                         # every declared folder
ironledger-addons install --install PATH          # one folder; declared, or a Forever product's
ironledger-addons install --link                  # link each addon to the checkout (development)
ironledger-addons status                          # what is installed, and whether it is sound
```

It owns every `Interface/AddOns` entry named `Ironledger_*`, and never touches `WTF/`, saved variables or
any other addon. `$WOW_INSTALL_ROOT/<product>` stands in for each declared path when it is set. The files
`ironledger`'s ingest writes into an installed addon (`HostSteps.lua`, `RouteData.lua`) are carried from
the installed copy into the new one; git ignores them (PLAT-0014 D1). The two built from the game client,
`Ironledger_Market/BonusSuffix.lua` and `Ironledger_Capture/CurrencyCatalog.lua`, are committed here and
ship in every build (PLAT-0014 D2).

A build is named `<version>+<commit>`: the newest `v*` tag reachable from the checkout (or `0.0.0`) and
the first 8 hex of its commit, with `.dirty` when `addons/` holds uncommitted changes.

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
the zip, built by `python3 -m ironledger_addons build --version <version> --zip <file>`. `ironledger` and
`ironledger-desktop` pin a release of this repository; this repository pins nothing (PLAT-0005 D2.3).
