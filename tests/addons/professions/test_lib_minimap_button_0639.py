"""ADR 0639 D6 / plan R15 -- `LibMinimapButton-1.0`, the shared minimap button library, and the
two addons that sit on it (red phase, ADR 0139).

`addons/Libs/LibMinimapButton-1.0/LibMinimapButton-1.0.lua` does not exist, so the library
specs red on the missing file (`FileNotFoundError` reading it), the right reason. The specs that
boot an addon red on the library or the addon not being there; the Ironledger_Walk specs red on the
button still being hand-written in `Ironledger_Walk.lua`.

The contract (R15): LibStub major `"LibMinimapButton-1.0"`, minor 1 (a second load is a no-op);
`lib:New(globalName, opts)` returns a Button, `opts = { icon, tooltip (a string), onClick,
getDB (a function answering the saved table, read lazily because SavedVariables load late),
key = "minimapAngle", default = <degrees> }`; the behaviour is Ironledger_Walk's own (31x31 Button on
the Minimap, a ring of radius `Minimap:GetWidth() / 2 + 10`, drag by OnUpdate and atan2, the angle
saved when the drag stops, a nil or non-number saved angle reading as the default);
`button:Place()` re-reads the saved angle.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import math
from pathlib import Path

import pytest

from tests.ironledger_professions_lua import GUID, boot_route, py
from tests.wow_addon_harness import Addon, load_addon

ROOT = REPO_ROOT
LIBS = ROOT / "addons" / "Libs"
LIBSTUB = LIBS / "LibStub" / "LibStub.lua"
LIB = LIBS / "LibMinimapButton-1.0" / "LibMinimapButton-1.0.lua"
MAJOR = "LibMinimapButton-1.0"


def boot_lib() -> Addon:
    """A bare client with LibStub and the library, plus a saved table and a click counter."""
    a = Addon(addon_path=[LIBSTUB, LIB])
    a.lua.execute("""
        TEST_DB = {}
        TEST_CLICKS = 0
        function TEST_GETDB() return TEST_DB end
        function TEST_CLICK() TEST_CLICKS = TEST_CLICKS + 1 end
    """)
    return a


def new_button(a, name="TestBtn", tooltip="Tip", default=90, db="TEST_GETDB"):
    a.lua.execute(f"""
        {name}_RESULT = LibStub("{MAJOR}"):New("{name}", {{
            icon = "Interface\\\\Icons\\\\INV_Misc_Note_01", tooltip = "{tooltip}",
            onClick = TEST_CLICK, getDB = {db}, key = "minimapAngle", default = {default} }})""")
    return a.g[name]


def anchor(b):
    point, rel, rel_point, x, y = b.GetPoint(b, 1)
    return point, rel, rel_point, x, y


def drag_to(a, b, x, y):
    a.set_pointer(x, y)
    a.run_script(b, "OnDragStart")
    a.run_script(b, "OnUpdate", 0.01)
    a.run_script(b, "OnDragStop")


def at(angle, radius=80):
    return (math.cos(math.radians(angle)) * radius, math.sin(math.radians(angle)) * radius)


# ═════════════════════════════ the library ═════════════════════════════════════════════════
def test_new_builds_a_minimap_button_with_the_clients_size_and_places_it_by_angle():
    """[RED] R15 (L1-37): a Button named by the caller, on the Minimap, 31 x 31, at the default
    angle 90 on a ring of radius 80 (a 140 wide Minimap)."""
    a = boot_lib()
    b = new_button(a)
    assert b is not None and b._kind == "Button"
    assert b.GetParent(b)._name == "Minimap"
    assert b.GetSize(b) == (31, 31)
    point, rel, rel_point, x, y = anchor(b)
    assert (point, rel._name, rel_point) == ("CENTER", "Minimap", "CENTER")
    assert x == pytest.approx(0, abs=1e-9) and y == pytest.approx(80)


def test_the_library_registers_under_its_major_at_minor_one():
    """[RED] R15: LibStub holds LibMinimapButton-1.0 at minor 1."""
    a = boot_lib()
    assert a.lib(MAJOR) is not None
    assert a.lib_minor(MAJOR) == 1


def test_clicking_calls_the_callback_once_and_hovering_shows_the_tooltip():
    """[RED] R15 (L1-37)."""
    a = boot_lib()
    b = new_button(a, tooltip="Tip")
    b.Click(b)
    assert int(a.g.TEST_CLICKS) == 1
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines()[0] == "Tip"


@pytest.mark.parametrize("cursor,angle", [((500, 600), 90), ((400, 500), 180), ((500, 400), 270),
                                          ((600, 500), 0), ((400, 400), 225)])
def test_dragging_saves_the_angle_about_the_minimap_centre(cursor, angle):
    """[RED] R15 (L1-32 / L1-37): the angle follows the cursor about the centre, in [0, 360),
    and is written through `getDB()` under `key` when the drag stops."""
    a = boot_lib()
    a.set_minimap(500, 500)
    b = new_button(a)
    drag_to(a, b, *cursor)
    saved = a.g.TEST_DB["minimapAngle"]
    assert 0 <= saved < 360 and saved == pytest.approx(angle, abs=1e-6)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(angle), abs=1e-6)


def test_a_drag_does_not_click():
    """[RED] R15 (L2-48): dragging is not a press."""
    a = boot_lib()
    a.set_minimap(500, 500)
    b = new_button(a)
    drag_to(a, b, 600, 500)
    assert int(a.g.TEST_CLICKS) == 0


@pytest.mark.parametrize("saved", ["abc", "nan", "bad-table"])
def test_a_missing_or_non_number_saved_angle_reads_as_the_default(saved):
    """[RED] R15 (L1-32 / L2-47): nil, a string and NaN all place the button at the default."""
    a = boot_lib()
    if saved == "abc":
        a.lua.execute('TEST_DB.minimapAngle = "abc"')
    elif saved == "nan":
        a.lua.execute("TEST_DB.minimapAngle = 0/0")
    else:
        a.lua.execute("TEST_DB.minimapAngle = {}")
    b = new_button(a, default=90)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(90), abs=1e-9)
    a.lua.execute("TEST_DB.minimapAngle = nil")
    b.Place(b)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(90), abs=1e-9)


def test_the_saved_table_is_read_lazily_so_late_saved_variables_place_the_button():
    """[RED] R15 (L2-48): `getDB()` answers nil while the file loads; once the saved variables
    arrive `Place()` reads the saved angle."""
    a = boot_lib()
    a.lua.execute("TEST_DB = nil")
    b = new_button(a, default=90)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(90), abs=1e-9)
    a.lua.execute("TEST_DB = { minimapAngle = 270 }")
    b.Place(b)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(270), abs=1e-9)


def test_the_ring_follows_the_minimap_width():
    """[RED] R15 (L2-51): a 200 wide Minimap puts the ring at radius 110."""
    a = boot_lib()
    a.set_minimap(500, 500, width=200)
    a.lua.execute("TEST_DB = { minimapAngle = 0 }")
    b = new_button(a)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx((110, 0), abs=1e-9)


def test_loading_the_library_twice_is_one_library_and_two_buttons_keep_their_own_angles():
    """[RED] R15 (L2-49 / L3-37): a second load is a no-op; two registrants keep separate saved
    tables."""
    a = boot_lib()
    a.lua.execute(f'LIB_BEFORE = LibStub("{MAJOR}")')
    a.load_extra_lua(LIB.read_text())
    assert a.lua.eval(f'rawequal(LIB_BEFORE, LibStub("{MAJOR}"))') is True
    assert a.lib_minor(MAJOR) == 1
    a.set_minimap(500, 500)
    a.lua.execute("TEST_DB2 = {}; function TEST_GETDB2() return TEST_DB2 end")
    one = new_button(a, "BtnOne", default=45)
    two = new_button(a, "BtnTwo", default=135, db="TEST_GETDB2")
    drag_to(a, one, 600, 500)
    assert a.g.TEST_DB["minimapAngle"] == pytest.approx(0, abs=1e-6)
    assert a.g.TEST_DB2["minimapAngle"] is None
    _p, _r, _rp, x, y = anchor(two)
    assert (x, y) == pytest.approx(at(135), abs=1e-9)


# ═════════════════════════════ Ironledger_Professions on it ═══════════════════════════════════════
def test_ironledger_professions_button_sits_at_200_degrees_by_default():
    """[RED] R15 (L1-32): `Ironledger_ProfessionsMinimapButton`, default angle 200."""
    a = boot_route()
    b = a.g.Ironledger_ProfessionsMinimapButton
    assert b.GetParent(b)._name == "Minimap" and b.GetSize(b) == (31, 31)
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(200), abs=1e-6)


def test_ironledger_professions_saved_angle_arrives_with_the_saved_variables():
    """[RED] R15 (L2-48 / L3-36): placed from `Ironledger_ProfessionsDB.minimapAngle` after
    ADDON_LOADED, not from the default at file load."""
    a = boot_route(saved_vars={"Ironledger_ProfessionsDB": {"minimapAngle": 90}})
    _p, _r, _rp, x, y = anchor(a.g.Ironledger_ProfessionsMinimapButton)
    assert (x, y) == pytest.approx(at(90), abs=1e-6)


def test_dragging_ironledger_professions_button_saves_account_wide_and_survives_a_reload():
    """[RED] R15 (L1-32 / L3-36): the angle lands under `Ironledger_ProfessionsDB.minimapAngle`, never
    under a character key and never in Ironledger_Walk's table."""
    a = boot_route()
    a.set_minimap(500, 500)
    b = a.g.Ironledger_ProfessionsMinimapButton
    drag_to(a, b, 600, 500)
    db = py(a.g.Ironledger_ProfessionsDB)
    assert db["minimapAngle"] == pytest.approx(0, abs=1e-6)
    assert GUID not in db.get("chars", {}) or "minimapAngle" not in db["chars"][GUID]
    a.reload()
    _p, _r, _rp, x, y = anchor(a.g.Ironledger_ProfessionsMinimapButton)
    assert (x, y) == pytest.approx(at(0), abs=1e-6)


# ═════════════════════════════ Ironledger_Walk on it (L1-38 / L2-50 / L3-38) ═══════════════════
def cw(**kw):
    return load_addon(client="forever", item_list=[100], ironledger_walk=True, **kw)


def test_ironledger_walk_loads_the_library_through_its_toc():
    """[RED] D6: Ironledger_Walk's toc lists the library, which exists, and the booted addon holds it."""
    toc = (ROOT / "addons" / "Ironledger_Walk" / "Ironledger_Walk.toc").read_text().splitlines()
    assert "Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua" in [ln.strip() for ln in toc]
    assert LIB.is_file()
    assert cw().lib(MAJOR) is not None


def test_ironledger_walk_keeps_no_placement_or_drag_code_of_its_own():
    """[RED] D6 / CLAUDE.md duplication rule: the hand-written placement and drag maths are gone
    from Ironledger_Walk.lua and the library does the work."""
    src = (ROOT / "addons" / "Ironledger_Walk" / "Ironledger_Walk.lua").read_text()
    assert "LibMinimapButton" in src
    for token in ("atan2", "GetCursorPosition", "math.cos", "math.sin", "math.deg", "math.rad"):
        assert token not in src, token
    lib = LIB.read_text()
    for token in ("GetCursorPosition", "math.cos", "math.sin"):
        assert token in lib, token


def test_ironledger_walks_button_keeps_its_name_default_angle_and_saved_key():
    """[GUARD] D6 (L3-38): `Ironledger_WalkMinimapButton`, 225 by default, `Ironledger_WalkDB.minimapAngle`,
    and a saved 315 honoured: the move changes none of it."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    _p, _r, _rp, x, y = anchor(b)
    assert (x, y) == pytest.approx(at(225), abs=1e-6)
    assert a.ironledger_walk_db()["minimapAngle"] == 225
    a = cw(saved_vars={"Ironledger_WalkDB": {"minimapAngle": 315}})
    _p, _r, _rp, x, y = anchor(a.g.Ironledger_WalkMinimapButton)
    assert (x, y) == pytest.approx(at(315), abs=1e-6)


def test_ironledger_walks_tooltip_and_click_are_unchanged():
    """[GUARD] D6: `Ironledger Walk` over `No walk running`, and a click toggles the window."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Ironledger Walk", "No walk running"]
    b.Click(b)
    assert a.g.Ironledger_WalkFrame.IsShown(a.g.Ironledger_WalkFrame) is True


def test_both_addons_share_one_library_with_independent_saved_angles():
    """[RED] D6 (L2-49 / L3-37): Ironledger_Walk and Ironledger_Professions booted together, one library,
    two buttons; dragging one leaves the other's angle alone and the defaults differ."""
    a = load_addon(client="forever", item_list=[100], ironledger_walk=True, ironledger_professions=True,
                   route_data=None)
    assert a.lib(MAJOR) is not None and a.lib_minor(MAJOR) == 1
    a.set_minimap(500, 500)
    cwb, prb = a.g.Ironledger_WalkMinimapButton, a.g.Ironledger_ProfessionsMinimapButton
    assert cwb is not None and prb is not None
    assert anchor(cwb)[3:] != anchor(prb)[3:]
    drag_to(a, prb, 600, 500)
    assert a.ironledger_walk_db()["minimapAngle"] == 225
    assert py(a.g.Ironledger_ProfessionsDB)["minimapAngle"] == pytest.approx(0, abs=1e-6)


# ═════════════════════════════ the 0629 look (R13: library stays minor 1) ══════════════════
def _look(a, name="TestBtn"):
    """The button's own textures by role, read through `texture_geometry`."""
    b = a.g[name]
    tex = [a.texture_geometry(t) for t in a.textures(b)]
    by_path = {}
    for t in tex:
        by_path.setdefault(t["path"], []).append(t)
    return b, tex, by_path


def test_the_button_is_made_from_the_clients_template_at_medium_strata_level_8():
    """[RED] D6 / 0629 (L2-M01): `CreateFrame("Button", name, Minimap, "MiniMapButtonTemplate")`,
    31 x 31, strata MEDIUM, frame level 8."""
    a = boot_lib()
    b = new_button(a)
    assert b._template == "MiniMapButtonTemplate"
    assert b.GetSize(b) == (31, 31)
    assert b._strata == "MEDIUM" and b._frameLevel == 8


def test_the_button_wears_the_tracking_ring_the_dark_disc_and_the_icon_at_the_0629_geometry():
    """[RED] 0629: ring `MiniMap-TrackingBorder` 54 x 54 TOPLEFT; disc `UI-Minimap-Background`
    20 x 20 CENTER (0, 1); the icon 20 x 20 CENTER (0, 1) with the caller's texture."""
    a = boot_lib()
    new_button(a)
    _b, _tex, by = _look(a)
    ring = by["Interface\\Minimap\\MiniMap-TrackingBorder"][0]
    disc = by["Interface\\Minimap\\UI-Minimap-Background"][0]
    icon = by["Interface\\Icons\\INV_Misc_Note_01"][0]
    assert (ring["w"], ring["h"], ring["point"]) == (54, 54, "TOPLEFT")
    for t in (disc, icon):
        assert (t["w"], t["h"], t["point"], t["x"], t["y"]) == (20, 20, "CENTER", 0, 1)


def test_the_icon_is_a_named_global_so_the_templates_press_nudge_moves_it():
    """[RED] The icon texture is `_G[name .. "Icon"]`; pressing and releasing the button runs the
    template's own OnMouseDown / OnMouseUp (the library overrides neither), nudging that icon."""
    a = boot_lib()
    b = new_button(a)
    icon = a.g["TestBtnIcon"]
    assert icon is not None and icon._texturePath == "Interface\\Icons\\INV_Misc_Note_01"
    a.run_script(b, "OnMouseDown")
    assert icon._nudged is True
    a.run_script(b, "OnMouseUp")
    assert icon._nudged is False


def test_the_button_highlights_with_the_zoom_button_glow():
    """[RED] 0629: `UI-Minimap-ZoomButton-Highlight`."""
    a = boot_lib()
    b = new_button(a)
    assert a.highlight_texture(b) == "Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight"


def test_two_buttons_get_their_own_icon_globals():
    """[RED] (L2-M02): `BtnOneIcon` and `BtnTwoIcon` are different textures; nudging one leaves
    the other still."""
    a = boot_lib()
    one, two = new_button(a, "BtnOne"), new_button(a, "BtnTwo")
    assert a.g["BtnOneIcon"] is not None and a.g["BtnTwoIcon"] is not None
    a.run_script(one, "OnMouseDown")
    assert a.g["BtnOneIcon"]._nudged is True and a.g["BtnTwoIcon"]._nudged is not True


def test_ironledger_walk_and_ironledger_professions_buttons_share_the_look():
    """[RED] (L2-M03): both addons' buttons are template buttons with a named icon and the ring,
    and each keeps its own name."""
    a = load_addon(client="forever", item_list=[100], ironledger_walk=True, ironledger_professions=True,
                   route_data=None)
    for name in ("Ironledger_WalkMinimapButton", "Ironledger_ProfessionsMinimapButton"):
        b = a.g[name]
        assert b._template == "MiniMapButtonTemplate"
        assert a.g[name + "Icon"] is not None
        assert "Interface\\Minimap\\MiniMap-TrackingBorder" in a.texture_paths(b)
