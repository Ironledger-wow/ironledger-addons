"""ADR 0456 D3 + D4 -- RED phase (`red-phase`, ADR 0139): the Vendor Flips board
remembers what it learned about its scan. Authored from the orchestrator's synthesized
plan (the union of the L1 contract / L2 adversarial / L3 stateful planners, deduplicated;
overlapping tests are kept once, in their parametrized `via in restage|reopen|reload`
form) and the binding "Rulings at implementation" R1-R6, against
`addons/Ironledger_Market/Features/AuctionFlipper.lua`, modern arm (Forever).

What is missing today: every `Stage()` rebuilds the board from the scan alone, so a
purchase the client confirmed, or a row the live search ruled out, comes back at the
next restage / close and reopen / `/reload`; nothing writes `AuctionFlipperDB`, and
the .toc declares only `Ironledger_MarketDB`. Every [RED] below fails on a board assertion
(the bought row is back, the gone row is back) or on the missing record, never on a
harness error. [GUARD] tests pass today and must stay green (they pin the operator's
caution: only server evidence hides a row, and a record that is not the expected shape
hides nothing).

Same scan vs newer scan: the harness server clock is constant, so a scan landed without
moving it first shares the old scan's timestamp and is the SAME scan; every spec that
needs a newer scan goes through `land_newer_scan`, which moves the clock first.

Record shape (R5): `AuctionFlipperDB.record = { realm, faction, ts, bought = {[rowKey] =
units}, gone = {[rowKey] = true} }` (keyed by row key since ADR 0607). Specs assert through the board wherever they can;
only the shape, defensive-read and ownership specs touch the record.

Lens origin tags: L1 = contract, L2 = adversarial, L3 = stateful.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import copy
import pathlib

import pytest

from tests.addons.market.auction_flipper.auctionflipper_board import (
    B2,
    FILLER_HIGH,
    FILLER_LOW,
    GOOEY,
    HUNT,
    answer_commodity,
    answer_item,
    bags,
    boot,
    buy_commodity,
    buy_item,
    cols,
    count_of,
    fire_purchase_completed,
    fire_show_error,
    flipper_db,
    gooey_board,
    ids,
    land_newer_scan,
    matching_record,
    plain_row_key,
    press,
    record_of,
    reload_ah,
    reopen_ah,
    restage,
    seed_flipper_db,
    stage_board,
    world_w,
)
from tests.auctionflipper_mock import (
    click_row,
    commodity_confirm_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    row_of,
    staged_scan_ts,
    state_line_text,
)
from tests.ironledger_market_mock import (
    db,
    link,
    replicate_row,
    request_and_answer,
    set_realm_id,
    stage_replicate_rows,
)
from tests.suite_defaults import REALM_ID

ROOT = REPO_ROOT
VIA = ["restage", "reopen", "reload"]


def go(a, via):
    """Return to the board by the named route: a same-scan restage, a close and reopen
    inside the interval, or a `/reload` (no close first)."""
    if via == "restage":
        restage(a)
    elif via == "reopen":
        reopen_ah(a)
    else:
        reload_ah(a)


def board_snapshot(a):
    """Every row's id and rendered columns, in board order."""
    return [(i, cols(a, i)) for i in ids(a)]


def _fresh_world_w():
    a = boot()
    world_w(a)
    return a


# ── commodity purchases are remembered, cheapest listings first ─────────────────────

@pytest.mark.parametrize("via", VIA)
def test_a_partial_commodity_buy_is_remembered_cheapest_listings_first(via):
    """[RED] D3 (L1/L2/L3): B2 = 3@10c, 4@16c, 2@19c (V=20). Buying 5 takes the 3@10c
    listing and 2 of the 4@16c one; the remainder is 2@16c + 2@19c: count 4, price
    each 16c, total 8 + 2 = +10c -- right after the buy and again after the return. The
    other rows are untouched."""
    a = _fresh_world_w()
    others = [r for r in board_snapshot(a) if r[0] != B2]
    buy_commodity(a, B2, 5, 10)
    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("4", "+10c")

    go(a, via)

    assert cols(a, B2)[0::3] == ("4", "+10c")
    assert cols(a, B2)[1] == "16c"
    assert [r for r in board_snapshot(a) if r[0] != B2] == others


@pytest.mark.parametrize("via", VIA)
def test_a_fully_bought_commodity_row_is_gone_after_every_return(via):
    """[RED] D3 (L1/L2/L3): all nine B2 units bought -> no row after the return, and the
    rest of the board keeps its order."""
    a = _fresh_world_w()
    before = ids(a)
    buy_commodity(a, B2, 9, 10)
    assert B2 not in ids(a), "arrange: the live decrement already removed the row"

    go(a, via)

    assert B2 not in ids(a)
    assert ids(a) == [i for i in before if i != B2]


@pytest.mark.parametrize("units,count,total", [(7, "2", "+2c"), (4, "5", "+14c")])
def test_a_listing_keeps_its_exact_remainder_after_a_restage(units, count, total):
    """[RED] D3 / 0452 R2 (L2): 7 units = 3@10c + 4@16c leaves only the 2@19c listing
    (2, +2c); 4 units = 3@10c + 1 of the 4@16c leaves 3@16c + 2@19c (5, floor(16 x 3/4) +
    2 = +14c) -- before and after the restage."""
    a = _fresh_world_w()
    buy_commodity(a, B2, units, 10)
    assert (cols(a, B2)[0], cols(a, B2)[3]) == (count, total)

    restage(a)

    assert (cols(a, B2)[0], cols(a, B2)[3]) == (count, total)


def test_two_commodity_purchases_accumulate_across_a_reload():
    """[RED] D3/D4 (L2/L3): 3 units bought, `/reload`, 2 more bought, `/reload`: the
    first leaves 6 units / +18c, the second 4 units / +10c (3@10c, then 2 of the 4@16c),
    and each survives its reload."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 3, 10)
    reload_ah(a)
    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("6", "+18c")

    buy_commodity(a, B2, 2, 16)
    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("4", "+10c")
    reload_ah(a)

    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("4", "+10c")


def test_two_purchases_of_one_item_in_a_session_accumulate_on_a_restage():
    """[RED] D3 (L2): Gooey (9 units): buy 2, then buy 3 -> a restage shows 4."""
    a = boot()
    gooey_board(a)
    buy_commodity(a, GOOEY, 2, 10)
    buy_commodity(a, GOOEY, 3, 10)
    assert count_of(a, GOOEY) == "4"

    restage(a)

    assert count_of(a, GOOEY) == "4"


def test_bought_units_beyond_what_the_scan_holds_remove_the_row_and_nothing_else():
    """[RED] D3/R5 (L2): a record that says 12 Gooey units were bought when the scan
    holds 9 removes the Gooey row only; every other row is untouched."""
    a = boot()
    gooey_board(a)
    others = [r for r in board_snapshot(a) if r[0] != GOOEY]
    seed_flipper_db(a, {"record": matching_record(a, bought={plain_row_key(GOOEY): 12})})

    restage(a)

    assert GOOEY not in ids(a)
    assert board_snapshot(a) == others


def test_a_repeated_success_event_records_once_and_a_bare_one_records_nothing():
    """[RED for the repeat, GUARD for the bare one] D2/D3 (L2): after buying 3 a second
    COMMODITY_PURCHASE_SUCCEEDED with no quote in flight changes nothing, in the session
    and after a restage; a SUCCEEDED on a fresh board records nothing."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 3, 10)
    fire_commodity_purchase_succeeded(a)
    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("6", "+18c")

    restage(a)
    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("6", "+18c")

    b = _fresh_world_w()
    fire_commodity_purchase_succeeded(b)
    restage(b)
    assert cols(b, B2)[0] == "9"


# ── item buyouts are remembered ──────────────────────────────────────────────────────

@pytest.mark.parametrize("via", VIA)
def test_confirmed_item_buyouts_are_remembered_one_cheapest_auction_at_a_time(via):
    """[RED] D2+D3 (L1/L2/L3): HUNT = 500/600/650 (V=700). A confirmed buy of the 500
    auction leaves (2, 6s 0c, +1s 0c, +1s 50c); a second leaves (1, 6s 50c, +50c, +50c);
    each holds across the return, and the third takes the row off the board."""
    a = _fresh_world_w()
    buy_item(a, HUNT, 1, 500)
    assert cols(a, HUNT) == ("2", "6s 0c", "+1s 0c", "+1s 50c")
    go(a, via)
    assert cols(a, HUNT) == ("2", "6s 0c", "+1s 0c", "+1s 50c")

    buy_item(a, HUNT, 2, 600)
    assert cols(a, HUNT) == ("1", "6s 50c", "+50c", "+50c")
    go(a, via)
    assert cols(a, HUNT) == ("1", "6s 50c", "+50c", "+50c")

    buy_item(a, HUNT, 3, 650)
    go(a, via)
    assert HUNT not in ids(a)


def test_an_unconfirmed_item_buyout_is_not_remembered():
    """[RED] D2 (L1/L2): PlaceBid sent, the client never confirms: a reopen and a
    reload both show the row whole, and the saved file says nothing about it."""
    a = _fresh_world_w()
    buy_item(a, HUNT, 1, 500, complete=False)
    assert cols(a, HUNT)[0] == "3", "arrange: the press itself retires nothing (D2)"

    reopen_ah(a)
    assert cols(a, HUNT)[0] == "3"
    reload_ah(a)
    assert cols(a, HUNT)[0] == "3"
    record = record_of(a)
    assert not (record or {}).get("bought")


def test_an_item_buyout_that_errors_is_not_remembered():
    """[RED] D2/R3 (L1/L2): SHOW_ERROR after the press, then a late completion: nothing
    is recorded -- the row is whole after a reload, and the record holds no bought
    units."""
    a = _fresh_world_w()
    buy_item(a, HUNT, 1, 500, complete=False)
    assert cols(a, HUNT)[0] == "3", "arrange: the press itself retires nothing (D2)"
    fire_show_error(a, 10)
    fire_purchase_completed(a, 1)

    reload_ah(a)

    assert cols(a, HUNT)[0] == "3"
    assert not (record_of(a) or {}).get("bought")


def test_a_confirmed_item_buy_comes_off_the_cheapest_listing_after_a_close_and_reopen():
    """[RED] D3 (L2): three one-unit auctions at 10c, 11c, 12c (V high): buy one, close,
    reopen: 2 left, priced from the 11c listing (not the 10c one)."""
    a = boot()
    stage_board(a, [(HUNT, "Hunting Gloves", 700, [(1, 10), (1, 11), (1, 12)]),
                    (FILLER_LOW, "Filler Low", 200, [(1, 195)])])
    buy_item(a, HUNT, 7, 10)
    assert count_of(a, HUNT) == "2"

    reopen_ah(a)

    assert cols(a, HUNT)[0:2] == ("2", "11c")


# ── gone: a live answer that found nothing profitable ───────────────────────────────

@pytest.mark.parametrize("via", VIA)
def test_a_commodity_search_with_no_profitable_tier_is_remembered_gone(via):
    """[RED] D3/0323 R8 (L1/L2/L3): the live tiers are all at or above vendor (25 >=
    20): the row leaves the board and stays off it after the return; the other rows are
    unchanged."""
    a = _fresh_world_w()
    others = [r for r in board_snapshot(a) if r[0] != B2]
    bags(a, B2)
    answer_commodity(a, B2, [{"unitPrice": 25, "quantity": 50, "timeLeftSeconds": 1000}])
    assert state_line_text(a) == "Test Belt no longer available."
    assert B2 not in ids(a)

    go(a, via)

    assert B2 not in ids(a)
    assert board_snapshot(a) == others


@pytest.mark.parametrize("via", VIA)
def test_an_item_search_with_no_profitable_result_is_remembered_gone(via):
    """[RED] D3/0323 R8 (L1/L2/L3): the only live auction asks 750 >= vendor 700."""
    a = _fresh_world_w()
    others = [r for r in board_snapshot(a) if r[0] != HUNT]
    answer_item(a, HUNT, [{"auctionID": 300, "buyoutAmount": 750, "quantity": 1,
                           "timeLeft": 1}])
    assert HUNT not in ids(a)

    go(a, via)

    assert HUNT not in ids(a)
    assert board_snapshot(a) == others


@pytest.mark.parametrize("via", VIA)
def test_an_unprofitable_quote_removal_is_remembered(via):
    """[RED] D1+D3 (L1/L2/L3): the row an unprofitable quote removed stays off the board
    after a restage, a close and reopen, and a `/reload` with no close before it."""
    a = _fresh_world_w()
    others = [r for r in board_snapshot(a) if r[0] != B2]
    bags(a, B2)
    answer_commodity(a, B2, [{"unitPrice": 10, "quantity": 5, "timeLeftSeconds": 1000}])
    press(a)
    fire_commodity_price_updated(a, 25, 125)   # 125 >= vendor(20) x 5 = 100
    assert B2 not in ids(a), "arrange: D1 must have removed the row"

    go(a, via)

    assert B2 not in ids(a)
    assert board_snapshot(a) == others


def test_an_item_and_a_commodity_are_judged_per_item_id_not_per_name():
    """[RED] D3 (L2): two commodities both named 'Linen Cloth' (ids 2589, 2590): a gone
    verdict and a bought one for 2589 leave 2590 untouched, after a reopen and a
    reload."""
    a = boot()
    stage_board(a, [(2589, "Linen Cloth", 20, [(3, 30)]),
                    (2590, "Linen Cloth", 20, [(3, 30)])])
    bags(a, 2589)
    answer_commodity(a, 2589, [{"unitPrice": 25, "quantity": 50, "timeLeftSeconds": 1000}])
    assert 2589 not in ids(a)

    reopen_ah(a)
    reload_ah(a)

    assert 2589 not in ids(a)
    assert count_of(a, 2590) == "3"

    b = boot()
    stage_board(b, [(2589, "Linen Cloth", 20, [(3, 30)]),
                    (2590, "Linen Cloth", 20, [(3, 30)])])
    buy_commodity(b, 2589, 2, 10)
    reopen_ah(b)
    assert count_of(b, 2589) == "1"
    assert count_of(b, 2590) == "3"


def test_a_bought_item_then_ruled_out_is_gone():
    """[RED] D3 (L2): units bought, then a later live answer finds nothing profitable:
    the row is gone after a reopen."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 3, 10)
    bags(a, B2)
    answer_commodity(a, B2, [{"unitPrice": 25, "quantity": 50, "timeLeftSeconds": 1000}])
    assert B2 not in ids(a)

    reopen_ah(a)

    assert B2 not in ids(a)


def test_one_items_removal_does_not_touch_another_items_bought_units():
    """[RED] D3 (L2): Gooey has 5 units bought, Filler Low is ruled out by a live answer,
    Filler High is untouched: a restage shows [Filler High, Gooey] at 1 and 4."""
    a = boot()
    gooey_board(a)
    buy_commodity(a, GOOEY, 5, 10)
    bags(a, FILLER_LOW)
    answer_commodity(a, FILLER_LOW, [{"unitPrice": 250, "quantity": 5,
                                      "timeLeftSeconds": 1000}])
    assert FILLER_LOW not in ids(a), "arrange: the live answer ruled the filler out"

    restage(a)

    assert ids(a) == [FILLER_HIGH, GOOEY]
    assert (count_of(a, FILLER_HIGH), count_of(a, GOOEY)) == ("1", "4")


def test_a_put_back_clears_only_the_gone_mark_never_the_bought_units():
    """[RED] D3/R6 (L2/L3): the scan's one HUNT unit is bought; a later live answer puts
    the row back for a different auction; the put-back is a transient live view, so a
    restage shows nothing (1 of 1 scan units was bought)."""
    a = boot()
    stage_board(a, [(HUNT, "Hunting Gloves", 700, [(1, 600)]),
                    (FILLER_LOW, "Filler Low", 200, [(1, 195)])])
    buy_item(a, HUNT, 1, 600)
    assert HUNT not in ids(a)
    answer_item(a, HUNT, [{"auctionID": 2, "buyoutAmount": 650, "quantity": 1,
                           "timeLeft": 1}], click=False)
    assert cols(a, HUNT) == ("1", "6s 50c", "+50c", "+50c"), "arrange: put back"

    restage(a)

    assert HUNT not in ids(a)


# ── evidence only: nothing else is a verdict ────────────────────────────────────────

def _stop_at(a, stop):
    """Drive the B2 commodity flow only as far as `stop`."""
    bags(a, B2)
    answer_commodity(a, B2, [{"unitPrice": 10, "quantity": 9, "timeLeftSeconds": 1000}])
    if stop == "answered":
        return
    press(a)                                  # Start(B2, 9, 10)
    if stop == "start_sent":
        return
    if stop == "closed_during_quote":
        a.fire("AUCTION_HOUSE_CLOSED")
        return
    if stop == "other_row_clicked":
        click_row(a, row_of(a, FILLER_HIGH))
        return
    fire_commodity_price_updated(a, 10, 90)   # a profitable quote lands
    if stop == "quote_landed":
        return
    press(a)                                  # Confirm(B2, 9), no SUCCEEDED
    assert stop == "confirm_pressed"
    assert commodity_confirm_calls(a)


@pytest.mark.parametrize("stop", ["answered", "start_sent", "quote_landed",
                                  "confirm_pressed", "closed_during_quote",
                                  "other_row_clicked"])
def test_a_buy_that_is_not_confirmed_records_nothing(stop):
    """[GUARD] D2/D3 (L1/L2): the commodity flow stopped before the client's confirmation
    (or cancelled by a close / another row): a reopen and a `/reload` both show the
    whole scan board, and no bought units or gone marks are saved. Passes today (nothing
    is saved at all) and is the ratchet on the operator's caution: only server evidence
    hides a row."""
    a = _fresh_world_w()
    fresh = board_snapshot(a)
    _stop_at(a, stop)

    reopen_ah(a)
    assert board_snapshot(a) == fresh
    reload_ah(a)
    assert board_snapshot(a) == fresh
    assert not (record_of(a) or {}).get("bought")
    assert not (record_of(a) or {}).get("gone")


@pytest.mark.parametrize("via", ["restage", "reload"])
def test_a_money_capped_buy_is_never_remembered_gone(via):
    """[GUARD] D3/0323 R8 (L1/L2/L3): a profitable live answer capped to zero by gold
    is NOT a market verdict -- the row stays and survives the return at its full scan
    count. (ADR 0476: bag space no longer caps, so the bag leg is gone.)"""
    a = _fresh_world_w()
    bags(a, B2)
    a.g.MOCK_SET_MONEY(0)
    answer_commodity(a, B2, [{"unitPrice": 10, "quantity": 5, "timeLeftSeconds": 1000}])
    assert state_line_text(a) == "Not enough money for one unit."
    a.g.MOCK_SET_MONEY(10_000_000)

    go(a, via)

    assert cols(a, B2)[0] == "9"
    assert B2 in ids(a)


# ── the operator's story, end to end ────────────────────────────────────────────────

def test_buy_close_come_back_shows_only_what_is_left_and_it_stays_buyable():
    """[RED] D3 (L1/L2/L3), the reported flow: buy 5 B2 units and one HUNT auction, close,
    reopen inside the interval (no new scan): the board shows B2 with 4 and HUNT with 2,
    the other rows untouched, B2 can be clicked, searched and bought out, and a fully
    bought row is never offered again."""
    a = _fresh_world_w()
    fillers = [r for r in board_snapshot(a) if r[0] in (FILLER_HIGH, FILLER_LOW)]
    buy_commodity(a, B2, 5, 10)
    buy_item(a, HUNT, 1, 500)

    reopen_ah(a)

    assert cols(a, B2)[0::3] == ("4", "+10c")
    assert cols(a, HUNT) == ("2", "6s 0c", "+1s 0c", "+1s 50c")
    assert [r for r in board_snapshot(a) if r[0] in (FILLER_HIGH, FILLER_LOW)] == fillers
    buy_commodity(a, B2, 4, 16)
    assert B2 not in ids(a)
    reopen_ah(a)
    assert B2 not in ids(a)


# ── a newer scan, another realm or faction: the record is forgotten ──────────────────

def _spend_everything(a):
    """Five B2 units bought, one filler ruled out, one HUNT auction bought."""
    buy_commodity(a, B2, 5, 10)
    bags(a, FILLER_LOW)
    answer_commodity(a, FILLER_LOW, [{"unitPrice": 250, "quantity": 5,
                                      "timeLeftSeconds": 1000}])
    buy_item(a, HUNT, 1, 500)
    assert (count_of(a, B2), count_of(a, HUNT)) == ("4", "2")
    assert FILLER_LOW not in ids(a)


def test_a_newer_scan_discards_every_verdict_even_for_the_same_realm_and_faction():
    """[RED] D3 (L1/L2/L3): the new scan is ground truth -- the same listings come back
    whole (B2 9, HUNT 3, the ruled-out filler present), a further restage and a reload
    do not resurrect the old record."""
    a = _fresh_world_w()
    full = board_snapshot(a)
    _spend_everything(a)
    restage(a)
    assert (count_of(a, B2), count_of(a, HUNT)) == ("4", "2"), "arrange: remembered"
    assert FILLER_LOW not in ids(a)

    land_newer_scan(a)

    assert board_snapshot(a) == full
    restage(a)
    assert board_snapshot(a) == full
    reload_ah(a)
    assert board_snapshot(a) == full


def test_the_old_bought_units_are_not_subtracted_from_a_changed_new_scan():
    """[RED] D3 (L3): a new scan in which B2 holds only 2@38 shows 2 units / +2c, not the
    old record's 5 bought units taken off it."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 5, 10)
    restage(a)
    assert count_of(a, B2) == "4", "arrange: remembered under the same scan"
    stage_board_rows = [replicate_row(B2, item_link=link(B2, "Test Belt"), count=2,
                                      buyout=38)]
    stage_replicate_rows(a, stage_board_rows)

    land_newer_scan(a)

    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("2", "+2c")


def test_a_scan_one_second_later_is_a_different_scan():
    """[RED] D3 (L2): the scan key is exact, not fuzzy -- ts + 1 is another scan."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 5, 10)
    restage(a)
    assert count_of(a, B2) == "4", "arrange: remembered under the same scan"

    land_newer_scan(a, dt=1)

    assert count_of(a, B2) == "9"


def test_the_same_timestamp_under_another_faction_does_not_apply_the_record():
    """[RED] D3/R5 (L2): the record is keyed by faction as well as ts."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 5, 10)
    restage(a)
    assert count_of(a, B2) == "4", "arrange: remembered under the same scan"
    a.set_faction("Horde")

    restage(a)

    assert count_of(a, B2) == "9"


def test_the_same_timestamp_on_another_realm_does_not_apply_the_record():
    """[RED] D3/R5 (L2): the record is keyed by realm as well as ts -- the same rows
    scanned on another realm at the same timestamp show whole."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 5, 10)
    restage(a)
    assert count_of(a, B2) == "4", "arrange: remembered under the same scan"
    set_realm_id(a, REALM_ID + 1)   # ADR 0481: another realm is another realm id
    request_and_answer(a)

    assert count_of(a, B2) == "9"


def test_a_confirmation_after_a_restage_from_a_newer_scan_is_not_booked_against_it():
    """[RED] R4 (L3): the commodity buy was confirmed under the OLD scan; the success
    event arrives after a newer scan landed. That scan is ground truth, so the new board
    shows B2 whole, now and after a further restage."""
    a = _fresh_world_w()
    bags(a, B2)
    answer_commodity(a, B2, [{"unitPrice": 10, "quantity": 5, "timeLeftSeconds": 1000}])
    press(a)
    fire_commodity_price_updated(a, 10, 50)
    press(a)
    assert commodity_confirm_calls(a)
    land_newer_scan(a)

    fire_commodity_purchase_succeeded(a)

    assert count_of(a, B2) == "9"
    restage(a)
    assert count_of(a, B2) == "9"


def test_a_confirmation_after_a_restage_from_the_same_scan_is_recorded():
    """[RED] R4 (L3): the same shape, but the restage is from the SAME scan -- the
    purchase is recorded, so the board shows the remainder (4) after the success event
    and after a further restage."""
    a = _fresh_world_w()
    bags(a, B2)
    answer_commodity(a, B2, [{"unitPrice": 10, "quantity": 5, "timeLeftSeconds": 1000}])
    press(a)
    fire_commodity_price_updated(a, 10, 50)
    press(a)
    restage(a)

    fire_commodity_purchase_succeeded(a)
    assert count_of(a, B2) == "4"

    restage(a)
    assert count_of(a, B2) == "4"


# ── D4: the record is saved, owned by the feature, read defensively ─────────────────

def test_the_toc_declares_auctionflipperdb_beside_ironledger_marketdb():
    """[RED] D4 (L1/L2): `## SavedVariables: Ironledger_MarketDB, AuctionFlipperDB` -- exactly
    these two, no duplicates."""
    toc = (ROOT / "addons" / "Ironledger_Market" / "Ironledger_Market.toc").read_text()
    lines = [ln for ln in toc.splitlines() if ln.startswith("## SavedVariables:")]
    assert len(lines) == 1
    names = [n.strip() for n in lines[0].split(":", 1)[1].split(",")]
    assert sorted(names) == ["AuctionFlipperDB", "Ironledger_MarketDB"]


def test_the_record_has_the_ratified_shape_and_lives_in_place_before_any_close():
    """[RED] D3/D4/R5 (L1/L2/L3): after a confirmed commodity buy, a ruled-out item and
    a confirmed item buy, with no AUCTION_HOUSE_CLOSED and no logout, `AuctionFlipperDB
    .record` already holds the staged scan's realm, faction and ts, the units bought per
    item id and the gone item ids."""
    a = _fresh_world_w()
    buy_commodity(a, B2, 5, 10)
    buy_item(a, HUNT, 1, 500)
    bags(a, FILLER_LOW)
    answer_commodity(a, FILLER_LOW, [{"unitPrice": 250, "quantity": 5,
                                      "timeLeftSeconds": 1000}])

    rec = record_of(a)

    assert rec is not None
    assert rec["realm"] == str(a.g.GetRealmName())
    assert rec.get("realmId") == REALM_ID   # ADR 0481: the realm id from the player GUID
    assert rec["faction"] == str(a.g.UnitFactionGroup("player"))
    assert rec["ts"] == staged_scan_ts(a)
    assert dict(rec["bought"].items()) == {plain_row_key(B2): 5, plain_row_key(HUNT): 1}
    assert dict(rec["gone"].items()) == {plain_row_key(FILLER_LOW): True}


def test_the_foundations_file_gains_nothing_and_the_record_is_a_separate_table():
    """[RED] D4 / 0323 D1.7 (L1/L2): the purchases leave `Ironledger_MarketDB` exactly as
    the scan wrote it (no bought/gone keys anywhere in it), and the record lives in the
    feature's own table."""
    a = _fresh_world_w()
    snapshot = copy.deepcopy(db(a))

    buy_commodity(a, B2, 3, 10)
    buy_item(a, HUNT, 1, 500)

    assert db(a) == snapshot
    assert isinstance(flipper_db(a), dict) and flipper_db(a)
    assert "record" in flipper_db(a)


def test_the_record_is_not_ingested():
    """[GUARD] D4 (L2): it is working state, not captured data -- nothing under backend/ironledger/ names
    the global."""
    hits = [str(p) for p in (ROOT / "backend" / "ironledger").rglob("*.py")
            if "AuctionFlipperDB" in p.read_text(errors="ignore")]
    assert hits == []


@pytest.mark.parametrize("via", ["restage", "reload"])
def test_a_valid_saved_record_is_applied_whole(via):
    """[RED] D3/D4/R5 (L1/L3): a record with this realm, faction and scan ts, 3 B2 units
    bought and HUNT gone, is applied: B2 6 units / +18c, HUNT off the board."""
    a = _fresh_world_w()
    seed_flipper_db(a, {"record": matching_record(a, bought={plain_row_key(B2): 3}, gone={plain_row_key(HUNT): True})})

    go(a, via)

    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("6", "+18c")
    assert HUNT not in ids(a)


HOSTILE_WHOLE = [
    pytest.param("garbage", id="string"),
    pytest.param(42, id="number"),
    pytest.param(True, id="boolean"),
    pytest.param([], id="empty-list"),
    pytest.param({}, id="empty-table"),
    pytest.param([1, 2, 3], id="array"),
    pytest.param({"x": 1}, id="unrelated-table"),
    pytest.param({"record": "oops"}, id="record-is-a-string"),
    pytest.param({"record": {}}, id="record-is-empty"),
    pytest.param({"a": {"b": {"c": "d"}}}, id="deep-unrelated"),
]


@pytest.mark.parametrize("value", HOSTILE_WHOLE)
def test_a_saved_value_that_is_not_the_expected_shape_is_no_record(value):
    """[GUARD] D4 (L1/L2): anything that is not the expected shape hides nothing: the
    whole scan board shows, no error."""
    a = _fresh_world_w()
    full = board_snapshot(a)
    seed_flipper_db(a, value)

    restage(a)
    assert board_snapshot(a) == full
    reload_ah(a)
    assert board_snapshot(a) == full
    assert state_line_text(a) == "Click a row to search the auction house for it."


MISMATCHED = {
    "ts-string": {"ts": "notanumber"},
    "ts-other": {"ts": 1},
    "ts-missing": {"ts": None},
    "realm-id-other": {"realmId": 7001},
    "realm-id-missing": {"realmId": None},
    "faction-other": {"faction": "Horde"},
    "faction-missing": {"faction": None},
    "bought-and-gone-not-tables": {"bought": "five", "gone": 7},
}


@pytest.mark.parametrize("name", list(MISMATCHED))
def test_a_record_whose_key_is_missing_or_mismatched_is_no_record(name):
    """[GUARD] R5 (L2): wrong or missing realm, faction or ts (or a bought/gone that is
    not a table) hides nothing, even though its bought and gone entries are well
    formed."""
    a = _fresh_world_w()
    full = board_snapshot(a)
    record = matching_record(a, bought={plain_row_key(B2): 3}, gone={plain_row_key(HUNT): True})
    record.update(MISMATCHED[name])
    seed_flipper_db(a, {"record": record})

    restage(a)

    assert board_snapshot(a) == full


def test_a_bad_entry_is_ignored_on_its_own_and_the_rest_of_the_record_applies():
    """[RED] R5 (L1/L2): a `bought` entry that is not a positive whole number and a
    `gone` entry that is not true are ignored one by one; the good entries (3 B2 units
    bought, Filler Low gone) still apply, an unknown item id does nothing."""
    a = _fresh_world_w()
    seed_flipper_db(a, {"record": matching_record(
        a,
        bought={plain_row_key(B2): 3, plain_row_key(FILLER_HIGH): "many", plain_row_key(HUNT): 2.5, plain_row_key(99999999): 4},
        gone={plain_row_key(FILLER_LOW): True, plain_row_key(HUNT): "maybe", plain_row_key(555555): True})})

    restage(a)

    assert (cols(a, B2)[0], cols(a, B2)[3]) == ("6", "+18c")
    assert FILLER_LOW not in ids(a)
    assert count_of(a, HUNT) == "3"
    assert FILLER_HIGH in ids(a)


@pytest.mark.parametrize("bad", [0, -5, 2.5, "9", True])
def test_a_bought_entry_that_is_not_a_positive_whole_number_changes_nothing(bad):
    """[GUARD] R5 (L2): 0, a negative (which must not inflate the count), a fraction, a
    string, a boolean: the board shows the whole scan."""
    a = _fresh_world_w()
    full = board_snapshot(a)
    seed_flipper_db(a, {"record": matching_record(a, bought={plain_row_key(B2): bad})})

    restage(a)

    assert board_snapshot(a) == full


def test_a_gone_mark_for_an_item_not_in_the_scan_is_inert():
    """[GUARD] D3 (L2): a gone mark and a bought count for ids the scan does not hold
    leave the board identical to a record-less restage."""
    a = _fresh_world_w()
    full = board_snapshot(a)
    seed_flipper_db(a, {"record": matching_record(
        a, bought={plain_row_key(777777): 3}, gone={plain_row_key(555555): True})})

    restage(a)

    assert board_snapshot(a) == full


def _leaf_mutations(snapshot):
    """One deep copy of `snapshot` per (leaf, replacement); pure Python."""
    replacements = ["x", -1, 0.5, 9007199254740992, True, {}]

    def leaves(node, path):
        if isinstance(node, dict) and node:
            for k, v in node.items():
                yield from leaves(v, path + [k])
        else:
            yield path

    for path in leaves(snapshot, []):
        for rep in replacements:
            mutated = copy.deepcopy(snapshot)
            target = mutated
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = rep
            yield mutated


def test_a_single_corrupted_leaf_never_shows_more_than_the_scan_or_errors():
    """[GUARD] D4/R5 (L3): take the real saved record after three verdicts and corrupt
    each leaf in turn: restaging never raises, never shows a row the scan lacks and never
    shows more units than the scan holds (a corrupt record may drop a verdict, that is
    the safe direction for a shown row only when it does not invent units)."""
    a = _fresh_world_w()
    full = {i: int(c[0]) for i, c in board_snapshot(a)}
    buy_commodity(a, B2, 5, 10)
    buy_item(a, HUNT, 1, 500)
    bags(a, FILLER_LOW)
    answer_commodity(a, FILLER_LOW, [{"unitPrice": 250, "quantity": 5,
                                      "timeLeftSeconds": 1000}])
    saved = copy.deepcopy(flipper_db(a)) or {"record": matching_record(a)}

    for mutated in _leaf_mutations(saved):
        seed_flipper_db(a, mutated)
        restage(a)
        for i, c in board_snapshot(a):
            assert i in full
            assert int(c[0]) <= full[i], (mutated, i, c)


# ── the legacy (Era) arm is unchanged ───────────────────────────────────────────────

