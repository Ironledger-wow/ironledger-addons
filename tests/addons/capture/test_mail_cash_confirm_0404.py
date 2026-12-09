"""Host-side specs for ADR 0404, the cash leg: a cash mail collection is confirmed by what it
delivered (the balance rise), and the seller row is built on the confirmed cash collection.

RED phase (red-phase agent, ADR 0139), authoring the ratified plan. These drive the **real,
unmodified** addon through the mock WoW client (``wow_addon_harness``).

What ADR 0404 (D3, D4, D5, D7 and rulings R1, R4, R5) pins on the cash leg:
  * D3: the ``TakeInboxMoney`` AND ``AutoLootMailItem`` post-hooks arm a pending receipt when the
    header money is a positive whole number: the ``mailMoney`` row fields, ``daysLeft``,
    ``wasRead`` and the invoice read at the hook. The row is appended (stamped with the HOOK's
    ts) only when a ``PLAYER_MONEY`` rise equals the receipt's money, oldest first, one per event;
    a rise matching nothing books nothing and keeps the receipt; the baseline is refreshed at
    every ``PLAYER_MONEY``. ``MAIL_FAILED`` and ``MAIL_CLOSED`` touch nothing; logout and the 10 s
    window (inclusive) drop.
  * R1: a hook equal to a pending receipt, or to one booked with a hook ts no more than the
    window before it, arms nothing (fields: sender, money, subject, cod, daysLeft, the invoice;
    never ts, wasRead or the mail index).
  * R5: ``ns.RegisterMailMoneyCollected(fn)`` callbacks get ``{index, ts, sender, money, subject,
    cod, daysLeft, wasRead, invoice}`` after the append, under the 0399 R3 rules.
  * D4: the AuctionLedger sales queue is gone; the ``seller`` row is built by a money-collected
    callback from a receipt whose invoice is ``"seller"`` (0389's field rules and readability
    gates unchanged, ts = the hook's), gated by Journalator at the callback. The cash leg itself
    is NOT ledger-gated.

Tag legend: **[RED]** fails today because the feature is missing (the receipt is written at the
hook, the callback seam is nil, ``AuctionLedger.lua`` still owns a sales queue). **[GUARD]** passes
today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_auction_ledger import AH, T0, _boot
from tests.addons.capture.test_auction_sale_ledger import (SALE_MONEY, _armed_sale, _empty,
                                                  _sale_mail, _seller_row, _sellers, _stage_sale,
                                                  _stage_sales, _then_healthy_sale_lands_alone)
from tests.wow_addon_harness import addon_dir, load_addon

SELLER_INV_CC = ["seller", "Crawler Claw", "", 45, 3, 99, 2, 0, 0, 0, 3, False]
T_AGATE = 1791781273

COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}


def _cash_addon(**kw):
    """A Forever boot with the invoice reader, a balance of 1000 and the clock
    at 1000."""
    a = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",), **kw)
    a.set_money(1000)
    a.set_time(1000)
    return a


def _cash_mail(money, subject="s", sender=AH, **kw):
    return dict({"sender": sender, "subject": subject, "money": money, "items": [],
                 "days_left": 30.0}, **kw)


def _receipt_row(ts, money, subject, sender=AH, days_left=30.0, was_read=None):
    row = {"ts": ts, "sender": sender, "money": money, "subject": subject, "cod": 0,
           "daysLeft": days_left}
    if was_read is not None:
        row["wasRead"] = was_read
    return row


# -- D3: arm at the hook, book on the exact rise -----------------------------------------------------

def test_cash_hook_arms_only_and_books_on_exact_rise_with_hook_ts():
    """[RED] D3: the measured 142c sale receipt collected by TakeInboxMoney at C writes NOTHING at
    the hook; rises of +141, +1, +143 and a fall of -142 book nothing; the exact +142 books one
    row stamped with the hook's ts (C), whole header, nil wasRead omitted. A staged wasRead True
    is stored."""
    a = _cash_addon()
    a.set_money(517)
    a.set_inbox([_cash_mail(142, "Auction successful: Crawler Claw (3)")])
    a.set_inbox_invoice(1, SELLER_INV_CC)
    a.set_time(3000)
    a.take_inbox_money(1)
    assert a.mail_money() == []
    for delta, at in ((141, 3001), (1, 3002), (143, 3003), (-142, 3004)):
        a.change_money(delta, at=at)
        assert a.mail_money() == []
    a.change_money(142, at=3005)
    assert a.mail_money() == [_receipt_row(3000, 142, "Auction successful: Crawler Claw (3)")]

    b = _cash_addon()
    b.set_inbox([_cash_mail(300, "paid", was_read=True)])
    b.set_time(2000)
    b.take_inbox_money(1)
    assert b.mail_money() == []
    b.change_money(300, at=2001)
    assert b.mail_money() == [_receipt_row(2000, 300, "paid", was_read=True)]


def test_rise_of_another_size_books_nothing_then_the_exact_rise_books_once():
    """[RED] D3/D5: matching is by the EXACT per-event rise against a baseline refreshed at every
    PLAYER_MONEY (never cumulative, never fixed at arm time): +49999 then +50000 books the 50000
    receipt once; +7, +94 (cumulatively 101) never book a 101 receipt and a fall of 101 never
    books it, the exact +101 does."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(50000, "big")])
    a.take_inbox_money(1)
    a.change_money(49999, at=1001)
    assert a.mail_money() == []
    a.change_money(50000, at=1002)
    assert [e["money"] for e in a.mail_money()] == [50000]
    a.change_money(50000, at=1003)
    assert [e["money"] for e in a.mail_money()] == [50000]

    b = _cash_addon()
    b.set_inbox([_cash_mail(101, "small")])
    b.take_inbox_money(1)
    b.change_money(7, at=1001)
    b.change_money(94, at=1002)
    b.change_money(-101, at=1003)
    assert b.mail_money() == []
    b.change_money(101, at=1004)
    assert [e["money"] for e in b.mail_money()] == [101]


def test_2201_open_all_cash_batch_books_two_receipts_not_three():
    """[RED] The measured Cabbage Supreme 22:01 batch (issue #85) replayed: Moss Agate (2) 1278c,
    Malachite 101c and an expired Malachite, every mail hooked by AutoLootMailItem twice (the
    walk restarts a second later), balance 493 to 1872 in two PLAYER_MONEY events and the
    Malachite landing in the bags. Two receipts (not three, no phantom 101c), one expiry, two
    seller rows."""
    a = _boot()
    a.mail_show()
    a.set_money(493)
    sale1 = ("seller", "Moss Agate", "", 1200, 2, 150, 72, 0, 0, 0, 2, False)
    sale2 = ("seller", "Malachite", "", 80, 1, 25, 4, 0, 0, 0, 1, False)
    _stage_sales(a,
                 _sale_mail(sale1, 1278, 30, "Auction successful: Moss Agate (2)"),
                 _sale_mail(sale2, 101, 30, "Auction successful: Malachite"),
                 {"sender": AH, "subject": "Auction expired: Malachite", "items": [
                     {"item_id": 774, "name": "Malachite", "qty": 1}],
                  "days_left": 29.99818229675293, "was_returned": False, "_invoice": None})
    a.set_time(T_AGATE)
    for i in (1, 2, 3):
        a.auto_loot_mail(i)
    a.set_time(T_AGATE + 1)
    for i in (1, 2, 3):
        a.auto_loot_mail(i)
    assert a.mail_money() == []
    a.change_money(1278, at=T_AGATE + 2)
    a.change_money(101, at=T_AGATE + 2)
    a.deliver_item(774, 1, "Malachite")
    assert [(e["money"], e["ts"]) for e in a.mail_money()] == [(1278, T_AGATE), (101, T_AGATE)]
    mr = a.mail_received()
    assert [(e["ts"], e["qty"], e["daysLeft"]) for e in mr] == [(T_AGATE, 1, 29.99818229675293)]
    assert [e["kind"] for e in a.auction_ledger()] == ["seller", "seller", "expired"]
    assert a.auction_ledger()[2]["ts"] == T_AGATE
    assert a.get_money() == 1872

    b = _cash_addon()
    b.set_money(493)
    b.set_inbox([_cash_mail(1278, "Auction successful: Moss Agate (2)"),
                 _cash_mail(101, "Auction successful: Malachite"),
                 _cash_mail(101, "Auction successful: Malachite")])
    b.set_time(T_AGATE)
    for i in (1, 2, 3):
        b.take_inbox_money(i)
    b.set_time(T_AGATE + 1)
    b.take_inbox_money(2)
    b.change_money(1278, at=T_AGATE + 2)
    b.change_money(101, at=T_AGATE + 3)
    b.change_money(101, at=T_AGATE + 4)
    assert [(e["money"], e["ts"]) for e in b.mail_money()] == [(1278, T_AGATE), (101, T_AGATE)]


def test_auto_loot_arms_cash_leg_and_both_hooks_on_one_mail_arm_once():
    """[RED] D3: the shift-click path (AutoLootMailItem) arms a receipt for the first time; one
    mail reached by both TakeInboxMoney and AutoLootMailItem arms ONCE; a money-0 mail arms
    nothing. A mail with an attachment and money arms both legs, which settle independently in
    either order."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(300, "s1"), _cash_mail(0, "s2", sender="Guildie")])
    a.auto_loot_mail(1)
    a.take_inbox_money(1)
    a.auto_loot_mail(2)
    a.take_inbox_money(2)
    assert a.mail_money() == []
    a.change_money(300, at=1001)
    assert a.mail_money() == [_receipt_row(1000, 300, "s1")]
    a.change_money(300, at=1002)
    assert len(a.mail_money()) == 1

    b = _cash_addon()
    b.set_inbox([dict(_cash_mail(500, "m"), items=[dict(COPPER)])])
    b.set_time(200)
    b.auto_loot_mail(1)
    b.change_money(500, at=201)
    assert [e["money"] for e in b.mail_money()] == [500]
    assert b.mail_received() == []
    b.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in b.mail_received()] == [200]

    c = _cash_addon()
    c.set_inbox([dict(_cash_mail(500, "m"), items=[dict(COPPER)])])
    c.set_time(200)
    c.auto_loot_mail(1)
    c.deliver_item(2770, 8, "Copper Ore")
    assert c.mail_money() == []
    c.change_money(500, at=201)
    assert [e["money"] for e in c.mail_money()] == [500]
    assert [e["ts"] for e in c.mail_received()] == [200]


def test_two_distinct_equal_amount_receipts_book_one_per_rise_oldest_first():
    """[RED] D3/D5: two distinct receipts of the same money (different subjects) arm two entries;
    each rise books ONE, oldest first; a third rise books nothing."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(300, "a"), _cash_mail(300, "b")])
    a.take_inbox_money(1)
    a.set_time(1001)
    a.take_inbox_money(2)
    assert a.mail_money() == []
    a.change_money(300, at=1002)
    assert [(e["subject"], e["ts"]) for e in a.mail_money()] == [("a", 1000)]
    a.change_money(300, at=1003)
    assert [(e["subject"], e["ts"]) for e in a.mail_money()] == [("a", 1000), ("b", 1001)]
    a.change_money(300, at=1004)
    assert len(a.mail_money()) == 2


def test_out_of_order_receipt_matched_by_amount_not_position():
    """[RED] D5: the queue books the oldest element whose amount EQUALS the change, not the head:
    +500 books the second receipt first. Three receipts (500, 300, 500) book B, A, C in rise
    order, each stamped with its own hook ts."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(300, "a"), _cash_mail(500, "b")])
    a.take_inbox_money(1)
    a.set_time(1001)
    a.take_inbox_money(2)
    a.change_money(500, at=1002)
    a.change_money(300, at=1003)
    assert [(e["subject"], e["ts"]) for e in a.mail_money()] == [("b", 1001), ("a", 1000)]

    b = _cash_addon()
    b.set_money(10000)
    b.set_inbox([_cash_mail(500, "A"), _cash_mail(300, "B"), _cash_mail(500, "C")])
    for i, t in enumerate((1000, 1001, 1002), start=1):
        b.set_time(t)
        b.take_inbox_money(i)
    b.change_money(300, at=1003)
    b.change_money(500, at=1004)
    b.change_money(500, at=1005)
    assert [(e["subject"], e["ts"]) for e in b.mail_money()] == [
        ("B", 1001), ("A", 1000), ("C", 1002)]


def test_identical_real_sales_within_the_window_arm_once_the_documented_floor():
    """[RED] R1 floor: two distinct sale mails identical in every compared field and invoice
    (beta receipts all read a countdown of exactly 30) hooked in one burst arm ONCE, so the
    second real sale is unrecorded (cash row and seller row); the same mail hooked after the
    window books again."""
    a = _boot()
    a.mail_show()
    _stage_sales(a, _sale_mail(), _sale_mail())
    a.set_time(T0)
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    a.change_money(SALE_MONEY, at=T0 + 1)
    a.change_money(SALE_MONEY, at=T0 + 2)
    assert len(a.mail_money()) == 1
    assert len(_sellers(a)) == 1

    a.set_time(T0 + 11)
    a.take_inbox_money(2)
    a.change_money(SALE_MONEY, at=T0 + 12)
    assert len(a.mail_money()) == 2
    assert len(_sellers(a)) == 2


def test_coalesced_rise_books_both_in_push_order_0408():
    """[RED] ADR 0408 D2: two takes whose rises the client folds into ONE PLAYER_MONEY are booked
    together, in push order, by the run rule (the exact rise equals the two receipts' sum); a later
    unrelated rise books nothing more."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(100, "a"), _cash_mail(200, "b")])
    a.take_inbox_money(1)
    a.set_time(1001)
    a.take_inbox_money(2)
    a.confirm_money(coalesce=True)
    assert a.get_money() == 1300
    assert [(e["subject"], e["ts"]) for e in a.mail_money()] == [("a", 1000), ("b", 1001)]
    a.change_money(100, at=1002)
    assert len(a.mail_money()) == 2


def test_cash_window_inclusive_close_and_failed_touch_nothing_logout_drops():
    """[RED] D3/D7: a receipt books at hook+10 and is dropped at hook+11; MAIL_CLOSED, MAIL_FAILED
    (both forms) and CLOSE_INBOX_ITEM drop nothing; PLAYER_LOGOUT drops."""
    def armed():
        x = _cash_addon()
        x.set_inbox([_cash_mail(300, "s")])
        x.take_inbox_money(1)
        return x

    a = armed()
    a.change_money(300, at=1010)
    assert [e["ts"] for e in a.mail_money()] == [1000]

    b = armed()
    b.change_money(300, at=1011)
    b.change_money(300, at=1012)
    assert b.mail_money() == []

    c = armed()
    c.mail_failed_item(2770)
    c.mail_failed()
    c.mail_closed()
    c.fire("CLOSE_INBOX_ITEM", 1)
    c.change_money(300, at=1005)
    assert [e["ts"] for e in c.mail_money()] == [1000]

    d = armed()
    d.fire("PLAYER_LOGOUT")
    d.change_money(300, at=1002)
    assert d.mail_money() == []


def test_baseline_refreshes_on_unrelated_balance_changes_before_the_cash_arrives():
    """[RED] D5: the baseline is refreshed at every PLAYER_MONEY, so an intervening spend does not
    poison the later rise (a baseline fixed at the hook would see 250, not 300). An unrelated
    +300 BEFORE the hook does not pollute the baseline read at the hook either."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(300, "s")])
    a.take_inbox_money(1)
    assert a.mail_money() == []
    a.change_money(-50, at=1001)
    assert a.mail_money() == []
    a.change_money(300, at=1002)
    assert [(e["money"], e["ts"]) for e in a.mail_money()] == [(300, 1000)]

    b = _cash_addon()
    b.change_money(300, at=900)
    b.set_inbox([_cash_mail(142, "s")])
    b.set_time(1000)
    b.take_inbox_money(1)
    assert b.mail_money() == []
    b.change_money(142, at=1001)
    assert [(e["money"], e["ts"]) for e in b.mail_money()] == [(142, 1000)]


def test_cash_gates_nonpositive_nil_secret_arm_nothing_and_unreadable_balance_books_nothing():
    """[RED] D3/D5: header money 0, negative, nil or secret arms nothing (a zero change books
    nothing); with an unreadable balance at a PLAYER_MONEY nothing books and nothing raises, and
    the next healthy exact rise books the still-pending receipt."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(0, "zero"), _cash_mail(-5, "neg"), _cash_mail(None, "nil"),
                 _cash_mail("secret", "secret"), _cash_mail(142, "real")])
    for i in range(1, 5):
        a.take_inbox_money(i)
    a.change_money(0, at=1001)
    a.change_money(142, at=1002)
    assert a.mail_money() == []
    a.change_money(-142, at=1003)

    b = _cash_addon()
    b.set_inbox([_cash_mail(142, "real")])
    b.take_inbox_money(1)
    b.set_money_secret(True)
    b.fire("PLAYER_MONEY")
    assert b.mail_money() == []
    b.set_money_secret(False)
    b.change_money(142, at=1003)
    assert [(e["money"], e["ts"]) for e in b.mail_money()] == [(142, 1000)]


def test_mail_money_callback_contract_order_isolation_after_append():
    """[RED] D3/R5 under the 0399 R3 rules: ``ns.RegisterMailMoneyCollected`` callbacks run in
    registration order, a function registered twice runs once, a raising callback neither drops
    the row nor stops the later ones, a late registration runs, a non-function is ignored, each
    runs once AFTER the append with the hook-time receipt, and nothing fires on arm, a
    non-matching rise or a repeated PLAYER_MONEY."""
    a = _cash_addon()
    for name, boom in (("a", False), ("b", False), ("a", False), ("c", True), ("d", False)):
        a.register_mail_money_collected(name, raise_error=boom)
    a.set_money(517)
    a.set_inbox([_cash_mail(142, "Auction successful: Crawler Claw (3)")])
    a.set_inbox_invoice(1, SELLER_INV_CC)
    a.set_time(1000)
    a.take_inbox_money(1)
    a.take_inbox_money(1)
    a.register_mail_money_collected("e")
    a._ns.RegisterMailMoneyCollected(None)
    a._ns.RegisterMailMoneyCollected(42)
    names = ["a", "b", "c", "d", "e"]
    a.change_money(141, at=1001)
    assert all(a.mail_money_collected_calls(n) == [] for n in names)
    a.set_money(517 + 141 + 142)
    a.fire("PLAYER_MONEY")
    a.fire("PLAYER_MONEY")
    calls = {n: a.mail_money_collected_calls(n) for n in names}
    assert {n: len(v) for n, v in calls.items()} == {n: 1 for n in names}
    seqs = [calls[n][0]["seq"] for n in names]
    assert seqs == sorted(seqs)
    r = calls["a"][0]["record"]
    assert r["ts"] == 1000
    assert r["sender"] == AH
    assert r["money"] == 142
    assert r["subject"] == "Auction successful: Crawler Claw (3)"
    assert r["cod"] == 0
    assert r["daysLeft"] == 30.0
    assert r["invoice"] == SELLER_INV_CC
    assert calls["a"][0]["mailMoneyLen"] == 1
    assert len(a.mail_money()) == 1


def test_cash_ring_cap_and_facet_disjointness():
    """[RED] The 1000-entry ``mailMoney`` ring cap with front eviction holds for balance-booked
    receipts (distinct money per iteration), and the item and cash facets stay disjoint: an item
    collection writes only ``mailReceived``, a cash collection only ``mailMoney``."""
    a = _cash_addon()
    for i in range(1, 1002):
        a.set_time(1000 + i)
        a.set_inbox([_cash_mail(100 + i, "s")])
        a.take_inbox_money(1)
        a.change_money(100 + i)
    mm = a.mail_money()
    assert len(mm) == 1000
    assert (mm[0]["ts"], mm[-1]["ts"]) == (1002, 2001)

    b = _cash_addon()
    b.set_inbox([{"sender": "Alt", "money": 0, "items": [COPPER]},
                 _cash_mail(50000, "Auction successful: Widget")])
    b.take_inbox_item(1, 1)
    b.take_inbox_money(2)
    assert b.mail_money() == []
    b.confirm_collected(1, 1)
    b.confirm_money(2)
    assert [e["itemId"] for e in b.mail_received()] == [2770]
    assert [e["money"] for e in b.mail_money()] == [50000]


# -- D4: the seller row rides the confirmed collection --------------------------------------------

def test_seller_row_built_on_confirmed_cash_collection_with_hook_ts_and_no_second_queue():
    """[RED] D4: the measured Crawler Claw sale collected by AutoLootMailItem at C books the
    ``mailMoney`` row AND the seller row on the SAME PLAYER_MONEY, both stamped C; nothing is
    written at the hook; a second +142 books neither again (no second queue exists); the
    AuctionLedger sales queue is gone from the addon source."""
    c = T0 + 3 * 86400
    a = _boot()
    a.set_money(517)
    a.mail_show()
    _stage_sale(a)
    a.set_time(c)
    a.auto_loot_mail(1)
    assert a.mail_money() == []
    a.change_money(SALE_MONEY, at=c + 1)
    a.change_money(SALE_MONEY, at=c + 2)
    assert a.auction_ledger() == [_seller_row(c)]
    assert [(e["money"], e["ts"]) for e in a.mail_money()] == [(SALE_MONEY, c)]

    text = (addon_dir() / "AuctionLedger.lua").read_text()
    assert "armSale" not in text
    assert "RegisterMailMoneyCollected" in text


@pytest.mark.parametrize("case", ["buyer_type", "no_invoice", "nil_total", "zero_count",
                                  "nil_deposit", "negative_cut", "nil_countdown"])
def test_receipts_failing_seller_gates_still_book_mail_money_without_a_seller_row(case):
    """[RED] D4: a receipt failing 0389's readability gates (non-seller invoice, no invoice, an
    unreadable total, count, deposit or cut, a nil countdown) still books its ``mailMoney`` row on the exact rise (the cash is real income) and
    writes no seller row; a healthy sale afterwards lands alone with exactly one seller row."""
    tail = SELLER_INV_CC[1:]
    invoices = {
        "buyer_type": ("buyer",) + tuple(tail),
        "no_invoice": None,
        "nil_total": ("seller", "Crawler Claw", "", None, 3, 99, 2, 0, 0, 0, 3, False),
        "zero_count": ("seller", "Crawler Claw", "", 45, 3, 99, 2, 0, 0, 0, 0, False),
        "nil_deposit": ("seller", "Crawler Claw", "", 45, 3, None, 2, 0, 0, 0, 3, False),
        "negative_cut": ("seller", "Crawler Claw", "", 45, 3, 99, -2, 0, 0, 0, 3, False),
    }
    kw = {}
    if case in invoices:
        kw["invoice"] = invoices[case]
    if case == "nil_countdown":
        kw["days_left"] = None
    a = _boot()
    a.mail_show()
    _stage_sale(a, **kw)
    a.set_time(T0)
    a.auto_loot_mail(1)
    assert a.mail_money() == []
    a.change_money(SALE_MONEY, at=T0 + 1)
    assert len(a.mail_money()) == 1
    assert a.mail_money()[0]["money"] == SALE_MONEY
    assert _empty(a)
    _then_healthy_sale_lands_alone(a)


def test_seller_not_dropped_by_mail_failed_reverses_0389():
    """[RED] D3/D4: MAIL_FAILED (both forms) no longer drops a pending sale, so the exact rise
    afterwards books the seller row and the receipt (reversing 0389's drop); PLAYER_LOGOUT still
    drops it."""
    for drop in (lambda x: x.mail_failed(), lambda x: x.mail_failed_item(134939)):
        a = _armed_sale()
        drop(a)
        a.change_money(SALE_MONEY, at=T0 + 1)
        assert a.auction_ledger() == [_seller_row(T0)]
        assert len(a.mail_money()) == 1

    b = _armed_sale()
    b.logout()
    b.change_money(SALE_MONEY, at=T0 + 1)
    assert _empty(b)
    assert b.mail_money() == []
