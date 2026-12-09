"""RED/GUARD specs for ADR 0587 D9/D10/D11 on the addon side: an occupied action-bar slot records
its tooltip (D9), the client's binding texts beside the raw key (D10) and a subtype macro's body
found by the name on its button (D11).

Ratified slot-entry keys (contents pass only, never read at logout, ADR 0440):

* ``tooltip``: ``LibStub("LibCaptureTooltip-1.0", true).buildTooltipLines(C_TooltipInfo.GetAction(slot).lines)``,
  key absent when there is no library or call, the call raises or answers nothing usable, a value
  is secret, or the mapped list is empty. Read once per occupied slot per pass, every action type.
* ``keyShort`` = ``GetBindingText(key, 1)``, ``keyText`` = ``GetBindingText(key)``: only for a slot
  with ``key``, each guarded on its own, each only when a non-empty string.
* ``body``: a macro slot WITH a non-empty subtype whose action-text name is a non-empty string calls
  ``GetMacroIndexByName(name)``; an answer that is a number > 0 is read with ``GetMacroInfo`` and
  its third return recorded when a non-empty string.

``action_bars()`` flattens a slot's ``tooltip`` Lua array into an ordered Python list.
Tags: [RED] fails today because the feature is missing, [GUARD] passes today and must stay green.
Lens origin in brackets (L1 contract, L2 adversarial, L3 stateful). Process: ADRs 0089/0139.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon

_KEY = "SHIFT-1"
_CMD = "ACTIONBUTTON1"


def _capture(a):
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    return ab["slots"]


def _fire_world(a):
    """Slot 1: a Fireball spell on a seeded, bound-able button."""
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0), binding_command=_CMD)
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")


def _bound(a, short="S-1", full="Shift-1"):
    a.set_binding(_CMD, _KEY)
    a.set_binding_text(_KEY, short, full)


def _macro_world(subtype="spell", text="Corruption", index=122, body="#showtooltip\n/cast Corruption",
                 slot=1, macro_id=547):
    """A subtype macro in ``slot`` whose button label is ``text``; ``GetMacroIndexByName`` and
    ``GetMacroInfo`` are staged so the name lookup resolves to ``index``."""
    a = load_addon()
    a.set_action(slot, "macro", macro_id, subtype)
    if subtype == "spell":
        a.set_spell_modern(macro_id, "Corruption")
    a.set_action_text(slot, text)
    if text:
        a.set_macro_index_by_name(text, index)
    if index is not None:
        a.set_macro(index, "Corruption", 136118, body)
    a.reset_action_call_logs()
    return a


def _line(text, **kw):
    return {"leftText": text, **kw}


# ── D9: the slot tooltip ═════════════════════════════════════════════════════
def test_occupied_slot_records_the_built_tooltip_lines_exactly():
    """[RED] [L1/L2/L3] The tooltip is the library's ``buildTooltipLines`` output: nil fields
    absent, a colour a lowercase ``rrggbb`` (0.5 rounds to ``80``), a ColorMixin read as well,
    a ``price`` and a right-only line keeping their fields; the rest of the entry is unchanged."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action_tooltip(1, [
        _line("Fireball", leftColor={"r": 1.0, "g": 0.5, "b": 0.0}),
        _line("Requires Level 1", rightText="Rank 1", rightColor={"r": 0.5, "g": 0.5, "b": 0.5}),
        _line("Hurls a fiery ball.", leftColor=a.color_mixin(1, 0.82, 0)),
        _line("Sell Price:", price=12345),
        {"rightText": "Right only"},
    ])
    slots = _capture(a)
    assert slots[1].get("tooltip") == [
        {"left": "Fireball", "leftColor": "ff8000"},
        {"left": "Requires Level 1", "right": "Rank 1", "rightColor": "808080"},
        {"left": "Hurls a fiery ball.", "leftColor": "ffd100"},
        {"left": "Sell Price:", "price": 12345},
        {"right": "Right only"},
    ]
    assert {k: v for k, v in slots[1].items() if k != "tooltip"} == {
        "t": "spell", "id": 133, "name": "Fireball"}


def test_every_action_type_gets_its_own_slots_tooltip():
    """[RED] [L1/L2/L3] Spell, item, index macro, subtype macro, equipment set and flyout slots each
    record the tooltip answered for THEIR slot id (not the action id); an occupied slot the
    client answers nothing for has no key."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_action(2, "item", 858)
    a.set_action(3, "macro", 7)
    a.set_macro(7, "Heal", 9, "/cast Heal")
    a.set_action(4, "macro", 547, "spell")
    a.set_action_text(4, "ES")
    a.set_action(5, "equipmentset", "fish")
    a.set_action(6, "flyout", 9)
    a.set_action(7, "spell", 134)
    for n in range(1, 7):
        a.set_action_tooltip(n, [_line(f"T{n}")])
    slots = _capture(a)
    for n in range(1, 7):
        assert slots[n].get("tooltip") == [{"left": f"T{n}"}], n
    assert "tooltip" not in slots[7]
    assert sorted(a.action_tooltip_calls()) == [1, 2, 3, 4, 5, 6, 7]


def test_a_pet_command_slot_reported_as_spell_zero_still_gets_a_tooltip():
    """[RED] [L2/L3] A pet command is ``("spell", 0)``: no invented name, id 0, but its tooltip is
    read like any other occupied slot."""
    a = load_addon()
    a.set_action(52, "spell", 0)
    a.set_action_tooltip(52, [_line("Attack", leftColor={"r": 1, "g": 1, "b": 1})])
    slot = _capture(a)[52]
    assert slot["id"] == 0 and slot["t"] == "spell" and "name" not in slot
    assert slot.get("tooltip") == [{"left": "Attack", "leftColor": "ffffff"}]


@pytest.mark.parametrize("how", ["nil", "empty_lines", "no_lines_key", "lines_not_a_table",
                                 "answer_not_a_table", "raises", "api_absent", "namespace_absent"])
def test_no_tooltip_key_when_the_call_gives_nothing_usable(how):
    """[GUARD] [L1/L2/L3] nil, an empty or missing ``lines``, a non-table answer, a raise, the call
    or its namespace absent: the slot keeps its ordinary entry with NO ``tooltip`` key, and one bad
    slot never costs another its tooltip. Passes today (nothing reads a tooltip); must stay green."""
    base = load_addon()
    _fire_world(base)
    baseline = _capture(base)[1]
    a = load_addon()
    _fire_world(a)
    if how == "nil":
        a.set_action_tooltip(1, None)
    elif how == "empty_lines":
        a.set_action_tooltip(1, [])
    elif how == "no_lines_key":
        a.set_action_tooltip(1, raw={})
    elif how == "lines_not_a_table":
        a.set_action_tooltip(1, raw={"lines": "garbage"})
    elif how == "answer_not_a_table":
        a.set_action_tooltip(1, raw="garbage")
    elif how == "raises":
        a.set_action_tooltip(1, raises=True)
    elif how == "api_absent":
        a.set_action_tooltip(1, [_line("Fireball")])
        a.drop_api("C_TooltipInfo.GetAction")
    else:
        a.set_action_tooltip(1, [_line("Fireball")])
        a.drop_api("C_TooltipInfo")
    slots = _capture(a)
    assert slots[1] == baseline
    assert "tooltip" not in slots[1]


@pytest.mark.parametrize("how", ["nil", "empty_lines", "no_lines_key", "lines_not_a_table",
                                 "answer_not_a_table", "raises"])
def test_a_slot_the_client_gives_nothing_for_never_costs_its_neighbour_its_tooltip(how):
    """[RED] [L3] Slot 1 answers nothing usable (any way), slot 2 a good tooltip: slot 2 still
    records it, and slot 1 has none."""
    a = load_addon()
    _fire_world(a)
    a.set_action(2, "spell", 134)
    a.set_spell_modern(134, "Frostbolt")
    a.set_action_tooltip(2, [_line("Frostbolt")])
    if how == "nil":
        a.set_action_tooltip(1, None)
    elif how == "empty_lines":
        a.set_action_tooltip(1, [])
    elif how == "no_lines_key":
        a.set_action_tooltip(1, raw={})
    elif how == "lines_not_a_table":
        a.set_action_tooltip(1, raw={"lines": "garbage"})
    elif how == "answer_not_a_table":
        a.set_action_tooltip(1, raw="garbage")
    else:
        a.set_action_tooltip(1, raises=True)
    slots = _capture(a)
    assert "tooltip" not in slots[1]
    assert slots[2].get("tooltip") == [{"left": "Frostbolt"}]


@pytest.mark.parametrize("field", ["leftText", "rightText", "leftColor", "price"])
def test_a_secret_value_in_any_line_records_no_tooltip(field):
    """[GUARD] [L1/L2/L3] A secret value anywhere (here in the LAST of three lines) drops the whole
    tooltip, never a partial one. Passes today (nothing reads a tooltip); must stay green."""
    a = load_addon()
    _fire_world(a)
    secret = a.g.MOCK.SECRET_VALUE
    last = _line("Last")
    if field == "leftColor":
        last["leftColor"] = {"r": secret, "g": 0.5, "b": 0.5}
    else:
        last[field] = secret
    a.set_action_tooltip(1, [_line("Fireball"), _line("Instant"), last])
    slot = _capture(a)[1]
    assert "tooltip" not in slot
    assert slot["name"] == "Fireball"


def test_an_absent_library_means_no_tooltip_key():
    """[GUARD] [L1/L2/L3] ``LibStub(..., true)`` answering nil records no tooltip and raises
    nothing. Passes today; must stay green."""
    a = load_addon()
    _fire_world(a)
    a.unregister_lib()
    a.set_action_tooltip(1, [_line("Fireball")])
    assert _capture(a)[1] == {"t": "spell", "id": 133, "name": "Fireball"}


def test_a_tooltip_that_maps_to_zero_lines_records_no_key():
    """[GUARD] [L2] A line that is only a product reference (no text) is dropped by the library; an
    empty mapped list means no ``tooltip`` key. Passes today; must stay green."""
    a = load_addon()
    _fire_world(a)
    a.set_action_tooltip(1, [{"tooltipID": 858, "tooltipType": 0}])
    assert "tooltip" not in _capture(a)[1]


def test_a_large_tooltip_keeps_every_line_in_order_and_unicode_verbatim():
    """[RED] [L2] Twelve lines (L2 before L10, no string sort) plus a unicode line with an escape,
    byte-identical."""
    a = load_addon()
    _fire_world(a)
    lines = [_line(f"L{i}") for i in range(1, 13)] + [_line("Ñandú\nline2 |cff00ff00x|r")]
    a.set_action_tooltip(1, lines)
    got = _capture(a)[1].get("tooltip") or []
    assert [l["left"] for l in got] == [f"L{i}" for i in range(1, 13)] + ["Ñandú\nline2 |cff00ff00x|r"]


def test_one_tooltip_read_per_occupied_slot_per_pass_and_never_for_an_empty_slot():
    """[RED] [L2/L3] Slots 1 and 2 occupied, slot 5 empty but with a stale tooltip staged: three
    triggers inside the debounce read slots 1 and 2 once each and slot 5 never."""
    a = load_addon()
    _fire_world(a)
    a.set_action(2, "spell", 134)
    a.set_action_tooltip(1, [_line("A")])
    a.set_action_tooltip(2, [_line("B")])
    a.set_action_tooltip(5, [_line("stale")])
    a.reset_action_call_logs()
    for _ in range(3):
        a.actionbar_slot_changed()
    a.flush_timers()
    assert sorted(a.action_tooltip_calls()) == [1, 2]
    assert 5 not in a.action_bars()["slots"]


def test_a_raise_on_one_slot_spares_the_next():
    """[RED] [L3] Slot 1's call raises, slot 3's answers: slot 3 still records its tooltip, slot 1
    has none, and the asks are exactly the occupied slots in order."""
    a = load_addon()
    a.set_action(1, "spell", 133)
    a.set_action(3, "spell", 134)
    a.set_action_tooltip(1, raises=True)
    a.set_action_tooltip(3, [_line("Good")])
    a.set_action_tooltip(2, [_line("stale")])
    a.reset_action_call_logs()
    slots = _capture(a)
    assert a.action_tooltip_calls() == [1, 3]
    assert "tooltip" not in slots[1]
    assert slots[3].get("tooltip") == [{"left": "Good"}]


def test_a_later_pass_replaces_clears_and_heals_the_tooltip_with_no_stale_key():
    """[RED] [L2/L3] Pass 1 records A; pass 2 B (replaced); pass 3 the client answers nothing (no
    stale key); pass 4 answers again (healed); pass 5 the slot is reassigned to an item with a
    different tooltip and carries no leftover decoration."""
    a = load_addon()
    a.set_action(61, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action_tooltip(61, [_line("A")])
    assert _capture(a)[61].get("tooltip") == [{"left": "A"}]
    a.set_action_tooltip(61, [_line("B")])
    assert _capture(a)[61].get("tooltip") == [{"left": "B"}]
    a.set_action_tooltip(61, None)
    assert "tooltip" not in _capture(a)[61]
    a.set_action_tooltip(61, [_line("C")])
    assert _capture(a)[61].get("tooltip") == [{"left": "C"}]
    a.set_action(61, "item", 858)
    a.set_item_info_modern(858, "Potion", link="|cffffffff|Hitem:858:0:0:0:0:0:0:0|h[Potion]|h|r")
    a.set_action_tooltip(61, [_line("Item tip")])
    slot = _capture(a)[61]
    assert slot["t"] == "item" and slot.get("tooltip") == [{"left": "Item tip"}]
    assert "subType" not in slot and "body" not in slot


# ── D10: the binding texts ═══════════════════════════════════════════════════
def test_a_bound_slot_records_the_key_and_both_binding_texts():
    """[RED] [L1/L2/L3] ``keyShort`` = ``GetBindingText(key, 1)`` and ``keyText`` =
    ``GetBindingText(key)`` beside the raw ``key``; the long call passes no second argument."""
    a = load_addon()
    _fire_world(a)
    _bound(a, "S-1", "Shift-1")
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert slot == {"t": "spell", "id": 133, "name": "Fireball", "key": _KEY,
                    "keyShort": "S-1", "keyText": "Shift-1"}
    calls = a.binding_text_calls()
    assert len(calls) == 2 and set(calls) == {(_KEY, 1), (_KEY, None)}


def test_an_unbound_slot_has_no_binding_text_keys_and_makes_no_call():
    """[GUARD] [L1/L2/L3] No ``key`` means no ``GetBindingText`` call and no ``keyShort`` /
    ``keyText``. Passes today; must stay green."""
    a = load_addon()
    _fire_world(a)
    a.set_binding(_CMD, None)
    a.set_binding_text(_KEY, "S-1", "Shift-1")
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert "key" not in slot and "keyShort" not in slot and "keyText" not in slot
    assert a.binding_text_calls() == []


@pytest.mark.parametrize("arm", ["short", "full"])
@pytest.mark.parametrize("bad", [None, "", 5, True, "raise"])
def test_binding_text_fields_degrade_independently(arm, bad):
    """[RED] [L1/L2/L3] A short (or long) answer that is nil, empty, not a string or a raise loses
    only its own key; the other text and the raw ``key`` survive."""
    a = load_addon()
    _fire_world(a)
    a.set_binding(_CMD, _KEY)
    good_short, good_full = "S-1", "Shift-1"
    kw = {}
    short, full = good_short, good_full
    if bad == "raise":
        kw[f"{arm}_raises"] = True
    elif arm == "short":
        short = bad
    else:
        full = bad
    a.set_binding_text(_KEY, short, full, **kw)
    slot = _capture(a)[1]
    assert slot["key"] == _KEY and slot["name"] == "Fireball"
    if arm == "short":
        assert "keyShort" not in slot and slot.get("keyText") == good_full
    else:
        assert "keyText" not in slot and slot.get("keyShort") == good_short


def test_the_binding_text_function_absent_keeps_the_key_without_texts():
    """[GUARD] [L1/L2/L3] No ``GetBindingText`` global: ``key`` kept, neither text recorded, no
    error. Passes today; must stay green."""
    a = load_addon()
    _fire_world(a)
    _bound(a)
    a.drop_api("GetBindingText")
    slot = _capture(a)[1]
    assert slot["key"] == _KEY
    assert "keyShort" not in slot and "keyText" not in slot


# ── D11: a subtype macro's body by name ══════════════════════════════════════
def test_a_subtype_macro_records_the_body_found_by_its_name():
    """[RED] [L1/L2/L3] The name (the button's action text) goes to ``GetMacroIndexByName``; the
    index it answers goes to ``GetMacroInfo``, never the macro id (547, staged as a decoy), and
    the third return is the ``body``. name/id/subType/resolvesTo/icon are unchanged."""
    a = _macro_world()
    a.set_macro(547, "DECOY", 1, "/decoy")
    a.set_action_texture(1, 136118)
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert slot == {"t": "macro", "id": 547, "name": "Corruption", "subType": "spell",
                    "resolvesTo": "Corruption", "icon": 136118,
                    "body": "#showtooltip\n/cast Corruption"}
    assert a.macro_index_by_name_calls() == ["Corruption"]
    assert a.macro_info_calls() == [122]


@pytest.mark.parametrize("subtype", ["item", "companion"])
def test_item_and_unknown_subtype_macros_also_resolve_a_body_by_name(subtype):
    """[RED] [L1/L3] Any non-empty subtype string gets the name lookup, not just ``spell``."""
    a = _macro_world(subtype=subtype, text="Pot", index=130, body="/use Pot", macro_id=858)
    slot = _capture(a)[1]
    assert slot.get("body") == "/use Pot"
    assert slot["name"] == "Pot" and slot["subType"] == subtype


@pytest.mark.parametrize("answer", [None, 0, -1, "122", True, "raise"])
def test_no_body_when_the_name_lookup_answers_no_usable_index(answer):
    """[GUARD] [L1/L2/L3] Only a number > 0 is an index: nil, 0, -1, a numeric string, a boolean or
    a raise record no body, and ``GetMacroInfo`` is never called (a decoy macro sits at 122).
    Passes today; must stay green."""
    a = _macro_world()
    if answer == "raise":
        a.set_macro_index_by_name("Corruption", 122, raises=True)
    else:
        a.set_macro_index_by_name("Corruption", answer)
    a.set_macro(122, "Decoy", 1, "/decoy")
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert "body" not in slot
    assert slot["name"] == "Corruption" and slot["subType"] == "spell"
    assert a.macro_info_calls() == []


@pytest.mark.parametrize("how", ["lookup_absent", "info_nil", "info_raises", "body_nil",
                                 "body_empty", "body_number"])
def test_no_body_and_no_error_when_the_lookup_or_info_gives_nothing(how):
    """[GUARD] [L1/L2/L3] The lookup function absent, ``GetMacroInfo`` answering nothing or raising,
    or a body that is nil, empty or not a string: no ``body`` key, the rest of the entry intact.
    Passes today; must stay green."""
    a = _macro_world()
    if how == "lookup_absent":
        a.drop_api("GetMacroIndexByName")
    elif how == "info_nil":
        a.set_macro(122, "Corruption", 1, None)
        a.lua.execute("MOCK.macros[122] = nil")
    elif how == "info_raises":
        a.set_macro_api_error()
    elif how == "body_nil":
        a.set_macro(122, "Corruption", 1, None)
    elif how == "body_empty":
        a.set_macro(122, "Corruption", 1, "")
    else:
        a.set_macro(122, "Corruption", 1, 123)
    slot = _capture(a)[1]
    assert "body" not in slot
    assert slot["subType"] == "spell" and slot["name"] == "Corruption"
    assert slot["resolvesTo"] == "Corruption"


@pytest.mark.parametrize("text", [None, ""])
def test_no_lookup_when_the_action_text_is_missing_or_empty(text):
    """[GUARD] [L1/L2/L3] A subtype macro with no usable name never calls the lookup, never calls
    ``GetMacroInfo`` and has no ``name``/``body``. Passes today; must stay green."""
    a = load_addon()
    a.set_action(1, "macro", 547, "spell")
    a.set_spell_modern(547, "Corruption")
    a.set_action_text(1, text)
    a.set_macro_index_by_name("Corruption", 122)
    a.set_macro(122, "Corruption", 1, "/decoy")
    a.reset_action_call_logs()
    slot = _capture(a)[1]
    assert a.macro_index_by_name_calls() == []
    assert a.macro_info_calls() == []
    assert "body" not in slot and "name" not in slot


def test_the_name_lookup_is_confined_to_subtype_macros():
    """[GUARD] [L1/L2/L3] An index macro (no subtype, or an empty one), a spell and an item slot make
    no ``GetMacroIndexByName`` call; the index macros keep the ``GetMacroInfo`` path (7 and 8), a
    decoy name staged for each. Passes today; must stay green."""
    a = load_addon()
    a.set_action(1, "macro", 7)
    a.set_action_text(1, "WRONG")
    a.set_macro(7, "Heal", 1, "/cast Heal")
    a.set_action(2, "macro", 8, "")
    a.set_action_text(2, "WRONG2")
    a.set_macro(8, "Bandage", 1, "/use Bandage")
    a.set_action(3, "spell", 133)
    a.set_action(4, "item", 858)
    a.set_macro_index_by_name("WRONG", 9)
    a.set_macro_index_by_name("WRONG2", 9)
    a.reset_action_call_logs()
    slots = _capture(a)
    assert a.macro_index_by_name_calls() == []
    assert slots[1].get("body") == "/cast Heal" and slots[2].get("body") == "/use Bandage"
    assert a.macro_info_calls().count(7) == 1 and a.macro_info_calls().count(8) == 1
    assert 9 not in a.macro_info_calls()


@pytest.mark.parametrize("name", ["Pet Attack MO", 'Ñ "quo\'te" ', "  spaced  "])
def test_the_macro_name_is_passed_verbatim(name):
    """[RED] [L2] The action text reaches ``GetMacroIndexByName`` untrimmed and uncased."""
    a = _macro_world(text=name)
    _capture(a)
    assert a.macro_index_by_name_calls() == [name]


def test_the_macro_body_heals_and_leaves_no_stale_body_after_a_failed_lookup():
    """[RED] [L2/L3] Pass 1 body ``/b1``; pass 2 the lookup answers nil (no stale body); pass 3 the
    macro was edited and the lookup answers again (``/b2``)."""
    a = _macro_world(body="/b1")
    assert _capture(a)[1].get("body") == "/b1"
    a.set_macro_index_by_name("Corruption", None)
    assert "body" not in _capture(a)[1]
    a.set_macro_index_by_name("Corruption", 122)
    a.set_macro(122, "Corruption", 136118, "/b2")
    assert _capture(a)[1].get("body") == "/b2"


# ── ADR 0440: nothing new is read at logout ══════════════════════════════════
def test_logout_keeps_the_saved_tooltip_texts_and_body_and_reads_nothing_new():
    """[RED] [L1/L2/L3] After a settle pass that recorded a tooltip, both binding texts and a macro
    body, every staged answer changes and the client answers no contents; the logout pass keeps the
    saved slots exactly and asks for no tooltip, no binding text, no macro index and no macro info."""
    a = load_addon()
    _fire_world(a)
    _bound(a)
    a.set_action_tooltip(1, [_line("Fireball")])
    a.set_action(2, "macro", 547, "spell")
    a.set_spell_modern(547, "Corruption")
    a.set_action_text(2, "Corruption")
    a.set_macro_index_by_name("Corruption", 122)
    a.set_macro(122, "Corruption", 136118, "/cast Corruption")
    a.set_action_tooltip(2, [_line("Corruption")])
    a.set_time(1_000_000)
    a.login()
    a.flush_timers()
    before = a.action_bars()["slots"]
    assert before[1].get("tooltip") == [{"left": "Fireball"}]
    assert before[1].get("keyShort") == "S-1" and before[2].get("body") == "/cast Corruption"
    a.set_action_tooltip(1, [_line("Changed")])
    a.set_binding_text(_KEY, "X", "Y")
    a.set_macro_index_by_name("Corruption", 123)
    a.set_macro(123, "Corruption", 1, "/changed")
    a.clear_action(1)
    a.clear_action(2)
    a.reset_action_call_logs()
    a.set_time(1_000_050)
    a.logout()
    assert a.action_bars()["slots"] == before
    assert a.action_tooltip_calls() == [] and a.binding_text_calls() == []
    assert a.macro_index_by_name_calls() == [] and a.macro_info_calls() == []
