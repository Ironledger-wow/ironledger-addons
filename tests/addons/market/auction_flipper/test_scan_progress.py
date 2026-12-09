"""ADR 0323 R6 -- "the Vendor Flips window shows a scan's progress" (operator,
2026-10-08). RED phase (`red-phase`, ADR 0139), authoring the ratified plan verbatim.

While a requested scan is unanswered, the title's age label (`window.scanAgeText`,
the SAME FontString `AuctionFlipper.FormatScanAge`/`RepaintScanAge` already paint)
reads "Scanning, Ns" in gold, counting up each second, and the on-screen
`AuctionFlipperScanButton` reads "Scanning" and is disabled. When the answer lands
the label returns to the ordinary scan-age format and a new summary line
(`window.scanSummaryText`, read via this file's own additive
`tests/auctionflipper_mock.py` harness addition, `scan_summary_text`) reports the
counts and the flip tally, or -- with no candidates -- why, ranked by R5's own
rejection-reason priority. With no answer 60 seconds after the request (ADR 0475; 30 under 0323 R6) the label
reads "No answer" in red, the summary names the throttle, and the Scan button
re-enables; a late answer after that timeout is not recorded (R2: the request is no
longer outstanding by then).

Every test below boots the modern ("forever") arm with the flipper installed
(`tests.ironledger_market_mock.boot_ironledger_market(client="forever", with_flipper=True)`)
and drives the REAL on-screen `AuctionFlipperScanButton` through its own registered
`Click()` (`_click_scan_button` below) -- never a direct `Ironledger_Market.RequestScan()`
call -- so a passing assertion proves the button's own press performs the request,
not merely that the underlying API call works (already proven by
`tests/addons/market/test_scan.py`).

**Right-reason red, by construction.** `window.scanAgeText` and `AuctionFlipperScanButton`
already exist (ADR 0323 R4/D15) -- only the NEW behaviour this ADR adds (a "scanning"
render state, the summary line, the 60s timeout) is missing. So every `[RED]` test
below reds on a genuine `AssertionError` (the label/button/summary read back today's
UNCHANGED value -- the ordinary scan-age text, "Scan"/enabled, or `None` for a summary
line that has never been assigned -- against a value today's code cannot produce),
never on a missing symbol/`FileNotFoundError`/harness error.

**Settled by ADR 0323 R6:** a count takes its singular form at 1 ("1 flip.", "1 item.",
"1 listing,", "1 needs more gold"); and closing the auction house while a scan is
outstanding abandons the request, so the age label returns to the previous landed
scan's age (not "No answer"), the clock stops, and a later answer is not recorded.
"""
from __future__ import annotations


from tests.auctionflipper_mock import scan_age_text, scan_summary_text
from tests.ironledger_market_mock import (
    drain_timers,
    boot_ironledger_market,
    fire_replicate_update,
    link,
    open_ah_idle,
    pass_time,
    replicate_row,
    scans,
    stage_item_info,
    stage_replicate_rows,
)

# The game's own colour vocabulary this feature borrows, same literals as
# `tests/addons/market/auction_flipper/test_scan_age.py` -- asserted here as LITERALS, never read
# back off the addon under test.
FRESH = "|cff19ff19"
AGING = "|cffffd100"
STALE = "|cffff1919"
GREY = "|cff9d9d9d"   # retired on the modern arm by ADR 0388 (cadence 900); kept for the doc above
NEXT15 = " Next scan in 15m 0s."   # ADR 0388 R5: the countdown sentence after a landing

LINEN = 2589
ORE = 2770


def _scan_button(a):
    return a.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")


def _scan_button_enabled(a) -> bool:
    btn = _scan_button(a)
    return bool(btn.IsEnabled(btn)) if btn is not None else True


def _scan_button_label(a):
    btn = _scan_button(a)
    return btn.GetText(btn) if btn is not None else None


def _click_scan_button(a) -> None:
    """Press the REAL `AuctionFlipperScanButton` widget through its own registered
    `Click()` -- never a direct `Ironledger_Market.RequestScan()` call -- so a passing
    assertion proves the on-screen button performs the SAME request a press is
    supposed to (this file's own requirement, distinct from
    `tests/addons/market/auction_flipper/test_screen_actions.py`'s own button-wiring proof)."""
    btn = _scan_button(a)
    assert btn is not None, "AuctionFlipperScanButton does not exist"
    btn.Click(btn)


# ──────────────────────────────────────────────────────────────────────────────
# 1. Clicking Scan with the AH open.
# ──────────────────────────────────────────────────────────────────────────────
def test_clicking_scan_shows_zero_seconds_scanning_and_disables_the_button():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    open_ah_idle(a)   # ADR 0388: SHOW attempts on its own; let it lapse so the click is the request

    _click_scan_button(a)

    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    assert _scan_button_label(a) == "Scanning"
    assert _scan_button_enabled(a) is False


# ──────────────────────────────────────────────────────────────────────────────
# 2. Advancing time 4s with no answer.
# ──────────────────────────────────────────────────────────────────────────────
def test_four_seconds_with_no_answer_counts_up():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # server time 1000; the on-open attempt lapsed

    _click_scan_button(a)
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"

    pass_time(a, 4)

    assert scan_age_text(a) == f"{AGING}Scanning, 4s|r"


# ──────────────────────────────────────────────────────────────────────────────
# 3. An answer lands: 3 listings over 2 items, one affordable profitable candidate.
#    LINEN's single listing is profitable+affordable; both of ORE's listings are
#    below margin -- exactly one flip across three listings over two items.
# ──────────────────────────────────────────────────────────────────────────────
def test_answer_lands_restores_age_and_shows_the_summary_with_one_flip():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # server time 1000; the on-open attempt lapsed

    linen_link = link(LINEN)
    ore_link = link(ORE)
    stage_item_info(a, linen_link, sell_price=50)
    stage_item_info(a, ore_link, sell_price=5)
    stage_replicate_rows(a, [
        replicate_row(LINEN, item_link=linen_link, count=1, buyout=10),
        replicate_row(ORE, item_link=ore_link, count=1, buyout=1000),
        replicate_row(ORE, item_link=ore_link, count=1, buyout=1000),
    ])

    _click_scan_button(a)
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    assert _scan_button_label(a) == "Scanning"
    assert _scan_button_enabled(a) is False

    fire_replicate_update(a)

    # ADR 0388 D5: the modern arm has a real 900 s cadence, so a scan that just
    # landed ages FRESH (green) through the same "Ns ago" format, and the summary
    # gains the countdown sentence (the AH is open and nothing is outstanding).
    assert scan_age_text(a) == f"{FRESH}0s ago|r"
    assert scan_summary_text(a) == "3 listings, 2 items. 1 flip." + NEXT15
    assert _scan_button_label(a) == "Scan"
    assert _scan_button_enabled(a) is True


# ──────────────────────────────────────────────────────────────────────────────
# 4. Thousands separators.
# ──────────────────────────────────────────────────────────────────────────────
def test_thousands_separators_in_the_counts_prefix():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    open_ah_idle(a)   # ADR 0388: let the on-open attempt lapse so the click is the request

    rows = [replicate_row(300000 + i, count=1, buyout=10) for i in range(1001)]
    rows += [replicate_row(300000 + i, count=1, buyout=15) for i in range(233)]
    assert len(rows) == 1234
    stage_replicate_rows(a, rows)

    _click_scan_button(a)
    fire_replicate_update(a)
    drain_timers(a)   # ADR 0323 R10: an answer over 250 rows is read across frames

    summary = scan_summary_text(a)
    assert summary is not None
    assert summary.startswith("1,234 listings, 1,001 items.")


# ──────────────────────────────────────────────────────────────────────────────
# 5. No candidates. R5's own measured case (Minor Wizard Oil, item 20744, vendor
#    500c, money 75c, listings [600, 300, 300]) rejects "unaffordable" -- the
#    summary names it. A second scenario with only a "below margin" rejection (no
#    unaffordable rejections at all) reads the plain "No flips in this scan." line.
# ──────────────────────────────────────────────────────────────────────────────
def test_no_candidates_with_an_unaffordable_rejection_names_the_count():
    a = boot_ironledger_market(client="forever", with_flipper=True, money=75)
    item_link = link(20744, "Minor Wizard Oil")
    stage_item_info(a, item_link, name="Minor Wizard Oil", sell_price=500)
    stage_replicate_rows(a, [
        replicate_row(20744, item_link=item_link, count=1, buyout=600),
        replicate_row(20744, item_link=item_link, count=1, buyout=300),
        replicate_row(20744, item_link=item_link, count=1, buyout=300),
    ])
    open_ah_idle(a)   # ADR 0388: let the on-open attempt lapse so the click is the request

    _click_scan_button(a)
    fire_replicate_update(a)

    assert scan_summary_text(a) == (
        "3 listings, 1 item. No flips you can afford (1 needs more gold)." + NEXT15)


def test_no_candidates_with_no_unaffordable_rejection_reads_no_flips_in_this_scan():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    item_link = link(9999, "Only Below Margin")
    stage_item_info(a, item_link, sell_price=5)
    stage_replicate_rows(a, [
        replicate_row(9999, item_link=item_link, count=1, buyout=1000),
    ])
    open_ah_idle(a)   # ADR 0388: let the on-open attempt lapse so the click is the request

    _click_scan_button(a)
    fire_replicate_update(a)

    assert scan_summary_text(a) == "1 listing, 1 item. No flips in this scan." + NEXT15


# ──────────────────────────────────────────────────────────────────────────────
# 6. No answer 60 seconds after the request (ADR 0475 D1).
# ──────────────────────────────────────────────────────────────────────────────
def test_no_answer_after_sixty_seconds_reads_no_answer_in_red():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # server time 1000; the on-open attempt lapsed

    _click_scan_button(a)

    pass_time(a, 59)
    assert scan_age_text(a) == f"{AGING}Scanning, 59s|r"
    assert _scan_button_enabled(a) is False

    pass_time(a, 1)

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == (
        "The auction house did not answer. It refuses scans sent too soon after "
        "the last one; try again in a few minutes.")
    assert _scan_button_enabled(a) is True
    assert _scan_button_label(a) == "Scan"


# ──────────────────────────────────────────────────────────────────────────────
# 7. A late answer after the 60s timeout is not recorded (R2: the request is no
#    longer outstanding once the timeout has fired).
# ──────────────────────────────────────────────────────────────────────────────
def test_late_answer_after_timeout_is_not_recorded():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # server time 1000; the on-open attempt lapsed
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])

    _click_scan_button(a)

    pass_time(a, 61)
    assert scan_age_text(a) == f"{STALE}No answer|r"   # confirm the timeout fired

    before_scan_count = len(scans(a))
    before_prints = len(a.print_calls())
    before_summary = scan_summary_text(a)

    fire_replicate_update(a)

    assert len(scans(a)) == before_scan_count
    assert all("finished" not in m for m in a.print_calls()[before_prints:])
    assert scan_summary_text(a) == before_summary


# ──────────────────────────────────────────────────────────────────────────────
# 8. Closing the auction house while waiting stops the clock and re-enables Scan.
#
# ESCALATION/FLAG for the orchestrator: the ADR's own R6 text rules on the
# timeout case ("No answer", red) but is silent on a close happening BEFORE that
# timeout. This test pins the interpretation chosen for this red phase -- the age
# label returns to the PREVIOUS landed scan's age (never "No answer", since the
# request was voluntarily abandoned, not refused) and the ticker stops there (no
# further advance once closed) -- rather than freezing on "Scanning, Ns" or jumping
# to "No answer". A different ruling is a design change, not a red-phase one.
# ──────────────────────────────────────────────────────────────────────────────
def test_closing_the_auction_house_while_scanning_reverts_to_the_previous_age():
    a = boot_ironledger_market(client="forever", with_flipper=True)
    a.set_time(940)
    open_ah_idle(a)   # server time 1000; the on-open attempt lapsed
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])

    _click_scan_button(a)
    fire_replicate_update(a)
    assert scan_age_text(a) == f"{FRESH}0s ago|r"   # the first scan landed at ts=1000

    pass_time(a, 10)
    _click_scan_button(a)
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    assert _scan_button_enabled(a) is False

    a.fire("AUCTION_HOUSE_CLOSED")

    assert scan_age_text(a) == f"{FRESH}10s ago|r"   # back to the PRIOR scan's age
    assert _scan_button_enabled(a) is True
    assert _scan_button_label(a) == "Scan"

    # The clock stopped: advancing time and flushing after the close must not move
    # the label at all (no ticker is left running to advance it).
    pass_time(a, 89)
    assert scan_age_text(a) == f"{FRESH}10s ago|r"


