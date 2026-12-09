"""ADR 0389 -- the first-party auction SALE ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture's first-party auction ledger (ADR 0337, `addons/Ironledger_Capture/AuctionLedger.lua`)
gains two row kinds in its one `["auctionLedger"]` ring (cap 500): the client's sale notification
(D1) and the seller invoice read when a sale mail's money is collected (D2, D3). Specs drive the
REAL addon through `tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (`forever_beta_1.60.1.69977_ledger_pass.json`, `seller_invoice`): the "Auction
successful: Crawler Claw (3)" mail carries money 142, daysLeft 30 and no attachment; its invoice
reads `"seller", "Crawler Claw", "", 45, 3, 99, 2, 0, 0, 0, 3, false` (45 - 2 + 99 = 142, the
header's money and the PLAYER_MONEY change, 517 -> 659); it was collected by AutoLootMailItem. The
sale itself was announced as AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION(4, 'Crawler Claw', 5497906).

Ratified interface (plan, binding):
  * D1: AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION(notification, text, auctionID) with
    notification == 4 and a whole positive auctionID appends exactly `{kind="sold", ts=time(),
    auctionId}`; the text is never stored; anything else appends nothing.
  * D2: the TakeInboxMoney and AutoLootMailItem post-hooks read GetInboxHeaderInfo(index) (money
    5th, daysLeft 7th) and GetInboxInvoiceInfo(index) positionally, and arm a pending sale iff
    invoice[1] == "seller", header money whole > 0, total (4th) and count (11th) whole > 0,
    deposit (6th) and cut (7th) whole >= 0, and daysLeft readable. R1: a hook whose (index,
    money, daysLeft, invoice) equals a pending entry's arms nothing more.
  * Confirm: at PLAYER_MONEY pending older than 10 s is dropped, then the OLDEST pending whose
    money equals this event's balance rise (per-event delta, baseline read when the first pending
    is queued and refreshed at each PLAYER_MONEY) is booked; a change matching nothing books
    nothing and leaves the queue. PLAYER_LOGOUT empties the queue (ADR 0404 D3: MAIL_FAILED no
    longer does, the balance rise is the confirmation). R2: MAIL_CLOSED and CLOSE_INBOX_ITEM do NOT.
  * Booked row: `{kind="seller", ts=<hook ts>, daysLeft, name?, qty, total, deposit, cut,
    counterparty?}` (counterparty omitted when nil or "").
  * The `auctionLedger` facet requires TakeInboxMoney, AutoLootMailItem, GetInboxHeaderInfo and
    event:AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION. SCHEMA_VERSION >= 96.

Every `[RED]` fails today because the sale capture does not exist; every `[GUARD]` passes today and
must stay green once it lands.
"""
from __future__ import annotations

from tests.addons.capture.test_auction_ledger import (AH, SELLER_INVOICE, T0, _boot, _created, _ledger,
                                             _move, _post_commodity, _refresh,
                                             _stage_commodity_purchase, _take)
from tests.wow_addon_harness import SCHEMA_VERSION, load_client_profile

SALE_MONEY = 142        # 45 - 2 + 99
SALE_SUBJECT = "Auction successful: Crawler Claw (3)"
NOTIFY = "AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION"
HG_DAYS = 29.99929428100586


# -- helpers -------------------------------------------------------------------

def _sale_mail(invoice=SELLER_INVOICE, money=SALE_MONEY, days_left=30.0, subject=SALE_SUBJECT):
    """One sale mail: money and NO attachment; `money=None` / `days_left=None` stage a nil."""
    return {"sender": AH, "subject": subject, "money": money, "days_left": days_left,
            "items": [], "_invoice": invoice}


def _stage_sales(a, *mails):
    """Stage the inbox with the given sale mails (index 1 first) and each one's invoice."""
    a.set_inbox([{k: v for k, v in m.items() if k != "_invoice"} for m in mails])
    for i, m in enumerate(mails, start=1):
        a.set_inbox_invoice(i, m["_invoice"])


def _stage_sale(a, **kw):
    _stage_sales(a, _sale_mail(**kw))


def _seller_row(ts, name="Crawler Claw", qty=3, total=45, deposit=99, cut=2, days_left=30.0,
                counterparty=None):
    row = {"kind": "seller", "ts": ts, "daysLeft": days_left, "qty": qty, "total": total,
           "deposit": deposit, "cut": cut}
    if name is not None:
        row["name"] = name
    if counterparty is not None:
        row["counterparty"] = counterparty
    return row


def _sellers(a):
    return [e for e in a.auction_ledger() if e["kind"] == "seller"]


def _sold(a, auction_id=5497906, notification=4, text="Crawler Claw", at=None):
    if at is not None:
        a.set_time(at)
    a.auction_notification(notification, text, auction_id)


def _armed_sale(collect="auto_loot", **kw):
    """A booted addon with the measured sale mail staged and collected at T0 (nothing booked)."""
    a = _boot()
    a.mail_show()
    _stage_sale(a, **kw)
    a.set_time(T0)
    if collect == "auto_loot":
        a.auto_loot_mail(1)
    else:
        a.take_inbox_money(1)
    return a


def _empty(a):
    return a.auction_ledger() == [] and "auctionLedger" not in a.char()


def _then_healthy_sale_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the rejected input a fresh measured sale, hooked
    and confirmed by its exact rise, books exactly ONE seller row (and the earlier input left
    nothing behind, armed or written)."""
    a.set_time(T0 + 5000)
    a.set_money(900000)
    a.player_money()
    a.mail_show()
    _stage_sale(a)
    a.set_time(T0 + 5002)
    a.auto_loot_mail(1)
    _move(a, +SALE_MONEY, at=T0 + 5003)
    assert a.auction_ledger() == [_seller_row(T0 + 5002)]


# -- D1: the sale notification -----------------------------------------------------------------

def test_sold_notification_appends_exact_sold_row():
    """[RED] D1: the measured AuctionSold notification (4, 'Crawler Claw', 5497906) appends exactly
    {kind='sold', ts, auctionId}: no name, no text, no item id."""
    a = _boot()
    _sold(a, 5497906, 4, "Your auction of Crawler Claw has sold.", at=T0 + 7)
    assert a.auction_ledger() == [{"kind": "sold", "ts": T0 + 7, "auctionId": 5497906}]
    assert set(a.auction_ledger()[0]) == {"kind", "ts", "auctionId"}


def test_other_notification_types_append_nothing():
    """[RED] D1: only the whole number 4 is a sale. The measured types 1 ('' 11302748) and 2
    ('Hunting Gloves' 5490764), every other type, a fractional, string or nil type append nothing
    and write no section; the control type-4 event afterwards appends one sold row."""
    a = _boot()
    _sold(a, 11302748, 1, "")
    _sold(a, 5490764, 2, "Hunting Gloves")
    for n in (0, 3, 5, 6, 7, 99, -1, 4.5, "4", None):
        _sold(a, 5497906, n, "t")
    assert _empty(a)
    _sold(a, 5497906, 4, "Crawler Claw", at=T0 + 1)
    assert a.auction_ledger() == [{"kind": "sold", "ts": T0 + 1, "auctionId": 5497906}]


def test_sold_requires_whole_positive_auction_id():
    """[RED] D1: a type-4 event whose auction id is nil, 0, negative, fractional, a string or
    secret appends nothing, never raises and leaks no secret; a whole id afterwards appends."""
    a = _boot()
    for bad in (None, 0, -5, 5497906.5, "5497906", "secret"):
        _sold(a, bad)
    assert _empty(a)
    assert "__secret__" not in a.saved_variables_text()
    _sold(a, 7, at=T0 + 1)
    assert a.auction_ledger() == [{"kind": "sold", "ts": T0 + 1, "auctionId": 7}]


def test_sold_text_is_irrelevant_even_when_nil_or_secret():
    """[RED] D1: the row depends on the type and the id only: a nil or secret text still appends,
    with no extra key and no secret in SavedVariables."""
    a = _boot()
    _sold(a, 11, 4, None, at=T0)
    _sold(a, 12, 4, "secret", at=T0 + 1)
    assert a.auction_ledger() == [{"kind": "sold", "ts": T0, "auctionId": 11},
                                  {"kind": "sold", "ts": T0 + 1, "auctionId": 12}]
    assert "__secret__" not in a.saved_variables_text()


def test_post_sold_and_seller_share_one_ring_in_event_order():
    """[RED] D1/D3: the posting, its sale notification and the collected sale share the one ring
    in the order the events were handled."""
    a = _boot()
    _post_commodity(a, 2675, 3, 15, at=T0)
    _created(a, 5497906, at=T0 + 1)
    _move(a, -100, at=T0 + 2)
    _sold(a, 5497906, at=T0 + 3600)
    a.mail_show()
    _stage_sale(a)
    a.set_time(T0 + 7200)
    a.auto_loot_mail(1)
    _move(a, +SALE_MONEY, at=T0 + 7201)
    rows = a.auction_ledger()
    assert [e["kind"] for e in rows] == ["post", "sold", "seller"]
    assert [e["ts"] for e in rows] == [T0, T0 + 3600, T0 + 7200]


def test_sold_and_seller_rows_share_the_500_ring_cap():
    """[RED] R10: 501 sold notifications leave 500 rows, the first evicted. 499 sold, one sale and
    one more sold leave 500 rows, the oldest sold evicted and the last two kinds seller, sold."""
    a = _boot()
    for i in range(1, 502):
        _sold(a, i, at=T0 + i)
    rows = a.auction_ledger()
    assert len(rows) == 500
    assert rows[0]["auctionId"] == 2 and rows[-1]["auctionId"] == 501

    b = _boot()
    for i in range(1, 500):
        _sold(b, i, at=T0 + i)
    b.mail_show()
    _stage_sale(b)
    b.set_time(T0 + 1000)
    b.auto_loot_mail(1)
    _move(b, +SALE_MONEY, at=T0 + 1001)
    _sold(b, 500, at=T0 + 1002)
    rows = b.auction_ledger()
    assert len(rows) == 500
    assert rows[0] == {"kind": "sold", "ts": T0 + 2, "auctionId": 2}
    assert [e["kind"] for e in rows[-2:]] == ["seller", "sold"]


# -- D2/D3: the seller invoice, read at the collection, booked at the exact rise ----------------

def test_measured_sale_via_auto_loot_books_one_seller_row_at_hook_time():
    """[RED] D2/D3: the measured Crawler Claw sale mail collected by AutoLootMailItem at C, with
    the balance rising 517 -> 659 at C+1, books ONE seller row stamped at the hook (C, not C+1)
    from the invoice's positions 2/4/6/7/11 and the header's countdown; the empty counterparty is
    omitted, and no buyer row is written."""
    c = T0 + 3 * 86400
    a = _boot()
    a.set_money(517)
    a.mail_show()
    _stage_sale(a)
    a.set_time(c)
    a.auto_loot_mail(1)
    _move(a, +SALE_MONEY, at=c + 1)
    a.flush_timers()
    assert a.g.MOCK.money == 659
    assert a.auction_ledger() == [{"kind": "seller", "ts": c, "daysLeft": 30.0,
                                   "name": "Crawler Claw", "qty": 3, "total": 45, "deposit": 99,
                                   "cut": 2}]
    assert "counterparty" not in a.auction_ledger()[0]


def test_take_inbox_money_books_the_same_row_and_no_rise_books_nothing():
    """[RED] D2: the Open All / coin-button path (TakeInboxMoney) books the identical row. A
    TakeInboxMoney followed by a PLAYER_MONEY with no balance change books nothing."""
    a = _armed_sale("take")
    _move(a, +SALE_MONEY, at=T0 + 1)
    assert a.auction_ledger() == [_seller_row(T0)]

    b = _armed_sale("take")
    b.set_time(T0 + 1)
    b.player_money()
    assert _empty(b)


def test_nothing_written_before_the_rise_and_hook_data_survives_inbox_change():
    """[RED] D2: nothing at the hook, a flush, or a PLAYER_MONEY with an unchanged balance; the
    mail leaving the inbox (MAIL_INBOX_UPDATE) writes nothing either; the exact rise afterwards
    books the row from the data read at the hook."""
    a = _armed_sale()
    a.flush_timers()
    a.set_time(T0 + 1)
    a.player_money()
    assert _empty(a)
    a.inbox_remove_mail(1)
    a.fire("MAIL_INBOX_UPDATE")
    assert _empty(a)
    _move(a, +SALE_MONEY, at=T0 + 2)
    assert a.auction_ledger() == [_seller_row(T0)]


def test_rise_of_any_other_size_books_nothing_and_keeps_the_pending_sale():
    """[RED] D2 (0337 V1/V2): the match is the per-event rise against the header money exactly.
    +141, then +1 (cumulatively 142, but no single event), then +143 and +7 book nothing and leave
    the pending sale; the exact +142 afterwards books it, stamped at the hook, with the invoice's
    values (never the delta). On fresh boots a fall of 142 and a coalesced +149 book nothing."""
    a = _armed_sale()
    _move(a, +141, at=T0 + 1)
    _move(a, +1, at=T0 + 2)
    _move(a, +143, at=T0 + 3)
    _move(a, +7, at=T0 + 4)
    assert _empty(a)
    _move(a, +SALE_MONEY, at=T0 + 5)
    assert a.auction_ledger() == [_seller_row(T0)]

    for i, delta in enumerate((-SALE_MONEY, SALE_MONEY + 7)):
        b = _armed_sale()
        _move(b, delta, at=T0 + 1)
        assert _empty(b), i


def test_balance_baseline_is_read_at_arming_not_at_boot():
    """[RED] D2: an unrelated +300 before any sale is pending does not pollute the baseline: the
    sale hooked afterwards books on its own +142."""
    a = _boot()
    _move(a, +300, at=T0)
    a.mail_show()
    _stage_sale(a)
    a.set_time(T0 + 1)
    a.auto_loot_mail(1)
    _move(a, +SALE_MONEY, at=T0 + 2)
    assert a.auction_ledger() == [_seller_row(T0 + 1)]


def test_row_content_reads_invoice_positions_and_counterparty_rules():
    """[RED] D3: total = 4th, qty = 11th (never the 5th), deposit = 6th, cut = 7th, name = 2nd, a
    non-empty counterparty (3rd) is stored, and the countdown is stored unrounded. A Hunting
    Gloves sale (600, cut 12, deposit 30; money 618) collected by TakeInboxMoney, and a commodity
    whose 5th return (999) differs from its count (5) collected by AutoLootMailItem."""
    a = _boot()
    a.mail_show()
    _stage_sale(a, invoice=("seller", "Hunting Gloves", "Buyername", 600, 600, 30, 12, 0, 0, 0,
                            1, False), money=618, days_left=HG_DAYS)
    a.take_inbox_money(1)
    _move(a, +618, at=T0 + 1)
    assert a.auction_ledger() == [{"kind": "seller", "ts": T0, "daysLeft": HG_DAYS,
                                   "name": "Hunting Gloves", "qty": 1, "total": 600,
                                   "deposit": 30, "cut": 12, "counterparty": "Buyername"}]

    b = _boot()
    b.mail_show()
    _stage_sale(b, invoice=("seller", "Linen Cloth", "", 215, 999, 10, 4, 0, 0, 0, 5, False),
                money=221)
    b.auto_loot_mail(1)
    _move(b, +221, at=T0 + 1)
    assert b.auction_ledger() == [_seller_row(T0, "Linen Cloth", 5, 215, 10, 4)]


def test_only_a_seller_invoice_arms_a_pending_sale():
    """[RED] D2: a money mail whose invoice type is not the literal "seller" (buyer,
    seller_temp_invoice, 'Seller', secret, all nils, or the invoice-less shape) arms nothing even
    with header money 142 and an exact +142 rise; a healthy sale afterwards lands alone."""
    tail = SELLER_INVOICE[1:]
    invoices = [("buyer", "Linen Cloth", None, 142, 5, 0, 0, 0, 0, 0, 5, False),
                ("seller_temp_invoice",) + tail, ("Seller",) + tail, ("secret",) + tail,
                (None,) * 12, None]
    for i, inv in enumerate(invoices):
        for collect in ("auto_loot", "take"):
            a = _armed_sale(collect, invoice=inv)
            _move(a, +SALE_MONEY, at=T0 + 1)
            assert _empty(a), (i, collect)
            assert "__secret__" not in a.saved_variables_text(), i
            _then_healthy_sale_lands_alone(a)


def test_header_money_or_countdown_unreadable_arms_nothing():
    """[RED] D2: header money 0, negative, fractional, nil or secret arms nothing (a rise of 142,
    and of 143 for 142.5, books nothing), and so does an unreadable countdown (nil); no secret is
    stored; a healthy sale afterwards lands alone."""
    variants = [{"money": 0}, {"money": -142}, {"money": 142.5}, {"money": None},
                {"money": "secret"}, {"days_left": None}]
    for i, kw in enumerate(variants):
        a = _armed_sale(**kw)
        _move(a, +SALE_MONEY, at=T0 + 1)
        if kw.get("money") == 142.5:
            _move(a, +143, at=T0 + 2)
        assert _empty(a), i
        assert "__secret__" not in a.saved_variables_text(), i
        _then_healthy_sale_lands_alone(a)


def test_invoice_with_unreadable_total_or_quantity_arms_nothing():
    """[RED] D2/D3: a seller invoice whose total (4th) or count (11th) is not a whole number above
    0 (nil, 0, negative, fractional, secret) arms nothing; a healthy sale afterwards lands
    alone."""
    def inv(total=45, qty=3):
        return ("seller", "Crawler Claw", "", total, 3, 99, 2, 0, 0, 0, qty, False)

    variants = [inv(total=t) for t in (None, 0, -1, 45.5, "secret")] + \
               [inv(qty=q) for q in (None, 0, 3.5, "secret")]
    for i, invoice in enumerate(variants):
        a = _armed_sale("take", invoice=invoice)
        _move(a, +SALE_MONEY, at=T0 + 1)
        assert _empty(a), i
        assert "__secret__" not in a.saved_variables_text(), i
        _then_healthy_sale_lands_alone(a)


def test_invoice_with_unreadable_deposit_or_cut_arms_nothing_zero_is_fine():
    """[RED] D2/D3 (plan interface): deposit (6th) and cut (7th) must be whole numbers >= 0: nil,
    negative, fractional or secret arms nothing (never a row with the field omitted or zeroed). A
    deposit and cut of 0 are fine and book."""
    def inv(deposit=99, cut=2):
        return ("seller", "Crawler Claw", "", 45, 3, deposit, cut, 0, 0, 0, 3, False)

    variants = [inv(deposit=d) for d in (None, -1, 99.5, "secret")] + \
               [inv(cut=c) for c in (None, -2, 2.5, "secret")]
    for i, invoice in enumerate(variants):
        a = _armed_sale(invoice=invoice)
        _move(a, +SALE_MONEY, at=T0 + 1)
        assert _empty(a), i
        assert "__secret__" not in a.saved_variables_text(), i
        _then_healthy_sale_lands_alone(a)

    zero = _armed_sale(invoice=inv(deposit=0, cut=0), money=45)
    _move(zero, +45, at=T0 + 1)
    assert zero.auction_ledger() == [_seller_row(T0, deposit=0, cut=0)]


def test_hook_on_missing_mail_or_bad_index_does_nothing():
    """[RED] D2: with an empty inbox, TakeInboxMoney(1), AutoLootMailItem(7) and
    TakeInboxMoney(nil) never raise and arm nothing; a healthy sale afterwards lands alone."""
    a = _boot()
    a.mail_show()
    a.set_inbox([])
    a.take_inbox_money(1)
    a.auto_loot_mail(7)
    a.g.TakeInboxMoney(None)
    _move(a, +SALE_MONEY, at=T0 + 1)
    assert _empty(a)
    _then_healthy_sale_lands_alone(a)


def test_invoice_reader_error_never_escapes_the_hooks():
    """[RED] D2 (containment): GetInboxInvoiceInfo raising at hook time never reaches the caller of
    AutoLootMailItem or TakeInboxMoney and arms nothing; with the reader restored a healthy sale
    lands alone. (The header reader's error is not pinned here: the 0129/0202 hooks on the same
    calls read the header unguarded.)"""
    a = _boot()
    a.mail_show()
    _stage_sale(a)
    a.set_mail_api_error("GetInboxInvoiceInfo")
    a.auto_loot_mail(1)
    a.take_inbox_money(1)
    _move(a, +SALE_MONEY, at=T0 + 1)
    a.set_mail_api_error("GetInboxInvoiceInfo", flag=False)
    assert _empty(a)
    _then_healthy_sale_lands_alone(a)


# -- the window and the drops ------------------------------------------------------------------

def test_commit_window_ten_seconds_inclusive_eleven_dropped():
    """[RED] D2: an exact rise 10 s after the hook books (stamped at the hook); at 11 s the pending
    sale is gone and does not resurrect at 12 s; a healthy sale afterwards lands alone."""
    a = _armed_sale()
    _move(a, +SALE_MONEY, at=T0 + 10)
    assert a.auction_ledger() == [_seller_row(T0)]

    b = _armed_sale()
    _move(b, +SALE_MONEY, at=T0 + 11)
    _move(b, +SALE_MONEY, at=T0 + 12)
    assert _empty(b)
    _then_healthy_sale_lands_alone(b)


def test_logout_drops_pending_sales_and_mail_failed_does_not():
    """[RED] D2 (ADR 0404 D3 amends 0389): PLAYER_LOGOUT empties the queue, so an exact rise
    afterwards books nothing and a healthy sale afterwards lands alone; MAIL_FAILED (the
    send-frame form and the take form with an item id) no longer touches a pending sale, since
    the confirmation is the balance rise (a refused take pays nothing), so the exact rise still
    books it."""
    a = _armed_sale()
    a.logout()
    _move(a, +SALE_MONEY, at=T0 + 1)
    assert _empty(a)
    _then_healthy_sale_lands_alone(a)

    for i, keep in enumerate((lambda x: x.mail_failed(),
                              lambda x: x.mail_failed_item(134939))):
        b = _armed_sale()
        keep(b)
        _move(b, +SALE_MONEY, at=T0 + 1)
        assert b.auction_ledger() == [_seller_row(T0)], i


def test_mail_closed_and_unrelated_events_do_not_drop_pending_sales():
    """[RED] R2: the mailbox closing (MAIL_CLOSED, CLOSE_INBOX_ITEM) between the hook and the rise
    does NOT drop the pending sale (the item closes before PLAYER_MONEY, and Open All then a close
    must not lose real sales), nor does an unrelated MERCHANT_CLOSED: each books one row."""
    legs = [lambda a: a.mail_closed(), lambda a: a.fire("CLOSE_INBOX_ITEM", 1),
            lambda a: a.merchant_closed()]
    for i, leg in enumerate(legs):
        a = _armed_sale()
        leg(a)
        _move(a, +SALE_MONEY, at=T0 + 1)
        assert a.auction_ledger() == [_seller_row(T0)], i


# -- the queue -----------------------------------------------------------------------------------

def test_two_pending_sales_matched_by_amount_out_of_order():
    """[RED] D2 (0337 V2): two sale mails collected back to back (Open All) are matched by amount:
    the +66 books the Linen Cloth sale, the +142 the Crawler Claw sale, each with its own invoice
    fields, in confirmation order."""
    a = _boot()
    a.mail_show()
    _stage_sales(a, _sale_mail(),
                 _sale_mail(("seller", "Linen Cloth", "", 70, 10, 0, 4, 0, 0, 0, 10, False), 66))
    a.set_time(T0)
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    _move(a, +66, at=T0 + 1)
    _move(a, +SALE_MONEY, at=T0 + 2)
    assert a.auction_ledger() == [_seller_row(T0, "Linen Cloth", 10, 70, 0, 4), _seller_row(T0)]


def test_equal_amount_pendings_book_oldest_first_one_per_rise():
    """[RED] D2: two different sale mails of the same money (142) book oldest first, exactly one
    per matching rise."""
    a = _boot()
    a.mail_show()
    _stage_sales(a, _sale_mail(("seller", "First", "", 45, 3, 99, 2, 0, 0, 0, 3, False)),
                 _sale_mail(("seller", "Second", "", 45, 3, 99, 2, 0, 0, 0, 3, False)))
    a.set_time(T0)
    a.auto_loot_mail(1)
    a.set_time(T0 + 1)
    a.auto_loot_mail(2)
    _move(a, +SALE_MONEY, at=T0 + 2)
    assert [(e["name"], e["ts"]) for e in _sellers(a)] == [("First", T0)]
    _move(a, +SALE_MONEY, at=T0 + 3)
    assert [(e["name"], e["ts"]) for e in _sellers(a)] == [("First", T0), ("Second", T0 + 1)]


def test_one_pending_sale_and_two_rises_books_once():
    """[RED] D2: a pending sale is consumed by its match: a second identical rise books nothing."""
    a = _armed_sale()
    _move(a, +SALE_MONEY, at=T0 + 1)
    _move(a, +SALE_MONEY, at=T0 + 2)
    assert a.auction_ledger() == [_seller_row(T0)]


def test_both_hooks_on_one_mail_arm_once():
    """[RED] R1: TakeInboxMoney and AutoLootMailItem on the SAME mail (either order) arm one
    pending sale: one +142 books one row, a repeated PLAYER_MONEY at the same balance adds nothing,
    and a second identical +142 within the 10 s window books nothing."""
    for i, order in enumerate((("take", "auto_loot"), ("auto_loot", "take"))):
        a = _boot()
        a.mail_show()
        _stage_sale(a)
        a.set_time(T0)
        for collect in order:
            (a.take_inbox_money if collect == "take" else a.auto_loot_mail)(1)
        _move(a, +SALE_MONEY, at=T0 + 1)
        a.player_money()
        assert a.auction_ledger() == [_seller_row(T0)], i
        _move(a, +SALE_MONEY, at=T0 + 2)
        assert a.auction_ledger() == [_seller_row(T0)], i


def test_reload_drops_pending_keeps_rows_and_installs_one_hook():
    """[RED] D2 lifecycle: a reload loses a pending sale (its rise afterwards books nothing), keeps
    the written row, and leaves exactly one hook installed (a later sale books one row, not two)."""
    a = _armed_sale()
    _move(a, +SALE_MONEY, at=T0 + 1)
    _stage_sale(a, invoice=("seller", "Item B", "", 100, 1, 10, 5, 0, 0, 0, 1, False), money=105)
    a.set_time(T0 + 100)
    a.auto_loot_mail(1)
    a.reload()
    _move(a, +105, at=T0 + 101)
    assert a.auction_ledger() == [_seller_row(T0)]
    _stage_sale(a)
    a.set_time(T0 + 2000)
    a.auto_loot_mail(1)
    _move(a, +SALE_MONEY, at=T0 + 2001)
    assert a.auction_ledger() == [_seller_row(T0), _seller_row(T0 + 2000)]


# -- the gate and coexistence --------------------------------------------------------------------

def test_buyer_collection_unchanged_and_writes_no_seller_row():
    """[RED until green, then a GUARD] 0337/0399, ADR 0451 D6: the measured commodity buyer mail
    collected by AutoLootMailItem and confirmed by the server writes no seller row and no buyer
    row; the attachment is still received."""
    a = _boot()
    a.mail_show()
    a.set_time(T0 + 45)
    _stage_commodity_purchase(a)
    a.auto_loot_mail(1)
    a.confirm_collected(1)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    assert len(a.mail_received()) == 1


def test_sale_mail_does_not_disturb_cash_receipt_and_item_collection_ledgers():
    """[RED] D2 / Consequences: a sale collected and confirmed by its rise, then a buyer mail
    collected later, leave the ring as [seller] alone (ADR 0451 D6: the buyer mail writes no row);
    the received-item ledger holds only the buyer's attachment; and the cash-receipt ledger records the sale
    mail's TakeInboxMoney exactly as it records the same mail without a seller invoice."""
    a = _armed_sale()
    _move(a, +SALE_MONEY, at=T0 + 1)
    a.set_time(T0 + 5000)
    _stage_commodity_purchase(a)
    _take(a)
    rows = _ledger(a)
    assert [e["kind"] for e in rows] == ["seller"]
    assert [(e["itemId"], e["qty"]) for e in a.mail_received()] == [(2589, 5)]

    with_invoice = _armed_sale("take")
    without = _armed_sale("take", invoice=None)
    _move(with_invoice, +SALE_MONEY, at=T0 + 1)     # ADR 0404: the receipt books on the rise
    _move(without, +SALE_MONEY, at=T0 + 1)
    assert len(with_invoice.mail_money()) == 1
    assert with_invoice.mail_money() == without.mail_money()


# -- capability report and version ---------------------------------------------------------------

def test_auction_ledger_facet_requires_the_sale_readers_and_the_notification():
    """[RED] Plan Requirements: the Forever profile lists TakeInboxMoney, AutoLootMailItem and
    GetInboxHeaderInfo, and the facet reports available there; a client lacking any of those
    three, or refusing the AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION event, reports
    `auctionLedger` unavailable without bricking the addon."""
    profile = load_client_profile("forever")
    assert {"TakeInboxMoney", "AutoLootMailItem", "GetInboxHeaderInfo"} <= set(profile["api"])
    a = _boot()
    _refresh(a)
    assert "auctionLedger" not in (a.unavailable() or {})
    boots = [{"absent_api": (n,)} for n in ("TakeInboxMoney", "AutoLootMailItem",
                                             "GetInboxHeaderInfo")]
    boots.append({"absent_events": (NOTIFY,)})
    for kw in boots:
        b = _boot(**kw)
        _refresh(b)
        assert b.db().get("chars"), kw
        assert "auctionLedger" in (b.unavailable() or {}), kw


def test_schema_version_is_at_least_96_and_written():
    """[RED] The capture change bumps Ironledger_Capture's SCHEMA_VERSION past 95 (0398 took 94,
    0393 takes 95), and the booted addon writes it."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 96
    assert a.db().get("v") == SCHEMA_VERSION
