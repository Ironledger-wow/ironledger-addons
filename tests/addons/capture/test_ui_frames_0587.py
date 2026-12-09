"""RED/GUARD specs for ADR 0587 D4/D5 on the addon side: ``uiframes.systems``, the Edit Mode
registry walk, written on every settle pass and on the PLAYER_LOGOUT geometry pass.

Ratified shape (``Ironledger_CaptureDB.chars[k].uiframes.systems``): a Lua array in
``EditModeManagerFrame.registeredSystemFrames`` order; each entry ``{system, systemIndex (key
absent when nil), name (absent when GetSystemName raises/answers nil/answers ""), shown, scale,
rect={l,b,w,h} (absent when GetRect answers nothing)}``; the target unit frame is followed by one
``part="totFrame"`` entry for its ``totFrame`` child (no name). The name read is pcall-guarded on
its own; every other read is inside one whole-walk pcall (any raise omits the whole list, never a
partial one). An absent registry omits the key; an empty registry is ``systems = {}``.

Tags: [RED] fails today because the feature is missing, [GUARD] passes today and must stay green.
Lens origin in brackets (L1 contract, L2 adversarial, L3 stateful). Process: ADRs 0089/0139.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, Addon, load_addon

EM = Addon.EDIT_MODE_SYSTEM
UF = Addon.EDIT_MODE_UNIT_FRAME_INDEX


def _booted():
    """A booted addon with one bar, one button and one occupied slot, so a pass writes."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (700.0, 20.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    return a


def _systems(a):
    got = a.ui_frame_systems()
    assert got is not None, "uiframes.systems was not written"
    return got


def _capture(a):
    a.actionbar_slot_changed()
    a.flush_timers()


def _frame(system, index=None, name="F", shown=True, rect=(1.0, 2.0, 3.0, 4.0), **kw):
    return {"system": system, "system_index": index, "name": name, "shown": shown,
            "rect": rect, **kw}


def _entry(system, index=None, name="F", shown=True, rect=(1.0, 2.0, 3.0, 4.0), scale=1.0,
           part=None):
    e = {"system": system, "shown": shown, "scale": scale}
    if index is not None:
        e["systemIndex"] = index
    if name is not None:
        e["name"] = name
    if part is not None:
        e["part"] = part
    if rect is not None:
        e["rect"] = list(rect)
    return e


# ── D4: the walk's shape ═════════════════════════════════════════════════════
def test_systems_is_an_ordered_array_of_entries_with_exact_fields():
    """[RED] [L1/L2/L3] Every registered frame, in registry order (never sorted by system id),
    with system, systemIndex only when set, name, shown, scale and the raw rect; the action bar
    system (0) is recorded; no entry carries a ``part`` key."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, "Minimap", True, (1900.0, 1300.0, 200.0, 200.0)),
        _frame(EM["ChatFrame"], None, "Chat", True, (10.0, 20.0, 430.0, 120.0)),
        _frame(EM["DamageMeter"], 1, "Damage Meter", False, (1700.0, 40.0, 300.0, 200.0)),
        _frame(EM["ActionBar"], 1, "Main Action Bar", True, (660.5, 20.0, 500.0, 40.0)),
    ])
    a.login()
    a.flush_timers()
    assert _systems(a) == [
        _entry(EM["Minimap"], None, "Minimap", True, (1900.0, 1300.0, 200.0, 200.0)),
        _entry(EM["ChatFrame"], None, "Chat", True, (10.0, 20.0, 430.0, 120.0)),
        _entry(EM["DamageMeter"], 1, "Damage Meter", False, (1700.0, 40.0, 300.0, 200.0)),
        _entry(EM["ActionBar"], 1, "Main Action Bar", True, (660.5, 20.0, 500.0, 40.0)),
    ]
    for e in _systems(a):
        assert "part" not in e
    assert "systemIndex" not in _systems(a)[0]


def test_each_entry_records_its_own_effective_scale():
    """[RED] [ruling] ``scale`` is the frame's ``GetEffectiveScale()``, per entry and for the
    totFrame child, never a shared or computed value."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, "Minimap", scale=0.8),
        _frame(EM["UnitFrame"], UF["Target"], "Target Frame", scale=1.25,
               tot={"shown": True, "rect": (5.0, 6.0, 7.0, 8.0), "scale": 0.5}),
    ])
    _capture(a)
    got = _systems(a)
    assert [e["scale"] for e in got] == [0.8, 1.25, 0.5]
    assert got[2]["part"] == "totFrame"


def test_a_hidden_frame_is_recorded_with_shown_false_not_skipped():
    """[RED] [L2] A hidden frame stays in the list with ``shown = false`` and its rect."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["ObjectiveTracker"], None, "Objective Tracker", False, (10.0, 10.0, 50.0, 50.0))])
    _capture(a)
    assert _systems(a) == [
        _entry(EM["ObjectiveTracker"], None, "Objective Tracker", False, (10.0, 10.0, 50.0, 50.0))]


def test_a_frame_whose_getrect_answers_nothing_has_no_rect_key():
    """[RED] [L1/L2/L3] ``GetRect`` answering nothing keeps the entry without ``rect``."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, "Minimap", True, None),
        _frame(EM["CastBar"], None, "Cast Bar", True, (1.0, 2.0, 3.0, 4.0))])
    _capture(a)
    got = _systems(a)
    assert got == [_entry(EM["Minimap"], None, "Minimap", True, None),
                   _entry(EM["CastBar"], None, "Cast Bar", True, (1.0, 2.0, 3.0, 4.0))]
    assert "rect" not in got[0]


def test_name_is_absent_when_the_name_read_raises_answers_nil_or_empty_but_the_entry_stays():
    """[RED] [L1/L2/L3] The name read is guarded ON ITS OWN: a raise (or nil, or "") loses only
    the ``name``; shown, scale and rect survive and the whole list is kept."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, None),
        _frame(EM["CastBar"], None, "Cast Bar"),
        _frame(EM["ChatFrame"], None, ""),
    ])
    a.set_edit_mode_system_fault(2, "GetSystemName")
    _capture(a)
    got = _systems(a)
    assert got == [_entry(EM["Minimap"], None, None), _entry(EM["CastBar"], None, None),
                   _entry(EM["ChatFrame"], None, None)]
    assert all("name" not in e for e in got)


def test_duplicate_system_pairs_are_both_recorded_in_order():
    """[RED] [L2] Two frames sharing (system, systemIndex) are two entries, in array order."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["ChatFrame"], None, "A", rect=(1.0, 1.0, 1.0, 1.0)),
                             _frame(EM["ChatFrame"], None, "B", rect=(2.0, 2.0, 2.0, 2.0))])
    _capture(a)
    assert [e["name"] for e in _systems(a)] == ["A", "B"]


# ── D4: the target frame's totFrame child ════════════════════════════════════
def test_target_frame_is_followed_by_one_totframe_entry_with_no_name():
    """[RED] [L1/L2/L3] The target unit frame is followed by exactly one totFrame entry (target's
    system and systemIndex, ``part = "totFrame"``, no name); the focus frame's own totFrame, the
    player and the pet get nothing; the entry sits right after its parent."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["UnitFrame"], UF["Player"], "Player Frame", rect=(500.0, 700.0, 190.0, 70.0)),
        _frame(EM["UnitFrame"], UF["Target"], "Target Frame", rect=(900.0, 700.0, 190.0, 70.0),
               tot={"shown": True, "rect": (1100.0, 690.0, 100.0, 40.0)}),
        _frame(EM["UnitFrame"], UF["Focus"], "Focus Frame", rect=(300.0, 500.0, 190.0, 70.0),
               tot={"shown": True, "rect": (260.0, 500.0, 100.0, 40.0)}),
        _frame(EM["UnitFrame"], UF["Pet"], "Pet Frame", False, (400.0, 600.0, 100.0, 40.0)),
        _frame(EM["CastBar"], None, "Cast Bar", rect=(5.0, 5.0, 5.0, 5.0)),
    ])
    _capture(a)
    got = _systems(a)
    assert got == [
        _entry(EM["UnitFrame"], UF["Player"], "Player Frame", rect=(500.0, 700.0, 190.0, 70.0)),
        _entry(EM["UnitFrame"], UF["Target"], "Target Frame", rect=(900.0, 700.0, 190.0, 70.0)),
        _entry(EM["UnitFrame"], UF["Target"], None, True, (1100.0, 690.0, 100.0, 40.0),
               part="totFrame"),
        _entry(EM["UnitFrame"], UF["Focus"], "Focus Frame", rect=(300.0, 500.0, 190.0, 70.0)),
        _entry(EM["UnitFrame"], UF["Pet"], "Pet Frame", False, (400.0, 600.0, 100.0, 40.0)),
        _entry(EM["CastBar"], None, "Cast Bar", rect=(5.0, 5.0, 5.0, 5.0)),
    ]
    assert "name" not in got[2] and "part" not in got[1]


def test_totframe_rule_keys_on_the_pair_not_the_index_alone():
    """[RED] [L1] A frame whose systemIndex equals the target index but whose system is not the
    unit frame gets no child entry."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["ActionBar"], UF["Target"], "Action Bar 2", rect=(10.0, 10.0, 300.0, 40.0),
               tot={"shown": True, "rect": (1.0, 1.0, 2.0, 2.0)})])
    _capture(a)
    assert _systems(a) == [
        _entry(EM["ActionBar"], UF["Target"], "Action Bar 2", rect=(10.0, 10.0, 300.0, 40.0))]


def test_target_without_a_totframe_child_gets_no_extra_entry():
    """[RED] [L1/L2/L3] The child entry exists only when the child does; other unit frames
    (player, pet, and one with a nil systemIndex) carrying a decoy child get none either."""
    a = _booted()
    decoy = {"shown": True, "rect": (1.0, 1.0, 1.0, 1.0)}
    a.set_edit_mode_systems([
        _frame(EM["UnitFrame"], UF["Player"], "P", tot=decoy),
        _frame(EM["UnitFrame"], UF["Target"], "T"),
        _frame(EM["UnitFrame"], UF["Pet"], "Pe", tot=decoy),
        _frame(EM["UnitFrame"], None, "Nil", tot=decoy),
    ])
    _capture(a)
    got = _systems(a)
    assert len(got) == 4
    assert all("part" not in e for e in got)


def test_a_hidden_totframe_is_still_recorded_with_shown_false():
    """[RED] [L1] A hidden child is recorded, ``shown = false``."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["UnitFrame"], UF["Target"], "Target Frame", False, (400.0, 700.0, 200.0, 80.0),
               tot={"shown": False, "rect": (1100.0, 690.0, 100.0, 40.0)})])
    _capture(a)
    got = _systems(a)
    assert got[0]["shown"] is False
    assert got[1] == _entry(EM["UnitFrame"], UF["Target"], None, False, (1100.0, 690.0, 100.0, 40.0),
                            part="totFrame")


def test_a_totframe_whose_getrect_answers_nothing_has_no_rect():
    """[RED] [L2/L3] A child with no rect is recorded without ``rect``."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["UnitFrame"], UF["Target"], "Target Frame",
               tot={"shown": True, "rect": None})])
    _capture(a)
    assert _systems(a)[1] == _entry(EM["UnitFrame"], UF["Target"], None, True, None,
                                              part="totFrame")


@pytest.mark.parametrize("how", ["indices_enum_absent", "target_member_absent",
                                 "unit_frame_system_absent"])
def test_a_missing_unit_frame_enum_degrades_without_omitting_the_list(how):
    """[RED] [L1/L2/L3 + ruling] With ``Enum.EditModeUnitFrameSystemIndices`` (or its Target
    member, or ``Enum.EditModeSystem.UnitFrame``) absent no child entry is emitted and the list is
    otherwise kept; a nil target index never matches a frame with a nil systemIndex."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["UnitFrame"], UF["Target"], "Target Frame",
               tot={"shown": True, "rect": (9.0, 9.0, 9.0, 9.0)}),
        _frame(EM["UnitFrame"], None, "No Index", tot={"shown": True, "rect": (8.0, 8.0, 8.0, 8.0)}),
        _frame(EM["ChatFrame"], None, "Chat"),
    ])
    if how == "indices_enum_absent":
        a.drop_unit_frame_indices()
    elif how == "target_member_absent":
        a.lua.execute("Enum.EditModeUnitFrameSystemIndices.Target = nil")
    else:
        a.lua.execute("Enum.EditModeSystem.UnitFrame = nil")
    _capture(a)
    got = _systems(a)
    assert got is not None and len(got) == 3
    assert all("part" not in e for e in got)
    assert [e.get("name") for e in got] == ["Target Frame", "No Index", "Chat"]


# ── D4: the whole-walk pcall ═════════════════════════════════════════════════
def test_an_empty_registry_is_present_and_empty():
    """[RED] [L1/L2] ``registeredSystemFrames = {}`` records ``systems = {}``, not an absent key."""
    a = _booted()
    a.set_edit_mode_systems([])
    _capture(a)
    assert _systems(a) == []


@pytest.mark.parametrize("how", ["manager_absent", "registry_absent"])
def test_systems_key_is_omitted_when_the_manager_or_registry_is_absent(how):
    """[GUARD] [L1/L2] No ``EditModeManagerFrame`` (or no ``registeredSystemFrames``) omits the
    key; the rest of uiframes (screen, bars, buttons) and the slot capture are unaffected.
    Passes today because nothing writes the key; must stay green."""
    a = _booted()
    if how == "manager_absent":
        a.set_edit_mode_systems(None)
    else:
        a.set_edit_mode_registry_absent()
    _capture(a)
    uf = a.ui_frames()
    assert "systems" not in uf and a.ui_frame_systems() is None
    assert uf["bars"] and uf["buttons"] and uf["screen"]
    assert a.action_bars()["slots"][1]["name"] == "Fireball"


@pytest.mark.parametrize("method", ["IsShown", "GetRect", "GetEffectiveScale"])
@pytest.mark.parametrize("position", [1, 2, 3])
def test_one_raising_read_omits_the_whole_list_never_partial(method, position):
    """[GUARD] [L1/L2/L3] A raise in any non-name read (first, middle or last frame) omits the
    whole ``systems`` key: never a 1- or 2-entry list. The rest of uiframes and the action-bar
    slots are unaffected. Passes today (nothing writes the key); must stay green."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M"), _frame(EM["CastBar"], None, "C"),
                             _frame(EM["ChatFrame"], None, "H")])
    a.set_edit_mode_system_fault(position, method)
    _capture(a)
    assert a.ui_frame_systems() is None
    uf = a.ui_frames()
    assert uf["screen"] and uf["bars"] and uf["buttons"][1]
    assert a.action_bars()["slots"][1]["name"] == "Fireball"


@pytest.mark.parametrize("method", ["IsShown", "GetRect", "GetEffectiveScale"])
def test_a_raising_totframe_read_omits_the_whole_list(method):
    """[GUARD] [L2/L3] The child's reads are inside the same whole-walk pcall. Passes today
    (nothing writes the key); must stay green."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, "M"),
        _frame(EM["UnitFrame"], UF["Target"], "T", tot={"shown": True, "rect": (1.0, 1.0, 1.0, 1.0)}),
    ])
    a.set_edit_mode_system_fault(2, method, child=True)
    _capture(a)
    assert a.ui_frame_systems() is None
    assert a.ui_frames()["buttons"][1]


def test_a_raising_name_read_does_not_omit_the_list():
    """[RED] [ruling] The mirror of the whole-walk rule: a name raise loses only that name."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M"), _frame(EM["CastBar"], None, "C")])
    a.set_edit_mode_system_fault(1, "GetSystemName")
    _capture(a)
    got = _systems(a)
    assert got is not None and len(got) == 2
    assert "name" not in got[0] and got[1]["name"] == "C"


def test_a_frame_missing_its_methods_omits_the_list_without_a_lua_error():
    """[GUARD] [L2] A registered table with no IsShown/GetRect/GetEffectiveScale omits the whole
    list and raises nothing. Passes today (nothing writes the key); must stay green."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M", bare=True)])
    _capture(a)
    assert a.ui_frame_systems() is None
    assert a.ui_frames()["buttons"][1]
    assert a.action_bars()["slots"][1]["name"] == "Fireball"


# ── D5: when the walk is written ═════════════════════════════════════════════
def test_systems_share_the_uiframes_ts_with_the_actionbars_on_a_settle_pass():
    """[RED] [L1/L3] ``systems`` is written with the uiframes ``ts`` (= the actionbars ts); the
    screen, bars and buttons keys are still present."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "Minimap")])
    a.set_time(1_000_000)
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf["ts"] == a.action_bars()["ts"] == 1_000_000
    assert "systems" in uf
    assert uf["screen"] and uf["bars"] and uf["buttons"]


def test_three_triggers_inside_the_debounce_walk_each_frame_once():
    """[RED] [L2/L3] Three slot-changed triggers settle into one pass: each registered frame (and
    the target's child) is read once per read kind, and the pass stays consistent with the
    actionbars ts."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, "Minimap"),
        _frame(EM["UnitFrame"], UF["Target"], "Target",
               tot={"shown": True, "rect": (1.0, 1.0, 1.0, 1.0)}),
    ])
    a.login()
    a.flush_timers()
    a.reset_edit_mode_read_counts()
    for _ in range(3):
        a.actionbar_slot_changed()
    a.flush_timers()
    counts = a.edit_mode_read_counts()
    for key in ((EM["Minimap"], None), (EM["UnitFrame"], UF["Target"]),
                (EM["UnitFrame"], UF["Target"], "totFrame")):
        assert key in counts, key
        assert counts[key]["IsShown"] == 1 and counts[key]["GetRect"] == 1, key
    assert a.ui_frames()["ts"] == a.action_bars()["ts"]


def test_a_later_pass_with_fewer_frames_replaces_rather_than_appends():
    """[RED] [L3] uiframes is rewritten whole each pass: the new list is the whole list."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M"), _frame(EM["CastBar"], None, "C"),
                             _frame(EM["ChatFrame"], None, "H")])
    a.login()
    a.flush_timers()
    assert len(_systems(a)) == 3
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M")])
    _capture(a)
    got = _systems(a)
    assert len(got) == 1 and got[0]["system"] == EM["Minimap"]


def test_a_later_pass_without_the_registry_drops_the_stale_systems_key():
    """[RED] [L1/L2] A pass that cannot walk OMITS the key: the previous list is never carried
    forward, and ``ts`` advances. (Red today only because the first pass records no list to
    drop.)"""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M"), _frame(EM["CastBar"], None, "C")])
    a.set_time(1_000_000)
    a.login()
    a.flush_timers()
    assert len(_systems(a)) == 2
    a.set_edit_mode_systems(None)
    a.set_time(1_000_100)
    _capture(a)
    assert a.ui_frame_systems() is None
    assert a.ui_frames()["ts"] == 1_000_100


def test_repeated_identical_passes_produce_identical_systems():
    """[RED] [L3] A second pass over an unchanged world yields the same list (no duplicated
    totFrame entry, no growth)."""
    a = _booted()
    a.set_edit_mode_systems([
        _frame(EM["Minimap"], None, "M"),
        _frame(EM["UnitFrame"], UF["Target"], "T",
               tot={"shown": True, "rect": (1.0, 2.0, 3.0, 4.0)})])
    _capture(a)
    first = _systems(a)
    _capture(a)
    assert first and _systems(a) == first
    assert len(first) == 3


# ── D5: the logout geometry pass ═════════════════════════════════════════════
def test_logout_pass_rewalks_the_systems_geometry():
    """[RED] [L1/L2/L3] The PLAYER_LOGOUT geometry pass re-walks the registry: a frame moved
    since the last settle is recorded where it is now, with the logout ts on uiframes and
    actionbars alike."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "Minimap", True,
                                    (1900.0, 1300.0, 200.0, 200.0))])
    a.set_time(1_000_000)
    a.login()
    a.flush_timers()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "Minimap", False,
                                    (1800.0, 1200.0, 210.0, 210.0))])
    a.clear_action(1)
    a.set_time(1_000_050)
    a.logout()
    got = _systems(a)
    assert got[0]["rect"] == [1800.0, 1200.0, 210.0, 210.0] and got[0]["shown"] is False
    assert a.ui_frames()["ts"] == a.action_bars()["ts"] == 1_000_050


def test_logout_without_saved_actionbars_still_writes_the_systems():
    """[RED] [L1/L3] With no contents ever saved, the logout pass still writes the walk (and no
    ``actionbars`` section appears)."""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["ChatFrame"], None, "Chat")])
    a.logout()
    got = _systems(a)
    assert got is not None and len(got) == 1
    assert "actionbars" not in a.char()


def test_logout_with_the_registry_gone_omits_the_key_but_rewrites_geometry():
    """[RED] [L2/L3] The old list is never kept at logout either; the geometry (bars) is still
    rewritten. (Red today only because the first pass records no list to drop.)"""
    a = _booted()
    a.set_edit_mode_systems([_frame(EM["Minimap"], None, "M"), _frame(EM["CastBar"], None, "C")])
    a.login()
    a.flush_timers()
    assert len(_systems(a)) == 2
    a.set_edit_mode_systems(None)
    a.logout()
    assert a.ui_frame_systems() is None
    assert a.ui_frames()["bars"]


# ── the addon still boots ════════════════════════════════════════════════════
def test_schema_version_is_128_and_the_addon_still_boots():
    """[RED] [L1/L3] ``SCHEMA_VERSION == 128`` and the chunk compiles under the Lua 5.1
    200-local ceiling (``load_addon`` returning proves it)."""
    a = load_addon()
    a.login()
    a.flush_timers()
    assert SCHEMA_VERSION >= 128
    assert a.db()["v"] >= 128
