"""The test suite's shared defaults (ADRs 0424 D1, 0717 D9): the launched Forever game's key,
realm and client profile. `conftest`'s fixture scope and the addon harness both read them from
here, so a spec that names nothing tests the game the operator plays."""

GAME = "wowf"
REALM = "CAMWOW US1 Realm 5 PvE"
FACTION = "Alliance"
CLIENT = "forever"
# The realm id the database pairs with REALM (ADR 0481): the number in a player GUID
# `Player-<REALM_ID>-<serial>` on that realm.
REALM_ID = 6923
