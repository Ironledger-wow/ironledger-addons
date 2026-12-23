"""The launch client's talent trees, one measurement file per capture: `ironledger`'s role map reads
them (its #199), so every class is listed once, with three trees in the client's order."""
from __future__ import annotations

import json

from tests import REPO_ROOT

MEASUREMENTS = REPO_ROOT / "tests" / "client_profiles" / "measurements"
CLASSES = {"DRUID", "HUNTER", "MAGE", "PALADIN", "PRIEST", "ROGUE", "SHAMAN", "WARLOCK", "WARRIOR"}


def _files():
    return {p: json.loads(p.read_text()) for p in sorted(MEASUREMENTS.glob("wowf_*trait_groups.json"))}


def test_each_file_names_the_build_it_was_read_on():
    for path, data in _files().items():
        assert path.name.startswith(f"wowf_{data['client_build']}_"), path.name


def test_every_class_has_three_trees_in_the_clients_order_each_with_its_own_id():
    trees = [t for data in _files().values() for t in data["trees"]]
    tabs: dict[str, list[int]] = {}
    for t in trees:
        assert set(t) == {"class", "tab_index", "tab_name", "trait_group_id"}
        tabs.setdefault(t["class"], []).append(t["tab_index"])
    assert set(tabs) == CLASSES
    assert all(v == [1, 2, 3] for v in tabs.values()), tabs
    assert len({t["trait_group_id"] for t in trees}) == len(trees)
