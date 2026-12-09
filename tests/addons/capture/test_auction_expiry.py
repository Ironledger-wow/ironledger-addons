"""ADR 0398 -- auction EXPIRY candidates, Lua addon side (red phase, ADR 0139).

Ironledger_Capture's first-party auction ledger (ADR 0337, `addons/Ironledger_Capture/AuctionLedger.lua`)
gains an expiry-candidate branch in its `ns.RegisterMailCollected` callback. Specs drive the REAL
addon through `tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (`forever_beta_1.60.1.69977_ledger_pass.json`, `expiry_mail.scroll_cwal`): the
"Auction expired: Scroll: CWAL" mail's header reads `..., "Alliance Auction House", "Auction
expired: Scroll: CWAL", 0 (money), 0 (COD), 27.49269676208496 (daysLeft), 1 (itemCount), false
(wasRead), false (wasReturned), ...`; `GetInboxInvoiceInfo` answers the invoice-less shape (three
nils then four zeros); the attachment is 211785 "Scroll: CWAL" x1.

Ratified interface (plan, binding):
  * `Ironledger_Capture.lua` reads `GetInboxHeaderInfo` through its 10th return; the collection
    record gains `wasReturned` (raw) and `invoiceRead` (true iff `GetInboxInvoiceInfo` is a
    function and the pcall'd call returned without error). `invoice` keeps its meaning.
  * `AuctionLedger.lua`: buyer branch unchanged. New branch: `invoiceRead == true` AND
    `invoice == nil` AND `money == 0` AND `cod == 0` AND `itemCount == 1` AND
    `wasReturned == false` AND itemId / qty whole positive AND `cleanNumber(daysLeft)` non-nil ->
    ring row `{kind="expired", ts, daysLeft, itemId, name (omitted when unusable), qty}`, cap 500.
    Anything unreadable (nil money, cod, itemCount, wasReturned, daysLeft) writes nothing. Sender
    and subject are never consulted. Like the buyer branch,
    and committed only at ADR 0399's server-confirmed collection.
  * SCHEMA_VERSION >= 94.

Every `[RED]` fails today because the expiry branch does not exist; every `[GUARD]` passes today
and must stay green once it lands.
"""
from __future__ import annotations

from tests.addons.capture.test_auction_ledger import (AH, BUYER_COMMODITY_INVOICE, COMMODITY_DAYS,
                                             SELLER_INVOICE, T0, _auto_loot, _boot, _created,
                                             _post_commodity, _refresh, _stage_commodity_purchase,
                                             _stage_mail, _take, _then_healthy_purchase_lands_alone)
from tests.wow_addon_harness import SCHEMA_VERSION

EXP_DAYS = 27.49269676208496
_ABSENT = object()


def _stage_expiry(a, item_id=211785, name="Scroll: CWAL", count=1, days_left=EXP_DAYS,
                  subject="Auction expired: Scroll: CWAL", sender=AH, money=0, cod=0,
                  was_returned=False, items=None, invoice=None):
    """One mail in inbox slot 1 with the measured expiry shape by default: invoice-less, money 0,
    COD 0, not returned, one attachment. A keyword set to `_ABSENT` leaves that header key
    unstaged (`was_returned` -> nil); `None` stages a genuine nil."""
    if items is None:
        items = [{"item_id": item_id, "name": name, "qty": count}]
    mail = {"sender": sender, "subject": subject, "items": items}
    for key, value in (("money", money), ("cod", cod), ("days_left", days_left),
                       ("was_returned", was_returned)):
        if value is not _ABSENT:
            mail[key] = value
    a.set_inbox([mail])
    a.set_inbox_invoice(1, invoice)


def _expired_row(ts, item=211785, qty=1, name="Scroll: CWAL", days_left=EXP_DAYS):
    row = {"kind": "expired", "ts": ts, "daysLeft": days_left, "itemId": item, "qty": qty}
    if name is not None:
        row["name"] = name
    return row


def _then_healthy_expiry_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the rejected mail a fresh measured expiry mail,
    collected and confirmed, books exactly ONE expired row (and the rejection left nothing)."""
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 5000)
    _stage_expiry(a)
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0 + 5000)]


# -- the candidate row -----------------------------------------------------------------------

def test_measured_expiry_mail_writes_exactly_one_candidate_row():
    """[RED] The measured Scroll: CWAL expiry mail (invoice-less, money 0, COD 0, itemCount 1, not
    returned), collected by TakeInboxItem and (separately) by AutoLootMailItem and confirmed by the
    server, writes ONE expired row stamped at the collection with the raw countdown, the
    attachment's item id, name and count: exactly those keys (no paid, counterparty, auctionId,
    subject, sender, money or invoice)."""
    for collect in (_take, _auto_loot):
        a = _boot()
        a.set_time(T0 + 45)
        a.mail_show()
        _stage_expiry(a)
        collect(a)
        assert a.auction_ledger() == [{"kind": "expired", "ts": T0 + 45, "daysLeft": EXP_DAYS,
                                       "itemId": 211785, "name": "Scroll: CWAL", "qty": 1}]
        assert set(a.auction_ledger()[0]) == {"kind", "ts", "daysLeft", "itemId", "name", "qty"}


def test_expiry_stack_quantity_is_attachment_count():
    """[RED] D12: qty is the attachment's count (20 Linen Cloth), not 1."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, item_id=2589, name="Linen Cloth", count=20,
                  subject="Auction expired: Linen Cloth")
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0, 2589, 20, "Linen Cloth")]


def test_expired_row_omits_name_when_unusable():
    """[RED] Ruling 2 (name half): an attachment whose name is unusable ('') still writes the
    candidate, with the `name` key omitted."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, item_id=2675, name="", count=3)
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0, 2675, 3, name=None)]
    assert "name" not in a.auction_ledger()[0]


def test_sender_is_not_part_of_the_candidate_shape():
    """[RED] Ruling 7: an invoice-less, money 0, COD 0, one-attachment, not-returned mail from a
    PLAYER is a candidate (the ingest's end gate, not the addon, rejects it)."""
    # ADR 0429: _stage_expiry stages the default canReply false, i.e. an AH-shaped header whatever
    # the sender string.
    a = _boot()
    a.mail_show()
    _stage_expiry(a, sender="Tanner", subject="for you")
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0)]


def test_cancellation_return_mail_shape_is_a_candidate_not_filtered_in_addon():
    """[RED] The addon cannot tell a cancellation return from an expiry (same invoice-less shape,
    subject never read): both write the same candidate; cancel exclusion is the ingest's (0337
    D11)."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, item_id=2589, name="Linen Cloth", count=5,
                  subject="Auction cancelled: Linen Cloth")
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0, 2589, 5, "Linen Cloth")]


# -- the disqualifiers -------------------------------------------------------------------------

def test_nonzero_money_or_cod_is_not_an_expiry():
    """[RED] Money or COD on an otherwise expiry-shaped mail disqualifies it: no row, no section;
    a healthy expiry afterwards lands alone."""
    for i, kw in enumerate(({"money": 500}, {"cod": 300})):
        a = _boot()
        a.mail_show()
        _stage_expiry(a, **kw)
        _take(a)
        assert a.auction_ledger() == [] and "auctionLedger" not in a.char(), i
        _then_healthy_expiry_lands_alone(a)


def test_unreadable_money_or_cod_writes_nothing():
    """[RED] Ruling 8: a header whose money or COD is unreadable (genuine nil) is not a candidate;
    a healthy expiry afterwards lands alone."""
    for i, kw in enumerate(({"money": None}, {"cod": None})):
        a = _boot()
        a.mail_show()
        _stage_expiry(a, **kw)
        _take(a)
        assert a.auction_ledger() == [] and "auctionLedger" not in a.char(), i
        _then_healthy_expiry_lands_alone(a)


def test_returned_mail_is_not_an_expiry():
    """[RED] wasReturned == true (a bounced mail, the header's 10th return) disqualifies; a healthy
    expiry afterwards lands alone."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, was_returned=True)
    _take(a)
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()
    _then_healthy_expiry_lands_alone(a)


def test_unreadable_was_returned_writes_nothing():
    """[RED] Ruling 1: an unreadable wasReturned (the 10th return nil) disqualifies; only an
    explicit false proves not-returned. A healthy expiry afterwards lands alone."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, was_returned=_ABSENT)
    _take(a)
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()
    _then_healthy_expiry_lands_alone(a)


def test_more_than_one_attachment_is_not_an_expiry():
    """[RED] itemCount ~= 1 disqualifies, by TakeInboxItem of the first attachment and by
    AutoLootMailItem (two committed records, both rejected); a healthy expiry afterwards lands
    alone."""
    items = [{"item_id": 2589, "name": "Linen Cloth", "qty": 5},
             {"item_id": 2318, "name": "Light Leather", "qty": 4}]
    for i, collect in enumerate((_take, _auto_loot)):
        a = _boot()
        a.mail_show()
        _stage_expiry(a, items=items, days_left=29.0)
        collect(a)
        assert a.auction_ledger() == [] and "auctionLedger" not in a.char(), i
        _then_healthy_expiry_lands_alone(a)


def test_expiry_without_derivable_countdown_writes_nothing():
    """[RED] Ruling 2 (countdown half): a daysLeft the header does not state (genuine nil) writes
    nothing (unlike the buyer branch, which omits the key); a healthy expiry afterwards lands
    alone."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, days_left=None)
    _take(a)
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()
    _then_healthy_expiry_lands_alone(a)


def test_bad_quantity_or_item_writes_nothing():
    """[RED] A non-whole or non-positive attachment count (0, -1, 2.5) or an attachment with no
    item id writes nothing; a healthy expiry afterwards lands alone."""
    variants = [{"count": 0}, {"count": -1}, {"count": 2.5}, {"item_id": None}]
    for i, kw in enumerate(variants):
        a = _boot()
        a.mail_show()
        _stage_expiry(a, **kw)
        _take(a)
        assert a.auction_ledger() == [] and "auctionLedger" not in a.char(), i
        _then_healthy_expiry_lands_alone(a)


def test_invoiced_mails_are_never_expiry_candidates():
    """[RED until green, then a GUARD] Only an invoice-less mail is a candidate. (a) the measured
    seller invoice on a money-0 attachment mail writes nothing; (b) the measured commodity buyer
    mail writes no expired row and (ADR 0451 D6) no buyer row either; (c) an unknown invoice type
    writes nothing."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, invoice=SELLER_INVOICE)
    _take(a)
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()
    _then_healthy_purchase_lands_alone(a)

    b = _boot()
    b.mail_show()
    _stage_expiry(b, item_id=2589, name="Linen Cloth", count=5, days_left=COMMODITY_DAYS,
                  invoice=BUYER_COMMODITY_INVOICE)
    _take(b)
    assert b.auction_ledger() == [] and "auctionLedger" not in b.char()

    c = _boot()
    c.mail_show()
    _stage_expiry(c, item_id=2589, name="Linen Cloth", count=5,
                  invoice=("unknown",) + BUYER_COMMODITY_INVOICE[1:])
    _take(c)
    assert c.auction_ledger() == [] and "auctionLedger" not in c.char()


def test_money_only_and_attachmentless_mail_writes_nothing():
    """[GUARD] A mail with no attachment never reaches the collection callback: nothing in the
    auction ring."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, items=[], days_left=29.0, subject="Auction expired")
    a.take_inbox_item(1, 1)
    a.confirm_collected(1, 1)
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()


def test_missing_invoice_accessor_never_turns_buyer_mail_into_expiry():
    """[RED] Ruling 3: with `GetInboxInvoiceInfo` absent every mail reads invoice-less, so the
    record's `invoiceRead` is false and no mail is a candidate: a buyer mail and an expiry-shaped
    mail both write nothing, and `auctionLedger` is reported unavailable. The control, the same
    expiry-shaped mail on a client that has the accessor, books its candidate."""
    a = _boot(absent_api=("GetInboxInvoiceInfo",))
    a.mail_show()
    _stage_commodity_purchase(a)
    _take(a)
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 60)
    _stage_expiry(a)
    _take(a)
    _refresh(a)
    assert a.auction_ledger() == []
    assert "auctionLedger" in (a.unavailable() or {})

    control = _boot()
    control.mail_show()
    control.set_time(T0 + 60)
    _stage_expiry(control)
    _take(control)
    assert control.auction_ledger() == [_expired_row(T0 + 60)]


# -- the gate, the commit, the ring --------------------------------------------------------------

def test_expiry_nothing_until_server_confirms_then_dropped_collections_write_nothing():
    """[RED] ADR 0404 through 0337 R2: nothing at the TakeInboxItem / AutoLootMailItem hook nor on
    an inbox update that still shows the attachment; the row lands when the attachment reaches
    the bags, stamped at the first hook. A collection dropped by PLAYER_LOGOUT or
    MAIL_FAILED(211785) before the delivery writes nothing (MAIL_CLOSED no longer drops it: the
    bags can change after the mailbox closes, so the delivery after a close still writes the row);
    a healthy expiry afterwards lands alone."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a)
    a.take_inbox_item(1, 1)
    a.auto_loot_mail(1)
    a.set_time(T0 + 3)
    a.fire("MAIL_INBOX_UPDATE")
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()
    a.confirm_collected(1, 1)
    assert a.auction_ledger() == [_expired_row(T0)]

    c = _boot()
    c.mail_show()
    _stage_expiry(c)
    c.take_inbox_item(1, 1)
    c.mail_closed()
    c.mail_show()
    c.confirm_collected(1, 1)
    assert c.auction_ledger() == [_expired_row(T0)]

    drops = [
        lambda b: b.fire("PLAYER_LOGOUT"),
        lambda b: b.mail_failed_item(211785),
    ]
    for i, drop in enumerate(drops):
        b = _boot()
        b.mail_show()
        _stage_expiry(b)
        b.take_inbox_item(1, 1)
        drop(b)
        b.mail_show()
        b.confirm_collected(1, 1)
        assert b.auction_ledger() == [] and "auctionLedger" not in b.char(), i
        _then_healthy_expiry_lands_alone(b)


def test_recollect_pending_slot_is_one_expiry_and_identical_later_expiry_is_second_row():
    """[RED] Issue #83's shape (an update while the slot still holds the attachment, then the
    mail UI collects it again) is ONE row at the first hook's ts; a genuinely second identical
    expiry mail collected more than the window later is a second row, while an identical hook
    at the SAME ts (inside the window of the committed one) arms nothing (ADR 0404 R1); a third
    collected after the window is a third row."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, days_left=29.0)
    a.take_inbox_item(1, 1)
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 1)
    a.take_inbox_item(1, 1)
    a.auto_loot_mail(1)
    a.confirm_collected(1, 1)
    a.fire("MAIL_INBOX_UPDATE")
    first = _expired_row(T0, 2675, 3, "Crawler Claw", days_left=29.0)
    assert a.auction_ledger() == [first]

    a.set_inbox([])
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 2400)
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, days_left=29.0)
    _take(a)
    second = _expired_row(T0 + 2400, 2675, 3, "Crawler Claw", days_left=29.0)
    assert a.auction_ledger() == [first, second]

    a.set_inbox([])
    a.fire("MAIL_INBOX_UPDATE")
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, days_left=29.0)
    _take(a)                                    # the same ts, inside the window: a retry
    assert a.auction_ledger() == [first, second]

    a.set_inbox([])
    a.set_time(T0 + 2411)
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, days_left=29.0)
    _take(a)
    third = _expired_row(T0 + 2411, 2675, 3, "Crawler Claw", days_left=29.0)
    assert a.auction_ledger() == [first, second, third]


def test_buyer_branch_unchanged_and_never_also_an_expiry():
    """[RED] ADR 0451 D6: a buyer mail writes no buyer row and no expired row; in mixed
    collections only the invoice-less expiry mail writes, so the ring holds just its expired
    row."""
    a = _boot()
    a.mail_show()
    a.set_time(T0 + 10)
    _stage_commodity_purchase(a)
    _take(a)
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 20)
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, days_left=29.0)
    _take(a)
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 30)
    _stage_mail(a, ("buyer", "Light Leather", "Tanner", 120, 4, 0, 0, 0, 0, 0, 4, False),
                item_id=2318, name="Light Leather", count=4, subject="Auction won: Light Leather")
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0 + 20, 2675, 3, "Crawler Claw", days_left=29.0)]


def test_expired_rows_share_the_500_ring_cap():
    """[RED] Expired rows count in the same FIFO ring as posts: 500 posts then one expiry leave
    500 rows, the oldest post evicted and the expiry last."""
    a = _boot()
    for i in range(1, 501):
        _post_commodity(a, 2675, 1, i, at=T0 + 20 * i)
        _created(a, i, at=T0 + 20 * i)
    a.set_time(T0 + 20000)
    a.mail_show()
    _stage_expiry(a)
    _take(a)
    rows = a.auction_ledger()
    assert len(rows) == 500
    assert rows[0]["auctionId"] == 2
    assert rows[-1] == _expired_row(T0 + 20000)


def test_schema_version_is_at_least_94_and_written():
    """[RED] The capture change bumps Ironledger_Capture's SCHEMA_VERSION past 93, and the booted
    addon writes it."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 94
    assert a.db().get("v") == SCHEMA_VERSION
