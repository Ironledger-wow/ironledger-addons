"""Host-side specs for ADR 0355 (death recap arm): the killer is the death recap's first entry,
identified by its GUID, and a death is written once.

RED phase (red-phase agent, ADR 0139). Interface under test (D5, D6, Rulings R6):
  * `onPlayerDead()` reads `C_DeathRecap.GetRecapEvents()` with no arguments and takes
    `events[1]` (newest first). `killerGuid` is its `sourceGUID`; `killerName` is NEVER the
    recap's `sourceName` (measured unreliable), only the literal "Environment" for an
    `ENVIRONMENTAL_DAMAGE` entry. `spellId` is written for `SPELL_*` damage (periodic
    included) and `RANGE_DAMAGE`; `spellName` is `C_Spell.GetSpellName(spellId)`.
  * A recap that answers nil or raises, or is empty, writes the death with no killer.
  * A death's identity is `events[1].timestamp`, kept in memory: a `PLAYER_DEAD` carrying the
    identity of the last death written writes nothing; a different or absent (empty, secret)
    identity is a new death; a second `PLAYER_DEAD` while a death is open stays 0114's no-op.
  * A secret recap field is stored as nil and the death is still written.
"""
from __future__ import annotations

import pytest

from tests.kill_event_support import boot, creature

THORN = creature(3268, 1)             # Razormane Thornweaver (melee)
STORM = creature(3273, 2)             # Kolkar Stormer (caster)
PLAIN = creature(3244, 3)
ENV = "Environment"

T1, T2, T3 = 1791407724.613, 1791409000.1, 1791410111.9


def _e(event="SWING_DAMAGE", guid=THORN, name=None, spell_id=None, spell_name=None,
       ts=T1, amount=40):
    return {"event": event, "sourceGUID": guid, "sourceName": name, "spellId": spell_id,
            "spellName": spell_name, "timestamp": ts, "amount": amount, "overkill": 0}


R1 = [_e(name="Razormane Thornweaver")] + [_e(guid=PLAIN, ts=T1 - i * 0.4) for i in range(1, 9)]
R2 = [_e("SPELL_DAMAGE", STORM, "Kolkar Stormer Bloodscar", 6535, "Lightning Cloud Garbled", T2),
      _e("SWING_DAMAGE", creature(3272, 4), ts=T2 - 2.0), _e("SWING_DAMAGE", PLAIN, ts=T2 - 3.0)]
ENV_RECAP = [{"event": "ENVIRONMENTAL_DAMAGE", "timestamp": T3, "amount": 98, "overkill": 0}]


def _die(a, recap, t_dead=1000, t_alive=1060, alive=True):
    a.set_death_recap(recap)
    a.set_time(t_dead)
    a.fire("PLAYER_DEAD")
    if alive:
        a.set_time(t_alive)
        a.fire("PLAYER_ALIVE")


def _only(a):
    rows = a.deaths()
    assert len(rows) == 1, rows
    return rows[0]


# ==================================== the killer mapping ====================================

def test_a_melee_killer_is_identified_by_guid_and_never_by_name():
    a = boot()
    _die(a, R1)
    row = _only(a)
    assert row["killerGuid"] == THORN
    assert row.get("killerName") is None
    assert row.get("spellId") is None and row.get("spellName") is None


def test_the_recaps_garbled_source_name_is_stored_in_no_field():
    a = boot()
    a.set_spell(6535, "Lightning Cloud")
    _die(a, R2)
    row = _only(a)
    assert row["killerGuid"] == STORM
    assert not any(isinstance(v, str) and "Bloodscar" in v for v in row.values())
    assert row.get("killerName") is None


def test_the_first_entry_is_the_killer_and_later_entries_are_ignored():
    a = boot()
    a.set_spell(6535, "Lightning Cloud")
    _die(a, R2)
    row = _only(a)
    assert row["killerGuid"] == STORM
    assert row["spellId"] == 6535 and row["spellName"] == "Lightning Cloud"


def test_the_spell_name_is_read_from_the_id_not_from_the_recaps_name_field():
    a = boot()
    a.set_spell(6535, "Lightning Cloud")
    _die(a, R2)
    assert _only(a)["spellName"] == "Lightning Cloud"
    assert 6535 in a.spell_name_calls()


def test_a_spell_id_the_client_cannot_name_stores_the_id_with_no_name():
    a = boot()
    _die(a, [_e("SPELL_DAMAGE", STORM, spell_id=999999, spell_name="Recap Name")])
    row = _only(a)
    assert row["spellId"] == 999999 and row.get("spellName") is None


@pytest.mark.parametrize("event,carries", [
    ("SPELL_DAMAGE", True), ("SPELL_PERIODIC_DAMAGE", True), ("RANGE_DAMAGE", True),
    ("SWING_DAMAGE", False), ("ENVIRONMENTAL_DAMAGE", False)])
def test_a_spell_is_written_only_for_spell_and_range_damage(event, carries):
    a = boot()
    a.set_spell(9532, "Lightning Bolt")
    guid = None if event == "ENVIRONMENTAL_DAMAGE" else STORM
    _die(a, [_e(event, guid, spell_id=9532, spell_name="Recap Name")])
    row = _only(a)
    if carries:
        assert row["spellId"] == 9532 and row["spellName"] == "Lightning Bolt"
    else:
        assert row.get("spellId") is None and row.get("spellName") is None


def test_an_environmental_death_names_the_environment_marker():
    a = boot()
    _die(a, ENV_RECAP)
    row = _only(a)
    assert row.get("killerGuid") is None and row["killerName"] == ENV
    assert row.get("spellId") is None and row.get("spellName") is None


def test_an_environmental_entry_with_a_garbled_source_name_is_still_the_marker():
    a = boot()
    _die(a, [{"event": "ENVIRONMENTAL_DAMAGE", "sourceName": "Falling Supreme",
              "timestamp": T3}])
    assert _only(a)["killerName"] == ENV


def test_a_non_environmental_entry_with_no_guid_has_no_killer_name():
    a = boot()
    _die(a, [_e("SWING_DAMAGE", None, "Somebody")])
    row = _only(a)
    assert row.get("killerGuid") is None and row.get("killerName") is None


@pytest.mark.parametrize("recap", [[], None, "error"], ids=["empty", "nil", "raises"])
def test_an_empty_or_unreadable_recap_writes_the_death_with_no_killer(recap):
    a = boot()
    _die(a, recap)
    row = _only(a)
    for key in ("killerGuid", "killerName", "spellId", "spellName"):
        assert row.get(key) is None, key
    assert row["ts"] == 1000 and row["rezTs"] == 1060


def test_the_recap_is_read_with_no_arguments_and_only_when_the_player_dies():
    a = boot()
    a.set_death_recap(R1)
    a.fire("PLAYER_ALIVE")
    a.fire("PLAYER_UNGHOST")
    assert a.death_recap_calls() == []
    a.fire("PLAYER_DEAD")
    assert a.death_recap_calls() == [()]


def test_the_emitted_death_keys_stay_within_the_death_shape():
    a = boot()
    a.set_spell(6535, "Lightning Cloud")
    _die(a, R2)
    assert set(_only(a)) <= {"ts", "level", "zone", "subzone", "x", "y", "mapid", "killerGuid",
                             "killerName", "spellId", "spellName", "rezTs", "releaseTs", "rezRule"}


# ================================= a death is written once =================================

@pytest.mark.parametrize("sequence", ["dup-then-alive", "alive-then-dup", "dup-then-logout"])
def test_a_player_dead_twice_for_one_recap_writes_one_death(sequence):
    a = boot()
    a.set_death_recap(R1)
    a.set_time(1000)
    a.fire("PLAYER_DEAD")
    a.advance(0.26)
    a.set_time(1001)
    if sequence == "alive-then-dup":
        a.fire("PLAYER_ALIVE")
        a.set_time(1002)
        a.fire("PLAYER_DEAD")
        a.set_time(1060)
        a.fire("PLAYER_ALIVE")
    elif sequence == "dup-then-alive":
        a.fire("PLAYER_DEAD")
        a.set_time(1060)
        a.fire("PLAYER_ALIVE")
    else:
        a.fire("PLAYER_DEAD")
        a.logout()
    row = _only(a)
    assert row["ts"] == 1000
    assert row["killerGuid"] == THORN


def test_the_duplicate_keeps_the_first_rez_time_and_killer():
    a = boot()
    a.set_death_recap(R1)
    a.set_time(1000)
    a.fire("PLAYER_DEAD")
    a.set_time(1001)
    a.fire("PLAYER_DEAD")
    a.set_time(1060)
    a.fire("PLAYER_ALIVE")
    row = _only(a)
    assert row["ts"] == 1000 and row["rezTs"] == 1060


def test_a_logout_with_the_death_open_writes_one_row_with_no_rez_time():
    a = boot()
    _die(a, R1, alive=False)
    a.logout()
    row = _only(a)
    assert row["ts"] == 1000 and row.get("rezTs") is None


def test_a_later_death_with_a_new_recap_is_a_second_row_with_its_own_killer():
    a = boot()
    a.set_spell(6535, "Lightning Cloud")
    _die(a, R1, 1000, 1060)
    _die(a, R2, 2000, 2060)
    _die(a, R2, 2100, 2160)             # the same recap again: the same death
    rows = a.deaths()
    assert len(rows) == 2
    assert rows[0]["killerGuid"] == THORN and rows[1]["killerGuid"] == STORM
    assert rows[1]["spellId"] == 6535


def test_the_identity_is_the_newest_entrys_timestamp_only():
    a = boot()
    _die(a, [_e(ts=T2), _e(ts=T1)], 1000, 1060)
    _die(a, [_e(ts=T3), _e(ts=T2), _e(ts=T1)], 2000, 2060)
    assert len(a.deaths()) == 2, "older entries reappearing do not make a new recap the old death"
    other = boot()
    _die(other, [_e(guid=THORN, ts=T1)], 1000, 1060)
    _die(other, [_e(guid=STORM, ts=T1), _e(ts=T1 - 1)], 2000, 2060)
    assert len(other.deaths()) == 1, "the same newest timestamp is the same death"


def test_two_deaths_with_empty_recaps_are_two_rows():
    a = boot()
    _die(a, [], 1000, 1060)
    _die(a, [], 2000, 2060)
    rows = a.deaths()
    assert len(rows) == 2
    assert all(r.get("killerGuid") is None for r in rows)


def test_a_second_player_dead_while_a_death_is_open_is_a_no_op_whatever_the_recap_holds():
    """R6: 0114's rule, even when the second read carries a different recap."""
    a = boot()
    a.set_death_recap(R1)
    a.set_time(1000)
    a.fire("PLAYER_DEAD")
    a.set_death_recap(R2)
    a.set_time(1005)
    a.fire("PLAYER_DEAD")
    a.set_time(1060)
    a.fire("PLAYER_ALIVE")
    row = _only(a)
    assert row["ts"] == 1000 and row["killerGuid"] == THORN


def test_the_death_identity_does_not_survive_a_reload():
    a = boot()
    _die(a, R1, 1000, 1060)
    a.reload()
    a.login()
    _die(a, R1, 2000, 2060)
    assert len(a.deaths()) == 2


def test_no_identity_key_is_persisted_in_the_saved_variables():
    a = boot()
    _die(a, R1)
    assert "1791407724" not in a.saved_variables_text()


# ===================================== secret values (D6) =====================================

def test_a_secret_source_guid_is_stored_nil_and_the_death_is_written():
    a = boot()
    _die(a, [_e(guid="secret")])
    row = _only(a)
    assert row.get("killerGuid") is None and row.get("killerName") is None


def test_a_secret_spell_id_is_stored_nil_and_never_read():
    a = boot()
    _die(a, [_e("SPELL_DAMAGE", STORM, spell_id="secret")])
    row = _only(a)
    assert row.get("spellId") is None and row.get("spellName") is None
    assert "secret" not in a.spell_name_calls()
    assert row["killerGuid"] == STORM


def test_a_secret_event_name_writes_no_spell_and_the_death_is_still_written():
    a = boot()
    a.set_spell(6535, "Lightning Cloud")
    _die(a, [_e("secret", STORM, spell_id=6535)])
    row = _only(a)
    assert row.get("spellId") is None and row.get("spellName") is None
    assert row["ts"] == 1000


def test_a_secret_newest_timestamp_gives_the_death_no_identity_so_each_is_a_new_death():
    """R6."""
    a = boot()
    _die(a, [_e(ts="secret")], 1000, 1060)
    _die(a, [_e(ts="secret")], 2000, 2060)
    assert len(a.deaths()) == 2
    assert all(r["killerGuid"] == THORN for r in a.deaths())
