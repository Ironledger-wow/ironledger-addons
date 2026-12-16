"""ADR 0323 D3 -- on a client with the modern API, the foundation scans (red phase,
ADR 0139). Triggers/cadence as amended by the operator's "Rulings at implementation"
(R1/R2/R3), which OVERRIDE D3's periodic trigger and "every answer is recorded,
whoever asked" where they conflict.

`addons/Ironledger_Market/Ironledger_Market.lua` does not exist yet: every `[RED]` test
below fails with a `FileNotFoundError` on that path -- the feature is missing, not
the harness.

AMENDED BY ADR 0388 (R6): the 0323 R1 "no automatic request on AUCTION_HOUSE_SHOW, no
timer" pins below are replaced by `tests/addons/market/test_schedule.py`. SHOW now
attempts a quiet scan itself, so the specs here that press or type `scan` right after
opening use `open_ah_idle` (SHOW, then let the on-open attempt lapse) to make the press
the request. The paragraph below is the 0323 ruling as it stood.

Ratified (post-ruling): the foundation NEVER requests a snapshot on its own -- no
automatic request on AUCTION_HOUSE_SHOW and no periodic timer at all (R1). Only a
request (the `/market scan` slash command) calls `ReplicateItems`, still
refused silently when the AH is closed. Only the FIRST `REPLICATE_ITEM_LIST_UPDATE`
after a request is read and recorded; every further firing is ignored until the next
request, and an update nobody in this addon asked for is not read at all (R2). A
request announces its start in chat, and recording its answer announces the finish,
with the absence of a finish line itself reporting a silent refusal (R3).

R4 (ADR 0323, 2026-10-08) retired this file's two `Ironledger_MarketScanButton` binding-
button tests outright: there are no key bindings any more (`Bindings.xml` is gone),
and that frame existed ONLY as a `Bindings.xml` click target, so it is never created
at all. The on-screen replacement -- the Vendor Flips window's own
`AuctionFlipperScanButton` (modern arm only) -- is `tests/addons/market/auction_flipper/test_screen_actions.py`'s,
alongside the Bindings.xml-removal specs themselves.
"""
from __future__ import annotations


from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    get_num_replicate_items_call_count,
    get_scan_state,
    open_ah_idle,
    pass_time,
    replicate_call_count,
    replicate_row,
    request_scan,
    scans,
    stage_replicate_rows,
)

LINEN = 2589
ORE = 2770


def test_silent_refusal_leaves_scan_state_and_count_unchanged():
    """[RED] D3 (stands): a throttled request produces no event; the addon cannot
    tell a refusal from a slow answer, so it must never invent a failure state."""
    a = boot_ironledger_market()
    a.set_time(940)
    open_ah_idle(a)   # ADR 0388: SHOW attempts on its own; let that attempt lapse (1000)
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_scan(a)
    fire_replicate_update(a)
    assert get_scan_state(a) == {"state": "ok", "ts": 1000}
    assert len(scans(a)) == 1

    pass_time(a, 30)
    request_scan(a)   # modelled refusal: no REPLICATE_ITEM_LIST_UPDATE follows

    assert get_scan_state(a) == {"state": "ok", "ts": 1000}
    assert len(scans(a)) == 1


def test_unrequested_update_is_not_read_at_all():
    """[RED] R2: with no request outstanding, a `REPLICATE_ITEM_LIST_UPDATE` is not
    read at all -- no `GetNumReplicateItems` call, no recorded scan, no callback.
    This replaces "every answer is recorded, whoever asked"."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    before_reads = get_num_replicate_items_call_count(a)

    fire_replicate_update(a)   # no prior request_scan()/AUCTION_HOUSE_SHOW at all

    assert get_num_replicate_items_call_count(a) == before_reads
    assert scans(a) == []
    assert get_scan_state(a)["state"] == "no_scan"


def test_interval_api_is_removed():
    """[RED] R1: the `interval` setting and its accessors are gone entirely --
    `GetIntervalMinutes`/`SetIntervalMinutes` are nil on the foundation, on every
    client."""
    a = boot_ironledger_market()

    assert a.g.Ironledger_Market.GetIntervalMinutes is None
    assert a.g.Ironledger_Market.SetIntervalMinutes is None


def test_slash_interval_falls_through_to_the_usage_line():
    """[RED] R1: the `interval` slash subcommand is removed -- `/market
    interval <n>` is now simply an unrecognized subcommand and gets the same usage
    line as any other, which names `scan` only."""
    a = boot_ironledger_market()

    assert a.run_slash("/market interval 10") is True

    msgs = a.print_calls()
    assert any("scan" in m for m in msgs)
    assert all("interval" not in m for m in msgs)


def test_slash_scan_requests_a_snapshot_immediately():
    """[RED] D3/D1.4 trigger 3a: the slash command's `scan` subcommand requests
    immediately, independent of the AH being open."""
    a = boot_ironledger_market()
    open_ah_idle(a)   # open so the request is accepted (ADR 0388: the on-open attempt lapsed)
    before = replicate_call_count(a)

    assert a.run_slash("/market scan") is True

    assert replicate_call_count(a) == before + 1


def test_on_request_while_auction_house_is_closed_issues_no_replicate_call():
    """[RED] D1.4: a request while the AH is closed makes no call (same guard as
    the periodic path) and leaves state unchanged."""
    a = boot_ironledger_market()   # AH never opened

    a.run_slash("/market scan")

    assert replicate_call_count(a) == 0


def test_forever_on_request_while_closed_emits_a_message_naming_the_auction_house():
    """[RED] D1.4: requesting while the AH is closed (modern client) makes no
    call and tells the operator to open the auction house."""
    a = boot_ironledger_market(client="forever")   # AH never opened

    assert a.run_slash("/market scan") is True

    assert replicate_call_count(a) == 0
    msgs = a.print_calls()
    assert any("auction house" in m.lower() for m in msgs)
    assert all("—" not in m for m in msgs)


def test_slash_no_subcommand_emits_a_usage_line_naming_scan_only():
    """[RED] R1: `/market` with no subcommand emits a usage line naming
    `scan` -- and, with the interval subcommand removed, never `interval`."""
    a = boot_ironledger_market()

    assert a.run_slash("/market") is True

    msgs = a.print_calls()
    assert any("scan" in m for m in msgs)
    assert all("interval" not in m for m in msgs)
    assert all("—" not in m for m in msgs)


def test_slash_unknown_subcommand_emits_a_usage_line_naming_scan_only():
    """[RED] R1: an unrecognized subcommand gets the same usage line as no
    subcommand at all -- naming `scan`, never `interval`."""
    a = boot_ironledger_market()

    assert a.run_slash("/market bogus") is True

    msgs = a.print_calls()
    assert any("scan" in m for m in msgs)
    assert all("interval" not in m for m in msgs)
    assert all("—" not in m for m in msgs)


# ──────────────────────────────────────────────────────────────────────────────
# R3 (operator, 2026-10-07): a scan announces its start and its finish in chat.
# The stable substrings this suite pins: "began" for the start line, "finished"
# for the completion line.
# ──────────────────────────────────────────────────────────────────────────────
def test_request_scan_emits_exactly_one_began_line_with_the_last_answer_age():
    """[RED] R3: sending a request emits exactly one NEW chat line naming
    Ironledger_Market and the scan, saying it has begun, and still carrying the
    existing last-answer age wording (D1.4's "how long ago the last answer
    arrived" -- pinned here only as the substring "ago", since the ADR names no
    exact phrasing)."""
    a = boot_ironledger_market()
    open_ah_idle(a)   # ADR 0388: SHOW attempts on its own; let it lapse so the press below is the request
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_scan(a)
    fire_replicate_update(a)
    before = len(a.print_calls())

    request_scan(a)

    new_msgs = a.print_calls()[before:]
    # ADR 0001 D1: this press follows the last scan inside the server's 15 minutes, so
    # the began line is followed by the warning (pinned in test_scan_refusals_0001.py).
    assert len(new_msgs) == 2
    line = new_msgs[0]
    assert "inside the server's 15 minutes" in new_msgs[1]
    assert "Ironledger_Market" in line
    assert "scan" in line
    assert "began" in line
    assert "ago" in line
    assert "—" not in line


def test_recording_the_requested_answer_emits_exactly_one_finished_line_with_counts():
    """[RED] R3: once the requested answer lands and is recorded, exactly one
    further chat line says the scan finished, naming the listing count and the
    distinct item count as numbers -- staged here as 3 listings over 2 items."""
    a = boot_ironledger_market()
    open_ah_idle(a)   # ADR 0388: SHOW attempts on its own; let it lapse so the press below is the request
    stage_replicate_rows(a, [
        replicate_row(LINEN, count=1, buyout=10),
        replicate_row(LINEN, count=2, buyout=20),
        replicate_row(ORE, count=1, buyout=5),
    ])
    request_scan(a)
    before = len(a.print_calls())

    fire_replicate_update(a)

    new_msgs = a.print_calls()[before:]
    assert len(new_msgs) == 1
    (line,) = new_msgs
    assert "finished" in line
    assert "3" in line
    assert "2" in line
    assert "—" not in line


def test_request_with_no_answer_produces_only_the_began_line():
    """[RED] R3: a throttled/refused request (the server never answers) must not
    fabricate a finish line -- the absence of one is itself the report that no
    answer came."""
    a = boot_ironledger_market()
    open_ah_idle(a)   # ADR 0388: SHOW attempts on its own; let it lapse so the press below is the request
    before = len(a.print_calls())

    request_scan(a)   # modelled refusal: no REPLICATE_ITEM_LIST_UPDATE follows

    new_msgs = a.print_calls()[before:]
    assert any("began" in m for m in new_msgs)
    assert all("finished" not in m for m in new_msgs)


def test_unrequested_update_produces_no_chat_line_at_all():
    """[RED] R2+R3: an update nobody in this addon asked for is not read at all,
    so it cannot announce a finish (or anything else) -- no new chat line of any
    kind."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    before = len(a.print_calls())

    fire_replicate_update(a)   # no prior request_scan()/AUCTION_HOUSE_SHOW at all

    assert len(a.print_calls()) == before
