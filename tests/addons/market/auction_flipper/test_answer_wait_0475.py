"""ADR 0475 -- a scan request waits for its answer, not its read, and is sent at most
every 15 minutes (red phase, ADR 0139, authoring the ratified plan).

The request's 60 s clock (R2: abandoned at send + 60 exactly) covers send -> first
`REPLICATE_ITEM_LIST_UPDATE` only. Once the answer is accepted no clock applies: the
read runs to its end and `GetRequestState().outstanding` stays true (R3) until it
finishes; `startedAt` and the window's "Scanning, Ns" keep counting from the SEND (R1).
The anchor (`Ironledger_MarketDB.scanAnchor[realm]`) is written by every actual send
(R6: defensively), and the next automatic attempt is anchor + 900 with no minute retry.

All times are server time. `tick_to` (this ADR's harness addition) walks the clock a
second at a time delivering only the 1-second ticker, so a read's queued `After(0)`
batches stay undelivered; `pass_time` also advances timers. Tags: [RED] fails today
because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.auctionflipper_mock import scan_age_text, scan_summary_text
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    db,
    fire_replicate_update,
    get_num_replicate_items_call_count,
    get_request_state,
    get_scan_state,
    get_schedule_state,
    link,
    open_ah_idle,
    pass_time,
    raw_anchor,
    replicate_call_count,
    replicate_row,
    request_scan,
    scans,
    seed_anchor,
    set_realm_id,
    settle,
    stage_item_info,
    stage_replicate_rows,
    stall_read,
    tick_to,
)
from tests.suite_defaults import REALM_ID

OTHER_REALM_ID = 7001

LINEN = 2589
FRESH = "|cff19ff19"
AGING = "|cffffd100"
STALE = "|cffff1919"
BASE = "1 listing, 1 item. 1 flip."
# ADR 0001 D3: the "No answer" summary; the countdown sentence follows it.
NO_ANSWER_SUMMARY = "No answer. The server answers one scan every 15 minutes."


# ── helpers ──────────────────────────────────────────────────────────────────────
def _rows(a, n=1):
    stage_replicate_rows(a, [replicate_row(300000 + i, count=1, buyout=10) for i in range(n)])


def _answer(a, n=1):
    _rows(a, n)
    fire_replicate_update(a)
    settle(a)


def _shown(t=1000, **kw):
    """Boot, set server time `t`, open the AH: the on-open attempt is sent at `t`."""
    a = boot_ironledger_market(**kw)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    return a


def _landed_at(t, **kw):
    """The on-open scan sent AND answered at `t` (anchor t, nextDue t + 900, one scan)."""
    a = _shown(t, **kw)
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    fire_replicate_update(a)
    settle(a)
    return a


def _outstanding(a):
    return get_request_state(a)["outstanding"]


def _finished(msgs):
    return [m for m in msgs if "finished" in m]


def _began(msgs):
    return [m for m in msgs if "began" in m]


def _mid_read(t_send=1000, t_stall=1059, t_now=1200, **kw):
    """Sent at `t_send`, answered at `t_stall` with 600 rows and one batch wave run,
    clock walked to `t_now` with the read still in flight."""
    a = _shown(t_send, **kw)
    tick_to(a, t_stall)
    stall_read(a)
    tick_to(a, t_now)
    return a


# ── 1-4: the send writes the anchor; the wait is 60 s; no retry ──────────────────
def test_send_writes_the_anchor_before_any_answer():
    """[RED] D2: the automatic send itself writes the anchor (1000) before any answer."""
    a = _shown(1000)

    assert raw_anchor(a, REALM_ID) == 1000
    assert get_schedule_state(a) == {"open": True, "outstanding": True, "automatic": True,
                                     "anchor": 1000, "nextDue": None}
    assert scans(a) == []


def test_unanswered_request_abandoned_at_exactly_60s():
    """[RED] D1/R2: outstanding through 1059 (also at 1030), abandoned at 1060 exactly."""
    a = _shown(1000)

    pass_time(a, 30)
    assert get_request_state(a) == {"outstanding": True, "startedAt": 1000, "automatic": True}
    assert get_schedule_state(a)["nextDue"] is None
    pass_time(a, 29)   # 1059
    assert get_request_state(a) == {"outstanding": True, "startedAt": 1000, "automatic": True}
    assert get_schedule_state(a)["nextDue"] is None

    pass_time(a, 1)   # 1060

    assert _outstanding(a) is False
    assert replicate_call_count(a) == 1


def test_pressed_unanswered_request_abandoned_at_exactly_60s():
    """[RED] D1/R2: a press at 1300 is outstanding at 1359 and abandoned at 1360."""
    a = _landed_at(1000)
    pass_time(a, 300)
    request_scan(a)

    pass_time(a, 59)
    assert _outstanding(a) is True
    pass_time(a, 1)

    assert _outstanding(a) is False


def test_lazy_getter_applies_the_60s_deadline_with_no_tick():
    """[RED] D1/R2: with no ticker delivered, the getter alone answers outstanding at
    1059 and not outstanding at 1060."""
    a = _shown(1000)

    a.set_time(1059)
    assert _outstanding(a) is True
    a.set_time(1060)
    assert _outstanding(a) is False


def test_unanswered_attempt_waits_15_minutes_with_no_retry():
    """[RED] D2: abandoned at 1060, the next attempt is anchor + 900 = 1900; nothing is
    sent at the old retry times; the 1900 send moves the anchor to 1900."""
    a = _shown(1000)

    pass_time(a, 60)

    assert get_schedule_state(a) == {"open": True, "outstanding": False, "automatic": False,
                                     "anchor": 1000, "nextDue": 1900}
    tick_to(a, 1090)
    assert replicate_call_count(a) == 1
    tick_to(a, 1150)
    assert replicate_call_count(a) == 1
    tick_to(a, 1899)
    assert replicate_call_count(a) == 1

    tick_to(a, 1900)

    assert replicate_call_count(a) == 2
    rs = get_request_state(a)
    assert rs["startedAt"] == 1900 and rs["automatic"] is True
    assert raw_anchor(a, REALM_ID) == 1900


def test_an_hour_unanswered_sends_once_per_900s():
    """[RED] D2: an hour with no answer is four sends, at 1000, 1900, 2800 and 3700."""
    a = _shown(1000)
    calls, anchors = {}, []
    for t in range(1001, 4600):
        pass_time(a, 1)
        calls[t] = replicate_call_count(a)
        anc = raw_anchor(a, REALM_ID)
        if not anchors or anchors[-1] != anc:
            anchors.append(anc)

    for t, n in calls.items():
        expected = 1 if t < 1900 else 2 if t < 2800 else 3 if t < 3700 else 4
        assert n == expected, t
    assert anchors == [1000, 1900, 2800, 3700]


# ── 5-10: the read is on no clock ────────────────────────────────────────────────
def test_incident_answer_then_long_read_is_recorded_anchor_is_the_read_end():
    """[RED] D1/R1/R3: answered at 1059, a read that outlasts the old deadline stays
    outstanding from the send and is recorded when it ends. Amended by addons ADR 0002 D1:
    the anchor then moves to the read's end (1260), not the send."""
    a = _shown(1000)
    before = len(a.print_calls())
    tick_to(a, 1059)
    stall_read(a, 600)
    # ADR 0006: the wait reads the row count each second; once the read starts, nothing does.
    reads = get_num_replicate_items_call_count(a)
    for t in (1061, 1200, 1259):
        tick_to(a, t)
        assert get_request_state(a) == {"outstanding": True, "startedAt": 1000,
                                        "automatic": True}, t
        assert get_schedule_state(a)["nextDue"] is None, t
        assert scans(a) == [], t
        assert replicate_call_count(a) == 1, t
        assert get_num_replicate_items_call_count(a) == reads, t
        assert _finished(a.print_calls()[before:]) == [], t

    a.set_time(1260)
    settle(a)

    assert len(scans(a)) == 1 and scans(a)[0]["count"] == 600
    assert len(_finished(a.print_calls()[before:])) == 1
    assert get_scan_state(a) == {"state": "ok", "ts": 1260}
    assert raw_anchor(a, REALM_ID) == 1260
    assert get_schedule_state(a) == {"open": True, "outstanding": False, "automatic": False,
                                     "anchor": 1260, "nextDue": 2160}
    tick_to(a, 2159)
    assert replicate_call_count(a) == 1
    tick_to(a, 2160)
    assert replicate_call_count(a) == 2


def test_read_survives_getter_poll_with_no_ticker():
    """[RED] R3/R2: a read in flight is not abandoned by a getter poll long after the
    old deadline, with no ticker delivered; it still records."""
    a = _shown(1000)
    a.set_time(1001)
    stall_read(a)

    a.set_time(1500)

    assert get_request_state(a)["outstanding"] is True
    assert get_request_state(a)["startedAt"] == 1000
    assert get_schedule_state(a)["nextDue"] is None
    settle(a)
    assert len(scans(a)) == 1


def test_ticker_sends_nothing_while_a_read_spans_anchor_plus_900():
    """[RED] R3: a read still in flight at anchor + 900 sends nothing and is not
    abandoned; it records when it ends."""
    a = _shown(1000)
    tick_to(a, 1005)
    stall_read(a)

    tick_to(a, 1950)

    assert replicate_call_count(a) == 1
    assert _outstanding(a) is True
    assert get_schedule_state(a)["nextDue"] is None
    settle(a)
    assert len(scans(a)) == 1


@pytest.mark.parametrize("how", ["load", "grace"])
def test_5000_row_read_with_pending_items_far_past_60s(how):
    """[RED] D1/R3: a 5000-row read with two rows awaiting item data runs ~114 s past
    the send with no clock on it, then finishes by item load or by R11's grace."""
    a = _shown(1000)
    rows = [replicate_row(300000 + i, count=1, buyout=10) for i in range(5000)]
    for i in (7, 4990):
        rows[i] = replicate_row(300000 + i, count=1, buyout=10, has_all_info=False)
    stage_replicate_rows(a, rows)
    a.set_time(1010)
    before = len(a.print_calls())
    fire_replicate_update(a)

    for wave in range(19):
        a.set_time(1010 + 6 * (wave + 1))
        a.flush_timers()
        a.flush_tickers()
        assert _outstanding(a) is True, wave
        assert scans(a) == [], wave
        assert replicate_call_count(a) == 1, wave
    assert int(a.g.GetServerTime()) == 1124

    if how == "load":
        for i in (7, 4990):
            rows[i] = replicate_row(300000 + i, count=1, buyout=10)
        stage_replicate_rows(a, rows)
        a.item_data_load_result(300007, True)
        a.item_data_load_result(304990, True)
    else:
        a.flush_timers()

    assert len(scans(a)) == 1 and scans(a)[0]["count"] == 5000
    (line,) = _finished(a.print_calls()[before:])
    if how == "grace":
        assert "2 late" in line
    else:
        assert "late" not in line
    assert raw_anchor(a, REALM_ID) == 1124   # addons ADR 0002 D1: the read's end
    assert get_schedule_state(a)["nextDue"] == 2024
    assert a.item_load_requests() == [300007, 304990]


def test_press_slash_show_during_long_read_are_noops():
    """[RED] R3: a press, the slash command and a repeated SHOW during a long read send
    nothing and say nothing."""
    a = _mid_read()
    n = len(a.print_calls())

    request_scan(a)
    a.run_slash("/market scan")
    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1000
    assert _began(a.print_calls()[n:]) == []
    assert get_request_state(a)["startedAt"] == 1000
    assert _outstanding(a) is True


def test_scan_button_during_long_read_is_a_noop():
    """[RED] R3: the window's Scan button click during a long read sends nothing."""
    a = _mid_read(client="forever", with_flipper=True)
    btn = a.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")
    n = len(a.print_calls())

    btn.Click(btn)

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1000
    assert _began(a.print_calls()[n:]) == []
    assert get_request_state(a)["startedAt"] == 1000


def test_second_update_during_read_is_ignored():
    """[GUARD] 0323 R10/R2: a second update mid-read is never read; the read finishes
    once. The restaged list leaves rows 501 to 600 empty: ADR 0012 counts them missing, so
    the record says 600 announced and 500 delivered."""
    a = _shown(1000)
    a.set_time(1010)
    stall_read(a)
    tick_to(a, 1100)
    stage_replicate_rows(a, [replicate_row(2770 + i, count=1, buyout=5) for i in range(3)])

    fire_replicate_update(a)
    fire_replicate_update(a)

    assert get_num_replicate_items_call_count(a) == 1
    settle(a)
    assert len(scans(a)) == 1
    assert scans(a)[0]["firstCount"] == 600 and scans(a)[0]["count"] == 500


# ── 11-12: an answer after the deadline is never read (R2) ───────────────────────
def test_answer_after_deadline_not_recorded_anchor_stays_send():
    """[RED] D1/R2: an answer at 1061 is not read or recorded; the anchor stays the
    send (1000) and the next attempt is 1900."""
    a = _shown(1000)
    before = len(a.print_calls())
    _rows(a)
    tick_to(a, 1061)
    # ADR 0006: the wait read the row count each second; the late answer reads nothing more.
    reads = get_num_replicate_items_call_count(a)

    fire_replicate_update(a)
    settle(a)

    assert scans(a) == []
    assert _finished(a.print_calls()[before:]) == []
    assert get_num_replicate_items_call_count(a) == reads
    assert raw_anchor(a, REALM_ID) == 1000
    assert get_scan_state(a)["state"] == "no_scan"
    tick_to(a, 1899)
    assert replicate_call_count(a) == 1
    tick_to(a, 1900)
    assert replicate_call_count(a) == 2


@pytest.mark.parametrize("t,recorded", [(1075, 0), (1060, 0), (1059, 1)])
def test_late_answer_with_no_tick_in_between(t, recorded):
    """[RED for 1060/1075, GUARD for 1059] R2: the handler applies the deadline itself
    (inclusive at send + 60), with no tick or getter having run since the send."""
    a = _shown(1000)
    _rows(a)
    a.set_time(t)

    fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == recorded
    assert get_num_replicate_items_call_count(a) == recorded


# ── 13-17: close and reload hold the 15 minutes ──────────────────────────────────
def test_close_mid_wait_then_reopen_inside_interval_sends_nothing():
    """[RED] D2: closing mid-wait and reopening at 1020 sends nothing; the attempt
    comes at anchor + 900."""
    a = _shown(1000)
    pass_time(a, 10)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 10)
    n = len(a.print_calls())

    a.fire("AUCTION_HOUSE_SHOW")   # 1020

    assert replicate_call_count(a) == 1
    assert get_schedule_state(a) == {"open": True, "outstanding": False, "automatic": False,
                                     "anchor": 1000, "nextDue": 1900}
    assert _began(a.print_calls()[n:]) == []
    tick_to(a, 1899)
    assert replicate_call_count(a) == 1
    tick_to(a, 1900)
    assert replicate_call_count(a) == 2


def test_close_mid_read_records_nothing_keeps_send_anchor_reopen_quiet():
    """[RED] R4: a close mid-read records nothing and keeps the send anchor; a reopen
    at 1600 sends nothing and the next attempt is 1900."""
    a = _shown(1000)
    before = len(a.print_calls())
    tick_to(a, 1005)
    stall_read(a)
    tick_to(a, 1100)

    a.fire("AUCTION_HOUSE_CLOSED")
    settle(a)
    pass_time(a, 500)

    assert scans(a) == []
    assert raw_anchor(a, REALM_ID) == 1000
    assert replicate_call_count(a) == 1
    assert _finished(a.print_calls()[before:]) == []
    a.fire("AUCTION_HOUSE_SHOW")   # 1600
    assert replicate_call_count(a) == 1
    assert get_schedule_state(a)["nextDue"] == 1900
    tick_to(a, 1899)
    assert replicate_call_count(a) == 1
    tick_to(a, 1900)
    assert replicate_call_count(a) == 2


@pytest.mark.parametrize("landed", [False, True])
def test_reopen_at_anchor_plus_899_quiet_at_plus_900_sends_once(landed):
    """[RED unanswered / GUARD landed] D2/0455 D1: a reopen at anchor + 899 is quiet; at
    anchor + 900 it sends once and re-anchors."""
    a = _landed_at(1000) if landed else _shown(1000)
    tick_to(a, 1010)
    a.fire("AUCTION_HOUSE_CLOSED")

    a.set_time(1899)
    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert get_schedule_state(a)["nextDue"] == 1900
    a.fire("AUCTION_HOUSE_CLOSED")
    a.set_time(1900)
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == 2
    assert get_request_state(a)["startedAt"] == 1900
    assert raw_anchor(a, REALM_ID) == 1900
    a.flush_tickers()
    assert replicate_call_count(a) == 2


@pytest.mark.parametrize("reload_at", [1005, 1059, 1200])
def test_reload_after_unanswered_send_waits_for_anchor_plus_900(reload_at):
    """[RED] D2: a /reload after an unanswered send keeps the anchor (1000); the reopen
    sends nothing, and the attempt is at 1900. A late update after the reload is not
    read."""
    a = _shown(1000)
    pass_time(a, reload_at - 1000)

    a.reload()

    assert db(a).get("scanAnchor") == {REALM_ID: 1000}
    assert get_schedule_state(a)["nextDue"] is None   # closed
    c0 = replicate_call_count(a)
    n0 = get_num_replicate_items_call_count(a)
    _rows(a)
    fire_replicate_update(a)
    settle(a)
    assert scans(a) == []
    assert get_num_replicate_items_call_count(a) == n0
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == c0
    assert get_schedule_state(a)["nextDue"] == 1900
    assert _outstanding(a) is False
    tick_to(a, 1899)
    assert replicate_call_count(a) == c0
    tick_to(a, 1900)
    assert replicate_call_count(a) == c0 + 1


def test_reload_mid_read_records_nothing_and_no_resend_inside_interval():
    """[RED] R4/D2: a reload mid-read records nothing; the reopen at 1100 sends nothing
    and the anchor is still the send (1000)."""
    a = _mid_read(t_now=1100)

    a.reload()
    c0 = replicate_call_count(a)
    a.fire("AUCTION_HOUSE_SHOW")
    settle(a)

    assert scans(a) == []
    assert raw_anchor(a, REALM_ID) == 1000
    assert replicate_call_count(a) == c0
    tick_to(a, 1899)
    assert replicate_call_count(a) == c0
    tick_to(a, 1900)
    assert replicate_call_count(a) == c0 + 1


# ── 18-21: stored anchors ────────────────────────────────────────────────────────
def test_future_stored_anchor_overwritten_by_next_send():
    """[RED] R3 of 0388 + D2: a future anchor reads as now; the next send overwrites it."""
    a = boot_ironledger_market()
    seed_anchor(a, REALM_ID, 8200)
    a.reload()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 0
    st = get_schedule_state(a)
    assert st["anchor"] == 1000 and st["nextDue"] == 1900
    pass_time(a, 900)
    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1900


def test_future_stored_anchor_overwritten_by_a_press():
    """[RED] D2/D3: a press at 1100 over a future anchor writes 1100; abandoned, the
    next attempt is 2000."""
    a = boot_ironledger_market()
    seed_anchor(a, REALM_ID, 8200)
    a.reload()
    a.set_time(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    pass_time(a, 100)

    request_scan(a)

    assert raw_anchor(a, REALM_ID) == 1100
    pass_time(a, 60)
    assert get_schedule_state(a)["nextDue"] == 2000


@pytest.mark.parametrize("bad", ["soon", -5, 0, True])
def test_invalid_stored_anchor_replaced_by_the_send(bad):
    """[RED] 0388 R3 + D2: an invalid stored anchor reads as absent, the open sends, and
    the send replaces it; abandoned, the next attempt is 1900 with no retry."""
    a = boot_ironledger_market()
    seed_anchor(a, REALM_ID, bad)
    a.reload()
    a.set_time(1000)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1000
    pass_time(a, 60)
    assert get_schedule_state(a)["nextDue"] == 1900
    tick_to(a, 1100)
    assert replicate_call_count(a) == 1


@pytest.mark.parametrize("corrupt", ["corrupt", 5])
def test_corrupt_scan_anchor_table_is_replaced_at_send(corrupt):
    """[RED] R6: a `scanAnchor` that is not a table is replaced by one at the send, which
    never raises."""
    a = boot_ironledger_market()
    a.lua.eval("function(v) Ironledger_MarketDB = Ironledger_MarketDB or {}; "
               "Ironledger_MarketDB.scanAnchor = v end")(corrupt)
    a.set_time(1000)

    a.fire("AUCTION_HOUSE_SHOW")

    assert replicate_call_count(a) == 1
    assert db(a).get("scanAnchor") == {REALM_ID: 1000}


# ── 20: refused sends write nothing ──────────────────────────────────────────────
def test_refused_send_with_the_ah_closed_does_not_move_the_anchor():
    """[GUARD] D2: a press with the auction house closed sends nothing and writes nothing."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    pass_time(a, 100)

    request_scan(a)

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1000


def test_refused_sends_while_outstanding_do_not_move_the_anchor():
    """[RED] D2: a press at 1010 and the slash at 1020 while the 1000 send is
    outstanding send nothing and leave the anchor at 1000."""
    a = _shown(1000)
    pass_time(a, 10)
    request_scan(a)
    pass_time(a, 10)
    a.run_slash("/market scan")

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1000


def test_refused_sends_during_a_read_do_not_move_the_anchor():
    """[RED] D2/R3: a press and the slash during a read leave the anchor unchanged."""
    a = _shown(1000)
    tick_to(a, 1005)
    stall_read(a)
    tick_to(a, 1100)

    request_scan(a)
    a.run_slash("/market scan")

    assert replicate_call_count(a) == 1
    assert raw_anchor(a, REALM_ID) == 1000


# ── 22-26: presses, realms, clock ────────────────────────────────────────────────
def test_pressed_send_moves_anchor_at_once_and_unanswered_waits_from_it():
    """[RED] D3: a press at 1300 writes 1300 at once; unanswered, the next attempt is
    2200, with nothing at 1900."""
    a = _landed_at(1000)
    pass_time(a, 300)

    request_scan(a)

    assert raw_anchor(a, REALM_ID) == 1300
    assert get_schedule_state(a)["anchor"] == 1300
    pass_time(a, 60)
    assert get_schedule_state(a)["nextDue"] == 2200
    tick_to(a, 1900)
    assert replicate_call_count(a) == 2
    tick_to(a, 2199)
    assert replicate_call_count(a) == 2
    tick_to(a, 2200)
    assert replicate_call_count(a) == 3


def test_pressed_send_answered_anchor_moves_to_the_recorded_scan():
    """[RED] D3, amended by addons ADR 0002 D1: a press at 1300 anchors at 1300; its answer,
    recorded at 1307, moves the anchor to 1307; next due 2207."""
    a = _landed_at(1000)
    pass_time(a, 300)
    request_scan(a)
    assert raw_anchor(a, REALM_ID) == 1300
    pass_time(a, 7)

    _answer(a)

    assert raw_anchor(a, REALM_ID) == 1307
    assert get_schedule_state(a)["nextDue"] == 2207


def test_press_after_unanswered_automatic_sends_and_resets_clock():
    """[RED] D3: after an unanswered automatic attempt a press at 1100 sends, anchors at
    1100, and the next automatic attempt is 2000, not 1900."""
    a = _shown(1000)
    tick_to(a, 1100)
    n = len(a.print_calls())

    request_scan(a)

    assert replicate_call_count(a) == 2
    assert raw_anchor(a, REALM_ID) == 1100
    assert get_request_state(a)["automatic"] is False
    assert len(_began(a.print_calls()[n:])) == 1
    tick_to(a, 1160)
    assert get_schedule_state(a)["nextDue"] == 2000
    tick_to(a, 1900)
    assert replicate_call_count(a) == 2
    tick_to(a, 1999)
    assert replicate_call_count(a) == 2
    tick_to(a, 2000)
    assert replicate_call_count(a) == 3


def test_stray_late_update_then_press_records_only_the_press():
    """[GUARD] R2/0323 R2: a stray update after abandonment is ignored; a later press
    is the only scan recorded, anchored at its send."""
    a = _shown(1000)
    tick_to(a, 1070)
    _rows(a)
    fire_replicate_update(a)
    settle(a)
    assert scans(a) == []
    tick_to(a, 1075)

    request_scan(a)
    fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == 1
    assert raw_anchor(a, REALM_ID) == 1075
    assert get_scan_state(a) == {"state": "ok", "ts": 1075}


def test_multi_realm_anchors_independent_for_unanswered_sends():
    """[RED] D2: each realm keeps its own anchor, an unanswered send included."""
    a = _landed_at(1000)
    a.fire("AUCTION_HOUSE_CLOSED")
    set_realm_id(a, OTHER_REALM_ID)   # ADR 0481: a realm is its id
    pass_time(a, 100)
    a.fire("AUCTION_HOUSE_SHOW")   # sends at 1100, unanswered

    pass_time(a, 60)

    assert db(a).get("scanAnchor") == {REALM_ID: 1000, OTHER_REALM_ID: 1100}
    assert get_schedule_state(a)["nextDue"] == 2000
    assert replicate_call_count(a) == 2
    set_realm_id(a, REALM_ID)
    assert get_schedule_state(a)["anchor"] == 1000


def test_clock_step_back_after_send_sends_nothing_early():
    """[GUARD] D2: a clock that steps back sends nothing; reaching 1900 sends once."""
    a = _shown(1000)
    tick_to(a, 1060)

    a.set_time(500)
    a.flush_tickers()
    a.flush_tickers()
    assert replicate_call_count(a) == 1

    a.set_time(1900)
    a.flush_tickers()
    assert replicate_call_count(a) == 2


# ── 27-32: the window ────────────────────────────────────────────────────────────
def _flipper(t=None):
    a = boot_ironledger_market(client="forever", with_flipper=True)
    if t is not None:
        a.set_time(t)
    return a


def _stage_flip(a):
    lk = link(LINEN)
    stage_item_info(a, lk, sell_price=50)
    stage_replicate_rows(a, [replicate_row(LINEN, item_link=lk, count=1, buyout=10)])


def _flipper_landed_at(t):
    a = _flipper(t)
    a.fire("AUCTION_HOUSE_SHOW")
    _stage_flip(a)
    fire_replicate_update(a)
    settle(a)
    return a


def _btn(a):
    return a.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")


def _btn_enabled(a):
    b = _btn(a)
    return bool(b.IsEnabled(b))


def _btn_label(a):
    b = _btn(a)
    return b.GetText(b)


def test_pressed_request_scanning_until_59s_no_answer_red_at_60s():
    """[RED] D1/0388 R5: a pressed request reads 'Scanning, Ns' through 59 and the red
    'No answer' (no-answer summary and countdown, Scan enabled) at 60."""
    a = _flipper(940)
    open_ah_idle(a)   # on-open attempt sent 940, abandoned 1000
    b = _btn(a)
    b.Click(b)   # sent 1000

    pass_time(a, 30)
    assert scan_age_text(a) == f"{AGING}Scanning, 30s|r"
    pass_time(a, 29)
    assert scan_age_text(a) == f"{AGING}Scanning, 59s|r"
    assert _btn_enabled(a) is False
    pass_time(a, 1)

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == NO_ANSWER_SUMMARY + " Next scan in 14m 0s."   # ADR 0001 D3
    assert _btn_label(a) == "Scan"
    assert _btn_enabled(a) is True


def test_automatic_unanswered_reads_no_answer_and_counts_to_anchor_plus_900():
    """[RED] D4, amended by ADR 0001 D2: an unanswered automatic attempt reads
    'Scanning, Ns' through 59, then the red 'No answer' with the countdown to
    anchor + 900."""
    a = _flipper_landed_at(1000)

    pass_time(a, 900)
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    pass_time(a, 59)
    assert scan_age_text(a) == f"{AGING}Scanning, 59s|r"
    pass_time(a, 1)   # 1960

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == NO_ANSWER_SUMMARY + " Next scan in 14m 0s."
    assert _btn_label(a) == "Scan"
    assert _btn_enabled(a) is True


def test_first_open_unanswered_reads_no_answer_and_counts_to_anchor_plus_900():
    """[RED] D4, amended by ADR 0001 D2: with no previous scan, 'Scanning, 30s' at 1030
    with no countdown; at 1060 the red 'No answer' and the countdown."""
    a = _flipper(1000)
    a.fire("AUCTION_HOUSE_SHOW")

    pass_time(a, 30)
    assert scan_age_text(a) == f"{AGING}Scanning, 30s|r"
    assert "Next scan" not in (scan_summary_text(a) or "")
    pass_time(a, 30)

    assert scan_summary_text(a) == NO_ANSWER_SUMMARY + " Next scan in 14m 0s."
    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert _btn_enabled(a) is True


def test_window_scanning_count_grows_through_a_long_read_never_no_answer():
    """[RED] R1: 'Scanning, Ns' counts from the send through the read (130 s at 1130),
    never 'No answer'; the landing at 1131 reads fresh with the countdown to 2031 (addons
    ADR 0002 D1)."""
    a = _flipper(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    tick_to(a, 1059)
    stall_read(a, 600)
    for t in range(1060, 1131):
        tick_to(a, t)
        assert "No answer" not in (scan_age_text(a) or ""), t

    assert scan_age_text(a) == f"{AGING}Scanning, 130s|r"
    assert _btn_label(a) == "Scanning"
    assert _btn_enabled(a) is False
    assert "Next scan" not in (scan_summary_text(a) or "")

    a.set_time(1131)
    settle(a)
    a.flush_tickers()

    assert scan_age_text(a) == f"{FRESH}0s ago|r"
    assert "Next scan in 15m 0s." in scan_summary_text(a)


def test_countdown_measured_from_the_read_end():
    """[RED] D4, amended by addons ADR 0002 D1: sent 1000, answered 1059, finished 1200:
    the countdown is to 2100."""
    a = _flipper(1000)
    a.fire("AUCTION_HOUSE_SHOW")
    tick_to(a, 1059)
    stall_read(a, 600)
    a.set_time(1200)

    settle(a)
    a.flush_tickers()

    assert scan_summary_text(a).endswith("Next scan in 15m 0s.")


def test_no_automatic_retry_after_pressed_refusal_red_sticky():
    """[RED] R5/D2: a pressed refusal stays red with no retry; the next request is the
    automatic one at anchor + 900, which when abandoned is red too (ADR 0001 D2)."""
    a = _flipper(940)
    open_ah_idle(a)
    b = _btn(a)
    b.Click(b)   # 1000
    pass_time(a, 60)
    assert scan_age_text(a) == f"{STALE}No answer|r"
    c0 = replicate_call_count(a)

    pass_time(a, 60)   # 1120

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert replicate_call_count(a) == c0
    assert "Scanning" not in scan_age_text(a)
    assert get_schedule_state(a)["nextDue"] == 1900
    pass_time(a, 780)   # 1900
    assert replicate_call_count(a) == c0 + 1
    assert scan_age_text(a) == f"{AGING}Scanning, 0s|r"
    pass_time(a, 60)   # 1960

    assert scan_age_text(a) == f"{STALE}No answer|r"
    assert scan_summary_text(a) == NO_ANSWER_SUMMARY + " Next scan in 14m 0s."


def test_age_label_stays_last_recorded_scan_through_unanswered_sends():
    """[RED] D4, amended by ADR 0001 D2: unanswered sends at 1900 and 2800 read the red
    'No answer', and never change the age's source: the press after them still names the
    last recorded scan's (1000)."""
    a = _flipper_landed_at(1000)

    pass_time(a, 960)   # 1960: the 1900 send abandoned
    assert scan_age_text(a) == f"{STALE}No answer|r"
    pass_time(a, 900)   # 2860: the 2800 send abandoned
    assert scan_age_text(a) == f"{STALE}No answer|r"
    a.run_slash("/market scan")   # 2860: the anchor (2800) is 60 s old
    assert "Ironledger_Market: scan began. Last answer landed 31m ago." in a.chat_lines()
