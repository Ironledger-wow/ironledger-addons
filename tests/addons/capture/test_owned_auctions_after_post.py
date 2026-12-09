"""ADR 0322 R7 -- RED phase (`red-phase`, ADR 0139) for the 2026-10-09 in-game defect:
a listing posted with the auction house open was never captured. The 2026-09-20
ledger pass (`tests/client_profiles/measurements/forever_beta_1.60.1.69913_
ledger_pass.json`) measured that `GetNumOwnedAuctions()` still reads 0 at
`AUCTION_HOUSE_AUCTION_CREATED` and that the new row appears only after the UI's
next `QueryOwnedAuctions` -- which the Era client sends on its own after a post and
this client does not. R7 (docs/decisions/0322-a-second-auction-house-arm-for-the-
modern-client-api.md "Rulings at implementation"): on `AUCTION_HOUSE_AUCTION_CREATED`,
while the auction house is open, Ironledger_Capture sends one more
`C_AuctionHouse.QueryOwnedAuctions({})` under R4's throttle rule (now if
`IsThrottledMessageSystemReady()`, else on the next `AUCTION_HOUSE_THROTTLED_
SYSTEM_READY` while still open), several posts in a row coalesce into ONE pending
request, and none is sent while the auction house is closed.

`addons/Ironledger_Capture/Ironledger_Capture.lua` has NO handler at all for
`AUCTION_HOUSE_AUCTION_CREATED` today (absent from the `handlers` table, so the
static registration loop never registers it) -- firing it is a complete no-op. Every
`[RED]` test below therefore fails on a `QueryOwnedAuctions` call count that never
moves off its show-time value, never on a mock/harness error.

`AUCTION_HOUSE_AUCTION_CREATED(auctionID)` is measured (same fixture, `auction.post`)
and is NOT in `tests/client_profiles/forever.json`'s `unknown_events` -- the harness
already treats it as a client-known, registerable event, so nothing in that profile
needs to change for these specs.

Idioms reused verbatim from `tests/addons/market/test_owned_auctions_modern.py`: `_boot`
(forever client + staged time-left bands), `_stage_owned`/`_fire_owned_updated`,
`_query_owned_call_count`, `_set_throttle_ready`, `_item_row`/`_commodity_row`,
`_auction_list`, `_stage_item_info`, and the measured `SKINNING_KNIFE_LINK`/
`CRAWLER_CLAW_LINK` item links.
"""
from __future__ import annotations

from tests.addons.market.test_owned_auctions_modern import (
    CRAWLER_CLAW_LINK,
    SKINNING_KNIFE_LINK,
    _auction_list,
    _boot,
    _commodity_row,
    _fire_owned_updated,
    _item_row,
    _query_owned_call_count,
    _set_throttle_ready,
    _stage_item_info,
    _stage_owned,
)


def test_post_while_open_and_throttle_ready_sends_one_more_query_and_captures_it():
    """[RED] R7 happy path: a post while the AH is open and the throttle is already
    ready sends one more `QueryOwnedAuctions({})` right away, and the following
    `OWNED_AUCTIONS_UPDATED` captures the new listing into `["auctions"]`."""
    a = _boot()
    _stage_item_info(a, 7005, "Skinning Knife")
    a.fire("AUCTION_HOUSE_SHOW")
    assert _query_owned_call_count(a) == 1   # the existing show-time query (D2)

    _stage_owned(a, [_item_row(48225039, 7005, 1, 100, 28798, SKINNING_KNIFE_LINK)])
    _fire_owned_updated(a)
    assert len(_auction_list(a)) == 1

    # The operator posts a second auction while still at the auction house.
    _stage_item_info(a, 2675, "Crawler Claw", link=CRAWLER_CLAW_LINK)
    _stage_owned(a, [
        _item_row(48225039, 7005, 1, 100, 28798, SKINNING_KNIFE_LINK),
        _commodity_row(5497906, 2675, 3, 15, 28789),
    ])
    a.fire("AUCTION_HOUSE_AUCTION_CREATED", 5497906)

    assert _query_owned_call_count(a) == 2, (
        "R7: a post while the auction house is open must send one more "
        "QueryOwnedAuctions when the throttle is already ready")

    _fire_owned_updated(a)
    rows = _auction_list(a)
    assert len(rows) == 2, f"the newly posted auction must be captured: {rows!r}"
    assert {r["item"] for r in rows} == {7005, 2675}


def test_post_while_throttle_not_ready_is_deferred_to_the_next_throttled_system_ready():
    """[RED] R7, R4's throttle rule: not ready at the post -> deferred to the FIRST
    `AUCTION_HOUSE_THROTTLED_SYSTEM_READY` while still open, never sent immediately."""
    a = _boot()
    a.fire("AUCTION_HOUSE_SHOW")
    assert _query_owned_call_count(a) == 1

    _set_throttle_ready(a, False)
    a.fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
    assert _query_owned_call_count(a) == 1, (
        "the throttle is not ready yet -- the post-query must not be sent immediately")

    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert _query_owned_call_count(a) == 2, (
        "R7: the deferred post-query must be sent on the next THROTTLED_SYSTEM_READY")


def test_several_posts_in_a_row_before_ready_coalesce_into_one_query():
    """[RED] R7: "several posts in a row coalesce into one pending request" -- three
    `AUCTION_HOUSE_AUCTION_CREATED` firings while the throttle is not ready must
    still only trigger ONE additional query once it becomes ready, never three."""
    a = _boot()
    a.fire("AUCTION_HOUSE_SHOW")
    assert _query_owned_call_count(a) == 1

    _set_throttle_ready(a, False)
    a.fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
    a.fire("AUCTION_HOUSE_AUCTION_CREATED", 2)
    a.fire("AUCTION_HOUSE_AUCTION_CREATED", 3)
    assert _query_owned_call_count(a) == 1, "nothing sent yet -- still waiting on the throttle"

    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert _query_owned_call_count(a) == 2, (
        "three coalesced posts must flush as exactly ONE query, not three")


# ── GUARD: no post-query while the auction house is closed ──────────────────────

def test_guard_no_post_query_is_sent_while_the_auction_house_is_closed():
    """[GUARD]: R7 is explicit -- the post-query is sent only "while the auction
    house is open". This passes trivially today (nothing sends a post-query at all
    yet) and must stay green once R7 ships: a stray `AUCTION_HOUSE_AUCTION_CREATED`
    after close (and any later READY) must never trigger an extra query."""
    a = _boot()
    a.fire("AUCTION_HOUSE_SHOW")
    assert _query_owned_call_count(a) == 1
    a.fire("AUCTION_HOUSE_CLOSED")

    a.fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
    assert _query_owned_call_count(a) == 1, "no post-query while the auction house is closed"

    a.fire("AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert _query_owned_call_count(a) == 1, "nothing was pending to flush either"
