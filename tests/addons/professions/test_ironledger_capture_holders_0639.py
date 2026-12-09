"""ADR 0639 D4 / plan R4-R5 -- Ironledger_Capture's read API for the route window: `GetHolders`
and `GetSkill` (red phase, ADR 0139).

`Ironledger_Capture` is not yet a global table, so each spec reds on `a.g.Ironledger_Capture` being
nil (an `AttributeError`/`TypeError` reaching for `GetHolders` or `GetSkill`), the right reason
for a missing feature. The booted addon is Ironledger_Capture alone: the read API is its own.

`GetHolders(itemId, exclude)` answers, for the logged-in character's realm id and faction, every
character not named in the `exclude` set holding the item in bags or bank (summed), as an array
of `{name, qty}`, most first then by name; an empty table (never nil) for none, or for a nil or
non-number id. `GetSkill(skillLineId)` answers the rank of the profession skill line with that
id (matched on id, never on name), or nil.
"""
from __future__ import annotations

import pytest

from tests.ironledger_market_mock import drain_timers
from tests.ironledger_professions_lua import (ALCHEMY, py, seed_other_character, seed_section,
                                        set_skills)
from tests.suite_defaults import REALM, REALM_ID
from tests.wow_addon_harness import _to_py, load_addon

ITEM = 2000


def boot(bags=None):
    a = load_addon(client="forever")
    a.set_time(1_700_000_000)
    for slot, (item, n) in enumerate((bags or {}).items(), start=1):
        a.set_bag_item(0, slot, item, n)
    a.login()
    return a


def holders(a, item, exclude=None):
    ex = a.lua.table_from({n: True for n in exclude}) if exclude else None
    return py(a.g.Ironledger_Capture.GetHolders(item, ex))


def as_pairs(rows):
    return [(r["name"], r["qty"]) for r in rows]


def world():
    a = boot({ITEM: 5})
    seed_section(a, "Bob", "bank", {ITEM: 4})
    seed_other_character(a, "Amy", bags={ITEM: 9})
    seed_other_character(a, "Zed", bags={ITEM: 9})
    seed_other_character(a, "Hid", bags={ITEM: 50})
    seed_other_character(a, "Hordie", bags={ITEM: 7}, faction="Horde")
    seed_other_character(a, "Elsewhere", bags={ITEM: 7}, realm_id=REALM_ID + 1)
    seed_other_character(a, "Empty", bags={}, bank={})
    return a


def test_get_holders_sums_bag_and_bank_sorts_and_leaves_out_the_excluded():
    """[RED] D4 (L1-17 / L3-20 / L2-46): Bob's 5 + 4, Amy and Zed 9 each, most first then by name;
    Hid (excluded), the other faction, the other realm id and an empty holder are not listed."""
    a = world()
    assert as_pairs(holders(a, ITEM, exclude=["Hid"])) == [("Amy", 9), ("Bob", 9), ("Zed", 9)]


def test_get_holders_without_an_exclude_set_lists_everyone_in_scope():
    """[RED] R5: the exclude argument is optional; Hid then leads with 50."""
    a = world()
    assert as_pairs(holders(a, ITEM)) == [("Hid", 50), ("Amy", 9), ("Bob", 9), ("Zed", 9)]


def test_an_item_nobody_holds_is_an_empty_table_not_nil():
    """[RED] R5 (L2-44 / L3-22): an unheld item."""
    a = world()
    got = a.g.Ironledger_Capture.GetHolders(9999)
    assert got is not None
    assert py(got) == {} or py(got) == []


@pytest.mark.parametrize("bad", [None, "2000", "x", 0, -1, 1.5])
def test_a_nil_or_non_number_id_answers_an_empty_table_without_error(bad):
    """[RED] R5 (L2-44 / L3-22): nil and strings answer empty; so does an id nobody holds."""
    a = world()
    got = a.g.Ironledger_Capture.GetHolders(bad)
    assert got is not None
    assert not py(got)


def test_an_entry_without_a_bank_section_is_summed_from_its_bags():
    """[RED] R5 (L2-44): an alt that never opened its bank still counts its bags."""
    a = boot()
    seed_other_character(a, "Amy", bags={ITEM: 3})
    assert as_pairs(holders(a, ITEM)) == [("Amy", 3)]


def test_two_slots_of_one_item_are_summed():
    """[RED] R5 (L2-44): Bob carries 2 and 5 in two slots."""
    a = boot()
    a.set_bag_item(0, 1, ITEM, 2)
    a.set_bag_item(0, 2, ITEM, 5)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    assert as_pairs(holders(a, ITEM)) == [("Bob", 7)]


def test_the_logged_in_characters_count_follows_its_latest_bag_capture():
    """[RED] D4 (L1-18 / L2-45 / L3-21): a bag change shows after BAG_UPDATE_DELAYED, once."""
    a = boot({ITEM: 3})
    assert as_pairs(holders(a, ITEM)) == [("Bob", 3)]
    a.set_bag_count(0, 1, 8)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    assert as_pairs(holders(a, ITEM)) == [("Bob", 8)]


def test_the_result_is_a_fresh_table_each_call():
    """[RED] R5 (L2-44): mutating an answer changes neither the database nor the next answer."""
    a = boot({ITEM: 3})
    first = a.g.Ironledger_Capture.GetHolders(ITEM)
    first[1]["qty"] = 999
    assert as_pairs(holders(a, ITEM)) == [("Bob", 3)]


def test_get_holders_does_not_write_the_saved_variables():
    """[RED] D1/R5 (L3-22): a read leaves Ironledger_CaptureDB as it was."""
    a = world()
    before = _to_py(a.g.Ironledger_CaptureDB)
    holders(a, ITEM, exclude=["Hid"])
    holders(a, None)
    assert _to_py(a.g.Ironledger_CaptureDB) == before


# ── GetSkill (R4) ───────────────────────────────────────────────────────────────────────────
def test_get_skill_answers_the_staged_rank_by_skill_line_id():
    """[RED] R4: the rank of skill line 171, nil for a line the character does not have."""
    a = load_addon(client="forever")
    set_skills(a, {ALCHEMY: ("Alchemy", 142)}, fire=False)
    a.login()
    assert a.g.Ironledger_Capture.GetSkill(ALCHEMY) == 142
    assert a.g.Ironledger_Capture.GetSkill(164) is None


def test_get_skill_matches_on_the_id_never_the_name():
    """[RED] R4: a skill line named Alchemy under another id is not Alchemy."""
    a = load_addon(client="forever")
    set_skills(a, {999: ("Alchemy", 50)}, fire=False)
    a.login()
    assert a.g.Ironledger_Capture.GetSkill(ALCHEMY) is None
    assert a.g.Ironledger_Capture.GetSkill(999) == 50


def test_get_skill_follows_a_rank_change():
    """[RED] R4: SKILL_LINES_CHANGED retakes the rows."""
    a = load_addon(client="forever")
    set_skills(a, {ALCHEMY: ("Alchemy", 142)}, fire=False)
    a.login()
    set_skills(a, {ALCHEMY: ("Alchemy", 143)})
    drain_timers(a)
    assert a.g.Ironledger_Capture.GetSkill(ALCHEMY) == 143
    set_skills(a, {})
    drain_timers(a)
    assert a.g.Ironledger_Capture.GetSkill(ALCHEMY) is None


# ── AnyHasSkill (R14, plan section 0) ───────────────────────────────────────────────────────
ENCHANTING = 333


def has_skill(a, line, exclude=None):
    ex = a.lua.table_from({n: True for n in exclude}) if exclude else None
    return a.g.Ironledger_Capture.AnyHasSkill(line, ex)


def skill_world():
    a = boot()
    set_skills(a, {ALCHEMY: ("Alchemy", 20)})
    return a


def test_any_has_skill_is_true_for_a_captured_row_of_that_line_id_of_the_realm_and_faction():
    """[RED] An alt of the logged-in realm id and faction with a skills row whose `id` is the line
    (rank irrelevant, 0 counts) makes it true; nobody having it is false."""
    a = skill_world()
    assert has_skill(a, ENCHANTING) is False
    seed_other_character(a, "Amy", skills={ENCHANTING: ("Enchanting", 0)})
    assert has_skill(a, ENCHANTING) is True


def test_any_has_skill_ignores_other_factions_other_realms_and_excluded_names():
    """[RED] Horde, another realm id and an `exclude`d name do not count; matching is by id, never
    by the row's name."""
    a = skill_world()
    seed_other_character(a, "Hordie", faction="Horde", skills={ENCHANTING: ("Enchanting", 1)})
    seed_other_character(a, "Elsewhere", realm_id=REALM_ID + 1, skills={ENCHANTING: ("Enchanting", 1)})
    seed_other_character(a, "Misnamed", skills={999: ("Enchanting", 1)})
    assert has_skill(a, ENCHANTING) is False
    seed_other_character(a, "Hid", skills={ENCHANTING: ("Enchanting", 1)})
    assert has_skill(a, ENCHANTING) is True
    assert has_skill(a, ENCHANTING, exclude=["Hid"]) is False


def test_any_has_skill_reads_the_logged_in_character_live_and_never_excludes_it():
    """[RED] The player's own skill (read live) counts and is not removed by naming it in `exclude`;
    losing the line takes it away."""
    a = load_addon(client="forever")
    set_skills(a, {ENCHANTING: ("Enchanting", 5)}, fire=False)
    a.login()
    assert has_skill(a, ENCHANTING) is True
    assert has_skill(a, ENCHANTING, exclude=["Bob"]) is True
    set_skills(a, {})
    drain_timers(a)
    assert has_skill(a, ENCHANTING) is False


@pytest.mark.parametrize("bad", [None, "333", 0, -1, 1.5])
def test_any_has_skill_answers_false_for_a_junk_id_and_survives_junk_rows(bad):
    """[RED] A nil, string or non-positive id is false; a character whose skills section holds
    junk rows does not raise."""
    a = skill_world()
    rec = a._char_shell(REALM, "Junk")
    rec["realmId"], rec["faction"] = REALM_ID, "Alliance"
    rec["skills"] = a._py_to_lua({"Enchanting": "bad", "Other": {"rank": 3}})
    assert a.g.Ironledger_Capture.AnyHasSkill(bad) is False


def test_any_has_skill_does_not_write_the_saved_variables():
    """[RED] A read leaves Ironledger_CaptureDB as it was."""
    a = skill_world()
    seed_other_character(a, "Amy", skills={ENCHANTING: ("Enchanting", 1)})
    before = _to_py(a.g.Ironledger_CaptureDB)
    has_skill(a, ENCHANTING)
    assert _to_py(a.g.Ironledger_CaptureDB) == before


def test_get_holders_never_excludes_the_logged_in_character():
    """[RED] Naming the player in `exclude` leaves its own holdings listed."""
    a = boot({ITEM: 5})
    assert as_pairs(holders(a, ITEM, exclude=["Bob"])) == [("Bob", 5)]
