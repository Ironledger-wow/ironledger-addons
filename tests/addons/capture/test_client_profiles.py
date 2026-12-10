"""RED phase (red-phase, ADR 0139) authoring ADR 0321 D6/D7 — the harness's named
client-profile mechanism: `load_client_profile`, `Addon(client=...)`, and the four
`tests/client_profiles/*.json` fixtures this same pass adds.

This file validates the TEST INFRASTRUCTURE itself (ADR 0139's "add any test
infrastructure the plan names first... validate it works" — the harness is
red-phase's to build for this ADR, unlike `backend/ironledger/`/`addons/`). Most cases here
therefore pass immediately once the harness is built (there is no addon-Lua or
`backend/ironledger/` feature gating them) — see the per-test docstrings for the two genuinely
addon-Lua-gated exceptions bundled in for convenience (`test_addon_client_stamp.py`
is the primary home for those). `test_addon_c_timer_kwarg_raises_type_error` is
GENUINELY red-to-green ACROSS this pass: today's unmodified harness accepts
`c_timer=`, so asserting it raises `TypeError` fails until the kwarg is retired
(which this same red-phase pass does, per D6) — by the time this suite runs, the
kwarg is already gone, so the assertion holds.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import json
from pathlib import Path

import pytest

from tests.suite_defaults import CLIENT, REALM
from tests.wow_addon_harness import (_CLIENT_PROFILES_DIR, Addon, load_addon,
                                     load_client_profile)


def test_load_client_profile_unknown_name_raises_file_not_found():
    with pytest.raises(FileNotFoundError):
        load_client_profile("mists_of_pandaria_classic")


def test_load_client_profile_missing_required_scalar_raises_value_error(tmp_path, monkeypatch):
    import tests.wow_addon_harness as harness
    monkeypatch.setattr(harness, "_CLIENT_PROFILES_DIR", tmp_path)
    (tmp_path / "broken.json").write_text(
        '{"measured": "x", "project_id": 2, "build": {}, "faction": "Alliance"}')
    with pytest.raises(ValueError):
        load_client_profile("broken")


def test_load_client_profile_missing_api_key_defaults_to_empty_list(tmp_path, monkeypatch):
    import tests.wow_addon_harness as harness
    monkeypatch.setattr(harness, "_CLIENT_PROFILES_DIR", tmp_path)
    (tmp_path / "bare.json").write_text(
        '{"measured": "x", "project_id": 2, "build": {}, "max_level": 60, '
        '"faction": "Alliance"}')
    assert load_client_profile("bare")["api"] == []


# ═══ T12 — Addon() default profile ═══════════════════════════════════════════════
def test_addon_default_boot_is_the_suite_client():
    """ADR 0424 D1: a boot that names no client is the suite's client, the Forever beta."""
    a, b = Addon(), Addon(client=CLIENT)
    assert a.g.WOW_PROJECT_ID == b.g.WOW_PROJECT_ID
    assert a.g.GetBuildInfo()[:4] == b.g.GetBuildInfo()[:4]
    assert a.g.GetMaxPlayerLevel() == b.g.GetMaxPlayerLevel()
    assert a.g.UnitFactionGroup("player") == b.g.UnitFactionGroup("player")
    assert a.g.GetRealmName() == REALM


# ═══ T14 — the retired c_timer kwarg ═════════════════════════════════════════════
def test_addon_c_timer_kwarg_raises_type_error():
    with pytest.raises(TypeError):
        Addon(c_timer=False)


def test_load_addon_c_timer_kwarg_raises_type_error():
    with pytest.raises(TypeError):
        load_addon(c_timer=False)


# ═══ T15 — default boot is byte-identical to the named suite client ═════════════
def test_default_boot_byte_identical_to_named_suite_client():
    a = load_addon()
    b = load_addon(client=CLIENT)
    a.login()
    b.login()
    assert a.db() == b.db()


# ═══ ADR 0331 D5 — the forever.json fixture, written from the committed measurement ═════
def test_load_client_profile_forever_fields():
    """The forever.json fixture's scalar fields match the committed in-game measurement
    exactly (ADR 0321 D7: 'a profile's content is a measurement, pinned by a fixture').
    GUARD, not RED: red-phase authors the fixture in the SAME pass as this pin, so it
    already holds by the time this suite runs (mirrors `test_addon_c_timer_kwarg_raises_
    type_error`'s note above)."""
    p = load_client_profile("forever")
    assert p["project_id"] == 1
    assert p["build"] == {
        "version": "1.60.1", "build": "69913", "date": "Sep 17 2026", "toc": 16001,
    }
    assert p["max_level"] == 60
    assert p["faction"] == "Alliance"
    assert "C_SkillInfo" in p["api"]
    assert "C_TradeSkillUI.GetTradeSkillLine" not in p["api"]
    assert "CombatLogGetCurrentEventInfo" not in p["api"]
    assert "GetNumSkillLines" not in p["api"]


def test_load_client_profile_defaults_restricted_and_unknown_events_to_empty_list(
        tmp_path, monkeypatch):
    """[GUARD] A profile with NEITHER `restricted_events` nor `unknown_events` declared
    loads with `[]` for both — purely additive, so no existing profile's behavior
    changes. The DEFAULT is pinned via a fresh bare profile, mirroring
    `test_load_client_profile_missing_api_key_defaults_to_empty_list`'s own tmp_path
    technique just above."""
    import tests.wow_addon_harness as harness
    monkeypatch.setattr(harness, "_CLIENT_PROFILES_DIR", tmp_path)
    (tmp_path / "bare_events.json").write_text(
        '{"measured": "x", "project_id": 2, "build": {}, "max_level": 60, '
        '"faction": "Alliance"}')
    p = load_client_profile("bare_events")
    assert p["restricted_events"] == []
    assert p["unknown_events"] == []


# ═══ ADR 0331 D2 — GetItemSpell/GetItemInfo toggle by profile ═══════════════════════════
def test_forever_profile_lacks_get_item_spell_and_get_item_info():
    """[GUARD] `GetItemSpell`/`GetItemInfo` are measured absent on Forever
    (forever_beta_1.60.1.69913.json's `exists` map: both "nil") — the fixture must not
    list either."""
    p = load_client_profile("forever")
    assert "GetItemSpell" not in p["api"]
    assert "GetItemInfo" not in p["api"]


# ═══ ADR 0331 D3 amendment — IsRecipeInSkillLine toggled by profile ═══════════════════
def test_forever_profile_has_is_recipe_in_skill_line():
    """[GUARD] Measured present in the `C_TradeSkillUI` namespace list of
    forever_beta_1.60.1.69913.json."""
    p = load_client_profile("forever")
    assert "C_TradeSkillUI.IsRecipeInSkillLine" in p["api"]


# ═══ ADR 0332 D1/D4 — issecretvalue toggled by profile ═══════════════════════════════
def test_forever_profile_has_issecretvalue():
    """[GUARD] Measured present on the Forever beta (ADR 0332 Context)."""
    p = load_client_profile("forever")
    assert "issecretvalue" in p["api"]


# ═══ GitHub #44 — UnitDefense toggled by profile ═══════════════════════════════════════
def test_forever_profile_lacks_unit_defense():
    """[GUARD] `UnitDefense` is measured absent on the Forever beta
    (forever_beta_1.60.1.69913.json's `exists` map: "UnitDefense": "nil", `values`:
    "UnitDefense": "ABSENT") — the fixture must not list it."""
    p = load_client_profile("forever")
    assert "UnitDefense" not in p["api"]


# ═══ ADR 0415 — UnitDefenseSkill toggled by profile ═══════════════════════════════════
def test_forever_profile_lists_unit_defense_skill():
    """[RED] Measured present on the Forever beta (ledger pass `defense_skill`: 53,0 / 53,1)."""
    assert "UnitDefenseSkill" in load_client_profile("forever")["api"]


_MEASUREMENTS_DIR = (REPO_ROOT / "tests") / "client_profiles" / "measurements"


def test_forever_profile_bag_index_and_num_slots_match_measurement():
    """[GUARD] `forever.json`'s `enum_bag_index`/`num_total_equipped_bag_slots` match the
    committed in-game MEASUREMENT FILE exactly (ADR 0321 D7 precedent applied to this
    ADR's own harness addition) — asserted against the measurement file's own values,
    never re-typed literals, so the two can never silently drift apart."""
    measured = json.loads(
        (_MEASUREMENTS_DIR / "forever_beta_1.60.1.69913_facet_pass.json").read_text()
    )["containers"]
    p = load_client_profile("forever")
    assert p["enum_bag_index"] == measured["enum_bag_index"]
    assert (p["num_total_equipped_bag_slots"]
            == measured["bag_constants"]["NUM_TOTAL_EQUIPPED_BAG_SLOTS"])
    # Spot-check the two facts D1/D2 hinge on, named explicitly (belt + suspenders over
    # the bulk dict-equality above).
    assert p["enum_bag_index"]["CharacterBankTab_1"] == 6
    assert p["enum_bag_index"]["AccountBankTab_1"] == 15
    assert p["num_total_equipped_bag_slots"] == 5


@pytest.mark.parametrize("client, bank_tab_1, bank_bag_1, equipped_slots", [
    ("forever", 6, None, 5),
], ids=["forever"])
def test_addon_boots_enum_and_num_total_equipped_bag_slots_globals_from_profile(
        client, bank_tab_1, bank_bag_1, equipped_slots):
    """[GUARD] D6: `Addon(client=...)` constructs the real `Enum.BagIndex` table and
    `NUM_TOTAL_EQUIPPED_BAG_SLOTS` global from the loaded profile: the harness mechanism
    itself, pinned before any addon-Lua spec can rely on it."""
    a = Addon(client=client)
    assert a.g.Enum.BagIndex.CharacterBankTab_1 == bank_tab_1
    if bank_bag_1 is not None:
        assert a.g.Enum.BagIndex.BankBag_1 == bank_bag_1
    assert a.g.NUM_TOTAL_EQUIPPED_BAG_SLOTS == equipped_slots


def test_forever_profile_does_not_list_bank_tabs_changed_as_unknown():
    """[GUARD] The Forever profile does NOT carry `BANK_TABS_CHANGED` in
    `unknown_events`: that client genuinely sends the event (ADR 0333 D8)."""
    assert "BANK_TABS_CHANGED" not in load_client_profile("forever")["unknown_events"]


# ═══ ADR 0334 D7 — Enum.EditModeSystem / preset roster / spell+item lookup arms ═════════
_EDITMODE_MEASUREMENTS = [
    ("forever", "forever_beta_1.60.1.69913_facet_pass.json", 30, ["Modern", "Classic", "Gamepad"]),
]


@pytest.mark.parametrize("client, measurement, systems, presets", _EDITMODE_MEASUREMENTS,
                         ids=["forever"])
def test_profile_editmode_enum_system_counts_match_measurement_files_exactly(
        client, measurement, systems, presets):
    """[GUARD] D7 harness-validation: the forever profile's
    `enum_edit_mode_system` map are asserted against the COMMITTED measurement
    files' own `editmode.enum_system` data, never re-typed literals, so the two can
    never silently drift (mirrors the existing `enum_bag_index` guard test)."""
    measured = json.loads(
        (_MEASUREMENTS_DIR / measurement).read_text()
    )["editmode"]["enum_system"]

    p = load_client_profile(client)
    assert p["enum_edit_mode_system"] == measured
    assert len(p["enum_edit_mode_system"]) == systems


@pytest.mark.parametrize("client, measurement, systems, presets", _EDITMODE_MEASUREMENTS,
                         ids=["forever"])
def test_profile_editmode_presets_match_measurement_files_exactly(
        client, measurement, systems, presets):
    """[GUARD] D7 harness-validation: the forever profile's preset list is pinned against the measurement files, not hand-typed. The preset
    COUNT is the exact number D6's position arithmetic subtracts from
    `activeLayout` — a wrong count would silently misattribute which saved layout
    is active on every character of that client."""
    measured_presets = json.loads(
        (_MEASUREMENTS_DIR / measurement).read_text()
    )["editmode"]["presets_from_EditModePresetLayoutManager"]

    p = load_client_profile(client)
    assert p["edit_mode_presets"] == measured_presets == presets

    a = Addon(client=client)
    preset_names = [
        entry["layoutName"] for entry in
        [a.g.EditModePresetLayoutManager.GetCopyOfPresetLayouts()[i]
         for i in range(1, len(measured_presets) + 1)]]
    assert preset_names == measured_presets


def test_forever_profile_lacks_legacy_spell_lookups_and_has_the_modern_ones():
    """[GUARD] D3/D7: the Forever profile's `api` list lacks the legacy
    `GetSpellInfo`/`GetSpellSubtext`/`GetItemInfo` globals (measured absent) and
    carries the modern `C_Spell.GetSpellInfo`/`C_Spell.GetSpellSubtext`/
    `C_Item.GetItemInfo` trio (measured present)."""
    p = load_client_profile("forever")
    assert "GetSpellInfo" not in p["api"]
    assert "GetSpellSubtext" not in p["api"]
    assert "GetItemInfo" not in p["api"]
    assert "C_Spell.GetSpellInfo" in p["api"]
    assert "C_Spell.GetSpellSubtext" in p["api"]
    assert "C_Item.GetItemInfo" in p["api"]

