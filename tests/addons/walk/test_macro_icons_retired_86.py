"""#86 (Ironledger ADR 0635 D1, retired by the operator 2026-12-18): Ironledger_Walk has no Macro
icons walk. `ironledger` reads the macro window's list from the client's interface manifest, so the
in-game walk of `GetLooseMacroIcons` / `GetMacroIcons` / `GetLooseMacroItemIcons` /
`GetMacroItemIcons` is gone. A file an older build saved keeps `walks.macro_icons` and its receipt
until this build loads, which drops them (a kind it does not register leaves no data behind).

Boots the real addon under the mock client (`tests/wow_addon_harness.py`).
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon

FULL = "1.60.1.69913"


def boot(saved=None):
    sv = {"Ironledger_WalkDB": saved} if saved is not None else None
    return load_addon(client="forever", ironledger_walk=True, saved_vars=sv)


def kind_ids(a):
    kinds = a.g.Ironledger_Walk.kinds
    return [kinds[i].id for i in range(1, len(kinds) + 1)]


def test_no_macro_icons_walk_is_registered():
    """[RED] The other walks stay, in their order."""
    assert kind_ids(boot()) == ["item_tooltips", "legacy_trees", "legacy_challenges", "item_list"]


def test_an_old_files_macro_icons_walk_and_receipt_are_dropped_at_load():
    """[RED] The walk's data and receipt go; another kind's stay."""
    receipt = {"build": FULL, "shape": 1, "total": 2, "stored": 2, "finishedAt": 1000,
               "seconds": 9}
    walk = {"build": FULL, "count": 2, "data": {
        "spell:1": {"kind": "spell", "position": 1, "icon": 136243},
        "item:1": {"kind": "item", "position": 1, "icon": 134400}}}
    a = boot(saved={"walks": {"macro_icons": walk, "item_list": {"build": FULL, "count": 0,
                                                                  "data": {}}},
                    "receipts": {"macro_icons": receipt, "item_list": receipt}})
    db = a.ironledger_walk_db()
    assert set(db["walks"]) == {"item_list"}
    assert set(db["receipts"]) == {"item_list"}
