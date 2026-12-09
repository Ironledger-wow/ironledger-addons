"""ADR 0359 D1/D14 -- the four requirement rows of the 0353 report (`equipmentSets`,
`equipmentSwaps`, `loadout.equipmentSet`, `loadout.build`), the header section catalog and the
schema bump (red phase, ADR 0139).

  equipmentSets          C_EquipmentSet.{CanUseEquipmentSets, GetEquipmentSetIDs,
                         GetEquipmentSetInfo, GetItemIDs, GetIgnoredSlots,
                         GetEquipmentSetAssignedSpec} + event:EQUIPMENT_SETS_CHANGED
  equipmentSwaps         event:EQUIPMENT_SWAP_FINISHED
  loadout.equipmentSet   C_EquipmentSet.{GetEquipmentSetIDs, GetEquipmentSetInfo}
  loadout.build          the `talents` row, either alternative (0356 D1)

Right-reason red: the addon's requirements table has none of the four keys, so the all-absent
client reports neither, and no section is gated on them.
"""
from __future__ import annotations


import pytest

from tests.loadout_support import FP_A, HEAL, TANK, WALL, boot, enter, kill_xp, new_set
from tests.wow_addon_harness import _ADDON, SCHEMA_VERSION, load_addon

T = WALL
KEYS = ("equipmentSets", "equipmentSwaps", "loadout.equipmentSet", "loadout.build")
SETS_NAMES = ["C_EquipmentSet.CanUseEquipmentSets", "C_EquipmentSet.GetEquipmentSetAssignedSpec",
              "C_EquipmentSet.GetEquipmentSetIDs", "C_EquipmentSet.GetEquipmentSetInfo",
              "C_EquipmentSet.GetIgnoredSlots", "C_EquipmentSet.GetItemIDs",
              "event:EQUIPMENT_SETS_CHANGED"]


def _refresh(a) -> None:
    """One `entry()` refresh through the debounced money path (writes the 0353 report)."""
    a._refresh_n = getattr(a, "_refresh_n", 0) + 1
    a.set_time(1000 + a._refresh_n)
    a.set_money(1000 + a._refresh_n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _report(a) -> dict:
    report = a.unavailable()
    assert report is not None, "the character entry carries no `unavailable` report"
    return report


def _booted(make=boot, **kw):
    a = make(**kw)
    _refresh(a)
    return a


# -- the report -------------------------------------------------------------------------------

def test_the_all_absent_client_reports_all_four_keys_with_their_missing_names():
    a = load_addon(client="all_absent")
    a.deliver("PLAYER_LOGIN")
    report = _report(a)
    assert report.get("equipmentSets") == SETS_NAMES
    assert report.get("equipmentSwaps") == ["event:EQUIPMENT_SWAP_FINISHED"]
    assert report.get("loadout.equipmentSet") == ["C_EquipmentSet.GetEquipmentSetIDs",
                                                  "C_EquipmentSet.GetEquipmentSetInfo"]
    assert "talents" in report
    assert report.get("loadout.build") == report["talents"], "the talents row, either alternative"


@pytest.mark.parametrize("make", [boot], ids=["forever"])
def test_a_client_with_the_namespace_reports_none_of_the_four_and_writes_the_sections(make):
    a = _booted(make)
    new_set(a, "Tanking", TANK)
    enter(a)
    a.advance(6.0)
    report = _report(a)
    for key in KEYS:
        assert key not in report, key
    assert a.equipment_sets() is not None, "positive control: capturable means the section is written"


def test_a_missing_reader_flips_only_the_keys_that_need_it():
    a = _booted(absent_api=("C_EquipmentSet.GetEquipmentSetAssignedSpec",))
    new_set(a, "Tanking", TANK)
    enter(a)
    a.advance(6.0)
    report = _report(a)
    assert report.get("equipmentSets") == ["C_EquipmentSet.GetEquipmentSetAssignedSpec"]
    for key in ("equipmentSwaps", "loadout.equipmentSet", "loadout.build"):
        assert key not in report, key
    assert a.equipment_sets() is None, "an unavailable facet is skipped, never half written"


def test_a_missing_info_reader_flips_the_sets_and_the_stamp_and_the_stamp_keeps_the_build():
    a = _booted(absent_api=("C_EquipmentSet.GetEquipmentSetInfo",))
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    enter(a)
    a.advance(6.0)
    report = _report(a)
    assert "C_EquipmentSet.GetEquipmentSetInfo" in report.get("equipmentSets", [])
    assert report.get("loadout.equipmentSet") == ["C_EquipmentSet.GetEquipmentSetInfo"]
    assert kill_xp(a)["loadout"] == {"build": FP_A}


def test_an_unknown_swap_event_flips_only_the_swap_ledger():
    a = _booted(absent_events=("EQUIPMENT_SWAP_FINISHED",))
    new_set(a, "Tanking", TANK)
    new_set(a, "Healing", HEAL)
    enter(a)
    a.advance(6.0)
    report = _report(a)
    assert report.get("equipmentSwaps") == ["event:EQUIPMENT_SWAP_FINISHED"]
    for key in ("equipmentSets", "loadout.equipmentSet", "loadout.build"):
        assert key not in report, key
    a.swap_equipment_set(1)
    assert a.equipment_swaps() == []
    assert a.equipment_sets() is not None, "the sets facet still captures"


def test_an_unknown_sets_event_flips_only_the_sets_facet():
    a = _booted(absent_events=("EQUIPMENT_SETS_CHANGED",))
    report = _report(a)
    assert report.get("equipmentSets") == ["event:EQUIPMENT_SETS_CHANGED"]
    assert "equipmentSwaps" not in report and "loadout.equipmentSet" not in report


def test_no_talents_row_flips_the_build_key_with_it_and_the_stamp_keeps_the_set():
    a = _booted(absent_api=("C_ClassTalents.GetActiveConfigID",))
    new_set(a, "Tanking", TANK)
    a.wear_equipment_set(0)
    enter(a)
    a.advance(6.0)
    report = _report(a)
    assert "talents" in report and report.get("loadout.build") == report["talents"]
    assert "equipmentSets" not in report and "loadout.equipmentSet" not in report
    assert kill_xp(a)["loadout"] == {"set": 0, "setSince": T}


def test_an_unregistrable_event_is_survived_at_load():
    a = load_addon(client="forever", absent_events=("EQUIPMENT_SETS_CHANGED",
                                                    "EQUIPMENT_SWAP_FINISHED"))
    assert not a.is_registered("EQUIPMENT_SETS_CHANGED")
    assert not a.is_registered("EQUIPMENT_SWAP_FINISHED")
    assert a.error_handler_calls() == []


# -- the header catalog and the schema --------------------------------------------------------

def test_the_header_section_catalog_lists_both_new_sections():
    head = "\n".join(_ADDON.read_text().splitlines()[:140])
    assert '["equipmentSets"]' in head and '["equipmentSwaps"]' in head


def test_the_schema_version_is_bumped_past_84_and_stamped():
    assert SCHEMA_VERSION >= 85, "0380 took 83 and 0355 took 84; 0359 bumps again (D14)"
    a = load_addon(client="forever")
    a.set_time(1000)
    a.set_money(1)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    assert a.db()["v"] == SCHEMA_VERSION
