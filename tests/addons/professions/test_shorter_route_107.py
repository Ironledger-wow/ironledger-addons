"""Switching to a profession whose route has fewer steps (#107): the shorter route is drawn, its
details and its shopping list with it, and no row of the longer one stays. v0.5.0 raised
"attempt to index field 'now' (a nil value)" there and stopped half way through the redraw.
"""
from __future__ import annotations

from tests.addons.professions.support import (
    ALCHEMY, TAILORING, body, boot, frame, hide, rows, select, show,
)

LONG = ["Minor Healing Potion", "Lesser Healing Potion", "Elixir of Wisdom", "Greater Mana Potion"]
SHORT = ["Bolt of Linen Cloth", "Brown Linen Robe"]


def _names(a):
    return [r["label"] for r in rows(a)]


def _only_the_shorter_route_shows(a):
    assert _names(a) == SHORT
    assert "Bolt of Linen Cloth" in body(a, "Details")
    shopping = body(a, "Shopping")
    assert "Linen Cloth" in shopping and "Peacebloom" not in shopping


def test_switching_to_a_shorter_route_draws_it_whole_and_back_again():
    a = boot(skills={ALCHEMY: 1, TAILORING: 1})
    show(a)
    select(a, "Alchemy")
    assert _names(a) == LONG
    select(a, "Tailoring")
    _only_the_shorter_route_shows(a)
    select(a, "Alchemy")
    assert _names(a) == LONG
    assert "Minor Healing Potion" in body(a, "Details")


def test_the_shorter_route_is_whole_when_the_window_opens_again():
    a = boot(skills={ALCHEMY: 1, TAILORING: 1})
    show(a)
    select(a, "Alchemy")
    select(a, "Tailoring")
    hide(a)
    show(a)
    _only_the_shorter_route_shows(a)


def test_a_field_the_addon_never_set_is_nil_on_a_mock_frame_as_on_the_clients():
    f = frame(boot())
    assert f["noSuchField"] is None
    assert f["SetHitRectInsets"] is not None, "a widget method the mock does not model stays callable"
