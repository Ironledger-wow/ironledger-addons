"""RED phase (red-phase, ADR 0139) authoring ADR 0339 — a character's race is captured
with its profile.

Ratified interface (docs/decisions/0339-a-characters-race-is-captured-with-its-profile.md,
D1/D6): `entry()` (`addons/Ironledger_Capture/Ironledger_Capture.lua`) gains
`c["race"] = select(2, UnitRace("player"))`, unguarded, immediately after
`c["class"] = select(2, UnitClass("player"))`. `SCHEMA_VERSION` 60 -> 61. The token is
stored VERBATIM (no case-folding), is a fixed property that no capture path may
rewrite once set, and survives a fresh addon boot over the same SavedVariables (D6's
self-heal shape). A never-answered unit leaves NO `["race"]` key at all (Lua never
creates a key for a nil assignment) -- this is the pre-capture story and must stay
true (T A2 is a [GUARD]).

Boots the real, unmodified addon through `tests/wow_addon_harness.py`'s `Addon`/
`load_addon`, driving the `UnitRace` mock accessor + the `player_race=`/`race=`
plumbing this same red-phase pass adds to the harness (ADR 0339 harness additions
1-4). FAILS today for the right reason: the addon's `entry()` writes no `["race"]`
key at all, and `SCHEMA_VERSION` is still 60 -- green-phase's addon change, never
red-phase's.

Hermetic (ADR 0062): no network, no live data/auctions.db.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


# ── A1 [RED] ─────────────────────────────────────────────────────────────────────
def test_entry_captures_race_token_verbatim():
    a = load_addon(player_class="WARRIOR", player_level=11, player_race="Orc")
    a.fire("PLAYER_LOGIN")
    assert a.char()["race"] == "Orc", (
        "race must be captured verbatim, mixed case preserved (not 'ORC', not 'orc' "
        "-- race tokens are not ALL-CAPS the way class tokens are)")


# ── A2 [GUARD] ───────────────────────────────────────────────────────────────────
def test_entry_records_no_race_key_when_unit_has_none():
    """Lua never creates a key for a nil assignment -- this is the pre-capture story
    and it must stay true for a client/unit that does not answer. Passes today (no
    code path sets `["race"]` at all) and must still pass after green."""
    a = load_addon()
    a.fire("PLAYER_LOGIN")
    assert "race" not in a.char()


# ── A3 [RED] ─────────────────────────────────────────────────────────────────────
def test_entry_stores_empty_string_race_verbatim():
    """"Answered empty" and "never answered" are genuinely different observable
    states in Lua -- this pins that the capture side does not conflate them (the
    DISPLAY side's silence for both is D4's job, pinned separately in
    tests/test_race_identity_line.py)."""
    a = load_addon(player_race="")
    a.fire("PLAYER_LOGIN")
    assert a.char()["race"] == ""


# ── A4 [RED] ─────────────────────────────────────────────────────────────────────
def test_race_is_stable_across_every_capture_in_one_session():
    """Race is a fixed property; no capture path may clear or rewrite it."""
    a = load_addon(player_race="Tauren")
    a.login()
    assert a.char().get("race") == "Tauren"
    a.bag_update()
    assert a.char().get("race") == "Tauren"
    a.logout()
    assert a.char().get("race") == "Tauren"


# ── A5 [RED] ─────────────────────────────────────────────────────────────────────
def _reboot_with_db(prior_db, realm="Whitemane", name="Bob", race="Tauren"):
    """Model a `/reload` (or relog) as a genuinely FRESH addon instance whose
    Ironledger_CaptureDB is seeded from the prior instance's own db() -- mirrors
    `tests/addons/capture/test_auction_endings.py::_reboot_with_db`, the established idiom
    for "does a captured value survive a real reboot"."""
    a = load_addon(realm=realm, player_name=name, player_race=race)
    a.g.Ironledger_CaptureDB = a._py_to_lua(prior_db)
    return a


def test_stored_race_survives_a_fresh_addon_boot():
    a1 = load_addon(player_race="Tauren")
    a1.login()
    prior_db = a1.db()

    a2 = _reboot_with_db(prior_db)
    assert a2.char().get("race") == "Tauren", (
        "race must read back BEFORE any new capture on the rebooted instance")

    a2.login()
    assert a2.char().get("race") == "Tauren", (
        "race must still read back after the next login on the rebooted instance")


# ── A6 [RED] ─────────────────────────────────────────────────────────────────────
def test_schema_version_is_at_least_61():
    # A `>=` ratchet, like every other facet's version spec: an exact literal here
    # would go red on the very next unrelated bump.
    assert SCHEMA_VERSION >= 61, (
        f"Ironledger_Capture.lua SCHEMA_VERSION is {SCHEMA_VERSION}, expected at least "
        "61 (ADR 0339 bumps 60 -> 61)")
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
