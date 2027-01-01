# ironledger-addons

The Ironledger addons for World of Warcraft: Forever, their specs, and `ironledger-addons`, the command
that builds them for a release; the desktop app installs them (PLAT-0023). Public: every addon is free and
readable (Ironledger ADR 0662). This file is a map (Ironledger ADR 0728): it says where things live and what to read before
which kind of work; the rules live in the documents it points to.

## Read before you…

- **…any work, first and every time:** [the product page](https://clio.tail136c01.ts.net/Ironledger-wow/ironledger-platform/src/branch/dev/docs/product.md),
  what Ironledger is. It is `docs/product.md` in `ironledger-platform`, checked out beside this repository, on `dev`. It
  outranks every ADR.
- **…any work here:** [`README.md`](README.md): what is here, how to install, develop, test and release it.
- **…any work in any Ironledger repository:** `ironledger-platform`'s `docs/reference/` (the ground rules,
  the decision process, the git and release workflows), at the tag
  [`ironledger-platform.version`](ironledger-platform.version) pins.
- **…a decision:** [`docs/decisions/`](docs/decisions/README.md). The decisions that made this repository
  are `ironledger-platform`'s PLAT-0005, PLAT-0006 and PLAT-0012; `ironledger`'s ADRs are cited here as
  "Ironledger ADR NNNN".
- **…touch an addon:** [`addons/CLAUDE.md`](addons/CLAUDE.md).

## What is here

- `addons/`: the addons, Lua, one `Ironledger_<Job>/` folder each, and `Libs/`.
- `ironledger_addons/`: the `ironledger-addons` command (`build` only, PLAT-0023 D1), Python's standard
  library only; nothing of `ironledger` (PLAT-0012 D1).
- `tests/`: the specs, all pytest. `tests/addons/` boots each addon under the mock client of
  `tests/wow_addon_harness.py` (its helpers and `tests/client_profiles/` beside it); `tests/build/`
  specs the command. A spec that boots an addon and calls the backend is `ironledger`'s (PLAT-0006 D1).
- `scripts/dev`, `Dockerfile.dev`: the development image; every command runs in it (Ironledger ADR 0700).
  Rendered by `ironledger-platform`'s setup command.
- `.forgejo/workflows/test.yml`: CI, from `ironledger-platform`'s shared workflows.
- `docs/history/sha1-to-sha256.txt`: each commit's id in `ironledger-archive` and here (PLAT-0005 D6.4).
