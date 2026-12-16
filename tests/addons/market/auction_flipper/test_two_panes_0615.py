"""ADR 0615 -- "The Vendor Flips tab is laid out like Auctionator's Shopping tab". RED phase
(`red-phase`, ADR 0139), authoring the orchestrator's ratified plan (design ensemble L2 + L3).

The REAL vendored LibStub and LibAHTab run; `tests/auctionflipper_tab.py` stands in only what
the client supplies (the auction house frame, Blizzard's templates, `PanelTemplates_*`,
`GetMoneyString`, `ITEM_QUALITY_COLORS`). Every [RED] fails because the feature is missing (no
auctions list, no mini tabs, no name or profit cell, no `name` on an entry, the 0613 anchors),
never on a harness error. [GUARD] tests pass today and must stay green.

Decisions the plan left to the writer, pinned here:

* The item quality colour is Blizzard's `ITEM_QUALITY_COLORS[quality].hex` (Blizzard_Colors,
  the table every Blizzard name colouring reads). The quality is staged everywhere the client
  answers it (the item info, the scan row, `GetItemQualityByID`, the link's colour prefix), so the
  specs hold whichever of those the addon reads, but a colour the addon wrote itself is caught by
  `test_the_name_colour_is_blizzards_quality_colour_not_one_of_the_addons_own`.
* A commodity row's lines are the profitable tiers the buy works from (an unprofitable tier is
  never staged here); a known commodity's line is the scan's own unit price.
* Where the plan allows two texts (a row that left the board shows either the sentence or the
  state line's notice) the specs accept either and say so.

Not written (the harness cannot answer them, or the plan leaves the value open): the colour of a
name whose quality the client does not know, a stack of more than one unit in an item row's
Profit, a tie between equal prices, the look of the real Blizzard widgets.
"""
from __future__ import annotations

from tests import REPO_ROOT

import re
import xml.etree.ElementTree as ET
from pathlib import Path


from tests.auctionflipper_mock import (
    buy_button_enabled,
    click_line,
    click_row,
    commodity_start_calls,
    fire_commodity_search_results_updated,
    modern_bid_calls,
    resolve_browse,
    search_query_calls,
    selected_index,
    stage_commodity_search_results,
    state_line_text,
)
from tests.auctionflipper_tab import (
    browse_query_calls,
    click_mini_tab,
    line_log,
    tooltip_log,
    cell_justify_h,
    cell_style_calls,
    cell_text,
    close_ah,
    fire_browse_results_updated,
    frame,
    frame_points,
    frame_shown,
    frame_size_calls,
    gsc,
    list_click,
    list_columns,
    list_entries,
    list_has_selection_callback,
    list_highlighted,
    list_shown,
    list_state,
    list_wiring,
    mini_tab_state,
    NameCell,
    money_cell_amounts,
    set_quality_colour,
    show_ah,
    stage_browse_results,
    tab_field_is_frame,
    tab_fontstring_font_object,
    tab_frame,
    tab_texts_under_tab,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    GORILLA_BONUS,
    GORILLA_NAME,
    G_KEY,
    LEGGINGS,
    LEGGINGS_LINK,
    LINEN,
    MONKEY,
    MONKEY_BONUS,
    MONKEY_NAME,
    M_KEY,
    SEARCHING,
    SWORD,
    TIMEOUT,
    answer,
    auction,
    boot_board,
    boot_variants,
    item_key,
    keys,
    rescan,
    stage_scan,
)
from tests.ironledger_market_mock import forever_link

ROOT = REPO_ROOT
XML = ROOT / "addons" / "Ironledger_Market" / "Features" / "AuctionFlipperTemplates.xml"

LINEN_LINK = forever_link(LINEN, "Linen Cloth")
BOARD = [(GORILLA, 1, 80), (MONKEY, 1, 90)]
GOR = item_key(SWORD, 18, 14303)
MON = item_key(SWORD, 18, 14302)
CLICK_A_FLIP = "Click a flip to see its auctions."
MIXED = [(GORILLA, 1, 80), (MONKEY, 1, 90), (LEGGINGS_LINK, 1, 9000)]
MIXED_VENDOR = {SWORD: 500, LEGGINGS: 20000}
TAB = "AuctionFlipperTab"
LISTS = {"flips": "AuctionFlipperFlipsList", "cant_afford": "AuctionFlipperCantAffordList",
         "auctions": "AuctionFlipperAuctionsList"}
GREEN = "|cff19ff19"
RED = "|cffff1919"


def _board(listings=None, **kw):
    a = boot_board(listings or BOARD, **kw)
    show_ah(a)
    return a


def _mixed():
    return _board(MIXED, vendor=MIXED_VENDOR, money=1000)


def _lines(a):
    """The right pane as (price, profit, available) per line."""
    return [(e["price"], e["profit"], e["totalQuantity"]) for e in list_entries(a, "auctions")]


def _core(entries):
    """A left entry without its display `name` and tooltip `itemLink` (the fields 0613 pinned)."""
    return [{k: v for k, v in e.items() if k not in ("name", "itemLink", "avgProfit", "profitPerRun")} for e in entries]


def _mini(a, which):
    m = mini_tab_state(a, which)
    assert m is not None, f"the {which} mini tab was not created"
    return m


def _labels(a):
    return [_mini(a, w)["text"] for w in ("flips", "cant_afford")]


def _pane(a):
    st = list_state(a, "auctions")
    assert st is not None, "the auctions list was not created"
    return st


def _buy(a):
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)


def _armed_gorilla(results=None):
    """A board with the Gorilla row clicked and its item search answered (default: one auction
    at 80c): Buy is armed and the right pane holds the answer."""
    a = _board()
    click_row(a, 1)
    answer(a, GOR, results or [auction(1, 80)])
    return a


def _pts(a, target):
    pts = frame_points(a, target)
    assert pts is not None, f"{target} does not exist"
    return pts


def _has_point(pts, *, rel, rel_point=None, point=None):
    """Is there a point anchored to `rel` (a name, or any name in a set) matching the rest?"""
    rels = {rel} if isinstance(rel, str) else set(rel)
    for p in pts:
        if p["rel"] not in rels:
            continue
        if rel_point is not None and not any(rp in (p["relPoint"] or "") for rp in
                                             ([rel_point] if isinstance(rel_point, str) else rel_point)):
            continue
        if point is not None and point not in (p["point"] or ""):
            continue
        return True
    return False


# ── D1: the frame ──────────────────────────────────────────────────────────────────────────────
def test_the_content_frame_is_anchored_like_the_shopping_tab_and_never_sized():
    """[RED] D1: 40 below the top of the auction house frame, flush left, 4 from the right and 27
    from the bottom; no SetSize/SetWidth/SetHeight on it, and reshowing re-anchors nothing."""
    a = _board()
    want = {("TOP", "AuctionHouseFrame", "TOP", 0, -40),
            ("LEFT", "AuctionHouseFrame", "LEFT", 0, 0),
            ("BOTTOMRIGHT", "AuctionHouseFrame", "BOTTOMRIGHT", -4, 27)}
    got = [(p["point"], p["rel"], p["relPoint"], p["x"], p["y"]) for p in _pts(a, TAB)]
    assert set(got) == want and len(got) == 3
    assert frame_size_calls(a, TAB) == {"width": [], "height": []}
    close_ah(a)
    show_ah(a)
    assert len(_pts(a, TAB)) == 3


def test_both_left_lists_take_half_the_tab():
    """[RED] D3 (amended 2026-12-04, and by ADR 0617 D5): neither left list is ever sized (no
    SetWidth/SetSize); the Flips list has a RIGHT anchor to the tab's CENTER, so the left pane is
    half the tab (the Can't afford list alone spans the tab: its own spec); no fixed height, and
    both stand in the same place from the left; the auctions list is sized by nothing and is
    anchored to the left pane's right edge and the tab's right edge."""
    a = _board()
    for name in (LISTS["flips"], LISTS["cant_afford"]):
        assert frame_size_calls(a, name) == {"width": [], "height": []}, name
        assert any(p["point"] == "RIGHT" and p["rel"] == TAB for p in _pts(a, name)), name
    assert _has_point(_pts(a, LISTS["flips"]), rel=TAB, rel_point="CENTER", point="RIGHT")
    left = lambda n: sorted(str(p) for p in _pts(a, n) if p["point"] != "RIGHT")
    assert left(LISTS["flips"]) == left(LISTS["cant_afford"]), \
        "the two left lists must stand in the same place"
    assert frame_size_calls(a, TAB)["width"] == []
    assert frame_size_calls(a, LISTS["auctions"]) == {"width": [], "height": []}
    pts = _pts(a, LISTS["auctions"])
    assert _has_point(pts, rel={LISTS["flips"], LISTS["cant_afford"]},
                      rel_point=("RIGHT",)), "anchored to the left pane's right edge"
    assert _has_point(pts, rel=TAB, rel_point=("RIGHT",)), "anchored to the tab's right edge"


def test_the_three_lists_sit_below_the_top_bar_and_above_the_bottom_bar():
    """[RED] D3/D4/D5: each list's top hangs from a top bar part or a mini tab, its bottom stands
    on a bottom bar part, so no height is measured once."""
    a = _board()
    top = {"tab.scanSummaryText", "tab.scanAgeText", "AuctionFlipperScanButton",
           "AuctionFlipperFlipsMiniTab", "AuctionFlipperCantAffordMiniTab"}
    bottom = {"tab.stateText", "AuctionFlipperBuyButton"}
    for which, name in LISTS.items():
        pts = _pts(a, name)
        assert _has_point(pts, rel=top, rel_point="BOTTOM", point="TOP"), f"{which}: top"
        assert _has_point(pts, rel=bottom, rel_point="TOP", point="BOTTOM"), f"{which}: bottom"


# ── D2/D5: the bars ────────────────────────────────────────────────────────────────────────────
def test_the_top_bar_has_the_summary_at_the_left_and_the_age_beside_the_scan_button():
    """[RED] D2: the summary in GameFontNormal at the tab's top left, the Scan button at its top
    right, the scan age left of the Scan button."""
    a = _board()
    assert tab_fontstring_font_object(a, "scanSummaryText") == "GameFontNormal"
    assert _has_point(_pts(a, "tab.scanSummaryText"), rel=TAB, rel_point="TOPLEFT"), "summary"
    assert _has_point(_pts(a, "AuctionFlipperScanButton"), rel=TAB, rel_point="TOPRIGHT",
                      point="TOPRIGHT"), "scan button"
    assert _has_point(_pts(a, "tab.scanAgeText"), rel="AuctionFlipperScanButton",
                      rel_point="LEFT"), "scan age"


def test_the_bottom_bar_has_the_state_line_beside_buy_and_buy_at_the_right():
    """[RED] D5 (amended: the state line reads right-aligned against Buy, see
    `test_auctionflipper_state_line_by_buy_0615.py`): the state line's RIGHT on Buy's LEFT, the
    Buy button at the tab's bottom right (and no longer hanging from the top bar)."""
    a = _board()
    assert _has_point(_pts(a, "tab.stateText"), rel="AuctionFlipperBuyButton", rel_point="LEFT",
                      point="RIGHT"), "state line"
    buy = _pts(a, "AuctionFlipperBuyButton")
    assert _has_point(buy, rel=TAB, rel_point="BOTTOMRIGHT", point="BOTTOMRIGHT"), "buy button"
    assert not any("TOP" in (p["point"] or "") for p in buy), "Buy left the top bar"


# ── D3: the mini tabs ──────────────────────────────────────────────────────────────────────────
def test_the_pane_opens_on_flips_with_counted_labels_and_the_other_list_hidden():
    """[RED] D3: two PanelTopTabButtonTemplate mini tabs (ids 1 and 2) under the tab, labelled
    with their counts, Flips selected, the Flips list shown and Can't afford hidden."""
    a = _mixed()
    flips, cant = _mini(a, "flips"), _mini(a, "cant_afford")
    assert (flips["text"], cant["text"]) == ("Flips (2)", "Can't afford (1)")
    assert (flips["selected"], cant["selected"]) == (True, False)
    assert (flips["id"], cant["id"]) == (1, 2)
    for m in (flips, cant):
        assert m["template"] == "PanelTopTabButtonTemplate" and m["parentName"] == TAB
    assert tab_field_is_frame(a, "flipsMiniTab", "AuctionFlipperFlipsMiniTab")
    assert tab_field_is_frame(a, "cantAffordMiniTab", "AuctionFlipperCantAffordMiniTab")
    assert tab_field_is_frame(a, "auctionsList", LISTS["auctions"])
    assert (list_shown(a, "flips"), list_shown(a, "cant_afford"), list_shown(a, "auctions")) == (
        True, False, True)


def test_an_empty_board_labels_both_mini_tabs_zero_and_they_stay_usable():
    """[RED] D3: no scan: "Flips (0)" and "Can't afford (0)", and a click still switches lists."""
    a = boot_variants()
    show_ah(a)
    assert _labels(a) == [
        "Flips (0)", "Can't afford (0)"]
    click_mini_tab(a, "cant_afford")
    assert (list_shown(a, "cant_afford"), list_shown(a, "flips")) == (True, False)


def test_the_counts_follow_the_board_at_the_exact_gold_boundary_and_past_a_hundred():
    """[RED] D3/0472: exactly the price in gold is a flip; one copper less moves the row to Can't
    afford on the next scan; two hundred rows read "Flips (200)" in full."""
    a = boot_board([(LEGGINGS_LINK, 1, 9000)], vendor=MIXED_VENDOR, money=9000)
    show_ah(a)
    assert _labels(a) == [
        "Flips (1)", "Can't afford (0)"]
    a.set_money(8999)
    rescan(a, [(LEGGINGS_LINK, 1, 9000)], vendor=MIXED_VENDOR)
    assert _labels(a) == [
        "Flips (0)", "Can't afford (1)"]
    items, listings = {}, []
    for i in range(200):
        items[10000 + i] = 500
        listings.append((forever_link(10000 + i, f"Fixture {i}"), 1, 100 + i))
    big = boot_board(listings, vendor=items, levels={})
    show_ah(big)
    assert _mini(big, "flips")["text"] == "Flips (200)"


def test_a_click_on_a_mini_tab_switches_the_lists_and_changes_nothing_else():
    """[RED] D3: Can't afford shows and hides Flips, Flips the reverse, twice over; no browse, no
    rewiring, no selection change, the entries as they were."""
    a = _mixed()
    click_row(a, 2)
    before = (selected_index(a), list_entries(a, "flips"), list_entries(a, "cant_afford"),
              len(browse_query_calls(a)))
    for _ in range(2):
        click_mini_tab(a, "cant_afford")
        assert (list_shown(a, "flips"), list_shown(a, "cant_afford")) == (False, True)
        assert (_mini(a, "flips")["selected"], _mini(a, "cant_afford")["selected"]) == (
            False, True)
    for _ in range(2):
        click_mini_tab(a, "flips")
        assert (list_shown(a, "flips"), list_shown(a, "cant_afford")) == (True, False)
        assert (_mini(a, "flips")["selected"], _mini(a, "cant_afford")["selected"]) == (
            True, False)
    assert (selected_index(a), list_entries(a, "flips"), list_entries(a, "cant_afford"),
            len(browse_query_calls(a))) == before
    for which in ("flips", "cant_afford", "auctions"):
        w = list_wiring(a, which)
        assert (w["providerSets"], w["layoutSets"]) == (1, 1), which


def test_the_chosen_mini_tab_stays_chosen_across_a_rescan_even_when_its_list_empties():
    """[RED] D3: on Can't afford, a rescan that leaves nothing short re-counts the labels and
    keeps that tab selected and its (empty) list shown."""
    a = _mixed()
    click_mini_tab(a, "cant_afford")
    rescan(a, [(GORILLA, 1, 80)], vendor=MIXED_VENDOR)
    assert _labels(a) == [
        "Flips (1)", "Can't afford (0)"]
    assert _mini(a, "cant_afford")["selected"] is True
    assert (list_shown(a, "cant_afford"), list_shown(a, "flips")) == (True, False)
    assert list_entries(a, "cant_afford") == []


def test_the_selected_flip_and_its_auctions_survive_a_trip_to_cant_afford_and_back():
    """[RED] D3/D4: switching tabs keeps the selection, the right pane and the highlight, and
    runs no second lookup."""
    a = _mixed()
    click_row(a, 1)
    answer(a, GOR, [auction(1, 80)])
    lookups = (len(browse_query_calls(a)), len(search_query_calls(a)))
    click_mini_tab(a, "cant_afford")
    assert selected_index(a) == 1 and _lines(a) == [(80, 420, 1)]
    click_mini_tab(a, "flips")
    assert selected_index(a) == 1 and _lines(a) == [(80, 420, 1)]
    assert list_highlighted(a, "flips") == [True, False]
    assert (len(browse_query_calls(a)), len(search_query_calls(a))) == lookups


def test_the_buy_button_is_hidden_on_cant_afford_and_buys_the_flips_choice_when_back():
    """[RED] D3/D5 (amended by ADR 0617 D5): the Can't afford view hides the Buy button (it has
    no right pane to act on); back on Flips the one-press Buy buys the flip chosen before."""
    a = _mixed()
    click_row(a, 1)
    answer(a, GOR, [auction(1, 80)])
    click_mini_tab(a, "cant_afford")
    assert frame_shown(a, "AuctionFlipperBuyButton") is False
    click_mini_tab(a, "flips")
    assert frame_shown(a, "AuctionFlipperBuyButton") is True
    _buy(a)
    assert modern_bid_calls(a) == [{"auctionID": 1, "amount": 80}]


# ── D3/D4/D6: columns and templates ────────────────────────────────────────────────────────────
def _summ(cols):
    return [(c["headerText"], c["cellTemplate"], c["extra"]) for c in cols]


def test_the_flips_columns_are_name_profit_per_run_and_total_profit():
    """[RED] D3 (amended by ADR 0616 D1): Name (fill, the name cell, field `name`), Profit / run
    (fixed, money cell, field `profitPerRun`), Total profit (fixed, money cell, field `totalProfit`),
    in that order; no Blizzard item display cell."""
    a = _board()
    cols = list_columns(a, "flips")
    assert _summ(cols) == [("Name", "AuctionFlipperNameCellTemplate", ["name"]),
                           ("Profit / run", "AuctionFlipperMoneyCellTemplate", ["profitPerRun"]),
                           ("Total profit", "AuctionFlipperMoneyCellTemplate", ["totalProfit"])]
    # ADR 0617 D1: the headers sort, so the columns are no longer built unsortable; the shape
    # (a fill name column, fixed money columns) is what stays pinned.
    assert [c["constraint"] for c in cols] == ["fill", "fixed", "fixed"]


def test_the_cant_afford_list_columns_are_name_total_profit_and_gold_short():
    """[RED] D3/D6 (amended by ADR 0617 D6): Name (fill), Total profit (money cell), Gold short
    (money cell)."""
    a = _board()
    cols = list_columns(a, "cant_afford")
    assert _summ(cols) == [("Name", "AuctionFlipperNameCellTemplate", ["name"]),
                           ("Total profit", "AuctionFlipperMoneyCellTemplate", ["totalProfit"]),
                           ("Gold short", "AuctionFlipperMoneyCellTemplate", ["goldShort"])]
    assert [c["constraint"] for c in cols] == ["fill", "fixed", "fixed"]


def test_the_auctions_list_columns_and_wiring():
    """[RED] D4: Price, Profit, Available; Blizzard's item list template under the tab; the
    provider and layout set once, a highlight callback and no selection callback."""
    a = _board()
    cols = list_columns(a, "auctions")
    assert _summ(cols) == [("Price", "AuctionFlipperMoneyCellTemplate", ["price"]),
                           ("Profit", "AuctionFlipperProfitCellTemplate", ["profit"]),
                           ("Available", "AuctionHouseTableCellQuantityTemplate", [])]
    assert all(c["kind"].startswith("AddUnsortable") for c in cols)
    w = list_wiring(a, "auctions")
    assert w is not None, "the auctions list was not created"
    assert w["template"] == "AuctionHouseItemListTemplate" and w["parentName"] == TAB
    assert (w["providerSets"], w["layoutSets"], w["highlightSets"], w["selectionSets"]) == (1, 1, 1, 0)
    assert w["providerFns"] is True
    assert list_has_selection_callback(a, "auctions") is False


def test_no_list_uses_blizzards_item_display_cell():
    """[RED] D6: no column of any list names the item display template directly (the name goes
    through our own cell template), and the Flips and Can't afford lists no longer carry a quantity cell."""
    a = _board()
    cols = {w: list_columns(a, w) for w in ("flips", "cant_afford", "auctions")}
    assert all(cols.values()), "arrange: the lists must exist"
    for w, cs in cols.items():
        assert all(c["cellTemplate"] != "AuctionHouseTableCellItemDisplayTemplate" for c in cs), w
    assert all(c["cellTemplate"] != "AuctionHouseTableCellQuantityTemplate"
               for w in ("flips", "cant_afford") for c in cols[w])
    assert list_columns(a, "flips")[0]["cellTemplate"] == "AuctionFlipperNameCellTemplate"


def _virtual_templates():
    out = {}
    for el in ET.parse(XML).getroot().iter():
        if el.get("virtual") == "true" and el.get("name"):
            out[el.get("name")] = [s for s in re.split(r"[,\s]+", el.get("inherits") or "") if s]
    return out


def test_the_name_cell_inherits_the_item_display_cell_and_the_profit_cell_the_text_cell():
    """[RED] D6 (amended 0615, 2026-12-04): the name cell template is declared in the templates
    file and inherits Blizzard's item display cell (icon, border, name text); the profit cell
    stays Blizzard's text cell, and the name cell is no longer one."""
    tpl = _virtual_templates()
    assert "AuctionHouseTableCellItemDisplayTemplate" in tpl.get("AuctionFlipperNameCellTemplate", [])
    assert "AuctionHouseTableCellTextTemplate" not in tpl.get("AuctionFlipperNameCellTemplate", [])
    assert "AuctionHouseTableCellTextTemplate" in tpl.get("AuctionFlipperProfitCellTemplate", [])


def test_every_template_of_ours_inherits_only_blizzards_and_no_column_names_the_item_display_cell():
    """[GUARD] D6: the templates file inherits Blizzard's frames only, and no column of any list
    names the item display cell directly (the name column goes through our own template)."""
    for name, inherits in _virtual_templates().items():
        assert inherits, name
        assert all(i.startswith(("AuctionHouse", "AuctionFlipper", "PanelTop", "UIPanel"))
                   for i in inherits), (name, inherits)
    a = _board()
    for w in ("flips", "cant_afford", "auctions"):
        for c in list_columns(a, w):
            assert c["cellTemplate"] != "AuctionHouseTableCellItemDisplayTemplate", w


SWORD_ICON = 135349
LEGGINGS_ICON = 134585


def _name_cell(a, entry):
    cell = NameCell(a, "AuctionFlipperNameCellTemplate", "name")
    keyinfo_calls = cell.populate(entry)
    return cell, keyinfo_calls


def test_a_flips_name_cell_shows_the_coloured_name_and_the_items_icon():
    """[RED] D3/D6 (amended 2026-12-04): the cell's Text is the entry's coloured name and its Icon
    is shown with exactly `C_Item.GetItemIconByID`'s answer for the row's item."""
    a = boot_board(BOARD, quality={SWORD: 3}, kinds={SWORD: False})
    a.set_item_meta(SWORD, name=GORILLA_NAME, quality=3, icon=SWORD_ICON)
    show_ah(a)
    e = list_entries(a, "flips")[0]
    cell, _ = _name_cell(a, e)
    st = cell.state()
    assert st["text"] == e["name"] and GORILLA_NAME in st["text"]
    assert st["hasIcon"] is True and st["shown"] is True
    assert st["textures"] == [SWORD_ICON]


def test_a_cant_afford_name_cell_shows_the_coloured_name_and_the_items_icon():
    """[RED] D3/D6: the same on the Can't afford list's row."""
    a = _mixed()
    a.set_item_meta(LEGGINGS, name="Leggings", quality=2, icon=LEGGINGS_ICON)
    (e,) = list_entries(a, "cant_afford")
    assert e["itemKey"]["itemID"] == LEGGINGS
    cell, _ = _name_cell(a, e)
    st = cell.state()
    assert st["text"] == e["name"]
    assert st["hasIcon"] is True and st["shown"] is True
    assert st["textures"] == [LEGGINGS_ICON]


def test_an_icon_the_client_has_not_loaded_hides_the_icon_requests_it_once_and_repaints_on_arrival():
    """[RED] D3: the icon answers nil: the Icon is hidden, the client is asked for the item once
    however often the cell repaints, and that item's GET_ITEM_INFO_RECEIVED refreshes both left
    lists, after which the cell shows the icon."""
    a = boot_board(BOARD, quality={SWORD: 3}, kinds={SWORD: False})
    a.set_item_meta(SWORD, name=GORILLA_NAME, quality=3, icon=None)
    show_ah(a)
    e = list_entries(a, "flips")[0]
    before_requests = a.item_load_requests().count(SWORD)
    cell, _ = _name_cell(a, e)
    cell.populate(e)
    cell.populate(e)
    st = cell.state()
    assert st["hasIcon"] is True and st["shown"] is False and st["textures"] in ([], [None])
    assert st["text"] == e["name"]
    assert a.item_load_requests().count(SWORD) == before_requests + 1
    before = (list_wiring(a, "flips")["refresh"], list_wiring(a, "cant_afford")["refresh"])
    a.set_item_meta(SWORD, name=GORILLA_NAME, quality=3, icon=SWORD_ICON)
    a.fire("GET_ITEM_INFO_RECEIVED", SWORD, True)
    after = (list_wiring(a, "flips")["refresh"], list_wiring(a, "cant_afford")["refresh"])
    assert after[0] > before[0] and after[1] > before[1]
    cell.populate(list_entries(a, "flips")[0])
    st = cell.state()
    assert st["shown"] is True and st["textures"][-1] == SWORD_ICON


def test_the_name_cell_never_runs_blizzards_item_key_fill_in():
    """[RED] D6: the cell fills itself from its row's name and item id; Blizzard's own fill-in
    (`GetItemKeyInfo` through the item key mixin's Populate) is never called by it."""
    a = boot_board(BOARD, quality={SWORD: 3}, kinds={SWORD: False})
    a.set_item_meta(SWORD, name=GORILLA_NAME, quality=3, icon=SWORD_ICON)
    show_ah(a)
    e = list_entries(a, "flips")[0]
    cell, calls = _name_cell(a, e)
    assert cell.state()["textures"] == [SWORD_ICON], "arrange: the cell must fill itself"
    assert calls == 0


def test_the_name_cell_makes_no_texture_or_colour_call_but_its_icon_texture():
    """[RED] D6: the only texture call the name cell makes is Icon:SetTexture with the item's own
    icon; no colour, vertex colour or other style call lands on it."""
    a = boot_board(BOARD, quality={SWORD: 3}, kinds={SWORD: False})
    a.set_item_meta(SWORD, name=GORILLA_NAME, quality=3, icon=SWORD_ICON)
    show_ah(a)
    e = list_entries(a, "flips")[0]
    cell, _ = _name_cell(a, e)
    st = cell.state()
    assert st["textures"] == [SWORD_ICON]
    assert st["styleCalls"] == 0


def test_the_name_cell_shows_the_one_field_it_was_given():
    """[RED] D6: `Init(owner, field)` then `Populate(row)` sets the text to that field of the row
    and to nothing else."""
    a = boot_variants()
    assert cell_text(a, "AuctionFlipperNameCellTemplate", "name", {"name": "|cffffffffA (5)|r", "itemKey": {"itemID": SWORD}}) == \
        "|cffffffffA (5)|r"
    assert cell_text(a, "AuctionFlipperNameCellTemplate", "label", {"label": "X", "name": "Y", "itemKey": {"itemID": SWORD}}) == "X"


def test_the_profit_cell_is_green_when_positive_and_red_when_zero_or_negative():
    """[RED] D4: Blizzard's green for a gain, its red with a minus sign for zero or a loss, the
    coin text of the amount, and no colour call of the cell's own."""
    a = boot_variants()
    for profit, want in ((420, GREEN + gsc(420) + "|r"), (1, GREEN + gsc(1) + "|r"),
                         (0, RED + "-" + gsc(0) + "|r"), (-200, RED + "-" + gsc(200) + "|r")):
        assert cell_text(a, "AuctionFlipperProfitCellTemplate", "profit", {"profit": profit}) == want, profit
    assert cell_style_calls(a, "AuctionFlipperProfitCellTemplate", "profit", {"profit": -5}) == 0


def test_the_profit_cell_right_aligns_its_text():
    """[RED] D4 (amended 2026-12-04): like Blizzard's quantity cells (`self.Text:SetJustifyH("RIGHT")`
    in Init, Blizzard_AuctionHouseTableBuilder.lua:181), the Profit cell right-aligns its Text; the
    template declares justifyH="LEFT" (xml:24)."""
    a = boot_variants()
    assert cell_justify_h(a, "AuctionFlipperProfitCellTemplate", "profit", {"profit": 420}) == "RIGHT"


def test_the_name_cell_text_stays_left_aligned():
    """[GUARD] D4 (amended 2026-12-04): the name cell's Text keeps the template's justifyH="LEFT"."""
    a = boot_variants()
    e = {"name": "A", "itemKey": {"itemID": SWORD}}
    assert cell_justify_h(a, "AuctionFlipperNameCellTemplate", "name", e) == "LEFT"


def test_the_profit_cell_reads_blizzards_colour_objects_not_hex_of_its_own():
    """[RED] D4/D6: with Blizzard's green changed the cell follows it."""
    a = boot_variants()
    a.lua.execute("GREEN_FONT_COLOR.hex = 'ff00aa00'")
    assert cell_text(a, "AuctionFlipperProfitCellTemplate", "profit", {"profit": 5}) == \
        "|cff00aa00" + gsc(5) + "|r"


def test_the_money_cell_gives_exact_integer_copper_at_both_extremes():
    """[GUARD] D3/D4: one copper and a 123,456g amount reach the coin display as exact integers."""
    a = boot_variants()
    for field, v in (("price", 1), ("goldShort", 1), ("price", 1_234_567_890)):
        (got,) = money_cell_amounts(a, "AuctionFlipperMoneyCellTemplate", field, {field: v})
        assert got == v and float(got) == v


# ── D3: the entries ────────────────────────────────────────────────────────────────────────────
_RARE_GORILLA = forever_link(SWORD, GORILLA_NAME, bonus=(GORILLA_BONUS,), quality="ff0070dd")
_RARE_MONKEY = forever_link(SWORD, MONKEY_NAME, bonus=(MONKEY_BONUS,), quality="ff0070dd")


def _rare_board(**kw):
    a = boot_board([(_RARE_GORILLA, 1, 80), (_RARE_MONKEY, 1, 90)], levels={_RARE_GORILLA: 18,
                   _RARE_MONKEY: 18}, quality={SWORD: 3}, kinds={SWORD: False}, **kw)
    show_ah(a)
    return a


def test_a_flips_entry_keeps_its_fields_and_gains_the_variant_name_in_quality_colour_with_level():
    """[RED] D3: the entry still carries every 0613 field and adds `name`: the row's own variant
    name (from its link, not the base item's) and its item level in parentheses, wrapped in the
    one colour escape of the item's quality (rare is blue)."""
    a = _rare_board()
    es = list_entries(a, "flips")
    assert [e.get("name") for e in es] == [f"|cff0070dd{GORILLA_NAME} (18)|r",
                                           f"|cff0070dd{MONKEY_NAME} (18)|r"]
    assert _core(es) == [
        {"itemKey": GOR, "totalQuantity": 1, "priceEach": 80, "profitEach": 420,
         "totalProfit": 420, "rowKey": G_KEY},
        {"itemKey": MON, "totalQuantity": 1, "priceEach": 90, "profitEach": 410,
         "totalProfit": 410, "rowKey": M_KEY}]
    assert all(e["name"].count("|c") == 1 and e["name"].count("|r") == 1 for e in es)


def test_the_name_colour_is_blizzards_quality_colour_not_one_of_the_addons_own():
    """[RED] D3/D6: with Blizzard's rare colour changed before the scan, the name wears it."""
    a = boot_variants()
    set_quality_colour(a, 3, "ff123456")
    stage_scan(a, [(_RARE_GORILLA, 1, 80)], vendor={SWORD: 500}, levels={_RARE_GORILLA: 18},
               quality={SWORD: 3})
    show_ah(a)
    (e,) = list_entries(a, "flips")
    assert e.get("name") == f"|cff123456{GORILLA_NAME} (18)|r"


def test_a_commodity_name_carries_no_item_level_even_when_the_client_knows_one():
    """[RED] D3: a known commodity reads "Linen Cloth" in common white, with no parentheses."""
    a = boot_board([(LINEN_LINK, 5, 200)], levels={LINEN_LINK: 12}, kinds={LINEN: True})
    show_ah(a)
    (e,) = list_entries(a, "flips")
    assert e.get("name") == "|cffffffffLinen Cloth|r"


def test_a_name_with_a_percent_sign_is_kept_verbatim_in_the_entry_and_the_cell():
    """[RED] D3: a `%` in the variant name is not consumed by any formatting."""
    boots = forever_link(LEGGINGS, "Boots of 100%", quality="ff1eff00")
    a = boot_board([(boots, 1, 100)], levels={boots: 21}, quality={LEGGINGS: 2},
                   kinds={LEGGINGS: False})
    show_ah(a)
    (e,) = list_entries(a, "flips")
    assert e.get("name") == "|cff1eff00Boots of 100% (21)|r"
    assert cell_text(a, "AuctionFlipperNameCellTemplate", "name", e) == e["name"]


def test_a_cant_afford_entry_has_the_same_name_and_adds_gold_short():
    """[RED] D3/0472: the unaffordable row carries the coloured variant name too, and its 0613
    fields."""
    a = boot_board([(_RARE_GORILLA, 1, 200)], levels={_RARE_GORILLA: 18}, quality={SWORD: 3},
                   kinds={SWORD: False}, money=150)
    show_ah(a)
    (e,) = list_entries(a, "cant_afford")
    assert e.get("name") == f"|cff0070dd{GORILLA_NAME} (18)|r"
    assert _core([e]) == [{"itemKey": GOR, "totalQuantity": 1, "priceEach": 200, "profitEach": 300,
                           "totalProfit": 300, "rowKey": G_KEY, "goldShort": 50}]


def test_the_flips_list_is_highest_total_profit_first_and_re_sorts_on_a_rescan():
    """[GUARD] D3: 420, 410, 300 (a commodity sums its units), and after the 420 row leaves the
    scan, 410 then 300."""
    a = _board([(MONKEY, 1, 90), (GORILLA, 1, 80), (LINEN_LINK, 5, 200)])
    assert [e["totalProfit"] for e in list_entries(a, "flips")] == [420, 410, 300]
    rescan(a, [(MONKEY, 1, 90), (LINEN_LINK, 5, 200)])
    assert [e["totalProfit"] for e in list_entries(a, "flips")] == [410, 300]


# ── D4: the right pane ─────────────────────────────────────────────────────────────────────────
def test_before_any_click_the_right_pane_asks_for_a_click():
    """[RED] D4: no flip selected: the pane reads the sentence (not the state line's text) and
    holds no line; the sentence has no em dash and no ADR reference."""
    a = _board()
    assert _pane(a) == {"state": "nosearch", "text": CLICK_A_FLIP}
    assert list_entries(a, "auctions") == []
    assert state_line_text(a) != CLICK_A_FLIP
    assert "—" not in CLICK_A_FLIP and "ADR" not in CLICK_A_FLIP


def test_while_the_lookup_runs_and_when_it_ends_unanswered_the_pane_shows_the_state_lines_text():
    """[RED] D4/D5: click (browse out), browse answered (search out), no answer in ten seconds:
    at each step the pane's text is the state line's current text and it holds no line."""
    a = _board()
    click_line(a, 1)
    assert state_line_text(a) == SEARCHING
    assert _pane(a) == {"state": "nosearch", "text": SEARCHING}
    resolve_browse(a, GOR)
    assert _pane(a) == {"state": "nosearch", "text": SEARCHING}
    a.advance(3)     # ADR 0007 D1: the resend, then its 10 s
    a.advance(10)
    assert state_line_text(a) == TIMEOUT
    assert _pane(a) == {"state": "nosearch", "text": TIMEOUT}
    assert list_entries(a, "auctions") == []


def test_an_item_flip_lists_one_line_per_auction_cheapest_first_without_my_own():
    """[RED] D4/0322 R9: Price is one auction's buyout, Profit the vendor price (500) minus it
    (a loss stays, negative), Available its quantity; the operator's own auction is left out; a
    flip's answer leaves the pane in the results state."""
    a = _board()
    click_row(a, 1)
    own = dict(auction(2, 90), containsOwnerItem=True)
    answer(a, GOR, [auction(3, 300), auction(1, 80), own, auction(4, 700)])
    assert _lines(a) == [(80, 420, 1), (300, 200, 1), (700, -200, 1)]
    assert _pane(a) == {"state": "results"}
    assert list_entries(a, "auctions")[0] == {"price": 80, "profit": 420, "totalQuantity": 1,
                                              "takes": True}


def test_an_account_owned_auction_is_left_out_too():
    """[RED] D4/0322 R9: an auction of one of the account's characters is not a line either."""
    a = _board()
    click_row(a, 1)
    mine = dict(auction(2, 90), containsAccountItem=True)
    answer(a, GOR, [auction(1, 80), mine])
    assert _lines(a) == [(80, 420, 1)]


def test_a_second_answer_for_the_same_item_replaces_the_lines_and_redraws_the_list():
    """[RED] D4: a new answer for the clicked flip replaces the lines (never appends), moves the
    list's redraw counters, and sends no second search."""
    a = _board()
    click_row(a, 1)
    answer(a, GOR, [auction(1, 80), auction(2, 300)])
    assert _lines(a) == [(80, 420, 1), (300, 200, 1)]
    w = list_wiring(a, "auctions")
    before = w["refresh"] + w["dirty"]
    answer(a, GOR, [auction(1, 85)])
    assert _lines(a) == [(85, 415, 1)]
    w = list_wiring(a, "auctions")
    assert w["refresh"] + w["dirty"] > before
    assert len(search_query_calls(a)) == 1


def test_the_highlight_marks_exactly_the_line_buy_would_take_for_an_item_flip():
    """[RED] D4/D5: the cheapest auction is highlighted and is the one Buy places a bid on; the
    highlight is what the entries' `takes` say."""
    a = _board()
    click_row(a, 1)
    answer(a, GOR, [auction(3, 300), auction(1, 80)])
    assert list_highlighted(a, "auctions") == [True, False]
    assert [e["takes"] for e in list_entries(a, "auctions")] == [True, False]
    _buy(a)
    assert modern_bid_calls(a) == [{"auctionID": 1, "amount": 80}]


def test_a_click_on_a_right_pane_line_selects_nothing_and_buys_nothing():
    """[RED] D5: no selection callback, so a line click is inert: the highlight, the selection,
    Buy's state and the bids are all as they were."""
    a = _armed_gorilla([auction(1, 80), auction(3, 300)])
    before = (list_highlighted(a, "auctions"), selected_index(a), buy_button_enabled(a),
              state_line_text(a))
    assert list_click(a, "auctions", 2) is False
    lst = frame(a, LISTS["auctions"])
    assert a.g.MOCK_LIST_CLICK(lst, 2) is False
    assert (list_highlighted(a, "auctions"), selected_index(a), buy_button_enabled(a),
            state_line_text(a)) == before
    assert before[0] == [True, False] and before[1] == 1
    assert modern_bid_calls(a) == []


def _commodity_board(**kw):
    a = boot_board([(LINEN_LINK, 5, 200)], levels={}, **kw)
    show_ah(a)
    return a


_TIERS = [{"unitPrice": 40, "quantity": 5, "timeLeftSeconds": 1000},
          {"unitPrice": 55, "quantity": 300, "timeLeftSeconds": 1000}]


def _answer_commodity(a):
    click_row(a, 1)
    stage_commodity_search_results(a, LINEN, _TIERS)
    fire_commodity_search_results_updated(a, LINEN)


def test_a_commodity_flip_lists_one_line_per_price_tier_per_unit_and_ignores_the_repeat_event():
    """[RED] D4/0322 R10: tiers 5 at 40c and 300 at 55c against a vendor price of 100: lines of
    unit price, profit per unit and the tier's quantity; the answer fires twice (measured) and
    the lines are the same."""
    a = _commodity_board()
    _answer_commodity(a)
    assert _lines(a) == [(40, 60, 5), (55, 45, 300)]
    fire_commodity_search_results_updated(a, LINEN)
    assert _lines(a) == [(40, 60, 5), (55, 45, 300)]


def test_the_commodity_highlight_covers_every_tier_the_buy_works_from():
    """[RED] D4: with plenty of gold Buy asks for 305 units from both tiers, both lines are
    highlighted; with only 200c it takes the five units of the first tier, so only that line is."""
    a = _commodity_board()
    _answer_commodity(a)
    assert list_highlighted(a, "auctions") == [True, True]
    _buy(a)
    assert commodity_start_calls(a) == [{"itemID": LINEN, "quantity": 305, "unitPrice": 55}]
    b = _commodity_board(money=200)
    _answer_commodity(b)
    assert list_highlighted(b, "auctions") == [True, False]
    _buy(b)
    assert commodity_start_calls(b) == [{"itemID": LINEN, "quantity": 5, "unitPrice": 40}]


def test_a_known_commodity_waits_for_its_search_and_then_fills_the_pane():
    """[RED] D4/0322 R10, AMENDED by ADR 0621 D1: the kind is known, yet the click sends the
    commodity search and starts no purchase; the pane holds no stand-in line until the answer
    lands, and then holds its line: 5 units at 40c, 60c profit each."""
    a = boot_board([(LINEN_LINK, 5, 200)], levels={}, kinds={LINEN: True})
    show_ah(a)
    click_row(a, 1)
    assert [c["itemKey"]["itemID"] for c in search_query_calls(a)] == [LINEN]
    assert commodity_start_calls(a) == []
    assert _lines(a) == []
    stage_commodity_search_results(a, LINEN, [{"unitPrice": 40, "quantity": 5,
                                               "timeLeftSeconds": 1000}])
    fire_commodity_search_results_updated(a, LINEN)
    assert _lines(a) == [(40, 60, 5)]
    assert _pane(a) == {"state": "results"}
    assert list_highlighted(a, "auctions") == [True]


def test_the_newest_click_wins_and_a_replaced_flips_late_answer_never_fills_the_pane():
    """[RED] D4/0613 D6: click A, click B, A's item answer arrives late: the pane stays empty and
    reads the state line; B's answer fills it; a stale answer for A then changes nothing."""
    a = _board()
    click_line(a, 1)
    click_line(a, 2)
    answer(a, GOR, [auction(1, 80)])
    assert list_entries(a, "auctions") == []
    assert _pane(a) == {"state": "nosearch", "text": state_line_text(a)}
    resolve_browse(a, GOR)  # A's browse answers first, as the client sends them in order
    assert list_entries(a, "auctions") == []
    resolve_browse(a, MON)
    answer(a, MON, [auction(2, 90)])
    assert _lines(a) == [(90, 410, 1)]
    answer(a, GOR, [auction(1, 80)])
    assert _lines(a) == [(90, 410, 1)]
    assert selected_index(a) == 2
    assert list_highlighted(a, "flips") == [False, True]


def test_a_rescan_that_drops_the_clicked_flip_clears_the_pane():
    """[RED] D4/0456: the row left the board (and, as every restage does, the selection went):
    no line, no highlight, and the pane reads the sentence or the state line's text (the plan
    allows either)."""
    a = _armed_gorilla()
    rescan(a, [(MONKEY, 1, 90)])
    assert keys(a) == [M_KEY] and selected_index(a) is None
    assert list_entries(a, "auctions") == []
    st = _pane(a)
    assert st["state"] == "nosearch" and st["text"] in (CLICK_A_FLIP, state_line_text(a))
    assert buy_button_enabled(a) is False


def test_a_flip_removed_as_gone_leaves_no_lines_and_drops_the_flips_count():
    """[RED] D4/0456: the browse finds no such listing: the row is removed, the label counts one
    fewer, and the pane holds nothing of the removed flip."""
    a = _board()
    click_line(a, 1)
    stage_browse_results(a, [], full=True)
    fire_browse_results_updated(a)
    assert keys(a) == [M_KEY]
    assert _mini(a, "flips")["text"] == "Flips (1)"
    assert list_entries(a, "auctions") == []
    st = _pane(a)
    assert st["state"] == "nosearch" and st["text"] in (CLICK_A_FLIP, state_line_text(a))


def test_closing_the_auction_house_empties_the_pane_and_it_asks_for_a_click_again():
    """[RED] D4/0613 D6: after close and reopen no flip is selected and no stale line offers a
    price that no longer exists."""
    a = _armed_gorilla()
    assert _lines(a) == [(80, 420, 1)]
    close_ah(a)
    show_ah(a)
    assert selected_index(a) is None
    assert _pane(a) == {"state": "nosearch", "text": CLICK_A_FLIP}
    assert list_entries(a, "auctions") == []


# ── removed pieces, copy ───────────────────────────────────────────────────────────────────────
def test_the_cant_afford_heading_is_gone_and_the_words_live_only_in_the_mini_tab_label():
    """[RED] D3: no `cantAffordHeading`, and under the tab "Can't afford" is never a text on its
    own; none of the 0613 headers survives."""
    a = _mixed()
    assert a.g.rawget(tab_frame(a), "cantAffordHeading") is None
    texts = tab_texts_under_tab(a)
    assert "Can't afford (1)" in texts and "Can't afford" not in texts
    assert not {"Item", "Count", "Price each", "Profit each"} & set(texts)


def test_every_new_text_follows_the_copy_standard():
    """[RED] D2-D4: the mini tab labels, headers and pane sentence are on the tab, none with an
    em dash or an ADR reference."""
    a = _mixed()
    texts = tab_texts_under_tab(a)
    for want in ("Flips (2)", "Can't afford (1)", "Name", "Profit / run", "Total profit", "Gold short", "Price",
                 "Profit", "Available", CLICK_A_FLIP):
        assert want in texts, want
    for t in texts:
        assert "—" not in t and not re.search(r"ADR\s*\d", t), t


def test_a_name_whose_quality_has_not_loaded_is_requested_and_repainted_in_colour_when_it_arrives():
    """[RED] D3, seen in game 2026-12-04: after a /reload the board staged before the client had
    loaded its items' quality, every name painted white, and nothing repainted it. A name whose
    quality the client cannot answer yet asks the client to load the item, and the client's
    GET_ITEM_INFO_RECEIVED for it repaints both left lists, so the name comes back in colour."""
    a = boot_board([(GORILLA, 1, 80)], kinds={SWORD: False})
    a.g.MOCK.itemInfoFull[GORILLA].rarity = None  # the sell price answered; the quality not yet
    show_ah(a)
    (e,) = list_entries(a, "flips")
    assert e["name"] == f"{GORILLA_NAME} (18)"
    assert SWORD in a.item_load_requests()
    before = (list_wiring(a, "flips")["refresh"], list_wiring(a, "cant_afford")["refresh"])
    a.set_item_meta(SWORD, name=GORILLA_NAME, quality=3)
    a.fire("GET_ITEM_INFO_RECEIVED", SWORD, True)
    after = (list_wiring(a, "flips")["refresh"], list_wiring(a, "cant_afford")["refresh"])
    assert after[0] > before[0] and after[1] > before[1]
    (e,) = list_entries(a, "flips")
    assert e["name"] == f"|cff0070dd{GORILLA_NAME} (18)|r"


# ── D3 (amended 2026-12-04): hovering a name shows the item's tooltip ──────────────────────────
def _flips_name_cell(a, i=1):
    return NameCell.in_line(a, "flips", i)


def test_a_flips_entry_carries_the_rows_own_variant_link_and_the_other_entries_do_not_change():
    """[RED] D3: a Flips entry's itemLink is the row's own link as scanned (the Gorilla link, not
    the base item's); the Monkey row carries its own; the Can't afford list's entry carries its
    row's link too; the pane's entries stay as they were (no itemLink)."""
    a = _mixed()
    flips = list_entries(a, "flips")
    assert [e.get("itemLink") for e in flips] == [GORILLA, MONKEY]
    assert flips[0]["itemLink"] != forever_link(SWORD, GORILLA_NAME)
    (cant,) = list_entries(a, "cant_afford")
    assert cant.get("itemLink") == LEGGINGS_LINK
    click_row(a, 1)
    answer(a, GOR, [auction(1, 80)])
    assert all("itemLink" not in e for e in list_entries(a, "auctions"))


def test_hovering_a_name_owns_the_tooltip_anchors_it_right_sets_the_link_shows_it_and_highlights_the_line():
    """[RED] D3: OnEnter: SetOwner(cell, "ANCHOR_RIGHT"), SetHyperlink(the row's link), Show, in
    that order, then the line's OnLineEnter once."""
    a = _board()
    cell = _flips_name_cell(a)
    assert cell.fire("OnEnter") is True
    assert tooltip_log(a) == [("SetOwner", str(cell.id()), "ANCHOR_RIGHT"),
                              ("SetHyperlink", GORILLA), ("Show",)]
    assert line_log(a) == [("OnLineEnter",)]


def test_leaving_a_name_hides_the_tooltip_and_unhighlights_the_line():
    """[RED] D3: after OnEnter then OnLeave the tooltip's last call is Hide and the line's
    OnLineLeave ran once."""
    a = _board()
    cell = _flips_name_cell(a)
    cell.fire("OnEnter")
    assert cell.fire("OnLeave") is True
    assert tooltip_log(a)[-1] == ("Hide",)
    assert line_log(a) == [("OnLineEnter",), ("OnLineLeave",)]


def test_a_row_with_no_link_shows_no_tooltip_but_still_highlights_its_line():
    """[RED] D3: an entry without an itemLink: OnEnter makes no SetOwner, SetHyperlink or Show
    call, and the line's OnLineEnter still runs once."""
    a = _board()
    cell = _flips_name_cell(a)
    entry = dict(list_entries(a, "flips")[0])
    entry.pop("itemLink", None)
    cell.populate(entry)
    cell.fire("OnEnter")
    assert [c[0] for c in tooltip_log(a)] == []
    assert line_log(a) == [("OnLineEnter",)]


def test_a_left_mouse_up_on_a_name_looks_the_flip_up_as_a_line_click_does():
    """[RED] D3: OnMouseUp("LeftButton") forwards OnClick("LeftButton") to the line, which through
    a real flips list selects the row and sends the browse, exactly as click_line does."""
    a = _board()
    cell = _flips_name_cell(a)
    before = len(browse_query_calls(a))
    assert cell.fire("OnMouseUp", "LeftButton") is True
    assert line_log(a) == [("OnClick", "LeftButton")]
    assert selected_index(a) == 1
    assert len(browse_query_calls(a)) == before + 1
    b = _board()
    click_line(b, 1)
    assert browse_query_calls(b)[-1] == browse_query_calls(a)[-1]


def test_a_right_mouse_up_on_a_name_forwards_the_right_button_and_changes_nothing():
    """[RED] D3: OnMouseUp("RightButton") forwards OnClick("RightButton"); nothing is selected and
    no browse goes out."""
    a = _board()
    cell = _flips_name_cell(a)
    before = browse_query_calls(a)
    assert cell.fire("OnMouseUp", "RightButton") is True
    assert line_log(a) == [("OnClick", "RightButton")]
    assert selected_index(a) is None
    assert browse_query_calls(a) == before


def test_the_name_cell_template_takes_the_mouse_and_declares_enter_leave_and_mouse_up():
    """[RED] D3/D6: the XML name cell template has enableMouse="true" and the OnEnter, OnLeave and
    OnMouseUp scripts, each naming the method of the same name, and still inherits the item
    display cell."""
    (el,) = [e for e in ET.parse(XML).getroot().iter()
             if e.get("name") == "AuctionFlipperNameCellTemplate"]
    assert el.get("enableMouse") == "true"
    scripts = {h.tag.split("}")[-1]: h.get("method")
              for sc in el if sc.tag.split("}")[-1] == "Scripts" for h in sc}
    assert scripts == {"OnEnter": "OnEnter", "OnLeave": "OnLeave", "OnMouseUp": "OnMouseUp"}
    assert "AuctionHouseTableCellItemDisplayTemplate" in (el.get("inherits") or "")


def test_the_money_and_profit_cell_templates_declare_no_tooltip_script():
    """[GUARD] D3: no OnEnter on the profit cell or the money cell, so only the name shows a tip."""
    for name in ("AuctionFlipperProfitCellTemplate", "AuctionFlipperMoneyCellTemplate"):
        (el,) = [e for e in ET.parse(XML).getroot().iter() if e.get("name") == name]
        tags = {h.tag.split("}")[-1] for sc in el.iter() for h in sc}
        assert "OnEnter" not in tags, name
        assert "Scripts" not in {c.tag.split("}")[-1] for c in el} or "OnEnter" not in tags


def test_a_hover_never_calls_blizzards_item_key_tooltip_helper():
    """[RED] D3: OnEnter and OnLeave never call AuctionHouseUtil.LineOnEnterCallback. Falls RED
    today only because no hover runs at all: a recorded hover is required first."""
    a = _board()
    cell = _flips_name_cell(a)
    assert cell.fire("OnEnter") is True
    cell.fire("OnLeave")
    assert "LineOnEnterCallback" not in [c[0] for c in tooltip_log(a)]
