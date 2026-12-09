"""ADR 0555 -- Ironledger_Capture lists a character's setup gaps at login, Lua addon side (red
phase, ADR 0139).

Ratified interface (the red plan binds): a new addon file `SetupChecklist.lua`, listed in the
`.toc`, owns the global frame `Ironledger_CaptureSetupFrame` with `.Title` (text "Character
setup"), `.Lines` (the failing checks' lines joined by "\\n", in ADR D1 order) and
`.CloseButton` (since ADR 0630 the template's corner X, no text; it hides the frame). A `PLAYER_ENTERING_WORLD` whose
`isInitialLogin` or `isReloadingUi` is true queues a 6 s `C_Timer.After`; when it runs the eight
checks are read once and the frame is shown iff at least one fails. A PEW with both false queues
nothing and shows nothing. Nothing is written to SavedVariables.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today (the window does
not exist, so "never shown" holds vacuously) and must stay green once it lands.
"""
from __future__ import annotations

import pytest

from tests.talent_trait_support import CFG, LEGACY_CFG, stage_class
from tests.wow_addon_harness import load_addon

PRESETS = ["Modern", "Classic"]
SAVED = [{"layoutName": "Mine", "layoutType": 1, "systems": []}]
ACTIVE_SAVED = 3          # presets count first, so 3 is the first saved layout
LEGACY_IDS = ("LEGACY_TREE_PROFESSIONS_ID", "LEGACY_TREE_ADVENTURE_ID",
              "LEGACY_TREE_PROGRESSION_ID", "LEGACY_POINTS_TRAIT_CURRENCY_ID",
              "LEGACY_REWARD_TRACK_FACTION_ID")

L_SET = "No equipment set saved"
L_MACRO = "No macro saved for this character"
L_EDIT = "Edit Mode is on a preset layout"
L_CAMERA = "Max camera distance is not all the way out"
L_LOOT = "Auto loot is off"
L_METER = "Damage meter is off"
BULLET = "\u2022 "          # ADR 0557 D2: every listed line carries a leading bullet
ALL_EIGHT = [L_SET, L_MACRO, L_EDIT, "3 unspent talent points", "2 unspent Legacy points",
             L_CAMERA, L_LOOT, L_METER]


def _macro():
    return {"name": "m", "icon": 1, "body": "/x"}


def _talent_pool(a, quantity):
    a.set_group_currency(CFG, quantity=quantity)


def _legacy_pool(a, quantity):
    a.set_legacy_pool(LEGACY_CFG, quantity, 16, 0)


def _all_pass(saved_vars=None):
    """A booted Forever character whose eight checks all pass."""
    a = load_addon(client="forever", saved_vars=saved_vars)
    a.set_time(1000)
    a.create_equipment_set("Main")
    a.set_macros(account=[], character=[_macro()])
    a.set_edit_mode_presets(PRESETS)
    for name in PRESETS:
        a.set_edit_mode_preset_type(name, 0)
    a.set_edit_mode_layouts(ACTIVE_SAVED, SAVED)
    stage_class(a)
    _talent_pool(a, 0)
    a.set_legacy_constants()
    a.set_legacy_account()
    a.set_legacy_config(LEGACY_CFG)
    a.set_legacy_staged(LEGACY_CFG, False)
    _legacy_pool(a, 0)
    a.g.MOCK_SET_CVAR("autoLootDefault", "1")
    a.g.MOCK_SET_CVAR("damageMeterEnabled", "1")
    a.g.MOCK_SET_CVAR("cameraDistanceMaxZoomFactor", "2.0")
    return a


def _login(a, initial=True, reload=False):
    a.fire("PLAYER_ENTERING_WORLD", initial, reload)
    a.flush_timers()


def _sixes(a, initial, reload=False):
    """How many 6 s timers the PEW arms. The addon's own equipment-set settle (0359) already arms
    one on every PEW, so the checklist's is counted against that baseline, never as an absolute."""
    a.fire("PLAYER_ENTERING_WORLD", initial, reload)
    return a.pending_timer_delays().count(6)


def _frame(a):
    return a.g.Ironledger_CaptureSetupFrame


def _shown(a):
    f = _frame(a)
    return f is not None and bool(f.IsShown(f))


def _text(widget):
    return widget.GetText(widget)


def _lines(a):
    assert _shown(a), "the setup window was not shown"
    f = _frame(a)
    return _text(f.Lines).split("\n")


def _only(a, line):
    assert _lines(a) == [BULLET + line]


def test_every_check_passing_shows_no_window():
    """[GUARD] Nothing is shown when no check fails (vacuously true until the window exists)."""
    a = _all_pass()
    _login(a)
    assert not _shown(a)


def test_no_equipment_set_is_listed():
    """[RED] Zero saved equipment sets lists the equipment line."""
    a = _all_pass()
    a.delete_equipment_set(0)
    _login(a)
    _only(a, L_SET)


def test_account_macros_do_not_count_as_this_characters_macro():
    """[RED] 3 account macros and 0 character macros still fails the macro check."""
    a = _all_pass()
    a.set_macros(account=[_macro(), _macro(), _macro()], character=[])
    _login(a)
    _only(a, L_MACRO)


def test_preset_edit_mode_layout_is_listed():
    """[RED] An active index inside the preset roster fails the Edit Mode check."""
    a = _all_pass()
    a.set_edit_mode_layouts(1, SAVED)
    _login(a)
    _only(a, L_EDIT)


def test_active_index_naming_no_saved_layout_is_listed():
    """[RED] An active index past the saved layouts names no layout, so it counts as preset."""
    a = _all_pass()
    a.set_edit_mode_layouts(9, SAVED)
    _login(a)
    _only(a, L_EDIT)


@pytest.mark.parametrize("layout_type", [1, 2])
def test_account_or_character_layout_passes_the_edit_mode_check(layout_type):
    """[GUARD] An account (1) or character (2) layout active lists no Edit Mode line."""
    a = _all_pass()
    a.set_edit_mode_layouts(ACTIVE_SAVED, [{"layoutName": "Mine", "layoutType": layout_type,
                                            "systems": []}])
    _login(a)
    assert not _shown(a)


def test_character_layout_active_with_another_gap_lists_only_the_other_gap():
    """[RED] A character layout passes while a real gap (auto loot) is listed alone."""
    a = _all_pass()
    a.set_edit_mode_layouts(ACTIVE_SAVED, [{"layoutName": "Mine", "layoutType": 2, "systems": []}])
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _login(a)
    _only(a, L_LOOT)


@pytest.mark.parametrize("quantity,line", [(3, "3 unspent talent points"),
                                           (1, "1 unspent talent point")])
def test_unspent_class_talent_points_are_listed_with_plural(quantity, line):
    """[RED] The class pool above 0 lists its count; 1 is singular."""
    a = _all_pass()
    _talent_pool(a, quantity)
    _login(a)
    _only(a, line)


@pytest.mark.parametrize("quantity,line", [(2, "2 unspent Legacy points"),
                                           (1, "1 unspent Legacy point")])
def test_unspent_legacy_points_are_listed_with_plural(quantity, line):
    """[RED] The Legacy pool above 0 lists its count; 1 is singular."""
    a = _all_pass()
    _legacy_pool(a, quantity)
    _login(a)
    _only(a, line)


def test_camera_below_maximum_is_listed():
    """[RED] 1.9 is not all the way out."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("cameraDistanceMaxZoomFactor", "1.9")
    _login(a)
    _only(a, L_CAMERA)


@pytest.mark.parametrize("value", ["2", "2.0", "2.6"])
def test_camera_at_or_above_two_passes(value):
    """[GUARD] 2, 2.0 and 2.6 (>= 2.0) list nothing."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("cameraDistanceMaxZoomFactor", value)
    _login(a)
    assert not _shown(a)


def test_auto_loot_off_is_listed():
    """[RED] autoLootDefault "0" lists the auto loot line."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _login(a)
    _only(a, L_LOOT)


def test_damage_meter_off_is_listed():
    """[RED] damageMeterEnabled "0" lists the damage meter line."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("damageMeterEnabled", "0")
    _login(a)
    _only(a, L_METER)


def _break_everything(a):
    a.delete_equipment_set(0)
    a.set_macros(account=[_macro()], character=[])
    a.set_edit_mode_layouts(1, SAVED)
    _talent_pool(a, 3)
    _legacy_pool(a, 2)
    a.g.MOCK_SET_CVAR("cameraDistanceMaxZoomFactor", "1.9")
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    a.g.MOCK_SET_CVAR("damageMeterEnabled", "0")


def test_all_eight_lines_in_adr_order_under_the_title():
    """[RED] Every check failing lists all eight lines in D1 order, joined by newlines."""
    a = _all_pass()
    _break_everything(a)
    _login(a)
    f = _frame(a)
    assert _text(f.Lines) == "\n".join(BULLET + x for x in ALL_EIGHT)
    assert _text(f.Title) == "Character setup"


def _absent_equipment(a):
    a.delete_equipment_set(0)
    a.g.C_EquipmentSet = None


def _absent_edit_mode(a):
    a.set_edit_mode_layouts(1, SAVED)
    a.set_edit_mode_api_absent(True)


def _absent_talents(a):
    a.set_group_currency(CFG, mode="error", quantity=3)


def _absent_legacy(a):
    _legacy_pool(a, 2)
    a.set_legacy_constants(**{k: None for k in LEGACY_IDS})


def _absent_cvars(a):
    for name in ("autoLootDefault", "damageMeterEnabled", "cameraDistanceMaxZoomFactor"):
        a.g.MOCK_SET_CVAR(name, None)


def _absent_macros(a):
    a.set_macros(account=[], character=[])
    a.set_macro_api_error(True)


def _control_loot(a):
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    return [L_LOOT]


def _control_set(a):
    a.delete_equipment_set(0)
    return [L_SET]


@pytest.mark.parametrize("absent,control", [
    (_absent_equipment, _control_loot), (_absent_edit_mode, _control_loot),
    (_absent_talents, _control_loot), (_absent_legacy, _control_loot),
    (_absent_macros, _control_loot), (_absent_cvars, _control_set)],
    ids=lambda f: f.__name__)
def test_a_check_whose_client_call_is_absent_lists_nothing(absent, control):
    """[RED] An absent or erroring API (or an unset CVar) is not run and lists nothing, while a
    positive-control gap beside it is listed alone (so the window demonstrably works), with no
    Lua error."""
    a = _all_pass()
    absent(a)
    expected = control(a)
    _login(a)
    assert _lines(a) == [BULLET + x for x in expected]


def test_a_reload_shows_the_window():
    """[RED] isReloadingUi alone triggers the check (one extra 6 s timer, then the window)."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    assert _sixes(_all_pass(), False, True) == _sixes(_all_pass(), False) + 1
    _login(a, initial=False, reload=True)
    _only(a, L_LOOT)


def test_a_zone_change_queues_nothing_and_shows_nothing():
    """[GUARD] Both flags false: no 6 s timer is queued and the window stays unshown."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    baseline = _sixes(_all_pass(), False)
    assert _sixes(a, False) == baseline
    a.flush_timers()
    assert not _shown(a)


def test_the_same_gap_on_login_is_shown():
    """[RED] Sibling of the zone-change guard: the identical gap on an initial login is shown."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _login(a, initial=True, reload=False)
    _only(a, L_LOOT)


def test_the_window_waits_for_the_six_second_settle():
    """[RED] Not shown right after the event; a 6 s timer is queued; shown once it runs."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    baseline = _sixes(_all_pass(), False)
    assert _sixes(a, True) == baseline + 1
    assert not _shown(a)
    a.flush_timers()
    assert _shown(a)


def test_the_corner_close_hides_the_window():
    """[RED] ADR 0630 D3: the template's corner CloseButton hides the frame."""
    a = _all_pass()
    a.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _login(a)
    f = _frame(a)
    assert _shown(a)
    f.CloseButton.Click(f.CloseButton)
    assert not _shown(a)


def test_the_window_is_a_snapshot_that_does_not_update_when_open():
    """[RED] Fixing the gap while the window is open leaves its lines unchanged."""
    a = _all_pass()
    a.delete_equipment_set(0)
    _login(a)
    assert _lines(a) == [BULLET + L_SET]
    a.create_equipment_set("Fixed")        # fires EQUIPMENT_SETS_CHANGED
    a.flush_timers()
    assert _lines(a) == [BULLET + L_SET]


def test_no_em_dash_and_no_adr_in_the_copy():
    """[RED] The title and every line are free of an em dash and of an internal doc ref."""
    a = _all_pass()
    _break_everything(a)
    _login(a)
    f = _frame(a)
    copy = _text(f.Title) + "\n" + _text(f.Lines)
    assert "ADR" not in copy
    assert "—" not in copy


def _keys(node, prefix=""):
    if not isinstance(node, dict):
        return {prefix}
    out = {prefix}
    for k, v in node.items():
        out |= _keys(v, f"{prefix}/{k}")
    return out


def test_the_checklist_writes_nothing_to_saved_variables():
    """[RED] A run whose window is shown with a gap stores the same SavedVariables keys as a
    run with none, and no setup/checklist key."""
    clean = _all_pass()
    _login(clean)
    gappy = _all_pass()
    gappy.g.MOCK_SET_CVAR("autoLootDefault", "0")
    _login(gappy)
    _only(gappy, L_LOOT)
    assert _keys(gappy.db()) == _keys(clean.db())
    text = gappy.saved_variables_text().lower()
    assert "setup" not in text and "checklist" not in text
