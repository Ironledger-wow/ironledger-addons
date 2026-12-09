"""ADR 0323 D1/D7 — AuctionFlipper moves under the Ironledger_Market foundation, restaging
through D5's callback on BOTH clients (red phase, ADR 0139).

`addons/Ironledger_Market/Ironledger_Market.lua` and
`addons/Ironledger_Market/Features/AuctionFlipper.lua` do not exist yet: every `[RED]`
test below fails with a `FileNotFoundError` on one of those paths (via
`boot_ironledger_market(..., with_flipper=True)`) -- the feature is missing, not the
harness.

Every Forever scenario below calls `request_scan(a)` before firing
`REPLICATE_ITEM_LIST_UPDATE`: the operator's "Rulings at implementation" (R1) means
`AUCTION_HOUSE_SHOW` no longer requests a scan on its own, and R2 means an
unrequested answer is not read at all.
"""
from __future__ import annotations


from tests.auctionflipper_mock import candidates, run_slash_flip
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    link,
    replicate_row,
    request_scan,
    stage_item_info,
    stage_replicate_rows,
)


def _by_item(rows: list, item_id: int) -> dict | None:
    for r in rows:
        if r.get("itemId") == item_id:
            return r
    return None


def test_auction_flipper_restages_through_the_foundation_on_forever():
    """[RED] D7 "on both clients": the SAME restage contract holds on the modern
    arm, driven by `REPLICATE_ITEM_LIST_UPDATE` rather than AHDB's end-of-scan hook."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    item_link = link(8002, "Post-Move Sweep Forever")
    stage_item_info(a, item_link, name="Post-Move Sweep Forever", rarity=1,
                     sell_price=500, class_id=0, sub_class_id=0, min_level=0)
    stage_replicate_rows(a, [replicate_row(8002, item_link=item_link, count=1,
                                            buyout=100)])

    a.fire("AUCTION_HOUSE_SHOW")
    request_scan(a)   # ADR 0388: SHOW now attempts on its own, so this is a no-op; the answer is the same
    fire_replicate_update(a)

    assert _by_item(candidates(a), 8002) is not None


def test_flip_slash_and_button_and_binding_preserved_after_the_move():
    """[RED] D1: the operator's existing `/flip` entry point and clickable button
    keep working, byte-identical, after the file move."""
    a = boot_ironledger_market(with_flipper=True)

    assert run_slash_flip(a) is True
    assert a.g.MOCK_FRAME_BY_NAME("AuctionFlipperExecuteButton") is not None


def test_flipper_registers_no_event_the_forever_client_does_not_have():
    """Forever has no legacy browse, so AUCTION_ITEM_LIST_UPDATE is unknown there
    (measured 2026-10-07: the client warns "Attempt to register unknown event").
    The profile lists it as unknown and the harness raises on registering one, so
    a boot that reaches here registered nothing the client refuses."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    assert a.g.AuctionFlipper is not None
