"""ADR 0336 -- the first-party LOOT ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures a dated row per loot SOURCE per loot window into a new per-character
`["lootLedger"]` section. The capture
lives in a NEW file, `addons/Ironledger_Capture/LootLedger.lua`, listed in the toc after
`Ironledger_Capture.lua` and `QuestLedger.lua` and sharing the private namespace `ns`. Specs drive
the REAL addon through `tests/wow_addon_harness.py` and assert on the emitted
`Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69913, `tests/client_profiles/measurements/
forever_beta_1.60.1.69913_ledger_pass.json` `loot`): LOOT_READY(autoLoot) twice, LOOT_OPENED,
LOOT_SLOT_CLEARED per slot taken, LOOT_CLOSED twice, then CHAT_MSG_LOOT / PLAYER_MONEY /
CHAT_MSG_MONEY. `GetLootSlotInfo`, `GetLootSlotType`, `GetLootSlotLink` and the flattened
`GetLootSourceInfo` (guid, qty pairs) answer nothing once a slot is cleared, so the addon
snapshots at LOOT_OPENED. The target is NOT the source (a Peacebloom node was looted while a mob
was targeted). `LootSlot` is not called under auto-loot.

Binding rulings (LR1-LR12, orchestrator plan): one row per source GUID per window that has at
least one TAKEN item or coin; window = LOOT_OPENED .. FIRST LOOT_CLOSED; item with ONE source
pair counts the SLOT quantity, item with several pairs counts each pair's quantity; coin counts
each pair's copper per source; `sourceType` npc/world/item from the GUID prefix, anything else
leaves `sourceType` and ids ABSENT; `items` always a table, `money` only when readable; no
`sourceName` key ever; ring `LOOT_LEDGER_CAP = 2000`; SCHEMA_VERSION >= 71.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and
must stay green once it lands.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import re
from pathlib import Path


from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
APP_DIR = REPO_ROOT / "backend" / "ironledger"

MOB_A = "Creature-0-4621-2991-81990-251707-000030B2CF"      # npc 251707
MOB_B = "Creature-0-4621-2991-81990-252802-000030B1E6"      # npc 252802
NODE = "GameObject-0-4621-2991-81990-1618-000030B545"       # object 1618 (Peacebloom)
CHEST = "GameObject-0-6783-1-77531-106318-000031ABF6"       # object 106318
LOOT_API = ("GetNumLootItems", "GetLootSlotType", "GetLootSlotInfo", "GetLootSlotLink",
            "GetLootSourceInfo")


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon on the Forever client."""
    a = load_addon(client=client, **kw)
    a.set_map_id(None)
    return a


def _item(item_id, source=MOB_A, qty=1, pair_qty=None, **kw):
    """An item slot taken from one source (pair quantity defaults to the slot quantity)."""
    return {"item_id": item_id, "qty": qty,
            "sources": [(source, qty if pair_qty is None else pair_qty)], **kw}


def _coin(copper, source=MOB_A, **kw):
    return {"coin": copper, "sources": [(source, copper)], **kw}


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(1000 + n)
    a.set_money(1000 + n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


# -- 1-3: the row and when it lands ------------------------------------------------------

def test_full_measured_mob_sequence_writes_exactly_one_row():
    """[RED] READY x2, OPENED, CLEARED per slot, CLOSED x2, CHAT_MSG_LOOT, PLAYER_MONEY,
    CHAT_MSG_MONEY -> ONE row; the coin is counted once (29, not 58) and money events after the
    close never add to it."""
    a = _boot()
    a.set_time(1790000000)
    a.set_map_id(2521)
    a.set_money(338)
    a.loot_window([_item(4306), _coin(29)])
    a.loot_self(4306, 1)
    a.set_money(367)
    a.fire("PLAYER_MONEY")
    a.fire("CHAT_MSG_MONEY", "You loot 29 Copper.")
    a.flush_timers()
    assert a.loot_ledger() == [{
        "ts": 1790000000, "sourceType": "npc", "npcId": 251707, "mapId": 2521, "money": 29,
        "items": [{"itemId": 4306, "qty": 1}]}]


def test_double_ready_and_double_closed_commit_once():
    """[RED] LOOT_READY x2 and LOOT_CLOSED x2 (measured on every loot), and a stray third
    CLOSED, write ONE row with the item counted once."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(3820)])
    a.fire("LOOT_READY", True)
    a.clear_loot_slot(1)
    a.close_loot(times=2)
    a.fire("LOOT_CLOSED")
    a.flush_timers()
    rows = a.loot_ledger()
    assert len(rows) == 1
    assert rows[0]["sourceType"] == "npc" and rows[0]["npcId"] == 251707
    assert rows[0]["items"] == [{"itemId": 3820, "qty": 1}]


def test_coin_only_loot_is_a_row_with_empty_items_and_money_from_the_source_pair():
    """[RED] A coin slot is a row with `items` PRESENT and empty; the money is the per-source
    copper of the pair (29), not the PLAYER_MONEY delta and not the slot name."""
    a = _boot()
    a.set_time(1000)
    a.set_money(338)
    a.loot_window([_coin(29, MOB_B)])
    a.set_money(367)
    a.fire("PLAYER_MONEY")
    a.fire("CHAT_MSG_MONEY", "You loot 29 Copper.")
    a.flush_timers()
    assert a.loot_ledger() == [
        {"ts": 1000, "sourceType": "npc", "npcId": 252802, "money": 29, "items": []}]


# -- 4-9: attribution and which slots count ----------------------------------------------

def test_item_and_coin_on_one_source_share_one_row_item_quantity_is_the_slot_quantity():
    """[RED] The measured Battered Chest (a GameObject): coin 34, a potion whose SLOT quantity is
    2 but whose single source pair says 1, a mushroom cap 2 / 2. One row, `world` + objectId,
    and the potion counts 2 (LR3: one source pair -> the slot's quantity)."""
    a = _boot()
    a.set_time(5000)
    a.set_map_id(1412)
    a.loot_window([_coin(34, CHEST),
                   _item(118, CHEST, qty=2, pair_qty=1),
                   _item(4604, CHEST, qty=2)], closes=1, auto=False)
    assert a.loot_ledger() == [{
        "ts": 5000, "sourceType": "world", "objectId": 106318, "mapId": 1412, "money": 34,
        "items": [{"itemId": 118, "qty": 2}, {"itemId": 4604, "qty": 2}]}]


def test_area_loot_one_slot_with_two_sources_makes_two_rows_with_pair_quantities():
    """[RED] A slot listing several sources apportions by each pair's quantity, one row per
    source in first-appearance order; a coin slot splits its copper per source; total item
    quantity is conserved (2 + 1 = 3)."""
    a = _boot()
    a.set_time(1000)
    a.loot_window([
        _item(4306, MOB_A),
        _item(2447, MOB_B),
        {"item_id": 2589, "qty": 3, "sources": [(MOB_A, 2), (MOB_B, 1)]},
        {"coin": 30, "sources": [(MOB_A, 10), (MOB_B, 20)]}])
    rows = a.loot_ledger()
    assert rows == [
        {"ts": 1000, "sourceType": "npc", "npcId": 251707, "money": 10,
         "items": [{"itemId": 4306, "qty": 1}, {"itemId": 2589, "qty": 2}]},
        {"ts": 1000, "sourceType": "npc", "npcId": 252802, "money": 20,
         "items": [{"itemId": 2447, "qty": 1}, {"itemId": 2589, "qty": 1}]}]


def test_the_target_is_never_the_source():
    """[RED] A herb node looted while a mob is targeted is attributed to the node (measured
    trap); the target's name appears nowhere in the saved variables."""
    a = _boot()
    a.add_unit("target", MOB_A, "Mangy Boar", "WARRIOR", 3)
    a.set_time(1000)
    a.loot_window([_item(2447, NODE)])
    rows = a.loot_ledger()
    assert rows == [{"ts": 1000, "sourceType": "world", "objectId": 1618,
                     "items": [{"itemId": 2447, "qty": 1}]}]
    assert "npcId" not in rows[0]
    assert "Mangy Boar" not in a.saved_variables_text()


def test_only_taken_slots_count_with_full_bags_and_a_doubled_cleared():
    """[RED] A hand loot with full bags: coin and the potion taken (the potion's CLEARED fires
    twice), the mushroom left. Only what was taken is inflow."""
    a = _boot()
    a.set_time(5000)
    a.set_map_id(1412)
    slots = [_coin(34, CHEST), _item(118, CHEST, qty=2, pair_qty=1), _item(4604, CHEST, qty=2)]
    a.open_loot(slots, auto=False)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.clear_loot_slot(2)
    a.close_loot(times=1)
    rows = a.loot_ledger()
    assert rows == [{"ts": 5000, "sourceType": "world", "objectId": 106318, "mapId": 1412,
                     "money": 34, "items": [{"itemId": 118, "qty": 2}]}]
    assert "4604" not in repr(rows)


def test_nothing_taken_or_nothing_there_writes_no_row_and_no_section():
    """[GUARD] (passes before the ledger exists, by construction; must stay green after) A window
    closed with every slot left, and an empty window, write nothing and do not even create the
    section."""
    a = _boot()
    a.loot_window([_item(2447, NODE), _coin(34, NODE)], take=[])
    b = _boot()
    b.open_loot([])
    b.close_loot()
    for addon in (a, b):
        assert addon.loot_ledger() == []
        assert "lootLedger" not in addon.char()


def test_open_time_snapshot_survives_blanked_slots():
    """[RED] After LOOT_SLOT_CLEARED the client blanks the slot; the addon must have read type,
    link, quantity and source at LOOT_OPENED. The item and its node are still recorded."""
    a = _boot()
    a.set_time(7000)
    a.set_map_id(2521)
    a.open_loot([_item(2447, NODE)])
    a.clear_loot_slot(1)
    assert a.g.GetLootSlotInfo(1) is None and a.g.GetLootSourceInfo(1) is None   # blanked
    a.close_loot()
    rows = a.loot_ledger()
    assert rows == [{"ts": 7000, "sourceType": "world", "objectId": 1618, "mapId": 2521,
                     "items": [{"itemId": 2447, "qty": 1}]}]
    assert "money" not in rows[0]


def test_identical_items_in_two_slots_stay_two_entries():
    """[RED] Two slots holding the same item from the same source do not merge (the child
    table is per seq)."""
    a = _boot()
    a.loot_window([_item(2447, NODE), _item(2447, NODE)])
    rows = a.loot_ledger()
    assert len(rows) == 1
    assert rows[0]["items"] == [{"itemId": 2447, "qty": 1}, {"itemId": 2447, "qty": 1}]


def test_non_item_non_coin_slot_types_are_ignored():
    """[RED] A currency slot (type 3) is never recorded; beside a taken item only the item
    appears. Currency alone writes nothing."""
    a = _boot()
    a.loot_window([{"type": 3, "name": "Badge", "sources": [(MOB_A, 1)]}])
    assert a.loot_ledger() == []
    b = _boot()
    b.set_time(1000)
    b.loot_window([{"type": 3, "name": "Badge", "sources": [(MOB_A, 1)]}, _item(4306)])
    assert b.loot_ledger() == [{"ts": 1000, "sourceType": "npc", "npcId": 251707,
                                "items": [{"itemId": 4306, "qty": 1}]}]


# -- 10-13: window boundaries ------------------------------------------------------------

def test_unknown_duplicate_and_out_of_range_clears_and_unopened_events_are_ignored():
    """[RED] A CLEARED or CLOSED with no window, and a CLEARED for slot 1 twice, 9, 0, nil, 'x',
    change nothing: exactly one row with the item counted once."""
    a = _boot()
    a.fire("LOOT_SLOT_CLEARED", 1)
    a.fire("LOOT_CLOSED")
    assert "lootLedger" not in a.char()
    a.open_loot([_item(2447, NODE)])
    for bad in (1, 1, 9, 0, None, "x"):
        a.clear_loot_slot(bad)
    a.close_loot()
    assert [r["items"] for r in a.loot_ledger()] == [[{"itemId": 2447, "qty": 1}]]


def test_closed_without_opened_and_back_to_back_windows_do_not_leak():
    """[RED] Slot numbers restart every window: a late CLEARED(1) after window 2 closed must not
    mark window 2's untaken slot nor create a row."""
    a = _boot()
    a.fire("LOOT_CLOSED")
    a.set_time(100)
    a.loot_window([_item(4306, MOB_A)])
    a.set_time(200)
    a.open_loot([_item(2447, NODE)])
    a.close_loot(times=2)
    a.fire("LOOT_SLOT_CLEARED", 1)
    a.flush_timers()
    rows = a.loot_ledger()
    assert len(rows) == 1 and rows[0]["ts"] == 100
    assert rows[0]["items"] == [{"itemId": 4306, "qty": 1}]


def test_a_new_opened_commits_the_previous_unclosed_window():
    """[RED] A lost LOOT_CLOSED does not lose or merge the earlier window: OPENED while a window
    is open commits what was taken first."""
    a = _boot()
    a.set_time(100)
    a.open_loot([_item(4306, MOB_A)])
    a.clear_loot_slot(1)
    a.set_time(200)
    a.open_loot([_item(2447, NODE)])
    a.clear_loot_slot(1)
    a.close_loot(times=2)
    assert a.loot_ledger() == [
        {"ts": 100, "sourceType": "npc", "npcId": 251707, "items": [{"itemId": 4306, "qty": 1}]},
        {"ts": 200, "sourceType": "world", "objectId": 1618,
         "items": [{"itemId": 2447, "qty": 1}]}]


def test_logout_with_an_open_window_commits_once_and_a_late_closed_adds_nothing():
    """[RED] PLAYER_LOGOUT keeps the taken slots; the CLOSED that never mattered is no second
    copy."""
    a = _boot()
    a.open_loot([_item(4306)])
    a.clear_loot_slot(1)
    a.logout()
    assert len(a.loot_ledger()) == 1
    a.close_loot(times=2)
    a.flush_timers()
    rows = a.loot_ledger()
    assert len(rows) == 1 and rows[0]["items"] == [{"itemId": 4306, "qty": 1}]


# -- 14-16: stamping and garbage ---------------------------------------------------------

def test_ts_and_map_are_stamped_at_open_and_a_garbage_map_is_omitted():
    """[RED] ts and mapId are read at LOOT_OPENED; advancing time / changing map before the
    close moves nothing. A secret map, an absent map accessor and a nil map each leave `mapId`
    absent while the row is kept."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(2521)
    a.open_loot([_item(4306)])
    a.set_time(1009)
    a.set_map_id(1412)
    a.clear_loot_slot(1)
    a.close_loot()
    rows = a.loot_ledger()
    assert len(rows) == 1
    assert (rows[0]["ts"], rows[0]["mapId"]) == (1000, 2521)

    secret = _boot()
    secret.set_map_id(2521)
    secret.set_map_secret(True)
    secret.loot_window([_item(4306)])
    gone = _boot(absent_api=("C_Map.GetBestMapForUnit",))
    gone.loot_window([_item(4306)])
    nil = _boot()
    nil.set_map_id(None)
    nil.loot_window([_item(4306)])
    for addon in (secret, gone, nil):
        rows = addon.loot_ledger()
        assert len(rows) == 1 and rows[0]["items"] == [{"itemId": 4306, "qty": 1}]
        assert "mapId" not in rows[0]
    assert "__secret__" not in secret.saved_variables_text()


def test_unparseable_nil_and_secret_links_and_quantities():
    """[RED] A 'garbage' link keeps the entry with itemId absent; a nil link adds nothing; a
    secret link drops the entry; slot quantity nil, 0 or secret becomes 1; nothing secret is
    ever stored."""
    a = _boot()
    secret = a.g.MOCK.SECRET_VALUE
    a.loot_window([
        {"link": "garbage", "qty": 3, "sources": [(MOB_A, 1)]},
        {"name": "Linkless", "link": None, "sources": [(MOB_A, 1)]},
        _item(5, qty=0, pair_qty=1),
        _item(6, qty=None, pair_qty=1),
        {"link": secret, "sources": [(MOB_A, 1)]},
        _item(7, qty=secret, pair_qty=1)])
    rows = a.loot_ledger()
    assert len(rows) == 1
    assert rows[0]["items"] == [{"qty": 3}, {"itemId": 5, "qty": 1}, {"itemId": 6, "qty": 1},
                                {"itemId": 7, "qty": 1}]
    text = a.saved_variables_text()
    assert "__secret__" not in text and "SECRET" not in text


def test_secret_or_nonpositive_coin_copper_is_never_stored_and_never_blocks_the_items():
    """[RED] A coin pair whose copper is secret, zero or negative stores no `money`; the item
    taken beside it still lands, and the item beside a secret pair quantity keeps the slot
    quantity."""
    a = _boot()
    a.set_loot_secret("source_qty")
    a.loot_window([_item(2447, MOB_A, qty=2), _coin(29, MOB_A)])
    for copper in (0, -5):
        b = _boot()
        b.loot_window([_item(2447, MOB_A), _coin(copper, MOB_A)])
        rows = b.loot_ledger()
        assert len(rows) == 1 and rows[0]["items"] == [{"itemId": 2447, "qty": 1}]
        assert "money" not in rows[0]
    rows = a.loot_ledger()
    assert len(rows) == 1 and rows[0]["items"] == [{"itemId": 2447, "qty": 2}]
    assert "money" not in rows[0]
    assert "__secret__" not in a.saved_variables_text()


# -- 17-18: sources that are not a creature or a node ------------------------------------

def test_item_container_source_is_typed_item_and_other_guids_leave_the_source_absent():
    """[RED] LR4: an `Item-` GUID is `sourceType = "item"` with no id; Player-, a truncated
    `Creature-0-1`, '', a number and a secret GUID keep the inflow as a row with `sourceType`
    and ids ABSENT; several slots with unreadable sources share ONE source-less row."""
    a = _boot()
    cases = [("Item-0-4621-0-0-6948-0000AAAA", {"sourceType": "item"}),
             ("Player-4621-0000ABCD", {}), ("Creature-0-1", {}), ("", {}), (12345, {})]
    for ts, (guid, extra) in enumerate(cases, start=11):
        a.set_time(ts)
        a.loot_window([_item(111, guid)])
    a.set_time(30)
    a.set_loot_secret("source_guid")
    a.loot_window([_item(111, MOB_A)])
    a.set_loot_secret("source_guid", False)
    a.set_time(40)
    a.loot_window([_item(111, "Player-4621-0000ABCD"), _item(222, ""), _item(333, 99)])
    expected = [{"ts": ts, **extra, "items": [{"itemId": 111, "qty": 1}]}
                for ts, (guid, extra) in enumerate(cases, start=11)]
    expected.append({"ts": 30, "items": [{"itemId": 111, "qty": 1}]})
    expected.append({"ts": 40, "items": [{"itemId": 111, "qty": 1}, {"itemId": 222, "qty": 1},
                                         {"itemId": 333, "qty": 1}]})
    assert a.loot_ledger() == expected
    text = a.saved_variables_text()
    assert "__secret__" not in text and "SECRET" not in text


def test_source_accessor_absent_or_raising_keeps_the_items_with_no_source():
    """[RED] A missing or raising GetLootSourceInfo still records what was taken (a row with no
    source, no money) and never falls back to the target; the facet is reported unavailable
    when the accessor is absent."""
    absent = _boot(absent_api=("GetLootSourceInfo",))
    raising = _boot()
    raising.set_loot_api_error("GetLootSourceInfo")
    for a in (absent, raising):
        a.add_unit("target", MOB_A, "Mangy Boar", "WARRIOR", 3)
        a.set_time(1000)
        a.loot_window([_item(2447, MOB_A, qty=2), _coin(5, MOB_A)])
        assert a.loot_ledger() == [{"ts": 1000, "items": [{"itemId": 2447, "qty": 2}]}]
    _refresh(absent)
    assert "lootLedger" in (absent.unavailable() or {})


def test_a_raising_slot_accessor_fails_that_window_only_and_other_facets_continue():
    """[RED] GetLootSlotInfo raising loses that window, never escapes, leaves the existing
    ["loot"] ring (CHAT_MSG_LOOT create rows) working, and a later healthy window writes ONE
    row."""
    a = _boot()
    a.set_time(1000)
    a.set_loot_api_error("GetLootSlotInfo")
    a.loot_window([_item(4306)])
    a.loot_self(4306, 1, kind="create")
    assert a.loot_ledger() == []
    a.set_loot_api_error("GetLootSlotInfo", flag=False)
    a.set_time(2000)
    a.loot_window([_item(2447, NODE)])
    rows = a.loot_ledger()
    assert [r["ts"] for r in rows] == [2000]
    assert [(e["id"], e["src"]) for e in a.loot()] == [(4306, "create")]


# -- the existing facets ---------------------------------------------------------


def test_guard_existing_loot_and_loot_coord_facets_are_unchanged_beside_a_loot_window():
    """[GUARD] The ledger listens through `ns.on` only: the ["loot"] create ring and the
    ["lootCoords"] stream capture exactly as before when a loot window brackets the chat
    lines, and CHAT_MSG_LOOT stays registered."""
    a = _boot()
    a.set_time(1000)
    a.set_location("Durotar", "Valley of Trials", 0.42, 0.61, 1411)
    a.loot_window([_item(2447, NODE)])
    a.loot_self(2447, 1, kind="loot")
    a.set_time(1001)
    a.loot_self(1234, 2, kind="create")
    assert [(e["id"], e["src"]) for e in a.loot()] == [(1234, "create")]
    coords = a.loot_coords()
    assert len(coords) == 1 and coords[0]["ts"] == 1000 and coords[0]["mapid"] == 1411
    assert a.is_registered("CHAT_MSG_LOOT")


def test_lootslot_is_never_required_and_a_hand_loot_still_attributes():
    """[RED] The mechanism does not hook or need LootSlot (auto-loot never calls it): with it
    absent a hand loot (CLEARED doubled, CLOSED once) writes one row, the item counted once."""
    a = _boot(absent_api=("LootSlot",))
    a.set_time(1000)
    a.open_loot([_item(4306)], auto=False)
    a.clear_loot_slot(1)
    a.clear_loot_slot(1)
    a.close_loot(times=1)
    assert a.loot_ledger() == [{"ts": 1000, "sourceType": "npc", "npcId": 251707,
                                "items": [{"itemId": 4306, "qty": 1}]}]


# -- 23-24: reload and the ring ----------------------------------------------------------

def test_reload_keeps_rows_registers_one_listener_and_drops_an_open_window():
    """[RED] After Addon.reload() earlier rows persist, an unclosed window is lost (file locals
    reset), and a new loot writes exactly ONE row (no duplicate listener)."""
    a = _boot()
    a.set_time(100)
    a.loot_window([_item(4306)])
    a.set_time(200)
    a.open_loot([_item(2447, NODE)])
    a.clear_loot_slot(1)
    a.reload()
    assert a.is_registered("LOOT_OPENED")
    a.set_time(300)
    a.loot_window([_item(4306, MOB_B)])
    rows = a.loot_ledger()
    assert [r["ts"] for r in rows] == [100, 300]
    assert rows[1]["npcId"] == 252802


def test_ring_is_capped_at_2000_and_evicts_the_oldest_first():
    """[RED] LOOT_LEDGER_CAP = 2000, FIFO: 2001 windows leave 2000 rows, the first evicted."""
    a = _boot()
    for ts in range(1, 2002):
        a.set_time(ts)
        a.loot_window([_item(2447, NODE)])
    rows = a.loot_ledger()
    assert len(rows) == 2000
    assert rows[0]["ts"] == 2 and rows[-1]["ts"] == 2001


# -- 25-27: files, events, version, shared helpers ---------------------------------------

def test_toc_lists_the_loot_ledger_after_the_core_and_quest_ledger_and_the_boot_loads_it():
    """[RED] One file per ledger, toc-listed AFTER Ironledger_Capture.lua and QuestLedger.lua, each
    starting with the private-namespace line; the default boot executes the toc's list, so a
    row existing proves LootLedger.lua received the shared, non-nil ns."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "LootLedger.lua" in toc
    assert toc.index("LootLedger.lua") > toc.index("QuestLedger.lua") \
        > toc.index("Ironledger_Capture.lua")
    text = (LUA_DIR / "LootLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    a.loot_window([_item(4306)])
    assert len(a.loot_ledger()) == 1


def test_forever_profile_knows_the_loot_api_and_a_missing_required_one_is_reported():
    """[RED] The measured events and accessors are in the Forever profile and the events
    register; a client lacking a REQUIRED event or accessor reports `lootLedger` unavailable
    (ADR 0353) without bricking the addon, while missing OPTIONAL names (link, map, READY,
    CHAT_MSG_MONEY) do not."""
    profile = load_client_profile("forever")
    events = ["LOOT_READY", "LOOT_OPENED", "LOOT_SLOT_CLEARED", "LOOT_CLOSED"]
    assert not set(events) & set(profile["unknown_events"])
    assert set(LOOT_API) <= set(profile["api"])
    a = _boot()
    a.login()
    for event in ("LOOT_OPENED", "LOOT_SLOT_CLEARED", "LOOT_CLOSED"):
        assert a.is_registered(event), event
    _refresh(a)
    assert "lootLedger" not in (a.unavailable() or {})

    b = _boot(absent_events=("LOOT_SLOT_CLEARED",))
    _refresh(b)
    assert b.db().get("chars"), "an unknown event must not brick the addon"
    assert "lootLedger" in (b.unavailable() or {})
    for accessor in ("GetLootSlotInfo", "GetLootSlotType", "GetLootSourceInfo"):
        c = _boot(absent_api=(accessor,))
        _refresh(c)
        assert "lootLedger" in (c.unavailable() or {}), accessor

    d = _boot(absent_events=("LOOT_READY", "CHAT_MSG_MONEY"),
              absent_api=("GetLootSlotLink", "C_Map.GetBestMapForUnit"))
    _refresh(d)
    assert "lootLedger" not in (d.unavailable() or {})


def test_schema_version_is_bumped_and_written():
    """[RED] SCHEMA_VERSION moves to 71 or later and is the version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 71
    assert a.db().get("v") >= 71


def test_shared_helpers_have_one_definition_and_neither_ledger_keeps_an_inline_copy():
    """[RED] CLAUDE.md duplication rule (LR10): the event registration, number cleaner, map read
    and ring append live ONCE in `ns` (published by Ironledger_Capture.lua); the Lua-array reader and
    content-key digest live ONCE in `backend/ironledger/ingest/common.py`. Neither ledger file nor either ingest
    module keeps a second inline copy, and all of them use the shared names."""
    core = (LUA_DIR / "Ironledger_Capture.lua").read_text()
    quest = (LUA_DIR / "QuestLedger.lua").read_text()
    loot = (LUA_DIR / "LootLedger.lua").read_text()
    for name in ("on", "cleanNumber", "currentMapId", "ringAppend"):
        assert len(re.findall(rf"(?:function\s+ns\.{name}\b|ns\.{name}\s*=)", core)) == 1, name
        for text in (quest, loot):
            assert not re.search(rf"function\s+ns\.{name}\b|ns\.{name}\s*=", text), name
            assert re.search(rf"ns\.{name}\(", text), name
    for text in (quest, loot):
        assert not re.search(r"local function (on|clean|currentMapId)\b", text)
        assert "table.remove(" not in text, "the ring trim lives in ns.ringAppend"

    common = (APP_DIR / "ingest/common.py").read_text()
    assert len(re.findall(r"^def ordered_entries\b", common, re.M)) == 1
    assert len(re.findall(r"^def ct_event_key\b", common, re.M)) == 1
    for module in ("ingest/capture/quest_turnins.py", "ingest/capture/loot_ledger.py"):
        text = (APP_DIR / module).read_text()
        assert not re.search(r"^def (_ordered|ordered_entries|_event_key|ct_event_key)\b",
                             text, re.M), module
        assert "hashlib" not in text, module
        assert "ordered_entries" in text and "ct_event_key" in text, module


def test_shared_ledger_hook_helper_has_one_definition():
    """[RED] ADR 0336 taxi (R5): `ns.onHook` (the hooksecurefunc counterpart of `ns.on`) is
    defined ONCE, in Ironledger_Capture.lua; the taxi ledger file uses the shared names and keeps
    no inline copy, and its ingest module reuses `ct_event_key` instead of a second digest."""
    core = (LUA_DIR / "Ironledger_Capture.lua").read_text()
    taxi = (LUA_DIR / "TaxiLedger.lua").read_text()
    assert len(re.findall(r"(?:function\s+ns\.onHook\b|ns\.onHook\s*=)", core)) == 1
    for name in ("on", "onHook", "cleanNumber", "currentMapId", "ringAppend"):
        assert not re.search(rf"function\s+ns\.{name}\b|ns\.{name}\s*=", taxi), name
        assert re.search(rf"ns\.{name}\(", taxi), name
    assert not re.search(r"local function (on|onHook|clean|currentMapId)\b", taxi)
    assert "hooksecurefunc" not in taxi and "table.remove(" not in taxi
    text = (APP_DIR / "ingest/capture/taxi_ledger.py").read_text()
    assert not re.search(r"^def (_ordered|ordered_entries|_event_key|ct_event_key)\b", text, re.M)
    assert "hashlib" not in text
    assert "ct_event_key" in text


def test_repair_ledger_uses_the_shared_helpers_and_keeps_no_inline_copy():
    """[RED] ADR 0336 repair (R3/L6): RepairLedger.lua reaches the shared `ns.on` /
    `ns.onHook` / `ns.ringAppend` / `ns.cleanNumber` and defines none of them, installs no raw
    `hooksecurefunc`, trims no ring by hand; its ingest module reuses `ct_event_key`
    instead of a second digest."""
    repair = (LUA_DIR / "RepairLedger.lua").read_text()
    for name in ("on", "onHook", "cleanNumber", "ringAppend"):
        assert not re.search(rf"function\s+ns\.{name}\b|ns\.{name}\s*=", repair), name
        assert re.search(rf"ns\.{name}\(", repair), name
    assert not re.search(r"local function (on|onHook|clean|currentMapId)\b", repair)
    assert "hooksecurefunc" not in repair and "table.remove(" not in repair
    text = (APP_DIR / "ingest/capture/repair_ledger.py").read_text()
    assert not re.search(r"^def (_ordered|ordered_entries|_event_key|ct_event_key)\b", text, re.M)
    assert "hashlib" not in text
    assert "ct_event_key" in text
