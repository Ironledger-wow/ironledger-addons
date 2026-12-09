"""ADR 0356 D6/D5/R2/R7 -- respecs, spec-group switches, sequences and `dominantSpec`, Lua
addon side (red phase, ADR 0139).

A respec is a REGRESSION OF THE SPENT TOTAL WITHIN ONE SPEC GROUP (the 0115 rule applied per
group); a switch of the active group, a Legacy commit and a staged or not-ready read are never
one. The reset fee is learned late (R2): the `["respecs"]` entry is written when the regression
is detected and its `moneyAfter` is re-read at the first `PLAYER_MONEY` within 2 s (inclusive) of
that detection, measured by `GetTime()`.

Right-reason red: no trait snapshot is ever written today, so each scenario fails on its first
"a snapshot exists" precondition.
"""
from __future__ import annotations

import pytest

from tests.talent_trait_support import (
    AFF, CFG, CFG2, DEMO, DEST, GROUPS, LEGACY_CFG, TREE, as_list, boot, node, spec_groups,
    stage_class, stage_legacy, tabs_of, warlock_nodes, with_ranks)

ZERO = {105916: 0, 105919: 0, 105920: 0, 105921: 0, 105924: 0}


def _read(a, ts, event="TRAIT_CONFIG_UPDATED", *args):
    a.set_time(ts)
    a.fire(event, *(args or ((CFG,) if event == "TRAIT_CONFIG_UPDATED" else ())))
    t = a.talents()
    assert t is not None, "no ['talents'] snapshot was written"
    return t


def _two_groups(a, g2_ranks=None):
    stage_class(a, num=2, active=1, combat={1: CFG, 2: CFG2})
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG2, TREE, with_ranks(warlock_nodes(), g2_ranks or {105924: 2}))


# =============================================================================
# D6: a regression within one spec group
# =============================================================================

def test_a_regression_within_a_group_writes_one_respec_with_spec_group_and_prior_tabs():
    a = boot()
    a.set_money(9664)
    prior = _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    a.set_money(7054)
    _read(a, 2000)
    entries = a.respec_entries()
    assert len(entries) == 1
    r = entries[0]
    assert (r["ts"], r["specGroup"], r["moneyBefore"], r["moneyAfter"]) == (2000, 1, 9664, 7054)
    assert as_list(r["priorBuild"]["tabs"]) == tabs_of(spec_groups(prior)[0]), (
        "the abandoned tabs are the prior group's tabs as stored, ids included")
    assert as_list(r["priorBuild"]["tabs"])[0]["traitGroupId"] == AFF


def test_a_free_reset_records_a_cost_of_zero():
    a = boot()
    a.set_money(9664)
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    _read(a, 2000)
    r = a.respec_entries()[0]
    assert r["moneyBefore"] == r["moneyAfter"] == 9664


@pytest.mark.parametrize("after", [{105924: 5}, {105930: 2}, {105924: 4, 105874: 1}])
def test_an_equal_or_larger_total_writes_no_respec(after):
    """12 -> 12 again, 12 -> 14, and 12 -> 12 with the points moved (a swap the total-only
    rule cannot see, as in 0115)."""
    a = boot()
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), after))
    t = _read(a, 2000)
    assert a.respec_entries() == [] and t["ts"] == 2000


def test_a_legacy_commit_and_a_legacy_wipe_write_no_respec():
    a = boot()
    _read(a, 1000)
    stage_legacy(a, spent={1188: [(110298, 5)]})
    _read(a, 2000, "TRAIT_CONFIG_UPDATED", LEGACY_CFG)
    stage_legacy(a)
    _read(a, 3000, "TRAIT_CONFIG_UPDATED", LEGACY_CFG)
    assert a.respec_entries() == []
    assert len(a.talent_builds()) == 2
    assert [t["spent"] for t in tabs_of(spec_groups(a.talents())[0])] == [12, 0, 0]


def test_only_the_regressed_group_gets_an_entry():
    a = boot()
    _two_groups(a, {105921: 0, 105920: 0})
    _read(a, 1000)
    a.set_trait_nodes(CFG2, TREE, with_ranks(warlock_nodes(), ZERO))
    _read(a, 2000)
    entries = a.respec_entries()
    assert len(entries) == 1 and entries[0]["specGroup"] == 2
    assert [t["spent"] for t in as_list(entries[0]["priorBuild"]["tabs"])] == [7, 0, 0], (
        "group 2's prior tabs only, never group 1's")


def test_a_rise_in_one_group_does_not_mask_a_fall_in_the_other():
    a = boot()
    _two_groups(a, {105924: 5})
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))      # group 1: 13
    a.set_trait_nodes(CFG2, TREE, with_ranks(warlock_nodes(), {105924: 2}))     # group 2: 9 < 12
    _read(a, 2000)
    assert [e["specGroup"] for e in a.respec_entries()] == [2]


def test_both_groups_regressing_in_one_snapshot_write_two_entries_in_ascending_spec_group():
    a = boot()
    _two_groups(a, {})
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    a.set_trait_nodes(CFG2, TREE, with_ranks(warlock_nodes(), ZERO))
    _read(a, 2000)
    assert [(e["specGroup"], e["ts"]) for e in a.respec_entries()] == [(1, 2000), (2, 2000)]


def test_a_group_present_in_only_one_snapshot_is_not_compared():
    a = boot()
    _read(a, 1000)                                                # group 1 only
    _two_groups(a, {105924: 1})                                   # group 2 appears (level 40)
    _read(a, 2000)
    assert a.respec_entries() == [] and len(spec_groups(a.talents())) == 2
    stage_class(a)                                                # ... and is gone again
    _read(a, 3000)
    assert a.respec_entries() == [] and len(spec_groups(a.talents())) == 1


def test_a_withheld_read_cannot_write_a_respec():
    a = boot()
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    a.set_trait_config(CFG, tree_ids=(TREE,), staged=True)
    a.set_time(2000)
    a.fire("TRAIT_CONFIG_UPDATED", CFG)
    a.fire("PLAYER_TALENT_UPDATE")
    assert a.respec_entries() == [] and a.talents()["ts"] == 1000


def test_a_not_ready_read_of_an_empty_build_is_never_booked_as_a_respec():
    a = boot()
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    a.g.MOCK_TRAIT_SET("activeConfig", None)
    a.set_time(2000)
    a.fire("PLAYER_TALENT_UPDATE")
    assert a.respec_entries() == [] and a.talents()["ts"] == 1000


def test_a_respec_is_detected_across_sessions_from_the_persisted_snapshot():
    a = boot()
    a.set_money(7115)
    _read(a, 1000)
    a.reload()
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    a.set_money(7000)
    a.set_time(5000)
    a.login()
    entries = a.respec_entries()
    assert len(entries) == 1
    assert (entries[0]["ts"], entries[0]["moneyBefore"], entries[0]["moneyAfter"]) == (5000, 7115, 7000)
    assert [t["spent"] for t in as_list(entries[0]["priorBuild"]["tabs"])] == [12, 0, 0]


def test_a_reload_with_the_same_points_is_no_respec():
    a = boot()
    _read(a, 1000)
    a.reload()
    a.set_time(5000)
    a.login()
    assert a.respec_entries() == [] and a.talents()["ts"] == 5000


def test_the_redundant_follow_up_event_does_not_duplicate_the_respec():
    a = boot()
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    _read(a, 2000)
    _read(a, 2001, "PLAYER_TALENT_UPDATE")
    _read(a, 2002, "TRAIT_CONFIG_UPDATED", CFG)
    assert len(a.respec_entries()) == 1


# =============================================================================
# D5/D6: a switch of the active group
# =============================================================================

@pytest.mark.parametrize("event", ["ACTIVE_COMBAT_CONFIG_CHANGED", "TRAIT_CONFIG_LIST_UPDATED",
                                   "PLAYER_TALENT_UPDATE"])
def test_a_switch_of_the_active_group_resnapshots_and_writes_no_respec(event):
    a = boot()
    _two_groups(a, {105924: 1})
    before = _read(a, 1000)
    fps = [g["fingerprint"] for g in spec_groups(before)]
    a.set_spec_groups(num=2, active=2, combat_configs={1: CFG, 2: CFG2}, active_config=CFG)
    after = _read(a, 2000, event, *((CFG2,) if event == "ACTIVE_COMBAT_CONFIG_CHANGED" else ()))
    assert after["activeSpecGroup"] == 2 and after["ts"] == 2000
    assert [tabs_of(g) for g in spec_groups(after)] == [tabs_of(g) for g in spec_groups(before)]
    assert a.respec_entries() == []
    b = {e["fingerprint"]: e for e in a.talent_builds()}
    assert set(b) == set(fps)
    assert all((e["firstSeen"], e["lastSeen"]) == (1000, 2000) for e in b.values())


# =============================================================================
# R2: a paid reset's cost waits for the fee
# =============================================================================

def _wipe(a, t0, money_before=9664):
    """The measured class wipe, up to the point of detection: CONFIRM_TALENT_WIPE(100, 1),
    then PLAYER_TALENT_UPDATE and ACTIVE_TALENT_GROUP_CHANGED(1, 1) in ONE frame with the
    spent total already 0 and the fee not yet taken."""
    a.set_money(money_before)
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ZERO))
    a.set_time(t0)
    a.set_gettime(float(t0))
    a.fire("CONFIRM_TALENT_WIPE", 100, 1)
    a.fire("PLAYER_TALENT_UPDATE")
    a.fire("ACTIVE_TALENT_GROUP_CHANGED", 1, 1)


def _fee(a, t0, delay, money):
    a.set_gettime(t0 + delay)
    a.set_money(money)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _finish(a, t):
    a.fire("TRAIT_CONFIG_UPDATED", CFG)
    a.fire("PLAYER_TALENT_UPDATE")
    a.flush_timers()


def test_a_paid_class_wipe_writes_one_respec_whose_money_after_is_the_post_fee_balance():
    a = boot()
    _wipe(a, 5000)
    assert len(a.respec_entries()) == 1, "written at detection"
    _fee(a, 5000, 0.376, 9564)
    _finish(a, 5001)
    entries = a.respec_entries()
    assert len(entries) == 1
    r = entries[0]
    assert (r["ts"], r["specGroup"], r["moneyBefore"], r["moneyAfter"]) == (5000, 1, 9664, 9564)
    assert [t["spent"] for t in as_list(r["priorBuild"]["tabs"])] == [12, 0, 0]


def test_a_class_wipe_keeps_the_pre_wipe_build_and_appends_the_empty_one():
    a = boot()
    _wipe(a, 5000)
    _fee(a, 5000, 0.376, 9564)
    _finish(a, 5001)
    b = {e["fingerprint"]: e for e in a.talent_builds()}
    from tests.talent_trait_support import MEASURED_FP
    assert set(b) == {MEASURED_FP, 21712}
    assert b[MEASURED_FP]["lastSeen"] == 1000 and b[21712]["firstSeen"] == 5000


def test_without_a_player_money_the_detection_time_read_stands_and_a_free_reset_costs_zero():
    a = boot()
    _wipe(a, 5000)
    _finish(a, 5001)
    r = a.respec_entries()[0]
    assert r["moneyBefore"] == r["moneyAfter"] == 9664


def test_a_player_money_two_and_a_half_seconds_after_detection_does_not_change_it():
    a = boot()
    _wipe(a, 5000)
    _fee(a, 5000, 2.5, 9564)
    assert a.respec_entries()[0]["moneyAfter"] == 9664


def test_a_player_money_exactly_two_seconds_after_detection_does_change_it():
    a = boot()
    _wipe(a, 5000)
    _fee(a, 5000, 2.0, 9564)
    assert a.respec_entries()[0]["moneyAfter"] == 9564


def test_only_the_first_player_money_inside_the_window_is_taken():
    a = boot()
    _wipe(a, 5000)
    _fee(a, 5000, 0.376, 9564)
    _fee(a, 5000, 1.0, 9000)
    assert a.respec_entries()[0]["moneyAfter"] == 9564


# =============================================================================
# D5: stray events
# =============================================================================

def test_a_level_up_alone_takes_no_snapshot():
    a = boot()
    _read(a, 1000)
    a.set_time(2000)
    a.fire("PLAYER_LEVEL_UP", 17, 0, 0, 1)
    assert a.talents()["ts"] == 1000 and a.respec_entries() == []


def test_the_section_stores_no_maximum_points_figure():
    a = boot()
    a.set_legacy_pool(CFG, 0, 12, 12)       # the client's own maximum for the class tree
    t = _read(a, 1000)
    assert set(t) == {"ts", "gold", "activeSpecGroup", "specGroups"}
    assert set(spec_groups(t)[0]) == {"specGroup", "fingerprint", "tabs"}


# =============================================================================
# R7: dominantSpec reads the active group's tabs of the last snapshot written
# =============================================================================

def _run(a, t0=2000, t1=2500):
    a.set_time(t0)
    a.enter_instance(43)
    a.fire("PLAYER_ENTERING_WORLD")
    a.set_time(t1)
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")
    runs = a.char()["dungeons"]
    return runs[max(runs)]


def test_the_run_is_stamped_with_the_active_groups_dominant_tab():
    a = boot()
    _read(a, 1000)
    run = _run(a)
    assert run["pspec"] == "Affliction" and run["pspecPts"] == 12


def test_the_stamp_follows_the_active_group_when_the_groups_differ():
    def build(active):
        a = boot()
        everything = warlock_nodes() + [node(1, DEST, 0, 7)]
        stage_class(a, everything, num=2, active=active, combat={1: CFG, 2: CFG2})
        a.set_trait_config(CFG2, tree_ids=(TREE,))
        a.set_trait_nodes(CFG2, TREE, with_ranks(everything, {**ZERO, 1: 7}))
        _read(a, 1000)
        return _run(a)
    r1, r2 = build(1), build(2)
    assert (r1["pspec"], r1["pspecPts"]) == ("Affliction", 12)
    assert (r2["pspec"], r2["pspecPts"]) == ("Destruction", 7)


def test_a_tie_goes_to_the_lower_order_index_whatever_order_the_client_lists_the_groups():
    a = boot()
    a.set_trait_groups(TREE, [GROUPS[2], GROUPS[1], GROUPS[0]])
    a.set_trait_nodes(CFG, TREE, [node(1, DEMO, 6, 6), node(2, AFF, 6, 6), node(3, DEST, 1, 1)])
    _read(a, 1000)
    run = _run(a)
    assert (run["pspec"], run["pspecPts"]) == ("Affliction", 6)


def test_the_stamp_reads_the_last_written_snapshot_not_the_live_client():
    a = boot()
    _read(a, 1000)
    a.set_trait_nodes(CFG, TREE, [node(1, DEST, 9, 9)])      # live client moved, no event yet
    run = _run(a)
    assert (run["pspec"], run["pspecPts"]) == ("Affliction", 12)


def test_with_no_snapshot_written_the_stamp_is_nil():
    a = boot()
    a.g.MOCK_TRAIT_SET("activeConfig", None)       # nothing was ever ready
    run = _run(a)
    assert run.get("pspec") is None and run.get("pspecPts") is None


def test_commit_run_stamps_nothing_new_from_this_adr():
    a = boot()
    _read(a, 1000)
    run = _run(a)
    for key in ("pspecTraitGroup", "pspecTraitGroupId", "fingerprint", "specGroup", "buildFingerprint"):
        assert key not in run, key
    assert run["pspec"] == "Affliction"
