"""RED/GUARD specs for ADR 0603 on the addon side: ``uiframes.buttonShown[slot]``, each walked
button's ``container:IsShown()``, written on the same passes as ``uiframes.buttons`` (settle and
PLAYER_LOGOUT geometry pass).

A button with no ``container`` field, or whose read raises, has no entry for its slot (its
``buttons[slot]`` rect is still written); ``uiframes.buttons`` keeps its exact ``{l,b,w,h}`` shape.

Tags: [RED] fails today because the feature is missing, [GUARD] passes today and must stay green.
Process: ADRs 0089/0139.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


def _addon():
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    return a


def _login(a):
    a.set_time(1_000_000)
    a.login()
    a.flush_timers()


def _shown(a):
    got = a.ui_frames().get("buttonShown")
    assert got is not None, "uiframes.buttonShown was not written"
    return got


def test_button_shown_records_each_buttons_container_state_by_slot():
    """[RED] A shown box and a hidden box are recorded as true / false under their slots."""
    a = _addon()
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0), box_shown=True)
    a.seed_button("ActionButton2", 2, (740.0, 20.0, 36.0, 36.0), box_shown=False)
    _login(a)
    assert _shown(a) == {1: True, 2: False}


def test_a_button_without_a_container_has_no_entry_but_keeps_its_rect():
    """[RED] No ``container`` field: nothing recorded for that slot, rect still written."""
    a = _addon()
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0), box_shown=True)
    a.seed_button("ActionButton2", 2, (740.0, 20.0, 36.0, 36.0))
    _login(a)
    assert _shown(a) == {1: True}
    assert a.ui_frames()["buttons"][2] == [740.0, 20.0, 36.0, 36.0]


def test_a_container_whose_read_raises_loses_only_its_own_entry():
    """[RED] The read is guarded on its own: the next button is still recorded and the
    ``uiframes`` section is still written."""
    a = _addon()
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0), box_shown="error")
    a.seed_button("ActionButton2", 2, (740.0, 20.0, 36.0, 36.0), box_shown=False)
    _login(a)
    uf = a.ui_frames()
    assert uf is not None and uf["buttons"][1] == [700.0, 20.0, 36.0, 36.0]
    assert _shown(a) == {2: False}


def test_the_logout_geometry_pass_rewrites_button_shown():
    """[RED] A box shown since the settle pass reads true in the logout snapshot."""
    a = _addon()
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0), box_shown=False)
    _login(a)
    assert _shown(a) == {1: False}
    a.set_button_box_shown("ActionButton1", True)
    a.set_time(1_000_050)
    a.logout()
    assert _shown(a) == {1: True}


def test_schema_version_is_at_least_129():
    """[RED] The capture shape changed, so the addon's SCHEMA_VERSION is bumped (a floor pin)."""
    assert SCHEMA_VERSION >= 129


def test_buttons_entries_keep_their_exact_four_number_rect():
    """[GUARD] ``uiframes.buttons[slot]`` is still exactly the 4-number rect."""
    a = _addon()
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0), box_shown=True)
    _login(a)
    assert a.ui_frames()["buttons"][1] == [700.0, 20.0, 36.0, 36.0]
