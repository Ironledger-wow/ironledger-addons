"""Host-side specs for ADR 0376 D3 + D7 (Lua addon half): a request the client refuses or never
answers is recorded (`not_found` / `not_loaded`) instead of waited on forever, and a recipe
tooltip is whole only once the item it embeds (its product) has loaded.

Authored by red-phase (ADR 0139) from the synthesized plan `0376_red_plan.md` PART L. These
drive the REAL, unmodified addon through the mock WoW client (`wow_addon_harness`) and assert on
the emitted SavedVariables. ADR 0382 MIGRATION (red-phase, issue #78): the item walk is
Ironledger_Walk's, so its tooltips and skips are read from `Ironledger_WalkDB.walks.item_tooltips`
through the harness accessors; a held link stays Ironledger_Capture's, and its skip is recorded
nowhere (D10: `itemTooltipSkipped` is no longer written), so the link specs assert the
observable consequence (not stored, not read again) and that no skip section exists. Idiom and timing model are those of
`test_addon_item_tooltip_completeness.py`: one `flush_tickers()` is one tick; a cached item is
requested and read (attempt 1) in the same tick; a read is stored only when it equals the
previous read.

Rulings pinned here (plan L-R1..L-R11):
  * not_loaded: requested on tick T, unanswered and uncached -> recorded on tick T+25 (absent
    after flush 25, present after flush 26). Combat ticks do not advance the clock.
  * not_found: ITEM_DATA_LOAD_RESULT(id, false) for a pending walk id or an awaited product
    records at once; a refused/not_loaded key is finished for the session.
  * a product is the item named by a line whose tooltipID is a positive integer and whose
    tooltipType equals the client's Enum.TooltipDataType.Item; each is requested at most once
    per session (one set shared by walk ids, products and link captures).
  * the host is stored only when every named product is cached; while a product is unanswered
    the host keeps being read but its reads do not count toward the 25-attempt cap, so the
    host's skip reason is the product's reason.
  * a product failure is recorded under the HOST key; no SCHEMA_VERSION bump.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon

BUILD = "69913"
CATALOG_KEY = "1.60.1"
RETRIEVING = "Retrieving item information"
LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR = "item:4566::::::::16:1490:::1:12918"
RECIPE = 238322
PRODUCT = 238288
USE = "Use: Teaches you how to make Scarlet Soldier's Helmet."


def line(text, **kw):
    return {"leftText": text, **kw}


def nested(product_id, **kw):
    """The nested-block line measured on the beta (type 19, tooltipType 0, empty text)."""
    return {"leftText": "", "type": 19, "tooltipType": 0, "tooltipID": product_id, **kw}


def placeholder():
    return {"leftText": RETRIEVING, "type": 41}


def spell_line(spell_id, text=USE):
    return {"leftText": text, "type": 38, "spellID": spell_id}


def flush(a, n=1):
    for _ in range(n):
        a.flush_tickers()


def walk(ids=(100,), **kw):
    return load_addon(client="forever", item_list=list(ids), **kw, start_walk=True)


def stage(a, item_id, lines, cached=True):
    a.set_item_data_cached(item_id, cached)
    a.set_tooltip_data(item_id, lines)


def one(text):
    return {"lines": {1: {"left": text}}}


def stored(a, item_id=100):
    tt = a.item_tooltips(BUILD)
    return None if tt is None else tt.get(item_id)


def stored_entry(a, item_id=100):
    """The walk's stored entry for `item_id`, asserted present (a missing entry is the red
    reason, never a TypeError on None)."""
    e = stored(a, item_id)
    assert e is not None, "item %r was never stored in the walk record" % (item_id,)
    return e


def skipped(a):
    return a.item_tooltip_skipped(BUILD) or {}


def next_session(a, ids, **kw):
    """A fresh boot carrying `a`'s SavedVariables (a new session on the same build)."""
    return load_addon(client="forever", item_list=list(ids),
                      saved_vars=a.saved_vars(), **kw, start_walk=True)


def link_addon(lines, item_id=4566, link=LINK, cached=True, **kw):
    a = load_addon(client="forever", **kw)
    a.put_in_bag_link(0, 1, item_id, link)
    a.set_item_data_cached(item_id, cached)
    a.set_link_tooltip_data(link, lines)
    return a


# ══════════════════════════════════════════════════════════════════════════════
# D3: not_found (the client refuses the request)
# ══════════════════════════════════════════════════════════════════════════════
def _pending_647():
    a = walk([647])
    stage(a, 647, [line("Destiny")], cached=False)
    a.login()
    flush(a)   # 647 requested and pending
    return a


def test_not_found_event_skips_immediately_and_is_never_polled_again():
    """[RED] ITEM_DATA_LOAD_RESULT(id, false) for a pending id records 'not_found' at once
    and the id is never read or requested again, nor overwritten by 'not_loaded'."""
    a = _pending_647()
    a.item_data_load_result(647, False)
    assert a.item_tooltip_skipped(BUILD) == {647: "not_found"}
    flush(a, 40)
    assert a.item_tooltip_skipped(BUILD) == {647: "not_found"}
    assert a.item_load_requests().count(647) == 1
    assert a.tooltip_reads(647) == 0
    assert a.item_tooltips() is None
    assert a.error_handler_calls() == []


def test_not_found_is_retried_next_session_and_clears_on_store():
    """[RED] A not_found key is retried next session; the complete store deletes its skip."""
    a = _pending_647()
    a.item_data_load_result(647, False)
    b = next_session(a, [647])
    stage(b, 647, [line("Destiny")])
    b.login()
    flush(b, 3)
    assert b.item_load_requests() == [647]
    assert stored(b, 647) == one("Destiny")
    assert 647 not in (b.item_tooltip_skipped(BUILD) or {})


def test_late_success_or_cache_flip_after_not_found_does_not_revive():
    """[RED] A refused key is finished: a later success event or cache flip never reads,
    requests, stores or re-records it this session."""
    a = _pending_647()
    a.item_data_load_result(647, False)
    a.set_item_data_cached(647, True)
    a.set_tooltip_data(647, [line("Destiny")])
    flush(a, 10)
    a.item_data_load_result(647, True)
    a.item_data_load_result(647, True)
    flush(a, 5)
    assert a.tooltip_reads(647) == 0
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped(BUILD) == {647: "not_found"}
    assert a.item_load_requests() == [647]
    assert a.error_handler_calls() == []


def test_not_found_event_is_idempotent():
    """[RED] Firing the refusal three times records one not_found and no error."""
    a = _pending_647()
    for _ in range(3):
        a.item_data_load_result(647, False)
    flush(a, 2)
    assert a.item_tooltip_skipped(BUILD) == {647: "not_found"}
    assert a.item_load_requests() == [647]
    assert a.error_handler_calls() == []


def test_failure_event_for_unrelated_or_not_yet_pending_id_is_ignored():
    """[GUARD] A refusal for an id that was never requested, or that is in the catalog but
    not yet pending, records nothing."""
    a = walk([100])
    stage(a, 100, [line("A")])
    a.login()
    a.item_data_load_result(999, False)
    a.item_data_load_result(100, False)
    assert a.item_tooltip_skipped() is None
    assert a.error_handler_calls() == []


def test_failure_event_for_finished_id_records_nothing():
    """[GUARD] Once an id is stored (finished) a later refusal event changes nothing."""
    a = walk([100])
    stage(a, 100, [line("A")])
    a.login()
    flush(a, 2)
    a.item_data_load_result(100, False)
    assert stored(a) == one("A")
    assert a.item_tooltip_skipped() is None


@pytest.mark.parametrize("bad", [None, "100", -5, 0])
def test_malformed_load_result_ids_are_ignored_without_error(bad):
    """[GUARD] ITEM_DATA_LOAD_RESULT with a nil, string, negative or zero id is ignored."""
    a = walk([100])
    stage(a, 100, [line("A")], cached=False)
    a.login()
    flush(a)
    a.fire("ITEM_DATA_LOAD_RESULT", bad, False)
    assert a.item_tooltip_skipped() is None
    assert a.error_handler_calls() == []


def test_success_event_while_uncached_neither_skips_nor_finishes():
    """[GUARD] A success=true event for a still-uncached id records nothing; caching it
    later still captures normally."""
    a = walk([100])
    stage(a, 100, [line("A")], cached=False)
    a.login()
    flush(a)
    a.item_data_load_result(100, True)
    assert a.item_tooltip_skipped() is None
    a.set_item_data_cached(100, True)
    flush(a, 2)
    assert stored(a) == one("A")
    assert a.tooltip_reads(100) == 2


def test_refusal_counts_as_finished_so_walk_completes_and_ticker_cancels():
    """[RED] Refused ids count as finished: the other ids still store and the ticker
    cancels."""
    a = walk([647, 809, 100])
    stage(a, 100, [line("Copper Ore")])
    a.set_item_data_cached(647, False)
    a.set_item_data_cached(809, False)
    a.login()
    flush(a)
    a.item_data_load_result(647, False)
    a.item_data_load_result(809, False)
    flush(a, 3)
    assert skipped(a) == {647: "not_found", 809: "not_found"}
    assert stored(a) == one("Copper Ore")
    assert 0.2 not in a.ticker_intervals()   # the walk ticker cancelled (the 900s heartbeats stay)


# ══════════════════════════════════════════════════════════════════════════════
# D3: not_loaded (no answer at all)
# ══════════════════════════════════════════════════════════════════════════════
def _slow_100():
    a = walk([100])
    stage(a, 100, [line("Slow")], cached=False)
    a.login()
    return a


def test_not_loaded_recorded_25_ticks_after_request_boundary():
    """[RED] Requested on tick 1, absent after tick 25, 'not_loaded' on tick 26."""
    a = _slow_100()
    flush(a)
    assert a.item_tooltip_skipped() is None
    assert a.item_load_requests() == [100]
    flush(a, 24)
    assert a.item_tooltip_skipped() is None
    flush(a)
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}
    assert a.tooltip_reads(100) == 0


def test_not_loaded_item_is_dead_this_session_even_if_it_later_caches():
    """[RED] A not_loaded id is never polled again: caching it afterwards stores nothing
    this session and a success event does not revive it."""
    a = _slow_100()
    flush(a, 26)
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [line("Slow")])
    flush(a, 10)
    a.item_data_load_result(100, True)
    flush(a, 5)
    assert a.tooltip_reads(100) == 0
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}
    assert a.item_load_requests().count(100) == 1


def test_not_loaded_then_next_session_captures():
    """[RED] A not_loaded id is retried next session and its skip is deleted on store."""
    a = _slow_100()
    flush(a, 26)
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}
    b = next_session(a, [100])
    stage(b, 100, [line("Slow")])
    b.login()
    flush(b, 3)
    assert stored(b, 100) == one("Slow")
    assert 100 not in (b.item_tooltip_skipped(BUILD) or {})


def test_late_cache_before_deadline_still_captures_and_leaves_no_skip():
    """[GUARD] An id that caches inside the 25-tick budget stores and is never skipped."""
    a = _slow_100()
    flush(a, 10)
    a.set_item_data_cached(100, True)
    flush(a, 3)
    flush(a, 30)
    assert stored(a) == one("Slow")
    assert a.item_tooltip_skipped() is None


def test_combat_ticks_do_not_advance_the_not_loaded_clock():
    """[RED] Ticks that return early in combat are not counted toward the 25."""
    a = _slow_100()
    flush(a)
    a.set_in_combat(True)
    flush(a, 40)
    a.set_in_combat(False)
    flush(a, 10)
    assert a.item_tooltip_skipped() is None
    flush(a, 20)
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}


def test_silent_uncached_ids_do_not_starve_cached_ones():
    """[RED] Twelve silent uncached ids all end not_loaded, the three cached ids store, and
    no id is requested twice."""
    ids = list(range(2770, 2785))
    a = walk(ids)
    for i in ids[:12]:
        stage(a, i, [line("x%d" % i)], cached=False)
    for i in ids[12:]:
        stage(a, i, [line("Item %d" % i)])
    a.login()
    flush(a, 90)
    assert skipped(a) == {i: "not_loaded" for i in ids[:12]}
    assert set(a.item_tooltips(BUILD) or {}) == set(ids[12:])
    reqs = a.item_load_requests()
    assert len(reqs) == 15 and len(set(reqs)) == 15


def test_plain_items_unaffected_by_not_loaded_machinery():
    """[GUARD] A plain cached item with no embedded item stores as before, no skip."""
    a = walk([100])
    stage(a, 100, [line("Copper Ore", leftColor={"r": 1.0, "g": 1.0, "b": 1.0})])
    a.login()
    flush(a, 3)
    assert a.item_load_requests() == [100]
    assert stored(a) == {"lines": {1: {"left": "Copper Ore", "leftColor": "ffffff"}}}
    assert a.item_tooltip_skipped() is None


# ══════════════════════════════════════════════════════════════════════════════
# D7: embedded products (walk)
# ══════════════════════════════════════════════════════════════════════════════
def _recipe(a, lines, product_cached=False, recipe=RECIPE):
    a.set_item_data_cached(recipe, True)
    a.set_item_data_cached(PRODUCT, product_cached)
    a.set_tooltip_data(recipe, lines)


PENDING = [line("Plans: Scarlet Soldier's Helmet"), nested(PRODUCT), placeholder(),
           spell_line(1224631)]
CLEAN = [line("Plans: Scarlet Soldier's Helmet"), nested(PRODUCT), spell_line(1224631)]
WHOLE = [line("Plans: Scarlet Soldier's Helmet"), nested(PRODUCT),
         line("Scarlet Soldier's Helmet"), line("Binds when equipped"),
         line("Head", rightText="Plate"), spell_line(1224631)]
WHOLE_STORED = {1: {"left": "Plans: Scarlet Soldier's Helmet"},
                2: {"left": "Scarlet Soldier's Helmet"},
                3: {"left": "Binds when equipped"},
                4: {"left": "Head", "right": "Plate"},
                5: {"left": USE}}


def test_recipe_product_requested_once_and_stored_only_when_product_cached():
    """[RED] The product is requested once on reading the nested line; the recipe is not
    stored while it is uncached, and is stored whole (block line stripped, survivors
    renumbered) once cached."""
    a = walk([RECIPE])
    _recipe(a, PENDING)
    a.login()
    flush(a, 8)
    assert a.item_load_requests() == [RECIPE, PRODUCT]
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped() is None
    a.set_item_data_cached(PRODUCT, True)
    a.set_tooltip_data(RECIPE, WHOLE)
    flush(a, 4)
    assert a.item_load_requests().count(PRODUCT) == 1
    assert stored_entry(a, RECIPE)["lines"] == WHOLE_STORED
    assert a.item_tooltip_skipped() is None


def test_host_keeps_reading_but_reads_do_not_count_while_product_unanswered():
    """[RED] While a named product is uncached and unanswered, the host is read every tick
    and does not hit the 25-attempt cap."""
    a = walk([RECIPE])
    _recipe(a, CLEAN)
    a.login()
    flush(a, 20)
    assert a.tooltip_reads(RECIPE) == 20
    assert a.item_load_requests() == [RECIPE, PRODUCT]
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped() is None


def test_nested_block_line_stripped_and_survivors_renumbered():
    """[RED] A product line with empty or nil text is never stored; survivors are
    renumbered 1..n."""
    a = walk([100])
    a.set_item_data_cached(200, True)
    stage(a, 100, [line("Pattern: Fine Leather Boots"), nested(200), line(""),
                   line("Binds when equipped"), nested(200, leftText=None), line("Feet")])
    a.login()
    flush(a, 3)
    assert stored_entry(a)["lines"] == {1: {"left": "Pattern: Fine Leather Boots"},
                                  2: {"left": ""},
                                  3: {"left": "Binds when equipped"},
                                  4: {"left": "Feet"}}
    assert a.item_load_requests().count(200) == 1


def test_product_line_with_text_is_stored_and_still_names_the_product():
    """[RED] A product line that carries text is an ordinary line, and still names (and
    requests) its product."""
    a = walk([100])
    a.set_item_data_cached(200, True)
    stage(a, 100, [line("Name"), nested(200, leftText="Teaches: Foo"), line("Tail")])
    a.login()
    flush(a, 3)
    assert a.item_load_requests() == [100, 200]
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "Teaches: Foo"},
                                  3: {"left": "Tail"}}


def test_placeholder_still_blocks_when_product_already_cached():
    """[RED] 0374 D5 still applies with a cached product: a placeholder blocks the store
    until replaced, and stability needs two equal reads."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, True)
    a.set_tooltip_sequence(100, [
        [line("Plans: X"), nested(200), line(RETRIEVING)],
        [line("Plans: X"), nested(200), line("Helmet"), line("Head")],
        [line("Plans: X"), nested(200), line("Helmet"), line("Head")]])
    a.login()
    flush(a)
    assert a.item_tooltips() is None
    flush(a)
    assert a.item_tooltips() is None
    flush(a)
    assert stored_entry(a)["lines"] == {1: {"left": "Plans: X"}, 2: {"left": "Helmet"},
                                  3: {"left": "Head"}}
    assert a.tooltip_reads(100) == 3


def test_recipe_stuck_on_placeholder_with_cached_product_records_placeholder():
    """[RED] 'placeholder' is reachable only when every product is cached: 25 counted
    reads, then the skip."""
    a = walk([100])
    a.set_item_data_cached(200, True)
    stage(a, 100, [line("Plans: X"), nested(200), line(RETRIEVING)])
    a.login()
    flush(a, 40)
    assert a.tooltip_reads(100) == 25
    assert skipped(a) == {100: "placeholder"}
    assert a.item_tooltips() is None


def test_product_already_cached_is_still_requested_once_and_recipe_stores():
    """[RED] A cached product is still requested exactly once; the recipe stores on its
    second equal read."""
    a = walk([RECIPE])
    _recipe(a, WHOLE, product_cached=True)
    a.login()
    flush(a, 2)
    assert a.item_load_requests() == [RECIPE, PRODUCT]
    assert stored_entry(a, RECIPE)["lines"] == WHOLE_STORED
    assert a.tooltip_reads(RECIPE) == 2


def test_recipe_flap_resets_stability_then_stores_final_read():
    """[RED] A pending first read then two whole reads: the store is the final read."""
    a = walk([RECIPE])
    a.set_item_data_cached(RECIPE, True)
    a.set_item_data_cached(PRODUCT, True)
    a.set_tooltip_sequence(RECIPE, [PENDING, WHOLE, WHOLE])
    a.login()
    flush(a, 4)
    assert stored_entry(a, RECIPE)["lines"] == WHOLE_STORED
    assert a.tooltip_reads(RECIPE) == 3


def test_product_not_found_records_not_found_against_recipe_key():
    """[RED] A refused product marks the HOST key 'not_found' (no product key), and the
    host is not read again."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, False)
    a.set_tooltip_data(100, [line("Plans: X"), nested(200), line(RETRIEVING)])
    a.login()
    flush(a, 2)
    reads = a.tooltip_reads(100)
    a.item_data_load_result(200, False)
    flush(a, 40)
    assert a.item_tooltip_skipped(BUILD) == {100: "not_found"}
    assert a.item_load_requests().count(200) == 1
    assert a.item_tooltips() is None
    assert a.tooltip_reads(100) == reads
    assert a.error_handler_calls() == []


def test_product_never_answers_records_not_loaded_on_recipe_at_product_tick_26():
    """[RED] The product's own clock starts at its request (tick 1): nothing after tick
    25, 'not_loaded' under the recipe key on tick 26, never under the product."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, False)
    a.set_tooltip_data(100, [line("Plans: X"), nested(200), line(RETRIEVING)])
    a.login()
    flush(a)
    flush(a, 24)
    assert a.item_tooltip_skipped() is None
    assert a.item_load_requests() == [100, 200]
    flush(a)
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}
    assert a.item_tooltips() is None


@pytest.mark.parametrize("lines", [
    [line("Plans: X"), nested(200), line(RETRIEVING)],
    [line("Plans: X"), nested(200), line("Use: y")],
], ids=["placeholder-present", "clean-stable"])
def test_product_reason_always_beats_placeholder_and_unstable(lines):
    """[RED] A silent product yields 'not_loaded' on the host, never 'placeholder', at any
    tick."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, False)
    a.set_tooltip_data(100, lines)
    a.login()
    for _ in range(40):
        flush(a)
        assert skipped(a).get(100) != "placeholder"
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}


def test_shared_product_requested_once_across_recipes_and_walk():
    """[RED] A product named by two recipes that is also a walk id is requested once."""
    a = walk([100, 101, 200])
    for i in (100, 101, 200):
        a.set_item_data_cached(i, True)
    a.set_tooltip_data(100, [line("Plans: A"), nested(200), line("Helm")])
    a.set_tooltip_data(101, [line("Plans: B"), nested(200), line("Helm")])
    a.set_tooltip_data(200, [line("Helm")])
    a.login()
    flush(a, 5)
    assert a.item_load_requests().count(200) == 1
    assert set(a.item_tooltips(BUILD) or {}) == {100, 101, 200}
    assert stored_entry(a, 100)["lines"] == {1: {"left": "Plans: A"}, 2: {"left": "Helm"}}
    assert stored_entry(a, 101)["lines"] == {1: {"left": "Plans: B"}, 2: {"left": "Helm"}}
    assert stored(a, 200) == one("Helm")


def test_same_product_named_twice_by_one_host_is_requested_once():
    """[RED] Two product lines naming the same item request it once and need it once."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, False)
    a.set_tooltip_data(100, [line("A"), nested(200), line("B"), nested(200)])
    a.login()
    flush(a, 6)
    assert a.item_load_requests().count(200) == 1


def test_two_products_each_requested_and_both_must_be_cached():
    """[RED] A host naming two products is stored only when both are cached."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(300, True)
    a.set_item_data_cached(301, False)
    a.set_tooltip_data(100, [line("Name"), nested(300), nested(301), line("x")])
    a.login()
    flush(a, 4)
    assert a.item_tooltips() is None
    assert a.item_load_requests().count(300) == 1
    assert a.item_load_requests().count(301) == 1
    a.set_item_data_cached(301, True)
    flush(a, 3)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "x"}}


def test_one_refused_product_marks_every_host_naming_it():
    """[RED] One refused product marks both hosts; the product id gets no entry."""
    a = walk([5001, 5002])
    for h in (5001, 5002):
        a.set_item_data_cached(h, True)
        a.set_tooltip_data(h, [line("Plans %d" % h), nested(PRODUCT)])
    a.set_item_data_cached(PRODUCT, False)
    a.login()
    flush(a, 2)
    a.item_data_load_result(PRODUCT, False)
    flush(a, 3)
    assert a.item_load_requests().count(PRODUCT) == 1
    assert skipped(a) == {5001: "not_found", 5002: "not_found"}


def test_refused_product_that_is_also_a_walk_id_gets_its_own_skip_too():
    """[RED] A product that is itself a walk id is recorded under its own key as well as
    under the host's."""
    a = walk([100, 200])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, False)
    a.set_tooltip_data(100, [line("Plans"), nested(200)])
    a.login()
    flush(a, 2)
    a.item_data_load_result(200, False)
    flush(a, 3)
    assert a.item_load_requests().count(200) == 1
    assert skipped(a) == {100: "not_found", 200: "not_found"}


def test_product_request_is_per_session_reload_requests_again():
    """[RED] reload() starts a new session: the product is requested again."""
    a = walk([RECIPE])
    _recipe(a, PENDING)
    a.login()
    flush(a, 3)
    a.reload()
    a.login()
    flush(a, 3)
    assert a.item_load_requests().count(PRODUCT) == 2


def test_recipe_skip_clears_when_next_session_completes_whole():
    """[RED] A product-refused recipe is retried next session and its skip deleted."""
    a = walk([RECIPE])
    _recipe(a, PENDING)
    a.login()
    flush(a, 2)
    a.item_data_load_result(PRODUCT, False)
    assert skipped(a) == {RECIPE: "not_found"}
    a.reload()
    a.login()
    a.set_item_data_cached(PRODUCT, True)
    a.set_tooltip_data(RECIPE, WHOLE)
    flush(a, 3)
    assert stored_entry(a, RECIPE)["lines"] == WHOLE_STORED
    assert RECIPE not in (a.item_tooltip_skipped(BUILD) or {})


def test_cyclic_and_self_naming_recipes_terminate_with_one_request_each():
    """[RED] Self-naming and mutually naming cached hosts store, each requested once."""
    a = walk([700, 701, 702])
    for i in (700, 701, 702):
        a.set_item_data_cached(i, True)
    a.set_tooltip_data(700, [line("Self"), nested(700)])
    a.set_tooltip_data(701, [line("A"), nested(702)])
    a.set_tooltip_data(702, [line("B"), nested(701)])
    a.login()
    flush(a, 8)
    for i in (700, 701, 702):
        assert a.item_load_requests().count(i) == 1
    assert set(a.item_tooltips(BUILD) or {}) == {700, 701, 702}
    assert stored_entry(a, 700)["lines"] == {1: {"left": "Self"}}


# ── which lines name a product ───────────────────────────────────────────────
def test_non_item_tooltip_type_is_not_requested_and_line_is_kept():
    """[GUARD] A line with another tooltipType requests nothing and is kept as text."""
    a = walk([100])
    stage(a, 100, [line("Name"), {"leftText": "Teaches Foo", "tooltipType": 1,
                                  "tooltipID": 300}])
    a.login()
    flush(a, 3)
    assert a.item_load_requests() == [100]
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "Teaches Foo"}}


def test_item_type_compared_against_client_enum_value_not_literal_zero():
    """[RED] The addon compares against Enum.TooltipDataType.Item, not a literal 0."""
    a = walk([100])
    a.set_tooltip_data_enum({"Item": 7, "Spell": 0})
    for i in (100, 200, 300):
        a.set_item_data_cached(i, True)
    a.set_tooltip_data(100, [line("Name"), nested(200, tooltipType=7),
                             {"leftText": "Spell embed", "tooltipType": 0, "tooltipID": 300},
                             line("Tail")])
    a.login()
    flush(a, 3)
    assert a.item_load_requests() == [100, 200]
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "Spell embed"},
                                  3: {"left": "Tail"}}


def test_item_type_zero_is_not_treated_as_falsy():
    """[RED] Item=0 on the beta: a product line with tooltipType 0 is requested."""
    a = walk([100])
    a.set_item_data_cached(100, True)
    a.set_item_data_cached(200, True)
    a.set_tooltip_data(100, [line("Name"), nested(200, tooltipType=0)])
    a.login()
    flush(a, 3)
    assert a.item_load_requests().count(200) == 1


@pytest.mark.parametrize("bad_id", ["777", 0, -7, None, 1.5], ids=repr)
def test_malformed_tooltip_id_requests_nothing_and_host_stores(bad_id):
    """[GUARD] A non-positive-integer tooltipID (string, 0, negative, nil, fractional) names
    no product: nothing is requested and the host stores normally."""
    a = walk([100])
    stage(a, 100, [line("Name"), {"leftText": "x", "tooltipType": 0, "tooltipID": bad_id}])
    a.login()
    flush(a, 3)
    assert a.item_load_requests() == [100]
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "x"}}
    assert a.error_handler_calls() == []


def test_secret_value_tooltip_id_is_ignored_without_error():
    """[GUARD] A secret-value tooltipID requests nothing, raises nothing, and the walk
    continues to the next id."""
    a = walk([100, 101])
    stage(a, 100, [line("Name"), {"leftText": "x", "tooltipType": 0,
                                  "tooltipID": a.g.MOCK.SECRET_VALUE}])
    stage(a, 101, [line("Plain")])
    a.login()
    flush(a, 4)
    assert a.item_load_requests() == [100, 101]
    assert stored(a, 101) == one("Plain")
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# D7: embedded products (link captures)
# ══════════════════════════════════════════════════════════════════════════════
def test_link_capture_requests_product_and_stores_only_when_cached():
    """[RED] A link naming an uncached product requests it (not the link's own item) and
    stores only once it is cached, block line stripped."""
    a = link_addon([line("Plans: X"), nested(200), line(RETRIEVING)])
    a.set_item_data_cached(200, False)
    a.login()
    flush(a, 6)
    assert a.item_load_requests() == [200]
    assert a.link_tooltips() is None
    a.set_item_data_cached(200, True)
    a.set_link_tooltip_data(LINK, [line("Plans: X"), nested(200), line("Helm"),
                                   line("Head")])
    flush(a, 4)
    assert a.link_tooltips(BUILD) == {ISTR: {1: {"left": "Plans: X"}, 2: {"left": "Helm"},
                                             3: {"left": "Head"}}}
    assert a.item_load_requests().count(200) == 1


def test_link_product_not_found_finishes_the_link_and_records_nothing():
    """[RED] A refused product finishes the link (never stored, not read again); ADR 0382
    D10: the 'not_found' skip is recorded nowhere."""
    a = link_addon([line("Plans: X"), nested(200), line(RETRIEVING)])
    a.set_item_data_cached(200, False)
    a.login()
    flush(a, 2)
    reads = a.link_reads(ISTR)
    a.item_data_load_result(200, False)
    flush(a, 40)
    assert "itemTooltipSkipped" not in a.db()   # ADR 0382 D10: a link's skip is not recorded
    assert a.link_tooltips() is None
    assert a.link_reads(ISTR) == reads


def test_link_product_never_answers_is_finished_at_tick_26_and_recorded_nowhere():
    """[RED] The product's clock applies to a link host: it is still read through tick 25 and
    finished on tick 26 (no further reads), never stored, and (ADR 0382 D10) its 'not_loaded'
    skip is recorded nowhere."""
    a = link_addon([line("Plans: X"), nested(200), line(RETRIEVING)])
    a.set_item_data_cached(200, False)
    a.login()
    flush(a, 5)
    early = a.link_reads(ISTR)
    flush(a, 20)
    assert a.link_reads(ISTR) > early          # still being read at tick 25
    flush(a)
    done_reads = a.link_reads(ISTR)
    flush(a, 15)
    assert a.link_reads(ISTR) == done_reads    # finished on tick 26: never read again
    assert a.link_tooltips() is None
    assert "itemTooltipSkipped" not in a.db()


def test_link_own_uncached_item_gets_no_not_loaded_timer():
    """[GUARD] A link's own item is never requested or timed out: it waits however long."""
    a = link_addon([line("Quarterstaff")], cached=False)
    a.login()
    flush(a, 40)
    assert "itemTooltipSkipped" not in a.db()
    assert a.link_reads(ISTR) == 0
    assert a.item_load_requests() == []
    a.set_item_data_cached(4566, True)
    flush(a, 2)
    assert list(a.link_tooltips(BUILD)) == [ISTR]


def test_walk_and_link_share_the_session_product_request_set():
    """[RED] A product named by a walk recipe and a link capture is requested once."""
    a = walk([RECIPE])
    _recipe(a, PENDING)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Plans"), nested(PRODUCT), line(RETRIEVING)])
    a.login()
    flush(a, 6)
    assert a.item_load_requests().count(PRODUCT) == 1


# ══════════════════════════════════════════════════════════════════════════════
# D7 gate: Enum.TooltipDataType
# ══════════════════════════════════════════════════════════════════════════════
def _inert_pair(**kw):
    a = walk([100], **kw)
    stage(a, 100, [line("A")])
    b = load_addon(client="forever", **kw)
    b.put_in_bag_link(0, 1, 4566, LINK)
    b.set_item_data_cached(4566, True)
    b.set_link_tooltip_data(LINK, [line("Quarterstaff")])
    return a, b


def _assert_inert(a, b):
    a.login()
    b.login()
    flush(a, 5)
    flush(b, 5)
    assert a.item_load_requests() == []
    assert a.tooltip_reads(100) == 0
    assert a.item_tooltips() is None
    assert "itemTooltipStrings" not in a.db()
    assert "itemTooltipSkipped" not in a.db()
    assert a.error_handler_calls() == []
    assert "linkTooltips" not in b.db()
    assert b.link_reads(ISTR) == 0
    assert "itemTooltipStrings" not in b.db()
    assert b.error_handler_calls() == []
    assert b.char()["bags"]["containers"][0]["slots"][1]["link"] == LINK


def test_without_enum_tooltipdatatype_walk_and_links_do_nothing():
    """[RED] A client with no Enum.TooltipDataType walks nothing and captures no link."""
    _assert_inert(*_inert_pair(absent_api=("Enum.TooltipDataType",)))


@pytest.mark.parametrize("members", [{"Spell": 1}, {"Item": "0", "Spell": 1}],
                         ids=["no-item-member", "item-not-a-number"])
def test_enum_without_numeric_item_member_does_nothing(members):
    """[RED] The gate is Enum.TooltipDataType.Item being a number."""
    a, b = _inert_pair()
    a.set_tooltip_data_enum(members)
    b.set_tooltip_data_enum(members)
    _assert_inert(a, b)


