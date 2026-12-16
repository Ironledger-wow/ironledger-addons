"""ADR 0613 -- "Vendor Flips is a tab in the auction house". RED phase (`red-phase`, ADR
0139), authoring the orchestrator's ratified plan for the tab half (D1-D3). The click path
(D4-D6) is `test_auctionflipper_browse_0613.py`.

The REAL vendored LibStub and LibAHTab run; `tests/auctionflipper_tab.py` stands in only what
the client supplies (the auction house frame, Blizzard's templates, `PanelTemplates_*`). Every
[RED] fails because the feature is missing (no tab, no list frames, no mixin, no XML in the
toc), never on a harness error. [GUARD] tests pass today and must stay green.
"""
from __future__ import annotations

from tests import REPO_ROOT

import re
from pathlib import Path


from tests.auctionflipper_mock import (
    buy_button_label,
    click_line,
    click_row,
    empty_text,
    row_highlighted,
    scan_age_text,
    scan_summary_text,
    selected_index,
    state_line_text,
)
from tests.auctionflipper_tab import (
    ah_display_mode_is_none,
    ah_shown,
    ah_title,
    browse_query_calls,
    click_mini_tab,
    button_template,
    close_ah,
    created_frames_under_tab,
    flip_slash,
    flipper_tab_created,
    frame,
    libahtab_tab_count,
    libahtab_tab_texts,
    list_click,
    list_columns,
    list_entries,
    list_frames,
    list_has_selection_callback,
    list_highlighted,
    list_wiring,
    money_cell_amounts,
    remove_ah_frame,
    select_blizzard_tab,
    select_flipper_tab,
    set_display_mode_calls,
    show_ah,
    style_calls_under_tab,
    tab_fontstring_font_object,
    tab_frame,
    tab_shown,
    tab_texts_under_tab,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import (
    GORILLA,
    answer,
    auction,
    G_KEY,
    LEGGINGS,
    LEGGINGS_LINK,
    L_KEY,
    LINEN,
    MONKEY,
    M_KEY,
    SWORD,
    boot_board,
    boot_variants,
    rescan,
)
from tests.ironledger_market_mock import forever_link

ROOT = REPO_ROOT
TOC = ROOT / "addons" / "Ironledger_Market" / "Ironledger_Market.toc"

LINEN_LINK = forever_link(LINEN, "Linen Cloth")
BOARD = [(GORILLA, 1, 80), (MONKEY, 1, 90)]


def _board(**kw):
    a = boot_board(BOARD, **kw)
    show_ah(a)
    return a


def _core(entries):
    """An entry without its display `name` and tooltip `itemLink` (ADR 0615 added it; the fields below are 0613's)."""
    return [{k: v for k, v in e.items() if k not in ("name", "itemLink", "avgProfit", "profitPerRun")} for e in entries]


G_KEY_ITEM = {"itemID": SWORD, "itemLevel": 18, "itemSuffix": 14303, "battlePetSpeciesID": 0}


def _key(item_id, level, suffix):
    return {"itemID": item_id, "itemLevel": level, "itemSuffix": suffix, "battlePetSpeciesID": 0}


# ── D1: the tab is created once, labelled, placed by LibAHTab ──────────────────────────────────
def test_the_tab_is_created_on_the_first_auction_house_show():
    """[RED] D1: before the show there is no tab; after it LibAHTab holds one."""
    a = boot_variants()
    assert libahtab_tab_count(a) == 0
    show_ah(a)
    assert flipper_tab_created(a) is True


def test_the_tab_is_created_once_across_shows_and_closes():
    """[RED] D1: three shows, two closes, still one tab (a second CreateTab would raise)."""
    a = boot_variants()
    show_ah(a)
    close_ah(a)
    show_ah(a)
    close_ah(a)
    show_ah(a)
    assert libahtab_tab_count(a) == 1


def test_the_tab_label_and_header_are_vendor_flips():
    """[RED] D1: the button reads "Vendor Flips"; selecting it titles the frame the same."""
    a = boot_variants()
    show_ah(a)
    assert libahtab_tab_texts(a) == ["Vendor Flips"]
    select_flipper_tab(a)
    assert ah_title(a) == "Vendor Flips"


def test_the_tab_frame_is_a_plain_frame_under_the_auction_house_frame():
    """[RED] D1: `AuctionFlipperTab` exists, is a Frame, and hangs off `AuctionHouseFrame`."""
    a = boot_variants()
    show_ah(a)
    t = tab_frame(a)
    assert t is not None
    assert t._kind == "Frame"
    assert a.g.rawequal(t.GetParent(t), a.g.AuctionHouseFrame)


def test_the_auction_house_opens_on_blizzards_tab_not_ours():
    """[RED] D1: showing the auction house selects nothing of ours: our frame stays hidden and
    no display mode is cleared."""
    a = boot_variants()
    show_ah(a)
    assert tab_frame(a) is not None
    assert tab_shown(a) is False
    assert set_display_mode_calls(a) == []


def test_selecting_the_tab_titles_clears_the_mode_and_shows_the_frame():
    """[RED] D1: one click on the tab: title "Vendor Flips", Blizzard's display mode cleared,
    our frame shown."""
    a = boot_variants()
    show_ah(a)
    select_flipper_tab(a)
    assert ah_title(a) == "Vendor Flips"
    assert ah_display_mode_is_none(a) is True
    assert tab_shown(a) is True


def test_choosing_a_blizzard_tab_hides_ours():
    """[RED] D1: after ours is selected, a Blizzard pane switch hides it again."""
    a = boot_variants()
    show_ah(a)
    select_flipper_tab(a)
    assert tab_shown(a) is True
    select_blizzard_tab(a, "ItemBuy")
    assert tab_shown(a) is False


def test_the_tab_sits_after_a_foreign_libahtab_tab():
    """[RED] D1: LibAHTab chains tabs of every embedding addon; one created earlier by another
    addon stays first and ours is second."""
    a = boot_variants()
    a.lua.execute(
        'local f = CreateFrame("Frame", nil, AuctionHouseFrame);'
        'LibStub("LibAHTab-1-0"):CreateTab("Foreign", f, "Foreign", "Foreign")')
    show_ah(a)
    assert libahtab_tab_texts(a) == ["Foreign", "Vendor Flips"]


def test_a_show_with_no_auction_house_frame_raises_nothing_and_creates_nothing():
    """[GUARD] D1: LibAHTab asserts the frame exists; the flipper must not even try without it."""
    a = boot_variants()
    remove_ah_frame(a)
    show_ah(a)
    assert libahtab_tab_count(a) == 0


# ── D2: the window is gone on the modern client; /flip ─────────────────────────────────────────
def test_the_window_is_never_created_on_the_modern_client():
    """[RED] D2: the standalone window does not exist after a show, a scan or a board change."""
    a = _board()
    assert frame(a, "AuctionFlipperWindow") is None
    assert tab_frame(a) is not None


def test_flip_selects_the_tab_when_the_auction_house_is_open():
    """[RED] D2: /flip with the auction house shown selects Vendor Flips."""
    a = boot_variants()
    show_ah(a)
    assert flip_slash(a) is not None
    assert tab_shown(a) is True
    assert ah_title(a) == "Vendor Flips"


def test_flip_is_idempotent():
    """[RED] D2: a second /flip leaves the same selection and the one tab."""
    a = boot_variants()
    show_ah(a)
    flip_slash(a)
    flip_slash(a)
    assert tab_shown(a) is True
    assert libahtab_tab_count(a) == 1


def test_flip_with_the_auction_house_closed_stages_and_shows_nothing():
    """[GUARD] D2: closed, /flip creates no tab, shows no frame, raises nothing."""
    a = boot_variants()
    flip_slash(a)
    assert libahtab_tab_count(a) == 0
    assert tab_frame(a) is None
    assert ah_shown(a) is False


# ── D3: the lists, wired once, from Blizzard's templates ───────────────────────────────────────
def test_both_lists_are_blizzards_item_list_template_under_the_tab():
    """[RED] D3: the two named frames, the Browse list's own template, children of the tab."""
    a = _board()
    for which, name in (("flips", "AuctionFlipperFlipsList"),
                        ("cant_afford", "AuctionFlipperCantAffordList")):
        wiring = list_wiring(a, which)
        assert wiring is not None, f"{name} was not created"
        assert wiring["template"] == "AuctionHouseItemListTemplate"
        assert wiring["parentName"] == "AuctionFlipperTab"


def test_each_list_is_wired_to_its_provider_and_layout_once():
    """[RED] D3: one SetDataProvider and one SetTableBuilderLayout per list, all four provider
    functions present."""
    a = _board()
    for which in ("flips", "cant_afford"):
        w = list_wiring(a, which)
        assert w is not None
        assert w["providerSets"] == 1
        assert w["layoutSets"] == 1
        assert w["providerFns"] is True


def test_the_flips_list_has_selection_and_highlight_callbacks_and_the_other_has_none():
    """[RED] D3: only the flips list reacts to a click; the can't-afford list is display only."""
    a = _board()
    assert list_has_selection_callback(a, "flips") is True
    assert list_wiring(a, "flips")["highlightSets"] == 1
    assert list_has_selection_callback(a, "cant_afford") is False


def test_the_scan_and_buy_buttons_are_blizzards_red_panel_buttons():
    """[RED] D3: `UIPanelButtonTemplate`, labelled Scan and Buy."""
    a = _board()
    assert button_template(a, "AuctionFlipperScanButton") == "UIPanelButtonTemplate"
    assert button_template(a, "AuctionFlipperBuyButton") == "UIPanelButtonTemplate"
    scan = frame(a, "AuctionFlipperScanButton")
    assert scan is not None and scan.GetText(scan) == "Scan"
    for b in (scan, frame(a, "AuctionFlipperBuyButton")):
        assert a.g.rawequal(b.GetParent(b), tab_frame(a)), "the buttons belong to the tab, not a window"
    assert buy_button_label(a) == "Buy"


_BLIZZARD_OR_OURS = ("AuctionHouse", "PanelTop", "UIPanel", "AuctionFlipper")


def test_the_tab_draws_nothing_of_its_own():
    """[RED] D3 (rewritten for ADR 0615 D6): after a click and an answer have filled all three
    lists, no texture, colour, font or backdrop call on the tab or anything under it; every frame
    under it is a Blizzard template or one of our XML ones (the mini tabs and the auctions list
    among them); every FontString names a Blizzard font object; the 0613 Can't afford heading
    is gone."""
    a = _board()
    assert tab_frame(a) is not None, "arrange: the tab must exist for this to mean anything"
    click_row(a, 1)
    answer(a, G_KEY_ITEM, [auction(1, 80)])
    click_mini_tab(a, "cant_afford")
    click_mini_tab(a, "flips")
    assert style_calls_under_tab(a) == []
    for field in ("scanSummaryText", "stateText", "scanAgeText"):
        assert tab_fontstring_font_object(a, field), f"{field} has no Blizzard font object"
    made = created_frames_under_tab(a)
    assert made, "arrange: the tab must have children"
    names = {f.get("name") for f in made}
    assert {"AuctionFlipperAuctionsList", "AuctionFlipperFlipsMiniTab",
            "AuctionFlipperCantAffordMiniTab"} <= names, "the two-pane frames were not created"
    for f in made:
        t = f.get("template")
        assert t is None or all(n.startswith(_BLIZZARD_OR_OURS) for n in str(t).split(",")), f
    assert a.g.rawget(tab_frame(a), "cantAffordHeading") is None


def test_the_summary_state_and_age_text_render_on_the_tab():
    """[RED] D2: the summary line, the state line and the scan age keep their meaning. The board's
    Gorilla and Monkey are two items: the summary counts auction house item keys (ADR 0003 D1)."""
    a = _board()
    assert scan_summary_text(a) == "2 listings, 2 items. 2 flips. Next scan in 15m 0s."
    assert state_line_text(a) == "Click a row to search the auction house for it."
    # The age keeps its freshness band (D2), coloured from Blizzard's own palette (D3), so only
    # the text under the colour escape is pinned here.
    assert re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", scan_age_text(a) or "") == "0s ago"


def test_no_text_on_the_tab_carries_an_em_dash_or_an_adr_reference():
    """[RED] D2 (rewritten for ADR 0615 D3/D4): the copy standard holds for every string the tab
    shows: the mini tab labels, the seven column headers of the three lists and the right pane's
    sentence."""
    a = _board()
    texts = tab_texts_under_tab(a)
    assert texts, "arrange: the tab must show text"
    for t in texts:
        assert "—" not in t and not re.search(r"ADR\s*\d", t), t
    headers = {c["headerText"] for w in ("flips", "cant_afford", "auctions")
               for c in list_columns(a, w)}
    assert headers == {"Name", "Profit / run", "Total profit", "Gold short", "Price", "Profit",
                       "Available"}
    assert {"Flips (2)", "Can't afford (0)", "Click a flip to see its auctions."} <= set(texts)
    for h in headers:
        assert "—" not in h


# ── columns: superseded by ADR 0615 (tests/addons/market/auction_flipper/test_two_panes_0615.py) ─────────────
# The Item/Count/Price each/Profit each/Total profit and Item/Gold short/Count/... column specs
# lived here; the lists now carry Name and Total profit, Name and Gold short, and the right pane
# Price, Profit, Available.


# ── entries ────────────────────────────────────────────────────────────────────────────────────
def test_the_flips_entries_are_the_board_in_order_with_exact_values():
    """[RED] D3: Gorilla then Monkey; whole-copper price, profit and total; the four-field key
    and the row key."""
    a = _board()
    assert _core(list_entries(a, "flips")) == [
        {"itemKey": _key(SWORD, 18, 14303), "totalQuantity": 1, "priceEach": 80,
         "profitEach": 420, "totalProfit": 420, "rowKey": G_KEY},
        {"itemKey": _key(SWORD, 18, 14302), "totalQuantity": 1, "priceEach": 90,
         "profitEach": 410, "totalProfit": 410, "rowKey": M_KEY},
    ]


def test_a_commodity_entry_carries_its_unit_price_profit_and_summed_quantity():
    """[RED] D3: five Linen at 200 total (40 each), vendor 100: price 40, profit 60 each, 300
    in all, kind-agnostic key with suffix 0 and species 0."""
    a = boot_board([(LINEN_LINK, 5, 200)])
    show_ah(a)
    (e,) = list_entries(a, "flips")
    assert e["itemKey"]["itemID"] == LINEN
    assert e["itemKey"]["itemSuffix"] == 0 and e["itemKey"]["battlePetSpeciesID"] == 0
    assert (e["totalQuantity"], e["priceEach"], e["profitEach"], e["totalProfit"]) == (5, 40, 60, 300)


def test_a_cant_afford_entry_adds_gold_short():
    """[RED] D3/0472: with 1000 copper, a 9000 leggings is 8000 short and sits only in the
    can't-afford list; the affordable sword stays in the flips list."""
    a = boot_board([(LEGGINGS_LINK, 1, 9000), (GORILLA, 1, 80)],
                   vendor={SWORD: 500, LEGGINGS: 20000}, money=1000)
    show_ah(a)
    assert _core(list_entries(a, "cant_afford")) == [
        {"itemKey": _key(LEGGINGS, 21, 0), "totalQuantity": 1, "priceEach": 9000,
         "profitEach": 11000, "totalProfit": 11000, "rowKey": L_KEY, "goldShort": 8000}]
    assert [e["rowKey"] for e in list_entries(a, "flips")] == [G_KEY]


def test_exact_gold_stays_in_the_flips_list():
    """[RED] D3/0472 boundary: money equal to the price is affordable."""
    a = boot_board([(LEGGINGS_LINK, 1, 9000)], vendor={LEGGINGS: 20000}, money=9000)
    show_ah(a)
    assert [e["rowKey"] for e in list_entries(a, "flips")] == [L_KEY]
    assert list_entries(a, "cant_afford") == []


def test_one_copper_short_moves_the_row_with_gold_short_one():
    """[RED] D3/0472 boundary: money one below the price makes it unaffordable, 1c short."""
    a = boot_board([(LEGGINGS_LINK, 1, 9000)], vendor={LEGGINGS: 20000}, money=8999)
    show_ah(a)
    assert list_entries(a, "flips") == []
    assert [e["goldShort"] for e in list_entries(a, "cant_afford")] == [1]


def test_entries_are_whole_copper_for_tiny_and_huge_amounts():
    """[RED] D3: a 1c margin and a 123,456g amount arrive as exact integers, no float."""
    a = boot_board([(GORILLA, 1, 1), (MONKEY, 1, 7)],
                   vendor={SWORD: 2}, money=10_000_000_000)
    show_ah(a)
    es = list_entries(a, "flips")
    assert [(e["priceEach"], e["profitEach"], e["totalProfit"]) for e in es] == [(1, 1, 1)]
    big = boot_board([(GORILLA, 1, 7)], vendor={SWORD: 1_234_567_890}, money=10_000_000_000)
    show_ah(big)
    (e,) = list_entries(big, "flips")
    assert (e["profitEach"], e["totalProfit"]) == (1_234_567_883, 1_234_567_883)
    assert all(type(e[k]) is int for k in ("priceEach", "profitEach", "totalProfit", "totalQuantity"))


def test_an_empty_board_gives_empty_lists_and_the_nothing_to_flip_text():
    """[RED] D2: no scan: both lists empty, the flips list's no-search text is "Nothing to flip."."""
    a = boot_variants()
    show_ah(a)
    assert list_entries(a, "flips") == []
    assert list_entries(a, "cant_afford") == []
    assert empty_text(a) == "Nothing to flip."


def test_one_row_and_two_hundred_rows_are_all_in_the_list():
    """[RED] D3: the provider has no cap; getEntry answers every index and nil past the end."""
    a = boot_board([(GORILLA, 1, 80)])
    show_ah(a)
    assert len(list_entries(a, "flips")) == 1
    items = {}
    listings = []
    for i in range(200):
        link = forever_link(10000 + i, f"Fixture {i}")
        items[10000 + i] = 500
        listings.append((link, 1, 100 + i))
    b = boot_board(listings, vendor=items, levels={})
    show_ah(b)
    assert len(list_entries(b, "flips")) == 200
    lst = list_frames(b)["flips"]
    assert lst is not None
    assert lst.getEntry(0) is None and lst.getEntry(201) is None


def test_the_list_is_refreshed_after_a_rescan():
    """[RED] D3: a board change dirties/refreshes the list so it redraws (a counter moves)."""
    a = _board()
    before = list_wiring(a, "flips")
    assert before is not None
    rescan(a, [(GORILLA, 1, 80)])
    after = list_wiring(a, "flips")
    assert (after["refresh"] or 0) + (after["dirty"] or 0) > (before["refresh"] or 0) + (before["dirty"] or 0)
    assert [e["rowKey"] for e in list_entries(a, "flips")] == [G_KEY]


# ── selection and highlight ────────────────────────────────────────────────────────────────────
def test_the_selection_callback_is_the_click_path_and_keeps_the_selection():
    """[RED] D2/D3: a left click on a line selects that board row (the callback answers true)."""
    a = _board()
    assert list_click(a, "flips", 2) is True
    assert selected_index(a) == 2


def test_the_highlight_marks_only_the_current_row():
    """[RED] D3: nothing marked before a click; after a click on row 2 only row 2 is."""
    a = _board()
    assert list_highlighted(a, "flips") == [False, False]
    click_line(a, 2)
    assert list_highlighted(a, "flips") == [False, True]
    assert row_highlighted(a, 2) is True


def test_a_click_on_the_cant_afford_list_does_nothing():
    """[RED] D3: no selection callback, so a line click selects nothing and browses nothing."""
    a = boot_board([(LEGGINGS_LINK, 1, 9000)], vendor={LEGGINGS: 20000}, money=1000)
    show_ah(a)
    assert list_wiring(a, "cant_afford") is not None, "arrange: the list must exist"
    assert len(list_entries(a, "cant_afford")) == 1
    assert list_click(a, "cant_afford", 1) is False
    assert selected_index(a) is None
    assert browse_query_calls(a) == []


# ── the money cell mixin and the toc ───────────────────────────────────────────────────────────
def test_the_money_cell_shows_the_one_field_of_the_row_it_was_given():
    """[RED] D3: `Init(owner, "profitEach")` then `Populate(row)` sets the money display to that
    field only."""
    a = boot_variants()
    row = {"priceEach": 1, "profitEach": 4242, "totalProfit": 9}
    assert money_cell_amounts(a, "AuctionFlipperMoneyCellTemplate", "profitEach", row) == [4242]
    assert money_cell_amounts(a, "AuctionFlipperMoneyCellTemplate", "goldShort", {"goldShort": 77}) == [77]


def _toc_entries():
    return [ln.strip() for ln in TOC.read_text().splitlines()
            if ln.strip() and not ln.startswith("#")]


def test_the_toc_lists_the_templates_file_after_the_feature_lua():
    """[RED] D3: the XML that declares the money cell template loads right after the feature."""
    assert _toc_entries()[-2:] == ["Features/AuctionFlipper.lua", "Features/AuctionFlipperTemplates.xml"]


def test_the_toc_loads_the_libraries_in_order_before_the_scanner():
    """[GUARD] D1: LibStub, then LibAHTab, then the scanner, then the feature."""
    e = _toc_entries()
    order = [e.index(x) for x in ("Libs/LibStub/LibStub.lua", "Libs/LibAHTab/LibAHTab.lua",
                                  "Ironledger_Market.lua", "Features/AuctionFlipper.lua")]
    assert order == sorted(order)


def test_libahtab_ships_with_its_mit_licence():
    """[GUARD] D1: the licence text sits beside the library as published."""
    text = (ROOT / "addons/Ironledger_Market/Libs/LibAHTab/LICENSE").read_text()
    assert "MIT" in text or "Permission is hereby granted" in text
