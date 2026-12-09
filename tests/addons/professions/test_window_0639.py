"""ADR 0639 -- the Ironledger_Professions window runs the web app's cost planner in Lua (red phase,
planner port). World W (`tests/ironledger_professions_lua.py::W_DATA`), Alchemy at skill 20:

Bob holds 4 Peacebloom, Amy 3 (a hidden character, a Horde one and one of another realm hold more
and count for nothing); the scan at T lists 20 Peacebloom for 400c and one Uncommon Elixir for 1000c.
By hand (0585): 20-30 is 1002 Uncommon Elixir (vendor formula 5000c, 10 crafts, net 60 + 500 + 5000
- 700 = 4860, 486 a point; the alternative 1006 Alt Elixir nets 91500 with its 90000c trainer fee),
30-60 is 1003 Plain Draught (30 crafts, trainer fee unknown, net 1500 - 150 = 1350, 45 a point).
Shopping in first-need order: formula need 1 buy 1 at 5000 (vendor); Peacebloom need 10 have 7 buy 3
at 20 = 60 (ah); Empty Vial need 40 buy 40 at 50 = 2000 (vendor). Total 7060, fees 0, fees unknown 1.
Disposition of 6002: disenchant 300, auction house floor(1000 * 95 / 100) = 950, vendor 70, best ah.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
"""
from __future__ import annotations

import re

import pytest

from tests.ironledger_market_mock import drain_timers
from tests.ironledger_professions_fixtures import project, subset
from tests.ironledger_professions_lua import (
    ALCHEMY, BASIC, BLACKSMITHING, GUID, NO_ROUTES, NO_SCAN, OTHER_PRODUCT, ROUTE_DIR, STAR, VENDOR_MARK,
    STAR_HOVER, TAILORING, UNMEASURED, VENDOR_STAR_HOVER, W_SCAN, bars, boot_route, cells, coin,
    click_row, compute, compute_calls, frame, hide, hover_with, hovers, is_shown, joined, kinds,
    lines, lua_string_literals, pane_cells, pane_plain, pane_texts, plain, py, reopen,
    route_lua_sources, route_text, seed_other_character, selected, set_skills, shopping_row_marks,
    shopping_rows, show, slots, spy_compute, stage_scan, texts,
)
from tests.suite_defaults import FACTION, REALM_ID
from tests.wow_addon_harness import _to_py, load_addon

T = 1_700_000_000
SCAN = W_SCAN
AL20 = {ALCHEMY: ("Alchemy", 20)}


def world(**kw):
    """W: Alchemy 20, Bob 4 Peacebloom, Amy 3, plus holders that must not count."""
    kw.setdefault("skills", AL20)
    kw.setdefault("bags", {2000: 4})
    kw.setdefault("scan", SCAN)
    a = boot_route(**kw)
    seed_other_character(a, "Amy", bags={2000: 3})
    seed_other_character(a, "Hid", bags={2000: 50})
    seed_other_character(a, "Hordie", bags={2000: 9}, faction="Horde")
    seed_other_character(a, "Elsewhere", bags={2000: 7}, realm_id=9999)
    return a


def opened(**kw):
    a = world(**kw)
    show(a)
    return a


def variant(mutate, **kw):
    """World W after `mutate(data)` of the route data, booted and compute-ready."""
    return world(route_data=route_text(mutate), **kw)


def _no_alternative(d):
    """W without 1006, so 1002 stays the pick even when it cannot be priced."""
    cands = d["routes"]["Alchemy"]["candidates"]
    d["routes"]["Alchemy"]["candidates"] = [c for c in cands if c["spell_id"] != 1006]


def step_text(a, name, rng=None):
    """The shown texts of one step, as one plain string (every shown text that names it)."""
    return "\n".join(plain(t) for t in texts(a) if name in plain(t))


# ═════════════════════════════ the toc (L1-36 / L2-56) ═════════════════════════════════════
def _toc_lines():
    return (ROUTE_DIR / "Ironledger_Professions.toc").read_text().splitlines()


def test_toc_declares_interface_deps_savedvariables_and_files():
    """[RED] D1: the toc matches Ironledger_Market's Interface line, requires Ironledger_Market and
    Ironledger_Capture, saves Ironledger_ProfessionsDB, lists the libraries and the generated RouteData.lua
    before the addon file, and every listed file but the generated one exists."""
    lines = _toc_lines()
    ms = (ROUTE_DIR.parent / "Ironledger_Market" / "Ironledger_Market.toc").read_text().splitlines()
    iface = [ln for ln in ms if ln.startswith("## Interface:")][0]
    assert iface in lines
    deps = [ln for ln in lines if ln.startswith("## RequiredDeps:")]
    assert len(deps) == 1
    assert {d.strip() for d in deps[0].split(":", 1)[1].split(",")} == {"Ironledger_Market",
                                                                        "Ironledger_Capture"}
    assert "## SavedVariables: Ironledger_ProfessionsDB" in lines
    files = [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]
    assert "Libs\\LibStub\\LibStub.lua" in files
    assert "Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua" in files
    assert "RouteData.lua" in files and "Ironledger_Professions.lua" in files
    assert files.index("RouteData.lua") < files.index("Ironledger_Professions.lua")
    for f in files:
        if f != "RouteData.lua":
            assert ROUTE_DIR.joinpath(*f.split("\\")).is_file(), f


def test_there_is_no_key_binding_file_and_no_purchase_call():
    """[RED] CLAUDE.md (buttons, never key bindings) and D1 (buys nothing): no Bindings.xml, and
    no purchase API named anywhere in the addon's own files."""
    assert ROUTE_DIR.is_dir()
    assert not (ROUTE_DIR / "Bindings.xml").exists()
    src = "\n".join(p.read_text() for p in route_lua_sources())
    assert src
    for token in ("PlaceBid", "StartCommoditiesPurchase", "ConfirmCommoditiesPurchase",
                  "PostItem", "PostCommodity", "BuyoutAuction", "PurchaseItem"):
        assert token not in src, token


def test_the_addon_names_neither_foreign_savedvariables_table():
    """[RED] D1 (L2-55 / L3-41): market and holdings only through the two APIs, never either
    addon's SavedVariables, in the addon's own files."""
    src = "\n".join(p.read_text() for p in route_lua_sources())
    assert src
    assert "Ironledger_CaptureDB" not in src
    assert "Ironledger_MarketDB" not in src


def test_opening_and_computing_writes_neither_foreign_savedvariables_table():
    """[RED] D1: opening the window, choosing each profession and closing it leaves
    Ironledger_CaptureDB and Ironledger_MarketDB exactly as they were."""
    a = world()
    before = (_to_py(a.g.Ironledger_CaptureDB), _to_py(a.g.Ironledger_MarketDB))
    show(a)
    for p in ("Alchemy", "Blacksmithing", "Tailoring"):
        a.g.Ironledger_Professions.Select(p)
        compute(a, p)
    hide(a)
    assert (_to_py(a.g.Ironledger_CaptureDB), _to_py(a.g.Ironledger_MarketDB)) == before


# ═════════════════════════════ ComputeView: the planner in Lua ═════════════════════════════
def test_compute_view_of_an_unknown_profession_is_nil():
    """[GUARD] nil for a profession with no route."""
    assert world().g.Ironledger_Professions.ComputeView("Mining") is None


def test_compute_view_on_world_w_by_hand():
    """[RED] The plan of world W, every value derived by hand (see the module doc): the pick, its
    alternatives, the colour ranges, the sources, the shopping list, fees and dispositions, under the
    Python planner's own key names. Planning starts at the skill (no passed steps)."""
    v = compute(world(), "Alchemy")
    pin = {
        "skill": 20, "trained": True, "complete": False, "route_start": 1, "route_end": 60,
        "lo": 20, "hi": 60, "total": 7060, "fees": 0, "fees_unknown": 1,
        "steps": [
            {"from": 20, "to": 30, "spell_id": 1002, "state": "current", "gap": False,
             "name": "Uncommon Elixir", "known": False, "de": True, "quality": 2,
             "product_id": 6002, "expected_crafts": 10, "net_cost": 4860, "cost_per_point": 486,
             "colour_ranges": [["orange", 20, 30, 100, 100]], "recipe_source": ["vendor", None],
             "teaching": [5000, "Elixir Formula", "vendor", 5000],
             "reagents": [[2000, "Peacebloom", 1, 10, 1], [3000, "Empty Vial", 1, 10, 1]],
             "alternatives": [
                 {"spell_id": 1002, "picked": True, "net_cost": 4860},
                 {"spell_id": 1006, "picked": False, "net_cost": 91500, "cost_per_point": 9150,
                  "expected_crafts": 10, "recipe_source": ["trainer", 90000]}]},
            {"from": 30, "to": 60, "spell_id": 1003, "state": "remaining", "known": False,
             "expected_crafts": 30, "net_cost": 1350, "cost_per_point": 45,
             "recipe_source": ["trainer", None], "trainer_present": True, "alternatives": [
                 {"spell_id": 1003, "picked": True}]}],
        "shopping": [
            {"item_id": 5000, "need": 1, "have": 0, "buy": 1, "unit_price": 5000, "cost": 5000,
             "source": "vendor"},
            {"item_id": 2000, "need": 10, "have": 7, "holders": [["Bob", 4], ["Amy", 3]], "buy": 3,
             "unit_price": 20, "cost": 60, "source": "ah", "listed": 3, "short": False},
            {"item_id": 3000, "need": 40, "have": 0, "buy": 40, "unit_price": 50, "cost": 2000,
             "source": "vendor"}],
        "dispositions": [{"item_id": 6002, "disenchant": 300, "ah": 950, "vendor": 70, "best": "ah"}]}
    assert subset(pin, project(v)) == []
    for gone in ("unreachable", "crafts_known"):
        assert all(gone not in s or s[gone] is None for s in v["steps"])
    assert [s["state"] for s in v["steps"]] == ["current", "remaining"]


def test_a_complete_route_has_no_steps_shopping_or_dispositions():
    """[RED] Skill at the route end: complete, nothing to buy or disenchant."""
    v = compute(world(skills={ALCHEMY: ("Alchemy", 60)}), "Alchemy")
    assert v["complete"] is True and v["steps"] == [] and v["shopping"] == []
    assert v["total"] == 0 and v["dispositions"] == []


def test_an_untrained_profession_plans_from_the_route_start():
    """[RED] No skill row: skill 0, not trained, planned from 1: Linen Bandage over 1-60, 59 crafts
    of two Peacebloom each."""
    v = compute(world(), "Tailoring")
    assert (v["skill"], v["trained"], v["complete"], v["lo"]) == (0, False, False, 1)
    s = v["steps"][0]
    assert (s["state"], s["from"], s["to"], s["expected_crafts"], s["name"]) == (
        "current", 1, 60, 59, "Linen Bandage")
    assert [(r["item_id"], r["total"]) for r in s["reagents"]] == [(2000, 118)]


def test_a_gap_step_has_no_spell_and_no_craftable_now_and_the_first_real_step_has_one():
    """[RED] With 1002 and 1006 gone the range 20-30 is a gap (no spell, no crafts); the first
    non-gap step (30-60, one Empty Vial a craft) carries `craftable_now` = floor(bags / per craft)."""
    def gap(d):
        d["routes"]["Alchemy"]["candidates"] = [c for c in d["routes"]["Alchemy"]["candidates"]
                                                if c["spell_id"] in (1001, 1003)]
    v = compute(variant(gap, bags={2000: 4, 3000: 4}), "Alchemy")
    g, s = v["steps"]
    assert (g["gap"], g["spell_id"], g["from"], g["to"], g["state"]) == (True, None, 20, 30, "current")
    assert g["craftable_now"] is None and g["alternatives"] == []
    assert s["spell_id"] == 1003 and s["craftable_now"] == 4


@pytest.mark.parametrize("bags,bank,expect", [
    ({3000: 5}, {3000: 4}, 2),          # floor(5 / 2): the bank's 4 do not count
    ({3000: 1}, {}, 0),                 # fewer than one craft is a zero
    ({}, {3000: 40}, 0),                # only the bank holds it
])
def test_craftable_now_counts_the_bags_alone_on_the_current_step(bags, bank, expect):
    """[RED] floor(GetItemCount(reagent) / per_craft) with the default `includeBank = false`."""
    a = boot_route(skills={BLACKSMITHING: ("Blacksmithing", 10)}, bags=bags)
    for i, (item, n) in enumerate(bank.items(), start=1):
        a.set_bag_item(6, i, item, n)
    assert compute(a, "Blacksmithing")["steps"][0]["craftable_now"] == expect
    assert all(not c.get("includeBank") for c in a.item_count_calls()) and a.item_count_calls()


def test_craftable_now_is_the_least_over_the_reagents_and_only_on_the_first_step():
    """[RED] 1002 takes one Peacebloom and one Empty Vial: min(10, 4) = 4 (ten Peacebloom held cover
    the ten crafts, so 1002 is priced and stays the pick); the next step has none."""
    v = compute(boot_route(skills=AL20, bags={2000: 10, 3000: 4}), "Alchemy")
    assert v["steps"][0]["craftable_now"] == 4
    assert v["steps"][1]["craftable_now"] is None


def test_known_is_read_from_the_live_spell_book_at_every_compute():
    """[RED] Learning the recipe flips `known`, drops its formula from the list, and the call
    carries the Player spell bank (0)."""
    a = world()
    assert compute(a, "Alchemy")["steps"][0]["known"] is False
    assert any(c["spell"] == 1002 and c["bank"] == 0 for c in a.spell_known_calls())
    a.set_known_spells([1002])
    v = compute(a, "Alchemy")
    assert v["steps"][0]["known"] is True and v["steps"][0]["recipe_source"] is None
    assert 5000 not in [s["item_id"] for s in v["shopping"]] and v["total"] == 2060


def test_an_untrained_profession_never_asks_the_spell_book():
    """[RED] For an untrained profession nothing is known and the API is not called."""
    a = world()
    a.set_known_spells([1004])
    before = len(a.spell_known_calls())
    assert compute(a, "Tailoring")["steps"][0]["known"] is False
    assert len(a.spell_known_calls()) == before


@pytest.mark.parametrize("who,credit", [
    ("Ench", True), ("Hid", False), ("Hordie", False), ("nobody", False)])
def test_enchanter_credit_follows_any_has_skill_and_the_hidden_list(who, credit):
    """[RED] An enchanter of the realm and faction credits the Elixir at its disenchant value
    (300 a craft: net 4860 - 2300 = 2560); a hidden one, one of the other faction, or none, credits
    the vendor 70 only."""
    a = world()
    if who != "nobody":
        seed_other_character(a, who, skills={333: ("Enchanting", 1)},
                             faction="Horde" if who == "Hordie" else FACTION)
    net = compute(a, "Alchemy")["steps"][0]["net_cost"]
    assert net == (2560 if credit else 4860)


def test_the_logged_in_enchanter_credits_and_no_enchanting_line_means_no_credit():
    """[RED] The player's own Enchanting counts (read live); with no `enchanting_skill_line_id` in
    the data nothing can be credited."""
    skills = {ALCHEMY: ("Alchemy", 20), 333: ("Enchanting", 5)}
    assert compute(world(skills=skills), "Alchemy")["steps"][0]["net_cost"] == 2560
    def drop(d): del d["enchanting_skill_line_id"]
    assert compute(variant(drop, skills=skills), "Alchemy")["steps"][0]["net_cost"] == 4860


def test_scan_state_other_than_ok_is_no_scan():
    """[RED] A scan whose state is anything but `ok` is no scan: nothing is priced from it."""
    a = variant(_no_alternative)
    assert compute(a, "Alchemy")["steps"][0]["net_cost"] == 4860
    a.lua.execute('Ironledger_Market.GetScanState = function() return { state = "stale", ts = 1 } end')
    v = compute(a, "Alchemy")
    assert v["steps"][0]["net_cost"] is None and v["dispositions"][0]["ah"] is None


@pytest.mark.parametrize("known,trainer,net", [([], False, 2850), ([1090], False, 1350),
                                               ([], True, 1350)])
def test_an_intermediate_is_usable_by_the_live_spell_book_or_a_trainer_term(known, trainer, net):
    """[RED] 1003 now needs Bolt, bought at 100c or crafted from one Empty Vial (50c) by 1090: the
    craft counts only when 1090 is known (read live) or a trainer teaches it (shipped term)."""
    def inter(d):
        d["items"][2800] = {"name": "Bolt", "quality": 1, "de": False}
        d["spells"][1003]["reagents"] = [{"item_id": 2800, "qty": 1}]
        d["spells"][1090] = {"name": "Make Bolt", "product_id": 2800, "product_qty": 1,
                             "trivial_low": 100, "trivial_high": 130,
                             "reagents": [{"item_id": 3000, "qty": 1}], "teachers": {}}
        d["routes"]["Alchemy"]["intermediates"] = {2800: [
            {"spell_id": 1090, "product_qty": 1,
             "skill_line_id": d["routes"]["Alchemy"]["skill_line_id"],   # its own line (ADR 0677 D4)
             "reagents": [{"item_id": 3000, "qty": 1}]}]}
        if trainer:
            d["trainer"][1090] = {}
    a = variant(inter, scan=SCAN + [(2800, 30, 3000)])
    a.set_known_spells(known)
    assert compute(a, "Alchemy")["steps"][1]["net_cost"] == net


# ═════════════════════════════ the step card (D3, 0592, 0594) ═════════════════════════════
def test_a_step_reads_as_the_web_apps_card():
    """[RED] The current, vendor-taught, disenchantable step (ADR 0688: the Details pane of the
    selected step): name in its quality colour, its source, crafts, per point and total, a slot per
    reagent (held against needed), Can craft; the next step's card after selecting it."""
    a = opened()
    body = pane_plain(a, "Details")
    for want in ("Uncommon Elixir", "Vendor", "Crafts: ~10", f"Per point: {coin(486)}",
                 f"Total: {coin(4860)}", "Reagents", "Peacebloom", "Empty Vial", "Can craft 0 now"):
        assert want in body, want
    assert any("|cff1eff00Uncommon Elixir|r" in t for t in pane_texts(a, "Details"))
    assert [s_["count"] for s_ in slots(a)] == ["7/10", "0/10"]
    assert body.count("Can craft") == 1
    click_row(a, 1)
    nxt = pane_plain(a, "Details")
    assert "Trainer: fee unknown" in nxt and "Crafts: ~30" in nxt
    assert f"Total: {coin(1350)}" in nxt and "Empty Vial" in nxt
    assert [s_["count"] for s_ in slots(a)] == ["0/30"]


def test_a_known_step_reads_known_and_has_no_source_line():
    """[RED] Once known: `Known`, no vendor source for it (read from the step's Details), and no
    formula in the list."""
    a = world()
    a.set_known_spells([1002])
    show(a)
    details = pane_plain(a, "Details")
    assert "Known" in details and "Vendor" not in details
    assert not any("Elixir Formula" in t for t in texts(a))


def test_the_colour_range_hover_gives_the_chance():
    """[RED] `{Colour}: {first}% to {last}% chance to skill up`, colour capitalised."""
    a = opened()
    assert hover_with(a, "Orange: 100% to 100% chance to skill up")


def test_done_line_follows_the_skill():
    """[RED] `Done to 20` when the skill is above the route start; none untrained or at the start."""
    assert lines(opened()).count("Done to 20") == 1
    a = opened()
    a.g.Ironledger_Professions.Select("Tailoring")
    assert not any(x.startswith("Done to") for x in lines(a))
    assert not any(x.startswith("Done to") for x in lines(opened(skills={ALCHEMY: ("Alchemy", 1)})))
    done = lines(opened(skills={ALCHEMY: ("Alchemy", 60)}))
    assert "Done to 60" in done
    body = joined(opened(skills={ALCHEMY: ("Alchemy", 60)}))
    assert "Uncommon Elixir" not in body and "Shopping List" not in body


@pytest.mark.parametrize("mutate,expect,step", [
    (None, "Trainer: fee unknown", 1),
    (lambda d: d["trainer"].__setitem__(1003, {"cost": 800}), f"Trainer: {coin(800)}", 1),
    (lambda d: (d["items"][5000].pop("vendor_buy"),
                d["ah_floor"].__setitem__(REALM_ID, {FACTION: {5000: 450}})), f"AH: {coin(450)}", 0),
])
def test_source_lines(mutate, expect, step):
    """[RED] `Trainer: {fee}`, `Trainer: fee unknown`, `AH: {floor}` (the floor is the shipped
    typical price, not the live listing), read from the Details of the step after selecting it."""
    a = variant(mutate, scan=SCAN + [(5000, 1, 900)])
    show(a)
    click_row(a, step)
    assert expect in pane_plain(a, "Details")


def test_an_auction_recipe_with_no_floor_reads_plain_ah():
    """[RED] A recipe item listed live with no shipped floor: `AH` alone."""
    def d(x): x["items"][5000].pop("vendor_buy")
    a = variant(d, scan=SCAN + [(5000, 1, 900)])
    show(a)
    body = plain(joined(a))
    assert re.search(r"(^|\n)AH(\n|$)", body) and "AH:" not in body


def _fill(d):
    d["routes"]["Alchemy"]["candidates"] = [c for c in d["routes"]["Alchemy"]["candidates"]
                                            if c["spell_id"] in (1001, 1003)]
    d["routes"]["Alchemy"]["fills"] = [{"spell_id": 1010, "from": 1}]
    d["spells"][1010] = {"name": "Filler Draught", "product_qty": 1, "trivial_low": 100,
                         "trivial_high": 130, "reagents": [{"item_id": 3000, "qty": 1}],
                         "teachers": {}}
    d["trainer"][1010] = {"cost": 100}


def test_a_gap_reads_as_one_and_a_fill_carries_the_star():
    """[RED] No guide recipe covers 20-30: `No guide recipe skills up from 20 to 30.`; with a
    catalog recipe that fills it, that step is starred (hover: not in a guide)."""
    a = variant(lambda d: d["routes"]["Alchemy"].__setitem__("candidates", [
        c for c in d["routes"]["Alchemy"]["candidates"] if c["spell_id"] in (1001, 1003)]))
    show(a)
    assert "No guide recipe skills up from 20 to 30." in joined(a)
    assert not hover_with(a, STAR_HOVER)
    b = variant(_fill)
    show(b)
    assert "Filler Draught" in joined(b) and STAR in joined(b)
    assert len(hover_with(b, STAR_HOVER)) == 1


def test_alternatives_label_and_tooltip():
    """[RED] `1 alternative` on the step that has one; its hover lists the pick first marked
    `(picked)`, then the alternative, each with range, source, crafts, per point and total."""
    a = opened()
    assert plain(joined(a)).count("1 alternative") == 1 and "alternatives" not in joined(a)
    tip = hover_with(a, "(picked)")
    assert len(tip) == 1
    rows = [plain(r) for r in tip[0]]
    first = next(i for i, r in enumerate(rows) if "Uncommon Elixir" in r)
    second = next(i for i, r in enumerate(rows) if "Alt Elixir" in r)
    assert first < second and "(picked)" in rows[first] and "(picked)" not in rows[second]
    for want in ("20-30", "Vendor", "~10", coin(486), coin(4860)):
        assert want in rows[first], want
    for want in ("20-30", f"Trainer {coin(90000)}", "~10", coin(9150), coin(91500)):
        assert want in rows[second], want


def test_best_action_badge_and_its_hover():
    """[RED] A disenchantable product shows its best action; the hover compares the auction house
    (the cheapest unit less 5%), disenchant and vendor, the best marked."""
    a = opened()
    assert any(plain(t) == "AH" for t in texts(a))
    tip = [plain(x) for x in hover_with(a, "Auction house:")[0]]
    ah = next(x for x in tip if x.startswith("Auction house:"))
    de = next(x for x in tip if x.startswith("Disenchant:"))
    ve = next(x for x in tip if x.startswith("Vendor:"))
    assert coin(950) in ah and ah.endswith("(best)")
    assert coin(300) in de and "(best)" not in de and coin(70) in ve and "(best)" not in ve


@pytest.mark.parametrize("mutate,scan,badge,auction,disenchant,vendor", [
    (None, None, "DE", "Not listed", coin(300), coin(70)),
    ("unmeasured", None, "Vendor", "Not listed", "No disenchants of this kind recorded yet.", coin(70)),
    ("unpriced", None, "Unpriced", "Not listed", "No disenchants of this kind recorded yet.", "Unknown"),
])
def test_best_action_badge_variants(mutate, scan, badge, auction, disenchant, vendor):
    """[RED] DE when disenchant is best, Vendor when only the vendor prices it, Unpriced when
    nothing does; the hover words `Not listed`, the reason and `Unknown`."""
    def mut(d):
        if mutate in ("unmeasured", "unpriced"):
            del d["items"][6002]["disenchant_value"]
            d["items"][6002]["disenchant_reason"] = "No disenchants of this kind recorded yet."
        if mutate == "unpriced":
            del d["items"][6002]["vendor_sell"]
    a = variant(mut, scan=[(2000, 20, 400)])
    show(a)
    assert any(plain(t) == badge for t in texts(a))
    tip = [plain(x) for x in hover_with(a, "Auction house:")[0]]
    assert f"Auction house: {auction}" in tip
    assert f"Disenchant: {disenchant}" in tip or any(
        x.startswith("Disenchant: ") and disenchant in x for x in tip)
    assert any(x.startswith("Vendor: ") and vendor in x for x in tip)


# ═════════════════════════════ the shopping list (D3) ═════════════════════════════
def test_the_route_heading_carries_the_total_and_the_list_the_rows():
    """[RED] `Route - {coin}` over a `Shopping List` with its three lines, a `Trainer fees` row
    (fees unknown, so coin 0), the `Total` row, and the unknown-fee note."""
    a = opened()
    body = plain(joined(a))
    assert f"Route - {coin(7060)}" in texts(a) or f"Route - {coin(7060)}" in body
    assert "Shopping List" in body and "Trainer fees" in body and "Total" in body
    assert "Fees unknown for 1 trainer recipe, not included." in body
    for name in ("Elixir Formula", "Peacebloom", "Empty Vial"):
        assert name in body


def test_known_trainer_fees_are_a_row_and_in_the_total():
    """[RED] 1003's fee known (800c): the heading and Total count it, with no unknown note."""
    a = variant(lambda d: d["trainer"].__setitem__(1003, {"cost": 800}))
    show(a)
    body = plain(joined(a))
    assert f"Route - {coin(7860)}" in body and coin(800) in body and "Trainer fees" in body
    assert "Fees unknown" not in body


def test_two_unknown_fees_are_plural():
    """[RED] `Fees unknown for 2 trainer recipes, not included.`"""
    a = variant(lambda x: (x["routes"]["Alchemy"]["candidates"].remove(
        {"spell_id": 1006, "from": 15, "to": 30}), x["spells"][1002].__setitem__("teachers", {})))
    show(a)
    assert "Fees unknown for 2 trainer recipes, not included." in plain(joined(a))


def test_a_zero_total_still_reads_zero_and_a_list_with_no_line_reads_plain_route():
    """[RED] Everything held and one unknown fee: `Route - {coin 0}`. Nothing to buy and no fee:
    `Route` alone."""
    a = boot_route(skills={BLACKSMITHING: ("Blacksmithing", 10)}, bags={3000: 100})
    show(a)
    a.g.Ironledger_Professions.Select("Blacksmithing")
    assert f"Route - {coin(0)}" in plain(joined(a))
    def nothing(d):
        d["spells"][1004]["reagents"] = {}
    b = boot_route(route_data=route_text(nothing), skills={TAILORING: ("Tailoring", 10)})
    b.set_known_spells([1004])
    show(b)
    b.g.Ironledger_Professions.Select("Tailoring")
    assert "Route" in [plain(t) for t in texts(b)]
    assert "Route - " not in plain(joined(b))


def test_item_names_carry_quality_colours_and_a_vendor_mark():
    """[RED] Names in their quality colour; a vendor-sold item (Empty Vial, Elixir Formula) is
    followed by the vendor mark hovering `Sold by vendors`, Peacebloom has none."""
    a = opened()
    raw = texts(a)
    assert any("|cffffffffPeacebloom" in t for t in raw)
    assert not any("|cff38bdf8Empty Vial" in t for t in raw)
    stars = [t for t in raw if VENDOR_MARK in t]
    assert len(stars) == 2
    assert len(hover_with(a, VENDOR_STAR_HOVER)) == 2


def test_have_is_green_when_held_and_muted_at_zero():
    """[RED] Have 7 green, Have 0 in the muted font."""
    a = opened()
    held = [c for c in cells(a) if plain(c["text"]) == "7"]
    zero = [c for c in cells(a) if plain(c["text"]) == "0"]
    assert held and zero
    assert any("|cff00ff00" in c["text"] or (c.get("g") == 1 and not c.get("r") and not c.get("b"))
               for c in held)
    assert all(c.get("font") == "GameFontDisable" for c in zero)


def test_a_line_the_book_cannot_fill_reads_only_listed_of_buy():
    """[RED] 2 Peacebloom listed against a buy of 3: `Only 2 listed of 3`."""
    a = variant(_no_alternative, scan=[(2000, 2, 40), (6002, 1, 1000)])
    show(a)
    assert "Only 2 listed of 3" in plain(joined(a))
    assert "Only" not in plain(joined(opened()))
    # nothing listed at all reads `Not listed` alone, as on the web app (listed > 0 only)
    b = variant(_no_alternative, scan=[(6002, 1, 1000)])
    show(b)
    assert "Not listed" in plain(joined(b)) and "Only" not in plain(joined(b))


def test_every_window_string_is_drawable_by_the_clients_font():
    """[GUARD] The client's fonts carry ASCII only (a `\u2605` star drew as an empty box in
    game): every shown text is ASCII once its `|T...|t` texture escapes are removed."""
    a = opened()
    for t in texts(a) + [ln for ls in hovers(a) for ln in ls]:
        assert re.sub(r"\|T[^|]*\|t", "", t).isascii(), t


def test_hovering_have_lists_the_holders_most_first_and_never_a_hidden_one():
    """[RED] Peacebloom's Have lists Bob then Amy; Hid, Hordie and Elsewhere appear nowhere."""
    a = opened()
    lists_ = hovers(a)
    held = [ls for ls in lists_ if any("Bob" in ln for ln in ls)]
    assert len(held) == 1
    ls = held[0]
    bob = next(i for i, ln in enumerate(ls) if "Bob" in ln)
    amy = next(i for i, ln in enumerate(ls) if "Amy" in ln)
    assert bob < amy and "4" in ls[bob] and "3" in ls[amy]
    flat = " ".join(" ".join(x) for x in lists_)
    for stranger in ("Hid", "Hordie", "Elsewhere"):
        assert stranger not in flat


def test_hostile_names_escape_their_pipes():
    """[RED] A name with a colour escape renders its `|` as `||`, so the client prints it
    literally."""
    def d(x):
        x["items"][2000]["name"] = "Pea|cffff0000bloom|r"
        x["spells"][1002]["name"] = "Elixir|nof"
    a = variant(d)
    show(a)
    body = joined(a)
    assert "Pea||cffff0000bloom||r" in body and "Elixir||nof" in body


# ═════════════════════════════ the foot ═════════════════════════════
@pytest.mark.parametrize("age,ago", [(45, "45s"), (200, "3m"), (7300, "2h"), (-100, "0s")])
def test_the_foot_names_the_scans_age_with_ironledger_markets_formatter(age, ago):
    """[RED] The age from Ironledger_Market's formatter, a scan from the future clamped to zero."""
    a = opened()
    a.set_time(T + age)
    reopen(a)
    body = joined(a)
    assert f"Prices from a scan {ago} ago" in body and NO_SCAN not in body


def test_the_foot_without_a_scan_says_so():
    """[RED] No scan this session."""
    body = joined(opened(scan=None))
    assert NO_SCAN in body and "Prices from a scan" not in body


def test_the_foot_age_keeps_counting_while_the_window_stays_open():
    """[RED] Seen in game: a window left open read "1m ago" over a scan 17 minutes old. A
    one-second tick repaints the foot from the clock, without recomputing the plan."""
    a = opened()
    a.set_time(T + 45)
    reopen(a)
    assert "Prices from a scan 45s ago" in joined(a)
    spy_compute(a)
    base = compute_calls(a)
    a.set_time(T + 17 * 60)
    a.flush_tickers()
    body = joined(a)
    assert "Prices from a scan 17m ago" in body and "45s ago" not in body
    assert compute_calls(a) == base


def test_the_foot_tick_runs_only_while_the_window_is_shown():
    """[RED] One ticker per showing, never stacked by a re-show, cancelled on hide."""
    a = world()
    before = a.active_ticker_count()
    show(a)
    assert a.active_ticker_count() == before + 1
    show(a)
    assert a.active_ticker_count() == before + 1
    hide(a)
    assert a.active_ticker_count() == before
    reopen(a)
    assert a.active_ticker_count() == before + 1


def test_a_scan_of_another_realm_counts_as_none():
    """[RED] Only a scan whose state is `ok` counts."""
    a = opened()
    a.set_player_guid("Player-9999-0000A")
    reopen(a)
    assert NO_SCAN in joined(a) and "Prices from a scan" not in joined(a)


# ═════════════════════════════ what changes redraws (D5) ═════════════════════════════
def test_a_landed_scan_re_picks_a_shown_step_once_through_the_same_coalescer():
    """[RED] With no scan Peacebloom is unpriced, so 1002 is unpriced and 1006 (priced) is picked;
    a scan landing re-picks 1002, with one redraw and the web app's heading, and a hidden window
    computes nothing until it opens."""
    a = opened(scan=None)
    assert "Alt Elixir" in joined(a) and "Uncommon Elixir" not in step_text(a, "Crafts")
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    stage_scan(a, SCAN, T + 1)
    assert compute_calls(a) == base + 1
    assert "Uncommon Elixir" in joined(a) and f"Route - {coin(7060)}" in plain(joined(a))
    hide(a)
    base = compute_calls(a)
    stage_scan(a, [(2000, 20, 200), (6002, 1, 1000)], T + 2)
    assert compute_calls(a) == base
    show(a)
    assert compute_calls(a) == base + 1 and f"Route - {coin(7030)}" in plain(joined(a))


def test_learning_a_recipe_re_picks_and_drops_the_fee():
    """[RED] 1003's fee (800c) is in the route; learning it removes the fee row and 800 from the
    total. Learning 1006 makes it the pick (known, cheaper)."""
    a = variant(lambda d: d["trainer"].__setitem__(1003, {"cost": 800}))
    show(a)
    assert f"Route - {coin(7860)}" in plain(joined(a))
    a.set_known_spells([1003])
    a.fire("NEW_RECIPE_LEARNED")
    drain_timers(a)
    body = plain(joined(a))
    assert f"Route - {coin(7060)}" in body and "Trainer fees" not in body
    a.set_known_spells([1003, 1006])
    a.fire("LEARNED_SPELL_IN_SKILL_LINE", 1006)
    drain_timers(a)
    assert "Alt Elixir" in joined(a) and "Uncommon Elixir" not in joined(a)


def test_a_bag_change_updates_have_and_can_craft_after_one_drain():
    """[RED] More Peacebloom and Empty Vials in the bags: Have rises, the buy and total fall, and
    `Can craft` follows."""
    a = opened(bags={2000: 4, 3000: 0})
    a.set_bag_count(0, 1, 9)
    a.set_bag_item(0, 2, 3000, 6)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    body = plain(joined(a))
    assert "Can craft 6 now" in body and f"Route - {coin(6700)}" in body


def test_a_skill_up_moves_the_plan_start():
    """[RED] Skill 30: the head, `Done to 30`, and the first step is Plain Draught."""
    a = opened()
    set_skills(a, {ALCHEMY: ("Alchemy", 30)})
    drain_timers(a)
    body = joined(a)
    assert "Alchemy (30)" in texts(a) and "Done to 30" in lines(a)
    assert "Plain Draught" in body and "Uncommon Elixir" not in body


def test_a_mixed_burst_is_one_redraw_and_one_compute():
    """[RED] Four events and a scan inside one burst cost one redraw."""
    a = opened()
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    for e in ("SKILL_LINES_CHANGED", "NEW_RECIPE_LEARNED", "LEARNED_SPELL_IN_SKILL_LINE",
              "BAG_UPDATE_DELAYED", "BAG_UPDATE_DELAYED"):
        a.fire(e)
    assert compute_calls(a) == base
    drain_timers(a)
    assert compute_calls(a) == base + 1


def test_a_hidden_window_accumulates_changes_and_opens_fresh():
    """[RED] While hidden nothing is computed; opening shows the changed world once."""
    a = opened()
    hide(a)
    spy_compute(a)
    a.set_known_spells([1002])
    a.fire("NEW_RECIPE_LEARNED")
    drain_timers(a)
    assert compute_calls(a) == 0
    show(a)
    assert compute_calls(a) == 1 and "Known" in plain(joined(a))


# ═════════════════════════════ robustness ═════════════════════════════
def test_a_profession_with_no_skill_line_id_is_untrained_and_does_not_crash():
    """[RED] No `skill_line_id`: the skill cannot be read, so it is not trained (head says so)."""
    def d(x): del x["routes"]["Alchemy"]["skill_line_id"]
    a = variant(d)
    show(a)
    assert "Alchemy (not trained)" in texts(a)
    assert compute(a, "Alchemy")["trained"] is False


@pytest.mark.parametrize("mutate", [
    lambda d: d["spells"].pop(1003),
    lambda d: d["routes"]["Alchemy"].pop("candidates"),
    lambda d: d["routes"]["Alchemy"].__setitem__("candidates", [{"spell_id": 1001}]),
    lambda d: d["items"].clear(),
    lambda d: d["routes"]["Alchemy"].pop("main_spells"),
    lambda d: d.pop("trainer"),
], ids=["no-spell", "no-candidates", "bare-candidate", "no-items", "no-main", "no-trainer"])
def test_malformed_or_partial_route_data_degrades_without_error(mutate):
    """[RED] A partial data file computes (a view or nil) and opens a window without a Lua error."""
    a = variant(mutate)
    show(a)
    compute(a, "Alchemy")
    assert is_shown(a)


def test_compute_view_is_repeatable_and_leaves_the_data_alone():
    """[RED] Two computes answer the same and the fixed inputs are unchanged."""
    from tests.ironledger_professions_lua import route_data_snapshot
    a = world()
    before = route_data_snapshot(a)
    assert project(compute(a, "Alchemy")) == project(compute(a, "Alchemy"))
    assert route_data_snapshot(a) == before


# ═════════════════════════════ copy rules ═════════════════════════════
def test_no_em_dash_and_no_internal_document_reference_in_anything_the_addon_says():
    """[RED] Every shown text across states (gap, fill, best-action variants, fee notes, empty),
    every hover, the minimap tooltip, and every string literal in the addon's own files."""
    def fees(d): d["trainer"][1003] = {"cost": 800}
    pieces = []
    for kw in ({}, {"skills": {ALCHEMY: ("Alchemy", 60)}}, {"scan": None}, {"scan": [(2000, 2, 40)]},
               {"route_data": route_text(_fill)}, {"route_data": route_text(fees)},
               {"route_data": UNMEASURED}):
        a = opened(**kw)
        pieces += texts(a)
        pieces += [ln for ls in hovers(a) for ln in ls]
        a.g.Ironledger_Professions.Select("Tailoring")
        pieces += texts(a)
        a.run_script(a.g.Ironledger_ProfessionsMinimapButton, "OnEnter")
        pieces += a.tooltip_lines()
    empty = boot_route(route_data=None)
    empty.run_slash("/professions")
    pieces += texts(empty)
    for src in route_lua_sources():
        pieces += lua_string_literals(src.read_text())
    assert len(pieces) > 40
    for p in pieces:
        assert "—" not in p, p
        assert not re.search(r"\bADR\b", p), p


# ═════════════════════════════ picker, selection, memory (R10, R11) ════════════════════════
def test_picker_lists_every_route_alphabetically_with_skill_labels():
    """[RED] R10 (L1-19 / L2-30 / L3-25): trained is `Name (skill)`, untrained the bare name."""
    a = boot_route(skills={ALCHEMY: ("Alchemy", 142), TAILORING: ("Tailoring", 75)})
    got = py(a.g.Ironledger_Professions.Professions())
    assert [p["name"] for p in got] == ["Alchemy", "Blacksmithing", "Tailoring"]
    assert [p["label"] for p in got] == ["Alchemy (142)", "Blacksmithing", "Tailoring (75)"]
    assert [p.get("skill") for p in got] == [142, None, 75]


def test_a_trained_profession_at_rank_zero_reads_zero_not_untrained():
    """[RED] R10: rank 0 is trained."""
    a = boot_route(skills={TAILORING: ("Tailoring", 0)})
    labels = {p["name"]: p["label"] for p in py(a.g.Ironledger_Professions.Professions())}
    assert labels["Tailoring"] == "Tailoring (0)"
    assert labels["Alchemy"] == "Alchemy"


@pytest.mark.parametrize("skills,db,expect", [
    # remembered for this character, still offered
    ({ALCHEMY: ("Alchemy", 40), TAILORING: ("Tailoring", 10)}, {GUID: "Tailoring"}, "Tailoring"),
    # no memory: the highest-skill trained profession
    ({ALCHEMY: ("Alchemy", 40), TAILORING: ("Tailoring", 50)}, {}, "Tailoring"),
    # a tie goes to the first alphabetically
    ({ALCHEMY: ("Alchemy", 40), BLACKSMITHING: ("Blacksmithing", 40)}, {}, "Alchemy"),
    # nothing trained: the first offered
    ({}, {}, "Alchemy"),
    # remembered a profession no longer offered
    ({ALCHEMY: ("Alchemy", 40), TAILORING: ("Tailoring", 50)}, {GUID: "Mining"}, "Tailoring"),
    # remembered by another character only
    ({ALCHEMY: ("Alchemy", 40), TAILORING: ("Tailoring", 50)},
     {"Player-4620-0000Z": "Blacksmithing"}, "Tailoring"),
    # remembered but untrained still wins
    ({ALCHEMY: ("Alchemy", 40)}, {GUID: "Blacksmithing"}, "Blacksmithing"),
])
def test_the_window_opens_on_remembered_else_highest_skill_else_first(skills, db, expect):
    """[RED] R11 (L1-20 / L2-31 / L3-23)."""
    saved = {"Ironledger_ProfessionsDB": {"chars": {g: {"profession": p} for g, p in db.items()}}}
    a = boot_route(skills=skills, saved_vars=saved if db else None)
    assert a.run_slash("/professions") is True
    assert selected(a) == expect


def test_selecting_a_profession_changes_the_window_and_is_remembered_by_guid():
    """[RED] R11 (L1-21 / L2-32 / L3-24 / L3-44): `Select` changes and remembers, under the
    character's GUID, and survives a reload; another character is not touched."""
    a = boot_route(skills={ALCHEMY: ("Alchemy", 40)})
    show(a)
    assert selected(a) == "Alchemy"
    a.g.Ironledger_Professions.Select("Blacksmithing")
    assert selected(a) == "Blacksmithing"
    db = py(a.g.Ironledger_ProfessionsDB)
    assert db["chars"][GUID]["profession"] == "Blacksmithing"
    a.reload()
    a.login()
    assert not is_shown(a)                     # a reload does not open the window
    show(a)
    assert selected(a) == "Blacksmithing"
    # another character on the same account: her own default, and Bob's choice is kept
    saved = {"Ironledger_ProfessionsDB": py(a.g.Ironledger_ProfessionsDB)}
    amy = boot_route(skills={ALCHEMY: ("Alchemy", 40)}, saved_vars=saved,
                     guid="Player-4620-0000B", name="Amy")
    show(amy)
    assert selected(amy) == "Alchemy"
    amy.g.Ironledger_Professions.Select("Tailoring")
    chars = py(amy.g.Ironledger_ProfessionsDB)["chars"]
    assert chars[GUID]["profession"] == "Blacksmithing"
    assert chars["Player-4620-0000B"]["profession"] == "Tailoring"


# ═════════════════════════════ the window itself (D6, D8, R14, R16) ════════════════════════
def test_slash_professions_toggles_the_window_whatever_the_argument():
    """[RED] R16 (L1-30 / L2-52 / L3-35): shown, hidden, shown, and an argument is ignored."""
    a = boot_route(skills=AL20)
    assert a.g.SLASH_IRONLEDGER_PROFESSIONS1 == "/professions"
    assert is_shown(a) is False
    assert a.run_slash("/professions") is True and is_shown(a)
    assert a.run_slash("/professions") is True and not is_shown(a)
    a.g.SlashCmdList["IRONLEDGER_PROFESSIONS"]("whatever extra words")
    assert is_shown(a)
    a.g.SlashCmdList["IRONLEDGER_PROFESSIONS"]("")
    assert not is_shown(a)


def test_the_window_is_a_movable_portrait_frame_titled_ironledger_professions():
    """[RED] R16/D8, ADR 0688 D1: `Ironledger_ProfessionsFrame` from PortraitFrameTemplate, movable,
    titled."""
    a = opened()
    f = frame(a)
    assert f._template == "PortraitFrameTemplate"
    assert f.IsMovable(f) is True
    assert "Ironledger Professions" in texts(a)


def test_the_window_has_no_range_control():
    """[RED] Scope (L2-54): no slider anywhere, and the plan runs from the skill to the route end."""
    a = opened()
    assert "Slider" not in kinds(a)
    v = compute(a, "Alchemy")
    assert (v["lo"] if "lo" in v else v["skill"]) == 20
    assert v["route_end"] == 60


def test_moving_the_window_saves_its_place_account_wide_and_a_reload_restores_it():
    """[RED] R16 (L1-33 / L3-39): `Ironledger_ProfessionsDB.point` after a drag, restored on reload."""
    a = opened()
    f = frame(a)
    f.ClearAllPoints(f)
    f.SetPoint(f, "TOPLEFT", a.g.UIParent, "TOPLEFT", 120, -80)
    a.run_script(f, "OnDragStop")
    assert py(a.g.Ironledger_ProfessionsDB)["point"] == {"point": "TOPLEFT", "relPoint": "TOPLEFT",
                                                  "x": 120, "y": -80}
    a.reload()
    show(a)
    f = frame(a)
    point, _rel, rel_point, x, y = f.GetPoint(f, 1)
    assert (point, rel_point, x, y) == ("TOPLEFT", "TOPLEFT", 120, -80)


@pytest.mark.parametrize("saved", [
    {"point": "NOWHERE", "relPoint": "CENTER", "x": 5, "y": 5},
    {"point": "TOP", "relPoint": "TOP", "x": "left", "y": 5},
    "garbage",
])
def test_a_garbage_saved_place_is_ignored(saved):
    """[RED] R16 (L2-53): the default is the middle of the screen."""
    a = boot_route(saved_vars={"Ironledger_ProfessionsDB": {"point": saved}})
    show(a)
    f = frame(a)
    point, _rel, rel_point, x, y = f.GetPoint(f, 1)
    assert (point, rel_point, x, y) == ("CENTER", "CENTER", 0, 0)


@pytest.mark.parametrize("event", ["SKILL_LINES_CHANGED", "NEW_RECIPE_LEARNED",
                                   "LEARNED_SPELL_IN_SKILL_LINE", "BAG_UPDATE_DELAYED"])
def test_each_client_event_redraws_a_shown_window_once_after_the_timers_drain(event):
    """[RED] R14 (L1-35 / L2-37 / L3-30): the redraw is deferred through a timer, happens once,
    and does not happen at all while the window is hidden."""
    a = opened()
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    a.fire(event)
    assert compute_calls(a) == base            # only scheduled
    drain_timers(a)
    assert compute_calls(a) == base + 1
    hide(a)
    base = compute_calls(a)
    a.fire(event)
    drain_timers(a)
    assert compute_calls(a) == base


def test_a_burst_of_bag_events_redraws_once():
    """[RED] R14 (L1-35 / L3-43): 20 bag updates before the timers drain cost one redraw."""
    a = opened()
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    for _ in range(20):
        a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    assert compute_calls(a) == base + 1


def test_a_skill_change_updates_the_head():
    """[RED] R14 (L1-35): after the skill rises the head shows the new rank."""
    a = boot_route(skills={ALCHEMY: ("Alchemy", 40)})
    show(a)
    set_skills(a, {ALCHEMY: ("Alchemy", 41)})
    drain_timers(a)
    assert "Alchemy (41)" in texts(a)


def test_the_addon_registers_no_event_beyond_the_plans_four():
    """[RED] R14 (L3-42): every event name the whole client registers with Ironledger_Professions
    booted, that it does not register without it, is one of the four redraw events or a
    lifecycle event that loads its saved variables."""
    from tests.wow_addon_harness import _toc_addon_files, ironledger_market_foundation_file

    def registered(a):
        out = set()
        for i in range(1, len(a.g._MOCK_FRAMES) + 1):
            out |= {k for k in a.g._MOCK_FRAMES[i]._events.keys()}
        return out
    base = load_addon(client="forever",
                      addon_path=_toc_addon_files() + [ironledger_market_foundation_file()])
    base.login()
    a = opened()
    new = registered(a) - registered(base)
    redraw = {"SKILL_LINES_CHANGED", "NEW_RECIPE_LEARNED", "LEARNED_SPELL_IN_SKILL_LINE",
              "BAG_UPDATE_DELAYED"}
    lifecycle = {"ADDON_LOADED", "PLAYER_LOGIN", "PLAYER_LOGOUT", "PLAYER_ENTERING_WORLD"}
    assert new <= redraw | lifecycle, new - redraw - lifecycle
    for e in sorted(redraw):
        assert a.is_registered(e), e


# ═════════════════════════════ the minimap button on this addon ════════════════════════════
def test_the_minimap_button_toggles_the_window_and_names_it_in_its_tooltip():
    """[RED] D6 (L1-31): `Ironledger_ProfessionsMinimapButton`, tooltip `Ironledger Professions`."""
    a = boot_route(skills=AL20)
    b = a.g.Ironledger_ProfessionsMinimapButton
    assert b is not None and b.GetParent(b)._name == "Minimap"
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines()[0] == "Ironledger Professions"
    b.Click(b)
    assert is_shown(a)
    b.Click(b)
    assert not is_shown(a)


# ═════════════════════════════ no routes for this client ═══════════════════════════════════
@pytest.mark.parametrize("data", [None, OTHER_PRODUCT], ids=["no-file", "other-product"])
def test_without_route_data_for_the_product_the_window_opens_with_an_empty_picker(data):
    """[RED] R16 (L2-29 / L3-40): no error, an empty picker and the one explanatory line."""
    a = boot_route(route_data=data)
    assert a.run_slash("/professions") is True
    assert is_shown(a)
    assert not py(a.g.Ironledger_Professions.Professions())
    assert NO_ROUTES in texts(a)
    assert a.g.Ironledger_Professions.ComputeView("Alchemy") is None
    assert a.run_slash("/professions") is True and not is_shown(a)




def test_a_steps_colour_ranges_size_to_their_text_and_the_recipe_has_its_own_line():
    """[RED] D3 top down (ADR 0688 D4: in the Details pane the name is the top line and the mark
    line sits under it): each colour range is as wide as its text and the next starts after it
    (none is cut short, as `100-1...` was in the client)."""
    def ranges(d):  # Uncommon Elixir turns yellow at 25: 20-24 orange, 25-29 yellow
        d["spells"][1002]["trivial_low"], d["spells"][1002]["trivial_high"] = 25, 40
    a = variant(ranges)
    show(a)
    cells_ = pane_cells(a, "Details")
    marks = [c for c in cells_ if re.fullmatch(r"\d+-\d+", plain(c["text"]))]
    first = [c for c in marks if c["y"] == marks[0]["y"]]
    assert len(first) >= 2
    for c in first:
        assert c["w"] == 6 * len(plain(c["text"]))
    for left, right in zip(first, first[1:]):
        assert left["x"] + left["w"] <= right["x"]
    names = [c for c in cells_ if c["font"] == "GameFontHighlightMed2"]
    assert len(names) == 1 and names[0]["y"] < marks[0]["y"]


# ═════════════════ ADR 0649: the lowest price wins, vendor or auction house ═════════════════
# World W's Empty Vial (3000) is sold by a vendor at 50c and needed 40 times (10 for 1002, 30 for
# 1003). With 10 listed at 10c (below the vendor) the window buys 10 at auction (100c) and 30 from
# the vendor (1500c): the item shows two rows, the vendor row with Need and Have left blank, and the
# route reads 5000 + 60 + 100 + 1500 = 6660. The row probes are `shopping_rows` / `shopping_row_marks`
# (`tests/ironledger_professions_lua.py`).
VIAL_BELOW = SCAN + [(3000, 10, 100)]            # 10 Empty Vials at 10c each
FORMULA = ["Elixir Formula", "1", "0", "1", coin(5000), coin(5000)]
PEACEBLOOM = ["Peacebloom", "10", "7", "3", coin(20), coin(60)]
VIAL_VENDOR_ONLY = ["Empty Vial", "40", "0", "40", coin(50), coin(2000)]
VIAL_AH = ["Empty Vial", "40", "0", "10", coin(10), coin(100)]
VIAL_VENDOR_ROW = ["Empty Vial", "", "", "30", coin(50), coin(1500)]


def test_the_window_draws_a_vendor_continuation_row_with_blank_need_and_have():
    """[RED] D4: a vendor-sold item with 10 units below its price shows two consecutive rows: the
    auction row (Need 40, Have 0, Buy 10 at 10c = 100c) then the vendor row (Need and Have blank,
    Buy 30 at 50c = 1500c) carrying the vendor mark; the route heading reads 6660."""
    a = opened(scan=VIAL_BELOW)
    assert shopping_rows(a) == [FORMULA, PEACEBLOOM, VIAL_AH, VIAL_VENDOR_ROW]
    assert shopping_row_marks(a) == [True, False, False, True]
    assert f"Route - {coin(6660)}" in plain(joined(a))


def test_a_vendor_item_with_no_listing_below_its_price_is_one_vendor_row():
    """[GUARD] D4: the default scan lists no Empty Vial, so it is one vendor row (40 at 50c) with
    its Need and Have shown."""
    a = opened()
    assert shopping_rows(a) == [FORMULA, PEACEBLOOM, VIAL_VENDOR_ONLY]
    assert shopping_row_marks(a) == [True, False, True]


def test_a_vendor_item_with_no_scan_at_all_is_one_vendor_row():
    """[GUARD] D1: with no scan the vendor prices the Empty Vial (40 at 50c) on one row; the foot
    still reads that there is no scan."""
    a = variant(_no_alternative, scan=None)
    show(a)
    rows = shopping_rows(a)
    assert [r for r in rows if r[0] == "Empty Vial"] == [VIAL_VENDOR_ONLY]
    assert NO_SCAN in joined(a)


def test_a_scan_landing_turns_a_vendor_row_into_a_split_through_one_redraw():
    """[RED] A shown window with one vendor row for Empty Vial: a scan listing 10 below the vendor
    lands, one recompute follows and the item reads as two rows with the route at 6660."""
    a = opened()
    assert shopping_rows(a)[-1] == VIAL_VENDOR_ONLY
    spy_compute(a)
    drain_timers(a)
    base = compute_calls(a)
    stage_scan(a, VIAL_BELOW, T + 1)
    assert compute_calls(a) == base + 1
    assert shopping_rows(a) == [FORMULA, PEACEBLOOM, VIAL_AH, VIAL_VENDOR_ROW]
    assert f"Route - {coin(6660)}" in plain(joined(a))


def test_a_scan_with_nothing_below_the_vendor_collapses_the_split_and_a_hidden_window_waits():
    """[RED] From the split, a hidden window computes nothing when a scan with no Empty Vial lands;
    on show it recomputes once and the item is one vendor row again, with no stale second row."""
    a = opened(scan=VIAL_BELOW)
    assert shopping_rows(a) == [FORMULA, PEACEBLOOM, VIAL_AH, VIAL_VENDOR_ROW]
    spy_compute(a)
    drain_timers(a)
    hide(a)
    base = compute_calls(a)
    stage_scan(a, SCAN, T + 2)
    assert compute_calls(a) == base
    show(a)
    assert compute_calls(a) == base + 1
    assert [r for r in shopping_rows(a) if r[0] == "Empty Vial"] == [VIAL_VENDOR_ONLY]
    assert f"Route - {coin(7060)}" in plain(joined(a))


def test_craftable_now_ignores_a_listing_below_a_vendor_price():
    """[GUARD] D3 out of scope: `craftable_now` is the bags alone (holdings, never an auction leg),
    so a listing below the vendor changes nothing."""
    v = compute(boot_route(skills=AL20, bags={2000: 10, 3000: 4}, scan=VIAL_BELOW), "Alchemy")
    assert v["steps"][0]["craftable_now"] == 4
    assert v["steps"][1]["craftable_now"] is None


def test_compute_a_split_case_is_pure_and_repeatable(db, monkeypatch, tmp_path):
    """[RED] D2: the Python parity case `vendor_undercut_in_part` through the addon's `ComputeView`:
    the hand pins (an auction row then a vendor row with Need and Have nil, total 850) hold, two
    computes answer alike, and the shared fixed inputs are exactly what they were."""
    from ironledger.ingest.addon_data.professions_data import render_lua
    from tests.ironledger_professions_fixtures import boot_case, build_world, load_cases
    from tests.ironledger_professions_lua import route_data_snapshot

    case = load_cases()["vendor_undercut_in_part"]
    me = build_world(case, db, monkeypatch, tmp_path)
    a = boot_case(case, render_lua(db), me)
    before = route_data_snapshot(a)
    first = project(compute(a, case["profession"]))
    second = project(compute(a, case["profession"]))
    assert subset(case["pins"], first) == []
    assert first == second
    assert route_data_snapshot(a) == before


def _negative_case_with_alternative():
    from tests.ironledger_professions_fixtures import load_cases

    case = load_cases()["negative_half_rounds_up"]
    case["spells"].append(dict(case["spells"][0], id=5003, name="Recipe 5003"))
    case["guides"][0]["steps"].append([1, 2, 5003, "alt"])
    return case


def test_a_negative_cost_is_drawn_as_0c_never_with_a_minus_sign(db, monkeypatch, tmp_path):
    """[RED] ADR 0679 (amends the minus-sign rule): a step netting -2c reads `Per point: ` and
    `Total: ` with coin(0), and no minus sign is drawn before a coin string."""
    from ironledger.ingest.addon_data.professions_data import render_lua
    from tests.ironledger_professions_fixtures import boot_case, build_world, load_cases

    case = load_cases()["negative_half_rounds_up"]
    me = build_world(case, db, monkeypatch, tmp_path)
    a = boot_case(case, render_lua(db), me)
    show(a)
    body = joined(a)
    assert "Per point: " + coin(0) in body
    assert "Total: " + coin(0) in body
    assert "-" + coin(2) not in body and '-[coin:' not in body
    assert "[coin:-" not in body


def test_a_negative_cost_reads_coin_0_in_the_alternatives_tip_0679(db, monkeypatch, tmp_path):
    """[RED] ADR 0679: the alternatives tip of the negative step shows coin(0) for per point and
    total, and no negative coin."""
    from ironledger.ingest.addon_data.professions_data import render_lua
    from tests.ironledger_professions_fixtures import boot_case, build_world

    case = _negative_case_with_alternative()
    me = build_world(case, db, monkeypatch, tmp_path)
    a = boot_case(case, render_lua(db), me)
    show(a)
    tip = hover_with(a, "(picked)")
    assert len(tip) == 1
    rows = [plain(r) for r in tip[0]]
    picked = next(r for r in rows if "(picked)" in r)
    assert picked.count(coin(0)) >= 2
    assert "[coin:-" not in "\n".join(rows) and "-" + coin(2) not in "\n".join(rows)


# ═════════════ ADR 0677 / 0682: crafting by any profession, any depth, any character ═════════════


def _any_depth_boot(db, monkeypatch, tmp_path, case, *, route_mutate=None):
    """The addon booted over a parity case (route data generated from its world). `route_mutate`
    receives the generated route data of the product as a dict and may edit it."""
    from ironledger.ingest.addon_data.professions_data import render_lua
    from tests.ironledger_professions_fixtures import boot_case, build_world, load_route_data
    from tests.suite_defaults import GAME

    me = build_world(case, db, monkeypatch, tmp_path)
    text = render_lua(db)
    if route_mutate is not None:
        data = load_route_data(text)[GAME]
        route_mutate(data)
        text = route_text(data=data, product=GAME)
    return boot_case(case, text, me)


def _mining(case, rank):
    """`case` with the logged-in character's Mining rank set."""
    me = next(c for c in case["characters"] if c["name"] == case["me"])
    me["skills"] = [[186, "Mining", rank]]
    return case


def test_the_rank_is_decided_live_restaging_mining_flips_a_trainable_recipe(db, monkeypatch, tmp_path):
    """[RED] ADR 0677 D4: Smelt is taught at a required Mining skill of 75. At Mining 74 it is not
    usable (10 Bar bought, 1000c); re-staged at 75 with no reload it is (10 held Ore, 0c)."""
    from tests.ironledger_professions_fixtures import load_cases

    case = load_cases()["other_trainable_at_exact_rank"]
    a = _any_depth_boot(db, monkeypatch, tmp_path, _mining(case, 74))
    assert compute(a, "Tailoring")["total"] == 1000
    set_skills(a, {197: ("Tailoring", 1), 186: ("Mining", 75)})
    assert compute(a, "Tailoring")["total"] == 0


def test_learning_forgetting_and_dropping_the_profession_change_the_plan(db, monkeypatch, tmp_path):
    """[RED] ADR 0677 D4: with Smelt not known and not taught, 10 Bar are bought (1000c); learning
    it makes the held Ore count (0c); dropping the Mining row (the spell still known) is 1000c
    again; restoring the row is 0c."""
    from tests.ironledger_professions_fixtures import load_cases

    case = load_cases()["other_recipe_neither_known_nor_taught_is_unusable"]
    a = _any_depth_boot(db, monkeypatch, tmp_path, case)
    assert compute(a, "Tailoring")["total"] == 1000
    a.set_known_spells([3901, 3902])
    assert compute(a, "Tailoring")["total"] == 0
    set_skills(a, {197: ("Tailoring", 1)})
    assert compute(a, "Tailoring")["total"] == 1000
    set_skills(a, {197: ("Tailoring", 1), 186: ("Mining", 79)})
    assert compute(a, "Tailoring")["total"] == 0


def test_a_known_spell_of_a_profession_the_character_lacks_is_unusable_in_the_window(
        db, monkeypatch, tmp_path):
    """[RED] ADR 0677 D1: the spell book knows Smelt but there is no Mining skill row: unusable, the
    held Ore unused (total 1000, no Ore line), and nothing errors."""
    from tests.ironledger_professions_fixtures import load_cases

    case = load_cases()["other_profession_not_had_is_unusable_even_if_known"]
    a = _any_depth_boot(db, monkeypatch, tmp_path, case)
    a.set_known_spells([3901, 3902])
    v = compute(a, "Tailoring")
    assert v["total"] == 1000
    assert [ln for ln in v["shopping"] if ln["item_id"] == 2770] == []


def test_route_data_lacking_the_skill_line_is_unusable_not_an_error(
        db, monkeypatch, tmp_path):
    """[RED] ADR 0677 D4: generated data whose intermediate lacks `skill_line_id` treats the recipe
    as unusable (10 Bar bought, 1000c) without a Lua error. The unedited data carries the field
    (the precondition)."""
    from tests.ironledger_professions_fixtures import load_cases

    def strip_line(data):
        entry = data["routes"]["Tailoring"]["intermediates"][2800][0]
        assert "skill_line_id" in entry
        del entry["skill_line_id"]

    held = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["other_known_held_ore_makes_the_bar_free"],
                           route_mutate=strip_line)
    assert compute(held, "Tailoring")["total"] == 1000


def test_route_data_lacking_the_trainer_skill_is_unusable_not_an_error(db, monkeypatch, tmp_path):
    """[RED] ADR 0677 D4: a trainer term with no `skill` (unknown) makes the recipe untrainable, so
    the held Ore are unused (1000c), with no Lua error. The unedited term carries the skill."""
    from tests.ironledger_professions_fixtures import load_cases

    def strip_skill(data):
        assert "skill" in data["trainer"][3902]
        del data["trainer"][3902]["skill"]

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["other_trainable_at_exact_rank"],
                        route_mutate=strip_skill)
    assert compute(a, "Tailoring")["total"] == 1000


def test_a_bag_change_redraws_the_open_window_with_the_new_chain(db, monkeypatch, tmp_path):
    """[RED] ADR 0677 D3: 4 Ore held (Bar buy 1000c, smelt 4 held + 6 bought): the shopping row is
    Ore, need 10, have 4, buy 6, and no Bar row; with 10 Ore in the bags the reopened window reads
    need 10, have 10, buy 0."""
    from tests.ironledger_professions_fixtures import load_cases

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["other_known_buys_ore_when_cheaper_mixed_held"])
    show(a)
    rows = shopping_rows(a)
    assert rows[0][:4] == ["Ore", "10", "4", "6"] and all(r[0] != "Bar" for r in rows)
    a.set_bag_item(0, 1, 2770, 10)
    a.fire("BAG_UPDATE_DELAYED")
    reopen(a)
    rows = shopping_rows(a)
    assert rows[0][:4] == ["Ore", "10", "10", "0"] and all(r[0] != "Bar" for r in rows)


def test_compute_at_depth_is_pure_and_repeatable_including_cycle_data(db, monkeypatch, tmp_path):
    """[GUARD] ADR 0677 D4: for the Bronze chain and the cycle cases two computes answer alike (and
    equal the stored golden once recaptured is not asserted here), and the shared route data is
    exactly what it was."""
    from tests.ironledger_professions_fixtures import load_cases
    from tests.ironledger_professions_lua import route_data_snapshot

    for name in ("two_level_chain_bronze_from_ore", "mutual_cycle_terminates_and_buys", "cycle_guard"):
        a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()[name])
        before = route_data_snapshot(a)
        first, second = project(compute(a, "Tailoring")), project(compute(a, "Tailoring"))
        assert first == second
        assert route_data_snapshot(a) == before


def test_the_crafts_rows_are_drawn_under_the_shopping_list(db, monkeypatch, tmp_path):
    """[RED] ADR 0682 D4: for the Bronze chain the window draws a `Crafts` heading under the
    shopping list and one row per craft, deepest first: Copper Bar, Tin Bar, then Bronze, each
    `[recipe, 'Item xN', crafts, crafter]`. The rows follow the shopping rows (the Total row ends
    the shopping list)."""
    from tests.ironledger_professions_fixtures import load_cases
    from tests.ironledger_professions_lua import crafts_rows

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["two_level_chain_bronze_from_ore"])
    show(a)
    assert crafts_rows(a) == [["Recipe 3902", "Copper Bar x5", "5", "A"],
                              ["Recipe 3904", "Tin Bar x5", "5", "A"],
                              ["Recipe 3905", "Bronze x10", "5", "A"]]


def test_no_crafts_rows_when_the_plan_crafts_nothing(db, monkeypatch, tmp_path):
    """[RED] ADR 0682 D4: a plan that crafts nothing draws no `Crafts` heading."""
    from tests.ironledger_professions_fixtures import load_cases

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()["other_recipe_neither_known_nor_taught_is_unusable"])
    show(a)
    assert "Crafts" not in [plain(t) for t in texts(a)]


# ═════════════ ADR 0678: a product a later step uses is kept for it ═════════════
_DISPOSITION_WORD = re.compile(r"\b(DE|AH|Vendor|Unpriced)\b")


def _keep_window(db, monkeypatch, tmp_path, name):
    from tests.ironledger_professions_fixtures import load_cases

    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()[name])
    show(a)
    return a


def _keep_marks(a):
    return [plain(t) for t in texts(a) if "Keep " in plain(t) and not plain(t).startswith("For ")]


def test_a_fully_kept_step_wears_keep_and_no_disposition_mark(db, monkeypatch, tmp_path):
    """[RED] ADR 0678 D4/D6: the step that makes 10 Belt for the next step wears `Keep 10` in its mark
    line, in place of the disposition word, and hovering it names the later recipe."""
    a = _keep_window(db, monkeypatch, tmp_path, "keep_product_fully_kept")
    assert "Recipe 4801" in joined(a) and "Recipe 4802" in joined(a)
    marks = _keep_marks(a)
    assert len(marks) == 1 and "Keep 10" in marks[0]
    assert not _DISPOSITION_WORD.search(marks[0])
    assert [plain(x) for x in hover_with(a, "For ")[0]] == ["For Recipe 4802 (10)"]


def test_a_partly_kept_step_wears_keep_and_the_disposition_and_two_recipes_two_lines(db, monkeypatch, tmp_path):
    """[RED] ADR 0678 D4: a step that makes more than it keeps wears `Keep 5` and its disposition
    word; two later recipes are two hover lines in route order."""
    a = _keep_window(db, monkeypatch, tmp_path, "keep_product_partly_kept")
    marks = _keep_marks(a)
    assert len(marks) == 1 and "Keep 5" in marks[0]
    assert _DISPOSITION_WORD.search(marks[0]) or any(
        plain(t) in ("DE", "AH", "Vendor") for t in texts(a))
    assert [plain(x) for x in hover_with(a, "For ")[0]] == ["For Recipe 4802 (5)"]
    b = _keep_window(db, monkeypatch, tmp_path / "two", "keep_by_two_later_steps_in_route_order")
    assert [plain(x) for x in hover_with(b, "For ")[0]] == ["For Recipe 4802 (5)", "For Recipe 4803 (5)"]


def test_keep_re_derives_after_a_bag_change_through_the_one_coalescer(db, monkeypatch, tmp_path):
    """[RED] ADR 0678 D6: three Belt land in the bags and the window re-picks once: the step keeps 7,
    not 10 (the held belts are drawn first)."""
    a = _keep_window(db, monkeypatch, tmp_path, "keep_product_fully_kept")
    assert any("Keep 10" in m for m in _keep_marks(a))
    spy_compute(a)
    a.set_bag_item(0, 1, 2801, 3)
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    marks = _keep_marks(a)
    assert len(marks) == 1 and "Keep 7" in marks[0]
    assert compute_calls(a) == 1


def test_compute_is_repeatable_with_keep_and_a_bag_event_keeps_the_same_keep(db, monkeypatch, tmp_path):
    """[RED] Two computes of a keeping plan answer the same, the shared inputs are untouched, and an
    unrelated bag event does not change what is kept."""
    from tests.ironledger_professions_fixtures import load_cases
    from tests.ironledger_professions_lua import route_data_snapshot

    name = "keep_pool_depletes_only_by_the_picked_alternative"
    a = _any_depth_boot(db, monkeypatch, tmp_path, load_cases()[name])
    before = route_data_snapshot(a)
    first, second = project(compute(a, "Tailoring")), project(compute(a, "Tailoring"))
    assert first == second
    assert first["steps"][0]["keep"] == [5, 10, [[4804, "Recipe 4804", 5]]]
    a.fire("BAG_UPDATE_DELAYED")
    drain_timers(a)
    assert project(compute(a, "Tailoring"))["steps"][0]["keep"] == [5, 10, [[4804, "Recipe 4804", 5]]]
    assert route_data_snapshot(a) == before
