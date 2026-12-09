"""ADR 0356 D13/D14 -- the build fingerprint and the append-only build store, Lua addon side
(red phase, ADR 0139).

Every expected fingerprint here comes from the test-side oracle `tests.talent_trait_support.fp`
(the D13 hash restated in Python and pinned to the ADR's five worked values), applied to a
canonical string written independently of the addon. The addon is exercised end to end through
`["talents"]` / `["talentBuilds"]`, plus the exported hash `ns.talentFingerprint(str)` (R5).

Right-reason red: the addon today computes no fingerprint and keeps no build store, so every
assertion on `fingerprint` / `talentBuilds` fails against their absence; the oracle self-check
is a guard that passes now and stays green.
"""
from __future__ import annotations

import pytest

from tests.talent_trait_support import (
    AFF, CFG, CFG2, DEMO, DEST, LEGACY_CFG, MEASURED_CANONICAL, MEASURED_FP, MEASURED_RANKS,
    TREE, as_list, boot, canonical_trait, fp, legacy_node, node, spec_groups, stage_class,
    stage_legacy, tabs_of, warlock_nodes, with_ranks)
from tests.wow_addon_harness import load_addon

WORKED = [
    ("T|", 21712),
    ("T|101:1,105:5", 9112578120093),
    ("E|1.3:2,2.7:1", 3471176089285),
    ("T|101:1,105:5;L1188=110298:5,110301:2", 5222164853227),
    ("T|;L1187=110290:1;L1188=110298:5", 5785161799699),
]


def _read(a, ts=1000, event="PLAYER_TALENT_UPDATE", *args):
    a.set_time(ts)
    a.fire(event, *args)
    t = a.talents()
    assert t is not None, "no ['talents'] snapshot was written"
    return t


def _fp_of(t, group=0):
    return spec_groups(t)[group]["fingerprint"]


def _builds(a):
    return {e["fingerprint"]: e for e in a.talent_builds()}


def _small(a, ranks, *, groups=None, cfg=CFG):
    """Stage a class build from `{node id: rank}`; the node's display group is AFF unless
    `groups` maps it elsewhere."""
    groups = groups or {}
    a.set_trait_nodes(cfg, TREE, [node(n, groups.get(n, AFF), r, 5, pos=(n % 7, n % 5))
                                  for n, r in ranks.items()])


def _no_legacy(**kw):
    return boot(legacy=False, absent_api=("Constants.LegacyConsts",), **kw)


# =============================================================================
# the oracle and the exported hash
# =============================================================================

@pytest.mark.parametrize("canonical,expected", WORKED)
def test_oracle_matches_the_adr_worked_values(canonical, expected):
    """[GUARD] The test-side restatement of D13 reproduces the ADR's pinned values."""
    assert fp(canonical) == expected


@pytest.mark.parametrize("canonical,expected", WORKED)
def test_the_exported_hash_matches_the_adr_worked_values(canonical, expected):
    a = load_addon(client="forever")
    fn = a._ns.talentFingerprint
    assert fn is not None, "ns.talentFingerprint is not exported (ADR 0356 R5)"
    assert fn(canonical) == expected


def test_the_exported_hash_is_exact_on_a_long_string():
    long = canonical_trait({n: 1 + n % 5 for n in range(100000, 100400)})
    a = load_addon(client="forever")
    assert a._ns.talentFingerprint(long) == fp(long), "intermediates must stay exact doubles (fmod)"


# =============================================================================
# trait arm: the canonical string
# =============================================================================

def test_class_only_fingerprint_matches_the_adr_worked_value():
    a = _no_legacy()
    _small(a, {101: 1, 105: 5, 106: 0})
    t = _read(a)
    assert _fp_of(t) == 9112578120093
    assert _builds(a)[9112578120093]["arm"] == "T"


def test_measured_warlock_fingerprint_is_the_oracle_of_its_node_ranks():
    a = _no_legacy(class_nodes=warlock_nodes())
    assert _fp_of(_read(a)) == MEASURED_FP == fp(MEASURED_CANONICAL)


def test_a_build_with_nothing_spent_is_t_pipe_and_is_stored_with_no_ranks():
    a = _no_legacy()
    _small(a, {101: 0, 105: 0})
    t = _read(a)
    assert _fp_of(t) == 21712
    entry = _builds(a)[21712]
    assert entry["arm"] == "T" and as_list(entry.get("ranks")) == []


def test_the_fingerprint_is_independent_of_enumeration_order_and_layout():
    a = _no_legacy()
    _small(a, {105: 5, 101: 1, 99: 2})
    first = _fp_of(_read(a))
    b = _no_legacy()
    rows = [node(n, AFF, r, 5, pos=(900 - n, n)) for n, r in ((99, 2), (101, 1), (105, 5))]
    b.set_trait_nodes(CFG, TREE, rows, tree_node_ids=[105, 101, 99])
    assert _fp_of(_read(b)) == first == fp("T|99:2,101:1,105:5")


def test_node_ids_sort_numerically_not_lexicographically():
    a = _no_legacy()
    _small(a, {1000: 3, 99: 1, 100: 2})
    got = _fp_of(_read(a))
    assert got == fp("T|99:1,100:2,1000:3") != fp("T|100:2,1000:3,99:1")


def test_the_fingerprint_spans_every_trait_group_sorted_globally_by_node_id():
    a = _no_legacy()
    _small(a, {105924: 5, 99: 1, 500: 2}, groups={99: DEMO, 500: DEST})
    assert _fp_of(_read(a)) == fp("T|99:1,500:2,105924:5")


def test_a_different_split_with_the_same_dominant_tab_is_a_different_build():
    a = _no_legacy()
    _small(a, {1: 4, 2: 1}, groups={2: DEST})
    first = _fp_of(_read(a))
    b = _no_legacy()
    _small(b, {1: 4, 3: 1}, groups={3: DEST})
    second = _fp_of(_read(b))
    assert [t["spent"] for t in tabs_of(spec_groups(b.talents())[0])] == [4, 0, 1]
    assert first != second


def test_the_same_allocation_in_two_spec_groups_is_one_fingerprint_and_one_build_entry():
    a = _no_legacy()
    stage_class(a, num=2, active=1, combat={1: CFG, 2: CFG2})
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG2, TREE, warlock_nodes())
    t = _read(a)
    sg = spec_groups(t)
    assert len(sg) == 2 and sg[0]["fingerprint"] == sg[1]["fingerprint"] == MEASURED_FP
    assert len(a.talent_builds()) == 1


def test_nothing_session_client_or_locale_dependent_enters_the_hash():
    a = _no_legacy()
    first = _fp_of(_read(a, 1000))
    b = _no_legacy()
    b.set_trait_groups(TREE, [{"group_id": AFF, "order_index": 0, "display_name": "Affliktion"},
                              {"group_id": DEMO, "order_index": 1, "display_name": "Demonologie"},
                              {"group_id": DEST, "order_index": 2, "display_name": "Zerstorung"}])
    rows = warlock_nodes()
    for i, r in enumerate(rows):
        r["spell_name"] = f"Sort {i}"
        r["pos_x"], r["pos_y"] = 3 * i, 7 * i
        r["group_ids"] = [999000 + i] + [g for g in r["group_ids"] if g in (AFF, DEMO, DEST)]
    stage_class(b, rows, cfg=777777)
    assert _fp_of(_read(b, 5000)) == first == MEASURED_FP


def test_the_fingerprint_is_an_integer_valued_number_below_two_to_the_44():
    a = _no_legacy()
    f = _fp_of(_read(a))
    assert f == int(f) and 0 <= f < 2 ** 44


# =============================================================================
# trait arm: the Legacy segments
# =============================================================================

def _legacy_a(spent):
    a = boot(class_nodes=None)
    _small(a, {101: 1, 105: 5})
    stage_legacy(a, spent=spent)
    return a


def test_legacy_segment_worked_value():
    a = _legacy_a({1188: [(110301, 2), (110298, 5)]})      # listed in descending id order
    assert _fp_of(_read(a)) == 5222164853227


def test_a_legacy_only_build_has_an_empty_class_part():
    a = boot()
    _small(a, {101: 0})
    stage_legacy(a, spent={1187: [(110290, 1)], 1188: [(110298, 5)]})
    assert _fp_of(_read(a)) == 5785161799699


def test_legacy_trees_are_ordered_by_ascending_tree_id_not_the_constants_key_order():
    a = boot()
    _small(a, {101: 1})
    a.set_legacy_constants(LEGACY_TREE_PROFESSIONS_ID=1190, LEGACY_TREE_ADVENTURE_ID=1188,
                           LEGACY_TREE_PROGRESSION_ID=1189)
    a.set_legacy_config(LEGACY_CFG)
    for tree, nid in ((1188, 5), (1189, 6), (1190, 7)):
        a.set_legacy_nodes(tree, [legacy_node(nid, 1)])
    assert _fp_of(_read(a)) == fp("T|101:1;L1188=5:1;L1189=6:1;L1190=7:1")


def test_a_legacy_tree_with_no_rank_spent_contributes_no_segment():
    a = boot()
    assert _fp_of(_read(a)) == MEASURED_FP, "every Legacy tree holds only an unspent node"


@pytest.mark.parametrize("absent", ["Constants.LegacyConsts", "C_Traits.GetConfigIDByTreeID"])
def test_a_client_without_the_legacy_system_reads_the_class_part_alone(absent):
    a = boot(legacy=False, absent_api=(absent,))
    t = _read(a)
    assert _fp_of(t) == MEASURED_FP


def test_a_legacy_point_spent_then_refunded_is_a_new_build_then_the_old_one_again():
    a = boot()
    f0 = _fp_of(_read(a, 1000))
    stage_legacy(a, spent={1188: [(110298, 5)]})
    f1 = _fp_of(_read(a, 2000, "TRAIT_CONFIG_UPDATED", LEGACY_CFG))
    stage_legacy(a)
    f2 = _fp_of(_read(a, 3000, "TRAIT_CONFIG_UPDATED", LEGACY_CFG))
    assert f1 == fp(canonical_trait(MEASURED_RANKS, {1188: {110298: 5}})) != f0
    assert f2 == f0
    b = _builds(a)
    assert len(b) == 2
    assert (b[f0]["firstSeen"], b[f0]["lastSeen"]) == (1000, 3000)
    assert (b[f1]["firstSeen"], b[f1]["lastSeen"]) == (2000, 2000)


# =============================================================================
# D14: the build store, trait arm
# =============================================================================

def test_first_read_creates_the_entry_with_class_ranks_then_legacy_ranks():
    a = boot()
    stage_legacy(a, spent={1188: [(110301, 2), (110298, 5)], 1187: [(110290, 1)]})
    t = _read(a, 1000)
    entry = _builds(a)[_fp_of(t)]
    assert entry["arm"] == "T" and entry["fingerprint"] == _fp_of(t)
    assert (entry["firstSeen"], entry["lastSeen"]) == (1000, 1000)
    ranks = as_list(entry["ranks"])
    class_rows = [r for r in ranks if "legacyTreeId" not in r]
    legacy_rows = [r for r in ranks if "legacyTreeId" in r]
    assert [(r["nodeId"], r["traitGroupId"], r["rank"]) for r in class_rows] == [
        (105916, AFF, 1), (105919, AFF, 1), (105920, AFF, 3), (105921, AFF, 2), (105924, AFF, 5)]
    assert [(r["legacyTreeId"], r["nodeId"], r["rank"]) for r in legacy_rows] == [
        (1187, 110290, 1), (1188, 110298, 5), (1188, 110301, 2)]
    assert ranks[:len(class_rows)] == class_rows, "class part first (canonical order)"
    assert all(r["rank"] > 0 for r in ranks), "rank-0 nodes are never in the allocation"


def test_a_re_read_of_the_same_build_advances_last_seen_and_keeps_first_seen():
    a = boot()
    f = _fp_of(_read(a, 1000))
    _read(a, 2000)
    e = _builds(a)[f]
    assert (e["firstSeen"], e["lastSeen"]) == (1000, 2000) and len(a.talent_builds()) == 1


def test_an_old_build_is_never_pruned_when_the_group_is_re_talented():
    a = boot()
    base = warlock_nodes()
    fa = _fp_of(_read(a, 1000))
    a.set_trait_nodes(CFG, TREE, with_ranks(base, {105924: 0, 105921: 0}))      # respec down
    fb = _fp_of(_read(a, 2000))
    a.set_trait_nodes(CFG, TREE, with_ranks(base, {105874: 1}))
    fc = _fp_of(_read(a, 3000))
    b = _builds(a)
    assert len({fa, fb, fc}) == 3 and set(b) == {fa, fb, fc}
    assert (b[fa]["firstSeen"], b[fa]["lastSeen"]) == (1000, 1000)


def test_a_build_returning_to_an_earlier_allocation_reuses_its_entry():
    a = boot()
    fa = _fp_of(_read(a, 1000))
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105924: 4}))
    fb = _fp_of(_read(a, 2000))
    a.set_trait_nodes(CFG, TREE, warlock_nodes())
    assert _fp_of(_read(a, 3000)) == fa != fb
    b = _builds(a)
    assert len(b) == 2 and (b[fa]["firstSeen"], b[fa]["lastSeen"]) == (1000, 3000)


def test_last_seen_advances_for_a_build_held_in_any_group():
    a = boot()
    stage_class(a, num=2, active=1, combat={1: CFG, 2: CFG2})
    a.set_trait_config(CFG2, tree_ids=(TREE,))
    a.set_trait_nodes(CFG2, TREE, with_ranks(warlock_nodes(), {105924: 1}))
    t = _read(a, 1000)
    fa, fb = (g["fingerprint"] for g in spec_groups(t))
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))      # group 1 -> C
    t = _read(a, 2000)
    fc = spec_groups(t)[0]["fingerprint"]
    b = _builds(a)
    assert fc not in (fa, fb) and set(b) == {fa, fb, fc}
    assert b[fa]["lastSeen"] == 1000, "A is held by no group any more"
    assert b[fb]["lastSeen"] == 2000, "B is still held by group 2"
    assert (b[fc]["firstSeen"], b[fc]["lastSeen"]) == (2000, 2000)


def test_the_build_store_survives_a_reload_and_accumulates():
    a = boot()
    fa = _fp_of(_read(a, 1000))
    a.reload()
    a.set_time(5000)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: 1}))
    a.login()
    b = _builds(a)
    assert fa in b and (b[fa]["firstSeen"], b[fa]["lastSeen"]) == (1000, 1000)
    assert len(b) == 2


def test_the_build_store_is_never_pruned_across_many_builds():
    a = boot()
    seen = set()
    for i in range(8):
        a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), {105874: (i // 4) % 2,
                                                                    105930: i % 4}))
        seen.add(_fp_of(_read(a, 1000 + i)))
    assert set(_builds(a)) == seen and len(seen) == 8


# =============================================================================
# D13/D14: the legacy (Era) arm
# =============================================================================


