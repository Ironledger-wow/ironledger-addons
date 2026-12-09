"""ADR 0356 -- the trait-tree arm of the `talents` facet, Lua addon side (red phase, ADR 0139).

Drives the REAL, unmodified Ironledger_Capture through the mock Forever client
(`tests/wow_addon_harness.py`, with the class-talent trait mock this ADR adds) and asserts on the
emitted `["talents"]` section. Fixture: the measured Warlock of
`forever_beta_1.60.1.70291_talents_probe.json` (see `tests/talent_trait_support.py`).

Binding shapes (ADR 0356 D2/D4 plus Rulings R1 to R7):
  * `["talents"] = {ts, gold, activeSpecGroup, specGroups = {{specGroup, fingerprint, tabs}}}`
    on the trait arm, one entry per spec group in ascending `specGroup`; each tab
    `{name, spent, traitGroupId, talents}` (tab position = 1-based ascending `orderIndex`),
    each talent `{name, rank, max, nodeId, entryId, definitionId, spellId}` with NO `tier`/`col`.
  * The arm is chosen by existence; any unsatisfied accessor of its requirement row is NAMED
    in the 0353 report.
  * Not ready, staged, or unreadable structure withholds the WHOLE snapshot (the prior one is
    kept); a spent node that is secret, raising or id-less is SKIPPED and the snapshot is still
    written (R1).

Right-reason red: today the trait arm does not exist, so on Forever no `["talents"]` section is
ever written; every positive assertion fails against that absence. Withholding scenarios first
write a good snapshot, so they red on that precondition rather than passing vacuously.
"""
from __future__ import annotations

import pytest

from tests.talent_trait_support import (
    AFF,
    CFG,
    CFG2,
    DEMO,
    DEST,
    GROUPS,
    LEGACY_CFG,
    TREE,
    LAYOUT_ORDER,
    as_list,
    boot,
    fp,
    node,
    snapshot_state,
    spec_groups,
    stage_class,
    stage_legacy,
    tabs_of,
    warlock_nodes,
    with_ranks,
)
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

TRAIT_ACCESSORS = [
    "C_ClassTalents.GetActiveConfigID", "C_Traits.GetConfigInfo", "C_Traits.GetTreeNodes",
    "C_Traits.GetNodeInfo", "C_Traits.GetEntryInfo", "C_Traits.GetDefinitionInfo",
    "C_Traits.GetGroupDisplayInfoByTreeID", "C_Traits.GetGroupCurrencyInfo",
    "C_Traits.ConfigHasStagedChanges", "C_Spell.GetSpellName", "GetNumSpecGroups",
    "C_SpecializationInfo.GetActiveSpecGroup",
    "C_SpecializationInfo.GetCombatConfigIDForSpecGroup",
]
EVENTS = ["CHARACTER_POINTS_CHANGED", "PLAYER_TALENT_UPDATE", "PLAYER_LOGIN",
          "TRAIT_CONFIG_UPDATED", "TRAIT_CONFIG_LIST_UPDATED", "ACTIVE_COMBAT_CONFIG_CHANGED"]


def _refresh(a):
    """One `entry()` refresh through the debounced money path (writes the 0353 report)."""
    a._refresh_n = getattr(a, "_refresh_n", 0) + 1
    a.set_time(1000 + a._refresh_n)
    a.set_money(1000 + a._refresh_n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _snap(a, ts=1000, event="PLAYER_TALENT_UPDATE", *args):
    a.set_time(ts)
    a.fire(event, *args)
    return a.talents()


def _prime(a):
    """A good snapshot at ts 1000; fails (feature missing) if the arm wrote nothing."""
    t = _snap(a, 1000)
    assert t is not None, "the trait arm wrote no ['talents'] snapshot"
    assert t["ts"] == 1000
    return snapshot_state(a)


def _only(a):
    sg = spec_groups(a.talents())
    assert len(sg) == 1
    return sg[0]


# =============================================================================
# D1: arm selection, requirement row, the 0353 report
# =============================================================================

def test_trait_arm_chosen_when_every_accessor_is_present():
    a = boot()
    t = _snap(a)
    assert t is not None, "no snapshot on a Forever client with the whole trait row"
    assert "specGroups" in t and "tabs" not in t
    _refresh(a)
    assert "talents" not in (a.unavailable() or {})


@pytest.mark.parametrize("accessor", TRAIT_ACCESSORS)
def test_each_missing_accessor_makes_the_arm_unavailable_and_is_named(accessor):
    a = boot(absent_api=(accessor,))
    assert _snap(a) is None
    _refresh(a)
    report = a.unavailable()
    assert report is not None and accessor in report.get("talents", []), (
        f"{accessor} missing from the trait row but not named in {report!r}")


def test_get_num_spec_groups_is_the_global_never_the_c_specializationinfo_member():
    a = boot()
    assert _snap(a) is not None
    assert a.lua.eval("C_SpecializationInfo.GetNumSpecGroups") is None, "measured nil on Forever"
    b = boot(absent_api=("GetNumSpecGroups",))
    b.lua.execute("C_SpecializationInfo.GetNumSpecGroups = function() return 1 end")
    assert _snap(b) is None
    _refresh(b)
    assert "GetNumSpecGroups" in (b.unavailable() or {}).get("talents", [])


def test_the_forever_profile_lists_the_thirteen_accessors_and_not_the_wrong_member():
    from tests.wow_addon_harness import load_client_profile
    api = set(load_client_profile("forever")["api"])
    assert set(TRAIT_ACCESSORS) <= api
    assert "C_SpecializationInfo.GetNumSpecGroups" not in api


def test_every_trait_accessor_is_measured_a_function_on_forever():
    from tests.talent_trait_support import load_measurement
    exists = load_measurement()["api_existence"]
    for name in TRAIT_ACCESSORS:
        if name == "GetNumSpecGroups":
            continue
        assert exists.get(name) == "function", name
    assert exists["C_SpecializationInfo.GetNumSpecGroups"] == "nil"


def test_schema_version_is_bumped_and_stamped():
    assert SCHEMA_VERSION >= 82, "ADR 0356 takes the next version after 0357's 81"
    a = boot()
    _snap(a)
    assert a.db()["v"] == SCHEMA_VERSION


# =============================================================================
# D2/D4: the content of a good read
# =============================================================================

def test_warlock_fixture_exact_section():
    a = boot()
    a.set_money(7115)
    t = _snap(a)
    assert t is not None
    assert t["ts"] == 1000 and t["gold"] == 7115 and t["activeSpecGroup"] == 1
    assert "tabs" not in t
    sg = spec_groups(t)
    assert len(sg) == 1 and sg[0]["specGroup"] == 1
    tabs = tabs_of(sg[0])
    assert [(x["name"], x["spent"], x["traitGroupId"]) for x in tabs] == [
        ("Affliction", 12, AFF), ("Demonology", 0, DEMO), ("Destruction", 0, DEST)]
    got = [(x["name"], x["rank"], x["max"], x["nodeId"], x["entryId"], x["definitionId"],
            x["spellId"]) for x in as_list(tabs[0]["talents"])]
    by_node = {r[3]: r for r in got}
    assert [r[3] for r in got] == LAYOUT_ORDER
    assert by_node[105924] == ("Improved Corruption", 5, 5, 105924, 130654, 135455, 17810)
    assert by_node[105916] == ("Amplify Curse", 1, 1, 105916, 130646, 135447, 18288)
    assert by_node[105919] == ("Improved Bane of Agony", 1, 2, 105919, 130649, 135450, 18827)
    assert by_node[105920] == ("Improved Drains", 3, 3, 105920, 130650, 135451, 403511)
    assert by_node[105921] == ("Improved Life Tap", 2, 2, 105921, 130651, 135452, 18182)
    assert as_list(tabs[1]["talents"]) == [] and as_list(tabs[2]["talents"]) == []
    for tab in tabs:
        assert "tier" not in tab and "col" not in tab
        for tal in as_list(tab["talents"]):
            assert "tier" not in tal and "col" not in tal


def test_tabs_are_emitted_in_order_index_order_even_when_the_client_lists_them_shuffled():
    a = boot()
    a.set_trait_groups(TREE, [GROUPS[2], GROUPS[0], GROUPS[1]])
    assert _snap(a) is not None
    assert [t["name"] for t in tabs_of(_only(a))] == ["Affliction", "Demonology", "Destruction"]


def test_tab_index_is_the_position_even_when_order_index_is_not_contiguous():
    a = boot()
    a.set_trait_groups(TREE, [
        {"group_id": DEST, "order_index": 9, "display_name": "Destruction"},
        {"group_id": AFF, "order_index": 0, "display_name": "Affliction"},
        {"group_id": DEMO, "order_index": 5, "display_name": "Demonology"}])
    assert _snap(a) is not None
    assert [t["traitGroupId"] for t in tabs_of(_only(a))] == [AFF, DEMO, DEST]


def test_talents_are_ordered_by_pos_y_then_pos_x_then_node_id():
    a = boot()
    rows = [node(300, AFF, 1, pos=(100, 0)), node(200, AFF, 1, pos=(100, 0)),
            node(100, AFF, 1, pos=(50, 600)), node(150, AFF, 1, pos=(0, 600)),
            node(120, AFF, 1, pos=(0, 0)), node(1000, AFF, 1, pos=(7, 7)),
            node(99, AFF, 1, pos=(7, 7))]
    a.set_trait_nodes(CFG, TREE, sorted(rows, key=lambda r: r["node_id"]))
    assert _snap(a) is not None
    got = [x["nodeId"] for x in as_list(tabs_of(_only(a))[0]["talents"])]
    # posY ascending, then posX, then NUMERIC node id (99 before 1000, not "1000" < "99")
    assert got == [120, 200, 300, 99, 1000, 150, 100]


def test_only_active_rank_positive_nodes_are_emitted_and_rank_is_the_active_rank():
    a = boot()
    rows = warlock_nodes()
    rows.append(node(777, DEMO, 0, 3, current_rank=2, ranks_purchased=2))   # not spent
    rows.append(node(778, DEMO, 3, 3, current_rank=0, ranks_purchased=0))   # spent by active
    a.set_trait_nodes(CFG, TREE, rows)
    assert _snap(a) is not None
    demo = tabs_of(_only(a))[1]
    assert [(x["nodeId"], x["rank"]) for x in as_list(demo["talents"])] == [(778, 3)]


def test_max_is_the_nodes_max_ranks_not_the_entrys():
    a = boot()
    a.set_trait_nodes(CFG, TREE, [node(1, AFF, 2, 3, entry_max_ranks=9)])
    assert _snap(a) is not None
    assert as_list(tabs_of(_only(a))[0]["talents"])[0]["max"] == 3


def test_name_is_a_non_empty_override_else_the_spell_name_else_nil():
    a = boot()
    a.set_trait_nodes(CFG, TREE, [
        node(1, AFF, 1, pos=(0, 0), override_name="Custom"),
        node(2, AFF, 1, pos=(0, 1), override_name="", spell_name="From Spell"),
        node(3, AFF, 1, pos=(0, 2), override_name=None, spell_name="Other Spell"),
        node(4, AFF, 1, pos=(0, 3), spell_name=None)])
    assert _snap(a) is not None
    talents = as_list(tabs_of(_only(a))[0]["talents"])
    assert [x["nodeId"] for x in talents] == [1, 2, 3, 4]
    assert [x.get("name") for x in talents] == ["Custom", "From Spell", "Other Spell", None]
    assert talents[3]["spellId"] == 4 + 300000, "a nameless talent is still emitted, with its ids"


def test_spent_is_the_clients_currency_figure_and_an_empty_answer_is_zero():
    a = boot()
    assert _snap(a) is not None
    assert [t["spent"] for t in tabs_of(_only(a))] == [12, 0, 0]
    a.set_group_currency(CFG, spent_by_group={AFF: 99})
    assert _snap(a, 1100) is not None, "a spent/rank-sum mismatch withholds nothing (R4)"
    assert [t["spent"] for t in tabs_of(_only(a))] == [99, 0, 0]


def test_a_build_with_nothing_spent_is_still_a_snapshot():
    a = boot(class_nodes=with_ranks(warlock_nodes(), {n: 0 for n in (105916, 105919, 105920, 105921, 105924)}))
    t = _snap(a)
    assert t is not None
    sg = _only(a)
    assert [x["spent"] for x in tabs_of(sg)] == [0, 0, 0]
    assert all(as_list(x["talents"]) == [] for x in tabs_of(sg))
    assert sg["fingerprint"] == 21712      # T| (ADR 0356 D13 worked value)


def test_each_spec_group_is_read_from_its_own_config():
    a = boot()
    cfg2_nodes = with_ranks(warlock_nodes(), {105924: 1})
    stage_class(a, num=2, active=1, combat={1: CFG, 2: CFG2})
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG2, TREE, cfg2_nodes)
    a.set_trait_nodes(CFG, TREE, warlock_nodes())
    assert _snap(a) is not None
    sg = spec_groups(a.talents())
    assert [g["specGroup"] for g in sg] == [1, 2]
    rank = lambda g: {x["nodeId"]: x["rank"] for x in as_list(tabs_of(g)[0]["talents"])}[105924]
    assert rank(sg[0]) == 5 and rank(sg[1]) == 1
    assert sg[0]["fingerprint"] != sg[1]["fingerprint"]


def test_the_active_config_id_is_not_otherwise_read():
    a = boot()
    a.g.MOCK_TRAIT_SET("activeConfig", 424242)      # neither group's config
    assert _snap(a) is not None
    assert [t["spent"] for t in tabs_of(_only(a))] == [12, 0, 0]


def test_the_event_argument_config_id_is_never_taken_for_a_spec_groups_config():
    a = boot()
    base = _snap(a, 1000, "TRAIT_CONFIG_UPDATED")
    assert base is not None
    want = spec_groups(base)
    for args in ((LEGACY_CFG,), (999,), ()):
        assert spec_groups(_snap(a, 1100, "TRAIT_CONFIG_UPDATED", *args)) == want
    assert a.trait_mutator_calls() == {"CommitConfig": 0, "PurchaseRank": 0, "RefundRank": 0,
                                       "ResetTree": 0, "RollbackConfig": 0}


def test_each_spent_node_is_read_once_per_config_per_snapshot():
    a = boot()
    a.reset_trait_node_reads()
    assert _snap(a) is not None
    reads = a.trait_node_reads()
    assert reads, "no GetNodeInfo reads at all"
    assert max(reads.values()) == 1, f"a second node walk: {reads}"


def test_a_node_id_repeated_by_get_tree_nodes_is_read_and_emitted_once():
    a = boot()
    a.set_trait_nodes(CFG, TREE, warlock_nodes(), tree_node_ids=[105924, 105924, 105916, 105919,
                                                                  105920, 105921, 105874, 105930])
    a.reset_trait_node_reads()
    assert _snap(a) is not None
    talents = as_list(tabs_of(_only(a))[0]["talents"])
    assert [x["nodeId"] for x in talents].count(105924) == 1
    assert a.trait_node_reads()[f"{CFG}:105924"] == 1


# =============================================================================
# R1: a spent node the shared reader cannot read is skipped, the snapshot is written
# =============================================================================

@pytest.mark.parametrize("fault", [
    {"error": True}, {"secret": True}, {"entry_id": None}, {"definition_id": None}])
def test_a_faulted_spent_node_is_skipped_and_the_snapshot_is_still_written(fault):
    a = boot()
    a.set_trait_nodes(CFG, TREE, warlock_nodes({105924: fault}))
    t = _snap(a)
    assert t is not None, "R1: a faulted spent node must not withhold the snapshot"
    sg = _only(a)
    assert 105924 not in [x["nodeId"] for x in as_list(tabs_of(sg)[0]["talents"])]
    assert tabs_of(sg)[0]["spent"] == 12, "spent is still the client's figure"
    rest = {105916: 1, 105919: 1, 105920: 3, 105921: 2}
    from tests.talent_trait_support import canonical_trait
    assert sg["fingerprint"] == fp(canonical_trait(rest))
    assert a.error_handler_calls() == []
    ranks = [(r["nodeId"], r["rank"]) for e in a.talent_builds() for r in as_list(e["ranks"])]
    assert (105924, 5) not in ranks


# =============================================================================
# D3: withholding, "no snapshot for the whole read"
# =============================================================================

def _set(key, value):
    return lambda a: a.g.MOCK_TRAIT_SET(key, value)


def _cfg(**kw):
    return lambda a: a.set_trait_config(CFG, **{"tree_ids": (TREE,), **kw})


def _node_override(**fields):
    return lambda a: a.set_trait_nodes(CFG, TREE, warlock_nodes({105924: fields}))


def _restore_class(a):
    stage_class(a)


SCENARIOS = {
    "config_not_ready": (_set("activeConfig", None), lambda a: a.g.MOCK_TRAIT_SET("activeConfig", CFG)),
    "num_zero": (_set("num", 0), _set("num", 1)),
    "num_nil": (_set("num", None), _set("num", 1)),
    "num_secret": (_set("num", "secret"), _set("num", 1)),
    "num_raises": (_set("num", "error"), _set("num", 1)),
    "num_negative": (_set("num", -1), _set("num", 1)),
    "active_group_beyond_the_groups_read": (_set("active", 2), _set("active", 1)),
    "active_group_nil": (_set("active", None), _set("active", 1)),
    "active_group_zero": (_set("active", 0), _set("active", 1)),
    "config_info_nil": (_cfg(mode="nil"), _cfg()),
    "config_info_raises": (_cfg(mode="error"), _cfg()),
    "tree_list_empty": (_cfg(tree_ids=()), _cfg()),
    "tree_list_absent": (_cfg(tree_ids=None), _cfg()),
    "no_trait_groups_nil": (lambda a: a.set_trait_groups(TREE, None), lambda a: a.set_trait_groups(TREE, GROUPS)),
    "no_trait_groups_empty": (lambda a: a.set_trait_groups(TREE, []), lambda a: a.set_trait_groups(TREE, GROUPS)),
    "no_trait_groups_raises": (lambda a: a.set_trait_groups(TREE, "error"), lambda a: a.set_trait_groups(TREE, GROUPS)),
    "class_config_staged": (_cfg(staged=True), _cfg()),
    "legacy_config_staged": (lambda a: a.set_legacy_staged(LEGACY_CFG, True), lambda a: a.set_legacy_staged(LEGACY_CFG, False)),
    "legacy_config_nil": (lambda a: a.set_legacy_config(LEGACY_CFG, trees={1188: None}), lambda a: a.set_legacy_config(LEGACY_CFG)),
    "legacy_tree_nodes_nil": (lambda a: a.set_legacy_nodes(1188, None), lambda a: stage_legacy(a)),
    "legacy_tree_nodes_empty_array": (lambda a: a.set_legacy_nodes(1188, []), lambda a: stage_legacy(a)),
    "legacy_tree_id_unanswered": (lambda a: a.set_legacy_constants(LEGACY_TREE_ADVENTURE_ID=None), lambda a: a.set_legacy_constants()),
    "spent_node_in_no_display_group": (_node_override(group_ids=[12805, 12806]), _restore_class),
    "spent_node_with_empty_group_ids": (_node_override(group_ids=[]), _restore_class),
    "spent_node_in_two_display_groups": (_node_override(group_ids=[AFF, DEMO, 12805]), _restore_class),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_withheld_read_keeps_the_prior_snapshot_and_touches_nothing(name):
    mutate, _restore = SCENARIOS[name]
    a = boot()
    prior = _prime(a)
    mutate(a)
    a.set_time(2000)
    a.fire("PLAYER_TALENT_UPDATE")
    assert snapshot_state(a) == prior


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_withheld_read_with_no_prior_writes_nothing_and_the_next_ready_event_retakes_it(name):
    mutate, restore = SCENARIOS[name]
    a = boot()
    mutate(a)
    assert _snap(a, 1000) is None
    assert a.talent_builds() == []
    restore(a)
    t = _snap(a, 2000, "TRAIT_CONFIG_LIST_UPDATED")
    assert t is not None and t["ts"] == 2000, "the next ready event retakes the read"


def test_num_one_writes_the_boundary():
    a = boot()
    a.g.MOCK_TRAIT_SET("num", 1)
    assert _snap(a) is not None


def test_two_groups_with_the_second_active_write():
    a = boot()
    stage_class(a, num=2, active=2, combat={1: CFG, 2: CFG2})
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG2, TREE, warlock_nodes())
    t = _snap(a)
    assert t is not None and t["activeSpecGroup"] == 2


def test_a_spent_node_listing_one_display_group_twice_names_one_group():
    a = boot()
    a.set_trait_nodes(CFG, TREE, warlock_nodes({105924: {"group_ids": [AFF, AFF, 12805]}}))
    assert _snap(a) is not None, "R4: a duplicate display id counts once"
    talents = as_list(tabs_of(_only(a))[0]["talents"])
    assert [x["nodeId"] for x in talents].count(105924) == 1


def test_an_unspent_ungrouped_node_does_not_withhold():
    a = boot()
    rows = warlock_nodes()
    rows.append(node(999, None, 0, 1))        # rank 0, no display group
    rows.append(node(998, None, 0, 1, extra_groups=()))
    a.set_trait_nodes(CFG, TREE, rows)
    assert _snap(a) is not None, "R4: the check applies to spent nodes only"


def _two_groups(a, *, g2_nodes=None):
    stage_class(a, num=2, active=1, combat={1: CFG, 2: CFG2})
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG2, TREE, g2_nodes if g2_nodes is not None else with_ranks(warlock_nodes(), {105924: 2}))


TWO_GROUP_FAILURES = {
    "group_two_config_nil": lambda a: a.set_spec_groups(num=2, active=1, combat_configs={1: CFG}, active_config=CFG),
    "group_two_staged": lambda a: a.set_trait_config(CFG2, tree_ids=(TREE,), staged=True),
    "group_two_tree_list_empty": lambda a: a.set_trait_config(CFG2, tree_ids=()),
    "group_two_config_info_nil": lambda a: a.set_trait_config(CFG2, mode="nil"),
    "group_two_ungrouped_node": lambda a: a.set_trait_nodes(
        CFG2, TREE, warlock_nodes({105924: {"group_ids": [12805]}})),
}


@pytest.mark.parametrize("name", sorted(TWO_GROUP_FAILURES))
def test_one_failing_group_withholds_every_group(name):
    a = boot()
    _two_groups(a)
    prior = _prime(a)
    assert len(spec_groups(a.talents())) == 2
    TWO_GROUP_FAILURES[name](a)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))   # group 1 moved on
    a.set_time(2000)
    a.fire("PLAYER_TALENT_UPDATE")
    assert snapshot_state(a) == prior, "no partial snapshot: group 1's stored build must not move"


# =============================================================================
# D5: events
# =============================================================================

@pytest.mark.parametrize("event", EVENTS)
def test_each_of_the_six_events_takes_a_snapshot(event):
    a = boot()
    assert _snap(a, 1000, "PLAYER_TALENT_UPDATE") is not None
    a.set_time(2000)
    if event == "PLAYER_LOGIN":
        a.login()
    elif event in ("TRAIT_CONFIG_UPDATED", "ACTIVE_COMBAT_CONFIG_CHANGED"):
        a.fire(event, CFG)
    else:
        a.fire(event)
    assert a.talents()["ts"] == 2000


def test_trait_node_changed_is_not_subscribed_and_never_snapshots():
    a = boot()
    assert not a.is_registered("TRAIT_NODE_CHANGED")
    prior = _prime(a)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))
    a.set_time(2000)
    a.fire("TRAIT_NODE_CHANGED", 105874)
    assert snapshot_state(a) == prior


def test_the_three_new_events_register_and_a_client_unaware_of_them_still_loads():
    a = boot()
    for ev in ("TRAIT_CONFIG_UPDATED", "TRAIT_CONFIG_LIST_UPDATED", "ACTIVE_COMBAT_CONFIG_CHANGED",
               "CHARACTER_POINTS_CHANGED", "PLAYER_TALENT_UPDATE"):
        assert a.is_registered(ev), ev
    b = load_addon(client="forever", absent_events=("TRAIT_CONFIG_UPDATED", "TRAIT_CONFIG_LIST_UPDATED",
                                                    "ACTIVE_COMBAT_CONFIG_CHANGED"))
    assert not b.is_registered("TRAIT_CONFIG_UPDATED")
    assert b.is_registered("PLAYER_TALENT_UPDATE")
    assert b.error_handler_calls() == []


def test_staging_a_point_snapshots_nothing_and_apply_snapshots_the_new_build():
    a = boot()
    prior = _prime(a)
    # stage: the rank already shows in activeRank (measured), ConfigHasStagedChanges is true
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))
    a.set_trait_config(CFG, tree_ids=(TREE,), staged=True)
    a.set_time(1100)
    a.fire("TRAIT_NODE_CHANGED", 105874)
    a.fire("PLAYER_TALENT_UPDATE")
    assert snapshot_state(a) == prior
    # apply: nothing staged, TRAIT_CONFIG_UPDATED then PLAYER_TALENT_UPDATE
    a.set_trait_config(CFG, tree_ids=(TREE,), staged=False)
    a.set_time(1200)
    a.fire("TRAIT_CONFIG_UPDATED", CFG)
    t = a.talents()
    assert t["ts"] == 1200
    assert [x["spent"] for x in tabs_of(_only(a))] == [12, 1, 0]
    a.set_time(1201)
    a.fire("PLAYER_TALENT_UPDATE")
    assert spec_groups(a.talents()) == spec_groups(t), "a redundant fire changes only the ts"


def test_undoing_staged_points_leaves_the_prior_snapshot_untouched():
    a = boot()
    prior = _prime(a)
    a.set_trait_config(CFG, tree_ids=(TREE,), staged=True)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))
    a.set_time(1100)
    for n in range(52):
        a.fire("TRAIT_NODE_CHANGED", 105900 + n)
    a.fire("PLAYER_TALENT_UPDATE")
    assert snapshot_state(a) == prior


def test_fresh_login_order_not_ready_events_then_ready_login_writes_once():
    a = boot()
    a.g.MOCK_TRAIT_SET("activeConfig", None)           # the config is not initialized yet
    a.set_time(900)
    a.fire("PLAYER_TALENT_UPDATE")
    a.fire("ACTIVE_TALENT_GROUP_CHANGED", 1, 0)
    a.fire("PLAYER_TALENT_UPDATE")
    a.fire("TRAIT_CONFIG_LIST_UPDATED")
    assert a.talents() is None and a.talent_builds() == []
    a.g.MOCK_TRAIT_SET("activeConfig", CFG)
    a.set_time(1000)
    a.login()
    assert a.talents()["ts"] == 1000
    assert len(a.talent_builds()) == 1


def test_a_legacy_commit_event_resnapshots_and_the_legacy_capture_still_runs():
    a = boot()
    a.set_legacy_pool(LEGACY_CFG, 16, 16, 0)
    a.set_legacy_account()
    stage_legacy(a)
    assert _snap(a, 1000) is not None
    stage_legacy(a, spent={1188: [(110298, 5)]})
    a.set_time(2000)
    a.fire("TRAIT_CONFIG_UPDATED", LEGACY_CFG)
    t = a.talents()
    assert t["ts"] == 2000, "every TRAIT_CONFIG_UPDATED re-snapshots, whichever config it carries"
    assert a.legacy_build() is not None, "0375's own listener on the same event is not displaced"
    assert [x["spent"] for x in tabs_of(_only(a))] == [12, 0, 0], "class totals do not move"
    assert len(a.talent_builds()) == 2


# =============================================================================
# the harness itself: the mock must answer the measured shapes
# =============================================================================

def test_mock_group_currency_is_empty_for_an_unspent_group_and_the_measured_entry_otherwise():
    a = boot()
    got = a.lua.eval("C_Traits.GetGroupCurrencyInfo")(CFG, a.lua.table_from([DEMO]))
    assert len(list(got.items())) == 0
    got = a.lua.eval("C_Traits.GetGroupCurrencyInfo")(CFG, a.lua.table_from([AFF]))
    row = got[1]
    assert row["traitNodeGroupID"] == AFF and row["currencyInfos"][1]["spent"] == 12


def test_mock_locked_second_group_answers_nil_and_ranks_echo_in_all_three_fields():
    a = boot()
    assert a.lua.eval("C_SpecializationInfo.GetCombatConfigIDForSpecGroup")(2) is None
    assert a.lua.eval("GetNumSpecGroups")() == 1
    info = a.lua.eval("C_Traits.GetNodeInfo")(CFG, 105924)
    assert info["activeRank"] == info["currentRank"] == info["ranksPurchased"] == 5
    assert info["activeEntry"]["entryID"] == 130654 and info["maxRanks"] == 5


def test_the_shared_reader_rows_carry_group_ids_pos_x_and_pos_y():
    """ADR 0356 R3: `ns.readTraitNodes` is extended IN PLACE with three additive fields."""
    a = boot()
    rows = a.read_trait_nodes(CFG, TREE)
    assert rows is not None
    by = {r["nodeId"]: r for r in rows}
    r = by[105924]
    assert r["rank"] == 5 and r["maxRanks"] == 5 and r["entryId"] == 130654
    assert r["posX"] == 100 and r["posY"] == 0
    assert sorted(as_list(r["groupIDs"])) == sorted([11627, 12805, AFF])
