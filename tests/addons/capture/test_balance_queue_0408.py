"""Host-side specs for ADR 0408: a gold change may settle a run of pending collections.

RED phase (red-phase agent, ADR 0139), authoring the ratified plan. ``q:onPlayerMoney()`` books,
after the window drop: (D1) the OLDEST live element whose amount equals the change, alone; else
(D2) the consecutive run (push order, live only, length >= 2) with the EARLIEST start whose signed
amounts sum to the change, SHORTEST at that start, every element booked in push order; else
nothing. At most one booking per event.

Tag legend: **[RED]** fails today because the run rule / version is missing. **[GUARD]** passes
today and must stay green.
"""
from __future__ import annotations

from tests.addons.capture.test_auction_ledger import _boot as _auction_boot
from tests.addons.capture.test_auction_sale_ledger import (SALE_MONEY, SELLER_INVOICE, _sale_mail,
                                                  _sellers, _stage_sales)
from tests.addons.capture.test_mail_cash_confirm_0404 import _cash_addon, _cash_mail
from tests.addons.capture.test_vendor_ledger import (T0, _boot as _vboot, _buy, _ledger, _move,
                                            _row, _sell)
from tests.wow_addon_harness import SCHEMA_VERSION, addon_dir, load_addon

T_AGATE = 1791781273


def _q(money=1000, at=T0, secret=False):
    """A fresh addon with the clock and balance set, one queue and an amount recorder."""
    a = load_addon()
    a.set_time(at)
    if secret:
        a.set_money_secret(True)
    else:
        a.set_money(money)
    booked = []
    q = a._ns.newBalanceQueue()
    return a, q, booked


def _book_amount(booked):
    return lambda e: booked.append(int(e.amount))


def _push(q, booked, *amounts, at=None, a=None):
    for i, amt in enumerate(amounts):
        q.push(q, amt, _book_amount(booked))


def _fire(a, q, money):
    a.set_money(money)
    q.onPlayerMoney(q)


# -- A. queue unit specs -------------------------------------------------------------------------

def test_run_books_coalesced_pair_in_push_order():
    """[RED] A1."""
    a, q, booked = _q(1000)
    _push(q, booked, 100, 200)
    _fire(a, q, 1300)
    assert booked == [100, 200]
    q.onPlayerMoney(q)
    assert booked == [100, 200]


def test_single_match_beats_an_earlier_run():
    """[RED] A2."""
    a, q, booked = _q(1000)
    _push(q, booked, 100, 200, 300)
    _fire(a, q, 1300)
    assert booked == [300]
    _fire(a, q, 1600)
    assert booked == [300, 100, 200]
    _fire(a, q, 1900)
    assert booked == [300, 100, 200]


def test_single_match_is_oldest_of_duplicates_one_per_event():
    """[RED] A3."""
    a, q, _ = _q(1000)
    ts = []
    for i in range(3):
        a.set_time(T0 + i)
        q.push(q, 50, lambda e: ts.append(int(e.ts)))
    a.set_time(T0 + 3)
    _fire(a, q, 1050)
    assert ts == [T0]
    _fire(a, q, 1100)
    assert ts == [T0, T0 + 1]
    _fire(a, q, 1150)
    assert ts == [T0, T0 + 1, T0 + 2]

    b = load_addon()
    b.set_time(T0)
    b.set_money(1000)
    q2 = b._ns.newBalanceQueue()
    ts2 = []
    q2.push(q2, 100, lambda e: ts2.append(int(e.ts)))
    b.set_time(T0 + 1)
    q2.push(q2, 100, lambda e: ts2.append(int(e.ts)))
    _fire(b, q2, 1200)
    assert ts2 == [T0, T0 + 1]


def test_earliest_start_run_wins_over_a_later_run():
    """[RED] A4."""
    a, q, booked = _q(0)
    _push(q, booked, 10, 50, 40, 20)
    _fire(a, q, 60)
    assert booked == [10, 50]
    _fire(a, q, 120)
    assert booked == [10, 50, 40, 20]


def test_shortest_run_at_the_earliest_start():
    """[RED] A5."""
    a, q, booked = _q(0)
    _push(q, booked, 30, 20, -20, 20)
    _fire(a, q, 50)
    assert booked == [30, 20]
    _fire(a, q, 30)
    assert booked == [30, 20, -20]


def test_earlier_longer_run_beats_later_shorter_run():
    """[RED] A6."""
    a, q, booked = _q(1000)
    _push(q, booked, 100, 100, 100, 200)
    _fire(a, q, 1300)
    assert booked == [100, 100, 100]
    _fire(a, q, 1500)
    assert booked == [100, 100, 100, 200]


def test_run_of_three_books_in_push_order_with_ts():
    """[RED] A7."""
    a, q, _ = _q(1000)
    got = []
    for i, amt in enumerate((10, 20, 30)):
        a.set_time(T0 + i)
        q.push(q, amt, lambda e: got.append((int(e.amount), int(e.ts))))
    a.set_time(T0 + 3)
    _fire(a, q, 1060)
    assert got == [(10, T0), (20, T0 + 1), (30, T0 + 2)]


def test_run_may_mix_signs():
    """[RED] A8."""
    a, q, booked = _q(1000)
    _push(q, booked, 500, -200, 100)
    _fire(a, q, 1400)
    assert booked == [500, -200, 100]
    _fire(a, q, 1900)
    assert booked == [500, -200, 100]

    b, q2, booked2 = _q(1000)
    _push(q2, booked2, -100, -200)
    _fire(b, q2, 700)
    assert booked2 == [-100, -200]


def test_stale_front_element_does_not_block_the_run_behind_it():
    """[RED] A9."""
    a, q, booked = _q(1000)
    q.push(q, 999, _book_amount(booked))
    a.set_time(T0 + 1)
    q.push(q, 100, _book_amount(booked))
    a.set_time(T0 + 2)
    q.push(q, 200, _book_amount(booked))
    a.set_time(T0 + 3)
    _fire(a, q, 1300)
    assert booked == [100, 200]
    _fire(a, q, 2299)
    assert booked == [100, 200, 999]


def test_expired_front_is_dropped_and_run_behind_it_books():
    """[RED] A10."""
    a, q, booked = _q(1000)
    q.push(q, 999, _book_amount(booked))
    a.set_time(T0 + 9)
    q.push(q, 100, _book_amount(booked))
    q.push(q, 200, _book_amount(booked))
    a.set_time(T0 + 11)
    _fire(a, q, 1300)
    assert booked == [100, 200]


def test_run_needing_an_expired_element_books_nothing():
    """[GUARD] A11."""
    a, q, booked = _q(1000)
    q.push(q, 100, _book_amount(booked))
    a.set_time(T0 + 8)
    q.push(q, 200, _book_amount(booked))
    a.set_time(T0 + 11)
    _fire(a, q, 1300)
    assert booked == []
    a.set_time(T0 + 12)
    _fire(a, q, 1500)
    assert booked == [200]


def test_run_window_inclusive_ten_seconds():
    """[RED] A12."""
    results = []
    for dt in (10, 11):
        a, q, booked = _q(1000)
        q.push(q, 100, _book_amount(booked))
        a.set_time(T0 + 1)
        q.push(q, 200, _book_amount(booked))
        a.set_time(T0 + dt)
        _fire(a, q, 1300)
        results.append(booked)
    assert results == [[100, 200], []]


def test_non_consecutive_subset_is_not_booked():
    """[RED] A13 (red: the final +130 run of all three is the missing rule)."""
    a, q, booked = _q(0)
    _push(q, booked, 10, 100, 20)
    _fire(a, q, 30)
    assert booked == []
    _fire(a, q, 160)
    assert booked == [10, 100, 20]


def test_change_matching_no_run_books_nothing_and_keeps_elements():
    """[RED] A14."""
    a, q, booked = _q(1000)
    _push(q, booked, 10, 20)
    _fire(a, q, 1031)
    assert booked == []
    _fire(a, q, 1061)
    assert booked == [10, 20]


def test_overshoot_prefix_does_not_book():
    """[RED] A15."""
    a, q, booked = _q(0)
    _push(q, booked, 10, 20, 30)
    _fire(a, q, 59)
    assert booked == []
    _fire(a, q, 119)
    assert booked == [10, 20, 30]


def test_one_run_per_event():
    """[RED] A16."""
    a, q, booked = _q(0)
    _push(q, booked, 10, 20, 10, 20)
    _fire(a, q, 30)
    assert booked == [10, 20]
    _fire(a, q, 60)
    assert booked == [10, 20, 10, 20]


def test_zero_change_books_nothing_even_when_a_run_sums_to_zero():
    """[GUARD] A17."""
    a, q, booked = _q(1000)
    _push(q, booked, 50, -50)
    q.onPlayerMoney(q)
    assert booked == []
    _fire(a, q, 1050)
    assert booked == [50]
    _fire(a, q, 1000)
    assert booked == [50, -50]


def test_zero_amount_elements_in_runs():
    """[RED] A18."""
    a, q, booked = _q(0)
    _push(q, booked, 0, 30)
    _fire(a, q, 30)
    assert booked == [30]

    b, q2, booked2 = _q(0)
    _push(q2, booked2, 0, 10, 20)
    _fire(b, q2, 30)
    assert booked2 == [0, 10, 20]


def test_unreadable_balance_books_nothing_then_run_books_when_readable():
    """[RED] A19."""
    a, q, booked = _q(1000)
    _push(q, booked, 30, 40)
    a.set_money_secret(True)
    q.onPlayerMoney(q)
    assert booked == []
    a.set_money_secret(False)
    _fire(a, q, 1070)
    assert booked == [30, 40]


def test_unreadable_baseline_at_push_books_nothing():
    """[RED] A20."""
    a, q, booked = _q(secret=True)
    _push(q, booked, 30, 40)
    a.set_money_secret(False)
    _fire(a, q, 70)
    assert booked == []
    _fire(a, q, 140)
    assert booked == [30, 40]


def test_empty_and_cleared_queue_event_is_a_noop():
    """[GUARD] A21."""
    a, q, booked = _q(0)
    _fire(a, q, 50)
    assert booked == []
    q1, q2 = a._ns.newBalanceQueue(), a._ns.newBalanceQueue()
    b1, b2 = [], []
    _push(q1, b1, 100, 200)
    _push(q2, b2, 100, 200)
    q1.clear(q1)
    a.set_money(350)
    q1.onPlayerMoney(q1)
    assert b1 == []


def test_queues_stay_independent_for_runs():
    """[RED] A21 (q2 half)."""
    a, q, _ = _q(0)
    q1, q2 = a._ns.newBalanceQueue(), a._ns.newBalanceQueue()
    b1, b2 = [], []
    _push(q1, b1, 100, 200)
    _push(q2, b2, 100, 200)
    q1.clear(q1)
    a.set_money(300)
    q1.onPlayerMoney(q1)
    q2.onPlayerMoney(q2)
    assert b1 == []
    assert b2 == [100, 200]


def test_element_without_book_in_a_run_does_not_crash():
    """[RED] A22."""
    a, q, booked = _q(0)
    q.push(q, 30, None)
    q.push(q, 40, _book_amount(booked))
    _fire(a, q, 70)
    assert booked == [40]
    _fire(a, q, 140)
    assert booked == [40]


def test_long_queue_of_equal_elements():
    """[RED] A23."""
    a, q, booked = _q(0)
    for _ in range(200):
        q.push(q, 1, _book_amount(booked))
    _fire(a, q, 150)
    assert len(booked) == 150
    _fire(a, q, 200)
    assert len(booked) == 200


def test_double_fire_after_run_books_nothing_more():
    """[RED] A24."""
    a, q, booked = _q(1000)
    _push(q, booked, 100, 200)
    _fire(a, q, 1300)
    assert booked == [100, 200]
    q.onPlayerMoney(q)
    assert booked == [100, 200]
    _push(q, booked, 40)
    _fire(a, q, 1340)
    assert booked == [100, 200, 40]


# -- B. VendorLedger integration -----------------------------------------------------------------

def _vendor_boot():
    a = _vboot()
    a.merchant_show()
    return a


def _three_sells(a):
    _sell(a, 0, 1, 2868, 1, 807, at=T0)
    _sell(a, 0, 2, 2868, 1, 807, at=T0 + 1)
    _sell(a, 0, 3, 2868, 1, 807, at=T0 + 2)


def _sale_rows(*offsets):
    return [_row(T0 + o, "sale", 2868, 1, 807) for o in offsets]


def test_vendor_three_fast_sells_one_coalesced_event_books_all_rows():
    """[RED] B1 (the measured 06:28 case)."""
    a = _vendor_boot()
    _three_sells(a)
    _move(a, +807, at=T0 + 3)
    _move(a, +1614, at=T0 + 3)
    assert _ledger(a) == _sale_rows(0, 1, 2)


def test_vendor_three_sells_one_event_of_the_full_sum():
    """[RED] B2."""
    a = _vendor_boot()
    _three_sells(a)
    _move(a, +2421, at=T0 + 3)
    assert _ledger(a) == _sale_rows(0, 1, 2)


def test_vendor_buy_and_sell_net_in_one_event():
    """[RED] B3."""
    a = _vendor_boot()
    _buy(a, at=T0)
    _sell(a, 0, 1, 2868, 1, 600, at=T0 + 1)
    _move(a, +575, at=T0 + 2)
    assert _ledger(a) == [_row(T0, "buy", 4604, 5, 25), _row(T0 + 1, "sale", 2868, 1, 600)]


def test_vendor_unrelated_gold_equal_to_run_sum_is_booked():
    """[RED] B4 (pins the ADR's documented negative)."""
    a = _vendor_boot()
    _sell(a, 0, 1, 2868, 1, 807, at=T0)
    _sell(a, 0, 2, 2868, 1, 807, at=T0 + 1)
    _move(a, +1614, at=T0 + 2)
    assert _ledger(a) == _sale_rows(0, 1)


def test_vendor_run_after_window_books_nothing():
    """[GUARD] B5."""
    a = _vendor_boot()
    _sell(a, 0, 1, 2868, 1, 807, at=T0)
    _sell(a, 0, 2, 2868, 1, 807, at=T0 + 1)
    _move(a, +1614, at=T0 + 12)
    assert _ledger(a) == []


def test_vendor_run_with_expired_front_books_nothing_then_single():
    """[GUARD] B6."""
    a = _vendor_boot()
    _sell(a, 0, 1, 2868, 1, 807, at=T0)
    _sell(a, 0, 2, 2868, 1, 807, at=T0 + 8)
    _move(a, +1614, at=T0 + 11)
    assert _ledger(a) == []
    _move(a, +807, at=T0 + 12)
    assert _ledger(a) == _sale_rows(8)


# -- C. mail cash leg integration ----------------------------------------------------------------

def test_open_all_two_cash_mails_coalesced_writes_both_receipts():
    """[RED] C2 (the measured #86 case)."""
    a = _cash_addon()
    a.set_money(493)
    a.set_inbox([_cash_mail(1278, "Auction successful: Moss Agate (2)"),
                 _cash_mail(101, "Auction successful: Malachite")])
    a.set_time(1000)
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    a.confirm_money(coalesce=True)
    assert a.get_money() == 1872
    assert [(e["subject"], e["money"], e["ts"]) for e in a.mail_money()] == [
        ("Auction successful: Moss Agate (2)", 1278, 1000),
        ("Auction successful: Malachite", 101, 1000)]
    a.change_money(0)
    assert len(a.mail_money()) == 2


def test_open_all_coalesced_seller_rows_ride_the_run():
    """[RED] C3."""
    a = _auction_boot()
    a.mail_show()
    a.set_money(493)
    inv2 = ("seller", "Malachite", "", 80, 1, 25, 4, 0, 0, 0, 1, False)
    _stage_sales(a, _sale_mail(SELLER_INVOICE, 1278, 30, "Auction successful: Moss Agate (2)"),
                 _sale_mail(inv2, 101, 30, "Auction successful: Malachite"))
    a.set_time(T0)
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    a.change_money(1379, at=T0 + 1)
    assert [e["money"] for e in a.mail_money()] == [1278, 101]
    assert len(_sellers(a)) == 2


def test_coalesced_receipts_with_stale_third_still_book_the_pair():
    """[RED] C4."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(777, "x"), _cash_mail(100, "y"), _cash_mail(200, "z")])
    a.take_inbox_money(1)
    a.set_time(1001)
    a.take_inbox_money(2)
    a.take_inbox_money(3)
    a.change_money(300, at=1002)
    assert [(e["money"], e["ts"]) for e in a.mail_money()] == [(100, 1001), (200, 1001)]
    a.change_money(777, at=1003)
    assert [(e["money"], e["ts"]) for e in a.mail_money()] == [
        (100, 1001), (200, 1001), (777, 1000)]


def test_mail_coalesced_rise_matching_no_run_writes_nothing():
    """[GUARD] C5."""
    a = _cash_addon()
    a.set_inbox([_cash_mail(100, "a"), _cash_mail(200, "b")])
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    a.change_money(150, at=1001)
    assert a.mail_money() == []
    a.change_money(100, at=1002)
    assert [e["subject"] for e in a.mail_money()] == ["a"]
    a.change_money(200, at=1003)
    assert [e["subject"] for e in a.mail_money()] == ["a", "b"]


def test_identical_same_burst_mails_still_arm_once():
    """[GUARD] C6."""
    a = _auction_boot()
    a.mail_show()
    _stage_sales(a, _sale_mail(), _sale_mail())
    a.set_time(T0)
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    a.change_money(2 * SALE_MONEY, at=T0 + 1)
    assert a.mail_money() == []
    assert _sellers(a) == []


# -- D. versioning -------------------------------------------------------------------------------

def test_schema_version_is_at_least_104_and_stamped_on_the_db():
    """[RED] D1v. A floor, not an exact pin: later ADRs bump the version (0415 to 105)."""
    assert SCHEMA_VERSION >= 104
    a = load_addon()
    a.login()
    assert int(a.db()["v"]) == SCHEMA_VERSION


def test_toc_minor_version_bumped():
    """[RED] D2v, AMENDED by this repository's ADR 0008 (the recorders left Capture): 4.17.0."""
    lines = (addon_dir() / "Ironledger_Capture.toc").read_text(encoding="utf-8").splitlines()
    assert [ln.strip() for ln in lines if ln.startswith("## Version:")] == ["## Version: 4.17.0"]
