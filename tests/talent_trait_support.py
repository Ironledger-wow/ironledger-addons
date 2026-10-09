"""Shared fixtures for the ADR 0356 specs (talents read from the trait tree, by id).

Test support, not a spec. The fixture is the measured Warlock of
`tests/client_profiles/measurements/forever_beta_1.60.1.70291_talents_probe.json`
(`tree`, `spent_nodes`): config 11985453, tree 1116, three trait groups, five spent nodes
(12 points, all Affliction). The Legacy System is present on every Forever boot (the profile
carries `Constants.LegacyConsts`), so a readable build needs a staged Legacy config with
nodes in all three Legacy trees (ADR 0356 D3 / R4); `stage_legacy` does that.

`fp` is the ORACLE for ADR 0356 D13: a pure-Python restatement of the specified hash,
pinned to the five worked values in the ADR by a spec of its own. Every expected fingerprint
in the suite is computed from it over an independently written canonical string, never read
back from the addon.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.wow_addon_harness import load_addon

MEASUREMENT = (Path(__file__).parent / "client_profiles" / "measurements"
               / "forever_beta_1.60.1.70291_talents_probe.json")

TREE = 1116
CFG = 11985453            # the measured active class config (spec group 1)
CFG2 = 11985470           # a second spec group's config (level 40, synthetic: unmeasured)
LEGACY_CFG = 11985454     # the Legacy config id is the class config's id plus 1 (measured)
AFF, DEMO, DEST = 11629, 11636, 11637
GROUPS = [
    {"group_id": AFF, "order_index": 0, "display_name": "Affliction"},
    {"group_id": DEMO, "order_index": 1, "display_name": "Demonology"},
    {"group_id": DEST, "order_index": 2, "display_name": "Destruction"},
]
LEGACY_TREES = (1187, 1188, 1189)

# (node id, display group, rank, max, spell id, spell name) -- the five measured spent nodes.
MEASURED_SPENT = [
    (105916, AFF, 1, 1, 18288, "Amplify Curse"),
    (105919, AFF, 1, 2, 18827, "Improved Bane of Agony"),
    (105920, AFF, 3, 3, 403511, "Improved Drains"),
    (105921, AFF, 2, 2, 18182, "Improved Life Tap"),
    (105924, AFF, 5, 5, 17810, "Improved Corruption"),
]
# Layout positions chosen so the client layout order (posY, posX, id) differs from id order.
_POS = {105924: (100, 0), 105916: (300, 0), 105920: (0, 600), 105919: (200, 600),
        105921: (100, 1200)}
LAYOUT_ORDER = [105924, 105916, 105920, 105919, 105921]


def node(node_id, group, rank=0, max_ranks=1, pos=(0, 0), *, extra_groups=(12805, 12806),
         **kw):
    """One staged class node (see `Addon.set_trait_nodes`). Ids default deterministically
    from the node id; `group` is the node's ONE display trait group, and `extra_groups` are
    the non-display group ids every measured node also lists."""
    row = {
        "node_id": node_id, "group_ids": [*extra_groups, group] if group is not None else list(extra_groups),
        "pos_x": pos[0], "pos_y": pos[1], "active_rank": rank, "max_ranks": max_ranks,
        "entry_id": node_id + 100000, "definition_id": node_id + 200000,
        "spell_id": node_id + 300000, "spell_name": f"Talent {node_id}",
    }
    row.update(kw)
    return row


def warlock_nodes(overrides=None):
    """The five measured spent Affliction nodes, plus an unspent node in each other group.
    `overrides` maps node id (an int) -> dict of field overrides."""
    overrides = overrides or {}
    rows = []
    for nid, grp, rank, mx, spell, sname in MEASURED_SPENT:
        rows.append(node(nid, grp, rank, mx, _POS[nid], extra_groups=(11627, 12805),
                         entry_id={105916: 130646, 105919: 130649, 105920: 130650,
                                   105921: 130651, 105924: 130654}[nid],
                         definition_id={105916: 135447, 105919: 135450, 105920: 135451,
                                        105921: 135452, 105924: 135455}[nid],
                         spell_id=spell, spell_name=sname))
    rows.append(node(105874, DEMO, 0, 1, (50, 50)))
    rows.append(node(105930, DEST, 0, 3, (60, 60)))
    for r in rows:
        r.update(overrides.get(r["node_id"], {}))
    return rows


def with_ranks(rows, ranks):
    """Copy `rows` with `{node id: rank}` applied (current and purchased follow)."""
    out = []
    for r in rows:
        r = dict(r)
        if r["node_id"] in ranks:
            r["active_rank"] = ranks[r["node_id"]]
            r.pop("current_rank", None)
            r.pop("ranks_purchased", None)
        out.append(r)
    return out


def legacy_node(node_id, rank=0, max_ranks=5):
    return {"node_id": node_id, "active_rank": rank, "max_ranks": max_ranks,
            "entry_id": node_id + 500000, "definition_id": node_id + 600000,
            "spell_id": node_id + 700000, "spell_name": f"Legacy {node_id}"}


def stage_legacy(a, spent=None, config=LEGACY_CFG, staged=False):
    """A fully readable Legacy build: the config answered for all three trees, each tree
    holding one unspent node, plus the `spent` nodes. `spent` = {tree id: [(node, rank), ...]}."""
    a.set_legacy_constants()
    a.set_legacy_config(config)
    a.set_legacy_staged(config, staged)
    filler = {1187: 110290, 1188: 110298, 1189: 110310}
    for tree in LEGACY_TREES:
        nodes = [legacy_node(filler[tree] + 1000, 0)]
        for nid, rank in (spent or {}).get(tree, []):
            nodes.append(legacy_node(nid, rank))
        a.set_legacy_nodes(tree, nodes)


def stage_class(a, nodes=None, *, cfg=CFG, group=1, num=1, active=1, tree=TREE, groups=None,
                combat=None, staged=False):
    """Stage one spec group's class build (the Warlock by default)."""
    combat = dict(combat) if combat is not None else {group: cfg}
    a.set_spec_groups(num=num, active=active, combat_configs=combat, active_config=cfg)
    a.set_trait_config(cfg, tree_ids=(tree,), staged=staged)
    a.set_trait_groups(tree, groups if groups is not None else GROUPS)
    a.set_trait_nodes(cfg, tree, nodes if nodes is not None else warlock_nodes())


def boot(client="forever", *, legacy=True, class_nodes=None, **kw):
    """A booted Forever client with the measured Warlock staged and ready (one spec group,
    Legacy present and readable), clock at 1000 with money 7115."""
    a = load_addon(client=client, **kw)
    a.set_time(1000)
    a.set_money(7115)
    if client.startswith("forever"):
        stage_class(a, class_nodes)
        if legacy:
            stage_legacy(a)
    return a


def snapshot_state(a):
    """Everything a withheld read must leave untouched."""
    return (a.talents(), a.respec_entries(), a.talent_builds())


# -- the D13 oracle ------------------------------------------------------------------

PRIME = 17592186044399


def fp(canonical: str) -> int:
    h = 0
    for b in canonical.encode("utf-8"):
        h = (h * 257 + b) % PRIME
    return h


def canonical_trait(class_ranks: dict, legacy_ranks: dict | None = None) -> str:
    """`T|<node>:<rank>,...` over {node id: rank} (spent only, ascending node id), then one
    `;L<tree>=` segment per Legacy tree with a spent node, ascending tree id."""
    s = "T|" + ",".join(f"{n}:{r}" for n, r in sorted(class_ranks.items()) if r > 0)
    for tree in sorted(legacy_ranks or {}):
        spent = {n: r for n, r in legacy_ranks[tree].items() if r > 0}
        if spent:
            s += f";L{tree}=" + ",".join(f"{n}:{r}" for n, r in sorted(spent.items()))
    return s


MEASURED_RANKS = {nid: rank for nid, _g, rank, _m, _s, _n in MEASURED_SPENT}
MEASURED_CANONICAL = canonical_trait(MEASURED_RANKS)
MEASURED_FP = fp(MEASURED_CANONICAL)


def as_list(v):
    """A parsed Lua array ({1: x, 2: y}) as a list; a list stays a list; None -> []."""
    if v is None:
        return []
    if isinstance(v, dict):
        return [v[k] for k in sorted(v)]
    return list(v)


def tabs_of(group_entry):
    return as_list(group_entry["tabs"])


def spec_groups(talents):
    return as_list(talents["specGroups"])


def load_measurement():
    return json.loads(MEASUREMENT.read_text())
