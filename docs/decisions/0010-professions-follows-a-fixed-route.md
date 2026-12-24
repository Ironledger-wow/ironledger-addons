# 0010. Ironledger_Professions follows a fixed route it carries itself

- **Status:** Accepted (D2.1, D2.2 and D3.2 amended by ADR 0011: each recipe carries its minimum skill, and the current step is shown by the selection, not an arrow; D5.1 amended by ADR 0014: the shopping list is grouped by milestone)
- **Date:** 2026-12-16
- **Deciders:** the operator (2026-12-16, "accept" in chat, in answer to "Do you accept ADR 0010 as written?"), Claude Code
- **Amends:** Ironledger ADRs 0639 (the window plans by price) and 0688 D5 (the shopping list priced);
  carries out `ironledger-platform`'s PLAT-0023 D4.2 for this addon
- **Issue:** #69

## Context

`Ironledger_Professions` is a port of the web app's cost planner (Ironledger ADR 0585 and the ADRs it
grew). For each profession, it picks the cheapest recipe at every skill from the two committed guides
and from the craft catalog's gap fills. It prices reagents from `Ironledger_Market`'s latest scan, plans
crafted intermediates, and names which character could craft them. It badges each product as worth
most on the auction house, disenchanted or at a vendor. Everything fixed that it plans from is
`RouteData.lua`, which every ingest writes into the installed addon: 71,000 lines of routes, the craft
catalog, item facts, trainer terms, auction-house floors and hidden characters. Holdings, skill and
crafters are read through `Ironledger_Capture`. Its arithmetic is exact rationals, kept equal to the
Python by shared fixtures (Ironledger ADR 0639 D7).

PLAT-0023 removes `RouteData.lua`: nothing writes into an installed addon, and an addon works as it is
unzipped. What the addon keeps without that file is this repository's decision.

The operator's scope (2026-12-16):

- a fixed route 1 to 300 for every profession, carried in the addon and committed, with its
  alternatives still shown
- progress along the route
- bag and bank counts, the bank cached in the addon's own SavedVariables
- no prices and no route chosen from prices, for now

Each profession has two committed guide snapshots in `ironledger`
(`backend/ironledger/seeds/profession_guides/wowf/`), wow-professions and wowhead. All eight crafting
professions have both, and each covers 1 to 300. The wow-professions guides mark their alternative steps
(`"alternative": true`). The wowhead guides list main steps only.

## Options Considered

### The route

- **A1: wow-professions' main steps, alternatives from both guides (chosen).** Both guides are written
  for Forever. wow-professions marks its own alternatives, so its route needs no choice of ours.
- **A2: wowhead's steps.** It has fewer steps and marks no alternatives.
- **A3: freeze the planner's pick.** The pick comes from prices, so the route would change each time it
  is regenerated, which is the dynamic route the scope removes.

### Where the data is made

- **B1: committed in this repository, rendered by this repository's own script (chosen).** The
  guide snapshots and a JSON of the recipe facts they need are committed here. A standard-library
  script renders the Lua data file from them, and a spec fails when the committed file differs from
  what the script renders. Leveling-guide addons usually ship a static data table made this way.
- **B2: the Lua committed by hand.** It is exported once and edited by hand after that, so nothing
  checks it against its sources.
- **B3: `ironledger` keeps a generator and opens a pull request here with its output.** The data
  would still be made in `ironledger`, one level down from the addon that reads it.

### Whose holdings

- **C1: every character's bags and bank (chosen).** Each character's bags and bank are cached in the
  addon's account-wide SavedVariables, and the shopping list shows who holds what.
- **C2: the logged-in character only.** This is simpler, but an alt's bank of reagents would not count.

## Decision

A1, B1 and C1.

### D1. The route

1. **A profession's route is its wow-professions guide's main steps,** in the guide's order. A skill
   range the guide covers with alternatives only (Blacksmithing 245 to 255) takes its first listed
   alternative as the step.
2. **A step's alternatives** are the guide's own alternatives whose range overlaps the step, then
   wowhead's steps that overlap it, each spell once and at most 5 (Ironledger ADR 0602's number). They
   are shown, never picked for the player.
3. **The route does not change with prices,** and there are no gap fills from the craft catalog.

### D2. The data

1. **`Ironledger_Professions/Routes.lua` is committed** and listed in the `.toc` in place of
   `RouteData.lua`. Per profession, it holds:
   - the skill line id and the steps, each with its spell id, range and alternatives
   - each spell's name, product and quantity, reagents, and skill range (the trivial levels the
     colours and expected crafts are computed from)
   - how a recipe is learned: its trainer's required skill and cost, and the items that teach it
   - each named item's name and quality

   Nothing in it is a price.
2. **Its sources are committed here** under `data/professions/`:
   - `guides/<profession>/<guide>.json`: the snapshots, moved from `ironledger`, which reads them
     from here at its pinned tag from then on
   - `recipes.json`: the recipe and item facts above for every spell the guides name

   `recipes.json` is exported by a command in `ironledger`, which writes it into the addons checkout.
   `ironledger`'s client extract writes item rolls the same way. The command is run when a guide is
   read again or the client's recipes change.
3. **`scripts/render-professions-routes` renders `Routes.lua`** from those sources, using Python's
   standard library only, deterministically, through `scripts/dev`. A spec renders it and fails when
   the committed file differs.

### D3. Progress

1. **The skill is read from the client** (`C_SkillInfo`), not from `Ironledger_Capture`. The route's
   current step is the one whose range holds the skill.
2. **Steps below the skill are shown done**, the current step is marked, and the window shows the
   skill against 300.
3. **Each remaining step shows its expected crafts** for the skill-ups left in it, its colour ranges,
   whether the recipe is known (the spell book), and otherwise how it is learned (trainer, with skill
   and cost, or the teaching item).

### D4. Holdings

1. **Each character's bags are cached** in `Ironledger_ProfessionsDB`, keyed by the character's GUID,
   with its name, realm id and faction. The bags are written at login and on `BAG_UPDATE_DELAYED`.
2. **The bank is cached** when it is open (`BANKFRAME_OPENED` and while its slots change) and kept
   until the bank is next opened.
3. **The shopping list counts the characters of the logged-in character's realm and faction,** each
   by name in a hover. A deleted character is removed with `/professions forget <name>`.
4. **"Can craft now"** for the current step counts the logged-in character's bags only.

### D5. The shopping list

1. **It is the reagents of the remaining steps,** each step's reagents times its expected crafts from
   the current skill on, in route order, less what D4 counts. Each line shows need, have and still to
   get.
2. **A reagent is listed as the recipe names it.** Intermediates are not planned: where the route
   makes a reagent itself (a bolt of cloth, for example), the guide has that step.
3. **No price, no total cost, no best-action badge** (auction house, disenchant or vendor).

### D6. What goes

- the cost planner and its exact arithmetic, and the shared fixtures that held it equal to the Python
  (Ironledger ADR 0639 D7)
- `Ironledger_Market`'s scan (books, floors, scan state) and `Ironledger_Capture`'s skill, holders and
  crafters
- the hidden-character list, gap fills and intermediates
- the `.toc`'s `RequiredDeps` on both addons: `Ironledger_Professions` stands alone

The window keeps its layout (Ironledger ADR 0688), its minimap button and `/professions`.

## Consequences

- The addon works as it is unzipped, with no ingest and no other Ironledger addon.
- A player sees a route and a shopping list, not the cheapest route at today's prices. The web app's
  planner, which is `ironledger`'s, is unchanged.
- The addon shrinks by most of its 2,348 lines, and its specs no longer track the Python planner.
- A guide that is read again changes the route in the next release, through the export and the render.
- Prices may return later as their own decision, read from `Ironledger_Market` live and never from a
  file written into the addon.

## Implementation impact

- **ironledger-addons** (this repository):
  - `addons/Ironledger_Professions/`: the `.lua`, the `.toc` and the README are rewritten, and
    `Routes.lua` is added.
  - `data/professions/` is added, and so is `scripts/render-professions-routes` with its spec.
  - `.gitignore` loses its `RouteData.lua` line.
  - The specs under `tests/addons/` for Professions and the planner fixtures are replaced.
  - In `addons/CLAUDE.md`, the Professions row no longer says "priced from the latest scan".
- **ironledger**:
  - adds the `recipes.json` export command
  - reads the guide snapshots from the addons checkout and removes `seeds/profession_guides/`
  - removes `ingest/addon_data/professions_data.py`, its step in ingest and its path
    (`ironledger_professions_data_lua_paths`)
  - adds the matching rows in `layers.yaml` and `data_sources.yaml`

  These follow from PLAT-0023 and are `ironledger`'s own build issue.
