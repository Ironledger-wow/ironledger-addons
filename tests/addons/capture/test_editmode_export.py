"""Host-side specs for ADR 0417 D5 (Ironledger_Capture's `editmode` snapshot adds each saved
layout's export string), authored by red-phase (ADR 0139) from the synthesized plan
(`0417_red_plan.md`) and the design lenses' reports (L1 contract, L2 adversarial, L3 stateful).

They drive the REAL, unmodified Ironledger_Capture over the mock client and assert on
`a.edit_mode()`: each entry of `layouts` gains `exportString` from
`C_EditMode.ConvertLayoutInfoToString(layout)`, pcall-guarded per layout; only a non-empty string
is emitted, anything else leaves the key absent and the section still written; presets are never
converted. `SCHEMA_VERSION` 105 -> 106.

The harness mock answers nil (no string) unless a spec stages one, so the earlier editmode specs
(`test_addon_editmode_flat.py`), which compare whole layout dicts, are unaffected.
"""
from __future__ import annotations

import pytest

from ironledger.ingest.capture.savedvars import parse_root
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon
from tests.suite_defaults import REALM


def layout(name, ltype=1, systems=None):
    return {"layoutName": name, "layoutType": ltype, "systems": systems or []}


def boot(layouts, strings=None, presets=("Modern", "Classic"), active=3, **kw):
    a = load_addon(**kw)
    a.set_edit_mode_presets(list(presets))
    a.set_edit_mode_layouts(active, layouts)
    if strings is not None:
        a.set_edit_mode_export_strings(strings)
    return a


def snap(a):
    a.login()
    a.flush_timers()
    return a.edit_mode()


def test_editmode_export_string_emitted_per_saved_layout():
    """[RED] [L1,L2,L3] Each saved layout gains `exportString`, the converter was handed the
    layout, and the existing keys are unchanged."""
    a = boot([layout("Druid"), layout("Bankalt", 2)], {"Druid": "AAA111", "Bankalt": "BBB222"},
             presets=("Modern", "Classic", "Gamepad"), active=4)
    em = snap(a)
    assert em["layouts"][0] == {"name": "Druid", "type": 1, "systems": [], "exportString": "AAA111"}
    assert em["layouts"][1] == {"name": "Bankalt", "type": 2, "systems": [], "exportString": "BBB222"}
    assert a.edit_mode_convert_calls() == ["Druid", "Bankalt"]


def test_editmode_export_string_keeps_systems_beside_the_string():
    """[RED] [L2] The string rides beside the per-system capture: systems are still emitted and
    `anchorInfo` / `settings` still never are."""
    sysrow = {"system": 0, "systemIndex": 1, "isInDefaultPosition": True,
              "anchorInfo": {"point": "TOP"}, "settings": [{"setting": 1, "value": 2}]}
    a = boot([layout("Mine", 1, [sysrow])], {"Mine": "S"})
    em = snap(a)
    lay = em["layouts"][0]
    assert lay["exportString"] == "S"
    assert [s["system"] for s in lay["systems"]] == [0]
    assert "anchorInfo" not in lay["systems"][0] and "settings" not in lay["systems"][0]
    assert em["presetCount"] == 2


def test_editmode_export_string_of_2666_characters_with_symbols_is_kept_exactly():
    """[RED] [L2] A real-size opaque string (2,666 characters of base64-like text) is stored
    byte-for-byte, per layout."""
    big = ("1:abc+/=" * 400)[:2666]
    a = boot([layout("My Default"), layout("Mine")], {"My Default": big, "Mine": "1:abc+/=="})
    em = snap(a)
    assert em["layouts"][0]["exportString"] == big and len(big) == 2666
    assert em["layouts"][1]["exportString"] == "1:abc+/=="


def test_editmode_export_failure_drops_only_that_layouts_key():
    """[RED] [L1,L2,L3] A converter that raises for one layout leaves only that key absent: the
    section, the other strings, the systems and activeLayout are all still written."""
    a = boot([layout("L1", 1, [{"system": 0, "isInDefaultPosition": True}]), layout("L2"), layout("L3")],
             {"L1": "S1", "L3": "S3"})
    a.set_edit_mode_export_errors("L2")
    em = snap(a)
    assert em is not None and em["activeLayout"] == 3
    assert em["layouts"][0]["exportString"] == "S1"
    assert "exportString" not in em["layouts"][1] and em["layouts"][1]["name"] == "L2"
    assert em["layouts"][2]["exportString"] == "S3"
    assert [s["system"] for s in em["layouts"][0]["systems"]] == [0]


def test_editmode_export_converter_absent_still_captures_section_without_strings():
    """[GUARD] [L1,L2,L3] A client with no `ConvertLayoutInfoToString` still gets the whole section;
    no layout has the key. Passes now (nothing converts) and must stay true once the addon does;
    the mirror below proves the same boot DOES emit when the converter exists."""
    a = boot([layout("Mine"), layout("Other")], {"Mine": "S", "Other": "T"})
    a.g.MOCK_DROP_API("C_EditMode.ConvertLayoutInfoToString")
    em = snap(a)
    assert em["activeLayout"] == 3 and len(em["layouts"]) == 2
    assert all("exportString" not in lay for lay in em["layouts"])
    assert em["layouts"][0] == {"name": "Mine", "type": 1, "systems": []}


def test_editmode_export_converter_present_on_the_same_boot_does_emit():
    """[RED] [L1] The converter-absent spec's mirror: the identical boot with the converter in place
    DOES emit, so the absent case above is a decision of the addon and not of the staging."""
    em = snap(boot([layout("Mine")], {"Mine": "S"}))
    assert em["layouts"][0]["exportString"] == "S"


def test_editmode_export_non_string_or_empty_results_leave_the_key_absent():
    """[RED] [L2,L3] nil, an empty string, a number and a table are not export strings: the key is
    absent for each, present only for the one real string."""
    a = boot([layout("N"), layout("E"), layout("T"), layout("G"), layout("OK")], {"OK": "xyz"})
    a.set_edit_mode_export_returns("N", None)
    a.set_edit_mode_export_returns("E", "")
    a.set_edit_mode_export_returns("T", 42)
    a.set_edit_mode_export_returns("G", {})
    em = snap(a)
    got = {lay["name"]: lay.get("exportString") for lay in em["layouts"]}
    assert got == {"N": None, "E": None, "T": None, "G": None, "OK": "xyz"}
    assert [("exportString" in lay) for lay in em["layouts"]] == [False, False, False, False, True]


def test_editmode_export_presets_are_never_converted():
    """[RED] [L1,L2,L3] Presets are the client's own: the converter is called for saved layouts only
    and the active preset carries no string."""
    a = boot([layout("Druid"), layout("Bankalt")], {"Druid": "A", "Bankalt": "B"},
             presets=("Modern", "Classic", "Gamepad"), active=2)
    em = snap(a)
    assert a.edit_mode_convert_calls() == ["Druid", "Bankalt"]
    assert em["activePreset"]["name"] == "Classic"
    assert "exportString" not in em["activePreset"]


def test_editmode_export_zero_layouts_calls_no_converter_and_still_writes_the_section():
    """[GUARD] [L2] With no saved layouts the section is still written with exactly its four keys
    and the converter is never called. Passes now; must stay true."""
    a = boot([], presets=(), active=0)
    em = snap(a)
    assert set(em) == {"ts", "activeLayout", "presetCount", "layouts"}
    assert em["layouts"] == []
    assert a.edit_mode_convert_calls() == []


def test_editmode_export_is_read_on_login_and_layouts_updated_only_and_is_idempotent():
    """[RED] [L3] Unrelated events convert nothing; each EDIT_MODE_LAYOUTS_UPDATED re-reads (two saved
    layouts, two conversions per read) and an unchanged layout reproduces the same snapshot."""
    a = boot([layout("Druid"), layout("Bankalt")], {"Druid": "AAA", "Bankalt": "BBB"})
    em1 = snap(a)
    assert a.edit_mode_convert_calls() == ["Druid", "Bankalt"]
    a.actionbar_slot_changed()
    a.update_macros()
    a.update_bindings()
    a.ui_scale_changed()
    a.display_size_changed()
    a.flush_timers()
    assert len(a.edit_mode_convert_calls()) == 2
    for expected in (4, 6):
        a.edit_mode_layouts_updated()
        a.flush_timers()
        assert len(a.edit_mode_convert_calls()) == expected
    em2 = a.edit_mode()
    assert {k: v for k, v in em2.items() if k != "ts"} == {k: v for k, v in em1.items() if k != "ts"}


def test_editmode_export_string_updates_when_the_layout_is_edited_between_reads():
    """[RED] [L3] Latest-wins: a changed string on the next layouts-updated read replaces the old."""
    a = boot([layout("Druid")], {"Druid": "v1"})
    assert snap(a)["layouts"][0]["exportString"] == "v1"
    a.set_edit_mode_export_strings({"Druid": "v2"})
    a.edit_mode_layouts_updated()
    a.flush_timers()
    assert a.edit_mode()["layouts"][0]["exportString"] == "v2"


def test_editmode_export_awkward_string_survives_the_saved_file_round_trip(tmp_path):
    """[RED] [L3] A 2,666-character string with `+/=:;,.-_|\\\"` characters, written the way the client
    writes SavedVariables and read back by the real parser, is byte-exact."""
    unit = '!aZ09+/=:;,.-_|\\"'
    s = (unit * 200)[:2666]
    a = boot([layout("Druid")], {"Druid": s})
    snap(a)
    path = tmp_path / "Ironledger_Capture.lua"
    path.write_text(a.saved_variables_text())
    root = parse_root(path)
    lay = root["chars"][f"{REALM}.Bob"]["editmode"]["layouts"][1]
    assert lay["exportString"] == s and len(lay["exportString"]) == 2666
    assert lay["name"] == "Druid" and lay["type"] == 1


def test_editmode_export_schema_version_is_bumped_for_the_new_key():
    """[RED] [L2,L3] SCHEMA_VERSION 105 -> 106, and the file carries it."""
    assert SCHEMA_VERSION >= 106
    a = load_addon()
    a.login()
    a.flush_timers()
    assert a.db()["v"] == SCHEMA_VERSION
