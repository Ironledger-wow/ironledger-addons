"""ADR 0481 (the addons record the realm id on everything they key by realm), Ironledger_Capture
half plus the source guard for all three addons. Red phase (ADR 0139), authored from the
synthesized plan `0481_red_plan.md` (the L1 contract / L2 adversarial / L3 stateful lenses).

Tags: [RED] fails until the feature lands, [GUARD] passes today and must stay green.

Fixture world: the Forever build 71037 profile (`Addon.stage_realm_71037`): `GetRealmName()`
and `GetNormalizedRealmName()` answer `""`, `GetRealmID()` answers 0, and the realm id is
only in the player GUID (`Player-6923-...`).
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import re
from pathlib import Path

import pytest

from tests.suite_defaults import REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

GUID_6923 = "Player-6923-01DF5496"
GUID_6924 = "Player-6924-01DF5496"
ROOT = REPO_ROOT


def _blank(guid=GUID_6923, **kw):
    """A 71037 client: blank realm name, realm id only in the GUID."""
    a = load_addon(player_guid=guid, realm="", **kw)
    a.stage_realm_71037()
    return a


# ── D5: the schema version ──────────────────────────────────────────────────────────
def test_ironledger_capture_schema_version_is_121():
    """[RED] D5: SCHEMA_VERSION moves 120 -> 121 and the file stamps it."""
    a = load_addon()
    a.login()
    assert SCHEMA_VERSION >= 121       # a floor: later ADRs move it on (anti-drift gate)
    assert a.db()["v"] == SCHEMA_VERSION


# ── the 71037 world: a blank realm name, the id from the GUID ───────────────────────
def test_ironledger_capture_realm_id_from_guid_on_forever_71037_blank_realm():
    """[GUARD] The headline 71037 case: key `.Bob`, `realm == ""`, `realmId` from the GUID
    (6923, not `GetRealmID()`'s 0)."""
    a = _blank()
    a.login()
    chars = a.db()["chars"]
    assert list(chars) == [".Bob"]
    assert chars[".Bob"]["realm"] == ""
    assert chars[".Bob"]["realmId"] == 6923
    assert isinstance(chars[".Bob"]["realmId"], int)


def test_ct_realm_distractors_never_become_the_realm_id():
    """[GUARD] `GetRealmID()` answering 0 and a wrong `GetNormalizedRealmName()` are never
    consumed: realm stays the blank `GetRealmName()` answer, the id stays the GUID's."""
    a = load_addon(player_guid=GUID_6923, realm="")
    a.g.MOCK_SET_REALM_ID_API("Decoy Realm", 0, True)
    a.login()
    a.fire("BAG_UPDATE", 0)
    c = a.db()["chars"][".Bob"]
    assert c["realmId"] == 6923
    assert c["realm"] == ""
    assert list(a.db()["chars"]) == [".Bob"]


def test_ironledger_capture_named_realm_unchanged_and_carries_id():
    """[GUARD] A client that still names the realm: key and `realm` are the name, and the
    entry carries the GUID's id."""
    a = load_addon(player_guid=GUID_6923, realm=REALM)
    a.login()
    c = a.db()["chars"][f"{REALM}.Bob"]
    assert c["realm"] == REALM
    assert c["realmId"] == 6923


def test_ct_player_login_selfheal_uses_the_helper_key_on_blank_realm():
    """[GUARD] The PLAYER_LOGIN self-heal builds the same `.Bob` key as `entry()`: a stale
    UNKNOWN recipes section under it is removed, a real one stays."""
    saved = {"Ironledger_CaptureDB": {"v": 120, "chars": {".Bob": {
        "realm": "", "name": "Bob",
        "recipes": {"UNKNOWN": {"x": 1}, "Alchemy": {"ranks": 1}}}}}}
    a = _blank(saved_vars=saved)
    a.login()
    c = a.db()["chars"][".Bob"]
    assert "UNKNOWN" not in c["recipes"]
    assert "Alchemy" in c["recipes"]
    assert list(a.db()["chars"]) == [".Bob"]


def test_ironledger_capture_nil_realm_name_writes_blank_key_without_error():
    """[RED] D4: `GetRealmName()` answering nil (the harsher form of blank) still writes the
    entry, under the key `.Bob` with `realm == ""`."""
    a = load_addon(player_guid=GUID_6923, realm=None)
    a.login()
    chars = a.db().get("chars", {})
    assert list(chars) == [".Bob"]
    assert chars[".Bob"]["realm"] == ""
    assert chars[".Bob"]["realmId"] == 6923


def test_ironledger_capture_nil_guid_writes_entry_without_realm_id():
    """[GUARD] No player GUID: the entry is still written, `realmId` absent."""
    a = _blank()
    a.set_player_guid(None)
    a.login()
    c = a.db()["chars"][".Bob"]
    assert c.get("realmId") is None
    assert c["realm"] == ""


@pytest.mark.parametrize("guid,expected", [
    ("Player-0-0000A", 0),
    ("Player-4294967295-0000A", 4294967295),
    ("Creature-0-6923-1-1-1-1", None),
    ("Player-abc-0000A", None),
    ("Player--0000A", None),
    ("", None),
    ("player-6923-0000A", None),
    ("Player-6923", None),
])
def test_ironledger_capture_realm_id_parse_boundaries(guid, expected):
    """[GUARD] 0 is a valid id (stored, not omitted); a non-player or malformed GUID gives
    no id and never an error."""
    a = _blank(guid=guid)
    a.login()
    c = a.db()["chars"][".Bob"]
    assert c.get("realmId") == expected
    if expected is not None:
        assert "realmId" in c


def test_ct_relogin_is_idempotent_one_entry_stable_realm_id():
    """[GUARD] Repeated logins and later refreshes keep one entry and a stable realm id."""
    a = _blank()
    a.set_time(1000)
    a.login()
    a.set_time(2000)
    a.login()
    a.fire("BAG_UPDATE", 0)
    chars = a.db()["chars"]
    assert list(chars) == [".Bob"]
    assert chars[".Bob"]["realmId"] == 6923
    assert chars[".Bob"]["ts"] == 2000
    assert a.db()["v"] == SCHEMA_VERSION


def test_ct_guid_realm_change_replaces_entry_and_realm_id_wholesale():
    """[GUARD] A GUID on another realm id is a new character (ADR 0348): the entry carries
    the new id and guid, never the stale one."""
    a = _blank()
    a.set_time(1000)
    a.login()
    a.set_player_guid(GUID_6924)
    a.set_time(2000)
    a.login()
    c = a.db()["chars"][".Bob"]
    assert c["realmId"] == 6924
    assert c["guid"] == GUID_6924
    assert c["ts"] == 2000


# ── D1: one realm call site per addon (source guard) ────────────────────────────────
def _strip_lua_comments(text: str) -> str:
    text = re.sub(r"--\[(=*)\[.*?\]\1\]", "", text, flags=re.S)
    return re.sub(r"--[^\n]*", "", text)


_REALM_CALL = re.compile(r"\b(?:GetRealmName|GetNormalizedRealmName|GetRealmID)\s*\(")
_GUID_REALM_PATTERN = re.compile(r"Player%-\(%d\+\)")

_ADDONS = {
    "Ironledger_Capture": lambda: sorted((ROOT / "addons/Ironledger_Capture").glob("*.lua")),
    "Ironledger_Market": lambda: [ROOT / "addons/Ironledger_Market/Ironledger_Market.lua",
                              ROOT / "addons/Ironledger_Market/Features/AuctionFlipper.lua"],
    "Ironledger_Loadouts": lambda: [ROOT / "addons/Ironledger_Loadouts/Ironledger_Loadouts.lua"],
}


@pytest.mark.parametrize("addon", sorted(_ADDONS))
def test_source_guard_realm_apis_have_exactly_one_call_site_per_addon(addon):
    """[RED] D1: across the addon's Lua files (comments ignored) a realm API is called at
    exactly one site, and the GUID realm-id pattern is written exactly once."""
    text = "\n".join(_strip_lua_comments(p.read_text()) for p in _ADDONS[addon]())
    calls = _REALM_CALL.findall(text)
    patterns = _GUID_REALM_PATTERN.findall(text)
    assert len(calls) == 1, f"{addon}: realm API call sites: {len(calls)}"
    assert len(patterns) == 1, f"{addon}: GUID realm-id pattern sites: {len(patterns)}"
    assert "GetNormalizedRealmName" not in " ".join(calls)
    assert "GetRealmID" not in " ".join(calls)
