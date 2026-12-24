"""Shared staging and readers for the Ironledger_Professions specs (this repository's ADR 0010).

The addon is booted alone, under the harness's `routes=` override: a small, hand-made
`Ironledger_ProfessionsRoutes` (`ROUTES`) in the shape `scripts/render-professions-routes` renders,
so each number below can be checked by hand. Half-open ranges: a step `from..to` covers the skills
`from <= s < to`.

Expected crafts are checked against `expected_crafts`, the skill-up arithmetic written out in
exact Python fractions: below yellow a craft is one point; from yellow it is (grey - yellow) /
(grey - s); the sum is rounded up once; a remaining point at or past grey means no number.
"""
from __future__ import annotations

import copy
import math
import re
from fractions import Fraction

from tests import REPO_ROOT
from tests.suite_defaults import FACTION, REALM_ID
from tests.wow_addon_harness import Addon, _to_py, load_addon

ADDON_DIR = REPO_ROOT / "addons" / "Ironledger_Professions"
TOC = ADDON_DIR / "Ironledger_Professions.toc"
LUA = ADDON_DIR / "Ironledger_Professions.lua"
GUID = f"Player-{REALM_ID}-0000A"
ROUTE_MAX = 300

ALCHEMY, TAILORING = 171, 197

# ── the fixture routes ─────────────────────────────────────────────────────────────────────
# Alchemy: four steps, each learned a different way (known in some specs, a trainer, an item,
# nothing recorded); the last turns grey before its end, so it has no expected crafts.
# Tailoring: the route makes a reagent of its own (Bolt of Linen Cloth), which the shopping list
# lists as itself.
ROUTES = {
    "game": "wowf",
    "professions": {
        "Alchemy": {
            "skill_line_id": ALCHEMY,
            "steps": [
                {"spell_id": 101, "from": 1, "to": 60, "alternatives": [105]},
                {"spell_id": 102, "from": 60, "to": 125,
                 "alternatives": [101, 105, 106, 107, 108, 109]},
                {"spell_id": 103, "from": 125, "to": 150, "alternatives": []},
                {"spell_id": 104, "from": 150, "to": 175, "alternatives": []},
            ],
        },
        "Tailoring": {
            "skill_line_id": TAILORING,
            "steps": [
                {"spell_id": 201, "from": 1, "to": 25, "alternatives": []},
                {"spell_id": 202, "from": 25, "to": 50, "alternatives": []},
            ],
        },
    },
    "spells": {
        101: {"name": "Minor Healing Potion", "product_id": 118, "product_qty": 1,
              "trivial_low": 45, "trivial_high": 65,
              "reagents": [{"item_id": 2447, "qty": 1}, {"item_id": 3371, "qty": 1}],
              "teachers": []},
        102: {"name": "Lesser Healing Potion", "product_id": 858, "product_qty": 1,
              "trivial_low": 90, "trivial_high": 130,
              "reagents": [{"item_id": 2447, "qty": 1}, {"item_id": 2450, "qty": 1},
                           {"item_id": 3372, "qty": 1}],
              "teachers": [], "trainer": {"skill": 50, "cost": 150}},
        103: {"name": "Elixir of Wisdom", "product_id": 3383, "product_qty": 1,
              "trivial_low": 125, "trivial_high": 165,
              "reagents": [{"item_id": 3356, "qty": 1}, {"item_id": 3372, "qty": 1}],
              "teachers": [9300]},
        104: {"name": "Greater Mana Potion", "product_id": 6149, "product_qty": 1,
              "trivial_low": 150, "trivial_high": 170,
              "reagents": [{"item_id": 3358, "qty": 2}], "teachers": []},
        105: {"name": "Elixir of Lion's Strength", "product_id": 2454, "product_qty": 1,
              "trivial_low": 40, "trivial_high": 80, "reagents": [], "teachers": []},
        106: {"name": "Weak Troll's Blood Elixir", "teachers": []},
        107: {"name": "Elixir of Minor Defense", "teachers": []},
        108: {"name": "Swiftness Potion", "teachers": []},
        109: {"name": "Rage Potion", "teachers": []},
        201: {"name": "Bolt of Linen Cloth", "product_id": 2996, "product_qty": 1,
              "trivial_low": 25, "trivial_high": 50,
              "reagents": [{"item_id": 2589, "qty": 2}], "teachers": [],
              "trainer": {"skill": 1, "cost": 15000}},
        202: {"name": "Brown Linen Robe", "product_id": 6238, "product_qty": 1,
              "trivial_low": 30, "trivial_high": 70,
              "reagents": [{"item_id": 2996, "qty": 2}, {"item_id": 2320, "qty": 1}],
              "teachers": []},
    },
    "items": {
        118: {"name": "Minor Healing Potion", "quality": 1},
        858: {"name": "Lesser Healing Potion", "quality": 1},
        2320: {"name": "Coarse Thread", "quality": 1},
        2447: {"name": "Peacebloom", "quality": 1},
        2450: {"name": "Briarthorn", "quality": 1},
        2589: {"name": "Linen Cloth", "quality": 1},
        2996: {"name": "Bolt of Linen Cloth", "quality": 1},
        3356: {"name": "Kingsfoot", "quality": 1},
        3358: {"name": "Khadgar's Whisker", "quality": 1},
        3371: {"name": "Empty Vial", "quality": 1},
        3372: {"name": "Leaded Vial", "quality": 1},
        6238: {"name": "Brown Linen Robe", "quality": 2},
        9300: {"name": "Recipe: Elixir of Wisdom", "quality": 2},
    },
}


def lua_value(v, indent: str = "") -> str:
    """A Python value as a Lua constructor (dict keys: identifiers as names, others bracketed)."""
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    inner = indent + "  "
    if isinstance(v, (list, tuple)):
        return "{" + ", ".join(lua_value(x, inner) for x in v) + "}"
    parts = []
    for k, x in v.items():
        if isinstance(k, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) and k not in (
                "end", "and", "or", "not", "nil", "true", "false", "function", "local", "return"):
            key = k
        else:
            key = "[" + lua_value(k) + "]"
        parts.append(f"{inner}{key} = {lua_value(x, inner)}")
    return "{\n" + ",\n".join(parts) + "\n" + indent + "}"


def routes_lua(data: dict | None = None, mutate=None) -> str:
    """Lua source defining `Ironledger_ProfessionsRoutes` from `data` (default `ROUTES`), after
    `mutate(copy)` when given."""
    d = copy.deepcopy(ROUTES if data is None else data)
    if mutate is not None:
        mutate(d)
    return "Ironledger_ProfessionsRoutes = " + lua_value(d) + "\n"


# ── the arithmetic, written out ────────────────────────────────────────────────────────────
def expected_crafts(lo: int, to: int, yellow: int, grey: int) -> int | None:
    total = Fraction(0)
    for s in range(lo, to):
        if s >= grey:
            return None
        total += 1 if s < yellow else Fraction(grey - yellow, grey - s)
    return math.ceil(total)


def step_crafts(profession: str, index: int, skill: int) -> int | None:
    """Expected crafts of the fixture's step `index` (0-based) from `skill` on."""
    st = ROUTES["professions"][profession]["steps"][index]
    sp = ROUTES["spells"][st["spell_id"]]
    return expected_crafts(max(st["from"], skill), st["to"], sp["trivial_low"], sp["trivial_high"])


# ── booting and staging ────────────────────────────────────────────────────────────────────
def set_skills(a: Addon, skills: dict | None, *, fire: bool = True) -> None:
    """Re-stage the skill lines: `{skill_line_id: rank}`, each a top-level profession row."""
    names = {ALCHEMY: "Alchemy", TAILORING: "Tailoring"}
    a.clear_modern_skills()
    a.set_modern_skill_line(11, "Professions", is_header=True)
    for sid, rank in (skills or {}).items():
        a.set_modern_skill_line(sid, names.get(sid, f"Skill {sid}"), rank=rank, max_rank=300,
                                category_id=11)
    if fire:
        a.fire("SKILL_LINES_CHANGED")


def char_record(name: str, *, bags: dict | None = None, bank: dict | None = None,
                realm: int = REALM_ID, faction: str = FACTION) -> dict:
    """A cached character as the addon writes one into `Ironledger_ProfessionsDB.chars`."""
    rec = {"name": name, "realm": realm, "faction": faction, "bags": dict(bags or {})}
    if bank is not None:
        rec["bank"] = dict(bank)
    return rec


def boot(routes: str | None = None, *, skills: dict | None = None, known=(),
         bags: dict | None = None, others: dict | None = None, saved_vars: dict | None = None,
         guid: str = GUID, name: str = "Bob", login: bool = True, **kw) -> Addon:
    """Ironledger_Professions alone over the fixture routes (or `routes`), the skills, known
    spells and bag 0 staged, other characters (`{guid: char_record(...)}`) already cached, and
    PLAYER_LOGIN fired."""
    sv = copy.deepcopy(saved_vars) if saved_vars is not None else None
    if others:
        sv = sv or {}
        db = sv.setdefault("Ironledger_ProfessionsDB", {})
        db.setdefault("chars", {}).update(copy.deepcopy(others))
    a = load_addon(client="forever", ironledger_professions=True,
                   routes=routes_lua() if routes is None else routes,
                   saved_vars=sv, player_guid=guid, player_name=name, **kw)
    install_probes(a)
    set_skills(a, skills, fire=False)
    a.set_known_spells(list(known))
    put_bags(a, bags or {})
    if login:
        a.login()
    return a


def put_bags(a: Addon, items: dict, bag: int = 0) -> None:
    """Stock bag `bag` with `{item_id: count}`, one slot each (no event)."""
    for slot, (item_id, count) in enumerate(items.items(), start=1):
        a.set_bag_item(bag, slot, item_id, count)


# ── reading the addon ──────────────────────────────────────────────────────────────────────
class _NilDict(dict):
    def __missing__(self, key):
        return None


def py(obj):
    """A Lua value as plain Python: a 1..n table becomes a list, an empty table an empty list,
    other tables dicts whose absent keys read None."""
    raw = _to_py(obj)

    def norm(v):
        if isinstance(v, dict):
            if not v:
                return []
            if all(isinstance(k, (int, float)) for k in v):
                ks = sorted(v)
                if ks == list(range(1, len(ks) + 1)):
                    return [norm(v[k]) for k in ks]
            return _NilDict({k: norm(x) for k, x in v.items()})
        return v
    return norm(raw)


def view(a: Addon, profession: str):
    return py(a.g.Ironledger_Professions.ComputeView(profession))


def shopping_lines(v) -> list[dict]:
    """Every line of the view's shopping list, group by group (ADR 0014)."""
    return [line for group in v["shopping"] for line in group["lines"]]


def db(a: Addon):
    return py(a.g.Ironledger_ProfessionsDB)


_PROBES = r"""
local function under(f, root)
    local p = rawget(f, "_parent")
    while p do
        if p == root then return true end
        p = type(p) == "table" and rawget(p, "_parent") or nil
    end
    return false
end
local function visible(f, root)
    local p = f
    while p and p ~= root do
        if rawget(p, "_shown") == false then return false end
        p = rawget(p, "_parent")
    end
    return true
end
local function pane(name)
    local f = Ironledger_ProfessionsFrame
    if not f then return nil end
    if name == nil then return f end
    local p = rawget(f, name)
    return type(p) == "table" and p or nil
end
-- Every shown text under a pane (nil: the whole window), in creation order.
function PROF_TEXTS(name)
    local root, frame, out = pane(name), Ironledger_ProfessionsFrame, {}
    if not root then return out end
    for i = 1, #_MOCK_FRAMES do
        local f = _MOCK_FRAMES[i]
        if f ~= root and type(rawget(f, "_text")) == "string" and f._text ~= "" and under(f, root)
           and visible(f, frame) then
            out[#out + 1] = f._text
        end
    end
    return out
end
-- Shown texts with their font object: { text, font }.
function PROF_CELLS(name)
    local root, frame, out = pane(name), Ironledger_ProfessionsFrame, {}
    if not root then return out end
    for i = 1, #_MOCK_FRAMES do
        local f = _MOCK_FRAMES[i]
        if f ~= root and type(rawget(f, "_text")) == "string" and f._text ~= "" and under(f, root)
           and visible(f, frame) then
            local fo = type(rawget(f, "_fontObject")) == "table" and f._fontObject._fontObjectName or nil
            out[#out + 1] = { text = f._text, font = fo }
        end
    end
    return out
end
-- Hover every shown non-text descendant with an OnEnter: the tooltip lines each produced.
function PROF_HOVERS(name)
    local root, frame, out = pane(name), Ironledger_ProfessionsFrame, {}
    if not root then return out end
    for i = 1, #_MOCK_FRAMES do
        local f = _MOCK_FRAMES[i]
        if f ~= root and f._kind ~= "FontString" and f._kind ~= "Texture" and under(f, root)
           and visible(f, frame) and f._scripts and f._scripts.OnEnter then
            GameTooltip._lines = {}
            f._scripts.OnEnter(f)
            local lines = {}
            for j = 1, #GameTooltip._lines do lines[j] = GameTooltip._lines[j] end
            if #lines > 0 then out[#out + 1] = lines end
            if f._scripts.OnLeave then f._scripts.OnLeave(f) end
        end
    end
    return out
end
-- The List pane's shown rows, top down: { label, range, font, selected }.
function PROF_ROWS()
    local list = pane("List")
    local out = {}
    if not list or type(list.rows) ~= "table" then return out end
    for i = 1, #list.rows do
        local r = list.rows[i]
        if rawget(r, "_shown") ~= false then
            local fo = type(rawget(r.label, "_fontObject")) == "table" and r.label._fontObject._fontObjectName or nil
            out[#out + 1] = { label = r.label._text or "", range = r.range._text or "", font = fo,
                              selected = rawget(r.selected, "_shown") ~= false }
        end
    end
    return out
end
function PROF_CLICK_ROW(i)
    local list = pane("List")
    local n = 0
    for j = 1, #list.rows do
        local r = list.rows[j]
        if rawget(r, "_shown") ~= false then
            n = n + 1
            if n == i then r._scripts.OnClick(r) return true end
        end
    end
    return false
end
-- The y offset of a shown frame's top edge in its parent, top down.
local function topOf(f)
    local p = f._points[1]
    return -(p.y or 0)
end
-- The List pane top down: a step's name, or a milestone marker as { mark, font }.
function PROF_LIST_ORDER()
    local list, all, out = pane("List"), {}, {}
    for _, pool in ipairs({ list.rows, rawget(list, "markers") or {} }) do
        for i = 1, #pool do
            local f = pool[i]
            if rawget(f, "_shown") ~= false then
                all[#all + 1] = { y = topOf(f), h = f._height, w = f._width, text = f.label._text,
                                  mark = pool ~= list.rows,
                                  font = f.label._fontObject and f.label._fontObject._fontObjectName or nil }
            end
        end
    end
    table.sort(all, function(x, y) return x.y < y.y end)
    return all
end
PROF_COMPUTE_CALLS = 0
function PROF_SPY_COMPUTE()
    PROF_COMPUTE_CALLS = 0
    local orig = Ironledger_Professions.ComputeView
    Ironledger_Professions.ComputeView = function(...)
        PROF_COMPUTE_CALLS = PROF_COMPUTE_CALLS + 1
        return orig(...)
    end
end
"""


def install_probes(a: Addon) -> None:
    a.lua.execute(_PROBES)


def plain(text: str) -> str:
    """`text` without its `|cAARRGGBB` ... `|r` colour escapes and `|T...|t` textures."""
    return re.sub(r"\|c[0-9a-fA-F]{8}|\|r|\|T[^|]*\|t", "", text)


def texts(a: Addon, pane: str | None = None) -> list[str]:
    return [str(t) for t in py(a.g.PROF_TEXTS(pane)) or []]


def body(a: Addon, pane: str | None = None) -> str:
    return "\n".join(plain(t) for t in texts(a, pane))


def cells(a: Addon, pane: str | None = None) -> list[dict]:
    return py(a.g.PROF_CELLS(pane)) or []


def hovers(a: Addon, pane: str | None = None) -> list[list[str]]:
    return py(a.g.PROF_HOVERS(pane)) or []


def rows(a: Addon) -> list[dict]:
    return py(a.g.PROF_ROWS()) or []


def list_order(a: Addon) -> list[dict]:
    """The List pane's steps and milestone markers, top down."""
    return py(a.g.PROF_LIST_ORDER()) or []


def click_row(a: Addon, i: int) -> None:
    """Click the i-th shown step row (0-based)."""
    assert a.g.PROF_CLICK_ROW(i + 1), f"no shown row {i}"


def frame(a: Addon):
    return a.g.Ironledger_ProfessionsFrame


def is_shown(a: Addon) -> bool:
    f = frame(a)
    return f is not None and bool(f.IsShown(f))


def show(a: Addon) -> None:
    a.g.Ironledger_Professions.Show()


def hide(a: Addon) -> None:
    f = frame(a)
    f.Hide(f)


def select(a: Addon, profession: str) -> None:
    a.g.Ironledger_Professions.Select(profession)


def spy_compute(a: Addon) -> None:
    a.g.PROF_SPY_COMPUTE()


def compute_calls(a: Addon) -> int:
    return int(a.g.PROF_COMPUTE_CALLS)


def everything_said(a: Addon) -> list[str]:
    """Every shown text and hover line of the open window, every step selected in turn, and
    every chat line."""
    seen = []
    n = len(rows(a))
    for i in range(max(n, 1)):
        if n:
            click_row(a, i)
        seen += texts(a) + [ln for ls in hovers(a) for ln in ls]
    return seen + a.chat_lines()
