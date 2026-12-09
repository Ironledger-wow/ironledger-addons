"""ADR 0379 -- a Legacy node's benefits are read from the game's own tooltip -- as AMENDED by
ADR 0382 D10/D11 (red phase, ADR 0139, issue #78): the CAPTURE of node text moved out of
Ironledger_Capture. `Legacy.lua` no longer calls `C_TooltipInfo.GetTraitEntry` and
`Ironledger_CaptureDB.legacyTraitTooltips` is never written (the retired section is deleted at
ADDON_LOADED, see `test_addon_schema88_cutover_0382.py`); Ironledger_Walk's `legacy_trees` walk
reads every rank of every entry through `lib.buildTooltipLines` (see
`test_ironledger_walk_native_walks.py` and `test_ironledger_walk_item_walk_0382.py`).

What stays here, driving the REAL addon through `tests/wow_addon_harness.py`:
  * [GUARD] the build write (withhold rule D4, Era inertness, unrelated triggers) still issues
    zero `GetTraitEntry` reads and writes no `legacyTraitTooltips`, as it always did when
    nothing was captured;
  * [RED] the former capture scenarios (a maxed node, a min-rank non-maxed node, nodes across
    all three trees, a reload and relogin) now read NOTHING and write no section, while
    `legacyBuild` still lists the taken nodes with their ranks exactly as before;
  * the two `ns.buildTooltipLines` shared-helper guards, which still pass.
The per-answer capture specs (nil, raising, malformed, secret, duplicate and rank-increase
cases) retired with the capture: their behaviour is the walk's now (per-rank holes).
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


def _trait_tooltips(a) -> dict | None:
    """`Ironledger_CaptureDB.legacyTraitTooltips` (None if never written)."""
    raw = a.db().get("legacyTraitTooltips")
    return raw if isinstance(raw, dict) else None


def _reads(a, entry_id: int, rank: int) -> int:
    """How many times `C_TooltipInfo.GetTraitEntry(entry_id, rank)` has been called."""
    return a.trait_entry_tooltip_calls().count((entry_id, rank))


def _stage(a, nodes_by_tree):
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 11, 16, 5)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, nodes_by_tree.get(tree_id, []))


# ═══ Guards that survive the move ═════════════════════════════════════════════

def test_no_taken_nodes_writes_no_trait_tooltips_and_does_not_block_the_build():
    """[GUARD] D1/D5: a build with zero taken nodes across all three trees issues zero
    `GetTraitEntry` calls and writes no `legacyTraitTooltips` section, while the build
    itself still writes normally. Already true today (no facet exists to call anything);
    must stay true once this lands."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.login()
    build = a.legacy_build()
    assert build is not None and build["config"] == 6714372
    assert _trait_tooltips(a) is None
    assert a.trait_entry_tooltip_calls() == []


def test_withheld_build_due_to_staged_changes_issues_zero_trait_entry_reads():
    """[GUARD] D1/0375 D4: a build withheld by the existing staged-changes rule must not
    leak any `GetTraitEntry` call either -- the trait-tooltip pass only ever runs as part
    of an ACTUAL `legacyBuild` write. Already true today (no calls exist to leak); must
    stay true once this lands."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.login()
    baseline_build = a.legacy_build()
    baseline_calls = a.trait_entry_tooltip_calls()
    a.set_legacy_staged(6714372, True)
    a.set_legacy_pool(6714372, 0, 16, 16,
                      staged={"quantity": 10, "maxQuantity": 16, "spent": 6})
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "spell_id": 1}])
    a.set_trait_entry_tooltip(137371, 5, [{"leftText": "x"}])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    assert a.legacy_build() == baseline_build
    assert a.trait_entry_tooltip_calls() == baseline_calls


def test_schema_version_bumps_past_78_with_no_new_toc_file():
    """[RED]: `SCHEMA_VERSION` moves past its current value (78) and `Legacy.lua` stays the
    only new file the toc lists for the Legacy facet -- no second trait-tooltip file is
    introduced (D1: `ns.buildTooltipLines` is reused, never copied into a new file)."""
    toc_text = (LUA_DIR / "Ironledger_Capture.toc").read_text()
    toc = [ln.strip() for ln in toc_text.splitlines() if ln.strip().endswith(".lua")]
    assert SCHEMA_VERSION >= 79
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.login()
    assert a.db().get("v") >= 79
    assert "Legacy.lua" in toc
    assert "TraitTooltips.lua" not in toc_text
    assert toc.count("Legacy.lua") == 1


def test_shared_buildtooltiplines_is_published_on_ns_and_behaves_identically_for_a_secret_line():
    """[RED] D1: `ns.buildTooltipLines` is directly callable (not re-implemented) and
    reproduces the SAME secret-drop behaviour the item-tooltip walk already depends on,
    proving Legacy.lua's trait-tooltip rows and the item-tooltip walk's rows go through one
    implementation."""
    a = load_addon(client="forever")
    lines, secret = a.build_tooltip_lines(
        [{"leftText": "ok"}, {"leftText": a.g.MOCK.SECRET_VALUE}])
    assert secret is True
    assert lines is None


# ═══ L3-stateful ══════════════════════════════════════════════════════════════════


def test_build_withheld_by_staged_changes_means_zero_trait_tooltip_reads():
    """[GUARD] D1/0375 D4: when D4 withholds the WHOLE build (staged/uncommitted changes
    pending) on a FRESH login, the tooltip walk never runs at all -- zero
    `C_TooltipInfo.GetTraitEntry` calls, not merely zero stored entries. Already true
    today (no calls exist at all); must stay true once this lands."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "spell_id": 12345}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_trait_entry_tooltip(137371, 5, [{"leftText": "x"}])
    a.set_legacy_staged(6714372, True)
    a.login()
    assert a.legacy_build() is None
    assert _reads(a, 137371, 5) == 0
    assert _trait_tooltips(a) is None


def test_unrelated_trigger_events_cause_no_additional_trait_entry_reads():
    """[GUARD] D1/0375 D4: the tooltip capture inherits the exact same filtered trigger
    set 0375 D4 defined for the build itself -- an unrelated respec-burst event, or
    `TRAIT_CONFIG_UPDATED` for a different (class-talent) config id, causes zero
    additional `GetTraitEntry` calls. Already true today (baseline is already `[]`); must
    stay true once this lands."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 11, 16, 5)
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "spell_id": 12345}])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.set_trait_entry_tooltip(137371, 5, [{"leftText": "x"}])
    a.login()
    baseline = a.trait_entry_tooltip_calls()
    a.fire("CRITERIA_UPDATE")
    a.fire("TRAIT_TREE_CURRENCY_INFO_UPDATED", 1188)
    a.fire("TRAIT_CONFIG_UPDATED", 9962034)   # the measured, unrelated class-talent config id
    assert a.trait_entry_tooltip_calls() == baseline


def test_buildtooltiplines_maps_a_non_secret_answer_identically_to_item_tooltips():
    """[RED] D1: the shared `ns.buildTooltipLines` helper is directly callable and maps a
    normal (non-secret) answer the same way the item-tooltip walk's own specs already pin
    -- the mechanical seam a divergent re-implementation would miss."""
    a = load_addon(client="forever")
    lines, secret = a.build_tooltip_lines([{"leftText": "ok", "rightText": "r"}])
    assert secret is False
    assert lines == {1: {"left": "ok", "right": "r"}}


# ═══ ADR 0382 D10: Legacy.lua no longer captures node text ═════════════════════

def test_a_maxed_taken_node_issues_no_trait_entry_read_and_writes_no_section():
    """[RED] ADR 0382 D10: a node at rank == maxRanks no longer triggers a `GetTraitEntry`
    read from Legacy.lua, and `legacyTraitTooltips` is never created; the build still lists
    the node at its rank."""
    a = load_addon(client="forever")
    _stage(a, {1188: [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                       "entry_id": 137371, "spell_id": 12345}]})
    a.set_trait_entry_tooltip(137371, 5, [{"leftText": "Talented"}])
    a.login()
    nodes = a.legacy_build()["trees"][1188]["nodes"]
    assert len(nodes) == 1 and nodes[0]["nodeId"] == 110298 and nodes[0]["rank"] == 5
    assert a.trait_entry_tooltip_calls() == []
    assert _trait_tooltips(a) is None


def test_a_min_rank_non_maxed_node_issues_no_current_or_next_rank_read():
    """[RED] ADR 0382 D10: the current-rank and next-rank reads of a 1/5 node are gone too."""
    a = load_addon(client="forever")
    _stage(a, {1188: [{"node_id": 110301, "active_rank": 1, "max_ranks": 5,
                       "entry_id": 500010, "spell_id": 3}]})
    a.set_trait_entry_tooltip(500010, 1, [{"leftText": "Working Overtime"}])
    a.set_trait_entry_tooltip(500010, 2, [{"leftText": "Working Overtime 2"}])
    a.login()
    assert a.legacy_build()["trees"][1188]["nodes"][0]["rank"] == 1
    assert a.trait_entry_tooltip_calls() == []
    assert _trait_tooltips(a) is None


def test_nodes_across_all_three_trees_are_listed_in_the_build_and_read_for_no_tooltip():
    """[RED] ADR 0382 D10: taken nodes spread over the three trees are all in `legacyBuild`
    exactly as before, and none of them produces a trait tooltip read or row."""
    a = load_addon(client="forever")
    _stage(a, {
        1187: [{"node_id": 110291, "active_rank": 5, "max_ranks": 5, "entry_id": 1001, "spell_id": 1}],
        1188: [{"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371, "spell_id": 2},
               {"node_id": 110301, "active_rank": 2, "max_ranks": 5, "entry_id": 1002, "spell_id": 3}],
        1189: [{"node_id": 110350, "active_rank": 1, "max_ranks": 1, "entry_id": 1003, "spell_id": 4}]})
    for eid, rk in [(1001, 5), (137371, 5), (1002, 2), (1002, 3), (1003, 1)]:
        a.set_trait_entry_tooltip(eid, rk, [{"leftText": "X"}])
    a.login()
    trees = a.legacy_build()["trees"]
    assert [n["nodeId"] for n in trees[1187]["nodes"]] == [110291]
    assert sorted(n["nodeId"] for n in trees[1188]["nodes"]) == [110298, 110301]
    assert [n["nodeId"] for n in trees[1189]["nodes"]] == [110350]
    assert a.trait_entry_tooltip_calls() == []
    assert _trait_tooltips(a) is None


def test_a_reload_then_relogin_still_reads_no_trait_tooltip():
    """[RED] ADR 0382 D10: a /reload and relogin with an unchanged node writes the build and
    nothing else: no read, no section, and the build trigger stays registered."""
    a = load_addon(client="forever")
    _stage(a, {1188: [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                       "entry_id": 137371, "spell_id": 12345}]})
    a.set_trait_entry_tooltip(137371, 5, [{"leftText": "x"}])
    a.login()
    a.reload()
    a.login()
    assert a.trait_entry_tooltip_calls() == []
    assert _trait_tooltips(a) is None
    assert a.legacy_build() is not None
    assert a.is_registered("TRAIT_CONFIG_UPDATED") is True
