"""ADR 0637 D1-D3 -- the setup window's "Main" checkbox, Lua addon side (red phase, ADR 0139).

Ratified interface: `Ironledger_CaptureSetupFrame.Main` (a CheckButton, UICheckButtonTemplate) and
`.MainLabel` ("Main") anchored LEFT to `.BankAltLabel`'s RIGHT; the mark is the character's
`["main"] = {ts, on}` section, written on every click of Main. Exclusive with Bank alt: ticking one
box while the other is ticked unticks the other and writes the other's section `{ts = same ts,
on = false}`, ONLY when that box was ticked; unticking never touches the other section. Both writes
share one time() read. Each box shows its saved mark at every window build/refill. `/capture
setup` clears bankAlt only; a main mark never silences the window. SCHEMA_VERSION >= 132.

Test lens origin per test: (L1) contract, (L2) adversarial, (L3) stateful.
Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_setup_checklist_0555 import _all_pass, _frame, _login, _shown, _text
from tests.addons.capture.test_setup_window_0557 import _bank_alt, _gapped, _marked_boot


def _main(a):
    return a.char().get("main")


def _tick_main(a):
    f = _frame(a)
    f.Main.Click(f.Main)
    return f


def _edited(a, fn):
    """The saved file of `a` with its one character entry edited by `fn` (a hand edit)."""
    sv = a.saved_vars()
    (entry,) = sv["Ironledger_CaptureDB"]["chars"].values()
    fn(entry)
    return sv


def _same_lua_object(a, x, y):
    return a.lua.eval("function(p, q) return rawequal(p, q) end")(x, y)


# ---- D1: the widget ------------------------------------------------------------------------

def test_the_main_checkbox_is_labelled_unchecked_and_writes_nothing():
    """[RED] (L1/L2/L3) A CheckButton labelled "Main", off by default; nothing is written."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert f.Main._kind == "CheckButton"
    assert _text(f.MainLabel) == "Main"
    assert f.Main.GetChecked(f.Main) is False
    assert _main(a) is None
    assert _bank_alt(a) is None
    assert _text(f.BankAltLabel) == "Bank alt"


def test_the_main_checkbox_is_a_ui_check_button_template_box():
    """[RED] (L1) Built from UICheckButtonTemplate, as the Bank alt box is."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert f.Main._kind == "CheckButton"
    assert f.Main._template == f.BankAlt._template == "UICheckButtonTemplate"


def test_the_main_label_sits_to_the_right_of_the_bank_alt_label():
    """[RED] (L1) The Main box is anchored LEFT to the Bank alt label's RIGHT."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert f.Main._kind == "CheckButton"
    p = tuple(f.Main.GetPoint(f.Main, 1))
    assert (p[0], p[2]) == ("LEFT", "RIGHT")
    assert _same_lua_object(a, p[1], f.BankAltLabel)


# ---- D1/D3: ticking and unticking ----------------------------------------------------------

def test_ticking_main_records_the_section_and_leaves_the_window_open():
    """[RED] (L1/L2/L3) A click records main {ts, on = true}; no bankAlt record; window shown."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    assert f.Main.GetChecked(f.Main) is True
    assert _main(a) == {"ts": 1000, "on": True}
    assert _bank_alt(a) is None
    assert _shown(a)


def test_unticking_main_records_off_and_never_touches_bank_alt():
    """[RED] (L1/L2/L3) Tick then untick: on = false; the bankAlt section stays absent."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    f.Main.Click(f.Main)
    assert _main(a) == {"ts": 1000, "on": False}
    assert f.Main.GetChecked(f.Main) is False
    assert _bank_alt(a) is None


def test_every_click_of_main_writes_a_fresh_ts():
    """[RED] (L3) The section is written on every click, stamped by time() at the click."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    a.set_time(2500)
    f.Main.Click(f.Main)
    assert _main(a) == {"ts": 2500, "on": False}


# ---- D2: exclusivity -----------------------------------------------------------------------

def test_ticking_main_over_a_ticked_bank_alt_unticks_it_and_both_records_share_one_ts():
    """[RED] (L1/L2/L3) The flip click's single time() read stamps both sections."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    a.set_time(2000)
    f.Main.Click(f.Main)
    assert f.BankAlt.GetChecked(f.BankAlt) is False
    assert f.Main.GetChecked(f.Main) is True
    assert _bank_alt(a) == {"ts": 2000, "on": False}
    assert _main(a) == {"ts": 2000, "on": True}


def test_ticking_bank_alt_over_a_ticked_main_unticks_it_and_both_records_share_one_ts():
    """[RED] (L1/L2/L3) The mirror flip."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    a.set_time(2000)
    f.BankAlt.Click(f.BankAlt)
    assert f.Main.GetChecked(f.Main) is False
    assert f.BankAlt.GetChecked(f.BankAlt) is True
    assert _main(a) == {"ts": 2000, "on": False}
    assert _bank_alt(a) == {"ts": 2000, "on": True}


def test_ticking_bank_alt_with_main_never_ticked_writes_no_main_section():
    """[RED] (L1/L3) No clearing record for a box that was not ticked. Red today only through
    the Main box's absence: the tick below asserts main is still unwritten after a Main tick/untick
    cycle has not happened."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    assert f.Main._kind == "CheckButton"  # the feature exists
    f.BankAlt.Click(f.BankAlt)
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    assert _main(a) is None


def test_ticking_main_after_bank_alt_was_unticked_does_not_rewrite_bank_alt():
    """[RED] (L3) Bank on then off, then Main: the bank record is not rewritten."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    f.BankAlt.Click(f.BankAlt)
    a.set_time(3000)
    f.Main.Click(f.Main)
    assert _bank_alt(a) == {"ts": 1000, "on": False}
    assert _main(a) == {"ts": 3000, "on": True}
    assert f.BankAlt.GetChecked(f.BankAlt) is False


def test_unticking_main_never_touches_a_bank_alt_section():
    """[RED] (L1) Unticking one box never writes the other's section."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    f.Main.Click(f.Main)  # flips: bank off @1000, main on @1000
    a.set_time(4000)
    f.Main.Click(f.Main)  # untick main
    assert _main(a) == {"ts": 4000, "on": False}
    assert _bank_alt(a) == {"ts": 1000, "on": False}


# ---- the window opening --------------------------------------------------------------------

def test_a_main_gets_the_window_at_login_when_a_check_fails():
    """[RED] (L1/L2/L3) A main mark never silences the window at login."""
    a = _gapped()
    _login(a)
    _tick_main(a)
    assert _main(a) == {"ts": 1000, "on": True}
    b = _gapped(a.saved_vars())
    _login(b)
    assert _shown(b)
    f = _frame(b)
    assert f.Main.GetChecked(f.Main) is True


def test_a_main_gets_the_window_at_reload_when_a_check_fails():
    """[RED] (L1/L2/L3) Nor at reload."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    assert _main(a) == {"ts": 1000, "on": True}
    f.CloseButton.Click(f.CloseButton)
    a.reload()
    _login(a, initial=False, reload=True)
    assert _shown(a)


def test_a_bank_marked_character_is_still_silenced_and_shows_no_main_mark():
    """[GUARD] (L2) The bank-alt silence is unchanged by the Main work."""
    b = _marked_boot()
    assert not _shown(b)
    assert _main(b) is None


# ---- /capture --------------------------------------------------------------------------

def test_setup_clears_bank_alt_only_and_leaves_main_untouched():
    """[RED] (L1/L2/L3) On a main, `/capture setup` records bankAlt on = false, leaves main
    byte-identical and the box ticked."""
    a = _gapped()
    _login(a)
    _tick_main(a)
    b = _gapped(a.saved_vars())
    _login(b)
    before = _main(b)
    assert before == {"ts": 1000, "on": True}
    before = dict(before)
    assert b.run_slash("/capture setup") is True
    assert _main(b) == before
    assert _bank_alt(b)["on"] is False
    assert _shown(b)
    f = _frame(b)
    assert f.Main.GetChecked(f.Main) is True


@pytest.mark.parametrize("cmds", [["/capture"], ["/capture setup"], ["/capture", "/capture setup"]])
def test_the_bare_and_setup_commands_leave_main_byte_identical(cmds):
    """[RED] (L3) Neither rewrites the main section."""
    a = _gapped()
    _login(a)
    _tick_main(a)
    b = _gapped(a.saved_vars())
    _login(b)
    before = _main(b)
    assert before == {"ts": 1000, "on": True}
    before = dict(before)
    for c in cmds:
        b.run_slash(c)
    assert _main(b) == before


# ---- the saved mark is shown at every build ------------------------------------------------

def test_the_main_box_is_ticked_on_the_next_boot():
    """[RED] (L1/L2/L3) A new session on the saved file shows Main ticked, Bank alt not."""
    a = _gapped()
    _login(a)
    _tick_main(a)
    b = _gapped(a.saved_vars())
    _login(b)
    f = _frame(b)
    assert f.Main.GetChecked(f.Main) is True
    assert f.BankAlt.GetChecked(f.BankAlt) is False


def test_a_saved_off_main_reads_unticked_on_the_next_boot():
    """[RED] (L1) on = false restores as unticked, and the section is there to prove the boot saw it."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    f.Main.Click(f.Main)
    b = _gapped(a.saved_vars())
    _login(b)
    assert _main(b) == {"ts": 1000, "on": False}
    assert _frame(b).Main.GetChecked(_frame(b).Main) is False


def test_after_a_flip_only_the_main_box_is_ticked_on_the_next_boot():
    """[RED] (L3) Bank on then Main on: exactly one box ticked next session; the window opens."""
    a = _gapped()
    _login(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    f.Main.Click(f.Main)
    assert _main(a) == {"ts": 1000, "on": True}
    b = _gapped(a.saved_vars())
    _login(b)
    fb = _frame(b)
    assert fb.Main.GetChecked(fb.Main) is True
    assert fb.BankAlt.GetChecked(fb.BankAlt) is False
    assert _shown(b)


def test_the_flip_to_bank_alt_boots_silenced_with_main_unticked():
    """[RED] (L2) A bank-marked boot after a Main -> Bank alt flip is silenced; `/capture
    setup` then shows Main unticked."""
    a = _gapped()
    _login(a)
    _tick_main(a)
    f = _frame(a)
    f.BankAlt.Click(f.BankAlt)
    assert _main(a) == {"ts": 1000, "on": False}
    b = _gapped(a.saved_vars())
    _login(b)
    assert not _shown(b)
    b.run_slash("/capture setup")
    fb = _frame(b)
    assert fb.Main.GetChecked(fb.Main) is False
    assert fb.BankAlt.GetChecked(fb.BankAlt) is False


def test_a_refresh_press_keeps_the_main_box_ticked():
    """[RED] (L3) The refill after a press shows the saved mark and writes nothing."""
    a = _gapped()
    _login(a)
    f = _tick_main(a)
    before = _main(a)
    assert before == {"ts": 1000, "on": True}
    before = dict(before)
    f.RefreshButton.Click(f.RefreshButton)
    assert f.Main.GetChecked(f.Main) is True
    assert _main(a) == before
    assert _bank_alt(a) is None


# ---- hand-edited files ---------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["garbage", 7, {"on": True}, {"ts": 1000, "on": "yes"}])
def test_a_malformed_saved_main_section_shows_unticked_without_error(bad):
    """[RED] (L2) Garbage in the file: no error, Main unticked, and a click writes a clean section."""
    a = _gapped()
    _login(a)
    assert _frame(a).Main._kind == "CheckButton"  # the feature exists
    sv = _edited(a, lambda e: e.__setitem__("main", bad))
    b = _gapped(sv)
    _login(b)
    f = _frame(b)
    assert f.Main.GetChecked(f.Main) is False
    f.Main.Click(f.Main)
    assert _main(b) == {"ts": 1000, "on": True}


def test_a_hand_edited_file_with_both_marks_on_boots_and_follows_the_bank_rule():
    """[RED] (L2/L3) Both on: no error, the window is silenced by the bank mark alone, the file is
    left as it was, and `/capture setup` clears bankAlt leaving Main."""
    a = _gapped()
    _login(a)
    assert _frame(a).Main._kind == "CheckButton"  # the feature exists
    sv = _edited(a, lambda e: e.update({"bankAlt": {"ts": 5, "on": True},
                                        "main": {"ts": 5, "on": True}}))
    b = _gapped(sv)
    _login(b)
    assert not _shown(b)
    assert _main(b) == {"ts": 5, "on": True}
    assert _bank_alt(b) == {"ts": 5, "on": True}
    b.run_slash("/capture setup")
    f = _frame(b)
    assert _shown(b)
    assert f.Main.GetChecked(f.Main) is True


def test_a_hand_edited_both_on_file_shows_both_ticked_and_one_click_resolves_it():
    """[RED] (L2) Both saved on: the window built by `/capture setup` shows each box from its
    own section (Bank alt cleared by the command, Main still ticked), and unticking Main leaves
    none ticked without a bank write."""
    a = _gapped()
    _login(a)
    assert _frame(a).Main._kind == "CheckButton"
    sv = _edited(a, lambda e: e.update({"bankAlt": {"ts": 5, "on": True},
                                        "main": {"ts": 5, "on": True}}))
    b = _gapped(sv)
    _login(b)
    b.run_slash("/capture setup")
    f = _frame(b)
    f.Main.Click(f.Main)
    assert f.Main.GetChecked(f.Main) is False
    assert f.BankAlt.GetChecked(f.BankAlt) is False


# ---- version and copy ----------------------------------------------------------------------

def test_the_file_version_is_at_least_132_and_an_unmarked_character_has_no_main_section():
    """[RED] (L1/L2/L3) SCHEMA_VERSION bumped; nothing written until the mark changes."""
    a = _gapped()
    _login(a)
    assert a.db()["v"] >= 132
    assert "main" not in a.char()


def test_the_main_label_copy_has_no_em_dash_and_no_internal_doc_ref():
    """[RED] (L1) The new label is free of an em dash and of "ADR"."""
    a = _all_pass()
    _login(a)
    a.run_slash("/capture setup")
    text = _text(_frame(a).MainLabel)
    assert text == "Main"
    assert "—" not in text and "ADR" not in text
