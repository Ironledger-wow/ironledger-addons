"""Host-side specs for ADR 0345 ("an item's tooltip is the game's own, captured
in-client"), authored by red-phase (ADR 0139) from the synthesized L1-contract/
L2-adversarial/L3-stateful test plan (`0345_red_plan.md`, Binding rulings R1-R10).
These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on `Ironledger_CaptureDB.itemTooltips` — no addon
code is written or edited here (that is green-phase's job).

ADR 0382 MIGRATION (red-phase, issue #78): the item walk is Ironledger_Walk's own now. The
specs below keep every behavioural assertion but read the walk's data from
`Ironledger_WalkDB.walks.item_tooltips` (harness: `item_tooltips()` / `item_tooltip_skipped()`),
start it with `start_walk()` (Ironledger_Walk's Start), and `Ironledger_CaptureDB` never holds the
walked sections. Held-item links stay Ironledger_Capture's (`linkTooltips`).

ADR 0374 AMENDMENT (red-phase): a stored tooltip is now the wrapped entry
`{"lines": {...}}`, and an item is stored only on its SECOND consecutive equal read (a
first read never stores), so every spec below that expects a store gets one extra tick or
`ITEM_DATA_LOAD_RESULT` and reads `entry["lines"]`. The 3-attempt nil-answer cap became the
25-attempt `no_tooltip` cap, and an empty `lines` array no longer stores.

Harness additions this same pass makes (`tests/wow_addon_harness.py`, all
additive — every pre-existing addon spec still passes unmodified):
  * `C_Item.RequestLoadItemDataByID` / `C_Item.IsItemDataCachedByID` (spy log +
    per-id settable cache flag) and a new `C_TooltipInfo.GetItemByID` namespace,
    all three existence-gated via the harness's `_TOGGLABLE_API`/client-profile
    mechanism — measured present on `forever.json`, absent from every
    `classic_era*` profile (0321 D1).
  * `InCombatLockdown()` — a universal (non-gated) global, default `False`.
  * `Addon(..., item_list=[ids])` / `load_addon(..., item_list=..., saved_vars=...,
    start_walk=True)` (ADR 0412; replaces `item_catalog=`): stages the finished Item list walk before the
    addon chunk executes — modelling the toc's D6 load order without a second
    addon file. `None` (default) models a client with no generated catalog.
  * `Addon.item_load_requests()`, `.set_item_data_cached()`, `.set_tooltip_data()`,
    `.item_data_load_result()`, `.set_in_combat()`, `.item_tooltips()`,
    `.color_mixin()` — see their docstrings in `wow_addon_harness.py`.
  * `tests/client_profiles/forever.json`'s `api` list gains all three item-
    tooltip APIs (measured present in `forever_beta_1.60.1.69913.json`); every
    `classic_era*` profile omits them by construction (no file changed there).

At authoring time NONE of this facet exists in `Ironledger_Capture.lua` — no walk,
no `itemTooltips` key, no `ItemCatalog.lua` toc entry — so every [RED] test below
reds because `Ironledger_CaptureDB.itemTooltips` is never created / `C_Item.
RequestLoadItemDataByID` is never called / the toc lists only `Ironledger_Capture.
lua`: the feature is MISSING, confirmed directly against the unmodified addon
while authoring this file (see the red-phase report), never a harness/test bug.
[GUARD]-tagged tests already pass today (an existence-gate composing correctly
with an absent facet) and must stay green once D1-D6 land.

Batch size is pinned at 10 ids/tick (the plan's ratified default); one
`flush_tickers()` call delivers one tick. `build` literals below use "69913"
(`forever.json`'s own `GetBuildInfo()` 2nd return) — the version key used to
SELECT the catalog is "1.60.1" (`forever.json`'s 1st return), a different
string per R1's "two distinct keys" ruling.
"""
from __future__ import annotations


from tests.wow_addon_harness import _ADDON, load_addon

WHITE = {"r": 1.0, "g": 1.0, "b": 1.0}


# ══════════════════════════════════════════════════════════════════════════════
# L1 — contract / happy path
# ══════════════════════════════════════════════════════════════════════════════
def test_walk_captures_two_catalog_items_end_to_end():
    """[RED] The headline success path: a small catalog, both items already
    cached with staged tooltip data, walks to completion and the raw captured
    lines land in `itemTooltips["69913"][id]` in order, exactly as staged."""
    a = load_addon(client="forever", item_list=[4969, 8545], start_walk=True)
    a.set_item_data_cached(4969, True)
    a.set_tooltip_data(4969, [
        {"leftText": "Fortified Bindings", "leftColor": WHITE},
        {"leftText": "Mail"},
        {"leftText": "Wrist"},
        {"leftText": "45 Armor"},
        {"leftText": "Durability 20/20"},
        {"leftText": "Sell Price:", "rightText": "1", "rightColor": WHITE,
         "price": 12500},
    ])
    a.set_item_data_cached(8545, True)
    a.set_tooltip_data(8545, [
        {"leftText": "Heavy Mageweave Bandage", "leftColor": WHITE},
    ])

    a.login()
    a.flush_tickers()   # first read of each (never stored)
    a.flush_tickers()   # second equal read stores

    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[4969]["lines"] == {
        1: {"left": "Fortified Bindings", "leftColor": "ffffff"},
        2: {"left": "Mail"},
        3: {"left": "Wrist"},
        4: {"left": "45 Armor"},
        5: {"left": "Durability 20/20"},
        6: {"left": "Sell Price:", "right": "1", "rightColor": "ffffff",
            "price": 12500},
    }
    assert tt[8545]["lines"] == {
        1: {"left": "Heavy Mageweave Bandage", "leftColor": "ffffff"}}


def test_client_with_no_item_catalog_walks_nothing():
    """[GUARD] D1's own positive-path guarantee: a client whose ItemCatalog.lua
    carries no entry at all never touches `itemTooltips`. Already true today
    (no facet exists to touch it at all); must stay true once D1 lands."""
    a = load_addon(client="forever", start_walk=True)   # no item_catalog kwarg given at all
    a.login()
    a.flush_tickers()
    assert "itemTooltips" not in a.db()


def test_toc_no_longer_loads_an_item_catalog():
    """[RED] ADR 0412 D2 retires the generated item list (0377 D2/D3 had moved it to
    Ironledger_Walk's toc): neither toc lists `ItemCatalog.lua`, and Ironledger_Walk's lists its two
    libraries, the host steps, the engine and the walks."""
    ct = [l.strip() for l in (_ADDON.parent / "Ironledger_Capture.toc").read_text().splitlines()
          if l.strip() and not l.strip().startswith("##")]
    assert "ItemCatalog.lua" not in ct
    assert "Ironledger_Capture.lua" in ct
    cw_toc = _ADDON.parent.parent / "Ironledger_Walk" / "Ironledger_Walk.toc"
    cw = [l.strip() for l in cw_toc.read_text().splitlines()
          if l.strip() and not l.strip().startswith("##")]
    assert cw == ["Libs\\LibStub\\LibStub.lua",
                  "Libs\\LibCaptureTooltip-1.0\\LibCaptureTooltip-1.0.lua",
                  "Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua",  # ADR 0639 D6
                  "HostSteps.lua", "Ironledger_Walk.lua", "Walks.lua"]


def test_login_alone_starts_no_walk_even_with_a_catalog_for_the_running_build():
    """[RED] ADR 0377 D2 (amends 0345 D1): Ironledger_Capture never walks on its own. A
    catalog for the running version, the items cached, a login and many ticks: nothing is
    requested, read or stored, and no walk ticker is armed."""
    a = load_addon(client="forever", item_list=[4969, 8545], ironledger_walk=True)
    for item_id in (4969, 8545):
        a.set_item_data_cached(item_id, True)
        a.set_tooltip_data(item_id, [{"leftText": "Name", "leftColor": WHITE}])
    baseline = a.active_ticker_count()
    a.login()
    for _ in range(6):
        a.flush_tickers()
    assert a.item_load_requests() == []
    assert a.tooltip_reads(4969) == 0
    assert a.tooltip_reads(8545) == 0
    assert a.item_tooltips() is None
    assert a.active_ticker_count() == baseline
    assert a.walk_state()["state"] == "idle"


# ══════════════════════════════════════════════════════════════════════════════
# L2 — adversarial / boundaries
# ══════════════════════════════════════════════════════════════════════════════
def test_empty_csv_for_current_version_requests_nothing():
    """[GUARD] A generated but empty catalog for the running version issues
    zero requests and writes nothing. Already true today (no facet exists);
    must stay true once D1/D2 land."""
    a = load_addon(client="forever", item_list=[], start_walk=True)
    a.login()
    a.flush_tickers()
    assert a.item_load_requests() == []
    assert a.item_tooltips() is None


def test_item_list_for_a_different_build_walks_nothing():
    """[GUARD] ADR 0412 D1: the Item list walk's receipt is for ANOTHER build; the old
    build's list must not walk the wrong ids. Already true today; must stay true."""
    a = load_addon(client="forever", item_list=[2770, 4969], item_list_receipt="old_build", start_walk=True)
    a.login()
    a.flush_tickers()
    assert a.item_load_requests() == []
    assert a.item_tooltips() is None


def test_malformed_tokens_in_catalog_are_skipped_valid_ids_still_requested():
    """[RED] A garbage-riddled CSV (trailing comma, double comma, non-numeric
    token) degrades gracefully — a hand-edited/half-written ItemCatalog.lua
    must not crash every login."""
    a = load_addon(client="forever", item_list=[2770, "abc", 4969, 0, -5], start_walk=True)
    a.login()
    a.flush_tickers()
    assert sorted(a.item_load_requests()) == [2770, 4969]
    assert a.error_handler_calls() == []


def test_duplicate_ids_in_catalog_requested_once():
    """[RED] A CSV with a repeated id must not double-request it."""
    a = load_addon(client="forever", item_list=[2770, 2770, 4969], start_walk=True)
    a.login()
    a.flush_tickers()
    assert a.item_load_requests().count(2770) == 1
    assert a.item_load_requests().count(4969) == 1


def test_batch_of_exactly_ten_requested_in_one_tick():
    """[RED] The batch-size boundary at exactly 10 — no spurious second tick
    needed."""
    ids = list(range(2770, 2780))
    a = load_addon(client="forever", item_list=ids, start_walk=True)
    a.login()
    a.flush_tickers()
    assert len(a.item_load_requests()) == 10
    assert set(a.item_load_requests()) == set(ids)


def test_batch_of_eleven_splits_across_two_ticks():
    """[RED] One more than the batch size spills into a second tick, not
    dropped and not all sent in one tick."""
    ids = list(range(2770, 2781))
    a = load_addon(client="forever", item_list=ids, start_walk=True)
    a.login()
    a.flush_tickers()
    first_batch = len(a.item_load_requests())
    a.item_data_load_result(2770, False)   # ADR 0447 D3: one answer frees the slot for the 11th
    a.flush_tickers()
    second_total = len(a.item_load_requests())
    assert first_batch == 10
    assert second_total == 11


def test_no_requests_issued_while_in_combat():
    """[GUARD] D2's out-of-combat gate: a tick firing while `InCombatLockdown()`
    is true issues zero new requests. Already true today (no facet exists to
    issue any request at all); must stay true once D2 lands."""
    a = load_addon(client="forever", item_list=[2770, 4969], start_walk=True)
    a.set_in_combat(True)
    a.login()
    a.flush_tickers()
    assert a.item_load_requests() == []


def test_walk_resumes_automatically_once_combat_ends():
    """[RED] The combat gate is a pause, not a permanent stop."""
    a = load_addon(client="forever", item_list=[2770, 4969], start_walk=True)
    a.set_in_combat(True)
    a.login()
    a.flush_tickers()
    requests_in_combat = list(a.item_load_requests())
    a.set_in_combat(False)
    a.flush_tickers()
    assert requests_in_combat == []
    assert sorted(a.item_load_requests()) == [2770, 4969]


def test_item_never_becomes_cached_no_crash_no_duplicate_request_storm():
    """[RED] An id the client never manages to load (never cached, no event)
    must not hang the addon or spam requests — requested at most once per
    session (R7)."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    for _ in range(5):
        a.flush_tickers()
    assert a.item_load_requests().count(2770) == 1
    assert a.error_handler_calls() == []
    assert a.item_tooltips() is None


def test_capture_via_item_data_load_result_event():
    """[RED] The primary trigger path: ITEM_DATA_LOAD_RESULT captures
    immediately, before any further tick."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()   # requests 2770
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [{"leftText": "Copper Ore", "leftColor": WHITE}])
    a.item_data_load_result(2770, True)   # first read: never stores alone
    a.item_data_load_result(2770, True)   # second equal read stores

    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[2770]["lines"] == {1: {"left": "Copper Ore", "leftColor": "ffffff"}}


def test_capture_via_later_tick_when_no_event_ever_fires():
    """[RED] D2's second trigger path: "on ITEM_DATA_LOAD_RESULT or a later
    tick" — the event is optional; a poll must discover the cache flip too."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()   # requests 2770
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [{"leftText": "Copper Ore", "leftColor": WHITE}])
    a.flush_tickers()   # no event ever fired -- a later tick discovers it (read 1)
    a.flush_tickers()   # read 2 equals read 1: stored

    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[2770]["lines"] == {1: {"left": "Copper Ore", "leftColor": "ffffff"}}


def test_item_data_load_result_for_an_unrelated_id_is_ignored():
    """[GUARD] An event for an id outside the catalog/pending set is a no-op —
    Ironledger_Capture shares the event namespace with every other addon.
    Already true today (nothing reads ITEM_DATA_LOAD_RESULT at all yet); must
    stay true once D2 lands."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()
    a.item_data_load_result(99999, True)
    assert a.item_tooltips() is None
    assert a.error_handler_calls() == []


def test_tooltip_answer_nil_despite_cached_true_is_capped_at_25_and_does_not_crash():
    """[RED] ADR 0374 supersedes R7's 3-attempt cap: cached but `GetItemByID` never
    answers -> read exactly 25 times, then skipped for the session (no crash, no store;
    the skipped record names `no_tooltip`), and since it's the only catalog item the walk
    completes and its ticker ends."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    baseline_tickers = a.active_ticker_count()   # pre-existing money/session heartbeats
    a.login()
    a.flush_tickers()   # requests 2770
    a.set_item_data_cached(2770, True)   # cached, but no tooltip data staged (nil)
    for _ in range(40):
        a.flush_tickers()
    assert a.item_tooltips() is None
    assert a.tooltip_reads(2770) == 25
    assert a.item_tooltip_skipped("69913") == {2770: "no_tooltip"}
    assert a.error_handler_calls() == []
    assert a.active_ticker_count() == baseline_tickers


def test_empty_lines_array_is_never_stored_and_records_no_tooltip():
    """[RED] ADR 0374 D5/D7: a well-formed but EMPTY `lines` table is not a complete
    tooltip (it replaces 0345's "stores an empty tooltip"): never stored, no error, and
    after 25 attempts the skipped record names `no_tooltip`."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [])
    for _ in range(40):
        a.flush_tickers()

    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped("69913") == {2770: "no_tooltip"}
    assert a.error_handler_calls() == []


def test_secret_value_on_a_tooltip_line_skips_the_whole_item_no_error():
    """[GUARD] D2 x 0332: any secret value anywhere in the tooltip answer means
    the whole item is dropped, never stored, and nothing raises. Already true
    today (nothing captures or stores anything yet); must stay true once D2
    lands."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [
        {"leftText": "Copper Ore", "leftColor": WHITE},
        {"leftText": "Sell Price:", "price": a.g.MOCK.SECRET_VALUE},
    ])
    a.item_data_load_result(2770, True)
    a.item_data_load_result(2770, True)

    assert a.item_tooltips() is None
    assert a.error_handler_calls() == []


def test_already_captured_item_for_this_build_is_not_re_requested():
    """[RED] A resume/dedup boundary: an id already present in `itemTooltips`
    for the CURRENT build is not walked again — the addon's own logic must
    skip known work independent of the beta client's SavedVariables-readback
    bug (#47). Stored means the ADR 0374 D2 shape (ADR 0382: in the walk's own data): a legacy bare line array is
    recaptured (tests/addons/walk/test_item_tooltip_completeness.py)."""
    a = load_addon(
        client="forever", item_list=[2770, 4969],
        saved_vars={"Ironledger_WalkDB": {"walks": {"item_tooltips": {
            "build": "1.60.1.69913", "shape": 2, "count": 1,
            "data": {2770: {"lines": {1: {"left": "Copper Ore"}}}}}}}}, start_walk=True)
    a.login()
    a.flush_tickers()
    assert a.item_load_requests() == [4969]


def test_nil_build_info_second_return_skips_the_walk_without_a_nil_key_crash():
    """[GUARD] `GetBuildInfo()` with a nil 2nd return must not crash on
    `itemTooltips[nil]` — Lua raises on indexing a table with a nil key.
    Already true today (no facet exists to index anything); must stay true
    once D3 lands."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.set_build_info("1.60.1", None, "Sep 17 2026", 16001)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [{"leftText": "Copper Ore", "leftColor": WHITE}])
    a.item_data_load_result(2770, True)
    a.flush_tickers()
    assert a.item_tooltips() is None
    assert a.error_handler_calls() == []


def test_colour_quantization_exact_hex_for_uncommon_green():
    """[RED] Float RGB -> hex round-trip precision at a real WoW quality colour
    (30/255, 255/255, 0/255 = #1eff00)."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [
        {"leftText": "Copper Ore", "leftColor": {"r": 30 / 255, "g": 1.0, "b": 0.0}}
    ])
    a.item_data_load_result(2770, True)
    a.item_data_load_result(2770, True)   # second equal read stores
    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[2770]["lines"][1]["leftColor"] == "1eff00"


def test_colour_quantization_extremes_black_and_white_and_near_zero_padding():
    """[RED] The 0.0/1.0 extremes and a single-digit-hex channel that needs
    zero-padding — a bug that drops leading zeros silently shortens the
    stored string."""
    a = load_addon(client="forever", item_list=[2770], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(2770, True)
    a.set_tooltip_data(2770, [
        {"leftText": "A", "leftColor": {"r": 0.0, "g": 0.0, "b": 0.0}},
        {"leftText": "B", "leftColor": {"r": 1.0, "g": 1.0, "b": 1.0}},
        {"leftText": "C", "leftColor": {"r": 1 / 255, "g": 0.0, "b": 0.0}},
    ])
    a.item_data_load_result(2770, True)
    a.item_data_load_result(2770, True)   # second equal read stores
    tt = a.item_tooltips("69913")
    assert tt is not None
    lines = tt[2770]["lines"]
    assert lines[1]["leftColor"] == "000000"
    assert lines[2]["leftColor"] == "ffffff"
    assert lines[3]["leftColor"] == "010000"


# ══════════════════════════════════════════════════════════════════════════════
# L3 — stateful / ordering / idempotency
# ══════════════════════════════════════════════════════════════════════════════
def test_second_tick_requests_only_the_remaining_id_not_a_restart():
    """[RED] The cursor advances across ticks — a naive implementation might
    re-issue the same batch every tick."""
    ids = list(range(2770, 2781))   # 11 ids
    a = load_addon(client="forever", item_list=ids, start_walk=True)
    a.login()
    a.flush_tickers()
    first = list(a.item_load_requests())
    a.item_data_load_result(2770, False)   # ADR 0447 D3: one answer frees the slot for the 11th
    a.flush_tickers()
    second = list(a.item_load_requests())
    assert len(first) == 10
    assert len(second) == 11
    assert second[:10] == first   # exactly ONE new entry appended, none repeat


def test_already_cached_item_read_on_first_tick_stored_on_second():
    """[RED] An item the client already has cached BEFORE the walk starts must
    not force a full request/poll round-trip — read the same tick it is first
    requested (ADR 0374: stored on the following equal read)."""
    a = load_addon(client="forever", item_list=[4969], start_walk=True)
    a.set_item_data_cached(4969, True)
    a.set_tooltip_data(4969, [{"leftText": "Fortified Bindings", "leftColor": WHITE}])
    a.login()
    a.flush_tickers()   # requested and read once (read 1: never stored)
    assert a.item_tooltips() is None
    a.flush_tickers()   # read 2 equals read 1: stored
    tt = a.item_tooltips("69913")
    assert tt is not None and 4969 in tt


def test_combat_pause_mid_walk_resumes_from_next_id_not_from_the_start():
    """[RED] The single most important resume property: a mid-walk combat
    pause must not rewind progress within the same session."""
    ids = list(range(2770, 2781))   # 11 ids
    a = load_addon(client="forever", item_list=ids, start_walk=True)
    a.login()
    a.flush_tickers()   # requests first 10
    first = sorted(a.item_load_requests())
    a.item_data_load_result(2770, False)   # ADR 0447 D3: one answer frees the slot for the 11th
    a.set_in_combat(True)
    a.flush_tickers()   # no-op mid-walk
    a.set_in_combat(False)
    a.flush_tickers()   # resumes, requests the 11th

    final = a.item_load_requests()
    assert len(first) == 10
    assert sorted(final) == sorted(first + [2780])
    assert len(final) == 11


def test_secret_item_is_not_retried_again_this_session():
    """[RED] "Skipped for the session" permanence: a secret-skip never retries,
    distinct from 0332's combat-end retry mechanism this facet does not
    borrow."""
    a = load_addon(client="forever", item_list=[100, 200], start_walk=True)
    a.login()
    a.flush_tickers()   # requests both
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": a.g.MOCK.SECRET_VALUE}])
    a.set_item_data_cached(200, True)
    a.set_tooltip_data(200, [{"leftText": "Ordinary"}])
    for _ in range(3):
        a.flush_tickers()

    assert a.item_load_requests().count(100) == 1
    tt = a.item_tooltips("69913")
    assert tt is not None
    assert 100 not in tt
    assert tt[200] == {"lines": {1: {"left": "Ordinary"}}}


def test_double_fire_of_item_data_load_result_is_idempotent():
    """[RED] A redelivered client event must not re-request or re-capture an
    item already finished this session."""
    a = load_addon(client="forever", item_list=[100], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "First"}])
    a.item_data_load_result(100, True)
    a.item_data_load_result(100, True)   # second equal read stores (ADR 0374)

    a.set_tooltip_data(100, [{"leftText": "Second"}])
    a.item_data_load_result(100, True)   # redelivered after completion

    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[100] == {"lines": {1: {"left": "First"}}}
    assert a.item_load_requests().count(100) == 1


def test_completed_walk_stops_issuing_requests_and_leaks_no_ticker():
    """[GUARD] An exhausted catalog walk must self-cancel its ticker, not keep
    ticking (and re-checking) forever. Already true today (no facet exists to
    create or leak an extra ticker at all — `active_ticker_count()` sits at
    the pre-existing money/session heartbeat baseline throughout); must stay
    true once D2/R6 land."""
    a = load_addon(client="forever", item_list=[100, 200], start_walk=True)
    baseline_tickers = a.active_ticker_count()   # pre-existing money/session heartbeats
    a.login()
    a.flush_tickers()   # requests both
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "A"}])
    a.set_item_data_cached(200, True)
    a.set_tooltip_data(200, [{"leftText": "B"}])
    a.flush_tickers()   # read 1 of both
    a.flush_tickers()   # read 2 stores both, catalog exhausted

    assert a.active_ticker_count() == baseline_tickers
    before = len(a.item_load_requests())
    for _ in range(3):
        a.flush_tickers()
    assert len(a.item_load_requests()) == before


def test_reload_restarts_the_walk_from_the_beginning():
    """[RED] R6: a reload starts the cursor over from the beginning (not
    persisted), but STILL skips ids already stored for this build — an
    uncaptured id is re-requested, a captured one never is."""
    a = load_addon(client="forever", item_list=[100, 200], start_walk=True)
    a.login()
    a.flush_tickers()   # requests both
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "A"}])
    a.flush_tickers()   # read 1 of 100; 200 stays uncaptured (never staged cached)
    a.flush_tickers()   # read 2 stores 100

    a.reload()
    a.login()
    a.flush_tickers()

    assert a.item_load_requests().count(100) == 1   # stored -> never re-requested
    assert a.item_load_requests().count(200) == 2    # not stored -> requested again


def test_a_new_build_replaces_the_old_builds_walk_not_coexists():
    """[RED] ADR 0382 D3/D4: Ironledger_WalkDB holds the NEWEST build's walk only. A walk on a new
    build replaces the old build's record wholesale (the old ingest-side coexistence of two
    builds' entries is gone: the database keeps the history)."""
    a = load_addon(client="forever", item_list=[100], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "Old Build Line"}])
    a.flush_tickers()
    a.flush_tickers()   # second equal read stores
    assert (a.item_tooltips("69913") or {}).get(100, {}).get("lines") == {1: {"left": "Old Build Line"}}

    b = load_addon(client="forever", item_list=[100],
                   saved_vars=a.saved_vars(), start_walk=True)
    b.set_build_info("1.60.1", "70200", "Sep 20 2026", 16001)
    b.set_item_list([100])   # the Item list walk, finished on the new build too
    b.login()
    b.flush_tickers()
    b.set_item_data_cached(100, True)
    b.set_tooltip_data(100, [{"leftText": "New Build Line"}])
    b.flush_tickers()
    b.flush_tickers()   # second equal read stores

    walk = b.ironledger_walk_walk("item_tooltips")
    assert walk["build"] == "1.60.1.70200"
    assert walk["data"][100]["lines"] == {1: {"left": "New Build Line"}}
    assert b.item_tooltips("69913") is None   # the old build's record is gone


def test_captured_tooltips_are_account_wide_not_per_character():
    """[RED] D3: "Account-wide, not per character" — a second character's
    login must neither duplicate nor reset it, and it must never land under
    either character's own record."""
    a = load_addon(client="forever", item_list=[100],
                   realm="Whitemane", player_name="Bob", start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "A"}])
    a.flush_tickers()
    a.flush_tickers()   # second equal read stores

    a.add_unit("player", "Player-4395-0000B", "Alice", "MAGE", 10)
    a.login()   # a second character logging into the SAME account-wide DB

    tt = a.item_tooltips("69913")
    assert tt is not None and tt[100] == {"lines": {1: {"left": "A"}}}
    assert "itemTooltips" not in a.char("Whitemane", "Bob")
    assert "itemTooltips" not in a.char("Whitemane", "Alice")
    assert "itemTooltips" not in a.db()   # ADR 0382: Ironledger_Capture never holds walked data


def test_real_parser_round_trips_the_new_top_level_section(tmp_path):
    """[RED] The new top-level `itemTooltips` section (D3) parses through the
    REAL, shared production parser (`ironledger.ingest.capture.savedvars.parse_root`), not
    a hand-rolled test-only reader — `parse_file`'s existing 2-tuple contract
    is unaffected."""
    from ironledger.ingest.capture.savedvars import parse_file, parse_root

    lua = tmp_path / "Ironledger_Capture.lua"
    lua.write_text(
        "Ironledger_CaptureDB = {\n"
        '\t["v"] = 62,\n'
        '\t["chars"] = {\n'
        '\t\t["Whitemane.Bob"] = {\n'
        '\t\t\t["realm"] = "Whitemane",\n'
        '\t\t\t["name"] = "Bob",\n'
        "\t\t},\n"
        "\t},\n"
        '\t["itemTooltips"] = {\n'
        '\t\t["69913"] = {\n'
        "\t\t\t[4969] = {\n"
        "\t\t\t\t[1] = {\n"
        '\t\t\t\t\t["left"] = "Fortified Bindings",\n'
        '\t\t\t\t\t["leftColor"] = "1eff00",\n'
        "\t\t\t\t},\n"
        "\t\t\t\t[2] = {\n"
        '\t\t\t\t\t["left"] = "Mail",\n'
        "\t\t\t\t},\n"
        "\t\t\t\t[3] = {\n"
        '\t\t\t\t\t["left"] = "Wrist",\n'
        "\t\t\t\t},\n"
        "\t\t\t\t[4] = {\n"
        '\t\t\t\t\t["left"] = "45 Armor",\n'
        "\t\t\t\t},\n"
        "\t\t\t\t[5] = {\n"
        '\t\t\t\t\t["left"] = "Durability 20/20",\n'
        "\t\t\t\t},\n"
        "\t\t\t\t[6] = {\n"
        '\t\t\t\t\t["left"] = "Sell Price:",\n'
        '\t\t\t\t\t["price"] = 500,\n'
        "\t\t\t\t},\n"
        "\t\t\t},\n"
        "\t\t},\n"
        "\t},\n"
        "}\n",
        encoding="latin-1")

    version, chars = parse_file(lua)
    root = parse_root(lua)

    assert version == 62
    assert set(chars) == {"Whitemane.Bob"}
    assert root["itemTooltips"]["69913"][4969] == {
        1: {"left": "Fortified Bindings", "leftColor": "1eff00"},
        2: {"left": "Mail"},
        3: {"left": "Wrist"},
        4: {"left": "45 Armor"},
        5: {"left": "Durability 20/20"},
        6: {"left": "Sell Price:", "price": 500},
    }


# ══════════════════════════════════════════════════════════════════════════════
# NEW (orchestrator, synthesized from R3/R4)
# ══════════════════════════════════════════════════════════════════════════════
def test_colour_from_color_mixin_getrgb_and_from_rgb_fields():
    """[RED] R3: a line colour may be a ColorMixin object exposing `:GetRGB()`
    OR a plain `{r=,g=,b=}` table — the addon must read either shape."""
    a = load_addon(client="forever", item_list=[100, 200], start_walk=True)
    a.login()
    a.flush_tickers()
    mixin = a.color_mixin(1.0, 1.0, 1.0)
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [{"leftText": "Mixin Line", "leftColor": mixin}])
    a.set_item_data_cached(200, True)
    a.set_tooltip_data(200, [{"leftText": "Table Line", "leftColor": WHITE}])
    a.flush_tickers()
    a.flush_tickers()   # second equal read stores

    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[100]["lines"][1]["leftColor"] == "ffffff"
    assert tt[200]["lines"][1]["leftColor"] == "ffffff"


def test_args_shaped_line_is_read():
    """[RED] R4: when `line.leftText` is nil and `line.args` is a table, the
    text/colour/price fields are read from `args[k].field ==
    "leftText"|"rightText"|"price"|"leftColor"|"rightColor"` via `stringVal`/
    `intVal`/`colorVal` — the older raw-args tooltip-line shape."""
    a = load_addon(client="forever", item_list=[100], start_walk=True)
    a.login()
    a.flush_tickers()
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [
        {"args": [
            {"field": "leftText", "stringVal": "Copper Ore"},
            {"field": "leftColor", "colorVal": WHITE},
        ]},
    ])
    a.flush_tickers()
    a.flush_tickers()   # second equal read stores

    tt = a.item_tooltips("69913")
    assert tt is not None
    assert tt[100] == {"lines": {1: {"left": "Copper Ore", "leftColor": "ffffff"}}}
