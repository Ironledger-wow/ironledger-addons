"""Host-side RED specs for the Forever PvP rank-points arm of ``pvpStanding`` (ADR 0357).

Drives the real, unmodified addon through the mock WoW client under the ``forever`` profile
(``C_MajorFactions.GetMajorFactionProgressionInfo(2800)`` present) and
asserts on the emitted ``["pvpStanding"]`` section.  Harness additions this file relies on
(all in ``tests/wow_addon_harness.py``): ``set_rank_points`` / ``set_rank_points_answer`` /
``set_rank_points_raises``, ``set_rank_titles`` / ``get_text_calls`` / ``set_get_text_raises``,
``set_arena_season``, ``set_pvp_tallies`` / ``set_pvp_tally_raises``.

Right-reason red at authoring time: ``captureStanding`` gated on the bare ``UnitPVPRank``
global, which Forever lacks, so no section was ever written there.  Guards (a section that is
correctly NOT written) passed then and must stay green.
"""
from __future__ import annotations

import copy

import pytest

from tests.addons.capture.test_capture_unavailable import _refresh
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

ALLIANCE_TITLES = {"PVP_RANK_7_1": "AllianceSergeant", "PVP_RANK_7_0": "HordeSergeant"}

FULL_KEYS = {"ts", "rank", "rankName", "rankPoints", "rankPointsNeeded", "weekRankCap",
             "seasonRankCap", "season", "kills", "killsToday", "killsYesterday"}
ABSENT_KEYS = ("rankProgress", "honorThisWeek", "honorLastWeek", "honorCurrency")


def _forever(**kw):
    kw.setdefault("player_sex", 2)
    a = load_addon(client="forever", **kw)
    a.set_rank_titles(dict(ALLIANCE_TITLES))
    return a


def _full(a, **rank_kw):
    """Stage the plan's full row (renownLevel 3 -> rank id 7)."""
    args = dict(renown_level=3, earned=120, threshold=900, week_cap=5, season_cap=14)
    args.update(rank_kw)
    a.set_rank_points(**args)
    a.set_arena_season(2)
    a.set_pvp_tallies(lifetime=(7, 0), today=(2, 0), yesterday=(1, 0))


def _standing(a):
    return a.pvp_standing()


# -- 1. requirement row ---------------------------------------------------------------

def test_forever_does_not_report_pvp_standing_unavailable():
    a = _forever()
    _refresh(a)
    assert "pvpStanding" not in (a.unavailable() or {})


def test_forever_without_the_rank_points_reader_reports_its_name():
    a = _forever()
    a.drop_api("C_MajorFactions")
    _refresh(a)
    names = set(a.unavailable()["pvpStanding"])
    assert "C_MajorFactions.GetMajorFactionProgressionInfo" in names


# -- 2. D4 write rule -----------------------------------------------------------------

def test_no_pvp_standing_means_no_section_written():
    a = _forever()
    a.set_rank_points(renown_level=0, earned=0, threshold=750)
    a.set_pvp_tallies(lifetime=(0, 0), today=(0, 0), yesterday=(0, 0))
    a.login()
    assert _standing(a) is None


@pytest.mark.parametrize("which", ["renown", "earned", "kills"])
def test_any_one_standing_signal_alone_writes_a_section(which):
    a = _forever()
    a.set_rank_points(renown_level=1 if which == "renown" else 0,
                      earned=5 if which == "earned" else 0, threshold=750)
    a.set_pvp_tallies(lifetime=(3 if which == "kills" else 0, 0))
    a.login()
    assert _standing(a) is not None


# -- 3. D3 mapping --------------------------------------------------------------------

def test_full_row_maps_every_d3_field_and_no_honor_keys():
    a = _forever()
    a.set_time(1781500000)
    _full(a)
    a.login()
    s = _standing(a)
    assert s is not None
    assert s["rank"] == 7                       # Rank_1 (5) + 3 - 1
    assert s["rankName"] == "AllianceSergeant"  # GetText("PVP_RANK_7_1", sex)
    assert s["rankPoints"] == 120
    assert s["rankPointsNeeded"] == 900
    assert s["weekRankCap"] == 5
    assert s["seasonRankCap"] == 14
    assert s["season"] == 2
    assert s["kills"] == 7
    assert s["killsToday"] == 2
    assert s["killsYesterday"] == 1
    assert s["ts"] == 1781500000
    for k in ABSENT_KEYS:
        assert k not in s, k
    assert set(s) == FULL_KEYS


def test_alliance_title_comes_from_token_suffix_1_with_the_players_sex():
    a = _forever(player_sex=3)
    _full(a)
    a.login()
    assert ("PVP_RANK_7_1", 3) in a.get_text_calls()


def test_horde_title_comes_from_token_suffix_0():
    a = _forever()
    a.set_faction("Horde")
    _full(a)
    a.login()
    assert _standing(a)["rankName"] == "HordeSergeant"


# -- 4. rank 0 ------------------------------------------------------------------------

def test_renown_zero_with_points_is_rank_zero_named_civilian():
    a = _forever()
    a.set_rank_points(renown_level=0, earned=40, threshold=750)
    a.login()
    s = _standing(a)
    assert s["rank"] == 0
    assert s["rankName"] == "Civilian"


# -- 5. R3 core read ------------------------------------------------------------------

def _break_core(a, how):
    if how == "string":
        a.set_rank_points(renown_level="three", earned=5)
    elif how == "missing":
        a.set_rank_points(renown_level=None, earned=5)
    elif how == "nil":
        a.set_rank_points_answer(None)
    else:
        a.set_rank_points_raises()


@pytest.mark.parametrize("how", ["string", "missing", "nil", "raises"])
def test_bad_core_read_writes_nothing(how):
    a = _forever()
    _break_core(a, how)
    a.set_pvp_tallies(lifetime=(9, 0))
    a.login()
    assert _standing(a) is None
    assert a.error_handler_calls() == []


@pytest.mark.parametrize("how", ["string", "missing", "nil", "raises"])
def test_bad_core_read_keeps_the_prior_section_byte_identical(how):
    a = _forever()
    _full(a)
    a.set_time(1781500000)
    a.login()
    before = copy.deepcopy(_standing(a))
    assert before is not None
    _break_core(a, how)
    a.set_time(1781509999)
    a.fire("UPDATE_FACTION")
    assert _standing(a) == before
    assert a.error_handler_calls() == []


# -- 6. R3 per-field guards -----------------------------------------------------------

def _season_raises(a): a.set_arena_season("raise")
def _season_string(a): a.set_arena_season("winter")
def _season_nil(a): a.set_arena_season(None)
def _life_raises(a): a.set_pvp_tally_raises("lifetime")
def _life_string(a): a.set_pvp_tallies(lifetime=("many", 0))
def _life_empty(a): a.set_pvp_tallies(lifetime=())
def _today_raises(a): a.set_pvp_tally_raises("today")
def _today_string(a): a.set_pvp_tallies(today=("many", 0))
def _yest_raises(a): a.set_pvp_tally_raises("yesterday")
def _yest_string(a): a.set_pvp_tallies(yesterday=("many", 0))
def _text_raises(a): a.set_get_text_raises()
def _text_number(a): a.set_rank_titles({"PVP_RANK_7_1": 5})
def _text_unknown(a): a.set_rank_titles({})


@pytest.mark.parametrize("break_it,omitted", [
    (_season_raises, "season"), (_season_string, "season"), (_season_nil, "season"),
    (_life_raises, "kills"), (_life_string, "kills"), (_life_empty, "kills"),
    (_today_raises, "killsToday"), (_today_string, "killsToday"),
    (_yest_raises, "killsYesterday"), (_yest_string, "killsYesterday"),
    (_text_raises, "rankName"), (_text_number, "rankName"), (_text_unknown, "rankName"),
])
def test_one_failing_field_read_omits_only_that_key(break_it, omitted):
    a = _forever()
    _full(a)
    break_it(a)
    a.login()
    s = _standing(a)
    assert s is not None
    assert omitted not in s            # omitted, never 0
    assert set(s) == FULL_KEYS - {omitted}
    assert a.error_handler_calls() == []


# -- 7. R3 unmappable rank ------------------------------------------------------------

def test_missing_rank_enum_omits_rank_and_its_title_but_keeps_the_rest():
    a = _forever()
    _full(a, renown_level=2)
    a.drop_api("Enum.PvPRanks")
    a.login()
    s = _standing(a)
    assert s is not None
    assert "rank" not in s and "rankName" not in s
    assert s["rankPoints"] == 120 and s["season"] == 2 and s["kills"] == 7
    assert a.error_handler_calls() == []


def test_rank_formula_is_not_clamped_above_rank_14():
    a = _forever()
    _full(a, renown_level=20)
    a.login()
    assert _standing(a)["rank"] == 5 + 20 - 1


# -- 8. D5 gate -----------------------------------------------------------------------

def test_update_faction_before_login_is_ignored_by_the_standing_refresh():
    a = _forever()
    a.set_rank_points(renown_level=0, earned=0, threshold=750)
    a.set_pvp_tallies(lifetime=(0, 52))
    a.set_reputation_factions([{"name": "Horde", "isHeader": True},
                               {"name": "Orgrimmar", "factionID": 76, "standing": 5,
                                "min": 3000, "max": 6000, "cur": 4200}])
    a.fire("UPDATE_FACTION")
    assert _standing(a) is None
    assert a.reputation() is not None      # captureReputation beside it still ran
    a.set_pvp_tallies(lifetime=(0, 0))
    a.login()
    assert _standing(a) is None
    a.set_rank_points(renown_level=1, earned=0, threshold=750)
    a.fire("UPDATE_FACTION")
    assert _standing(a) is not None


@pytest.mark.parametrize("stage", ["renown", "kills"])
def test_standing_is_never_read_before_login_but_is_written_at_login(stage):
    """Discriminating gate test: the staged data WOULD write a row, so the absence of a
    section before PLAYER_LOGIN proves the gate, and its presence after proves the data."""
    a = _forever()
    if stage == "renown":
        a.set_rank_points(renown_level=3, earned=0, threshold=750)
    else:
        a.set_rank_points(renown_level=0, earned=0, threshold=750)
        a.set_pvp_tallies(lifetime=(5, 0))
    a.fire("UPDATE_FACTION")
    assert _standing(a) is None
    a.login()
    assert _standing(a) is not None


# -- 9. D5 refresh --------------------------------------------------------------------

@pytest.mark.parametrize("event", ["UPDATE_FACTION", "HONOR_XP_UPDATE",
                                   "PLAYER_ENTERING_WORLD"])
def test_each_refresh_trigger_updates_the_section_after_login(event):
    a = _forever()
    _full(a)
    a.login()
    assert _standing(a)["rank"] == 7
    _full(a, renown_level=4)
    a.fire(event)
    assert _standing(a)["rank"] == 8


def test_player_entering_world_is_not_gated_by_login():
    a = _forever()
    _full(a)
    a.player_entering_world()
    assert _standing(a) is not None


# -- 10. R1 season reset --------------------------------------------------------------

def test_a_season_reset_to_zero_is_written_over_the_previous_row():
    a = _forever()
    _full(a)
    a.login()
    assert _standing(a)["rankPoints"] == 120
    a.set_rank_points(renown_level=0, earned=0, threshold=750, season_cap=14)
    a.set_pvp_tallies(lifetime=(0, 0), today=(0, 0), yesterday=(0, 0))
    a.fire("UPDATE_FACTION")
    s = _standing(a)
    assert s["rank"] == 0
    assert s["rankPoints"] == 0
    assert s["kills"] == 0


# -- 11. independence of the two UPDATE_FACTION consumers -----------------------------

_ROSTER = [{"name": "Horde", "isHeader": True},
           {"name": "Orgrimmar", "factionID": 76, "standing": 5, "min": 3000, "max": 6000,
            "cur": 4200}]


def test_a_raising_standing_read_does_not_stop_the_reputation_capture():
    a = _forever()
    a.login()
    a.set_rank_points_raises()
    a.set_reputation_factions(_ROSTER)
    a.fire("UPDATE_FACTION")
    assert a.reputation() is not None


def test_a_failing_reputation_walk_does_not_stop_the_standing_refresh():
    a = _forever()
    a.login()
    a.set_reputation_error()
    _full(a)
    a.fire("UPDATE_FACTION")
    assert _standing(a) is not None


def test_standing_refresh_never_expands_faction_headers():
    a = _forever()
    a.login()
    a.set_reputation_factions(_ROSTER)
    _full(a)
    before = a.reputation_expand_calls()
    a.fire("UPDATE_FACTION")
    assert a.reputation_expand_calls() - before == 1   # captureReputation's own single one
    assert _standing(a) is not None


# -- 13. SCHEMA_VERSION ---------------------------------------------------------------

def test_schema_version_moves_past_the_80_that_0358_takes():
    """0357 D7: the section gains keys and the bump marks it.  HEAD is 79 at plan time and
    the concurrent 0358 takes 80, so this ADR's floor is 81 (the repo's floor idiom)."""
    assert SCHEMA_VERSION >= 81
    a = _forever()
    _full(a)
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION
