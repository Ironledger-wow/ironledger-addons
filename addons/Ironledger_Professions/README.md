# Ironledger_Professions

A window (`/professions`, or its minimap button) that follows a fixed profession route from 1 to 300
for every crafting profession (this repository's ADRs 0010, 0011 and 0014):

- **The route:** each profession's steps, in order, from the wow-professions guide. Each step is
  coloured as the client colours a recipe at your skill now, red while your skill is below what the
  recipe needs, with a star when you haven't learned it. Hovering a step shows the recipe's tooltip.
  A line marks 150 and 225.
- **Progress:** the skill is read from the client. Steps below it are done and muted, the window
  opens on the current step, and it shows the skill against 300.
- **The selected step:** the recipe's icon and its product's, each with its tooltip; its expected
  crafts for the skill-ups left in it, its colour ranges, and whether the recipe is known; if not,
  how it is learned (a trainer, with the skill it needs and its fee, or the item that teaches it).
  Under it, up to five alternatives in order of preference, each with its details on hover, never
  picked for you.
- **The shopping list:** the remaining steps' reagents times their expected crafts, less what every
  character of this realm and faction holds in its bags and bank. It is grouped by what gets you to
  150, to 225 and to 300; what you hold counts toward the earliest group first. Each item shows its
  tooltip on hover, and each holder is named on the Have column's hover. "Can craft now" counts the
  logged-in character's bags only.

There are no prices: nothing is read from the auction house, and the route does not change with them.

It needs no other Ironledger addon.

## Holdings

Each character's bags are cached in `Ironledger_ProfessionsDB` (account-wide) at login and whenever
they change; its bank while the bank is open, kept until it is next opened. Log in on each character
and open its bank once to count it. `/professions forget <name>` removes a deleted character of
this realm and faction.

## Data

`Routes.lua` is committed. `scripts/render-professions-routes` renders it, with Python's standard
library only, from the guide snapshots and recipe facts committed under `data/professions/`; a spec
fails when the committed file differs from a fresh render. A guide read again changes the route in
the next release. Nothing writes into an installed copy of the addon.

## Install

The Ironledger desktop app installs this addon, and every other
([how](../../README.md#install-them), PLAT-0023). `Libs` is a relative symlink to `addons/Libs`
(LibStub, LibMinimapButton-1.0 and LibCharacterState-1.0); `ironledger-addons build` resolves it.
