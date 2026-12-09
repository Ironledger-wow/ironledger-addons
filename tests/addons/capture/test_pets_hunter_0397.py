"""ADR 0397 -- the Hunter pet facets, Lua addon side (red phase, ADR 0139).

Ironledger_Capture's `Pets.lua` (0394) gains the Hunter half: the pet read's class gate widens from
Warlock to Warlock-or-Hunter (R1), a Hunter pet is `kind = "petNumber"` keyed by the slot 1
`C_StableInfo.GetStablePetInfo` `petNumber` (D2), carries a `hunter` sub-table (D1) and a `stableSlot`,
the section carries `stableSlots` (R2), and every debounced Hunter read walks stable slots
1..`Constants.PetConsts.NUM_PET_SLOTS_HUNTER` (D3). Specs drive the REAL addon through
`tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Rulings pinned here (R-numbers are the ADR's):
  R1  `familyName`/`creatureId`/`name`/`level` of a Hunter pet come from the slot 1 `PetInfo`, not the
      GUID or `UnitCreatureFamily`; the pet still gets 0394's spells, bar and stats; `pets` and
      `pets.stats` report for a Hunter; `pets.hunter` and `petStable` report for a Hunter only.
  R2  record key `"petNumber:<n>"`, `stableSlot` on any answered pet, `["pets"].stableSlots`.
  R3  a missing `pets.hunter` accessor drops the sub-table, not the pet; `GetPetLoyalty` answering
      nothing leaves `loyaltyName` out; an empty diet is an empty list.
  R4  a stabled-only record is `familyName, creatureId, name, level, stableSlot, spells (ids only),
      hunter = {loyaltyLevel, happiness, xp, xpNeeded}`, no bar or stats; every read that answers a
      slot advances `lastSeen`; petNumber missing or 0 does not answer; a petNumber in two slots
      keeps the lower slot.
  R5  one secret anywhere in the read skips the whole read and re-arms on PLAYER_REGEN_ENABLED.
  R6  UNIT_PET_EXPERIENCE (any unit), PET_STABLE_SHOW and PET_STABLE_UPDATE arm the one 0.5 s read.

Tags: [RED] fails today because the Hunter half is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import copy

import pytest

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# The GUID's parsed creature id (999) deliberately differs from PetInfo.creatureID (1127), so the
# source of `creatureId` is observable (R1).
FOX_GUID = "Pet-0-6782-1-167934-999-01002E5192"
IMP_GUID = "Pet-0-6782-1-167934-416-01002E5192"
FOX_NUMBER = 4061363
VIXEN_NUMBER = 4061999
BOAR_NUMBER = 4061400
FOX_KEY = f"petNumber:{FOX_NUMBER}"
VIXEN_KEY = f"petNumber:{VIXEN_NUMBER}"
BOAR_KEY = f"petNumber:{BOAR_NUMBER}"

COWER = {"spellID": 1742, "actionID": 3238010000, "name": "Cower", "subName": "Rank 1",
         "isPassive": False}

MEASURED_HUNTER = {"loyaltyName": "Rebellious", "loyaltyLevel": 1, "happiness": 3, "damagePct": 125,
                   "loyaltyRate": 20, "xp": 0, "xpNeeded": 1900, "trainingTotal": 0,
                   "trainingUsed": 0, "diet": ["Meat"]}


def _fox(**kw) -> dict:
    info = dict(petNumber=FOX_NUMBER, creatureID=1127, name="Fox", familyName="Fox", level=10,
                loyaltyName="Rebellious", loyaltyLevel=1, happinessLevel=3, experience=0,
                experienceNeeded=1900, petAbilities=[])
    info.update(kw)
    return info


def _boar(**kw) -> dict:
    info = dict(petNumber=BOAR_NUMBER, creatureID=3098, name="Boar", familyName="Boar", level=5,
                loyaltyLevel=2, happinessLevel=2, experience=40, experienceNeeded=900,
                petAbilities=[])
    info.update(kw)
    return info


def _vixen(**kw) -> dict:
    info = dict(petNumber=VIXEN_NUMBER, creatureID=1127, name="Vixen", familyName="Fox", level=5,
                loyaltyLevel=2, happinessLevel=2, experience=40, experienceNeeded=900,
                petAbilities=[17253])
    info.update(kw)
    return info


def _hunter(**boot_kw):
    """A Forever-profile boot whose player is a Hunter (class token + classID 3)."""
    a = load_addon(client="forever", **boot_kw)
    a.set_class("HUNTER", 3)
    return a


def _warlock(**boot_kw):
    a = load_addon(client="forever", **boot_kw)
    a.set_class("WARLOCK", 9)
    return a


def _stage(a, slots=None, ts=1000, num_slots=2, level=10, has_ui=True, **info_kw):
    """Stage a Hunter's world at `ts` without firing any event: the pet unit (no family, so
    nothing but the slot 1 PetInfo can identify it), an empty book/bar, the default pet sheet, the
    five measured Hunter accessors and the stable (slot 1 = the fox unless `slots` is given)."""
    a.set_time(ts)
    a.set_pet_unit(FOX_GUID, "Fox", None, None, level=level, hp_max=200, power_max=100,
                   power_type=2, has_ui=has_ui)
    a.set_pet_book([])
    a.set_pet_bar({})
    a.set_pet_stats()
    a.set_hunter_pet_info(**info_kw)
    a.set_stable_pets({1: _fox()} if slots is None else slots, num_slots=num_slots)


def _read(a, event="UNIT_PET", *args):
    """Deliver one trigger event and settle the debounced read."""
    if event == "UNIT_PET":
        a.fire("UNIT_PET", "player")
    else:
        a.fire(event, *args)
    a.flush_timers()


def _pets(a):
    p = a.pets()
    assert p is not None, "no ['pets'] section was written"
    return p


def _rec(a, key):
    pets = _pets(a)["pets"]
    assert key in pets, f"no record {key!r}; records: {sorted(pets)}"
    return pets[key]


def _walk(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk(v)


def _spell_ids(rec):
    return [s["spellId"] for s in rec["spells"]]


# -- 1. the record -------------------------------------------------------------------------

def test_a_fox_pet_out_in_the_field_writes_the_whole_hunter_record_keyed_by_pet_number():
    """[RED] D1/D2/R1/R2: the first debounced read keys the pet by the slot 1 `petNumber` and writes
    the hunter sub-table from the five accessors, with no family on the pet unit at all."""
    a = _hunter()
    _stage(a)
    a.fire("UNIT_PET", "player")
    assert a.pets() is None
    a.flush_timers()
    p = _pets(a)
    assert p["activeKey"] == FOX_KEY
    assert set(p["pets"]) == {FOX_KEY}
    rec = p["pets"][FOX_KEY]
    assert rec["kind"] == "petNumber" and rec["key"] == FOX_NUMBER
    assert rec["name"] == "Fox" and rec["familyName"] == "Fox"
    assert rec["creatureId"] == 1127 and rec["level"] == 10
    assert rec["firstSeen"] == 1000 and rec["lastSeen"] == 1000
    assert rec["hunter"] == MEASURED_HUNTER
    assert rec["stableSlot"] == 1
    assert p["stableSlots"] == 2


def test_hunter_record_keeps_the_inherited_pet_facets():
    """[RED] R1: a Hunter pet that is out also gets 0394's spells, bar and stat sheet, and its
    `creatureId` is PetInfo's (1127), not the GUID's parsed 999."""
    a = _hunter()
    _stage(a)
    a.set_pet_book([COWER])
    a.set_pet_bar({4: {"name": "Cower", "spellID": 1742, "autoCastAllowed": True,
                       "autoCastEnabled": True}})
    a.set_pet_stats(armor=362)
    _read(a)
    rec = _rec(a, FOX_KEY)
    assert rec["creatureId"] == 1127
    assert rec["spells"][0]["spellId"] == 1742
    assert rec["bar"][4]["spellId"] == 1742
    assert rec["stats"]["armor"] == 362
    keys = {str(k).lower() for k, _v in _walk(_pets(a))}
    assert not any("crit" in k for k in keys)


def test_rename_with_the_same_pet_number_is_one_record_with_the_name_updated():
    """[RED] D2: identity is the petNumber; the name is display only."""
    a = _hunter()
    _stage(a, ts=1000)
    _read(a)
    a.set_time(1500)
    a.set_stable_pets({1: _fox(name="oops")}, num_slots=2)
    _read(a, "LOCALPLAYER_PET_RENAMED")
    p = _pets(a)
    assert set(p["pets"]) == {FOX_KEY}
    rec = p["pets"][FOX_KEY]
    assert rec["name"] == "oops" and rec["key"] == FOX_NUMBER
    assert rec["firstSeen"] == 1000 and rec["lastSeen"] == 1500
    assert p["activeKey"] == FOX_KEY


def test_two_pets_of_one_family_are_two_records_and_a_swap_follows_slot_one():
    """[RED] D2/D3: two pets of one family do not merge; a swap moves `activeKey` and `stableSlot`
    and loses nothing."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _vixen()}, ts=1000)
    _read(a)
    p = _pets(a)
    assert set(p["pets"]) == {FOX_KEY, VIXEN_KEY}
    assert p["activeKey"] == FOX_KEY
    assert p["pets"][FOX_KEY]["stableSlot"] == 1 and p["pets"][VIXEN_KEY]["stableSlot"] == 2
    a.set_time(2000)
    a.set_stable_pets({1: _vixen(), 2: _fox()}, num_slots=2)
    _read(a)
    p = _pets(a)
    assert len(p["pets"]) == 2
    assert p["activeKey"] == VIXEN_KEY
    assert p["pets"][VIXEN_KEY]["stableSlot"] == 1 and p["pets"][FOX_KEY]["stableSlot"] == 2
    assert p["pets"][FOX_KEY]["firstSeen"] == 1000 and p["pets"][VIXEN_KEY]["firstSeen"] == 1000
    assert p["pets"][FOX_KEY]["name"] == "Fox" and p["pets"][VIXEN_KEY]["name"] == "Vixen"


# -- 2. the stable walk --------------------------------------------------------------------

def test_every_debounced_hunter_read_walks_stable_slots_one_to_three_and_reads_the_slot_count():
    """[RED] D3: the stable is known in the field, without a stable master."""
    a = _hunter()
    _stage(a)
    _read(a)
    calls = a.stable_calls()
    assert sorted(set(calls)) == [1, 2, 3]
    assert calls.count(2) == 1 and calls.count(3) == 1
    assert a.stable_num_slots_calls() >= 1
    assert _pets(a)["stableSlots"] == 2


def test_the_stable_walk_covers_exactly_slots_one_to_num_pet_slots_hunter():
    """[RED] D3: the walk bound is `Constants.PetConsts.NUM_PET_SLOTS_HUNTER` (3), nothing beyond."""
    a = _hunter()
    beyond = _boar(petNumber=7700004, name="Beyond")
    _stage(a, {1: _fox(), 2: _boar(), 3: _vixen(), 4: beyond})
    _read(a)
    assert set(a.stable_calls()) == {1, 2, 3}
    assert "petNumber:7700004" not in _pets(a)["pets"]
    assert {FOX_KEY, BOAR_KEY, VIXEN_KEY} <= set(_pets(a)["pets"])


def test_a_stabled_pet_seen_only_in_slot_three_creates_a_record_from_its_pet_info():
    """[RED] R4: a stabled pet is recorded from its PetInfo with its petAbilities, no bar or stats,
    and never becomes the active pet."""
    a = _hunter()
    boar = _boar(petNumber=7700001, level=8, loyaltyLevel=3, happinessLevel=1, experience=120,
                 experienceNeeded=800, petAbilities=[1, 2])
    _stage(a, {1: _fox(), 3: boar})
    _read(a, "PET_STABLE_UPDATE")
    p = _pets(a)
    rec = p["pets"]["petNumber:7700001"]
    assert rec["stableSlot"] == 3 and rec["level"] == 8 and rec["familyName"] == "Boar"
    assert rec["hunter"]["loyaltyLevel"] == 3 and rec["hunter"]["happiness"] == 1
    assert rec["hunter"]["xp"] == 120 and rec["hunter"]["xpNeeded"] == 800
    assert _spell_ids(rec) == [1, 2]
    assert not rec.get("bar") and not rec.get("stats")
    for absent in ("loyaltyName", "diet", "damagePct"):
        assert absent not in rec["hunter"], absent
    assert p["activeKey"] == FOX_KEY


def test_stabled_pet_spells_carry_only_spell_ids():
    """[RED] R4: `petAbilities` is a list of spell ids, stored as `{spellId = n}` entries."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _boar(petAbilities=[50256, 24604])})
    _read(a)
    rec = _rec(a, BOAR_KEY)
    assert [s["spellId"] for s in rec["spells"]] == [50256, 24604]
    for s in rec["spells"]:
        assert not ({"name", "subName", "actionId"} & set(s)), s


def test_pet_stable_show_and_update_arm_one_shared_debounced_read_with_no_pet_out():
    """[RED] D3/D4/R6: the stable events work with no pet out and share the 0.5 s debounce."""
    a = _hunter()
    _stage(a, {2: _boar()})
    a.dismiss_pet()
    before = len(a.pending_timer_delays())
    a.fire("PET_STABLE_SHOW")
    a.fire("PET_STABLE_UPDATE")
    assert a.pending_timer_delays()[before:] == [0.5]
    a.flush_timers()
    p = _pets(a)
    assert p["pets"][BOAR_KEY]["stableSlot"] == 2
    assert p["activeKey"] is None
    assert p["stableSlots"] == 2


def test_a_slot_that_does_not_answer_changes_nothing_and_nothing_is_deleted():
    """[RED] D3: a slot that stops answering leaves its pet untouched; nothing is deleted."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _boar()}, ts=1000)
    _read(a)
    boar_1 = copy.deepcopy(_rec(a, BOAR_KEY))
    a.set_time(2000)
    a.set_stable_pets({1: _fox()}, num_slots=2)
    _read(a)
    assert _rec(a, BOAR_KEY) == boar_1
    assert boar_1["stableSlot"] == 2 and boar_1["lastSeen"] == 1000
    assert _rec(a, FOX_KEY)["lastSeen"] == 2000
    assert len(_pets(a)["pets"]) == 2


def test_an_unanswered_slot_one_writes_no_record_and_keeps_active_key():
    """[RED] D2: a pet whose slot 1 does not answer writes no record (0394 D4)."""
    fresh = _hunter()
    _stage(fresh, {})
    _read(fresh)
    assert fresh.pets() is None
    a = _hunter()
    _stage(a, ts=1000)
    _read(a)
    saved = copy.deepcopy(_pets(a))
    assert saved["pets"][FOX_KEY]["lastSeen"] == 1000
    a.set_time(2000)
    a.set_stable_pets({}, num_slots=2)
    _read(a)
    assert _pets(a) == saved


def test_double_fire_is_idempotent_apart_from_last_seen():
    """[RED] A4/R4: two reads with identical inputs differ only by `lastSeen`; spells are not doubled."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _boar(petAbilities=[50256])}, ts=1000)
    _read(a)
    first = copy.deepcopy(_pets(a))
    a.set_time(1060)
    _read(a, "PET_STABLE_UPDATE")
    p = _pets(a)
    assert set(p["pets"]) == {FOX_KEY, BOAR_KEY}
    for key in (FOX_KEY, BOAR_KEY):
        assert p["pets"][key]["firstSeen"] == first["pets"][key]["firstSeen"] == 1000
        assert p["pets"][key]["lastSeen"] == 1060
        assert p["pets"][key]["spells"] == first["pets"][key]["spells"]
    assert _spell_ids(p["pets"][BOAR_KEY]) == [50256]


@pytest.mark.parametrize("args", [(), ("player",), ("target",)])
def test_unit_pet_experience_arms_the_read_for_a_hunter_and_updates_xp(args):
    """[RED] D4/R6: the pet XP bar's own event refreshes xp without a summon, whatever its unit."""
    a = _hunter()
    _stage(a, ts=1000, experience=(0, 1900))
    _read(a)
    assert a.is_registered("UNIT_PET_EXPERIENCE")
    a.set_time(1200)
    a.set_hunter_pet_info(experience=(150, 1900))
    before = len(a.pending_timer_delays())
    a.fire("UNIT_PET_EXPERIENCE", *args)
    assert 0.5 in a.pending_timer_delays()[before:]
    a.flush_timers()
    rec = _rec(a, FOX_KEY)
    assert rec["hunter"]["xp"] == 150 and rec["hunter"]["xpNeeded"] == 1900
    assert rec["lastSeen"] == 1200 and rec["firstSeen"] == 1000


def test_loyalty_happiness_training_and_diet_changes_are_replaced_whole():
    """[RED] D1/R8 (0394): a later read replaces the hunter sub-table whole, a multi-food diet and
    non-zero training included."""
    a = _hunter()
    _stage(a, ts=1000)
    _read(a)
    a.set_time(2000)
    a.set_hunter_pet_info(loyalty="Wary", happiness=(2, 100, 10), training=(10, 4),
                          food=("Meat", "Fish", "Cheese"))
    a.set_stable_pets({1: _fox(loyaltyLevel=2)}, num_slots=2)
    _read(a, "UNIT_PET_EXPERIENCE", "player")
    assert _rec(a, FOX_KEY)["hunter"] == {
        "loyaltyName": "Wary", "loyaltyLevel": 2, "happiness": 2, "damagePct": 100,
        "loyaltyRate": 10, "xp": 0, "xpNeeded": 1900, "trainingTotal": 10, "trainingUsed": 4,
        "diet": ["Meat", "Fish", "Cheese"]}


def test_loyalty_answering_nothing_leaves_loyalty_name_out_and_still_writes():
    """[RED] R3: `GetPetLoyalty` answering nothing leaves `loyaltyName` out; the numeric loyalty
    level still comes from slot 1."""
    a = _hunter()
    _stage(a, loyalty=None)
    _read(a)
    hunter = _rec(a, FOX_KEY)["hunter"]
    assert "loyaltyName" not in hunter
    assert hunter["loyaltyLevel"] == 1
    assert hunter["diet"] == ["Meat"]


def test_an_empty_diet_is_an_empty_list():
    """[RED] R3: an answered empty diet is an empty list, not a missing field."""
    a = _hunter()
    _stage(a, food=())
    _read(a)
    assert _rec(a, FOX_KEY)["hunter"]["diet"] == []


def test_a_slot_with_missing_or_zero_pet_number_does_not_answer():
    """[RED] R4: a slot whose petNumber is missing or 0 does not answer."""
    a = _hunter()
    no_number = _boar()
    del no_number["petNumber"]
    _stage(a, {1: _fox(), 2: _boar(petNumber=0), 3: no_number}, num_slots=2)
    _read(a)
    assert set(_pets(a)["pets"]) == {FOX_KEY}


def test_a_pet_number_in_two_slots_keeps_the_lower_slot():
    """[RED] R4: a petNumber answered by two slots is one record in the lower slot."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _fox()})
    _read(a)
    p = _pets(a)
    assert set(p["pets"]) == {FOX_KEY}
    assert p["pets"][FOX_KEY]["stableSlot"] == 1


# -- 3. triggers and the gate --------------------------------------------------------------

@pytest.mark.parametrize("token,class_id", [("WARLOCK", 9), ("MAGE", 8)])
def test_new_triggers_are_inert_for_a_warlock_and_a_mage(token, class_id):
    """[GUARD] R6: UNIT_PET_EXPERIENCE and the stable events arm nothing for another class."""
    a = load_addon(client="forever")
    a.set_class(token, class_id)
    a.set_time(1000)
    a.set_pet_unit(IMP_GUID, "Gelmir", "Imp", 23, level=17, hp_max=300, power_max=400,
                   power_type=0, has_ui=True)
    a.set_pet_book([])
    a.set_pet_bar({})
    a.set_pet_stats()
    a.set_hunter_pet_info()
    a.set_stable_pets({1: _fox()}, num_slots=2)
    a.login()
    before = len(a.pending_timer_delays())
    a.fire("UNIT_PET_EXPERIENCE", "player")
    a.fire("PET_STABLE_SHOW")
    a.fire("PET_STABLE_UPDATE")
    assert a.pending_timer_delays()[before:] == []
    a.flush_timers()
    assert a.pets() is None
    assert a.pet_stat_calls("UnitArmor") == 0
    assert a.stable_calls() == []


def test_a_warlock_still_writes_family_records_with_no_hunter_table_and_never_walks_the_stable():
    """[GUARD] R1: 0394's behaviour is unchanged for classID 9 even with the stable answering."""
    a = _warlock()
    a.set_time(1000)
    a.set_pet_unit(IMP_GUID, "Gelmir", "Imp", 23, level=17, hp_max=300, power_max=400,
                   power_type=0, has_ui=True)
    a.set_pet_book([])
    a.set_pet_bar({})
    a.set_pet_stats()
    a.set_hunter_pet_info()
    a.set_stable_pets({1: _fox()}, num_slots=2)
    a.login()
    _read(a)
    p = _pets(a)
    assert set(p["pets"]) == {"family:23"}
    rec = p["pets"]["family:23"]
    assert rec["kind"] == "family"
    assert "hunter" not in rec and "stableSlot" not in rec
    assert "stableSlots" not in p
    assert a.stable_calls() == []
    report = a.unavailable() or {}
    assert "pets.hunter" not in report and "petStable" not in report


def test_a_burst_of_every_trigger_equals_a_single_event_in_timers_and_reads():
    """[RED] R6: UNIT_PET, both stable events, UNIT_PET_EXPERIENCE and SPELLS_CHANGED collapse to
    one read."""
    def boot():
        a = _hunter()
        _stage(a, {1: _fox(), 2: _boar()})
        return a

    one = boot()
    before = len(one.pending_timer_delays())
    one.fire("UNIT_PET", "player")
    one_delays = one.pending_timer_delays()[before:]
    one.flush_timers()
    burst = boot()
    before = len(burst.pending_timer_delays())
    burst.fire("UNIT_PET", "player")
    burst.fire("PET_STABLE_SHOW")
    burst.fire("PET_STABLE_UPDATE")
    burst.fire("UNIT_PET_EXPERIENCE", "player")
    burst.fire("SPELLS_CHANGED")
    burst_delays = burst.pending_timer_delays()[before:]
    burst.flush_timers()
    assert one_delays == burst_delays == [0.5]
    assert burst.stable_calls() == one.stable_calls()
    assert burst.pet_stat_calls("UnitArmor") == one.pet_stat_calls("UnitArmor") >= 1
    assert burst.pets() == one.pets()


def test_dismissing_a_hunter_pet_clears_active_key_and_keeps_every_record():
    """[RED] 0394 R5 for a Hunter: dismissal clears `activeKey`, keeps every record, keeps the count."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _boar()}, ts=1000)
    _read(a)
    saved = copy.deepcopy(_pets(a))
    assert set(saved["pets"]) == {FOX_KEY, BOAR_KEY}
    a.set_time(2000)
    a.dismiss_pet()
    a.set_stable_pets({}, num_slots=2)
    _read(a)
    p = _pets(a)
    assert p["activeKey"] is None
    assert p["pets"] == saved["pets"]
    assert p["stableSlots"] == 2


# -- 4. secrets (R5) -----------------------------------------------------------------------

@pytest.mark.parametrize("what", ["experience", "loyalty", "happiness", "training", "food",
                                  "petinfo.petNumber", "petinfo.loyaltyLevel", "petinfo.name"])
def test_a_secret_in_any_hunter_accessor_skips_the_whole_record_write_and_rearms_on_regen(what):
    """[RED] R5: a secret in any of the five accessors or the slot 1 PetInfo skips the whole read,
    keeps the prior state, and re-arms on PLAYER_REGEN_ENABLED."""
    a = _hunter()
    _stage(a, ts=1000)
    _read(a)
    saved = copy.deepcopy(_pets(a))
    assert saved["pets"][FOX_KEY]["lastSeen"] == 1000
    a.set_time(2000)
    if what.startswith("petinfo."):
        a.set_stable_pets({1: _fox(**{what.split(".", 1)[1]: a.SECRET})}, num_slots=2)
    else:
        a.set_hunter_pet_info(**{what: a.SECRET})
    _read(a)
    assert a.pets() == saved
    assert "__secret__" not in a.saved_variables_text()
    a.set_hunter_pet_info()
    a.set_stable_pets({1: _fox()}, num_slots=2)
    before = len(a.pending_timer_delays())
    a.player_regen_enabled()
    assert 0.5 in a.pending_timer_delays()[before:]
    a.flush_timers()
    assert _rec(a, FOX_KEY)["lastSeen"] == 2000
    before = len(a.pending_timer_delays())
    a.player_regen_enabled()
    assert a.pending_timer_delays()[before:] == []


def test_a_secret_in_a_stabled_slot_skips_the_whole_read():
    """[RED] R5: a secret in slot 2 or 3 skips the whole read, not just that slot."""
    a = _hunter()
    _stage(a, ts=1000)
    _read(a)
    a.set_time(2000)
    a.set_stable_pets({1: _fox(), 2: _boar(name=a.SECRET)}, num_slots=2)
    _read(a)
    p = _pets(a)
    assert p["pets"][FOX_KEY]["lastSeen"] == 1000
    assert BOAR_KEY not in p["pets"]
    assert "__secret__" not in a.saved_variables_text()
    a.set_stable_pets({1: _fox(), 2: _boar()}, num_slots=2)
    a.player_regen_enabled()
    a.flush_timers()
    p = _pets(a)
    assert p["pets"][FOX_KEY]["lastSeen"] == 2000
    assert BOAR_KEY in p["pets"]


# -- 5. the class gate and the capture-requirements report (D7, R1) ------------------------

def _report(absent_api=(), absent_events=(), token="HUNTER", class_id=3):
    a = load_addon(client="forever", absent_api=absent_api, absent_events=absent_events)
    if token:
        a.set_class(token, class_id)
    a.login()
    return a, (a.unavailable() or {})


def test_default_forever_hunter_boot_reports_no_hunter_gap():
    """[GUARD] D7: with every accessor present, nothing is reported."""
    _a, report = _report()
    assert "pets" not in report and "pets.hunter" not in report and "petStable" not in report


@pytest.mark.parametrize("absent,facet", [
    ("C_PetInfo.GetPetLoyalty", "pets.hunter"),
    ("C_PetInfo.GetPetHappiness", "pets.hunter"),
    ("C_PetInfo.GetPetTrainingPoints", "pets.hunter"),
    ("C_PetInfo.GetPetFoodTypes", "pets.hunter"),
    ("GetPetExperience", "pets.hunter"),
    ("C_StableInfo.GetStablePetInfo", "petStable"),
    ("C_StableInfo.GetNumStableSlots", "petStable"),
])
def test_hunter_capture_requirement_entries_report_missing_accessors(absent, facet):
    """[RED] D7: a missing accessor is named under its facet for a Hunter; the other new facet and
    0394's `pets` stay unreported."""
    _a, report = _report(absent_api=(absent,))
    other = "petStable" if facet == "pets.hunter" else "pets.hunter"
    assert absent in report.get(facet, []), report
    assert other not in report
    assert "pets" not in report


def test_a_missing_stable_show_event_is_reported_under_pet_stable():
    """[RED] D7: the refused trigger is named `event:PET_STABLE_SHOW` under `petStable`."""
    _a, report = _report(absent_events=("PET_STABLE_SHOW",))
    assert "event:PET_STABLE_SHOW" in report.get("petStable", []), report
    assert "pets.hunter" not in report


def test_two_missing_hunter_accessors_are_both_named_sorted():
    """[RED] D7: the report lists every missing accessor of the facet, sorted."""
    _a, report = _report(absent_api=("GetPetExperience", "C_PetInfo.GetPetFoodTypes"))
    assert report.get("pets.hunter") == ["C_PetInfo.GetPetFoodTypes", "GetPetExperience"]


@pytest.mark.parametrize("token,class_id", [("WARLOCK", 9), ("MAGE", 8), (None, None)])
def test_the_new_requirement_entries_are_gated_to_hunters_only(token, class_id):
    """[GUARD] D7: a Warlock, a Mage and an unknown class report neither new facet."""
    _a, report = _report(absent_api=("C_StableInfo.GetStablePetInfo", "GetPetExperience"),
                         token=token, class_id=class_id)
    assert "petStable" not in report and "pets.hunter" not in report


def test_a_warlock_reports_no_hunter_gap_even_when_hunter_accessors_are_missing():
    """[GUARD] D7: a non-Hunter writes no Hunter rows and reports nothing about them."""
    _a, report = _report(absent_api=("GetPetExperience", "C_StableInfo.GetStablePetInfo"),
                         token="WARLOCK", class_id=9)
    assert "pets.hunter" not in report and "petStable" not in report


def test_the_base_pets_facet_reports_for_a_hunter_too():
    """[RED] R1: the `pets` requirement gate widens to Warlock-or-Hunter."""
    _a, report = _report(absent_api=("HasPetUI",))
    assert "HasPetUI" in report.get("pets", []), report


@pytest.mark.parametrize("token,class_id", [("MAGE", 8), ("PRIEST", 5), ("HUNTER", None),
                                            ("HUNTER", "secret")])
def test_a_class_with_no_pets_still_writes_nothing_after_the_gate_widens(token, class_id):
    """[GUARD] R1: Mage and Priest write and report nothing; a Hunter whose class id cannot be
    established writes and reports nothing."""
    a = load_addon(client="forever")
    a.set_class(token, a.SECRET if class_id == "secret" else class_id)
    _stage(a)
    a.login()
    _read(a)
    assert a.pets() is None
    report = a.unavailable() or {}
    assert "pets" not in report and "pets.hunter" not in report and "petStable" not in report


def test_missing_hunter_accessor_still_writes_the_pet_without_a_hunter_table():
    """[RED] R3: identity comes from slot 1, so the record is written without `hunter` and the gap
    is reported."""
    a = _hunter(absent_api=("C_PetInfo.GetPetFoodTypes",))
    a.login()
    _stage(a)
    a.set_pet_book([COWER])
    _read(a)
    rec = _rec(a, FOX_KEY)
    assert rec["kind"] == "petNumber" and rec["name"] == "Fox"
    assert rec["spells"][0]["spellId"] == 1742
    assert rec["bar"] is not None
    assert "hunter" not in rec
    assert (a.unavailable() or {}).get("pets.hunter") == ["C_PetInfo.GetPetFoodTypes"]


def test_petstable_unavailable_with_no_slot_count_still_walks_and_writes_the_fox():
    """[RED] D3/D7 (plan override): without `GetNumStableSlots` the walk of slots 1..3 still runs (the
    bound is the constant, not the count), no `stableSlots` is written and the fox is recorded."""
    a = _hunter(absent_api=("C_StableInfo.GetNumStableSlots",))
    a.login()
    _stage(a)
    _read(a)
    assert {1, 2, 3} <= set(a.stable_calls())
    p = _pets(a)
    assert "stableSlots" not in p
    assert FOX_KEY in p["pets"]
    assert "C_StableInfo.GetNumStableSlots" in (a.unavailable() or {}).get("petStable", [])


def test_petstable_unavailable_without_the_slot_read_writes_no_record():
    """[RED] D2/D7: without `GetStablePetInfo` no pet can be identified, so nothing is written and
    the gap is reported."""
    a = _hunter(absent_api=("C_StableInfo.GetStablePetInfo",))
    a.login()
    _stage(a)
    _read(a)
    assert a.pets() is None
    assert "C_StableInfo.GetStablePetInfo" in (a.unavailable() or {}).get("petStable", [])


def test_active_and_stabled_list_accessors_are_never_called():
    """[RED] D2: `GetActivePetList` / `GetStabledPetList` are not used. The read must have happened
    (the fox is recorded) for the zero counts to mean anything."""
    a = _hunter()
    _stage(a, {1: _fox(), 2: _boar()})
    _read(a)
    _read(a, "PET_STABLE_SHOW")
    assert FOX_KEY in _pets(a)["pets"]
    assert a.stable_list_calls("GetActivePetList") == 0
    assert a.stable_list_calls("GetStabledPetList") == 0


# -- 6. schema version ---------------------------------------------------------------------

def test_schema_version_takes_the_next_bump_and_a_login_stamps_it():
    """[RED] D7: 0397 bumps the addon's SCHEMA_VERSION to at least 118 and a login stamps it."""
    assert SCHEMA_VERSION >= 118, (
        f"Ironledger_Capture.lua SCHEMA_VERSION is {SCHEMA_VERSION}, expected at least 118 (ADR 0397)")
    a = load_addon(client="forever")
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION
