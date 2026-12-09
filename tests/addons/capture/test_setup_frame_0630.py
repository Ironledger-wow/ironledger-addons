"""ADR 0630 -- the setup window is drawn with the client's own `ButtonFrameTemplate`, Lua addon
side (red phase, ADR 0139).

Ratified interface (the red plan binds): `Ironledger_CaptureSetupFrame` is
`CreateFrame("Frame", "Ironledger_CaptureSetupFrame", UIParent, "ButtonFrameTemplate")`, 338 wide,
no fallback to a plain frame. The title is the template's own `f.TitleContainer.TitleText`
("Character setup"; `f.Title` stays an alias of that same FontString; the client's
PortraitFrameMixin has no `SetTitle`). `f:SetPortraitToUnit("player")` runs on EVERY fill and
never when the window is not filled. The two headings, both line FontStrings and `f.RefreshButton`
are children of `f.Inset`, anchored to it or to a sibling list widget, never to `f`;
`f.RefreshButton` is TOPRIGHT to the inset. `f.BankAlt` / `f.BankAltLabel` stay children of `f`
(the button bar), BOTTOMLEFT to `f`; `ButtonFrameTemplate_HideButtonBar` is never called. The
corner X is the template's `f.CloseButton` (`UIPanelCloseButtonDefaultAnchors`, no text) and
hides the window; no addon-made "Close" button exists. Height follows the lists (monotonic
relations only), width stays 338. Lists, drag and saved position, strata, slash commands, the
refresh tooltip and the bank-alt semantics are unchanged.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_setup_checklist_0555 import (BULLET, L_LOOT, _absent_cvars, _absent_edit_mode,
                                              _absent_equipment, _absent_legacy,
                                              _absent_macros, _absent_talents, _all_pass,
                                              _break_everything, _frame, _login, _shown,
                                              _talent_pool, _text)
from tests.addons.capture.test_setup_window_0557 import (PASSING, _bank_alt, _bul, _drag, _gapped,
                                           _marked_boot, _point)

TITLE = "Character setup"


def _gapped_login():
    a = _gapped()
    _login(a)
    return a, _frame(a)


def _press(f):
    f.RefreshButton.Click(f.RefreshButton)


def _title_text(f):
    return f.TitleContainer.TitleText


def _pts(w):
    """Every anchor of `w` as `(point, relativeTo, relativePoint, x, y)` tuples."""
    return [tuple(w.GetPoint(w, i)) for i in range(1, int(w.GetNumPoints(w)) + 1)]


def _is_table_field(a, f, key):
    return a.lua.eval("function(f, k) return type(rawget(f, k)) == 'table' end")(f, key)


def _asset_calls(a, f):
    if not _is_table_field(a, f, "_portraitAssetCalls"):
        return 0
    return len(f._portraitAssetCalls)


def _under(a, f):
    """Every mock FontString whose parent chain reaches `f`."""
    out = []
    for r in a.frames(kind="FontString"):
        p = r._parent
        while p is not None:
            if a.same(p, f):
                out.append(r)
                break
            p = p._parent
    return out


def _titles(a):
    return [r for r in a.frames(kind="FontString") if r._text == TITLE]


def _setup_frames(a):
    return [x for x in a.frames() if x._name == "Ironledger_CaptureSetupFrame"]


def _nothing_to_list(a):
    for absent in (_absent_equipment, _absent_edit_mode, _absent_talents, _absent_legacy,
                   _absent_macros, _absent_cvars):
        absent(a)


# ---- the template, the title, the portrait --------------------------------------------------

def test_window_is_a_button_frame_template_named_and_338_wide():
    """[RED] The template, the global name and the new width."""
    a, f = _gapped_login()
    assert f._template == "ButtonFrameTemplate"
    assert f.GetName(f) == "Ironledger_CaptureSetupFrame"
    assert f.GetWidth(f) == 338


def test_title_is_the_templates_own_title_text_and_not_duplicated():
    """[RED] "Character setup" is the template's TitleText (also its global); f.Title aliases
    it; exactly one FontString reads that."""
    a, f = _gapped_login()
    t = _title_text(f)
    assert _text(t) == TITLE
    assert a.same(a.g.Ironledger_CaptureSetupFrameTitleText, t)
    assert a.same(f.Title, t) and _text(f.Title) == TITLE
    assert len(_titles(a)) == 1


def test_title_survives_refills_unchanged():
    """[RED] Three refresh presses and a /capture never change or duplicate the title or
    build a second frame."""
    a, f = _gapped_login()
    for _ in range(3):
        _press(f)
    a.run_slash("/capture")
    assert _text(_title_text(f)) == TITLE and _text(f.Title) == TITLE
    assert len(_titles(a)) == 1
    assert len(_setup_frames(a)) == 1
    assert a.same(_frame(a), f)


def test_portrait_set_to_player_on_first_fill():
    """[RED] One SetPortraitToUnit("player") at the first fill, never SetPortraitToAsset."""
    a = _gapped()
    assert a.portrait_calls() == []
    _login(a)
    f = _frame(a)
    assert a.portrait_calls() == ["player"]
    assert _asset_calls(a, f) == 0


def test_portrait_is_set_again_on_every_fill_not_once():
    """[RED] Refresh press, then corner close and /capture setup: three calls in all."""
    a, f = _gapped_login()
    _press(f)
    f.CloseButton.Click(f.CloseButton)
    a.run_slash("/capture setup")
    assert a.portrait_calls() == ["player"] * 3


def test_a_snapshot_window_does_not_reset_the_portrait_on_unrelated_events():
    """[RED] Fixing the gap while the window is open fires an event but fills nothing: still
    one portrait call and the old line."""
    a = _all_pass()
    a.delete_equipment_set(0)
    _login(a)
    assert a.portrait_calls() == ["player"]
    a.create_equipment_set("Fixed")
    a.flush_timers()
    assert a.portrait_calls() == ["player"]
    assert _text(_frame(a).Lines) == BULLET + "No equipment set saved"


def test_no_window_no_portrait_for_a_marked_bank_alt():
    """[GUARD] A marked character gets no window and no portrait work."""
    b = _marked_boot()
    assert not _shown(b)
    assert b.portrait_calls() == []


def test_no_window_no_portrait_when_every_check_passes_at_login():
    """[GUARD] Nothing fails: no window, no portrait."""
    a = _all_pass()
    _login(a)
    assert not _shown(a)
    assert a.portrait_calls() == []


def test_forced_open_with_nothing_to_list_still_gets_a_portrait_and_a_positive_height():
    """[RED] No check runs: /capture setup shows both lists empty, sets the portrait once
    and the height is positive and below the one-gap window's."""
    a, f1 = _gapped_login()
    a2 = _all_pass()
    _nothing_to_list(a2)
    _login(a2)
    a2.run_slash("/capture setup")
    f = _frame(a2)
    assert _shown(a2)
    assert not f.TodoHeading.IsShown(f.TodoHeading) and not f.DoneHeading.IsShown(f.DoneHeading)
    assert _text(f.Lines) == "" and _text(f.Passing) == ""
    assert a2.portrait_calls() == ["player"]
    assert 0 < f.GetHeight(f) < f1.GetHeight(f1)


# ---- lists and headings live in the inset ---------------------------------------------------

def _list_widgets(f):
    return [f.TodoHeading, f.Lines, f.DoneHeading, f.Passing]


def test_lists_and_headings_are_children_of_the_inset_not_the_frame():
    """[RED] All four are parented to f.Inset, in the gapped and the nothing-failing state."""
    a, f = _gapped_login()
    for w in _list_widgets(f):
        assert a.same(w.GetParent(w), f.Inset)
        assert not a.same(w.GetParent(w), f)
    b = _all_pass()
    _login(b)
    b.run_slash("/capture setup")
    g = _frame(b)
    for w in _list_widgets(g):
        assert b.same(w.GetParent(w), g.Inset)


def test_no_list_element_is_anchored_to_the_outer_frame():
    """[RED] Every anchor of the four elements is the inset or a sibling list widget."""
    a, f = _gapped_login()
    allowed = [f.Inset, f.TodoHeading, f.Lines, f.DoneHeading]
    for w in _list_widgets(f):
        pts = _pts(w)
        assert pts, "a list widget has no anchor"
        for p in pts:
            assert not a.same(p[1], f)
            assert any(a.same(p[1], x) for x in allowed)
    assert a.same(_pts(f.TodoHeading)[0][1], f.Inset)


def test_done_heading_moves_to_the_inset_top_when_todo_is_empty_and_has_one_anchor():
    """[RED] Nothing failing: Done is anchored once to the inset, after every refresh too;
    with a gap again it sits under the To do lines, still one anchor."""
    a = _all_pass()
    _login(a)
    a.run_slash("/capture setup")
    f = _frame(a)
    assert not f.TodoHeading.IsShown(f.TodoHeading) and not f.Lines.IsShown(f.Lines)
    d = f.DoneHeading
    assert d.GetNumPoints(d) == 1 and a.same(_pts(d)[0][1], f.Inset)
    for _ in range(2):
        _press(f)
        assert d.GetNumPoints(d) == 1 and a.same(_pts(d)[0][1], f.Inset)
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _press(f)
    assert d.GetNumPoints(d) == 1 and a.same(_pts(d)[0][1], f.Lines)


def test_every_check_failing_hides_done_and_keeps_the_todo_inside_the_inset():
    """[RED] Eight gaps: seven newlines, Done and Passing hidden, Lines in the inset."""
    a = _all_pass()
    _break_everything(a)
    _login(a)
    f = _frame(a)
    assert _text(f.Lines).count("\n") == 7
    assert not f.DoneHeading.IsShown(f.DoneHeading) and not f.Passing.IsShown(f.Passing)
    assert a.same(f.Lines.GetParent(f.Lines), f.Inset)


def test_refresh_button_is_in_the_insets_top_right_and_stays_there():
    """[RED] Child of the inset, one TOPRIGHT anchor on it, before and after a press; tooltip
    unchanged."""
    a, f = _gapped_login()
    b = f.RefreshButton
    assert b._template == "RefreshButtonTemplate"
    assert a.same(b.GetParent(b), f.Inset)
    assert b.GetNumPoints(b) == 1
    p = _pts(b)[0]
    assert p[0] == "TOPRIGHT" and a.same(p[1], f.Inset)
    _press(f)
    assert b.GetNumPoints(b) == 1
    p = _pts(b)[0]
    assert p[0] == "TOPRIGHT" and a.same(p[1], f.Inset)
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Check again"]


def test_the_headings_and_refresh_button_share_the_insets_top_edge():
    """[RED] The first heading and the refresh button are both TOP-anchored to the inset."""
    a, f = _gapped_login()
    hp = _pts(f.TodoHeading)[0]
    bp = _pts(f.RefreshButton)[0]
    assert hp[0].startswith("TOP") and bp[0].startswith("TOP")
    assert a.same(hp[1], f.Inset) and a.same(bp[1], f.Inset)


def test_refresh_press_with_the_window_hidden_by_the_corner_x_reopens_and_refills():
    """[GUARD] After a corner close and a fix, a press shows the window again, refilled."""
    a, f = _gapped_login()
    f.CloseButton.Click(f.CloseButton)
    a.g.MOCK_SET_CVAR("autoLootDefault", "1")
    _press(f)
    assert _shown(a)
    assert _text(f.Lines) == ""
    assert "Auto loot is on" in _text(f.Passing)


# ---- the bank alt box lives in the button bar -----------------------------------------------

def test_bank_alt_box_is_in_the_button_bar_not_the_inset():
    """[RED] A frame child (not the inset's), BOTTOMLEFT to the frame, label anchored to the
    box, the button bar never hidden."""
    a, f = _gapped_login()
    box = f.BankAlt
    assert box._kind == "CheckButton" and box._template == "UICheckButtonTemplate"
    assert a.same(box.GetParent(box), f) and not a.same(box.GetParent(box), f.Inset)
    p = _pts(box)[0]
    assert p[0] == "BOTTOMLEFT" and a.same(p[1], f)
    lbl = f.BankAltLabel
    assert _text(lbl) == "Bank alt"
    assert a.same(_pts(lbl)[0][1], box)
    assert f._buttonBarHidden is False


def test_bank_alt_box_keeps_its_behaviour_and_state_across_refills_and_resizes():
    """[GUARD] Tick, refresh and corner close leave the mark; /capture setup clears it and
    the box."""
    a, f = _gapped_login()
    f.BankAlt.Click(f.BankAlt)
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    _press(f)
    f.CloseButton.Click(f.CloseButton)
    assert _bank_alt(a) == {"ts": 1000, "on": True}
    a.run_slash("/capture setup")
    assert _bank_alt(a)["on"] is False
    assert f.BankAlt.GetChecked(f.BankAlt) is False


# ---- the corner X ---------------------------------------------------------------------------

def test_corner_close_hides_the_window_and_is_not_the_old_button():
    """[RED] The template's own corner close, no text, hides the window; a second click while
    hidden is harmless."""
    a, f = _gapped_login()
    c = f.CloseButton
    assert c._template == "UIPanelCloseButtonDefaultAnchors"
    assert c.GetText(c) in (None, "")
    c.Click(c)
    assert not _shown(a)
    c.Click(c)
    assert not _shown(a)


def test_no_bottom_close_button_exists_anywhere():
    """[RED] No button reads "Close"; no UIPanelButtonTemplate under the frame or inset; the
    only buttons there are the corner close, refresh and the bank alt box."""
    a, f = _gapped_login()
    _press(f)
    for b in a.frames(kind="Button") + a.frames(kind="CheckButton"):
        assert b._text != "Close"
    allowed = [f.CloseButton, f.RefreshButton, f.BankAlt, f.Main]  # ADR 0637 adds Main
    for owner in (f, f.Inset):
        for kind in ("Button", "CheckButton"):
            for b in a.frames(parent=owner, kind=kind):
                assert b._template != "UIPanelButtonTemplate"
                assert any(a.same(b, x) for x in allowed)
    assert f.CloseButton._template == "UIPanelCloseButtonDefaultAnchors"


def test_reopen_after_corner_close_via_slash_command_and_login_flow():
    """[RED] Corner close then /capture setup shows the same frame again, two portrait
    calls."""
    a, f = _gapped_login()
    assert f._template == "ButtonFrameTemplate"
    f.CloseButton.Click(f.CloseButton)
    a.run_slash("/capture setup")
    assert _shown(a)
    assert a.same(_frame(a), f)
    assert a.portrait_calls() == ["player"] * 2
    assert len(_setup_frames(a)) == 1
    assert _text(f.Lines) == BULLET + L_LOOT


def test_closing_with_the_corner_x_writes_nothing():
    """[RED] The corner close is display-only: the saved file is unchanged."""
    a, f = _gapped_login()
    before = a.db()
    assert f.CloseButton._template == "UIPanelCloseButtonDefaultAnchors"
    f.CloseButton.Click(f.CloseButton)
    assert a.db() == before


# ---- height, drag, errors, copy -------------------------------------------------------------

def _height(a):
    f = _frame(a)
    assert f.GetWidth(f) == 338
    return f.GetHeight(f)


def test_height_follows_the_lists_strictly():
    """[RED] More rows and more visible headings are taller, all positive, all 338 wide."""
    a = _gapped()
    _login(a)
    h_a = _height(a)                                   # two headings, eight rows
    b = _all_pass()
    _break_everything(b)
    _login(b)
    h_b = _height(b)                                   # one heading, eight rows
    c = _gapped()
    _absent_equipment(c)
    c.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _login(c)
    h_c = _height(c)                                   # two headings, seven rows
    assert h_a > h_b > 0
    assert h_a > h_c > 0


def test_a_refresh_after_a_fix_changes_height_and_keeps_inset_parentage():
    """[RED] A fixed gap shrinks the window; the lists stay in the inset; two portrait calls."""
    a = _all_pass()
    _talent_pool(a, 1)
    _login(a)
    f = _frame(a)
    h0 = f.GetHeight(f)
    _talent_pool(a, 0)
    _press(f)
    assert f.GetHeight(f) < h0
    assert a.same(f.Lines.GetParent(f.Lines), f.Inset)
    assert a.same(f.Passing.GetParent(f.Passing), f.Inset)
    assert a.portrait_calls() == ["player"] * 2


def test_drag_and_saved_position_unchanged_with_the_new_frame():
    """[GUARD] Left-drag, clamp, the saved place, the CENTER fallback and malformed data."""
    a, f = _gapped_login()
    assert f.IsMovable(f) and f._clamped is True
    assert list(f._dragButtons.values()) == ["LeftButton"]
    p = _point(f)
    assert (p[0], p[2], p[3], p[4]) == ("CENTER", "CENTER", 0, 80)
    f = _drag(a)
    assert f._moveStarts == 1 and f._moveStops == 1

    def boot(setup_window):
        sv = _gapped_login()[0].saved_vars()
        sv["Ironledger_CaptureDB"]["setupWindow"] = setup_window
        b = _gapped(sv)
        _login(b)
        return b, _frame(b)

    b, g = boot({"point": "TOPLEFT", "relativePoint": "TOPLEFT", "x": 40, "y": -60})
    p = _point(g)
    assert (p[0], p[2], p[3], p[4]) == ("TOPLEFT", "TOPLEFT", 40, -60)
    assert b.same(p[1], b.g.UIParent)
    for bad in ({"point": "TOPLEFT", "relativePoint": "TOPLEFT", "x": 40},
                {"point": 5, "relativePoint": "CENTER", "x": 1, "y": 2}):
        b, g = boot(bad)
        p = _point(g)
        assert (p[0], p[2], p[3], p[4]) == ("CENTER", "CENTER", 0, 80)


def test_a_dragged_position_survives_a_corner_close_and_the_next_boot():
    """[RED] Drag, corner close, new session: the new template frame sits where it was left."""
    a, f = _gapped_login()
    _drag(a)
    f.CloseButton.Click(f.CloseButton)
    assert a.db()["setupWindow"] == {"point": "TOPLEFT", "relativePoint": "BOTTOMLEFT",
                                     "x": 100, "y": 500}
    b = _gapped(a.saved_vars())
    _login(b)
    g = _frame(b)
    assert g._template == "ButtonFrameTemplate"
    p = _point(g)
    assert (p[0], p[2], p[3], p[4]) == ("TOPLEFT", "BOTTOMLEFT", 100, 500)
    assert g._movable is True and g._clamped is True


def test_the_bank_alt_mark_survives_a_corner_close_and_suppresses_the_reload_window():
    """[RED] Tick, corner close, /reload with a gap: no window, the mark still on."""
    a, f = _gapped_login()
    assert f._template == "ButtonFrameTemplate"
    f.BankAlt.Click(f.BankAlt)
    f.CloseButton.Click(f.CloseButton)
    a.reload()
    _login(a, initial=False, reload=True)
    assert not _shown(a)
    assert _bank_alt(a) == {"ts": 1000, "on": True}


def test_a_raising_check_does_not_stop_the_window_or_the_portrait():
    """[RED] A check whose API errors lists nothing; the gap beside it and the portrait still
    arrive on the template frame."""
    a = _gapped()
    _absent_talents(a)
    _login(a)
    f = _frame(a)
    assert _shown(a)
    assert f._template == "ButtonFrameTemplate"
    assert _text(f.Lines) == BULLET + L_LOOT
    assert a.portrait_calls() == ["player"]


def test_copy_has_no_em_dash_no_adr_and_no_close_word_over_every_window_fontstring():
    """[RED] The title, headings, lists, label and every FontString under the window are free
    of an em dash, of "ADR" and of the word Close."""
    a = _all_pass()
    _break_everything(a)
    _login(a)
    f = _frame(a)
    named = [_title_text(f), f.TodoHeading, f.Lines, f.DoneHeading, f.Passing, f.BankAltLabel]
    texts = [_text(w) for w in named]
    assert all(isinstance(t, str) for t in texts)
    texts += [r._text for r in _under(a, f) if isinstance(r._text, str)]
    copy = "\n".join(texts)
    assert TITLE in copy and "Bank alt" in copy
    assert "—" not in copy and "ADR" not in copy and "Close" not in copy


# ---- the harness stand-in is template specific ----------------------------------------------

def test_stand_in_is_template_specific_guard():
    """[GUARD] Only exactly "ButtonFrameTemplate" gets the Inset, title, close and portrait
    parts; the stand-in has no SetTitle, its close hides the frame and an addon OnClick
    overrides it."""
    a = _all_pass()
    own = a.lua.eval("function(f, k) return rawget(f, k) ~= nil end")
    other = a.g.CreateFrame("Frame", "X", a.g.UIParent, "BasicFrameTemplateWithInset")
    for key in ("Inset", "TitleContainer", "CloseButton", "_portraitCalls", "SetPortraitToUnit"):
        assert not own(other, key)
    g = a.g.CreateFrame("Frame", "Y", a.g.UIParent, "ButtonFrameTemplate")
    assert g.Inset._template == "InsetFrameTemplate" and a.same(g.Inset.GetParent(g.Inset), g)
    assert a.same(a.g.YTitleText, g.TitleContainer.TitleText)
    assert g.GetWidth(g) == 338 and g.GetHeight(g) == 424
    assert g._buttonBarHidden is False
    assert not own(g, "SetTitle")
    g.SetPortraitToUnit(g, "player")
    assert a.g.Y._portraitCalls[1]["unit"] == "player"
    assert g.CloseButton._template == "UIPanelCloseButtonDefaultAnchors"
    g.CloseButton.Click(g.CloseButton)
    assert not g.IsShown(g)
    a.g.ButtonFrameTemplate_HideButtonBar(g)
    assert g._buttonBarHidden is True
    g.Show(g)
    g.CloseButton.SetScript(g.CloseButton, "OnClick", a.lua.eval("function() end"))
    g.CloseButton.Click(g.CloseButton)
    assert g.IsShown(g)
