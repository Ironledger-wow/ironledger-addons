"""Red-phase specs (ADR 0639 D2, the planner port): the generator of `addons/Ironledger_Professions/RouteData.lua`.

`backend/ironledger/ingest/addon_data/professions_data.py` renders every Forever product's fixed planner inputs into one Lua
file the addon reads at login: per profession its route bounds, its guide candidates (with the best
main rank), the spells any guide lists as main, its gap-fill candidates and its one-level craft
intermediates; the craft spells all of them name; trainer terms; the items those name; the typical
floor of each auction-house recipe item per realm id and faction; the Enchanting skill line id; the
hidden characters per realm id and faction.

  render_lua(conn) -> str          pure and deterministic (no timestamp, no random order)
  write_lua(conn, out=None, *, cfg=None) -> WriteReport   temp file + replace; `out=None` is
                                   `ironledger.store.paths.ironledger_professions_data_lua_paths(cfg)`
                                   (`IRONLEDGER_PROFESSIONS_LUA` overrides it; ADR 0735 D6)
  ironledger.ingest.run_all.main              calls write_lua after the host-steps block, never fatal

Binding shape (plan section 1; full words, an unknown fact is an ABSENT key, never 0 or ""):

  Ironledger_ProfessionsData[product] = {
    routes = {[Profession] = {profession, [skill_line_id], route_start, route_end,
        candidates = {{spell_id, from, to, [main_rank]}, ...},       sorted (from, to, spell_id)
        main_spells = {[spell_id] = true}, fills = {{spell_id, from}, ...},
        intermediates = {[product_item_id] = {{spell_id, product_qty, reagents}, ...}}}},
    spells = {[id] = {[name], [product_id], product_qty, trivial_low, trivial_high,
                      reagents = {{item_id, qty}, ...}, teachers = {item ids ascending}}},
    trainer = {[spell_id] = {[cost]}},
    items = {[id] = {[name], [quality], [vendor_buy = {num, den}], [vendor_sell], de,
                     [disenchant_value], [disenchant_reason]}},
    ah_floor = {[realm_id] = {[faction] = {[item_id] = copper}}},
    [enchanting_skill_line_id], hidden = {[realm_id] = {[faction] = {names}}} }

The `main_rank` is the 1-based ordinal of the candidate's first MAIN listing over the flattened
(guide name order, step order) step list (alternatives count in the ordinals, they just carry no
rank); `fills` carry no `to` (the window derives the green threshold from the spell's own range).

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
The module is imported inside each test so a missing function reds each test, not the collection.
Hermetic (ADR 0062): the `db` fixture, guides under tmp, the realm registry under tmp.
"""
from __future__ import annotations

import importlib
import json
import re

import pytest

from ironledger.query import layer as query_layer
from tests.ingest_runner_helpers import stub_run_group
from tests.ironledger_professions_fixtures import (blank_case, build_world, item_row, load_route_data,
                                             spell_row)
from tests.ironledger_professions_lua import W_DATA
from tests.ironledger_professions_world import (char, item, skill_line, spell, teach, trainer,
                                          vendor, write_guide)
from tests.suite_defaults import FACTION, GAME, REALM, REALM_ID

OTHER_REALM, OTHER_REALM_ID = "Classic Beta PvE 3", 4621


def _prd():
    return importlib.import_module("ironledger.ingest.addon_data.professions_data")


def _render(db) -> str:
    return _prd().render_lua(db)


def _written(*paths):
    """ADR 0735 D6: what a writer that wrote `paths` and skipped nothing returns."""
    from ironledger.ingest.addon_data.write import WriteReport
    return WriteReport(written=tuple(paths), skipped=())


def _data(db) -> dict:
    return load_route_data(_render(db)).get(GAME, {})


def _gen(db, monkeypatch, tmp_path, **kw) -> dict:
    """The generated data of a small case world."""
    build_world(blank_case(**kw), db, monkeypatch, tmp_path)
    return _data(db)


def _prune(v):
    """`v` without empty containers (an empty table and an absent key mean the same thing)."""
    if isinstance(v, dict):
        out = {k: _prune(x) for k, x in v.items()}
        return {k: x for k, x in out.items() if x not in ({}, [])}
    if isinstance(v, list):
        return [_prune(x) for x in v]
    return v


@pytest.fixture
def realms(monkeypatch, tmp_path):
    """A temp realm registry (ADR 0482) naming the suite realm and one more under the suite game,
    plus a realm under another game, so per-realm facts are keyed by registry realm id."""
    from ironledger.store import paths
    from ironledger.ingest.game_data import realms as registry

    seed = tmp_path / "realms.json"
    seed.write_text(json.dumps([
        {"game": GAME, "realm_id": REALM_ID, "realm": REALM},
        {"game": GAME, "realm_id": OTHER_REALM_ID, "realm": OTHER_REALM},
        {"game": "wow_classic_era", "realm_id": 5066, "realm": "Whitemane"}]))
    monkeypatch.setattr(paths, "REALMS_PATH", seed)
    registry.cache_clear()
    yield seed
    registry.cache_clear()


def _hide(monkeypatch, per_scope: dict):
    """`hidden_character_set` answers the folded names listed for `(realm, faction)`."""
    monkeypatch.setattr(
        query_layer, "hidden_character_set",
        lambda game, realm, faction: {query_layer._fold_name(n)
                                      for n in per_scope.get((realm, faction), ())})


S = spell_row
I = item_row


# ═══════════════════════ routes, candidates, main spells ═══════════════════════


def test_route_header_candidates_main_spells_and_ranks(db, monkeypatch, tmp_path):
    """[RED] The route carries its bounds over EVERY guide step (a step whose spell has no craft
    row counts toward the end), its candidates sorted (from, to, spell_id) and deduplicated across
    guides, each main candidate's rank (1-based ordinal over the flattened alpha-then-beta steps,
    alternatives counted but unranked), and the main spells (craft-row spells only)."""
    got = _gen(db, monkeypatch, tmp_path, guides=[
        {"guide": "alpha", "steps": [[1, 15, 100], [15, 30, 102, "alt"], [15, 30, 101], [30, 45, 103]]},
        {"guide": "beta", "steps": [[1, 15, 100]]}],
        spells=[S(100), S(101), S(102)])
    assert _prune(got["routes"]["Tailoring"]) == {
        "profession": "Tailoring", "skill_line_id": 197, "route_start": 1, "route_end": 45,
        "candidates": [{"spell_id": 100, "from": 1, "to": 15, "main_rank": 1},
                       {"spell_id": 101, "from": 15, "to": 30, "main_rank": 3},
                       {"spell_id": 102, "from": 15, "to": 30}],
        "main_spells": {100: True, 101: True}}


def test_a_spell_listed_at_two_ranges_is_two_candidates_and_an_alt_then_main_takes_the_main_rank(
        db, monkeypatch, tmp_path):
    """[RED] (spell, from, to) is the candidate's identity: 100 at 1-15 and at 15-30 are two; 101
    listed first as an alternative then as a main step carries the MAIN step's ordinal."""
    got = _gen(db, monkeypatch, tmp_path, guides=[
        {"guide": "alpha", "steps": [[1, 15, 100], [15, 30, 100], [1, 15, 101, "alt"], [1, 15, 101]]}],
        spells=[S(100), S(101)])
    assert got["routes"]["Tailoring"]["candidates"] == [
        {"spell_id": 100, "from": 1, "to": 15, "main_rank": 1},
        {"spell_id": 101, "from": 1, "to": 15, "main_rank": 4},
        {"spell_id": 100, "from": 15, "to": 30, "main_rank": 2}]


def test_bounds_count_steps_of_spells_with_no_craft_row_and_an_empty_guide_still_lists(
        db, monkeypatch, tmp_path):
    """[RED] A guide of one step whose spell has no craft row still has its bounds and no
    candidate, no skill line; a guide with no steps is a profession with bounds 0-0."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[5, 9, 999]]}]), db, monkeypatch, tmp_path)
    write_guide(monkeypatch, tmp_path, [], guide="alpha", profession="Cooking")
    routes = _data(db)["routes"]
    tailoring = _prune(routes["Tailoring"])
    assert (tailoring["route_start"], tailoring["route_end"]) == (5, 9)
    assert "candidates" not in tailoring and "skill_line_id" not in tailoring
    cooking = _prune(routes["Cooking"])
    assert (cooking.get("route_start", 0), cooking["route_end"]) == (0, 0)
    assert "candidates" not in cooking


def test_the_skill_line_id_is_the_planners_not_a_guides(db, monkeypatch, tmp_path):
    """[RED] Spells on child lines 198 and 199 of line 197 make the profession's line 197 (the
    parent), as `_route_skill_line` answers."""
    got = _gen(db, monkeypatch, tmp_path,
               guides=[{"guide": "alpha", "steps": [[1, 15, 100], [15, 30, 101]]}],
               skill_lines=[[197, 0, "Tailoring"], [198, 197, "Cloth"], [199, 197, "Leather"]],
               spells=[S(100, line=198), S(101, line=199)])
    assert got["routes"]["Tailoring"]["skill_line_id"] == 197


# ═══════════════════════ spells, fills, intermediates ═══════════════════════


def test_spell_facts_cover_candidates_fills_and_intermediates_with_ordered_reagents(
        db, monkeypatch, tmp_path):
    """[RED] A spell entry for every candidate, fill and intermediate (none for an unrelated one):
    name (absent when NULL), product, yield (1 with no product), skill-up colours, reagents in seq
    order, teaching items ascending."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 15, 100]]}],
        spells=[S(100, name="Elixir", product=1001, qty=2, yellow=20, grey=24,
                  reagents=[(2001, 3), (2000, 1)]),
                S(300, product=3001, reagents=[(2000, 1)]), S(777)],
        fills=[{"id": 200, "skill": 5, "with_line": False, "reagent": 2000, "yellow": 50,
                "grey": 90, "fee": 10}],
        teaching=[[3001, 100], [3000, 100]])
    build_world(case, db, monkeypatch, tmp_path)
    db.execute("UPDATE craft_spell SET name = NULL WHERE game = ? AND spell_id = 300", (GAME,))
    spells = _data(db)["spells"]
    assert spells[100] == {"name": "Elixir", "product_id": 1001, "product_qty": 2,
                           "trivial_low": 20, "trivial_high": 24,
                           "reagents": [{"item_id": 2001, "qty": 3}, {"item_id": 2000, "qty": 1}],
                           "teachers": [3000, 3001]}
    # 300 makes 3001, only a recipe item here, never a reagent: no one-level craft (0585 R10).
    assert 200 in spells and 300 not in spells and 777 not in spells
    assert spells[200]["trivial_low"] == 50 and spells[200]["trivial_high"] == 90


def test_fills_are_catalog_recipes_of_the_line_with_a_known_required_skill(
        db, monkeypatch, tmp_path):
    """[RED] A fill is `{spell_id, from}` (no `to`): `from` the recipe's required skill, 1 when
    granted with its line; sorted (from, green threshold, spell_id); a recipe with an unknown
    required skill, or on another line, is no fill."""
    got = _gen(db, monkeypatch, tmp_path,
               guides=[{"guide": "alpha", "steps": [[1, 60, 100]]}], spells=[S(100)],
               fills=[{"id": 202, "skill": 5, "with_line": False, "reagent": 2000, "yellow": 80, "grey": 120, "fee": 0},
                      {"id": 201, "skill": 5, "with_line": False, "reagent": 2000, "yellow": 22, "grey": 60, "fee": 0},
                      {"id": 203, "skill": None, "with_line": True, "reagent": 2000, "yellow": 90, "grey": 130, "fee": 0},
                      {"id": 204, "skill": None, "with_line": False, "reagent": 2000, "yellow": 30, "grey": 60, "fee": 0}])
    fills = got["routes"]["Tailoring"]["fills"]
    assert fills == [{"spell_id": 203, "from": 1}, {"spell_id": 201, "from": 5},
                     {"spell_id": 202, "from": 5}]
    assert all(set(f) == {"spell_id", "from"} for f in fills)


def test_intermediates_by_product_are_shipped_unfiltered_by_usability(db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4, replacing the 0639 one-line pin) For each item a candidate or fill
    needs as a reagent, the recipes of ANY line that make it, ordered by spell id, with their yield
    (1 when NULL), ordered reagents and top-level `skill_line_id`, WHETHER OR NOT anyone can use
    them (the window filters live): a child line resolves to its parent, a line with no
    `skill_line` row is its own top level. A recipe making an item nothing in the closure needs is
    absent."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        skill_lines=[[197, 0, "Tailoring"], [198, 197, "Cloth"]],
        spells=[S(100, reagents=[(2800, 1)]),
                S(302, product=2800, qty=3, reagents=[(2000, 1), (2001, 2)], line=198),
                S(301, product=2800, reagents=[(2002, 1)]),
                S(310, product=2801, reagents=[(2000, 1)]),            # makes an item nobody needs
                S(320, product=2800, reagents=[(2000, 1)], line=555)])  # a line with no row
    build_world(case, db, monkeypatch, tmp_path)
    got = _data(db)["routes"]["Tailoring"]["intermediates"]
    assert got == {2800: [
        {"spell_id": 301, "product_qty": 1, "skill_line_id": 197,
         "reagents": [{"item_id": 2002, "qty": 1}]},
        {"spell_id": 302, "product_qty": 3, "skill_line_id": 197,
         "reagents": [{"item_id": 2000, "qty": 1}, {"item_id": 2001, "qty": 2}]},
        {"spell_id": 320, "product_qty": 1, "skill_line_id": 555,
         "reagents": [{"item_id": 2000, "qty": 1}]}]}


def _bronze_case(**kw):
    """A Tailoring route whose spell 100 needs Bronze (2841), which Mining (186) smelts from Copper
    Bar (2840) and Tin Bar (2842), themselves smelted from ore: a closure across professions and
    depth. Spell 3999 makes an item (5000) nothing reaches."""
    return blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        skill_lines=[[197, 0, "Tailoring"], [186, 0, "Mining"]],
        spells=[S(100, reagents=[(2841, 1)]),
                S(3905, product=2841, qty=2, reagents=[(2840, 1), (2842, 1)], line=186),
                S(3902, product=2840, reagents=[(2770, 1)], line=186),
                S(3904, product=2842, reagents=[(2771, 1)], line=186),
                S(3999, product=5000, reagents=[(2770, 1)], line=186)], **kw)


def test_the_closure_crosses_professions_and_is_transitive(db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4) The intermediates of a route are every recipe, of any profession, that
    makes a reagent reachable from its candidates through other such recipes: Bronze (Mining) needs
    Copper Bar and Tin Bar, each smelted from ore. A recipe whose product nothing reaches (3999) is
    absent, and every closure recipe has a spell entry."""
    build_world(_bronze_case(), db, monkeypatch, tmp_path)
    data = _data(db)
    assert data["routes"]["Tailoring"]["intermediates"] == {
        2841: [{"spell_id": 3905, "product_qty": 2, "skill_line_id": 186,
                "reagents": [{"item_id": 2840, "qty": 1}, {"item_id": 2842, "qty": 1}]}],
        2840: [{"spell_id": 3902, "product_qty": 1, "skill_line_id": 186,
                "reagents": [{"item_id": 2770, "qty": 1}]}],
        2842: [{"spell_id": 3904, "product_qty": 1, "skill_line_id": 186,
                "reagents": [{"item_id": 2771, "qty": 1}]}]}
    assert {3905, 3902, 3904} <= set(data["spells"]) and 3999 not in data["spells"]


def test_a_recipe_line_resolves_to_its_top_level_line(db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4) `skill_line_id` of an intermediate is the recipe's TOP-LEVEL line: a
    child line's parent (Smelting 187 under Mining 186, Cloth 198 under Tailoring 197), the line
    itself when it has no parent or no `skill_line` row (555)."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        skill_lines=[[197, 0, "Tailoring"], [198, 197, "Cloth"], [186, 0, "Mining"],
                     [187, 186, "Smelting"]],
        spells=[S(100, reagents=[(2800, 1), (2801, 1), (2802, 1)]),
                S(11, product=2800, reagents=[(2000, 1)], line=187),
                S(12, product=2801, reagents=[(2000, 1)], line=198),
                S(13, product=2802, reagents=[(2000, 1)], line=555)])
    build_world(case, db, monkeypatch, tmp_path)
    got = _data(db)["routes"]["Tailoring"]["intermediates"]
    assert {k: v[0]["skill_line_id"] for k, v in got.items()} == {2800: 186, 2801: 197, 2802: 555}


def test_the_closure_terminates_on_a_cycle_and_lists_each_recipe_once(db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4) Bar is made from Loop and Loop from Bar: the closure ends, lists each
    recipe once, and two renders of the same world are byte-identical."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        skill_lines=[[197, 0, "Tailoring"], [186, 0, "Mining"]],
        spells=[S(100, reagents=[(2800, 1)]),
                S(3902, product=2800, reagents=[(2843, 1)], line=186),
                S(3906, product=2843, reagents=[(2800, 1)], line=186)])
    build_world(case, db, monkeypatch, tmp_path)
    first, second = _render(db), _render(db)
    assert first == second
    assert _data(db)["routes"]["Tailoring"]["intermediates"] == {
        2800: [{"spell_id": 3902, "product_qty": 1, "skill_line_id": 186,
                "reagents": [{"item_id": 2843, "qty": 1}]}],
        2843: [{"spell_id": 3906, "product_qty": 1, "skill_line_id": 186,
                "reagents": [{"item_id": 2800, "qty": 1}]}]}


# ═══════════════════════ trainer terms, items ═══════════════════════


def test_trainer_terms_for_every_spell_the_file_names(db, monkeypatch, tmp_path):
    """[RED] `trainer[spell]` is present for a spell in `trainer_terms` and carries `cost` when it
    has one: a captured fee beats the Tavern list's; a Tavern entry with no fee is present with no
    cost (a usable recipe, fee unknown); a spell neither holds has no entry; spells the file does
    not name (candidate, fill or intermediate) have none."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100], [11, 21, 101], [21, 31, 102]]}],
        spells=[S(100), S(101), S(102), S(500)],
        trainer=[[100, 1234, None], [900, 5, None]], tavern=[[100, 999, None], [101, None, None]])
    build_world(case, db, monkeypatch, tmp_path)
    trainer_terms = _data(db)["trainer"]
    assert trainer_terms[100] == {"cost": 1234}
    assert trainer_terms[101] == {}
    assert 102 not in trainer_terms and 500 not in trainer_terms and 900 not in trainer_terms


def test_trainer_terms_carry_the_required_skill_for_intermediates_of_every_profession(
        db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4) `trainer[spell]` is `trainer_terms` field by field, for every spell the
    file names and now the intermediates of other professions too: `cost` when a fee is known and
    `skill` when a required skill is (absent = unknown, never 0). A captured row's fee wins over the
    Tavern's, the Tavern's skill stands when the capture has none; a spell the file does not name
    (an unreached Mining recipe with a captured row, 900) has no entry."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        skill_lines=[[197, 0, "Tailoring"], [186, 0, "Mining"]],
        spells=[S(100, reagents=[(2840, 1), (2841, 1), (2842, 1), (2843, 1)]),
                S(3902, product=2840, reagents=[(2770, 1)], line=186),
                S(3903, product=2841, reagents=[(2770, 1)], line=186),
                S(3904, product=2842, reagents=[(2770, 1)], line=186),
                S(3905, product=2843, reagents=[(2770, 1)], line=186),
                S(900, product=5000, reagents=[(2770, 1)], line=186)],
        trainer=[[100, 1234, 5], [3902, 50, 75], [3903, 10, None], [900, 5, 5]],
        tavern_other={"Mining": [[3904, None, 60]]})
    build_world(case, db, monkeypatch, tmp_path)
    terms = _data(db)["trainer"]
    assert terms[100] == {"cost": 1234, "skill": 5}
    assert terms[3902] == {"cost": 50, "skill": 75}
    assert terms[3903] == {"cost": 10}
    assert terms[3904] == {"skill": 60}
    assert 3905 not in terms and 900 not in terms


def test_item_facts_close_over_the_cross_profession_chain(db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4) Items and vendor prices close over the chain: every reagent and product
    of a closure recipe (ore, both bars, Bronze) has an item entry with its vendor buy price, and an
    item only an unreached recipe names (5000) has none."""
    build_world(_bronze_case(
        items=[I(i, f"Item {i}") for i in (2770, 2771, 2840, 2841, 2842, 5000)],
        vendor_buy=[[2770, 5, 1]]), db, monkeypatch, tmp_path)
    items = _data(db)["items"]
    assert {2770, 2771, 2840, 2841, 2842} <= set(items) and 5000 not in items
    assert items[2770]["vendor_buy"] == {"num": 5, "den": 1}


def test_the_new_fields_round_trip_through_the_rendered_text(db, monkeypatch, tmp_path):
    """[RED] (ADR 0677 D4) `skill_line_id` and a trainer `skill` come back from the rendered Lua as
    whole integers (no float, no exponent), and the data is unchanged by a second render."""
    build_world(_bronze_case(trainer=[[3902, 50, 75]]), db, monkeypatch, tmp_path)
    text = _render(db)
    data = load_route_data(text)[GAME]
    entry = data["routes"]["Tailoring"]["intermediates"][2840][0]
    assert entry["skill_line_id"] == 186 and type(entry["skill_line_id"]) is int
    assert data["trainer"][3902] == {"cost": 50, "skill": 75}
    assert type(data["trainer"][3902]["skill"]) is int
    assert not re.search(r"(skill_line_id|skill)\s*=\s*\d+\.\d", text) and "e+" not in text
    assert load_route_data(_render(db))[GAME] == data


def test_item_facts_close_over_every_item_a_plan_can_name(db, monkeypatch, tmp_path):
    """[RED] Every reagent of a candidate, fill or intermediate, every teacher and every product
    has an item entry; an item nothing names has none. Quality is the client's number, vendor sell
    the stored price (0 stays 0), `de` False for an item that cannot be disenchanted."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        spells=[S(100, product=1001, reagents=[(2800, 1), (2001, 1)]),
                S(300, product=2800, reagents=[(2002, 1)])],
        items=[I(1001, "Green Cloak", quality="Uncommon", cls="Armor", ilvl=20, vendor=70),
               I(2001, "Thread", vendor=0), I(2002, "Dye", vendor=3), I(3000, "Pattern", vendor=3),
               I(9999, "Unrelated", vendor=1)],
        teaching=[[3000, 100]])
    build_world(case, db, monkeypatch, tmp_path)
    items = _data(db)["items"]
    assert items[1001]["name"] == "Green Cloak" and items[1001]["quality"] == 2
    assert items[1001]["vendor_sell"] == 70 and items[1001]["de"] is True
    assert items[2001]["vendor_sell"] == 0 and items[2001]["de"] is False
    assert {2002, 3000} <= set(items) and 9999 not in items
    assert items[2002]["quality"] == 1


def test_absent_means_unknown_never_zero_or_empty(db, monkeypatch, tmp_path):
    """[RED] An item missing from the catalog has no name, quality, sell price or buy price; a NULL
    sell price is absent; a spell with no product has no product id; a spell with no teacher has an
    empty teachers table; the unmeasured item has no value."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        spells=[S(100, reagents=[(2000, 1), (2001, 1), (2002, 1)])],
        items=[I(2001, "Null Sell", vendor=None), I(2002, "Plain", vendor=5)])
    build_world(case, db, monkeypatch, tmp_path)
    data = _data(db)
    assert "vendor_sell" not in data["items"][2001]
    assert not {"name", "quality", "vendor_sell", "vendor_buy", "disenchant_value"} & set(
        data["items"].get(2000, {}))
    assert "product_id" not in data["spells"][100] and not data["spells"][100]["teachers"]


def test_vendor_buy_is_the_exact_rational_the_planner_costs_with(db, monkeypatch, tmp_path):
    """[RED] `vendor_buy = {num, den}` of `_vendor_unit(price)` (whole integers): 50c a unit is
    50/1, 1c for 3 is 1/3, 10c for 200 is 1/20, 7200000000000003c for 8 is the exact
    7200000000000003/8; an item no vendor sells has none. The file prints no float and no `e+`."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}],
        spells=[S(100, reagents=[(2000, 1), (2001, 1), (2002, 1), (2003, 1), (2004, 1)])],
        items=[I(i, f"Item {i}") for i in range(2000, 2005)],
        vendor_buy=[[2000, 50, 1], [2001, 1, 3], [2002, 10, 200], [2003, 7200000000000003, 8]])
    build_world(case, db, monkeypatch, tmp_path)
    text = _render(db)
    items = load_route_data(text)[GAME]["items"]
    assert items[2000]["vendor_buy"] == {"num": 50, "den": 1}
    assert items[2001]["vendor_buy"] == {"num": 1, "den": 3}
    assert items[2002]["vendor_buy"] == {"num": 1, "den": 20}
    assert items[2003]["vendor_buy"] == {"num": 7200000000000003, "den": 8}
    assert "vendor_buy" not in items[2004]
    assert "e+" not in text and not re.search(r"\d[eE]\d", text)
    assert not re.search(r"(num|den)\s*=\s*\d+\.\d", text)


def test_disenchant_flag_value_and_reason(db, monkeypatch, tmp_path):
    """[RED] A de-able item: `de = true` and its measured `disenchant_value` (an int), or, with no
    measurement, `disenchant_reason` = the reason `_item_disenchant` gives (never both); an item
    the client refuses to disenchant: `de = false` and neither key. No samples anywhere."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100], [11, 21, 101], [21, 31, 102]]}],
        spells=[S(100, product=6001, qty=1), S(101, product=6002, qty=1), S(102, product=6003, qty=1)],
        items=[I(6001, "Measured", quality="Uncommon", cls="Armor", ilvl=20, vendor=70),
               I(6002, "Unmeasured", quality="Uncommon", cls="Armor", ilvl=20, vendor=70),
               I(6003, "Refused", quality="Uncommon", cls="Armor", ilvl=20, vendor=70, no_disenchant=1)],
        disenchant={"6001": 300})
    build_world(case, db, monkeypatch, tmp_path)
    items = _data(db)["items"]
    assert items[6001]["de"] is True and items[6001]["disenchant_value"] == 300
    assert "disenchant_reason" not in items[6001]
    expected_reason = query_layer._item_disenchant(db, 6002)[1]["reason"]
    assert items[6002]["de"] is True and "disenchant_value" not in items[6002]
    assert items[6002]["disenchant_reason"] == expected_reason and expected_reason
    assert items[6003]["de"] is False
    assert not {"disenchant_value", "disenchant_reason"} & set(items[6003])
    assert not any("samples" in k for it in items.values() for k in it)


def test_ah_floor_is_per_realm_and_faction_for_recipe_items_only(
        db, monkeypatch, tmp_path, realms):
    """[RED] `ah_floor[realm_id][faction][teacher item] = round(typical_ppu)` from
    `market_confidence(item, realm=, faction=)`, for each realm of the registry and both
    factions, teacher items only (a reagent has none), absent where it answers None; a float
    rounds as Python's `round` does (450.5 -> 450)."""
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100, reagents=[(2000, 1)])],
        teaching=[[7001, 100], [7002, 100]], items=[I(7001, "Pattern"), I(7002, "Pattern 2")])
    build_world(case, db, monkeypatch, tmp_path)
    table = {(REALM, "Alliance", 7001): 450.5, (REALM, "Horde", 7001): 12.0,
             (OTHER_REALM, "Alliance", 7001): 777.4}

    def conf(conn, item_id, *a, realm=None, faction=None, **k):
        v = table.get((realm, faction, item_id))
        return None if v is None else {"typical_ppu": v}

    monkeypatch.setattr(query_layer, "market_confidence", conf)
    floor = _data(db)["ah_floor"]
    assert floor[REALM_ID]["Alliance"] == {7001: 450}
    assert floor[REALM_ID]["Horde"] == {7001: 12}
    assert floor[OTHER_REALM_ID]["Alliance"] == {7001: 777}
    assert not floor[OTHER_REALM_ID].get("Horde")
    assert all(2000 not in per for realm in floor.values() for per in realm.values())


# ═══════════════════════ enchanting line, hidden characters ═══════════════════════


def test_the_enchanting_skill_line_id_is_the_top_level_line_named_enchanting(
        db, monkeypatch, tmp_path):
    """[RED] The `skill_line` row named Enchanting with parent 0 or NULL; a child line of that
    name is not it; with no such row the key is absent (no credit in game)."""
    case = blank_case(guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100)])
    build_world(case, db, monkeypatch, tmp_path)
    assert "enchanting_skill_line_id" not in _data(db)
    skill_line(db, 999, 197, name="Enchanting")
    assert "enchanting_skill_line_id" not in _data(db)
    skill_line(db, 333, None, name="Enchanting")
    assert _data(db)["enchanting_skill_line_id"] == 333


def test_hidden_characters_are_keyed_by_realm_id_and_faction(db, monkeypatch, tmp_path, realms):
    """[RED] Per registry realm id and faction, the stored names the hidden-character config
    marks (a bare name or a `Realm.Name` entry), exact and sorted; a faction or realm with none
    has no names."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100)]),
                db, monkeypatch, tmp_path)
    for name, faction, realm in (("Zed", "Horde", REALM), ("Ghost", "Horde", REALM),
                                 ("Seen", "Horde", REALM), ("Ally", "Alliance", REALM),
                                 ("Elsewhere", "Alliance", OTHER_REALM)):
        char(db, name, faction=faction, realm=realm)
    _hide(monkeypatch, {(REALM, "Horde"): {"zed", f"{REALM}.Ghost"},
                        (OTHER_REALM, "Alliance"): {"elsewhere"}})
    hidden = _data(db)["hidden"]
    assert hidden[REALM_ID]["Horde"] == ["Ghost", "Zed"]
    assert not hidden[REALM_ID].get("Alliance")
    assert hidden[OTHER_REALM_ID]["Alliance"] == ["Elsewhere"]
    assert not hidden[OTHER_REALM_ID].get("Horde")


def test_a_regeneration_carries_the_new_hidden_list_and_value(db, monkeypatch, tmp_path, realms):
    """[RED] A re-render after a config or measurement change carries the new hidden list and the
    new disenchant value, so the addon holds the old ones only until the next /reload."""
    build_world(blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100, product=1001)],
        items=[I(1001, "Green", quality="Uncommon", cls="Armor", ilvl=20, vendor=1)],
        disenchant={"1001": 400}), db, monkeypatch, tmp_path)
    char(db, "C", faction="Alliance")
    _hide(monkeypatch, {(REALM, "Alliance"): {"c"}})
    before = _data(db)
    _hide(monkeypatch, {})
    monkeypatch.setattr(query_layer, "disenchant_value", lambda conn, item_id: {"value": 500})
    after = _data(db)
    assert before["hidden"][REALM_ID]["Alliance"] == ["C"]
    assert not after["hidden"].get(REALM_ID, {}).get("Alliance")
    assert (before["items"][1001]["disenchant_value"], after["items"][1001]["disenchant_value"]) == (400, 500)


# ═══════════════════════ the file itself ═══════════════════════


def test_route_data_is_keyed_by_product_and_begins_with_the_generated_comment(
        db, monkeypatch, tmp_path):
    """[RED] The text starts with the generated-file comment, carries no em dash and holds the
    routes under the product code."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100)]),
                db, monkeypatch, tmp_path)
    text = _render(db)
    assert text.startswith("-- Generated by") and "—" not in text
    assert set(load_route_data(text)) == {GAME}
    assert "Tailoring" in load_route_data(text)[GAME]["routes"]


def test_generator_roundtrips_hostile_strings(db, monkeypatch, tmp_path):
    """[RED] Names with quotes, backslashes, newlines, long brackets and unicode survive Lua
    serialization byte for byte, a reagent list of ten keeps its order, and the largest item id
    comes back an integer."""
    names = {2000: "Elixir of the \"Sage\"", 2001: "Back\\slash", 2002: "line1\nline2",
             2003: "]]", 2004: "Ja’zzy é", 2005: "Hunter's Mark", 2006: "x]=]y"}
    reagents = [(2000 + i, i + 1) for i in range(7)] + [(2147483647, 1), (3001, 2), (3002, 3)]
    case = blank_case(
        guides=[{"guide": "alpha", "steps": [[1, 9, 101]]}],
        spells=[S(101, product=1001, name="The \"Quoted\" \\ Spell\nline", reagents=reagents)],
        items=[I(iid, name, vendor=123456789) for iid, name in names.items()]
        + [I(2147483647, "Max Id", vendor=1), I(1001, "Made", vendor=7)])
    build_world(case, db, monkeypatch, tmp_path)
    out = tmp_path / "out" / "RouteData.lua"
    out.parent.mkdir()
    _prd().write_lua(db, out)
    text = out.read_text(encoding="utf-8")
    data = load_route_data(text)[GAME]
    for iid, name in names.items():
        assert data["items"][iid]["name"] == name
    assert data["items"][2147483647]["name"] == "Max Id"
    assert data["items"][2005]["vendor_sell"] == 123456789
    assert data["spells"][101]["name"] == "The \"Quoted\" \\ Spell\nline"
    assert [(r["item_id"], r["qty"]) for r in data["spells"][101]["reagents"]] == reagents
    assert "—" not in text and not re.search(r"=\s*nil\b", text)


def test_generator_preserves_order_and_is_deterministic(db, monkeypatch, tmp_path):
    """[RED] Reagents come back in seq order whatever the row insert order, teaching items
    ascending, two renders are byte-identical and carry no timestamp, a changed database changes
    the text and the written file replaces the old one with no temp file left."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[1, 9, 101]]}],
                           spells=[S(101, product=1001)], items=[I(10, "Ten", vendor=1)]),
                db, monkeypatch, tmp_path)
    for seq, item_id, qty in ((3, 30, 3), (1, 10, 1), (2, 20, 2)):
        db.execute("INSERT INTO craft_spell_reagent(game, spell_id, seq, item_id, qty) "
                   "VALUES(?,?,?,?,?)", (GAME, 101, seq, item_id, qty))
    for teacher in (30, 10, 20):
        teach(db, teacher, 101)
    first, second = _render(db), _render(db)
    assert first == second
    assert not re.search(r"os\.(date|time)|\b20\d\d-\d\d-\d\d", first)
    spell101 = load_route_data(first)[GAME]["spells"][101]
    assert [r["item_id"] for r in spell101["reagents"]] == [10, 20, 30]
    assert spell101["teachers"] == [10, 20, 30]

    out = tmp_path / "gen" / "RouteData.lua"
    out.parent.mkdir()
    _prd().write_lua(db, out)
    _prd().write_lua(db, out)
    assert out.read_text(encoding="utf-8") == first
    item(db, 20, "Twenty", vendor=2)
    _prd().write_lua(db, out)
    third = out.read_text(encoding="utf-8")
    assert third != first
    assert load_route_data(third)[GAME]["items"][20]["name"] == "Twenty"
    assert list(out.parent.iterdir()) == [out]


def test_generator_scopes_to_forever_products_with_routes(db, monkeypatch, tmp_path):
    """[RED] Only a Forever product that has routes gets an entry; a decoy Era route is absent."""
    spell(db, 100)
    write_guide(monkeypatch, tmp_path, [(1, 20, 100)], profession="Tailoring", game=GAME)
    write_guide(monkeypatch, tmp_path, [(1, 20, 100)], profession="Tailoring", game="wow_classic_era")
    assert set(load_route_data(_render(db))) == {GAME}


def test_generator_with_no_routes_is_valid_lua(db, monkeypatch, tmp_path):
    """[GUARD] With no route for any product the file still loads, holds no product, and a second
    write replaces the first."""
    monkeypatch.setattr(query_layer, "PROFESSION_GUIDES_DIR", tmp_path / "no_guides")
    out = tmp_path / "RouteData.lua"
    report = _prd().write_lua(db, out)
    assert report.written == (out,) and out.is_file()
    assert load_route_data(out.read_text(encoding="utf-8")) == {}
    out.write_text("stale")
    _prd().write_lua(db, out)
    assert load_route_data(out.read_text(encoding="utf-8")) == {}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("RouteData")] == ["RouteData.lua"]


def test_generator_failure_leaves_the_previous_file(db, monkeypatch, tmp_path):
    """[RED] A render that raises propagates and leaves the earlier good file untouched (a temp
    file plus a replace), with no temp file behind."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100)]),
                db, monkeypatch, tmp_path)
    out = tmp_path / "gen" / "RouteData.lua"
    out.parent.mkdir()
    prd = _prd()
    prd.write_lua(db, out)
    good = out.read_bytes()

    def boom(conn):
        raise RuntimeError("render failed")

    monkeypatch.setattr(prd, "render_lua", boom)
    with pytest.raises(RuntimeError, match="render failed"):
        prd.write_lua(db, out)
    assert out.read_bytes() == good
    assert list(out.parent.iterdir()) == [out]


# ═══════════════════════ the hand-written world ═══════════════════════


def _world_w(db, monkeypatch, tmp_path, realms):
    """World W's database: the guides, craft rows, teachers, trainer fee, vendors, items, a measured
    disenchant value, the Enchanting line and a hidden character."""
    write_guide(monkeypatch, tmp_path,
                [(1, 15, 1001), (15, 30, 1002), (30, 60, 1003), (15, 30, 1006, "alt")],
                profession="Alchemy")
    write_guide(monkeypatch, tmp_path, [(1, 60, 1005)], profession="Blacksmithing")
    write_guide(monkeypatch, tmp_path, [(1, 60, 1004)], profession="Tailoring")
    for sid, s in W_DATA["spells"].items():
        line = {1001: 171, 1002: 171, 1003: 171, 1006: 171, 1005: 164, 1004: 197}[sid]
        spell(db, sid, product=s.get("product_id"), qty=s["product_qty"] if s.get("product_id") else None,
              reagents=[(r["item_id"], r["qty"]) for r in s["reagents"]], yellow=s["trivial_low"],
              grey=s["trivial_high"], name=s["name"], line=line)
        for t in s["teachers"] or []:
            teach(db, t, sid)
    trainer(db, 1006, 90000)
    sells = {iid: it["vendor_sell"] for iid, it in W_DATA["items"].items()}
    for iid, it in W_DATA["items"].items():
        green = it["de"]
        item(db, iid, it["name"], quality="Uncommon" if it["quality"] == 2 else "Common",
             cls="Armor" if green else "Trade Goods", ilvl=20 if green else None, vendor=sells[iid])
        if "vendor_buy" in it:
            vendor(db, iid, it["vendor_buy"]["num"] // it["vendor_buy"]["den"])
    skill_line(db, 333, 0, name="Enchanting")
    char(db, "Hid")
    _hide(monkeypatch, {(REALM, FACTION): {"hid"}})
    monkeypatch.setattr(query_layer, "disenchant_value", lambda conn, item_id: (
        {"value": 300} if item_id == 6002 else None))
    monkeypatch.setattr(query_layer, "market_confidence", lambda *a, **k: None)


def test_the_hand_written_world_is_the_generators_output(db, monkeypatch, tmp_path, realms):
    """[RED] World W (`tests/ironledger_professions_lua.py::W_DATA`), which the window specs boot, is
    exactly what the generator writes for the equivalent database (empty tables and absent keys
    read the same), so the window specs' hand-derived numbers are over real generated data."""
    _world_w(db, monkeypatch, tmp_path, realms)
    got = _prune(_data(db))
    want = _prune(W_DATA)
    assert got == want


# ═══════════════════════ hidden by realm id, the path, the ingest ═══════════════════════


def test_the_path_override_and_default(monkeypatch, tmp_path):
    """[GUARD] `IRONLEDGER_PROFESSIONS_LUA` points the path at a temp file; unset it is each declared
    install's own Ironledger_Professions/RouteData.lua (ADR 0735 D6), and the checkout's copy (which
    the first copy install takes) stays ignored by git."""
    from ironledger.store import paths

    monkeypatch.setenv("IRONLEDGER_PROFESSIONS_LUA", str(tmp_path / "X.lua"))
    assert paths.ironledger_professions_data_lua_paths() == [tmp_path / "X.lua"]
    monkeypatch.delenv("IRONLEDGER_PROFESSIONS_LUA")
    monkeypatch.delenv("WOW_INSTALL_ROOT", raising=False)
    install = tmp_path / "wow"
    cfg = {"sources": [{"product": GAME, "install": str(install), "account": "ACC"}]}
    assert paths.ironledger_professions_data_lua_paths(cfg) == [
        install / "Interface" / "AddOns" / "Ironledger_Professions" / "RouteData.lua"]
    ignored = (paths.ROOT / ".gitignore").read_text().splitlines()
    assert "addons/Ironledger_Professions/RouteData.lua" in [ln.strip() for ln in ignored]


def test_write_lua_honours_the_override_and_returns_the_path(db, monkeypatch, tmp_path):
    """[RED] With no `out` the file lands at the (overridden) path, and its text is exactly
    `render_lua`'s."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[1, 11, 100]]}], spells=[S(100)]),
                db, monkeypatch, tmp_path)
    target = tmp_path / "elsewhere" / "RouteData.lua"
    target.parent.mkdir()
    monkeypatch.setenv("IRONLEDGER_PROFESSIONS_LUA", str(target))
    report = _prd().write_lua(db)
    assert report.written == (target,)
    assert target.read_text(encoding="utf-8") == _render(db)


def _drive_ingest(monkeypatch, tmp_path, capsys, calls, *, write_lua):
    """`ingest_all.main` with every ingest stubbed (the idiom of test_ingest_all_stale_steps_0427),
    recording each `_run` module, then the host-steps write, then the route-data write."""
    import ironledger.ingest.client.host_steps as hs
    from ironledger.ingest import run_all as ingest_all

    prd = _prd()
    monkeypatch.setattr(ingest_all, "_read_marker", lambda: {})
    monkeypatch.setattr(ingest_all, "_MARKER", tmp_path / "marker.json")
    monkeypatch.setattr(ingest_all, "_run",
                        lambda module, *a, **k: calls.append(module) or {"note": "fine"})
    stub_run_group(monkeypatch)

    def host_write(conn, *a, **k):
        calls.append("host_steps")
        return _written(tmp_path / "HostSteps.lua")

    monkeypatch.setattr(hs, "write_lua", host_write)
    monkeypatch.setattr(prd, "write_lua", write_lua)
    monkeypatch.setattr(ingest_all.sys, "argv", ["ironledger-ingest-all", "--force"])
    rc = ingest_all.main()
    return rc, json.loads(capsys.readouterr().out)


def test_ingest_all_writes_route_data_last(monkeypatch, tmp_path, capsys):
    """[GUARD] One write, after every ingest the run made and after the host-steps write, and the
    summary names the file."""
    calls: list = []
    written = _written(tmp_path / "RouteData.lua")

    def route_write(conn, *a, **k):
        calls.append("route_data")
        return written

    rc, summary = _drive_ingest(monkeypatch, tmp_path, capsys, calls, write_lua=route_write)
    assert calls.count("route_data") == 1 and calls[-1] == "route_data"
    assert calls.index("host_steps") < calls.index("route_data")
    assert summary["ironledger_professions"] == [str(p) for p in written.written]
    assert "ironledger_professions_error" not in summary


def test_a_failing_route_data_write_is_reported_never_fatal(monkeypatch, tmp_path, capsys):
    """[GUARD] A write that raises is `ironledger_professions_error`; `ok`, `errors` and the exit code
    are exactly a clean run's."""
    def fine(conn, *a, **k):
        return _written(tmp_path / "RouteData.lua")

    def broken(conn, *a, **k):
        raise OSError("no addon folder")

    rc0, clean = _drive_ingest(monkeypatch, tmp_path, capsys, [], write_lua=fine)
    rc1, failed = _drive_ingest(monkeypatch, tmp_path, capsys, [], write_lua=broken)
    assert failed["ironledger_professions_error"] == "no addon folder"
    assert "ironledger_professions" not in failed
    assert (rc1, failed["ok"], failed["errors"]) == (rc0, clean["ok"], clean["errors"])


def test_render_reads_named_columns_on_a_connection_with_no_row_factory(db, monkeypatch, tmp_path):
    """The ingest hands `write_lua` a plain `connect_readonly` connection (tuple rows). Rendering
    on it gives the same text as on a `sqlite3.Row` connection and leaves the caller's
    `row_factory` as it was."""
    build_world(blank_case(guides=[{"guide": "alpha", "steps": [[1, 15, 100]]}], spells=[S(100)]),
                db, monkeypatch, tmp_path)
    expected = _render(db)
    db.row_factory = None
    assert _render(db) == expected
    assert db.row_factory is None
