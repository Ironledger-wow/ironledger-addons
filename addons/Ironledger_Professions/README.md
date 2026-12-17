# Ironledger_Professions

A window (`/professions`, or its minimap button) that follows a fixed profession route from 1 to 300
for every crafting profession (this repository's ADR 0010):

- **The route:** each profession's steps, in order, from the wow-professions guide, with up to five
  alternatives per step shown on hover, never picked for you.
- **Progress:** the skill is read from the client. Steps below it are done, the current step is
  marked, and the window shows the skill against 300.
- **Each remaining step:** its expected crafts for the skill-ups left in it, its colour ranges, and
  whether the recipe is known; if not, how it is learned (a trainer, with the skill it needs and its
  fee, or the item that teaches it).
- **The shopping list:** the remaining steps' reagents times their expected crafts, less what every
  character of this realm and faction holds in its bags and bank, each holder named on hover. "Can
  craft now" counts the logged-in character's bags only.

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

`ironledger-addons install` puts this addon, and every other, into the game
([how](../../README.md#install-from-a-checkout-developers), Ironledger ADR 0735).
`Libs` is a relative symlink to `addons/Libs` (LibStub, LibMinimapButton-1.0 and
LibCharacterState-1.0); the installer's build resolves it.
