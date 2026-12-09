"""ADR 0337 -- the first-party VENDOR ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per vendor purchase, buyback and sale into a new
per-character `["vendorLedger"]` section.
The capture lives in a NEW file, `addons/Ironledger_Capture/VendorLedger.lua`, listed in the toc
right after `TradeLedger.lua`. Specs drive the REAL addon through `tests/wow_addon_harness.py`
and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69913, `forever_beta_1.60.1.69913_ledger_pass.json` `vendor`): buy item
4604 price 25 stack 5 qty 5 -> -25; sales 252032 x20 -> +600, 252032 x6 -> +180, 1251 x3 -> +30,
257332 x1 -> +139 (sell prices 30, 30, 10, 139); a buyback of 252022 "Galestrider Jerky" price 11
quantity 11 -> -11; a sell-all-junk of 4 items -> ONE money change. `GetMerchantItemInfo` is
absent on Forever; `C_Container.UseContainerItem` does not remove the item.

Binding rulings (plan + ADR 0337 V1-V7): post-hooks arm a pending element in a QUEUE; PLAYER_MONEY
books the OLDEST remaining element whose `direction * amount` equals the balance delta; elements
older than VENDOR_COMMIT_WINDOW_SEC = 10 are dropped unwritten; a delta matching nothing books
nothing and leaves the queue; PLAYER_LOGOUT empties it; MERCHANT_CLOSED does not touch it. Rows are
`{ts, kind, itemId, count, copper}` with `ts` = the hook time. Ring cap 500.


Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and must
stay green once it lands.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
VENDOR_API = ("BuyMerchantItem", "GetMerchantItemID", "C_MerchantFrame",
              "C_MerchantFrame.GetItemInfo", "C_MerchantFrame.SellAllJunkItems",
              "C_MerchantFrame.GetNumJunkItems", "BuybackItem", "GetBuybackItemInfo",
              "GetBuybackItemLink", "C_Container.UseContainerItem")
REPAIR_API = ("RepairAllItems", "GetRepairAllCost")
T0 = 1790000000
START = 757
GUID = "Creature-0-4621-2991-81990-271465-00003012FF"


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon with the vendor API present (so a spec never depends on
    the profile listing; spec 34 pins that), the clock at T0 and the measured balance."""
    present = tuple(kw.pop("present_api", ())) + VENDOR_API + REPAIR_API
    a = load_addon(client=client, present_api=present, **kw)
    a.set_time(T0)
    a.set_money(START)
    a.set_npc_guid(GUID)
    return a


def _bal(a) -> int:
    return int(a.g.MOCK.money)


def _move(a, delta, at=None):
    """The money change: the balance moves by `delta` (copper) and PLAYER_MONEY fires."""
    if at is not None:
        a.set_time(at)
    a.set_money(_bal(a) + delta)
    a.player_money()


def _buy(a, item=4604, price=25, stack=5, qty=5, index=1, at=None):
    """Press buy: stage the merchant row and call BuyMerchantItem (no money moves)."""
    if at is not None:
        a.set_time(at)
    a.set_merchant_item(index, item, price, stack)
    a.buy_merchant_item(index, qty)


def _bought(a, at, item=4604, price=25, stack=5, qty=5, index=1):
    """One whole purchase: hook at `at`, the charge a second later."""
    _buy(a, item, price, stack, qty, index, at=at)
    _move(a, -(price * qty // stack), at=at + 1)


def _stage_sale(a, bag, slot, item, count, price):
    a.set_bag_item(bag, slot, item, count)
    a.set_item_info_modern(item, "Item %d" % item, "|Hitem:%d:0|h[Item %d]|h" % (item, item))
    a.set_item_sell_price(item, price)


def _sell(a, bag, slot, item, count, price, at):
    """Press sell on a staged slot at `at` (no money moves)."""
    _stage_sale(a, bag, slot, item, count, price)
    a.set_time(at)
    a.use_container_item(bag, slot)


def _sold(a, bag, slot, item, count, price, at):
    """One whole sale: hook at `at`, the proceeds a second later."""
    _sell(a, bag, slot, item, count, price, at)
    _move(a, price * count, at=at + 1)


def _ledger(a):
    """The vendor ring without the display `name` (R1: pinned by its own spec), so the
    value-and-timing specs compare only what they are about."""
    return [{k: v for k, v in e.items() if k != "name"} for e in a.vendor_ledger()]


def _row(ts, kind, item, count, copper):
    return {"ts": ts, "kind": kind, "itemId": item, "count": count, "copper": copper}


def _then_healthy_buy_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal purchase books
    exactly ONE row (and the earlier rejection left nothing behind)."""
    a.set_time(T0 + 5000)
    a.set_money(900000)
    a.player_money()
    _bought(a, T0 + 5002, item=4604, price=25, stack=5, qty=5)
    assert _ledger(a) == [_row(T0 + 5002, "buy", 4604, 5, 25)]


def _then_healthy_sale_lands_alone(a):
    a.merchant_show()
    a.set_time(T0 + 5000)
    a.set_money(900000)
    a.player_money()
    _sold(a, 0, 9, 252032, 20, 30, T0 + 5002)
    assert _ledger(a) == [_row(T0 + 5002, "sale", 252032, 20, 600)]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(T0 + 90000 + n)
    a.set_money(900000 + n)
    a.player_money()
    a.flush_timers()


def _junk_bags(a):
    """3 poor items (bag/slot order (0,1) (0,3) (1,2)) plus one quality-1 item; returns the
    expected rows' (item, count, copper) in enumeration order and the sum."""
    a.set_bag_item(0, 1, 5001, 1, quality=0)
    a.set_bag_item(0, 2, 5004, 1, quality=1)
    a.set_bag_item(0, 3, 5002, 3, quality=0)
    a.set_bag_item(1, 2, 5003, 2, quality=0)
    for item, price in ((5001, 7), (5002, 4), (5003, 10), (5004, 50)):
        a.set_item_sell_price(item, price)
        a.set_item_info_modern(item, "Item %d" % item, "|Hitem:%d:0|h[Item %d]|h" % (item, item))
    a.set_num_junk(3)
    return [(5001, 1, 7), (5002, 3, 12), (5003, 2, 20)], 39


# -- 1-9: purchases and the commit rule ---------------------------------------------------

def test_measured_buy_writes_one_buy_row_at_hook_time():
    """[RED] The measured purchase (4604 price 25 stack 5 qty 5, 757 -> 732) yields exactly one
    row with the hook's ts and those five keys; the base BuyMerchantItem still ran."""
    a = _boot()
    _buy(a)
    _move(a, -25, at=T0 + 1)
    a.flush_timers()
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]
    assert a.vendor_base_calls()["buy"] == 1


def test_nothing_written_before_money_moves():
    """[RED] The hook alone, a flush and a PLAYER_MONEY that did not move the balance write no
    row and no section; a healthy purchase afterwards lands alone."""
    a = _boot()
    _buy(a)
    a.flush_timers()
    assert _ledger(a) == [] and "vendorLedger" not in a.char()
    a.set_time(T0 + 1)
    a.player_money()
    assert _ledger(a) == [] and "vendorLedger" not in a.char()
    _then_healthy_buy_lands_alone(a)


def test_buy_scales_price_by_quantity_over_stack_count():
    """[RED] total = price * quantity / stackCount: price 25 stack 5 qty 10 is 50 copper on a
    -50 change."""
    a = _boot()
    _buy(a, price=25, stack=5, qty=10)
    _move(a, -50, at=T0 + 1)
    assert _ledger(a) == [_row(T0, "buy", 4604, 10, 50)]


def test_buy_with_non_whole_total_or_unreadable_inputs_arms_nothing():
    """[RED] A non-whole total (qty 2 of stack 3 at price 10), a nil item id, a nil price, a
    stack count of 0 or nil, and a quantity of 0 or nil arm nothing, so a following matching money
    change books nothing; a healthy purchase afterwards lands alone."""
    cases = [
        dict(item=4604, price=10, stack=3, qty=2, falls=(6, 7)),
        dict(item=None, price=25, stack=5, qty=5, falls=(25,)),
        dict(item=4604, price=None, stack=5, qty=5, falls=(25, 5)),
        dict(item=4604, price=25, stack=0, qty=5, falls=(25,)),
        dict(item=4604, price=25, stack=None, qty=5, falls=(25,)),
        dict(item=4604, price=25, stack=5, qty=0, falls=(25, 0)),
        dict(item=4604, price=25, stack=5, qty=None, falls=(25,)),
    ]
    for case in cases:
        a = _boot()
        _buy(a, case["item"], case["price"], case["stack"], case["qty"])
        for i, fall in enumerate(case["falls"], 1):
            if fall:
                _move(a, -fall, at=T0 + i)
        assert _ledger(a) == [] and "vendorLedger" not in a.char(), case
        _then_healthy_buy_lands_alone(a)


def test_extended_cost_or_free_purchase_arms_nothing():
    """[RED] An extended-cost purchase (honor, tokens) and a free one (price 0) are not copper
    spend: nothing is armed, a following fall books nothing."""
    for price, ext in ((25, True), (0, False)):
        a = _boot()
        a.set_merchant_item(1, 4604, price, 5, extended_cost=ext)
        a.buy_merchant_item(1, 5)
        _move(a, -25, at=T0 + 1)
        assert _ledger(a) == [], (price, ext)
        _then_healthy_buy_lands_alone(a)


def test_buy_never_calls_the_absent_merchant_item_info():
    """[RED] Forever has no GetMerchantItemInfo: the global stays undefined, the buy path uses
    C_MerchantFrame.GetItemInfo and still writes its row without an error."""
    a = _boot()
    assert a.g.GetMerchantItemInfo is None
    _buy(a)
    _move(a, -25, at=T0 + 1)
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]


def test_money_change_of_a_different_size_books_nothing():
    """[RED] A fall of 26 for a 25 purchase books nothing (the stored copper is the hook's total,
    never the delta); the pending is kept, so a later exact fall of 25 inside the window books the
    row."""
    a = _boot()
    _buy(a)
    _move(a, -26, at=T0 + 1)
    assert _ledger(a) == []
    _move(a, -25, at=T0 + 2)
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]


def test_wrong_direction_change_books_nothing_and_keeps_the_pending():
    """[RED] A buy pending and the balance RISING by 25 (a pickup) books nothing and keeps the
    pending; the later fall of 25 books the row."""
    a = _boot()
    _buy(a)
    _move(a, +25, at=T0 + 1)
    assert _ledger(a) == []
    _move(a, -25, at=T0 + 2)
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]


def test_commit_window_ten_seconds_commits_eleven_does_not():
    """[RED] A matching fall 10 s after the hook books the row stamped at the hook; 11 s after
    (outside VENDOR_COMMIT_WINDOW_SEC = 10) books nothing, and a later matching fall with no new
    hook books nothing either (the stale element was dropped)."""
    a = _boot()
    _buy(a)
    _move(a, -25, at=T0 + 10)
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]

    b = _boot()
    _buy(b)
    _move(b, -25, at=T0 + 11)
    assert b.vendor_ledger() == [] and "vendorLedger" not in b.char()
    _move(b, -25, at=T0 + 12)
    assert b.vendor_ledger() == []
    _then_healthy_buy_lands_alone(b)


# -- 10-17: sales and the queue ------------------------------------------------------------

def test_measured_sale_books_one_row_with_sell_price_times_count():
    """[RED] With the merchant shown, a bag item 252032 x20 (sell price 30) used: the proceeds
    +600 book {sale, 252032, 20, 600} stamped at the hook; the base UseContainerItem still ran
    and the bag item was not touched."""
    a = _boot()
    a.merchant_show()
    _sell(a, 0, 1, 252032, 20, 30, T0)
    _move(a, +600, at=T0 + 1)
    assert _ledger(a) == [_row(T0, "sale", 252032, 20, 600)]
    assert a.vendor_base_calls()["use"] == 1


def test_four_measured_sales_each_book_their_own_row():
    """[RED] The four measured sales, each a hook then its money change, book four rows in
    order with their own ts."""
    a = _boot()
    a.merchant_show()
    sales = [(252032, 20, 30), (252032, 6, 30), (1251, 3, 10), (257332, 1, 139)]
    for i, (item, count, price) in enumerate(sales):
        _sold(a, 0, i + 1, item, count, price, T0 + 20 * i)
    assert _ledger(a) == [
        _row(T0, "sale", 252032, 20, 600), _row(T0 + 20, "sale", 252032, 6, 180),
        _row(T0 + 40, "sale", 1251, 3, 30), _row(T0 + 60, "sale", 257332, 1, 139)]


def test_rapid_sales_before_any_money_change_all_book_in_order():
    """[RED] V2: four hooks in the same second with the balance unchanged at each, then four
    PLAYER_MONEY events (+600 +180 +30 +139): four rows, in hook order, each its own amount."""
    a = _boot()
    a.merchant_show()
    sales = [(252032, 20, 30), (252032, 6, 30), (1251, 3, 10), (257332, 1, 139)]
    for i, (item, count, price) in enumerate(sales):
        _sell(a, 0, i + 1, item, count, price, T0)
    assert _ledger(a) == []
    for i, (item, count, price) in enumerate(sales):
        _move(a, price * count, at=T0 + 1 + i)
    assert _ledger(a) == [
        _row(T0, "sale", 252032, 20, 600), _row(T0, "sale", 252032, 6, 180),
        _row(T0, "sale", 1251, 3, 30), _row(T0, "sale", 257332, 1, 139)]


def test_money_changes_arriving_out_of_order_book_by_exact_amount():
    """[RED] V2: hooks A (+600) then B (+30); the changes arrive +30 then +600. Each is booked
    against the element whose amount equals it: ledger order is B then A, amounts exact."""
    a = _boot()
    a.merchant_show()
    _sell(a, 0, 1, 252032, 20, 30, T0)        # A: +600
    _sell(a, 0, 2, 1251, 3, 10, T0)           # B: +30
    _move(a, +30, at=T0 + 1)
    _move(a, +600, at=T0 + 2)
    assert _ledger(a) == [_row(T0, "sale", 1251, 3, 30), _row(T0, "sale", 252032, 20, 600)]


def test_unmatched_change_books_nothing_and_leaves_the_queue():
    """[RED] A pending sale of 600 and a coin pickup of +7 book nothing; the later +600 books the
    sale."""
    a = _boot()
    a.merchant_show()
    _sell(a, 0, 1, 252032, 20, 30, T0)
    _move(a, +7, at=T0 + 1)
    assert _ledger(a) == []
    _move(a, +600, at=T0 + 2)
    assert _ledger(a) == [_row(T0, "sale", 252032, 20, 600)]


def test_use_outside_the_merchant_writes_nothing():
    """[RED] UseContainerItem with no merchant open (never shown, then shown and closed) is an
    eat, a quaff or an equip: nothing is armed, a matching rise books nothing; a sale at an open
    merchant afterwards lands alone."""
    a = _boot()
    _sell(a, 0, 1, 252032, 20, 30, T0)
    _move(a, +600, at=T0 + 1)
    assert _ledger(a) == []
    a.merchant_show()
    a.merchant_closed()
    _sell(a, 0, 2, 252032, 20, 30, T0 + 2)
    _move(a, +600, at=T0 + 3)
    assert _ledger(a) == [] and "vendorLedger" not in a.char()
    _then_healthy_sale_lands_alone(a)


def test_sale_of_empty_slot_or_uncached_or_zero_sell_price_arms_nothing():
    """[RED] An empty slot, an uncached sell price (nil), a zero sell price and a secret sell
    price arm nothing; a following matching rise books nothing; a healthy sale lands alone."""
    for how in ("empty", "uncached", "zero", "secret"):
        a = _boot()
        a.merchant_show()
        _stage_sale(a, 0, 1, 252032, 20, 30)
        if how == "empty":
            a.clear_bag_item(0, 1)
        else:
            a.set_item_sell_price(252032, {"uncached": None, "zero": 0, "secret": "secret"}[how])
        a.set_time(T0)
        a.use_container_item(0, 1)
        _move(a, +600, at=T0 + 1)
        assert _ledger(a) == [] and "vendorLedger" not in a.char(), how
        assert "__secret__" not in a.saved_variables_text(), how
        _then_healthy_sale_lands_alone(a)


def test_merchant_closed_does_not_drop_a_pending_action():
    """[RED] MERCHANT_CLOSED often arrives before the lagging PLAYER_MONEY: a sale hook, the
    window closing, then the proceeds still book the row."""
    a = _boot()
    a.merchant_show()
    _sell(a, 0, 1, 252032, 20, 30, T0)
    a.merchant_closed()
    _move(a, +600, at=T0 + 1)
    assert _ledger(a) == [_row(T0, "sale", 252032, 20, 600)]
    b = _boot()
    _buy(b)
    b.merchant_closed()
    _move(b, -25, at=T0 + 1)
    assert _ledger(b) == [_row(T0, "buy", 4604, 5, 25)]


# -- 18-19: buyback ------------------------------------------------------------------------

def test_buyback_is_a_buy_at_its_stated_price_with_the_id_from_the_link():
    """[RED] Buying back "Galestrider Jerky" (price 11, quantity 11, link of item 252022) is a
    `buy` row of 11 items for 11 copper, the id parsed from the link; base BuybackItem ran."""
    a = _boot()
    a.set_buyback_item(1, 252022, "Galestrider Jerky", 11, 11)
    a.buyback_item(1)
    _move(a, -11, at=T0 + 1)
    assert _ledger(a) == [_row(T0, "buy", 252022, 11, 11)]
    assert a.vendor_base_calls()["buyback"] == 1


def test_buyback_with_unparseable_link_or_bad_price_arms_nothing():
    """[RED] A garbage link, a nil link, a nil / zero price and a nil / zero quantity arm
    nothing, so a following fall books nothing; a healthy purchase lands alone."""
    cases = [
        dict(item=252022, price=11, qty=11, link="garbage"),
        dict(item=None, price=11, qty=11, link=None),
        dict(item=252022, price=None, qty=11, link=None),
        dict(item=252022, price=0, qty=11, link=None),
        dict(item=252022, price=11, qty=0, link=None),
        dict(item=252022, price=11, qty=None, link=None),
    ]
    for case in cases:
        a = _boot()
        a.set_buyback_item(1, case["item"], "Galestrider Jerky", case["price"], case["qty"],
                           link=case["link"])
        a.buyback_item(1)
        _move(a, -11, at=T0 + 1)
        assert _ledger(a) == [] and "vendorLedger" not in a.char(), case
        _then_healthy_buy_lands_alone(a)


# -- 20-23: sell all junk ------------------------------------------------------------------

def test_sell_all_junk_books_one_row_per_junk_item_when_the_sum_matches():
    """[RED] V4: three poor items and one quality-1 item in the bags, GetNumJunkItems = 3: the one
    rise equal to the sum books three rows in bag-then-slot order, all sharing the hook ts; the
    quality-1 item is not a row."""
    a = _boot()
    a.merchant_show()
    expected, total = _junk_bags(a)
    a.set_time(T0)
    a.sell_all_junk()
    _move(a, total, at=T0 + 1)
    assert _ledger(a) == [_row(T0, "sale", i, c, p) for i, c, p in expected]
    assert a.vendor_base_calls()["junk"] == 1


def test_sell_all_junk_with_a_sum_mismatch_writes_nothing():
    """[RED] A rise one copper below or above the sum books none of the batch (the control, an
    exact rise, books all three: so the silence is the sum rule, not a missing feature)."""
    ctl = _boot()
    ctl.merchant_show()
    expected, total = _junk_bags(ctl)
    ctl.set_time(T0)
    ctl.sell_all_junk()
    _move(ctl, total, at=T0 + 1)
    assert len(ctl.vendor_ledger()) == 3
    for off in (-1, +1):
        a = _boot()
        a.merchant_show()
        _, total = _junk_bags(a)
        a.set_time(T0)
        a.sell_all_junk()
        _move(a, total + off, at=T0 + 1)
        assert _ledger(a) == [] and "vendorLedger" not in a.char(), off


def test_sell_all_junk_with_no_junk_or_count_disagreement_or_unreadable_price_arms_nothing():
    """[RED] V4: no junk item, a junk count that disagrees with GetNumJunkItems, a junk item with
    an unreadable sell price, and a hasNoValue poor item (not junk: GetNumJunkItems counting it
    disagrees) arm nothing. Counted right (num junk 2 with the no-value item excluded) it books
    the two real rows."""
    a = _boot()                                    # no junk at all
    a.merchant_show()
    a.set_bag_item(0, 1, 5004, 1, quality=1)
    a.set_item_sell_price(5004, 50)
    a.set_num_junk(0)
    a.set_time(T0)
    a.sell_all_junk()
    _move(a, +50, at=T0 + 1)
    assert _ledger(a) == []

    for num in (1, 3):                              # two junk items, the client says otherwise
        b = _boot()
        b.merchant_show()
        _junk_bags(b)
        b.set_bag_item(1, 2, 5003, 2, quality=1)    # leave exactly two poor items
        b.set_num_junk(num)
        b.set_time(T0)
        b.sell_all_junk()
        _move(b, 7 + 12, at=T0 + 1)
        assert b.vendor_ledger() == [], num

    c = _boot()                                     # an unreadable sell price
    c.merchant_show()
    _, total = _junk_bags(c)
    c.set_item_sell_price(5002, None)
    c.set_time(T0)
    c.sell_all_junk()
    _move(c, total, at=T0 + 1)
    assert c.vendor_ledger() == []

    d = _boot()                                     # a hasNoValue poor item is not junk
    d.merchant_show()
    d.set_bag_item(0, 1, 5001, 1, quality=0)
    d.set_bag_item(0, 2, 5009, 1, quality=0, no_value=True)
    d.set_bag_item(0, 3, 5002, 3, quality=0)
    for item, price in ((5001, 7), (5002, 4), (5009, 99)):
        d.set_item_sell_price(item, price)
    d.set_num_junk(3)                               # counts the no-value item: disagrees
    d.set_time(T0)
    d.sell_all_junk()
    _move(d, 7 + 12, at=T0 + 1)
    assert d.vendor_ledger() == []
    d.set_num_junk(2)                               # counted right: arms, books two rows
    d.set_time(T0 + 2)
    d.sell_all_junk()
    _move(d, 7 + 12, at=T0 + 3)
    assert _ledger(d) == [_row(T0 + 2, "sale", 5001, 1, 7), _row(T0 + 2, "sale", 5002, 3, 12)]


def test_sell_all_junk_batch_crossing_the_ring_cap_evicts_oldest():
    """[RED] VENDOR_LEDGER_CAP = 500, FIFO, applied row by row: 499 purchases then a 3-item junk
    batch leave exactly 500 rows, the two oldest purchases evicted, the batch last in order."""
    a = _boot()
    a.set_money(10000000)
    a.merchant_show()
    for i in range(1, 500):
        _bought(a, T0 + 10 * i, price=i, stack=1, qty=1)
    assert len(_ledger(a)) == 499
    expected, total = _junk_bags(a)
    a.set_time(T0 + 99999)
    a.sell_all_junk()
    _move(a, total, at=T0 + 100000)
    rows = _ledger(a)
    assert len(rows) == 500
    assert rows[0]["copper"] == 3 and rows[0]["kind"] == "buy"
    assert [(r["itemId"], r["count"], r["copper"]) for r in rows[-3:]] == expected


# -- 24-27: duplicates, the repair ledger, lifecycle, secrets -------------------------------

def test_double_player_money_books_once():
    """[RED] One pending purchase and two equal falls (or the event fired twice on one balance)
    book one row: the element is consumed by the first match."""
    a = _boot()
    _buy(a)
    _move(a, -25, at=T0 + 1)
    _move(a, -25, at=T0 + 2)
    a.player_money()
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]


def test_repair_and_vendor_do_not_cross_book():
    """[RED] A repair-all hook (13) and a vendor purchase (25) pending together: the fall of 13
    books the repair ledger's row and nothing in the vendor ledger; the later fall of 25 books the
    vendor row and adds nothing to the repair ledger. Amounts are exact in both."""
    a = _boot()
    a.set_repair_cost(13)
    a.merchant_show()
    a.repair_all_items()
    _buy(a)
    _move(a, -13, at=T0 + 1)
    assert [r["copper"] for r in a.repair_ledger()] == [13]
    assert _ledger(a) == []
    _move(a, -25, at=T0 + 2)
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25)]
    assert [r["copper"] for r in a.repair_ledger()] == [13]


def test_logout_and_reload_drop_pending_and_never_resurrect_and_reload_keeps_rows():
    """[RED] A hook with no charge is lost at PLAYER_LOGOUT and at a reload: a later fall books
    nothing. After a reload earlier rows persist and exactly ONE hook is installed (a new
    purchase writes one row, not two)."""
    a = _boot()
    _buy(a)
    a.logout()
    _move(a, -25, at=T0 + 1)
    assert _ledger(a) == [] and "vendorLedger" not in a.char()

    b = _boot()
    _buy(b)
    b.reload()
    _move(b, -25, at=T0 + 1)
    assert b.vendor_ledger() == []

    c = _boot()
    _bought(c, T0)
    c.reload()
    _bought(c, T0 + 2000, qty=10)
    assert _ledger(c) == [_row(T0, "buy", 4604, 5, 25), _row(T0 + 2000, "buy", 4604, 10, 50)]


def test_secret_balance_books_nothing_and_is_never_stored():
    """[RED] A secret GetMoney() at the hook or at PLAYER_MONEY books nothing and no secret
    reaches SavedVariables; a healthy purchase afterwards still lands."""
    a = _boot()
    a.set_money_secret(True)
    _buy(a)
    a.set_money_secret(False)
    _move(a, -25, at=T0 + 1)
    assert _ledger(a) == []
    assert "__secret__" not in a.saved_variables_text()

    b = _boot()
    _buy(b)
    b.set_money_secret(True)
    b.set_time(T0 + 1)
    b.player_money()
    assert b.vendor_ledger() == []
    b.set_money_secret(False)
    assert "__secret__" not in b.saved_variables_text()
    _then_healthy_buy_lands_alone(b)


# -- ring, hooks ------------------------------------------

def test_ring_is_capped_at_500_fifo():
    """[RED] 501 purchases leave 500 rows, the first evicted."""
    a = _boot()
    a.set_money(10000000)
    for i in range(1, 502):
        _bought(a, T0 + 10 * i, price=i, stack=1, qty=1)
    rows = _ledger(a)
    assert len(rows) == 500
    assert rows[0]["copper"] == 2 and rows[-1]["copper"] == 501


def test_hook_errors_never_propagate_and_base_calls_still_run():
    """[RED] Every vendor accessor raising never reaches the caller of the hooked call (the base
    call ran first, each once), arms nothing, and a healthy purchase afterwards still lands."""
    a = _boot()
    a.merchant_show()
    _stage_sale(a, 0, 1, 252032, 20, 30)
    _junk_bags(a)
    a.set_merchant_item(1, 4604, 25, 5)
    a.set_buyback_item(1, 252022, "Galestrider Jerky", 11, 11)
    a.set_vendor_api_error(True)
    a.buy_merchant_item(1, 5)
    a.use_container_item(0, 1)
    a.buyback_item(1)
    a.sell_all_junk()
    assert a.vendor_base_calls() == {"buy": 1, "use": 1, "buyback": 1, "junk": 1}
    for delta in (-25, +600, -11, +39):
        _move(a, delta, at=T0 + 1)
    assert _ledger(a) == []
    a.set_vendor_api_error(False)
    _then_healthy_buy_lands_alone(a)


def test_onledgerhook_dotted_names_hook_namespace_functions_and_global_names_unchanged():
    """[RED] V6: ns.onLedgerHook accepts "C_Container.UseContainerItem" (the table form of
    hooksecurefunc) and the existing global-name hooks behave exactly as before: a repair-all
    books once and a sale books once, each base call running once."""
    a = _boot()
    a.set_repair_cost(13)
    a.merchant_show()
    a.repair_all_items()
    _move(a, -13, at=T0 + 1)
    assert [r["copper"] for r in a.repair_ledger()] == [13]
    assert a.repair_all_calls() == 1
    _sold(a, 0, 1, 252032, 20, 30, T0 + 10)
    assert _ledger(a) == [_row(T0 + 10, "sale", 252032, 20, 600)]
    assert a.vendor_base_calls()["use"] == 1
    assert [r["copper"] for r in a.repair_ledger()] == [13]


def test_boot_with_absent_vendor_api_does_not_brick():
    """[GUARD] A client lacking any vendor name (each alone, and all together) still boots and
    captures its other facets, and writes no vendor row."""
    for names in ((), *[(n,) for n in VENDOR_API], VENDOR_API):
        a = _boot(absent_api=tuple(names))
        _refresh(a)
        assert a.db().get("chars"), names
        assert _ledger(a) == [], names


# -- 33-35: files, capability report, version ------------------------------------------------

def test_toc_lists_vendor_ledger_after_trade_ledger():
    """[RED] One file for the ledger, toc-listed right after TradeLedger.lua and before
    Legacy.lua, opening with the private-namespace line; the default boot executes the toc's list
    and the ledger works."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "VendorLedger.lua" in toc
    assert toc.index("VendorLedger.lua") == toc.index("TradeLedger.lua") + 1
    assert toc.index("VendorLedger.lua") < toc.index("Legacy.lua")
    text = (LUA_DIR / "VendorLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _bought(a, T0)
    assert len(_ledger(a)) == 1


def test_forever_profile_lists_the_vendor_api_and_a_missing_one_is_reported():
    """[RED] The measured names are in the Forever profile; a client lacking any of the hooked
    calls or their accessors reports `vendorLedger` unavailable (ADR 0353) without bricking the
    addon, and writes no vendor row."""
    profile = load_client_profile("forever")
    assert set(VENDOR_API) <= set(profile["api"])
    a = _boot()
    _refresh(a)
    assert "vendorLedger" not in (a.unavailable() or {})
    for name in VENDOR_API:
        b = _boot(absent_api=(name,))
        _refresh(b)
        assert b.db().get("chars"), "an unknown name must not brick the addon"
        assert "vendorLedger" in (b.unavailable() or {}), name


def test_schema_version_is_88_and_written():
    """[RED] SCHEMA_VERSION moves past the 87 the trade ledger took and is the version the
    booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 88
    assert a.db().get("v") == SCHEMA_VERSION


def test_rows_carry_the_clients_item_name_at_capture():
    """[RED] ADR 0337 R1: each row carries the name the client states at that moment, as
    display text beside the id: the merchant row's name for a buy, GetBuybackItemInfo's name
    for a buyback, the item-info name for a sale and for each junk row. An unreadable name is
    omitted and the row still lands."""
    a = _boot()
    a.merchant_show()
    a.set_money(10000)
    a.player_money()
    a.set_merchant_item(1, 4604, 25, stack_count=5, name="Forest Mushroom Cap")
    a.buy_merchant_item(1, 5)
    _move(a, -25, at=T0 + 1)
    a.set_buyback_item(12, 252022, "Galestrider Jerky", 11, 11)
    a.set_time(T0 + 2)
    a.buyback_item(12)
    _move(a, -11, at=T0 + 3)
    _stage_sale(a, 0, 1, 252032, 20, 30)
    a.set_item_info_modern(252032, "Mote of Dust")   # after staging, which names it generically
    a.set_time(T0 + 4)
    a.use_container_item(0, 1)
    _move(a, 600, at=T0 + 5)
    a.set_buyback_item(13, 133972, "", 7, 1)   # a blank name is unreadable: omitted
    a.set_time(T0 + 6)
    a.buyback_item(13)
    _move(a, -7, at=T0 + 7)
    names = [e.get("name") for e in a.vendor_ledger()]
    assert names == ["Forest Mushroom Cap", "Galestrider Jerky", "Mote of Dust", None]
    assert "name" not in a.vendor_ledger()[3]
    assert [e["itemId"] for e in a.vendor_ledger()] == [4604, 252022, 252032, 133972]
