"""ADR 0323 R10/R11 -- "Rulings at implementation" (operator, 2026-10-09). RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's ratified plan verbatim.

R10: a requested scan's answer is read 250 rows per batch, each next batch scheduled
on a later frame (`C_Timer.After`), never the whole ~90,000-row snapshot in one pass;
the record, the in-memory scan and the callbacks land once, after the LAST batch,
exactly as one scan today. A request made while a scan is still being read is
refused like an in-flight one.

R11: a row whose `hasAllInfo` (the 18th `GetReplicateItemInfo` return) is false is
not read in its batch -- the item's data is requested
(`C_Item.RequestLoadItemDataByID`) and the row is read again by index when
`ITEM_DATA_LOAD_RESULT` reports that item loaded. A row for an item the client says
does not exist (`C_Item.DoesItemExistByID` false) is skipped and counted. The scan
finishes when every row is read or skipped, or 2 seconds after the last batch, after
which the rows still waiting are recorded with what they answer and counted; the
finish line reports the skipped and late counts when either is non-zero.

**Right-reason red, by construction.** `addons/Ironledger_Market/Ironledger_Market.lua`
exists today (R1/R2/R3 already implemented) but `handleReplicateUpdate` reads every
row synchronously in ONE pass, with no `hasAllInfo`/`DoesItemExistByID` gating and no
batching at all. So every `[RED]` test below reds on a genuine `AssertionError` --
the scan is already fully recorded (or a row already included/excluded the wrong
way) by the time the test's first post-fire assertion runs -- never on a missing
symbol or a harness/mock error.

**Pinned finish-line wording (red-phase choice, stated here since the ADR leaves the
exact phrasing to the implementer):** the existing finish line
("Ironledger_Market: scan finished. <n> listings, <k> items.") gains ", <n> skipped"
and/or ", <n> late" clauses, each appended ONLY when its count is non-zero, before
the trailing period -- e.g. "Ironledger_Market: scan finished. 2 listings, 2 items, 1
late." A scan with neither is unchanged (guarded by the existing
`tests/addons/market/test_scan.py` finish-line specs, which name no such clause).

Harness additions (additive, `tests/wow_addon_harness.py`): a `GetReplicateItemInfo`
call counter (`MOCK_GET_REPLICATE_ITEM_INFO_CALL_COUNT`, read via
`tests.ironledger_market_mock.get_replicate_item_info_call_count`) and
`C_Item.DoesItemExistByID` (`Addon.set_item_exists`, existence-gated into
`forever.json`'s own `api` list alongside its `C_Item.RequestLoadItemDataByID`/
`IsItemDataCachedByID` siblings) -- `RequestLoadItemDataByID`/`IsItemDataCachedByID`/
`ITEM_DATA_LOAD_RESULT` already existed (ADR 0345/0374 harness additions), reused
here unmodified.
"""
from __future__ import annotations

from ironledger.ingest.market import ahdb as ingest_ahdb
from tests.ironledger_market_mock import (
    drain_timers,
    boot_ironledger_market,
    callback_count,
    fire_replicate_update,
    get_listings,
    get_replicate_item_info_call_count,
    link,
    register_counting_callback,
    replicate_call_count,
    replicate_row,
    request_scan,
    scans,
    stage_replicate_rows,
    stage_timeleft_band_enum,
)

LINEN = 2589
ORE = 2770


# ──────────────────────────────────────────────────────────────────────────────
# R10.1: a 600-row answer is read in batches of at most 250 rows per frame.
# ──────────────────────────────────────────────────────────────────────────────
def test_large_answer_is_read_in_batches_of_at_most_250_rows_per_frame():
    """[RED] R10: right after the answer event fires, no scan record exists yet and
    at most 250 rows have been read; advancing timers completes the read, landing
    exactly one scan record with all 600 listings and running callbacks once."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    rows = [replicate_row(300000 + i, count=1, buyout=10) for i in range(600)]
    stage_replicate_rows(a, rows)
    cb = register_counting_callback(a)
    request_scan(a)

    fire_replicate_update(a)

    assert scans(a) == [], "no scan record should exist until the last batch lands"
    assert get_replicate_item_info_call_count(a) <= 250, (
        "at most one batch's worth of rows should be read before the first "
        "scheduled frame")

    drain_timers(a)

    assert len(scans(a)) == 1
    assert scans(a)[0]["count"] == 600
    assert callback_count(a, cb) == 1


# ──────────────────────────────────────────────────────────────────────────────
# R10.2: the "finished" chat line appears exactly once, after the last batch.
# ──────────────────────────────────────────────────────────────────────────────
def test_finished_chat_line_appears_exactly_once_after_the_last_batch():
    """[RED] R10: no "finished" line exists right after the answer event fires
    (reading is still mid-batch); exactly one appears once every batch has landed."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    rows = [replicate_row(300000 + i, count=1, buyout=10) for i in range(600)]
    stage_replicate_rows(a, rows)
    request_scan(a)
    before = len(a.print_calls())

    fire_replicate_update(a)

    assert not any("finished" in m for m in a.print_calls()[before:])

    drain_timers(a)

    new_msgs = a.print_calls()[before:]
    assert sum(1 for m in new_msgs if "finished" in m) == 1


# ──────────────────────────────────────────────────────────────────────────────
# R10.3: a request made while a scan is still being read is refused like an
# in-flight one -- no further ReplicateItems call.
# ──────────────────────────────────────────────────────────────────────────────
def test_request_scan_while_mid_batch_is_refused():
    """[RED] R10: once an answer has started being read in batches, a further
    `RequestScan()` is refused exactly like an already-in-flight request -- no
    additional `ReplicateItems()` call -- until the current read finishes."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    rows = [replicate_row(300000 + i, count=1, buyout=10) for i in range(600)]
    stage_replicate_rows(a, rows)
    request_scan(a)

    fire_replicate_update(a)
    assert scans(a) == [], "still mid-batch (see the test above)"

    before = replicate_call_count(a)
    request_scan(a)

    assert replicate_call_count(a) == before, (
        "a request while the current answer is still being read must not call "
        "ReplicateItems again")

    drain_timers(a)
    assert len(scans(a)) == 1


# ──────────────────────────────────────────────────────────────────────────────
# R10.4 [GUARD]: a small answer still yields one identical record, unchanged from
# today's tests (tests/addons/market/test_record.py) -- it fits in the first batch,
# so nothing about batching should change its shape or timing.
# ──────────────────────────────────────────────────────────────────────────────
def test_guard_small_answer_still_yields_one_record_with_no_batching_needed():
    """[GUARD] a 1-row answer (far under the 250-row batch size) is recorded exactly
    as today, with no scheduled continuation needed at all."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_scan(a)

    fire_replicate_update(a)

    assert len(scans(a)) == 1
    assert scans(a)[0]["count"] == 1
    rows = list(ingest_ahdb.parse_data_blob(scans(a)[0]["data"]))
    assert len(rows) == 1
    assert rows[0][1] == LINEN


# ──────────────────────────────────────────────────────────────────────────────
# R11.5: a row whose `hasAllInfo` is false is not read in its batch; its item id is
# requested; once `ITEM_DATA_LOAD_RESULT` reports it loaded, it is read again (by
# index) and lands in the record with its real (non-zero) time-left.
# ──────────────────────────────────────────────────────────────────────────────
def test_row_with_pending_item_data_is_read_after_it_loads_with_real_time_left():
    """[RED] R11: a pending row (hasAllInfo false) holds the scan open, requests the
    item's data exactly once, and -- once ITEM_DATA_LOAD_RESULT reports it loaded --
    is read again and recorded with its REAL time-left, never a nil/zero
    placeholder (closes issue #64)."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    pending_link = link(LINEN)
    rows = [
        replicate_row(LINEN, item_link=pending_link, count=1, buyout=10,
                       has_all_info=False, timeleft_band=2),
        replicate_row(ORE, count=1, buyout=5),
    ]
    stage_replicate_rows(a, rows)
    request_scan(a)

    fire_replicate_update(a)

    assert scans(a) == [], "still waiting on LINEN's pending item data"
    assert a.item_load_requests() == [LINEN]

    # The item's data finishes loading: the mock now answers full info for the
    # SAME replicate row when the addon re-reads it by index.
    rows[0] = replicate_row(LINEN, item_link=pending_link, count=1, buyout=10,
                             has_all_info=True, timeleft_band=2)
    stage_replicate_rows(a, rows)
    a.item_data_load_result(LINEN, True)

    assert len(scans(a)) == 1
    assert scans(a)[0]["itemsCount"] == 2
    listings = get_listings(a, LINEN)
    assert len(listings) == 1
    assert listings[0]["timeLeft"] == 2   # raw 2 passes through (Medium), never 0


# ──────────────────────────────────────────────────────────────────────────────
# R11.6: a row for an item the client says does not exist is skipped and counted --
# it never enters the record at all.
# ──────────────────────────────────────────────────────────────────────────────
def test_row_for_a_nonexistent_item_is_skipped_and_never_recorded():
    """[RED] R11: `C_Item.DoesItemExistByID(id) == false` skips the row outright --
    no item-data request is ever sent for it, and it never lands in the record."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    ghost_id = 9_999_999
    ghost_link = link(ghost_id, "Ghost Item")
    stage_replicate_rows(a, [
        replicate_row(ghost_id, item_link=ghost_link, count=1, buyout=10,
                      has_all_info=False),
        replicate_row(LINEN, count=1, buyout=10),
    ])
    a.set_item_exists(ghost_id, False)
    request_scan(a)

    fire_replicate_update(a)

    assert len(scans(a)) == 1
    assert get_listings(a, ghost_id) == []
    assert a.item_load_requests() == []   # never requested -- known not to exist
    assert scans(a)[0]["itemsCount"] == 1   # only LINEN


# ──────────────────────────────────────────────────────────────────────────────
# R11.7: a row whose item data never loads is recorded with what it answers 2
# seconds after the last batch, and the scan finishes then; the finish line reports
# the skipped/late counts only when non-zero (wording pinned in this file's own
# header docstring).
# ──────────────────────────────────────────────────────────────────────────────
def test_row_whose_item_data_never_loads_is_recorded_late_after_the_grace_window():
    """[RED] R11: with LINEN's item data never resolving, the scan does not finish
    on its own -- it arms a 2-second grace timer after the last batch, and finishes
    (recording LINEN with whatever it answers) only once that timer fires. The
    finish line names it "late", and -- with nothing skipped -- never mentions
    "skipped" at all."""
    a = boot_ironledger_market()
    a.fire("AUCTION_HOUSE_SHOW")
    pending_link = link(LINEN)
    stage_replicate_rows(a, [
        replicate_row(LINEN, item_link=pending_link, count=1, buyout=10,
                      has_all_info=False),
        replicate_row(ORE, count=1, buyout=5),
    ])
    request_scan(a)
    before = len(a.print_calls())

    fire_replicate_update(a)

    assert scans(a) == [], "still waiting on LINEN's pending item data"
    assert 2 in a.pending_timer_delays(), (
        "a 2-second grace timer should be armed once the last batch has landed "
        "with a row still pending")

    a.flush_timers()   # the grace window elapses with no ITEM_DATA_LOAD_RESULT

    assert len(scans(a)) == 1
    new_msgs = a.print_calls()[before:]
    finish_lines = [m for m in new_msgs if "finished" in m]
    assert len(finish_lines) == 1
    assert "1 late" in finish_lines[0]
    assert "skipped" not in finish_lines[0]
