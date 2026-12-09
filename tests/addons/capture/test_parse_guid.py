"""ADR 0394 pass 1, part 1 -- the ONE shared GUID parser (red phase, ADR 0139).

The pets facet needs the creature id out of a `Pet-` GUID. Four places already split a GUID on
dashes inline (`LootLedger.lua` classify, `RepairLedger.lua` and `TrainerLedger.lua` creatureId,
and `Ironledger_Capture.lua`'s `npcIDFromGUID`), and the project rule is that a missing shared
helper is never a licence for a fifth copy: the helper is built first, every inline copy is
replaced by it, then the pets facet uses it.

Ratified interface (orchestrator ruling R1): `ns.parseGuid(guid) -> kind, id`, defined on the
addon namespace in `Ironledger_Capture.lua` beside `ns.cleanNumber`.
  * Returns nil for a non-string, an empty string, a secret value, or a string with no `Kind-`
    prefix.
  * `kind` is the leading token (Creature, Pet, GameObject, Item, Player, Vehicle ...).
  * `id` is `tonumber` of the 6th dash-separated part ONLY when the GUID has at least 7 parts and
    that part is numeric, else nil.
  * Kind-agnostic: every caller keeps its own kind filter (Loot: Creature / GameObject / Item;
    Repair and Trainer: Creature; the world-kill census: Creature / Vehicle).

The helper is reached directly through the new harness seam `Addon.ns_call(name, *args)`.

Tags: [RED] fails today because the helper (or its use) does not exist; [GUARD] passes today and
must stay green after the refactor (the four existing parsers behave exactly as before).
Lens origin in brackets: L1 contract, L2 adversarial, L3 stateful.
"""
from __future__ import annotations


import re

from tests.wow_addon_harness import addon_dir, load_addon

LUA_DIR = addon_dir()
T0 = 1790000000

CREATURE = "Creature-0-4615-1-126544-251707-0000ABCDEF"
PET_VW = "Pet-0-4615-1-126544-1860-010030CD18"
PET_IMP = "Pet-0-6782-1-167934-416-01002E5192"
PET_VW_RESUMMON = "Pet-0-6782-1-167934-1860-010030CD18"


def _boot():
    return load_addon(client="forever")


def _parse(a, guid):
    return a.ns_call("parseGuid", guid)


def _is_nil(result) -> bool:
    """The helper answers nil: a bare None, or a (None, None) pair if it returns two nils."""
    if isinstance(result, tuple):
        return all(r is None for r in result)
    return result is None


# -- the helper, by value ----------------------------------------------------------------

def test_parse_guid_creature_returns_kind_and_npc_id():
    """[RED] L1: a Creature GUID parses to its kind and its 6th dash part."""
    assert _parse(_boot(), CREATURE) == ("Creature", 251707)


def test_parse_guid_pet_kind_returns_creature_id():
    """[RED] L1/L2/L3: Pet GUIDs parse like Creature GUIDs (measured Voidwalker 1860, Imp 416)."""
    a = _boot()
    assert _parse(a, PET_VW) == ("Pet", 1860)
    assert _parse(a, PET_IMP) == ("Pet", 416)


def test_parse_guid_resummon_keeps_creature_id_when_server_and_zone_change():
    """[RED] L1/L2/L3: a re-summon changes the server and zone parts and keeps the creature id
    (measured pair)."""
    a = _boot()
    assert _parse(a, PET_VW) == ("Pet", 1860)
    assert _parse(a, PET_VW_RESUMMON) == ("Pet", 1860)


def test_parse_guid_every_id_bearing_kind():
    """[RED] L2/L3: Creature, Vehicle and GameObject carry their 6th part; the kind is returned
    whatever it is (the helper does no kind filtering)."""
    a = _boot()
    assert _parse(a, "Creature-0-3109-0-2-6-0000AB12CD") == ("Creature", 6)
    assert _parse(a, "Vehicle-0-3109-0-2-28-0000AB12CD") == ("Vehicle", 28)
    assert _parse(a, "GameObject-0-4615-1-126544-176213-0000AB12CD") == ("GameObject", 176213)


def test_parse_guid_short_kinds_return_kind_with_no_id():
    """[RED] L1/L2/L3: an Item or Player GUID has fewer than 7 parts, so the kind comes back and
    the id is nil (never a guess from another field)."""
    a = _boot()
    assert _parse(a, "Item-4615-0-400000000000ABCD") == ("Item", None)
    assert _parse(a, "Player-4615-0123ABCD") == ("Player", None)
    assert _parse(a, "Player-4621-01002E5192") == ("Player", None)


def test_parse_guid_id_needs_seven_parts_and_a_numeric_sixth():
    """[RED] L2/L3: the id is only read from a full 7-part GUID whose 6th part is all digits;
    the kind is returned regardless."""
    a = _boot()
    assert _parse(a, "Creature-0-1-2") == ("Creature", None)
    assert _parse(a, "Creature-0-1-2-3-4") == ("Creature", None)           # 6 parts
    assert _parse(a, "Creature-0-1-2-3-abc-5") == ("Creature", None)        # non-numeric id
    assert _parse(a, "Creature-0-1-2-3--5") == ("Creature", None)           # empty id collapses
    assert _parse(a, "Creature-0-3109-0-2-abc-0000AB12CD") == ("Creature", None)


def test_parse_guid_unparseable_inputs_return_nil_without_raising():
    """[RED] L1/L2/L3: a nil, a number, an empty string, a secret and a string with no `Kind-`
    prefix all answer nil, and none raises."""
    a = _boot()
    for bad in (None, 12345, "", a.SECRET, "nonsense", "-0-1-2-3-4-5-6"):
        assert _is_nil(_parse(a, bad)), repr(bad)


# -- structural: one dash-split parser remains ---------------------------------------------

_SPLIT_IDIOMS = (
    re.compile(r"""gmatch\(\s*["']\[\^%-\]\+["']\s*\)"""),     # guid:gmatch("[^%-]+")
    re.compile(r"""strsplit\(\s*["']-["']"""),                 # strsplit("-", guid)
    re.compile(r"%-%d\+%-%d\+%-%d\+"),                         # "^(%a+)%-%d+%-%d+%-%d+%-%d+%-(%d+)%-"
)


def _lua_sources() -> dict:
    return {p.name: p.read_text() for p in sorted(LUA_DIR.glob("*.lua"))}


def test_no_inline_guid_splitter_outside_the_shared_helper():
    """[RED] L1/L2/L3: no addon file except `Ironledger_Capture.lua` (where `ns.parseGuid` lives)
    splits a GUID on dashes inline. LootLedger, RepairLedger and TrainerLedger split it today."""
    offenders = sorted(
        name for name, text in _lua_sources().items()
        if name != "Ironledger_Capture.lua" and any(rx.search(text) for rx in _SPLIT_IDIOMS))
    assert offenders == []


def test_one_dash_split_parser_remains_in_the_core_file():
    """[RED] L1: across every addon source there is at most ONE dash-split GUID idiom, and the
    core file defines the helper the others call. `npcIDFromGUID`'s own digit-field pattern is
    one more copy today, so the count fails before the consolidation lands."""
    sources = _lua_sources()
    total = sum(len(rx.findall(text)) for text in sources.values() for rx in _SPLIT_IDIOMS)
    assert total <= 1, total
    assert re.search(r"\bns\.parseGuid\s*=|function\s+ns\.parseGuid\b", sources["Ironledger_Capture.lua"])


def test_the_three_ledgers_and_the_census_call_the_shared_helper():
    """[RED] L1/L3: the three ledger files and the core file's census parser reach the helper by
    name, so the replacement is real and not a rewrite of the same split."""
    sources = _lua_sources()
    for name in ("LootLedger.lua", "RepairLedger.lua", "TrainerLedger.lua"):
        assert "parseGuid" in sources[name], name
    core = sources["Ironledger_Capture.lua"]
    assert len(re.findall(r"\bparseGuid\b", core)) >= 2, "defined once and called by the census parser"


# -- the four existing parsers keep their exact behaviour (kind filters, id rules) ----------

def _loot_rows(guid_list):
    a = _boot()
    a.set_map_id(None)
    for ts, guid in enumerate(guid_list, start=11):
        a.set_time(ts)
        a.loot_window([{"item_id": 111, "qty": 1, "sources": [(guid, 1)]}])
    return a.loot_ledger()


def test_loot_ledger_still_identifies_creature_and_object_sources_and_ignores_pet_sources():
    """[GUARD] L2/L3: LootLedger keeps its kind filter after the consolidation. A Creature is an
    npc source, a GameObject a world source, an Item container an item source; a Pet source and a
    non-numeric id stay unidentified (the row is kept, with sourceType and ids absent)."""
    rows = _loot_rows([CREATURE, "GameObject-0-3109-0-2-1731-0000AB12CD",
                       "Item-0-4621-0-0-6948-0000AAAA", PET_VW,
                       "Creature-0-3109-0-2-abc-0000AB12CD"])
    assert [(r["ts"], r.get("sourceType"), r.get("npcId"), r.get("objectId")) for r in rows] == [
        (11, "npc", 251707, None),
        (12, "world", None, 1731),
        (13, "item", None, None),
        (14, None, None, None),
        (15, None, None, None),
    ]


def _repair_row(guid):
    a = _boot()
    a.set_time(T0)
    a.set_money(351)
    a.set_repair_cost(13)
    a.set_npc_guid(guid)
    a.merchant_show()
    a.repair_all_items()
    a.set_time(T0 + 1)
    a.set_money(338)
    a.player_money()
    # only the three keys this guard is about (other repair kinds add their own fields)
    return [{k: r[k] for k in ("ts", "copper", "npcId") if k in r} for r in a.repair_ledger()]


def test_repair_ledger_still_reads_a_creature_npc_id_and_nothing_else():
    """[GUARD] L2/L3: RepairLedger takes the npc id from a Creature GUID only. A Pet, Vehicle,
    GameObject, Player, id-0 or non-numeric GUID keeps the row with `npcId` absent."""
    assert _repair_row("Creature-0-3109-0-2-5174-0000AB12CD") == [{"ts": T0, "copper": 13, "npcId": 5174}]
    for guid in (PET_VW, "Vehicle-0-4621-2991-81990-4210-0000000001",
                 "GameObject-0-4621-2991-81990-1618-000030B545", "Player-4621-0000ABCD",
                 "Creature-0-1-1-1-0-00000000AA", "Creature-0-4621-2991-81990-abc-00003012FF",
                 "Creature-0-4621"):
        assert _repair_row(guid) == [{"ts": T0, "copper": 13}], guid


def _trainer_row(guid):
    a = _boot()
    a.set_time(T0)
    a.set_money(1130)
    a.set_trainer_service(1, "Cerulean Dye", 150, "Alchemy")
    a.set_npc_guid(guid)
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    a.set_money(980)
    a.player_money()
    return a.trainer_ledger()


def test_trainer_ledger_still_reads_a_creature_npc_id_and_nothing_else():
    """[GUARD] L2/L3: TrainerLedger takes the npc id from a Creature GUID only; a Pet GUID (and the
    other non-Creature or malformed shapes) keeps the row with `npcId` absent."""
    base = {"ts": T0, "service": "Cerulean Dye", "profession": "Alchemy", "copper": 150}
    assert _trainer_row("Creature-0-3109-0-2-5174-0000AB12CD") == [{**base, "npcId": 5174}]
    for guid in (PET_VW, "Vehicle-0-4621-2991-81990-4210-0000000001",
                 "GameObject-0-4621-2991-81990-1618-000030B545", "Player-4621-0000ABCD",
                 "Creature-0-1-1-1-0-00000000AA", "Creature-0-4621-2991-81990-abc-00003012FF",
                 "Creature-0-4621"):
        assert _trainer_row(guid) == [base], guid


