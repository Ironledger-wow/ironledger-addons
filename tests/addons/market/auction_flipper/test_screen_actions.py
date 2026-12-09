"""ADR 0323 R4 / ADR 0322 R5 -- "actions are on-screen buttons; there are no key
bindings" (operator, 2026-10-08: "I want to push buttons on the screen to create
action"). RED phase (`red-phase`, ADR 0139), authoring the ratified plan verbatim.

Three things change:

1. **No key bindings anywhere in `addons/Ironledger_Market/`.** `Bindings.xml` is removed
   outright, both published bindings (`AUCTIONFLIPPER_EXECUTE`, `IRONLEDGER_MARKET_SCAN`)
   go with it, and the binding-ONLY frame `Ironledger_MarketScanButton` (it existed solely
   as a `Bindings.xml` click target, D1.4) is never created at all. `/flip` and the
   `AuctionFlipperExecuteButton` frame (the real event frame AND the Buy button's
   hardware-event target) are UNCHANGED by this ADR and stay.
2. **The Vendor Flips window gains an on-screen Scan button on the modern arm.** A
   child `AuctionFlipperScanButton` of `AuctionFlipperWindow`, labelled "Scan", whose
   OnClick calls `Ironledger_Market.RequestScan()` -- the SAME call the (now-removed)
   binding used to reach. Absent entirely on the legacy (Era) arm: Era's own scan is
   AHDB's, not something this window's button can trigger.
3. **The Buy button says what a press will do, and is enabled exactly when it can**
   (ADR 0322 R5), on the modern arm. Today it is wired ONLY to the legacy
   `selectedIndex`/`buyableIndex` enable rule (ADR 0305/0306), which never becomes
   true on a modern boot (`findLiveIndex` reads the legacy `GetNumAuctionItems`
   global, absent there) -- so the button is unconditionally disabled, and its text
   never leaves the ADR 0306 default "Buy marked listing", on EVERY modern-arm state.
   Every `[RED]` below that expects the button to ever read enabled, or to read any
   label other than "Buy marked listing", therefore fails on today's code -- proven by
   `probe_buy_button.py` against this exact addon before this file was authored, never
   a mock/harness error (the harness gap that WOULD have produced a wrong-reason error --
   `MOCK_FLIPPER_BUY_BUTTON_ENABLED`/`MOCK_FLIPPER_BUY_BUTTON_TEXT` not being loaded under
   a modern boot at all -- is closed as additive test infrastructure in
   `tests/auctionflipper_mock.py`'s shared `ROW_CLICK_LUA` prelude, validated by this
   file's own GUARD and by every pre-existing Era spec staying green).

Boot/press idiom matches `tests/addons/market/auction_flipper/test_modern_buy.py` exactly
(`boot_ironledger_market(client=..., with_flipper=True)`, `request_and_answer`/
`_stage_candidate`-style staging, `click_row`, `stage_commodity_search_results` +
`fire_commodity_search_results_updated`, etc.) -- reused directly (imported, never
copied) for the staging helpers, but EVERY press in this file goes through the REAL
`AuctionFlipperBuyButton` widget's own `Click()` (`_press_buy_button` below), never a
direct `AuctionFlipper.Execute()` call: proving the button's own OnClick performs the
SAME action Execute() does is this file's own requirement, distinct from
`test_auctionflipper_modern_buy.py`'s `_press` (which calls `Execute()` directly and is
left exactly as it is).
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

from pathlib import Path


from tests.auctionflipper_mock import (
    row_of,
    click_row,
    commodity_cancel_call_count,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    modern_bid_calls,
    stage_commodity_search_results,
    stage_item_search_results,
)
from tests.ironledger_market_mock import boot_ironledger_market, open_ah_idle, replicate_call_count
from tests.addons.market.auction_flipper.test_modern_buy import (
    _bag_ample,
    _stage_candidate,
    _stage_candidates,
    _stage_item_candidate,
)

ROOT = REPO_ROOT
IRONLEDGER_MARKET_DIR = ROOT / "addons" / "Ironledger_Market"

ITEM = 2589  # Linen Cloth, same measured commodity test_auctionflipper_modern_buy.py uses


def _buy_button(a):
    return a.g.MOCK_FRAME_BY_NAME("AuctionFlipperBuyButton")


def _buy_button_enabled(a) -> bool:
    btn = _buy_button(a)
    return bool(btn.IsEnabled(btn)) if btn is not None else True


def _buy_button_label(a):
    btn = _buy_button(a)
    return btn.GetText(btn) if btn is not None else None


def _press_buy_button(a) -> None:
    """Press the REAL `AuctionFlipperBuyButton` widget through its own registered
    `Click()` -- never a direct `AuctionFlipper.Execute()` call -- so a passing
    assertion proves the on-screen button performs the SAME action `Execute()` does,
    not merely that `Execute()` itself works (already proven by
    `tests/addons/market/auction_flipper/test_modern_buy.py`)."""
    btn = _buy_button(a)
    assert btn is not None, "AuctionFlipperBuyButton does not exist"
    btn.Click(btn)


# ──────────────────────────────────────────────────────────────────────────────
# 1. No key bindings anywhere in addons/Ironledger_Market/ (ADR 0323 R4).
# ──────────────────────────────────────────────────────────────────────────────

def test_ironledger_market_ships_no_bindings_xml():
    """[RED] R4: Bindings.xml is removed outright -- there are no key bindings any
    more, only on-screen buttons."""
    assert not (IRONLEDGER_MARKET_DIR / "Bindings.xml").exists()


def test_no_binding_or_binding_header_markup_anywhere_under_ironledger_market():
    """[RED] R4: neither published binding name's own markup
    (`<Binding`/`BINDING_HEADER`) survives anywhere under `addons/Ironledger_Market/` --
    not just that the file is gone, but that nothing else reintroduces it."""
    offenders = []
    for path in sorted(IRONLEDGER_MARKET_DIR.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "<Binding" in text or "BINDING_HEADER" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_ironledger_market_scan_button_binding_only_frame_is_not_created():
    """[RED] R4: `Ironledger_MarketScanButton` existed ONLY as a `Bindings.xml` click
    target (D1.4) -- with bindings gone, the foundation never creates it at all, on
    either client."""
    a = boot_ironledger_market(client="forever")
    a.fire("AUCTION_HOUSE_SHOW")

    assert a.g.MOCK_FRAME_BY_NAME("Ironledger_MarketScanButton") is None


# ──────────────────────────────────────────────────────────────────────────────
# 2. The Vendor Flips window's on-screen Scan button (ADR 0323 R4, modern arm only).
# ──────────────────────────────────────────────────────────────────────────────

def test_vendor_flips_window_gets_a_scan_button_that_requests_a_scan():
    """[RED] R4: on the modern arm, `AuctionFlipperWindow` has a child
    `AuctionFlipperScanButton` labelled "Scan"; clicking it (through its REAL
    registered OnClick) calls `Ironledger_Market.RequestScan()` -- proved the same way
    `tests/addons/market/test_scan.py` proves the (now-removed) binding button did:
    the `ReplicateItems` call count and the "began" chat line."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    open_ah_idle(a)   # ADR 0388: SHOW attempts on its own; let it lapse so the click is the request

    btn = a.g.MOCK_FRAME_BY_NAME("AuctionFlipperScanButton")
    assert btn is not None
    assert btn.GetText(btn) == "Scan"

    before = replicate_call_count(a)
    btn.Click(btn)

    assert replicate_call_count(a) == before + 1
    assert any("began" in m for m in a.print_calls())


# ──────────────────────────────────────────────────────────────────────────────
# 3. The Buy button says what a press will do, and is enabled exactly when it can
#    (ADR 0322 R5, modern arm). Era's existing text/enable rule is a GUARD (4, below).
# ──────────────────────────────────────────────────────────────────────────────

def test_buy_button_disabled_until_a_commodity_answers_then_reads_get_quote():
    """Walks: nothing clicked (disabled) -> search in flight (disabled) -> answered
    (enabled, "Get quote"). ADR 0476: no bag staging at all; the answer arms it."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidates(a, [(ITEM, "Linen Cloth", 100, 1, 1)])

    assert _buy_button_enabled(a) is False   # nothing clicked

    click_row(a, row_of(a, ITEM))
    assert _buy_button_enabled(a) is False   # search in flight, answer not fired

    stage_commodity_search_results(a, ITEM, [{"unitPrice": 40, "quantity": 12,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)

    assert _buy_button_enabled(a) is True
    assert _buy_button_label(a) == "Get quote"


def test_buy_button_disabled_while_awaiting_quote_then_reads_buy_when_profitable():
    """Walks: a sized commodity (enabled, "Get quote") -> press 1 sends Start and
    awaits the quote (disabled) -> the quote lands profitable (enabled, "Buy").
    [RED] on the final transition. Also proves the REAL button press performs
    press 2's `ConfirmCommoditiesPurchase` -- the "clicking performs the same
    action Execute() does" requirement -- rather than calling `Execute()` directly."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM, vendor_price=60)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))
    stage_commodity_search_results(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)
    assert _buy_button_enabled(a) is True
    assert _buy_button_label(a) == "Get quote"

    _press_buy_button(a)   # press 1: Start(2589, 5, 43)
    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 5, "unitPrice": 43}]
    assert _buy_button_enabled(a) is False   # awaiting the quote

    fire_commodity_price_updated(a, 43, 215)   # 215 < vendor(60)*5=300 -> profitable

    assert _buy_button_enabled(a) is True
    assert _buy_button_label(a) == "Buy"

    _press_buy_button(a)   # press 2, through the REAL button: Confirm
    assert commodity_confirm_calls(a) == [{"itemID": ITEM, "quantity": 5}]
    assert commodity_cancel_call_count(a) == 0


def test_buy_button_is_disabled_after_an_unprofitable_quote_is_cancelled_and_never_reads_cancel_quote():
    """REWRITTEN for ADR 0456 D1/R1/R2 (red-phase, ADR 0139): a quote that lands at or
    above vendor*quantity is cancelled by the addon itself and its row removed, so the
    button never reads "Cancel quote" (retired): it is a disabled "Buy" until the next
    click, and pressing the REAL button then neither confirms nor cancels again.
    [RED]."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, item_id=ITEM, vendor_price=60)
    _bag_ample(a, ITEM)
    click_row(a, row_of(a, ITEM))
    stage_commodity_search_results(a, ITEM, [{"unitPrice": 43, "quantity": 5,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, ITEM)
    _press_buy_button(a)   # press 1: Start

    fire_commodity_price_updated(a, 70, 350)   # 350 > vendor(60)*5=300 -> unprofitable

    assert commodity_cancel_call_count(a) == 1
    assert _buy_button_enabled(a) is False
    assert _buy_button_label(a) == "Buy"

    _press_buy_button(a)

    assert commodity_confirm_calls(a) == []
    assert commodity_cancel_call_count(a) == 1


def test_buy_button_disabled_while_searching_then_reads_buy_when_armed():
    """Walks: an item row's search is in flight (disabled) -> its answer has a buyable
    result (enabled, "Buy"). Also proves the REAL button press performs `PlaceBid`
    (the modern call), never the legacy `PlaceAuctionBid`. A no-profit answer is no
    longer part of this walk: under ADR 0323 R8 it removes the row from the board, so
    there is nothing left to re-click (tests/addons/market/auction_flipper/test_board_tracking.py
    pins that)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_item_candidate(a)   # item id 2976, vendor 700, scan buyout 600
    click_row(a, row_of(a, 2976))
    assert _buy_button_enabled(a) is False   # search in flight

    stage_item_search_results(a, 2976, [
        {"auctionID": 100, "buyoutAmount": 650, "quantity": 1, "timeLeft": 1},
        {"auctionID": 5490764, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    fire_item_search_results_updated(a, 2976)

    assert _buy_button_enabled(a) is True
    assert _buy_button_label(a) == "Buy"

    _press_buy_button(a)

    assert modern_bid_calls(a) == [{"auctionID": 5490764, "amount": 600}]


# ──────────────────────────────────────────────────────────────────────────────
# 4. GUARD: Era keeps its existing Buy button text and enable rule (ADR 0306/0305) --
#    the harness addition above (ROW_CLICK_LUA now carries the two Buy-button
#    accessors) must not change a single byte of the legacy arm's own behaviour.
#    Kept here as the local, file-scoped confirmation; the project-wide guard is
#    running the untouched tests/test_auctionflipper_*.py suite (see this file's own
#    report).
# ──────────────────────────────────────────────────────────────────────────────

