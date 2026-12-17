"""ADR 0010 D1, D2 (issue #74): `scripts/render-professions-routes` renders Ironledger_Professions'
committed `Routes.lua` from `data/professions/`.

    build(data_dir) -> {"game", "professions": {name: {"skill_line_id", "steps": [{"spell_id",
        "from", "to", "alternatives": [spell ids]}]}}, "spells": {id: facts}, "items": {id: facts}}
    render(data_dir) -> the Lua text: one global, `Ironledger_ProfessionsRoutes`, holding `build`
    main(argv=None)  writes addons/Ironledger_Professions/Routes.lua (or `--out`)

A step covers skills `from <= s < to`. Pure Python: the Lua is only parsed, with the harness's Lua runtime.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys

import pytest

from tests import REPO_ROOT
from tests.wow_addon_harness import LuaRuntime

SCRIPT = REPO_ROOT / "scripts" / "render-professions-routes"
DATA = REPO_ROOT / "data" / "professions"
ROUTES = REPO_ROOT / "addons" / "Ironledger_Professions" / "Routes.lua"
SEED_PROFESSIONS = {"alchemy", "blacksmithing", "cooking", "enchanting", "engineering",
                    "first aid", "leatherworking", "tailoring"}
PRICE_WORDS = ("price", "vendor", "disenchant", "floor", "buyout", "auction", "value", "worth")


def _mod():
    loader = importlib.machinery.SourceFileLoader("render_professions_routes", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _guide(root, profession, guide, steps):
    folder = root / "guides" / profession.lower()
    folder.mkdir(parents=True, exist_ok=True)
    body = []
    for st in steps:
        d = {"from": st[0], "to": st[1], "spell_id": st[2]}
        if len(st) > 3:
            d["alternative"] = True
        body.append(d)
    (folder / f"{guide}.json").write_text(json.dumps(
        {"game": "wowf", "profession": profession, "guide": guide, "steps": body}))


def _recipes(root, spells, items=None, professions=None):
    (root / "recipes.json").write_text(json.dumps({
        "game": "wowf", "professions": professions or {"Tailoring": 197},
        "spells": {str(k): v for k, v in spells.items()},
        "items": {str(k): v for k, v in (items or {}).items()}}))


def _spell(n, **kw):
    return {"name": f"Recipe {n}", "trivial_low": 1, "trivial_high": 20, "reagents": [],
            "teachers": [], **kw}


@pytest.fixture
def data(tmp_path):
    """Tailoring: wow-professions main 1..10 (101), 10..20 (102), a gap 20..30 covered only by
    alternatives (103, then 104), main 30..40 (105), and alternatives 106 (5..15) and 107
    (12..18); wowhead 1..12 (108), 10..20 (102, already the step's own), 25..35 (109)."""
    root = tmp_path / "professions"
    _guide(root, "Tailoring", "wow-professions",
           [(1, 10, 101), (10, 20, 102), (30, 40, 105), (20, 30, 103, "alt"), (20, 30, 104, "alt"),
            (5, 15, 106, "alt"), (12, 18, 107, "alt")])
    _guide(root, "Tailoring", "wowhead", [(1, 12, 108), (10, 20, 102), (25, 35, 109)])
    spells = {n: _spell(n) for n in range(101, 110)}
    spells[101] = _spell(101, product_id=2996, product_qty=1,
                         reagents=[{"item_id": 2589, "qty": 2}, {"item_id": 2320, "qty": 1}],
                         teachers=[5001], trainer={"skill": 1, "cost": 10})
    items = {2996: {"name": "Bolt of Linen Cloth", "quality": 1},
             2589: {"name": "Linen Cloth", "quality": 1}, 2320: {"name": "Coarse Thread"},
             5001: {"name": "Pattern: Test", "quality": 2}, 9999: {"name": "Unused"}}
    _recipes(root, spells, items)
    return root


# ═══════════════════════ the committed data ═══════════════════════


def test_the_guides_are_committed_for_the_eight_professions():
    """D2.2: each profession's two snapshots, wow-professions and wowhead, are here."""
    folders = {p.name for p in (DATA / "guides").iterdir() if p.is_dir()}
    assert folders == SEED_PROFESSIONS
    for name in folders:
        assert {p.name for p in (DATA / "guides" / name).glob("*.json")} == {
            "wow-professions.json", "wowhead.json"}


def test_recipes_json_names_every_guide_spell_and_each_professions_skill_line():
    """D2.2: `recipes.json` carries every spell any guide names, and a skill line id for every
    guided profession."""
    recipes = json.loads((DATA / "recipes.json").read_text())
    named, professions = set(), set()
    for path in (DATA / "guides").glob("*/*.json"):
        guide = json.loads(path.read_text())
        professions.add(guide["profession"])
        named.update(st["spell_id"] for st in guide["steps"])
    assert named <= {int(k) for k in recipes["spells"]}
    assert set(recipes["professions"]) == professions


def test_the_committed_routes_lua_is_a_fresh_render():
    """D2.3: `Routes.lua` is exactly what the script renders from the committed data."""
    assert ROUTES.is_file(), "addons/Ironledger_Professions/Routes.lua is missing"
    assert ROUTES.read_text() == _mod().render(DATA), (
        "Routes.lua differs from its sources; run "
        "`scripts/dev python scripts/render-professions-routes` and commit the result")


def test_the_script_runs_on_the_standard_library_alone(tmp_path):
    """D2.3: isolated (`-I -S`, no site-packages), the script renders the committed data."""
    out = tmp_path / "Routes.lua"
    subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), "--out", str(out)], check=True,
                   capture_output=True, text=True)
    assert out.read_text() == ROUTES.read_text()


# ═══════════════════════ the route (D1) ═══════════════════════


def test_the_route_is_wow_professions_main_steps_in_order_with_the_gap_filled(data):
    """D1.1: the main steps in guide order; a range only alternatives cover (20..30) takes the
    first listed alternative (103), over that range."""
    steps = _mod().build(data)["professions"]["Tailoring"]["steps"]
    assert [(s["from"], s["to"], s["spell_id"]) for s in steps] == [
        (1, 10, 101), (10, 20, 102), (20, 30, 103), (30, 40, 105)]


def test_alternatives_are_the_guides_own_then_wowheads_each_once_never_the_step(data):
    """D1.2: alternatives overlapping the step, wow-professions' first then wowhead's, each spell
    once, never the step's own spell."""
    steps = _mod().build(data)["professions"]["Tailoring"]["steps"]
    by_from = {s["from"]: s["alternatives"] for s in steps}
    assert by_from[1] == [106, 108]
    assert by_from[10] == [106, 107, 108]
    assert by_from[20] == [104, 109]
    assert by_from[30] == [109]


def test_at_most_five_alternatives(tmp_path):
    """D1.2: at most 5, the first five in that order."""
    root = tmp_path / "p"
    _guide(root, "Tailoring", "wow-professions",
           [(1, 10, 1)] + [(1, 10, 10 + n, "alt") for n in range(4)])
    _guide(root, "Tailoring", "wowhead", [(1, 10, 20 + n) for n in range(4)])
    _recipes(root, {n: _spell(n) for n in [1, 10, 11, 12, 13, 20, 21, 22, 23]})
    step = _mod().build(root)["professions"]["Tailoring"]["steps"][0]
    assert step["alternatives"] == [10, 11, 12, 13, 20]


def test_each_profession_carries_its_skill_line_id(data):
    assert _mod().build(data)["professions"]["Tailoring"]["skill_line_id"] == 197


def test_the_real_blacksmithing_route_takes_10005_over_245_to_255():
    """D1.1 on the committed guides: Blacksmithing's main steps leave 245..255 to alternatives,
    and the first listed is spell 10005."""
    steps = _mod().build(DATA)["professions"]["Blacksmithing"]["steps"]
    gap = [s for s in steps if s["from"] == 245]
    assert [(s["to"], s["spell_id"]) for s in gap] == [(255, 10005)]


def test_every_real_route_runs_from_1_to_300_without_a_hole():
    for name, prof in _mod().build(DATA)["professions"].items():
        steps = prof["steps"]
        assert steps[0]["from"] == 1, name
        assert steps[-1]["to"] == 300, name
        for a, b in zip(steps, steps[1:]):
            assert b["from"] <= a["to"], (name, a, b)


# ═══════════════════════ the facts (D2.1) ═══════════════════════


def test_spells_carry_their_facts_and_only_route_spells_are_kept(data):
    """D2.1: each step's and alternative's spell, with its facts as `recipes.json` holds them;
    no other spell."""
    built = _mod().build(data)
    assert set(built["spells"]) == set(range(101, 110))
    assert built["spells"][101] == {
        "name": "Recipe 101", "product_id": 2996, "product_qty": 1, "trivial_low": 1,
        "trivial_high": 20, "reagents": [{"item_id": 2589, "qty": 2}, {"item_id": 2320, "qty": 1}],
        "teachers": [5001], "trainer": {"skill": 1, "cost": 10}}


def test_items_are_the_ones_the_spells_name_with_name_and_quality(data):
    """D2.1: every product, reagent and teaching item, with its name and quality; no other."""
    items = _mod().build(data)["items"]
    assert set(items) == {2996, 2589, 2320, 5001}
    assert items[2320] == {"name": "Coarse Thread"}


def test_nothing_is_a_price(data):
    """D2.1: no key is a price. The trainer's own cost is the one money fact D3.3 shows."""
    def keys(v, path=()):
        if isinstance(v, dict):
            for k, x in v.items():
                yield path + (k,), str(k).lower()
                yield from keys(x, path + (k,))
        elif isinstance(v, list):
            for x in v:
                yield from keys(x, path)
    for path, k in keys(_mod().build(DATA)):
        assert not any(w in k for w in PRICE_WORDS), path
        assert k != "cost" or path[-2] == "trainer", path


# ═══════════════════════ the Lua ═══════════════════════


def _lua_global(text):
    rt = LuaRuntime(unpack_returned_tuples=True)
    rt.execute(text)
    return rt


def test_render_defines_the_one_global_holding_the_build(data):
    mod = _mod()
    rt = _lua_global(mod.render(data))
    g = rt.globals()
    names = {k for k in g if k not in _lua_global("").globals()}
    assert names == {"Ironledger_ProfessionsRoutes"}
    lua = rt.eval
    assert lua('Ironledger_ProfessionsRoutes.professions["Tailoring"].skill_line_id') == 197
    assert lua('Ironledger_ProfessionsRoutes.professions["Tailoring"].steps[3].spell_id') == 103
    assert lua('Ironledger_ProfessionsRoutes.professions["Tailoring"].steps[2].alternatives[2]') == 107
    assert lua('Ironledger_ProfessionsRoutes.spells[101].reagents[1].item_id') == 2589
    assert lua('Ironledger_ProfessionsRoutes.spells[101].trainer.cost') == 10
    assert lua('Ironledger_ProfessionsRoutes.items[2996].name') == "Bolt of Linen Cloth"
    assert lua('Ironledger_ProfessionsRoutes.items[2320].quality') is None


def test_render_is_deterministic_and_escapes_strings(tmp_path):
    root = tmp_path / "p"
    _guide(root, "Tailoring", "wow-professions", [(1, 10, 1)])
    _guide(root, "Tailoring", "wowhead", [])
    _recipes(root, {1: _spell(1, name='Odd "name" \\ here\nend')})
    mod = _mod()
    text = mod.render(root)
    assert mod.render(root) == text
    assert _lua_global(text).eval("Ironledger_ProfessionsRoutes.spells[1].name") == \
        'Odd "name" \\ here\nend'


def test_main_writes_routes_lua_by_default_and_out_elsewhere(tmp_path, capsys):
    out = tmp_path / "Routes.lua"
    _mod().main(["--out", str(out)])
    assert out.read_text() == ROUTES.read_text()
