"""Red-phase specs for ADR 0635 D1: the Ironledger_Walk `macro_icons` walk kind (the addon half).

Ratified interface (the red plan binds): `W.register({id = "macro_icons", title = "Macro icons",
shape = 1})` after `item_list`; available when `GetLooseMacroIcons`, `GetMacroIcons`,
`GetLooseMacroItemIcons` and `GetMacroItemIcons` are all functions; `prepare` calls them into a
fresh Spell table (loose then macro) and a fresh Item table (loose then macro), returning the
total; `read(i, store)` stores `"spell:<n>"` / `"item:<n>"` as `{kind, position, icon}` with the
icon exactly as returned. A raising call fails the walk start through the engine's prepare guard.

Drives the REAL Ironledger_Walk over the mock client. Tags (comments): [RED] fails today because the
feature is missing; [GUARD] already holds and must stay true. Lens tags L1 contract, L2
adversarial, L3 stateful.
"""
from __future__ import annotations

import pytest

from tests.cw_savedvars import lua_str
from tests.addons.walk.test_native_walks import (
    FULL, GREEN, SEP, boot, click, dbs, enabled, lua, refresh, run_to_end, state_line, tick)

GLOBALS = ("GetLooseMacroIcons", "GetMacroIcons", "GetLooseMacroItemIcons",
           "GetMacroItemIcons")
KIND = "macro_icons"


def _lit(v):
    return lua_str(v) if isinstance(v, str) else repr(v)


def stub(a, loose=(), macro=(), iloose=(), imacro=(), log=False):
    """Install the four client calls, each APPENDING its entries into the table it is handed
    (the client's own contract). With `log`, `CALLS` records `<name>:<#t on entry>` per call."""
    code = ["CALLS = {}"]
    for name, vals in zip(GLOBALS, (loose, macro, iloose, imacro)):
        body = "".join("t[#t + 1] = %s; " % _lit(v) for v in vals)
        note = "CALLS[#CALLS + 1] = '%s:' .. #t; " % name if log else ""
        code.append("%s = function(t) %s%s end" % (name, note, body))
    lua(a, "\n".join(code))


def macro_boot(**stubs):
    a = boot()
    stub(a, **stubs)
    refresh(a)
    a.ironledger_walk_view(KIND)      # the kind must exist (names the missing feature when not)
    return a


def start(a):
    refresh(a)
    click(a, "Start", KIND)


def walk_all(a, **kw):
    start(a)
    run_to_end(a, KIND, **kw)
    return a.ironledger_walk_walk(KIND)


# a small contract list: spell 134400, "INV_Misc_Bag_01", 136243; item 133784, 133785, "INV_Sword_01"
CONTRACT = dict(loose=[134400, "INV_Misc_Bag_01"], macro=[136243], iloose=[133784, 133785],
                imacro=["INV_Sword_01"])
CONTRACT_DATA = {
    "spell:1": {"kind": "spell", "position": 1, "icon": 134400},
    "spell:2": {"kind": "spell", "position": 2, "icon": "INV_Misc_Bag_01"},
    "spell:3": {"kind": "spell", "position": 3, "icon": 136243},
    "item:1": {"kind": "item", "position": 1, "icon": 133784},
    "item:2": {"kind": "item", "position": 2, "icon": 133785},
    "item:3": {"kind": "item", "position": 3, "icon": "INV_Sword_01"},
}


# -- registration and availability --------------------------------------------------------

def test_kind_registers_last_native_shape_1_titled_macro_icons():
    """[RED] L1 L3: kinds order, native, shape 1, own engine (no api), title."""
    a = boot()
    kinds = a.g.Ironledger_Walk.kinds
    ids = [kinds[i].id for i in range(1, len(kinds) + 1)]
    assert ids == ["item_tooltips", "legacy_trees", "legacy_challenges", "item_list",
                   "macro_icons"]
    k = kinds[5]
    assert k.native is True and k.shape == 1
    assert a.ironledger_walk_view(KIND)["title"] == "Macro icons"


def test_available_when_all_four_calls_are_functions():
    """[RED] L1 L3: all four present -> available, idle, Start enabled."""
    a = macro_boot(**CONTRACT)
    vm = a.ironledger_walk_view(KIND)
    assert vm["available"] is True and vm["state"] == "idle"
    assert enabled(a, "Start", KIND) is True


@pytest.mark.parametrize("missing", GLOBALS)
@pytest.mark.parametrize("replacement", ["nil", "5", "{}", "'GetMacroIcons'"],
                         ids=["nil", "number", "table", "string"])
def test_unavailable_unless_all_four_calls_are_functions(missing, replacement):
    """[RED] L1 L2 L3: any one call missing or not a function -> unavailable, Start a no-op, no
    walk and no receipt are written."""
    a = macro_boot(**CONTRACT)
    assert a.ironledger_walk_view(KIND)["available"] is True     # control
    lua(a, "%s = %s" % (missing, replacement))
    vm = a.ironledger_walk_view(KIND)
    assert vm["available"] is False and vm["state"] == "unavailable"
    refresh(a)
    assert enabled(a, "Start", KIND) is False
    a.g.Ironledger_Walk.startKind(KIND)
    assert a.ironledger_walk_walk(KIND) is None and a.ironledger_walk_receipt(KIND) is None


def test_unavailable_when_none_of_the_calls_exist():
    """[RED] L3: the stock mock client has none of the four."""
    a = boot()
    vm = a.ironledger_walk_view(KIND)
    assert vm["available"] is False and vm["state"] == "unavailable"
    a.g.Ironledger_Walk.startKind(KIND)
    assert a.ironledger_walk_walk(KIND) is None


# -- prepare: the client's order, fresh tables ---------------------------------------------

def test_prepare_calls_in_the_clients_order_into_two_fresh_tables():
    """[RED] L1 L2 L3: loose then macro append into ONE Spell table (the macro call sees the loose
    entries), the Item table starts fresh (the item loose call sees 0, no spell entry leaked)."""
    a = macro_boot(loose=[1, 2, 3], macro=[4], iloose=[5, 6], imacro=[7], log=True)
    start(a)
    calls = [a.g.CALLS[i] for i in range(1, len(a.g.CALLS) + 1)]
    assert calls == ["GetLooseMacroIcons:0", "GetMacroIcons:3", "GetLooseMacroItemIcons:0",
                     "GetMacroItemIcons:2"]
    run_to_end(a, KIND)
    assert a.ironledger_walk_walk(KIND)["count"] == 7


def test_prepare_runs_at_start_not_at_load_or_refresh():
    """[RED] L1: the four calls are read when the walk starts, never at availability checks."""
    a = macro_boot(**CONTRACT, log=True)
    refresh(a)
    a.ironledger_walk_view(KIND)
    assert a.g.CALLS[1] is None
    start(a)
    assert a.g.CALLS[1] == "GetLooseMacroIcons:0"


# -- the stored walk ---------------------------------------------------------------------

def test_walk_stores_each_entry_as_kind_position_icon_value_as_returned():
    """[RED] L1 L2 L3: shape 1, build, count 6, the exact records; a number stays a number and a
    string a string."""
    a = macro_boot(**CONTRACT)
    w = walk_all(a)
    assert w["shape"] == 1 and w["build"] == FULL and w["count"] == 6
    assert w["data"] == CONTRACT_DATA
    assert isinstance(w["data"]["spell:1"]["icon"], (int, float))
    assert isinstance(w["data"]["spell:2"]["icon"], str)


def test_positions_restart_per_list_and_each_key_matches_its_record():
    """[RED] L2 L3: spell:1 and item:1 do not collide; order is loose then macro."""
    a = macro_boot(loose=[10, 11], macro=[12], iloose=[20], imacro=[21, 22])
    w = walk_all(a)
    assert {k: v["icon"] for k, v in w["data"].items()} == {
        "spell:1": 10, "spell:2": 11, "spell:3": 12, "item:1": 20, "item:2": 21, "item:3": 22}
    for key, rec in w["data"].items():
        assert key == "%s:%d" % (rec["kind"], rec["position"])
    assert w["count"] == 6


def test_one_list_empty_the_other_populated_positions_restart_at_one():
    """[RED] L2: an empty Spell list leaves no spell key and item positions start at 1."""
    a = macro_boot(iloose=[111], imacro=[222])
    w = walk_all(a)
    assert w["data"] == {"item:1": {"kind": "item", "position": 1, "icon": 111},
                         "item:2": {"kind": "item", "position": 2, "icon": 222}}
    assert w["count"] == 2


def test_icon_is_stored_as_returned_never_coerced():
    """[RED] L2 L3: a digit STRING stays a string (the ingest decides), a path keeps its single
    backslashes."""
    path = "Interface\\Icons\\Spell_Nature_Heal"
    a = macro_boot(loose=[136235, "INV_Misc_QuestionMark", "134400", path])
    d = walk_all(a)["data"]
    assert d["spell:1"]["icon"] == 136235 and not isinstance(d["spell:1"]["icon"], str)
    assert d["spell:2"]["icon"] == "INV_Misc_QuestionMark"
    assert d["spell:3"]["icon"] == "134400" and isinstance(d["spell:3"]["icon"], str)
    assert d["spell:4"]["icon"] == path
    assert not [k for k in d if k.startswith("item:")]


def test_empty_lists_finish_immediately_with_zero_entries():
    """[RED] L2: nothing to read is a finished walk of count 0, with its receipt."""
    a = macro_boot()
    start(a)
    run_to_end(a, KIND)
    assert a.ironledger_walk_view(KIND)["state"] == "done"
    walk = a.ironledger_walk_walk(KIND)
    assert {k: walk.get(k) for k in ("build", "shape", "count", "data")} == {
        "build": FULL, "shape": 1, "count": 0, "data": {}}
    r = a.ironledger_walk_receipt(KIND)
    assert r["build"] == FULL and r["shape"] == 1


# -- receipt and window ---------------------------------------------------------------------

def test_finished_walk_writes_a_receipt_with_total_and_stored():
    """[RED] L1: receipt build/shape/total/stored, the Done / Current line, Start enabled."""
    a = macro_boot(**CONTRACT)
    a.set_time(5000)
    start(a)
    run_to_end(a, KIND, dt=1)
    r = a.ironledger_walk_receipt(KIND)
    assert r["build"] == FULL and r["shape"] == 1 and r["total"] == 6 and r["stored"] == 6
    assert state_line(a, KIND) == "Done" + SEP + GREEN + "Current for this build|r"
    assert enabled(a, "Start", KIND) is True and enabled(a, "Stop", KIND) is False


def test_receipt_only_when_finished_and_total_equals_entries_across_batches():
    """[RED] L3: 5005 entries need several batches; no receipt after one tick."""
    a = macro_boot(loose=list(range(1, 5001)), iloose=[1, 2, 3, 4, 5])
    start(a)
    tick(a)
    assert a.ironledger_walk_receipt(KIND) is None
    assert a.ironledger_walk_view(KIND)["state"] == "running"
    run_to_end(a, KIND, limit=2000)
    r = a.ironledger_walk_receipt(KIND)
    assert r["build"] == FULL and r["shape"] == 1 and r["total"] == 5005 and r["stored"] == 5005


def test_large_list_across_batches_is_complete_and_never_drops_a_boundary_entry():
    """[RED] L2 L3: 6000 + 1001 entries, every key present with its own position and icon."""
    a = macro_boot(loose=list(range(1, 6001)), imacro=list(range(7000001, 7001002)))
    w = walk_all(a, limit=2000)
    assert a.ironledger_walk_view(KIND)["state"] == "done"
    assert w["count"] == 7001 and len(w["data"]) == 7001
    for n in (1, 10, 11, 2999, 3000, 3001, 5999, 6000):
        assert w["data"]["spell:%d" % n] == {"kind": "spell", "position": n, "icon": n}
    assert w["data"]["item:1"]["icon"] == 7000001
    assert w["data"]["item:1001"]["icon"] == 7001001
    assert "item:1002" not in w["data"] and "spell:6001" not in w["data"]


# -- newest build only, reruns ---------------------------------------------------------------

def test_a_new_run_replaces_an_older_build_whole():
    """[RED] L1 L2 L3: the older build's keys (spell:99) are gone; the receipt moves on."""
    old = {"build": "1.60.0.60000", "shape": 1, "count": 2,
           "data": {"spell:1": {"kind": "spell", "position": 1, "icon": 1},
                    "spell:99": {"kind": "spell", "position": 99, "icon": 9}}}
    a = boot(saved={"walks": {KIND: old},
                    "receipts": {KIND: {"build": "1.60.0.60000", "shape": 1, "total": 2,
                                        "stored": 2, "finishedAt": 1, "seconds": 1}}})
    stub(a, **CONTRACT)
    start(a)
    run_to_end(a, KIND)
    w = a.ironledger_walk_walk(KIND)
    assert w["build"] == FULL and "spell:99" not in w["data"] and w["data"] == CONTRACT_DATA
    assert a.ironledger_walk_receipt(KIND)["build"] == FULL


def test_a_second_run_does_not_double_the_list():
    """[RED] L1: the tables are fresh each run, so a rerun stores the same six entries."""
    a = macro_boot(**CONTRACT)
    start(a)
    run_to_end(a, KIND)
    start(a)
    run_to_end(a, KIND)
    w = a.ironledger_walk_walk(KIND)
    assert w["count"] == 6 and len(w["data"]) == 6 and w["data"] == CONTRACT_DATA
    assert a.ironledger_walk_receipt(KIND)["total"] == 6


# -- a raising call -----------------------------------------------------------------------------

def test_an_engine_call_that_raises_in_prepare_starts_no_walk_and_no_receipt():
    """[RED] L2: the engine's prepare guard fails the start; nothing is written."""
    a = macro_boot(**CONTRACT)
    lua(a, "GetMacroIcons = function(t) t[#t + 1] = 1; error('boom') end")
    assert a.ironledger_walk_view(KIND)["available"] is True
    start(a)
    for _ in range(3):
        tick(a)
    assert a.ironledger_walk_view(KIND)["state"] != "running"
    assert a.ironledger_walk_walk(KIND) is None and a.ironledger_walk_receipt(KIND) is None
