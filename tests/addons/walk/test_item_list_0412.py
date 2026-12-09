"""Host-side specs for ADR 0412 (the item tooltip walk reads the finished item list), the ADDON
half: D1 (the walk's list is the finished Item list walk, else unavailable), D2 (nothing reads
the retired generated list) and D3 (each stored item carries four facts, shape 2). Authored by
red-phase (ADR 0139) from the synthesized plan (`0412_red_plan.md`).

Drives the REAL Ironledger_Walk through `tests/wow_addon_harness.py`. Ratified interface pinned here:

  * the list is the ascending positive-integer keys of `Ironledger_WalkDB.walks.item_list.data`,
    ready only when `receipts.item_list` AND `walks.item_list` are both on the running
    "<version>.<build>" at the Item list kind's shape (1) and the record holds at least one id
    (`count` is ignored); otherwise the kind is unavailable, state 'unavailable', Start a no-op,
    its row reading `Run the Item list walk first`;
  * `Ironledger_CaptureItemCatalog` is read by nothing;
  * a stored item is `{lines, name, quality, icon}` plus `itemLevel`, `reqLevel`, `stack`,
    `sellPrice` from `C_Item.GetItemInfo` returns 4, 5, 8 and 11; a returned number is stored,
    0 included; nil, a non-number, a secret or a raising call leaves the key out;
  * the walk, its record and its receipt are shape 2: a shape-1 receipt reads Out of date and a
    shape-1 record is walked again, never resumed.

Harness additions (`tests/wow_addon_harness.py`): `load_addon(item_list=, item_list_receipt=)`
(replacing `item_catalog=`), `Addon.set_item_list`, `Addon.set_item_facts`,
`Addon.set_item_facts_error`.

Tags: [RED] fails today because the feature is missing; [GUARD] already holds and must stay true.
"""
from __future__ import annotations

import copy

import pytest

from tests.wow_addon_harness import Addon, load_addon

BUILD = "69913"
FULL = "1.60.1.69913"
OTHER_VERSION_SAME_BUILD = "1.60.0.69913"
GATE = "Run the Item list walk first"
SEP = "  |  "


# ── helpers ──────────────────────────────────────────────────────────────────────
def cwo(ids=(100, 101, 102), **kw):
    """Ironledger_Walk ALONE with a finished Item list walk (`ids=None`: none staged)."""
    return load_addon(client="forever", item_list=list(ids) if ids is not None else None,
                      ironledger_walk_only=True, **kw)


def stage(a, item_id, text=None, cached=True):
    a.set_item_data_cached(item_id, cached)
    a.set_tooltip_data(item_id, [{"leftText": text or "Item %d" % item_id}])


def click(a, which, kind="item_tooltips"):
    b = a.g["Ironledger_Walk%s_%s" % (which, kind)]
    assert b is not None, "Ironledger_Walk has no %s button for the %s row" % (which, kind)
    b.Click(b)


def enabled(a, which, kind="item_tooltips"):
    b = a.g["Ironledger_Walk%s_%s" % (which, kind)]
    return bool(b.IsEnabled(b))


def refresh(a):
    a.g.Ironledger_Walk.Refresh()


def state_line(a, kind="item_tooltips"):
    refresh(a)
    fs = a.g.Ironledger_Walk.ui[kind]["stateText"]
    return fs.GetText(fs)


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
    w = walk(a)
    assert w is not None, "Ironledger_WalkDB.walks.item_tooltips was never written"
    return w


def R(a):
    r = receipt(a)
    assert r is not None, "Ironledger_WalkDB.receipts.item_tooltips was never written"
    return r


def view(a):
    return a.ironledger_walk_view("item_tooltips")


def listed(walk_build=FULL, walk_shape=1, receipt_build=FULL, receipt_shape=1, data=None,
           receipt=True, count=None):
    """A `saved_vars` dict holding a (possibly stale or partial) Item list walk."""
    data = {100: {"classId": 0}, 101: {"classId": 0}} if data is None else data
    db = {"walks": {"item_list": {"build": walk_build, "shape": walk_shape,
                                  "count": len(data) if count is None else count,
                                  "data": data}}}
    if receipt:
        db["receipts"] = {"item_list": {"build": receipt_build, "shape": receipt_shape,
                                        "total": 2, "stored": 2, "finishedAt": 1, "seconds": 1}}
    return {"Ironledger_WalkDB": db}


def assert_unavailable_and_inert(a, why=""):
    """The unavailable reading, and a Start that leaves no residue at all."""
    v = view(a)
    assert (v["available"], v["state"], v["canStart"]) == (False, "unavailable", False), why
    assert v["fresh"] == "unavailable", why
    assert v["stateText"] == GATE, why
    assert state_line(a) == GATE, why
    assert enabled(a, "Start") is False, why
    a.g.Ironledger_Walk.startKind("item_tooltips")
    click(a, "Start")
    for _ in range(3):
        a.flush_tickers()
    assert walk(a) is None and receipt(a) is None, why
    assert a.item_load_requests() == [], why
    assert a.error_handler_calls() == [], why


# ══════════════════════════════════════════════════════════════════════════════
# D1: the list is the finished Item list walk, else the row says so
# ══════════════════════════════════════════════════════════════════════════════
def test_no_item_list_walk_at_all_leaves_the_tooltip_walk_unavailable_and_inert():
    """[RED] D1: a fresh install (no Ironledger_WalkDB walk, no receipt) reads `Run the Item list
    walk first`, cannot start, and a Start leaves no walk header, receipt or request."""
    a = cwo(ids=None)
    stage(a, 100)
    a.login()
    assert_unavailable_and_inert(a)
    assert a.tooltip_reads(100) == 0


def test_item_list_data_without_a_receipt_is_a_partial_list_and_is_never_walked():
    """[RED] D1: a stopped or half-done Item list walk (data on this build, no receipt) never
    feeds the tooltip walk."""
    a = cwo(ids=(100, 101, 102), item_list_receipt=None)
    for i in (100, 101, 102):
        stage(a, i)
    assert_unavailable_and_inert(a)
    assert a.tooltip_reads(100) == 0


@pytest.mark.parametrize("kw", [
    dict(item_list_receipt="old_build"),
    dict(item_list_receipt="old_shape"),
], ids=["receipt-for-another-build", "receipt-at-another-shape"])
def test_a_receipt_for_another_build_or_shape_leaves_the_walk_unavailable(kw):
    """[RED] D1: the receipt must be on the RUNNING build at the Item list shape."""
    a = cwo(ids=(100, 101), **kw)
    assert_unavailable_and_inert(a, str(kw))


@pytest.mark.parametrize("saved", [
    listed(receipt_build="1.60.1.60000", walk_build="1.60.1.60000"),
    listed(receipt_build="1.60.1.99999", walk_build="1.60.1.99999"),
    listed(receipt_build=OTHER_VERSION_SAME_BUILD, walk_build=OTHER_VERSION_SAME_BUILD),
    listed(walk_build="1.60.1.60000"),
    listed(receipt_build="1.60.1.60000"),
    listed(receipt_shape=2),
    listed(receipt_shape=0),
    listed(walk_shape=2),
    listed(walk_shape=0),
], ids=["old-build", "newer-build", "same-build-other-version", "record-on-another-build",
        "receipt-on-another-build", "receipt-shape-2", "receipt-shape-0", "record-shape-2",
        "record-shape-0"])
def test_the_receipt_and_the_record_must_both_be_on_the_running_build_at_the_list_shape(saved):
    """[RED] D1: the whole `<version>.<build>` string and the shape are compared on BOTH the
    receipt and the record; any disagreement reads as not finished."""
    a = cwo(ids=None, saved_vars=saved)
    assert_unavailable_and_inert(a)


@pytest.mark.parametrize("saved", [
    {"Ironledger_WalkDB": {"receipts": listed()["Ironledger_WalkDB"]["receipts"]}},
    listed(data={}),
    listed(data={}, count=5),
    listed(data={"abc": {}, "x1": {}, 0: {}, -5: {}, 1.5: {}}),
    {"Ironledger_WalkDB": {"receipts": listed()["Ironledger_WalkDB"]["receipts"],
                       "walks": {"item_list": {"build": FULL, "shape": 1, "count": 2,
                                               "data": "junk"}}}},
], ids=["receipt-only", "empty-data", "count-lies", "only-junk-keys", "data-not-a-table"])
def test_a_current_receipt_over_no_usable_ids_is_unavailable_never_a_zero_read_walk(saved):
    """[RED] D1: the ids come from the data keys (not the receipt or `count`); with none the
    walk is unavailable and a Start writes no walk and no receipt."""
    a = cwo(ids=None, saved_vars=saved)
    assert_unavailable_and_inert(a)


def test_the_gate_text_obeys_the_house_copy_rules():
    """[RED] D1: the new row text carries no em dash and no internal doc reference."""
    a = cwo(ids=None)
    refresh(a)
    texts = all_texts(a)
    assert any(GATE in t for t in texts), texts
    assert not [t for t in texts if "—" in t or "ADR " in t]


def test_a_finished_item_list_makes_the_walk_available_and_walks_exactly_its_ids():
    """[RED] D1: ids come from `walks.item_list.data`; an id staged with a tooltip but not in the
    list is never requested; the receipt counts the list; the Item list walk is left as it was."""
    a = cwo(ids=(100, 101, 102))
    for i in (100, 101, 102, 200):
        stage(a, i)
    a.login()
    v = view(a)
    assert v["available"] is True and v["state"] == "idle" and v["canStart"] is True
    before_walk = copy.deepcopy(a.ironledger_walk_walk("item_list"))
    before_receipt = copy.deepcopy(a.ironledger_walk_receipt("item_list"))
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [100, 101, 102]
    assert a.tooltip_reads(200) == 0 and 200 not in a.item_load_requests()
    assert (R(a)["total"], R(a)["stored"]) == (3, 3)
    assert a.ironledger_walk_walk("item_list") == before_walk
    assert a.ironledger_walk_receipt("item_list") == before_receipt


def test_the_walk_reads_the_ids_in_ascending_order():
    """[RED] D1: the ids are walked in ascending order whatever order the file stores them."""
    a = cwo(ids=(100000, 7, 300, 42))
    for i in (100000, 7, 300, 42):
        stage(a, i)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert a.item_load_requests() == [7, 42, 300, 100000]
    assert (R(a)["total"], R(a)["stored"]) == (4, 4)


def test_only_positive_integer_keys_of_the_list_are_walked():
    """[RED] D1: junk keys (strings, zero, negatives, fractions) are skipped; the values are
    irrelevant; nothing raises."""
    data = {100: {}, 205: True, "abc": {}, 0: {}, -5: {}, 3.5: {}, 7: {"classId": 2}}
    a = cwo(ids=None, saved_vars=listed(data=data))
    for i in (100, 205, 7):
        stage(a, i)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [7, 100, 205]
    assert (R(a)["total"], R(a)["stored"]) == (3, 3)
    assert sorted(a.item_load_requests()) == [7, 100, 205]
    assert a.error_handler_calls() == []
    assert view(a)["state"] == "done"


def test_a_ironledger_captureitemcatalog_global_is_read_by_nothing():
    """[RED] D1/D2: the retired generated list neither opens the gate nor changes the ids."""
    a = cwo(ids=None)
    a.lua.execute("Ironledger_CaptureItemCatalog = {['1.60.1'] = '900,901'}")
    for i in (900, 901):
        stage(a, i)
    assert_unavailable_and_inert(a)
    assert a.tooltip_reads(900) == 0
    b = cwo(ids=(100,))
    b.lua.execute("Ironledger_CaptureItemCatalog = {['1.60.1'] = '100,101,102'}")
    for i in (100, 101, 102):
        stage(b, i)
    click(b, "Start")
    b.ironledger_walk_drain("item_tooltips")
    assert sorted(W(b)["data"]) == [100]
    assert b.tooltip_reads(101) == 0 and b.tooltip_reads(102) == 0


def test_the_gate_follows_the_item_list_live_without_a_reload():
    """[RED] D1: the list is read live, not cached at load: unavailable, then startable the
    moment the finished list appears, then unavailable again when its receipt goes."""
    a = cwo(ids=None)
    assert view(a)["available"] is False
    a.set_item_list([100, 101])
    for i in (100, 101):
        stage(a, i)
    refresh(a)
    v = view(a)
    assert (v["available"], v["state"], v["canStart"]) == (True, "idle", True)
    assert state_line(a).endswith("Never walked|r")
    a.lua.execute("Ironledger_WalkDB.receipts.item_list = nil")
    refresh(a)
    assert view(a)["available"] is False
    a.set_item_list([100, 101])
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [100, 101]


def test_finishing_the_item_list_walk_in_the_session_opens_the_tooltip_walk():
    """[RED] D1: the real operator sequence. The tooltip row is unavailable (also while the
    Item list walk runs), becomes startable once the Item list receipt lands, and then walks
    the ids the Item list walk found."""
    a = load_addon(client="forever", ironledger_walk_only=True)
    a.lua.execute("C_Item.GetItemInfoInstant = function(i) "
                  "if i == 5 or i == 6 then return i, 'T', 'S', '', 1, 2, 3 end end")
    for i in (5, 6):
        stage(a, i)
    refresh(a)
    assert view(a)["available"] is False
    click(a, "Start", "item_list")
    assert view(a)["available"] is False and view(a)["canStart"] is False
    a.ironledger_walk_drain("item_list", limit=2000)
    assert sorted(a.ironledger_walk_walk("item_list")["data"]) == [5, 6]
    refresh(a)
    v = view(a)
    assert (v["available"], v["state"], v["canStart"]) == (True, "idle", True)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [5, 6]
    assert (R(a)["total"], R(a)["stored"], R(a)["shape"]) == (2, 2, 2)
    line = state_line(a)
    assert "Done" in line and "Current for this build" in line


def test_the_login_reminder_names_the_tooltip_walk_only_when_it_is_available():
    """[RED] D1: an unavailable kind stays out of the not-current reminder; once the Item list is
    finished the tooltip row is named."""
    a = cwo(ids=None)
    a.login()
    a.fire("PLAYER_ENTERING_WORLD")
    a.flush_timers()
    lines = [p for p in a.print_calls() if "not current for this build" in p]
    assert not [p for p in lines if "Item tooltips" in p]
    b = cwo(ids=(100,))
    b.login()
    b.fire("PLAYER_ENTERING_WORLD")
    b.flush_timers()
    lines = [p for p in b.print_calls() if "not current for this build" in p]
    assert [p for p in lines if "Item tooltips" in p], b.print_calls()


def test_a_tooltip_walk_leaves_the_item_list_walk_and_its_receipt_through_a_reload():
    """[RED] D1: the tooltip walk is a pure reader: the list and its receipt survive the walk and
    a /reload byte for byte, and the list still opens the walk afterwards."""
    a = cwo(ids=(100, 101))
    for i in (100, 101):
        stage(a, i)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    walk_before = copy.deepcopy(a.ironledger_walk_walk("item_list"))
    receipt_before = copy.deepcopy(a.ironledger_walk_receipt("item_list"))
    a.reload()
    a.login()
    assert a.ironledger_walk_walk("item_list") == walk_before
    assert a.ironledger_walk_receipt("item_list") == receipt_before
    v = view(a)
    assert v["available"] is True and v["state"] == "done" and v["fresh"] == "current"


def test_the_receipt_total_counts_the_listed_ids_and_a_refusal_still_counts():
    """[RED] D1/0382 D5: total is the number of listed ids; an unanswered id lowers `stored`, not
    `total`."""
    a = cwo(ids=(100, 101, 102))
    stage(a, 100)
    stage(a, 101, cached=False)
    a.set_item_data_cached(102, True)
    a.set_tooltip_data(102, None)
    click(a, "Start")
    for _ in range(3):
        a.ironledger_walk_tick()
    a.item_data_load_result(101, False)
    a.ironledger_walk_drain("item_tooltips")
    assert (R(a)["total"], R(a)["stored"]) == (3, 1)
    assert W(a)["skipped"] == {101: "not_found", 102: "no_tooltip"}


# ══════════════════════════════════════════════════════════════════════════════
# D3: the four facts, and shape 2
# ══════════════════════════════════════════════════════════════════════════════
def one_item(a, item_id=100, **facts):
    stage(a, item_id)
    a.set_item_meta(item_id, name="Wand", quality=2, icon=555)
    a.set_item_facts(item_id, **facts)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    return W(a)["data"][item_id]


def test_the_record_carries_the_four_facts_from_returns_4_5_8_and_11():
    """[RED] D3: item level, required level, stack and sell price land under `itemLevel`,
    `reqLevel`, `stack` and `sellPrice` beside the existing fields; the decoy returns (rarity
    55, texture 77, class 66) are not read."""
    a = cwo(ids=(100,))
    rec = one_item(a, item_level=15, min_level=10, stack=20, sell_price=1234)
    assert rec == {"name": "Wand", "quality": 2, "icon": 555, "lines": {1: {"left": "Item 100"}},
                   "itemLevel": 15, "reqLevel": 10, "stack": 20, "sellPrice": 1234}


@pytest.mark.parametrize("omit,key", [("item_level", "itemLevel"), ("min_level", "reqLevel"),
                                     ("stack", "stack"), ("sell_price", "sellPrice")])
def test_a_fact_the_call_does_not_answer_is_left_out_never_zero(omit, key):
    """[RED] D3: a nil return leaves exactly that key out of the record (membership, not zero),
    and the other three are kept."""
    a = cwo(ids=(100,))
    facts = dict(item_level=7, min_level=2, stack=5, sell_price=90)
    facts[omit] = None
    rec = one_item(a, **facts)
    names = {"item_level": "itemLevel", "min_level": "reqLevel", "stack": "stack",
             "sell_price": "sellPrice"}
    assert key not in rec
    for arg, name in names.items():
        if arg != omit:
            assert rec[name] == facts[arg]
    assert view(a)["state"] == "done" and R(a)["stored"] == 1


def test_an_item_the_call_answers_nothing_for_keeps_its_tooltip_and_has_no_facts():
    """[RED] D3: an uncached `C_Item.GetItemInfo` (nil everywhere) costs the item nothing but the
    facts."""
    a = cwo(ids=(100, 101))
    for i in (100, 101):
        stage(a, i)
        a.set_item_meta(i, name="N%d" % i, quality=1, icon=9)
    a.set_item_facts(100, item_level=15)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    d = W(a)["data"]
    assert d[100]["itemLevel"] == 15
    for k in ("reqLevel", "stack", "sellPrice"):
        assert k not in d[100]
    for k in ("itemLevel", "reqLevel", "stack", "sellPrice"):
        assert k not in d[101]
    assert d[101]["lines"] == {1: {"left": "Item 101"}} and d[101]["name"] == "N101"
    assert R(a)["stored"] == 2


def test_an_answered_zero_is_stored_as_zero():
    """[RED] D3: 0 is an answer (an unsellable item's price, a level-0 requirement), kept."""
    a = cwo(ids=(100,))
    rec = one_item(a, item_level=0, min_level=0, stack=1, sell_price=0)
    assert rec["itemLevel"] == 0 and rec["reqLevel"] == 0 and rec["sellPrice"] == 0
    assert rec["stack"] == 1


def test_wrongly_typed_and_secret_facts_are_left_out_and_the_file_still_round_trips():
    """[RED] D3: a secret, a string or a boolean is not a number and is not stored; the numbers
    beside it are; the saved file parses."""
    a = cwo(ids=(100, 101))
    for i in (100, 101):
        stage(a, i)
    a.set_item_facts(100, item_level=a.g.MOCK.SECRET_VALUE, min_level="12", stack=True,
                     sell_price=44)
    a.set_item_facts(101, item_level=7, min_level=1, stack=1, sell_price="secret")
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    d = W(a)["data"]
    assert {k for k in d[100] if k in ("itemLevel", "reqLevel", "stack")} == set()
    assert d[100]["sellPrice"] == 44
    assert (d[101]["itemLevel"], d[101]["reqLevel"], d[101]["stack"]) == (7, 1, 1)
    assert "sellPrice" not in d[101]
    assert a.error_handler_calls() == []
    from ironledger.ingest.capture.savedvars import parse_root
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as tmp:
        p = pathlib.Path(tmp) / "Ironledger_Walk.lua"
        p.write_text(a.ironledger_walk_saved_variables_text())
        assert parse_root(p) is not None


@pytest.mark.parametrize("how", ["raises", "returns-nothing", "absent"])
def test_a_facts_call_that_raises_or_is_missing_never_costs_the_item_its_tooltip(how):
    """[RED] D3: the facts are an extra read; an error, a nil answer or a missing function leaves
    the four keys out and the walk finishing."""
    a = cwo(ids=(100,))
    stage(a, 100)
    a.set_item_meta(100, name="Wand", quality=2, icon=555)
    if how == "raises":
        a.set_item_facts_error(100)
    elif how == "absent":
        a.lua.execute("C_Item.GetItemInfo = nil")
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    rec = W(a)["data"][100]
    assert rec["lines"] == {1: {"left": "Item 100"}}
    assert not [k for k in ("itemLevel", "reqLevel", "stack", "sellPrice") if k in rec]
    assert a.error_handler_calls() == []
    assert view(a)["state"] == "done"


def test_an_erroring_item_does_not_stop_its_neighbours_getting_their_facts():
    """[RED] D3: one item's raising call costs only its own facts."""
    a = cwo(ids=(100, 101, 102))
    for i in (100, 101, 102):
        stage(a, i)
    a.set_item_facts(100, item_level=a.g.MOCK.SECRET_VALUE, min_level="x")
    a.set_item_facts_error(101)
    a.set_item_facts(102, item_level=3)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    d = W(a)["data"]
    assert "itemLevel" not in d[100] and "itemLevel" not in d[101]
    assert d[102]["itemLevel"] == 3
    assert (R(a)["total"], R(a)["stored"]) == (3, 3)
    assert a.error_handler_calls() == []


def test_the_item_tooltip_walk_is_shape_two_in_record_receipt_and_kind():
    """[RED] D3: the walk record, the receipt and the kind carry shape 2."""
    a = cwo(ids=(100,))
    stage(a, 100)
    click(a, "Start")
    assert W(a)["shape"] == 2
    a.ironledger_walk_drain("item_tooltips")
    assert W(a)["shape"] == 2 and R(a)["shape"] == 2
    assert view(a)["fresh"] == "current"
    kinds = a.g.Ironledger_Walk.kinds
    by_id = {kinds[i].id: kinds[i] for i in range(1, len(kinds) + 1)}
    assert by_id["item_tooltips"].shape == 2


OLD_SHAPE_SAVED = {"Ironledger_WalkDB": {
    "receipts": {"item_tooltips": {"build": FULL, "shape": 1, "total": 2, "stored": 2,
                                   "finishedAt": 1000, "seconds": 9}},
    "walks": {"item_tooltips": {"build": FULL, "shape": 1, "count": 1,
                                "data": {100: {"lines": {1: {"left": "Old"}}, "name": "Old"}}}}}}


def test_a_shape_one_receipt_reads_out_of_date_and_the_walk_is_done_again_not_resumed():
    """[RED] D3: a walk finished at shape 1 on this build reads Out of date, the login reminder
    names it, and walking it again re-reads every id (the shape-1 record has no facts, so it is
    not resumed) and rewrites record and receipt at shape 2."""
    saved = copy.deepcopy(OLD_SHAPE_SAVED)
    a = cwo(ids=(100, 101), saved_vars=saved)
    for i in (100, 101):
        stage(a, i)
    v = view(a)
    assert v["fresh"] == "out_of_date" and v["state"] == "idle" and v["available"] is True
    assert state_line(a).endswith("Out of date: new build|r")
    a.login()
    a.fire("PLAYER_ENTERING_WORLD")
    a.flush_timers()
    assert [p for p in a.print_calls()
            if "not current for this build" in p and "Item tooltips" in p]
    assert enabled(a, "Start") is True
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert sorted(W(a)["data"]) == [100, 101]
    assert a.tooltip_reads(100) >= 1
    assert W(a)["data"][100]["lines"] == {1: {"left": "Item 100"}}
    assert W(a)["shape"] == 2 and R(a)["shape"] == 2
    assert view(a)["fresh"] == "current"


def test_a_shape_two_walk_on_the_same_build_still_resumes_and_keeps_its_facts():
    """[RED] D3 / 0382 D8: a stored id with its facts is neither requested nor read
    again, and keeps the facts it has (resume at the new shape)."""
    saved = {"Ironledger_WalkDB": {"walks": {"item_tooltips": {
        "build": FULL, "shape": 2, "count": 1,
        "data": {100: {"lines": {1: {"left": "Kept"}}, "itemLevel": 99}}}}}}
    a = cwo(ids=(100, 101), saved_vars=saved)
    for i in (100, 101):
        stage(a, i)
    a.set_item_facts(100, item_level=1)
    click(a, "Start")
    a.ironledger_walk_drain("item_tooltips")
    assert a.tooltip_reads(100) == 0
    assert a.item_load_requests() == [101]
    assert W(a)["data"][100] == {"lines": {1: {"left": "Kept"}}, "itemLevel": 99}
    assert W(a)["count"] == 2


# ══════════════════════════════════════════════════════════════════════════════
# D2: the addon boots and walks with the generated list gone
# ══════════════════════════════════════════════════════════════════════════════
def test_ironledger_walk_boots_with_its_four_kinds_and_no_item_catalog_global():
    """[GUARD] D2: the four kinds register as before and no `Ironledger_CaptureItemCatalog` exists
    in a Ironledger_Walk-only boot."""
    a = cwo(ids=None)
    assert a.g.Ironledger_CaptureItemCatalog is None
    kinds = a.g.Ironledger_Walk.kinds
    assert [kinds[i].id for i in range(1, len(kinds) + 1)] == [
        "item_tooltips", "legacy_trees", "legacy_challenges", "item_list", "macro_icons"]
    assert a.error_handler_calls() == []


def test_the_harness_models_the_running_build_it_gates_on():
    """[GUARD] Harness: `item_list=` stages the list on the profile's own `<version>.<build>`."""
    a = cwo(ids=(1,))
    assert a.ironledger_walk_walk("item_list")["build"] == FULL
    assert a.ironledger_walk_receipt("item_list")["build"] == FULL
    assert Addon.ITEM_LIST_SHAPE == 1
