"""ADR 0639 R8 -- `Ironledger_Market.FormatAge(seconds)`, the one age formatter (red phase, ADR 0139).

The body of today's local `formatAgeSeconds` (`Ironledger_Market.lua`) becomes public so the
Ironledger_Professions foot and AuctionFlipper's scan-age copy use it instead of each keeping the unit
ladder. Today `Ironledger_Market.FormatAge` is nil, so each value spec reds with a `TypeError`
calling it; the AuctionFlipper copy spec reds on the ladder still being there. Behaviour-neutral:
the existing AuctionFlipper scan-age specs (`tests/addons/market/auction_flipper/test_scan_age.py`) are the
guard and stay green.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

from pathlib import Path

import pytest

from tests.ironledger_market_mock import boot_ironledger_market

ROOT = REPO_ROOT
FLIPPER = ROOT / "addons" / "Ironledger_Market" / "Features" / "AuctionFlipper.lua"


@pytest.mark.parametrize("seconds,text", [
    (0, "0s"), (59, "59s"), (60, "1m"), (3599, "59m"), (3600, "1h"), (86399, "23h"),
    (86400, "1d"), (200, "3m"), (7300, "2h"), (172800, "2d"),
])
def test_format_age_names_the_largest_whole_unit(seconds, text):
    """[RED] R8: seconds under a minute, minutes under an hour, hours under a day, then days."""
    a = boot_ironledger_market()
    assert a.g.Ironledger_Market.FormatAge(seconds) == text


def test_auctionflipper_holds_no_copy_of_the_unit_ladder():
    """[RED] R8 / CLAUDE.md duplication rule: the `3600` and `86400` age branches live in
    Ironledger_Market alone, and AuctionFlipper calls `FormatAge`."""
    src = FLIPPER.read_text()
    assert "FormatAge" in src
    assert "/ 3600" not in src and "/ 86400" not in src and "< 3600" not in src

