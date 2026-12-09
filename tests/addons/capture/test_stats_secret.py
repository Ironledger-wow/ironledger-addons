"""Host-side specs for ADR 0332 ("a secret value is never stored or computed on"),
authored by red-phase (ADR 0139) from the synthesized L2-adversarial/L3-stateful test
plan. These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on the `["stats"]` snapshot (ADR 0126/0300) plus the
new `PLAYER_REGEN_ENABLED` retry surface (ADR 0332 D3) — no `SCHEMA_VERSION` bump, no
new addon public surface: everything here is black-box through `Addon(...)` and
`Ironledger_CaptureDB`, per the ratified interface.

Harness additions this same pass makes (`tests/wow_addon_harness.py`, all additive):
  * `MOCK.SECRET_VALUE` — one reusable sentinel table (metatable raises the client's
    measured "attempt to perform arithmetic on a secret number value" on every
    arithmetic/comparison/concat metamethod; `__tostring` -> "<secret number>"; a plain
    `__secret__` field lets `_to_py` detect it without a Lua call). `type()` is left
    alone (both design lenses: unmeasured, out of scope).
  * The global `issecretvalue(v)` (true iff `v` IS the sentinel), added to
    `_TOGGLABLE_API`/`forever.json`'s `api` — absent (nil) on every `classic_era*`
    profile, exactly as D1 requires.
  * Every stat accessor `captureStats` reads now checks a NEW `MOCK.statSecret` table
    (mirroring the existing `MOCK.statApiAbsent` idiom + accessor-name keys) BEFORE its
    existing absent-check, and returns the sentinel in every numeric slot it would
    otherwise fill: `Addon.set_stat_secret(*names)` / `Addon.clear_stat_secret(*names)`,
    plus `Addon.set_stats_restricted(flag: bool)` (mark/unmark ALL of them at once — the
    harness's model of "the whole sheet is secret because we're in combat").
  * `_to_py` (and therefore `char()`/`db()`/`stats()`) drops a stored secret's key
    entirely — rendered ABSENT, never `None` — exactly as the client's own SavedVariables
    serializer does (measured in ADR 0332's Context: `["in_combat_stat"] = nil --[[
    secret value ]]`, i.e. the key vanishes on the next read).
  * `Addon.player_regen_enabled()` = `self.fire("PLAYER_REGEN_ENABLED")`.
`flush_timers()` (pre-existing, ADR 0126) settles the stats debounce throughout, exactly
as in `test_addon_stats.py`.

At authoring time `captureStats` does not call `issecretvalue` at all, and no
`PLAYER_REGEN_ENABLED` handler exists — so every [RED] test below fails because the
feature is MISSING, in one of two right-reason shapes:
  * an accessor whose secret value never reaches arithmetic (e.g. `UnitArmor`,
    `GetParryChance`, `GetSpellBonusDamage`) is stored as-is; the harness then renders
    that ONE field absent on read-back, so today's addon writes a fresh, otherwise-
    complete sheet where the plan requires the WHOLE sheet to stay untouched — a clean
    `assert ... == prior` **AssertionError**.
  * an accessor whose secret value the code combines with `+`/`-` (`UnitAttackPower`,
    or the aggregate `set_stats_restricted(True)`) hits the sentinel's `__add`
    metamethod, which raises the measured Lua error UNCAUGHT (the debounced
    `C_Timer.After` closure is not wrapped in the ADR 0331 `guarded()` dispatcher), so
    `flush_timers()` itself raises a `lupa.LuaError` — reproducing, character for
    character, the exact crash ADR 0332's Context section measured at
    `Ironledger_Capture.lua:2993`.
Both are the feature being absent, never a harness/test bug (confirmed directly against
the unmodified addon while authoring this file — see the red-phase report).

Two re-tags from the synthesized plan, both because the described SCENARIO (not the
assertion) empirically behaves the opposite of its plan tag against today's unmodified
addon (verified directly, not assumed):
  * `test_restriction_lifting_before_debounce_settles_captures_normally` was planned
    [RED]; today's addon has no arm-time secrecy check to begin with, so arming while
    secret and settling once the restriction lifts already produces a normal, complete
    capture with no error — it PASSES today. Retagged [GUARD]: it pins the correct
    settle-time-not-arm-time check ordering against a plausible but WRONG future fix
    (checking secrecy at arm time), and must keep passing once D1-D3 land.
  * `test_no_ticker_is_created_while_restricted` was planned [GUARD]; its own arrange
    (`set_stats_restricted(True)` + a trigger + `flush_timers()`, to first put a skip in
    place) hits the UnitAttackPower/UnitDefenseSkill arithmetic raise above and crashes
    before the ticker assertion is ever reached — it does NOT pass today. Retagged
    [RED]: once D1/D2 make that arrange safe, D3's "nothing polls" property is then a
    genuine assertion.
"""
from __future__ import annotations


from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon


# ══════════════════════════════════════════════════════════════════════════════
# Harness pins [GUARD] — the new mock mechanism itself, independent of the addon
# ══════════════════════════════════════════════════════════════════════════════
def test_secret_sentinel_raises_on_arithmetic_and_is_detected_by_issecretvalue():
    """[GUARD] (source: L3) If this is wrong every other test below is meaningless — it
    isolates "the harness models a secret" from "the addon detects a secret"."""
    a = load_addon(client="forever")
    assert a.g.issecretvalue(5) is False
    assert a.g.issecretvalue(a.g.MOCK.SECRET_VALUE) is True
    try:
        a.lua.execute("return MOCK.SECRET_VALUE + 1")
        raised = False
    except Exception as exc:  # lupa.LuaError
        raised = True
        assert "secret" in str(exc)
    assert raised
    text = a.lua.execute("return tostring(MOCK.SECRET_VALUE)")
    assert text is not None


def test_forever_profile_has_issecretvalue_global():
    """[GUARD] (source: L3) D1's existence gate, positive control; also proves the
    forever.json fixture edit landed."""
    a = load_addon(client="forever")
    assert a.g.issecretvalue is not None


def test_stored_secret_reads_back_as_absent():
    """[GUARD] (source: L2) D4 mechanism pin: the harness's read-back layer renders a
    stored secret as a MISSING key, independent of any addon logic — every D2
    "skip and preserve prior" test above trusts this plumbing."""
    a = load_addon(client="forever")
    a.set_stats(str=45, armor=3500)
    a.equipment_changed()
    a.flush_timers()
    a.lua.execute(
        f'Ironledger_CaptureDB.chars["{REALM}.Bob"].stats.armor = MOCK.SECRET_VALUE')
    s = a.stats()
    assert s is not None
    assert "armor" not in s
    assert s["str"] == 45


def test_player_regen_enabled_is_registered_on_era():
    """[RED] (source: L2, registration half) D3's new always-on registration
    (`PLAYER_REGEN_ENABLED` exists on every client, Era included) must land — split out
    of the combined L2 case per the synthesized plan's own note, since today nothing
    registers this event at all."""
    a = load_addon()
    assert a.is_registered("PLAYER_REGEN_ENABLED") is True


def test_player_regen_enabled_inert_on_era_with_nothing_pending():
    """[GUARD] (source: L2, inert half) Firing an event nobody has armed a retry for
    must stay harmless — trivially true today because the event isn't even registered
    yet, and must stay true once it is."""
    a = load_addon()
    a.player_regen_enabled()
    assert a.pending_timer_count() == 0
    assert a.error_handler_calls() == []


def test_genuinely_absent_accessor_out_of_combat_keeps_adr_0300_degraded_semantics_unchanged():
    """[GUARD] (sources: L2 + L3, converged on the same boundary) A genuinely ABSENT
    accessor (not secret, not restricted) must still just nil its own field and list
    itself in `degraded`, sheet written — proving D1/D2's new gate sits ON TOP of, not
    INSTEAD of, ADR 0300's existing pcall-degrade path. Already true today: nothing
    here touches the secret channel at all."""
    a = load_addon(client="forever")
    a.set_stats(str=45)
    a.set_stats_restricted(False)
    a.set_stat_api_absent("GetBlockChance")
    a.equipment_changed()
    a.flush_timers()
    s = a.stats()
    assert s is not None
    assert "blockPct" not in s
    assert sorted(s["degraded"]) == ["GetBlockChance"]
    assert s["str"] == 45


# ══════════════════════════════════════════════════════════════════════════════
# D2 [RED] — the stat sheet is all or nothing
# ══════════════════════════════════════════════════════════════════════════════
def test_all_stat_accessors_secret_skips_the_whole_sheet_and_preserves_prior():
    """[RED] (source: L2) The headline D2 property: every accessor secret at once ->
    nothing written, prior snapshot intact, no error raised. TODAY: nothing guards the
    arithmetic-bearing reads (ap/rap/defense) against a secret, so settling the debounce
    raises the measured "attempt to perform arithmetic on a secret number value"
    UNCAUGHT (the debounce closure isn't wrapped in ADR 0331's `guarded()`) — this
    IS the missing feature, reproduced character for character."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    prior = a.stats()
    a.set_stats(str=99, ap=999)
    a.set_stats_restricted(True)

    a.unit_stats()
    a.flush_timers()
    assert a.stats() == prior
    assert a.error_handler_calls() == []


def test_first_ever_snapshot_attempted_in_combat_stays_absent_not_empty_table():
    """[RED] (source: L2) A brand-new character's first stat capture, taken while
    restricted, must leave the section wholly UNWRITTEN, not `{}`. TODAY: the same
    uncaught arithmetic raise as above fires on the very first attempt."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stats_restricted(True)

    a.equipment_changed()
    a.flush_timers()
    assert a.stats() is None
    assert a.error_handler_calls() == []


def test_secret_on_attack_power_writes_nothing_and_raises_no_arithmetic_error():
    """[RED] (source: L2) The one accessor whose captureStats computation DOES do
    arithmetic (`ap = apBase + apPos - apNeg`) — the sentinel raising IS the detector:
    a correct fix never reaches that line for a secret input. TODAY it does, and the
    error escapes uncaught (never reaching `error_handler_calls()`, since the debounce
    closure isn't `guarded()`-wrapped) — the exact bug ADR 0332's Context measured at
    `Ironledger_Capture.lua:2993`."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    prior = a.stats()
    a.set_stat_secret("UnitAttackPower")

    a.combat_rating_update()
    a.flush_timers()
    assert a.stats() == prior
    assert a.error_handler_calls() == []


def test_secret_on_unit_armor_skips_the_whole_sheet():
    """[RED] (source: L2) The ADR's own named example. `UnitArmor`'s returns feed NO
    arithmetic in `captureStats` (`armor` is assigned straight from the pcall's 2nd
    return) — the naive-code trap most likely to slip through unnoticed. TODAY the
    call succeeds, the sentinel is stored as `armor` (the harness then renders it
    absent on read-back), and everything ELSE in the sheet is freshly (genuinely)
    recaptured — a clean sheet inequality against `prior`, not a crash."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    prior = a.stats()
    a.set_stat_secret("UnitArmor")

    a.combat_rating_update()
    a.flush_timers()
    assert a.stats() == prior
    assert a.error_handler_calls() == []


def test_secret_on_one_schools_spell_power_skips_the_whole_sheet():
    """[RED] (source: L2) Per-school granularity: proves the whole-sheet skip
    generalizes to the schools loop (a DIFFERENT ADR-0300 mechanism than the flat
    fields) — a fix guarding only the flat reads would leak a secret through here."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    prior = a.stats()
    a.set_stat_secret("GetSpellBonusDamage(3)")

    a.unit_stats()
    a.flush_timers()
    assert a.stats() == prior
    assert a.error_handler_calls() == []


def test_single_secret_accessor_with_no_arithmetic_skips_the_whole_sheet():
    """[RED] (source: L2) The single most important adversarial case: `readStat()`'s
    existing pcall SUCCEEDS when an accessor returns a secret without raising, so a
    naive implementation would nil only `parryPct` and write everything else — this
    proves the whole-sheet skip, not a per-field nil."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    prior = a.stats()
    a.set_stat_secret("GetParryChance")

    a.unit_stats()
    a.flush_timers()
    assert a.stats() == prior
    assert a.error_handler_calls() == []


def test_secret_accessor_is_not_confused_with_an_absent_accessor():
    """[RED] (source: L2) The core L2 hazard this feature exists to close: an
    implementation that routes a secret through the EXISTING readStat/degraded pcall
    path would treat it exactly like an absent accessor (nil that one field, write
    everything else). This proves the two paths must stay genuinely distinct: an
    absent accessor still writes a fresh, otherwise-complete sheet WITH a `degraded`
    entry naming it; a secret accessor writes NOTHING at all, leaving the prior
    (absent-accessor) sheet's `degraded` untouched."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    a.set_stat_api_absent("GetDodgeChance")

    a.unit_stats()
    a.flush_timers()
    s_absent = a.stats()
    assert "dodgePct" not in s_absent
    assert sorted(s_absent["degraded"]) == ["GetDodgeChance"]
    assert s_absent["armor"] is not None

    a.clear_stat_api_absent("GetDodgeChance")
    a.set_stat_secret("GetBlockChance")
    a.combat_rating_update()
    a.flush_timers()
    s_secret = a.stats()
    assert s_secret == s_absent
    assert sorted(s_secret["degraded"]) == ["GetDodgeChance"]


# ══════════════════════════════════════════════════════════════════════════════
# D3 [RED] — a skipped snapshot is retaken when combat ends
# ══════════════════════════════════════════════════════════════════════════════
def test_regen_enabled_retakes_snapshot_after_combat_ends():
    """[RED] (source: L3) Direct pin of D3's headline sentence. TODAY: merely arming a
    debounce while `set_stats_restricted(True)` already crashes at settle (see module
    docstring) — the whole retry mechanism this ADR adds is absent."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()
    a.flush_timers()
    first = a.stats()
    a.set_stats_restricted(True)
    a.set_time(1500)
    a.unit_stats()
    a.flush_timers()          # a genuine skip, once the feature exists
    assert a.stats() == first

    a.set_stats_restricted(False)
    a.set_time(2500)
    a.player_regen_enabled()
    a.flush_timers()
    assert a.stats() != first
    assert a.stats()["ts"] == 2500
    assert a.stats()["str"] == 45


def test_regen_enabled_still_restricted_stays_pending_and_next_regen_retries():
    """[RED] (source: L3) D3's second sentence: a still-secret retry stays pending and
    a LATER `PLAYER_REGEN_ENABLED` tries again."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()
    a.flush_timers()
    first = a.stats()
    a.set_stats_restricted(True)
    a.set_time(1500)
    a.unit_stats()
    a.flush_timers()
    assert a.stats() == first

    a.set_time(1800)          # attempt 1: still restricted
    a.player_regen_enabled()
    a.flush_timers()
    assert a.stats() == first
    assert a.error_handler_calls() == []

    a.set_stats_restricted(False)   # attempt 2: restriction lifted
    a.set_time(2500)
    a.player_regen_enabled()
    a.flush_timers()
    assert a.stats() != first
    assert a.stats()["ts"] == 2500


def test_two_skips_in_one_fight_collapse_to_one_retake():
    """[RED] (source: L3) The "pending" intent must be a single boolean-shaped fact:
    two independent skip attempts in the same fight collapse to exactly ONE retake, and
    a redundant `PLAYER_REGEN_ENABLED` after that retake is a no-op."""
    a = load_addon(client="forever")
    baseline_tickers = a.active_ticker_count()   # two unrelated heartbeats run from boot
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()
    a.flush_timers()
    first = a.stats()
    a.set_stats_restricted(True)

    a.set_time(1200)
    a.equipment_changed()
    a.flush_timers()
    a.set_time(1400)
    a.combat_rating_update()
    a.flush_timers()
    assert a.stats() == first

    a.set_stats_restricted(False)
    a.set_time(2000)
    a.player_regen_enabled()
    a.flush_timers()
    retaken = a.stats()
    assert retaken != first
    assert retaken["ts"] == 2000

    a.set_time(2200)          # a redundant "combat end" — nothing pending anymore
    a.player_regen_enabled()
    assert a.pending_timer_count() == 0
    a.flush_timers()
    assert a.stats() == retaken
    assert a.active_ticker_count() == baseline_tickers


def test_login_sweep_itself_restricted_skips_and_still_arms_retry():
    """[RED] (source: L3) `PLAYER_LOGIN` is one of ADR 0126's four existing triggers;
    D2/D3 must apply uniformly regardless of WHICH trigger armed the debounce, and the
    login-time skip must ALSO arm the retry flag."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()
    a.flush_timers()
    first = a.stats()

    a.set_time(5000)
    a.set_stats_restricted(True)
    a.login()
    a.flush_timers()
    assert a.stats() == first
    assert a.error_handler_calls() == []

    a.set_stats_restricted(False)
    a.set_time(5500)
    a.player_regen_enabled()
    a.flush_timers()
    assert a.stats() != first
    assert a.stats()["ts"] == 5500


def test_reload_while_pending_loses_the_flag_but_next_login_retakes_anyway():
    """[RED] (sources: L2 + L3, merged per the synthesized plan's single combined
    description) ADR 0332 caps the implementer at "a couple of top-level locals" and
    makes no `SCHEMA_VERSION` bump, foreclosing persisting the pending flag to
    SavedVariables — so a `/reload` while a retry is owed loses it. That loss is safe:
    PLAYER_LOGIN's pre-existing, unconditional `armStatsSnapshot` call (ADR 0126,
    unchanged) supersedes it on the very next login."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()
    a.flush_timers()
    first = a.stats()
    a.set_stats_restricted(True)
    a.set_time(1500)
    a.unit_stats()
    a.flush_timers()          # a retry is owed, in memory only
    assert a.stats() == first

    a.reload()                 # every addon file-local, including the pending flag, resets
    a.set_stats_restricted(False)
    a.player_regen_enabled()
    a.flush_timers()
    assert a.pending_timer_count() == 0
    assert a.stats() == first   # still the original, unrefreshed snapshot

    a.set_time(2000)
    a.login()
    a.flush_timers()
    assert a.stats() != first
    assert a.stats()["ts"] == 2000
    assert a.stats()["str"] == 45


def test_no_ticker_is_created_while_restricted():
    """[RED, re-tagged from the plan's [GUARD] — see module docstring] "Nothing polls"
    (D3): a naive fix might reach for a repeating `C_Timer.NewTicker` to poll
    `issecretvalue` until it clears; the ADR explicitly forbids this. TODAY, simply
    reaching this scenario (arming a snapshot while fully restricted, then settling)
    crashes uncaught — this test cannot even reach the ticker assertion without D1/D2
    existing first, so it is RED, not a pre-existing guarantee."""
    a = load_addon(client="forever")
    # The addon always runs two unrelated heartbeat tickers from boot (money and session
    # liveness), so the property is "this path adds none", measured against a baseline.
    baseline_tickers = a.active_ticker_count()
    a.set_stats()
    a.equipment_changed()
    a.flush_timers()
    a.set_stats_restricted(True)
    a.unit_stats()
    a.flush_timers()          # a skip, pending armed

    a.set_time(a.g.MOCK.now + 300)
    assert a.active_ticker_count() == baseline_tickers


# ══════════════════════════════════════════════════════════════════════════════
# D3 [GUARD] — no spurious capture, and correct check-time ordering
# ══════════════════════════════════════════════════════════════════════════════
def test_regen_enabled_with_nothing_pending_takes_no_snapshot():
    """[GUARD] (source: L3) `PLAYER_REGEN_ENABLED` with nothing pending must NEVER take
    a spurious snapshot. RED today only in the trivial sense that the event isn't
    registered at all (so this is inert by construction); genuinely GUARD, since firing
    it changes nothing either way, before or after the feature lands."""
    a = load_addon(client="forever")
    a.set_stats()

    a.player_regen_enabled()
    assert a.pending_timer_count() == 0
    assert a.stats() is None


def test_restriction_lifting_before_debounce_settles_captures_normally():
    """[GUARD, re-tagged from the plan's [RED] — see module docstring] L3 ordering
    pin: the secrecy check must run at SETTLE time (inside the debounced callback),
    not at arm/trigger time. TODAY there is no arm-time check to begin with, so this
    scenario already captures normally and must keep doing so once D1 exists — it
    guards against a plausible but WRONG future fix that checks secrecy too early."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()
    a.flush_timers()
    first = a.stats()

    a.set_stats_restricted(True)
    a.set_time(3000)
    a.equipment_changed()      # armed WHILE restricted
    a.set_stats_restricted(False)   # restriction lifts before the timer fires
    a.flush_timers()           # settle reads LIVE, now-unrestricted values
    s = a.stats()
    assert s != first
    assert s["ts"] == 3000
    assert s["str"] == 45
    assert a.error_handler_calls() == []
