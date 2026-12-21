"""ADR 0012: a Market scan records the rows its answer announced and the rows it delivered.

`firstCount` is `GetNumReplicateItems()` as the answer's event lands: the rows the answer
announced. `count` is the rows actually read and recorded: a row that comes back empty (no item id,
as when the client's list restarts mid-read) is counted as missing, never dropped, and never
reaches `count`. So a read cut short reads `count / firstCount` well under 1, which is what
Ironledger ADR 0307 D1b judges at ingest. The record writes none of `itemDBcount`, `newItems`,
`missingSellers` and `testScan`.

Tags: [RED] fails today because the feature is missing.
"""
from __future__ import annotations

from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    open_ah_idle,
    replicate_row,
    request_scan,
    scans,
    settle,
    stage_replicate_rows,
)

LINEN, ORE, GHOST = 2589, 2770, 999999


def _rows(n, start=300000):
    return [replicate_row(start + i, count=1, buyout=10) for i in range(n)]


def _requested():
    a = boot_ironledger_market()
    open_ah_idle(a)
    request_scan(a)
    return a


def _finished(a, before):
    return [m for m in a.print_calls()[before:] if "finished" in m]


def test_a_whole_read_records_the_rows_announced_and_the_rows_delivered():
    """[RED] D1, D2: every row read: firstCount and count are both the row count."""
    a = _requested()
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10),
                             replicate_row(LINEN, count=2, buyout=20),
                             replicate_row(ORE, count=1, buyout=5)])
    fire_replicate_update(a)
    settle(a)

    (rec,) = scans(a)
    assert rec["firstCount"] == 3
    assert rec["count"] == 3
    assert rec["itemsCount"] == 2


def test_a_read_whose_list_restarts_counts_the_rows_it_never_got():
    """[RED] D2, D3: 600 rows announced; after the first batch of 250 the client's list
    restarts with 100 rows, so rows 251 to 600 come back empty. firstCount stays 600, count is
    the 250 recorded, and the finish line names the 350 missing."""
    a = _requested()
    stage_replicate_rows(a, _rows(600))
    before = len(a.print_calls())
    fire_replicate_update(a)       # the first batch is read in the event itself
    stage_replicate_rows(a, _rows(100, start=400000))
    settle(a)

    (rec,) = scans(a)
    assert rec["firstCount"] == 600
    assert rec["count"] == 250
    (line,) = _finished(a, before)
    assert "250 listings" in line
    assert "350 missing" in line


def test_a_pending_row_that_comes_back_empty_is_missing_not_recorded():
    """[RED] D2: a row waiting on its item's data that is empty at the grace read is counted
    missing; count holds only the row recorded."""
    a = _requested()
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10),
                             replicate_row(ORE, count=1, buyout=5, has_all_info=False)])
    fire_replicate_update(a)
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    a.advance(3)                   # the grace read
    settle(a)

    (rec,) = scans(a)
    assert rec["firstCount"] == 2
    assert rec["count"] == 1


def test_a_skipped_row_is_announced_but_not_counted():
    """[RED] D1, D2: a row whose item the client says does not exist is skipped, as before
    (Ironledger ADR 0323 R11): it is in firstCount and not in count, and it is not missing."""
    a = _requested()
    a.set_item_exists(GHOST, False)
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10),
                             replicate_row(GHOST, count=1, buyout=5, has_all_info=False)])
    before = len(a.print_calls())
    fire_replicate_update(a)
    settle(a)

    (rec,) = scans(a)
    assert rec["firstCount"] == 2
    assert rec["count"] == 1
    (line,) = _finished(a, before)
    assert "1 skipped" in line
    assert "missing" not in line


def test_the_record_writes_none_of_the_other_four_scan_fields():
    """[RED] D4: no itemDBcount, newItems, missingSellers or testScan."""
    a = _requested()
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    fire_replicate_update(a)
    settle(a)

    (rec,) = scans(a)
    for key in ("itemDBcount", "newItems", "missingSellers", "testScan"):
        assert key not in rec
