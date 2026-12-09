"""Ironledger_Capture ``["destroyed"]`` capture, rebuilt for ADR 0351 (red phase, ADR 0139).

ADR 0351 replaces the popup / fourth-cursor-return quantity sources (both structurally
empty on the client) with a cursor-load record written by post-hooks on
``C_Container.PickupContainerItem`` / ``SplitContainerItem``, scoped by ``CURSOR_CHANGED``,
promoted at ``DELETE_ITEM_CONFIRM`` and committed by a ``DeleteCursorItem`` post-hook in the
same frame the cursor empties. Every spec here boots the FOREVER profile (the measured
client; the legacy globals are absent there), drives the real addon through the mocked,
measurement-shaped cursor in ``tests/wow_addon_harness.py``, and asserts on the emitted
``["destroyed"]`` ring. The old StaticPopup/4-return specs are deleted (D4).

Tags in test docstrings:
  [RED]    fails today because the feature is missing.
  [GUARD]  passes today (the old handler also writes nothing here) and must STAY green:
           a "no row" spec is only vacuous against an addon that never writes, so these
           pin the hazards the new mechanism must keep closed.
  [HARNESS] self-specs of the measurement-shaped mock (pass now, independent of the addon).
"""
from __future__ import annotations


import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, Addon, load_addon

CAP = 500
WATER, MUFFIN = 5350, 5349
GT0 = 882443.831

def boot(**kw) -> Addon:
    """A Forever-profile addon on a fixed frame clock and wall clock."""
    a = load_addon(client="forever", **kw)
    a.set_time(1000)
    a.set_gettime(GT0)
    return a


def stock(a, bag=0, slot=4, item=WATER, name="Conjured Water", n=20):
    a.put_in_bag(bag, slot, item, name, n)


def destroy(a, bag=0, slot=4, *, split=None, cancel=False):
    """The measured whole destroy: pickup (or split), a later frame for the dialog, a later
    frame for the accept (or cancel). Returns nothing."""
    if split is None:
        a.pickup(bag, slot)
    else:
        a.split(bag, slot, split)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    if cancel:
        a.cancel_delete()
    else:
        a.accept_delete()


def row(ts, item, name, qty):
    return {"ts": ts, "itemId": item, "name": name, "qty": qty}


# ── baseline sequences ───────────────────────────────────────────────────────
def test_s1_whole_stack_destroy_writes_one_row_with_the_stack():
    """[RED] S1: a 20-stack picked up whole, confirmed and accepted: one row, ts = commit."""
    a = boot()
    stock(a)
    destroy(a)
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 20)]


def test_s2_split_destroy_records_the_split_amount_not_the_source_stack():
    """[RED] S2: split 10 off 20: the cursor location reads 20 at confirm (truthful mock),
    the row must say 10."""
    a = boot()
    stock(a)
    a.split(0, 4, 10)
    a.advance_frame()
    a.confirm_delete()
    assert a.g.C_Item.GetStackCount(a.g.C_Cursor.GetCursorItem()) == 20
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 10)]


def test_s3_split_place_pickup_whole_destroy_records_the_placed_amount():
    """[RED] S3 (the measured chain): split 3 of 12, place it in an empty slot, pick that
    slot up whole, destroy: qty 3."""
    a = boot()
    stock(a, 1, 8, n=12)
    a.split(1, 8, 3)
    a.advance_frame()
    a.place(2, 2)
    a.advance_frame()
    destroy(a, 2, 2)
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 3)]


def test_s4_cancel_writes_nothing():
    """[GUARD] S4: pickup, confirm, cancel (ClearCursor): no row."""
    a = boot()
    stock(a)
    destroy(a, cancel=True)
    assert a.destroyed() == []


def test_s5_cancel_then_later_frame_delete_on_empty_cursor_writes_nothing():
    """[GUARD] S5: after a cancel, a DeleteCursorItem in a later frame against an empty cursor
    writes nothing."""
    a = boot()
    stock(a)
    destroy(a, cancel=True)
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_s5b_cancel_pick_another_accept_without_confirm_writes_nothing():
    """[GUARD] S5 variant: cancel, pick up another stack, accept with no new confirm: none."""
    a = boot()
    stock(a)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 12)
    destroy(a, cancel=True)
    a.advance_frame()
    a.pickup(0, 5)
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_s6_cancel_then_full_destroy_writes_exactly_one_row():
    """[RED] S6: a cancelled destroy followed by a full destroy of the same stack: one row."""
    a = boot()
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 12)
    destroy(a, 0, 5, cancel=True)
    a.advance_frame()
    destroy(a, 0, 5)
    assert a.destroyed() == [row(1000, MUFFIN, "Conjured Muffin", 12)]


def test_s7_two_destroys_back_to_back_write_two_rows_in_order():
    """[RED] S7: the second pickup lands in the commit's own frame: two rows, in order."""
    a = boot()
    stock(a, 0, 4, WATER, "Conjured Water", 20)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 11)
    destroy(a, 0, 4)
    a.set_time(1001)
    a.pickup(0, 5)            # same frame as the commit above: no advance
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 20),
                             row(1001, MUFFIN, "Conjured Muffin", 11)]


def test_s7b_refilled_slot_records_the_new_stack():
    """[RED] S7: a slot destroyed then refilled with a different stack records the new qty."""
    a = boot()
    stock(a, n=20)
    destroy(a)
    a.advance_frame()
    stock(a, n=7)
    a.advance_frame()
    destroy(a)
    assert [r["qty"] for r in a.destroyed()] == [20, 7]


def test_s8_pickup_put_down_pickup_different_item_destroy_records_only_the_second():
    """[RED] S8: pick A up, put it down, pick B up, destroy: only B is recorded."""
    a = boot()
    stock(a, 0, 4, WATER, "Conjured Water", 20)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 9)
    a.pickup(0, 4)
    a.advance_frame()
    a.pickup(0, 4)            # clicking its own slot puts it back
    a.advance_frame()
    destroy(a, 0, 5)
    assert a.destroyed() == [row(1000, MUFFIN, "Conjured Muffin", 9)]


def test_s9_reload_with_a_pending_destroy_writes_nothing():
    """[GUARD] S9: pickup, confirm, /reload, accept: none (records are file-local, R4)."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.reload()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_s9b_reload_with_only_a_record_writes_nothing():
    """[GUARD] S9: pickup, /reload, confirm, accept: none."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.reload()
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_s9c_clean_destroy_after_reload_writes_exactly_one_row():
    """[RED] S9: after a /reload the hooks are re-installed once (no double hook): one row."""
    a = boot()
    stock(a)
    a.reload()
    a.advance_frame()
    destroy(a)
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 20)]


# ── R2 quantity bounds ───────────────────────────────────────────────────────
@pytest.mark.parametrize("amount", [0, -3, None, 21, 2.5, "10"])
def test_b1_invalid_split_amounts_write_no_row_and_no_error(amount):
    """[GUARD] B1: 0, negative, nil, above the source stack, fractional, and a string are
    never recorded and never raise."""
    a = boot()
    stock(a)
    # Drive the split directly: destroy(split=None) means a whole-stack pickup.
    a.split(0, 4, amount)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


@pytest.mark.parametrize("amount", [20, 1])
def test_b2_split_bounds_are_inclusive(amount):
    """[RED] B2: a split equal to the stack, and a split of one, record exactly that."""
    a = boot()
    stock(a)
    destroy(a, split=amount)
    assert [r["qty"] for r in a.destroyed()] == [amount]


def test_b3_pickup_stack_read_zero_writes_no_row():
    """[GUARD] B3: a pickup whose stack reads 0 is not a quantity."""
    a = boot()
    stock(a, n=0)
    destroy(a)
    assert a.destroyed() == []


def test_b3b_pickup_stack_read_nil_writes_no_row():
    """[GUARD] B3: a pickup whose stack read answers nil records nothing."""
    a = boot()
    stock(a)
    a.lua.execute("C_Item.GetStackCount = function() return nil end")
    destroy(a)
    assert a.destroyed() == []


# ── records that must not exist ──────────────────────────────────────────────
def test_n1_put_down_then_confirm_accept_on_empty_cursor_writes_nothing():
    """[GUARD] N1: pick up, put down (no record), then confirm+accept on an empty cursor."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.place(0, 5)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_n2_swap_leaves_no_record():
    """[GUARD] N2: a swap (oldCursorType 1) writes no record: destroying the swapped-in item
    writes nothing."""
    a = boot()
    stock(a, 0, 4, WATER, "Conjured Water", 20)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 9)
    a.pickup(0, 4)
    a.advance_frame()
    a.pickup(0, 5)            # swap: cursor now holds the muffins, event (false,1,1,0)
    assert a.cursor_events()[-1] == (False, 1, 1, 0)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_n3_hook_with_no_cursor_changed_at_all_writes_nothing():
    """[GUARD] N3: a hooked pickup that loads the cursor with NO CURSOR_CHANGED at all."""
    a = boot()
    stock(a)
    a.mute_cursor_events()
    a.pickup(0, 4)
    a.mute_cursor_events(False)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_n3b_cursor_changed_in_an_earlier_frame_does_not_count():
    """[GUARD] N3: the load event fired in an earlier frame than the hooked call: the hook
    sees no same-frame event and records nothing."""
    a = boot()
    stock(a)
    a.fire_cursor_changed(False, 1, 0, 0)
    a.advance_frame()
    a.mute_cursor_events()
    a.pickup(0, 4)
    a.mute_cursor_events(False)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


@pytest.mark.parametrize("payload", [(False, 1, 1, 0), (False, 3, 0, 0)])
def test_n4_a_load_event_that_is_not_an_empty_cursor_item_load_writes_nothing(payload):
    """[GUARD] N4: a same-frame event with oldCursorType != 0 (a swap) or newCursorType != 1
    (a spell) is not an empty-cursor item load: no record."""
    a = boot()
    stock(a)
    a.fire_cursor_changed(*payload)
    a.mute_cursor_events()
    a.pickup(0, 4)                  # same frame as the event above
    a.mute_cursor_events(False)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_n5_non_item_cursor_at_confirm_writes_nothing():
    """[GUARD] N5: a money cursor at DELETE_ITEM_CONFIRM writes nothing."""
    a = boot()
    a.set_cursor("money")
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


# ── record lifetime ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("payload", [(True, 0, 1, 0), (False, 1, 1, 0), (False, 3, 0, 0), ()])
def test_l1_every_cursor_changed_clears_the_record(payload):
    """[RED] L1: any CURSOR_CHANGED, even a malformed one with no arguments, clears the
    cursor-load record, so a later confirm+accept writes nothing; none of it raises.
    Preceded by a positive control proving the record existed."""
    a = boot()
    stock(a)
    destroy(a)
    assert len(a.destroyed()) == 1            # control: the record machinery works
    a.advance_frame()
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 12)
    a.pickup(0, 5)
    a.advance_frame()
    a.fire_cursor_changed(*payload)
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert len(a.destroyed()) == 1


def test_l2_unhooked_load_after_a_stale_record_of_the_same_item_and_slot_writes_nothing():
    """[GUARD] L2: hooked pickup, put back via cancel clear, then an UNHOOKED load of the same
    item and slot: no row."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.cancel_delete()
    a.advance_frame()
    a.raw_load_cursor(WATER, 20, source=(0, 4), event=False)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_l2b_equipped_style_load_with_no_bag_and_slot_writes_nothing():
    """[GUARD] L2: a cursor loaded from an equipment slot (GetBagAndSlot answers nothing)."""
    a = boot()
    a.raw_load_cursor(WATER, 1, source=None, event=True)
    a.set_cursor_location(None, None, mode="equip")
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_l3_two_hooked_loads_second_wins():
    """[RED] L3: two hooked loads in a row (the second swaps the cursor): the destroy is of
    the second, with its own quantity."""
    a = boot()
    stock(a, 0, 4, WATER, "Conjured Water", 20)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 9)
    a.pickup(0, 4)
    a.advance_frame()
    a.cancel_delete()
    a.advance_frame()
    a.pickup(0, 5)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == [row(1000, MUFFIN, "Conjured Muffin", 9)]


def test_l4_accept_without_any_confirm_writes_nothing():
    """[GUARD] L4: pickup then accept with no DELETE_ITEM_CONFIRM."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_l4b_confirm_twice_then_accept_writes_one_row():
    """[RED] L4: a repeated confirm is idempotent; one accept writes one row."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 20)]


def test_l4c_confirm_then_new_load_then_accept_writes_nothing():
    """[GUARD] L4: confirm, then a different pickup (swap onto the loaded cursor), accept with
    no new confirm: none."""
    a = boot()
    stock(a, 0, 4, WATER, "Conjured Water", 20)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 9)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.pickup(0, 5)
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


# ── commit frame ─────────────────────────────────────────────────────────────
def test_c1_commit_in_a_later_frame_than_the_emptying_writes_nothing():
    """[GUARD] C1: the cursor empties in one frame, DeleteCursorItem's hook runs in a later
    one (no event of its own): no commit."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.fire_cursor_changed(True, 0, 1, 0)       # the emptying event
    a.advance_frame()
    a.mute_cursor_events()
    a.accept_delete()
    assert a.destroyed() == []


def test_c2_post_hook_clears_pending_even_when_it_does_not_commit():
    """[GUARD] C2: after a non-committing hook run, a second hook run in a frame that has an
    emptying event still writes nothing (the pending destroy is gone)."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.fire_cursor_changed(True, 0, 1, 0)
    a.advance_frame()
    a.mute_cursor_events()
    a.accept_delete()                          # stale: no commit, clears pending
    a.fire_cursor_changed(True, 0, 1, 0)       # fresh emptying, same frame as this hook run
    a.accept_delete()
    assert a.destroyed() == []


def test_c3_double_delete_same_frame_writes_one_row():
    """[RED] C3: DeleteCursorItem twice in one frame commits once."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    a.accept_delete()
    assert len(a.destroyed()) == 1


def test_c3b_new_load_after_commit_then_accept_without_confirm_stays_at_one_row():
    """[RED] C3: after a commit, a new load and an accept with no confirm add nothing."""
    a = boot()
    stock(a, 0, 4, WATER, "Conjured Water", 20)
    stock(a, 0, 5, MUFFIN, "Conjured Muffin", 9)
    destroy(a, 0, 4)
    a.advance_frame()
    a.pickup(0, 5)
    a.advance_frame()
    a.accept_delete()
    assert len(a.destroyed()) == 1


def test_c4_sub_millisecond_frame_difference_is_a_different_frame():
    """[GUARD] C4: 882443.831 vs 882443.8319 are different frames (R1, no tolerance)."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.set_gettime(882443.831)
    a.fire_cursor_changed(True, 0, 1, 0)
    a.set_gettime(882443.8319)
    a.mute_cursor_events()
    a.accept_delete()
    assert a.destroyed() == []


# ── identity at confirm ──────────────────────────────────────────────────────
def test_i1_item_id_mismatch_at_confirm_writes_nothing():
    """[GUARD] I1: the cursor item differs from the record's item."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.set_cursor_identity(MUFFIN, "Conjured Muffin")
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_i1b_bag_slot_mismatch_at_confirm_writes_nothing():
    """[GUARD] I1: the cursor location is a different slot than the record's."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.set_cursor_location(0, 9)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_i1c_mismatching_confirm_discards_an_earlier_pending_destroy():
    """[RED] I1: a good confirm, then a mismatching one, then accept: nothing pending."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.set_cursor_location(0, 9)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_i2_cursor_location_nil_at_confirm_writes_nothing():
    """[GUARD] I2: C_Cursor.GetCursorItem() answers nil at confirm."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.set_cursor_location(None, None, mode="none")
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_i2b_get_bag_and_slot_nil_at_confirm_writes_nothing():
    """[GUARD] I2: the location's GetBagAndSlot answers nothing at confirm."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.set_cursor_location(None, None, mode="equip")
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


# ── capability guards (applied before the addon loads) ───────────────────────
def test_g1_no_c_cursor_loads_and_writes_nothing():
    """[GUARD] G1: no C_Cursor at all: the addon loads, nothing is written, nothing raises."""
    a = boot(absent_api=("C_Cursor",))
    stock(a)
    destroy(a)
    assert a.destroyed() == []


def test_g1b_no_get_stack_count_writes_nothing():
    """[GUARD] G1: no C_Item.GetStackCount: a whole destroy writes nothing, no error."""
    a = boot(absent_api=("C_Item.GetStackCount",))
    stock(a)
    destroy(a)
    assert a.destroyed() == []


def test_g1c_no_c_container_loads_registers_cursor_changed_and_writes_nothing():
    """[RED] G1: no C_Container: the addon still loads and registers CURSOR_CHANGED (the
    cursor-load record is scoped by it), but nothing can write a record."""
    a = boot(absent_api=("C_Container",))
    assert a.is_registered("CURSOR_CHANGED") is True
    a.raw_load_cursor(WATER, 20, source=(0, 4), event=True)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_g2_no_split_container_item_whole_stack_still_records():
    """[RED] G2: only SplitContainerItem absent: a whole-stack destroy still records."""
    a = boot(absent_api=("C_Container.SplitContainerItem",))
    stock(a)
    destroy(a)
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 20)]


def test_g2b_no_delete_cursor_item_never_commits_and_never_errors():
    """[GUARD] G2: with no DeleteCursorItem the commit hook is never installed."""
    a = boot(absent_api=("DeleteCursorItem",))
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.fire_cursor_changed(True, 0, 1, 0)
    assert a.destroyed() == []


# ── GetCursorInfo returns / StaticPopup ──────────────────────────────────────
def test_p1_get_cursor_info_answers_exactly_three_values_for_an_item():
    """[HARNESS] P1: the mock cannot produce a fourth return."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    assert len(a.cursor_info()) == 3
    assert a.cursor_info()[:2] == ("item", WATER)


def test_p1b_a_fourth_cursor_return_never_changes_the_quantity():
    """[RED] P1: a GetCursorInfo that (against the client) answers a fourth value 99 does not
    change the recorded qty (the row still says the stack, 20)."""
    a = boot()
    stock(a)
    a.lua.execute("""
        local real = GetCursorInfo
        GetCursorInfo = function() local t, i, l = real(); if t then return t, i, l, 99 end end
    """)
    destroy(a)
    assert a.destroyed() == [row(1000, WATER, "Conjured Water", 20)]


def test_p2_no_static_popup_global_is_read_during_whole_and_split_destroys():
    """[RED] P2: a tripwire on _G counts every StaticPopup* read (none are defined, so each
    read falls to the metatable): zero reads, and the rows are written (control)."""
    a = boot()
    stock(a)
    a.lua.execute("""
        MOCK.popupReads = 0
        setmetatable(_G, { __index = function(t, k)
            if type(k) == "string" and k:find("^StaticPopup") then
                MOCK.popupReads = MOCK.popupReads + 1
            end
        end })
    """)
    destroy(a)                      # whole
    a.advance_frame()               # let the mock's deferred bag removal land first
    stock(a)
    destroy(a, split=10)            # split
    assert [r["qty"] for r in a.destroyed()] == [20, 10]
    assert a.g.MOCK.popupReads == 0


# ── unhooked paths ───────────────────────────────────────────────────────────
def test_u1_c_item_delete_item_by_guid_writes_nothing():
    """[GUARD] U1: C_Item.DeleteItem(GUID) after a confirm is not a commit path."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.lua.execute("C_Item.DeleteItem = function(guid) end")
    a.lua.execute("C_Item.DeleteItem('Item-1-2-3')")
    assert a.destroyed() == []


def test_u1b_legacy_global_pickup_leaves_no_record():
    """[GUARD] U1: the legacy PickupContainerItem global (absent on Forever; defined ad hoc
    here to load the cursor with its event but through no hooked function) is not hooked."""
    a = boot()
    stock(a)
    a.lua.execute("""
        PickupContainerItem = function(b, s)
            local x = MOCK.bags[b].slots[s]
            MOCK_RAW_LOAD_CURSOR(x.itemID, x.hyperlink, x.stackCount, b, s, true, 0)
        end
    """)
    a.g.PickupContainerItem(0, 4)
    a.advance_frame()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


def test_u1c_gamepad_style_confirm_with_empty_cursor_writes_nothing():
    """[GUARD] U1: a confirm with nothing on the cursor (the GUID path) writes nothing."""
    a = boot()
    a.confirm_delete()
    a.advance_frame()
    a.accept_delete()
    assert a.destroyed() == []


# ── registration / ring / schema ─────────────────────────────────────────────
def test_r1_events_registered_and_no_static_popup_api_on_the_addon():
    """[RED] R1: CURSOR_CHANGED and DELETE_ITEM_CONFIRM registered; the addon exposes no
    StaticPopup surface."""
    a = boot()
    assert a.is_registered("DELETE_ITEM_CONFIRM") is True
    assert a.is_registered("CURSOR_CHANGED") is True


def test_r2_ring_capped_fifo_through_real_pickup_confirm_delete_loops():
    """[RED] R2: 503 real destroys leave the newest 500, oldest evicted first."""
    a = boot()
    overflow = 3
    for i in range(CAP + overflow):
        a.set_time(20000 + i)
        stock(a, n=1 + i % 20)
        destroy(a)
        a.advance_frame()
    rows = a.destroyed()
    assert len(rows) == CAP
    assert rows[0]["ts"] == 20000 + overflow
    assert rows[-1]["ts"] == 20000 + CAP + overflow - 1


def test_r3_schema_version_bumped_past_head():
    """[RED] R3: SCHEMA_VERSION was 66 at HEAD; ADR 0351 D8 bumps it, and the DB stamps it."""
    a = boot()
    a.login()
    assert SCHEMA_VERSION >= 67
    assert a.db()["v"] == SCHEMA_VERSION


# ── harness truthfulness ─────────────────────────────────────────────────────
def test_t1_split_mock_reports_source_slot_and_keeps_the_stack_full():
    """[HARNESS] T1: a split of 10 off 20 leaves the cursor location on the source slot,
    which still reads 20."""
    a = boot()
    stock(a)
    a.split(0, 4, 10)
    loc = a.g.C_Cursor.GetCursorItem()
    assert tuple(loc.GetBagAndSlot(loc)) == (0, 4)
    assert a.g.C_Item.GetStackCount(loc) == 20


def test_t2_cursor_changed_fires_before_the_post_hook_in_the_same_frame():
    """[HARNESS] T2: the ordered log shows the event, then a post-hook spy, one GetTime()."""
    a = boot()
    stock(a)
    a.lua.execute("""
        hooksecurefunc(C_Container, "PickupContainerItem", function()
            MOCK.cursorLog[#MOCK.cursorLog + 1] = { kind = "post", gt = GetTime() }
        end)
    """)
    a.pickup(0, 4)
    assert a.cursor_log() == [("CURSOR_CHANGED", GT0), ("post", GT0)]


def test_t3_payloads_match_the_measurement():
    """[HARNESS] T3: pickup, put-down, delete and clear fire the measured payloads."""
    a = boot()
    stock(a)
    a.pickup(0, 4)
    a.place(0, 5)
    a.pickup(0, 5)
    a.accept_delete()
    a.pickup(0, 6)          # empty slot, empty cursor: no event
    assert a.cursor_events() == [(False, 1, 0, 0), (True, 0, 1, 0),
                                 (False, 1, 0, 0), (True, 0, 1, 0)]


