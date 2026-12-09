"""Host-side specs for ADR 0374 ("a captured tooltip is complete, and covers every item the
game has"), the Lua addon half, authored by red-phase (ADR 0139) from the synthesized
test plan `0374_red_plan.md` (PART L, tests 1-64).

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`). ADR 0382 MIGRATION (red-phase, issue #78): the item walk is
Ironledger_Walk's own, so its tooltips, skips and client strings are asserted in
`Ironledger_WalkDB.walks.item_tooltips` (`data` / `skipped` / `strings`, read through the harness
accessors `item_tooltips()` / `item_tooltip_skipped()` / `item_tooltip_strings()`); the
held-item link queue stays Ironledger_Capture's (`linkTooltips`), and a link's skip or strings
are recorded nowhere (D10). Every behavioural assertion is kept. No addon code is written or
edited here (green-phase's job).

Harness additions this pass makes (all in `tests/wow_addon_harness.py`, defaulting so
every existing spec keeps its result): the seven client globals on the forever boot,
`C_Item.GetItem{Name,Quality,Icon}ByID`, `C_Spell.IsSpellDataCached` /
`RequestLoadSpellData`, `C_TooltipInfo.GetHyperlink` (forever-only, existence-gated),
a table-backed `GetInventoryItemLink`, and `Addon.set_client_string` / `set_item_meta` /
`set_item_use_spell` / `set_spell_data_cached` / `spell_load_requests` /
`set_tooltip_sequence` / `tooltip_reads` / `set_link_tooltip_data` /
`set_link_tooltip_sequence` / `link_reads` / `set_equipped_link` / `put_in_bag_link` /
`item_tooltip_skipped` / `item_tooltip_strings` / `link_tooltips`.

Timing model the plan fixes: one `flush_tickers()` is one tick; a cached item is
requested and read (attempt 1) in the same tick; a read is STORED only when it equals the
previous read, so a stable cached item stores on its second attempt.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import Addon, load_addon

WHITE = {"r": 1.0, "g": 1.0, "b": 1.0}
BUILD = "69913"
CATALOG_KEY = "1.60.1"
RETRIEVING = "Retrieving item information"
S = Addon.FOREVER_CLIENT_STRINGS
UNKNOWN = S["TRANSMOGRIFY_TOOLTIP_APPEARANCE_UNKNOWN"]
KNOWN = S["TRANSMOGRIFY_TOOLTIP_APPEARANCE_KNOWN"]
ITEM_UNKNOWN = S["TRANSMOGRIFY_TOOLTIP_ITEM_UNKNOWN_APPEARANCE_KNOWN"]

LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR = "item:4566::::::::16:1490:::1:12918"
LINK2 = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12734|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR2 = "item:4566::::::::16:1490:::1:12734"
GREEN = {"r": 30 / 255, "g": 1.0, "b": 0.0}


def line(text, **kw):
    return {"leftText": text, **kw}


def flush(a, n=1):
    for _ in range(n):
        a.flush_tickers()


def walk(ids=(100,), **kw):
    """A forever boot with a finished Item list walk (ADR 0412 D1)."""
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


# ══════════════════════════════════════════════════════════════════════════════
# Timing / completeness
# ══════════════════════════════════════════════════════════════════════════════
def test_first_read_never_stores_second_equal_read_does():
    """[RED] A first read is never stored (it has no previous read to equal); the
    second equal read stores."""
    a = walk()
    stage(a, 100, [line("Copper Ore", leftColor=WHITE)])
    a.login()
    flush(a)
    assert a.item_tooltips() is None
    assert a.tooltip_reads(100) == 1
    flush(a)
    assert stored(a, 100) == {
        "lines": {1: {"left": "Copper Ore", "leftColor": "ffffff"}}}
    assert a.tooltip_reads(100) == 2


def test_late_loading_line_defers_store_until_two_equal_reads():
    """[RED] A line that loads in on the second read defers the store until two
    consecutive reads agree."""
    a = walk()
    a.set_item_data_cached(100, True)
    potion = [line("Potion")]
    full = [line("Potion"), line("Use: Restores 70 health.")]
    a.set_tooltip_sequence(100, [potion, full])
    a.login()
    flush(a)
    assert a.item_tooltips() is None
    flush(a)
    assert a.item_tooltips() is None
    flush(a)
    assert stored_entry(a)["lines"] == {1: {"left": "Potion"},
                                  2: {"left": "Use: Restores 70 health."}}


def test_flap_then_stabilise_stores_final_read_and_stops_reading():
    """[RED] Flapping reads store the final stable read, and reading then stops."""
    a = walk()
    a.set_item_data_cached(100, True)
    a.set_tooltip_sequence(100, [[line("Loading")], [line("Use: Heal 100")],
                                 [line("Use: Heal 100")]])
    a.login()
    flush(a, 6)
    assert stored_entry(a)["lines"] == {1: {"left": "Use: Heal 100"}}
    assert a.tooltip_reads(100) == 3


def test_price_or_colour_change_counts_as_unstable():
    """[RED] Whole-record equality: a changed price between reads is unstable."""
    a = walk()
    a.set_item_data_cached(100, True)

    def sell(price):
        return [line("Name"), line("Sell Price:", price=price)]

    a.set_tooltip_sequence(100, [sell(100), sell(200), sell(200)])
    a.login()
    flush(a, 6)
    assert stored_entry(a)["lines"][2] == {"left": "Sell Price:", "price": 200}
    assert a.tooltip_reads(100) == 3


def test_event_read_is_an_attempt_and_cannot_store_alone():
    """[RED] ITEM_DATA_LOAD_RESULT performs one attempt exactly like a tick: it can
    never store on a first read, and a second event stores."""
    a = walk()
    a.login()
    flush(a)   # requests 100 (uncached)
    a.set_item_data_cached(100, True)
    a.set_tooltip_data(100, [line("A")])
    a.item_data_load_result(100, True)
    assert a.item_tooltips() is None
    assert a.tooltip_reads(100) == 1
    a.item_data_load_result(100, True)
    assert stored(a) == one("A")
    assert a.item_load_requests().count(100) == 1


def test_uncached_item_never_consumes_attempts():
    """[RED] An item that is not cached consumes no attempt. ADR 0376 D3 ends the indefinite
    wait: an uncached, unanswered id is recorded 'not_loaded' on tick request+25, is not stored
    this session even if it caches later, and a fresh session captures it."""
    a = walk()
    stage(a, 100, [line("A")], cached=False)
    a.login()
    flush(a, 60)
    assert a.tooltip_reads(100) == 0
    assert a.item_tooltip_skipped(BUILD) == {100: "not_loaded"}
    a.set_item_data_cached(100, True)
    flush(a, 5)
    assert a.tooltip_reads(100) == 0
    assert stored(a) is None
    b = load_addon(client="forever", item_list=[100],
                   saved_vars=a.saved_vars(), start_walk=True)
    stage(b, 100, [line("A")])
    b.login()
    flush(b, 5)
    assert stored(b) == one("A")


def test_combat_ticks_consume_no_attempts_and_keep_previous_read():
    """[RED] A tick in combat consumes no attempt and keeps the previous read."""
    a = walk()
    stage(a, 100, [line("A")])
    a.login()
    flush(a)
    a.set_in_combat(True)
    flush(a, 3)
    a.set_in_combat(False)
    flush(a)
    assert a.tooltip_reads(100) == 2
    assert stored(a) == one("A")


# ══════════════════════════════════════════════════════════════════════════════
# Spell check
# ══════════════════════════════════════════════════════════════════════════════
def test_uncached_use_spell_blocks_and_is_requested_once():
    """[RED] An uncached use spell blocks the store and is requested once per
    session; once cached the item stores."""
    a = walk()
    a.set_item_use_spell(100, 774)
    stage(a, 100, [line("Potion"), line("Use: heals")])
    a.login()
    flush(a, 6)
    assert a.item_tooltips() is None
    assert a.spell_load_requests() == [774]
    a.set_spell_data_cached(774)
    flush(a, 2)
    assert stored(a) is not None
    assert a.spell_load_requests() == [774]


def test_cached_use_spell_stores_without_request():
    """[RED] A use spell that is already cached stores with no spell request."""
    a = walk()
    a.set_item_use_spell(100, 774)
    a.set_spell_data_cached(774)
    stage(a, 100, [line("Potion")])
    a.login()
    flush(a, 2)
    assert stored(a) == one("Potion")
    assert a.spell_load_requests() == []


def test_item_without_use_spell_never_touches_spell_apis():
    """[RED] An item with no use spell stores and never calls the spell request."""
    a = walk()
    stage(a, 100, [line("Ore")])
    a.login()
    flush(a, 2)
    assert stored(a) == one("Ore")
    assert a.spell_load_requests() == []


def test_loaded_spell_with_empty_description_is_complete():
    """[RED] A loaded spell whose description is empty ('Use: ') is complete."""
    a = walk()
    a.set_item_use_spell(100, 774)
    a.set_spell_data_cached(774)
    stage(a, 100, [line("Name"), line("Use: ")])
    a.login()
    flush(a, 2)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "Use: "}}


def test_getitemspell_nil_id_is_no_spell():
    """[RED] A GetItemSpell answer with a nil id counts as no spell."""
    a = walk()
    a.set_item_use_spell(100, None, "Heal")
    stage(a, 100, [line("Heal")])
    a.login()
    flush(a, 4)
    assert stored(a) == one("Heal")
    assert a.spell_load_requests() == []
    assert a.error_handler_calls() == []


def test_getitemspell_raising_does_not_unwind_neighbours():
    """[RED] A raising GetItemSpell is guarded: the neighbouring item still stores and
    nothing reaches the error handler."""
    a = walk([2770, 4969])
    a.set_item_spell_error(2770)
    stage(a, 2770, [line("Copper Ore")])
    stage(a, 4969, [line("Fortified Bindings")])
    a.login()
    flush(a, 40)
    assert stored(a, 4969) == one("Fortified Bindings")
    assert a.error_handler_calls() == []


@pytest.mark.parametrize("api", ["C_Spell.IsSpellDataCached",
                                 "C_Spell.RequestLoadSpellData",
                                 "C_Item.GetItemSpell"])
def test_walk_inert_without_spell_cache_api(api):
    """[RED] A client missing any walk-required spell API walks nothing: no requests,
    no strings record, no error."""
    a = walk(absent_api=(api,))
    stage(a, 100, [line("A")])
    a.login()
    flush(a, 5)
    assert a.item_load_requests() == []
    assert a.item_tooltips() is None
    assert "itemTooltipStrings" not in a.db()
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# Placeholder
# ══════════════════════════════════════════════════════════════════════════════
def test_placeholder_line_blocks_until_replaced():
    """[RED] A line equal to RETRIEVING_ITEM_INFO blocks the store until replaced."""
    a = walk()
    a.set_client_string("RETRIEVING_ITEM_INFO", "Zzz-Retrieving-Zzz")
    stage(a, 100, [line("Name"), line("Zzz-Retrieving-Zzz")])
    a.login()
    flush(a, 3)
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped() is None
    a.set_tooltip_data(100, [line("Name"), line("Recipe: Real")])
    flush(a, 2)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "Recipe: Real"}}


def test_placeholder_compared_to_global_not_english():
    """[RED] The placeholder is the client's own string, not a hard-coded English one."""
    a = walk([100, 200])
    a.set_client_string("RETRIEVING_ITEM_INFO", "Abruf laeuft")
    stage(a, 100, [line("Abruf laeuft")])
    stage(a, 200, [line(RETRIEVING)])
    a.login()
    flush(a, 40)
    assert stored(a, 200) == one(RETRIEVING)
    assert stored(a, 100) is None
    assert skipped(a).get(100) == "placeholder"


def test_placeholder_in_right_text_fails():
    """[RED] A placeholder in the RIGHT text fails the check too."""
    a = walk()
    stage(a, 100, [line("Use:", rightText=RETRIEVING)])
    a.login()
    flush(a, 40)
    assert stored(a) is None
    assert skipped(a).get(100) == "placeholder"


def test_placeholder_is_exact_equality():
    """[RED] Only exact equality is a placeholder, never a substring."""
    a = walk()
    stage(a, 100, [line(RETRIEVING + " (stale)"), line("Mail")])
    a.login()
    flush(a, 5)
    assert stored_entry(a)["lines"] == {1: {"left": RETRIEVING + " (stale)"},
                                  2: {"left": "Mail"}}


def test_missing_placeholder_global_disables_only_that_check():
    """[RED] A nil RETRIEVING_ITEM_INFO disables only the placeholder test: stability
    still applies, and the global is reported missing."""
    a = walk([100, 200])
    a.set_client_string("RETRIEVING_ITEM_INFO", None)
    stage(a, 100, [line(RETRIEVING)])
    a.set_item_data_cached(200, True)
    a.set_tooltip_sequence(200, [[line("A")], [line("B")]])
    a.login()
    flush(a, 6)
    assert stored(a, 100) == one(RETRIEVING)
    assert stored(a, 200) == one("B")
    rec = a.item_tooltip_strings(BUILD)
    assert rec is not None, "the walk record holds no strings"
    assert rec["missing"] == ["RETRIEVING_ITEM_INFO"]
    assert "RETRIEVING_ITEM_INFO" not in rec["values"]


def test_empty_string_global_is_missing():
    """[RED] An empty-string global is MISSING: a blank line is not a placeholder."""
    a = walk()
    a.set_client_string("RETRIEVING_ITEM_INFO", "")
    stage(a, 100, [line("Name"), line(""), line("Mail")])
    a.login()
    flush(a, 5)
    entry = stored_entry(a)
    assert entry is not None
    lefts = [ln.get("left") for ln in entry["lines"].values()]
    assert "Name" in lefts and "Mail" in lefts
    assert "RETRIEVING_ITEM_INFO" in (a.item_tooltip_strings(BUILD) or {}).get("missing", ())
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# Cap and skipped record
# ══════════════════════════════════════════════════════════════════════════════
def _distinct(n):
    return [[line("R%d" % i)] for i in range(1, n + 1)]


def test_never_stable_skipped_after_exactly_25_reads():
    """[RED] A never-stable item is read exactly 25 times, then skipped as 'unstable'."""
    a = walk()
    a.set_item_data_cached(100, True)
    a.set_tooltip_sequence(100, _distinct(60))
    a.login()
    flush(a, 40)
    assert a.tooltip_reads(100) == 25
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped(BUILD) == {100: "unstable"}
    assert a.item_load_requests().count(100) == 1


def test_attempt_25_boundary():
    """[RED] The 25th attempt can still store (24 distinct reads, then a repeat); a 25th
    that differs is skipped."""
    a = walk()
    a.set_item_data_cached(100, True)
    a.set_tooltip_sequence(100, _distinct(24) + [[line("R24")]])
    a.login()
    flush(a, 40)
    assert stored(a) == one("R24")
    assert a.tooltip_reads(100) == 25
    assert 100 not in skipped(a)

    b = walk()
    b.set_item_data_cached(100, True)
    b.set_tooltip_sequence(100, _distinct(25) + [[line("R25")]])
    b.login()
    flush(b, 40)
    assert stored(b) is None
    assert b.tooltip_reads(100) == 25
    assert skipped(b).get(100) == "unstable"


def test_placeholder_forever_records_placeholder():
    """[RED] A tooltip stuck on the placeholder records 'placeholder' after 25 reads."""
    a = walk()
    stage(a, 100, [line("Recipe"), line(RETRIEVING)])
    a.login()
    flush(a, 40)
    assert skipped(a).get(100) == "placeholder"
    assert a.tooltip_reads(100) == 25


def test_skipped_names_last_failed_check():
    """[RED] The skipped token is the check that failed on the LAST attempt."""
    a = walk()
    a.set_item_use_spell(100, 774)
    a.set_item_data_cached(100, True)
    a.set_tooltip_sequence(100, _distinct(19))
    a.login()
    flush(a, 19)
    a.set_spell_data_cached(774)
    a.set_tooltip_data(100, [line("Name"), line(RETRIEVING)])
    flush(a, 6)
    assert a.tooltip_reads(100) == 25
    assert skipped(a).get(100) == "placeholder"


def test_spell_never_cached_records_spell():
    """[RED] A use spell that never caches records 'spell'."""
    a = walk()
    a.set_item_use_spell(100, 774)
    stage(a, 100, [line("Potion")])
    a.login()
    flush(a, 40)
    assert skipped(a).get(100) == "spell"


def test_nil_tooltip_answer_records_no_tooltip_after_25():
    """[RED] A cached item whose tooltip answer is nil records 'no_tooltip' after 25
    attempts."""
    a = walk()
    stage(a, 100, None)
    a.login()
    flush(a, 40)
    assert a.tooltip_reads(100) == 25
    assert skipped(a).get(100) == "no_tooltip"


def test_skipped_not_retried_this_session_retried_next_and_cleared():
    """[RED] A skipped key is never read again this session, is re-walked in the next
    session, and storing it deletes its skipped entry."""
    a = walk()
    a.set_item_data_cached(100, True)
    a.set_tooltip_sequence(100, _distinct(60))
    a.login()
    flush(a, 30)
    assert skipped(a).get(100) == "unstable"
    flush(a, 10)
    assert a.tooltip_reads(100) == 25
    a.reload()
    a.login()
    a.set_tooltip_data(100, [line("Fine")])
    flush(a, 2)
    assert stored(a) == one("Fine")
    assert 100 not in (a.item_tooltip_skipped(BUILD) or {})


def test_secret_line_skips_without_record():
    """[GUARD] A secret value in a line drops the item silently: no store, no skipped
    record, no error."""
    a = walk()
    stage(a, 100, [{"leftText": a.g.MOCK.SECRET_VALUE}])
    a.login()
    flush(a, 40)
    assert a.item_tooltips() is None
    assert a.item_tooltip_skipped() is None
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# D2 meta
# ══════════════════════════════════════════════════════════════════════════════
def test_entry_carries_name_quality_icon():
    """[RED] The entry carries name, quality and icon beside the wrapped lines."""
    a = walk([4969])
    a.set_item_meta(4969, "Fortified Bindings", 2, 134583)
    stage(a, 4969, [line("Fortified Bindings", leftColor=WHITE), line("Wrist")])
    a.login()
    flush(a, 2)
    assert stored(a, 4969) == {
        "name": "Fortified Bindings", "quality": 2, "icon": 134583,
        "lines": {1: {"left": "Fortified Bindings", "leftColor": "ffffff"},
                  2: {"left": "Wrist"}}}


def test_quality_zero_kept_nil_and_empty_name_omitted():
    """[RED] Quality 0 is preserved; an empty name and a nil icon are omitted."""
    a = walk()
    a.set_item_meta(100, name="", quality=0, icon=None)
    stage(a, 100, [line("Name")])
    a.login()
    flush(a, 2)
    assert stored(a) == {"quality": 0, "lines": {1: {"left": "Name"}}}


def test_meta_read_at_store_time():
    """[RED] name/quality/icon are read at the moment of storing, not at first read."""
    a = walk()
    a.set_item_meta(100, "Old", 1, 1)
    stage(a, 100, [line("Name")])
    a.login()
    flush(a)
    a.set_item_meta(100, "New", 3, 2)
    flush(a)
    entry = stored_entry(a)
    assert (entry["name"], entry["quality"], entry["icon"]) == ("New", 3, 2)


def test_missing_meta_apis_do_not_block_capture():
    """[RED] A client without the three meta accessors still captures the lines."""
    a = walk(absent_api=("C_Item.GetItemNameByID", "C_Item.GetItemQualityByID",
                         "C_Item.GetItemIconByID"))
    a.set_item_meta(100, "Name", 2, 5)
    stage(a, 100, [line("Name")])
    a.login()
    flush(a, 2)
    assert stored(a) == one("Name")
    assert a.error_handler_calls() == []


def test_secret_meta_drops_item():
    """[RED] A secret value in the item name drops the whole item silently."""
    a = walk()
    a.set_item_meta(100, name=a.g.MOCK.SECRET_VALUE, quality=1, icon=2)
    stage(a, 100, [line("Name")])
    a.login()
    flush(a, 3)
    assert a.item_tooltips() is None
    assert a.error_handler_calls() == []


# ══════════════════════════════════════════════════════════════════════════════
# D7 appearance lines
# ══════════════════════════════════════════════════════════════════════════════
def test_appearance_lines_dropped_and_renumbered():
    """[RED] The three transmog appearance lines are dropped and survivors renumbered."""
    a = walk()
    stage(a, 100, [line("Name"), line(UNKNOWN), line("Mail"), line(ITEM_UNKNOWN),
                   line(KNOWN), line("Sell Price:", price=5)])
    a.login()
    flush(a, 2)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": "Mail"},
                                  3: {"left": "Sell Price:", "price": 5}}


def test_appearance_drop_is_exact_equality():
    """[RED] Only an exact match is dropped; the same text with a suffix stays."""
    a = walk()
    stage(a, 100, [line("Name"), line(UNKNOWN + " (extra)"), line(UNKNOWN)])
    a.login()
    flush(a, 2)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"},
                                  2: {"left": UNKNOWN + " (extra)"}}


def test_appearance_flip_does_not_break_stability():
    """[RED] An unknown-to-known appearance flip between reads does not count as
    unstable, because the lines are filtered before comparison."""
    a = walk()
    a.set_item_data_cached(100, True)
    a.set_tooltip_sequence(100, [[line("Name"), line(UNKNOWN)],
                                 [line("Name"), line(KNOWN)]])
    a.login()
    flush(a, 6)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}}
    assert a.tooltip_reads(100) == 2


def test_missing_transmog_global_keeps_only_its_line():
    """[RED] A nil transmog global keeps only its own line; the others are still dropped."""
    a = walk()
    a.set_client_string("TRANSMOGRIFY_TOOLTIP_APPEARANCE_KNOWN", None)
    stage(a, 100, [line("Name"), line(UNKNOWN), line(KNOWN)])
    a.login()
    flush(a, 2)
    assert stored_entry(a)["lines"] == {1: {"left": "Name"}, 2: {"left": KNOWN}}
    assert (a.item_tooltip_strings(BUILD) or {}).get("missing") == [
        "TRANSMOGRIFY_TOOLTIP_APPEARANCE_KNOWN"]


def test_only_appearance_lines_records_no_tooltip():
    """[RED] A tooltip that filters to nothing fails 'no_tooltip'."""
    a = walk()
    stage(a, 100, [line(UNKNOWN)])
    a.login()
    flush(a, 40)
    assert stored(a) is None
    assert skipped(a).get(100) == "no_tooltip"


# ══════════════════════════════════════════════════════════════════════════════
# Strings record
# ══════════════════════════════════════════════════════════════════════════════
def test_strings_record_all_seven_values():
    """[RED] The walk writes the seven client strings, none missing."""
    a = walk()
    stage(a, 100, [line("A")], cached=False)
    a.login()
    flush(a)
    rec = a.item_tooltip_strings(BUILD)
    assert rec is not None, "the walk record holds no strings"
    assert rec is not None
    assert rec["values"] == S
    assert len(rec["missing"]) == 0


def test_missing_effect_globals_reported_sorted():
    """[RED] Nil effect-trigger globals are reported missing, sorted."""
    a = walk()
    gone = ["ITEM_SPELL_TRIGGER_ONUSE", "ITEM_SPELL_TRIGGER_ONEQUIP",
            "ITEM_SPELL_TRIGGER_ONPROC"]
    for name in gone:
        a.set_client_string(name, None)
    stage(a, 100, [line("A")], cached=False)
    a.login()
    flush(a)
    rec = a.item_tooltip_strings(BUILD)
    assert rec is not None, "the walk record holds no strings"
    assert rec["missing"] == sorted(gone)
    assert rec["values"] == {k: v for k, v in S.items() if k not in gone}


def test_all_globals_missing_no_crash():
    """[RED] With all seven globals nil the walk still stores and reports them all."""
    a = walk()
    for name in S:
        a.set_client_string(name, None)
    stage(a, 100, [line("A")])
    a.login()
    flush(a, 2)
    assert stored(a) == one("A")
    rec = a.item_tooltip_strings(BUILD)
    assert rec is not None, "the walk record holds no strings"
    assert rec["missing"] == sorted(S)
    assert not rec.get("values")
    assert a.error_handler_calls() == []


@pytest.mark.parametrize("kwargs", [
    dict(client="forever"),
    dict(client="forever", item_list=[1], item_list_receipt="old_build"),
])
def test_no_strings_record_when_nothing_starts(kwargs):
    """[GUARD] No walk and no link queue starting means no strings or skipped section."""
    a = load_addon(**kwargs, start_walk=True)
    a.login()
    flush(a, 3)
    assert "itemTooltipStrings" not in a.db()
    assert "itemTooltipSkipped" not in a.db()
    assert a.ironledger_walk_walk() is None   # ADR 0382: nothing starting writes no walk record


def test_strings_follow_the_newest_builds_walk():
    """[RED] ADR 0382 D3/D8: the strings record lives with the walk, so a walk on a new
    build REPLACES the old build's record (the old two-builds-coexist section is gone)."""
    a = walk()
    stage(a, 100, [line("A")], cached=False)
    a.login()
    flush(a)
    assert a.item_tooltip_strings(BUILD) is not None
    b = load_addon(client="forever", item_list=[100],
                   saved_vars=a.saved_vars(), start_walk=True)
    b.set_build_info("1.60.1", "70200", "Sep 20 2026", 16001)
    b.set_item_list([100])   # the Item list walk, finished on the new build too
    b.login()
    flush(b)
    assert b.item_tooltip_strings("70200") is not None
    assert b.item_tooltip_strings(BUILD) is None
    assert b.ironledger_walk_walk()["build"] == "1.60.1.70200"


# ══════════════════════════════════════════════════════════════════════════════
# Per-build / resume
# ══════════════════════════════════════════════════════════════════════════════
def test_reload_does_not_rerequest_stored_ids():
    """[RED] Ids already stored for the build are not re-requested or re-read."""
    a = walk()
    stage(a, 100, [line("Name")])
    a.login()
    flush(a, 3)
    first = stored(a)
    assert first == one("Name")
    b = load_addon(client="forever", item_list=[100],
                   saved_vars=a.saved_vars(), start_walk=True)
    stage(b, 100, [line("Name")])
    b.login()
    flush(b, 3)
    assert b.item_load_requests() == []
    assert b.tooltip_reads(100) == 0
    assert stored(b, 100) == first


def test_legacy_shape_entry_on_the_same_build_is_recaptured():
    """[RED] A 0345-shape entry (the bare line array, never checked for completeness)
    already saved for the running build does not count as stored: the walk requests and
    recaptures it, and the complete capture replaces it in the new shape. Measured on the
    beta 2026-10-08: ~19,200 legacy entries saved earlier on build 70291 were skipped,
    leaving Minor Healing Potion and its kind half-built."""
    legacy = {1: {"left": "Minor Healing Potion"}, 2: {"left": "Sell Price:", "price": 5}}
    a = load_addon(client="forever", item_list=[100],
                   saved_vars={"Ironledger_WalkDB": {"walks": {"item_tooltips": {
                       "build": "1.60.1." + BUILD, "shape": 2, "count": 1,
                       "data": {100: legacy}}}}}, start_walk=True)
    stage(a, 100, [line("Minor Healing Potion"), line("Use: Restores 70 to 90 health.")])
    a.login()
    flush(a, 3)
    assert a.item_load_requests() == [100]
    assert stored(a) == {"lines": {1: {"left": "Minor Healing Potion"},
                                   2: {"left": "Use: Restores 70 to 90 health."}}}


def test_walk_batch_regression():
    """[RED] The 10-per-tick batch with two-read stabilisation: tick1 requests 10, tick2
    stores those 10 and requests the 11th, tick3 stores all 11."""
    ids = list(range(2770, 2781))
    a = walk(ids)
    for i in ids:
        stage(a, i, [line("Item %d" % i)])
    a.login()
    flush(a)
    assert len(a.item_load_requests()) == 10
    assert a.item_tooltips() is None
    flush(a)
    assert len(a.item_load_requests()) == 11
    assert set(a.item_tooltips(BUILD) or {}) == set(ids[:10])
    flush(a)
    assert set(a.item_tooltips(BUILD) or {}) == set(ids)


# ══════════════════════════════════════════════════════════════════════════════
# D9 links
# ══════════════════════════════════════════════════════════════════════════════
def link_addon(link=LINK, lines=None, bag=(0, 1), item_id=4566, cached=True, **kw):
    """A forever boot (no item catalog) with `link` in a bag slot and its tooltip staged."""
    a = load_addon(client="forever", **kw)
    a.put_in_bag_link(bag[0], bag[1], item_id, link)
    a.set_item_data_cached(item_id, cached)
    a.set_link_tooltip_data(link, lines if lines is not None else [line("Quarterstaff")])
    return a


def test_bag_link_stored_under_item_string():
    """[RED] A bag link's tooltip is stored under its verbatim item string, with no item
    load request."""
    a = link_addon(lines=[line("Sturdy Quarterstaff of Magic", leftColor=GREEN),
                          line("+3 Intellect")])
    a.login()
    flush(a, 2)
    assert a.link_tooltips(BUILD) == {ISTR: {
        1: {"left": "Sturdy Quarterstaff of Magic", "leftColor": "1eff00"},
        2: {"left": "+3 Intellect"}}}
    assert a.item_load_requests() == []


def test_link_queued_once_per_distinct_link_per_session():
    """[RED] A link seen in two bag slots and an equipment slot, across repeated
    snapshots, is queued once: exactly the 2 reads that complete it."""
    a = link_addon()
    a.put_in_bag_link(0, 2, 4566, LINK)
    a.set_equipped_link(16, LINK)
    a.login()
    a.bag_update()
    a.bag_update()
    a.equipment_changed()
    flush(a, 10)
    assert a.link_reads(ISTR) == 2
    assert set(a.link_tooltips(BUILD)) == {ISTR}


def test_new_link_after_completion_gets_own_reads():
    """[RED] A link captured after another completed gets its own reads; the first is
    not re-read."""
    a = link_addon()
    a.login()
    flush(a, 10)
    assert a.link_reads(ISTR) == 2
    a.put_in_bag_link(0, 3, 4566, LINK2)
    a.set_link_tooltip_data(LINK2, [line("Other")])
    a.bag_update()
    flush(a, 3)
    assert a.link_reads(ISTR) == 2
    assert a.link_reads(ISTR2) == 2
    assert a.link_tooltips(BUILD)[ISTR2] == {1: {"left": "Other"}}


def test_distinct_bonus_ids_distinct_keys():
    """[RED] Links differing only in bonus ids are separate keys with their own lines."""
    a = link_addon(lines=[line("Variant A")])
    a.put_in_bag_link(0, 2, 4566, LINK2)
    a.set_link_tooltip_data(LINK2, [line("Variant B")])
    a.login()
    flush(a, 4)
    assert a.link_tooltips(BUILD) == {ISTR: {1: {"left": "Variant A"}},
                                      ISTR2: {1: {"left": "Variant B"}}}


def test_same_item_string_different_name_is_one_key():
    """[RED] Two links sharing the item segment but not the display name or colour are
    one key."""
    other = "|cff0070dd|Hitem:4566::::::::16:1490:::1:12918|h[Another Name]|h|r"
    a = link_addon()
    a.put_in_bag_link(0, 2, 4566, other)
    a.login()
    flush(a, 4)
    assert list(a.link_tooltips(BUILD)) == [ISTR]


def test_equipped_link_captured():
    """[RED] An equipped item's link is captured on an equipment change."""
    link = "|cff1eff00|Hitem:14113::::::::16:1490:::1:12734|h[Aboriginal Sash of Magic]|h|r"
    a = load_addon(client="forever")
    a.set_equipped_link(6, link)
    a.set_item_data_cached(14113, True)
    a.set_link_tooltip_data(link, [line("Aboriginal Sash of Magic")])
    a.login()
    a.equipment_changed()
    flush(a, 2)
    assert a.link_tooltips(BUILD) == {
        "item:14113::::::::16:1490:::1:12734": {1: {"left": "Aboriginal Sash of Magic"}}}


def test_bank_link_captured():
    """[RED] A bank slot's link is captured when the bank opens."""
    a = link_addon(bag=(6, 1))
    a.login()
    a.fire("BANKFRAME_OPENED")
    flush(a, 2)
    assert list(a.link_tooltips(BUILD)) == [ISTR]


def test_link_follows_d5_d7():
    """[RED] A link tooltip obeys the same checks as a walked item: an uncached use spell
    blocks it, and appearance lines are dropped."""
    a = link_addon(lines=[line("Sturdy"), line("Use: x"), line(UNKNOWN)])
    a.set_item_use_spell(4566, 2000)
    a.login()
    flush(a, 4)
    assert a.link_tooltips() is None
    assert a.spell_load_requests() == [2000]
    a.set_spell_data_cached(2000)
    flush(a, 2)
    assert a.link_tooltips(BUILD)[ISTR] == {1: {"left": "Sturdy"},
                                            2: {"left": "Use: x"}}


def test_link_placeholder_skipped_and_recorded_by_item_string():
    """[RED] A link stuck on the placeholder is capped at 25 reads and recorded under
    its item string."""
    a = link_addon(lines=[line(RETRIEVING)])
    a.login()
    flush(a, 40)
    assert a.link_tooltips() is None
    assert a.link_reads(ISTR) == 25
    # ADR 0382 D10: a link's skip is recorded nowhere (the section is no longer written)
    assert "itemTooltipSkipped" not in a.db()


def test_link_nil_answer_capped_at_25():
    """[RED] A link whose tooltip never answers is capped at 25 reads: 'no_tooltip'."""
    a = load_addon(client="forever")
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.login()
    flush(a, 40)
    assert a.link_reads(ISTR) == 25
    assert "itemTooltipSkipped" not in a.db()   # ADR 0382 D10
    assert a.error_handler_calls() == []


def test_link_uncached_item_waits():
    """[RED] A link whose item is not cached waits without reading, then captures."""
    a = link_addon(cached=False)
    a.login()
    flush(a, 5)
    assert a.link_reads(ISTR) == 0
    a.set_item_data_cached(4566, True)
    flush(a, 2)
    assert list(a.link_tooltips(BUILD)) == [ISTR]


def test_garbage_links_ignored():
    """[RED] Nil, empty, non-item, id-less and secret links are ignored silently, and
    the bag snapshot itself is unchanged."""
    a = load_addon(client="forever")
    bad = [None, "", "garbage", "|cff|Hbattlepet:1:2:3|h[Pet]|h|r", "|Hitem:|h[x]|h"]
    for i, link in enumerate(bad, start=1):
        a.put_in_bag_link(0, i, i, link)
        a.set_item_data_cached(i, True)
    a.put_in_bag_link(0, 6, 6, a.g.MOCK.SECRET_VALUE)
    a.login()
    flush(a, 5)
    assert a.error_handler_calls() == []
    assert a.link_tooltips() is None
    slots = a.char()["bags"]["containers"][0]["slots"]
    assert [slots[i]["id"] for i in range(1, 6)] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("kwargs", [
    dict(client="forever", absent_api=("C_TooltipInfo.GetHyperlink",)),
])
def test_link_capture_inert_without_gethyperlink(kwargs):
    """[GUARD] Without C_TooltipInfo.GetHyperlink no link is ever captured, with no error
    and the bag slot's link intact."""
    a = load_addon(**kwargs)
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Quarterstaff")])
    a.login()
    flush(a, 5)
    assert "linkTooltips" not in a.db()
    assert a.error_handler_calls() == []
    assert a.char()["bags"]["containers"][0]["slots"][1]["link"] == LINK


def test_link_queue_combat_gated():
    """[RED] The link queue pauses in combat without consuming attempts."""
    a = link_addon()
    a.set_in_combat(True)
    a.login()
    flush(a, 3)
    assert a.link_reads(ISTR) == 0
    a.set_in_combat(False)
    flush(a, 2)
    assert list(a.link_tooltips(BUILD)) == [ISTR]


def test_link_reload_requeues():
    """[RED] A reload is a new session: the link is re-queued and overwritten, still one
    key."""
    a = link_addon()
    a.login()
    flush(a, 6)
    assert a.link_reads(ISTR) == 2
    a.reload()
    a.login()
    flush(a, 6)
    assert a.link_reads(ISTR) == 4
    assert list(a.link_tooltips(BUILD)) == [ISTR]


def test_nil_build_writes_nothing():
    """[RED] A nil build number writes no link, strings or tooltip data, and raises
    nothing."""
    a = link_addon()
    a.set_build_info("1.60.1", None, "Sep 17 2026", 16001)
    a.login()
    flush(a, 6)
    assert "linkTooltips" not in a.db()
    assert "itemTooltipStrings" not in a.db()
    assert a.error_handler_calls() == []

    b = walk()
    b.set_build_info("1.60.1", None, "Sep 17 2026", 16001)
    stage(b, 100, [line("A")])
    b.login()
    flush(b, 6)
    assert "itemTooltipStrings" not in b.db()
    assert b.item_tooltips() is None
    assert b.error_handler_calls() == []


def test_link_queue_writes_no_strings_record():
    """[RED] ADR 0382 D10: the link queue records no client strings (the section is no longer
    written; the strings live with the item walk)."""
    a = link_addon()
    a.login()
    flush(a)
    assert "itemTooltipStrings" not in a.db()
    flush(a)                                         # the second equal read stores the link
    assert list(a.link_tooltips(BUILD) or {}) == [ISTR]   # the link itself is still captured
    assert "itemTooltipStrings" not in a.db()


# ══════════════════════════════════════════════════════════════════════════════
# Schema / round trip
# ══════════════════════════════════════════════════════════════════════════════
def test_schema_version_is_74_after_0373():
    """[RED] SCHEMA_VERSION bumps once more for ADR 0374. The plan said 72 -> 73, but the
    ADR 0373 session already bumped the working tree to 73, so 0374's own bump is to 74
    (orchestrator to confirm the number; see the red-phase flag)."""
    a = load_addon(client="forever")
    a.login()
    assert a.db()["v"] >= 74   # later ADRs bump past it (ADR 0375: 75)


def test_new_sections_round_trip_through_real_parser(tmp_path):
    """[RED] The walk record (Ironledger_Walk.lua) and the link section (Ironledger_Capture.lua)
    parse through the REAL shared parser."""
    from ironledger.ingest.capture.savedvars import parse_file, parse_root

    a = walk([100, 200])
    a.set_item_meta(100, "Name", 2, 134583)
    stage(a, 100, [line("Name")])
    a.set_item_data_cached(200, True)
    a.set_tooltip_sequence(200, _distinct(60))
    a.put_in_bag_link(0, 1, 4566, LINK)
    a.set_item_data_cached(4566, True)
    a.set_link_tooltip_data(LINK, [line("Quarterstaff")])
    a.login()
    flush(a, 30)

    path = tmp_path / "Ironledger_Capture.lua"
    path.write_text(a.saved_variables_text(), encoding="latin-1")
    cw_path = tmp_path / "Ironledger_Walk.lua"
    cw_path.write_text(a.ironledger_walk_saved_variables_text(), encoding="latin-1")
    root = parse_root(path)
    cw_root = parse_root(cw_path)

    assert "item_tooltips" in (cw_root.get("walks") or {}), "Ironledger_Walk.lua holds no item walk"
    walk_rec = cw_root["walks"]["item_tooltips"]
    assert walk_rec["build"] == "1.60.1." + BUILD
    entry = walk_rec["data"][100]
    assert entry["lines"][1] == {"left": "Name"}
    assert (entry["name"], entry["quality"], entry["icon"]) == ("Name", 2, 134583)
    assert walk_rec["skipped"][200] == "unstable"
    assert walk_rec["strings"]["values"]["ITEM_SPELL_TRIGGER_ONUSE"] == "Use:"
    assert root["linkTooltips"][BUILD][ISTR][1] == {"left": "Quarterstaff"}
    assert "itemTooltips" not in root and "itemTooltipSkipped" not in root
    parsed = parse_file(path)
    assert len(parsed) == 2
