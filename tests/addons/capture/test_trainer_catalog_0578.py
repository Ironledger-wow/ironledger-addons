"""ADR 0578 -- a profession trainer's recipes are recorded when its window opens, Lua addon side
(red phase, ADR 0139).

Ironledger_Capture gains `TrainerCatalog.lua` (listed in the toc after `TrainerLedger.lua`, sharing
the private namespace). On `TRAINER_SHOW` and each `TRAINER_UPDATE`, while `IsTradeskillTrainer()`
answers true, it reads every listed non-header service and writes an ACCOUNT-WIDE section, a
sibling of `["chars"]`:

    Ironledger_CaptureDB["trainerRecipes"][<spell id>] = {cost, skill?, level?, npcId?, ts, by}

Measured (Forever 1.60.1.70338, skinning trainer, ADR 0578 Probe): service 1 is "Expert Skinning",
`C_TooltipInfo.GetTrainerService(1)` -> `{type = Enum.TooltipDataType.Spell, id = 8618}`, cost 4500,
`GetTrainerServiceSkillReq(1)` -> ("Skinning", 125, true); service 2 is "Artisan Skinning" (10768,
cost 45000, ("Skinning", 200, false)). `GetTrainerServiceInfo` returns (name, type, texture, level,
subtext, category).

Rulings (R1-R6): the capture runs with or without Journalator (R1); `IsTradeskillTrainer`,
`GetNumTrainerServices`, `GetTrainerServiceInfo`, `GetTrainerServiceCost` and
`C_TooltipInfo.GetTrainerService` are required, `GetTrainerServiceSkillReq` and `UnitGUID` optional
(R2); the spell id a positive integer, cost a non-negative integer, skill and level positive
integers else omitted, npcId a Creature GUID's positive npc id else omitted, a secret value is
unreadable (R3); a `"header"` type is skipped (R4); a read replaces the spell's whole entry, a
failed read changes nothing, nothing is ever removed (R5); `by` is `<realm>.<name>` (R6).

Every `[RED]` fails today because the capture does not exist (no `trainerRecipes` section); every
`[GUARD]` passes today and must stay green. The `SCHEMA_VERSION` bump is the orchestrator's pin.
"""
from __future__ import annotations

import sqlite3

import pytest

from ironledger.store.paths import SCHEMA_PATH
from tests.wow_addon_harness import DEFAULT_REALM, load_addon

T0 = 1790000000
NPC = 257005
GUID = "Creature-0-4621-2991-81990-257005-00003012FF"
BY = f"{DEFAULT_REALM}.Bob"

EXPERT = dict(name="Expert Skinning", type="available", cost=4500, spell_id=8618,
              skill_req=("Skinning", 125, True))
ARTISAN = dict(name="Artisan Skinning", type="unavailable", cost=45000, spell_id=10768,
               skill_req=("Skinning", 200, False))
GOOD = dict(name="Good Service", cost=10, spell_id=9001, skill_req=("Skinning", 50, True))
GOOD_ENTRY = {"cost": 10, "skill": 50, "npcId": NPC, "ts": T0, "by": BY}


# -- helpers -------------------------------------------------------------------

def _boot(services=(EXPERT, ARTISAN), *, trainer=True, guid=GUID, **kw):
    """A booted Forever addon, clock at T0, a profession trainer staged."""
    a = load_addon(client="forever", **kw)
    a.set_time(T0)
    a.set_npc_guid(guid)
    a.set_tradeskill_trainer(trainer)
    a.stage_trainer_services(list(services))
    return a


def _show(a):
    a.trainer_show()
    return a


def _update(a):
    a.fire("TRAINER_UPDATE")
    return a


def _keys(a):
    return set(a.trainer_recipes())


def _only(a, spell):
    recipes = a.trainer_recipes()
    assert spell in recipes, f"no trainerRecipes entry for {spell}: {recipes}"
    return recipes[spell]


def _control_records():
    """Give a "records nothing" spec teeth: the same list on a healthy client IS recorded."""
    assert _keys(_show(_boot())) == {8618, 10768}


def _with_neighbour(bad, **kw):
    """`bad` listed first, the healthy GOOD service second, then TRAINER_SHOW."""
    a = _boot([bad, GOOD], **kw)
    return _show(a)


# -- 1-4: the entry and when it lands ----------------------------------------------------

def test_show_records_both_probe_services_with_exact_entries():
    """[RED] TRAINER_SHOW at the measured skinning trainer records both services, exactly
    {cost, skill, npcId, ts, by}; level is absent (staged nil); the unmet requirement is recorded."""
    a = _show(_boot())
    assert a.trainer_recipes() == {
        8618: {"cost": 4500, "skill": 125, "npcId": NPC, "ts": T0, "by": BY},
        10768: {"cost": 45000, "skill": 200, "npcId": NPC, "ts": T0, "by": BY},
    }


def test_a_staged_level_is_recorded():
    """[RED] A service listing level 10 stores `level = 10` beside the rest."""
    a = _show(_boot([dict(EXPERT, level=10)]))
    assert _only(a, 8618) == {"cost": 4500, "skill": 125, "level": 10, "npcId": NPC,
                              "ts": T0, "by": BY}


def test_trainer_update_alone_also_reads():
    """[RED] No TRAINER_SHOW: a lone TRAINER_UPDATE records the list."""
    a = _update(_boot())
    assert _keys(a) == {8618, 10768}


def test_section_is_at_the_root_beside_chars_and_never_under_a_character():
    """[RED] `trainerRecipes` is a sibling of `chars` in the account-wide DB; no character entry
    carries one."""
    a = _show(_boot())
    db = a.db()
    assert "trainerRecipes" in db, "the capture wrote no account-wide section"
    assert "chars" in db
    assert all("trainerRecipes" not in c for c in db["chars"].values())


def test_a_free_recipe_is_recorded_with_cost_zero():
    """[RED] cost 0 is a free recipe, recorded as 0 (not dropped as falsy)."""
    a = _show(_boot([dict(EXPERT, cost=0)]))
    assert _only(a, 8618)["cost"] == 0


# -- 5-6: the optional fields ------------------------------------------------------------

@pytest.mark.parametrize("req", [
    None, ("Skinning", None, True), ("Skinning", 0, True), ("Skinning", -1, True),
    ("Skinning", 125.5, True), ("Skinning", "secret", True), ("Skinning", "125", True)],
    ids=["none", "rank-nil", "zero", "negative", "fractional", "secret", "string"])
def test_a_bad_or_missing_skill_requirement_omits_skill_but_keeps_the_entry(req):
    """[RED] Anything but a positive integer rank leaves `skill` out; the entry is recorded."""
    a = _show(_boot([dict(EXPERT, skill_req=req)]))
    assert _only(a, 8618) == {"cost": 4500, "npcId": NPC, "ts": T0, "by": BY}


def test_a_skill_requirement_that_raises_omits_skill_but_keeps_the_entry():
    """[RED] GetTrainerServiceSkillReq erroring costs the skill only."""
    a = _show(_boot([dict(EXPERT, raises={"skillreq"})]))
    assert _only(a, 8618) == {"cost": 4500, "npcId": NPC, "ts": T0, "by": BY}


@pytest.mark.parametrize("level", [None, 0, -3, 7.5, "secret", "10"],
                         ids=["nil", "zero", "negative", "fractional", "secret", "string"])
def test_a_bad_or_missing_level_is_omitted(level):
    """[RED] Anything but a positive integer level leaves `level` out (never stored as 0)."""
    a = _show(_boot([dict(EXPERT, level=level)]))
    assert _only(a, 8618) == {"cost": 4500, "skill": 125, "npcId": NPC, "ts": T0, "by": BY}


@pytest.mark.parametrize("level", [1, 60])
def test_level_one_and_sixty_are_stored(level):
    """[RED] The bounds of a real level are stored as given."""
    a = _show(_boot([dict(EXPERT, level=level)]))
    assert _only(a, 8618)["level"] == level


# -- 7-11: what is skipped ---------------------------------------------------------------

def test_a_header_service_is_skipped_even_with_a_spell_tooltip_and_cost():
    """[RED] A "header" type is never recorded; the neighbour is."""
    a = _with_neighbour(dict(EXPERT, type="header"))
    assert _keys(a) == {9001}
    assert _only(a, 9001) == GOOD_ENTRY


@pytest.mark.parametrize("tip", ["item", None, "absent"], ids=["item-type", "nil-data", "no-type"])
def test_a_tooltip_that_is_not_a_spell_is_not_recorded(tip):
    """[RED] Item-type data, nil data and data with no type are skipped; the neighbour lands."""
    a = _with_neighbour(dict(EXPERT, tooltip_type=tip))
    assert _keys(a) == {9001}


def test_a_spell_tooltip_with_no_id_is_not_recorded():
    """[RED] Spell-typed data with no `id` is skipped."""
    a = _with_neighbour(dict(EXPERT, spell_id=None))
    assert _keys(a) == {9001}


def test_the_spell_type_is_the_clients_own_enum_value_not_a_literal():
    """[RED] With Enum.TooltipDataType.Spell remapped to 7, type 1 is not a spell and type 7 is."""
    a = _boot([dict(EXPERT, tooltip_type=1), dict(ARTISAN, tooltip_type=7)])
    a.set_tooltip_data_enum({"Item": 0, "Spell": 7, "Unit": 2})
    _show(a)
    assert _keys(a) == {10768}


@pytest.mark.parametrize("sid", [0, -5, 3.5, "8618", "secret"],
                         ids=["zero", "negative", "fractional", "string", "secret"])
def test_an_unreadable_spell_id_is_not_recorded(sid):
    """[RED] The spell id must be a positive integer; the neighbour lands."""
    a = _with_neighbour(dict(EXPERT, spell_id=sid))
    assert _keys(a) == {9001}


def test_an_integer_valued_float_spell_id_is_accepted_as_an_integer():
    """[RED] 8618.0 is recorded under the integer key 8618."""
    a = _show(_boot([dict(EXPERT, spell_id=8618.0)]))
    assert _keys(a) == {8618}


@pytest.mark.parametrize("cost", [None, "secret", -1, 4500.5, "4500"],
                         ids=["nil", "secret", "negative", "fractional", "string"])
def test_an_unreadable_cost_is_not_recorded_but_the_neighbour_is(cost):
    """[RED] The cost must be a non-negative integer, else that service is skipped."""
    a = _with_neighbour(dict(EXPERT, cost=cost))
    assert _keys(a) == {9001}


def test_a_cost_that_raises_is_not_recorded_but_the_neighbour_is():
    """[RED] GetTrainerServiceCost erroring on one service costs that service only."""
    a = _with_neighbour(dict(EXPERT, raises={"cost"}))
    assert _keys(a) == {9001}


@pytest.mark.parametrize("which", ["tooltip", "cost", "info"])
def test_one_accessor_raising_on_service_one_leaves_service_two_recorded(which):
    """[RED] A raise on service 1 (tooltip, cost or info) is contained; service 2 is recorded."""
    a = _with_neighbour(dict(EXPERT, raises={which}))
    assert _keys(a) == {9001}
    assert _only(a, 9001) == GOOD_ENTRY


# -- 12: the npc id ----------------------------------------------------------------------

@pytest.mark.parametrize("guid", [
    None, "Player-4620-0000A", "Creature-0-4621", "Creature-0-4621-2991-81990-0-00003012FF"],
    ids=["nil", "player", "malformed", "npc-zero"])
def test_a_missing_or_bad_trainer_guid_omits_npc_id_but_keeps_the_entry(guid):
    """[RED] npcId is a Creature GUID's positive npc id, else omitted."""
    a = _show(_boot([EXPERT], guid=guid))
    assert _only(a, 8618) == {"cost": 4500, "skill": 125, "ts": T0, "by": BY}


def test_a_unit_guid_that_raises_omits_npc_id_but_keeps_the_entry():
    """[RED] UnitGUID erroring costs the npc id only."""
    a = _boot([EXPERT])
    a.lua.execute('UnitGUID = function() error("mock UnitGUID error", 0) end')
    _show(a)
    assert _only(a, 8618) == {"cost": 4500, "skill": 125, "ts": T0, "by": BY}


# -- 13-15: when nothing is read ---------------------------------------------------------

@pytest.mark.parametrize("answer", [False, None, "raises"], ids=["false", "nil", "raises"])
def test_a_class_trainer_is_never_read_and_the_next_update_is_not_latched_out(answer):
    """[RED] IsTradeskillTrainer false / nil / erroring: no section, no cost or tooltip read; when
    it later answers true, the next TRAINER_UPDATE records (no latch)."""
    a = _show(_boot(trainer=answer))
    _update(a)
    assert not a.trainer_recipes_present()
    assert a.trainer_cost_reads() == 0 and a.trainer_tooltip_reads() == 0
    a.set_tradeskill_trainer(True)
    _update(a)
    assert _keys(a) == {8618, 10768}


def test_a_client_without_is_tradeskill_trainer_reads_nothing():
    """[RED] The function absent: nothing recorded, no reads, no error."""
    a = _boot()
    a.drop_api("IsTradeskillTrainer")
    _show(a)
    _update(a)
    assert not a.trainer_recipes_present()
    assert a.trainer_cost_reads() == 0 and a.trainer_tooltip_reads() == 0
    _control_records()


@pytest.mark.parametrize("api", ["C_TooltipInfo.GetTrainerService", "GetTrainerServiceCost",
                                 "GetNumTrainerServices", "GetTrainerServiceInfo"])
def test_a_client_missing_a_required_call_records_nothing_and_raises_nothing(api):
    """[RED] Each required API removed in turn: no Lua error escapes, nothing is recorded."""
    a = _boot()
    a.drop_api(api)
    _show(a)
    _update(a)
    assert a.trainer_recipes() == {}
    _control_records()


def test_without_the_skill_requirement_call_services_are_recorded_without_skill():
    """[RED] GetTrainerServiceSkillReq is optional: absent, the entry lacks `skill`."""
    a = _boot()
    a.drop_api("GetTrainerServiceSkillReq")
    _show(a)
    assert a.trainer_recipes() == {
        8618: {"cost": 4500, "npcId": NPC, "ts": T0, "by": BY},
        10768: {"cost": 45000, "npcId": NPC, "ts": T0, "by": BY}}


def test_without_unit_guid_services_are_recorded_without_npc_id():
    """[RED] UnitGUID is optional: absent, the entry lacks `npcId`."""
    a = _boot([EXPERT])
    a.drop_api("UnitGUID")
    _show(a)
    assert _only(a, 8618) == {"cost": 4500, "skill": 125, "ts": T0, "by": BY}


@pytest.mark.parametrize("count", [0, None, "secret", -1], ids=["zero", "nil", "secret", "negative"])
def test_an_unusable_service_count_records_nothing(count):
    """[RED] GetNumTrainerServices 0 / nil / secret / -1: nothing recorded, no error."""
    a = _boot()
    a.stage_trainer_services([EXPERT, ARTISAN], count=count)
    _show(a)
    assert a.trainer_recipes() == {}
    _control_records()


# -- 16-20: the list changes, latest wins ------------------------------------------------

def test_a_filter_toggle_adds_the_new_service_and_keeps_the_old_entry():
    """[RED] [8618] shown, then the list restaged to [10768] + TRAINER_UPDATE: both present, the
    8618 entry unchanged."""
    a = _show(_boot([EXPERT]))
    before = _only(a, 8618)
    a.set_time(T0 + 50)
    a.stage_trainer_services([ARTISAN])
    _update(a)
    assert _keys(a) == {8618, 10768}
    assert _only(a, 8618) == before


def test_a_purchase_reindex_keeps_the_bought_recipe_and_refreshes_the_rest():
    """[RED] [1001 cost 150, 1002 cost 300], then 1001 leaves and 1002 sits at index 1: 1001 is
    kept, 1002 stays 300."""
    s1 = dict(name="One", cost=150, spell_id=1001)
    s2 = dict(name="Two", cost=300, spell_id=1002)
    a = _show(_boot([s1, s2]))
    a.stage_trainer_services([s2])
    _update(a)
    assert _only(a, 1001)["cost"] == 150
    assert _only(a, 1002)["cost"] == 300


def test_another_character_replaces_the_whole_entry():
    """[RED] Bob read cost 4500 / skill 125 / npc 257005 at T0; Alt reads cost 3600, no skill, no
    npc at T0+100: the entry is exactly {cost 3600, ts T0+100, by Alt's key}, nothing carried over."""
    a = _show(_boot([EXPERT]))
    assert _only(a, 8618)["cost"] == 4500
    b = load_addon(client="forever", player_name="Alt", saved_vars=a.saved_vars())
    b.set_time(T0 + 100)
    b.set_npc_guid(None)
    b.set_tradeskill_trainer(True)
    b.stage_trainer_services([dict(EXPERT, cost=3600, skill_req=None)])
    _show(b)
    assert _only(b, 8618) == {"cost": 3600, "ts": T0 + 100, "by": f"{DEFAULT_REALM}.Alt"}


def test_a_later_cheaper_read_replaces_and_a_failed_read_changes_nothing():
    """[RED] A later read at a lower cost replaces the entry; a read that now fails leaves it."""
    a = _show(_boot([EXPERT]))
    a.set_time(T0 + 200)
    a.stage_trainer_services([dict(EXPERT, cost=3000)])
    _update(a)
    assert _only(a, 8618) == {"cost": 3000, "skill": 125, "npcId": NPC, "ts": T0 + 200, "by": BY}
    a.set_time(T0 + 300)
    a.stage_trainer_services([dict(EXPERT, cost=1, raises={"cost"})])
    _update(a)
    assert _only(a, 8618) == {"cost": 3000, "skill": 125, "npcId": NPC, "ts": T0 + 200, "by": BY}


def test_repeated_updates_with_an_unchanged_list_keep_one_entry_per_spell():
    """[RED] Three updates over the same list: two entries, each exactly as one read made it."""
    a = _show(_boot())
    _update(a)
    _update(a)
    assert a.trainer_recipes() == {
        8618: {"cost": 4500, "skill": 125, "npcId": NPC, "ts": T0, "by": BY},
        10768: {"cost": 45000, "skill": 200, "npcId": NPC, "ts": T0, "by": BY}}


def test_two_trainers_each_entry_carries_the_npc_id_of_its_own_read():
    """[RED] The npc id follows UnitGUID("npc") at each read: trainer A's spell keeps A's id until
    a later read at trainer B lists it again."""
    guid_b = "Creature-0-4621-2991-81990-999001-00003012FF"
    other = dict(name="Other", cost=77, spell_id=2002)
    a = _show(_boot([EXPERT]))
    a.set_npc_guid(guid_b)
    a.stage_trainer_services([other])
    a.set_time(T0 + 10)
    _show(a)
    assert _only(a, 8618)["npcId"] == NPC
    assert _only(a, 2002)["npcId"] == 999001
    a.stage_trainer_services([EXPERT])
    a.set_time(T0 + 20)
    _update(a)
    assert _only(a, 8618)["npcId"] == 999001


# -- 21-22: filters ---------------------------------------------------------

def test_the_capture_never_changes_the_trainers_list_filter():
    """[RED] SetTrainerServiceTypeFilter is never called (Option C rejected), and the read still
    happened."""
    a = _show(_boot())
    _update(a)
    assert a.trainer_filter_calls() == 0
    assert _keys(a) == {8618, 10768}


# -- 23: the Lua -> parser -> ingest round trip ------------------------------------------

def test_real_addon_output_round_trips_through_the_real_parser_and_ingest(tmp_path):
    """[RED] The only test that fails if the Lua key names or numeric types disagree with the
    Python reader: boot the real addon, read the probe list, serialize the way the client does,
    parse with the real parser, ingest, and compare the rows to the entries (integer spell ids)."""
    from ironledger.ingest.capture.savedvars import parse_root
    from ironledger.ingest.capture.trainer_recipes import ingest

    a = _show(_boot([dict(EXPERT, level=10), ARTISAN]))
    path = tmp_path / "Ironledger_Capture.lua"
    path.write_text(a.saved_variables_text())
    root = parse_root(path)
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_PATH.read_text())
    out = ingest(conn, root, "wow_classic_beta")
    assert out["recipes_in_file"] == 2 and out["rows_written"] == 2
    rows = conn.execute(
        "SELECT game, spell_id, cost, required_skill, required_level, npc_id, seen_ts, seen_by "
        "FROM trainer_recipe ORDER BY spell_id").fetchall()
    assert rows == [
        ("wow_classic_beta", 8618, 4500, 125, 10, NPC, T0, BY),
        ("wow_classic_beta", 10768, 45000, 200, None, NPC, T0, BY)]
