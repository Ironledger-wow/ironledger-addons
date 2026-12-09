"""Host-side specs for the Ironledger_Capture `entry()` profile-level clamp (ADR 0315).

The reported bug: `entry()` (`Ironledger_Capture.lua:678`) refreshed
`c["level"] = UnitLevel("player")` on EVERY capture, unguarded. The session facet
(`appendSession`, line ~1385) already carries a never-regress clamp with the reason
written down beside it — the client hands back a STALE, login-time `UnitLevel` during
the `PLAYER_LOGOUT` teardown, one (or many dings) below the true current level, and
level is monotonic in Classic Era. The profile facet never got that guard, so a
ding-then-logout session always left the profile row at the level the character
logged in with (Germtheory: dinged to 22, profile stuck at 21).

ADR 0315 D1 fixes this in `entry()` itself — nil-safe monotone clamp against the
value already stored for that character key — so EVERY facet capture inherits it,
not just the session ring. These specs drive the real, unmodified addon through the
mock WoW client (`wow_addon_harness`), mirroring `tests/addons/capture/test_session.py`'s idiom
exactly.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


# ── nil-safe initial condition: no prior stored value ────────────────────────
def test_first_capture_records_the_true_level_with_no_prior_stored_value():
    """[GUARD] The clamp must not compare against nil: a brand-new character (no
    prior Ironledger_CaptureDB entry) still records its true live level on first
    capture. Passes against the UNPATCHED addon too (unconditional assignment
    already does this) — an initial-condition regression guard, not a
    discriminator of the fix (retagged from [RED] per orchestrator ruling)."""
    a = load_addon(player_level=5)
    a.login()
    assert a.char()["level"] == 5


# ── the reported bug: the profile level does not regress on the logout teardown read ──
def test_profile_level_does_not_regress_on_the_logout_teardown_read():
    """[RED] Germtheory's exact row: dinged 21 -> 22 mid-session, then PLAYER_LOGOUT
    hands back the stale, login-time level (21). The profile row must keep the true
    22, NOT regress to the stale teardown read (today: 21)."""
    a = load_addon(player_level=21)
    a.login()

    # ding: a genuine level-up mid-session
    a.set_level(22)
    a.bag_update()                       # a non-session capture refreshes the profile
    assert a.char()["level"] == 22

    # teardown hands back the stale login-time level
    a.set_level(21)
    a.logout()

    assert a.char()["level"] == 22       # NOT the stale 21


# ── anti-freeze: a genuine ding still advances the profile level ─────────────
def test_a_genuine_ding_still_advances_the_profile_level():
    """[GUARD] The clamp must be max(), not first-wins: a real ding from 12 to 13
    must still advance the stored profile level. Passes against the UNPATCHED
    addon too (unconditional assignment already advances on a ding) — an
    anti-freeze regression guard, not a discriminator of the fix (retagged from
    [RED] per orchestrator ruling)."""
    a = load_addon(player_level=12)
    a.login()
    assert a.char()["level"] == 12

    a.set_level(13)
    a.bag_update()

    assert a.char()["level"] == 13


# ── the clamp lives in the shared entry(), not just appendSession ────────────
def test_a_non_session_capture_cannot_regress_the_stored_level():
    """[RED] The clamp lives in the SHARED `entry()`, not in `appendSession` — so a
    NON-session capture (bag update) that reads a stale, regressed level must not
    lower the stored profile level either."""
    a = load_addon(player_level=21)
    a.login()

    a.set_level(22)
    a.bag_update()
    assert a.char()["level"] == 22

    a.set_level(21)                      # stale read, no session/logout involved
    a.bag_update()

    assert a.char()["level"] == 22


# ── repeated stale reads never drift the stored level ─────────────────────────
def test_repeated_stale_reads_never_drift_the_stored_level():
    """[RED] As the logout-regression case, but the stale-read capture fires TWICE
    in a row — the stored level must stay pinned at the true 22 after EACH one,
    never drifting further as more stale captures accumulate."""
    a = load_addon(player_level=21)
    a.login()

    a.set_level(22)
    a.bag_update()
    assert a.char()["level"] == 22

    a.set_level(21)                      # stale teardown-shaped read, fired twice
    a.bag_update()
    assert a.char()["level"] == 22

    a.logout()
    assert a.char()["level"] == 22


# ── guard: every capture stamps the addon's live schema version ──────────────
def test_capture_stamps_the_addons_live_schema_version():
    """[GUARD] ADR 0315 bumps addon `SCHEMA_VERSION` 56 -> 57 (a new capture guard, same
    bump-per-facet-fix convention). Derived from the addon's live source (single
    source of truth) rather than hard-pinned here, per ADR 0314: a literal pinned to
    today's SCHEMA_VERSION would itself go red at the next bump."""
    a = load_addon(player_level=21)
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
