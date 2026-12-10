# Ironledger_Professions

A window (`/professions`, or its minimap button) that plans the logged-in character's profession
from its current skill to the route's end: the steps still to do, whether each recipe is
known, how many crafts the bags cover now, a shopping list netted against every character's
bags and bank and priced from Ironledger_Market's latest scan, and which crafted items are worth most
disenchanted, on the auction house or at a vendor (ADR 0639).

It needs Ironledger_Market and Ironledger_Capture installed and enabled.

## Data

`RouteData.lua` is generated, never edited and never committed: every ingest
(`ironledger-ingest-all`) rewrites it from the checked-in routes and the database
(`backend/ironledger/ingest/addon_data/professions_data.py`), in each declared install's
`Interface/AddOns/Ironledger_Professions/` (ADR 0735 D6), not in the checkout. The client reads it at login or `/reload`, so a changed
route, disenchant value or hidden character shows after a `/reload`; skill, known recipes,
bags and prices are read live.

## Install

`scripts/dev ironledger-addons install` puts this addon, and every other, into the game
([how](../../docs/reference/driving-the-system.md#install-the-addons-into-the-game), ADR 0735).
`Libs` is a relative symlink to `addons/Libs` (LibStub and LibMinimapButton-1.0); the installer's
build resolves it.
