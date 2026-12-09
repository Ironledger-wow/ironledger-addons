"""ADR 0491 D1-D2 (the addon facet) -- an item a vendor will buy is one whose tooltip shows a
sell price. Red phase (`red-phase`, ADR 0139), authoring the orchestrator's ratified plan
`0491_addon_red_plan.md` (L2 adversarial + L3 stateful designs, synthesized).

The rule is missing today: `Ironledger_Market.GetVendorPrice` / `GetLiveVendorPrice` answer the
catalog / `GetItemInfo` figure whatever the item's tooltip says, so an item the vendor will not
buy (measured: 5530 Blinding Powder, GetItemInfo sellPrice 125, tooltip one name line) reads 125.
The gate (read `C_TooltipInfo.GetItemByID(itemId)` at every call): no API -> unchanged; nil or no
lines -> nil; lines but no `Enum.TooltipDataLineType.SellPrice` line -> 0; a SellPrice line ->
today's answer (the line's PRESENCE decides, never its `price`). The Flipper inherits it through
the accessors and carries no copy.

Every `[RED]` fails on an assertion against today's behaviour (an accessor answering 125, a staged
row, a bid), never on a harness error; every `[GUARD]` passes now and must stay green.

Harness (ADR 0491 H1-H3): `Enum.TooltipDataLineType`, `Addon.set_tooltip_line_type_enum`, the
`stage_*_tooltip` helpers in `tests/ironledger_market_mock.py`, and the Ironledger_Market boot's
sellable-by-default tooltip for any id never explicitly staged.
"""
from __future__ import annotations

import pytest

from tests.auctionflipper_mock import (
    candidates,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    row_of,
    stage_commodity_search_results,
    stage_item_search_results,
    state_line_text,
)
from tests.ironledger_market_mock import (
    NAME_LINE_TYPE,
    boot_ironledger_market,
    get_vendor_price,
    link,
    replicate_row,
    request_and_answer,
    sell_price_line,
    stage_empty_tooltip,
    stage_item_info,
    stage_no_tooltip,
    stage_replicate_rows,
    stage_sellable_tooltip,
    stage_tooltip_without_lines_key,
    stage_unsellable_tooltip,
)

POWDER = 5530    # Blinding Powder, the measured unsellable item
SILK = 4337      # Thick Spider's Silk
OIL = 20744      # Minor Wizard Oil

_NAME = {"type": NAME_LINE_TYPE, "leftText": "Item"}


def _vendor(a, item_id):
    return a.g.Ironledger_Market.GetVendorPrice(item_id)


def _live(a, item_id):
    return a.g.Ironledger_Market.GetLiveVendorPrice(item_id)


def _scan(a, specs):
    """`specs`: `(item_id, vendor_price, buyout)`; one scan with one listing each, the
    item's `GetItemInfo` answering `vendor_price` (so the catalog entry reads it too)."""
    rows = []
    for item_id, vendor_price, buyout in specs:
        item_link = link(item_id, f"Item {item_id}")
        stage_item_info(a, item_link, name=f"Item {item_id}", sell_price=vendor_price)
        rows.append(replicate_row(item_id, item_link=item_link, count=1, buyout=buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def _boot(item_id=POWDER, price=125):
    a = boot_ironledger_market()
    _scan(a, [(item_id, price, 100)])
    return a


def _ids(a):
    return [c.get("itemId") for c in candidates(a)]


# ── accessors ────────────────────────────────────────────────────────────────────

def test_get_vendor_price_is_zero_when_the_tooltip_has_no_sell_price_line():
    """[RED] D1: catalog 125, tooltip one name line -> 0, never nil, never 125."""
    a = _boot(POWDER, 125)
    assert get_vendor_price(a, POWDER) == 125   # sanity: the catalog holds 125
    stage_unsellable_tooltip(a, POWDER)

    result = _vendor(a, POWDER)

    assert result is not None and result == 0


def test_get_live_vendor_price_is_zero_when_the_tooltip_has_no_sell_price_line():
    """[RED] D1: GetItemInfo sellPrice 125, tooltip one name line -> live 0."""
    a = _boot(POWDER, 125)
    stage_unsellable_tooltip(a, POWDER)

    result = _live(a, POWDER)

    assert result is not None and result == 0


def test_a_sellable_item_keeps_its_price_on_both_accessors():
    """[GUARD] D1: a SellPrice line leaves today's answers alone."""
    a = _boot(SILK, 750)
    stage_sellable_tooltip(a, SILK)

    assert _vendor(a, SILK) == 750
    assert _live(a, SILK) == 750


def test_the_sell_price_lines_own_price_is_not_the_amount():
    """[GUARD] The line's PRESENCE decides; its own `price` (999) is never the answer."""
    a = _boot(SILK, 750)
    a.set_tooltip_data(SILK, [_NAME, sell_price_line(a, price=999)])

    assert _vendor(a, SILK) == 750
    assert _live(a, SILK) == 750


def test_a_sell_price_line_without_a_price_still_counts():
    """[GUARD] A SellPrice line with no price field, or price 0, is still a sell price line."""
    a = _boot(SILK, 750)
    a.set_tooltip_data(SILK, [_NAME, sell_price_line(a)])
    assert (_vendor(a, SILK), _live(a, SILK)) == (750, 750)

    a.set_tooltip_data(SILK, [_NAME, sell_price_line(a, price=0)])
    assert (_vendor(a, SILK), _live(a, SILK)) == (750, 750)


def test_no_tooltip_data_answers_nil_on_both_accessors():
    """[RED] D1: an explicit nil from `GetItemByID` means "not available yet": nil, not 0."""
    a = _boot(POWDER, 125)
    stage_no_tooltip(a, POWDER)

    assert _vendor(a, POWDER) is None
    assert _live(a, POWDER) is None


def test_empty_tooltip_lines_answer_nil():
    """[RED] A table whose `lines` is empty, or that has no `lines` key at all, is "not
    available yet" too: nil on both accessors."""
    a = _boot(POWDER, 125)

    stage_empty_tooltip(a, POWDER)
    assert _vendor(a, POWDER) is None
    assert _live(a, POWDER) is None

    stage_tooltip_without_lines_key(a, POWDER)
    assert _vendor(a, POWDER) is None
    assert _live(a, POWDER) is None


def test_an_unsellable_item_with_no_catalog_entry_reads_zero():
    """[RED] D1: an item never scanned (no catalog entry) whose tooltip shows no sell price
    is worth 0, not nil."""
    a = boot_ironledger_market()
    stage_unsellable_tooltip(a, POWDER)

    result = _vendor(a, POWDER)

    assert result is not None and result == 0


def test_unsellable_wins_over_an_uncached_get_item_info():
    """[RED] GetItemInfo uncached + unsellable tooltip -> live 0; [GUARD] companion: the same
    uncached item with a sell price line stays nil."""
    a = boot_ironledger_market()   # never scanned, nothing staged: GetItemInfo is uncached
    stage_sellable_tooltip(a, SILK)
    assert _live(a, SILK) is None   # [GUARD] sellable + uncached: nil, as today

    stage_unsellable_tooltip(a, POWDER)
    result = _live(a, POWDER)

    assert result is not None and result == 0


def test_the_sell_price_line_is_found_in_any_position():
    """[RED] A SellPrice line is found first, last of seven, or not at all (seven other
    lines -> 0)."""
    a = _boot(POWDER, 125)
    others = [{"type": t} for t in (22, 0, 1, 2, 3, 4)]

    a.set_tooltip_data(POWDER, [sell_price_line(a)] + others)
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (125, 125)

    a.set_tooltip_data(POWDER, others + [sell_price_line(a)])
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (125, 125)

    a.set_tooltip_data(POWDER, others + [{"type": 5}])
    assert _vendor(a, POWDER) == 0
    assert _live(a, POWDER) == 0


def test_the_line_type_is_the_clients_enum_not_eleven():
    """[RED] The compared type is the client's own `Enum.TooltipDataLineType.SellPrice`:
    with SellPrice = 7 a type-7 line is the price; a lone type-11 line is not."""
    a = _boot(POWDER, 125)
    a.set_tooltip_line_type_enum({"SellPrice": 7})

    a.set_tooltip_data(POWDER, [_NAME, {"type": 7}])
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (125, 125)

    a.set_tooltip_data(POWDER, [_NAME, {"type": 11}])
    assert _vendor(a, POWDER) == 0
    assert _live(a, POWDER) == 0


def test_a_price_on_a_line_of_another_type_is_not_a_sell_price_line():
    """[RED] A line carrying a `price` field but not the SellPrice type does not count."""
    a = _boot(POWDER, 125)
    a.set_tooltip_data(POWDER, [{"type": NAME_LINE_TYPE, "price": 125}])

    assert _vendor(a, POWDER) == 0
    assert _live(a, POWDER) == 0


def test_the_tooltip_is_read_at_every_call():
    """[RED] No caching: unsellable 0, restaged sellable 125, restaged unsellable 0 again,
    on both accessors."""
    a = _boot(POWDER, 125)

    stage_unsellable_tooltip(a, POWDER)
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (0, 0)

    stage_sellable_tooltip(a, POWDER)
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (125, 125)

    stage_unsellable_tooltip(a, POWDER)
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (0, 0)


@pytest.mark.parametrize("accessor", [_vendor, _live], ids=["GetVendorPrice", "GetLiveVendorPrice"])
def test_tooltip_data_that_loads_late_answers_nil_then_zero_then_the_price(accessor):
    """[RED] A tooltip that loads in late: nil (no data), then 0 (name only), then the price
    (sell line present); one `GetItemByID` read per accessor call."""
    a = _boot(POWDER, 125)
    a.set_tooltip_sequence(POWDER, [None, [_NAME], [_NAME, sell_price_line(a)]])

    first = accessor(a, POWDER)
    second = accessor(a, POWDER)
    third = accessor(a, POWDER)

    assert first is None
    assert second == 0
    assert third == 125
    assert a.tooltip_reads(POWDER) == 3


def test_a_stale_catalog_price_from_before_the_change_reads_zero_without_a_rescan():
    """[RED] The catalog entry written before the rule ("125,...") is never rewritten, yet the
    accessor answers 0 once the tooltip shows no sell price."""
    a = _boot(POWDER, 125)
    assert any(v.startswith("125,") for v in _item_db_values(a))
    stage_unsellable_tooltip(a, POWDER)

    assert _vendor(a, POWDER) == 0
    assert any(v.startswith("125,") for v in _item_db_values(a))   # untouched, no rescan


def _item_db_values(a):
    """The catalog's item entries (its `_count_`/`_infoCount_` bookkeeping keys are not items)."""
    from tests.ironledger_market_mock import item_db
    return [v for k, v in item_db(a).items() if not str(k).startswith("_")]


def test_the_accessor_reads_the_tooltip_by_numeric_item_id():
    """[RED] Each accessor call reads `C_TooltipInfo.GetItemByID(5530)` with the numeric id."""
    a = _boot(POWDER, 125)
    before = a.tooltip_reads(POWDER)

    _vendor(a, POWDER)
    _live(a, POWDER)

    assert a.tooltip_reads(POWDER) - before == 2


def test_a_forever_client_without_c_tooltipinfo_is_unchanged():
    """[GUARD] A client lacking `C_TooltipInfo` entirely, or having it without `GetItemByID`,
    answers exactly as today."""
    a = _boot(POWDER, 125)
    a.drop_api("C_TooltipInfo.GetItemByID")
    assert (_vendor(a, POWDER), _live(a, POWDER)) == (125, 125)

    b = _boot(POWDER, 125)
    b.drop_api("C_TooltipInfo")
    assert (_vendor(b, POWDER), _live(b, POWDER)) == (125, 125)


# ── the Flipper, end to end (it inherits the rule through the accessors) ─────────────

def _boot_flipper():
    return boot_ironledger_market(client="forever", with_flipper=True)


def test_a_scan_listing_blinding_powder_below_its_item_info_price_stages_no_flip():
    """[RED] D2: 5530 at buyout 100 against GetItemInfo 125 (unsellable) stages no flip; in the
    same scan 4337 at 600 against 750 (sellable) IS staged."""
    a = _boot_flipper()
    stage_unsellable_tooltip(a, POWDER)
    stage_sellable_tooltip(a, SILK)

    _scan(a, [(POWDER, 125, 100), (SILK, 750, 600)])

    assert _ids(a) == [SILK]


def test_a_stale_catalog_entry_for_an_unsellable_item_is_not_restaged():
    """[RED] D2: staged while sellable; the tooltip then shows no sell price; a restage with
    no rescan puts no 5530 row on the board."""
    a = _boot_flipper()
    _scan(a, [(POWDER, 125, 100)])
    assert POWDER in _ids(a)   # setup sanity: a flip while sellable
    stage_unsellable_tooltip(a, POWDER)

    a.g.AuctionFlipper.Stage(True)

    assert POWDER not in _ids(a)


def test_an_item_with_no_tooltip_data_yet_stages_no_flip_and_appears_once_it_loads():
    """[RED] D2: a nil tooltip stages no row; once sellable data loads, a restage shows it."""
    a = _boot_flipper()
    stage_no_tooltip(a, POWDER)

    _scan(a, [(POWDER, 125, 100)])
    assert POWDER not in _ids(a)

    stage_sellable_tooltip(a, POWDER)
    a.g.AuctionFlipper.Stage(True)

    assert POWDER in _ids(a)


def test_one_unsellable_item_does_not_affect_the_rest_of_the_board():
    """[RED] A sellable, B unsellable, C no tooltip yet: only A is on the board."""
    a = _boot_flipper()
    stage_sellable_tooltip(a, SILK)
    stage_unsellable_tooltip(a, POWDER)
    stage_no_tooltip(a, OIL)

    _scan(a, [(SILK, 750, 600), (POWDER, 125, 100), (OIL, 500, 300)])

    assert _ids(a) == [SILK]


def _arm_item(a):
    _scan(a, [(SILK, 750, 600)])
    click_row(a, row_of(a, SILK))
    stage_item_search_results(a, SILK, [{"auctionID": 1, "buyoutAmount": 600, "quantity": 1}])
    fire_item_search_results_updated(a, SILK)


def test_the_press_refuses_an_item_that_turned_unsellable_after_staging():
    """[RED] D2 item branch: armed while sellable, then the tooltip shows no sell price (live
    0): the press places no bid and refuses with the existing "vendor price changed"."""
    a = _boot_flipper()
    _arm_item(a)
    assert state_line_text(a) == "Press to buy for 6s 0c."
    stage_unsellable_tooltip(a, SILK)

    a.g.AuctionFlipper.Execute()

    assert modern_bid_calls(a) == []
    action = last_action(a)
    assert action is not None and action.get("reason") == "vendor price changed"
    assert state_line_text(a) == "The vendor price for this item changed. Click the row again."


def test_the_press_refuses_when_the_tooltip_answers_nothing():
    """[RED] D2 item branch: an explicit nil tooltip at the press (live nil) refuses the same
    way, no bid."""
    a = _boot_flipper()
    _arm_item(a)
    stage_no_tooltip(a, SILK)

    a.g.AuctionFlipper.Execute()

    assert modern_bid_calls(a) == []
    action = last_action(a)
    assert action is not None and action.get("reason") == "vendor price changed"


def _arm_commodity_quote(a):
    """Press 1 sent: Start(4337, 5, 120), the quote awaited."""
    _scan(a, [(SILK, 750, 600)])
    click_row(a, row_of(a, SILK))
    stage_commodity_search_results(a, SILK, [{"unitPrice": 120, "quantity": 5,
                                              "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, SILK)
    a.g.AuctionFlipper.Execute()
    assert commodity_start_calls(a) == [{"itemID": SILK, "quantity": 5, "unitPrice": 120}]


def test_a_quote_landing_on_an_unsellable_item_cancels():
    """[RED] D2 commodity: the quote lands after the item turned unsellable (live 0): cancelled
    once, never confirmed, and the row leaves the board (a live 0 is an answer: unprofitable).
    With no tooltip data (live nil) it cancels once as well but the row stays (the market said
    nothing)."""
    a = _boot_flipper()
    _arm_commodity_quote(a)
    stage_unsellable_tooltip(a, SILK)

    fire_commodity_price_updated(a, 120, 600)

    assert commodity_cancel_call_count(a) == 1
    assert commodity_confirm_calls(a) == []
    assert SILK not in _ids(a)

    b = _boot_flipper()
    _arm_commodity_quote(b)
    stage_no_tooltip(b, SILK)

    fire_commodity_price_updated(b, 120, 600)

    assert commodity_cancel_call_count(b) == 1
    assert commodity_confirm_calls(b) == []
    assert SILK in _ids(b)


def test_the_confirm_press_after_the_item_turned_unsellable_cancels():
    """[RED] D2 commodity: quoted while sellable, then unsellable, press 2 confirms nothing and
    cancels once. Both accessors read 0 then, so the catalog price has not "moved" and the
    existing code names the reason "unprofitable"."""
    a = _boot_flipper()
    _arm_commodity_quote(a)
    fire_commodity_price_updated(a, 120, 600)
    assert state_line_text(a).startswith("Quote:")
    stage_unsellable_tooltip(a, SILK)

    a.g.AuctionFlipper.Execute()

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1
    action = last_action(a)
    assert action is not None and action.get("ok") is False
    assert action.get("reason") == "unprofitable"


def test_a_rescan_drops_then_restores_a_flip_as_its_tooltip_changes():
    """[RED] scan 1 sellable: a row; scan 2 unsellable: none; scan 3 sellable again: a row."""
    a = _boot_flipper()
    stage_sellable_tooltip(a, POWDER)
    _scan(a, [(POWDER, 125, 100)])
    assert POWDER in _ids(a)

    stage_unsellable_tooltip(a, POWDER)
    _scan(a, [(POWDER, 125, 100)])
    assert POWDER not in _ids(a)

    stage_sellable_tooltip(a, POWDER)
    _scan(a, [(POWDER, 125, 100)])
    assert POWDER in _ids(a)


def test_a_sellable_item_still_buys_end_to_end():
    """[GUARD] A sellable 4337 buys: the item branch places one bid at 600; the commodity branch
    confirms once."""
    a = _boot_flipper()
    _arm_item(a)
    a.g.AuctionFlipper.Execute()
    assert modern_bid_calls(a) == [{"auctionID": 1, "amount": 600}]
    assert last_action(a).get("ok") is True

    b = _boot_flipper()
    _arm_commodity_quote(b)
    fire_commodity_price_updated(b, 120, 600)
    b.g.AuctionFlipper.Execute()
    assert commodity_confirm_calls(b) == [{"itemID": SILK, "quantity": 5}]
    assert commodity_cancel_call_count(b) == 0
