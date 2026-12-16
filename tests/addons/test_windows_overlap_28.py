"""#28: two Ironledger windows that overlap draw through each other.

Every Ironledger window is a frame in the DIALOG strata on UIParent. The client draws frames of
one strata by frame level, and a window's children sit one level above it; two windows at the
same level therefore draw their children interleaved. A window that raises itself when it is
shown, and is toplevel (the client raises it when it is clicked), draws above the other with all
of its children (SimpleFrameAPIDocumentation.lua: Raise, SetToplevel; Blizzard's own frames call
`self:Raise()` in OnShow, CinematicsMenu.lua:87).

Each window is checked against a stand-in second window: a DIALOG frame on UIParent with a few
levels of children, raised as a window opened after it would be.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon


def _probekit(a):
    a.fire("PLAYER_ENTERING_WORLD", True, False)


WINDOWS = {
    "walk": (dict(client="forever", ironledger_walk=True), "/walk", "Ironledger_WalkFrame"),
    "professions": (dict(client="forever", ironledger_professions=True), "/professions",
                    "Ironledger_ProfessionsFrame"),
    "capture": (dict(), "/capture setup", "Ironledger_CaptureSetupFrame"),
    "probekit": (dict(probekit_only=True), _probekit, "Ironledger_ProbeKitTestsFrame"),
}


def opened(name):
    kw, how, frame_name = WINDOWS[name]
    a = load_addon(**kw)
    if callable(how):
        how(a)
    else:
        assert a.g.MOCK_RUN_SLASH(how), f"{how} was not handled"
    w = a.g[frame_name]
    assert w is not None and w.IsShown(w), f"{frame_name} was not shown"
    return a, w


def other_window(a):
    """A second window, opened after ours: raised above it, with three levels of children."""
    o = a.lua.eval("""function()
        local o = CreateFrame("Frame", "OtherWindow", UIParent)
        o:SetFrameStrata("DIALOG")
        local c = CreateFrame("Frame", nil, o)
        local cc = CreateFrame("Frame", nil, c)
        CreateFrame("Button", nil, cc)
        o:Raise()
        return o
    end""")()
    return o


def levels(a, root):
    """The levels of `root` and every frame under it."""
    t = a.lua.eval("""function(root)
        local out = {}
        for i = 1, #_MOCK_FRAMES do
            local f = _MOCK_FRAMES[i]
            local p = f
            while type(p) == "table" do
                if p == root then out[#out + 1] = MOCK_FRAME_LEVEL(f); break end
                p = rawget(p, "_parent")
            end
        end
        return out
    end""")(root)
    return list(t.values())


def above(a, top, below):
    """Every frame of `top` (with its children) draws above every frame of `below`."""
    return min(levels(a, top)) > max(levels(a, below))


@pytest.mark.parametrize("name", sorted(WINDOWS))
def test_a_window_shown_over_another_draws_above_it_with_its_children(name):
    a, w = opened(name)
    o = other_window(a)
    assert above(a, o, w), "the stand-in did not open above the window"
    w.Hide(w)
    w.Show(w)
    assert above(a, w, o)


@pytest.mark.parametrize("name", sorted(WINDOWS))
def test_a_window_clicked_under_another_comes_above_it(name):
    a, w = opened(name)
    o = other_window(a)
    a.g.MOCK_CLICK_WINDOW(w)
    assert above(a, w, o)
