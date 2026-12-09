"""ADR 0557 -- the setup window is draggable, lists what passes, carries a "Bank alt" mark and
answers /capture, Lua addon side (red phase, ADR 0139). Amends 0555 (tests/addons/capture/test_setup_checklist_0555.py
holds the rewritten bullet specs).

Ratified interface: `Ironledger_CaptureSetupFrame` gains `.TodoHeading` ("To do"), `.Lines`
(failing lines, each "\\u2022 "-prefixed), `.DoneHeading` ("Done"), `.Passing` (passing lines,
bulleted, text colour 0.1/1.0/0.1), `.BankAlt` (a CheckButton) and `.BankAltLabel` ("Bank alt");
an empty list hides its heading and FontString. The frame is movable by LeftButton drag and
saves `Ironledger_CaptureDB.setupWindow = {point, relativePoint, x, y}` (DB root) on drag stop.
The mark is the character's `["bankAlt"] = {ts, on}` section; a marked character never opens the
window at login or reload. `/capture`: `setup` records on=false and shows
the window now; anything else prints exactly two usage lines. SCHEMA_VERSION 123.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_setup_checklist_0555 import (BULLET, L_LOOT, _all_pass, _break_everything,
                                              _frame, _login, _shown, _text)

PASSING = ["Equipment set saved", "Macro saved for this character",
           "Edit Mode is on a saved layout", "No unspent talent points",
           "No unspent Legacy points", "Max camera distance is all the way out",
           "Auto loot is on", "Damage meter is on"]
USAGE = ["/capture setup: show the setup window, and stop treating this character as a bank alt",
         "/capture help: list these commands"]
GREEN = (0.1, 1.0, 0.1)


def _bul(lines):
    return "\n".join(BULLET + x for x in lines)


def _gap(a):
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")


def _gapped(saved_vars=None):
    a = _all_pass(saved_vars)
    _gap(a)
    return a


def _bank_alt(a):
    return a.char().get("bankAlt")


def _marked_boot():
    """A character marked a bank alt (window opened by a gap, box ticked), then a new session
    booted on the saved file, gap still present, login done. Returns the new boot."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    b = _gapped(a.saved_vars())
    _login(b)
    return b


def _point(f):
    return tuple(f.GetPoint(f, 1))


# ---- the two lists -------------------------------------------------------------------------

def test_a_gap_is_listed_with_a_bullet():
    """[RED] One gap: To do holds exactly its bulleted 0555 line."""
    a = _gapped()
    _login(a)
    assert _text(_frame(a).Lines) == BULLET + L_LOOT


def test_the_other_seven_checks_are_listed_as_done_in_order():
    """[RED] One gap (no equipment set): Done lists the other seven, bulleted, in D2 order."""
    a = _all_pass()
    a.delete_equipment_set(0)
    _login(a)
    f = _frame(a)
    assert _text(f.Passing) == _bul(PASSING[1:])
    assert _text(f.Lines) == BULLET + "No equipment set saved"


def test_the_done_list_is_green():
    """[RED] Passing is coloured the client's green (0.1, 1.0, 0.1)."""
    a = _gapped()
    _login(a)
    r, g, b, *_ = _frame(a).Passing.GetTextColor(_frame(a).Passing)
    assert (r, g, b) == pytest.approx(GREEN)


def test_the_headings_read_to_do_and_done():
    """[RED] The two headings."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert _text(f.TodoHeading) == "To do" and _text(f.DoneHeading) == "Done"
    assert f.TodoHeading.IsShown(f.TodoHeading) and f.DoneHeading.IsShown(f.DoneHeading)
    assert f.Lines.IsShown(f.Lines) and f.Passing.IsShown(f.Passing)


def test_with_every_check_failing_the_done_list_is_left_out_with_its_heading():
    """[RED] No passing line: Done heading and Passing hidden, Passing text empty."""
    a = _all_pass()
    _break_everything(a)
    _login(a)
    f = _frame(a)
    assert _text(f.Passing) == ""
    assert not f.DoneHeading.IsShown(f.DoneHeading)
    assert not f.Passing.IsShown(f.Passing)
    assert _text(f.Lines).count("\n") == 7


def test_a_check_that_was_not_run_is_in_neither_list():
    """[RED] No C_EquipmentSet API: its check is in neither list; a gap beside it is To do."""
    a = _gapped()
    a.g.C_EquipmentSet = None
    _login(a)
    f = _frame(a)
    assert _text(f.Lines) == BULLET + L_LOOT
    assert _text(f.Passing) == _bul(PASSING[1:6] + PASSING[7:])


# ---- drag and position ---------------------------------------------------------------------

def test_the_window_is_a_movable_left_drag_clamped_to_the_screen():
    """[RED] Movable, mouse-enabled, registered for LeftButton drag, clamped."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert f._movable is True and f._mouse is True and f._clamped is True
    assert list(f._dragButtons.values()) == ["LeftButton"]
    assert callable(f.GetScript(f, "OnDragStart")) and callable(f.GetScript(f, "OnDragStop"))


def _drag(a):
    f = _frame(a)
    f["GetPoint"] = a.lua.eval(
        "function() return 'TOPLEFT', UIParent, 'BOTTOMLEFT', 100, 500 end")
    a.run_script(f, "OnDragStart")
    a.run_script(f, "OnDragStop")
    return f


def test_a_drag_moves_then_saves_the_position_at_the_db_root():
    """[RED] OnDragStart starts moving; OnDragStop stops it and saves setupWindow at the root,
    never inside a character entry."""
    a = _gapped()
    _login(a)
    f = _drag(a)
    assert f._moveStarts == 1 and f._moveStops == 1
    assert a.db()["setupWindow"] == {"point": "TOPLEFT", "relativePoint": "BOTTOMLEFT",
                                     "x": 100, "y": 500}
    assert all("setupWindow" not in c for c in a.db()["chars"].values())


def test_a_saved_position_places_the_window_on_the_next_boot():
    """[RED] A new session on the saved file opens the window at the dragged place."""
    a = _gapped()
    _login(a)
    _drag(a)
    b = _gapped(a.saved_vars())
    _login(b)
    f = _frame(b)
    p = _point(f)
    assert (p[0], p[2], p[3], p[4]) == ("TOPLEFT", "BOTTOMLEFT", 100, 500)
    # lupa wraps a Lua table afresh on each access, so identity is asked of Lua itself
    assert b.lua.eval("function(x) return rawequal(x, UIParent) end")(p[1])
    assert f.GetNumPoints(f) == 1


def test_an_unmoved_window_opens_where_0555_placed_it():
    """[GUARD] No saved position: CENTER, 0, 80 on UIParent."""
    a = _gapped()
    _login(a)
    p = _point(_frame(a))
    assert (p[0], p[2], p[3], p[4]) == ("CENTER", "CENTER", 0, 80)


# ---- the Bank alt checkbox -----------------------------------------------------------------

def test_the_bank_alt_checkbox_is_labelled_and_unchecked_by_default():
    """[RED] A CheckButton labelled "Bank alt", off by default; nothing is written."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert f.BankAlt._kind == "CheckButton"
    assert _text(f.BankAltLabel) == "Bank alt"
    assert f.BankAlt.GetChecked(f.BankAlt) is False
    assert _bank_alt(a) is None


def test_ticking_the_box_records_the_mark_and_leaves_the_window_open():
    """[RED] A click records bankAlt {ts, on = true}; the window stays shown."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    assert f.BankAlt.GetChecked(f.BankAlt) is True
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    assert _shown(a)


def test_a_marked_character_gets_no_window_at_login_whatever_fails():
    """[RED] Marked, next session with a gap: no window."""
    b = _marked_boot()
    assert not _shown(b)


def test_a_marked_character_gets_no_window_at_reload():
    """[RED] Marked, /reload with a gap: no window."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    f.CloseButton.Click(f.CloseButton)
    a.reload()
    _login(a, initial=False, reload=True)
    assert not _shown(a)


def test_unticking_records_off_and_the_next_login_shows_the_window():
    """[RED] Tick then untick: on = false; a later login with a gap opens the window."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    f.BankAlt.Click(f.BankAlt)
    assert _bank_alt(a) == {"ts": 1000, "on": False}
    b = _gapped(a.saved_vars())
    _login(b)
    assert _shown(b)


# ---- /capture --------------------------------------------------------------------------

def test_the_command_is_registered_alone():
    """[RED] SLASH_IRONLEDGER_CAPTURE1 and the handler; ADR 0718 D2: no alias carries the old
    addon's name."""
    a = _all_pass()
    assert a.g.SLASH_IRONLEDGER_CAPTURE1 == "/capture"
    assert a.g.SLASH_IRONLEDGER_CAPTURE2 is None
    assert callable(a.g.SlashCmdList.IRONLEDGER_CAPTURE)


def test_setup_clears_the_mark_and_shows_the_window_at_once():
    """[RED] On a marked character, `/capture setup` records on = false and shows the
    window with no timer, the box unchecked."""
    b = _marked_boot()
    assert _bank_alt(b)["on"] is True and not _shown(b)
    assert b.run_slash("/capture setup") is True
    assert _bank_alt(b)["on"] is False
    assert _shown(b)
    f = _frame(b)
    assert f.BankAlt.GetChecked(f.BankAlt) is False


def test_setup_with_every_check_passing_shows_only_the_done_list():
    """[RED] Nothing fails: the window is shown, To do is hidden, Done lists all eight."""
    a = _all_pass()
    _login(a)
    assert not _shown(a)
    a.run_slash("/capture setup")
    assert _shown(a)
    f = _frame(a)
    assert not f.TodoHeading.IsShown(f.TodoHeading) and not f.Lines.IsShown(f.Lines)
    assert _text(f.Lines) == ""
    assert _text(f.Passing) == _bul(PASSING)
    assert f.DoneHeading.IsShown(f.DoneHeading)


@pytest.mark.parametrize("cmd", ["/capture   SETUP ", "/capture  Setup"])
def test_a_loose_spelling_works_the_same(cmd):
    """[RED] Case-insensitive, trimmed."""
    a = _all_pass()
    _login(a)
    a.run_slash(cmd)
    assert _shown(a)
    assert _bank_alt(a) == {"ts": 1000, "on": False}


@pytest.mark.parametrize("cmd,args", [("/capture", ""), ("/capture", "   ")])
def test_the_bare_command_does_what_setup_does(cmd, args):
    """[RED] ADR 0561 D1: with no word, or only spaces, on a marked character with a gap, the
    command records on = false, shows the window at once, the box unchecked, and prints nothing."""
    b = _marked_boot()
    assert _bank_alt(b)["on"] is True and not _shown(b)
    before_prints = list(b.print_calls())
    assert b.run_slash(cmd + args) is True
    assert _bank_alt(b)["on"] is False
    assert _shown(b)
    f = _frame(b)
    assert f.BankAlt.GetChecked(f.BankAlt) is False
    assert b.print_calls()[len(before_prints):] == []


def test_the_bare_command_with_every_check_passing_shows_only_the_done_list():
    """[RED] ADR 0561 D1: nothing fails: the bare command still shows the window, Done only."""
    a = _all_pass()
    _login(a)
    assert not _shown(a)
    a.run_slash("/capture")
    assert _shown(a)
    f = _frame(a)
    assert not f.TodoHeading.IsShown(f.TodoHeading) and not f.Lines.IsShown(f.Lines)
    assert _text(f.Lines) == ""
    assert _text(f.Passing) == _bul(PASSING)
    assert f.DoneHeading.IsShown(f.DoneHeading)


@pytest.mark.parametrize("cmd", ["/capture help", "/capture foo"])
def test_help_and_anything_else_prints_the_two_usage_lines_and_does_nothing(cmd):
    """[RED] Exactly the two lines, in order; no window; nothing written."""
    a = _all_pass()
    _login(a)
    before_db, before_prints = a.db(), list(a.print_calls())
    assert not _shown(a)
    a.run_slash(cmd)
    assert a.print_calls()[len(before_prints):] == USAGE
    assert not _shown(a)
    assert a.db() == before_db


# ---- the section and the version -----------------------------------------------------------

def test_the_file_version_is_at_least_127_and_an_unmarked_character_has_no_section():
    """[RED] SCHEMA_VERSION 127; nothing is written until the mark changes."""
    a = _gapped()
    _login(a)
    assert a.db()["v"] >= 127
    assert "bankAlt" not in a.char()
    assert "setupWindow" not in a.db()


def test_the_new_copy_has_no_em_dash_and_no_internal_doc_ref():
    """[RED] Every shown or printed string is free of an em dash and of "ADR"."""
    a = _all_pass()
    _break_everything(a)
    _login(a)
    f = _frame(a)
    a.run_slash("/capture help")
    copy = "\n".join([_text(f.Title), _text(f.TodoHeading), _text(f.Lines), _text(f.DoneHeading),
                      _text(f.BankAltLabel)] + a.print_calls())
    assert "Bank alt" in copy and "/capture setup" in copy
    assert "—" not in copy and "ADR" not in copy
