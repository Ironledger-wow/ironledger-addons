"""ADR 0394 ruling 8 -- the pet bar stores the icon and label the client draws (red phase).

`GetPetActionInfo`'s second return `texture` is a FileDataID for a spell slot (stored as
`iconFileId`) and a global NAME for a command slot (`isToken`): `_G[texture]` is an icon path
(stored as `icon`, the lower-cased basename) and `_G[name]` the label (stored as `label`). The
raw `name` token is still stored unchanged. A secret `texture` skips the whole read.

Tags: [RED] fails today because `readBar` ignores `texture`; [GUARD] passes today and must stay.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_pets import _pets, _read, _summon, _warlock

ATTACK_PATH = "Interface\\Icons\\Ability_GhoulFrenzy"
FOLLOW_PATH = "Interface\\Icons\\Ability_Tracking"


def _bar_with(a, slots):
    _summon(a, "imp")
    a.set_pet_bar(slots)
    _read(a)
    return _pets(a)["pets"]["family:23"]["bar"]


def test_spell_slot_stores_the_texture_file_data_id_as_icon_file_id():
    """[RED] a spell slot's numeric texture lands as `iconFileId`; no command fields appear."""
    a = _warlock()
    bar = _bar_with(a, {4: {"name": "Firebolt", "texture": 135809, "spellID": 7799,
                            "autoCastAllowed": True, "autoCastEnabled": True}})
    assert bar[4]["iconFileId"] == 135809
    assert "icon" not in bar[4] and "label" not in bar[4]
    assert bar[4]["name"] == "Firebolt" and bar[4]["spellId"] == 7799


def test_command_slot_stores_icon_basename_and_label_from_client_globals():
    """[RED] `_G[texture]` -> lower-cased basename `icon`; `_G[name]` -> `label`; raw token kept."""
    a = _warlock()
    a.set_client_string("PET_ATTACK_TEXTURE", ATTACK_PATH)
    a.set_client_string("PET_ACTION_ATTACK", "Attack")
    bar = _bar_with(a, {1: {"name": "PET_ACTION_ATTACK", "texture": "PET_ATTACK_TEXTURE",
                            "isToken": True}})
    assert bar[1]["icon"] == "ability_ghoulfrenzy"
    assert bar[1]["label"] == "Attack"
    assert bar[1]["name"] == "PET_ACTION_ATTACK" and bar[1]["isToken"] is True
    assert "iconFileId" not in bar[1]


def test_command_icon_basename_splits_on_forward_slash_and_strips_an_extension():
    """[RED] either slash splits; a trailing extension is stripped; the result is lower case."""
    a = _warlock()
    a.set_client_string("PET_FOLLOW_TEXTURE", "Interface/Icons/Ability_Tracking.blp")
    a.set_client_string("PET_ACTION_FOLLOW", "Follow")
    bar = _bar_with(a, {2: {"name": "PET_ACTION_FOLLOW", "texture": "PET_FOLLOW_TEXTURE",
                            "isToken": True}})
    assert bar[2]["icon"] == "ability_tracking"


def test_command_slot_with_missing_globals_omits_icon_and_label_but_keeps_the_token():
    """[RED] undefined globals: no `icon`, no `label`; the token name is still stored."""
    a = _warlock()
    bar = _bar_with(a, {3: {"name": "PET_ACTION_MOVE_TO", "texture": "PET_MOVE_TO_TEXTURE",
                            "isToken": True}})
    assert bar[3]["name"] == "PET_ACTION_MOVE_TO"
    assert "icon" not in bar[3] and "label" not in bar[3]


@pytest.mark.parametrize("bad", [12345, ""])
def test_command_globals_that_are_not_non_empty_strings_are_omitted(bad):
    """[RED] a number or empty string in either global is not an icon path or a label."""
    a = _warlock()
    a.set_client_string("PET_ATTACK_TEXTURE", bad)
    a.set_client_string("PET_ACTION_ATTACK", bad)
    bar = _bar_with(a, {1: {"name": "PET_ACTION_ATTACK", "texture": "PET_ATTACK_TEXTURE",
                            "isToken": True}})
    assert "icon" not in bar[1] and "label" not in bar[1]


def test_command_slot_label_and_icon_are_independent():
    """[RED] only the label global defined: `label` stored, `icon` omitted."""
    a = _warlock()
    a.set_client_string("PET_ACTION_ATTACK", "Attack")
    bar = _bar_with(a, {1: {"name": "PET_ACTION_ATTACK", "texture": "PET_ATTACK_TEXTURE",
                            "isToken": True}})
    assert bar[1]["label"] == "Attack" and "icon" not in bar[1]


def test_spell_slot_with_a_non_numeric_texture_omits_icon_file_id():
    """[RED] a string texture on a spell slot is not a FileDataID."""
    a = _warlock()
    bar = _bar_with(a, {4: {"name": "Firebolt", "texture": "oops", "spellID": 7799}})
    assert "iconFileId" not in bar[4]
    assert bar[4]["spellId"] == 7799


def test_secret_texture_skips_the_whole_read():
    """[RED] a secret `texture` follows the existing rule: no record is written."""
    a = _warlock()
    _summon(a, "imp")
    a.set_pet_bar({4: {"name": "Firebolt", "texture": a.SECRET, "spellID": 7799}})
    _read(a)
    assert a.pets() is None


def test_empty_slot_is_still_an_empty_table():
    """[GUARD] an empty slot stays `{}` with no icon fields."""
    a = _warlock()
    bar = _bar_with(a, {1: None, 4: {"name": "Firebolt", "texture": 135809, "spellID": 7799}})
    assert bar[1] == {} and bar[6] == {}
