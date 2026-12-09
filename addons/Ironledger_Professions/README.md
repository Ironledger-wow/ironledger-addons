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
(`ironledger/ingest/addon_data/professions_data.py`). The client reads it at login or `/reload`, so a changed
route, disenchant value or hidden character shows after a `/reload`; skill, known recipes,
bags and prices are read live.

## Install (manual)

Symlink this folder into the client's AddOns directory, as the other addons are:

```sh
ln -s "$PWD/addons/Ironledger_Professions" \
  "<install>/Interface/AddOns/Ironledger_Professions"
```

`Libs` is a relative symlink to `addons/Libs` (LibStub and LibMinimapButton-1.0). A copy
install must dereference it (`cp -rL`).
