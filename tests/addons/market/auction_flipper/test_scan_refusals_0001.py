"""ADR 0001 -- the scan window says when the server will not answer.

D1: a press inside the 15 minutes still sends, and the summary line (and `/market scan`'s chat line)
says it was sent inside the server's 15 minutes. D2: a failed automatic scan shows the same red
"No answer" as a press. D3: one refusal sentence for both, with the countdown, and every sentence fits
its line.

Boots the modern arm with the flipper installed; time passes through `pass_time`, or `set_time` and
`flush_tickers` where a spec reads a ticking value.
"""
from __future__ import annotations

import re

from tests.auctionflipper_mock import scan_age_text, scan_summary_text
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    link,
    open_ah_idle,
    pass_time,
    replicate_row,
    settle,
    stage_item_info,
    stage_replicate_rows,
)

AGING = "|cffffd100"
STALE = "|cffff1919"

LINEN = 2589
BASE = "1 listing, 1 item. 1 flip."


def warning(age: str) -> str:
    return f"Sent {age} after the last scan, inside the server's 15 minutes. It may not answer."


def no_answer(countdown: str) -> str:
    return f"No answer. The server answers one scan every 15 minutes. Next scan in {countdown}."


def _scan_button(a):
    return a.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")


def _click_scan_button(a) -> None:
    btn = _scan_button(a)
    assert btn is not None, "AuctionFlipperScanButton does not exist"
    btn.Click(btn)


def _landed_at(t):
    """Window shown, one profitable row, the on-open scan sent and landed at server time t."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    lk = link(LINEN)
    stage_item_info(a, lk, sell_price=50)
    stage_replicate_rows(a, [replicate_row(LINEN, item_link=lk, count=1, buyout=10)])
    fire_replicate_update(a)
    settle(a)
    return a


def _visible(text: str | None) -> str:
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", text or "")


# ---- D1: a press inside the 15 minutes warns ------------------------------------------------

def test_a_press_inside_the_15_minutes_says_so_while_it_waits():
    """D1: the last scan was sent at 1000; a press at 1240 sends, and the summary names the 4m."""
    a = _landed_at(1000)
    a.set_time(1240)
    a.flush_tickers()

    _click_scan_button(a)

    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    assert scan_summary_text(a) == warning("4m")
    pass_time(a, 10)
    assert scan_summary_text(a) == warning("4m")


def test_a_press_under_a_minute_after_the_last_send_names_seconds():
    """D1: the time is the window's own age format, seconds under a minute."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")   # the on-open attempt, sent at 1000
    pass_time(a, 20)
    a.fire("AUCTION_HOUSE_CLOSED")   # 1020: closing abandons it
    pass_time(a, 10)
    a.fire("AUCTION_HOUSE_SHOW")   # 1030: inside the 15 minutes, so nothing is sent

    _click_scan_button(a)   # sent 30s after 1000

    assert scan_summary_text(a) == warning("30s")


def test_the_slash_command_prints_the_same_warning():
    """D1: `/market scan` is the same request and says the same in chat."""
    a = _landed_at(1000)
    a.set_time(1240)
    a.flush_tickers()

    assert a.run_slash("/market scan") is True

    assert f"Ironledger_Market: {warning('4m')}" in a.chat_lines()


def test_an_automatic_attempt_carries_no_warning():
    """D1: only a press inside the 15 minutes warns; the on-open attempt does not."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")

    assert "inside the server's 15 minutes" not in (scan_summary_text(a) or "")


def test_an_answered_press_shows_its_counts_and_the_countdown():
    """D1: once the pressed scan lands, the summary is the counts and the countdown, as today."""
    a = _landed_at(1000)
    a.set_time(1240)
    a.flush_tickers()
    _click_scan_button(a)

    fire_replicate_update(a)
    settle(a)

    assert scan_summary_text(a) == BASE + " Next scan in 15m 0s."


# ---- D2: a failed automatic scan says so -----------------------------------------------------

def test_a_failed_automatic_scan_shows_no_answer_and_counts_down():
    """D2, D3: the attempt at 1900 gets no answer; at 1960 the label is the red "No answer" and the
    summary counts down to 1900 + 900."""
    a = _landed_at(1000)
    pass_time(a, 900)   # the schedule sends at 1900
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"

    pass_time(a, 60)   # 1960, abandoned

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == no_answer("14m 0s")
    a.set_time(1961)
    a.flush_tickers()
    assert scan_summary_text(a) == no_answer("13m 59s")


def test_a_first_open_with_no_answer_shows_no_answer():
    """D2: with no scan before it, an unanswered on-open attempt is a "No answer" too."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")

    pass_time(a, 60)

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == no_answer("14m 0s")


def test_the_red_state_stays_until_the_next_request():
    """D3: "No answer" holds until the schedule's next attempt is sent."""
    a = _landed_at(1000)
    pass_time(a, 960)   # attempt at 1900, abandoned at 1960
    assert scan_age_text(a) == f"{STALE}No answer|r"

    pass_time(a, 839)   # 2799
    assert scan_age_text(a) == f"{STALE}No answer|r"
    pass_time(a, 1)   # 2800: the next attempt is sent

    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"


# ---- D3: one refusal sentence, with the countdown ------------------------------------------

def test_a_pressed_refusal_counts_down_from_the_press():
    """D3: the press at 1000 moved the anchor; unanswered at 1060, the next scan is at 1900."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # on-open attempt sent at 940, abandoned at 1000

    _click_scan_button(a)   # sent at 1000
    pass_time(a, 60)   # 1060

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == no_answer("14m 0s")


def test_every_sentence_fits_its_line():
    """D3: the line held 97 characters beside "No answer" in game; "Scanning, Ns" is wider, so every
    sentence, at its longest, is 85 characters or fewer."""
    a = _landed_at(1000)
    a.set_time(1899)   # the longest age a press inside the 15 minutes can name: 14m
    a.flush_tickers()
    _click_scan_button(a)
    longest_warning = _visible(scan_summary_text(a))
    assert longest_warning == warning("14m")

    pass_time(a, 60)
    longest_no_answer = _visible(scan_summary_text(a))
    assert longest_no_answer == no_answer("14m 0s")

    for sentence in (longest_warning, longest_no_answer, no_answer("14m 59s")):
        assert len(sentence) <= 85, (len(sentence), sentence)
