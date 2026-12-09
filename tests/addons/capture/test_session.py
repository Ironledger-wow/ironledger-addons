"""Host-side specs for the Ironledger_Capture `["session"]` telemetry capture (ADRs 0080/0097/0110).

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on what it writes to `Ironledger_CaptureDB["session"]` — the
playtime/level/XP heartbeat history. Until now the session state machine (`appendSession`,
the TIME_PLAYED_MSG anchor, the PLAYER_LOGOUT teardown, the xp/level carry-forward guards)
had ZERO lupa coverage; this file stands that coverage up.

The driving bug (ADR 0080): at PLAYER_LOGOUT teardown the client returns a STALE, one-lower
`UnitLevel("player")` — the level the character logged in at, not the current one. The xp/
xpmax zero-read is already guarded (carry-forward below the cap), but `lvl` is stored raw,
so the logout sample records a level one BELOW truth. Level is monotonic in Classic Era,
so the correct behaviour is a never-regress clamp: the stored level must never drop below
the previous sample's level.

A session sample only appends once /played is anchored, so every scenario fires
`time_played(total)` first (the login/heartbeat anchor that seeds `cachedPlayed`).
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


# ── the bug: level never-regresses on the logout sample ──────────────────────
def test_logout_sample_does_not_regress_to_stale_level():
    """The reported bug: ding to 13, then logout reads a stale UnitLevel of 12. The logout
    sample must record the true current level (13), NOT the stale 12."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)              # level 13's XP bar (11400 = L13 max)

    a.set_time(1000)
    a.time_played(3600)                # heartbeat: records the L13 sample
    assert a.session()[-1]["lvl"] == 13

    # teardown: client hands back the stale, one-lower level
    a.set_level(12)
    a.set_time(2000)
    a.logout()

    assert a.session()[-1]["lvl"] == 13   # NOT the stale 12


def test_logout_stale_level_one_low_matches_live_proof():
    """Live proof reproduction: dinged 14 → logout recorded lvl=13. The logout sample must
    hold the true 14, not the one-lower stale read."""
    a = load_addon(player_level=14)
    a.set_xp(5000, 23800)
    a.set_time(1000)
    a.time_played(7200)
    a.set_level(13)                    # stale teardown read
    a.set_time(2000)
    a.logout()
    assert a.session()[-1]["lvl"] == 14


# ── no over-clamping: a real ding still advances the level ───────────────────
def test_real_ding_still_advances_level():
    """The clamp must not freeze level: with L12 recorded, a genuine ding to L13 on the next
    heartbeat must record 13. Guards against a fix that simply pins the first-seen level."""
    a = load_addon(player_level=12)
    a.set_xp(2000, 9700)               # level 12's bar
    a.set_time(1000)
    a.time_played(3600)
    assert a.session()[-1]["lvl"] == 12

    a.set_level(13)                    # a real ding
    a.set_xp(100, 11400)               # new bar for L13
    a.set_time(2000)
    a.time_played(3700)                # next heartbeat
    assert a.session()[-1]["lvl"] == 13


# ── the analogous xp/xpmax logout carry-forward (the guard the level fix mirrors) ──
def test_logout_carries_forward_xp_when_teardown_reads_zero():
    """The existing zero-read guard (ADR 0080): UnitXP/UnitXPMax return 0 during teardown.
    Below the cap, the logout sample must carry the last real xp/xpmax forward rather than
    storing the spurious 0."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)
    a.set_time(1000)
    a.login()                          # ADR 0580: the real client always fires PLAYER_LOGIN, so xpBar exists
    a.time_played(3600)
    assert a.session()[-1]["xp"] == 9000
    assert a.session()[-1]["xpmax"] == 11400

    a.set_xp(0, 0)                     # teardown zero-read
    a.set_time(2000)
    a.logout()

    last = a.session()[-1]
    assert last["xp"] == 9000
    assert last["xpmax"] == 11400


# ── ADR 0133: rested-XP pool + rest state ride the session sample ────────────
# These RED until appendSession() reads GetXPExhaustion()/IsResting()/GetRestState()
# into ["rested"]/["resting"]/["reststate"] on each sample. Today those keys are simply
# absent from the emitted sample → every assertion below KeyErrors / mismatches.

def test_schema_version_bumped_to_22_for_xp_gains():
    """ADR 0117 adds the `["xp_gains"]` section, bumping SCHEMA_VERSION 21 → 22 (same
    new-section convention as 0133's 20 → 21). Later facet ADRs advance it further (0145 →
    23, 0114 death capture → 24, 0160 narrow loot/quest → 25), so after any capture the emitted
    DB must carry the addon's current live version."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)
    a.set_time(1000)
    a.time_played(3600)
    assert a.db()["v"] == SCHEMA_VERSION   # derived from the addon SCHEMA_VERSION (single source of truth)


def test_session_captures_rested_pool_when_rested():
    """A rested character (rested=1500, resting=true, reststate=1): the latest session
    sample carries the banked pool, the resting flag coerced to 1, and the rest stateID."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)
    a.set_rested(1500, resting=True, reststate=1)
    a.set_time(1000)
    a.time_played(3600)

    s = a.session()[-1]
    assert s["rested"] == 1500
    assert s["resting"] == 1
    assert s["reststate"] == 1


def test_session_rested_nil_coerces_to_zero_below_cap():
    """Not rested below the cap: GetXPExhaustion() returns nil (rested mock left unset).
    The sample must record a real 0 (the `rested or 0` coercion), NOT nil/absent —
    a clean "fully drained" zero distinct from a pre-capture NULL."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)          # below cap (xpmax > 0); rested left unset → nil
    a.set_time(1000)
    a.time_played(3600)

    s = a.session()[-1]
    assert s["rested"] == 0


def test_session_not_resting_coerces_to_zero():
    """IsResting() false → the sample records resting=0 (boolean→0 coercion), and an unset
    rest stateID reads as the normal state (2) from GetRestState()."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)
    a.set_rested(None, resting=False)   # explicitly not resting
    a.set_time(1000)
    a.time_played(3600)

    s = a.session()[-1]
    assert s["resting"] == 0
    assert s["reststate"] == 2


def test_logout_carries_forward_rested_when_teardown_reads_zero():
    """The teardown carry-forward guard (ADR 0133): a trustworthy live sample with
    rested>0/resting=1/reststate=1, then a logout teardown zero-read (set_xp(0,0)). When
    the guard carries xp/xpmax forward, it must ALSO carry rested/resting/reststate forward
    so the logout row is internally consistent — NOT a spurious drained 0. Mirrors
    test_logout_carries_forward_xp_when_teardown_reads_zero."""
    a = load_addon(player_level=13)
    a.set_xp(9000, 11400)
    a.set_rested(1500, resting=True, reststate=1)
    a.set_time(1000)
    a.login()                       # ADR 0580: PLAYER_LOGIN takes the xpBar reading
    a.time_played(3600)
    assert a.session()[-1]["rested"] == 1500

    a.set_xp(0, 0)                  # teardown zero-read (below cap)
    a.set_time(2000)
    a.logout()

    last = a.session()[-1]
    assert last["xp"] == 9000          # xp carried by the existing guard (anchor sanity)
    assert last["rested"] == 1500
    assert last["resting"] == 1
    assert last["reststate"] == 1
