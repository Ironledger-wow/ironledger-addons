"""Host-side specs for ADR 0382 issue #78, the ADDON half of the item walk move (D2, D3, D5, D8
capture half, D10): the item tooltip walk runs on Ironledger_Walk's OWN engine, writes
`Ironledger_WalkDB.walks.item_tooltips` and its receipt itself, and Ironledger_Walk loads and walks
without Ironledger_Capture. Authored by red-phase (ADR 0139) from the synthesized plan
(`0382_78_red_plan.md`, "Ratified interface" and the addon lenses' reports).

Drives the REAL addons through `tests/wow_addon_harness.py`. Ratified interface pinned here:

  * `Ironledger_WalkDB.walks.item_tooltips = {build = "<version>.<build>", shape = 2, count,
    data = {[itemId] = {lines, name, quality, icon}}, skipped = {[key] = reason},
    strings = {values, missing}}`; a new build replaces the record wholesale, a same-build
    Start resumes (stored ids are not re-read).
  * `Ironledger_WalkDB.receipts.item_tooltips = {build, shape, total, stored, finishedAt,
    seconds}`, written by the engine on a whole-list finish only.
  * `Ironledger_WalkAPI` is gone; Ironledger_Walk registers `ITEM_DATA_LOAD_RESULT` itself,
    drives the walk with its own 0.2 s ticker (one `flush_tickers()` is one step, as in 0374),
    filters its `ADDON_LOADED` on its own name, and its toc declares no dependency.
  * Ironledger_Capture keeps ONLY the held-item link queue (`linkTooltips`); a link's skip and
    strings are recorded nowhere (D10).
  * `legacy_trees` (shape 2) stores each rank through `lib.buildTooltipLines`, a rank whose
    answer is secret, empty or malformed being a hole; `legacy_challenges` (shape 2) records
    each category's `order`.

Harness additions (all additive, `tests/wow_addon_harness.py`): `load_addon(ironledger_walk_only=,
defer_addon_loaded=)`, `Addon.fire_addon_loaded`, `ironledger_walk_walk / ironledger_walk_receipt /
ironledger_walk_tick / ironledger_walk_drain`, `ironledger_walk_saved_variables_text`, `saved_vars()`;
`start_walk / walk_state / item_tooltips / item_tooltip_skipped / item_tooltip_strings` now
speak Ironledger_Walk; `_toc_saved_variable_names` is the union of every booted toc, and a combined
boot fires one `ADDON_LOADED` per addon.

Tags: [RED] fails today because the feature is missing (the walk record, the engine receipt,
the dependency-free boot, the removed API ...); [GUARD] already holds and must stay true.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import pytest

from tests.wow_addon_harness import (
    Addon,
    addon_files_from_toc,
    ironledger_walk_files_from_toc,
    load_addon,
)

BUILD = "69913"
FULL = "1.60.1.69913"
S = Addon.FOREVER_CLIENT_STRINGS
SEP = "  |  "
GREEN, ORANGE = "|cff33ff33", "|cffff8800"
LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR = "item:4566::::::::16:1490:::1:12918"
RETRIEVING = S["RETRIEVING_ITEM_INFO"]


# ── helpers ──────────────────────────────────────────────────────────────────────
def line(text, **kw):
    return {"leftText": text, **kw}


def nested(product_id):
    return {"leftText": "", "type": 19, "tooltipType": 0, "tooltipID": product_id}


def flush(a, n=1):
    for _ in range(n):
        a.flush_tickers()


def cw(ids=(100, 101, 102), **kw):
    """Ironledger_Capture then Ironledger_Walk, with a finished Item list walk (ADR 0412 D1)."""
    item_list = list(ids) if ids is not None else None
    return load_addon(client="forever", item_list=item_list, ironledger_walk=True, **kw)


def cwo(ids=(100, 101, 102), **kw):
    """Ironledger_Walk ALONE (ADR 0382 D2: no Ironledger_Capture booted)."""
    item_list = list(ids) if ids is not None else None
    return load_addon(client="forever", item_list=item_list, ironledger_walk_only=True, **kw)


def stage(a, item_id, text=None, cached=True):
    a.set_item_data_cached(item_id, cached)
    a.set_tooltip_data(item_id, [line(text or "Item %d" % item_id)])


def click(a, which, kind="item_tooltips"):
    b = a.g["Ironledger_Walk%s_%s" % (which, kind)]
    assert b is not None, "Ironledger_Walk has no %s button for the %s row" % (which, kind)
    b.Click(b)


def enabled(a, which, kind="item_tooltips"):
    b = a.g["Ironledger_Walk%s_%s" % (which, kind)]
    return bool(b.IsEnabled(b))


def refresh(a):
    a.g.Ironledger_Walk.Refresh()


def ui_text(a, field, kind="item_tooltips"):
    fs = a.g.Ironledger_Walk.ui[kind][field]
    return fs.GetText(fs)


def state_line(a, kind="item_tooltips"):
    refresh(a)
    return ui_text(a, "stateText", kind)


def combat(a, flag):
    a.set_in_combat(flag)
    a.fire("PLAYER_REGEN_DISABLED" if flag else "PLAYER_REGEN_ENABLED")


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


def walk(a):
    return a.ironledger_walk_walk("item_tooltips")


def receipt(a):
    return a.ironledger_walk_receipt("item_tooltips")


def W(a):
    """The item walk record, asserted present (a missing record is the red reason)."""
    w = walk(a)
    assert w is not None, "Ironledger_WalkDB.walks.item_tooltips was never written"
    return w


def R(a):
    """The item receipt, asserted present."""
    r = receipt(a)
    assert r is not None, "Ironledger_WalkDB.receipts.item_tooltips was never written"
    return r


def data_of(a):
    """The item walk's stored records (empty when there is no walk or no data)."""
    return (walk(a) or {}).get("data") or {}


def state(a):
    return a.ironledger_walk_view("item_tooltips")["state"]


def saved_item_walk(build=FULL, data=None, skipped=None, strings=None, shape=2, count=None):
    rec = {"build": build, "shape": shape,
           "count": len(data or {}) if count is None else count, "data": data or {}}
    if skipped is not None:
        rec["skipped"] = skipped
    if strings is not None:
        rec["strings"] = strings
    return {"Ironledger_WalkDB": {"walks": {"item_tooltips": rec}}}


# ══════════════════════════════════════════════════════════════════════════════
# Storage: the walk record (D2, D3, D8)
# ══════════════════════════════════════════════════════════════════════════════
def test_a_finished_item_walk_lands_in_ironledger_walkdb_walks_item_tooltips():
    """[RED] D3: the finished walk is `Ironledger_WalkDB.walks.item_tooltips` with the full
    "<version>.<build>" key, shape 2, the stored count and one record per item
    (lines, name, quality, icon)."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i)
        a.set_item_meta(i, name="Name%d" % i, quality=2, icon=1000 + i)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    w = W(a)
    assert w["build"] == FULL and w["shape"] == 2 and w["count"] == 3
    assert sorted(w["data"]) == [100, 101, 102]
    assert w["data"][101] == {"name": "Name101", "quality": 2, "icon": 1101,
                              "lines": {1: {"left": "Item 101"}}}


def test_ironledger_capture_never_receives_the_walked_sections():
    """[RED] D1/D10/D11: the walk leaves `itemTooltips`, `itemTooltipSkipped` and
    `itemTooltipStrings` out of Ironledger_CaptureDB entirely; the data is Ironledger_Walk's."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(data_of(a)) == [100, 101, 102]
    db = a.db()
    for gone in ("itemTooltips", "itemTooltipSkipped", "itemTooltipStrings"):
        assert gone not in db, gone
    assert a.item_tooltips() is not None   # the harness accessor reads Ironledger_Walk's walk


def test_ironledger_capture_has_no_walk_api_and_the_item_kind_is_native():
    """[RED] D2: Ironledger_Capture no longer walks, so its engine API does not exist and the
    item kind has no `api` of its own to call."""
    a = cw()
    assert a.g.Ironledger_Walk is not None
    assert a.g.Ironledger_WalkAPI is None
    kinds = a.g.Ironledger_Walk.kinds
    item = [kinds[i] for i in range(1, len(kinds) + 1) if kinds[i].id == "item_tooltips"][0]
    assert item.api is None
    assert item.native is True
    assert a.g.Ironledger_Walk.recordForeignReceipt is None


def test_ironledger_walk_toc_has_no_dependency_and_lists_its_own_files():
    """[RED] D2: the toc declares no dependency on Ironledger_Capture and still loads the two
    library files, the host steps, the engine and the walks, in that order."""
    from pathlib import Path
    toc = (REPO_ROOT / "addons" / "Ironledger_Walk"
           / "Ironledger_Walk.toc").read_text().splitlines()
    for raw in toc:
        low = raw.strip().lower()
        assert not low.startswith("## dependencies"), raw
        assert not low.startswith("## requireddeps"), raw
        assert not (low.startswith("## optionaldeps") and "ironledger_capture" in low), raw
    files = [raw.strip() for raw in toc if raw.strip() and not raw.strip().startswith("#")]
    assert files == ["Libs\\LibStub\\LibStub.lua",
                     "Libs\\LibCaptureTooltip-1.0\\LibCaptureTooltip-1.0.lua",
                     "Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua",  # ADR 0639 D6
                     "HostSteps.lua", "Ironledger_Walk.lua", "Walks.lua"]
    assert any(raw.strip() == "## SavedVariables: Ironledger_WalkDB" for raw in toc)


def test_ironledger_walk_boots_and_walks_without_ironledger_capture():
    """[RED] D2: booted ALONE (no Ironledger_Capture file), Ironledger_Walk registers the four kinds,
    offers the item walk, and runs it end to end into its own record."""
    a = cwo(ids=(100, 101))
    assert a.g.Ironledger_CaptureDB is None and a.g.Ironledger_Capture is None
    kinds = a.g.Ironledger_Walk.kinds
    assert [kinds[i].id for i in range(1, len(kinds) + 1)] == [
        "item_tooltips", "legacy_trees", "legacy_challenges", "item_list", "macro_icons"]
    vm = a.ironledger_walk_view("item_tooltips")
    assert vm["available"] is True and vm["state"] == "idle"
    for i in (100, 101):
        stage(a, i)
    a.login()
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [100, 101]
    assert a.error_handler_calls() == []


def test_start_writes_the_header_and_strings_but_reads_and_requests_nothing():
    """[RED] D2/0374 D6: Start is bookkeeping; the walk header (build, shape, empty data) and
    the client strings are written at once, the first request waits for the first step, and a
    login alone writes no walk record."""
    a = cwo(ids=(100, 101))
    stage(a, 100)
    stage(a, 101)
    a.login()
    assert walk(a) is None
    click(a, "Start")
    w = W(a)
    assert w["build"] == FULL and w["shape"] == 2 and w["count"] == 0
    assert not w.get("data")
    assert w["strings"]["values"] == S
    assert a.item_load_requests() == []
    assert a.tooltip_reads(100) == 0
    assert state(a) == "running"


# ══════════════════════════════════════════════════════════════════════════════
# The engine's receipt (D5, D6)
# ══════════════════════════════════════════════════════════════════════════════
def test_the_engine_writes_the_receipt_at_finish_and_refresh_never_rewrites_it():
    """[RED] D5: whole-list finish writes `{build, shape, total, stored, finishedAt, seconds}`
    from Ironledger_Walk's engine with no window Refresh in between; the window reads Done and
    Current, and a later Refresh leaves it alone."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i)
    a.set_time(7000)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    r = R(a)
    assert set(r) == {"build", "shape", "total", "stored", "finishedAt", "seconds"}
    assert r["build"] == FULL and r["shape"] == W(a)["shape"] == 2
    assert (r["total"], r["stored"], r["finishedAt"]) == (3, 3, 7000)
    assert isinstance(r["seconds"], (int, float)) and r["seconds"] >= 0
    assert a.ironledger_walk_view("item_tooltips")["fresh"] == "current"
    assert state_line(a) == "Done" + SEP + GREEN + "Current for this build|r"
    a.set_time(9000)
    refresh(a)
    refresh(a)
    assert R(a)["finishedAt"] == 7000


def test_total_counts_the_keys_read_and_stored_counts_the_items_kept():
    """[RED] D5/D8: a skipped id counts in `total` but not in `stored`; the skip lands in the
    walk record's `skipped` beside the data."""
    a = cw()
    stage(a, 100)
    stage(a, 101)
    a.set_item_data_cached(102, True)
    a.set_tooltip_data(102, None)   # cached, but the client never answers: no_tooltip
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    r = R(a)
    assert (r["total"], r["stored"]) == (3, 2)
    w = W(a)
    assert w["count"] == 2 and sorted(w["data"]) == [100, 101]
    assert w["skipped"] == {102: "no_tooltip"}


def test_a_stopped_item_walk_writes_no_receipt_and_keeps_its_partial_data():
    """[RED] D5/D6: Stop before the list is finished leaves the data, writes no receipt, and
    the window reads Stopped and Not finished on this build."""
    a = cw()
    stage(a, 100)
    stage(a, 101, cached=False)
    stage(a, 102, cached=False)
    click(a, "Start")
    flush(a, 3)
    assert 100 in data_of(a)
    click(a, "Stop")
    assert state(a) == "stopped"
    assert receipt(a) is None
    assert state_line(a) == "Stopped" + SEP + ORANGE + "Not finished on this build|r"
    assert a.ironledger_walk_view("item_tooltips")["fresh"] == "incomplete"


def test_an_old_item_receipt_with_no_walk_data_reads_done_and_a_start_walks_everything_again():
    """[RED] D5/D11: after the cutover the data lives only in the database, so a receipt with
    no walk record still reads Done; a Start walks the whole list and rewrites the receipt."""
    a = cw(saved_vars={"Ironledger_WalkDB": {"receipts": {"item_tooltips": {
        "build": FULL, "shape": 2, "total": 3, "stored": 3, "finishedAt": 1000, "seconds": 9}}}})
    for i in (100, 101, 102):
        stage(a, i)
    vm = a.ironledger_walk_view("item_tooltips")
    assert vm["state"] == "done" and vm["fresh"] == "current"
    refresh(a)
    assert enabled(a, "Start") is True
    a.set_time(8000)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [100, 101, 102]
    assert all(a.tooltip_reads(i) >= 1 for i in (100, 101, 102))
    assert R(a)["finishedAt"] == 8000


def test_no_receipt_is_invented_from_old_ironledger_capture_item_data():
    """[GUARD] D5: a Ironledger_CaptureDB still holding `itemTooltips` for this build, with no
    Ironledger_Walk receipt, never yields a receipt or a Current reading."""
    a = cw(ids=(100,), saved_vars={"Ironledger_CaptureDB": {
        "itemTooltips": {BUILD: {100: {"lines": {1: {"left": "x"}}}}}}})
    refresh(a)
    assert receipt(a) is None
    vm = a.ironledger_walk_view("item_tooltips")
    assert vm["fresh"] != "current"
    assert state_line(a).endswith("Never walked|r")


def test_a_walk_with_no_list_is_unavailable_never_a_zero_read_receipt():
    """[RED] ADR 0412 D1: an Item list walk holding no positive integer id (none staged, an
    empty record, or only junk keys) leaves the tooltip walk "unavailable"; starting it writes
    no walk record and no receipt (a zero-read walk must not read Current)."""
    junk = {"Ironledger_WalkDB": {"walks": {"item_list": {
        "build": FULL, "shape": 1, "count": 4, "data": {"abc": True, 0: True, -5: True, 1.5: True}}}}}
    for kw in ({"ids": None}, {"ids": ()}, {"ids": (), "saved_vars": junk}):
        a = cw(**kw)
        vm = a.ironledger_walk_view("item_tooltips")
        assert (vm["available"], vm["state"], vm["canStart"]) == (False, "unavailable", False), kw
        a.g.Ironledger_Walk.startKind("item_tooltips")
        click(a, "Start")
        assert walk(a) is None and receipt(a) is None, kw
        assert state(a) == "unavailable"


# ══════════════════════════════════════════════════════════════════════════════
# Client strings (D8)
# ══════════════════════════════════════════════════════════════════════════════
def test_client_strings_are_stored_with_the_walk_none_missing():
    """[RED] D8/0374 D6: the seven strings the checks compare against sit in the walk record
    beside the data, none missing."""
    a = cw(ids=(100,))
    stage(a, 100)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    rec = W(a)["strings"]
    assert rec["values"] == S
    assert len(rec.get("missing") or {}) == 0
    assert a.item_tooltip_strings(BUILD)["missing"] == []
    assert "itemTooltipStrings" not in a.db()


def test_a_missing_client_string_is_listed_exactly_once_in_the_walk_record():
    """[RED] D8: with one global absent, `missing` names exactly that string and `values`
    omits it."""
    a = cw(ids=(100,))
    a.set_client_string("ITEM_SPELL_TRIGGER_ONPROC", None)
    stage(a, 100)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    rec = a.item_tooltip_strings(BUILD)
    assert rec is not None, "the walk record holds no strings"
    assert rec["missing"] == ["ITEM_SPELL_TRIGGER_ONPROC"]
    assert rec["values"] == {k: v for k, v in S.items() if k != "ITEM_SPELL_TRIGGER_ONPROC"}


# ══════════════════════════════════════════════════════════════════════════════
# ITEM_DATA_LOAD_RESULT (D2)
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_walk_handles_item_data_load_result_itself():
    """[RED] D2/0381 D2: with Ironledger_Walk alone booted, the client's own delivery event
    completes a pending id, and the id is requested exactly once."""
    a = cwo(ids=(100,))
    stage(a, 100, "Late", cached=False)
    a.login()
    click(a, "Start")
    flush(a)
    assert a.item_load_requests() == [100]
    a.set_item_data_cached(100, True)
    a.item_data_load_result(100, True)   # first read never stores alone
    a.item_data_load_result(100, True)   # the second equal read stores
    assert W(a)["data"][100]["lines"] == {1: {"left": "Late"}}
    assert a.item_load_requests().count(100) == 1
    assert a.error_handler_calls() == []


def test_a_refusal_skips_the_pending_id_as_not_found_and_the_walk_still_finishes():
    """[RED] D2: `ITEM_DATA_LOAD_RESULT(id, false)` for a pending id records not_found in the
    walk record and the walk completes with the rest."""
    a = cwo(ids=(100, 101))
    stage(a, 100)
    stage(a, 101, cached=False)
    a.login()
    click(a, "Start")
    flush(a)
    a.item_data_load_result(101, False)
    a.ironledger_walk_drain("item_tooltips")
    assert W(a)["skipped"] == {101: "not_found"}
    assert sorted(W(a)["data"]) == [100]
    assert a.ironledger_walk_view("item_tooltips")["skipped"]["not_found"] == 1
    assert (R(a)["total"], R(a)["stored"]) == (2, 1)


def test_a_load_result_for_a_foreign_id_or_with_no_walk_is_ignored_without_error():
    """[RED] D2: events outside the running walk's ids, malformed events and events while
    no walk runs do nothing and raise nothing (red today only because Ironledger_Walk booted alone
    has no item kind; the ignore rule itself is the guarded part)."""
    a = cwo(ids=(100,))
    a.login()
    a.item_data_load_result(100, True)       # no walk running
    assert walk(a) is None and state(a) == "idle"
    stage(a, 100, cached=False)
    click(a, "Start")
    flush(a)
    a.item_data_load_result(999, True)
    a.item_data_load_result(999, False)
    a.fire("ITEM_DATA_LOAD_RESULT")
    a.fire("ITEM_DATA_LOAD_RESULT", "x", None)
    w = W(a)
    assert not w.get("data") and not w.get("skipped")
    assert state(a) == "running"
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# Pause, combat, stop, one walk at a time
# ══════════════════════════════════════════════════════════════════════════════
def test_combat_pauses_the_item_walk_reads_nothing_and_resumes():
    """[RED] D2: in combat the walk reads nothing and reports paused_combat; after combat it
    finishes with all three items."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i)
    click(a, "Start")
    flush(a)
    reads = [a.tooltip_reads(i) for i in (100, 101, 102)]
    combat(a, True)
    flush(a, 4)
    assert state(a) == "paused_combat"
    assert [a.tooltip_reads(i) for i in (100, 101, 102)] == reads
    combat(a, False)
    a.ironledger_walk_drain("item_tooltips")
    assert W(a)["count"] == 3 and state(a) == "done"


def test_pause_and_combat_ticks_do_not_advance_the_not_loaded_clock():
    """[RED] D2/0376 D3: only running, out-of-combat steps count toward NOT_LOADED_TICKS
    (25): after 25 such steps the unanswered id is still waiting, on the 26th it is skipped."""
    a = cw(ids=(100,))
    stage(a, 100, cached=False)
    click(a, "Start")
    flush(a, 10)
    a.pause_walk()
    assert state(a) == "paused"
    flush(a, 50)
    a.pause_walk()
    assert state(a) == "running"
    combat(a, True)
    flush(a, 50)
    combat(a, False)
    flush(a, 15)
    assert not (walk(a) or {}).get("skipped")
    assert state(a) == "running"
    flush(a)
    assert W(a)["skipped"] == {100: "not_loaded"}
    assert state(a) == "done"
    assert (R(a)["total"], R(a)["stored"]) == (1, 0)


def test_active_seconds_exclude_pause_and_combat_and_equal_the_receipt():
    """[RED] D2/D5: the walk's elapsed time counts only time actually walking, and the receipt
    records the same figure."""
    a = cw(ids=(100,))
    stage(a, 100, cached=False)
    a.set_time(1000)
    click(a, "Start")
    a.set_time(1002)
    flush(a)
    a.pause_walk()
    a.set_time(1502)
    flush(a)
    a.pause_walk()
    combat(a, True)
    a.set_time(2002)
    flush(a)
    combat(a, False)
    stage(a, 100)
    a.set_time(2004)
    a.ironledger_walk_drain("item_tooltips")
    secs = R(a)["seconds"]
    assert 0 < secs < 20
    assert abs(a.ironledger_walk_view("item_tooltips")["elapsed"] - secs) < 0.01


def test_one_walk_at_a_time_item_walk_refuses_a_native_start_and_leaves_no_residue():
    """[RED] D2: while the item walk runs, a native kind cannot start (button or call), and the
    refusal writes nothing."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i, cached=False)
    a.lua.execute("""
        Constants.LegacyConsts = { LEGACY_TREE_PROFESSIONS_ID = 1187,
            LEGACY_TREE_ADVENTURE_ID = 1188, LEGACY_TREE_PROGRESSION_ID = 1189,
            LEGACY_POINTS_TRAIT_CURRENCY_ID = 4225 }
        MOCK_SET_LEGACY_CATEGORIES({ { id = 1, name = "Legacy", parent = 0 } })
        MOCK_SET_LEGACY_CHALLENGES(1, { { id = 77, name = "Slay", description = "d", icon = 5,
            points = 10, criteria = {} } })""")
    refresh(a)
    click(a, "Start")
    assert state(a) == "running"
    click(a, "Start", "legacy_challenges")
    a.g.Ironledger_Walk.startKind("legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "idle"
    assert enabled(a, "Start", "legacy_challenges") is False
    assert a.ironledger_walk_walk("legacy_challenges") is None
    assert state(a) == "running"


def test_one_walk_at_a_time_a_running_native_walk_refuses_the_item_start():
    """[RED] D2: the reverse direction: a running native walk blocks the item walk and a
    refused start writes no header, no strings and issues no request."""
    a = cw()
    for i in (100, 101, 102):
        stage(a, i)
    a.lua.execute("""
        Constants.LegacyConsts = { LEGACY_TREE_PROFESSIONS_ID = 1187,
            LEGACY_TREE_ADVENTURE_ID = 1188, LEGACY_TREE_PROGRESSION_ID = 1189,
            LEGACY_POINTS_TRAIT_CURRENCY_ID = 4225 }
        MOCK_SET_LEGACY_CATEGORIES({ { id = 1, name = "Legacy", parent = 0 } })
        local rows = {} for i = 1, 100 do rows[i] = { id = 1000 + i, name = 'C' .. i,
            description = 'd', icon = 1, points = 1 } end
        MOCK_SET_LEGACY_CHALLENGES(1, rows)""")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "running"
    a.g.Ironledger_Walk.startKind("item_tooltips")
    assert enabled(a, "Start") is False
    assert walk(a) is None
    assert a.item_load_requests() == []
    assert state(a) == "idle"
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "running"


def test_the_view_keeps_the_six_skip_counts_and_the_read_progress():
    """[GUARD] D2: the window's counts for the item row survive the move: per reason skips,
    total, finished, remaining, captured."""
    a = cw()
    stage(a, 100)
    stage(a, 101, cached=False)
    a.set_item_data_cached(102, True)
    a.set_tooltip_sequence(102, [[line("R%d" % i)] for i in range(1, 61)])   # never stable
    click(a, "Start")
    flush(a)
    a.item_data_load_result(101, False)
    a.ironledger_walk_drain("item_tooltips")
    vm = a.ironledger_walk_view("item_tooltips")
    assert vm["skipped"] == {"placeholder": 0, "spell": 0, "unstable": 1, "no_tooltip": 0,
                             "not_found": 1, "not_loaded": 0}
    assert (vm["total"], vm["finished"], vm["remaining"], vm["captured"]) == (3, 3, 0, 1)
    refresh(a)
    text = ui_text(a, "skipsText")
    assert "Never stable" in text and "Not on this server" in text
    for t in all_texts(a):
        assert "—" not in t and "ADR " not in t, t


# ══════════════════════════════════════════════════════════════════════════════
# Newest build only, resume, tolerance (D3, D4)
# ══════════════════════════════════════════════════════════════════════════════
def test_a_new_build_walk_replaces_the_old_record_including_skips_and_strings():
    """[RED] D3/D4: a Start on a new build replaces data, skipped and strings wholesale."""
    a = cw(ids=(100,), saved_vars=saved_item_walk(
        build="1.60.1.60000", data={900: {"name": "Old"}}, skipped={998: "unstable"},
        strings={"values": {"OLD_ONLY": "x"}, "missing": {1: "OLD_ONLY"}}))
    stage(a, 100)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    w = W(a)
    assert w["build"] == FULL
    assert sorted(w["data"]) == [100]
    assert not w.get("skipped")
    assert "OLD_ONLY" not in ((w.get("strings") or {}).get("values") or {})
    assert "OLD_ONLY" not in (a.item_tooltip_strings(BUILD) or {}).get("missing", [])


def test_a_same_build_start_resumes_and_never_rereads_a_stored_id():
    """[RED] D3: the resume check runs against the walk's own data on the same build; a
    stored id is neither requested nor read again and the record keeps it."""
    a = cw(ids=(100, 101), saved_vars=saved_item_walk(
        data={100: {"lines": {1: {"left": "Kept"}}}}))
    stage(a, 100)
    stage(a, 101)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert a.tooltip_reads(100) == 0
    assert a.item_load_requests() == [101]
    w = W(a)
    assert w["data"][100]["lines"] == {1: {"left": "Kept"}}
    assert w["data"][101]["lines"] == {1: {"left": "Item 101"}}
    assert w["count"] == 2


@pytest.mark.parametrize("saved", [
    {"Ironledger_WalkDB": {"receipts": {"item_tooltips": {
        "build": FULL, "shape": 2, "total": 2, "stored": 2, "finishedAt": 1, "seconds": 1}}}},
    {"Ironledger_WalkDB": {"walks": {}, "receipts": {"item_tooltips": {
        "build": FULL, "shape": 2, "total": 2, "stored": 2, "finishedAt": 1, "seconds": 1}}}},
    {"Ironledger_WalkDB": {"walks": {"item_tooltips": {"build": FULL, "shape": 2, "count": 0}}}},
    {"Ironledger_WalkDB": {"walks": {"item_tooltips": {}}}},
], ids=["no-walks-key", "empty-walks", "header-only", "empty-record"])
def test_a_walk_record_pruned_by_ingest_is_rebuilt_and_walked_whole(saved):
    """[RED] D3/D12: whatever an ingest prune leaves behind, the next Start rebuilds the whole
    record and walks the whole list."""
    a = cw(ids=(100, 101), saved_vars=saved)
    stage(a, 100)
    stage(a, 101)
    a.set_time(8000)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert a.error_handler_calls() == []
    w = W(a)
    assert sorted(w.get("data") or {}) == [100, 101]
    assert not w.get("skipped")
    assert "values" in (w.get("strings") or {})
    assert R(a)["finishedAt"] == 8000


@pytest.mark.parametrize("saved", [
    {"Ironledger_WalkDB": {"walks": {"item_tooltips": "x"}, "receipts": {"item_tooltips": 5}}},
    {"Ironledger_WalkDB": {"walks": {"item_tooltips": {
        "build": FULL, "shape": 2, "data": "junk", "count": "many"}}}},
], ids=["scalars", "junk-fields"])
def test_garbage_in_the_saved_item_sections_neither_crashes_boot_nor_the_next_run(saved):
    """[RED] A malformed saved walk or receipt reads as no data and the next run builds a
    clean record (red today because the run still writes Ironledger_CaptureDB)."""
    a = cw(ids=(100,), saved_vars=saved)
    refresh(a)
    assert a.error_handler_calls() == []
    assert a.ironledger_walk_view("item_tooltips")["alreadyStored"] == 0
    stage(a, 100)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [100]
    assert a.error_handler_calls() == []


def test_a_reload_mid_walk_leaves_a_stopped_partial_walk_and_the_next_start_resumes():
    """[RED] D3/D5: a /reload drops the running walk but not Ironledger_WalkDB: the partial data
    stays, no receipt is written, and a new Start reads only the rest (the library's request
    set having reset with the session)."""
    a = cwo(ids=(100, 101))
    stage(a, 100)
    stage(a, 101, cached=False)
    a.login()
    click(a, "Start")
    flush(a, 4)
    assert 100 in W(a)["data"]
    a.reload()
    a.login()
    assert state(a) == "stopped"
    assert receipt(a) is None
    reads_100 = a.tooltip_reads(100)
    flush(a, 3)
    assert a.tooltip_reads(101) == 0
    click(a, "Start")
    stage(a, 101)
    a.ironledger_walk_drain("item_tooltips")
    assert a.tooltip_reads(100) == reads_100
    assert sorted(W(a)["data"]) == [100, 101]
    assert a.item_load_requests().count(101) == 2
    assert R(a)["total"] >= 1


def test_stop_then_start_in_one_session_does_not_request_an_item_twice():
    """[GUARD] 0381 D2: the library's request set is per session and shared: Stop then Start
    never re-requests a pending id."""
    a = cw(ids=(100, 101))
    stage(a, 100)
    stage(a, 101, cached=False)
    click(a, "Start")
    flush(a, 3)
    click(a, "Stop")
    click(a, "Start")
    flush(a, 3)
    assert a.item_load_requests().count(101) == 1
    assert a.item_load_requests().count(100) == 1


# ══════════════════════════════════════════════════════════════════════════════
# Ironledger_Walk's ADDON_LOADED is its own (D2, issue #72)
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_walks_addon_loaded_waits_for_its_own_name():
    """[RED] D2: without the toc dependency another addon's ADDON_LOADED may arrive first; the
    SavedVariables repair and defaults must wait for Ironledger_Walk's own."""
    a = load_addon(client="forever", ironledger_walk_only=True, defer_addon_loaded=True,
                   saved_vars={"Ironledger_WalkDB": {"walks": {"recipes": {
                       "build": "x", "data": {}}}}})
    a.fire_addon_loaded("Blizzard_SomethingElse")
    db = a.ironledger_walk_db()
    assert "recipes" in db["walks"]
    assert "minimapAngle" not in db
    a.fire_addon_loaded("Ironledger_Walk")
    db = a.ironledger_walk_db()
    assert "recipes" not in db["walks"]
    assert db["minimapAngle"] == 225


# ══════════════════════════════════════════════════════════════════════════════
# The held-item link queue stays Ironledger_Capture's (D10)
# ══════════════════════════════════════════════════════════════════════════════
def test_a_held_link_stays_in_linktooltips_and_the_walk_stays_out_of_it():
    """[RED] D10: the bag link lands in Ironledger_CaptureDB.linkTooltips through the same
    library instance; the walk record holds only its catalog ids, never the link."""
    a = cw(ids=(100,))
    stage(a, 100)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Quarterstaff")])
    a.login()
    click(a, "Start")
    flush(a, 4)
    assert a.link_tooltips(BUILD) == {ISTR: {1: {"left": "Quarterstaff"}}}
    assert sorted(W(a)["data"]) == [100]
    assert "itemTooltips" not in a.db()
    assert a.lib() is not None


def test_link_activity_records_no_skips_and_no_strings_and_leaves_the_walk_skips_clean():
    """[RED] D10: a held link that never completes is simply not stored; nothing lands in
    the retired sections and the walk's `skipped` is untouched by it."""
    a = cw(ids=(100,))
    stage(a, 100)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, None)
    a.login()
    click(a, "Start")
    flush(a, 30)
    assert "itemTooltipSkipped" not in a.db()
    assert "itemTooltipStrings" not in a.db()
    assert a.link_tooltips() is None
    assert not (walk(a) or {}).get("skipped")
    assert a.link_reads(ISTR) <= 25


@pytest.mark.parametrize("first", ["link", "walk"])
@pytest.mark.parametrize("order", ["ct_then_cw", "cw_then_ct"])
def test_the_walk_and_the_link_queue_request_a_shared_item_once(order, first):
    """[GUARD for ct_then_cw, RED for cw_then_ct] 0381 D2/D10: one library instance serves
    both addons, so an item the walk lists and a held link names is requested once per
    session, whichever asks first and in either load order. (Red today in the cw_then_ct
    order only because Ironledger_Walk loaded first has no item kind of its own yet.)"""
    files = (addon_files_from_toc() + ironledger_walk_files_from_toc() if order == "ct_then_cw"
             else ironledger_walk_files_from_toc() + addon_files_from_toc())
    a = load_addon(client="forever", item_list=[4566], addon_path=files)
    stage(a, 4566, "Staff", cached=False)
    a.set_link_tooltip_data(LINK, [line("Staff")])
    if first == "link":
        a.put_in_bag_link(0, 1, 4566, LINK)
        a.login()
        flush(a)
        click(a, "Start")
    else:
        a.login()
        click(a, "Start")
        flush(a)
        a.put_in_bag_link(0, 1, 4566, LINK)
        a.bag_update()
    flush(a, 3)
    assert a.item_load_requests().count(4566) == 1
    assert a.error_handler_calls() == []


def test_a_walk_tooltip_and_a_link_tooltip_for_one_item_are_stored_apart():
    """[RED] D1/D10: the plain tooltip (by id) lands in the walk record, the held link's
    tooltip in Ironledger_CaptureDB.linkTooltips; neither contaminates the other."""
    a = cw(ids=(4566,))
    stage(a, 4566, "Plain")
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_link_tooltip_data(LINK, [line("Enchanted")])
    a.login()
    click(a, "Start")
    flush(a, 4)
    assert W(a)["data"][4566]["lines"] == {1: {"left": "Plain"}}
    assert a.link_tooltips(BUILD) == {ISTR: {1: {"left": "Enchanted"}}}
    assert "itemTooltips" not in a.db()


@pytest.mark.parametrize("order", ["ct_then_cw", "cw_then_ct"])
def test_one_refusal_ends_a_walk_item_and_a_link_awaiting_the_same_product(order):
    """[RED] D2/D10: two ITEM_DATA_LOAD_RESULT handlers (Ironledger_Walk's and Ironledger_Capture's)
    both see one refusal in either load order; the walk records not_found and finishes, the
    link awaiting the same product ends unstored and unread."""
    files = (addon_files_from_toc() + ironledger_walk_files_from_toc() if order == "ct_then_cw"
             else ironledger_walk_files_from_toc() + addon_files_from_toc())
    a = load_addon(client="forever", item_list=[9000, 100], addon_path=files,
                   start_walk=True)
    stage(a, 9000, cached=False)
    stage(a, 100)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Plans"), nested(9000)])
    a.login()
    flush(a, 2)
    a.item_data_load_result(9000, False)
    flush(a, 3)
    reads = a.link_reads(ISTR)
    flush(a, 3)
    assert W(a)["skipped"][9000] == "not_found"
    assert not (a.link_tooltips() or {})
    assert a.link_reads(ISTR) == reads
    assert state(a) == "done" and 100 in W(a)["data"]
    assert a.error_handler_calls() == []


def test_ironledger_capture_alone_still_ends_a_link_on_a_refused_product_and_writes_no_walk_sections():
    """[RED] D10: with Ironledger_Walk absent, Ironledger_Capture's own handler still finishes a link
    whose product is refused, and it has no walk API and no retired sections."""
    a = load_addon(client="forever")
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_item_data_cached(9000, False)
    a.set_link_tooltip_data(LINK, [line("Plans"), nested(9000)])
    a.login()
    flush(a, 2)
    a.item_data_load_result(9000, False)
    flush(a, 3)
    reads = a.link_reads(ISTR)
    flush(a, 3)
    assert a.link_reads(ISTR) == reads
    assert a.link_tooltips() is None
    assert a.g.Ironledger_WalkAPI is None
    for gone in ("itemTooltips", "itemTooltipSkipped", "itemTooltipStrings"):
        assert gone not in a.db()
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# legacy_trees: mapped lines, shape 2 (D8)
# ══════════════════════════════════════════════════════════════════════════════
TREES = """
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
"""


def trees(a, entry_answer):
    """Stage the one-node tree; `entry_answer` is a Lua function body `(e, r)`."""
    a.lua.execute(TREES)
    a.lua.execute("C_TooltipInfo.GetTraitEntry = function(e, r) %s end" % entry_answer)
    refresh(a)


def run_trees(a):
    click(a, "Start", "legacy_trees")
    a.ironledger_walk_drain("legacy_trees")
    return a.ironledger_walk_walk("legacy_trees")


def test_legacy_trees_texts_are_the_librarys_mapped_lines_at_every_rank():
    """[RED] D8: each rank's text is `lib.buildTooltipLines` output (`left`, `right`, hex
    colours), never the raw client line; ranks 0..max are three entries."""
    a = cw()
    trees(a, "return { lines = { { leftText = 'entry' .. e .. 'rank' .. r, rightText = 'R', "
             "leftColor = { r = 1, g = 0, b = 0 } } } }")
    w = run_trees(a)
    texts = w["data"]["entry:20"]["texts"]
    assert texts == {i + 1: {1: {"left": "entry20rank%d" % i, "right": "R", "leftColor": "ff0000"}}
                     for i in range(3)}
    assert w["shape"] == 2
    assert w["data"]["node:10"]["nodeId"] == 10 and w["data"]["node:10"]["treeId"] == 1187


def test_legacy_trees_a_secret_empty_or_missing_rank_is_a_hole_and_the_rest_is_kept():
    """[RED] D8/0332: a rank whose answer is secret, empty or without lines stores nothing for
    that rank; its neighbours and the walk are unaffected."""
    for answer in (
        "if r == 0 then return { lines = { { leftText = 'A' } } } end "
        "if r == 1 then return { lines = { { leftText = MOCK.SECRET_VALUE } } } end "
        "return { lines = {} }",
        "if r == 0 then return { lines = { { leftText = 'A' } } } end return nil",
    ):
        a = cw()
        trees(a, answer)
        w = run_trees(a)
        assert w["data"]["entry:20"]["texts"] == {1: {1: {"left": "A"}}}, answer
        assert w["count"] == 2
        assert receipt_of(a, "legacy_trees")["total"] == 2
        assert a.error_handler_calls() == []


def receipt_of(a, kind):
    return a.ironledger_walk_receipt(kind)


def test_legacy_trees_an_entry_with_no_definition_still_stores_what_it_has():
    """[GUARD] D8: an entry the client has no definition for stores its node-level facts with
    holes for the texts it could not read, and the walk finishes."""
    a = cw()
    trees(a, "return nil")
    a.lua.execute("C_Traits.GetEntryInfo = function(cfg, e) return nil end")
    w = run_trees(a)
    entry = w["data"]["entry:20"]
    assert entry["nodeId"] == 10
    assert not entry.get("texts")
    assert a.error_handler_calls() == []


def test_a_shape_one_trees_receipt_is_out_of_date_and_the_new_run_stores_shape_two():
    """[RED] D3/D6: the trees kind is shape 2, so a shape-1 receipt on this build reads Out of
    date (and is listed at login); a new run replaces the old raw-shape record."""
    a = cw(saved_vars={"Ironledger_WalkDB": {
        "receipts": {"legacy_trees": {"build": FULL, "shape": 1, "total": 2, "stored": 2,
                                      "finishedAt": 1000, "seconds": 9}},
        "walks": {"legacy_trees": {"build": FULL, "shape": 1, "count": 2, "data": {
            "entry:20": {"texts": {1: {1: {"leftText": "raw"}}}}}}}}})
    trees(a, "return { lines = { { leftText = 'new' } } }")
    vm = a.ironledger_walk_view("legacy_trees")
    assert vm["fresh"] == "out_of_date"
    assert state_line(a, "legacy_trees").endswith("Out of date: new build|r")
    a.fire("PLAYER_ENTERING_WORLD")
    a.flush_timers()
    assert any("not current for this build" in p and "Legacy trees and node text" in p
               for p in a.print_calls() if "Ironledger Walk" in p)
    w = run_trees(a)
    assert w["shape"] == 2
    assert w["data"]["entry:20"]["texts"][1] == {1: {"left": "new"}}
    assert receipt_of(a, "legacy_trees")["shape"] == 2
    assert a.ironledger_walk_view("legacy_trees")["fresh"] == "current"


# ══════════════════════════════════════════════════════════════════════════════
# legacy_challenges: category order, definitions only (D8)
# ══════════════════════════════════════════════════════════════════════════════
def test_legacy_challenges_records_each_categorys_position_as_order():
    """[RED] D8: `order` is the category's position in GetCategoryList (not its id), and the
    kind is shape 2; ADR 0395 made it 3 (each challenge's map)."""
    a = cw()
    a.set_legacy_constants()
    a.set_legacy_categories([{"id": 11, "name": "Explorer", "parent": 1},
                             {"id": 1, "name": "Legacy", "parent": 0}])
    a.set_legacy_challenges(11, [])
    a.set_legacy_challenges(1, [])
    refresh(a)
    click(a, "Start", "legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    w = a.ironledger_walk_walk("legacy_challenges")
    assert w["shape"] == 3
    assert w["data"]["category:11"] == {"name": "Explorer", "parent": 1, "order": 1}
    assert w["data"]["category:1"] == {"name": "Legacy", "parent": 0, "order": 2}


def test_legacy_challenges_store_definitions_only_even_when_the_client_reports_progress():
    """[GUARD] D8: a completed challenge's walk record carries its definition (name,
    description, icon, points, category, index, criteria text and required) and none of the
    account's progress."""
    a = cw()
    a.set_legacy_constants()
    a.set_legacy_categories([{"id": 1, "name": "Legacy", "parent": 0}])
    a.set_legacy_challenges(1, [{"id": 77, "name": "Slay", "description": "Kill it", "icon": 5,
                                 "points": 10, "completed": True, "month": 3, "day": 4,
                                 "year": 26, "was_earned_by_me": True,
                                 "criteria": [{"text": "boar", "completed": True,
                                               "quantity": 3, "required": 3}]}])
    refresh(a)
    click(a, "Start", "legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    ch = a.ironledger_walk_walk("legacy_challenges")["data"]["challenge:77"]
    assert ch["name"] == "Slay" and ch["description"] == "Kill it"
    assert (ch["category"], ch["index"], ch["icon"], ch["points"]) == (1, 1, 5, 10)
    assert ch["criteria"][1]["text"] == "boar" and ch["criteria"][1]["required"] == 3
    for progress in ("completed", "month", "day", "year", "wasEarnedByMe"):
        assert progress not in ch, progress
    assert "completed" not in ch["criteria"][1] and "quantity" not in ch["criteria"][1]


def test_legacy_challenges_a_failed_points_read_omits_points_and_a_nil_row_is_skipped():
    """[RED] D8/0375 D5: a per-challenge points failure omits `points` (never 0), an
    unreadable index is skipped, and the neighbours are stored."""
    a = cw()
    a.set_legacy_constants()
    a.set_legacy_categories([{"id": 1, "name": "Legacy", "parent": 0}])
    a.set_legacy_challenges(1, [
        {"id": 77, "name": "Broken points", "points": "error", "criteria": []},
        {"id": 78, "name": "Unreadable", "points": 1, "criteria": [], "unreadable": True},
        {"id": 79, "name": "Fine", "points": 3, "criteria": []}])
    refresh(a)
    click(a, "Start", "legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    w = a.ironledger_walk_walk("legacy_challenges")
    assert set(w["data"]) == {"category:1", "challenge:77", "challenge:79"}
    assert "points" not in w["data"]["challenge:77"]
    assert w["data"]["challenge:79"]["points"] == 3
    assert w["shape"] == 3   # ADR 0395 D7


def test_the_challenge_ids_the_walk_enumerates_are_the_ids_ironledger_capture_keeps_progress_for():
    """[GUARD] D14.3/CLAUDE.md "identity is by id": the definitions walk and Ironledger_Capture's
    progress capture agree on the challenge ids."""
    a = cw()
    a.set_legacy_constants()
    a.set_legacy_categories([{"id": 1, "name": "Legacy", "parent": 0}])
    a.set_legacy_challenges(1, [
        {"id": 77, "name": "Slay", "description": "Kill it", "icon": 5, "points": 10,
         "criteria": [{"text": "boar", "required": 3, "quantity": 1}]},
        {"id": 78, "name": "Dig", "description": "d", "icon": 6, "points": 5, "completed": True,
         "month": 1, "day": 2, "year": 26}])
    a.login()
    click(a, "Start", "legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    walked = {int(k.split(":")[1]) for k in a.ironledger_walk_walk("legacy_challenges")["data"]
              if k.startswith("challenge:")}
    assert walked == set(a.legacy_challenges()["challenges"]) == {77, 78}


# ══════════════════════════════════════════════════════════════════════════════
# The emitted SavedVariables round-trip through the real parser (D12)
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_walkdb_round_trips_through_the_real_parser(tmp_path):
    """[RED] D12: Ironledger_Walk.lua parses back through the shared parser to the structure the
    ingest reads: the item walk (data, skipped, strings), its receipt, and a legacy_trees
    entry with a hole."""
    from ironledger.ingest.capture.savedvars import parse_root

    a = cw(ids=(100, 101))
    stage(a, 100, "Item 100")
    stage(a, 101, cached=False)
    click(a, "Start")
    flush(a)
    a.item_data_load_result(101, False)
    a.ironledger_walk_drain("item_tooltips")
    trees(a, "if r == 0 then return { lines = { { leftText = 'A' } } } end "
             "if r == 1 then return { lines = { { leftText = MOCK.SECRET_VALUE } } } end "
             "return { lines = { { leftText = 'C' } } }")
    run_trees(a)
    path = tmp_path / "Ironledger_Walk.lua"
    path.write_text(a.ironledger_walk_saved_variables_text(), encoding="latin-1")
    root = parse_root(path)
    assert "item_tooltips" in root.get("walks", {}), "Ironledger_Walk.lua holds no item walk"
    item = root["walks"]["item_tooltips"]
    assert item["build"] == FULL
    assert item["data"][100]["lines"][1] == {"left": "Item 100"}
    assert item["skipped"][101] == "not_found"
    assert item["strings"]["values"]["ITEM_SPELL_TRIGGER_ONUSE"] == "Use:"
    assert root["receipts"]["item_tooltips"]["total"] == 2
    texts = root["walks"]["legacy_trees"]["data"]["entry:20"]["texts"]
    assert texts[1][1] == {"left": "A"} and texts[3][1] == {"left": "C"}
    assert 2 not in texts
