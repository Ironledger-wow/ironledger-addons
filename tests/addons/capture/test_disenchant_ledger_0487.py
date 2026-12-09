"""ADR 0487 -- the first-party DISENCHANT ledger, Ironledger_Capture side (red phase, ADR 0139).

`DisenchantLedger.lua` replaces the temporary probe (`DisenchantProbe.lua`, deleted by green).
Binding interface (see the orchestrator's plan): the module remembers the spell id of the
player's last UNIT_SPELLCAST_SUCCEEDED (unit 'player' only); at LOOT_OPENED, when that cast is
13262 (Disenchant) and the first slot's first loot source GUID starts 'Item-', it appends
`{ts, link?, itemId, items = {{itemId, qty?}, ...}}` to the character's `disenchants` ring
(cap 2000). Not Journalator-gated. The matched cast is consumed (one cast, one entry). The
entry is a snapshot at open; an unreadable item slot or an unresolvable item writes nothing.

Tests marked [GUARD] pass before the feature exists (they pin a "writes nothing" negative that
must stay true once it lands); the rest are [RED] on the missing `disenchants` section.
Hermetic (ADR 0062): the real addon under the mock client.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

from pathlib import Path

from tests.wow_addon_harness import addon_files_from_toc, load_addon

DE = 13262
G = "Item-6923-0-400000009D346D7D"
LINK = "|cnIQ2:|Hitem:9847::::::::34:1490:::1:12728::::::|h[Conjurer's Cloak of Agility]|h|r"
LINK_S = "|cnIQ2:|Hitem:15010::::::::40:::::::::|h[Foo of the Bear]|h|r"
MOB = "Creature-0-4621-2991-81990-251707-000030B2CF"
ADDON = REPO_ROOT / "addons" / "Ironledger_Capture"


def _boot():
    a = load_addon()
    a.set_spell(DE, "Disenchant")
    return a


def _flat(x):
    if isinstance(x, dict):
        return [x[k] for k in sorted(x)]
    return list(x) if isinstance(x, list) else []


def _rows(a):
    out = []
    for r in _flat(a.char().get("disenchants")):
        r = dict(r)
        r["items"] = _flat(r.get("items"))
        out.append(r)
    return out


def _slot(item_id=10938, qty=1, guid=G, **kw):
    return {"item_id": item_id, "qty": qty, "sources": [(guid, qty)], **kw}


def _de(a, slots=None, guid=G, from_item=False, auto=True, close=False):
    """One whole disenchant: the cast, then the window."""
    a.cast_spell(DE)
    a.open_loot(slots if slots is not None else [_slot(guid=guid)], auto=auto,
                from_item=from_item)
    if close:
        a.close_loot()


def _stage(a, guid=G, link=LINK, item_id=9847):
    a.set_item_by_guid(guid, link, item_id)


# -- the measured happy path and its entry shape --------------------------------------------

def test_disenchant_cast_then_item_loot_writes_one_entry():
    """[RED] The measured sequence (isFromItem FALSE, which broke the probe): one entry with the
    time, the link, the item id and the materials in slot order."""
    a = _boot()
    a.set_time(1796232023)
    _stage(a)
    _de(a, [_slot(10938, 2, guid=G), _slot(10939, 1, guid=G)], auto=True, from_item=False)
    rows = _rows(a)
    assert len(rows) == 1
    assert rows[0]["ts"] == 1796232023 and rows[0]["itemId"] == 9847
    assert rows[0]["link"] == LINK
    assert rows[0]["items"] == [{"itemId": 10938, "qty": 2}, {"itemId": 10939, "qty": 1}]
    assert a.error_handler_calls() == [] and a.print_calls() == []


def test_is_from_item_and_autoloot_flags_are_irrelevant():
    """[RED] isFromItem true / nil / false and auto-loot on / off all write one identical-shape
    entry, and the entry stores none of those flags."""
    shapes = []
    for auto, from_item in ((True, True), (False, None), (True, False)):
        a = _boot()
        a.set_time(1790000000)
        _stage(a)
        _de(a, auto=auto, from_item=from_item)
        rows = _rows(a)
        assert len(rows) == 1
        for k in ("autoLoot", "isFromItem", "fromItem", "from_item", "auto"):
            assert k not in rows[0]
        shapes.append(rows[0])
    assert shapes[0] == shapes[1] == shapes[2]


def test_entry_is_written_at_open_before_any_slot_is_taken():
    """[RED] The record is a snapshot at open: nothing needs to be taken or closed."""
    a = _boot()
    _stage(a)
    _de(a, [_slot(10938)])
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["items"] == [{"itemId": 10938, "qty": 1}]


def test_taking_the_loot_closing_or_logging_out_does_not_change_the_entry():
    """[RED] Clearing slots, closing, and PLAYER_LOGOUT while open all leave exactly the
    open-time entry (no duplicate, nothing lost)."""
    a = _boot()
    _stage(a)
    _de(a, [_slot(10938), _slot(10939)])
    before = _rows(a)
    assert len(before) == 1 and len(before[0]["items"]) == 2
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.close_loot()
    assert _rows(a) == before
    b = _boot()
    _stage(b)
    _de(b, [_slot(10938), _slot(10939)])
    b.close_loot()
    assert len(_rows(b)) == 1
    c = _boot()
    _stage(c)
    _de(c)
    c.logout()
    assert len(_rows(c)) == 1


def test_loot_ledger_still_records_the_same_window_independently():
    """[RED] The disenchant window is ALSO a normal item-sourced loot row; the two sections do
    not interfere (Journalator absent)."""
    a = _boot()
    _stage(a)
    _de(a, [_slot(10938, 3)])
    a.clear_loot_slot(1)
    a.close_loot()
    assert len(_rows(a)) == 1
    ledger = a.loot_ledger()
    assert len(ledger) == 1 and ledger[0]["sourceType"] == "item"
    assert ledger[0]["items"] == [{"itemId": 10938, "qty": 3}]


# -- the trigger: the last cast, the unit, the source ---------------------------------------

def test_no_cast_at_all_writes_nothing():
    """[GUARD] An item-sourced window with no cast is not a disenchant (no section at all)."""
    a = _boot()
    _stage(a)
    a.open_loot([_slot()], auto=False, from_item=True)
    assert "disenchants" not in a.char() or _rows(a) == []


def test_last_cast_is_what_counts_a_later_cast_cancels_the_disenchant():
    """[GUARD] Disenchant then another spell, then an item window: nothing."""
    a = _boot()
    a.set_spell(999, "Mining")
    _stage(a)
    a.cast_spell(DE)
    a.cast_spell(999)
    a.open_loot([_slot()], from_item=False)
    assert _rows(a) == [] and a.error_handler_calls() == []


def test_non_player_casts_never_overwrite_or_arm_the_last_cast():
    """[RED] Another unit's casts are ignored both ways: a target's Disenchant arms nothing,
    and a target's other spell does not cancel the player's Disenchant."""
    a = _boot()
    a.set_spell(999, "Fireball")
    _stage(a)
    a.cast_spell(DE)
    a.cast_spell(999, unit="target")
    a.cast_spell(999, unit="party1")
    a.cast_spell(999, unit="pet")
    a.open_loot([_slot()], from_item=False)
    assert len(_rows(a)) == 1
    b = _boot()
    _stage(b)
    b.cast_spell(DE, unit="target")
    b.open_loot([_slot()], from_item=False)
    assert _rows(b) == []


def test_garbage_cast_ids_do_not_disturb_the_last_cast():
    """[RED] A nil, a non-numeric and a secret spell id never overwrite the remembered cast."""
    a = _boot()
    _stage(a)
    a.cast_spell(DE)
    a.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-1", None)
    a.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-1", "13262x")
    a.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-1", a.g.MOCK.SECRET_VALUE)
    a.open_loot([_slot()], from_item=False)
    assert len(_rows(a)) == 1 and a.error_handler_calls() == []


def test_only_a_succeeded_cast_arms_the_trigger():
    """[GUARD] START / INTERRUPTED / FAILED events for 13262 never arm it."""
    a = _boot()
    _stage(a)
    a.fire("UNIT_SPELLCAST_START", "player", "Cast-1", DE)
    a.fire("UNIT_SPELLCAST_INTERRUPTED", "player", "Cast-1", DE)
    a.fire("UNIT_SPELLCAST_FAILED", "player", "Cast-1", DE)
    a.open_loot([_slot()], from_item=False)
    assert _rows(a) == []


def test_another_spell_on_an_item_source_writes_nothing_and_the_loot_row_stays():
    """[GUARD] Pick Lock (or any non-13262 spell) on an item writes no disenchant; the loot
    ledger keeps its item row."""
    a = _boot()
    a.set_spell(999, "Pick Lock")
    _stage(a)
    a.cast_spell(999)
    a.open_loot([_slot(5503)])
    a.clear_loot_slot(1)
    a.close_loot()
    assert _rows(a) == []
    ledger = a.loot_ledger()
    assert len(ledger) == 1 and ledger[0]["sourceType"] == "item"


def test_disenchant_cast_then_a_non_item_source_writes_nothing():
    """[GUARD] A creature, node, player or malformed first source is not an item."""
    for src in (MOB, "GameObject-0-4621-2991-81990-1618-000030B545", "Player-1-ABC",
                "XItem-1-2-3", "item-1-2-3", "Item"):
        a = _boot()
        _stage(a, guid=src)
        a.cast_spell(DE)
        a.open_loot([_slot(guid=src)], from_item=False)
        assert _rows(a) == [], src


def test_the_first_slots_source_decides_not_a_later_slot():
    """[RED] Creature first / item second writes nothing; item first / creature second writes
    one entry."""
    a = _boot()
    _stage(a)
    a.cast_spell(DE)
    a.open_loot([_slot(1, guid=MOB), _slot(2, guid=G)], from_item=False)
    assert _rows(a) == []
    b = _boot()
    _stage(b)
    b.cast_spell(DE)
    b.open_loot([_slot(1, guid=G), _slot(2, guid=MOB)], from_item=False)
    assert len(_rows(b)) == 1


def test_loot_source_accessor_absent_raising_or_garbage_writes_nothing_without_error():
    """[GUARD] GetLootSourceInfo missing, raising, answering nothing, a number or a secret:
    no entry and no error."""
    def absent(a):
        a.drop_api("GetLootSourceInfo")

    def raising(a):
        a.break_accessor("GetLootSourceInfo", "boom")

    def secret(a):
        a.set_loot_secret("source_guid")

    for setup, slots in ((absent, [_slot()]), (raising, [_slot()]), (None, [{"item_id": 1}]),
                         (secret, [_slot()])):
        a = _boot()
        _stage(a)
        if setup:
            setup(a)
        a.cast_spell(DE)
        a.open_loot(slots, from_item=False)
        assert _rows(a) == []
        assert a.error_handler_calls() == []


def test_a_window_with_no_slots_writes_nothing():
    """[GUARD] A disenchant cast then a zero-slot window: no section, no error."""
    a = _boot()
    a.cast_spell(DE)
    a.open_loot([], from_item=False)
    assert _rows(a) == [] and a.error_handler_calls() == []


# -- one cast, one entry (the consumed cast) ------------------------------------------------

def test_two_back_to_back_disenchants_each_write_one_entry_in_order():
    """[RED] Two cast+window pairs: two entries, chronological, each with its own item and
    materials."""
    a = _boot()
    g2 = "Item-6923-0-400000009D346D80"
    _stage(a, G, LINK, 1001)
    _stage(a, g2, LINK_S, 1002)
    a.set_time(1000)
    _de(a, [_slot(10938, guid=G)], close=True)
    a.set_time(1010)
    _de(a, [_slot(10939, guid=g2)], close=True)
    rows = _rows(a)
    assert [r["ts"] for r in rows] == [1000, 1010]
    assert [r["itemId"] for r in rows] == [1001, 1002]
    assert [r["items"] for r in rows] == [[{"itemId": 10938, "qty": 1}],
                                           [{"itemId": 10939, "qty": 1}]]


def test_consecutive_disenchants_in_one_second_of_the_same_item_stay_two_entries():
    """[RED] Same second, same item link, two casts: two entries."""
    a = _boot()
    g2 = "Item-6923-0-400000009D346D80"
    _stage(a, G, LINK, 9847)
    _stage(a, g2, LINK, 9847)
    a.set_time(1790000000)
    _de(a, [_slot(guid=G)], close=True)
    _de(a, [_slot(guid=g2)], close=True)
    rows = _rows(a)
    assert len(rows) == 2 and {r["ts"] for r in rows} == {1790000000}
    assert rows[0]["link"] == rows[1]["link"] == LINK


def test_a_second_window_without_a_new_cast_is_not_a_second_disenchant():
    """[RED] A clam opened after a disenchant with no new cast writes nothing (the matched cast
    is consumed)."""
    a = _boot()
    g_clam = "Item-1-2-3"
    _stage(a)
    _stage(a, g_clam, "|cnIQ1:|Hitem:5524::::::::10:::::::::|h[Small Clam]|h|r", 5524)
    _de(a, close=True)
    a.open_loot([_slot(7973, guid=g_clam)], from_item=True)
    a.close_loot()
    assert len(_rows(a)) == 1


def test_a_clam_opened_after_a_disenchant_with_another_cast_in_between_writes_nothing():
    """[RED] The later cast replaces the consumed one; the clam is not a disenchant."""
    a = _boot()
    a.set_spell(777, "Opening")
    g_clam = "Item-1-2-3"
    _stage(a)
    _stage(a, g_clam, "|cnIQ1:|Hitem:5524::::::::10:::::::::|h[Small Clam]|h|r", 5524)
    _de(a, close=True)
    a.cast_spell(777)
    a.open_loot([_slot(7973, guid=g_clam)], from_item=True)
    assert len(_rows(a)) == 1


def test_a_re_fired_loot_opened_for_one_cast_writes_one_entry():
    """[RED] LOOT_OPENED fired twice over the same staged window and cast: one entry."""
    a = _boot()
    _stage(a)
    _de(a)
    a.fire("LOOT_OPENED", True, False)
    assert len(_rows(a)) == 1


def test_a_disenchant_cast_before_a_non_item_window_does_not_carry_to_a_later_clam():
    """[GUARD] Cast, creature window, other cast, item window: nothing."""
    a = _boot()
    a.set_spell(999, "Other")
    _stage(a, "Item-1-2-3", LINK, 5524)
    a.cast_spell(DE)
    a.open_loot([_slot(5, guid=MOB)], from_item=False)
    a.close_loot()
    a.cast_spell(999)
    a.open_loot([_slot(5, guid="Item-1-2-3")], from_item=True)
    assert _rows(a) == []


def test_a_new_window_while_the_previous_is_unclosed_still_records_both():
    """[RED] A lost LOOT_CLOSED does not swallow the next disenchant."""
    a = _boot()
    g2 = "Item-6923-0-400000009D346D80"
    _stage(a, G, LINK, 1001)
    _stage(a, g2, LINK_S, 1002)
    _de(a, [_slot(guid=G)])
    _de(a, [_slot(guid=g2)])
    assert len(_rows(a)) == 2


def test_reload_drops_the_cast_but_keeps_the_rows_and_registers_one_listener():
    """[RED] A reload between cast and window loses the cast; rows persist; after a reload a new
    cast writes exactly one more entry (not two)."""
    a = _boot()
    _stage(a)
    a.cast_spell(DE)
    a.reload()
    a.open_loot([_slot()], from_item=False)
    assert _rows(a) == []
    b = _boot()
    _stage(b)
    _de(b, close=True)
    b.reload()
    assert len(_rows(b)) == 1
    b.open_loot([_slot(guid="Item-1-2-3")], from_item=True)
    assert len(_rows(b)) == 1
    _stage(b)
    _de(b)
    assert len(_rows(b)) == 2


# -- item resolution ------------------------------------------------------------------------

def test_link_nil_falls_back_to_the_item_id_and_omits_the_link():
    """[RED] GetItemLinkByGUID nil, GetItemIDByGUID answering: itemId only, no `link` key."""
    a = _boot()
    _stage(a, link=None, item_id=9847)
    _de(a)
    rows = _rows(a)
    assert len(rows) == 1
    assert rows[0]["itemId"] == 9847 and "link" not in rows[0]
    assert rows[0]["items"] == [{"itemId": 10938, "qty": 1}]


def test_link_present_and_id_nil_derives_the_item_id_from_the_link():
    """[RED] The item id comes from the link's Hitem id when the id accessor answers nothing."""
    a = _boot()
    _stage(a, link=LINK_S, item_id=None)
    _de(a)
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["link"] == LINK_S and rows[0]["itemId"] == 15010


def test_a_link_is_stored_verbatim_with_its_suffix():
    """[RED] The link is stored byte for byte."""
    a = _boot()
    _stage(a, link=LINK_S, item_id=15010)
    _de(a)
    rows = _rows(a)
    assert rows[0]["link"] == LINK_S and rows[0]["itemId"] == 15010


def test_neither_link_nor_id_resolving_writes_nothing_and_raises_nothing():
    """[GUARD] An unstaged GUID answers nil from both: no entry, no error, nothing printed."""
    a = _boot()
    _de(a, guid="Item-9-9-9")
    assert _rows(a) == []
    assert a.error_handler_calls() == [] and a.print_calls() == []


def test_a_raising_or_secret_link_accessor_falls_back_to_the_id_without_a_link():
    """[RED] The link accessor raising, or answering a secret value, is treated as nil: the
    entry carries the id and no link (a secret is never stored)."""
    a = _boot()
    _stage(a, link=LINK, item_id=12345)
    a.break_accessor("C_Item.GetItemLinkByGUID", "boom")
    _de(a)
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["itemId"] == 12345 and "link" not in rows[0]
    b = _boot()
    _stage(b, link=LINK, item_id=12345)
    b.g.C_Item.GetItemLinkByGUID = lambda guid: b.g.MOCK.SECRET_VALUE
    _de(b)
    rows = _rows(b)
    assert len(rows) == 1 and rows[0]["itemId"] == 12345 and "link" not in rows[0]
    assert b.error_handler_calls() == []
    assert not b.db_holds_secret()


def test_missing_resolver_api_does_not_break_the_loot_ledger():
    """[GUARD] C_Item missing or its accessor raising: no entry, no error spam, and the loot
    ledger still records the window."""
    for setup in (lambda a: a.drop_api("C_Item"),
                  lambda a: (a.break_accessor("C_Item.GetItemLinkByGUID", "boom"),
                             a.break_accessor("C_Item.GetItemIDByGUID", "boom"))):
        a = _boot()
        _stage(a)
        setup(a)
        _de(a)
        a.clear_loot_slot(1)
        a.close_loot()
        assert _rows(a) == []
        ledger = a.loot_ledger()
        assert len(ledger) == 1 and ledger[0]["items"] == [{"itemId": 10938, "qty": 1}]


# -- the materials --------------------------------------------------------------------------

def test_coin_slots_are_excluded_and_only_item_slots_are_listed_in_slot_order():
    """[RED] Money slots never appear; item slots keep slot order; no `money` key on the entry."""
    a = _boot()
    _stage(a)
    _de(a, [_slot(10938, 1), {"coin": 25, "sources": [(G, 25)]}, _slot(10939, 2)])
    rows = _rows(a)
    assert len(rows) == 1
    assert rows[0]["items"] == [{"itemId": 10938, "qty": 1}, {"itemId": 10939, "qty": 2}]
    assert "money" not in rows[0]


def test_a_window_with_only_a_coin_slot_records_the_item_with_no_materials():
    """[RED] No item slots: an entry with empty (or absent) materials."""
    a = _boot()
    _stage(a)
    _de(a, [{"coin": 25, "sources": [(G, 25)]}])
    rows = _rows(a)
    assert len(rows) == 1 and rows[0]["itemId"] == 9847 and rows[0]["items"] == []


def test_identical_materials_are_not_merged_and_garbage_quantities_never_stored_raw():
    """[RED] One material per item slot in slot order (two 3s stay two). A nil, zero, negative
    or secret quantity is never stored raw (no 0, negative or secret value: the key is absent
    or 1)."""
    a = _boot()
    _stage(a)
    secret = a.g.MOCK.SECRET_VALUE
    qtys = [None, 0, -3, secret, 3, 3]
    _de(a, [{"item_id": 10940, "qty": q, "sources": [(G, 1)]} for q in qtys])
    items = _rows(a)[0]["items"]
    assert len(items) == len(qtys) and all(i["itemId"] == 10940 for i in items)
    for i in items[:4]:
        assert i.get("qty", 1) == 1
    assert items[4] == {"itemId": 10940, "qty": 3} and items[5] == {"itemId": 10940, "qty": 3}
    assert not a.db_holds_secret()


def test_an_unreadable_item_slot_writes_nothing_for_the_window():
    """[GUARD] A slot whose link is unreadable (nil) makes the whole record unwritten: a partial
    yield would bias the odds. No error."""
    a = _boot()
    _stage(a)
    _de(a, [_slot(10938), {"link": None, "type": 1, "sources": [(G, 1)]}, _slot(10978)])
    assert _rows(a) == [] and a.error_handler_calls() == []


def test_a_raising_slot_link_accessor_writes_nothing_for_the_window():
    """[GUARD] GetLootSlotLink raising: no entry, no error handler call."""
    a = _boot()
    _stage(a)
    a.set_loot_api_error("GetLootSlotLink")
    _de(a, [_slot(10938), _slot(10939)])
    assert _rows(a) == [] and a.error_handler_calls() == []


# -- the ring, the file, the schema ---------------------------------------------------------

def test_the_ring_caps_at_2000_and_evicts_the_oldest():
    """[RED] 2005 disenchants leave the newest 2000."""
    a = _boot()
    _stage(a)
    for i in range(2005):
        a.set_time(1000 + i)
        _de(a, close=True)
    rows = _rows(a)
    assert len(rows) == 2000
    assert rows[0]["ts"] == 1005 and rows[-1]["ts"] == 3004


def test_entries_survive_a_reload():
    """[RED] SavedVariables persists the section."""
    a = _boot()
    _stage(a)
    _de(a, close=True)
    a.reload()
    assert len(_rows(a)) == 1


def test_group_loot_disenchant_rolls_are_not_recorded():
    """[GUARD] A won disenchant roll (no player cast) and a creature window write nothing."""
    a = _boot()
    a.start_loot_roll(1, 10938, loot_handle="h")
    a.finish_loot_roll("h", won_item_id=10938)
    a.open_loot([_slot(5, guid=MOB)], from_item=False)
    assert _rows(a) == []


def test_the_probe_is_gone_the_ledger_is_in_the_toc_and_the_schema_is_at_least_127():
    """[RED] DisenchantProbe.lua is deleted and unlisted, DisenchantLedger.lua listed once,
    the probe key is no longer written, and the file version is 126."""
    names = [p.name for p in addon_files_from_toc()]
    assert "DisenchantProbe.lua" not in names
    assert names.count("DisenchantLedger.lua") == 1
    assert not (ADDON / "DisenchantProbe.lua").exists()
    assert (ADDON / "DisenchantLedger.lua").exists()
    a = _boot()
    _stage(a)
    _de(a)
    assert a.db()["v"] >= 127
    assert "disenchant" not in a.db().get("probes", {})
