"""ADR 0305 (`docs/decisions/0305-the-press-walks-the-board-and-the-addon-never-queries.md`),
which superseded ADR 0304's query-based retirement of listings. Of 0305's pins, the board
walk and the buyable-row marker belonged to the legacy auction arm the flipper no longer
has (ADR 0717 D7); what survives here is D6's guard that 0304's withdrawn refusal
vocabulary ("busy", "removed from the list", "not in the current search results") never
returns to the shipped addon.
"""
from __future__ import annotations


from tests.auctionflipper_mock import FLIPPER_ADDON


def test_withdrawn_refusal_vocabulary_is_absent_from_the_addon():
    """Guards against a partial revert: the shipped `.lua`'s string literals must
    contain none of 0304's withdrawn refusal vocabulary."""
    text = FLIPPER_ADDON.read_text()
    for withdrawn in ("busy", "removed from the list", "not in the current search results"):
        assert withdrawn not in text, (
            f"withdrawn vocabulary {withdrawn!r} must not appear anywhere in "
            f"{FLIPPER_ADDON}")
