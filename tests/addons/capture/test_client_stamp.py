"""RED phase (red-phase, ADR 0139) authoring ADR 0321 D3 — every `entry()` refresh
stamps the client it ran on.

Ratified interface (docs/decisions/0321-one-addon-codebase-many-clients.md, D3):
`entry()` writes on EVERY refresh a `c["client"] = {project=, version=, build=, toc=}`
table (each field independently `nil` when its global is absent or the return is
missing; `c["client"]` is ALWAYS a table, never itself absent) and
`c["realmId"] = <integer parsed from UnitGUID("player") matching "^Player%-(%d+)%-">`
(`nil` when `UnitGUID` is `nil` or the pattern does not match — never an error; `0` is
a valid id). Values are replaced WHOLESALE on each refresh (no merge).
`SCHEMA_VERSION` bumps 58 -> 59.

Boots the real, unmodified addon through `tests/wow_addon_harness.py`'s `Addon`/
`load_addon`, driving the new `client=` profile mechanism (ADR 0321 D6) this same
red-phase pass adds to the harness. FAILS today for the right reason: the addon's
`entry()` (`addons/Ironledger_Capture/Ironledger_Capture.lua`) writes no `["client"]` or
`["realmId"]` key at all, and `SCHEMA_VERSION` is still 58 — green-phase's addon
change, never red-phase's.
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import REALM


# ── T9: the schema-version bump itself ──────────────────────────────────────────
def test_schema_version_bumped_to_at_least_59():
    # A `>=` ratchet, like every other facet's version spec: an exact literal here went
    # red on the very next bump (ADR 0334, 59 -> 60) for a reason unrelated to this ADR.
    assert SCHEMA_VERSION >= 59, (
        f"Ironledger_Capture.lua SCHEMA_VERSION is {SCHEMA_VERSION}, expected at least 59 "
        "(ADR 0321 D3 bumps 58 -> 59)")
    a = load_addon()
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION


# ── T4: WOW_PROJECT_ID absent at capture time ───────────────────────────────────
def test_wow_project_id_absent_nils_only_project():
    a = load_addon()
    a.set_build_info("1.15.9", "61234", "Sep 1 2026", 11509)
    a.g.WOW_PROJECT_ID = None
    a.login()
    c = a.char().get("client")
    assert c is not None, "['client'] must always be a table, even with project absent"
    assert c.get("project") is None
    assert c.get("version") == "1.15.9"
    assert c.get("build") == "61234"
    assert c.get("toc") == 11509


# ── T7: realmId parsing from UnitGUID ────────────────────────────────────────────
def test_realm_id_zero_is_a_valid_id_not_treated_as_absent():
    a = load_addon(player_guid="Player-0-000A")
    a.login()
    assert a.char().get("realmId") == 0


def test_realm_id_none_for_a_non_player_guid_prefix_no_error():
    a = load_addon(player_guid="Pet-4395-000A")
    a.login()  # must not raise
    assert a.char().get("realmId") is None


def test_realm_id_none_when_guid_absent():
    a = load_addon()
    a.lua.execute('MOCK.units["player"].guid = nil')
    a.login()  # must not raise
    assert a.char().get("realmId") is None


# ── T8: a client profile that publishes no client-identity API at all ──────────
def test_no_client_info_profile_nils_the_whole_client_table_contents():
    a = load_addon(absent_api=("WOW_PROJECT_ID", "GetBuildInfo"))
    a.login()
    c = a.char()
    # Lua cannot hold a nil-valued key, so "every field nil" is an EMPTY table.
    client = c.get("client") or {}
    assert all(client.get(f) is None for f in ("project", "version", "build", "toc"))
    # name/realm capture is unaffected by the client-info profile toggle.
    assert c.get("realm") == REALM
    assert c.get("name") == "Bob"


# ── T10: the faction setter (literal passthrough; independent of the stamp) ────
def test_faction_setter_writes_captured_faction():
    a = load_addon()
    a.set_faction("Horde")
    a.login()
    assert a.char().get("faction") == "Horde"


def test_faction_setter_is_a_literal_passthrough():
    """`UnitFactionGroup` has no allowed-value validation — an unusual (even
    non-canonical) value is stored verbatim, exactly as the field would if the live
    client ever returned it."""
    a = load_addon()
    a.set_faction("Scourge")
    a.login()
    assert a.char().get("faction") == "Scourge"


def test_faction_change_does_not_alter_the_client_stamp():
    a = load_addon()
    a.set_build_info("1.15.9", "61234", "Sep 1 2026", 11509)
    a.login()
    before = a.char().get("client")

    a.set_faction("Horde")
    a.set_time(2000)
    a.login()
    assert a.char().get("client") == before
    assert a.char().get("faction") == "Horde"
