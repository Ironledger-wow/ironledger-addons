"""ADR 0380 Stage B -- the build capture records every node's drawing inputs, not only the
taken ones (red phase, ADR 0139), authored from the synthesized union of the L1-contract /
L2-adversarial / L3-stateful test plans (`0380B_design.json`, under the orchestrator's
ratified plan `0380B_red_plan.md`). Drives the REAL, unmodified addon through
`tests/wow_addon_harness.py` and asserts on the emitted `Ironledger_CaptureDB` -- no addon code
is written or edited here (that is green-phase's job).

Measured (Forever beta 1.60.1.70291, `tests/client_profiles/measurements/
forever_beta_1.60.1.70291_legacy.json` `visual_states`): all 27 Legacy nodes' own
`GetNodeInfo` inputs (`activeRank`, `ranksPurchased`, `maxRanks`, `canPurchaseRank`,
`isAvailable`, `meetsEdgeRequirements`, `isVisible`) and `GetTreeInfo`'s
`hideSingleRankNumbers` (false for every tree); every node's `GetNodeCost` is one point of
currency 4225 per rank. `currentRank` and `ranksIncreased` are NOT measured on the beta
(flagged ambiguity in the design reports) -- their tests pin the ratified SV shape's own
declared independence from `activeRank`/`ranksPurchased` rather than a measured divergence.

Binding shapes (ADR 0380 D3, ratified `0380B_red_plan.md`):
  * `legacyBuild.trees[treeId].states = {[nodeId] = {activeRank, currentRank,
    ranksPurchased, ranksIncreased, maxRanks, canPurchaseRank, isAvailable,
    meetsEdgeRequirements, isVisible, isDisplayError, isCascadeRepurchasable,
    cost = [{id=, amount=}, ...]}}` for EVERY node id `C_Traits.GetTreeNodes(treeId)`
    answers (untaken included) -- a strict superset of the existing taken-only
    `trees[treeId].nodes` (ADR 0375 D4, unchanged).
  * `legacyBuild.trees[treeId].hideSingleRankNumbers = <bool>` from
    `C_Traits.GetTreeInfo(config, treeId).hideSingleRankNumbers`.
  * Failure scope (binding): `GetNodeInfo` nil/raises/malformed/ANY secret field -> that
    node absent from `states` (build still written, siblings unaffected); `GetNodeCost`
    nil/raises/secret -> only that node's `cost` key absent (node stays); `GetNodeCost`
    answering `[]` -> `cost = []` stored (empty, not absent); `GetTreeInfo`
    nil/raises/lacking the key -> only that tree's `hideSingleRankNumbers` absent;
    `GetTreeNodes` answering `[]` -> `states = {}` (empty table, present).
  * A withheld build (0375 D4's existing whole-build gate) makes ZERO new
    `GetNodeInfo`-for-states / `GetNodeCost` / `GetTreeInfo` calls. Era inert (no reads at
    all, same D1 existence gate). `SCHEMA_VERSION` moves past 81.

Harness additions this pass makes (`tests/wow_addon_harness.py`, all additive -- every
pre-existing addon spec still passes unmodified, confirmed by running
`tests/addons/capture/test_legacy.py` and `tests/addons/capture/test_legacy_tooltips.py` as regressions):
  * `Addon.set_legacy_nodes` gains new OPTIONAL per-node keys: `current_rank`
    (default `active_rank`), `ranks_purchased` (default `active_rank`), `ranks_increased`
    (default 0), `can_purchase_rank`/`is_available`/`meets_edge_requirements`/`is_visible`
    (defaults False/True/True/True), `is_display_error`/`is_cascade_repurchasable` (default
    False), `cost` (present key stages `GetNodeCost` via the new standalone setter below;
    absent key leaves it unstaged/nil), plus two harness-only plumbing flags needed to
    write the planned fault tests: `info_nil` (lists the id in `GetTreeNodes` while
    `GetNodeInfo` answers nil outright, distinct from `error`) and `secret` (the whole
    `GetNodeInfo` answer comes back `MOCK.SECRET_VALUE`, mirroring the existing class-talent
    mock's own `n.secret` idiom -- ADR 0332).
  * `Addon.set_legacy_node_cost(node_id, cost)` -- NEW, standalone: stages
    `C_Traits.GetNodeCost` independent of `set_legacy_nodes` (`None` = nil/unstaged,
    `"error"` = raises, a list of `{"id":, "amount":}` dicts staged verbatim in order,
    `[]` = a genuinely free node).
  * `Addon.legacy_node_cost_calls()` / `Addon.legacy_tree_info_calls()` -- new call-order
    spies (mirrors the existing `trait_entry_tooltip_calls()` idiom); the existing
    `Addon.trait_node_reads()` spy (ADR 0356) is REUSED for `GetNodeInfo`, since its mock
    wrapper already counts every call, Legacy nodes included.
  * `Addon.set_legacy_tree_info(tree_id, hide_single_rank_numbers=False)` -- NEW: stages
    `C_Traits.GetTreeInfo` (`None` = nil answer, `"error"` = raises, `"missing"` = a present
    table genuinely lacking the field).
  * `Addon.legacy_build()`'s flattener gains `states` (a Python dict keyed by INT node id,
    each entry's `cost` flattened to a plain list) and `hideSingleRankNumbers` (passthrough);
    a tree with no `states` key at all leaves the key ABSENT, never fabricated as `{}`.
  * `C_Traits.GetNodeCost`/`C_Traits.GetTreeInfo` are new `_TOGGLABLE_API` entries, gated by
    `tests/client_profiles/forever.json`'s `api` list exactly like 0379's
    `C_TooltipInfo.GetTraitEntry` -- absent by construction on every `classic_era*` profile.

At authoring time none of this exists: `states` and `hideSingleRankNumbers` are never
written by `addons/Ironledger_Capture/Legacy.lua`, `C_Traits.GetNodeCost`/`GetTreeInfo` are
never called, and `SCHEMA_VERSION` is still 81 -- so every `[RED]` test below reds because
the feature is MISSING (a `KeyError` on `build["trees"][x]["states"]`/`["hideSingleRankNumbers"]`,
confirmed directly against the unmodified addon while authoring this file), never a test bug.
`[GUARD]`-tagged tests already pass today and must stay green once this lands.
"""
from __future__ import annotations


from tests.wow_addon_harness import addon_dir, SCHEMA_VERSION, load_addon

LUA_DIR = addon_dir()

# the three measured Legacy tree ids (professions/adventure/progression), mirrors
# tests/addons/capture/test_legacy.py's own TREE_IDS (independent per-file constant by convention).
TREE_IDS = (1187, 1188, 1189)


def _stage_empty_build(a, config_id: int = 6714372) -> None:
    """A minimal, fully-readable build: one config, an unspent pool, every tree answering
    zero spent nodes (not nil -- `[]` on all three, never withheld). Mirrors
    `test_addon_legacy.py`'s own helper of the same name."""
    a.set_legacy_constants()
    a.set_legacy_config(config_id)
    a.set_legacy_pool(config_id, 16, 16, 0)
    a.set_legacy_staged(config_id, False)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])


def _measured_node(node_id, active_rank, ranks_purchased, max_ranks, can_purchase_rank,
                    is_available, meets_edge_requirements, is_visible=True):
    """One measured Legacy-window button's raw `GetNodeInfo` inputs
    (`forever_beta_1.60.1.70291_legacy.json` `visual_states.buttons[].inputs`), plus the
    measured one-point-of-currency-4225-per-rank cost (`visual_states.cost`)."""
    return {
        "node_id": node_id, "active_rank": active_rank, "ranks_purchased": ranks_purchased,
        "max_ranks": max_ranks, "can_purchase_rank": can_purchase_rank,
        "is_available": is_available, "meets_edge_requirements": meets_edge_requirements,
        "is_visible": is_visible, "cost": [{"id": 4225, "amount": 1}],
    }


# All 27 measured Legacy nodes (9 per tree), `forever_beta_1.60.1.70291_legacy.json`
# `visual_states.buttons[]`, grouped by tree id.
_MEASURED_TREE_NODES = {
    1187: [  # professions
        _measured_node(110284, 0, 0, 1, False, False, False),
        _measured_node(110286, 0, 0, 2, False, False, True),
        _measured_node(110289, 0, 0, 5, False, False, True),
        _measured_node(110290, 0, 0, 5, True, True, True),
        _measured_node(110291, 3, 3, 5, True, True, True),
        _measured_node(110292, 0, 0, 3, False, False, False),
        _measured_node(110293, 0, 0, 2, False, False, True),
        _measured_node(113506, 0, 0, 1, False, True, False),
        _measured_node(113508, 0, 0, 1, False, True, True),
    ],
    1188: [  # adventure
        _measured_node(110296, 0, 0, 5, True, True, True),
        _measured_node(110298, 5, 5, 5, False, True, True),
        _measured_node(110300, 0, 0, 1, False, True, False),
        _measured_node(110301, 5, 5, 5, False, True, True),
        _measured_node(110303, 0, 0, 2, True, True, True),
        _measured_node(110304, 0, 0, 3, True, True, True),
        _measured_node(110305, 0, 0, 2, True, True, True),
        _measured_node(113510, 0, 0, 1, False, True, False),
        _measured_node(113511, 0, 0, 1, False, True, True),
    ],
    1189: [  # progression
        _measured_node(110309, 0, 0, 1, False, False, False),
        _measured_node(110313, 3, 3, 3, False, True, True),
        _measured_node(110314, 0, 0, 5, False, False, True),
        _measured_node(110315, 0, 0, 2, True, True, True),
        _measured_node(110316, 0, 0, 2, False, False, True),
        _measured_node(110318, 0, 0, 5, True, True, True),
        _measured_node(110319, 0, 0, 5, False, False, True),
        _measured_node(113512, 0, 0, 1, False, True, False),
        _measured_node(113513, 0, 0, 1, False, True, True),
    ],
}


# ═══ L1-contract (the headline shape) ═══════════════════════════════════════════════

def test_build_states_captures_an_untaken_and_a_taken_nodes_full_drawing_inputs():
    """[RED] D3: captureBuild records a `states[nodeId]` entry with ALL eleven
    `GetNodeInfo`-derived fields plus the node's `GetNodeCost` answer, for BOTH an untaken
    (gated) node and a partially-taken node, from the measured Professions tree shapes --
    and the untaken node is ALSO proven absent from the existing, taken-only `nodes` array
    (unfiltered capture, unlike `nodes`)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [
        {"node_id": 110284, "active_rank": 0, "max_ranks": 1, "ranks_purchased": 0,
         "can_purchase_rank": False, "is_available": False, "meets_edge_requirements": False,
         "is_visible": True, "cost": [{"id": 4225, "amount": 1}]},
        {"node_id": 110291, "active_rank": 3, "max_ranks": 5, "ranks_purchased": 3,
         "entry_id": 1, "spell_id": 1, "can_purchase_rank": True, "is_available": True,
         "meets_edge_requirements": True, "is_visible": True,
         "cost": [{"id": 4225, "amount": 1}]},
    ])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    build = a.legacy_build()
    assert build["trees"][1187]["states"][110284] == {
        "activeRank": 0, "currentRank": 0, "ranksPurchased": 0, "ranksIncreased": 0,
        "maxRanks": 1, "canPurchaseRank": False, "isAvailable": False,
        "meetsEdgeRequirements": False, "isVisible": True, "isDisplayError": False,
        "isCascadeRepurchasable": False, "cost": [{"id": 4225, "amount": 1}],
    }
    assert build["trees"][1187]["states"][110291] == {
        "activeRank": 3, "currentRank": 3, "ranksPurchased": 3, "ranksIncreased": 0,
        "maxRanks": 5, "canPurchaseRank": True, "isAvailable": True,
        "meetsEdgeRequirements": True, "isVisible": True, "isDisplayError": False,
        "isCascadeRepurchasable": False, "cost": [{"id": 4225, "amount": 1}],
    }
    assert build["trees"][1187]["hideSingleRankNumbers"] is False
    assert 110284 not in {n["nodeId"] for n in build["trees"][1187]["nodes"]}


def test_build_states_covers_every_node_across_all_three_trees_not_only_taken_ones():
    """[RED] D3: `states` is keyed by EVERY node id `GetTreeNodes` answers for a tree,
    independently in all three trees, while the sibling `nodes` array stays filtered to
    taken nodes only (D4's existing contract) -- the two sections coexist without one
    clobbering the other."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    for tid in TREE_IDS:
        a.set_legacy_tree_info(tid, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [
        {"node_id": 110284, "active_rank": 0, "max_ranks": 1, "cost": [{"id": 4225, "amount": 1}]},
        {"node_id": 110286, "active_rank": 0, "max_ranks": 2, "cost": [{"id": 4225, "amount": 1}]},
        {"node_id": 110289, "active_rank": 0, "max_ranks": 5, "cost": [{"id": 4225, "amount": 1}]},
    ])
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 1, "spell_id": 1,
         "cost": [{"id": 4225, "amount": 1}]},
        {"node_id": 110300, "active_rank": 0, "max_ranks": 1, "cost": [{"id": 4225, "amount": 1}]},
    ])
    a.set_legacy_nodes(1189, [
        {"node_id": 110313, "active_rank": 3, "max_ranks": 3, "entry_id": 2, "spell_id": 2,
         "cost": [{"id": 4225, "amount": 1}]},
    ])
    a.login()
    build = a.legacy_build()
    assert set(build["trees"][1187]["states"]) == {110284, 110286, 110289}
    assert set(build["trees"][1188]["states"]) == {110298, 110300}
    assert set(build["trees"][1189]["states"]) == {110313}
    assert [n["nodeId"] for n in build["trees"][1188]["nodes"]] == [110298]


def test_hide_single_rank_numbers_captured_independently_per_tree():
    """[RED] D3: `hideSingleRankNumbers` is read via `C_Traits.GetTreeInfo` and stored PER
    TREE (never a single account/character-wide flag), so two trees can disagree in the
    same build."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=True)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110284, "active_rank": 0, "max_ranks": 1,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1188, [{"node_id": 110296, "active_rank": 0, "max_ranks": 1,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1189, [{"node_id": 110309, "active_rank": 0, "max_ranks": 1,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.login()
    build = a.legacy_build()
    assert build["trees"][1187]["hideSingleRankNumbers"] is True
    assert build["trees"][1188]["hideSingleRankNumbers"] is False
    assert build["trees"][1189]["hideSingleRankNumbers"] is False


def test_node_cost_captured_verbatim_as_a_list_of_currency_entries_in_order():
    """[RED] D3: `GetNodeCost`'s answer is stored as the WHOLE list of `{id, amount}`
    entries, in order, never coerced to a single scalar amount or truncated to the first
    entry -- proven with a synthetic two-currency cost (unmeasured on the beta: every
    measured node costs exactly one currency; `CanAfford` is documented to sum over
    however many entries the cost carries, so a capture that silently narrows to one entry
    would be a latent bug invisible until a genuinely compound-cost node appears)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "cost": [{"id": 4225, "amount": 2}, {"id": 9999, "amount": 1}]}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    assert a.legacy_build()["trees"][1187]["states"][110291]["cost"] == [
        {"id": 4225, "amount": 2}, {"id": 9999, "amount": 1}]


def test_node_cost_stored_opaque_regardless_of_pool_affordability():
    """[RED] D4 (the Stage B/Stage C boundary): the addon never computes or stores an
    "affordable" judgment at capture time -- `cost` is stored exactly as `GetNodeCost`
    answers it even when the amount exceeds the character's unspent pool, and
    `canPurchaseRank` (itself independent of cost, per the measurement) is stored as the
    client answered it, untouched. ("affordable" is a QUERY-LAYER concept, Stage C.)"""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "can_purchase_rank": True, "cost": [{"id": 4225, "amount": 5}]}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    state = a.legacy_build()["trees"][1187]["states"][110291]
    assert state["cost"] == [{"id": 4225, "amount": 5}]
    assert state["canPurchaseRank"] is True
    assert "affordable" not in state


def test_states_refresh_together_with_nodes_on_trait_config_updated():
    """[RED] D3/D4: the new `states` section re-snapshots on the SAME filtered
    `TRAIT_CONFIG_UPDATED` trigger 0375 D4 already wires for `nodes`/`pool` -- no separate
    event, no staleness between the two sections after a commit."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 1, 16, 15)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 3, "max_ranks": 5,
                              "ranks_purchased": 3, "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 4, "max_ranks": 5,
                              "ranks_purchased": 4, "can_purchase_rank": False,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    state = a.legacy_build()["trees"][1187]["states"][110291]
    assert state["activeRank"] == 4
    assert state["ranksPurchased"] == 4
    assert state["canPurchaseRank"] is False


def test_current_rank_and_active_rank_are_independently_captured_fields():
    """[RED] `currentRank` is read from `GetNodeInfo`'s own `currentRank` return and stored
    verbatim, never derived or aliased from `activeRank` -- proven by staging the two to
    DELIBERATELY DIFFERENT values and asserting both survive distinctly (unmeasured on the
    beta -- the one field in this capture with no measurement backing it; a shortcut
    implementation that writes `currentRank = activeRank` literally would pass every other
    test in this file but fail this one)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 11, 16, 5)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "current_rank": 3,
                              "max_ranks": 5, "entry_id": 1, "spell_id": 1,
                              "ranks_purchased": 5, "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    state = a.legacy_build()["trees"][1188]["states"][110298]
    assert state["activeRank"] == 5
    assert state["currentRank"] == 3


def test_ranks_increased_captured_as_its_own_field_distinct_from_ranks_purchased():
    """[RED] D3: `ranksIncreased` is read and stored independently of `ranksPurchased`
    (the two can legitimately differ -- a node's effective rank can be boosted above what
    was purchased), proven with distinct staged values."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 10, 16, 6)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 4, "max_ranks": 5,
                              "ranks_purchased": 3, "ranks_increased": 1,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    state = a.legacy_build()["trees"][1187]["states"][110291]
    assert state["ranksPurchased"] == 3
    assert state["ranksIncreased"] == 1
    assert state["activeRank"] == 4


# ═══ L2-adversarial (faults, boundaries) ═════════════════════════════════════════════

def test_states_coexists_with_the_existing_nodes_array_for_a_taken_maxed_node():
    """[RED] A TAKEN node (activeRank 5/5) appears in BOTH the existing `nodes` array
    (Stage A, unchanged) and the new `states` map (Stage B), with consistent but
    independently-shaped data -- proves Stage B is additive, not a replacement (a naive
    implementation might fold the new fields INTO `nodes` instead of a separate map,
    silently breaking Stage A's own exact-shape pins)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "definition_id": 900001, "spell_id": 12345,
                              "spell_name": "Talented", "ranks_purchased": 5,
                              "can_purchase_rank": False, "is_available": True,
                              "meets_edge_requirements": True, "is_visible": True,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    build = a.legacy_build()
    assert build["trees"][1188]["nodes"] == [
        {"nodeId": 110298, "entryId": 137371, "definitionId": 900001, "spellId": 12345,
         "name": "Talented", "rank": 5, "maxRanks": 5},
    ]
    assert build["trees"][1188]["states"][110298] == {
        "activeRank": 5, "currentRank": 5, "ranksPurchased": 5, "ranksIncreased": 0,
        "maxRanks": 5, "canPurchaseRank": False, "isAvailable": True,
        "meetsEdgeRequirements": True, "isVisible": True, "isDisplayError": False,
        "isCascadeRepurchasable": False, "cost": [{"id": 4225, "amount": 1}],
    }


def test_a_node_whose_getnodeinfo_raises_is_omitted_from_states_without_blocking_build_or_siblings():
    """[RED] A single node's `GetNodeInfo` raising is a FIELD-LEVEL fault (dropped from
    `states`), never fatal to the build or to a sibling node's own state row -- mirrors the
    existing per-node isolation for `nodes`."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 13, 16, 3)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [
        {"node_id": 110291, "active_rank": 3, "max_ranks": 5, "ranks_purchased": 3,
         "cost": [{"id": 4225, "amount": 1}]},
        {"node_id": 110293, "active_rank": 0, "max_ranks": 2, "error": True},
    ])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    build = a.legacy_build()
    assert build is not None
    assert 110293 not in build["trees"][1187]["states"]
    assert 110291 in build["trees"][1187]["states"]


def test_a_node_whose_getnodeinfo_answers_nil_outright_is_omitted_from_states():
    """[RED] A nil answer (the client genuinely has nothing to say) is a DISTINCT failure
    mode from raising, and must be handled too -- a pcall-guard written only for `error()`
    catches the raise but not a plain nil return."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 13, 16, 3)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [
        {"node_id": 110291, "active_rank": 3, "max_ranks": 5, "ranks_purchased": 3,
         "cost": [{"id": 4225, "amount": 1}]},
        {"node_id": 110999, "active_rank": 0, "max_ranks": 1, "info_nil": True},
    ])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    states = a.legacy_build()["trees"][1187]["states"]
    assert 110999 not in states
    assert 110291 in states


def test_a_node_with_any_secreted_field_is_dropped_from_states_and_never_leaks_the_sentinel():
    """[RED] ADR 0332: a secret value in ANY field of a node's `GetNodeInfo` answer drops
    that whole node's state row, never a partially-captured row, and the sentinel never
    reaches SavedVariables text -- Stage B introduces several NEW numeric/boolean fields
    that could each independently be secreted in game."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "secret": True}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    assert 110291 not in a.legacy_build()["trees"][1187]["states"]
    assert "__secret__" not in a.saved_variables_text()


def test_getnodecost_raising_for_one_node_omits_only_its_cost_field():
    """[RED] A `GetNodeCost` failure is FIELD-LEVEL (keeps the node's other drawing
    inputs, drops only `cost`), never cascading to drop the whole node the way a
    `GetNodeInfo` failure does -- a node's cost is a secondary, independently-faultable
    read (a different currency subsystem than the node's own visibility/rank state);
    conflating its failure with the node's own existence would hide an otherwise-good,
    drawable node from the tree."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 3, "max_ranks": 5,
                              "ranks_purchased": 3, "cost": "error"}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    row = a.legacy_build()["trees"][1187]["states"][110291]
    assert "cost" not in row
    assert row["activeRank"] == 3 and row["maxRanks"] == 5


def test_getnodecost_nil_answer_also_omits_only_cost():
    """[RED] A nil (not raising) `GetNodeCost` answer gets the same field-level,
    non-cascading treatment -- staged via the STANDALONE `set_legacy_node_cost` setter,
    independent of the node's own `GetNodeInfo` staging."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "is_available": True}])
    a.set_legacy_node_cost(110291, None)
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    row = a.legacy_build()["trees"][1187]["states"][110291]
    assert "cost" not in row
    assert row["isAvailable"] is True


def test_empty_cost_array_is_stored_as_empty_not_omitted():
    """[RED] A genuinely free node (`GetNodeCost` answers an empty array) is distinguished
    from an UNREADABLE cost: the key is PRESENT as `[]`, never absent -- without this
    boundary a reasonable-looking `if not cost then return end` guard would silently
    conflate "costs nothing" with "cost unreadable"."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "cost": []}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    row = a.legacy_build()["trees"][1187]["states"][110291]
    assert "cost" in row
    assert row["cost"] == []


def test_gettreeinfo_nil_answer_is_treated_as_absent_not_crashing():
    """[RED] A `GetTreeInfo` call that answers nil OUTRIGHT (the whole call, not just the
    field) must not crash the capture and must not fabricate a value: `hideSingleRankNumbers`
    is simply absent for that one tree, while a sibling tree's own flag is unaffected."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=None)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=True)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    for tid in TREE_IDS:
        a.set_legacy_nodes(tid, [])
    a.login()
    build = a.legacy_build()
    assert build is not None
    assert build["trees"][1188]["hideSingleRankNumbers"] is True
    assert "hideSingleRankNumbers" not in build["trees"][1187]


def test_gettreeinfo_missing_the_key_entirely_is_treated_as_absent_not_crashing():
    """[RED] A `GetTreeInfo` table PRESENT but genuinely lacking the `hideSingleRankNumbers`
    field (an older/different client shape) must not crash the capture, and must not be
    coerced into a fabricated `False` -- a careless `info.hideSingleRankNumbers or false`
    default would silently fabricate a value nobody measured for this shape."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers="missing")
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=True)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    for tid in TREE_IDS:
        a.set_legacy_nodes(tid, [])
    a.login()
    build = a.legacy_build()
    assert build is not None
    assert build["trees"][1188]["hideSingleRankNumbers"] is True
    assert "hideSingleRankNumbers" not in build["trees"][1187]


def test_gettreeinfo_raising_for_one_tree_leaves_only_that_trees_flag_absent():
    """[RED] A `GetTreeInfo` failure is scoped to the ONE tree it failed for; the other two
    trees' flags and ALL trees' node `states` are unaffected -- `GetTreeInfo` is display
    metadata, not part of the config/pool correctness gate Stage A's whole-build withhold
    protects (a writer who wrongly wires it into that SAME gate would withhold the whole
    build over one cosmetic flag)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    for tid in TREE_IDS:
        a.set_legacy_nodes(tid, [])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers="error")
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=True)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    build = a.legacy_build()
    assert build is not None
    assert "hideSingleRankNumbers" not in build["trees"][1187]
    assert build["trees"][1187]["states"] == {}
    assert build["trees"][1188]["hideSingleRankNumbers"] is True
    assert build["trees"][1189]["hideSingleRankNumbers"] is False


def test_a_tree_with_zero_node_ids_produces_an_empty_states_table_not_absent():
    """[RED] A tree that genuinely has zero node ids (`GetTreeNodes` answers `[]`, the
    EXISTING minimal-build fixture every Stage-A test already uses) gets an EMPTY, PRESENT
    `states` table -- distinguishing "zero nodes" from "nodes unreadable" (nil, which
    withholds the whole build per the EXISTING, must-stay-green Stage A rule)."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    for tid in TREE_IDS:
        a.set_legacy_tree_info(tid, hide_single_rank_numbers=False)
    a.login()
    build = a.legacy_build()
    assert build is not None
    for tid in TREE_IDS:
        assert build["trees"][tid]["states"] == {}


def test_withheld_build_via_staged_changes_makes_zero_new_state_cost_and_tree_info_reads():
    """[RED] When the EXISTING 0375 D4 withhold gate trips, Stage B's new accessors
    (`GetNodeCost`, `GetTreeInfo`) -- and `GetNodeInfo`'s own richer read -- must never be
    called at all: "a withheld build makes no new reads", not merely "a withheld build
    stores nothing". The baseline assertion forces the capture to have genuinely produced
    `states` before the withhold is exercised."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    for tid in TREE_IDS:
        a.set_legacy_tree_info(tid, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 3, "max_ranks": 5,
                              "ranks_purchased": 3, "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.login()
    baseline_build = a.legacy_build()
    assert baseline_build["trees"][1187]["states"][110291]["activeRank"] == 3
    baseline_node_reads = a.trait_node_reads()
    baseline_cost_calls = a.legacy_node_cost_calls()
    baseline_tree_calls = a.legacy_tree_info_calls()

    a.set_legacy_staged(6714372, True)
    a.set_legacy_nodes(1187, [{"node_id": 999001, "active_rank": 0, "max_ranks": 1,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=True)
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)

    assert a.legacy_build() == baseline_build
    assert a.trait_node_reads() == baseline_node_reads
    assert a.legacy_node_cost_calls() == baseline_cost_calls
    assert a.legacy_tree_info_calls() == baseline_tree_calls


def test_all_27_measured_nodes_populate_states_across_three_trees_keyed_by_node_id():
    """[RED] Full-fixture round trip: staging all 27 measured nodes (9 per tree) produces a
    `states` map per tree whose key set is EXACTLY the measured 9 node ids for that tree,
    with one node spot-checked against its exact measured inputs -- a single-node test can
    pass by accident (hardcoding one id); this proves the walk is genuinely driven by
    `GetTreeNodes`' own enumeration across all three trees."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    for tree_id, nodes in _MEASURED_TREE_NODES.items():
        a.set_legacy_tree_info(tree_id, hide_single_rank_numbers=False)
        a.set_legacy_nodes(tree_id, nodes)
    a.login()
    build = a.legacy_build()
    assert set(build["trees"][1187]["states"]) == {
        110284, 110286, 110289, 110290, 110291, 110292, 110293, 113506, 113508}
    assert set(build["trees"][1188]["states"]) == {
        110296, 110298, 110300, 110301, 110303, 110304, 110305, 113510, 113511}
    assert set(build["trees"][1189]["states"]) == {
        110309, 110313, 110314, 110315, 110316, 110318, 110319, 113512, 113513}
    assert build["trees"][1187]["states"][113506] == {
        "activeRank": 0, "currentRank": 0, "ranksPurchased": 0, "ranksIncreased": 0,
        "maxRanks": 1, "canPurchaseRank": False, "isAvailable": True,
        "meetsEdgeRequirements": False, "isVisible": True, "isDisplayError": False,
        "isCascadeRepurchasable": False, "cost": [{"id": 4225, "amount": 1}],
    }


# ═══ L3-stateful (sequencing, reload, identity) ══════════════════════════════════════

def test_states_and_hide_single_rank_numbers_appear_synchronously_at_login_before_any_build_trigger():
    """[RED] Stage B's new reads ride the SAME synchronous `PLAYER_LOGIN` capture Stage A
    already proved fires before the Legacy window ever loads (measured:
    `never_opened_character`) -- no new/async trigger needed."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(11985454)
    a.set_legacy_staged(11985454, False)
    a.set_legacy_pool(11985454, 16, 16, 0)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "definition_id": 900001, "spell_id": 12345,
                              "spell_name": "Talented", "ranks_purchased": 5,
                              "can_purchase_rank": False, "is_available": True,
                              "meets_edge_requirements": True, "is_visible": True,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()   # PLAYER_LOGIN only -- no window-open call exists in the harness
    build = a.legacy_build()
    assert build["trees"][1188]["hideSingleRankNumbers"] is False
    assert build["trees"][1188]["states"][110298] == {
        "activeRank": 5, "currentRank": 5, "ranksPurchased": 5, "ranksIncreased": 0,
        "maxRanks": 5, "canPurchaseRank": False, "isAvailable": True,
        "meetsEdgeRequirements": True, "isVisible": True, "isDisplayError": False,
        "isCascadeRepurchasable": False, "cost": [{"id": 4225, "amount": 1}],
    }


def test_a_committed_respec_refreshes_states_to_the_post_reset_visual_inputs():
    """[RED] The measured whole-account respec (a single filtered `TRAIT_CONFIG_UPDATED`,
    no mutating `C_Traits` call actually ran) must re-derive `states` from the NEW
    post-reset `GetNodeInfo` answers, not merely refresh `nodes`/`pool`."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 1, "spell_id": 1, "ranks_purchased": 5,
                              "can_purchase_rank": False, "is_available": True,
                              "meets_edge_requirements": True, "is_visible": True,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()   # baseline: maxed, 5/5
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "entry_id": 1, "spell_id": 1, "ranks_purchased": 0,
                              "can_purchase_rank": True, "is_available": True,
                              "meets_edge_requirements": True, "is_visible": True,
                              "cost": [{"id": 4225, "amount": 1}]}])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    build = a.legacy_build()
    assert build["trees"][1187]["nodes"] == []
    assert build["trees"][1187]["states"][110291] == {
        "activeRank": 0, "currentRank": 0, "ranksPurchased": 0, "ranksIncreased": 0,
        "maxRanks": 5, "canPurchaseRank": True, "isAvailable": True,
        "meetsEdgeRequirements": True, "isVisible": True, "isDisplayError": False,
        "isCascadeRepurchasable": False, "cost": [{"id": 4225, "amount": 1}],
    }


def test_reload_then_relogin_with_unchanged_inputs_reproduces_byte_identical_states_and_hide_flag():
    """[RED] A `/reload` + relogin with nothing changed must not duplicate or drift
    `states`/`hideSingleRankNumbers` -- mirrors Stage A's own proven reload regression
    guard, extended to the new fields."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 15, 16, 1)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "spell_id": 12345, "spell_name": "Talented",
                              "ranks_purchased": 5, "can_purchase_rank": False,
                              "is_available": True, "meets_edge_requirements": True,
                              "is_visible": True, "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    first = a.legacy_build()
    a.reload()
    a.login()   # identical staged inputs
    second = a.legacy_build()
    assert second == first
    assert second["trees"][1188]["states"][110298]["cost"] == [{"id": 4225, "amount": 1}]
    assert second["trees"][1188]["hideSingleRankNumbers"] is False


def test_a_node_that_raises_on_resnapshot_vanishes_from_states_with_no_stale_carryover():
    """[RED] Because the build is wholesale-replaced (never merged), a node healthy on
    write N that starts raising on write N+1 must be ABSENT from write N+1's `states` --
    its earlier value must never leak forward as stale truth."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 15, 16, 1)
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "spell_id": 12345, "spell_name": "Talented",
                              "ranks_purchased": 5, "can_purchase_rank": False,
                              "is_available": True, "meets_edge_requirements": True,
                              "is_visible": True, "cost": [{"id": 4225, "amount": 1}]}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()
    before = a.legacy_build()["trees"][1188]["states"]
    assert 110298 in before
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "error": True}])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    after = a.legacy_build()["trees"][1188]["states"]
    assert 110298 not in after
    assert a.legacy_build()["trees"][1188]["nodes"] == []


def test_each_characters_states_stay_independent_across_a_shared_account_login():
    """[RED] Extends 0375's proven per-character independence (`legacyBuild` is per-
    character, latest-wins) to the new per-node `states`/per-tree `hideSingleRankNumbers`
    fields: a second character of the SAME account must not inherit or overwrite the
    first's -- the new per-tree scalar is exactly the kind of field a sloppy
    implementation could accidentally hoist to a shared/account-level location by analogy
    with `legacyPoints`."""
    a = load_addon(client="forever", realm="Whitemane", player_name="Bob")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    for tid in TREE_IDS:
        a.set_legacy_nodes(tid, [])
    a.set_legacy_tree_info(1188, hide_single_rank_numbers=True)
    a.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    a.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    a.login()

    b = load_addon(client="forever", realm="Whitemane", player_name="Bob",
                   saved_vars={"Ironledger_CaptureDB": a.db()})
    b.add_unit("player", "Player-Alice", "Alice", "ROGUE", 11)
    b.set_legacy_constants()
    b.set_legacy_account(earned=16, out_of=81, cap=16)
    b.set_legacy_config(9962037)
    b.set_legacy_pool(9962037, 16, 16, 0)
    for tid in TREE_IDS:
        b.set_legacy_nodes(tid, [])
    b.set_legacy_tree_info(1188, hide_single_rank_numbers=False)
    b.set_legacy_tree_info(1187, hide_single_rank_numbers=False)
    b.set_legacy_tree_info(1189, hide_single_rank_numbers=False)
    b.login()

    assert b.legacy_build("Whitemane", "Alice")["trees"][1188]["hideSingleRankNumbers"] is False
    assert b.legacy_build("Whitemane", "Bob")["trees"][1188]["hideSingleRankNumbers"] is True


def test_schema_version_bumps_past_81_with_no_new_toc_file():
    """[RED] `SCHEMA_VERSION` moves past its current value (81) and `Legacy.lua` stays the
    only file the toc lists for the Legacy facet -- Stage B adds no new file."""
    toc_text = (LUA_DIR / "Ironledger_Capture.toc").read_text()
    toc = [ln.strip() for ln in toc_text.splitlines() if ln.strip().endswith(".lua")]
    assert SCHEMA_VERSION >= 83
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.login()
    assert a.db().get("v") >= 83
    assert "Legacy.lua" in toc
    assert toc.count("Legacy.lua") == 1
