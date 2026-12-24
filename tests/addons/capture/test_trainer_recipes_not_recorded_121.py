"""Issue #121: what a trainer charges for a recipe is game data, which `ironledger-game-data` records and publishes.
`Ironledger_Capture` no longer records it; what a character pays a trainer (`trainerLedger`) is play, and stays."""
from __future__ import annotations

from tests.wow_addon_harness import load_addon

SERVICE = dict(name="Expert Skinning", cost=4500, spell_id=8618, skill_req=("Skinning", 125, True))


def _visit(**kw):
    a = load_addon(client="forever", **kw)
    a.set_npc_guid("Creature-0-4621-2991-81990-257005-00003012FF")
    a.set_tradeskill_trainer(True)
    a.stage_trainer_services([SERVICE])
    a.trainer_show()
    a.fire("TRAINER_UPDATE")
    return a


def test_a_visit_to_a_profession_trainer_records_none_of_its_recipes():
    a = _visit()
    assert "trainerRecipes" not in a.db()
    assert a.trainer_tooltip_reads() == 0


def test_what_an_older_version_saved_stays_as_it_was():
    saved = {8618: {"cost": 4000, "skill": 125, "ts": 1790000000, "by": "Realm.Bob"}}
    a = _visit(saved_vars={"Ironledger_CaptureDB": {"v": 134, "chars": {}, "trainerRecipes": saved}})
    a.login()
    a.logout()
    assert a.db()["trainerRecipes"] == saved
