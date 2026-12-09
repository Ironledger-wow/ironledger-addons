"""Host-side RED/GUARD specs for ADR 0583 D1/D2/D3 (addon half): an action-bar slot records the
texture the client draws, and a macro slot is decoded by the subtype the client answers.

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on ``["actionbars"]``. Process: ADRs 0089/0139 (red phase).

At authoring time the addon takes a slot's icon from the spell resolver (spell slots) or
``GetMacroInfo`` (macro slots), reads no texture at all, passes a macro's second
``GetActionInfo`` value to ``GetMacroInfo`` as if it were an index, records no ``subType`` or
``resolvesTo`` and no name for an equipment set. So every ``[RED]`` test fails because the
feature is MISSING. A ``[GUARD]`` test pins behaviour that is already true and must stay true.

Slot entry keys under test (binding interface): ``icon`` (the texture, a number > 0, else the
key is absent), ``subType`` (macro slots only), ``resolvesTo`` (macro with a subtype only).
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

_POTION_LINK = "|cffffffff|Hitem:858:0:0:0:0:0:0:0|h[Lesser Healing Potion]|h|r"


def _capture(a):
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    return ab["slots"]


# ── D1: one texture source for every action type ═════════════════════════════
def test_icon_is_the_client_texture_for_every_action_type():
    """[RED] D1: spell, item, macro (no subtype), equipmentset and flyout slots all record
    ``GetActionTexture`` as their icon. The retired per-type sources are staged with DIFFERENT
    decoy values so a leftover read cannot pass by coincidence."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", icon_id=555)
    a.set_action(2, "item", 6948)
    a.set_item_info_modern(6948, "Hearthstone", link=_POTION_LINK)
    a.set_action(3, "macro", 5)
    a.set_macro(5, "M", 999, "/cast x")
    a.set_action(4, "equipmentset", "quest")
    a.set_action(5, "flyout", 9)
    for slot, tex in ((1, 1001), (2, 1002), (3, 1003), (4, 1004), (5, 1005)):
        a.set_action_texture(slot, tex)
    slots = _capture(a)
    assert slots[1]["icon"] == 1001
    assert slots[2]["icon"] == 1002
    assert slots[3]["icon"] == 1003
    assert slots[4]["icon"] == 1004
    assert slots[5]["icon"] == 1005


def test_spell_slot_entry_is_exactly_the_texture_icon_not_the_resolvers():
    """[RED] D1: a spell slot's whole entry, with the resolver's iconID (135812) and the
    texture (135813) disagreeing."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", icon_id=135812)
    a.set_spell_subtext_modern(133, "Rank 1")
    a.set_action_texture(1, 135813)
    assert _capture(a)[1] == {"t": "spell", "id": 133, "name": "Fireball",
                              "rank": "Rank 1", "icon": 135813}


def test_item_slot_entry_gains_the_texture_icon_and_keeps_name_and_link():
    """[RED] D1: an item slot records an icon for the first time; name and link unchanged."""
    a = load_addon()
    a.set_action(2, "item", 858)
    a.set_item_info_modern(858, "Lesser Healing Potion", link=_POTION_LINK)
    a.set_action_texture(2, 134830)
    assert _capture(a)[2] == {"t": "item", "id": 858, "name": "Lesser Healing Potion",
                              "link": _POTION_LINK, "icon": 134830}


def test_unstaged_texture_leaves_icon_absent_with_no_fallback():
    """[RED] D1: a nil texture means no icon: the spell resolver's icon and ``GetMacroInfo``'s
    icon are not a fallback. Name and body are still captured."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", icon_id=555)
    a.set_action(2, "macro", 7)
    a.set_macro(7, "Heal", 999, "/cast Heal")
    slots = _capture(a)
    assert "icon" not in slots[1] and slots[1]["name"] == "Fireball"
    assert "icon" not in slots[2]
    assert slots[2]["name"] == "Heal" and slots[2]["body"] == "/cast Heal"


@pytest.mark.parametrize("garbage", [0, -5, "Interface\\Icons\\Spell_Fire", True])
def test_a_texture_that_is_not_a_positive_number_is_dropped(garbage):
    """[RED] D1: 0, a negative number, a string path and a boolean are never an icon. The
    resolver's icon is staged as a decoy so the absence is a real assertion."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", icon_id=555)
    a.set_action_texture(1, garbage)
    slot = _capture(a)[1]
    assert "icon" not in slot
    assert slot["id"] == 133 and slot["name"] == "Fireball"


def test_texture_resolver_prefers_the_namespace_over_the_global():
    """[RED] D1: when both arms exist the namespaced ``C_ActionBar`` answer wins."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action_texture(1, 10, legacy_global=False)
    a.set_action_texture(1, 20, namespace=False)
    assert _capture(a)[1]["icon"] == 10


def test_texture_resolver_falls_back_to_the_global_when_the_namespace_is_absent():
    """[RED] D1: ``C_ActionBar`` absent -> the global ``GetActionTexture`` answers."""
    a = load_addon()
    a.drop_api("C_ActionBar")
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action_texture(1, 777)
    assert _capture(a)[1]["icon"] == 777


def test_no_texture_accessor_at_all_keeps_every_slot_without_an_icon():
    """[RED] D1: neither accessor exists: no Lua error, every slot still captured with its
    old fields, no icon (decoys staged on the retired sources)."""
    a = load_addon()
    for name in ("C_ActionBar", "GetActionTexture", "GetActionText"):
        a.drop_api(name)
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", icon_id=555)
    a.set_action(2, "item", 6948)
    a.set_item_info_modern(6948, "Hearthstone", link=_POTION_LINK)
    a.set_action(3, "macro", 7)
    a.set_macro(7, "Heal", 999, "/cast Heal")
    a.set_action(4, "equipmentset", "x")
    slots = _capture(a)
    assert sorted(slots) == [1, 2, 3, 4]
    assert slots[1]["name"] == "Fireball" and slots[2]["name"] == "Hearthstone"
    assert slots[3]["name"] == "Heal" and slots[4]["name"] == "x"
    assert all("icon" not in s for s in slots.values())


def test_a_raising_texture_accessor_loses_only_the_icon():
    """[RED] D1: ``pcall`` guard: the accessor raising degrades one field, not the slot and
    not the other slots."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", icon_id=555)
    a.set_action(2, "macro", 7)
    a.set_macro(7, "Heal", 999, "/cast Heal")
    a.set_action_texture(1, 1001)
    a.set_action_api_error(texture=True)
    slots = _capture(a)
    assert slots[1] == {"t": "spell", "id": 133, "name": "Fireball"}
    assert slots[2] == {"t": "macro", "id": 7, "name": "Heal", "body": "/cast Heal"}


def test_unoccupied_slot_texture_is_never_read():
    """[GUARD] The capture is for occupied slots only: a stale texture on an empty slot
    produces no entry and no read of it."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action_texture(1, 1001)
    a.set_action_texture(5, 1234)
    a.reset_action_call_logs()
    slots = _capture(a)
    assert 5 not in slots
    assert 5 not in a.action_texture_calls()


# ── D2: a macro slot is decoded by the subtype ═══════════════════════════════
def test_macro_without_subtype_reads_getmacroinfo_by_index_icon_from_texture():
    """[RED] D2: no subtype -> the id is the macro index: name and body from
    ``GetMacroInfo``, icon from the texture, no ``subType``/``resolvesTo``, and the action
    text (a decoy here) is not consulted."""
    a = load_addon()
    a.set_action(61, "macro", 7)
    a.set_macro(7, "Heal", 999, "/cast Heal")
    a.set_action_texture(61, 4242)
    a.set_action_text(61, "WRONG")
    a.reset_action_call_logs()
    assert _capture(a)[61] == {"t": "macro", "id": 7, "name": "Heal", "body": "/cast Heal",
                               "icon": 4242}
    assert a.macro_info_calls() == [7]


def test_empty_string_subtype_is_the_index_path_and_records_no_subtype():
    """[RED] D2: ``''`` is the same as none."""
    a = load_addon()
    a.set_action(1, "macro", 7, "")
    a.set_macro(7, "Heal", 1, "/cast Heal")
    a.set_action_texture(1, 4242)
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert slot == {"t": "macro", "id": 7, "name": "Heal", "body": "/cast Heal", "icon": 4242}
    assert "subType" not in slot and "resolvesTo" not in slot
    assert a.macro_info_calls() == [7]


def test_spell_subtype_macro_never_calls_getmacroinfo_and_ignores_a_decoy_index():
    """[RED] D2: the measured 43-of-47 bug. ``GetActionInfo`` answers ``macro, 547, 'spell'``:
    547 is a spell id. A decoy macro at index 547 proves no ``GetMacroInfo`` path and no name
    join: the name is the action text, the resolved name is the spell's."""
    a = load_addon()
    a.set_action(1, "macro", 547, "spell")
    a.set_macro(547, "DECOY", 1, "/decoy body")
    a.set_spell_modern(547, "Earth Shock", icon_id=9)
    a.set_action_text(1, "ES macro")
    a.set_action_texture(1, 3131)
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert slot == {"t": "macro", "id": 547, "name": "ES macro", "subType": "spell",
                    "resolvesTo": "Earth Shock", "icon": 3131}
    assert a.macro_info_call_count() == 0


def test_item_subtype_macro_resolves_through_the_item_resolver_without_a_link():
    """[RED] D2: subtype ``'item'`` -> ``resolvesTo`` is the item's name; no link, no body,
    ``GetMacroInfo`` untouched."""
    a = load_addon()
    a.set_action(1, "macro", 858, "item")
    a.set_item_info_modern(858, "Lesser Healing Potion", link=_POTION_LINK)
    a.set_action_text(1, "Pot")
    a.set_action_texture(1, 134830)
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert slot == {"t": "macro", "id": 858, "name": "Pot", "subType": "item",
                    "resolvesTo": "Lesser Healing Potion", "icon": 134830}
    assert a.macro_info_call_count() == 0


def test_unknown_subtype_is_the_non_index_branch_with_no_resolves_to():
    """[RED] D2 (ruling 4): any non-empty subtype means the id is not a macro index;
    only ``spell`` and ``item`` have a resolver."""
    a = load_addon()
    a.set_action(1, "macro", 12, "companion")
    a.set_macro(12, "DECOY", 1, "/b")
    a.set_action_text(1, "X")
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert slot["subType"] == "companion" and slot["name"] == "X"
    assert "resolvesTo" not in slot and "body" not in slot
    assert a.macro_info_calls() == []


@pytest.mark.parametrize("how", ["unstaged", "empty", "api_absent"])
def test_subtype_macro_with_no_action_text_has_no_name(how):
    """[RED] D2 (ruling 12): the action text answers nil, ``''`` or does not exist: no
    ``name`` (never the spell's name, never ``macro 547``); the rest is still captured."""
    a = load_addon()
    if how == "api_absent":
        a.drop_api("C_ActionBar.GetActionText")
        a.drop_api("GetActionText")
    elif how == "empty":
        a.set_action_text(1, "")
    a.set_action(1, "macro", 547, "spell")
    a.set_spell_modern(547, "Earth Shock")
    slot = _capture(a)[1]
    assert "name" not in slot
    assert slot["subType"] == "spell" and slot["resolvesTo"] == "Earth Shock"


def test_subtype_macro_whose_spell_is_not_cached_keeps_the_subtype_without_resolves_to():
    """[RED] D2: the resolver answering nothing degrades one field."""
    a = load_addon()
    a.set_action(1, "macro", 99999, "spell")
    a.set_action_text(1, "Mystery")
    slot = _capture(a)[1]
    assert slot["subType"] == "spell" and slot["name"] == "Mystery"
    assert "resolvesTo" not in slot


def test_subtype_is_recorded_for_macro_slots_only():
    """[GUARD] D2 (ruling 5): a spell slot whose mock answers a third value records no
    ``subType`` and no ``resolvesTo`` (true today; must stay true once macros record one)."""
    a = load_addon()
    a.set_action(1, "spell", 133, "spell")
    a.set_spell_modern(133, "Fireball")
    slot = _capture(a)[1]
    assert "subType" not in slot and "resolvesTo" not in slot
    assert slot["name"] == "Fireball"


def test_subtype_macro_has_no_rank_and_no_link():
    """[RED] D2: no rank or item link is recorded for a subtype macro even when the spell
    has a rank staged."""
    a = load_addon()
    a.set_action(1, "macro", 116, "spell")
    a.set_spell_modern(116, "Frostbolt")
    a.set_spell_subtext_modern(116, "Rank 3")
    a.set_action_text(1, "Nuke")
    slot = _capture(a)[1]
    assert "rank" not in slot and "link" not in slot and "body" not in slot
    assert slot["resolvesTo"] == "Frostbolt"


# ── D3: an equipment-set slot's name is the set's name ═══════════════════════
def test_equipmentset_name_is_the_set_name_and_icon_is_the_texture():
    """[RED] D3."""
    a = load_addon()
    a.set_action(7, "equipmentset", "quest")
    a.set_action_texture(7, 132722)
    assert _capture(a)[7] == {"t": "equipmentset", "id": "quest", "name": "quest",
                              "icon": 132722}


def test_equipmentset_edge_ids_give_no_name_and_no_texture_gives_no_icon():
    """[RED] D3: only a non-empty string id is a set name; a missing texture is no icon."""
    a = load_addon()
    a.set_action(1, "equipmentset", "")
    a.set_action(2, "equipmentset", 42)
    a.set_action(3, "equipmentset", "fish")
    slots = _capture(a)
    assert "name" not in slots[1]
    assert "name" not in slots[2]
    assert slots[3]["name"] == "fish" and "icon" not in slots[3]


# ── stateful: one read per pass, healing, no stale keys, logout ═════════════
def test_one_texture_read_per_occupied_slot_per_pass_despite_a_triple_trigger():
    """[RED] D1: three triggers inside the debounce window are one pass, so one texture read
    per occupied slot and one label read for the subtype macro only."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action(2, "item", 858)
    a.set_item_info_modern(858, "Lesser Healing Potion", link=_POTION_LINK)
    a.set_action(61, "macro", 3)
    a.set_macro(3, "Bandage", 9, "/use Bandage")
    a.set_action(62, "macro", 547, "spell")
    a.set_spell_modern(547, "Earth Shock")
    a.reset_action_call_logs()
    for _ in range(3):
        a.actionbar_slot_changed()
    a.flush_timers()
    assert sorted(a.action_texture_calls()) == [1, 2, 61, 62]
    assert a.action_text_calls() == [62]
    assert a.macro_info_calls() == [3]


def test_a_later_pass_heals_an_icon_the_first_pass_could_not_read():
    """[RED] D1/D7: a first pass with no texture records no icon; the next pass with the
    texture ready fills it (latest-wins, no latch)."""
    a = load_addon()
    a.set_action(61, "macro", 547, "spell")
    a.set_spell_modern(547, "Starfire")
    a.set_action_text(61, "Starfire Macro")
    first = _capture(a)[61]
    assert "icon" not in first
    a.set_action_texture(61, 135753)
    assert _capture(a)[61]["icon"] == 135753


def test_a_reassigned_slot_does_not_keep_stale_subtype_keys():
    """[RED] D2/D7: slot 61 holds a subtype macro, then an index macro, then a spell; the
    new keys never stick."""
    a = load_addon()
    a.set_action(61, "macro", 547, "spell")
    a.set_spell_modern(547, "Starfire")
    a.set_action_text(61, "Starfire Macro")
    a.set_action_texture(61, 135753)
    assert _capture(a)[61]["subType"] == "spell"

    a.set_action(61, "macro", 3)
    a.set_macro(3, "Bandage", 9, "/use Bandage")
    a.set_action_texture(61, 133680)
    assert _capture(a)[61] == {"t": "macro", "id": 3, "name": "Bandage",
                               "body": "/use Bandage", "icon": 133680}

    a.set_action(61, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    assert set(_capture(a)[61]) == {"t", "id", "name", "icon"}


def test_logout_pass_reads_no_texture_or_label_and_keeps_the_contents():
    """[RED] ADR 0440 with the new reads: PLAYER_LOGOUT re-walks geometry only. The slot keeps
    the icon, subtype and resolved name the live pass wrote, and no accessor is called."""
    a = load_addon()
    a.set_action(62, "macro", 547, "spell")
    a.set_spell_modern(547, "Earth Shock")
    a.set_action_text(62, "ES macro")
    a.set_action_texture(62, 3131)
    before = _capture(a)[62]
    assert before["icon"] == 3131 and before["subType"] == "spell"

    a.set_action_texture(62, 9999)
    a.set_action_text(62, "Z")
    a.set_action(62, "macro", 3)
    a.reset_action_call_logs()
    a.logout()
    assert a.action_bars()["slots"][62] == before
    assert a.action_texture_calls() == []
    assert a.action_text_calls() == []
    assert a.macro_info_calls() == []


def test_schema_version_is_bumped_past_125_and_stamped():
    """[RED] D1: the addon's SCHEMA_VERSION moves past 126 and the saved header carries it."""
    a = load_addon()
    a.login()
    a.flush_timers()
    assert SCHEMA_VERSION >= 127
    assert a.db()["v"] == SCHEMA_VERSION
