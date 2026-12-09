"""RED phase (red-phase, ADR 0139) authoring ADR 0347 D2 -- at every PLAYER_LOGIN the addon
compares the client's interface number (`select(4, GetBuildInfo())`) with the interface the
client reports for Ironledger_Capture's own toc (`C_AddOns.GetAddOnInterfaceVersion`) and, on a
mismatch, prints ONE red warning. Silent on a match or whenever any input is unavailable;
never persisted; isolated from capture by its own `guarded(...)` step (ADR 0331).

The harness's `C_AddOns` mock FOLLOWS the staged build toc by default (a matching client), so
only a spec that stages a differing answer (`set_addon_interface_version`) sees a mismatch.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon


def _mismatch(a):
    a.set_build_info("1.60.1", "70170", "Oct 1 2026", 16001)
    a.set_addon_interface_version(11509)


def _with(a, needle):
    return [p for p in a.print_calls() if needle in p]


def test_mismatched_interface_prints_one_red_warning_naming_client_number():
    a = load_addon()
    _mismatch(a)
    a.login()
    prints = a.print_calls()
    assert len(prints) == 1, prints
    msg = prints[0]
    assert msg.startswith("|cffff0000")
    assert msg.endswith("|r")
    assert "16001" in msg
    assert "Ironledger_Capture" in msg
    assert "capture" in msg.lower()
    assert "patch" in msg.lower()
    assert "—" not in msg
    assert "ADR" not in msg
    assert a.addon_interface_version_calls() == ["Ironledger_Capture"]
    assert a.error_handler_calls() == []


def test_matching_interface_prints_nothing():
    a = load_addon()
    a.set_build_info("1.15.9", "61234", "d", 11509)
    a.set_addon_interface_version(11509)
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []
    assert a.char()["client"]["toc"] == 11509


def test_beta_matched_entry_prints_nothing():
    a = load_addon()
    a.set_build_info("1.60.1", "70170", "d", 16001)
    a.set_addon_interface_version(16001)
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []


def test_string_answer_equal_number_prints_nothing():
    a = load_addon()
    a.set_build_info("1.60.1", "70170", "d", 16001)
    a.set_addon_interface_version("16001")
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []


def test_c_addons_namespace_absent_prints_nothing_and_no_error():
    a = load_addon()
    _mismatch(a)
    a.remove_addon_interface_api("namespace")
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []
    assert a.char()["client"]["toc"] == 16001


def test_accessor_absent_prints_nothing_and_no_error():
    a = load_addon()
    _mismatch(a)
    a.remove_addon_interface_api("function")
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []
    assert a.char()["client"]["toc"] == 16001


def test_getbuildinfo_absent_prints_nothing_and_no_error():
    a = load_addon()
    a.set_addon_interface_version(11509)
    a.g.GetBuildInfo = None
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []


def test_getbuildinfo_without_toc_prints_nothing():
    a = load_addon()
    a.set_build_info("1.15.9", "61234", "d", None)
    a.set_addon_interface_version(11509)
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []


def test_accessor_answering_nil_prints_nothing():
    a = load_addon()
    a.set_build_info("1.60.1", "70170", "d", 16001)
    a.set_addon_interface_version(None)
    a.login()
    assert a.print_calls() == []
    assert a.error_handler_calls() == []


def test_throwing_accessor_is_isolated_and_capture_survives():
    a = load_addon()
    a.set_build_info("1.60.1", "70170", "d", 16001)
    a.set_addon_interface_version(11509)
    a.break_accessor("C_AddOns.GetAddOnInterfaceVersion", "boom")
    a.login()
    assert _with(a, "16001") == []
    assert a.char()["client"]["toc"] == 16001


def test_failing_capture_does_not_suppress_warning():
    a = load_addon()
    _mismatch(a)
    a.break_accessor("C_SkillInfo.GetNumSkillLines", "skills broke")
    a.login()
    assert len(_with(a, "16001")) == 1, a.print_calls()
    assert any("skills broke" in e for e in a.error_handler_calls()), \
        a.error_handler_calls()


def test_raising_print_does_not_break_capture():
    a = load_addon()
    _mismatch(a)
    a.lua.execute('print = function() error("boom", 0) end')
    a.login()
    assert a.char()["client"]["toc"] == 16001


def test_warning_survives_geterrorhandler_absent():
    a = load_addon()
    a.set_error_handler("absent")
    _mismatch(a)
    a.login()
    assert len(_with(a, "16001")) == 1, a.print_calls()


def test_warning_fires_once_per_login_not_per_event():
    a = load_addon()
    _mismatch(a)
    a.login()
    a.player_entering_world()
    a.bag_update()
    a.equipment_changed()
    assert len(_with(a, "16001")) == 1, a.print_calls()
    a.set_time(2000)
    a.login()
    assert len(_with(a, "16001")) == 2, a.print_calls()


def _strings(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(obj, str):
        yield obj


def test_warning_not_persisted_in_saved_variables():
    a = load_addon()
    _mismatch(a)
    a.login()
    assert len(_with(a, "16001")) == 1  # the warning really fired (else vacuous)
    blob = "\n".join(_strings(a.db()))
    assert "later patch" not in blob
    assert "supported list" not in blob
