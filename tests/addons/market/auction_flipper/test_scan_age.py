"""ADR 0291 D15's scan-age indicator on the Forever client (ADR 0717 D7): the Vendor Flips
tab's `scanAgeText` reads the STAGED scan's age, floored to its largest whole unit, coloured
by its band against the foundation's cadence (`Ironledger_Market.GetIntervalSeconds()`, the
server's 900-second scan limit, ADR 0388 D2): fresh up to one interval, aging up to two,
stale past that. The band is judged on the raw seconds, never the floored text, and a scan
timestamp ahead of the clock reads as zero seconds old. "no scan" and "other realm" assert
no age and read grey.

The colours are Blizzard's own (ADR 0613 D3), asserted as LITERALS: a spec that sources a
constant from the code under test cannot catch a wrong constant.
"""
from __future__ import annotations

from tests.auctionflipper_mock import candidates, scan_age_text
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    get_scan_state,
    link,
    replicate_row,
    set_realm_id,
    settle,
    stage_item_info,
    stage_replicate_rows,
)
from tests.suite_defaults import REALM_ID

FRESH = "|cff19ff19"   # GREEN_FONT_COLOR
AGING = "|cffffd100"   # NORMAL_FONT_COLOR
STALE = "|cffff1919"   # RED_FONT_COLOR
GREY = "|cff7f7f7f"    # GRAY_FONT_COLOR

LINEN = 2589


def _landed(t=1000):
    """Boot the flipper, open the auction house at server time `t` and land the on-open
    scan's answer (one profitable Linen row). Returns the addon and the scan's ts."""
    a = boot_ironledger_market(with_flipper=True)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    lk = link(LINEN)
    stage_item_info(a, lk, sell_price=50)
    stage_replicate_rows(a, [replicate_row(LINEN, item_link=lk, count=1, buyout=10)])
    fire_replicate_update(a)
    settle(a)
    return a, get_scan_state(a)["ts"]


def _age_at(a, now):
    """The tab's scan-age text once the clock reads `now` and the tab repaints."""
    a.set_time(now)
    a.g.AuctionFlipper.RepaintScanAge()
    return scan_age_text(a)


def test_a_landed_scan_reads_zero_seconds_fresh():
    a, ts = _landed()
    assert _age_at(a, ts) == f"{FRESH}0s ago|r"


def test_fresh_at_exactly_one_interval():
    a, ts = _landed()
    assert _age_at(a, ts + 900) == f"{FRESH}15m ago|r"


def test_aging_one_second_past_one_interval_judged_on_raw_seconds():
    """901 seconds prints the same "15m ago" as 900, but is judged aging."""
    a, ts = _landed()
    assert _age_at(a, ts + 901) == f"{AGING}15m ago|r"


def test_aging_at_exactly_two_intervals():
    a, ts = _landed()
    assert _age_at(a, ts + 1800) == f"{AGING}30m ago|r"


def test_stale_one_second_past_two_intervals():
    a, ts = _landed()
    assert _age_at(a, ts + 1801) == f"{STALE}30m ago|r"


def test_a_scan_ahead_of_the_clock_clamps_to_zero():
    a, ts = _landed()
    assert _age_at(a, ts - 300) == f"{FRESH}0s ago|r"


def test_no_scan_reads_grey_with_no_age():
    a = boot_ironledger_market(with_flipper=True)
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")   # the on-open attempt is sent; no answer lands
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    a.fire("AUCTION_HOUSE_CLOSED")   # the request is abandoned with nothing landed
    a.fire("AUCTION_HOUSE_SHOW")     # inside the interval: no new attempt
    assert scan_age_text(a) == f"{GREY}no scan|r"


def test_other_realm_reads_grey_and_leaves_the_board_empty():
    """The age coexists with, and does not disturb, D7's board-emptying gate."""
    a, _ts = _landed()
    set_realm_id(a, REALM_ID + 1)
    a.g.AuctionFlipper.Stage()
    assert scan_age_text(a) == f"{GREY}other realm|r"
    assert candidates(a) == []
