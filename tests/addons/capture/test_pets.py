"""ADR 0394 pass 1, part 2 -- the Warlock pets facet, Lua addon side (red phase, ADR 0139).

Ironledger_Capture gains `addons/Ironledger_Capture/Pets.lua`, which writes a latest-wins `["pets"]`
section: one record per demon the character has had out, keyed `family:<id>` (the second return of
`UnitCreatureFamily("pet")`), with `activeKey` naming the demon out at the last read. Specs drive
the REAL addon through `tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Ground truth for every API shape is the in-game measurement
`tests/client_profiles/measurements/forever_beta_1.60.1.70338_warlock_pets.json` (a level 17 Warlock,
Imp and Voidwalker). Orchestrator rulings this file pins (R-numbers are the plan's):
  R1  `creatureId` comes from `ns.parseGuid` and only when its kind is `Pet`.
  R2  `stats.dmgSpeed` is the first return of `UnitAttackSpeed("pet")`; that accessor is part of the
      `pets.stats` capture requirements.
  R3  A record is written only for a Warlock: `UnitClass("player")`'s third return == 9. A missing
      or secret class id writes nothing and reports nothing (a class without pets is no gap).
  R4  Identity is `family:<id>`; a pet with no family id (unidentifiable) writes no record.
  R5  No `["pets"]` section exists until a first record is written. Dismissal (`HasPetUI()` false)
      with a section present sets `activeKey = nil` and keeps every record.
  R6  A secret value anywhere in the pet read skips the whole read (no write, `activeKey`
      unchanged). A non-secret stat accessor that is absent or raises is named in `stats.degraded`
      and the record is still written. An empty book or bar answer writes `spells = {}`.
  R7  The bar stores all ten slots; an empty slot is `bar[i] = {}`.
  R8  Every successful read replaces the record whole and sets `lastSeen`; `firstSeen` is kept.

Harness added this pass (all additive; see the docstrings in `wow_addon_harness.py`): `ns_call`,
`set_class`, `set_pet_unit`, `set_pet_unit_secret`, `dismiss_pet`, `set_pet_book`, `pet_book_calls`,
`set_pet_bar`, `set_pet_stats`, `set_pet_stat_secret`, `set_pet_stat_absent`, `pet_stat_calls`,
`pets`; the pet accessors are unit-aware (`unit == "pet"`) and the player path is unchanged.

Tags: [RED] fails today because `Pets.lua` does not exist; [GUARD] passes today and must stay
green. Lens origin in brackets: L1 contract, L2 adversarial, L3 stateful.
"""
from __future__ import annotations

import copy
import re

import pytest

from tests.wow_addon_harness import addon_dir, load_addon

LUA_DIR = addon_dir()

# -- measured fixtures ------------------------------------------------------------------

IMP_GUID = "Pet-0-6782-1-167934-416-01002E5192"
VW_GUID = "Pet-0-4615-1-126544-1860-010030CD18"
VW_GUID_RESUMMON = "Pet-0-6782-1-167934-1860-010030CD18"

IMP = dict(guid=IMP_GUID, name="Gelmir", family_name="Imp", family_id=23)
VOIDWALKER = dict(guid=VW_GUID, name="Helkath", family_name="Voidwalker", family_id=16)

FIREBOLT_2 = {"spellID": 7799, "actionID": 3238010487, "name": "Firebolt", "subName": "Rank 2",
              "isPassive": False}
FIREBOLT_3 = {"spellID": 7800, "actionID": 3238010488, "name": "Firebolt", "subName": "Rank 3",
              "isPassive": False}
BLOOD_PACT = {"spellID": 6307, "actionID": 3238008995, "name": "Blood Pact", "subName": "Rank 1",
              "isPassive": False}
SACRIFICE = {"spellID": 7812, "actionID": 16785028, "name": "Sacrifice", "subName": "Rank 1",
             "isPassive": False}
TORMENT = {"spellID": 3716, "actionID": 3238006404, "name": "Torment", "subName": "Rank 1",
           "isPassive": False}
# Commands and stances are listed with spellID nil (measured) and are not abilities.
ATTACK_CMD = {"actionID": 117440514, "name": "Attack", "subName": "", "isPassive": False}
PASSIVE_STANCE = {"actionID": 100663296, "name": "Passive", "subName": "", "isPassive": False}

IMP_BOOK = [ATTACK_CMD, FIREBOLT_2, BLOOD_PACT, PASSIVE_STANCE]
VW_BOOK = [ATTACK_CMD, SACRIFICE, TORMENT, PASSIVE_STANCE]


def _expected_spell(entry: dict) -> dict:
    return {"spellId": entry["spellID"], "actionId": entry["actionID"], "name": entry["name"],
            "subName": entry["subName"], "passive": False}


# The measured Imp bar (rows 18:52:41): tokens, two abilities with autocast, two empty slots.
IMP_BAR = {
    1: {"name": "PET_ACTION_ATTACK", "isToken": True},
    2: {"name": "PET_ACTION_FOLLOW", "isToken": True},
    3: {"name": "PET_ACTION_MOVE_TO", "isToken": True},
    4: {"name": "Firebolt", "spellID": 7799, "autoCastAllowed": True, "autoCastEnabled": True},
    5: {"name": "Blood Pact", "spellID": 6307, "autoCastAllowed": True, "autoCastEnabled": True},
    6: None,
    7: None,
    8: {"name": "PET_MODE_ASSIST", "isToken": True},
    9: {"name": "PET_MODE_DEFENSIVEASSIST", "isToken": True},
    10: {"name": "PET_MODE_PASSIVE", "isToken": True},
}
VW_BAR = {
    1: {"name": "PET_ACTION_ATTACK", "isToken": True},
    4: {"name": "Torment", "spellID": 3716, "autoCastAllowed": True, "autoCastEnabled": False},
    10: {"name": "PET_MODE_PASSIVE", "isToken": True},
}

# The measured Voidwalker sheet (rows 18:46:16): armor base 1022 effective 1138, AP 56/3/0.
VW_STATS = dict(armor=1138, armorPosBuff=116, apBase=56, apPos=3, apNeg=0,
                dmgMin=9.9880294799805, dmgMax=13.194944381714,
                dmgOffMin=4.9940147399902, dmgOffMax=6.5974721908569,
                spellPower=2, petHit=0, petSpellHit=0, petMeleeHaste=0, spellHaste=0,
                fireRes=0, natureRes=0, frostRes=0, shadowRes=0, arcaneRes=0)

DEMONS = {
    "imp": (IMP, IMP_BOOK, IMP_BAR, {}),
    "voidwalker": (VOIDWALKER, VW_BOOK, VW_BAR, VW_STATS),
}


# -- helpers ----------------------------------------------------------------------------

def _warlock(**boot_kw):
    """A Forever-profile boot whose player is a Warlock (class token + classID 9)."""
    a = load_addon(client="forever", **boot_kw)
    a.set_class("WARLOCK", 9)
    return a


def _summon(a, who="imp", ts=1000, level=17, hp_max=300, power_max=400, power_type=0, **unit_kw):
    """Stage a demon (unit, book, bar, stat sheet) at `ts` without firing any event."""
    unit, book, bar, stats = DEMONS[who]
    a.set_time(ts)
    a.set_pet_unit(unit["guid"], unit["name"], unit["family_name"], unit["family_id"], level=level,
                   hp_max=hp_max, power_max=power_max, power_type=power_type, **unit_kw)
    a.set_pet_book(book)
    a.set_pet_bar(bar)
    a.set_pet_stats(**stats)


def _read(a, event="UNIT_PET"):
    """Deliver one trigger event and settle the debounced read."""
    if event == "UNIT_PET":
        a.fire("UNIT_PET", "player")
    else:
        a.fire(event)
    a.flush_timers()


def _pets(a):
    """The written `["pets"]` section; a missing section is a clean assertion failure."""
    p = a.pets()
    assert p is not None, "no ['pets'] section was written"
    return p


def _rec(a, key):
    pets = _pets(a)["pets"]
    assert key in pets, f"no record {key!r}; records: {sorted(pets)}"
    return pets[key]


def _walk(obj):
    """Every (key, value) leaf and key under a nested dict/list."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk(v)


# -- 1. registration -----------------------------------------------------------------------

def test_pets_lua_is_listed_after_the_core_file_and_all_trigger_events_register():
    """[RED] L1/L2: `Pets.lua` is toc-listed after `Ironledger_Capture.lua` (and Legacy's neighbours),
    and the six read triggers plus the secret re-arm event are registered on Forever."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "Pets.lua" in toc
    assert toc.index("Pets.lua") > toc.index("Ironledger_Capture.lua")
    a = load_addon(client="forever")
    for event in ("UNIT_PET", "PET_BAR_UPDATE", "SPELLS_CHANGED", "PET_UI_UPDATE",
                  "PET_STATS_UPDATE", "LOCALPLAYER_PET_RENAMED", "PLAYER_REGEN_ENABLED"):
        assert a.is_registered(event), event


# -- 2. the record -------------------------------------------------------------------------

def test_summoned_imp_writes_the_whole_record_after_the_debounce():
    """[RED] L1/L3: nothing is written before the debounce settles; then the Imp's record carries
    kind/key, family name, the creature id parsed from the `Pet-` GUID, name, level, hp/power maxima,
    first/last seen, and the book's abilities in book order (commands and stances, which carry no
    spellID, are not spells). `activeKey` names the demon."""
    a = _warlock()
    _summon(a, "imp", ts=1000, hp_max=300, power_max=400, power_type=0)
    a.fire("UNIT_PET", "player")
    assert a.pets() is None
    a.flush_timers()
    p = _pets(a)
    assert p["activeKey"] == "family:23"
    assert set(p["pets"]) == {"family:23"}
    rec = p["pets"]["family:23"]
    assert rec["kind"] == "family" and rec["key"] == 23
    assert rec["familyName"] == "Imp" and rec["creatureId"] == 416 and rec["name"] == "Gelmir"
    assert rec["level"] == 17 and rec["hpMax"] == 300 and rec["powerMax"] == 400
    assert rec["powerType"] == 0
    assert rec["firstSeen"] == 1000 and rec["lastSeen"] == 1000
    assert rec["spells"] == [_expected_spell(FIREBOLT_2), _expected_spell(BLOOD_PACT)]


def test_the_pet_book_is_read_from_the_pet_bank_only():
    """[RED] L2/L3: the book is read with bank 1 (`Enum.SpellBookSpellBank.Pet`); the harness answers
    nothing for any other bank, so a wrong-bank read would store no spells."""
    a = _warlock()
    _summon(a)
    _read(a)
    calls = a.pet_book_calls()
    assert calls and all(bank == 1 for _slot, bank in calls)
    assert len(_rec(a, "family:23")["spells"]) == 2


def test_pet_bar_stores_tokens_abilities_with_autocast_and_empty_slots():
    """[RED] L1/L2/L3 (R7): all ten slots are stored. A token slot keeps its token name and
    `isToken` and has no spell id; an ability slot keeps its rank-specific spell id and both
    autocast flags; an empty slot is an empty record."""
    a = _warlock()
    _summon(a)
    _read(a)
    bar = _rec(a, "family:23")["bar"]
    assert sorted(bar) == list(range(1, 11))
    assert bar[1]["name"] == "PET_ACTION_ATTACK" and bar[1]["isToken"] is True
    assert "spellId" not in bar[1] and not bar[1].get("autoCastAllowed")
    assert bar[4]["spellId"] == 7799 and bar[4]["name"] == "Firebolt"
    assert not bar[4].get("isToken")
    assert bar[4]["autoCastAllowed"] is True and bar[4]["autoCastEnabled"] is True
    assert bar[5]["spellId"] == 6307
    assert bar[6] == {} and bar[7] == {}
    assert bar[10]["name"] == "PET_MODE_PASSIVE" and bar[10]["isToken"] is True


def test_autocast_flag_combinations_are_stored_independently():
    """[RED] L2: allowed-without-enabled and neither are distinct states."""
    a = _warlock()
    _summon(a)
    a.set_pet_bar({4: {"name": "Firebolt", "spellID": 7799, "autoCastAllowed": True,
                       "autoCastEnabled": False},
                   5: {"name": "Blood Pact", "spellID": 6307, "autoCastAllowed": False,
                       "autoCastEnabled": False}})
    _read(a)
    bar = _rec(a, "family:23")["bar"]
    assert bar[4]["autoCastAllowed"] is True and bar[4]["autoCastEnabled"] is False
    assert not bar[5].get("autoCastAllowed") and not bar[5].get("autoCastEnabled")


def test_an_autocast_toggle_between_summons_is_picked_up_by_pet_bar_update_alone():
    """[RED] L3: PET_BAR_UPDATE refreshes the autocast flags without any summon."""
    a = _warlock()
    _summon(a)
    _read(a)
    assert _rec(a, "family:23")["bar"][4]["autoCastEnabled"] is True
    a.set_time(1500)
    a.set_pet_bar({**IMP_BAR, 4: {**IMP_BAR[4], "autoCastEnabled": False}})
    _read(a, "PET_BAR_UPDATE")
    bar = _rec(a, "family:23")["bar"]
    assert bar[4]["autoCastAllowed"] is True and bar[4]["autoCastEnabled"] is False
    assert _rec(a, "family:23")["lastSeen"] == 1500


def test_stats_are_stored_per_return_with_the_effective_armor():
    """[RED] L1/L2/L3 (R2): armor is the EFFECTIVE return (362, not the 246 base); attack power is
    stored as base/pos/neg and never summed; damage is min/max; `dmgSpeed` is
    `UnitAttackSpeed("pet")`'s first return; spell power, both hits and both hastes come from their own
    accessors; resistances map schools 2..6; a clean read has an empty `degraded` list."""
    a = _warlock()
    _summon(a)
    a.set_pet_stats(armor=362, armorPosBuff=116, apBase=44, apPos=3, apNeg=0,
                    dmgMin=18.777730941772, dmgMax=24.768741607666, attackSpeed=1.5,
                    spellPower=2, petHit=5, petSpellHit=6, petMeleeHaste=7, spellHaste=8,
                    fireRes=10, natureRes=20, frostRes=30, shadowRes=40, arcaneRes=50)
    _read(a)
    s = _rec(a, "family:23")["stats"]
    assert s["armor"] == 362
    assert (s["apBase"], s["apPos"], s["apNeg"]) == (44, 3, 0)
    assert s["dmgMin"] == pytest.approx(18.777730941772)
    assert s["dmgMax"] == pytest.approx(24.768741607666)
    assert s["dmgSpeed"] == 1.5
    assert s["spellPower"] == 2 and s["meleeHit"] == 5 and s["spellHit"] == 6
    assert s["meleeHaste"] == 7 and s["spellHaste"] == 8
    assert s["res"] == {2: 10, 3: 20, 4: 30, 5: 40, 6: 50}
    assert s["degraded"] == []


def test_the_measured_voidwalker_sheet_is_stored_per_return():
    """[RED] L2: the measured Voidwalker values land per return (armor 1138 not 1022, AP 56/3/0)."""
    a = _warlock()
    _summon(a, "voidwalker")
    _read(a)
    rec = _rec(a, "family:16")
    assert rec["kind"] == "family" and rec["key"] == 16
    assert rec["familyName"] == "Voidwalker" and rec["creatureId"] == 1860
    s = rec["stats"]
    assert s["armor"] == 1138
    assert (s["apBase"], s["apPos"], s["apNeg"]) == (56, 3, 0)
    assert s["dmgMin"] == pytest.approx(9.9880294799805)
    assert s["dmgMax"] == pytest.approx(13.194944381714)
    assert sorted(s["res"]) == [2, 3, 4, 5, 6]


def test_the_pet_sheet_never_stores_crit_or_the_players_numbers():
    """[RED] L1/L2/L3: the client's pet crit line is the PLAYER's crit, so no crit and no movement
    speed key exists anywhere under `pets`, no value equals a staged player crit, the stat keys are
    exactly the pet sheet, and the pet's armor is the pet's, not the player's."""
    a = _warlock()
    a.set_stats(meleeCritPct=7.5, rangedCritPct=8.5, armor=3500, ap=220, hpMax=9999, manaMax=8888)
    for school in range(1, 8):
        a.set_school_stat(school, spell_power=9, crit_pct=9.5)
    _summon(a, hp_max=420, power_max=0)
    _read(a)
    p = _pets(a)
    keys = {str(k).lower() for k, _v in _walk(p)}
    assert not any("crit" in k or "movement" in k for k in keys), sorted(keys)
    leaves = [v for _k, v in _walk(p) if isinstance(v, (int, float)) and not isinstance(v, bool)]
    assert not ({7.5, 8.5, 9.5} & set(leaves))
    stats = _rec(a, "family:23")["stats"]
    assert set(stats) <= {"armor", "apBase", "apPos", "apNeg", "dmgMin", "dmgMax", "dmgSpeed",
                          "spellPower", "meleeHit", "spellHit", "meleeHaste", "spellHaste",
                          "res", "degraded"}
    assert stats["armor"] == 362 and stats["apBase"] == 44
    rec = _rec(a, "family:23")
    assert rec["hpMax"] == 420 and rec["powerMax"] == 0


# -- 3. identity ---------------------------------------------------------------------------

def test_a_second_demon_adds_a_record_and_leaves_the_first_untouched():
    """[RED] L1/L3: each demon keeps its own record; `activeKey` follows the one out; the first
    demon's record is exactly as last read."""
    a = _warlock()
    _summon(a, "imp", ts=1000)
    _read(a)
    first = copy.deepcopy(_rec(a, "family:23"))
    _summon(a, "voidwalker", ts=2000)
    _read(a)
    p = _pets(a)
    assert set(p["pets"]) == {"family:23", "family:16"}
    assert p["activeKey"] == "family:16"
    assert p["pets"]["family:23"] == first
    vw = p["pets"]["family:16"]
    assert vw["creatureId"] == 1860 and vw["familyName"] == "Voidwalker"
    assert vw["firstSeen"] == 2000 and vw["lastSeen"] == 2000


def test_a_resummon_with_a_changed_guid_keeps_one_record_and_the_creature_id():
    """[RED] L2: the server and zone parts of the GUID change on a re-summon; the family id is the key,
    so there is still one record per demon and its creature id is unchanged."""
    a = _warlock()
    _summon(a, "voidwalker", ts=1000)
    _read(a)
    _summon(a, "imp", ts=1500)
    _read(a)
    a.set_time(2000)
    a.set_pet_unit(VW_GUID_RESUMMON, "Helkath", "Voidwalker", 16)
    a.set_pet_book(VW_BOOK)
    a.set_pet_bar(VW_BAR)
    _read(a)
    p = _pets(a)
    assert set(p["pets"]) == {"family:16", "family:23"}
    assert p["activeKey"] == "family:16"
    assert p["pets"]["family:16"]["creatureId"] == 1860
    assert p["pets"]["family:16"]["firstSeen"] == 1000


def test_rename_updates_the_name_in_place_and_keeps_identity_and_first_seen():
    """[RED] L1/L2/L3: a rename changes the stored name only. One record, same key, firstSeen kept,
    lastSeen moved."""
    a = _warlock()
    _summon(a, "imp", ts=1000)
    _read(a)
    a.set_time(1500)
    a.set_pet_unit(IMP_GUID, "Gelly", "Imp", 23)
    _read(a, "LOCALPLAYER_PET_RENAMED")
    p = _pets(a)
    assert set(p["pets"]) == {"family:23"}
    rec = p["pets"]["family:23"]
    assert rec["name"] == "Gelly" and rec["firstSeen"] == 1000 and rec["lastSeen"] == 1500


def test_an_unidentifiable_pet_writes_no_record_and_leaves_prior_records_alone():
    """[RED] L2/L3 (R4): no family id, or no family at all, writes nothing. With no earlier record there
    is no section; with one, it is untouched."""
    a = _warlock()
    a.set_pet_unit(IMP_GUID, "Gelmir", "Imp", None)
    _read(a)
    assert a.pets() is None
    a.set_pet_unit(IMP_GUID, "Gelmir", None, None)
    _read(a)
    assert a.pets() is None
    b = _warlock()
    _summon(b, "voidwalker", ts=1000)
    _read(b)
    saved = copy.deepcopy(_pets(b)["pets"])
    b.set_time(2000)
    b.set_pet_unit(IMP_GUID, "Gelmir", "Imp", None)
    _read(b)
    assert _pets(b)["pets"] == saved
    assert not any(str(k).startswith("family:nil") or k == "family:0" for k in _pets(b)["pets"])


@pytest.mark.parametrize("guid", ["garbage", "Creature-0-1-2-3-416-0A", None])
def test_a_missing_or_wrong_kind_guid_degrades_only_the_creature_id(guid):
    """[RED] L2 (R4/R1): the creature id is read only from a `Pet-` GUID. A malformed, Creature- or
    absent GUID still records the pet, with `creatureId` absent."""
    a = _warlock()
    _summon(a)
    a.set_pet_unit(guid, "Gelmir", "Imp", 23)
    _read(a)
    rec = _rec(a, "family:23")
    assert rec["familyName"] == "Imp" and "creatureId" not in rec


# -- 4. timestamps, latest-wins ------------------------------------------------------------

def test_first_seen_is_kept_last_seen_advances_and_every_read_replaces_the_record_whole():
    """[RED] L2/L3 (R8): firstSeen is immutable across reads, lastSeen follows each read, and a later
    read replaces spells, bar and stats wholesale (a higher rank displaces the lower one; a slot that
    emptied is `{}`; the old stats are gone)."""
    a = _warlock()
    _summon(a, "imp", ts=1000)
    a.set_pet_stats(armor=362)
    _read(a)
    assert (_rec(a, "family:23")["firstSeen"], _rec(a, "family:23")["lastSeen"]) == (1000, 1000)
    a.set_time(1000)
    _read(a, "SPELLS_CHANGED")
    assert _rec(a, "family:23")["lastSeen"] == 1000
    a.set_time(5000)
    a.set_pet_book([ATTACK_CMD, FIREBOLT_3, PASSIVE_STANCE])
    a.set_pet_bar({**IMP_BAR, 5: None})
    a.set_pet_stats(armor=400)
    _read(a, "SPELLS_CHANGED")
    rec = _rec(a, "family:23")
    assert rec["firstSeen"] == 1000 and rec["lastSeen"] == 5000
    assert rec["spells"] == [_expected_spell(FIREBOLT_3)]
    assert rec["bar"][5] == {} and rec["bar"][4]["spellId"] == 7799
    assert rec["stats"]["armor"] == 400


def test_a_new_grimoire_rank_replaces_the_book_entry_at_the_next_read():
    """[RED] L2/L3: the addon holds only what the book shows now; the rank upgrade is recorded at the
    first read that shows it and the lower rank is gone from the addon record."""
    a = _warlock()
    _summon(a, "imp", ts=1000)
    _read(a)
    a.set_time(1500)
    a.set_pet_book([ATTACK_CMD, FIREBOLT_3, BLOOD_PACT, PASSIVE_STANCE])
    _read(a, "SPELLS_CHANGED")
    ids = [s["spellId"] for s in _rec(a, "family:23")["spells"]]
    assert ids == [7800, 6307]
    assert _rec(a, "family:23")["lastSeen"] == 1500


# -- 5. book and bar edge cases ------------------------------------------------------------

def test_an_empty_book_and_an_empty_bar_still_write_the_record():
    """[RED] L1/L3 (R6/R7): a demon that knows nothing yet is a record with `spells = {}` and ten empty
    slots, not a failure."""
    for book_kw in ({"entries": []}, {"entries": [], "count": 0}):
        a = _warlock()
        _summon(a)
        a.set_pet_book(**book_kw)
        a.set_pet_bar({})
        _read(a)
        rec = _rec(a, "family:23")
        assert rec["spells"] == []
        assert rec["bar"] == {i: {} for i in range(1, 11)}


def test_odd_book_entries_do_not_break_the_record():
    """[RED] L2: an entry the client answers nil for is skipped and the others are kept; a nil
    `isPassive` is stored as false, not nil; a nil `subName` is stored without error."""
    a = _warlock()
    _summon(a)
    a.set_pet_book([FIREBOLT_2, None, {"spellID": 6307, "actionID": 3238008995,
                                       "name": "Blood Pact"}], count=3)
    _read(a)
    spells = _rec(a, "family:23")["spells"]
    assert [s["spellId"] for s in spells] == [7799, 6307]
    assert spells[1]["passive"] is False
    assert spells[1].get("subName") in (None, "")


# -- 6. triggers ---------------------------------------------------------------------------

@pytest.mark.parametrize("event", ["UNIT_PET", "PET_BAR_UPDATE", "SPELLS_CHANGED",
                                   "PET_UI_UPDATE", "PET_STATS_UPDATE", "LOCALPLAYER_PET_RENAMED"])
def test_each_trigger_event_arms_one_debounced_read(event):
    """[RED] L1/L3: every trigger yields a read only after the debounce settles."""
    a = _warlock()
    _summon(a)
    if event == "UNIT_PET":
        a.fire("UNIT_PET", "player")
    else:
        a.fire(event)
    assert a.pets() is None
    a.flush_timers()
    assert "family:23" in _pets(a)["pets"]


def test_an_event_burst_collapses_into_one_settled_read_on_the_stats_debounce():
    """[RED] L2/L3: the five events one summon produces arm exactly the timers one event arms (a 0.5
    second settle) and the pet accessors are read exactly as often as for a single event."""
    single = _warlock()
    _summon(single)
    before = len(single.pending_timer_delays())
    single.fire("UNIT_PET", "player")
    single_new = single.pending_timer_delays()[before:]
    single.flush_timers()
    reads = single.pet_stat_calls("UnitArmor")
    assert reads >= 1 and 0.5 in single_new

    burst = _warlock()
    _summon(burst)
    before = len(burst.pending_timer_delays())
    burst.fire("UNIT_PET", "player")
    for event in ("PET_BAR_UPDATE", "SPELLS_CHANGED", "PET_UI_UPDATE", "PET_STATS_UPDATE"):
        burst.fire(event)
    assert burst.pending_timer_delays()[before:] == single_new
    burst.flush_timers()
    assert burst.pet_stat_calls("UnitArmor") == reads
    assert set(_pets(burst)["pets"]) == {"family:23"}


def test_unit_pet_for_another_unit_does_not_arm_a_read():
    """[RED] L1/L2/L3: a party member's or target's UNIT_PET never reads the player's pet."""
    a = _warlock()
    _summon(a)
    before = len(a.pending_timer_delays())
    a.fire("UNIT_PET", "target")
    a.fire("UNIT_PET", "party1")
    a.fire("UNIT_PET")
    assert a.pending_timer_delays()[before:] == []
    a.flush_timers()
    assert a.pets() is None
    assert a.pet_stat_calls("UnitArmor") == 0
    _read(a)                        # control: the player's own UNIT_PET does read the pet
    assert "family:23" in _pets(a)["pets"]


# -- 7. the class gate ---------------------------------------------------------------------

@pytest.mark.parametrize("token,class_id", [("MAGE", 8), ("PRIEST", 5)])
def test_a_class_other_than_warlock_writes_no_pets_section(token, class_id):
    """[GUARD] L1/L2/L3 (R3): a class without pets writes nothing and reports no capture gap. (The
    Hunter, once excluded here, writes its own petNumber record since ADR 0397.)"""
    a = load_addon(client="forever")
    a.set_class(token, class_id)
    _summon(a)
    a.login()
    _read(a)
    assert a.pets() is None and "pets" not in a.char()
    assert "pets" not in (a.unavailable() or {})


@pytest.mark.parametrize("class_id", [None, "secret"])
def test_a_missing_or_secret_class_id_writes_nothing_and_reports_nothing(class_id):
    """[GUARD] L2 (R3): a Warlock that cannot be established writes no record and no gap."""
    a = load_addon(client="forever")
    a.set_class("WARLOCK", a.SECRET if class_id == "secret" else None)
    _summon(a)
    a.login()
    _read(a)
    assert a.pets() is None
    assert "pets" not in (a.unavailable() or {})


def test_a_warlock_without_a_pet_ui_writes_no_section():
    """[GUARD] L1/L2/L3: login and every trigger with `HasPetUI()` false leave no section."""
    a = _warlock()
    a.login()
    a.fire("SPELLS_CHANGED")
    a.fire("UNIT_PET", "player")
    a.fire("PET_BAR_UPDATE")
    a.flush_timers()
    assert a.pets() is None and "pets" not in a.char()


def test_a_pet_unit_with_no_pet_ui_is_not_read():
    """[GUARD] L1: the read only runs while `HasPetUI()` answers true."""
    a = _warlock()
    _summon(a, has_ui=False)
    _read(a)
    assert a.pets() is None


# -- 8. dismissal --------------------------------------------------------------------------

def test_dismissing_the_pet_clears_active_key_and_keeps_every_record():
    """[RED] L1/L2/L3 (R5): the dismissal read sets `activeKey = nil` and leaves every record exactly
    as last read (lastSeen unchanged)."""
    a = _warlock()
    _summon(a, "imp", ts=1000)
    _read(a)
    _summon(a, "voidwalker", ts=2000)
    _read(a)
    saved = copy.deepcopy(_pets(a)["pets"])
    a.set_time(3000)
    a.dismiss_pet()
    _read(a)
    p = _pets(a)
    assert p["activeKey"] is None
    assert p["pets"] == saved


# -- 9. secrets (ADR 0332) -----------------------------------------------------------------

_PET_STAT_ACCESSORS = ["UnitArmor", "UnitAttackPower", "UnitDamage", "UnitAttackSpeed",
                       "GetPetSpellBonusDamage", "GetPetHitChanceModifier",
                       "GetPetSpellHitChanceModifier", "GetPetMeleeHaste", "UnitSpellHaste",
                       "UnitResistance", "UnitHealthMax", "UnitPowerMax"]


@pytest.mark.parametrize("accessor", _PET_STAT_ACCESSORS)
def test_one_secret_stat_value_skips_the_whole_read_and_keeps_the_prior_state(accessor):
    """[RED] L2/L3 (R6, ADR 0332): a secret in ANY accessor writes nothing: no new record, `activeKey`
    unchanged, the earlier demon's record untouched, and no secret reaches the saved file."""
    a = _warlock()
    _summon(a, "voidwalker", ts=1000)
    _read(a)
    saved = copy.deepcopy(a.pets())
    assert saved is not None and "family:16" in saved["pets"]    # control: a clean read writes
    _summon(a, "imp", ts=2000)
    a.set_pet_stat_secret(accessor)
    _read(a)
    assert a.pets() == saved
    assert "__secret__" not in a.saved_variables_text()


def test_a_secret_resists_and_a_per_school_secret_also_skip_the_read():
    """[RED] L2 (R6): one school's resistance going secret is enough."""
    a = _warlock()
    _summon(a)
    a.set_pet_stat_secret("UnitResistance(4)")
    _read(a)
    assert a.pets() is None
    a.set_pet_stat_secret("UnitResistance(4)", flag=False)
    _read(a)                        # control: without the secret the same read writes
    assert "family:23" in _pets(a)["pets"]


@pytest.mark.parametrize("what", ["book_name", "book_spell_id", "bar_autocast", "pet_name",
                                  "pet_level", "family"])
def test_a_secret_anywhere_in_the_pet_read_writes_no_record(what):
    """[RED] L2/L3 (D5): the book, the bar, the name, the level and the family identity are all
    secrecy-checked; none is stored partially."""
    a = _warlock()
    _summon(a)
    if what == "book_name":
        a.set_pet_book([{**FIREBOLT_2, "name": a.SECRET}, BLOOD_PACT])
    elif what == "book_spell_id":
        a.set_pet_book([{**FIREBOLT_2, "spellID": a.SECRET}, BLOOD_PACT])
    elif what == "bar_autocast":
        a.set_pet_bar({**IMP_BAR, 4: {**IMP_BAR[4], "autoCastEnabled": a.SECRET}})
    elif what == "pet_name":
        a.set_pet_unit_secret("name")
    elif what == "pet_level":
        a.set_pet_unit_secret("level")
    else:
        a.set_pet_unit_secret("family")
    _read(a)
    assert a.pets() is None
    assert "__secret__" not in a.saved_variables_text()
    _summon(a)                      # control: the same demon, nothing secret, is recorded
    _read(a)
    assert "family:23" in _pets(a)["pets"]


def test_a_skipped_secret_read_re_arms_on_regen_enabled_and_then_writes():
    """[RED] L1/L2/L3 (D5): the restriction lifts, combat ends, PLAYER_REGEN_ENABLED re-arms the
    debounced read and the full record is written; with nothing owed a later PLAYER_REGEN_ENABLED
    arms nothing."""
    a = _warlock()
    _summon(a)
    a.set_pet_stat_secret("UnitArmor")
    _read(a)
    assert a.pets() is None
    a.set_pet_stat_secret("UnitArmor", flag=False)
    before = len(a.pending_timer_delays())
    a.player_regen_enabled()
    assert 0.5 in a.pending_timer_delays()[before:]
    a.flush_timers()
    rec = _rec(a, "family:23")
    assert rec["stats"]["armor"] == 362 and len(rec["spells"]) == 2
    before = len(a.pending_timer_delays())
    a.player_regen_enabled()
    assert a.pending_timer_delays()[before:] == []


def test_a_secret_family_identity_re_arms_on_regen_enabled_too():
    """[RED] L2/L3 (D5): a secret `UnitCreatureFamily` spoils the read the same way, and the retry
    after the restriction lifts writes the demon."""
    a = _warlock()
    _summon(a)
    a.set_pet_unit_secret("family")
    _read(a)
    assert a.pets() is None
    _summon(a)                       # restaging the unit clears the secret
    a.player_regen_enabled()
    a.flush_timers()
    assert _pets(a)["activeKey"] == "family:23"


# -- 10. degraded --------------------------------------------------------------------------

@pytest.mark.parametrize("accessor,missing_keys", [
    ("GetPetMeleeHaste", ("meleeHaste",)),
    ("UnitAttackPower", ("apBase", "apPos", "apNeg")),
    ("UnitAttackSpeed", ("dmgSpeed",)),
    ("GetPetSpellHitChanceModifier", ("spellHit",)),
])
def test_an_absent_stat_accessor_is_named_in_degraded_and_the_record_is_still_written(
        accessor, missing_keys):
    """[RED] L1/L2/L3 (R6): a non-secret accessor that raises names itself in `stats.degraded`; its
    fields are absent; the rest of the sheet, the spells and the bar are all stored."""
    a = _warlock()
    _summon(a)
    a.set_pet_stat_absent(accessor)
    _read(a)
    rec = _rec(a, "family:23")
    assert rec["stats"]["degraded"] == [accessor]
    assert all(k not in rec["stats"] for k in missing_keys)
    assert rec["stats"]["armor"] == 362
    assert len(rec["spells"]) == 2 and rec["bar"][4]["spellId"] == 7799


def test_a_failing_resistance_school_is_named_with_its_school_like_the_player_sheet():
    """[RED] L2/L3 (R6, ADR 0300 D8 naming): one failing school leaves its siblings and names itself
    as `UnitResistance(4)`."""
    a = _warlock()
    _summon(a)
    a.set_pet_stat_absent("UnitResistance(4)")
    _read(a)
    s = _rec(a, "family:23")["stats"]
    assert sorted(s["res"]) == [2, 3, 5, 6]
    assert s["degraded"] == ["UnitResistance(4)"]


def test_two_failing_accessors_are_both_named():
    """[RED] L3: every failing accessor appears once."""
    a = _warlock()
    _summon(a)
    a.set_pet_stat_absent("GetPetMeleeHaste", "UnitSpellHaste")
    _read(a)
    s = _rec(a, "family:23")["stats"]
    assert sorted(s["degraded"]) == ["GetPetMeleeHaste", "UnitSpellHaste"]


# -- 11. the capture-requirements report (ADR 0353) ----------------------------------------

def _report(**boot_kw):
    a = load_addon(client="forever", **boot_kw)
    a.set_class("WARLOCK", 9)
    a.login()
    return a, (a.unavailable() or {})


def test_a_default_forever_boot_reports_no_pet_gap():
    """[GUARD] L1/L2/L3: with every accessor present neither facet is reported."""
    _a, report = _report()
    assert "pets" not in report and "pets.stats" not in report


@pytest.mark.parametrize("absent,facet", [
    ("GetPetActionInfo", "pets"),
    ("C_SpellBook.HasPetSpells", "pets"),
    ("C_SpellBook.GetSpellBookItemInfo", "pets"),
    ("UnitCreatureFamily", "pets"),
    ("HasPetUI", "pets"),
    ("UnitArmor", "pets.stats"),
    ("UnitResistance", "pets.stats"),
    ("UnitAttackSpeed", "pets.stats"),
    ("UnitDamage", "pets.stats"),
])
def test_a_missing_accessor_is_reported_under_its_facet_for_a_warlock(absent, facet):
    """[RED] L1/L2/L3 (D8, R2): the two entries `pets` and `pets.stats` name the missing accessor; the
    other facet stays unreported."""
    _a, report = _report(absent_api=(absent,))
    other = "pets.stats" if facet == "pets" else "pets"
    assert absent in report.get(facet, []), report
    assert other not in report


def test_two_missing_stat_accessors_are_both_named_sorted():
    """[RED] L3: the report lists every missing accessor of the facet."""
    _a, report = _report(absent_api=("GetPetSpellBonusDamage", "GetPetMeleeHaste"))
    assert sorted(report.get("pets.stats", [])) == ["GetPetMeleeHaste", "GetPetSpellBonusDamage"]
    assert "pets" not in report


def test_a_client_that_refuses_unit_pet_reports_the_event():
    """[RED] L1/L3 (D8): the missing trigger is reported as `event:UNIT_PET` under `pets`."""
    _a, report = _report(absent_events=("UNIT_PET",))
    assert "event:UNIT_PET" in report.get("pets", [])


def test_a_class_without_pets_reports_no_gap_even_when_an_accessor_is_missing():
    """[GUARD] L2 (D8, R3): a Mage, or a character whose class id is unknown, has nothing to report."""
    for token, class_id in (("MAGE", 8), (None, None)):
        a = load_addon(client="forever", absent_api=("GetPetActionInfo", "UnitArmor"))
        if token:
            a.set_class(token, class_id)
        a.login()
        report = a.unavailable() or {}
        assert "pets" not in report and "pets.stats" not in report, token


def test_when_the_pets_facet_is_unavailable_nothing_is_written():
    """[RED] L3 (D8): a client that cannot give the pet book leaves no section; the gap is reported
    instead of a half-empty record."""
    a, report = _report(absent_api=("C_SpellBook.HasPetSpells",))
    _summon(a)
    _read(a)
    assert "pets" in report
    assert a.pets() is None
