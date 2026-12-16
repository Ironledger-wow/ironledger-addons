"""ADR 0002 -- the next scan waits 15 minutes from the last answer, not the last send.

A requested scan recorded at the end of its read moves this realm's anchor
(`Ironledger_MarketDB.scanAnchor[realmId]`) to when it was recorded, so the next automatic
attempt is due 900 s after the read ended (D1). A send still writes the anchor, so an
unanswered send waits 900 s from itself (D2). The early-press warning of ADR 0001 D1 measures
from the anchor it replaces, now the last recorded scan (D3).

All times are server time. `tick_to` walks the clock delivering only the 1-second ticker, so a
read stays in flight; `settle` finishes it.
"""
from __future__ import annotations

from tests.auctionflipper_mock import scan_summary_text
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    get_schedule_state,
    pass_time,
    raw_anchor,
    replicate_call_count,
    replicate_row,
    request_scan,
    settle,
    stage_replicate_rows,
    stall_read,
    tick_to,
)
from tests.suite_defaults import REALM_ID


def _shown(t=1000, **kw):
    """Boot, set server time `t`, open the AH: the on-open attempt is sent at `t`."""
    a = boot_ironledger_market(**kw)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    return a


def _long_read(t_send=1000, t_answer=1059, t_end=1200, **kw):
    """Sent at `t_send`, answered at `t_answer`, its read finished and recorded at `t_end`."""
    a = _shown(t_send, **kw)
    tick_to(a, t_answer)
    stall_read(a)
    tick_to(a, t_end)
    settle(a)
    return a


def test_a_recorded_scan_moves_the_anchor_to_the_end_of_its_read():
    """[RED] D1: sent 1000, answered 1059, recorded 1200: the anchor is 1200, next due 2100."""
    a = _long_read()
    assert raw_anchor(a, REALM_ID) == 1200
    assert get_schedule_state(a)["nextDue"] == 2100


def test_the_send_still_writes_the_anchor_while_the_read_runs():
    """[GUARD] D2: until the scan is recorded, the anchor is the send's."""
    a = _shown(1000)
    tick_to(a, 1059)
    stall_read(a)
    tick_to(a, 1100)
    assert raw_anchor(a, REALM_ID) == 1000


def test_no_automatic_send_until_15_minutes_after_the_read_ended():
    """[RED] D1: nothing is sent at send + 900 (1900) or at 2099; the attempt goes at 2100."""
    a = _long_read()
    c0 = replicate_call_count(a)
    tick_to(a, 1900)
    tick_to(a, 2099)
    assert replicate_call_count(a) == c0
    tick_to(a, 2100)
    assert replicate_call_count(a) == c0 + 1


def test_a_quick_answer_moves_the_anchor_only_as_far_as_its_end():
    """[GUARD] D1: answered and recorded within the send's second, the anchor stays 1000."""
    a = _shown(1000)
    stage_replicate_rows(a, [replicate_row(2589, count=1, buyout=10)])
    a.fire("REPLICATE_ITEM_LIST_UPDATE")
    settle(a)
    assert raw_anchor(a, REALM_ID) == 1000
    assert get_schedule_state(a)["nextDue"] == 1900


def test_an_unanswered_send_waits_15_minutes_from_itself():
    """[GUARD] D2: sent 1000, abandoned at 1060 with no answer: due at 1900."""
    a = _shown(1000)
    pass_time(a, 60)
    assert raw_anchor(a, REALM_ID) == 1000
    assert get_schedule_state(a)["nextDue"] == 1900


def test_the_early_press_warning_measures_from_the_recorded_scan():
    """[RED] D3: recorded at 1200, a press at 1440 is "Sent 4m after the last scan"."""
    a = _long_read()
    a.set_time(1440)
    a.flush_tickers()
    request_scan(a)
    assert any("Sent 4m after the last scan, inside the server's 15 minutes." in line
               for line in a.chat_lines())


def test_the_window_counts_down_from_the_end_of_the_read():
    """[RED] D1 (amending Ironledger ADR 0475 D4): recorded at 1200, the window reads
    "Next scan in 15m 0s." at 1200."""
    a = _long_read(client="forever", with_flipper=True)
    a.flush_tickers()
    assert scan_summary_text(a).endswith("Next scan in 15m 0s.")
