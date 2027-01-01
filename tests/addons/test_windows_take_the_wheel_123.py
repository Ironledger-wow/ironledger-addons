"""#123: the wheel over an Ironledger window ran what the player bound to it (a pet attack).

A frame takes clicks and the wheel apart (SimpleScriptRegionAPIDocumentation.lua: EnableMouse,
EnableMouseWheel). A turn of the wheel goes to the frame under the cursor that takes it, or one that
frame lies in; when none does, it goes to the game's key bindings. Blizzard's own windows stop it
with an empty handler (`<OnMouseWheel function="nop"/>`, Blizzard_Menu/Menu.xml:17).
"""
from __future__ import annotations

import pytest

from tests.addons.market.auction_flipper.auctionflipper_variants import GORILLA, boot_board
from tests.auctionflipper_tab import show_ah
from tests.wow_addon_harness import load_addon


def _slash(command, **kw):
    a = load_addon(client="forever", **kw)
    assert a.g.MOCK_RUN_SLASH(command), f"{command} was not handled"
    return a


def _professions():
    return _slash("/professions", ironledger_professions=True)


def _photo():
    a = load_addon(client="forever")
    a.set_screen_size(1920, 1080)
    a.stage_character_frame()
    a.login()
    a.press_photo_button()
    return a


def _market():
    a = boot_board([(GORILLA, 1, 80)])
    show_ah(a)
    tab = a.g.AuctionFlipperTab
    tab.Show(tab)
    return a


WINDOWS = {
    "professions": (_professions, "Ironledger_ProfessionsFrame"),
    "setup": (lambda: _slash("/capture setup"), "Ironledger_CaptureSetupFrame"),
    "photo": (_photo, "Ironledger_CapturePhotoOverlay"),
    "vendor flips": (_market, "AuctionFlipperTab"),
}


def opened(name):
    boot, frame_name = WINDOWS[name]
    a = boot()
    w = a.g[frame_name]
    assert w is not None and w.IsShown(w), f"{frame_name} was not shown"
    return a, w


def frames_in(a, root):
    """`root` and every frame under it."""
    return list(a.lua.eval("""function(root)
        local out = {}
        for i = 1, #_MOCK_FRAMES do
            local p = _MOCK_FRAMES[i]
            while type(p) == "table" do
                if p == root then out[#out + 1] = _MOCK_FRAMES[i]; break end
                p = rawget(p, "_parent")
            end
        end
        return out
    end""")(root).values())


@pytest.mark.parametrize("delta", [1, -1], ids=["up", "down"])
@pytest.mark.parametrize("name", sorted(WINDOWS))
def test_the_wheel_never_reaches_the_game_from_anywhere_in_a_window(name, delta):
    a, w = opened(name)
    inside = frames_in(a, w)
    assert len(inside) > 1
    assert [f._name or f._kind for f in inside if a.g.MOCK_WHEEL(f, delta) is None] == []
    assert w.IsShown(w), "the wheel closed the window"


@pytest.mark.parametrize("name", ["professions", "setup", "photo"])
def test_a_window_takes_the_mouse_buttons(name):
    """The Vendor Flips tab lies in the auction house's own window, which takes them."""
    _, w = opened(name)
    assert w.IsMouseEnabled(w)


@pytest.mark.parametrize("pane", ["List", "Shopping"])
def test_the_professions_lists_still_scroll(pane):
    a, w = opened("professions")
    content = w[pane].Content
    scroll = content.GetParent(content)
    a.g.MOCK_WHEEL(content, -1)
    assert scroll._wheeled == 1
