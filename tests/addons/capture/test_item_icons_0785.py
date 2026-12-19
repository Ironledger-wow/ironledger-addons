"""Ironledger ADR 0785 D1: Ironledger_Capture notes each item's icon file id where it records the item.

Ratified interface: a game-wide ROOT section `Ironledger_CaptureDB.itemIcons = { [itemID] = fdid }`,
written by one helper `ns.noteItemIcon(itemID)` from `C_Item.GetItemIconByID(itemID)`. An answer that is
not a positive whole number (nil, a string, zero, a negative, a fraction, a secret) writes nothing and
never clears a known id; a raising or absent accessor writes nothing and never errors. The capture calls
it wherever it records an item: through the one link parser (`ns.itemIdFromLink`), the shared item info
resolver, and each site that records an item by its id alone. The SavedVariables version moves to 134.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

SWORD, POTION, HELM = 2589, 858, 6097
SWORD_ICON, POTION_ICON, HELM_ICON = 132889, 134873, 133071


def _icons(a) -> dict:
    return a.db().get("itemIcons") or {}


def _bags(a, *items):
    for slot, item in enumerate(items, start=1):
        a.g.MOCK_SET_BAG_ITEM(0, slot, item, 1, None)   # no link: the bag snapshot records the id alone


def test_the_schema_version_is_134():
    """[RED] the new root section moves the SavedVariables version."""
    assert SCHEMA_VERSION == 134


def test_a_bag_item_recorded_by_id_notes_its_icon_at_the_root():
    """[RED] the bag snapshot records the id alone, so the site notes the icon itself."""
    a = load_addon(client="forever")
    a.set_item_meta(SWORD, icon=SWORD_ICON)
    a.set_item_meta(POTION, icon=POTION_ICON)
    _bags(a, SWORD, POTION)
    a.login()
    assert _icons(a) == {SWORD: SWORD_ICON, POTION: POTION_ICON}
    assert a.char()["bags"]["items"] == {SWORD: 1, POTION: 1}
    assert a.error_handler_calls() == []


def test_an_item_recorded_from_a_link_notes_its_icon_through_the_parser():
    """[RED] gear is read by link: the one link parser notes the icon."""
    a = load_addon(client="forever")
    a.set_item_meta(HELM, icon=HELM_ICON)
    a.set_equipped_link(1, "|cff0070dd|Hitem:%d::::::::60:::::|h[Helm]|h|r" % HELM)
    a.login()
    assert _icons(a).get(HELM) == HELM_ICON


@pytest.mark.parametrize("answer", [None, "interface/icons/inv_sword_01", 0, -5, 132889.5])
def test_an_answer_that_is_not_a_positive_whole_file_id_writes_nothing(answer):
    """[RED] only a positive whole number is a file id."""
    a = load_addon(client="forever")
    a.set_item_meta(SWORD, icon=answer)
    _bags(a, SWORD)
    a.login()
    assert SWORD not in _icons(a)
    assert a.error_handler_calls() == []


def test_a_secret_answer_writes_nothing():
    """[RED] ADR 0332: a secret value is never stored."""
    a = load_addon(client="forever")
    a.set_item_meta(SWORD, icon=a.g.MOCK.SECRET_VALUE)
    _bags(a, SWORD)
    a.login()
    assert SWORD not in _icons(a)


def test_a_known_icon_is_never_cleared_and_a_late_answer_fills_in():
    """[RED] L3: an uncached first read writes nothing, a later one fills in, and a later nil keeps it."""
    a = load_addon(client="forever")
    _bags(a, SWORD)
    a.login()
    assert SWORD not in _icons(a)
    a.set_item_meta(SWORD, icon=SWORD_ICON)
    a.fire("BAG_UPDATE_DELAYED")
    assert _icons(a) == {SWORD: SWORD_ICON}
    a.set_item_meta(SWORD, icon=None)
    a.fire("BAG_UPDATE_DELAYED")
    assert _icons(a) == {SWORD: SWORD_ICON}


def test_a_raising_accessor_writes_nothing_and_the_capture_goes_on():
    """[RED] a raising `GetItemIconByID` costs the icon alone, never the bag snapshot."""
    a = load_addon(client="forever")
    a.g.C_Item.GetItemIconByID = a.lua.eval("function() error('boom') end")
    _bags(a, SWORD)
    a.login()
    assert SWORD not in _icons(a)
    assert a.char()["bags"]["items"] == {SWORD: 1}


def test_a_client_without_the_accessor_writes_no_section():
    """[RED] no `C_Item.GetItemIconByID`: no section, no error."""
    a = load_addon(client="forever")
    a.g.C_Item.GetItemIconByID = None
    _bags(a, SWORD)
    a.login()
    assert "itemIcons" not in a.db()
    assert a.char()["bags"]["items"] == {SWORD: 1}
    assert a.error_handler_calls() == []


def test_the_section_is_kept_across_sessions():
    """[RED] the root section is account-wide and kept like the characters."""
    a = load_addon(client="forever")
    a.set_item_meta(SWORD, icon=SWORD_ICON)
    _bags(a, SWORD)
    a.login()
    b = load_addon(client="forever", saved_vars=a.saved_vars())
    b.login()
    assert _icons(b).get(SWORD) == SWORD_ICON


def test_the_hearthstone_section_notes_the_stones_icon():
    """[RED] a ledger file records an item by id alone and notes it through `ns.noteItemIcon`."""
    a = load_addon(client="forever")
    a.set_time(1790000000)
    a.set_gettime(1000.0)
    a.set_item_meta(6948, icon=134414)
    a.set_item_cooldown(6948, 1000.0, 3600, 1)
    a.fire("BAG_UPDATE_COOLDOWN")
    assert a.hearth()["item"] == 6948
    assert _icons(a) == {6948: 134414}
