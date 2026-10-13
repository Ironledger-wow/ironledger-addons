"""The test suite's shared defaults (ADR 0424 D1): the Forever beta's game key, realm and
client profile. `conftest`'s fixture scope and the addon harness both read them from here, so
a spec that names nothing tests the game the operator plays."""

GAME = "wow_classic_beta"
REALM = "Classic Beta PvE 2"
FACTION = "Alliance"
CLIENT = "forever"
