"""ADR 0006 -- a scan waits while its answer is arriving (amends Ironledger ADR 0475 D1).

The 60 s count from the later of the send and the last change in `GetNumReplicateItems()`
(D1, D2); a request still receiving rows ends 600 s after its send (D3). The mock's
`GetNumReplicateItems()` answers how many rows are staged, so staging more (or fewer) rows
is the server's answer arriving. All times are server time; `tick_to` walks the clock a
second at a time delivering the 1-second ticker.
"""
from __future__ import annotations

from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    get_request_state,
    replicate_row,
    scans,
    settle,
    stage_replicate_rows,
    tick_to,
)


def _stage(a, n):
    stage_replicate_rows(a, [replicate_row(300000 + i, count=1, buyout=10) for i in range(n)])


def _shown(t=1000, held=0):
    """Boot holding `held` rows of an earlier answer, open the AH at `t`: the on-open scan
    is sent at `t`."""
    a = boot_ironledger_market()
    _stage(a, held)
    a.set_time(t)
    a.fire("AUCTION_HOUSE_SHOW")
    return a


def _arrive(a, t, n):
    """`n` rows held by `t`, first noted by the check at `t`."""
    tick_to(a, t - 1)
    _stage(a, n)
    tick_to(a, t)


def _outstanding(a):
    return get_request_state(a)["outstanding"]


def test_an_answer_still_arriving_after_60s_is_read():
    """D2: rows arrive at 1030, 1055 and 1080; the event at 1100 is read and recorded."""
    a = _shown(1000)

    for t, n in ((1030, 100), (1055, 200), (1080, 300)):
        _arrive(a, t, n)
    tick_to(a, 1100)
    assert _outstanding(a) is True

    fire_replicate_update(a)
    settle(a)

    assert len(scans(a)) == 1


def test_a_request_whose_count_never_changes_ends_at_60s():
    """D2: holding an earlier answer's rows that never change, it ends at 1060 as before."""
    a = _shown(1000, held=50)

    tick_to(a, 1059)
    assert _outstanding(a) is True
    tick_to(a, 1060)

    assert _outstanding(a) is False


def test_a_request_ends_60s_after_its_rows_stop_arriving():
    """D2: the last change is at 1030, so it is outstanding at 1089 and ends at 1090."""
    a = _shown(1000)
    _arrive(a, 1030, 100)

    tick_to(a, 1089)
    assert _outstanding(a) is True
    tick_to(a, 1090)

    assert _outstanding(a) is False


def test_a_falling_count_is_progress():
    """D1: a new answer replacing a held one makes the count fall (500 to 20 at 1050):
    outstanding at 1109, ended at 1110."""
    a = _shown(1000, held=500)
    _arrive(a, 1050, 20)

    tick_to(a, 1109)
    assert _outstanding(a) is True
    tick_to(a, 1110)

    assert _outstanding(a) is False


def test_rows_arriving_past_600s_end_the_request_at_600s():
    """D3: rows change every 30 s, yet the request ends 600 s after its send."""
    a = _shown(1000)
    for k, t in enumerate(range(1030, 1600, 30), start=1):
        _arrive(a, t, 10 * k)

    tick_to(a, 1599)
    assert _outstanding(a) is True
    tick_to(a, 1600)

    assert _outstanding(a) is False


def test_an_answer_after_the_request_ended_is_not_read():
    """ADR 0323 R2 unchanged: once ended, a late event records nothing."""
    a = _shown(1000)
    _arrive(a, 1030, 100)
    tick_to(a, 1090)

    fire_replicate_update(a)
    settle(a)

    assert scans(a) == []
