"""ADR 0451 -- an auction purchase is recorded when it is bought, Lua addon side (red phase, ADR 0139).

Ironledger_Capture's auction ledger (`addons/Ironledger_Capture/AuctionLedger.lua`) records a purchase
from the purchase CALL, confirmed by the client's completion event, and no longer reads one from the
buyer's "Auction won" mail. The row joins the existing per-character `["auctionLedger"]` ring (cap
500) as `{ kind = "purchase", ts, itemId, name?, qty, paid, counterparty? }`, `ts` the completion
event's `time()`. Specs drive the REAL addon through `tests/wow_addon_harness.py` and assert on the
emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.70338 UI source, ADR 0451 Context): an item buyout is
`C_AuctionHouse.PlaceBid(auctionID, buyoutAmount)` confirmed by
`AUCTION_HOUSE_PURCHASE_COMPLETED(auctionID)`; the auction is found by walking
`GetItemSearchResultInfo(itemKey, i)` for `i = 1 .. GetNumItemSearchResults(itemKey)` over the item
keys `ITEM_SEARCH_RESULTS_UPDATED(itemKey)` announced since the auction house opened
(`AUCTION_HOUSE_CLOSED` forgets them; no search is ever sent). A commodity purchase is
`StartCommoditiesPurchase(itemID, quantity)`, priced by `COMMODITY_PRICE_UPDATED(unit, total)`,
committed by `ConfirmCommoditiesPurchase(itemID, quantity)` and concluded by
`COMMODITY_PURCHASE_SUCCEEDED` / `COMMODITY_PURCHASE_FAILED`. `Silverleaf (83)` arrives as one
mail of five attachments (3, 20, 20, 20, 20) under one invoice of 83.

Rulings (ADR 0451 D1-D8 and the rulings at implementation I1-I7): an item completion matches by
auction id and books the oldest pending buyout with it; only a buyout arms (the amount equals the
found result's `buyoutAmount`); one commodity purchase is held at a time, outside the post and cancel
queue, and a new Start replaces an unconfirmed one; the window runs from Confirm for a commodity
and from PlaceBid for an item buyout (10 s books, 11 s drops; an unconfirmed commodity has no limit);
`AUCTION_HOUSE_SHOW_ERROR` drops the oldest pending action of any kind in the one queue and leaves
the commodity purchase; `AUCTION_HOUSE_CLOSED` forgets the announced keys and drops the commodity
purchase only; the purchase APIs are not part of the auction ledger's availability check (I6); a
buyer-invoice mail collection writes nothing.

Every `[RED]` fails today because the purchase hooks do not exist; every `[GUARD]` passes today and
must stay green once they land.
"""
from __future__ import annotations

from tests.suite_defaults import REALM as SUITE_REALM
from tests.addons.capture.test_auction_expiry import _expired_row, _stage_expiry
from tests.addons.capture.test_auction_ledger import (AUCTION_API, OWNED, PURCHASE_API, T0, _at, _auto_loot,
                                             _boot, _cancel, _canceled, _created, _ledger, _move,
                                             _post_commodity, _post_item, _post_row, _refresh,
                                             _stage_commodity_purchase, _stage_mail, _take,
                                             _then_healthy_post_lands_alone)
from tests.wow_addon_harness import SCHEMA_VERSION, load_client_profile

SELLER = "Sellername"
SILVERLEAF_STACKS = (3, 20, 20, 20, 20)


# -- helpers -------------------------------------------------------------------

def _key(item):
    """The measured ItemKey shape."""
    return {"itemID": item, "itemSuffix": 0, "itemLevel": 1, "battlePetSpeciesID": 0}


def _result(auction, item, qty, buyout, owners=(SELLER,), **fields):
    """One measured `ItemSearchResultInfo` row; a keyword set to None drops that field."""
    row = {"auctionID": auction, "itemKey": _key(item), "quantity": qty, "buyoutAmount": buyout}
    if owners is not None:
        row["owners"] = list(owners)
    row.update(fields)
    return row


def _announce(a, item, rows):
    """The client holds `rows` for `item` and announces its item key."""
    a.set_item_search_results(item, rows)
    a.item_search_results_updated(_key(item))


def _bid(a, auction, amount, at=None):
    _at(a, at)
    a.place_bid(auction, amount)


def _done(a, auction, at=None):
    _at(a, at)
    a.purchase_completed(auction)


def _purchase_row(ts, item, qty, paid, counterparty=None, flip=False):
    """ADR 0623 D2: a purchase row ALWAYS carries `flip` (false unless the flipper's marker was up)."""
    row = {"kind": "purchase", "ts": ts, "itemId": item, "qty": qty, "paid": paid, "flip": flip}
    if counterparty is not None:
        row["counterparty"] = counterparty
    return row


def _start(a, item=765, qty=83, at=None):
    _at(a, at)
    a.start_commodities_purchase(item, qty)


def _quote(a, total=747, unit=9, at=None):
    _at(a, at)
    a.commodity_price_updated(unit, total)


def _confirm(a, item=765, qty=83, at=None):
    _at(a, at)
    a.confirm_commodities_purchase(item, qty)


def _succeeded(a, at=None):
    _at(a, at)
    a.commodity_purchase_succeeded()


def _commodity(a, item=765, qty=83, total=747, at=T0):
    """A whole commodity purchase: Start at `at`, quote +1, Confirm +2, SUCCEEDED +3."""
    _start(a, item, qty, at=at)
    _quote(a, total, at=at + 1)
    _confirm(a, item, qty, at=at + 2)
    _succeeded(a, at=at + 3)


def _nothing(a):
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    assert "__secret__" not in a.saved_variables_text()


def _then_healthy_buyout_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal buyout (Light Leather
    x4 for 120, announced afresh) books exactly ONE purchase row."""
    _announce(a, 2318, [_result(4242, 2318, 4, 120, owners=("Tanner",))])
    _bid(a, 4242, 120, at=T0 + 5000)
    _done(a, 4242, at=T0 + 5001)
    assert _ledger(a) == [_purchase_row(T0 + 5001, 2318, 1, 120, "Tanner")]


def _then_healthy_commodity_lands_alone(a):
    """After the discarded input a normal commodity purchase (765 x3 for 45) books exactly ONE
    purchase row."""
    _commodity(a, 765, 3, 45, at=T0 + 5000)
    assert _ledger(a) == [_purchase_row(T0 + 5003, 765, 3, 45)]


def _announced(item=2976, auction=5490764, qty=1, buyout=600, owners=(SELLER,), name=None, at=T0):
    """A booted addon holding one announced auction, the clock at `at`."""
    a = _boot()
    if name:
        a.set_item_info_modern(item, name)
    _announce(a, item, [_result(auction, item, qty, buyout, owners=owners)])
    a.set_time(at)
    return a


# -- 1-4: the item buyout --------------------------------------------------------------------

def test_item_buyout_writes_one_purchase_at_completion_with_seller():
    """[RED] D1/D5: the measured buyout (PlaceBid(5490764, 600) of one Hunting Gloves) is armed at
    the call and written at AUCTION_HOUSE_PURCHASE_COMPLETED: the row is stamped at the EVENT, and
    carries the auction's item, unit count, the call's amount as paid, the first owner as
    counterparty and the item-info name; the base PlaceBid still ran."""
    a = _announced(name="Hunting Gloves", owners=(SELLER, "Other"))
    _bid(a, 5490764, 600, at=T0 + 1)
    _done(a, 5490764, at=T0 + 2)
    assert a.auction_ledger() == [{"kind": "purchase", "ts": T0 + 2, "itemId": 2976,
                                   "name": "Hunting Gloves", "qty": 1, "paid": 600,
                                   "counterparty": SELLER, "flip": False}]
    assert a.purchase_base_calls()["place_bid"] == 1


def test_item_buyout_of_a_grouped_result_is_one_unit_and_paid_is_call_amount():
    """[RED] D1/I8: a search result is a GROUP of identical one-unit auctions and its `quantity`
    counts the group (0322 R6), so a buyout of a result of 20 for 1000 is ONE unit: qty 1, paid
    the call's 1000, the seller the first owner; the walk finds an auction that is not the first
    row."""
    a = _boot()
    _announce(a, 2589, [_result(777000, 2589, 3, 450, owners=("Other",)),
                        _result(777001, 2589, 20, 1000, owners=("Tanner",))])
    _bid(a, 777001, 1000, at=T0)
    _done(a, 777001, at=T0 + 1)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 1000, "Tanner")]


def test_nothing_is_written_at_placebid_before_completion():
    """[RED] D1: the PlaceBid call alone, a flush and a money change write no row and no section;
    the row lands only at the completion event."""
    a = _announced()
    _bid(a, 5490764, 600, at=T0)
    a.flush_timers()
    _move(a, -600, at=T0 + 1)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _done(a, 5490764, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2976, 1, 600, SELLER)]


def test_completion_event_time_stamps_row_not_hook_time():
    """[RED] D5: an item buyout bid at T0 and completed at T0+7 is stamped T0+7; a commodity
    started at T0, confirmed at T0+1 and succeeded at T0+5 is stamped T0+5."""
    a = _announced()
    _bid(a, 5490764, 600, at=T0)
    _done(a, 5490764, at=T0 + 7)
    assert [r["ts"] for r in _ledger(a)] == [T0 + 7]

    b = _boot()
    _start(b, 765, 83, at=T0)
    _quote(b, 747, at=T0)
    _confirm(b, 765, 83, at=T0 + 1)
    _succeeded(b, at=T0 + 5)
    assert [r["ts"] for r in _ledger(b)] == [T0 + 5]


# -- 5-10: only a buyout arms ---------------------------------------------------------------

def test_place_bid_below_or_above_buyout_arms_nothing():
    """[RED] D1/D7 (buyouts only): PlaceBid(auction, 599) and (auction, 601) against a buyout of
    600 arm nothing, so the completion books nothing; the base call still ran; the exact buyout
    afterwards books exactly one row paid 600 (a stale armed bid would book first)."""
    for amount in (599, 601, 0):
        a = _announced()
        _bid(a, 5490764, amount, at=T0)
        _done(a, 5490764, at=T0 + 1)
        assert _ledger(a) == [] and "auctionLedger" not in a.char(), amount
        assert a.purchase_base_calls()["place_bid"] == 1
        _bid(a, 5490764, 600, at=T0 + 10)
        _done(a, 5490764, at=T0 + 11)
        assert _ledger(a) == [_purchase_row(T0 + 11, 2976, 1, 600, SELLER)], amount


def test_place_bid_auction_not_found_arms_nothing():
    """[RED] D1/D3: an auction the announced keys do not hold arms nothing: (a) an unknown id,
    (b) results staged but their key never announced, (c) an announced key holding no results,
    (d) the results announced and then AUCTION_HOUSE_CLOSED forgot them. The completion that
    follows books nothing and a healthy buyout afterwards lands alone."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    _bid(a, 901, 215, at=T0)
    _done(a, 901, at=T0 + 1)
    _done(a, 900, at=T0 + 1)

    b = _boot()
    b.set_item_search_results(2589, [_result(900, 2589, 5, 215)])
    _bid(b, 900, 215, at=T0)
    _done(b, 900, at=T0 + 1)

    c = _boot()
    _announce(c, 2589, [])
    _bid(c, 900, 215, at=T0)
    _done(c, 900, at=T0 + 1)

    d = _announced(item=2589, auction=900, qty=5, buyout=215)
    d.auction_house_closed()
    _bid(d, 900, 215, at=T0)
    _done(d, 900, at=T0 + 1)

    for x in (a, b, c, d):
        _nothing(x)
        _then_healthy_buyout_lands_alone(x)


def test_item_search_walk_skips_garbage_rows_and_finds_later_match():
    """[RED] D3: the walk survives a non-table row, a row with no auction id and a row whose id is
    secret, and finds the matching auction after them; no error escapes the call."""
    a = _boot()
    _announce(a, 2589, ["junk",
                        {"auctionID": None, "quantity": 1, "buyoutAmount": 10},
                        {"auctionID": "secret", "buyoutAmount": 10},
                        _result(900, 2589, 5, 215, owners=("Seller",))])
    _bid(a, 900, 215, at=T0)
    _done(a, 900, at=T0 + 1)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 215, "Seller")]


def test_item_buyout_unusable_fields_arm_nothing():
    """[RED] D1: an auction whose itemKey is absent or carries item id 0 / secret, or whose
    buyoutAmount is 0 / secret arms nothing and
    never raises; no secret reaches SavedVariables; a healthy buyout afterwards lands alone."""
    variants = [
        (_result(900, 2589, 5, 215, itemKey=None), 215),
        (_result(900, 2589, 5, 215, itemKey=dict(_key(2589), itemID=0)), 215),
        (_result(900, 2589, 5, 215, itemKey=dict(_key(2589), itemID="secret")), 215),
        (_result(900, 2589, 5, 0), 0),
        (_result(900, 2589, 5, "secret"), 215),
    ]
    for i, (row, amount) in enumerate(variants):
        a = _boot()
        _announce(a, 2589, [row])
        _bid(a, 900, amount, at=T0)
        _done(a, 900, at=T0 + 1)
        _nothing(a)
        _then_healthy_buyout_lands_alone(a)


def test_item_buyout_ignores_the_result_quantity_whatever_it_reads():
    """[RED] D1/I8: the result's `quantity` is never read (it counts the group), so a result whose
    quantity is 0, fractional, secret or absent still arms and books qty 1; no secret reaches
    SavedVariables."""
    for quantity in (0, 1.5, "secret", None, 144):
        a = _boot()
        _announce(a, 2589, [_result(900, 2589, quantity, 215)])
        _bid(a, 900, 215, at=T0)
        _done(a, 900, at=T0 + 1)
        assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 215, SELLER)], quantity
        assert "__secret__" not in a.saved_variables_text()


def test_item_buyout_counterparty_absent_when_owners_unusable():
    """[RED] D1/D5: the seller is the first `owners` entry when a non-empty, non-secret string; an
    absent list, an empty list, an empty string, a secret and a number each leave the row without
    a `counterparty` key (never "" and never nil); the row is otherwise complete."""
    for owners in (None, [], [""], ["secret"], [123]):
        a = _boot()
        _announce(a, 2589, [_result(900, 2589, 5, 215, owners=owners)])
        _bid(a, 900, 215, at=T0)
        _done(a, 900, at=T0 + 1)
        rows = a.auction_ledger()
        assert len(rows) == 1 and "counterparty" not in rows[0], owners
        assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 215)], owners
        assert "__secret__" not in a.saved_variables_text()
    b = _boot()
    _announce(b, 2589, [_result(900, 2589, 5, 215, owners=("A", "B"))])
    _bid(b, 900, 215, at=T0)
    _done(b, 900, at=T0 + 1)
    assert _ledger(b) == [_purchase_row(T0 + 1, 2589, 1, 215, "A")]


def test_place_bid_unusable_arguments_never_raise_or_arm():
    """[RED] D1: PlaceBid with a nil, secret, fractional or negative auction id, or a nil or
    secret amount arms nothing and never raises (every base call ran); the completion that follows
    books nothing; a healthy buyout afterwards lands alone."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    for args in ((None, 215), ("secret", 215), (900, None), (900, "secret"), (900.5, 215),
                 (-900, 215)):
        a.place_bid(*args)
    _done(a, 900, at=T0 + 1)
    assert a.purchase_base_calls()["place_bid"] == 6
    _nothing(a)
    _then_healthy_buyout_lands_alone(a)


# -- 11-15: the completion event --------------------------------------------------------------

def test_completed_with_no_pending_or_duplicate_writes_nothing_more():
    """[RED] R-A: a completion with nothing armed writes nothing (and no section); a buyout's
    completion books one row and a repeated completion for it books nothing more."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    _done(a, 900, at=T0)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _bid(a, 900, 215, at=T0 + 1)
    _done(a, 900, at=T0 + 2)
    _done(a, 900, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2589, 1, 215, SELLER)]


def test_completed_for_a_different_auction_id_books_nothing_and_keeps_pending():
    """[RED] R-A (D1 "with the same auction id"): a completion whose id matches no pending buyout
    (another id, nil, secret, fractional) books nothing and consumes nothing; the completion of
    the armed id afterwards books it."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    _bid(a, 900, 215, at=T0)
    for other in (901, None, "secret", 900.5):
        _done(a, other, at=T0 + 1)
        assert _ledger(a) == [], other
    _done(a, 900, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2589, 1, 215, SELLER)]


def test_two_rapid_buyouts_book_in_call_order_with_own_ids():
    """[RED] D4: two buyouts bid before either completes book two rows in call order, each with
    its own auction's item, quantity, price and seller."""
    a = _boot()
    _announce(a, 2589, [_result(900, 2589, 5, 215, owners=("A",))])
    _announce(a, 2318, [_result(901, 2318, 4, 120, owners=("B",))])
    _bid(a, 900, 215, at=T0)
    _bid(a, 901, 120, at=T0)
    _done(a, 900, at=T0 + 1)
    _done(a, 901, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 215, "A"),
                          _purchase_row(T0 + 2, 2318, 1, 120, "B")]


def test_completions_arriving_out_of_call_order_book_by_auction_id():
    """[RED] R-A: completions arriving in the other order than the calls each book the pending
    buyout with their own auction id (the first completion books the second call's auction)."""
    a = _boot()
    _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,))])
    _announce(a, 2589, [_result(777, 2589, 3, 450, owners=("Tanner",))])
    _bid(a, 5490764, 600, at=T0)
    _bid(a, 777, 450, at=T0 + 1)
    _done(a, 777, at=T0 + 2)
    _done(a, 5490764, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2589, 1, 450, "Tanner"),
                          _purchase_row(T0 + 3, 2976, 1, 600, SELLER)]


def test_pending_purchase_stale_after_window_boundary():
    """[RED] D4/R-D: an item buyout's window runs from the PlaceBid call: a completion 10 s later
    books (stamped at the event), 11 s later books nothing, and one after PLAYER_LOGOUT books
    nothing; a healthy buyout afterwards lands alone."""
    ok = _announced()
    _bid(ok, 5490764, 600, at=T0)
    _done(ok, 5490764, at=T0 + 10)
    assert _ledger(ok) == [_purchase_row(T0 + 10, 2976, 1, 600, SELLER)]

    late = _announced()
    _bid(late, 5490764, 600, at=T0)
    _done(late, 5490764, at=T0 + 11)
    _nothing(late)
    _then_healthy_buyout_lands_alone(late)

    out = _announced()
    _bid(out, 5490764, 600, at=T0)
    out.logout()
    _done(out, 5490764, at=T0 + 1)
    _nothing(out)
    _then_healthy_buyout_lands_alone(out)


# -- 16: the announced item keys -------------------------------------------------------------

def test_search_results_walk_covers_every_announced_key_and_close_forgets_them():
    """[RED] D3: the walk covers EVERY key announced since the house opened (two announcements);
    AUCTION_HOUSE_CLOSED forgets them all, so a bid on a held auction after the close arms nothing
    until its key is announced again; no search query is ever sent."""
    a = _boot()
    _announce(a, 2976, [_result(5490764, 2976, 1, 600)])
    _announce(a, 2589, [_result(777, 2589, 3, 450, owners=("Tanner",))])
    _bid(a, 777, 450, at=T0)
    _done(a, 777, at=T0 + 1)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 450, "Tanner")]
    a.auction_house_closed()
    _bid(a, 5490764, 600, at=T0 + 10)
    _done(a, 5490764, at=T0 + 11)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 450, "Tanner")]
    a.item_search_results_updated(_key(2976))
    _bid(a, 5490764, 600, at=T0 + 20)
    _done(a, 5490764, at=T0 + 21)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 450, "Tanner"),
                          _purchase_row(T0 + 21, 2976, 1, 600, SELLER)]
    assert a.purchase_search_queries_sent() == 0


def test_forgotten_keys_after_close_and_reopen_require_reannounce():
    """[RED] R-F: a PlaceBid after a close and a reopen, before a new ITEM_SEARCH_RESULTS_UPDATED,
    finds nothing and arms nothing; after the key is announced again the same buyout books one
    row."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    a.auction_house_closed()
    a.fire("AUCTION_HOUSE_SHOW")
    _bid(a, 900, 215, at=T0)
    _done(a, 900, at=T0 + 1)
    assert _ledger(a) == []
    a.item_search_results_updated(_key(2589))
    _bid(a, 900, 215, at=T0 + 2)
    _done(a, 900, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 2589, 1, 215, SELLER)]


def test_search_results_updated_unusable_keys_and_repeat_announcements():
    """[RED] D3: ITEM_SEARCH_RESULTS_UPDATED with a nil, secret, item-less or secret-item key never
    raises and records nothing usable; a valid key announced twice still yields exactly one
    purchase row for one buyout."""
    a = _boot()
    a.set_item_search_results(2589, [_result(900, 2589, 5, 215)])
    for key in (None, "secret", {"itemID": None}, {"itemID": "secret"}):
        a.item_search_results_updated(key)
    a.item_search_results_updated(_key(2589))
    a.item_search_results_updated(_key(2589))
    _bid(a, 900, 215, at=T0)
    _done(a, 900, at=T0 + 1)
    _done(a, 900, at=T0 + 1)
    assert _ledger(a) == [_purchase_row(T0 + 1, 2589, 1, 215, SELLER)]


# -- 17-27: the commodity purchase -------------------------------------------------------------

def test_commodity_83_silverleaf_five_stacks_is_one_row():
    """[RED] I2/R-I, the bug the ADR exists to fix: Start(765, 83), the quote (9, 747),
    Confirm(765, 83) and SUCCEEDED write ONE row stamped at SUCCEEDED with the confirm's item and
    quantity and the quote's TOTAL, no counterparty key; collecting the mail's five attachments
    (3, 20, 20, 20, 20; invoice quantity 83) afterwards adds no auction-ledger row and five
    received-mail entries."""
    a = _boot()
    a.set_item_info_modern(765, "Silverleaf")
    _start(a, 765, 83, at=T0)
    _quote(a, 747, 9, at=T0 + 1)
    _confirm(a, 765, 83, at=T0 + 2)
    assert a.auction_ledger() == [] and "auctionLedger" not in a.char()
    _succeeded(a, at=T0 + 3)
    assert a.auction_ledger() == [{"kind": "purchase", "ts": T0 + 3, "itemId": 765,
                                   "name": "Silverleaf", "qty": 83, "paid": 747, "flip": False}]
    base = a.purchase_base_calls()
    assert (base["start"], base["confirm"]) == (1, 1)

    a.set_time(T0 + 600)
    a.mail_show()
    _stage_mail(a, ("buyer", "Silverleaf", None, 747, 83, 0, 0, 0, 0, 0, 83, False),
                items=[{"item_id": 765, "name": "Silverleaf", "qty": n} for n in SILVERLEAF_STACKS],
                subject="Auction won: Silverleaf (83)", days_left=29.998046875)
    _auto_loot(a)
    assert [e["kind"] for e in a.auction_ledger()] == ["purchase"]
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 83, 747)]
    assert sorted(m["qty"] for m in a.mail_received()) == sorted(SILVERLEAF_STACKS)


def test_commodity_nothing_written_before_succeeded():
    """[RED] D2: Start, the quote and Confirm each leave the ledger empty and unwritten; only
    SUCCEEDED writes."""
    a = _boot()
    _start(a, at=T0)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _quote(a, at=T0 + 1)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _confirm(a, at=T0 + 2)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 83, 747)]


def test_commodity_failed_cancel_and_close_drop_the_purchase():
    """[RED] D2: COMMODITY_PURCHASE_FAILED, CancelCommoditiesPurchase (before or after the
    Confirm), AUCTION_HOUSE_CLOSED and PLAYER_LOGOUT each drop the purchase unwritten, so a
    SUCCEEDED that follows books nothing; the cancel's base call ran; a healthy commodity
    purchase afterwards lands alone."""
    def prepare(a, cancel_before_confirm=False):
        _start(a, at=T0)
        _quote(a, at=T0 + 1)
        if not cancel_before_confirm:
            _confirm(a, at=T0 + 2)

    drops = {
        "failed": lambda a: a.commodity_purchase_failed(),
        "cancel": lambda a: a.cancel_commodities_purchase(),
        "close": lambda a: a.auction_house_closed(),
        "logout": lambda a: a.logout(),
    }
    for label, drop in drops.items():
        a = _boot()
        prepare(a)
        _at(a, T0 + 3)
        drop(a)
        _succeeded(a, at=T0 + 4)
        assert _ledger(a) == [] and "auctionLedger" not in a.char(), label
        if label == "cancel":
            assert a.purchase_base_calls()["cancel"] == 1
        _then_healthy_commodity_lands_alone(a)

    early = _boot()
    prepare(early, cancel_before_confirm=True)
    early.cancel_commodities_purchase()
    _confirm(early, at=T0 + 3)
    _succeeded(early, at=T0 + 4)
    assert _ledger(early) == [] and "auctionLedger" not in early.char()
    assert early.purchase_base_calls()["cancel"] == 1
    _then_healthy_commodity_lands_alone(early)


def test_commodity_confirm_args_must_equal_start_args():
    """[RED] D2: a Confirm whose item or quantity differs from the Start's (or is nil, secret or
    0) drops the purchase, so the SUCCEEDED that follows books nothing; a healthy commodity
    purchase afterwards lands alone."""
    for args in ((765, 82), (766, 83), (765, None), ("secret", 83), (765, 0)):
        a = _boot()
        _start(a, 765, 83, at=T0)
        _quote(a, 747, at=T0 + 1)
        _confirm(a, *args, at=T0 + 2)
        _succeeded(a, at=T0 + 3)
        assert _ledger(a) == [] and "auctionLedger" not in a.char(), args
        _then_healthy_commodity_lands_alone(a)


def test_commodity_success_without_start_confirm_or_quote_writes_nothing():
    """[RED] I2: SUCCEEDED with nothing committed writes nothing: (a) alone, (b) after Start only,
    (c) after Start and Confirm with no quote, (d) after a Confirm with no Start, a quote and
    no Start, (e) after Start and a quote with no Confirm. A healthy commodity purchase afterwards
    lands alone."""
    def alone(a):
        _succeeded(a, at=T0 + 3)

    def start_only(a):
        _start(a, at=T0)
        _succeeded(a, at=T0 + 3)

    def no_quote(a):
        _start(a, at=T0)
        _confirm(a, at=T0 + 2)
        _succeeded(a, at=T0 + 3)

    def no_start(a):
        _confirm(a, at=T0 + 2)
        _quote(a, at=T0 + 2)
        _succeeded(a, at=T0 + 3)

    def no_confirm(a):
        _start(a, at=T0)
        _quote(a, at=T0 + 1)
        _succeeded(a, at=T0 + 3)

    for i, drive in enumerate((alone, start_only, no_quote, no_start, no_confirm)):
        a = _boot()
        drive(a)
        assert _ledger(a) == [] and "auctionLedger" not in a.char(), i
        _then_healthy_commodity_lands_alone(a)


def test_commodity_unusable_quote_total_blocks_the_row():
    """[RED] D2: a quote total of 0, negative, fractional, nil or secret leaves no usable price,
    so the purchase writes nothing; no secret reaches SavedVariables; a healthy commodity purchase
    afterwards lands alone."""
    for total in (0, -5, 747.5, None, "secret"):
        a = _boot()
        _start(a, at=T0)
        _at(a, T0 + 1)
        a.commodity_price_updated(9, total)
        _confirm(a, at=T0 + 2)
        _succeeded(a, at=T0 + 3)
        _nothing(a)
        _then_healthy_commodity_lands_alone(a)


def test_commodity_requote_before_confirm_last_total_wins():
    """[RED] I2: the latest quote before Confirm prices the purchase (747 then 913 books 913); a
    quote after Confirm is ignored; a stray quote with nothing armed is not carried to the next
    Start (that purchase has no quote and writes nothing)."""
    a = _boot()
    _start(a, at=T0)
    _quote(a, 747, 9, at=T0)
    _quote(a, 913, 11, at=T0 + 1)
    _confirm(a, at=T0 + 2)
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 83, 913)]

    b = _boot()
    _start(b, at=T0)
    _quote(b, 747, at=T0 + 1)
    _confirm(b, at=T0 + 2)
    _quote(b, 999, 12, at=T0 + 2)
    _succeeded(b, at=T0 + 3)
    assert _ledger(b) == [_purchase_row(T0 + 3, 765, 83, 747)]

    c = _boot()
    _quote(c, 500, at=T0)
    _start(c, at=T0 + 1)
    _confirm(c, at=T0 + 2)
    _succeeded(c, at=T0 + 3)
    assert _ledger(c) == [] and "auctionLedger" not in c.char()
    _then_healthy_commodity_lands_alone(c)


def test_commodity_start_with_unusable_args_arms_nothing():
    """[RED] D2: Start with a nil / secret / zero / negative / fractional item or quantity arms
    nothing: the quote, an identical Confirm and SUCCEEDED write nothing (the base Start still
    ran); a healthy commodity purchase afterwards lands alone."""
    for args in ((None, 5), (765, 0), (765, -1), (765, 2.5), ("secret", 5), (765, "secret")):
        a = _boot()
        a.start_commodities_purchase(*args)
        _quote(a, 100, at=T0)
        _confirm(a, *args, at=T0 + 1)
        _succeeded(a, at=T0 + 2)
        assert _ledger(a) == [] and "auctionLedger" not in a.char(), args
        assert a.purchase_base_calls()["start"] == 1
        _then_healthy_commodity_lands_alone(a)


def test_second_start_replaces_the_first_commodity_purchase():
    """[RED] I2: a new Start replaces an unconfirmed one (the client's buy dialog holds one
    quote): Start(765, 10), a quote, Start(765, 20), a quote, Confirm(765, 20) and SUCCEEDED book
    one row of 20 at the second quote; a late Confirm(765, 10) alone books nothing more."""
    a = _boot()
    _start(a, 765, 10, at=T0)
    _quote(a, 100, 10, at=T0)
    _start(a, 765, 20, at=T0 + 1)
    _quote(a, 200, 10, at=T0 + 1)
    _confirm(a, 765, 20, at=T0 + 2)
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 20, 200)]
    _confirm(a, 765, 10, at=T0 + 4)
    _succeeded(a, at=T0 + 5)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 20, 200)]


def test_commodity_window_is_not_a_human_think_time_limit():
    """[RED] R-D: the 10 s window runs from Confirm: a Confirm 60 s after Start books, a SUCCEEDED
    10 s after Confirm books (stamped at the event) and one 11 s after drops."""
    ok = _boot()
    _start(ok, at=T0)
    _quote(ok, at=T0 + 1)
    _confirm(ok, at=T0 + 60)
    _succeeded(ok, at=T0 + 70)
    assert _ledger(ok) == [_purchase_row(T0 + 70, 765, 83, 747)]

    late = _boot()
    _start(late, at=T0)
    _quote(late, at=T0 + 1)
    _confirm(late, at=T0 + 60)
    _succeeded(late, at=T0 + 71)
    assert _ledger(late) == [] and "auctionLedger" not in late.char()
    _then_healthy_commodity_lands_alone(late)


def test_succeeded_twice_and_two_identical_commodity_buys_are_two_rows():
    """[RED] A duplicate SUCCEEDED after one commit books nothing more; two full identical
    sequences are two rows (no content dedup)."""
    a = _boot()
    _commodity(a, 765, 3, 45, at=T0)
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 3, 45)]
    _commodity(a, 765, 3, 45, at=T0 + 100)
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 3, 45),
                          _purchase_row(T0 + 103, 765, 3, 45)]


# -- 28-35: the queue --------------------------------------------------------------------------

def test_show_error_drops_oldest_pending_purchase_then_next_completion_books_second():
    """[RED] D1/D4: a refused buyout (SHOW_ERROR) drops the OLDEST pending purchase; the second
    buyout's completion books it and the refused one's late completion books nothing."""
    a = _boot()
    _announce(a, 2589, [_result(900, 2589, 5, 215, owners=("A",))])
    _announce(a, 2318, [_result(901, 2318, 4, 120, owners=("B",))])
    _bid(a, 900, 215, at=T0)
    _bid(a, 901, 120, at=T0 + 1)
    _at(a, T0 + 2)
    a.auction_error(10)
    _done(a, 901, at=T0 + 3)
    _done(a, 900, at=T0 + 3)
    assert _ledger(a) == [_purchase_row(T0 + 3, 2318, 1, 120, "B")]


def test_show_error_drops_oldest_action_of_any_kind_and_leaves_commodity():
    """[RED] R-E (0337 R7 unchanged): with a post, a buyout and a committed commodity purchase
    pending, SHOW_ERROR drops the oldest action (the post), so CREATED books nothing; the buyout
    and the commodity purchase still book at their own events. With only a buyout and a
    commodity purchase pending, SHOW_ERROR drops the buyout and leaves the commodity."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    _post_item(a, at=T0)
    _bid(a, 900, 215, at=T0 + 1)
    _start(a, at=T0 + 1)
    _quote(a, at=T0 + 1)
    _confirm(a, at=T0 + 1)
    _at(a, T0 + 2)
    a.auction_error(10)
    _created(a, 5497539, at=T0 + 2)
    _done(a, 900, at=T0 + 3)
    _succeeded(a, at=T0 + 4)
    assert _ledger(a) == [_purchase_row(T0 + 3, 2589, 1, 215, SELLER),
                          _purchase_row(T0 + 4, 765, 83, 747)]

    b = _announced(item=2589, auction=900, qty=5, buyout=215)
    _bid(b, 900, 215, at=T0)
    _start(b, at=T0)
    _quote(b, at=T0)
    _confirm(b, at=T0 + 1)
    _at(b, T0 + 2)
    b.auction_error(10)
    _done(b, 900, at=T0 + 3)
    _succeeded(b, at=T0 + 4)
    assert _ledger(b) == [_purchase_row(T0 + 4, 765, 83, 747)]


def test_show_error_with_nothing_pending_is_inert_and_post_cancel_queue_still_works():
    """[GUARD] SHOW_ERROR with nothing pending is inert; a post dropped by it books nothing at
    CREATED; the post and cancel queue works normally around it."""
    a = _boot()
    a.auction_error(10)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    _post_item(a, at=T0)
    _created(a, 5497539, at=T0 + 1)
    _move(a, -3, at=T0 + 2)
    assert _ledger(a) == [_post_row(T0, 5497539, 211785, 1, 100, deposit=3)]

    b = _boot()
    b.set_owned_auctions(OWNED)
    _post_item(b, at=T0)
    _at(b, T0 + 1)
    b.auction_error(10)
    _created(b, 5497539, at=T0 + 2)
    assert _ledger(b) == [] and "auctionLedger" not in b.char()
    _cancel(b, 5498034, at=T0 + 5)
    _canceled(b, 111, at=T0 + 6)
    assert [r["kind"] for r in _ledger(b)] == ["cancel"]
    _then_healthy_post_lands_alone(_boot())


def test_completion_does_not_book_a_pending_post_and_created_does_not_book_a_purchase():
    """[RED] D4: with a post and a buyout pending, the buyout's completion books the purchase (not
    the post) and CREATED books the post (not the purchase), each with its own timestamps."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    _post_commodity(a, 2675, 3, 15, at=T0)
    _bid(a, 900, 215, at=T0 + 1)
    _done(a, 900, at=T0 + 2)
    _created(a, 5497906, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2589, 1, 215, SELLER),
                          _post_row(T0, 5497906, 2675, 3, 45)]


def test_item_and_commodity_pending_together_each_completion_books_its_own_kind():
    """[RED] D4: a pending buyout and a committed commodity purchase book at their own events,
    in whatever order those arrive."""
    for commodity_first in (True, False):
        a = _announced()
        _bid(a, 5490764, 600, at=T0)
        _start(a, at=T0 + 1)
        _quote(a, 2075, 25, at=T0 + 1)
        _confirm(a, at=T0 + 2)
        if commodity_first:
            _succeeded(a, at=T0 + 3)
            _done(a, 5490764, at=T0 + 4)
            assert _ledger(a) == [_purchase_row(T0 + 3, 765, 83, 2075),
                                  _purchase_row(T0 + 4, 2976, 1, 600, SELLER)]
        else:
            _done(a, 5490764, at=T0 + 3)
            _succeeded(a, at=T0 + 4)
            assert _ledger(a) == [_purchase_row(T0 + 3, 2976, 1, 600, SELLER),
                                  _purchase_row(T0 + 4, 765, 83, 2075)]


def test_post_and_cancel_pipeline_unaffected_by_pending_purchase():
    """[GUARD] A pending buyout does not disturb the post and cancel pipeline: a post booked by
    CREATED lands as before, and the AUCTION_CANCELED that also fires after a purchase (with no
    cancel pending) books no cancel row."""
    a = _announced()
    a.set_owned_auctions(OWNED)
    _bid(a, 5490764, 600, at=T0)
    _post_item(a, at=T0 + 1)
    _created(a, 5497539, at=T0 + 2)
    _canceled(a, 5490764, at=T0 + 3)
    _done(a, 5490764, at=T0 + 4)
    rows = [r for r in _ledger(a) if r["kind"] != "purchase"]
    assert rows == [_post_row(T0 + 1, 5497539, 211785, 1, 100)]
    assert not [r for r in _ledger(a) if r["kind"] == "cancel"]


def test_pending_purchases_cleared_by_logout_and_reload_and_hook_installed_once():
    """[RED] D4: PLAYER_LOGOUT empties a pending buyout and a committed commodity purchase; a
    reload forgets a pending buyout and the announced keys, and after it exactly ONE hook is
    installed (a healthy buyout writes one row, not two)."""
    x = _announced()
    _bid(x, 5490764, 600, at=T0)
    x.logout()
    _done(x, 5490764, at=T0 + 1)
    assert _ledger(x) == []

    y = _boot()
    _start(y, at=T0)
    _quote(y, at=T0)
    _confirm(y, at=T0 + 1)
    y.logout()
    _succeeded(y, at=T0 + 1)
    assert _ledger(y) == []

    z = _announced()
    _bid(z, 5490764, 600, at=T0)
    z.reload()
    z.set_time(T0 + 1)
    _done(z, 5490764, at=T0 + 1)
    assert _ledger(z) == []
    _then_healthy_buyout_lands_alone(z)


def test_purchase_hooks_call_base_and_never_send_a_search():
    """[RED] D3: the purchase hooks are post-hooks (every base call ran with its arguments) and no
    search query is sent by any of them, while the purchases they arm are recorded."""
    a = _announced(item=2589, auction=900, qty=5, buyout=215)
    _bid(a, 900, 215, at=T0)
    _start(a, 765, 3, at=T0)
    _quote(a, 45, 15, at=T0)
    _confirm(a, 765, 3, at=T0 + 1)
    a.cancel_commodities_purchase()
    assert a.purchase_base_calls() == {"place_bid": 1, "start": 1, "confirm": 1, "cancel": 1}
    assert [(c["auctionID"], c["amount"]) for c in a.g.MOCK_AUC_PLACE_BID_CALLS().values()] == [
        (900, 215)]
    assert a.purchase_search_queries_sent() == 0
    _done(a, 900, at=T0 + 2)
    assert _ledger(a) == [_purchase_row(T0 + 2, 2589, 1, 215, SELLER)]


# -- 36-38: the mail route is retired --------------------------------------------------------

def test_buyer_mail_collection_writes_no_purchase_but_mail_received_still_records():
    """[RED] D6: a buyer-invoice mail collected and confirmed writes no auction-ledger row; its
    attachment still lands in the received-mail ledger exactly once."""
    a = _boot()
    a.mail_show()
    _stage_commodity_purchase(a)
    _take(a)
    assert _ledger(a) == [] and "auctionLedger" not in a.char()
    mr = a.mail_received()
    assert len(mr) == 1 and (mr[0]["itemId"], mr[0]["qty"]) == (2589, 5)
    _then_healthy_commodity_lands_alone(a)


def test_multi_attachment_commodity_mail_plus_purchase_is_one_row_end_to_end():
    """[RED] The measured failing shape, both halves together: 83 Silverleaf recorded at purchase
    time and its five-attachment mail (3, 20, 20, 20, 20; invoice quantity 83) collected one
    attachment at a time later leave exactly the one purchase row, no buyer row and five
    received-mail entries."""
    a = _boot()
    _commodity(a, 765, 83, 747, at=T0)
    a.set_time(T0 + 600)
    a.mail_show()
    _stage_mail(a, ("buyer", "Silverleaf", None, 747, 83, 0, 0, 0, 0, 0, 83, False),
                items=[{"item_id": 765, "name": "Silverleaf", "qty": n} for n in SILVERLEAF_STACKS],
                subject="Auction won: Silverleaf (83)", days_left=29.99)
    for i in range(1, len(SILVERLEAF_STACKS) + 1):
        a.take_inbox_item(1, i)
        a.confirm_collected(1, i)
    assert [e for e in a.auction_ledger() if e["kind"] == "buyer"] == []
    assert _ledger(a) == [_purchase_row(T0 + 3, 765, 83, 747)]
    assert sorted(m["qty"] for m in a.mail_received()) == sorted(SILVERLEAF_STACKS)


def test_expiry_branch_still_writes_expired_candidate():
    """[GUARD] ADR 0451 touches only the buyer branch: the measured invoice-less expiry mail still
    writes its `expired` candidate row."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a)
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0)]


# -- 39-44: the gate, the ring, the version, the profile ---------------------------------------

def test_purchase_rows_share_the_500_ring_fifo():
    """[RED] D5: purchases append to the one ring, capped at 500, the oldest evicted across kinds:
    a post then 500 commodity purchases leave the 500 purchases (the post evicted), and a 501st
    purchase evicts the first."""
    a = _boot()
    _post_commodity(a, 2675, 1, 15, at=T0)
    _created(a, 1, at=T0)
    for i in range(1, 501):
        _commodity(a, 765, 1, i, at=T0 + 20 * i)
    rows = _ledger(a)
    assert len(rows) == 500
    assert [r["kind"] for r in rows] == ["purchase"] * 500
    assert rows[0]["paid"] == 1 and rows[-1]["paid"] == 500
    _commodity(a, 765, 1, 501, at=T0 + 20 * 501)
    rows = _ledger(a)
    assert len(rows) == 500 and rows[0]["paid"] == 2 and rows[-1]["paid"] == 501


def test_saved_variables_serialization_of_purchase_row(tmp_path):
    """[RED] D5: the rows serialize and parse back with exactly the pinned keys (the commodity
    row has no counterparty), whole-number ts, qty and paid, and no secret marker."""
    from ironledger.ingest.capture.savedvars import parse_root

    a = _announced(name="Hunting Gloves")
    a.set_item_info_modern(765, "Silverleaf")
    _commodity(a, 765, 83, 747, at=T0)
    _bid(a, 5490764, 600, at=T0 + 10)
    _done(a, 5490764, at=T0 + 11)
    text = a.saved_variables_text()
    assert "__secret__" not in text
    path = tmp_path / "Ironledger_Capture.lua"
    path.write_text(text)
    ring = parse_root(path).get("chars", {}).get(f"{SUITE_REALM}.Bob", {}).get("auctionLedger", {})
    rows = [ring[k] for k in sorted(ring)]
    assert [set(r) for r in rows] == [{"kind", "ts", "itemId", "name", "qty", "paid", "flip"},
                                      {"kind", "ts", "itemId", "name", "qty", "paid",
                                       "counterparty", "flip"}]
    for r in rows:
        assert all(type(r[k]) is int for k in ("ts", "qty", "paid"))


def test_schema_version_is_at_least_117_and_written():
    """[RED] D8 (amended by ADR 0448 D7, which bumps the version past 116 for the ledger's link):
    the addon's SCHEMA_VERSION is at least 117 and is the version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 117
    assert a.db().get("v") == SCHEMA_VERSION


def test_client_without_purchase_api_still_records_posts_and_cancels():
    """[GUARD] I6/R-G: the purchase APIs are not part of the auction ledger's availability check
    (0353): a client lacking any one of them still records a post and a cancel, and
    `auctionLedger` is not reported unavailable."""
    for name in PURCHASE_API:
        a = _boot(absent_api=(name,))
        _refresh(a)
        assert "auctionLedger" not in (a.unavailable() or {}), name
        a.set_owned_auctions(OWNED)
        _post_commodity(a, at=T0)
        _created(a, 5497906, at=T0 + 1)
        _move(a, -100, at=T0 + 2)
        _cancel(a, 5498034, at=T0 + 3)
        _canceled(a, 111, at=T0 + 4)
        assert [r["kind"] for r in _ledger(a)] == ["post", "cancel"], name


def test_forever_profile_lists_the_purchase_api():
    """[GUARD] The Forever profile carries the six purchase names, measured in the 70338 UI
    source, beside the post and cancel calls (test infrastructure, written with the plan)."""
    profile = load_client_profile("forever")
    assert set(PURCHASE_API) <= set(profile["api"])
    assert set(AUCTION_API) <= set(profile["api"])
