"""ADR 0462 D7 -- a purchase records the vendor's price at the moment of the buy, Lua addon side
(red phase, ADR 0139).

Ironledger_Capture's auction ledger (`addons/Ironledger_Capture/AuctionLedger.lua`) gains ONE optional
field on its `purchase` rows, `vendorPrice` (ADR 0462 D7, plan rulings L-1 to L-5):

  * `vendorPrice` is the item's sell price in whole copper PER UNIT, an integer > 0, read ONCE at the
    purchase's arming hook (the `C_AuctionHouse.PlaceBid` post-hook for an item buyout, the
    `StartCommoditiesPurchase` post-hook for a commodity) from `C_Item.GetItemInfo`'s eleventh
    return, carried on the pending record to the completion event
    (`AUCTION_HOUSE_PURCHASE_COMPLETED` / `COMMODITY_PURCHASE_SUCCEEDED`) and copied into the row
    there, never re-read.
  * An item buyout queries the held search result's `itemLink` when it has one, else the item id; a
    link that is present but unanswered does NOT fall back to the id (no field). A commodity queries
    the item id.
  * The field is ABSENT (the key is not written, never 0) when the answer is nil, a secret, not a
    number, not a whole number, <= 0, or the call raises.
  * Only kind `purchase` carries it. A dropped, failed, cancelled, closed or logged-out pending
    purchase leaves no residue; a second `StartCommoditiesPurchase` re-reads for its own item; two
    pending buyouts keep their own prices by auction id through out-of-order completion.
    Journalator-loaded and buyer-mail behaviour is unchanged (still no row).
  * `SCHEMA_VERSION` 118 -> 119.

Specs drive the REAL addon through `tests/wow_addon_harness.py` (H-1 `item_info_calls()`, H-2
`set_item_sell_price(<id or link>, ...)`) and assert on the emitted `Ironledger_CaptureDB`.

Every `[RED]` fails today because no `vendorPrice` is recorded; every `[GUARD]` passes today (the key
is absent today) and must stay green once the field lands.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_auction_ledger import (OWNED, T0, _boot, _cancel, _canceled, _created,
                                             _ledger, _move, _stage_commodity_purchase, _take)
from tests.addons.capture.test_auction_purchase import (SELLER, _announce, _announced, _bid, _commodity,
                                               _confirm, _done, _purchase_row, _quote, _result,
                                               _start, _succeeded)
from tests.ironledger.ingest.capture.test_auction_ledger_link_0448 import _post as _post_linked
from tests.wow_addon_harness import SCHEMA_VERSION

LINK = "|cff1eff00|Hitem:2976::::::::60:::::::|h[Hunting Gloves]|h|r"
LINK_X = "|cff1eff00|Hitem:727:0:0:0:0:0:0:0:60:0:0:0:1:12912|h[Leaden Mace of the Physician]|h|r"


def _vp_row(ts, item, qty, paid, counterparty=None, vendor_price=None, link=None):
    """The measured purchase row (without its display name) plus the optional new fields."""
    row = _purchase_row(ts, item, qty, paid, counterparty)
    if link is not None:
        row["link"] = link
    if vendor_price is not None:
        row["vendorPrice"] = vendor_price
    return row


def _buyout(a, auction=5490764, amount=600, bid_at=T0 + 1, done_at=T0 + 2):
    _bid(a, auction, amount, at=bid_at)
    _done(a, auction, at=done_at)


# -- the schema pin ----------------------------------------------------------------------------

def test_schema_version_is_119():
    """[RED] L-5: the capture change is version-stamped at exactly 119 (the file the harness
    parses it from, and the version a booted addon writes)."""
    from tests.addons.capture.test_auction_ledger import _refresh
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 119
    assert a.db().get("v") == SCHEMA_VERSION


# -- the item buyout ---------------------------------------------------------------------------

def test_item_buyout_row_carries_the_vendor_price_read_from_the_result_link():
    """[RED] L-1/L-2: with a link on the held result the arming hook queries the LINK (not the bare
    id) and the row carries that answer as `vendorPrice`; the id answers a DIFFERENT price, so an
    id-first read fails; the base PlaceBid still ran."""
    a = _boot()
    a.set_item_info_modern(2976, "Hunting Gloves")
    _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,), itemLink=LINK)])
    a.set_item_sell_price(LINK, 250)
    a.set_item_sell_price(2976, 111)
    a.set_time(T0)
    _buyout(a)
    assert _ledger(a) == [_vp_row(T0 + 2, 2976, 1, 600, SELLER, vendor_price=250, link=LINK)]
    assert LINK in a.item_info_calls()
    assert a.purchase_base_calls()["place_bid"] == 1


@pytest.mark.parametrize("fields", [{}, {"itemLink": "secret"}, {"itemLink": 5}],
                         ids=["no-link", "secret-link", "non-string-link"])
def test_item_buyout_without_a_usable_link_reads_the_item_id(fields):
    """[RED] L-2: a result with no link (absent, a secret, a non-string) is queried by its item id,
    and the row still books once with that answer; the link-keyed decoy price is never used."""
    a = _boot()
    _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,), **fields)])
    a.set_item_sell_price(2976, 111)
    a.set_item_sell_price(LINK, 999)
    a.set_time(T0)
    _buyout(a)
    assert _ledger(a) == [_vp_row(T0 + 2, 2976, 1, 600, SELLER, vendor_price=111)]
    assert 2976 in a.item_info_calls()
    assert "__secret__" not in a.saved_variables_text()


def test_item_buyout_price_is_read_at_the_arming_hook_not_at_completion():
    """[RED] L-1: the answer at PlaceBid time rides the pending action to the completion event; a
    price change between them (to another number, and to nil) does not touch the row."""
    a = _announced()
    a.set_item_sell_price(2976, 962)
    _bid(a, 5490764, 600, at=T0 + 1)
    a.set_item_sell_price(2976, 577)
    a.set_item_sell_price(2976, None)
    a.set_item_sell_price(2976, 90)
    _done(a, 5490764, at=T0 + 2)
    assert _ledger(a) == [_vp_row(T0 + 2, 2976, 1, 600, SELLER, vendor_price=962)]


def test_item_buyout_unanswered_at_arm_stays_absent_even_if_answered_later():
    """[GUARD] L-1/L-3: a price that is not known when the buy is armed is not looked up again at
    completion: the row has no `vendorPrice` key although the client answers by then."""
    a = _announced()
    _bid(a, 5490764, 600, at=T0 + 1)
    a.set_item_sell_price(2976, 962)
    _done(a, 5490764, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2976, 1, 600, SELLER)]
    assert "vendorPrice" not in a.auction_ledger()[0]


UNUSABLE = [("nil", None), ("secret", "secret"), ("string", "577"), ("negative", -5),
            ("fractional", 12.5), ("zero", 0), ("true", True), ("nan", float("nan"))]


@pytest.mark.parametrize("answer", [v for _, v in UNUSABLE], ids=[n for n, _ in UNUSABLE])
@pytest.mark.parametrize("flow", ["buyout", "commodity"])
def test_unusable_sell_price_answers_write_no_vendor_price_key(flow, answer):
    """[GUARD] L-3: a nil, secret, string, negative, fractional, zero, boolean or NaN answer writes
    a normal purchase row with the `vendorPrice` key ABSENT (not 0, not None-valued), books once,
    and leaks no secret into the saved file."""
    a = _boot()
    if flow == "buyout":
        _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,))])
        a.set_item_sell_price(2976, answer)
        _buyout(a)
        expected = _purchase_row(T0 + 2, 2976, 1, 600, SELLER)
    else:
        a.set_item_sell_price(765, answer)
        _commodity(a, 765, 3, 45, at=T0)
        expected = _purchase_row(T0 + 3, 765, 3, 45)
    assert _ledger(a) == [expected]
    assert "vendorPrice" not in a.auction_ledger()[0]
    assert "__secret__" not in a.saved_variables_text()


@pytest.mark.parametrize("flow", ["buyout", "commodity"])
def test_a_raising_item_info_call_writes_no_vendor_price_and_the_row_still_books(flow):
    """[GUARD] L-3: `C_Item.GetItemInfo` raising at the arming hook neither loses the purchase nor
    raises out of the client's call; the row has no `vendorPrice`; the base call ran once."""
    a = _boot()
    if flow == "buyout":
        _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,))])
        a.set_item_facts_error(2976)
        _buyout(a)
        expected, base = _purchase_row(T0 + 2, 2976, 1, 600, SELLER), "place_bid"
    else:
        a.set_item_facts_error(765)
        _commodity(a, 765, 3, 45, at=T0)
        expected, base = _purchase_row(T0 + 3, 765, 3, 45), "start"
    assert _ledger(a) == [expected]
    assert "vendorPrice" not in a.auction_ledger()[0]
    assert a.purchase_base_calls()[base] == 1


def test_a_link_present_but_unanswered_does_not_fall_back_to_the_item_id():
    """[GUARD] L-2: the result carries a link the client does not answer while the bare id would
    answer 111: the row has NO `vendorPrice` (a different key than the one the flip window judged on
    must not be read)."""
    a = _boot()
    _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,), itemLink=LINK)])
    a.set_item_sell_price(LINK, None)
    a.set_item_sell_price(2976, 111)
    a.set_time(T0)
    _buyout(a)
    assert _ledger(a) == [_vp_row(T0 + 2, 2976, 1, 600, SELLER, link=LINK)]
    assert "vendorPrice" not in a.auction_ledger()[0]


def test_two_pending_buyouts_each_keep_their_own_vendor_price_out_of_order():
    """[RED] L-4: two armed buyouts with different prices, completed in the opposite order, each
    book their own price (the price rides the pending action, not one shared slot)."""
    a = _boot()
    _announce(a, 2976, [_result(1, 2976, 1, 600, owners=(SELLER,))])
    _announce(a, 2318, [_result(2, 2318, 1, 120, owners=(SELLER,))])
    a.set_item_sell_price(2976, 962)
    a.set_item_sell_price(2318, 40)
    _bid(a, 1, 600, at=T0 + 1)
    _bid(a, 2, 120, at=T0 + 2)
    _done(a, 2, at=T0 + 3)
    _done(a, 1, at=T0 + 4)
    assert _ledger(a) == [_vp_row(T0 + 3, 2318, 1, 120, SELLER, vendor_price=40),
                          _vp_row(T0 + 4, 2976, 1, 600, SELLER, vendor_price=962)]


def test_rejected_place_bid_reads_no_item_info():
    """[GUARD] L-4: a PlaceBid that arms nothing (an amount that is not the result's buyout, an
    unknown auction, a secret auction id) performs no `C_Item.GetItemInfo` read and writes no row."""
    a = _announced()
    a.set_item_sell_price(2976, 150)
    before = len(a.item_info_calls())
    _bid(a, 5490764, 599, at=T0)
    _bid(a, 111, 600, at=T0)
    a.place_bid("secret", 600)
    assert len(a.item_info_calls()) == before
    assert _ledger(a) == []


def test_a_dropped_buyout_leaves_no_residue_for_the_next_unpriced_purchase():
    """[GUARD] L-4: a refused buyout (priced 150) is dropped by AUCTION_HOUSE_SHOW_ERROR; a later
    buyout of another item whose price is unknown books with no `vendorPrice`, not the dropped
    one's 150."""
    a = _boot()
    _announce(a, 2976, [_result(1, 2976, 1, 600, owners=(SELLER,))])
    _announce(a, 2318, [_result(2, 2318, 1, 120, owners=(SELLER,))])
    a.set_item_sell_price(2976, 150)
    _bid(a, 1, 600, at=T0)
    a.set_time(T0 + 1)
    a.auction_error(10)
    _bid(a, 2, 120, at=T0 + 5)
    _done(a, 2, at=T0 + 6)
    assert _ledger(a) == [_purchase_row(T0 + 6, 2318, 1, 120, SELLER)]


def test_a_dropped_buyout_next_purchase_carries_only_its_own_price():
    """[RED] L-4: after the refused buyout (priced 150) the next buyout, of an item priced 80, books
    80, and the dropped auction's late completion books nothing."""
    a = _boot()
    _announce(a, 2976, [_result(1, 2976, 1, 600, owners=(SELLER,))])
    _announce(a, 2318, [_result(2, 2318, 1, 120, owners=(SELLER,))])
    a.set_item_sell_price(2976, 150)
    a.set_item_sell_price(2318, 80)
    _bid(a, 1, 600, at=T0)
    a.set_time(T0 + 1)
    a.auction_error(10)
    _bid(a, 2, 120, at=T0 + 5)
    _done(a, 2, at=T0 + 6)
    _done(a, 1, at=T0 + 7)
    assert _ledger(a) == [_vp_row(T0 + 6, 2318, 1, 120, SELLER, vendor_price=80)]


# -- the commodity purchase --------------------------------------------------------------------

def test_commodity_row_carries_the_per_unit_vendor_price_read_at_start():
    """[RED] L-1: the price is read by item id at StartCommoditiesPurchase and written per UNIT (12,
    not 12 times 83); changing the staged price after Start, after the quote and after Confirm does
    not alter it."""
    a = _boot()
    a.set_item_info_modern(765, "Silverleaf")
    a.set_item_sell_price(765, 12)
    _start(a, 765, 83, at=T0)
    a.set_item_sell_price(765, 7)
    _quote(a, 747, 9, at=T0 + 1)
    _confirm(a, 765, 83, at=T0 + 2)
    a.set_item_sell_price(765, 1)
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_vp_row(T0 + 3, 765, 83, 747, vendor_price=12)]
    assert 765 in a.item_info_calls()
    assert a.purchase_base_calls()["start"] == 1


def test_commodity_unanswered_at_start_stays_absent_even_if_answered_later():
    """[GUARD] L-1/L-3: a commodity price the client does not answer at Start is not looked up again
    at the quote, the Confirm or SUCCEEDED: no `vendorPrice` key."""
    a = _boot()
    _start(a, 765, 3, at=T0)
    a.set_item_sell_price(765, 12)
    _quote(a, 45, 15, at=T0 + 1)
    _confirm(a, 765, 3, at=T0 + 2)
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 3, 45)]
    assert "vendorPrice" not in a.auction_ledger()[0]


def test_a_second_start_re_reads_the_price_for_its_own_item():
    """[RED] L-4: a Start replaces an unconfirmed one and takes its own reading: (a) another item
    gets its own price, not the first's 20; (b) the same item started again after its price moved
    books the second reading; (c) the first item's 12 is not carried onto an item whose price is
    unknown."""
    a = _boot()
    a.set_item_sell_price(2589, 20)
    a.set_item_sell_price(765, 7)
    _start(a, 2589, 5, at=T0)
    _start(a, 765, 83, at=T0 + 1)
    _quote(a, 747, 9, at=T0 + 2)
    _confirm(a, 765, 83, at=T0 + 3)
    _succeeded(a, at=T0 + 4)
    assert _ledger(a) == [_vp_row(T0 + 4, 765, 83, 747, vendor_price=7)]

    b = _boot()
    b.set_item_sell_price(765, 5)
    _start(b, 765, 83, at=T0)
    b.set_item_sell_price(765, 6)
    _start(b, 765, 83, at=T0 + 1)
    _quote(b, 747, 9, at=T0 + 2)
    _confirm(b, 765, 83, at=T0 + 3)
    _succeeded(b, at=T0 + 4)
    assert _ledger(b) == [_vp_row(T0 + 4, 765, 83, 747, vendor_price=6)]

    c = _boot()
    c.set_item_sell_price(765, 12)
    _start(c, 765, 3, at=T0)
    _start(c, 2589, 5, at=T0 + 1)
    _quote(c, 215, 43, at=T0 + 2)
    _confirm(c, 2589, 5, at=T0 + 3)
    _succeeded(c, at=T0 + 4)
    assert _ledger(c) == [_purchase_row(T0 + 4, 2589, 5, 215)]


_DROPS = {
    "failed": lambda a: a.commodity_purchase_failed(),
    "cancel": lambda a: a.cancel_commodities_purchase(),
    "close": lambda a: a.auction_house_closed(),
    "logout": lambda a: a.logout(),
}


@pytest.mark.parametrize("terminator", sorted(_DROPS))
def test_a_dropped_commodity_leaves_no_residue_for_the_next_unpriced_purchase(terminator):
    """[GUARD] L-4: a commodity purchase priced 20 and dropped (failed, cancelled, closed, logout)
    leaves nothing a following purchase of the same item inherits: with no price staged the next
    row has no `vendorPrice`."""
    a = _boot()
    a.set_item_sell_price(765, 20)
    _start(a, 765, 3, at=T0)
    _quote(a, 45, 15, at=T0 + 1)
    _confirm(a, 765, 3, at=T0 + 2)
    _at_drop = T0 + 3
    a.set_time(_at_drop)
    _DROPS[terminator](a)
    a.set_item_sell_price(765, None)
    _commodity(a, 765, 3, 45, at=T0 + 100)
    assert _ledger(a) == [_purchase_row(T0 + 103, 765, 3, 45)]


@pytest.mark.parametrize("terminator", sorted(_DROPS))
def test_the_purchase_after_a_dropped_commodity_carries_only_its_own_price(terminator):
    """[RED] L-4: after the drop the follow-up purchase is priced 20 at its own Start and books 20,
    exactly one row, not the dropped attempt's 12."""
    a = _boot()
    a.set_item_sell_price(765, 12)
    _start(a, 765, 3, at=T0)
    _quote(a, 45, 15, at=T0 + 1)
    _confirm(a, 765, 3, at=T0 + 2)
    a.set_time(T0 + 3)
    _DROPS[terminator](a)
    a.set_item_sell_price(765, 20)
    _commodity(a, 765, 3, 45, at=T0 + 100)
    assert _ledger(a) == [_vp_row(T0 + 103, 765, 3, 45, vendor_price=20)]


# -- scope: only purchases, and the gates unchanged ---------------------------------------------

def test_only_purchase_rows_carry_a_vendor_price():
    """[RED] L-4: with a sell price staged for every item involved, a post, a cancel and a sold
    notification keep their exact old key sets (no `vendorPrice`), while the purchase row carries
    its price."""
    a = _boot()
    a.set_owned_auctions(OWNED)
    for item, price in ((727, 300), (2447, 15), (2976, 250)):
        a.set_item_sell_price(item, price)
    _post_linked(a, 727, LINK_X, at=T0)
    _created(a, 5497539, at=T0 + 1)
    _move(a, -3, at=T0 + 2)
    _cancel(a, 5498034, at=T0 + 3)
    _canceled(a, 111, at=T0 + 4)
    a.set_time(T0 + 500)
    a.auction_notification(4, "", 5497539)
    _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,))])
    _buyout(a, bid_at=T0 + 600, done_at=T0 + 601)
    by_kind = {r["kind"]: r for r in a.auction_ledger()}
    assert set(by_kind) == {"post", "cancel", "sold", "purchase"}
    assert [k for k, r in by_kind.items() if "vendorPrice" in r] == ["purchase"]
    assert by_kind["purchase"]["vendorPrice"] == 250


def test_a_buyer_invoice_mail_collection_still_writes_nothing_with_a_price_staged():
    """[GUARD] ADR 0451 D6 holds: collecting an "Auction won" mail writes no auction-ledger row (so
    no `vendorPrice` row either) although a sell price is staged for its item."""
    a = _boot()
    a.set_item_sell_price(2589, 20)
    a.mail_show()
    _stage_commodity_purchase(a)
    _take(a)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
