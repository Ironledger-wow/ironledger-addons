"""ADR 0388 -- the scanner attempts a scan on open and at the interval the server
allows (foundation half; red phase, ADR 0139, authoring the ratified plan verbatim).

Every spec boots the foundation alone (no flipper window) so the schedule's own timer,
the quiet automatic request, the persisted per-realm anchor and `GetScheduleState()`
are proven with NO window present (0388 R4). All times are server time; time passes
only through `pass_time` (advance, then set_time, then flush_tickers) and `settle`
(R10 batches and grace, tickers untouched). Tags: [RED] fails today because the
feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.ironledger_market_mock import (
    boot_ironledger_market,
    db,
    fire_replicate_update,
    get_interval_seconds,
    get_num_replicate_items_call_count,
    get_request_state,
    get_scan_state,
    get_schedule_state,
    pass_time,
    raw_anchor,
    replicate_call_count,
    replicate_row,
    request_scan,
    scans,
    seed_anchor,
    set_realm_id,
    settle,
    stage_replicate_rows,
)

from tests.suite_defaults import REALM_ID

OTHER_REALM_ID = 7001

LINEN = 2589


def _rows(a, n=1):
    stage_replicate_rows(a, [replicate_row(300000 + i, count=1, buyout=10) for i in range(n)])


def _answer(a, n=1):
    """Stage rows, deliver the answer, run R10 to completion."""
    _rows(a, n)
    fire_replicate_update(a)
    settle(a)


def _landed_at(t, *, client="forever"):
    """Boot, set server time `t`, open the AH and land the on-open scan (anchor t,
    nextDue t + 900, one scan, one 'finished' line)."""
    a = boot_ironledger_market(client=client)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    fire_replicate_update(a)
    settle(a)
    return a


def _finished(msgs):
    return [m for m in msgs if "finished" in m]


def _began(msgs):
    return [m for m in msgs if "began" in m]


def test_on_open_makes_one_quiet_automatic_request():
    """[RED] ADR 0388 D1/D3/R4: opening the AH sends exactly one ReplicateItems call,
    prints nothing, and the request reads as automatic and outstanding."""
    a = boot_ironledger_market()
    a.set_time(1000)
    before = len(a.print_calls())

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert len(a.print_calls()) == before
    assert get_request_state(a) == {"outstanding": True, "startedAt": 1000, "automatic": True}
    assert get_schedule_state(a) == {"open": True, "outstanding": True, "automatic": True,
                                     "anchor": 1000, "nextDue": None}   # ADR 0475 D2: written at the send
    assert scans(a) == []


def test_on_open_answer_records_scan_prints_one_finished_line_and_anchors_at_send_time():
    """[RED] ADR 0388 D2/D3: the on-open answer is recorded, prints one finished line
    (no began), and the anchor is the SEND time (1000), not the answer time (1007)."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    assert raw_anchor(a, REALM_ID) == 1000   # ADR 0475 D2: written at the send, before any answer
    before = len(a.print_calls())
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    a.set_time(1007)

    fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == 1
    new = a.print_calls()[before:]
    assert len(new) == 1 and "finished" in new[0] and "began" not in new[0]
    # The scan record's own `ts` stays the answer time, as before 0388 (D5: nothing
    # below the addon changes); only the ANCHOR is the send time.
    assert get_scan_state(a) == {"state": "ok", "ts": 1007}
    assert get_schedule_state(a) == {"open": True, "outstanding": False, "automatic": False,
                                     "anchor": 1000, "nextDue": 1900}
    assert raw_anchor(a, REALM_ID) == 1000


def test_anchor_is_written_at_send_and_the_read_does_not_move_it():
    """[RED] ADR 0475 D2 (amends 0388 D2): the anchor is the send time from the send on;
    mid-read nothing is recorded and the anchor is already 1000; settling lands the scan
    and leaves the anchor at 1000."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    before = len(a.print_calls())
    _rows(a, 600)

    fire_replicate_update(a)   # NOT settled

    assert raw_anchor(a, REALM_ID) == 1000
    assert scans(a) == []
    assert _finished(a.print_calls()[before:]) == []
    assert get_request_state(a)["outstanding"] is True

    settle(a)

    assert raw_anchor(a, REALM_ID) == 1000
    assert len(scans(a)) == 1
    assert len(_finished(a.print_calls()[before:])) == 1


def test_scheduled_attempt_fires_at_anchor_plus_900_not_before_and_quietly():
    """[RED] ADR 0388 D1/D2/D3: no call at 1899, one quiet automatic call at 1900."""
    a = _landed_at(1000)
    n = len(a.print_calls())

    pass_time(a, 899)

    assert replicate_call_count(a) == 1
    assert len(a.print_calls()) == n
    assert get_schedule_state(a)["nextDue"] == 1900

    pass_time(a, 1)

    assert replicate_call_count(a) == 2
    assert len(a.print_calls()) == n
    rs = get_request_state(a)
    assert rs["automatic"] is True and rs["startedAt"] == 1900
    assert get_schedule_state(a)["nextDue"] is None


def test_accepted_scheduled_scan_moves_anchor_and_reschedules():
    """[RED] ADR 0388 D2: the scheduled scan's answer moves the anchor to its send time
    (1900) and the next one is due 900 s later."""
    a = _landed_at(1000)
    pass_time(a, 900)
    n = len(a.print_calls())

    _answer(a)

    assert len(scans(a)) == 2
    st = get_schedule_state(a)
    assert st["anchor"] == 1900 and st["nextDue"] == 2800
    new = a.print_calls()[n:]
    assert len(_finished(new)) == 1 and _began(new) == []
    pass_time(a, 899)
    assert replicate_call_count(a) == 2
    pass_time(a, 1)
    assert replicate_call_count(a) == 3


def test_pressed_accepted_scan_moves_the_anchor_whoever_sent_it():
    """[RED] ADR 0388 D2: a pressed request's acceptance anchors at its send (1300);
    nothing fires at the old 1900 mark."""
    a = _landed_at(1000)
    pass_time(a, 300)
    n = len(a.print_calls())

    request_scan(a)

    assert len(_began(a.print_calls()[n:])) == 1
    _answer(a)
    st = get_schedule_state(a)
    assert st["anchor"] == 1300 and st["nextDue"] == 2200
    assert get_request_state(a)["automatic"] is False
    pass_time(a, 899)   # 2199
    assert replicate_call_count(a) == 2
    pass_time(a, 1)
    assert replicate_call_count(a) == 3


def test_unanswered_press_inside_the_interval_moves_the_anchor():
    """[RED] ADR 0475 D2/D3 (amends 0388 R1): a press at 1300 is a send, so the anchor
    moves to 1300 at once; unanswered it is abandoned at 1360 and the next automatic
    attempt is due 1300 + 900 = 2200, not 1900."""
    a = _landed_at(1000)
    pass_time(a, 300)
    request_scan(a)

    pass_time(a, 60)

    st = get_schedule_state(a)
    assert st["anchor"] == 1300 and st["nextDue"] == 2200
    pass_time(a, 839)   # 2199
    assert replicate_call_count(a) == 2
    pass_time(a, 1)
    assert replicate_call_count(a) == 3


def test_late_answer_after_automatic_abandonment_is_not_recorded_and_does_not_move_the_anchor():
    """[RED] ADR 0475 D1/R2: an answer after the 60 s abandonment is not recorded and
    does not move the anchor (the send already wrote 1000); no finished line."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    before = len(a.print_calls())
    assert replicate_call_count(a) == 1   # the on-open attempt really was sent
    _rows(a)
    pass_time(a, 61)
    assert get_request_state(a)["outstanding"] is False   # ...and abandoned at 1060

    fire_replicate_update(a)
    settle(a)

    assert scans(a) == []
    assert raw_anchor(a, REALM_ID) == 1000
    assert _finished(a.print_calls()[before:]) == []
    assert get_scan_state(a)["state"] == "no_scan"


def test_unrequested_update_between_attempts_does_not_touch_the_anchor():
    """[RED] ADR 0388 D2 + 0323 R2: an update nobody asked for is not read and moves
    nothing."""
    a = _landed_at(1000)
    pass_time(a, 200)
    n = get_num_replicate_items_call_count(a)
    stage_replicate_rows(a, [replicate_row(2770, count=1, buyout=5),
                             replicate_row(2771, count=1, buyout=5)])

    fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == 1
    assert raw_anchor(a, REALM_ID) == 1000
    assert get_num_replicate_items_call_count(a) == n


def test_closing_cancels_the_schedule_and_nothing_fires_while_closed():
    """[RED] ADR 0388 D1: closing stops the schedule, leaves no ticker, nextDue is nil."""
    a = _landed_at(1000)
    n = len(a.print_calls())

    a.fire("AUCTION_HOUSE_CLOSED")

    assert get_schedule_state(a) == {"open": False, "outstanding": False, "automatic": False,
                                     "anchor": 1000, "nextDue": None}
    pass_time(a, 3000)
    assert replicate_call_count(a) == 1
    assert len(a.print_calls()) == n
    assert a.ticker_intervals() == []


def test_close_while_automatic_outstanding_abandons_it_and_arms_no_retry():
    """[RED] ADR 0388 D1/R1: a close abandons the outstanding attempt, a later update is
    ignored, and no retry carries across the close."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    _rows(a)
    pass_time(a, 5)
    a.fire("AUCTION_HOUSE_CLOSED")
    n0 = get_num_replicate_items_call_count(a)
    before = len(a.print_calls())

    fire_replicate_update(a)
    pass_time(a, 500)

    assert replicate_call_count(a) == 1
    assert scans(a) == []
    assert raw_anchor(a, REALM_ID) == 1000   # ADR 0475 R4: the send time stays
    assert get_num_replicate_items_call_count(a) == n0
    assert len(a.print_calls()) == before
    assert get_schedule_state(a)["nextDue"] is None


def test_close_mid_batched_read_keeps_the_send_anchor():
    """[RED] ADR 0475 R4: a close in the middle of the R10 read records nothing; the
    anchor keeps the send time (1000)."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    before = len(a.print_calls())
    _rows(a, 600)
    fire_replicate_update(a)
    # One flush_timers() wave runs exactly the queued batch and leaves the batch it
    # arms in the fresh queue (harness contract); advance(0) would drain the whole
    # chain and record the scan before the close.
    a.flush_timers()   # one batch only

    a.fire("AUCTION_HOUSE_CLOSED")
    settle(a)
    pass_time(a, 500)

    assert scans(a) == []
    assert raw_anchor(a, REALM_ID) == 1000
    assert replicate_call_count(a) == 1
    assert _finished(a.print_calls()[before:]) == []


def _reopened_quietly_at_1200():
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 200)
    return a


def test_reopen_inside_the_interval_sends_nothing_and_shows_the_countdown_at_once():
    """[RED] ADR 0455 D1: a reopen at 1200 (anchor 1000) sends no ReplicateItems call,
    prints nothing, and reports nextDue = anchor + 900 immediately."""
    a = _reopened_quietly_at_1200()
    n = len(a.print_calls())

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert len(a.print_calls()) == n
    assert get_request_state(a)["outstanding"] is False
    assert get_schedule_state(a) == {"open": True, "outstanding": False, "automatic": False,
                                     "anchor": 1000, "nextDue": 1900}
    assert a.ticker_intervals() != []
    assert raw_anchor(a, REALM_ID) == 1000


def test_ticker_makes_the_quiet_attempt_at_anchor_plus_900_after_a_quiet_reopen():
    """[RED] ADR 0455 D1: the schedule still starts on a quiet reopen; the ticker makes
    the one quiet automatic attempt exactly at anchor + 900."""
    a = _reopened_quietly_at_1200()
    n = len(a.print_calls())
    a.fire("AUCTION_HOUSE_SHOW")

    pass_time(a, 699)   # 1899

    assert replicate_call_count(a) == 1
    assert get_schedule_state(a)["nextDue"] == 1900

    pass_time(a, 1)   # 1900

    assert replicate_call_count(a) == 2
    assert get_request_state(a) == {"outstanding": True, "startedAt": 1900, "automatic": True}
    assert len(a.print_calls()) == n
    assert get_schedule_state(a)["nextDue"] is None
    _answer(a)
    st = get_schedule_state(a)
    assert st["anchor"] == 1900 and st["nextDue"] == 2800


def test_reopen_one_second_before_due_sends_nothing():
    """[RED] ADR 0455 D1: now = anchor + 899 is still inside the interval."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 899)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert get_schedule_state(a)["nextDue"] == 1900
    pass_time(a, 1)
    assert replicate_call_count(a) == 2


def test_reopen_exactly_at_anchor_plus_900_attempts_on_open():
    """[GUARD] ADR 0455 D1 ('at or past'): now = anchor + 900 is due, so the open sends
    its quiet automatic attempt and the accepted answer re-anchors at the send time."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 900)   # 1900, closed
    _rows(a)
    n = len(a.print_calls())

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 2
    assert get_request_state(a) == {"outstanding": True, "startedAt": 1900, "automatic": True}
    assert len(a.print_calls()) == n
    fire_replicate_update(a)
    settle(a)
    st = get_schedule_state(a)
    assert st["anchor"] == 1900 and st["nextDue"] == 2800
    assert len(scans(a)) == 2
    new = a.print_calls()[n:]
    assert len(_finished(new)) == 1 and _began(new) == []


def test_pressed_scan_inside_the_interval_still_sends():
    """[RED today, GUARD once green] ADR 0455 D2: the Scan button is the operator's decision and sends inside
    the interval even though the open did not."""
    a = _reopened_quietly_at_1200()
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == 1
    n = len(a.print_calls())

    request_scan(a)

    assert replicate_call_count(a) == 2
    assert len(_began(a.print_calls()[n:])) == 1
    rs = get_request_state(a)
    assert rs["outstanding"] is True and rs["startedAt"] == 1200 and rs["automatic"] is False
    pass_time(a, 60)   # refused, abandoned 1260
    st = get_schedule_state(a)
    assert st["anchor"] == 1200 and st["nextDue"] == 2100   # ADR 0475 D3: a press moves it
    pass_time(a, 839)   # 2099
    assert replicate_call_count(a) == 2
    pass_time(a, 1)
    assert replicate_call_count(a) == 3


def test_slash_scan_inside_the_interval_still_sends():
    """[RED today, GUARD once green] ADR 0455 D2: '/market scan' also bypasses the due check."""
    a = _reopened_quietly_at_1200()
    a.fire("AUCTION_HOUSE_SHOW")
    n = len(a.print_calls())

    a.run_slash("/market scan")

    assert replicate_call_count(a) == 2
    rs = get_request_state(a)
    assert rs["startedAt"] == 1200 and rs["automatic"] is False
    assert len(_began(a.print_calls()[n:])) == 1
    assert raw_anchor(a, REALM_ID) == 1200   # ADR 0475 D2: the slash send moves the anchor


def test_close_and_reopen_inside_the_interval_never_resends():
    """[RED] ADR 0475 D2 (amends 0455 D2): there is no retry to forget; the anchor alone
    governs a reopen, so a reopen inside the interval sends nothing, whether the last
    attempt was answered-and-abandoned or never sent a retry at all."""
    a = _landed_at(1000)
    pass_time(a, 900)   # attempt sent 1900, anchor 1900
    pass_time(a, 60)    # abandoned 1960
    pass_time(a, 5)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 5)     # 1970

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 2
    assert get_schedule_state(a)["nextDue"] == 2800

    b = boot_ironledger_market()
    b.set_time(1000)
    b.fire("AUCTION_HOUSE_SHOW")
    pass_time(b, 60)    # abandoned, no retry
    assert get_schedule_state(b)["nextDue"] == 1900
    b.fire("AUCTION_HOUSE_CLOSED")
    pass_time(b, 10)
    b.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(b) == 1


def test_quiet_reopen_leaves_the_last_scan_and_anchor_untouched_and_ignores_a_stray_update():
    """[RED today, GUARD once green] ADR 0455 Consequences / 0323 R2: an inside-interval reopen behaves like an
    idle open, so an unrequested update is not read and nothing is re-anchored."""
    a = _reopened_quietly_at_1200()
    a.fire("AUCTION_HOUSE_SHOW")
    r0 = get_num_replicate_items_call_count(a)
    n = len(a.print_calls())
    stage_replicate_rows(a, [replicate_row(2770, count=1, buyout=5)])

    fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == 1
    assert raw_anchor(a, REALM_ID) == 1000
    assert get_scan_state(a) == {"state": "ok", "ts": 1000}
    assert get_num_replicate_items_call_count(a) == r0
    assert len(a.print_calls()) == n


def test_second_show_while_open_inside_the_interval_is_a_noop():
    """[RED today, GUARD once green] ADR 0455 D1: a repeated SHOW inside the interval sends nothing, does not
    move nextDue and does not stack a second attempt."""
    a = _landed_at(1000)
    pass_time(a, 200)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert get_schedule_state(a)["nextDue"] == 1900
    pass_time(a, 700)
    assert replicate_call_count(a) == 2


def test_reopen_after_the_interval_attempts_on_open_once_and_reanchors():
    """[RED] ADR 0388 D1/D2: a reopen long after the due time makes exactly one attempt
    (no stale due firing on top), and its answer anchors at the reopen."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 4000)
    _rows(a)

    a.fire("AUCTION_HOUSE_SHOW")
    pass_time(a, 5)

    assert replicate_call_count(a) == 2
    fire_replicate_update(a)
    settle(a)
    st = get_schedule_state(a)
    assert st["anchor"] == 5000 and st["nextDue"] == 5900
    assert len(scans(a)) == 2


def test_stale_timeout_of_a_closed_attempt_does_not_abandon_the_next_one():
    """[RED] ADR 0475 D1/D2: attempt A (sent 1000, deadline 1060) is closed at 1010; the
    reopen at 1020 sends nothing (inside the interval); a press at 1020 is attempt B
    (anchor 1020, deadline 1080) and A's deadline must not abandon it."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    pass_time(a, 10)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 10)
    a.fire("AUCTION_HOUSE_SHOW")   # 1020: nothing sent
    assert replicate_call_count(a) == 1
    request_scan(a)   # B sent 1020
    assert replicate_call_count(a) == 2
    pass_time(a, 41)   # 1061, past A's deadline
    assert get_request_state(a)["outstanding"] is True
    pass_time(a, 18)   # 1079
    assert get_request_state(a)["outstanding"] is True

    pass_time(a, 1)   # 1080

    assert get_request_state(a)["outstanding"] is False
    assert get_schedule_state(a)["nextDue"] == 1920


def test_second_show_and_a_press_while_outstanding_make_no_second_call():
    """[RED] ADR 0388 R2: a second SHOW, a press and the slash command while an attempt
    is outstanding are no-ops: no second call, no began line."""
    a = boot_ironledger_market()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    n = len(a.print_calls())

    a.fire("AUCTION_HOUSE_SHOW")
    request_scan(a)
    a.run_slash("/market scan")

    assert replicate_call_count(a) == 1
    assert len(a.print_calls()) == n
    rs = get_request_state(a)
    assert rs["outstanding"] is True and rs["automatic"] is True
    assert raw_anchor(a, REALM_ID) == 1000


def test_anchor_persists_across_reload_and_governs_the_next_open():
    """[RED] ADR 0455 D1: the anchor survives /reload (SavedVariables) and a reopen
    inside the interval sends nothing, with nextDue = anchor + 900 at once."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")

    a.reload()

    assert db(a).get("scanAnchor") == {REALM_ID: 1000}
    st = get_schedule_state(a)
    assert st["anchor"] == 1000 and st["nextDue"] is None
    pass_time(a, 100)   # 1100
    c0 = replicate_call_count(a)
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == c0
    assert get_schedule_state(a)["nextDue"] == 1900
    pass_time(a, 799)   # 1899
    assert replicate_call_count(a) == c0
    pass_time(a, 1)
    assert replicate_call_count(a) == c0 + 1


def test_anchor_is_kept_per_realm():
    """[RED] ADR 0388 D2/R4: another realm's fresh anchor does not suppress the on-open
    attempt; each realm keeps its own anchor."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    set_realm_id(a, OTHER_REALM_ID)   # ADR 0481: a realm is its id
    pass_time(a, 100)   # 1100
    _rows(a)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 2
    assert get_schedule_state(a)["anchor"] == 1100   # ADR 0475 D2: written at the send
    fire_replicate_update(a)
    settle(a)
    assert db(a).get("scanAnchor") == {REALM_ID: 1000, OTHER_REALM_ID: 1100}
    st = get_schedule_state(a)
    assert st["anchor"] == 1100 and st["nextDue"] == 2000
    set_realm_id(a, REALM_ID)
    assert get_schedule_state(a)["anchor"] == 1000


@pytest.mark.parametrize("bad", ["soon", -5, 0, True])
def test_invalid_stored_anchor_reads_as_absent(bad):
    """[RED] ADR 0388 R3: a stored anchor that is not a positive number reads as
    absent (no Lua error; on-open attempt; the send replaces it, no minute retry)."""
    a = boot_ironledger_market()
    seed_anchor(a, REALM_ID, bad)
    a.reload()
    a.set_time(1000)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert get_schedule_state(a)["anchor"] == 1000   # replaced by the send (ADR 0475 D2)
    pass_time(a, 60)
    assert get_schedule_state(a)["nextDue"] == 1900   # no minute retry


def test_future_stored_anchor_reads_as_now():
    """[RED] ADR 0388 R3 + 0455 D1: an anchor later than the server time is read as the
    current server time (1000), which is inside the interval: no on-open attempt, the
    next one is due 1900, not 9100."""
    a = boot_ironledger_market()
    seed_anchor(a, REALM_ID, 8200)
    a.reload()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 0
    assert get_request_state(a)["outstanding"] is False
    st = get_schedule_state(a)
    assert st["anchor"] == 1000 and st["nextDue"] == 1900
    pass_time(a, 899)
    assert replicate_call_count(a) == 0
    pass_time(a, 1)
    assert replicate_call_count(a) == 1
    assert get_request_state(a)["startedAt"] == 1900
    assert raw_anchor(a, REALM_ID) == 1900   # ADR 0475 D2: the send overwrites the future value


def test_server_time_going_backwards_fires_nothing_early():
    """[RED] ADR 0388 D2: a clock that steps back fires nothing; reaching the due time
    fires once."""
    a = _landed_at(1000)

    a.set_time(500)
    a.flush_tickers()
    a.flush_tickers()
    assert replicate_call_count(a) == 1

    a.set_time(1900)
    a.flush_tickers()
    assert replicate_call_count(a) == 2


def test_repeat_replicate_updates_after_acceptance_are_idempotent():
    """[RED] ADR 0388 D2 + 0323 R2: further updates after the accepted answer change
    nothing (no scan, no line, no read, no new request)."""
    a = _landed_at(1000)
    n = len(a.print_calls())
    r0 = get_num_replicate_items_call_count(a)
    pass_time(a, 2)

    for _ in range(5):
        fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == 1
    assert raw_anchor(a, REALM_ID) == 1000
    assert len(a.print_calls()) == n
    assert get_num_replicate_items_call_count(a) == r0
    assert replicate_call_count(a) == 1


def test_get_interval_seconds_is_900_on_the_modern_arm():
    """[RED] ADR 0388 D5: the modern arm answers the 15-minute interval; the removed
    minutes API stays removed."""
    a = boot_ironledger_market(client="forever")

    assert get_interval_seconds(a) == 900
    assert a.g.Ironledger_Market.GetIntervalMinutes is None
    assert a.g.Ironledger_Market.SetIntervalMinutes is None


