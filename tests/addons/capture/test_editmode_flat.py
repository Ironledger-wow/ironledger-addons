"""Host-side RED/GUARD specs for ADR 0334 D4/D5/D6 — Edit Mode is read in the FLAT
shape both measured clients actually answer, and gets a real per-system capture.

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on `["editmode"]`. RED-PHASE (ADR 0089/0139): at
authoring time the addon still reads the RETIRED nested `raw.layoutInfo` shape
(`snapshotEditMode`), which no client has ever been measured to answer — so against
the harness's now-FLAT `C_EditMode.GetLayouts()` mock (this same red-phase pass,
harness addition 1) the addon captures NOTHING at all (`a.edit_mode()` stays `None`)
for every scenario below, which is exactly ADR 0334's Context finding ("Edit Mode has
never produced a row, on any client"). `[GUARD]`-tagged tests pin behavior that is
ALREADY true today.

Ratified emitted shape (binding, from the red plan's "Lua: Edit Mode" section)::

    { ts, activeLayout = <number>,
      presetCount = <number>,              -- KEY ABSENT when the preset manager is
                                            -- absent or errors
      activePreset = { name = <string>, type = <number|nil> },  -- ONLY when
                                            -- presetCount is known AND
                                            -- activeLayout <= presetCount
      layouts = { [i] = { name = <layoutName>, type = <layoutType raw int>,
                          systems = { [j] = { system = <int>,
                                              systemIndex = <int|nil>,
                                              systemName = <string|nil>,
                                              isInDefaultPosition = <bool> } } } } }

`anchorInfo`/`settings` are NEVER emitted, whatever the client returns. `systemName`
is a reverse lookup of `system` in `Enum.EditModeSystem` at capture time, display
text only; an id the enum lacks -> key absent, no error. `SCHEMA_VERSION` 59 -> 60.

D6 edge case (this file's own reasoning, not directly stated in the ADR text):
presets are 1-indexed (positions 1..presetCount), so `activeLayout=0` never indexes a
REAL preset even though `0 <= presetCount` may be arithmetically true for
`presetCount=0` — `activePreset` must stay absent rather than fabricate an identity
for a non-existent index (see `test_editmode_zero_layouts_flat_table_present_still_writes_section`).
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


# ═══════════════════════════════════════════════════════════════════════════════
# D4 — the flat shape itself (no layoutInfo wrapper)
# ═══════════════════════════════════════════════════════════════════════════════
def test_editmode_flat_shape_read_no_layoutinfo_wrapper():
    """[RED] D4 core: GetLayouts() answering the FLAT `{layouts, activeLayout}`
    shape (no `layoutInfo` wrapper) is read correctly — the direct fix for the bug
    that made `character_editmode_system` hold zero rows on every game."""
    a = load_addon()
    a.set_edit_mode_presets(["Modern", "Classic"])
    a.set_edit_mode_layouts(3, [{"layoutName": "My Default", "layoutType": 1, "systems": []}])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["activeLayout"] == 3
    assert em["layouts"][0]["name"] == "My Default"
    assert em["layouts"][0]["type"] == 1


def test_editmode_omitted_when_flat_table_missing_layouts_key():
    """[GUARD, reported: not RED] Adversarial/malformed boundary: C_EditMode
    exists and GetLayouts() returns SOME table, but it lacks a usable `layouts`
    field entirely (upstream shape drift, or the OLD nested shape somehow still
    arriving) — the section is omitted, never partially written. Mirrors the ADR's
    own honor-API posture: a shape the addon doesn't recognize degrades to 'nothing
    captured', never a table with garbage/partial content. PASSES today (and stays
    true after green-phase): the addon captures nothing for THIS shape either way
    — today because it still reads the retired nested `raw.layoutInfo` field (which
    is absent regardless), and after D4 lands because the addon will then correctly
    recognize a genuinely-missing `layouts` key and omit the section on purpose."""
    a = load_addon()
    a.set_edit_mode_layouts_key_missing(active_layout=3)
    a.login()
    a.flush_timers()
    assert a.edit_mode() is None


def test_editmode_zero_layouts_flat_table_present_still_writes_section():
    """[RED] Adversarial empty-but-valid boundary: C_EditMode answers the flat
    shape successfully but with a genuinely EMPTY `layouts` array — the section IS
    still written (not omitted), distinguishing 'legitimately nothing saved' from
    'API absent/errored'. `activePreset` stays absent: `activeLayout=0` never
    indexes a real (1-based) preset even with `presetCount=0`."""
    a = load_addon()
    a.set_edit_mode_presets([])
    a.set_edit_mode_layouts(0, [])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert set(em.keys()) == {"ts", "activeLayout", "presetCount", "layouts"}
    assert em["activeLayout"] == 0
    assert em["presetCount"] == 0
    assert em["layouts"] == []


def test_editmode_forever_measured_scenario_resolves_active_saved_layout_by_position():
    """[RED] D4/D6, the exact measured Forever numbers (activeLayout 4, 3 presets,
    layouts [Druid, Bankalt]) — the flat shape plus preset count is captured
    verbatim; no `activePreset` key since the active index here isn't a preset."""
    a = load_addon(client="forever")
    a.set_edit_mode_layouts(4, [
        {"layoutName": "Druid", "layoutType": 1, "systems": []},
        {"layoutName": "Bankalt", "layoutType": 1, "systems": []},
    ])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["activeLayout"] == 4
    assert em["presetCount"] == 3
    assert em["layouts"][0]["name"] == "Druid"
    assert em["layouts"][1]["name"] == "Bankalt"
    assert "activePreset" not in em


# ═══════════════════════════════════════════════════════════════════════════════
# D5 — settings/anchorInfo excluded; systemName resolved via Enum reverse lookup
# ═══════════════════════════════════════════════════════════════════════════════
def test_editmode_settings_and_anchorinfo_never_leak_into_captured_data():
    """[RED] D5 adversarial, operator ruling: even when the raw system entry
    carries `settings` AND `anchorInfo` (as every real client does), NEITHER is
    ever copied into the emitted section."""
    a = load_addon()
    a.set_edit_mode_presets([])
    a.set_edit_mode_layouts(1, [
        {"layoutName": "Raid", "layoutType": 2, "systems": [
            {"system": 0, "systemIndex": 1, "isInDefaultPosition": True,
             "anchorInfo": {"relativeTo": "UIParent", "point": "CENTER",
                            "relativePoint": "CENTER", "offsetY": -180, "offsetX": 0},
             "settings": {1: {"setting": 0, "value": 1}}}]},
    ])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    sys0 = em["layouts"][0]["systems"][0]
    assert "anchorInfo" not in sys0 and "settings" not in sys0
    assert set(sys0.keys()) == {"system", "systemIndex", "isInDefaultPosition", "systemName"}


def test_editmode_system_name_resolved_from_enum_reverse_lookup():
    """[RED] D5: a system's numeric id is resolved to its display name via the
    profile's `Enum.EditModeSystem` table (system 0 == 'ActionBar' per the Forever
    profile's measured `enum_edit_mode_system` map)."""
    a = load_addon(client="forever")
    a.set_edit_mode_presets(["Modern", "Classic"])
    a.set_edit_mode_layouts(1, [
        {"layoutName": "Raid", "layoutType": 2,
         "systems": [{"system": 0, "systemIndex": 1, "isInDefaultPosition": True}]},
    ])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["layouts"][0]["systems"][0]["systemName"] == "ActionBar"


def test_editmode_unknown_system_number_yields_nil_name_not_crash_or_fabrication():
    """[RED] Adversarial boundary: a system id NOT present in `Enum.EditModeSystem`
    (9999, the Forever enum tops out at 29) resolves to an ABSENT `systemName` — never
    a crash, never a guessed label (`tostring(id)` etc.). The single highest-value
    L2 editmode test: a naive reverse-lookup either errors on a missing key or
    fabricates a fallback name, and this catches both."""
    a = load_addon(client="forever")
    a.set_edit_mode_presets(["Modern", "Classic"])
    a.set_edit_mode_layouts(1, [
        {"layoutName": "Raid", "layoutType": 2,
         "systems": [{"system": 9999, "systemIndex": 1, "isInDefaultPosition": False}]},
    ])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None, "capture must still succeed despite the unknown system id"
    sys0 = em["layouts"][0]["systems"][0]
    assert sys0.get("systemName") is None
    assert sys0["system"] == 9999


def test_editmode_system_without_index_is_emitted_without_a_systemindex_key():
    """[RED] The MEASURED normal case (a single-instance system — the cast bar, the
    chat frame — carries no index at all): `systemIndex` is genuinely nil at the
    client, so the emitted system entry carries NO `systemIndex` key, never a
    fabricated 0 (D10's 'store as 0' ruling is an INGEST-side decision, not an
    addon-emission one — the addon passes absence through honestly)."""
    a = load_addon(client="forever")
    a.set_edit_mode_presets(["Modern", "Classic"])
    a.set_edit_mode_layouts(1, [
        {"layoutName": "Raid", "layoutType": 2,
         "systems": [{"system": 1, "isInDefaultPosition": True}]},   # system 1 = CastBar
    ])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    sys0 = em["layouts"][0]["systems"][0]
    assert "systemIndex" not in sys0
    assert sys0["systemName"] == "CastBar"


# ═══════════════════════════════════════════════════════════════════════════════
# D6 — preset count + active-preset identity
# ═══════════════════════════════════════════════════════════════════════════════
def test_editmode_active_layout_is_a_preset_emits_preset_name_and_type():
    """[RED] D6: when `activeLayout <= presetCount`, the addon emits the PRESET's
    own name/type (nested under `activePreset`, per the ratified shape) instead of
    indexing into `layouts` — activeLayout(2) <= presetCount(3): the 2nd preset,
    'Classic'."""
    a = load_addon()
    a.set_edit_mode_presets(["Modern", "Classic", "Gamepad"])
    a.set_edit_mode_preset_type("Classic", 0)
    a.set_edit_mode_layouts(2, [{"layoutName": "Druid", "layoutType": 1, "systems": []}])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["activeLayout"] == 2
    assert em["presetCount"] == 3
    assert em["activePreset"] == {"name": "Classic", "type": 0}


def test_editmode_preset_manager_absent_emits_no_preset_count_key():
    """[RED] D6: when `EditModePresetLayoutManager` does not exist at all, the
    addon emits NO `presetCount` key (never 0, never null) — an absent-key
    contract the ingest side depends on to know when to mark nothing active."""
    a = load_addon()
    a.set_edit_mode_preset_manager_absent()
    a.set_edit_mode_layouts(1, [{"layoutName": "Solo", "layoutType": 1, "systems": []}])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert "presetCount" not in em
    assert "activePreset" not in em
    assert em["activeLayout"] == 1
    assert em["layouts"][0] == {"name": "Solo", "type": 1, "systems": []}


# ═══════════════════════════════════════════════════════════════════════════════
# Trigger set / idempotency (unchanged by the shape rewrite, reaffirmed)
# ═══════════════════════════════════════════════════════════════════════════════
def test_editmode_recaptured_on_layouts_updated_flat_shape_double_fire_idempotent():
    """[RED] D4 keeps latest-wins wholesale replace; a genuinely identical re-fire
    must not duplicate or reorder. Supersedes the retired nested-shape idempotency
    coverage in `tests/addons/capture/test_actionbars.py`."""
    a = load_addon()
    a.set_edit_mode_presets(["Modern", "Classic"])
    a.set_edit_mode_layouts(3, [{"layoutName": "Raid", "layoutType": 2, "systems": []}])
    a.login()
    a.flush_timers()
    snap1 = a.edit_mode()
    assert snap1 is not None

    a.edit_mode_layouts_updated()
    a.edit_mode_layouts_updated()   # identical re-fire, no re-staging in between
    a.flush_timers()
    snap2 = a.edit_mode()
    assert snap2 == snap1


def test_editmode_never_polled_by_unrelated_triggers_flat_shape():
    """[GUARD, reported: not RED] C_EditMode.GetLayouts() pulls from the server and
    must never be polled by an unrelated event — this contract is unchanged by the
    D4 shape rewrite (the read-count instrumentation lives entirely in the harness
    mock, not the addon), so it already holds against today's addon. Supersedes
    `tests/addons/capture/test_actionbars.py::test_editmode_not_read_on_unrelated_action_bar_events`."""
    a = load_addon()
    a.set_edit_mode_presets(["Modern"])
    a.set_edit_mode_layouts(2, [{"layoutName": "Raid", "layoutType": 2, "systems": []}])
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    baseline = a.editmode_read_call_count()
    assert baseline == 1

    a.actionbar_slot_changed()
    a.update_macros()
    a.update_bindings()
    a.ui_scale_changed()
    a.display_size_changed()
    a.flush_timers()
    assert a.editmode_read_call_count() == baseline

    a.edit_mode_layouts_updated()
    a.flush_timers()
    assert a.editmode_read_call_count() == baseline + 1


# ═══════════════════════════════════════════════════════════════════════════════
# SCHEMA_VERSION
# ═══════════════════════════════════════════════════════════════════════════════
def test_schema_version_is_at_least_60():
    """[RED] ADR 0334 bumps `SCHEMA_VERSION` 59 -> 60 (the emitted `["editmode"]`
    shape changes, even though it was documented and never actually written). A `>=`
    ratchet, like every other facet's version spec, so the next bump does not redden it."""
    assert SCHEMA_VERSION >= 60
