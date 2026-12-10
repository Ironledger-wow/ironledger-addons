"""Audit/backfill specs for ADR 0382 (Ironledger_Walk owns what the game is at a build): the native
walk engine (`addons/Ironledger_Walk/Walks.lua`), the window freshness and the login check
(`addons/Ironledger_Walk/Ironledger_Walk.lua`), and the terminal-steps section (`buildHostSteps`).

Written blind to the computation (ADR 0139 audit mode): every expected value is derived from
the ADR / the documented contract. The real addon runs over the mock WoW client
(`tests/wow_addon_harness.py`); client data the kinds read is staged with small Lua stubs
installed after boot (availability and the runner read the globals live, never at load).

ADR 0382 #78 MIGRATION (red-phase): the item tooltip walk is Ironledger_Walk's own native kind (no
`api`, no Ironledger_Capture engine, receipts written by the engine at finish); `legacy_trees`
stores each rank's text through `lib.buildTooltipLines` (shape 2), `legacy_challenges` records
each category's `order` and, since ADR 0395, each challenge's map (shape 3); `item_list` stays
shape 1, and `item_tooltips` is shape 2 since ADR 0412 records the item facts.

Timing model: the runner is an unnamed frame whose `OnUpdate` the spec drives with `tick(a)`;
one tick reads one `batch` of ids.
"""
from __future__ import annotations

import pytest

from tests import suite_defaults
from tests.wow_addon_harness import load_addon

KEY = "1.60.1"
BUILD = "69913"
FULL = "1.60.1.69913"
NATIVE = ["legacy_trees", "legacy_challenges", "item_list", "macro_icons"]
ALL = ["item_tooltips"] + NATIVE
SEP = "  |  "
GREEN, ORANGE = "|cff33ff33", "|cffff8800"


# ── helpers ──────────────────────────────────────────────────────────────────
def boot(saved=None, ids=None, **kw):
    """`ids` stages a finished Item list walk of those ids (ADR 0412 D1), which the item tooltip
    walk needs before it is available; without it nothing is staged, so the Item list walk has
    no history."""
    sv = {"Ironledger_WalkDB": saved} if saved is not None else None
    # ADR 0463 D3: the terminal-step table is read by the client's product code, which the
    # client reports as the `agentUID` CVar (measured on the beta, ADR 0417)
    kw.setdefault("cvars", {"agentUID": suite_defaults.GAME})
    return load_addon(client="forever", item_list=list(ids) if ids else None,
                      ironledger_walk=True, saved_vars=sv, **kw)


def lua(a, code):
    a.lua.execute(code)


RUNNER = """
RUNNER_FRAME = nil
for i = 1, #_MOCK_FRAMES do
    local f = _MOCK_FRAMES[i]
    if f._kind == "Frame" and f._scripts and f._scripts.OnUpdate then RUNNER_FRAME = f end
end
function RUNNER_TICK(dt)
    if dt then MOCK_ADVANCE_FRAME(dt) end
    RUNNER_FRAME._scripts.OnUpdate(RUNNER_FRAME)
end
"""


def tick(a, dt=None):
    if a.g.RUNNER_TICK is None:
        lua(a, RUNNER)
    a.g.RUNNER_TICK(dt)


def run_to_end(a, kind, limit=400, dt=None):
    n = 0
    while a.ironledger_walk_view(kind)["state"] in ("running", "paused_combat") and n < limit:
        tick(a, dt)
        n += 1
    return n


STUBS = {
    "item_list": """
        C_Item.GetItemInfoInstant = function(i)
            if i == 5 then return 5, "Armor", "Cloth", "INVTYPE_CHEST", 111, 4, 1 end
            if i == 6 then return 6, "Misc", "Junk", "", 222, 15, 0 end
            return nil
        end
    """,
    "legacy_trees": """
        Constants.LegacyConsts = { LEGACY_TREE_PROFESSIONS_ID = 1187,
            LEGACY_TREE_ADVENTURE_ID = 1188, LEGACY_TREE_PROGRESSION_ID = 1189,
            LEGACY_POINTS_TRAIT_CURRENCY_ID = 4225 }
        C_Traits.GetConfigIDByTreeID = function(t) return t + 1000 end
        C_Traits.GetTreeNodes = function(t) if t == 1187 then return { 10 } end return {} end
        C_Traits.GetNodeInfo = function(cfg, n)
            if n == 10 then return { ID = 10, maxRanks = 2, entryIDs = { 20 } } end
        end
        C_Traits.GetEntryInfo = function(cfg, e)
            if e == 20 then return { definitionID = 30, maxRanks = 2 } end
        end
        C_Traits.GetDefinitionInfo = function(d) if d == 30 then return { spellID = 40 } end end
        C_Spell.GetSpellName = function(s) if s == 40 then return "Legacy Spell" end end
        C_Spell.GetSpellTexture = function(s) if s == 40 then return 999 end end
        C_TooltipInfo.GetTraitEntry = function(e, r)
            return { lines = { { leftText = "entry" .. e .. "rank" .. r } } }
        end
    """,
    "legacy_challenges": """
        Constants.LegacyConsts = { LEGACY_TREE_PROFESSIONS_ID = 1187,
            LEGACY_TREE_ADVENTURE_ID = 1188, LEGACY_TREE_PROGRESSION_ID = 1189,
            LEGACY_POINTS_TRAIT_CURRENCY_ID = 4225 }
        MOCK_SET_LEGACY_CATEGORIES({ { id = 1, name = "Legacy", parent = 0 } })
        MOCK_SET_LEGACY_CHALLENGES(1, { { id = 77, name = "Slay", description = "Kill it",
            icon = 5, points = 10, criteria = { { text = "boar", required = 3 } } } })
    """,
}

MACRO_ICON_GLOBALS = ("GetLooseMacroIcons", "GetMacroIcons", "GetLooseMacroItemIcons",
                      "GetMacroItemIcons")
STUBS["macro_icons"] = """
    GetLooseMacroIcons = function(t) t[#t + 1] = 134400 end
    GetMacroIcons = function(t) t[#t + 1] = "INV_Misc_Bag_01" end
    GetLooseMacroItemIcons = function(t) t[#t + 1] = 133784 end
    GetMacroItemIcons = function(t) t[#t + 1] = 133785 end
"""

# What kills each kind's availability, as Lua.
KILLERS = {
    "legacy_trees": ["Constants.LegacyConsts = nil", "C_TooltipInfo.GetTraitEntry = nil",
                     "C_Traits.GetTreeNodes = nil"],
    "legacy_challenges": ["Constants.LegacyConsts = nil", "GetCategoryList = nil",
                          "GetAchievementInfo = nil"],
    "macro_icons": ["%s = nil" % g for g in MACRO_ICON_GLOBALS],   # ADR 0635 D1
}


def stage(a, *kinds):
    for k in kinds:
        lua(a, STUBS[k])


def refresh(a):
    a.g.Ironledger_Walk.Refresh()


def dbs(a):
    return a.ironledger_walk_db()


def click(a, which, kind):
    b = a.g["Ironledger_Walk%s_%s" % (which, kind)]
    b.Click(b)


def enabled(a, which, kind):
    b = a.g["Ironledger_Walk%s_%s" % (which, kind)]
    return bool(b.IsEnabled(b))


def ui_text(a, field, kind):
    return a.g.Ironledger_Walk.ui[kind][field].GetText(a.g.Ironledger_Walk.ui[kind][field])


def state_line(a, kind):
    refresh(a)
    return ui_text(a, "stateText", kind)


def window_shown(a):
    return bool(a.g.Ironledger_WalkFrame.IsShown(a.g.Ironledger_WalkFrame))


def all_texts(a):
    out = []
    frames = a.g._MOCK_FRAMES
    for i in range(1, len(frames) + 1):
        f = frames[i]
        try:
            t = f.GetText(f)
        except Exception:
            t = None
        if isinstance(t, str):
            out.append(t)
    return out


def walk_prints(a):
    return [p for p in a.print_calls() if "Ironledger Walk" in p]


def isolate(a):
    """Make every kind unavailable (the baseline the login/host-step specs build on)."""
    lua(a, "Constants.LegacyConsts = nil; "
           "C_TooltipInfo.GetTraitEntry = nil; "
           "C_Item.GetItemInfoInstant = nil; "
           + "; ".join("%s = nil" % g for g in MACRO_ICON_GLOBALS))


def receipt(build=FULL, shape=3, **extra):
    """A receipt; the default shape is legacy_challenges' (3 since ADR 0395)."""
    return dict({"build": build, "shape": shape, "total": 5, "stored": 3,
                 "finishedAt": 1000, "seconds": 9}, **extra)


# ══════════════════════════════════════════════════════════════════════════════
# Registration and availability
# ══════════════════════════════════════════════════════════════════════════════
def test_native_kinds_register_after_item_tooltips_in_order():
    a = boot()
    kinds = a.g.Ironledger_Walk.kinds
    ids = [kinds[i].id for i in range(1, len(kinds) + 1)]
    assert ids == ALL


def test_each_native_kind_carries_its_shape_and_is_flagged_native():
    a = boot()
    kinds = a.g.Ironledger_Walk.kinds
    by_id = {kinds[i].id: kinds[i] for i in range(1, len(kinds) + 1)}
    for k in NATIVE:
        assert by_id[k].native is True
    # ADR 0382 D8: the trees now store mapped lines and the challenges their category order
    assert by_id["legacy_trees"].shape == 2
    assert by_id["legacy_challenges"].shape == 3   # ADR 0395 records each challenge's map
    assert by_id["item_list"].shape == 1
    assert by_id["macro_icons"].shape == 1         # ADR 0635 D1
    # ADR 0382 D2: the item walk is Ironledger_Walk's own engine now, no Ironledger_Capture api
    assert by_id["item_tooltips"].native is True
    assert by_id["item_tooltips"].api is None
    assert by_id["item_tooltips"].shape == 2       # ADR 0412 D3: the item facts


def test_native_kinds_have_their_titles():
    a = boot()
    titles = {k: a.ironledger_walk_view(k)["title"] for k in NATIVE}
    assert titles == {"legacy_trees": "Legacy trees and node text",
                      "legacy_challenges": "Legacy Challenge definitions",
                      "item_list": "Item list",
                      "macro_icons": "Macro icons"}


@pytest.mark.parametrize("kind", ["legacy_trees", "legacy_challenges", "item_list",
                                  "macro_icons"])
def test_native_kind_is_available_when_its_client_api_is_staged(kind):
    a = boot()
    stage(a, "legacy_trees" if kind == "legacy_trees" else kind)
    vm = a.ironledger_walk_view(kind)
    assert vm["available"] is True
    assert vm["state"] == "idle"
    refresh(a)
    assert enabled(a, "Start", kind) is True


@pytest.mark.parametrize("kind,killer", [(k, c) for k, cs in KILLERS.items() for c in cs])
def test_native_kind_is_unavailable_when_its_client_api_is_absent(kind, killer):
    a = boot()
    stage(a, kind)
    assert a.ironledger_walk_view(kind)["available"] is True
    lua(a, killer)
    vm = a.ironledger_walk_view(kind)
    assert vm["available"] is False
    assert vm["state"] == "unavailable"
    refresh(a)
    assert enabled(a, "Start", kind) is False
    assert state_line(a, kind) == "Unavailable on this client"  # no freshness suffix


def test_item_list_needs_c_item_get_item_info_instant():
    a = boot()
    lua(a, "C_Item.GetItemInfoInstant = nil")
    assert a.ironledger_walk_view("item_list")["available"] is False
    lua(a, "C_Item.GetItemInfoInstant = function(i) return nil end")
    assert a.ironledger_walk_view("item_list")["available"] is True


def test_start_is_a_no_op_for_an_unavailable_kind():
    a = boot()
    lua(a, "Constants.LegacyConsts = nil")
    a.g.Ironledger_Walk.startKind("legacy_challenges")
    assert (dbs(a).get("walks") or {}).get("legacy_challenges") is None
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "unavailable"


# ══════════════════════════════════════════════════════════════════════════════
# A walk run to completion
# ══════════════════════════════════════════════════════════════════════════════
def big_challenges(a, n=200):
    """Many challenges in one category: a walk of n + 1 reads at 10 per tick."""
    stage(a, "legacy_challenges")
    lua(a, "local rows = {} for i = 1, %d do rows[i] = { id = 1000 + i, name = 'C' .. i, "
           "description = 'd', icon = 1, points = 1 } end MOCK_SET_LEGACY_CHALLENGES(1, rows)" % n)


def start_big(a, n=200):
    big_challenges(a, n)
    refresh(a)
    click(a, "Start", "legacy_challenges")


def test_a_finished_walk_stores_records_under_walks_keyed_by_version_build():
    a = boot()
    stage(a, "legacy_challenges")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    walk = dbs(a)["walks"]["legacy_challenges"]
    assert walk["build"] == FULL
    assert walk["shape"] == 3
    assert walk["count"] == 2
    assert set(walk["data"]) == {"category:1", "challenge:77"}


def test_a_finished_walk_writes_a_receipt():
    a = boot()
    a.set_time(5000)
    start_big(a, 25)           # 26 reads: three ticks of ten
    n = run_to_end(a, "legacy_challenges", dt=1)
    r = dbs(a)["receipts"]["legacy_challenges"]
    assert r["build"] == FULL
    assert r["shape"] == 3
    assert r["total"] == 26
    assert r["stored"] == 26
    assert r["finishedAt"] == 5000
    assert n == 3
    # the clock opened on the first tick and the walk finished on the last one
    assert r["seconds"] == n - 1
    assert "maxId" not in r and "maxGap" not in r   # only id-range kinds record them


def test_a_finished_walk_reads_done_and_current_in_the_window():
    a = boot()
    stage(a, "legacy_challenges")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    vm = a.ironledger_walk_view("legacy_challenges")
    assert vm["state"] == "done"
    assert state_line(a, "legacy_challenges") == "Done" + SEP + GREEN + "Current for this build|r"
    assert enabled(a, "Start", "legacy_challenges") is True   # a finished walk can be started again
    assert enabled(a, "Stop", "legacy_challenges") is False


def test_legacy_trees_walk_stores_nodes_and_every_rank_of_every_entry():
    a = boot()
    stage(a, "legacy_trees")
    refresh(a)
    click(a, "Start", "legacy_trees")
    run_to_end(a, "legacy_trees")
    walk = dbs(a)["walks"]["legacy_trees"]
    assert walk["count"] == 2
    node = walk["data"]["node:10"]
    assert node["nodeId"] == 10 and node["treeId"] == 1187
    assert node["tree"] == "LEGACY_TREE_PROFESSIONS_ID"
    entry = walk["data"]["entry:20"]
    assert entry["nodeId"] == 10
    assert entry["spellId"] == 40
    assert entry["spellName"] == "Legacy Spell"
    assert entry["icon"] == 999
    assert entry["maxRanks"] == 2
    # ranks 0..maxRanks inclusive: three tooltip texts, each through lib.buildTooltipLines
    # (ADR 0382 D8): mapped `left`, never the client's raw `leftText`
    assert [entry["texts"][i][1].get("left") for i in (1, 2, 3)] == [
        "entry20rank0", "entry20rank1", "entry20rank2"]
    assert all("leftText" not in entry["texts"][i][1] for i in (1, 2, 3))
    assert walk["shape"] == 2
    assert dbs(a)["receipts"]["legacy_trees"]["total"] == 2   # entries + the node pass


def test_legacy_challenges_walk_stores_categories_and_definitions_never_progress():
    a = boot()
    stage(a, "legacy_challenges")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    walk = dbs(a)["walks"]["legacy_challenges"]
    # ADR 0382 D8: the category's position in GetCategoryList is recorded as `order`
    assert walk["data"]["category:1"] == {"name": "Legacy", "parent": 0, "order": 1}
    ch = walk["data"]["challenge:77"]
    assert ch["name"] == "Slay"
    assert ch["description"] == "Kill it"
    assert ch["category"] == 1 and ch["index"] == 1
    assert ch["icon"] == 5
    assert ch["points"] == 10
    assert ch["criteria"][1]["text"] == "boar"
    assert ch["criteria"][1]["required"] == 3
    assert "completed" not in ch and "progress" not in ch
    assert dbs(a)["receipts"]["legacy_challenges"]["total"] == 2


def test_a_new_run_replaces_the_previous_walk_data():
    a = boot(saved={"walks": {"legacy_challenges": {
        "build": "1.60.1.60000", "shape": 1, "count": 1,
        "data": {"challenge:99": {"name": "Old"}}}}})
    stage(a, "legacy_challenges")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    data = dbs(a)["walks"]["legacy_challenges"]["data"]
    assert "challenge:99" not in data
    assert dbs(a)["walks"]["legacy_challenges"]["build"] == FULL


def test_the_build_key_follows_getbuildinfo():
    a = boot()
    stage(a, "legacy_challenges")
    a.set_build_info("1.60.2", "70001", "Oct 1 2026", 11509)
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    assert dbs(a)["walks"]["legacy_challenges"]["build"] == "1.60.2.70001"
    assert dbs(a)["receipts"]["legacy_challenges"]["build"] == "1.60.2.70001"


def test_a_throwing_read_does_not_stop_the_walk():
    a = boot()
    stage(a, "legacy_challenges")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    # read() indexes Constants.LegacyConsts for a challenge; with it gone only that read throws
    lua(a, "Constants.LegacyConsts = nil")
    for _ in range(3):
        tick(a)
    assert "category:1" in dbs(a)["walks"]["legacy_challenges"]["data"]
    assert "challenge:77" not in dbs(a)["walks"]["legacy_challenges"]["data"]
    assert dbs(a)["receipts"]["legacy_challenges"]["total"] == 2


def test_native_row_shows_read_progress_while_running_and_stored_when_idle():
    a = boot()
    big_challenges(a)
    refresh(a)
    assert ui_text(a, "alreadyText", "legacy_challenges") == "Stored on this build: 0"
    click(a, "Start", "legacy_challenges")
    tick(a)   # one batch of 10 reads, all stored
    refresh(a)
    # ADR 0629 D3: the bar reads "10 of 201" and "Stored 10" sits beside it (was one text line)
    ui = a.g.Ironledger_Walk.ui["legacy_challenges"]
    assert ui.bar is not None, "the row has no progress bar"
    assert a.bar_label(ui.bar) == "10 of 201"
    assert ui.storedText.GetText(ui.storedText) == "Stored 10"
    assert ui.bar.IsShown(ui.bar)
    assert a.g.Ironledger_Walk.ui["legacy_challenges"].skipsText is None
    assert a.g.Ironledger_Walk.ui["item_tooltips"].skipsText is not None


# ══════════════════════════════════════════════════════════════════════════════
# item_list is an id-range walk (ADR 0382 D17)
# ══════════════════════════════════════════════════════════════════════════════
def item_hits(a, *ids):
    """Only these ids answer GetItemInfoInstant."""
    lua(a, "local list, hits = {%s}, {} for _, id in ipairs(list) do hits[id] = true end "
           "C_Item.GetItemInfoInstant = function(i) if hits[i] then return i, 'T', 'S', "
           "'', 1, 2, 3 end end" % ", ".join(str(i) for i in ids))


def run_items(a):
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(50):
        if a.ironledger_walk_view("item_list")["state"] != "running":
            break
        tick(a)


def test_item_list_keeps_shape_one_and_is_flagged_id_range():
    a = boot()
    kinds = a.g.Ironledger_Walk.kinds
    kind = [kinds[i] for i in range(1, len(kinds) + 1) if kinds[i].id == "item_list"][0]
    assert kind.shape == 1


def test_item_list_stores_class_fields_for_the_ids_that_answer():
    a = boot()
    stage(a, "item_list")
    run_items(a)
    walk = dbs(a)["walks"]["item_list"]
    assert walk["count"] == 2
    assert walk["data"][5] == {"classId": 4, "subClassId": 1, "equipLoc": "INVTYPE_CHEST",
                               "icon": 111}
    assert walk["data"][6]["classId"] == 15


def test_item_list_with_no_history_stops_after_as_many_misses_as_the_highest_id():
    a = boot()
    item_hits(a, 5, 6)
    run_items(a)
    # highest hit 6, so more than 6 misses are waited out: the walk stops at 13
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    r = dbs(a)["receipts"]["item_list"]
    assert r["total"] == 13
    assert r["maxId"] == 6
    assert r["maxGap"] == 1
    assert r["stored"] == 2


def test_item_list_never_stops_before_the_receipts_highest_id_even_across_a_long_gap():
    a = boot(saved={"receipts": {"item_list": receipt(shape=1, build="1.60.1.60000", maxId=100,
                                                         maxGap=10)}})
    item_hits(a, 5, 6)
    run_items(a)
    r = dbs(a)["receipts"]["item_list"]
    # 94 misses after the last hit, well over the allowed gap of 10, yet the floor of 100 holds
    assert r["total"] == 101
    assert r["maxId"] == 6


def test_item_list_stops_after_a_gap_longer_than_the_receipts_gap_past_its_highest_id():
    a = boot(saved={"receipts": {"item_list": receipt(shape=1, build="1.60.1.60000", maxId=100,
                                                         maxGap=10)}})
    item_hits(a, 99, 100)
    run_items(a)
    r = dbs(a)["receipts"]["item_list"]
    assert r["total"] == 111       # 11 misses after 100 exceed the receipt's gap of 10
    assert r["maxId"] == 100
    assert r["maxGap"] == 1


def test_item_list_the_walks_own_larger_gap_also_raises_the_allowance():
    a = boot(saved={"receipts": {"item_list": receipt(shape=1, build="1.60.1.60000", maxId=100,
                                                         maxGap=10)}})
    item_hits(a, 5, 100)       # this walk's own gap of 95 is larger than the receipt's 10
    run_items(a)
    r = dbs(a)["receipts"]["item_list"]
    assert r["maxGap"] == 95
    assert r["total"] == 196


def test_item_list_a_hit_past_the_floor_extends_the_walk():
    a = boot(saved={"receipts": {"item_list": receipt(shape=1, build="1.60.1.60000", maxId=100,
                                                         maxGap=10)}})
    item_hits(a, 100, 105, 110)
    run_items(a)
    r = dbs(a)["receipts"]["item_list"]
    assert r["maxId"] == 110
    assert r["total"] == 121


def test_item_list_takes_its_history_from_held_data_when_the_receipt_lacks_it():
    held = {"build": "1.60.1.60000", "shape": 1, "count": 3,
            "data": {10: {}, 14: {}, 50: {}}}   # highest 50, largest gap 36
    a = boot(saved={"walks": {"item_list": held},
                    "receipts": {"item_list": receipt(shape=1, build="1.60.1.60000")}})
    item_hits(a, 49, 50)
    run_items(a)
    r = dbs(a)["receipts"]["item_list"]
    assert r["maxId"] == 50
    assert r["total"] == 87        # 37 misses after 50 exceed the held gap of 36


def test_item_list_held_data_floors_the_walk_without_any_receipt():
    held = {"build": "1.60.1.60000", "shape": 1, "count": 3,
            "data": {10: {}, 14: {}, 50: {}}}
    a = boot(saved={"walks": {"item_list": held}})
    item_hits(a, 5)
    run_items(a)
    r = dbs(a)["receipts"]["item_list"]
    assert r["total"] == 51        # never stops before 50; at 51 the gap 46 > 36
    assert r["maxId"] == 5


def test_item_list_with_nothing_found_never_stops_on_its_own():
    a = boot()
    item_hits(a)
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(5):
        tick(a)
    assert a.ironledger_walk_view("item_list")["state"] == "running"
    assert a.ironledger_walk_view("item_list")["stateText"] == "No answer yet (id 15000)"
    assert (dbs(a).get("receipts") or {}).get("item_list") is None


def test_item_list_receipt_history_wins_over_held_data():
    held = {"build": "1.60.1.60000", "shape": 1, "count": 1, "data": {900: {}}}
    a = boot(saved={"walks": {"item_list": held},
                    "receipts": {"item_list": receipt(shape=1, build="1.60.1.60000", maxId=20,
                                                         maxGap=3)}})
    item_hits(a, 20)
    run_items(a)
    assert dbs(a)["receipts"]["item_list"]["total"] == 24


# ══════════════════════════════════════════════════════════════════════════════
# ADR 0413: an id-range walk with no answer stops by its history or says so
# ══════════════════════════════════════════════════════════════════════════════
OLD = "1.60.1.60000"
NO_ANSWER = "No answer from this client"


def item_reads(a, *hit_ids, throw=False):
    """A counting GetItemInfoInstant: READS.n reads, READS.max the highest id read; only
    `hit_ids` answer (or every read raises when `throw`)."""
    lua(a, "HITS = {} for _, id in ipairs({%s}) do HITS[id] = true end "
           "READS = { n = 0, max = 0 } "
           "C_Item.GetItemInfoInstant = function(i) READS.n = READS.n + 1 "
           "if i > READS.max then READS.max = i end "
           "if %s then error('boom') end "
           "if HITS[i] then return i, 'T', 'S', '', 1, 2, 3 end end"
        % (", ".join(str(i) for i in hit_ids), "true" if throw else "false"))


def reads(a):
    r = a.g.READS
    return r.n, r.max


def hist_receipt(maxId=100, maxGap=10, build=OLD):
    return {"receipts": {"item_list": receipt(shape=1, build=build, maxId=maxId,
                                               maxGap=maxGap)}}


HELD = {"build": OLD, "shape": 1, "count": 3, "data": {10: {}, 14: {}, 50: {}}}


def no_receipt(a):
    return (dbs(a).get("receipts") or {}).get("item_list") is None


def test_item_list_with_history_and_no_hit_stops_at_the_bound_as_no_answer():  # [RED]
    saved = hist_receipt()
    a = boot(saved=saved)
    item_reads(a)
    run_items(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "no_answer"
    assert v["total"] == 111
    assert reads(a) == (111, 111)          # ids 1..111, each once, mid-batch
    r = dbs(a)["receipts"]["item_list"]    # the old receipt is untouched
    assert r["maxId"] == 100 and r["build"] == OLD and r["finishedAt"] == 1000


def test_no_answer_with_a_zero_previous_gap_stops_one_id_past_the_floor():  # [RED]
    a = boot(saved=hist_receipt(maxId=100, maxGap=0))
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert reads(a)[1] == 101


def test_no_answer_with_a_single_held_id_and_no_receipt_stops_one_past_it():  # [RED]
    held = {"build": OLD, "shape": 1, "count": 1, "data": {50: {}}}
    a = boot(saved={"walks": {"item_list": held}})
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert reads(a)[1] == 51
    assert no_receipt(a)


def test_no_answer_from_held_data_uses_its_largest_gap():  # [RED]
    a = boot(saved={"walks": {"item_list": HELD}})
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert a.ironledger_walk_view("item_list")["total"] == 87
    assert reads(a)[1] == 87
    assert no_receipt(a)
    assert state_line(a, "item_list").startswith(NO_ANSWER + SEP)


def test_no_answer_receipt_history_wins_over_held_data():  # [RED]
    held = {"build": OLD, "shape": 1, "count": 1, "data": {900: {}}}
    saved = dict(hist_receipt(maxId=20, maxGap=3), walks={"item_list": held})
    a = boot(saved=saved)
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert reads(a)[1] == 24


def test_a_hit_exactly_at_the_bound_id_keeps_the_walk_going():  # [GUARD]
    a = boot(saved=hist_receipt())
    item_reads(a, 111)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    r = dbs(a)["receipts"]["item_list"]
    assert r["maxId"] == 111
    assert r["total"] == 122
    assert r["stored"] == 1


def test_a_hit_one_before_the_bound_extends_the_walk_from_that_hit():  # [GUARD]
    a = boot(saved=hist_receipt())
    item_reads(a, 110)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    r = dbs(a)["receipts"]["item_list"]
    assert (r["maxId"], r["total"], r["stored"]) == (110, 121, 1)


def test_a_hit_one_past_the_bound_is_never_read():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a, 112)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert a.ironledger_walk_view("item_list")["total"] == 111
    assert reads(a)[1] == 111


def test_a_hit_below_the_floor_still_ends_done_not_no_answer():  # [GUARD]
    a = boot(saved=hist_receipt())
    item_reads(a, 5)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    r = dbs(a)["receipts"]["item_list"]
    assert r["total"] == 101 and r["maxId"] == 5


def test_throwing_reads_with_history_end_in_no_answer_not_a_hang():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a, throw=True)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert reads(a)[1] == 111
    assert dbs(a)["receipts"]["item_list"]["finishedAt"] == 1000


def test_no_answer_row_reads_the_state_then_freshness_and_restarts_by_button():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a)
    run_items(a)
    refresh(a)
    v = a.ironledger_walk_view("item_list")
    assert v["stateText"] == NO_ANSWER
    assert state_line(a, "item_list") == NO_ANSWER + SEP + ORANGE + "Out of date: new build|r"
    assert v["canStart"] is True and v["canPause"] is False and v["canStop"] is False
    assert enabled(a, "Start", "item_list") is True
    assert enabled(a, "Pause", "item_list") is False
    assert enabled(a, "Stop", "item_list") is False
    assert ui_text(a, "alreadyText", "item_list") == "Stored on this build: 0"


def test_no_answer_freezes_the_clock_and_ignores_further_ticks():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(5):
        if a.ironledger_walk_view("item_list")["state"] != "running":
            break
        tick(a, 1)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    elapsed, n = a.ironledger_walk_view("item_list")["elapsed"], reads(a)[0]
    for _ in range(3):
        tick(a, 5)
    assert a.ironledger_walk_view("item_list")["elapsed"] == elapsed
    assert reads(a)[0] == n
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"


def test_no_answer_does_not_block_another_kind_from_starting():  # [RED]
    a = boot(saved=hist_receipt())
    stage(a, "legacy_challenges")
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    refresh(a)
    assert enabled(a, "Start", "legacy_challenges") is True


def test_starting_again_after_no_answer_runs_and_can_end_no_answer_again():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    click(a, "Start", "item_list")
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "running" and v["total"] == 110
    for _ in range(50):
        if a.ironledger_walk_view("item_list")["state"] != "running":
            break
        tick(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert a.ironledger_walk_view("item_list")["total"] == 111
    item_reads(a, 100)                      # the client answers this time
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    assert dbs(a)["receipts"]["item_list"]["maxId"] == 100


def test_no_answer_does_not_survive_a_reload():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    b = boot(saved=a.saved_vars()["Ironledger_WalkDB"])
    item_reads(b)                  # the reloaded client has the accessor too
    v = b.ironledger_walk_view("item_list")
    assert v["state"] == "idle"
    assert state_line(b, "item_list") == "Not started" + SEP + ORANGE + "Out of date: new build|r"


def test_combat_defers_the_no_answer_stop_until_out_of_combat():  # [RED]
    a = boot(saved=hist_receipt())
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    a.set_in_combat(True)
    tick(a)
    tick(a)
    assert a.ironledger_walk_view("item_list")["state"] == "paused_combat"
    assert reads(a)[0] == 0
    a.set_in_combat(False)
    tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "no_answer" and v["total"] == 111


def test_a_floor_larger_than_one_batch_keeps_reading_across_ticks_then_stops():  # [RED]
    a = boot(saved=hist_receipt(maxId=5000, maxGap=10))
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "running"
    assert v["stateText"] == "Running"      # a floored walk not yet at its bound
    tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "no_answer" and v["total"] == 5011


def test_the_no_hit_bound_uses_only_the_previous_gap():  # [RED]
    a = boot(saved=hist_receipt(maxId=100, maxGap=0))
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["total"] == 101


def test_a_malformed_receipt_history_falls_back_to_held_data_for_the_bound():  # [RED]
    saved = {"walks": {"item_list": HELD},
             "receipts": {"item_list": receipt(shape=1, build=OLD, maxId="abc")}}
    a = boot(saved=saved)
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert reads(a)[1] == 87


def test_a_receipt_with_max_id_zero_is_no_history_and_keeps_walking():  # [RED]
    a = boot(saved=hist_receipt(maxId=0, maxGap=0))
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(5):
        tick(a)
    assert a.ironledger_walk_view("item_list")["state"] == "running"
    assert a.ironledger_walk_view("item_list")["stateText"] == "No answer yet (id 15000)"
    assert dbs(a)["receipts"]["item_list"]["maxId"] == 0


def test_held_data_with_only_non_id_keys_is_no_history():  # [RED]
    held = {"build": OLD, "shape": 1, "count": 0, "data": {"category:1": {}}}
    a = boot(saved={"walks": {"item_list": held}})
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(3):
        tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "running"
    assert v["stateText"] == "No answer yet (id 9000)"


def test_no_history_no_hit_reads_no_answer_yet_with_the_last_id_read():  # [RED]
    a = boot()
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "running"
    assert v["stateText"] == "No answer yet (id 3000)"
    assert state_line(a, "item_list") == (
        "No answer yet (id 3000)" + SEP + ORANGE + "Never walked|r")
    tick(a)
    assert a.ironledger_walk_view("item_list")["stateText"] == "No answer yet (id 6000)"
    assert no_receipt(a)


def test_no_answer_yet_id_is_a_plain_integer_without_a_separator():  # [RED]
    a = boot()
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(4):
        tick(a)
    assert a.ironledger_walk_view("item_list")["stateText"] == "No answer yet (id 12000)"


def test_no_answer_yet_reverts_to_running_when_a_hit_arrives_then_d17_stops_it():  # [RED]
    a = boot()
    item_reads(a, 3500)
    refresh(a)
    click(a, "Start", "item_list")
    tick(a)
    assert a.ironledger_walk_view("item_list")["stateText"] == "No answer yet (id 3000)"
    tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "running" and v["stateText"] == "Running"
    tick(a)
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    r = dbs(a)["receipts"]["item_list"]
    assert (r["maxId"], r["stored"], r["total"]) == (3500, 1, 7001)


def test_no_history_no_hit_stop_ends_stopped_with_no_receipt():  # [RED]
    a = boot()
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    for _ in range(3):
        tick(a)
    assert a.ironledger_walk_view("item_list")["state"] == "running"
    click(a, "Stop", "item_list")
    assert a.ironledger_walk_view("item_list")["state"] == "stopped"
    assert no_receipt(a)
    assert state_line(a, "item_list") == "Stopped" + SEP + ORANGE + "Never walked|r"


def test_paused_walks_with_no_answer_keep_their_paused_texts():  # [GUARD]
    a = boot()
    item_reads(a)
    refresh(a)
    click(a, "Start", "item_list")
    tick(a)
    click(a, "Pause", "item_list")
    assert a.ironledger_walk_view("item_list")["state"] == "paused"
    assert a.ironledger_walk_view("item_list")["stateText"] == "Paused"
    click(a, "Pause", "item_list")          # resume
    a.set_in_combat(True)
    tick(a)
    v = a.ironledger_walk_view("item_list")
    assert v["state"] == "paused_combat"
    assert v["stateText"] == "Paused (combat)"


def test_a_non_id_range_walk_that_stores_nothing_is_still_done():  # [GUARD]
    a = boot()
    stage(a, "legacy_challenges")
    lua(a, "MOCK_SET_LEGACY_CATEGORIES({})")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "done"
    assert dbs(a)["receipts"]["legacy_challenges"]["stored"] == 0


# ── D4: only a finished walk replaces the held record and writes its receipt ──
def finished_list_saved():
    rec = {"build": FULL, "shape": 1, "startedAt": 500, "count": 3,
           "data": {10: {}, 14: {}, 50: {}}}
    r = receipt(shape=1, build=FULL, maxId=5000, maxGap=10)
    return {"walks": {"item_list": rec}, "receipts": {"item_list": r}}


def test_item_list_start_writes_nothing_until_done():  # [RED]
    a = boot(saved=finished_list_saved())
    item_hits(a, 10, 14, 50, 60)
    refresh(a)
    before = dbs(a)["walks"]["item_list"]
    old_receipt = dbs(a)["receipts"]["item_list"]
    click(a, "Start", "item_list")
    assert dbs(a)["walks"]["item_list"] == before
    tick(a)                                  # reads 1..3000, does not finish
    assert a.ironledger_walk_view("item_list")["state"] == "running"
    assert dbs(a)["walks"]["item_list"] == before
    assert dbs(a)["receipts"]["item_list"] == old_receipt
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "done"
    assert set(dbs(a)["walks"]["item_list"]["data"]) == {10, 14, 50, 60}
    assert dbs(a)["receipts"]["item_list"]["maxId"] == 60


def test_item_list_stopped_rewalk_keeps_the_finished_list_and_receipt():  # [RED]
    a = boot(saved=finished_list_saved())
    item_hits(a, 10, 14, 50, 60)
    refresh(a)
    walk, rec = dbs(a)["walks"]["item_list"], dbs(a)["receipts"]["item_list"]
    click(a, "Start", "item_list")
    tick(a)
    click(a, "Stop", "item_list")
    assert a.ironledger_walk_view("item_list")["state"] == "stopped"
    assert dbs(a)["walks"]["item_list"] == walk
    assert dbs(a)["receipts"]["item_list"] == rec


def test_item_list_no_answer_keeps_held_data_history_for_the_next_walk():  # [RED]
    a = boot(saved={"walks": {"item_list": HELD}})
    item_reads(a)
    run_items(a)
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert a.ironledger_walk_view("item_list")["total"] == 87
    assert dbs(a)["walks"]["item_list"]["count"] == 3
    run_items(a)                             # the held data still bounds the next walk
    assert a.ironledger_walk_view("item_list")["state"] == "no_answer"
    assert a.ironledger_walk_view("item_list")["total"] == 87


# ══════════════════════════════════════════════════════════════════════════════
# Stopped, paused, combat
# ══════════════════════════════════════════════════════════════════════════════
def test_a_stopped_walk_writes_no_receipt_and_reads_stopped():
    a = boot()
    start_big(a)
    tick(a)
    click(a, "Stop", "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "stopped"
    assert (dbs(a).get("receipts") or {}).get("legacy_challenges") is None
    # the partial data stays, and the walk is not current
    assert dbs(a)["walks"]["legacy_challenges"]["count"] == 10
    assert state_line(a, "legacy_challenges") == (
        "Stopped" + SEP + ORANGE + "Not finished on this build|r")
    assert enabled(a, "Start", "legacy_challenges") is True


def test_a_stopped_item_list_walk_writes_no_receipt():
    a = boot()
    item_hits(a)
    refresh(a)
    click(a, "Start", "item_list")
    tick(a)
    click(a, "Stop", "item_list")
    assert (dbs(a).get("receipts") or {}).get("item_list") is None


def test_pause_halts_reading_and_resume_continues():
    a = boot()
    start_big(a)
    tick(a)
    click(a, "Pause", "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "paused"
    before = a.ironledger_walk_view("legacy_challenges")["finished"]
    tick(a)
    tick(a)
    assert a.ironledger_walk_view("legacy_challenges")["finished"] == before
    assert state_line(a, "legacy_challenges").startswith("Paused" + SEP)
    click(a, "Pause", "legacy_challenges")   # the same button now reads Resume
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "running"
    tick(a)
    assert a.ironledger_walk_view("legacy_challenges")["finished"] > before


def test_combat_pauses_a_native_walk_and_it_resumes_after():
    a = boot()
    start_big(a)
    tick(a)
    done_before = a.ironledger_walk_view("legacy_challenges")["finished"]
    a.set_in_combat(True)
    tick(a)
    tick(a)
    vm = a.ironledger_walk_view("legacy_challenges")
    assert vm["finished"] == done_before
    assert vm["state"] == "paused_combat"
    assert state_line(a, "legacy_challenges").startswith("Paused (combat)" + SEP)
    a.set_in_combat(False)
    tick(a)
    vm = a.ironledger_walk_view("legacy_challenges")
    assert vm["state"] == "running"
    assert vm["finished"] > done_before


def test_combat_pauses_an_id_range_walk_too():
    a = boot()
    item_hits(a, 5, 6)
    refresh(a)
    click(a, "Start", "item_list")
    a.set_in_combat(True)
    tick(a)
    # ADR 0413 D4: nothing is stored until the walk finishes
    assert ((dbs(a).get("walks") or {}).get("item_list") or {}).get("count", 0) == 0
    a.set_in_combat(False)
    tick(a)
    assert dbs(a)["walks"]["item_list"]["count"] == 2


def test_time_spent_in_combat_is_not_counted_in_the_elapsed_seconds():
    a = boot()
    start_big(a)
    tick(a)                   # segment opens
    tick(a, dt=2)             # 2 s of reading
    a.set_in_combat(True)
    tick(a)                   # banks the 2 s
    tick(a, dt=100)           # 100 s in combat, not counted
    a.set_in_combat(False)
    tick(a)
    assert abs(a.ironledger_walk_view("legacy_challenges")["elapsed"] - 2) < 0.01


# ══════════════════════════════════════════════════════════════════════════════
# One walk at a time
# ══════════════════════════════════════════════════════════════════════════════
def test_while_one_kind_runs_every_other_kinds_start_is_disabled():
    a = boot(ids=(100, 101))
    stage(a, "item_list", "legacy_trees", "macro_icons")
    start_big(a)
    for k in ALL:
        assert enabled(a, "Start", k) is False, k
    assert a.ironledger_walk_view("item_list")["canStart"] is False
    click(a, "Stop", "legacy_challenges")
    for k in ALL:
        assert enabled(a, "Start", k) is True, k


def test_a_running_item_tooltip_walk_also_blocks_the_native_kinds():
    a = boot(ids=(100, 101))
    stage(a, "legacy_challenges")
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "x"}])
    refresh(a)
    click(a, "Start", "item_tooltips")
    assert a.ironledger_walk_view("item_tooltips")["state"] == "running"
    assert enabled(a, "Start", "legacy_challenges") is False


def test_a_second_start_while_busy_does_not_begin_another_walk():
    a = boot()
    stage(a, "item_list")
    start_big(a)
    kinds = a.g.Ironledger_Walk.kinds
    other = [kinds[i] for i in range(1, len(kinds) + 1) if kinds[i].id == "item_list"][0]
    other.api.start()
    assert (dbs(a)["walks"]).get("item_list") is None
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "running"
    assert a.ironledger_walk_view("item_list")["state"] == "idle"


def test_paused_counts_as_active_for_blocking_other_starts():
    a = boot()
    stage(a, "item_list")
    start_big(a)
    click(a, "Pause", "legacy_challenges")
    assert enabled(a, "Start", "item_list") is False


# ══════════════════════════════════════════════════════════════════════════════
# Freshness
# ══════════════════════════════════════════════════════════════════════════════
def fresh_of(a, kind="legacy_challenges"):
    refresh(a)
    return a.ironledger_walk_view(kind)["fresh"]


def test_freshness_current_is_a_receipt_on_this_build_and_shape():
    a = boot(saved={"receipts": {"legacy_challenges": receipt()}})
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "current"


def test_freshness_out_of_date_for_a_receipt_from_another_build():
    a = boot(saved={"receipts": {"legacy_challenges": receipt(build="1.60.1.60000")}})
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "out_of_date"


def test_freshness_out_of_date_for_a_receipt_from_another_shape():
    a = boot(saved={"receipts": {"legacy_challenges": receipt(shape=1)}})
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "out_of_date"


def test_freshness_incomplete_is_walk_data_on_this_build_without_a_receipt():
    a = boot(saved={"walks": {"legacy_challenges": {"build": FULL, "shape": 3, "count": 2, "data": {}}}})
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "incomplete"


def test_freshness_incomplete_beats_out_of_date():
    a = boot(saved={"walks": {"legacy_challenges": {"build": FULL, "shape": 3, "count": 2, "data": {}}},
                    "receipts": {"legacy_challenges": receipt(build="1.60.1.60000")}})
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "incomplete"


def test_freshness_current_receipt_beats_partial_walk_data():
    a = boot(saved={"walks": {"legacy_challenges": {"build": FULL, "shape": 3, "count": 2, "data": {}}},
                    "receipts": {"legacy_challenges": receipt()}})
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "current"


def test_freshness_never_with_no_walk_and_no_receipt():
    a = boot()
    stage(a, "legacy_challenges")
    assert fresh_of(a) == "never"


def test_freshness_of_an_unavailable_kind_is_unavailable_whatever_the_receipt():
    a = boot(saved={"receipts": {"item_list": receipt(shape=1, )}})
    assert fresh_of(a, "item_list") == "unavailable"


def test_fresh_text_and_colour_tables():
    a = boot()
    t = a.g.Ironledger_Walk.FRESH_TEXT
    c = a.g.Ironledger_Walk.FRESH_COLOUR
    assert t.current == "Current for this build"
    assert t.out_of_date == "Out of date: new build"
    assert t.incomplete == "Not finished on this build"
    assert t.never == "Never walked"
    assert t.unavailable == ""
    assert c.current == GREEN
    assert c.out_of_date == c.incomplete == c.never == ORANGE


@pytest.mark.parametrize("saved,word,fresh,colour", [
    (None, "Not started", "Never walked", ORANGE),
    ({"receipts": {"legacy_challenges": receipt(build="1.60.1.60000")}}, "Not started",
     "Out of date: new build", ORANGE),
])
def test_state_line_is_state_then_coloured_freshness(saved, word, fresh, colour):
    a = boot(saved=saved)
    stage(a, "legacy_challenges")
    assert state_line(a, "legacy_challenges") == word + SEP + colour + fresh + "|r"


def test_an_idle_kind_with_a_current_receipt_reads_done():
    a = boot(saved={"receipts": {"legacy_challenges": receipt()}})
    stage(a, "legacy_challenges")
    vm = a.ironledger_walk_view("legacy_challenges")
    assert vm["state"] == "done"
    assert vm["alreadyStored"] == 3          # falls back to the receipt's stored count
    assert state_line(a, "legacy_challenges") == "Done" + SEP + GREEN + "Current for this build|r"
    assert enabled(a, "Start", "legacy_challenges") is True


def test_a_receipt_from_another_build_does_not_read_done():
    a = boot(saved={"receipts": {"legacy_challenges": receipt(build="1.60.1.60000")}})
    stage(a, "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "idle"


def test_a_receipt_of_another_shape_does_not_read_done():
    a = boot(saved={"receipts": {"legacy_challenges": receipt(shape=7)}})
    stage(a, "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "idle"


def test_an_idle_kind_with_partial_data_on_this_build_reads_stopped():
    a = boot(saved={"walks": {"legacy_challenges": {"build": FULL, "shape": 3, "count": 4, "data": {}}}})
    stage(a, "legacy_challenges")
    vm = a.ironledger_walk_view("legacy_challenges")
    assert vm["state"] == "stopped"
    assert vm["alreadyStored"] == 4
    assert state_line(a, "legacy_challenges") == "Stopped" + SEP + ORANGE + "Not finished on this build|r"


def test_partial_data_from_another_build_reads_not_started():
    a = boot(saved={"walks": {"legacy_challenges": {"build": "1.60.1.60000", "shape": 3, "count": 4,
                                         "data": {}}}})
    stage(a, "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "idle"
    assert a.ironledger_walk_view("legacy_challenges")["alreadyStored"] == 0


def test_the_item_tooltip_walk_engine_writes_its_receipt_at_finish():
    """[RED] ADR 0382 D2/D5: the receipt comes from Ironledger_Walk's own engine the moment the
    whole list is finished (not from the window seeing a foreign walk done), and a later
    Refresh never rewrites it."""
    a = boot(ids=(100,))
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "Item 100"}])
    a.set_time(7000)
    refresh(a)
    click(a, "Start", "item_tooltips")
    a.ironledger_walk_drain("item_tooltips", limit=40)
    assert a.walk_state()["state"] == "done"
    r = a.ironledger_walk_receipt("item_tooltips")     # no Refresh in between: the engine wrote it
    assert r is not None
    assert r["build"] == FULL and r["shape"] == 2
    assert r["finishedAt"] == 7000
    assert r["total"] == 1 and r["stored"] == 1
    refresh(a)
    assert a.ironledger_walk_view("item_tooltips")["fresh"] == "current"
    # seen finished again later: the receipt is not rewritten
    a.set_time(9000)
    refresh(a)
    assert dbs(a)["receipts"]["item_tooltips"]["finishedAt"] == 7000


def test_an_item_tooltip_walk_that_is_not_done_records_no_receipt():
    a = boot(ids=(100,))
    refresh(a)
    assert (dbs(a).get("receipts") or {}).get("item_tooltips") is None


# ══════════════════════════════════════════════════════════════════════════════
# ADDON_LOADED cleanup
# ══════════════════════════════════════════════════════════════════════════════
def test_addon_loaded_drops_walks_and_receipts_for_unregistered_kinds():
    a = boot(saved={
        "walks": {"recipes": {"build": FULL, "data": {}}, "legacy_challenges": {"build": FULL, "count": 1,
                                                                    "data": {}}},
        "receipts": {"recipes": receipt(), "legacy_challenges": receipt()},
    })
    db = dbs(a)
    assert "recipes" not in db["walks"]
    assert "recipes" not in db["receipts"]
    assert "legacy_challenges" in db["walks"]
    assert "legacy_challenges" in db["receipts"]


def test_addon_loaded_drops_the_retired_maps_walk():
    a = boot(saved={"walks": {"maps": {"build": FULL, "count": 1, "data": {}}},
                    "receipts": {"maps": receipt()}})
    assert "maps" not in dbs(a)["walks"]
    assert "maps" not in dbs(a)["receipts"]


def test_addon_loaded_keeps_every_registered_kinds_data():
    walks = {k: {"build": FULL, "count": 1, "data": {}} for k in ALL}
    receipts = {k: receipt() for k in ALL}
    a = boot(saved={"walks": walks, "receipts": receipts})
    assert set(dbs(a)["walks"]) == set(ALL)
    assert set(dbs(a)["receipts"]) == set(ALL)


def test_addon_loaded_tolerates_a_db_with_no_walks_or_receipts():
    a = boot(saved={"minimapAngle": 90})
    assert dbs(a)["minimapAngle"] == 90


# ══════════════════════════════════════════════════════════════════════════════
# Login check
# ══════════════════════════════════════════════════════════════════════════════
def login(a):
    a.fire("PLAYER_ENTERING_WORLD")
    a.flush_timers()


def test_login_check_waits_three_seconds_after_entering_the_world():
    a = boot()
    isolate(a)
    stage(a, "legacy_challenges")
    before = a.pending_timer_delays()
    a.fire("PLAYER_ENTERING_WORLD")
    assert a.pending_timer_delays()[len(before):].count(3) == 1
    assert window_shown(a) is False


def test_login_check_opens_the_window_and_prints_when_a_kind_is_not_current():
    a = boot()
    isolate(a)
    stage(a, "legacy_challenges")
    login(a)
    assert window_shown(a) is True
    assert any("not current for this build: Legacy Challenge definitions" in p for p in walk_prints(a))


def test_login_check_lists_every_not_current_available_kind_in_order():
    a = boot(ids=(100,))
    isolate(a)
    stage(a, "legacy_challenges")
    login(a)
    assert any("not current for this build: Item tooltips, Legacy Challenge definitions" in p
               for p in walk_prints(a))


def test_login_check_stays_quiet_when_every_available_kind_is_current():
    a = boot(saved={"receipts": {"legacy_challenges": receipt()}})
    isolate(a)
    stage(a, "legacy_challenges")
    login(a)
    assert window_shown(a) is False
    assert walk_prints(a) == []


def test_login_check_ignores_unavailable_kinds():
    a = boot()
    isolate(a)
    login(a)
    assert window_shown(a) is False
    assert walk_prints(a) == []


def test_login_check_treats_an_out_of_date_or_incomplete_kind_as_not_current():
    a = boot(saved={"receipts": {"legacy_challenges": receipt(build="1.60.1.60000")}})
    isolate(a)
    stage(a, "legacy_challenges")
    login(a)
    assert window_shown(a) is True


def test_login_check_never_starts_a_walk():
    a = boot()
    isolate(a)
    stage(a, "legacy_challenges")
    login(a)
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "idle"


def test_login_check_runs_once():
    a = boot()
    isolate(a)
    stage(a, "legacy_challenges")
    login(a)
    a.g.Ironledger_WalkFrame.Hide(a.g.Ironledger_WalkFrame)
    login(a)
    assert window_shown(a) is False


# ══════════════════════════════════════════════════════════════════════════════
# Terminal steps (buildHostSteps)
# ══════════════════════════════════════════════════════════════════════════════
def for_game(lua_text):
    """Key a host-steps Lua fixture by the suite's game (`$GAME`)."""
    return lua_text.replace("$GAME", suite_defaults.GAME)


STEPS = for_game("""
Ironledger_WalkHostSteps = {
    ["$GAME"] = {
        game = "$GAME",
        %s
        steps = {
            { id = "a", title = "Never step", command = "run-a" },
            { id = "b", title = "Older step", command = "run-b", build = "1.60.1.69000" },
            { id = "c", title = "Fresh step", command = "run-c", build = "1.60.1.69913" },
        },
    },
}
Ironledger_Walk.buildHostSteps()
""")
ALL_LINE = 'all = "run-everything",'


def with_steps(a, all_line=ALL_LINE, steps=None):
    lua(a, (steps or STEPS) % all_line)


def host(a):
    hs = a.g.Ironledger_Walk.hostSteps
    return [(hs[i].title, hs[i].current) for i in range(1, len(hs) + 1)]


def edit_boxes(a):
    return a.edit_boxes()


def box_texts(a):
    return [b._text for b in edit_boxes(a)]


def box_for(a, cmd):
    for b in edit_boxes(a):
        if b._text == cmd:
            return b
    raise AssertionError(f"no EditBox shows {cmd!r}; boxes: {box_texts(a)}")


def selection(a, box):
    return a.editbox_selection(box)


def fontstring_texts(a):
    frames = a.g._MOCK_FRAMES
    out = []
    for i in range(1, len(frames) + 1):
        f = frames[i]
        if f._kind == "FontString" and isinstance(f._text, str):
            out.append(f._text)
    return out


def fontstring_starting(a, prefix):
    frames = a.g._MOCK_FRAMES
    for i in range(1, len(frames) + 1):
        f = frames[i]
        if f._kind == "FontString" and isinstance(f._text, str) and f._text.startswith(prefix):
            return f
    raise AssertionError(f"no FontString starting {prefix!r}")


def point(f):
    p, _rel, _rp, x, y = f.GetPoint(f, 1)
    return p, x, y


def test_without_a_host_steps_file_there_is_no_section():
    a = boot()
    assert host(a) == []
    assert "Run in terminal" not in all_texts(a)


def test_host_steps_for_another_product_make_no_section():
    a = boot()
    lua(a, 'Ironledger_WalkHostSteps = { ["wow_unlisted"] = { steps = { { id = "a", title = "T", '
           'command = "c" } } } }; Ironledger_Walk.buildHostSteps()')
    assert host(a) == []
    assert "Run in terminal" not in all_texts(a)


def test_never_run_and_older_build_steps_are_not_current_and_this_build_is():
    a = boot()
    with_steps(a)
    assert host(a) == [("Never step", False), ("Older step", False), ("Fresh step", True)]


def test_host_step_lines_say_never_run_out_of_date_or_current():
    a = boot()
    with_steps(a)
    texts = all_texts(a)
    assert "Run in terminal" in texts
    assert "Never step: " + ORANGE + "Never run|r" in texts
    assert "Older step: " + ORANGE + "Out of date|r" in texts
    assert "Fresh step: " + GREEN + "Current|r" in texts


def test_only_not_current_steps_show_their_command():  # [RED]
    a = boot()
    with_steps(a)
    assert box_texts(a) == ["run-everything", "run-a", "run-b"]
    assert not any("run-c" in t for t in box_texts(a))
    assert not any("run-c" in t for t in all_texts(a))
    assert not any("|cffaaaaaarun-" in t for t in all_texts(a))


def test_the_all_command_is_shown_when_the_entry_has_one():  # [RED]
    a = boot()
    with_steps(a)
    assert "All that are not current:" in fontstring_texts(a)
    assert not any("run-everything" in t for t in fontstring_texts(a))
    assert box_for(a, "run-everything")._text == "run-everything"


def test_no_all_line_when_the_entry_has_no_all_command():  # [GUARD] + [RED]
    a = boot()
    with_steps(a, all_line="")
    assert not any(t.startswith("All that are not current") for t in all_texts(a))
    assert box_texts(a) == ["run-a", "run-b"]


def test_the_section_grows_the_window():
    a = boot()
    h0 = a.g.Ironledger_WalkFrame.GetHeight(a.g.Ironledger_WalkFrame)
    with_steps(a)
    assert a.g.Ironledger_WalkFrame.GetHeight(a.g.Ironledger_WalkFrame) > h0


def test_a_not_current_host_step_counts_in_the_login_check():
    a = boot()
    isolate(a)
    with_steps(a)
    login(a)
    assert window_shown(a) is True
    assert any("Never step (terminal)" in p and "Older step (terminal)" in p
               and "Fresh step" not in p for p in walk_prints(a))


def test_all_current_host_steps_leave_the_login_check_quiet():
    a = boot()
    isolate(a)
    lua(a, for_game("""
        Ironledger_WalkHostSteps = { ["$GAME"] = { steps = {
            { id = "c", title = "Fresh step", command = "run-c", build = "1.60.1.69913" } } } }
        Ironledger_Walk.buildHostSteps()
    """))
    login(a)
    assert window_shown(a) is False
    assert walk_prints(a) == []


def test_host_steps_and_stale_walks_are_listed_together():
    a = boot()
    isolate(a)
    stage(a, "legacy_challenges")
    with_steps(a)
    login(a)
    assert any("Legacy Challenge definitions, Never step (terminal), Older step (terminal)" in p
               for p in walk_prints(a))


# ══════════════════════════════════════════════════════════════════════════════
# Terminal steps that follow installed addons (ADR 0427 D3/D4)
# ══════════════════════════════════════════════════════════════════════════════
# An entry with a non-empty `addons` array is judged by C_AddOns.DoesAddOnExist and
# C_AddOns.GetAddOnMetadata(name, "Version") against each addon's recorded `version`, never by
# the running build. Precedence: Not installed > Cannot be read > Never run (no addon has a
# recorded version) > Out of date > Current. The command shows only for Never run and Out of
# date.
RECORDED = '{ { name = "QuestieDB", version = "1.0.6" }, { name = "Questie", version = "12.1.0" } }'
UNRECORDED = '{ { name = "QuestieDB" }, { name = "Questie" } }'
CANNOT_READ = "Cannot be read"


def addon_steps(a, addons=RECORDED, steps="", step_extra=""):
    """Install `Ironledger_WalkHostSteps` for the suite's product code with the Quest data step (plus any further
    `steps` Lua) and build the section."""
    lua(a, f"""
        Ironledger_WalkHostSteps = {{ ["{suite_defaults.GAME}"] = {{ game = "{suite_defaults.GAME}",
            all = "run-everything", steps = {{
            {steps}
            {{ id = "questie", title = "Quest data", command = "run-q", {step_extra}
               addons = {addons} }} }} }} }}
        Ironledger_Walk.buildHostSteps()
    """)


def installed(a, db="1.0.6", questie="12.1.0"):
    for name, version in (("QuestieDB", db), ("Questie", questie)):
        if version is not False:
            a.set_installed_addon(name, version)


def quest_line(a):
    return next(t for t in all_texts(a) if t.startswith("Quest data: "))


def test_an_addon_step_is_current_when_every_installed_version_equals_the_recorded_one():
    a = boot()
    installed(a)
    addon_steps(a)
    assert host(a) == [("Quest data", True)]
    assert quest_line(a) == "Quest data: " + GREEN + "Current|r"
    assert "run-q" not in box_texts(a)
    assert ("QuestieDB", "Version") in a.addon_metadata_calls()
    assert ("Questie", "Version") in a.addon_metadata_calls()


@pytest.mark.parametrize("db,questie", [("1.0.6", "12.1.1"), ("1.0.7", "12.1.0"),
                                        ("1.0.7", "12.1.1"), ("1.0.6", "12.1")])
def test_an_addon_step_is_out_of_date_when_any_installed_version_differs_exactly(db, questie):
    a = boot()
    installed(a, db, questie)
    addon_steps(a)
    assert host(a) == [("Quest data", False)]
    assert quest_line(a) == "Quest data: " + ORANGE + "Out of date|r"
    assert "run-q" in box_texts(a)


def test_an_addon_step_with_no_recorded_version_is_never_run():
    a = boot()
    installed(a)
    addon_steps(a, UNRECORDED)
    assert host(a) == [("Quest data", False)]
    assert quest_line(a) == "Quest data: " + ORANGE + "Never run|r"
    assert "run-q" in box_texts(a)
    # judged by the installed addons even with nothing recorded (readability comes first)
    assert [c for c in a.addon_calls() if c[0] == "DoesAddOnExist"]
    assert ("QuestieDB", "Version") in a.addon_metadata_calls()


def test_a_partly_recorded_addon_step_is_out_of_date_not_never_run():
    a = boot()
    installed(a)
    addon_steps(a, '{ { name = "QuestieDB", version = "1.0.6" }, { name = "Questie" } }')
    assert quest_line(a) == "Quest data: " + ORANGE + "Out of date|r"


def test_an_addon_step_is_not_installed_when_a_followed_addon_does_not_exist():
    a = boot()
    installed(a, questie=False)
    addon_steps(a)
    assert host(a) == [("Quest data", False)]
    assert quest_line(a) == "Quest data: " + ORANGE + "Not installed|r"
    assert "run-q" not in box_texts(a)       # running it cannot fix that


@pytest.mark.parametrize("version", [None, ""])
def test_an_installed_addon_with_no_readable_version_cannot_be_read(version):
    a = boot()
    installed(a, questie=version)
    addon_steps(a)
    assert host(a) == [("Quest data", False)]
    assert quest_line(a) == "Quest data: " + ORANGE + CANNOT_READ + "|r"
    assert "run-q" not in box_texts(a)


def test_addon_step_precedence_not_installed_then_cannot_be_read_then_never_run():
    a = boot()
    installed(a, db=None, questie=False)          # QuestieDB unreadable AND Questie absent
    addon_steps(a, UNRECORDED)
    assert quest_line(a) == "Quest data: " + ORANGE + "Not installed|r"
    a = boot()
    installed(a, db="")                           # unreadable AND nothing recorded
    addon_steps(a, UNRECORDED)
    assert quest_line(a) == "Quest data: " + ORANGE + CANNOT_READ + "|r"


def test_an_addon_step_ignores_the_running_build_and_a_stray_build_field():
    a = boot()
    installed(a, questie="12.1.1")
    addon_steps(a, step_extra='build = "1.60.1.69913",')     # equals the running build
    assert host(a) == [("Quest data", False)]
    assert quest_line(a) == "Quest data: " + ORANGE + "Out of date|r"
    b = boot()
    installed(b)
    b.set_build_info("1.60.1", "99999", "Oct 1 2026", 11509)
    addon_steps(b)
    assert host(b) == [("Quest data", True)]


def test_build_steps_are_unchanged_beside_an_addon_step_and_never_ask_the_client_about_addons():
    a = boot()
    installed(a)
    addon_steps(a, steps="""
        { id = "a", title = "Never step", command = "run-a" },
        { id = "c", title = "Fresh step", command = "run-c", build = "1.60.1.69913" },""")
    assert host(a) == [("Never step", False), ("Fresh step", True), ("Quest data", True)]
    texts = all_texts(a)
    assert "Never step: " + ORANGE + "Never run|r" in texts
    assert "Fresh step: " + GREEN + "Current|r" in texts
    asked = [n for n, _f in a.addon_metadata_calls()]
    assert set(asked) <= {"QuestieDB", "Questie"}


@pytest.mark.parametrize("level", ["DoesAddOnExist", "GetAddOnMetadata", "namespace"])
def test_a_client_without_the_addon_calls_shows_cannot_be_read_and_raises_no_error(level):
    a = boot()
    installed(a)
    a.remove_addon_metadata_api(level)
    addon_steps(a, steps='{ id = "a", title = "Never step", command = "run-a" },')
    assert host(a) == [("Never step", False), ("Quest data", False)]
    assert quest_line(a) == "Quest data: " + ORANGE + CANNOT_READ + "|r"


def test_an_addon_step_grows_the_window_like_any_other_step():
    """[GUARD] a not-current addon step adds its rows to the window like a build step."""
    a = boot()
    h0 = a.g.Ironledger_WalkFrame.GetHeight(a.g.Ironledger_WalkFrame)
    installed(a, questie="12.1.1")
    addon_steps(a)
    assert a.g.Ironledger_WalkFrame.GetHeight(a.g.Ironledger_WalkFrame) > h0


def test_a_not_current_addon_step_counts_in_the_login_check_and_a_current_one_is_quiet():
    a = boot()
    isolate(a)
    installed(a, questie="12.1.1")
    addon_steps(a)
    login(a)
    assert window_shown(a) is True
    assert any("Quest data (terminal)" in p for p in walk_prints(a))
    b = boot()
    isolate(b)
    installed(b)
    addon_steps(b)
    login(b)
    assert window_shown(b) is False
    assert walk_prints(b) == []


def test_the_generated_host_steps_file_drives_the_window_for_each_recorded_state(tmp_path):
    """The Python generator and the addon agree on the file: record, read the generated text,
    load it into the addon and read the status the window shows."""
    import ironledger.ingest.client.host_steps as hs
    from ironledger.store.paths import host_steps_lua_paths

    hs.record(suite_defaults.GAME, "crafts", "1.60.1.70338")
    hs.record_addon_run(suite_defaults.GAME, "questie",
                        {"QuestieDB": "1.0.4", "Questie": "12.1.0"})
    text = host_steps_lua_paths()[0].read_text(encoding="utf-8")
    a = boot()
    installed(a)
    lua(a, text + "\nIronledger_Walk.buildHostSteps()")
    assert ("Quest data", False) in host(a)
    assert quest_line(a) == "Quest data: " + ORANGE + "Out of date|r"
    assert ("scripts/dev python -m ironledger.ingest.outside.questie_extract --game " + suite_defaults.GAME
            in box_texts(a))
    hs.record_addon_run(suite_defaults.GAME, "questie",
                        {"QuestieDB": "1.0.6", "Questie": "12.1.0"})
    b = boot()
    installed(b)
    lua(b, host_steps_lua_paths()[0].read_text(encoding="utf-8") + "\nIronledger_Walk.buildHostSteps()")
    assert ("Quest data", True) in host(b)


# ══════════════════════════════════════════════════════════════════════════════
# A terminal command is selected with one click (ADR 0441)
# ══════════════════════════════════════════════════════════════════════════════
ALL_CURRENT_STEPS = for_game("""
Ironledger_WalkHostSteps = {
    ["$GAME"] = {
        game = "$GAME",
        %s
        steps = {
            { id = "c", title = "Fresh step", command = "run-c", build = "1.60.1.69913" },
        },
    },
}
Ironledger_Walk.buildHostSteps()
""")
PIPE_STEPS = for_game("""
Ironledger_WalkHostSteps = {
    ["$GAME"] = {
        game = "$GAME",
        %s
        steps = {
            { id = "p", title = "Piped step", command = 'python -m x --a "b c" | tee y' },
        },
    },
}
Ironledger_Walk.buildHostSteps()
""")


def booted(steps=None, all_line=ALL_LINE):
    a = boot()
    with_steps(a, all_line=all_line, steps=steps)
    return a


def hide(a):
    a.g.Ironledger_WalkFrame.Hide(a.g.Ironledger_WalkFrame)


def show(a):
    a.g.Ironledger_WalkFrame.Show(a.g.Ironledger_WalkFrame)


# ── Shape (D1) ───────────────────────────────────────────────────────────────
def test_each_command_box_is_multiline_never_autofocused_grey_with_the_row_font():  # [RED]
    a = booted()
    boxes = edit_boxes(a)
    assert len(boxes) == 3
    for b in boxes:
        assert b.IsMultiLine(b) is True
        assert b.IsAutoFocus(b) is False
        assert b.HasFocus(b) is False
        r, g, bl, _ = b.GetTextColor(b)
        assert abs(r - 0.667) < 0.001 and abs(g - 0.667) < 0.001 and abs(bl - 0.667) < 0.001
        assert a.lua.eval("rawequal")(b.GetFontObject(b), a.g.GameFontHighlightSmall)
    hide(a)
    show(a)
    assert not any(b.HasFocus(b) for b in edit_boxes(a))


def test_box_text_is_the_bare_command():  # [RED]
    a = booted(steps=PIPE_STEPS)
    cmd = 'python -m x --a "b c" | tee y'
    assert box_for(a, cmd).GetText(box_for(a, cmd)) == cmd
    assert not any("|cff" in t for t in box_texts(a))


def test_box_geometry_matches_the_step_rows():  # [RED]
    a = booted()
    boxes = edit_boxes(a)
    assert len(boxes) == 3
    for b in boxes:
        p, x, _y = point(b)
        assert (p, x) == ("TOPLEFT", 24)
        assert b.GetWidth(b) == 292
    label_y = point(fontstring_starting(a, "All that are not current:"))[2]
    runner_y = point(box_for(a, "run-everything"))[2]
    assert runner_y == label_y - 14
    never_y = point(fontstring_starting(a, "Never step"))[2]
    assert never_y == runner_y - 26
    assert point(box_for(a, "run-a"))[2] == never_y - 14
    older_y = point(fontstring_starting(a, "Older step"))[2]
    assert older_y == point(box_for(a, "run-a"))[2] - 26
    assert point(box_for(a, "run-b"))[2] == older_y - 14
    lowest = min(point(b)[2] for b in boxes)
    assert a.g.Ironledger_WalkFrame.GetHeight(a.g.Ironledger_WalkFrame) >= -lowest + 26 + 16


def test_the_other_rows_stay_fontstrings_and_only_shown_commands_get_boxes():  # [RED]
    a = boot()
    assert edit_boxes(a) == []
    with_steps(a)
    assert len(edit_boxes(a)) == 3
    b = booted(steps=ALL_CURRENT_STEPS)
    assert box_texts(b) == ["run-everything"]
    c = booted(steps=ALL_CURRENT_STEPS, all_line="")
    assert edit_boxes(c) == []
    assert "Run in terminal" in all_texts(c)


@pytest.mark.parametrize("installed_version,expect_box", [("1.0.6", False), ("1.0.7", True)])
def test_addon_step_gets_a_box_only_when_not_current(installed_version, expect_box):  # [RED]
    a = boot()
    installed(a, installed_version)
    addon_steps(a)
    assert ("run-q" in box_texts(a)) is expect_box
    assert "run-everything" in box_texts(a)


def test_addon_step_never_run_gets_a_box():  # [RED]
    a = boot()
    installed(a)
    addon_steps(a, UNRECORDED)
    assert "run-q" in box_texts(a)


def test_no_boxes_without_a_catalog_entry_for_this_build():  # [GUARD]
    a = boot()
    assert edit_boxes(a) == []
    lua(a, 'Ironledger_WalkHostSteps = { ["wow_unlisted"] = { steps = { { id = "a", title = "T", '
           'command = "c" } } } }; Ironledger_Walk.buildHostSteps()')
    assert edit_boxes(a) == []
    assert "Run in terminal" not in all_texts(a)


# ── Selection (D2) ───────────────────────────────────────────────────────────
def test_focus_gained_selects_the_whole_command():  # [RED]
    a = booted()
    box = box_for(a, "run-everything")
    box.SetFocus(box)
    assert selection(a, box) == (0, 14)


def test_a_click_keeps_the_whole_selection_after_the_caret_is_placed():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    assert box._focused is True
    assert selection(a, box) == (0, 5)
    a.editbox_click(box)
    assert selection(a, box) == (0, 5)
    assert box._focusGained == 1


def test_focusing_another_box_releases_and_deselects_the_first():  # [RED]
    a = booted()
    first, second = box_for(a, "run-a"), box_for(a, "run-b")
    a.editbox_click(first)
    a.editbox_click(second)
    assert first._focused is False
    assert selection(a, first) is None
    assert second._focused is True
    assert selection(a, second) == (0, 5)


# ── Read-only (D3) ───────────────────────────────────────────────────────────
def test_a_user_edit_restores_the_command_and_reselects_it():  # [RED]
    a = booted()
    run_a, runner = box_for(a, "run-a"), box_for(a, "run-everything")
    a.editbox_click(run_a)
    for typed in ("run-aXYZ", ""):
        a.editbox_user_edit(run_a, typed)
        assert run_a._text == "run-a"
        assert selection(a, run_a) == (0, 5)
        assert run_a._focused is True
    a.editbox_click(runner)
    for typed in ("run-everything --evil && rm -rf x", "run-everythin"):
        a.editbox_user_edit(runner, typed)
        assert runner._text == "run-everything"
        assert selection(a, runner) == (0, 14)
        assert runner._focused is True


def test_a_restore_runs_once_and_does_not_recurse():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    calls = box._setTextCalls
    n = len(box._textChanged)
    a.editbox_user_edit(box, "run-aXYZ")
    assert box._setTextCalls == calls + 1
    seen = [box._textChanged[i] for i in range(n + 1, len(box._textChanged) + 1)]
    assert seen == [True, False]


def test_a_change_made_by_the_addon_is_left_alone():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    box.SetText(box, "other")
    assert box._text == "other"
    assert selection(a, box) is None
    box._text = "q"
    a.run_script(box, "OnTextChanged")
    assert box._text == "q"


# ── Release (D4) ─────────────────────────────────────────────────────────────
def test_escape_releases_focus_and_clears_the_selection():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    a.editbox_escape(box)
    assert box._focused is False
    assert selection(a, box) is None
    assert box._focusLost == 1
    a.editbox_escape(box)


def test_losing_focus_clears_the_selection():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    box.SetFocus(box)
    assert selection(a, box) == (0, 5)
    box.ClearFocus(box)
    assert selection(a, box) is None


def test_hiding_the_window_clears_every_boxes_focus():  # [RED]
    a = booted()
    tickers = a.active_ticker_count()
    show(a)
    box = box_for(a, "run-b")
    a.editbox_click(box)
    hide(a)
    assert box._focused is False
    assert selection(a, box) is None
    assert not any(b._focused for b in edit_boxes(a))
    assert a.active_ticker_count() == tickers  # the refresh ticker stopped
    show(a)
    assert not any(b._focused for b in edit_boxes(a))
    hide(a)


def test_ctrl_c_releases_focus_on_the_next_frame():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    n = a.pending_timer_count()
    a.editbox_key(box, "C", True)
    assert box._focused is True
    assert a.pending_timer_count() == n + 1
    assert a.pending_timer_delays()[-1] == 0
    a.flush_timers()
    assert box._focused is False
    assert selection(a, box) is None


@pytest.mark.parametrize("key,ctrl", [("C", False), ("V", True), ("X", True), ("A", True),
                                      ("LCTRL", True), ("c", True)])
def test_other_keys_and_chords_do_not_release(key, ctrl):  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    n = a.pending_timer_count()
    a.editbox_key(box, key, ctrl)
    assert a.pending_timer_count() == n
    a.flush_timers()
    assert box._focused is True


def test_a_ctrl_c_timer_releases_only_its_own_box():  # [RED]
    a = booted()
    first, second = box_for(a, "run-a"), box_for(a, "run-b")
    a.editbox_click(first)
    a.editbox_key(first, "C", True)
    a.editbox_click(second)
    a.flush_timers()
    assert second._focused is True
    assert selection(a, second) == (0, 5)


def test_repeated_or_late_ctrl_c_timers_are_harmless():  # [RED]
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    a.editbox_key(box, "C", True)
    a.editbox_key(box, "C", True)
    a.flush_timers()
    assert box._focused is False
    assert box._focusLost == 1
    a.editbox_click(box)
    a.editbox_key(box, "C", True)
    hide(a)
    a.flush_timers()


# ── Tooltip (D5) ─────────────────────────────────────────────────────────────
def test_hovering_a_command_shows_how_to_copy():  # [RED]
    a = booted()
    box, runner = box_for(a, "run-a"), box_for(a, "run-everything")
    a.run_script(box, "OnEnter")
    tip = a.g.GameTooltip
    assert a.tooltip_lines() == ["Click, then press Ctrl+C to copy"]
    assert a.lua.eval("rawequal")(tip._owner, box)
    assert tip.IsShown(tip) is True
    a.run_script(box, "OnLeave")
    assert tip.IsShown(tip) is False
    a.run_script(runner, "OnEnter")
    assert a.tooltip_lines() == ["Click, then press Ctrl+C to copy"]
    assert a.lua.eval("rawequal")(tip._owner, runner)
