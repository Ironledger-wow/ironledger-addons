"""ADR 0623 D2 -- a purchase is tagged a flip when it is made, Ironledger_Capture (Lua addon) side
(red phase, ADR 0139).

Ironledger_Capture's auction ledger (`addons/Ironledger_Capture/AuctionLedger.lua`) gains ONE field on its
`purchase` rows, `flip` (ADR 0623 D2, plan rulings):

  * The `C_AuctionHouse.PlaceBid` and `StartCommoditiesPurchase` post-hooks read, under `pcall`,
    `type(Ironledger_Market) == "table" and Ironledger_Market.flipPurchase == true` (strict `== true`; a
    raising read is false; never cached at load). The boolean rides the pending buyout (by auction
    id) / the pending commodity record and is written on the completed `purchase` row as
    `["flip"] = true|false`: ALWAYS present on a `purchase` row, never on any other kind.
  * A commodity is tagged at its START; a marker at Confirm / SUCCEEDED is ignored.
  * `SCHEMA_VERSION` 129 -> 130.

Specs drive the REAL addon through `tests/wow_addon_harness.py` (ADR 0623 additions
`set_flip_marker` / `remove_ironledger_market` / `set_ironledger_market_global` /
`set_hostile_ironledger_market`) and assert on the emitted `Ironledger_CaptureDB`.

Every `[RED]` fails today because no `flip` key is ever written; every `[GUARD]` passes today.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_auction_ledger import (OWNED, T0, _boot, _cancel, _canceled, _created,
                                             _ledger, _move, _refresh)
from tests.addons.capture.test_auction_purchase import (SELLER, _announce, _announced, _bid, _commodity,
                                               _confirm, _done, _purchase_row, _quote, _result,
                                               _start, _succeeded)
from tests.addons.capture.test_auction_purchase_vendor_price_0462 import (LINK_X, _DROPS, _buyout)
from tests.ironledger.ingest.capture.test_auction_ledger_link_0448 import _post as _post_linked
from tests.auctionflipper_mock import (ROW_CLICK_LUA, click_row, fire_commodity_price_updated,
                                       fire_commodity_purchase_succeeded,
                                       fire_item_search_results_updated, row_of)
from tests.auctionflipper_tab import TAB_LUA, install_tab_stand_ins, register_toc_templates
from tests.ironledger_market_mock import (_SELLABLE_BY_DEFAULT_LUA, ironledger_market_toc_files, ironledger_market_toc_xml_files)
from tests.suite_defaults import REALM, REALM_ID
from tests.addons.capture.test_auction_ledger import AUCTION_API, PURCHASE_API
from tests.addons.market.auction_flipper.test_modern_buy import (ITEM as COMMODITY, _arm_quote,
                                                  _stage_item_candidate)
from tests.wow_addon_harness import Addon, SCHEMA_VERSION, _toc_addon_files


def _flip(row, value):
    return {**row, "flip": value}


# -- the schema pin --------------------------------------------------------------------------

def test_schema_version_is_130_and_booted_addon_writes_it():
    """[RED] D2: the capture change is version-stamped at 130 (the file's constant and the version a
    booted addon writes)."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 130
    assert a.db().get("v") == SCHEMA_VERSION


# -- the item buyout ---------------------------------------------------------------------------

def test_buyout_under_marker_true_row_is_flip_true():
    """[RED] D2: a PlaceBid made while `Ironledger_Market.flipPurchase == true` books `flip = true`,
    although the marker is lowered again before completion."""
    a = _boot()
    _announce(a, 2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,))])
    a.set_time(T0)
    a.set_flip_marker(True)
    _bid(a, 5490764, 600, at=T0 + 1)
    a.set_flip_marker(None)
    _done(a, 5490764, at=T0 + 2)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 2, 2976, 1, 600, SELLER), True)]
    assert a.auction_ledger()[0]["flip"] is True


@pytest.mark.parametrize("setup", ["no-ironledger_market", "table-without-the-field"])
def test_buyout_without_marker_or_without_ironledger_market_is_flip_false_key_present(setup):
    """[RED] D2/D3: with no `Ironledger_Market` global, or one without the marker, the row is
    `flip = false` (the key present, `false`, not nil/0), saved as `["flip"] = false`."""
    a = _announced()
    if setup == "no-ironledger_market":
        a.remove_ironledger_market()
    else:
        a.set_flip_marker(None)
    _buyout(a)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 2, 2976, 1, 600, SELLER), False)]
    assert "flip" in a.auction_ledger()[0]
    assert a.auction_ledger()[0]["flip"] is False
    assert '["flip"] = false' in a.saved_variables_text()


_NOT_TRUE = [("marker", v) for v in (False, 1, "true", "secret", {})] + \
            [("global", v) for v in ("x", 5, True)]


@pytest.mark.parametrize("how,value", _NOT_TRUE,
                         ids=[f"{h}-{v!r}" for h, v in _NOT_TRUE])
def test_only_a_strict_true_marker_counts(how, value):
    """[RED] D2: the read is exactly `== true`: a false, a number, a string, a secret, a table, or a
    non-table `Ironledger_Market` all give `flip = false`; every purchase still books once (buyout and
    commodity), the base calls ran, and no secret leaks into the file."""
    a = _announced()
    if how == "marker":
        a.set_flip_marker(value)
    else:
        a.set_ironledger_market_global(value)
    _buyout(a)
    _commodity(a, 765, 3, 45, at=T0 + 10)
    rows = a.auction_ledger()
    assert len(_ledger(a)) == 2
    assert [r["kind"] for r in rows] == ["purchase", "purchase"]
    assert [r.get("flip") for r in rows] == [False, False]
    assert a.purchase_base_calls()["place_bid"] == 1 and a.purchase_base_calls()["start"] == 1
    assert "__secret__" not in a.saved_variables_text()


def test_hostile_marker_read_never_loses_the_purchase():
    """[RED] D2 (0462 raising-call idiom): a `Ironledger_Market` whose field read raises neither loses
    the purchase nor raises out of the client's call: the row books with `flip = false`."""
    a = _announced()
    a.set_hostile_ironledger_market()
    _buyout(a)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 2, 2976, 1, 600, SELLER), False)]
    assert a.purchase_base_calls()["place_bid"] == 1


def test_marker_is_read_at_the_hook_not_at_completion():
    """[RED] D2: the marker is read when PlaceBid is made and rides each pending buyout by auction
    id: auction 1 (marker at its bid only) is a flip, auction 2 (marker only at ITS completion) is
    not, whatever the completion order."""
    a = _boot()
    _announce(a, 2976, [_result(1, 2976, 1, 600, owners=(SELLER,))])
    _announce(a, 2318, [_result(2, 2318, 1, 120, owners=(SELLER,))])
    a.set_time(T0)
    a.set_flip_marker(True)
    _bid(a, 1, 600, at=T0 + 1)
    a.set_flip_marker(None)
    _bid(a, 2, 120, at=T0 + 2)
    a.set_flip_marker(True)
    _done(a, 2, at=T0 + 3)
    a.set_flip_marker(None)
    _done(a, 1, at=T0 + 4)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 3, 2318, 1, 120, SELLER), False),
                          _flip(_purchase_row(T0 + 4, 2976, 1, 600, SELLER), True)]


def test_rejected_place_bid_under_marker_leaves_no_residue():
    """[RED] D2/0451 arming rules: PlaceBid calls that arm nothing (a wrong amount, an unknown
    auction, a secret id) under a raised marker write no row and leave nothing the next, unmarked
    buyout inherits: it books `flip = false`."""
    a = _announced()
    a.set_flip_marker(True)
    _bid(a, 5490764, 599, at=T0)
    _bid(a, 111, 600, at=T0)
    a.place_bid("secret", 600)
    a.set_flip_marker(None)
    assert _ledger(a) == []
    _buyout(a, bid_at=T0 + 5, done_at=T0 + 6)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 6, 2976, 1, 600, SELLER), False)]


# -- the commodity purchase ---------------------------------------------------------------------

def test_commodity_flip_is_decided_at_start_and_confirm_marker_is_ignored():
    """[RED] D2: a commodity is tagged at StartCommoditiesPurchase. (A) marker at Start only: flip
    true. (B) marker only at Confirm: flip false. (C) marker at Start and Confirm: true."""
    a = _boot()
    a.set_time(T0)
    a.set_flip_marker(True)
    _start(a, 765, 83, at=T0)
    a.set_flip_marker(None)
    _quote(a, 747, 9, at=T0 + 1)
    _confirm(a, 765, 83, at=T0 + 2)
    _succeeded(a, at=T0 + 3)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 3, 765, 83, 747), True)]

    b = _boot()
    b.set_time(T0)
    _start(b, 765, 83, at=T0)
    _quote(b, 747, 9, at=T0 + 1)
    b.set_flip_marker(True)
    _confirm(b, 765, 83, at=T0 + 2)
    _succeeded(b, at=T0 + 3)
    b.set_flip_marker(None)
    assert _ledger(b) == [_flip(_purchase_row(T0 + 3, 765, 83, 747), False)]

    c = _boot()
    c.set_time(T0)
    c.set_flip_marker(True)
    _start(c, 765, 83, at=T0)
    _quote(c, 747, 9, at=T0 + 1)
    _confirm(c, 765, 83, at=T0 + 2)
    _succeeded(c, at=T0 + 3)
    assert _ledger(c) == [_flip(_purchase_row(T0 + 3, 765, 83, 747), True)]


def test_second_start_replaces_the_flip_tag_with_its_own():
    """[RED] D2 (0462 "a second Start re-reads"): (a) a flip Start of item 765 replaced by an
    unmarked Start of 2589 books 2589 as false; (b) an unmarked Start replaced by a marked Start of
    the same item books true; (c) a flip Start dropped by a Confirm of another item leaves the next
    unmarked purchase false."""
    a = _boot()
    a.set_flip_marker(True)
    _start(a, 765, 3, at=T0)
    a.set_flip_marker(None)
    _start(a, 2589, 5, at=T0 + 1)
    _quote(a, 215, 43, at=T0 + 2)
    _confirm(a, 2589, 5, at=T0 + 3)
    _succeeded(a, at=T0 + 4)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 4, 2589, 5, 215), False)]

    b = _boot()
    _start(b, 765, 83, at=T0)
    b.set_flip_marker(True)
    _start(b, 765, 83, at=T0 + 1)
    b.set_flip_marker(None)
    _quote(b, 747, 9, at=T0 + 2)
    _confirm(b, 765, 83, at=T0 + 3)
    _succeeded(b, at=T0 + 4)
    assert _ledger(b) == [_flip(_purchase_row(T0 + 4, 765, 83, 747), True)]

    c = _boot()
    c.set_flip_marker(True)
    _start(c, 765, 3, at=T0)
    c.set_flip_marker(None)
    _confirm(c, 2589, 5, at=T0 + 1)
    _start(c, 765, 3, at=T0 + 2)
    _quote(c, 45, 15, at=T0 + 3)
    _confirm(c, 765, 3, at=T0 + 4)
    _succeeded(c, at=T0 + 5)
    assert _ledger(c) == [_flip(_purchase_row(T0 + 5, 765, 3, 45), False)]


@pytest.mark.parametrize("terminator", sorted(_DROPS))
def test_dropped_flip_commodity_leaves_no_flip_for_the_next_purchase(terminator):
    """[RED] D2/0451 drop semantics: a flip commodity purchase dropped (failed, cancelled, closed,
    logout) leaves nothing the next UNMARKED purchase inherits: exactly one row, `flip = false`."""
    a = _boot()
    a.set_flip_marker(True)
    _start(a, 765, 3, at=T0)
    a.set_flip_marker(None)
    _quote(a, 45, 15, at=T0 + 1)
    _confirm(a, 765, 3, at=T0 + 2)
    a.set_time(T0 + 3)
    _DROPS[terminator](a)
    _commodity(a, 765, 3, 45, at=T0 + 100)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 103, 765, 3, 45), False)]


def test_dropped_buyout_after_show_error_does_not_leak_flip():
    """[RED] D2: a flip buyout refused by AUCTION_HOUSE_SHOW_ERROR is dropped; the next unmarked
    buyout books `flip = false` and the dropped auction's late completion books nothing."""
    a = _boot()
    _announce(a, 2976, [_result(1, 2976, 1, 600, owners=(SELLER,))])
    _announce(a, 2318, [_result(2, 2318, 1, 120, owners=(SELLER,))])
    a.set_flip_marker(True)
    _bid(a, 1, 600, at=T0)
    a.set_flip_marker(None)
    a.set_time(T0 + 1)
    a.auction_error(10)
    _bid(a, 2, 120, at=T0 + 5)
    _done(a, 2, at=T0 + 6)
    _done(a, 1, at=T0 + 7)
    assert _ledger(a) == [_flip(_purchase_row(T0 + 6, 2318, 1, 120, SELLER), False)]


# -- scope: only purchases, and the gates unchanged ---------------------------------------------

def test_only_purchase_rows_carry_flip_under_a_raised_marker():
    """[RED] D2/D3: with the marker raised throughout, a post, a cancel and a sold notification keep
    their exact old key sets (no `flip`), while the purchase row carries `flip = true`."""
    a = _boot()
    a.set_owned_auctions(OWNED)
    a.set_flip_marker(True)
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
    assert [k for k, r in by_kind.items() if "flip" in r] == ["purchase"]
    assert by_kind["purchase"]["flip"] is True


def test_flip_tag_survives_reload_and_is_set_after_a_reload_boot():
    """[RED] D2: a saved `flip = true` row survives a `/reload`; and Ironledger_Market appearing AFTER
    the addon loaded (no global at load, the marker raised later) still tags the next buyout true:
    the global is read at hook time, never cached at load."""
    a = _announced()
    a.set_flip_marker(True)
    _buyout(a)
    assert a.auction_ledger()[0]["flip"] is True
    a.reload()
    assert a.auction_ledger()[0]["flip"] is True
    a.remove_ironledger_market()
    _announce(a, 2318, [_result(2, 2318, 1, 120, owners=(SELLER,))])
    a.set_flip_marker(True)
    _bid(a, 2, 120, at=T0 + 50)
    _done(a, 2, at=T0 + 51)
    assert [r["flip"] for r in a.auction_ledger()] == [True, True]


# -- the flipper and the tracker booted together (ADR 0623 Context: the marker is visible to the
# hook and to no other purchase) --------------------------------------------------------------

def _boot_flipper_with_tracker(order):
    """The REAL Ironledger_Capture and the REAL Ironledger_Market + Vendor Flipper in one Lua runtime, in
    either toc order (`order` is "tracker-first" or "flipper-first")."""
    ct, ms = _toc_addon_files(), ironledger_market_toc_files(with_flipper=True)
    paths = ct + ms if order == "tracker-first" else ms + ct
    a = Addon(client="forever", addon_path=paths, pre_lua=TAB_LUA,
              present_api=tuple(AUCTION_API + PURCHASE_API))
    install_tab_stand_ins(a)
    register_toc_templates(a, ironledger_market_toc_xml_files(with_flipper=True))
    a.lua.execute(ROW_CLICK_LUA)
    a.g.MOCK_SET_REALM(REALM)
    a.add_unit("player", f"Player-{REALM_ID}-00000001", "Bob", "MAGE", 60)
    a.g.MOCK_SET_MONEY(10_000_000)
    a.lua.execute(_SELLABLE_BY_DEFAULT_LUA)
    a.set_time(T0)
    return a


@pytest.mark.parametrize("order", ["tracker-first", "flipper-first"])
def test_flipper_press_through_real_tracker_tags_a_buyout_flip_and_a_hand_buy_not(order):
    """[RED] D1+D2 end to end: the flipper's buyout press (auction 5490764 of item 2976 at 600) is
    booked `flip = true`; a hand buy of another auction (777, item 2318 at 120) made straight through
    `C_AuctionHouse.PlaceBid`, as the native Buy tab does, is booked `flip = false`; the marker is
    nil after every call."""
    a = _boot_flipper_with_tracker(order)
    _stage_item_candidate(a)
    click_row(a, row_of(a, 2976))
    a.set_item_search_results(2976, [_result(5490764, 2976, 1, 600, owners=(SELLER,))])
    fire_item_search_results_updated(a, 2976)
    a.g.AuctionFlipper.Execute()
    assert a.g.Ironledger_Market.flipPurchase is None
    a.set_time(T0 + 1)
    a.purchase_completed(5490764)

    _announce(a, 2318, [_result(777, 2318, 1, 120, owners=(SELLER,))])
    a.set_time(T0 + 2)
    a.place_bid(777, 120)
    assert a.g.Ironledger_Market.flipPurchase is None
    a.set_time(T0 + 3)
    a.purchase_completed(777)

    rows = [r for r in a.auction_ledger() if r["kind"] == "purchase"]
    assert [(r["itemId"], r["paid"], r.get("flip")) for r in rows] == [(2976, 600, True),
                                                                       (2318, 120, False)]


@pytest.mark.parametrize("order", ["tracker-first", "flipper-first"])
def test_flipper_commodity_flow_through_real_tracker_is_flip_true_and_a_following_hand_commodity_is_false(order):
    """[RED] D1+D2 end to end: the flipper's commodity flow (Start press, quote, Confirm press,
    SUCCEEDED) books `flip = true`; a following commodity purchase made directly through the client
    calls books `flip = false`."""
    a = _boot_flipper_with_tracker(order)
    _arm_quote(a)
    fire_commodity_price_updated(a, 43, 215)
    a.g.AuctionFlipper.Execute()
    a.set_time(T0 + 5)
    fire_commodity_purchase_succeeded(a)

    a.set_time(T0 + 10)
    a.start_commodities_purchase(765, 3)
    a.set_time(T0 + 11)
    a.commodity_price_updated(15, 45)
    a.confirm_commodities_purchase(765, 3)
    a.set_time(T0 + 12)
    a.commodity_purchase_succeeded()

    rows = [r for r in a.auction_ledger() if r["kind"] == "purchase"]
    assert [(r["itemId"], r["qty"], r["paid"], r.get("flip")) for r in rows] == [
        (COMMODITY, 5, 215, True), (765, 3, 45, False)]
