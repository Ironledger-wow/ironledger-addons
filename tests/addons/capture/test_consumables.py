"""Host-side specs for the Ironledger_Capture ``["consumables"]`` capture (ADRs 0122, 0352).

RED phase (ADR 0139). ADR 0352 moves the ledger's trigger from the combat log's
``SPELL_CAST_SUCCESS`` to the player's own ``UNIT_SPELLCAST_SUCCEEDED``, turns the spell cache
into ``spellID -> [candidate items with counts]``, resolves a spell shared by several carried
items by which candidate's bag count FELL at the next ``BAG_UPDATE_DELAYED`` (Option E, R1-R3),
adds the ``C_Item.GetItemSpell`` resolver (D2, R5), the secret-id guard (D5), and the
``consumables`` requirement row without the combat log (R6). These specs drive the **real,
unmodified** addon through the mock WoW client and assert on
``Ironledger_CaptureDB[...]["consumables"]``.

Tags in docstrings:
  [RED]    fails today because the feature is missing.
  [GUARD]  passes today and must stay green once the feature lands.

Every "writes nothing" scenario ends with a CONTROL: a plain single-candidate potion use whose row
must be the ONLY row. A negative on its own passes vacuously against an addon that does not read
the event at all, so the control is what makes those tests red for the right reason today.

Test-infrastructure (tests/wow_addon_harness.py, ADR 0352 H1-H5): ``C_Item.GetItemSpell`` mock,
``stock_consumable``, ``use_item`` = ``UNIT_SPELLCAST_SUCCEEDED``,
``set_bag_count`` / ``clear_bag_slot`` / ``consume``, ``present_api=``.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import json
from pathlib import Path

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

MEASUREMENT = ((REPO_ROOT / "tests") / "client_profiles" / "measurements"
               / "forever_beta_1.60.1.70205_capture_probe.json")

# items (id, spell, name) taken from the measurement's `item_spells`
FOOD = (11584, 5004, "Cactus Apple Surprise")
DRINK_ONE = (5350, 430, "Conjured Water")
POTION = (118, 439, "Minor Healing Potion")
BANDAGE = (1251, 746, "Linen Bandage")
HEARTH = (6948, 8690, "Hearthstone")
WATER, SPRING, SHARED = 5350, 159, 430
WATER_NAME, SPRING_NAME = "Conjured Water", "Refreshing Spring Water"
MUFFIN, MUSHROOM, SHARED2 = 5349, 4604, 433
FIREBALL_SPELL = 133
CAST_GUID = "Cast-3-0-0-0-0-0000000000"
CONTROL = (118, 439, "Minor Healing Potion")   # the plain single-candidate use every negative ends with


# ── helpers ──────────────────────────────────────────────────────────────────
def _stock(a, item, *, bag=0, slot=1, stack=1, **kw):
    item_id, spell_id, name = item
    a.stock_consumable(item_id, spell_id, item_name=name, bag=bag, slot=slot, stack=stack, **kw)


def _shared(client="forever", water=16, spring=5, **boot):
    """Water x16 @(0,1) and Spring Water x5 @(0,2), both casting spell 430, cache built."""
    a = load_addon(client=client, **boot)
    a.stock_consumable(WATER, SHARED, item_name=WATER_NAME, bag=0, slot=1, stack=water)
    a.stock_consumable(SPRING, SHARED, item_name=SPRING_NAME, bag=0, slot=2, stack=spring)
    a.bag_update()
    return a


def _row(ts, item_id, name, spell_id):
    return {"ts": ts, "itemId": item_id, "itemName": name, "spellId": spell_id}


def _rows(a):
    return a.consumables()


def _control(a, ts=9000):
    """Stock the control potion, rebuild the cache, use it once."""
    _stock(a, CONTROL, bag=1, slot=1, stack=3)
    a.bag_update()
    a.set_time(ts)
    a.use_item(CONTROL[1])


def _assert_only_control(a, ts=9000):
    """[RED today] the ledger holds exactly the control row: every earlier scenario wrote nothing."""
    _control(a, ts)
    assert _rows(a) == [_row(ts, CONTROL[0], CONTROL[2], CONTROL[1])]


# ═══ A. Replay of the Forever measurement (item_use_casts) ═══════════════════════
_MEAS = json.loads(MEASUREMENT.read_text())
_REPLAYS = list(enumerate(_MEAS["item_use_casts"]))


def _expected_item(entry):
    falls = [d for d in entry["deltas"] if d["delta"] < 0]
    return (falls or entry["deltas"])[0]["itemID"]


@pytest.mark.parametrize("idx,entry", _REPLAYS,
                         ids=[f"{i}-spell{e['spellID']}" for i, e in _REPLAYS])
def test_a_replay_of_each_measured_use_writes_the_measured_item(idx, entry):
    """[RED] Each measured use replayed on the Forever profile: stock the deltas' items with
    `before`, cast at 1000, apply `after`, bag update at 1001 -> one row naming the item whose
    count fell (the 8690 delta-0 Hearthstone is still one row, written at the cast)."""
    spell = entry["spellID"]
    a = load_addon(client="forever")
    for i, d in enumerate(entry["deltas"]):
        name = _MEAS["item_spells"][str(d["itemID"])]["name"]
        a.stock_consumable(d["itemID"], spell, item_name=name, bag=0, slot=i + 1,
                           stack=d["before"])
    a.bag_update()
    a.set_time(1000)
    a.use_item(spell)
    for i, d in enumerate(entry["deltas"]):
        if d["after"] == 0:
            a.clear_bag_slot(0, i + 1)
        elif d["after"] != d["before"]:
            a.set_bag_count(0, i + 1, d["after"])
    a.set_time(1001)
    a.bag_update()
    want = _expected_item(entry)
    name = _MEAS["item_spells"][str(want)]["name"]
    assert _rows(a) == [_row(1000, want, name, spell)]


# ═══ B. Single candidate: written at the cast ════════════════════════════════
def test_b_food_drink_potion_bandage_each_write_one_exact_row_at_the_cast():
    """[RED] Four single-candidate uses with NO bag update in between: four exact rows."""
    a = load_addon(client="forever")
    for slot, item in enumerate((FOOD, DRINK_ONE, POTION, BANDAGE), start=1):
        _stock(a, item, slot=slot, stack=5)
    a.bag_update()
    for ts, item in zip((1000, 1010, 1020, 1030), (FOOD, DRINK_ONE, POTION, BANDAGE)):
        a.set_time(ts)
        a.use_item(item[1])
    assert _rows(a) == [_row(ts, i[0], i[2], i[1]) for ts, i in
                        zip((1000, 1010, 1020, 1030), (FOOD, DRINK_ONE, POTION, BANDAGE))]


def test_b_bandage_channel_starts_and_one_succeeded_write_one_row():
    """[RED] The measured bandage fires once at the start of the channel: two
    UNIT_SPELLCAST_CHANNEL_START plus one SUCCEEDED still make exactly one row."""
    a = load_addon(client="forever")
    _stock(a, BANDAGE, stack=5)
    a.bag_update()
    a.set_time(1000)
    a.fire("UNIT_SPELLCAST_CHANNEL_START", "player", CAST_GUID, BANDAGE[1])
    a.fire("UNIT_SPELLCAST_CHANNEL_START", "player", CAST_GUID, BANDAGE[1])
    a.use_item(BANDAGE[1])
    assert _rows(a) == [_row(1000, BANDAGE[0], BANDAGE[2], BANDAGE[1])]


def test_b_entry_has_exactly_four_keys_ts_itemid_itemname_spellid():
    """[RED] The shape is unchanged from ADR 0122 (D6): exactly those four keys."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=5)
    a.bag_update()
    a.set_time(4200)
    a.use_item(POTION[1])
    rows = _rows(a)
    assert len(rows) == 1
    assert set(rows[0]) == {"ts", "itemId", "itemName", "spellId"}
    assert rows[0] == _row(4200, 118, "Minor Healing Potion", 439)


def test_b_two_uses_keep_their_own_ts_in_order():
    """[RED] Two uses of one potion append two rows, each with its own cast ts."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=5)
    a.bag_update()
    a.set_time(1000); a.use_item(POTION[1])
    a.set_time(1050); a.use_item(POTION[1])
    assert [r["ts"] for r in _rows(a)] == [1000, 1050]


def test_b_hearthstone_use_is_written_at_the_cast_without_a_bag_update():
    """[RED] A reusable item (its count never falls) is written the moment it is cast: one
    candidate needs no bag evidence (D3: scope unchanged, reusable items included)."""
    a = load_addon(client="forever")
    _stock(a, HEARTH)
    a.bag_update()
    a.set_time(1000)
    a.use_item(HEARTH[1])
    assert _rows(a) == [_row(1000, 6948, "Hearthstone", 8690)]


def test_b_ring_is_capped_at_2000_fifo():
    """[RED] Past CONSUMABLE_BUFFER_CAP (2000) the oldest row is evicted."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=5)
    a.bag_update()
    for i in range(2005):
        a.set_time(10000 + i)
        a.use_item(POTION[1])
    rows = _rows(a)
    assert len(rows) == 2000
    assert rows[0]["ts"] == 10005
    assert rows[-1]["ts"] == 10000 + 2004


# ═══ C. A shared spell: resolved by which candidate's count fell ═════════════
def test_c_shared_cast_writes_nothing_until_the_bag_update_then_the_faller():
    """[RED] Spell 430 with two candidates: no row at the cast; at the update the water fell, so
    the row is water with the CAST's ts, its name and spell."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    assert _rows(a) == []
    a.consume(WATER)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == [_row(1000, WATER, WATER_NAME, SHARED)]


def test_c_spring_water_fell_attributes_to_spring_water():
    """[RED] The other candidate falling attributes the use to it."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.consume(SPRING)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == [_row(1000, SPRING, SPRING_NAME, SHARED)]


def test_c_no_candidate_fell_writes_nothing_and_a_later_fall_does_not_claim_it():
    """[RED] R2: the update that finds no fall clears the pending use; an unrelated later fall
    does not mislabel it."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.set_time(1001)
    a.bag_update()                       # nothing changed
    assert _rows(a) == []
    a.consume(WATER)                     # a later, unrelated fall
    a.set_time(1100)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_c_both_candidates_fell_writes_nothing():
    """[RED] More than one fall is not attributable: nothing is written."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.consume(WATER)
    a.consume(SPRING)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_c_a_rise_on_one_and_a_fall_on_the_other_attributes_to_the_faller():
    """[RED] R3: a rise is not a fall."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.set_bag_count(0, 1, 17)            # water rises
    a.consume(SPRING)                    # spring falls
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == [_row(1000, SPRING, SPRING_NAME, SHARED)]


def test_c_the_last_unit_consumed_counts_as_a_fall():
    """[RED] R3: a candidate gone from every slot has count 0, which is a fall."""
    a = _shared(spring=1)
    a.set_time(1000)
    a.use_item(SHARED)
    a.clear_bag_slot(0, 2)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == [_row(1000, SPRING, SPRING_NAME, SHARED)]


def test_c_counts_sum_over_every_carried_slot_and_bag():
    """[RED] R3: water split across (0,1) x10 and (1,1) x6; one unit consumed -> a fall of the
    SUM, attributed to water."""
    a = load_addon(client="forever")
    a.stock_consumable(WATER, SHARED, item_name=WATER_NAME, bag=0, slot=1, stack=10)
    a.stock_consumable(WATER, SHARED, item_name=WATER_NAME, bag=1, slot=1, stack=6)
    a.stock_consumable(SPRING, SHARED, item_name=SPRING_NAME, bag=0, slot=2, stack=5)
    a.bag_update()
    a.set_time(1000)
    a.use_item(SHARED)
    a.consume(WATER)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == [_row(1000, WATER, WATER_NAME, SHARED)]


def test_c_moving_a_stack_between_slots_changes_nothing():
    """[RED] R3: 3 units move from (0,1) to (1,1); the per-item total is unchanged, so no
    candidate fell and nothing is written."""
    a = load_addon(client="forever")
    a.stock_consumable(WATER, SHARED, item_name=WATER_NAME, bag=0, slot=1, stack=15)
    a.stock_consumable(WATER, SHARED, item_name=WATER_NAME, bag=1, slot=1, stack=1)
    a.stock_consumable(SPRING, SHARED, item_name=SPRING_NAME, bag=0, slot=2, stack=5)
    a.bag_update()
    a.set_time(1000)
    a.use_item(SHARED)
    a.set_bag_count(0, 1, 12)
    a.set_bag_count(1, 1, 4)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_c_two_casts_before_one_update_write_two_rows_with_their_own_ts():
    """[RED] D4: every pending use of the spell is written with its own cast ts."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.set_time(1001)
    a.use_item(SHARED)
    a.consume(WATER, 2)
    a.set_time(1002)
    a.bag_update()
    assert sorted((r["ts"], r["itemId"]) for r in _rows(a)) == [(1000, WATER), (1001, WATER)]


def test_c_alternating_uses_across_updates_attribute_each_correctly():
    """[RED] R1: the baseline is the cache as rebuilt by the previous update, so a water use then
    a spring use each resolve to their own faller."""
    a = _shared()
    a.set_time(1000); a.use_item(SHARED)
    a.consume(WATER)
    a.set_time(1001); a.bag_update()
    a.set_time(1010); a.use_item(SHARED)
    a.consume(SPRING)
    a.set_time(1011); a.bag_update()
    assert [(r["ts"], r["itemId"]) for r in _rows(a)] == [(1000, WATER), (1010, SPRING)]


def test_c_two_shared_spells_pending_together_resolve_independently():
    """[RED] 430 (water/spring) and 433 (muffin/mushroom cap) pending at once, each resolved
    against its own candidates."""
    a = _shared()
    a.stock_consumable(MUFFIN, SHARED2, item_name="Conjured Muffin", bag=0, slot=3, stack=4)
    a.stock_consumable(MUSHROOM, SHARED2, item_name="Forest Mushroom Cap", bag=0, slot=4, stack=2)
    a.bag_update()
    a.set_time(1000); a.use_item(SHARED)
    a.set_time(1001); a.use_item(SHARED2)
    a.consume(WATER)
    a.consume(MUSHROOM)
    a.set_time(1002)
    a.bag_update()
    assert {(r["ts"], r["itemId"], r["spellId"]) for r in _rows(a)} == {
        (1000, WATER, SHARED), (1001, MUSHROOM, SHARED2)}
    assert len(_rows(a)) == 2


def test_c_interleaved_single_and_shared_uses_all_land_with_their_own_ts():
    """[RED] R7: the order of the settled shared row is not pinned; the SET of rows is."""
    a = _shared()
    _stock(a, POTION, bag=1, slot=1, stack=3)
    a.bag_update()
    a.set_time(1000); a.use_item(SHARED)
    a.set_time(1001); a.use_item(POTION[1])
    a.consume(WATER)
    a.set_time(1002)
    a.bag_update()
    assert {(r["ts"], r["itemId"], r["spellId"]) for r in _rows(a)} == {
        (1000, WATER, SHARED), (1001, 118, 439)}
    assert len(_rows(a)) == 2


def test_c_an_unrelated_item_falling_does_not_attribute_a_use():
    """[RED] R2: only the candidates' counts are compared; the potion falling is irrelevant."""
    a = _shared()
    _stock(a, POTION, bag=1, slot=1, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(SHARED)
    a.consume(118)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_c_an_unrelated_fall_alongside_the_candidate_fall_still_attributes():
    """[RED] R2: the candidate's fall settles it whatever else changed."""
    a = _shared()
    _stock(a, POTION, bag=1, slot=1, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(SHARED)
    a.consume(118)
    a.consume(SPRING)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == [_row(1000, SPRING, SPRING_NAME, SHARED)]


def test_c_a_cast_after_its_own_drop_was_already_rebuilt_writes_nothing():
    """[RED] R1/R2: the unit left the bags and the cache was rebuilt BEFORE the cast arrived, so
    the next update sees no fall."""
    a = _shared()
    a.consume(WATER)
    a.set_time(999)
    a.bag_update()                       # rebuild already reflects the drop
    a.set_time(1000)
    a.use_item(SHARED)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_c_a_settled_shared_use_respects_the_ring_cap():
    """[RED] 2000 single-candidate rows, then one shared use that settles: the ring stays at
    2000, the oldest row is evicted and the settled row (own cast ts) is the newest."""
    a = _shared()
    _stock(a, POTION, bag=1, slot=1, stack=5)
    a.bag_update()
    for i in range(2000):
        a.set_time(10000 + i)
        a.use_item(POTION[1])
    a.set_time(20000)
    a.use_item(SHARED)
    a.consume(WATER)
    a.set_time(20001)
    a.bag_update()
    rows = _rows(a)
    assert len(rows) == 2000
    assert rows[0]["ts"] == 10001
    assert rows[-1] == _row(20000, WATER, WATER_NAME, SHARED)


# ═══ D. Cache lifecycle ══════════════════════════════════════════════════════
def test_d_the_candidate_set_follows_bag_changes_one_two_one():
    """[RED] One candidate writes at the cast; once a second is carried the use waits for the
    update; once the first is gone the survivor writes at the cast again."""
    a = load_addon(client="forever")
    a.stock_consumable(WATER, SHARED, item_name=WATER_NAME, bag=0, slot=1, stack=4)
    a.bag_update()
    a.set_time(1000); a.use_item(SHARED)
    assert [r["itemId"] for r in _rows(a)] == [WATER]
    a.stock_consumable(SPRING, SHARED, item_name=SPRING_NAME, bag=0, slot=2, stack=5)
    a.bag_update()
    a.set_time(1010); a.use_item(SHARED)
    assert len(_rows(a)) == 1            # pending now
    a.consume(SPRING)
    a.set_time(1011); a.bag_update()
    a.clear_bag_slot(0, 1)               # water gone
    a.set_time(1012); a.bag_update()
    a.set_time(1020); a.use_item(SHARED)
    assert [(r["ts"], r["itemId"]) for r in _rows(a)] == [
        (1000, WATER), (1010, SPRING), (1020, SPRING)]


def test_d_an_item_stocked_without_a_rebuild_is_not_a_candidate():
    """[RED] The cache is the filter: stocked but not rebuilt means no candidate."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.set_time(1000)
    a.use_item(POTION[1])
    assert _rows(a) == []
    a.bag_update()
    a.set_time(1001)
    a.use_item(POTION[1])
    assert _rows(a) == [_row(1001, 118, "Minor Healing Potion", 439)]


def test_d_a_spell_that_is_no_carried_items_use_writes_nothing():
    """[RED] A regular spell (133) has no candidate."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(FIREBALL_SPELL)
    assert _rows(a) == []
    a.set_time(1001)
    a.use_item(POTION[1])
    assert [r["itemId"] for r in _rows(a)] == [118]


def test_d_a_use_before_any_cache_exists_writes_nothing_and_reports_no_error():
    """[RED] Freshly booted, no rebuild yet: nothing, no error; the control then writes."""
    a = load_addon(client="forever")
    a.set_time(1000)
    a.use_item(POTION[1])
    assert _rows(a) == []
    assert a.error_handler_calls() == []
    _assert_only_control(a)


def test_d_building_the_cache_alone_writes_no_section():
    """[GUARD] Stock + login + bag updates with no cast: the section is outflow-only."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.login()
    a.bag_update()
    assert _rows(a) == []
    assert "consumables" not in a.char()


def test_d_login_builds_the_cache():
    """[RED] PLAYER_LOGIN alone (no bag update) leaves a usable cache."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.login()
    a.set_time(1000)
    a.use_item(POTION[1])
    assert [r["itemId"] for r in _rows(a)] == [118]


def test_d_an_item_whose_lookup_answers_nothing_is_absent_until_the_next_rebuild():
    """[RED] D2: the lookup answered nothing at the rebuild; once it answers, the item is still
    no candidate until the NEXT rebuild."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.set_item_spell_nothing(118)
    a.bag_update()
    a.set_time(1000)
    a.use_item(POTION[1])
    assert _rows(a) == []
    _stock(a, POTION, stack=3)           # the lookup answers again
    a.set_time(1001)
    a.use_item(POTION[1])
    assert _rows(a) == []                # cache not rebuilt yet
    a.bag_update()
    a.set_time(1002)
    a.use_item(POTION[1])
    assert [r["ts"] for r in _rows(a)] == [1002]


def test_d_a_used_up_item_is_not_a_candidate_after_the_rebuild():
    """[RED] The last potion is gone from the bags; after the rebuild a cast of its spell
    writes nothing more."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=1)
    a.bag_update()
    a.set_time(1000)
    a.use_item(POTION[1])
    a.clear_bag_slot(0, 1)
    a.set_time(1001)
    a.bag_update()
    a.set_time(1002)
    a.use_item(POTION[1])
    assert [r["ts"] for r in _rows(a)] == [1000]


# ═══ E. Logout and reload ════════════════════════════════════════════════════
def test_e_a_pending_use_at_logout_is_never_written():
    """[RED] D4: pending state dies at PLAYER_LOGOUT; a later update writes nothing for it."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.logout()
    a.consume(WATER)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_e_a_pending_use_dies_with_a_reload():
    """[RED] The pending use is in memory only: a reload loses it, and the next update does
    not resurrect it."""
    a = _shared()
    a.set_time(1000)
    a.use_item(SHARED)
    a.reload()
    a.login()
    a.consume(WATER)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    _assert_only_control(a)


def test_e_a_single_candidate_row_survives_logout_in_saved_variables():
    """[RED] A row written at the cast is already in SavedVariables; logout does not drop it."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(POTION[1])
    a.logout()
    assert _rows(a) == [_row(1000, 118, "Minor Healing Potion", 439)]
    assert '["consumables"]' in a.saved_variables_text()


# ═══ F. The shared event, with crafts and other units ════════════════════════
def test_f_crafts_and_a_potion_share_the_event_without_crossover_on_forever():
    """[RED] craft 3275 + potion + craft 3275: two crafts, one consumable, no crossover."""
    a = load_addon(client="forever")
    a.stage_recipe_profession(3275, "First Aid")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000); a.craft(spell_id=3275)
    a.set_time(1001); a.use_item(POTION[1])
    a.set_time(1002); a.craft(spell_id=3275)
    assert [c["spellId"] for c in a.crafts()] == [3275, 3275]
    assert _rows(a) == [_row(1001, 118, "Minor Healing Potion", 439)]


def test_f_a_spell_that_is_both_a_recipe_and_a_carried_items_use_lands_in_both_ledgers():
    """[RED] Light Armor Kit: item 2304 casts 2831, which is also a recipe."""
    a = load_addon(client="forever")
    a.stage_recipe_profession(2831, "Leatherworking")
    a.stock_consumable(2304, 2831, item_name="Light Armor Kit", bag=0, slot=1, stack=2)
    a.bag_update()
    a.set_time(1000)
    a.use_item(2831)
    assert [c["spellId"] for c in a.crafts()] == [2831]
    assert _rows(a) == [_row(1000, 2304, "Light Armor Kit", 2831)]


def test_f_a_non_item_craft_writes_no_consumable():
    """[RED] A craft whose spell no carried item casts (2657) is a craft only."""
    a = load_addon(client="forever")
    a.stage_recipe_profession(2657, "Mining")
    a.set_time(1000)
    a.craft(spell_id=2657)
    assert [c["spellId"] for c in a.crafts()] == [2657]
    assert _rows(a) == []
    _assert_only_control(a)


def test_f_a_consumable_step_failure_does_not_cost_the_craft():
    """[RED] The consumable step raises (its ring will not take an append); the craft step
    still runs and writes."""
    a = load_addon(client="forever")
    a.stage_recipe_profession(3275, "First Aid")
    _stock(a, POTION, stack=5)
    a.bag_update()
    a.set_time(1000)
    a.use_item(POTION[1])                          # creates the section
    assert len(_rows(a)) == 1
    a.lua.execute(
        'for _, r in pairs(Ironledger_CaptureDB) do if type(r) == "table" then '
        'for _, c in pairs(r) do if type(c) == "table" and type(c.consumables) == "table" then '
        'setmetatable(c.consumables, {__newindex = function() error("boom") end}) end end end end')
    a.set_time(1001)
    a.use_item(POTION[1])
    a.set_time(1002)
    a.craft(spell_id=3275)
    assert [c["spellId"] for c in a.crafts()] == [3275]
    assert len(_rows(a)) == 1                      # the failing append wrote nothing


@pytest.mark.parametrize("unit", ["party1", "pet", "target", "focus", "raid3", "nameplate1"])
def test_f_casts_by_other_units_are_ignored(unit):
    """[RED] Only unit "player" is the player's own use; the control proves capture works."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(POTION[1], unit=unit)
    assert _rows(a) == []
    a.set_time(1001)
    a.use_item(POTION[1])
    assert [r["ts"] for r in _rows(a)] == [1001]


@pytest.mark.parametrize("client", ["forever"])
def test_f_unit_spellcast_succeeded_is_registered_on_every_client(client):
    """[GUARD] The craft ledger already registers it on every client (0268 D1)."""
    assert load_addon(client=client).is_registered("UNIT_SPELLCAST_SUCCEEDED")


def test_f_the_combat_log_is_not_registered_on_forever():
    """[GUARD] 0331 D4 is unchanged: no combat log where it is restricted."""
    assert not load_addon(client="forever").is_registered("COMBAT_LOG_EVENT_UNFILTERED")


def test_f_the_cast_guid_flavour_and_cast_bar_id_are_ignored():
    """[RED] A `Cast-4-` GUID and a non-nil castBarID write the row like any other (D10)."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(POTION[1], cast_guid="Cast-4-0-0-0-0-0000000001", cast_bar_id=77)
    assert [r["ts"] for r in _rows(a)] == [1000]


# ═══ G. Secrets, the resolver, requirements ══════════════════════════════════
def test_g_a_secret_spell_id_identifies_nothing_and_raises_nothing():
    """[RED] D5: a secret id writes nothing, reports no error, and leaves the next normal use
    working."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(a.g.MOCK.SECRET_VALUE)
    assert _rows(a) == []
    assert a.error_handler_calls() == []
    a.set_time(1001)
    a.use_item(POTION[1])
    assert [r["ts"] for r in _rows(a)] == [1001]


def test_g_a_secret_cast_leaves_no_pending_use():
    """[RED] D5: with a shared spell carried, a secret cast followed by a fall writes nothing."""
    a = _shared()
    a.set_time(1000)
    a.use_item(a.g.MOCK.SECRET_VALUE)
    a.consume(WATER)
    a.set_time(1001)
    a.bag_update()
    assert _rows(a) == []
    assert a.error_handler_calls() == []
    _assert_only_control(a)


def test_g_a_raising_arm_with_no_other_answer_makes_the_item_no_candidate():
    """[RED] R5: with the only arm raising, the item is not a candidate and nothing is reported;
    the control still writes."""
    a = load_addon(client="forever")
    _stock(a, BANDAGE, stack=3)                    # not the control item, so the control can run
    a.set_item_spell_error(BANDAGE[0])
    a.bag_update()
    a.set_time(1000)
    a.use_item(BANDAGE[1])
    assert _rows(a) == []
    assert a.error_handler_calls() == []
    _assert_only_control(a)


def test_g_forever_resolves_only_through_c_item():
    """[RED] Forever has no global `GetItemSpell`; `C_Item.GetItemSpell` resolves."""
    a = load_addon(client="forever")
    assert a.g.GetItemSpell is None
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(439)
    assert _rows(a) == [_row(1000, 118, "Minor Healing Potion", 439)]


def test_g_with_neither_spell_arm_the_cache_is_empty_and_no_error_is_reported():
    """[GUARD] No `GetItemSpell` arm at all: nothing is captured, nothing is reported."""
    a = load_addon(client="forever", absent_api=("C_Item.GetItemSpell",))
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(439)
    assert _rows(a) == []
    assert a.error_handler_calls() == []


def test_g_with_no_container_api_there_is_no_error_and_no_entry():
    """[GUARD] D2: no `C_Container`: an empty cache, no error."""
    a = load_addon(client="forever", absent_api=("C_Container",))
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(439)
    assert _rows(a) == []
    # The bags facet (outside this ADR) still indexes C_Container on BAG_UPDATE_DELAYED; the
    # consumable step itself must add no error of its own.
    assert all("C_Container" in m for m in a.error_handler_calls())


def _refresh(a):
    a.set_time(1000)
    a.set_money(5000)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def test_g_no_spell_arm_reports_consumables_naming_the_spell_reader():
    """[RED] R6: without C_Item.GetItemSpell the report names it, and no item-info or
    combat-log accessor."""
    a = load_addon(client="forever", absent_api=("C_Item.GetItemSpell",))
    _refresh(a)
    names = set((a.unavailable() or {}).get("consumables", []))
    assert "C_Item.GetItemSpell" in names
    assert "CombatLogGetCurrentEventInfo" not in names
    assert "GetItemInfo" not in names


def test_g_no_container_api_reports_consumables_without_the_combat_log():
    """[RED] R6: without C_Container the facet is reported, on the container accessors alone."""
    a = load_addon(client="forever", absent_api=("C_Container",))
    _refresh(a)
    names = set((a.unavailable() or {}).get("consumables", []))
    assert {"C_Container.GetContainerNumSlots", "C_Container.GetContainerItemInfo"} <= names
    assert "CombatLogGetCurrentEventInfo" not in names
    assert "GetItemInfo" not in names


def test_g_the_name_comes_from_the_modern_item_info_on_forever():
    """[RED] D2: the name is read through the shared itemInfoByID helper (modern arm)."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.bag_update()
    a.set_time(1000)
    a.use_item(439)
    assert _rows(a)[0]["itemName"] == "Minor Healing Potion"


def test_g_a_nil_name_writes_a_row_without_item_name():
    """[RED] R4: a row needs an item id and a spell id, not a name."""
    a = load_addon(client="forever")
    _stock(a, POTION, stack=3)
    a.g.MOCK_SET_ITEM_INFO_MODERN(118, None, None)
    a.bag_update()
    a.set_time(1000)
    a.use_item(439)
    rows = _rows(a)
    assert rows == [{"ts": 1000, "itemId": 118, "spellId": 439}]


def test_g_schema_version_is_bumped_past_0351_and_stamped():
    """[RED] R8: SCHEMA_VERSION is one above the value current when this lands (67 after 0351)."""
    assert SCHEMA_VERSION >= 68
    a = load_addon(client="forever")
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
