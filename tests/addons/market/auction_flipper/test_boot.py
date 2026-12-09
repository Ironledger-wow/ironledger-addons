"""The boot group for ADR 0291: AuctionFlipper boots beside its foundation on the Forever client
and exposes its entry points; the harness's `addon_path` support leaves the default
Ironledger_Capture boot path unaffected.
"""
from __future__ import annotations

import pytest

from tests.ironledger_market_mock import boot_ironledger_market
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


# ──────────────────────────────────────────────────────────────────────────────
# 1. AuctionFlipper boots as an independent second addon
# ──────────────────────────────────────────────────────────────────────────────
def test_flipper_addon_boots_as_independent_second_addon():
    """Loading `AuctionFlipper.lua` in the mock client exposes `_G.AuctionFlipper`
    with `Stage`/`Execute` callables."""
    a = boot_ironledger_market(with_flipper=True)
    state = a.g.AuctionFlipper
    assert state is not None, "AuctionFlipper global was never created"
    assert callable(a.g.AuctionFlipper.Stage)
    assert callable(a.g.AuctionFlipper.Execute)


# ──────────────────────────────────────────────────────────────────────────────
# 2. GUARD — the Ironledger_Capture boot path is unaffected by the addon_path addition
# ──────────────────────────────────────────────────────────────────────────────
def test_ironledger_capture_specs_unaffected_by_second_addon_support():
    """`Addon.__init__`/`Addon.reload` now take an `addon_path` (ADR 0291 harness
    addition), defaulting to Ironledger_Capture unchanged. Must PASS today, proving the
    additive change is backward-compatible."""
    a = load_addon()
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION
    a.reload()
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION
