"""ADR 0465 -- each Legacy reading records the pool it was read in, Lua addon side (red phase,
ADR 0139).

Ratified interface (the red plan binds): `Legacy.lua` reads `C_GameRules.IsHardcoreActive()` once
per capture function call (`capturePoints`, `captureBuild`, `captureChallenges`) and writes
`hardcore = <bool>` on the appended `legacyPoints` row, `legacyBuild` and `legacyChallenges`;
when `C_GameRules` or the function is missing, the call raises, or the answer is not a non-secret
boolean, the key is absent. A points reading is appended when it differs from the newest reading
of its OWN pool (`hardcore` equal, nil equal only to nil). `SCHEMA_VERSION` is 120.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon

CONFIG = 6714372
TREE_IDS = (1187, 1188, 1189)
BAD_MODES = ["no_namespace", "no_function", "raises", "secret", "string", "number", None]


def _boot(**kw):
    a = load_addon(client="forever", **kw)
    _stage(a)
    return a


def _stage(a, earned=16, out_of=81, cap=16):
    a.set_legacy_constants()
    a.set_legacy_account(earned=earned, out_of=out_of, cap=cap)
    a.set_legacy_config(CONFIG)
    a.set_legacy_pool(CONFIG, 16, 16, 0)
    a.set_legacy_staged(CONFIG, False)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Played in the WoW: Forever Beta",
                                 "completed": True, "was_earned_by_me": True, "points": 16,
                                 "criteria": []}])


def _recapture(a):
    """A relogin (the points reading, the build and the challenges all recapture)."""
    a.fire("PLAYER_LOGIN")
    a.flush_timers()


def _pairs(a):
    return [(r.get("hardcore"), r["earned"]) for r in a.legacy_points()]


def test_hardcore_true_is_stamped_on_points_build_and_challenges():
    """[RED] A Hardcore answer rides on all three sections."""
    a = _boot()
    a.set_hardcore_active(True)
    a.login()
    a.flush_timers()
    assert a.legacy_points()[-1].get("hardcore") is True
    assert a.legacy_build().get("hardcore") is True
    assert a.legacy_challenges().get("hardcore") is True


def test_hardcore_false_is_stamped_not_omitted():
    """[RED] The faithful default (false) is recorded as false, never left out."""
    a = _boot()
    a.login()
    a.flush_timers()
    for section in (a.legacy_points()[-1], a.legacy_build(), a.legacy_challenges()):
        assert "hardcore" in section and section["hardcore"] is False


@pytest.mark.parametrize("mode", BAD_MODES)
def test_unreadable_answer_omits_the_field_and_still_captures(mode):
    """[RED] A missing namespace/function, a raise, a secret or a non-boolean leaves the key
    absent while the sections themselves are written as usual and no Lua error surfaces."""
    a = _boot()
    a.set_hardcore_active(mode)
    a.login()
    a.flush_timers()
    (row,) = a.legacy_points()
    assert (row["earned"], row["outOf"], row["cap"]) == (16, 81, 16)
    assert a.legacy_build()["pool"] == {"quantity": 16, "maxQuantity": 16, "spent": 0}
    assert 64283 in a.legacy_challenges()["challenges"]
    for section in (row, a.legacy_build(), a.legacy_challenges()):
        assert "hardcore" not in section
    assert a.error_handler_calls() == []


def test_durability_repair_rule_unaffected_by_hardcore_modes():
    """[GUARD] A raising IsHardcoreActive never disturbs the Durability repair-disabled rule,
    and restoring the namespace keeps IsHardcoreActive."""
    a = load_addon(client="forever")
    a.set_hardcore_active("raises")
    a.set_repair_disabled(True)
    assert bool(a.g.C_GameRules.IsGameRuleActive(a.g.Enum.GameRule.RepairArmorDisabled)) is True
    a.set_repair_disabled(None)
    a.set_repair_disabled(False)
    assert a.g.C_GameRules.IsHardcoreActive is not None


def test_same_pool_same_triple_relogin_appends_nothing():
    """[RED] Two logins and a trait update in one pool with an unchanged triple: one row."""
    a = _boot()
    a.login()
    _recapture(a)
    a.fire("TRAIT_CONFIG_UPDATED", CONFIG)
    assert len(a.legacy_points()) == 1
    assert a.legacy_points()[0].get("hardcore") is False


def test_alternating_pools_same_triple_append_one_row_per_pool_then_stop():
    """[RED] A Hardcore and a shared character alternating logins fill two rows, not the ring."""
    a = _boot()
    a.set_hardcore_active(True)
    a.login()
    for i in range(150):
        a.set_hardcore_active(i % 2 == 1)
        _recapture(a)
    assert len(a.legacy_points()) == 2
    assert {r.get("hardcore") for r in a.legacy_points()} == {True, False}


def test_changed_triple_appends_only_in_its_own_pool():
    """[RED] Each pool compares against its own newest reading only."""
    a = _boot()
    a.set_hardcore_active(False)
    a.login()                                    # F 16
    a.set_hardcore_active(True)
    _recapture(a)                                # T 16 (differs from F? no: own pool has none)
    a.set_legacy_account(earned=17, out_of=81, cap=17)
    _recapture(a)                                # T 17
    a.set_hardcore_active(False)
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _recapture(a)                                # F 16: same as its pool's newest, nothing
    a.set_legacy_account(earned=18, out_of=81, cap=18)
    _recapture(a)                                # F 18
    assert _pairs(a) == [(False, 16), (True, 16), (True, 17), (False, 18)]


def test_missing_field_compares_equal_only_to_missing():
    """[RED] A row written before the field existed matches only a reading with no answer."""
    old = _boot()
    old.set_hardcore_active("no_namespace")
    old.login()
    assert "hardcore" not in old.legacy_points()[0]

    a = load_addon(client="forever", saved_vars={"Ironledger_CaptureDB": old.db()})
    _stage(a)
    a.set_hardcore_active(False)
    a.login()
    assert _pairs(a) == [(None, 16), (False, 16)]
    a.set_hardcore_active(None)
    _recapture(a)
    assert _pairs(a) == [(None, 16), (False, 16)]


def test_ring_cap_200_evicts_oldest_regardless_of_pool():
    """[GUARD] 205 changing readings across both pools keep the newest 200."""
    a = _boot()
    a.set_hardcore_active(False)
    a.login()
    for i in range(2, 206):
        a.set_hardcore_active(i % 2 == 0)
        a.set_legacy_account(earned=i, out_of=300, cap=i)
        _recapture(a)
    rows = a.legacy_points()
    assert len(rows) == 200
    assert [r["earned"] for r in rows] == list(range(6, 206))


def test_build_and_challenges_pool_is_latest_wins_and_does_not_stick():
    """[RED] A later capture with no answer drops the earlier stamp from both sections."""
    a = _boot()
    a.set_hardcore_active(True)
    a.login()
    a.flush_timers()
    assert a.legacy_build().get("hardcore") is True       # the stamp existed
    a.set_hardcore_active("raises")
    a.fire("TRAIT_CONFIG_UPDATED", CONFIG)
    _recapture(a)
    a.fire("CRITERIA_UPDATE")
    a.flush_timers()
    assert "hardcore" not in a.legacy_build()
    assert "hardcore" not in a.legacy_challenges()


def test_withheld_build_leaves_prior_build_untouched():
    """[GUARD] A recapture withheld for staged changes does not restamp the build."""
    a = _boot()
    a.set_hardcore_active(True)
    a.login()
    a.flush_timers()
    before = a.legacy_build()
    a.set_legacy_staged(CONFIG, True)
    a.set_hardcore_active(False)
    a.fire("TRAIT_CONFIG_UPDATED", CONFIG)
    assert a.legacy_build() == before
    assert before.get("hardcore", True) is True


def test_unarmed_client_never_asks_for_the_pool():
    """[GUARD] With no Legacy ids the arm is unarmed: nothing written, the pool never read."""
    a = load_addon(client="forever")
    a.login()
    a.flush_timers()
    a.fire("TRAIT_CONFIG_UPDATED", CONFIG)
    assert a.legacy_points() == []
    assert a.legacy_build() is None
    assert a.legacy_challenges() is None
    assert a.hardcore_calls() == 0


def test_each_capture_reads_the_pool_once_per_call():
    """[RED] One matching trait update runs the points and build captures: two reads."""
    a = _boot()
    a.login()
    a.flush_timers()
    before = a.hardcore_calls()
    a.fire("TRAIT_CONFIG_UPDATED", CONFIG)
    assert a.hardcore_calls() - before == 2


def test_schema_version_is_at_least_120():
    """[GUARD] The addon's schema version moved to 120 here and a login stamps it; later
    ADRs move it on (0481 pins 121 exactly), so this keeps only the floor."""
    a = load_addon(client="forever")
    a.login()
    assert a.db()["v"] >= 120
