"""ADR 0388 D4/R5 -- the Vendor Flips window shows the schedule (red phase, ADR 0139,
authoring the ratified plan verbatim).

Boots the modern arm with the flipper installed. Time passes only through `pass_time`
(advance, set_time, flush_tickers) except where a spec says pure `set_time` +
`flush_tickers` is enough for a countdown read. Colours are asserted as literals.
Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must
stay green; [GUARD->RED migration] pins a 0323 R6 behaviour that holds after 0388 but
whose setup (an on-open attempt now outstanding) is red today.
"""
from __future__ import annotations


from tests.auctionflipper_mock import scan_age_text, scan_summary_text
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    get_schedule_state,
    link,
    open_ah_idle,
    pass_time,
    replicate_row,
    settle,
    stage_item_info,
    stage_replicate_rows,
)

FRESH = "|cff19ff19"
AGING = "|cffffd100"
STALE = "|cffff1919"

LINEN = 2589
BASE = "1 listing, 1 item. 1 flip."
NO_ANSWER_SUMMARY = (
    "The auction house did not answer. It refuses scans sent too soon after "
    "the last one; try again in a few minutes.")


def _scan_button(a):
    return a.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")


def _button_enabled(a) -> bool:
    btn = _scan_button(a)
    return bool(btn.IsEnabled(btn)) if btn is not None else True


def _button_label(a):
    btn = _scan_button(a)
    return btn.GetText(btn) if btn is not None else None


def _click_scan_button(a) -> None:
    btn = _scan_button(a)
    assert btn is not None, "AuctionFlipperScanButton does not exist"
    btn.Click(btn)


def _stage_flip(a) -> None:
    lk = link(LINEN)
    stage_item_info(a, lk, sell_price=50)
    stage_replicate_rows(a, [replicate_row(LINEN, item_link=lk, count=1, buyout=10)])


def _landed_at(t):
    """Window shown, one profitable row, the on-open scan landed at server time t."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    _stage_flip(a)
    fire_replicate_update(a)
    settle(a)
    return a


def test_summary_counts_down_to_the_next_scan_after_a_landing():
    """[RED] ADR 0388 R5: the summary gains a trailing 'Next scan in ...' sentence that
    counts down; at or under 60 s it reads seconds only; the base counts are kept."""
    a = _landed_at(1000)

    assert scan_summary_text(a) == BASE + " Next scan in 15m 0s."
    for t, tail in [(1648, "4m 12s"), (1839, "1m 1s"), (1840, "60s"),
                    (1841, "59s"), (1899, "1s")]:
        a.set_time(t)
        a.flush_tickers()
        assert scan_summary_text(a) == f"{BASE} Next scan in {tail}.", t


def test_automatic_attempt_shows_scanning_and_no_countdown_then_abandons_to_age_and_countdown():
    """[RED] ADR 0388 D4/R2/R5: an automatic attempt reads 'Scanning, Ns' with a
    disabled button and no countdown; abandoned, the label returns to the previous
    scan's age (never 'No answer'), the summary is base + countdown, the button
    re-enables."""
    a = _landed_at(1000)

    pass_time(a, 900)

    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    assert _button_label(a) == "Scanning"
    assert _button_enabled(a) is False
    assert "Next scan" not in (scan_summary_text(a) or "")
    pass_time(a, 5)
    assert scan_age_text(a) == f"{AGING}Scanning, 5s|r"
    pass_time(a, 55)   # 1960: abandoned at 1960 (ADR 0475 D1)
    assert scan_age_text(a) == f"{AGING}16m ago|r"   # 960 s old: past one interval
    assert "No answer" not in scan_age_text(a)
    assert scan_summary_text(a) == BASE + " Next scan in 14m 0s."   # anchor 1900 + 900 - 1960
    assert "did not answer" not in scan_summary_text(a)
    assert _button_label(a) == "Scan"
    assert _button_enabled(a) is True


def test_first_open_refusal_shows_bare_countdown_and_no_red():
    """[RED] ADR 0388 D4/R5: with no previous scan an abandoned on-open attempt shows
    the bare countdown sentence and the no-scan label, never the red refusal."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")

    assert "Next scan" not in (scan_summary_text(a) or "")
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    pass_time(a, 60)

    assert scan_summary_text(a) == "Next scan in 14m 0s."   # ADR 0475: anchor 1000 + 900 - 1060
    label = scan_age_text(a)
    assert "No answer" not in label and "Scanning" not in label
    assert _button_enabled(a) is True


def test_pressed_refusal_keeps_exact_red_no_answer_and_refusal_summary():
    """[GUARD->RED migration] ADR 0388 R5 / 0323 R6: a PRESSED request that goes
    unanswered still reads the red 'No answer' and the exact refusal summary, with no
    countdown appended."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # on-open attempt sent 940, abandoned at 1000
    assert get_schedule_state(a)["outstanding"] is False

    _click_scan_button(a)   # sent 1000
    pass_time(a, 60)   # 1060

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == NO_ANSWER_SUMMARY
    assert "Next scan" not in scan_summary_text(a)
    assert _button_label(a) == "Scan"
    assert _button_enabled(a) is True


def test_countdown_absent_while_closed():
    """[RED] ADR 0388 R5: closing removes the countdown; the base counts remain."""
    a = _landed_at(1000)
    assert scan_summary_text(a) == BASE + " Next scan in 15m 0s."

    a.fire("AUCTION_HOUSE_CLOSED")
    a.flush_tickers()

    assert scan_summary_text(a) == BASE
    assert get_schedule_state(a)["nextDue"] is None


def test_age_label_colours_against_the_900s_cadence():
    """[RED] ADR 0388 D5: the modern arm has a real cadence, so a fresh scan ages FRESH
    (green), not grey."""
    a = _landed_at(1000)

    assert scan_age_text(a) == f"{FRESH}0s ago|r"
    a.set_time(1010)
    a.flush_tickers()
    assert scan_age_text(a) == f"{FRESH}10s ago|r"


def test_window_shows_next_scan_countdown_and_no_scanning_label_on_quiet_reopen():
    """[RED] ADR 0455 D1: a reopen inside the interval shows the countdown and the prior
    scan's age, never 'Scanning', and there is no 60-second attempt to time out."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 200)   # 1200

    a.fire("AUCTION_HOUSE_SHOW")

    assert scan_summary_text(a) == BASE + " Next scan in 11m 40s."
    assert scan_age_text(a) == f"{FRESH}3m ago|r"   # 200 s old
    assert "Scanning" not in scan_age_text(a)
    assert _button_label(a) == "Scan"
    assert _button_enabled(a) is True
    pass_time(a, 31)   # 1231
    assert scan_summary_text(a) == BASE + " Next scan in 11m 9s."
    assert "Scanning" not in scan_age_text(a)


