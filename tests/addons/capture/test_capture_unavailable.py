"""Host-side specs for ADR 0353: the addon REPORTS each facet the client cannot capture.

RED phase (red-phase agent, ADR 0139). The requirements table, the `c["unavailable"]`
report, the schema bump and the removal of `EVENT_REQUIRES_GLOBAL` do not exist yet. These
drive the **real, unmodified** addon through the mock WoW client and assert on the emitted
`Ironledger_CaptureDB` (`Addon.unavailable()` reads the character entry's report).

Interface under test (the ratified plan, ADR 0353 D1/D3 + Rulings R5/R10):
  * `entry()` writes `c["unavailable"]` beside `c["client"]` on every refresh, replaced
    wholesale: `{facetKey = {sorted, de-duplicated names unsatisfied across ALL
    alternatives}}`; a capturable facet has no key; `{}` means every facet is capturable.
  * Globals are resolved live on each refresh; `event:NAME` requirements are judged once at
    load from the static registration. The addon prints nothing about it.
  * Forever (after 0350, 0349 and 0352) reports exactly: talents, pvpStanding,
    spellLearns, xp_gains.mobLevel, dungeons.kills, deaths.killer.
    (ADR 0352 R6: consumables is capturable on Forever, fed by the player's own cast.)

Right-reason red: today no entry carries an `unavailable` key, so `Addon.unavailable()` is
`None` and every positive assertion fails against that absence; the schema pin fails on the
unchanged version; the source pin fails because `EVENT_REQUIRES_GLOBAL` still exists. The
guards below (a capture that works must NOT be reported; a section that Forever never
writes) pass now and stay green.
"""
from __future__ import annotations

import pytest

from tests.suite_defaults import REALM
from tests.wow_addon_harness import _ADDON, SCHEMA_VERSION, Addon, load_addon


# ADR 0355: the kill XP mob level, the world census and the death killer are read from the
# client's own kill and death events on Forever; only the dungeon census (0449) still needs the
# combat log there.
FOREVER_REPORT_KEYS = {
    "dungeons.kills",
    "currencies",   # ADR 0396: no staged catalog on a bare Forever boot
}
COMBAT_LOG_KEYS = ("dungeons.kills",)
EVENT_ARM_KEYS = ("xp_gains.mobLevel", "world_kills", "deaths.killer")


# -- helpers -------------------------------------------------------------------

def _refresh(a: Addon, copper: int | None = None) -> None:
    """Drive one `entry()` refresh through the debounced money path."""
    a._refresh_n = getattr(a, "_refresh_n", 0) + 1
    a.set_time(1000 + a._refresh_n)
    a.set_money(copper if copper is not None else 1000 + a._refresh_n)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _report(a: Addon) -> dict:
    """The character's report; fails (rather than reading as 'nothing reported') when the
    entry carries no `unavailable` key at all, so a 'not reported' assertion cannot pass
    vacuously against an addon that predates the report."""
    report = a.unavailable()
    assert report is not None, "the character entry carries no `unavailable` report"
    return report


def _boot(client="forever", **kw) -> Addon:
    a = load_addon(client=client, **kw)
    _refresh(a)
    return a


def _drive_every_facet(a: Addon) -> None:
    """Trigger the capture of every facet the Forever client cannot give."""
    _refresh(a)
    a.fire("CHARACTER_POINTS_CHANGED")
    a.player_entering_world()
    a.honor_xp_update()
    a.set_spell_modern(1459, "Arcane Intellect")
    a.learn_spell(1459)
    a.stock_consumable(13446, 17534, item_name="Major Healing Potion")
    a.bag_update()
    a.use_item(17534)
    a.craft(spell_id=3871)
    a.enter_instance(43)
    a.fire("PLAYER_ENTERING_WORLD")
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")
    # ADR 0355: the kill and death event arm.
    event_victim = "Creature-0-4621-1-1164-3283-00000000AB"
    a.set_target(event_victim, "Venture Co. Enforcer", 17)
    a.party_kill(target_guid=event_victim)
    a.event_unit_died(event_victim)
    a.xp_kill_line("Venture Co. Enforcer", 276)
    a.advance(3)
    a.add_unit("target", "Creature-A", "Kobold Vermin", "Beast", 20)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 45 experience.")
    a.set_death_recap([{"event": "SWING_DAMAGE", "sourceGUID": "Creature-0-4621-1-1164-3268-00000000AC",
                        "timestamp": 1791407724.613}])
    a.fire("PLAYER_DEAD")
    a.fire("PLAYER_ALIVE")


def _observed(a: Addon) -> dict:
    ch = a.char()
    runs = ch.get("dungeons") or {}
    deaths = a.deaths()
    return {
        "talents": "talents" in ch,
        "pvpStanding": "pvpStanding" in ch,
        "spellLearns": bool(a.spell_learns()),
        "consumables": bool(a.consumables()),
        "crafts": bool(a.crafts()),
        "dungeons.kills": any(r.get("kills") for r in runs.values()),
        "xp_gains.mobLevel": any("mobLevel" in g for g in (ch.get("xp_gains") or {}).values()),
        "world_kills": bool(a.world_kills()),
        "deaths.killer": any(d.get("killerName") or d.get("killerGuid") for d in deaths),
    }


# -- L1/L2: the two reference reports ------------------------------------------


def test_forever_reports_exactly_the_measured_facets():
    a = _boot("forever")
    report = a.unavailable()
    assert report is not None
    assert set(report) == FOREVER_REPORT_KEYS


def test_forever_report_names_the_missing_accessors():
    report = _boot("forever").unavailable()
    assert report is not None
    assert "consumables" not in report, "ADR 0352 R6: the ledger is fed by the player's own cast"
    assert "crafts" not in report, "ADR 0349: Forever's id-keyed profession read is capturable"
    assert "talents" not in report, "ADR 0356: the trait-tree arm is capturable on Forever"
    assert "pvpStanding" not in report, "ADR 0357: the rank-points arm is capturable"
    assert "spellLearns" not in report, "ADR 0358: LEARNED_SPELL_IN_SKILL_LINE"
    for key in COMBAT_LOG_KEYS:
        assert "CombatLogGetCurrentEventInfo" in report[key], key
    for key in EVENT_ARM_KEYS:
        assert key not in report, f"ADR 0355: {key} is read from the kill and death events"


def test_forever_report_lists_are_sorted_deduplicated_nonempty_arrays():
    report = _boot("forever").unavailable()
    assert report is not None
    for key, names in report.items():
        assert isinstance(names, list) and names, key
        assert names == sorted(set(names)), key


def test_forever_does_not_report_the_facets_it_can_capture():
    report = _report(_boot("forever"))
    for key in ("questlog", "skills", "recipes", "reputation", "questsCompleted"):
        assert key not in report, key


# -- L3/L4/L5: when and how the report is written -------------------------------

def test_first_capture_without_login_writes_the_report():
    a = load_addon(client="forever")
    a.set_money(77)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    assert a.char().get("money"), "precondition: the capture ran without a login"
    assert a.unavailable() is not None


@pytest.mark.parametrize("junk", ["a string", 12345, True], ids=["string", "number", "bool"])
def test_a_malformed_prior_report_is_overwritten_without_error(junk):
    a = _boot("forever")
    a.g.Ironledger_CaptureDB["chars"][f"{REALM}.Bob"]["unavailable"] = junk
    _refresh(a)
    assert set(_report(a)) == FOREVER_REPORT_KEYS
    assert a.error_handler_calls() == []


def test_a_list_typed_prior_report_is_overwritten_without_error():
    a = _boot("forever")
    a.g.Ironledger_CaptureDB["chars"][f"{REALM}.Bob"]["unavailable"] = a._py_to_lua(["x", "y"])
    _refresh(a)
    assert set(_report(a)) == FOREVER_REPORT_KEYS
    assert a.error_handler_calls() == []


# -- L6: skip and report agree ---------------------------------------------------


# -- L7/L8: every unavailable facet's capture on Forever ---------------------------

def test_forever_every_unavailable_facet_stays_unwritten_but_money_still_is():
    a = load_addon(client="forever")
    _drive_every_facet(a)
    seen = _observed(a)
    # ADR 0352: Forever writes the consumable ledger (the player's own cast); nothing else here.
    assert seen.pop("consumables"), "ADR 0352: Forever captures a consumable use"
    assert seen.pop("spellLearns"), "ADR 0358: Forever captures a spell learn"
    for key in ("xp_gains.mobLevel", "world_kills", "deaths.killer"):
        assert seen.pop(key), f"ADR 0355: Forever captures {key} from the kill and death events"
    assert not any(seen.values()), {k: v for k, v in seen.items() if v}
    assert a.char().get("money"), "the capture that CAN run still runs"
    assert a.unavailable() is not None and set(a.unavailable()) == FOREVER_REPORT_KEYS


def test_forever_xp_kill_rows_and_death_rows_still_write_without_the_partial_field():
    a = load_addon(client="forever")
    _drive_every_facet(a)
    assert (a.char().get("xp_gains") or {}), "kill xp rows are still written"
    assert a.deaths(), "death rows are still written"


# -- L9: multi-arm skills -----------------------------------------------------------

@pytest.mark.parametrize("client", ["forever"])
def test_skills_are_not_reported_when_either_arm_exists(client):
    assert "skills" not in (_report(_boot(client)))


def test_skills_reported_with_the_c_skillinfo_names_when_absent():
    report = _boot("forever", absent_api=("C_SkillInfo",)).unavailable()
    assert report is not None
    assert report["skills"] == ["C_SkillInfo.GetNumSkillLines", "C_SkillInfo.GetSkillLineInfo"]


# -- L10: questlog (two alternatives, ADR 0350 / R10) -----------------------------

_NS_QL = {"C_QuestLog.GetNumQuestLogEntries", "C_QuestLog.GetInfo",
          "C_QuestLog.IsComplete", "C_QuestLog.IsFailed"}


@pytest.mark.parametrize("client", ["forever"])
def test_questlog_is_not_reported_when_either_arm_is_whole(client):
    assert "questlog" not in (_report(_boot(client)))


# -- L11: dotted-path resolution ----------------------------------------------------

def test_namespace_present_but_field_nil_is_unsatisfied():
    a = _boot("forever", absent_api=("C_QuestLog.GetInfo",))
    names = _report(a).get("questlog")
    assert names is not None and "C_QuestLog.GetInfo" in names
    assert "C_QuestLog.IsComplete" not in names


def test_namespace_nil_is_unsatisfied_and_does_not_error():
    a = _boot("forever", absent_api=("C_QuestLog",))
    names = _report(a).get("questlog")
    assert names is not None and _NS_QL <= set(names)
    assert a.error_handler_calls() == []


# -- L12: event requirements ----------------------------------------------------------


def test_registered_event_requirement_is_satisfied_under_forever():
    a = _boot("forever")
    assert a.is_registered("LEARNED_SPELL_IN_SKILL_LINE")
    assert "spellLearns" not in _report(a)


def test_unknown_event_reports_spell_learns_with_the_event_name_under_forever():
    a = _boot("forever", absent_events=("LEARNED_SPELL_IN_SKILL_LINE",))
    assert _report(a).get("spellLearns") == ["event:LEARNED_SPELL_IN_SKILL_LINE"]


def test_restricted_event_reports_spell_learns_with_the_event_name():
    a = _boot("forever", restricted_events=("LEARNED_SPELL_IN_SKILL_LINE",))
    assert _report(a).get("spellLearns") == ["event:LEARNED_SPELL_IN_SKILL_LINE"]


def test_event_requirement_is_judged_once_at_load_not_per_refresh():
    a = _boot("forever")
    a.lua.execute('MOCK.unknownEvents["LEARNED_SPELL_IN_SKILL_LINE"] = true')
    _refresh(a)
    assert "spellLearns" not in _report(a)


# -- L13: the shared combat-log event ---------------------------------------------------


def test_forever_never_attempts_the_restricted_combat_log_registration():
    a = _boot("forever")
    assert a.forbidden_registrations() == []
    assert not a.is_registered("COMBAT_LOG_EVENT_UNFILTERED")


# -- L14: the second list is gone ---------------------------------------------------------

def test_event_requires_global_is_removed_from_the_addon_source():
    assert "EVENT_REQUIRES_GLOBAL" not in _ADDON.read_text()


# -- L15: partial-source key ----------------------------------------------------------------

def test_field_level_key_is_reported_while_the_rest_of_the_section_captures():
    # ADR 0355: Forever now answers the mob level, so the partial-source client is one whose
    # event arm is refused.
    a = load_addon(client="forever", absent_events=("UNIT_DIED",))
    a.set_time(1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 45 experience.")
    _refresh(a)
    rows = list((a.char().get("xp_gains") or {}).values())
    assert rows and all("mobLevel" not in r for r in rows)
    report = _report(a)
    assert "xp_gains.mobLevel" in report
    assert "xp_gains" not in report


# -- L16: opportunistic gates are not reported ------------------------------------------------


# -- L17: runtime errors are not a property of the client -------------------------------------


# -- L18: relog over the same SavedVariables --------------------------------------------------


# -- L19: stability --------------------------------------------------------------------------

def test_report_is_stable_across_ten_refreshes_and_the_logout_flush():
    a = _boot("forever")
    first = _report(a)
    for _ in range(10):
        _refresh(a)
        assert a.unavailable() == first
    a.logout()
    assert a.unavailable() == first


# -- L20: the all-absent boot (cross-stack with CAPTURE_FACETS) -------------------------------

def test_all_absent_client_loads_and_reports_a_name_nobody_can_satisfy():
    a = load_addon(client="all_absent")
    a.deliver("PLAYER_LOGIN")
    report = a.unavailable()
    assert report, "the all-absent client must report something"
    for key, names in report.items():
        for name in names:
            if name.startswith("event:"):
                assert not a.is_registered(name.split(":", 1)[1]), (key, name)
            else:
                assert not a.api_exists(name), (key, name)


def test_every_reportable_key_has_a_label_and_every_label_is_reportable():
    from ironledger.query.layer import CAPTURE_FACETS

    a = load_addon(client="all_absent")
    a.deliver("PLAYER_LOGIN")
    report = set(_report(a))
    # ADR 0394: the pet facets are gated on the player being a Warlock (a class without pets
    # is not a capture gap), so they are reachable only through a Warlock boot missing one
    # accessor of each.
    warlock = load_addon(client="forever",
                         absent_api=("C_SpellBook.HasPetSpells", "GetPetSpellBonusDamage"))
    warlock.set_class("WARLOCK", 9)
    warlock.deliver("PLAYER_LOGIN")
    assert not {"pets", "pets.stats"} & report
    assert {"pets", "pets.stats"} <= set(_report(warlock))
    # ADR 0397: the Hunter pet facets are gated on the player being a Hunter, so they are
    # reachable only through a Hunter boot missing one accessor of each.
    hunter = load_addon(client="forever",
                        absent_api=("GetPetExperience", "C_StableInfo.GetNumStableSlots"))
    hunter.set_class("HUNTER", 3)
    hunter.deliver("PLAYER_LOGIN")
    assert not {"pets.hunter", "petStable"} & report
    assert {"pets.hunter", "petStable"} <= set(_report(hunter))
    assert report | {"pets", "pets.stats", "pets.hunter", "petStable"} == set(CAPTURE_FACETS)


# -- L21/L22 ---------------------------------------------------------------------------------

def test_schema_version_is_bumped_past_64_and_stamped():
    assert SCHEMA_VERSION > 64
    a = _boot("forever")
    assert a.db()["v"] == SCHEMA_VERSION


def test_the_report_is_never_printed_to_chat():
    a = _boot("forever")
    _drive_every_facet(a)
    assert a.unavailable()
    text = " ".join(a.print_calls()).lower()
    assert "unavailable" not in text
    for key in FOREVER_REPORT_KEYS:
        assert key.lower() not in text
