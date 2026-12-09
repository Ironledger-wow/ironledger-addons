"""ADR 0430 -- a rolled loot slot is booked to the roll's winner (red phase, ADR 0139).

`addons/Ironledger_Capture/LootLedger.lua` (ADR 0336) booked every slot the character's own
`LOOT_SLOT_CLEARED` named. For a slot the group rolls on that is the wrong person: the measured
Malachite roll (partner won) was booked to the looter, and the measured Tigerseye roll (the
looter won) was lost. The fix (Option A): a slot under a running roll waits for the roll's
outcome (`LOOT_ITEM_ROLL_WON` then `LOOT_ROLLS_COMPLETE`) and is booked only when this client won.

Specs drive the REAL addon through `tests/wow_addon_harness.py` and assert on the emitted
`lootLedger` ring. Harness additions (ADR 0430): `GetLootRollItemLink` mock (togglable, listed on
the Forever profile), `Addon.start_loot_roll` / `loot_roll_won` / `loot_rolls_complete` /
`finish_loot_roll`. Rulings under test: D1-D7 and D10 (D8, the one-off repair script, is out of
scope here).

Tags: `[RED]` fails today because the roll leg does not exist; `[GUARD]` passes today and must
stay green once it lands.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

MOB_A = "Creature-0-4621-2991-81990-251707-000030B2CF"      # npc 251707
MOB_B = "Creature-0-4621-2991-81990-252802-000030B1E6"      # npc 252802
NODE = "GameObject-0-4621-2991-81990-1618-000030B545"       # object 1618

MALA, TIGER = 774, 818                                      # the two measured items
H_MALA, H_TIGER = 160231937, 428646915                      # the measured loot handles
ORDERS = ("roll_first", "window_first")


# -- helpers -------------------------------------------------------------------------------

def _boot(**kw):
    """A booted addon on the Forever client, no map."""
    a = load_addon(client="forever", **kw)
    a.set_map_id(None)
    return a


def _item(item_id, source=MOB_A, qty=1, pair_qty=None, **kw):
    return {"item_id": item_id, "qty": qty,
            "sources": [(source, qty if pair_qty is None else pair_qty)], **kw}


def _coin(copper, source=MOB_A):
    return {"coin": copper, "sources": [(source, copper)]}


def _open(a, slots, handle=None, item_id=None, order="window_first", roll_id=1):
    """Open a window and start one roll, in the named order (the order is unmeasured)."""
    if order == "roll_first":
        a.start_loot_roll(roll_id, item_id, loot_handle=handle)
        a.open_loot(slots, auto=False)
    else:
        a.open_loot(slots, auto=False)
        a.start_loot_roll(roll_id, item_id, loot_handle=handle)


def _row(ts, item_id, qty=1, source="npc", ids=None, **extra):
    """An expected sourced item-only row (`ids` defaults to npc 251707)."""
    row = {"ts": ts, "items": [{"itemId": item_id, "qty": qty}]}
    if source:
        row["sourceType"] = source
        row.update(ids or {"npcId": 251707})
    row.update(extra)
    return row


# -- 1: the two measured rolls, in both unmeasured orders --------------------------------------

@pytest.mark.parametrize("order", ORDERS)
def test_partner_wins_the_rolled_slot_nothing_is_booked_to_the_looter(order):
    """[RED] Malachite: the roll is started, the slot clears at completion, the looter's client
    never sees a win. The window's commit leaves the rolled slot out and nothing is booked."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    _open(a, [_item(MALA)], H_MALA, MALA, order)
    a.set_time(1005)
    a.clear_loot_slot(1)
    a.finish_loot_roll(H_MALA)
    a.close_loot(1)
    a.flush_timers()
    assert a.loot_ledger() == []


@pytest.mark.parametrize("order", ORDERS)
def test_own_win_books_one_row_at_completion_with_the_windows_source_and_map(order):
    """[RED] Tigerseye: this client won. One row of its own, `ts` the completion, `mapId` the
    window's (not the later one), the source from the slot snapshot, no `money` key."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    _open(a, [_item(TIGER)], H_TIGER, TIGER, order)
    a.set_time(1060)
    a.set_map_id(9999)
    a.clear_loot_slot(1)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER, qty=1)
    a.close_loot(1)
    a.flush_timers()
    assert a.loot_ledger() == [_row(1060, TIGER, mapId=1411)]


@pytest.mark.parametrize("won", (True, False))
def test_a_roll_completing_after_the_window_closed_still_decides_the_held_slot(won):
    """[RED] The slot is held past LOOT_CLOSED: booked at the completion (ts of the completion,
    mapId of the window) when won, dropped when not."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.close_loot(2)
    a.flush_timers()
    assert a.loot_ledger() == []
    a.set_time(1040)
    a.set_map_id(9999)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER if won else None)
    assert a.loot_ledger() == ([_row(1040, TIGER, mapId=1411)] if won else [])


@pytest.mark.parametrize("clear_first", (True, False))
def test_the_slots_clear_before_or_after_the_completion_books_a_won_slot_once(clear_first):
    """[RED] The client clears the slot at the instant the roll completes; the order against the
    completion is not pinned. The clear is ignored either way, so the win books once."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.set_time(1060)
    if clear_first:
        a.clear_loot_slot(1)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    if not clear_first:
        a.clear_loot_slot(1)
        a.clear_loot_slot(1)
    a.close_loot(2)
    a.flush_timers()
    assert a.loot_ledger() == [_row(1060, TIGER)]


def test_a_rolled_slot_is_held_past_a_later_window_and_rows_follow_booking_order():
    """[RED] A later window commits its own row meanwhile; the held slot books after it."""
    a = _boot()
    a.set_time(100)
    a.set_map_id(1411)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.close_loot(2)
    a.set_time(200)
    a.loot_window([_item(2447, NODE)])
    assert a.loot_ledger() == [
        {"ts": 200, "sourceType": "world", "objectId": 1618, "mapId": 1411,
         "items": [{"itemId": 2447, "qty": 1}]}]
    a.set_time(300)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    assert a.loot_ledger() == [
        {"ts": 200, "sourceType": "world", "objectId": 1618, "mapId": 1411,
         "items": [{"itemId": 2447, "qty": 1}]},
        _row(300, TIGER, mapId=1411)]


# -- 2: quantity -----------------------------------------------------------------------------

def test_the_booked_quantity_is_the_win_events_roll_quantity():
    """[RED] The win's `rollQuantity`, the client's statement of what was received, not the
    slot snapshot's."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER, qty=1)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER, qty=3)
    a.close_loot(2)
    assert a.loot_ledger() == [_row(1000, TIGER, qty=3)]


@pytest.mark.parametrize("bad", (None, 0, -1, 1.5, "x", "SECRET"))
def test_an_unreadable_roll_quantity_falls_back_to_the_slot_snapshot_quantity(bad):
    """[RED] nil, zero, negative, fractional, a string, a secret: not a positive whole number,
    so the claimed slot books its snapshot quantity (2), never an invented one."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER, qty=2)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.set_time(1060)
    a.loot_roll_won(TIGER, a.g.MOCK.SECRET_VALUE if bad == "SECRET" else bad)
    a.loot_rolls_complete(H_TIGER)
    a.close_loot(2)
    assert a.loot_ledger() == [_row(1060, TIGER, qty=2)]


@pytest.mark.parametrize("bad", (None, 0, -1, 1.5, "SECRET"))
def test_a_slotless_win_with_an_unreadable_quantity_books_nothing(bad):
    """[GUARD] D6 has no snapshot to fall back on: a quantity is never invented."""
    a = _boot()
    a.set_time(2000)
    a.set_map_id(1411)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.loot_roll_won(TIGER, a.g.MOCK.SECRET_VALUE if bad == "SECRET" else bad)
    a.loot_rolls_complete(H_TIGER)
    assert a.loot_ledger() == []


def test_a_multi_source_rolled_slot_books_each_sources_snapshot_quantity():
    """[RED] Area loot: several source pairs split exactly as 0336 splits an ordinary slot, so
    `rollQuantity` does not override the per-source quantities. Two rows, first-appearance order."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([{"item_id": TIGER, "qty": 2, "sources": [(MOB_A, 1), (MOB_B, 1)]}], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.set_time(1005)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER, qty=2)
    a.close_loot(1)
    assert a.loot_ledger() == [
        _row(1005, TIGER),
        _row(1005, TIGER, ids={"npcId": 252802})]


# -- 3: which slots a roll claims -----------------------------------------------------------

def test_ordinary_slots_beside_a_lost_rolled_slot_commit_without_it():
    """[RED] Coin and an unrolled item commit as the window row; the lost rolled slot is out."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    _open(a, [_coin(29), _item(4306), _item(TIGER)], H_TIGER, TIGER, "roll_first")
    for i in (1, 2, 3):
        a.clear_loot_slot(i)
    a.close_loot(1)
    a.set_time(1040)
    a.finish_loot_roll(H_TIGER)
    assert a.loot_ledger() == [
        {"ts": 1000, "sourceType": "npc", "npcId": 251707, "mapId": 1411, "money": 29,
         "items": [{"itemId": 4306, "qty": 1}]}]


def test_an_own_win_in_a_mixed_window_is_a_second_row_after_the_window_row():
    """[RED] The window row first (stamped at its open, written at the close), the rolled row at the completion."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    _open(a, [_coin(29), _item(4306), _item(TIGER)], H_TIGER, TIGER, "roll_first")
    for i in (1, 2, 3):
        a.clear_loot_slot(i)
    a.close_loot(1)
    a.set_time(1040)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    assert a.loot_ledger() == [
        {"ts": 1000, "sourceType": "npc", "npcId": 251707, "mapId": 1411, "money": 29,
         "items": [{"itemId": 4306, "qty": 1}]},
        _row(1040, TIGER, mapId=1411)]


@pytest.mark.parametrize("completes_first", (True, False))
def test_a_rolled_row_is_written_when_its_roll_completes_in_ring_order(completes_first):
    """[RED] Completion while the window is still open puts the rolled row BEFORE the window's
    row; completion after the close puts it after. The rolled item is in exactly one row."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    a.open_loot([_item(2447), _item(TIGER)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.set_time(1005)
    a.clear_loot_slot(2)
    a.loot_roll_won(TIGER)
    window = {"ts": 1000, "sourceType": "npc", "npcId": 251707, "mapId": 1411,
              "items": [{"itemId": 2447, "qty": 1}]}
    rolled = _row(1005, TIGER, mapId=1411)
    if completes_first:
        a.loot_rolls_complete(H_TIGER)
        a.close_loot(2)
        assert a.loot_ledger() == [rolled, window]
    else:
        a.close_loot(2)
        a.loot_rolls_complete(H_TIGER)
        assert a.loot_ledger() == [window, rolled]


def test_a_roll_claims_the_lowest_indexed_matching_slot():
    """[RED] Two TIGER slots, one roll: slot 1 (npc 251707) is the rolled one, slot 2 books as an
    ordinary slot of the window."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(TIGER, MOB_A), _item(TIGER, MOB_B)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.set_time(1040)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    a.close_loot(1)
    assert a.loot_ledger() == [
        _row(1040, TIGER),
        _row(1000, TIGER, ids={"npcId": 252802})]


def test_a_slot_already_taken_is_not_claimable():
    """[RED] Slot 2 was taken before the roll started, so the roll claims slot 3 (npc 252802);
    slot 2 books ordinarily with the rest of the window."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(2447, MOB_A), _item(TIGER, MOB_A), _item(TIGER, MOB_B)], auto=False)
    a.clear_loot_slot(2)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.set_time(1005)
    a.clear_loot_slot(3)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    a.clear_loot_slot(1)
    a.close_loot(1)
    assert a.loot_ledger() == [
        _row(1005, TIGER, ids={"npcId": 252802}),
        {"ts": 1000, "sourceType": "npc", "npcId": 251707,
         "items": [{"itemId": 2447, "qty": 1}, {"itemId": TIGER, "qty": 1}]}]


def test_a_roll_started_after_its_slot_was_taken_claims_nothing_and_the_slot_books_ordinarily():
    """[GUARD] The slot cleared before the roll began is not 'not yet taken': it books as 0336
    decided, and the lost roll books nothing more."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(MALA)], auto=False)
    a.clear_loot_slot(1)
    a.start_loot_roll(1, MALA, loot_handle=H_MALA)
    a.close_loot(1)
    a.finish_loot_roll(H_MALA)
    assert a.loot_ledger() == [_row(1000, MALA)]


def test_two_concurrent_same_item_rolls_claim_distinct_slots_and_each_pairs_with_its_own_win():
    """[RED] Each roll pairs with the win fired immediately before its own completion; each claims
    its own slot in index order, so each row carries its own source."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(TIGER, MOB_A), _item(TIGER, MOB_B)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=111)
    a.start_loot_roll(2, TIGER, loot_handle=222)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.set_time(1040)
    a.finish_loot_roll(111, won_item_id=TIGER)
    a.set_time(1041)
    a.finish_loot_roll(222, won_item_id=TIGER)
    a.close_loot(1)
    assert a.loot_ledger() == [
        _row(1040, TIGER),
        _row(1041, TIGER, ids={"npcId": 252802})]


@pytest.mark.parametrize("first_wins, npc", ((True, 251707), (False, 252802)))
def test_two_same_item_rolls_one_won_one_lost_book_exactly_one_row(first_wins, npc):
    """[RED] Which roll won decides which slot's source is booked; the total is one item."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(TIGER, MOB_A), _item(TIGER, MOB_B)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=111)
    a.start_loot_roll(2, TIGER, loot_handle=222)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.set_time(1005)
    a.finish_loot_roll(111, won_item_id=TIGER if first_wins else None)
    a.finish_loot_roll(222, won_item_id=None if first_wins else TIGER)
    a.close_loot(1)
    assert a.loot_ledger() == [_row(1005, TIGER, ids={"npcId": npc})]


def test_a_second_start_for_a_running_handle_is_ignored_and_keeps_the_first_claim():
    """[RED] One roll per handle: the duplicate claims no second slot, so slot 2 books as an
    ordinary slot of the window."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(TIGER, MOB_A), _item(TIGER, MOB_B)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.set_time(1040)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    a.close_loot(1)
    assert a.loot_ledger() == [
        _row(1040, TIGER),
        _row(1000, TIGER, ids={"npcId": 252802})]


def test_a_coin_slot_is_never_claimed_by_a_roll():
    """[RED] The roll claims the item slot only; the coin books with the window's row."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_coin(29), _item(MALA)], auto=False)
    a.start_loot_roll(7, MALA, loot_handle=H_MALA)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.close_loot(1)
    a.finish_loot_roll(H_MALA)
    assert a.loot_ledger() == [
        {"ts": 1000, "sourceType": "npc", "npcId": 251707, "money": 29, "items": []}]


def test_a_slot_with_an_unreadable_link_is_never_claimed():
    """[GUARD] A slot whose link cannot be read has no item id to match: it books exactly as it
    does with no roll running at all."""
    def run(with_roll):
        a = _boot()
        a.set_time(1000)
        a.open_loot([_item(MALA, link=None)], auto=False)
        if with_roll:
            a.start_loot_roll(7, MALA, loot_handle=H_MALA)
        a.clear_loot_slot(1)
        a.close_loot(1)
        if with_roll:
            a.finish_loot_roll(H_MALA)
        return a.loot_ledger()
    assert run(True) == run(False)


def test_a_roll_for_an_item_not_in_the_window_claims_nothing_and_the_win_books_a_sourceless_row():
    """[RED] The window's own slot books as before; the won roll (D6) books a row with no
    source and no money, `mapId` read at the completion."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    a.start_loot_roll(9, TIGER, loot_handle=H_TIGER)
    a.loot_window([_item(3820)], closes=1, auto=False)
    a.set_time(1040)
    a.set_map_id(1412)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    rows = a.loot_ledger()
    assert rows == [
        {"ts": 1000, "sourceType": "npc", "npcId": 251707, "mapId": 1411,
         "items": [{"itemId": 3820, "qty": 1}]},
        {"ts": 1040, "mapId": 1412, "items": [{"itemId": TIGER, "qty": 1}]}]
    assert not {"sourceType", "npcId", "objectId", "money"} & set(rows[1])


# -- 4: the win with no slot (D6) ---------------------------------------------------------------

def test_a_win_with_no_slot_books_the_sourceless_row():
    """[RED] D6 exact shape: ts and mapId at the completion; sourceType, npcId, objectId and
    money keys ABSENT (not nil, not empty)."""
    a = _boot()
    a.set_time(3000)
    a.set_map_id(1411)
    a.start_loot_roll(7, TIGER, loot_handle=H_TIGER)
    a.set_time(3030)
    a.set_map_id(1412)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER, qty=2)
    rows = a.loot_ledger()
    assert rows == [{"ts": 3030, "mapId": 1412, "items": [{"itemId": TIGER, "qty": 2}]}]
    assert set(rows[0]) == {"ts", "mapId", "items"}


def test_a_sourceless_row_omits_the_map_when_no_map_is_readable():
    """[RED] No map at the completion: the `mapId` key is absent, as in an ordinary window row."""
    a = _boot()
    a.set_time(500)
    a.start_loot_roll(7, TIGER, loot_handle=H_TIGER)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER, qty=1)
    assert a.loot_ledger() == [{"ts": 500, "items": [{"itemId": TIGER, "qty": 1}]}]


def test_a_win_whose_roll_start_was_never_seen_pairs_with_the_next_completion_as_is():
    """[RED] No start this session: D3 has nothing to compare against, so the kept win books a
    sourceless row at the next completion, whatever handle it carries."""
    a = _boot()
    a.set_time(4000)
    a.set_map_id(1411)
    a.loot_roll_won(TIGER, 2)
    a.loot_rolls_complete(555)
    assert a.loot_ledger() == [{"ts": 4000, "mapId": 1411, "items": [{"itemId": TIGER, "qty": 2}]}]


def test_a_win_alone_books_nothing_until_a_completion_arrives():
    """[GUARD] The row is written at the completion, not at the win."""
    a = _boot()
    a.set_time(4000)
    a.loot_roll_won(TIGER, 1)
    a.flush_timers()
    assert a.loot_ledger() == []


def test_a_completion_with_no_win_books_nothing():
    """[GUARD] Unknown handles, a missing handle, a garbage handle: nothing, and no Lua error."""
    a = _boot()
    a.loot_rolls_complete(999999)
    a.loot_rolls_complete(None)
    a.loot_rolls_complete("x")
    assert a.loot_ledger() == []


@pytest.mark.parametrize("repeat", ("completion", "win"))
def test_a_repeated_completion_or_win_never_double_books(repeat):
    """[RED] The kept win is cleared at a completion, and a second win replaces the first."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.set_time(1040)
    a.loot_roll_won(TIGER, 1)
    if repeat == "win":
        a.loot_roll_won(TIGER, 1)
    a.loot_rolls_complete(H_TIGER)
    if repeat == "completion":
        a.loot_rolls_complete(H_TIGER)
    a.close_loot(2)
    assert a.loot_ledger() == [_row(1040, TIGER)]


# -- 5: a win for another item (D10) --------------------------------------------------------------

def test_a_win_for_a_different_item_is_not_this_rolls_and_books_nothing_not_even_a_sourceless_row():
    """[RED] The slot's roll is for MALA; the kept win is TIGER. Not won, the win is cleared,
    and no D6 row is written for it either."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(MALA)], H_MALA, MALA, roll_id=2)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.loot_roll_won(TIGER, 1)
    a.loot_rolls_complete(H_MALA)
    a.loot_rolls_complete(H_TIGER)
    a.close_loot(2)
    assert a.loot_ledger() == []


def test_the_last_win_is_the_one_kept():
    """[RED] A win for TIGER then a win for MALA before the TIGER roll completes: the kept win is
    MALA, so the TIGER roll is not won."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.loot_roll_won(TIGER, 1)
    a.loot_roll_won(MALA, 1)
    a.loot_rolls_complete(H_TIGER)
    a.close_loot(2)
    assert a.loot_ledger() == []


def test_a_completion_clears_the_kept_win_so_it_cannot_leak_to_the_next_roll():
    """[RED] Two same-item rolls, one win, two completions: only the first pairs."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(MALA, MOB_A), _item(MALA, MOB_B)], auto=False)
    a.start_loot_roll(1, MALA, loot_handle=111)
    a.start_loot_roll(2, MALA, loot_handle=222)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.loot_roll_won(MALA, 1)
    a.loot_rolls_complete(111)
    a.loot_rolls_complete(222)
    a.close_loot(1)
    assert a.loot_ledger() == [_row(1000, MALA)]


def test_everyone_passing_drops_the_slot_and_a_later_take_books_as_an_ordinary_slot():
    """[GUARD] Nobody won: the held slot is dropped; the item left on the corpse is taken in a
    new window where no roll claims it, and books as 0336 decided."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER)], H_TIGER, TIGER, "roll_first")
    a.close_loot(1)
    a.set_time(1030)
    a.finish_loot_roll(H_TIGER)
    assert a.loot_ledger() == []
    a.set_time(2000)
    a.loot_window([_item(TIGER)], closes=1, auto=False)
    assert a.loot_ledger() == [_row(2000, TIGER)]


# -- 6: rolls that cannot be kept (D1, D10) ---------------------------------------------------------

@pytest.mark.parametrize("case", ("nil", "secret", "error", "no_item_id"))
@pytest.mark.parametrize("won", (False, True))
def test_a_roll_whose_item_cannot_be_read_claims_nothing_and_its_slot_books_once(case, won):
    """[GUARD] The slot books ordinarily at its clear. The handle is remembered as seen, so the
    completion clears the kept win WITHOUT a sourceless row: the item is booked once, not twice."""
    a = _boot()
    a.set_time(1000)
    link = {"nil": None, "secret": a.g.MOCK.SECRET_VALUE, "error": "__error__",
            "no_item_id": "|cnIQ2:|Hnot-an-item|h[Thing]|h|r"}[case]
    a.open_loot([_item(MALA)], auto=False)
    a.start_loot_roll(7, None, loot_handle=H_MALA, link=link)
    a.clear_loot_slot(1)
    a.close_loot(1)
    a.finish_loot_roll(H_MALA, won_item_id=MALA if won else None)
    assert a.loot_ledger() == [_row(1000, MALA)]
    assert "__secret__" not in a.saved_variables_text()


def test_a_start_with_no_handle_is_not_kept_and_its_slot_books_ordinarily():
    """[GUARD] A roll that can never be completed can never release its claim, so it is not kept."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(MALA)], auto=False)
    a.start_loot_roll(7, MALA, loot_handle=None)
    a.clear_loot_slot(1)
    a.close_loot(1)
    assert a.loot_ledger() == [_row(1000, MALA)]


def test_garbage_roll_arguments_do_not_raise_or_corrupt_the_window():
    """[GUARD] START_LOOT_ROLL with no arguments, with nils and with a secret handle."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(MALA)], auto=False)
    a.fire("START_LOOT_ROLL")
    a.fire("START_LOOT_ROLL", None, None, None)
    a.fire("START_LOOT_ROLL", 3, 60000, a.g.MOCK.SECRET_VALUE)
    a.clear_loot_slot(1)
    a.close_loot(1)
    assert a.loot_ledger() == [_row(1000, MALA)]


@pytest.mark.parametrize("bad", (None, "SECRET", "garbage", "no_id"))
def test_an_unreadable_win_link_is_ignored_the_slot_is_dropped_and_no_row_is_booked(bad):
    """[RED] No item id to compare: the next completion is not won, the claimed slot is dropped
    and no sourceless row is written. An item id is never invented."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    link = {None: None, "SECRET": a.g.MOCK.SECRET_VALUE, "garbage": "junk",
            "no_id": "|cnIQ2:|Hnot-an-item|h[Thing]|h|r"}[bad]
    a.loot_roll_won(link=link, qty=1)
    a.loot_rolls_complete(H_TIGER)
    a.close_loot(2)
    assert a.loot_ledger() == []
    assert "__secret__" not in a.saved_variables_text()


@pytest.mark.parametrize("bad", (None, "SECRET", "garbage"))
def test_an_unreadable_win_link_with_no_known_roll_books_no_sourceless_row(bad):
    """[GUARD] The same, when this session never saw the roll start."""
    a = _boot()
    a.set_time(1000)
    link = {None: None, "SECRET": a.g.MOCK.SECRET_VALUE, "garbage": "junk"}[bad]
    a.loot_roll_won(link=link, qty=1)
    a.loot_rolls_complete(H_TIGER)
    assert a.loot_ledger() == []


# -- 7: session state (D4) ---------------------------------------------------------------------------

def test_a_reload_loses_the_held_slot_and_the_roll_so_the_win_books_sourceless():
    """[RED] Running rolls, held slots and the kept win are session state: after /reload the
    completion is a roll this session never saw, so the win books the D6 shape, never the
    sourced row of the lost held slot."""
    a = _boot()
    a.set_time(1000)
    a.set_map_id(1411)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.close_loot(2)
    a.reload()
    a.set_time(1040)
    a.set_map_id(1412)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    assert a.loot_ledger() == [{"ts": 1040, "mapId": 1412, "items": [{"itemId": TIGER, "qty": 1}]}]


def test_a_reload_then_a_lost_completion_books_nothing():
    """[RED] The held slot is gone and nothing is won."""
    a = _boot()
    a.set_time(1000)
    _open(a, [_item(TIGER)], H_TIGER, TIGER)
    a.clear_loot_slot(1)
    a.close_loot(2)
    a.reload()
    a.finish_loot_roll(H_TIGER)
    assert a.loot_ledger() == []


def test_logout_commits_the_open_window_without_its_rolled_slot():
    """[RED] PLAYER_LOGOUT commits the window as today, minus the rolled slot, whose outcome was
    never seen: nothing is booked for it."""
    a = _boot()
    a.set_time(1000)
    a.open_loot([_item(4306), _item(TIGER)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.logout()
    assert a.loot_ledger() == [_row(1000, 4306)]


# -- 8: gates (D7) -----------------------------------------------------------------

@pytest.mark.parametrize("kw", (
    {"absent_api": ("GetLootRollItemLink",)},
    {"absent_events": ("START_LOOT_ROLL",)},
    {"absent_events": ("LOOT_ITEM_ROLL_WON",)},
    {"absent_events": ("LOOT_ROLLS_COMPLETE",)},
), ids=("no_link_accessor", "no_start", "no_win", "no_complete"))
def test_a_client_missing_any_of_the_four_names_keeps_no_roll_and_books_no_win(kw):
    """[GUARD] D7 switches the whole roll leg off, D6 included: the slot books as 0336 decided,
    exactly once, and `lootLedger` is not reported unavailable."""
    a = _boot(**kw)
    a.set_time(1000)
    a.open_loot([_item(TIGER)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.clear_loot_slot(1)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    a.close_loot(1)
    assert a.loot_ledger() == [_row(1000, TIGER)]
    a.set_money(5)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    assert "lootLedger" not in (a.unavailable() or {})
    assert a.db().get("chars"), "a missing roll name must not brick the addon"


def test_a_missing_roll_name_also_books_no_sourceless_row_for_an_unseen_roll():
    """[GUARD] Without the roll leg a win for a roll never seen books nothing."""
    a = _boot(absent_events=("LOOT_ROLLS_COMPLETE",))
    a.set_time(1000)
    a.loot_roll_won(TIGER, 1)
    a.loot_rolls_complete(H_TIGER)
    assert a.loot_ledger() == []


def test_the_schema_version_is_bumped_for_0430():
    """[RED] D9: the next Ironledger_Capture SCHEMA_VERSION (from 108), and the booted addon
    writes it."""
    a = _boot()
    a.set_time(1001)
    a.set_money(1001)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    assert SCHEMA_VERSION >= 109
    assert a.db().get("v") >= 109


# -- 9: the Lua -> parser -> ingest round trip ---------------------------------------------------------------

def test_a_sourced_rolled_row_and_a_sourceless_row_round_trip_through_the_real_ingest(tmp_path):
    """[RED] The sourceless row lands as a `journal_loot` row with NULL source_type, npc_id and
    object_id, money 0, one item row; the sourced rolled row keeps its source. A second ingest
    adds nothing."""
    import sqlite3

    from ironledger.ingest.capture.savedvars import parse_root
    from ironledger.ingest.capture.loot_ledger import ingest
    from ironledger.store.paths import SCHEMA_PATH
    from tests.suite_defaults import GAME

    a = _boot()
    a.set_time(1790000000)
    a.set_map_id(2521)
    a.open_loot([_item(4306), _item(TIGER)], auto=False)
    a.start_loot_roll(1, TIGER, loot_handle=H_TIGER)
    a.start_loot_roll(2, MALA, loot_handle=H_MALA)
    a.clear_loot_slot(1)
    a.clear_loot_slot(2)
    a.set_time(1790000050)
    a.finish_loot_roll(H_TIGER, won_item_id=TIGER)
    a.close_loot(1)
    a.set_time(1790000100)
    a.finish_loot_roll(H_MALA, won_item_id=MALA)
    path = tmp_path / "Ironledger_Capture.lua"
    path.write_text(a.saved_variables_text())
    root = parse_root(path)

    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_PATH.read_text())
    out = ingest(conn, root, GAME)
    assert out["rows_inserted"] == 3
    rows = conn.execute(
        "SELECT source_type, npc_id, object_id, money, map_id, event_ts, provenance "
        "FROM journal_loot ORDER BY event_ts").fetchall()
    assert rows == [
        ("npc", 251707, None, 0, 2521, 1790000000, "ironledger_capture"),
        ("npc", 251707, None, 0, 2521, 1790000050, "ironledger_capture"),
        (None, None, None, 0, 2521, 1790000100, "ironledger_capture")]
    items = conn.execute(
        "SELECT p.event_ts, i.item_id, i.qty FROM journal_loot_item i "
        "JOIN journal_loot p USING (event_key) ORDER BY p.event_ts").fetchall()
    assert items == [(1790000000, 4306, 1), (1790000050, TIGER, 1), (1790000100, MALA, 1)]
    again = ingest(conn, root, GAME)
    assert again["rows_inserted"] == 0 and again["item_rows_inserted"] == 0
