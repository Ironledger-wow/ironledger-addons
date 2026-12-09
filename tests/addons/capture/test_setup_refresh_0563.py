"""ADR 0563 -- the setup window has a refresh button, Lua addon side (red phase, ADR 0139).

Ratified interface: `Ironledger_CaptureSetupFrame.RefreshButton` is a Button from
"RefreshButtonTemplate", no text, anchored TOPRIGHT to the frame's inset (ADR 0630); hover shows GameTooltip
"Check again", leave hides it; a press re-runs the checks like showChecklist(true), keeps the
window shown and never writes bankAlt.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today only vacuously.
"""
from __future__ import annotations

from tests.addons.capture.test_setup_checklist_0555 import _all_pass, _frame, _login, _shown, _talent_pool, _text
from tests.addons.capture.test_setup_window_0557 import PASSING, _bank_alt, _bul, _gapped, _point


def _button(a):
    f = _frame(a)
    b = f.RefreshButton
    # a missing field answers the harness's no-op stand-in, never nil, so ask for the real kind
    assert b._kind == "Button", "the setup window has no RefreshButton"
    return b


def _press(a):
    b = _button(a)
    b.Click(b)


def _snapshot(a):
    f = _frame(a)
    return (_text(f.Lines), _text(f.Passing), f.Lines.IsShown(f.Lines),
            f.TodoHeading.IsShown(f.TodoHeading))


def test_the_refresh_button_exists_from_the_template_with_no_text():
    """[RED] A Button made from RefreshButtonTemplate, no text."""
    a = _gapped()
    _login(a)
    b = _button(a)
    assert b._template == "RefreshButtonTemplate"
    assert b.GetText(b) in (None, "")


def test_hovering_the_button_says_check_again_and_leaving_hides_it():
    """[RED] OnEnter: SetOwner, "Check again", Show; OnLeave hides."""
    a = _gapped()
    _login(a)
    b = _button(a)
    tip = a.g.GameTooltip
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Check again"]
    assert tip._owner is not None
    assert tip._shown is True
    a.run_script(b, "OnLeave")
    assert tip._shown is False


def test_the_button_is_anchored_top_right_on_the_inset():
    """[RED] Point name TOPRIGHT, relative to the setup frame's inset (ADR 0630 D2)."""
    a = _gapped()
    _login(a)
    b = _button(a)
    p = tuple(b.GetPoint(b, 1))
    assert p[0] == "TOPRIGHT"
    assert a.lua.eval("function(x, y) return rawequal(x, y) end")(p[1], _frame(a).Inset)


def test_a_press_after_a_fix_moves_the_line_from_to_do_to_done():
    """[RED] One talent point unspent, then spent, then a press: the line leaves To do, the
    passing line joins Done, and the window stays shown."""
    a = _all_pass()
    _talent_pool(a, 1)
    _login(a)
    f = _frame(a)
    assert "unspent talent point" in _text(f.Lines)
    _talent_pool(a, 0)
    _press(a)
    assert "talent" not in _text(f.Lines)
    assert "• No unspent talent points" in _text(f.Passing).split("\n")
    assert _shown(a)


def test_a_press_leaves_the_bank_alt_mark_unchanged():
    """[RED] Tick Bank alt after opening, press: on stays true and the window stays shown."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    _press(a)
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    assert _shown(a)


def test_a_press_with_nothing_changed_redraws_the_same_lists():
    """[GUARD-ish] Identical Lines and Passing before and after (fails until the button exists)."""
    a = _gapped()
    _login(a)
    before = _snapshot(a)
    _press(a)
    assert _snapshot(a) == before


def test_a_press_when_every_check_now_passes_shows_only_done():
    """[RED] Gap fixed, press: To do hidden, Done lists all eight, window still shown."""
    a = _gapped()
    _login(a)
    a.g.MOCK_SET_CVAR("autoLootDefault", "1")
    _press(a)
    f = _frame(a)
    assert not f.TodoHeading.IsShown(f.TodoHeading)
    assert not f.Lines.IsShown(f.Lines)
    assert _text(f.Lines) == ""
    assert _text(f.Passing) == _bul(PASSING)
    assert f.DoneHeading.IsShown(f.DoneHeading)
    assert _shown(a)
