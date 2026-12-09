"""ADR 0478 -- "A Vendor Flips item name stays on one line". The word-wrap and column-width
pins read the standalone window the flipper no longer builds (ADR 0613: the board's name
cells are Blizzard's own list cells); what remains is that the addon sets the full name on
the row and does not cut it.
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import boot, stage_board
from tests.auctionflipper_mock import row_name_text

LONG = "Sergeant's Warhammer of the Eagle"
FLIP = (8001, LONG, 500, [(1, 200)])


def _flips_world():
    a = boot()
    stage_board(a, [FLIP])
    return a


def test_w5_guard_the_full_name_text_is_set():
    """[GUARD] the addon does not cut the name; the full text is set on the row."""
    a = _flips_world()
    assert row_name_text(a, 1).strip() == LONG
