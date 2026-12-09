"""ADR 0337 -- the first-party AUCTION ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per auction posting, cancellation and purchase into a new
per-character `["auctionLedger"]` ring.
The capture lives in a NEW file, `addons/Ironledger_Capture/AuctionLedger.lua`, listed in the toc
right after `MailSentLedger.lua`. Specs drive the REAL addon through `tests/wow_addon_harness.py`
and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69913 `auction`, 69977 `auction_post` / `seller_invoice`): an item post
`PostItem(<loc>, 2, 1, nil, 100)` of 211785 -> AUCTION_HOUSE_AUCTION_CREATED(5497539) then a -3
money change; commodity posts `PostCommodity(<loc>, 2, 3, 15)` of 2675 (auction 5497906) and
`(<loc>, 2, 18, 13)` of 2447 (auction 5498034), each -100; a bid post on 69977 drew
AUCTION_HOUSE_SHOW_ERROR(10) and nothing else; `CancelAuction(5498034)` -> AUCTION_CANCELED(111)
on 69913, `CancelAuction(11302748)` -> AUCTION_CANCELED(11302748) on 69977; buyer mails "Hunting
Gloves" (2976, paid 600, one item, daysLeft 29.99929428100586) and "Linen Cloth" (2589, paid 215,
five, no seller).

Binding rulings (plan + ADR 0337 D3-D6, D9, D11, R1-R10): one ring, `kind` per row (post / cancel /
buyer), cap 500; a nil field is omitted. Posts and cancels arm ONE action queue in call order;
CREATED books the oldest pending post within 10 s of its hook (auctionId from the event),
AUCTION_CANCELED the oldest pending cancel, SHOW_ERROR drops the oldest pending action of either
kind, PLAYER_LOGOUT empties it. A written post awaits its deposit for 10 s: a PLAYER_MONEY fall
below the call's balance sets `deposit` while exactly one post awaits. A cancel's item and quantity
come from the owner-list row. A purchase is recorded when its mail collection is COMMITTED (ADR
0337 R2 through ADR 0399): `ns.RegisterMailCollected(fn)` hands the ledger the hook-time record
once the server's MAIL_INBOX_UPDATE confirms the slot emptied; nothing is written at the
TakeInboxItem / AutoLootMailItem hook, and a collection dropped by MAIL_CLOSED, PLAYER_LOGOUT or
MAIL_FAILED(itemID) writes nothing. A buyer mail is `record.invoice[1] == "buyer"`, read by
POSITION: paid = [4], qty = [11] (R11, never the 5th, the buyout), counterparty = [3] when a
non-empty string; the row is written only when that quantity equals the attachment's count
(`record.qty`).

Specs drive the commit with the 0399 harness helpers: `take_inbox_item(i, 1)` then
`confirm_collected(i, 1)`, or `auto_loot_mail(i)` then `confirm_collected(i)`.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and must
stay green once it lands.

ADR 0451 retired the purchase read described above: a buyer-invoice mail collection now writes NOTHING
to the auction ledger (the purchase is recorded at the purchase call, `tests/addons/capture/test_auction_purchase.py`),
while the mail's attachments still feed the received-mail ledger. The block "purchases, read at the
collection" below is inverted accordingly; the posting, cancellation, deposit, gate and ring specs are
unchanged.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
AUCTION_API = ("C_AuctionHouse.PostItem", "C_AuctionHouse.PostCommodity",
               "C_AuctionHouse.CancelAuction", "C_AuctionHouse.GetOwnedAuctions",
               "C_Item.GetItemID", "GetInboxInvoiceInfo")
# ADR 0451: the purchase calls and item search readers. NOT part of AUCTION_API (I6: a client lacking
# one still records posts and cancels), so a spec that boots a purchase just lists them present.
PURCHASE_API = ("C_AuctionHouse.PlaceBid", "C_AuctionHouse.StartCommoditiesPurchase",
                "C_AuctionHouse.ConfirmCommoditiesPurchase",
                "C_AuctionHouse.CancelCommoditiesPurchase",
                "C_AuctionHouse.GetItemSearchResultInfo", "C_AuctionHouse.GetNumItemSearchResults")
T0 = 1790000000
START = 5000
AH = "Alliance Auction House"
SELLER = "Sellername"

# The measured invoices, positional returns verbatim (69913 `auction.mail`, 69977 `seller_invoice`).
ITEM_DAYS = 29.99929428100586
BUYER_ITEM_INVOICE = ("buyer", "Hunting Gloves", SELLER, 600, 600, 0, 0, 0, 0, 0, 1, False)
COMMODITY_DAYS = 29.998046875
BUYER_COMMODITY_INVOICE = ("buyer", "Linen Cloth", None, 215, 5, 0, 0, 0, 0, 0, 5, False)
SELLER_INVOICE = ("seller", "Crawler Claw", "", 45, 3, 99, 2, 0, 0, 0, 3, False)

OWNED = [
    {"auctionID": 5498034, "itemKey": {"itemID": 2447, "itemSuffix": 0, "itemLevel": 5,
                                       "battlePetSpeciesID": 0},
     "quantity": 18, "buyoutAmount": 13, "timeLeftSeconds": 28789, "status": 0},
    {"auctionID": 5497906, "itemKey": {"itemID": 2675, "itemSuffix": 0, "itemLevel": 13,
                                       "battlePetSpeciesID": 0},
     "quantity": 3, "buyoutAmount": 15, "timeLeftSeconds": 28789, "status": 0},
    {"auctionID": 11302748, "itemKey": {"itemID": 6256, "itemSuffix": 0, "itemLevel": 5,
                                        "battlePetSpeciesID": 0},
     "quantity": 1, "buyoutAmount": 100, "timeLeftSeconds": 28789, "status": 0},
]


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon with the auction API present (so a spec never depends
    on the profile listing; spec 30 pins that), the clock at T0 and a balance of START."""
    present = tuple(kw.pop("present_api", ())) + AUCTION_API + PURCHASE_API
    a = load_addon(client=client, present_api=present, **kw)
    a.set_time(T0)
    a.set_money(START)
    return a


def _bal(a) -> int:
    return int(a.g.MOCK.money)


def _at(a, at):
    if at is not None:
        a.set_time(at)


def _move(a, delta, at=None):
    """The money change: the balance moves by `delta` (copper) and PLAYER_MONEY fires."""
    _at(a, at)
    a.set_money(_bal(a) + delta)
    a.player_money()


def _post_item(a, item=211785, buyout=100, bid=None, qty=1, duration=2, at=None):
    """Press post on an item: call PostItem (no money moves, no event)."""
    _at(a, at)
    a.post_item(a.make_item_location(item), duration, qty, bid, buyout)


def _post_commodity(a, item=2675, qty=3, unit=15, duration=2, at=None):
    """Press post on a commodity: call PostCommodity (no money moves, no event)."""
    _at(a, at)
    a.post_commodity(a.make_item_location(item), duration, qty, unit)


def _created(a, auction_id, at=None):
    _at(a, at)
    a.auction_created(auction_id)


def _cancel(a, auction_id, at=None):
    _at(a, at)
    a.cancel_auction(auction_id)


def _canceled(a, arg=111, at=None):
    _at(a, at)
    a.auction_canceled(arg)


def _ledger(a):
    """The auction ring without the display `name` (R1: pinned by its own specs), so the
    value-and-timing specs compare only what they are about."""
    return [{k: v for k, v in e.items() if k != "name"} for e in a.auction_ledger()]


def _post_row(ts, auction_id, item, qty, buyout, duration=2, deposit=None):
    row = {"kind": "post", "ts": ts, "auctionId": auction_id, "itemId": item, "qty": qty,
           "buyout": buyout, "duration": duration}
    if deposit is not None:
        row["deposit"] = deposit
    return row


def _cancel_row(ts, auction_id, item, qty):
    return {"kind": "cancel", "ts": ts, "auctionId": auction_id, "itemId": item, "qty": qty}


def _buyer_row(ts, item, qty, paid, days_left=COMMODITY_DAYS, counterparty=None):
    row = {"kind": "buyer", "ts": ts, "itemId": item, "qty": qty, "paid": paid}
    if days_left is not None:
        row["daysLeft"] = days_left
    if counterparty is not None:
        row["counterparty"] = counterparty
    return row


def _stage_mail(a, invoice, item_id=2589, name="Linen Cloth", count=5, days_left=COMMODITY_DAYS,
                subject="Auction won: Linen Cloth (5)", money=0, items=None):
    """One mail in inbox slot 1 with `invoice` as GetInboxInvoiceInfo's positional returns
    (None = the measured invoice-less shape). `items=[]` stages a mail with no attachment."""
    if items is None:
        items = [{"item_id": item_id, "name": name, "qty": count}]
    a.set_inbox([{"sender": AH, "subject": subject, "money": money, "days_left": days_left,
                  "items": items}])
    a.set_inbox_invoice(1, invoice)


def _stage_commodity_purchase(a, **kw):
    _stage_mail(a, BUYER_COMMODITY_INVOICE, **kw)


def _stage_item_purchase(a):
    _stage_mail(a, BUYER_ITEM_INVOICE, item_id=2976, name="Hunting Gloves", count=1,
                days_left=ITEM_DAYS, subject="Auction won: Hunting Gloves")


def _then_healthy_post_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal measured item post
    books exactly ONE row (and the earlier rejection left nothing behind)."""
    a.set_time(T0 + 5000)
    a.set_money(900000)
    a.player_money()
    _post_item(a, at=T0 + 5002)
    _created(a, 11302748, at=T0 + 5003)
    _move(a, -3, at=T0 + 5004)
    assert _ledger(a) == [_post_row(T0 + 5002, 11302748, 211785, 1, 100, deposit=3)]


def _then_healthy_cancel_lands_alone(a):
    a.set_owned_auctions(OWNED)
    _cancel(a, 5498034, at=T0 + 5000)
    _canceled(a, 111, at=T0 + 5001)
    assert _ledger(a) == [_cancel_row(T0 + 5000, 5498034, 2447, 18)]


def _take(a, index=1):
    """Collect one attachment and have the server confirm it (ADR 0399): TakeInboxItem arms the
    pending collection, the ack clears the slot and fires MAIL_INBOX_UPDATE, which commits it."""
    a.take_inbox_item(index, 1)
    a.confirm_collected(index, 1)


def _auto_loot(a, index=1):
    """AutoLootMailItem over the whole mail, then the server's confirm of every attachment."""
    a.auto_loot_mail(index)
    a.confirm_collected(index)


def _then_healthy_purchase_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal commodity purchase
    (ADR 0451: recorded at the purchase call, confirmed by the client's event) books exactly ONE
    purchase row (and the earlier rejection left nothing behind)."""
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 5000)
    a.start_commodities_purchase(2589, 5)
    a.commodity_price_updated(43, 215)
    a.confirm_commodities_purchase(2589, 5)
    a.set_time(T0 + 5003)
    a.commodity_purchase_succeeded()
    assert _ledger(a) == [{"kind": "purchase", "ts": T0 + 5003, "itemId": 2589, "qty": 5,
                           "paid": 215, "flip": False}]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(T0 + 90000 + n)
    a.set_money(900000 + n)
    a.player_money()
    a.flush_timers()


# -- 1-11: postings and their deposit ----------------------------------------------------

def test_item_post_confirmed_by_created_writes_row_with_money_drop_deposit():
    """[RED] The measured item post (PostItem(<loc>, 2, 1, nil, 100) of 211785, CREATED(5497539),
    a -3 change) books exactly one row stamped at the hook, carrying the event's auction id, the
    raw duration argument, the listed buyout, the money-drop deposit and the item-info name; the
    base PostItem still ran."""
    a = _boot()
    a.set_item_info_modern(211785, "Scroll: CWAL")
    _post_item(a, at=T0)
    _created(a, 5497539, at=T0 + 1)
    _move(a, -3, at=T0 + 2)
    a.flush_timers()
    assert a.auction_ledger() == [{"kind": "post", "ts": T0, "auctionId": 5497539,
                                   "itemId": 211785, "name": "Scroll: CWAL", "qty": 1,
                                   "buyout": 100, "duration": 2, "deposit": 3}]
    assert a.auction_base_calls()["post_item"] == 1


def test_commodity_posts_store_unit_price_times_quantity():
    """[RED] A commodity's buyout is the listed TOTAL: 3 x 15 = 45 and 18 x 13 = 234, each with
    the measured 100 deposit; both base PostCommodity calls ran."""
    a = _boot()
    _post_commodity(a, 2675, 3, 15, at=T0)
    _created(a, 5497906, at=T0 + 1)
    _move(a, -100, at=T0 + 2)
    _post_commodity(a, 2447, 18, 13, at=T0 + 100)
    _created(a, 5498034, at=T0 + 101)
    _move(a, -100, at=T0 + 102)
    assert _ledger(a) == [_post_row(T0, 5497906, 2675, 3, 45, deposit=100),
                          _post_row(T0 + 100, 5498034, 2447, 18, 234, deposit=100)]
    assert a.auction_base_calls()["post_commodity"] == 2


def test_nothing_written_at_the_post_call_before_created():
    """[RED] The call alone, a flush and a money change write no row and no section; the row
    lands only at the created event."""
    a = _boot()
    _post_item(a, at=T0)
    a.flush_timers()
    _move(a, -3, at=T0 + 1)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _created(a, 5497539, at=T0 + 2)
    rows = _ledger(a)
    assert len(rows) == 1
    assert (rows[0]["kind"], rows[0]["ts"], rows[0]["auctionId"], rows[0]["itemId"]) == (
        "post", T0, 5497539, 211785)


def test_refused_post_writes_nothing_and_a_following_healthy_post_lands_alone():
    """[RED] The measured refusal (PostItem(<loc>, 2, 1, 1, 10100) of 6256 -> SHOW_ERROR(10), no
    money change) writes nothing; the next post's CREATED books THAT post (buyout 100), never the
    refused one."""
    a = _boot()
    _post_item(a, item=6256, bid=1, buyout=10100, at=T0)
    a.auction_error(10)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _post_item(a, item=6256, buyout=100, at=T0 + 5)
    _created(a, 11302748, at=T0 + 6)
    _move(a, -3, at=T0 + 7)
    assert _ledger(a) == [_post_row(T0 + 5, 11302748, 6256, 1, 100, deposit=3)]


def test_created_with_no_pending_post_and_duplicate_created_write_nothing():
    """[RED] CREATED with no post pending writes nothing; a second CREATED for one post writes
    nothing more."""
    a = _boot()
    _created(a, 5497539, at=T0)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _post_item(a, at=T0 + 1)
    _created(a, 5497539, at=T0 + 2)
    _created(a, 5497540, at=T0 + 2)
    assert _ledger(a) == [_post_row(T0 + 1, 5497539, 211785, 1, 100)]


def test_rapid_posts_book_in_call_order():
    """[RED] R7: two post calls before either CREATED book two rows in call order, each carrying
    its own event's auction id."""
    a = _boot()
    _post_commodity(a, 2675, 3, 15, at=T0)
    _post_commodity(a, 2447, 18, 13, at=T0 + 1)
    _created(a, 5497906, at=T0 + 2)
    _created(a, 5498034, at=T0 + 2)
    assert [{k: v for k, v in r.items() if k != "deposit"} for r in _ledger(a)] == [
        _post_row(T0, 5497906, 2675, 3, 45), _post_row(T0 + 1, 5498034, 2447, 18, 234)]


def test_money_event_before_created_is_not_the_deposit():
    """[RED] A fall between the call and CREATED is not the deposit: with no PLAYER_MONEY after
    CREATED the row carries no deposit key."""
    a = _boot()
    _post_commodity(a, 2675, 3, 15, at=T0)
    _move(a, -100, at=T0 + 1)
    _created(a, 5497906, at=T0 + 2)
    a.flush_timers()
    assert _ledger(a) == [_post_row(T0, 5497906, 2675, 3, 45)]


def test_deposit_absent_when_balance_rises_unreadable_or_late():
    """[RED] A rise, a secret balance and a fall 11 s after CREATED each leave exactly one post
    row with the deposit key ABSENT (never 0, never negative), and no secret reaches
    SavedVariables."""
    rise = _boot()
    _post_commodity(rise, at=T0)
    _created(rise, 5497906, at=T0 + 1)
    _move(rise, +100, at=T0 + 2)

    secret = _boot()
    _post_commodity(secret, at=T0)
    _created(secret, 5497906, at=T0 + 1)
    secret.set_money_secret(True)
    secret.set_time(T0 + 2)
    secret.player_money()
    secret.set_money_secret(False)

    late = _boot()
    _post_commodity(late, at=T0)
    _created(late, 5497906, at=T0 + 1)
    _move(late, -100, at=T0 + 12)

    for a in (rise, secret, late):
        assert _ledger(a) == [_post_row(T0, 5497906, 2675, 3, 45)]
        assert "__secret__" not in a.saved_variables_text()


def test_a_fall_with_two_posts_awaiting_is_attributed_to_neither():
    """[RED] R8: two written posts awaiting their deposit and one fall: it is attributed to
    neither, both rows keep no deposit."""
    a = _boot()
    _post_commodity(a, 2675, 3, 15, at=T0)
    _post_commodity(a, 2447, 18, 13, at=T0 + 1)
    _created(a, 5497906, at=T0 + 2)
    _created(a, 5498034, at=T0 + 2)
    _move(a, -200, at=T0 + 3)
    assert _ledger(a) == [_post_row(T0, 5497906, 2675, 3, 45),
                          _post_row(T0 + 1, 5498034, 2447, 18, 234)]


def test_unusable_post_arguments_and_nil_buyout_arm_nothing_and_never_raise():
    """[RED] A location whose item id is nil or secret, a quantity of 0 and a PostItem with no
    buyout (bid only) arm nothing: the CREATED and fall that follow book nothing, the call never
    raises, and a healthy post afterwards lands alone."""
    cases = [
        lambda a: a.post_commodity(a.make_item_location(None), 2, 3, 15),
        lambda a: a.post_commodity(a.make_item_location("secret"), 2, 3, 15),
        lambda a: a.post_commodity(a.make_item_location(2675), 2, 0, 15),
        lambda a: a.post_item(a.make_item_location(211785), 2, 1, 100, None),
    ]
    for i, call in enumerate(cases):
        a = _boot()
        call(a)
        _created(a, 9, at=T0 + 1)
        _move(a, -100, at=T0 + 2)
        assert _ledger(a) == [] and "auctionLedger" not in a.char(), i
        _then_healthy_post_lands_alone(a)


def test_stale_pending_post_dropped_after_window_logout_and_reload():
    """[RED] A CREATED 11 s after the hook, after PLAYER_LOGOUT, or after a reload books nothing;
    after the reload exactly one hook is installed (a healthy post writes one row)."""
    late = _boot()
    _post_item(late, at=T0)
    _created(late, 5497539, at=T0 + 11)
    assert _ledger(late) == [] and "auctionLedger" not in late.char()
    _then_healthy_post_lands_alone(late)

    out = _boot()
    _post_item(out, at=T0)
    out.logout()
    _created(out, 5497539, at=T0 + 1)
    assert _ledger(out) == []

    reloaded = _boot()
    _post_item(reloaded, at=T0)
    reloaded.reload()
    _created(reloaded, 5497539, at=T0 + 1)
    assert _ledger(reloaded) == []
    _then_healthy_post_lands_alone(reloaded)


# -- 12-17: cancellations ------------------------------------------------------------------

def test_cancel_confirmed_by_next_canceled_whatever_id():
    """[RED] D11: CancelAuction then the next AUCTION_CANCELED books one cancel row whatever the
    event carries (111 on 69913, the auction id on 69977), with the item, quantity and item-info
    name from the owner-list row; the base CancelAuction still ran."""
    a = _boot()
    a.set_owned_auctions(OWNED)
    a.set_item_info_modern(2447, "Peacebloom")
    _cancel(a, 5498034, at=T0)
    _canceled(a, 111, at=T0 + 1)
    assert a.auction_ledger() == [{"kind": "cancel", "ts": T0, "auctionId": 5498034,
                                   "itemId": 2447, "name": "Peacebloom", "qty": 18}]
    assert a.auction_base_calls()["cancel"] == 1

    b = _boot()
    b.set_owned_auctions(OWNED)
    b.set_item_info_modern(6256, "Fishing Pole")
    _cancel(b, 11302748, at=T0)
    _canceled(b, 11302748, at=T0 + 1)
    assert b.auction_ledger() == [{"kind": "cancel", "ts": T0, "auctionId": 11302748,
                                   "itemId": 6256, "name": "Fishing Pole", "qty": 1}]


def test_canceled_with_no_pending_cancel_writes_nothing():
    """[RED] AUCTION_CANCELED also fires after a purchase (measured with 0 and with the bought
    auction's id); with no cancel pending it books nothing, and a healthy cancel afterwards lands
    alone."""
    a = _boot()
    a.set_owned_auctions(OWNED)
    _canceled(a, 0, at=T0)
    _canceled(a, 5490764, at=T0 + 1)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _then_healthy_cancel_lands_alone(a)


def test_cancel_of_auction_absent_from_owner_list_arms_nothing():
    """[RED] R9: a cancel whose auction is not on the owner list arms nothing, so the
    AUCTION_CANCELED that follows books nothing; a healthy cancel afterwards lands alone."""
    a = _boot()
    a.set_owned_auctions([OWNED[1]])
    _cancel(a, 5498034, at=T0)
    _canceled(a, 111, at=T0 + 1)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _then_healthy_cancel_lands_alone(a)


def test_two_rapid_cancels_book_two_rows_fifo():
    """[RED] R7: two cancel calls then two AUCTION_CANCELED events book both, oldest first."""
    a = _boot()
    a.set_owned_auctions(OWNED)
    _cancel(a, 5498034, at=T0)
    _cancel(a, 5497906, at=T0 + 1)
    _canceled(a, 111, at=T0 + 2)
    _canceled(a, 111, at=T0 + 2)
    assert _ledger(a) == [_cancel_row(T0, 5498034, 2447, 18), _cancel_row(T0 + 1, 5497906, 2675, 3)]


def test_show_error_drops_the_oldest_pending_action_of_either_kind():
    """[RED] R7: a cancel then a post pending; SHOW_ERROR drops the oldest (the cancel); CREATED
    books the post and a later AUCTION_CANCELED books nothing."""
    a = _boot()
    a.set_owned_auctions(OWNED)
    _cancel(a, 5498034, at=T0)
    _post_item(a, at=T0 + 1)
    a.set_time(T0 + 2)
    a.auction_error(10)
    _created(a, 5497539, at=T0 + 2)
    _canceled(a, 111, at=T0 + 3)
    assert _ledger(a) == [_post_row(T0 + 1, 5497539, 211785, 1, 100)]


def test_cancel_pending_expires_after_window_and_logout():
    """[RED] An AUCTION_CANCELED 11 s after the cancel call, or after PLAYER_LOGOUT, books
    nothing."""
    late = _boot()
    late.set_owned_auctions(OWNED)
    _cancel(late, 5498034, at=T0)
    _canceled(late, 0, at=T0 + 11)
    assert _ledger(late) == [] and "auctionLedger" not in late.char()
    _then_healthy_cancel_lands_alone(late)

    out = _boot()
    out.set_owned_auctions(OWNED)
    _cancel(out, 5498034, at=T0)
    out.logout()
    _canceled(out, 0, at=T0 + 1)
    assert _ledger(out) == []


# -- 18-26: a buyer mail writes nothing (ADR 0451 D6 retired 0337 D3's purchase read) ---------

def _nothing_written(a):
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    assert "__secret__" not in a.saved_variables_text()


def test_buyer_mail_item_collect_writes_no_row_but_the_attachment_is_still_received():
    """[RED] ADR 0451 D6: the measured "Auction won: Hunting Gloves" mail (invoice "buyer", 600),
    collected by TakeInboxItem and (separately) by AutoLootMailItem and confirmed by the server,
    writes NO auction-ledger row (the purchase is recorded at the purchase call); the attachment
    still reaches the received-mail ledger exactly once."""
    for collect in (_take, _auto_loot):
        a = _boot()
        a.set_time(T0 + 45)
        a.mail_show()
        _stage_item_purchase(a)
        collect(a)
        _nothing_written(a)
        mr = a.mail_received()
        assert len(mr) == 1 and (mr[0]["itemId"], mr[0]["qty"]) == (2976, 1)
        _then_healthy_purchase_lands_alone(a)


def test_buyer_commodity_mail_writes_no_row():
    """[RED] ADR 0451 D6: the measured commodity purchase mail (5 Linen Cloth, 215, no seller),
    collected and confirmed, writes no auction-ledger row; it is still received once."""
    a = _boot()
    a.set_time(T0 + 45)
    a.mail_show()
    _stage_commodity_purchase(a)
    _take(a)
    _nothing_written(a)
    assert len(a.mail_received()) == 1
    _then_healthy_purchase_lands_alone(a)


def test_nothing_is_written_at_the_collect_hook_the_update_or_the_confirm():
    """[RED] ADR 0451 D6: TakeInboxItem and AutoLootMailItem over a buyer mail write nothing at
    the hook, on an inbox update while the slot still holds the attachment, nor when the server's
    confirm commits the collection."""
    a = _boot()
    a.mail_show()
    _stage_commodity_purchase(a)
    a.take_inbox_item(1, 1)
    a.auto_loot_mail(1)
    a.set_time(T0 + 3)
    a.fire("MAIL_INBOX_UPDATE")
    _nothing_written(a)
    a.confirm_collected(1, 1)
    _nothing_written(a)
    _then_healthy_purchase_lands_alone(a)


def test_a_buyer_collection_writes_no_row_whether_it_is_dropped_or_committed():
    """[RED] ADR 0451 D6: a collected buyer mail whose collection is dropped (PLAYER_LOGOUT,
    MAIL_FAILED with the attachment's item id), survives a MAIL_CLOSED, or commits, never writes
    an auction-ledger row."""
    drops = [
        lambda a: a.fire("PLAYER_LOGOUT"),
        lambda a: a.mail_failed_item(2589),
        lambda a: a.mail_closed(),
    ]
    for i, drop in enumerate(drops):
        a = _boot()
        a.mail_show()
        _stage_commodity_purchase(a)
        a.take_inbox_item(1, 1)
        drop(a)
        a.mail_show()
        a.confirm_collected(1, 1)
        _nothing_written(a)
        _then_healthy_purchase_lands_alone(a)


def test_recollecting_the_still_populated_slot_writes_no_row_and_one_received():
    """[RED] Issue #83's shape (an inbox update while the slot still holds the attachment, then a
    second collect): the one confirmed collection writes no auction-ledger row and is received
    once; a new buyer mail collected in the same slot writes none either."""
    a = _boot()
    a.mail_show()
    _stage_commodity_purchase(a)
    a.take_inbox_item(1, 1)
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 1)
    a.take_inbox_item(1, 1)
    a.auto_loot_mail(1)
    a.fire("MAIL_INBOX_UPDATE")
    a.confirm_collected(1, 1)
    a.fire("MAIL_INBOX_UPDATE")
    _nothing_written(a)
    assert len(a.mail_received()) == 1
    a.set_time(T0 + 60)
    _stage_mail(a, ("buyer", "Light Leather", "Tanner", 120, 4, 0, 0, 0, 0, 0, 4, False),
                item_id=2318, name="Light Leather", count=4, subject="Auction won: Light Leather")
    _take(a)
    _nothing_written(a)
    assert len(a.mail_received()) == 2


def test_two_identical_buyer_mails_write_no_rows_and_are_received_twice():
    """[RED] ADR 0451 D6: the same buyer mail arriving twice (identical invoice, attachment and
    countdown) writes no auction-ledger row, and both collections reach the received-mail
    ledger."""
    a = _boot()
    a.mail_show()
    _stage_commodity_purchase(a)
    _take(a)
    a.set_inbox([])
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 2400)
    _stage_commodity_purchase(a)
    _take(a)
    _nothing_written(a)
    assert len(a.mail_received()) == 2


def test_seller_and_other_invoice_types_never_write_a_purchase():
    """[RED] R4 stays true: only the literal "buyer" ever read as a purchase, and now nothing does.
    The same mail with invoice type "seller", "seller_temp_invoice" or none (the measured
    cancellation/expiry shape), and the measured seller mail itself, collected and confirmed,
    write no purchase and no buyer row; the invoice-less mail is ADR 0398's expiry-candidate
    shape, so only buyer and purchase rows are compared there."""
    def buyers(a):
        return [e for e in _ledger(a) if e["kind"] in ("buyer", "purchase")]

    invoice_less = 2
    variants = [
        lambda a: _stage_mail(a, ("seller",) + BUYER_COMMODITY_INVOICE[1:]),
        lambda a: _stage_mail(a, ("seller_temp_invoice",) + BUYER_COMMODITY_INVOICE[1:]),
        lambda a: _stage_mail(a, None, item_id=2447, name="Peacebloom", count=18,
                              subject="Auction canceled: Peacebloom (18)"),
        lambda a: _stage_mail(a, SELLER_INVOICE, items=[], money=142, days_left=30,
                              subject="Auction successful: Crawler Claw (3)"),
    ]
    for i, stage in enumerate(variants):
        a = _boot()
        a.mail_show()
        stage(a)
        a.take_inbox_item(1, 1)
        a.auto_loot_mail(1)
        a.confirm_collected(1)
        if i == invoice_less:
            assert buyers(a) == [], i
            a.fire("MAIL_INBOX_UPDATE")
            a.set_time(T0 + 5000)
            _stage_commodity_purchase(a)
            _take(a)
            assert buyers(a) == [], i
            continue
        _nothing_written(a)
        _then_healthy_purchase_lands_alone(a)


def test_malformed_buyer_mails_write_nothing_either():
    """[RED] ADR 0451 D6: a buyer mail with no attachment, an attachment with no item id, a total
    paid that is nil / 0 / negative / secret, a quantity that is nil or 0, an invoice quantity that
    disagrees with the attachment's count, or no stated countdown writes nothing, collected and
    confirmed; a healthy purchase afterwards lands alone."""
    def inv(paid=215, qty=5):
        return ("buyer", "Linen Cloth", None, paid, qty, 0, 0, 0, 0, 0, qty, False)

    variants = [
        lambda a: _stage_mail(a, inv(), items=[]),
        lambda a: _stage_mail(a, inv(), item_id=None),
        lambda a: _stage_mail(a, inv(paid=None)),
        lambda a: _stage_mail(a, inv(paid=0)),
        lambda a: _stage_mail(a, inv(paid=-1)),
        lambda a: _stage_mail(a, inv(paid="secret")),
        lambda a: _stage_mail(a, inv(qty=None)),
        lambda a: _stage_mail(a, inv(qty=0), count=5),
        lambda a: _stage_mail(a, inv(qty=5), count=1),
        lambda a: _stage_commodity_purchase(a, days_left=None),
    ]
    for i, stage in enumerate(variants):
        a = _boot()
        a.mail_show()
        stage(a)
        _take(a)
        _nothing_written(a)
        _then_healthy_purchase_lands_alone(a)


def test_subject_text_is_never_used_to_classify():
    """[RED] D11/R4: the subject is never read for classification. A buyer mail whose subject is
    the client's placeholder "Retrieving data" or a misleading "Auction expired" subject, and an
    invoice-less mail whose subject says "Auction won", write no buyer or purchase row (the last
    may be ADR 0398's expiry candidate, pinned by that spec); no row carries a subject."""
    a = _boot()
    a.mail_show()
    _stage_commodity_purchase(a, subject="Retrieving data")
    _take(a)
    a.set_time(T0 + 10)
    _stage_commodity_purchase(a, subject="Auction expired: Linen Cloth (5)")
    _take(a)
    a.set_time(T0 + 20)
    _stage_mail(a, None, subject="Auction won: Linen Cloth (5)")
    _take(a)
    assert [e for e in _ledger(a) if e["kind"] in ("buyer", "purchase")] == []
    assert all("subject" not in e for e in a.auction_ledger())
    _then_healthy_purchase_lands_alone(_boot())


def test_received_mail_capture_unchanged_by_the_purchase_read():
    """[GUARD] The 0129 received-mail ledger still records a buyer mail's attachment exactly once
    across TakeInboxItem and AutoLootMailItem over the same slot, at the 0399 confirm."""
    a = _boot()
    a.mail_show()
    _stage_commodity_purchase(a)
    a.take_inbox_item(1, 1)
    a.auto_loot_mail(1)
    a.confirm_collected(1)
    mr = a.mail_received()
    assert len(mr) == 1
    assert (mr[0]["itemId"], mr[0]["qty"], mr[0]["sender"], mr[0]["ts"]) == (2589, 5, AH, T0)


# -- 27-31: the gate, the ring, files, capability report, version ----------------------------

def test_ring_capped_at_500_fifo():
    """[RED] R10: 501 posts leave 500 rows, the first evicted."""
    a = _boot()
    for i in range(1, 502):
        _post_commodity(a, 2675, 1, i, at=T0 + 20 * i)
        _created(a, i, at=T0 + 20 * i)
    rows = _ledger(a)
    assert len(rows) == 500
    assert rows[0]["auctionId"] == 2 and rows[-1]["auctionId"] == 501


def test_toc_lists_auction_ledger_after_mail_sent_ledger():
    """[RED] One file for the ledger, toc-listed right after MailSentLedger.lua and before
    Legacy.lua, opening with the private-namespace line; the default boot executes the toc's list
    and the ledger works."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "AuctionLedger.lua" in toc
    assert toc.index("AuctionLedger.lua") == toc.index("MailSentLedger.lua") + 1
    assert toc.index("AuctionLedger.lua") < toc.index("Legacy.lua")
    text = (LUA_DIR / "AuctionLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _post_item(a, at=T0)
    _created(a, 5497539, at=T0 + 1)
    assert len(_ledger(a)) == 1


def test_forever_profile_knows_the_auction_api_and_missing_one_is_reported():
    """[RED] The measured names are in the Forever profile; a client lacking any of the hooked
    calls or their accessors reports `auctionLedger` unavailable (ADR 0353) without bricking the
    addon, and writes no auction row."""
    profile = load_client_profile("forever")
    assert set(AUCTION_API) <= set(profile["api"])
    a = _boot()
    _refresh(a)
    assert "auctionLedger" not in (a.unavailable() or {})
    for name in AUCTION_API:
        b = _boot(absent_api=(name,))
        _refresh(b)
        assert b.db().get("chars"), "an unknown name must not brick the addon"
        assert "auctionLedger" in (b.unavailable() or {}), name
        assert _ledger(b) == [], name


def test_schema_version_is_at_least_92_and_written():
    """[RED] SCHEMA_VERSION moves past the 91 ADR 0399 took (0382 takes 93 after) and is the
    version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 92
    assert a.db().get("v") == SCHEMA_VERSION
