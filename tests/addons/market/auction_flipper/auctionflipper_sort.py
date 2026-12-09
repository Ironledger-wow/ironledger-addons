"""Shared fixtures for the ADR 0617 specs (the Vendor Flips lists sort by a clicked column, and
Can't afford is a list alone): `test_auctionflipper_column_sort_0617.py` and
`test_auctionflipper_cant_afford_alone_0617.py`.

BOARD_A (stage gold 300), every number derived from the rules of 0616 (profit per run) and 0472:

  Flips (vendor, listings as (count, buyout), total margin):
    Iron  9101 item       vendor 1000  (1,100)                      total 900   run 900
    Ash   9102 item       vendor  700  (1,100)                      total 600   run 600
    Moss  9103 commodity  vendor  100  (5,200) (5,210) (5,220)      total 870   run@300 416
          (40, 42 and 44 per unit; margins 300, 290, 280. At 300 gold: all 5 of the first (300), 2 of
           the second's 5 at 42 (floor(290 x 2 / 5) = 116) = 416; at 200 gold 300; at 10000 gold 870)
  Can't afford (the cheapest listing exceeds 300 gold):
    Ember  9201 item  vendor 2000  (1,800)  total 1200  short 500
    Wick   9202 item  vendor 1500  (1,600)  total  900  short 300
    Candle 9203 item  vendor 1100  (1,700)  total  400  short 400

  Flips order: default [Iron, Ash, Moss] (run 900, 600, 416); Name [Ash, Iron, Moss], reversed
  [Moss, Iron, Ash]; Total profit [Iron, Moss, Ash] (900, 870, 600), reversed [Ash, Moss, Iron].
  Can't afford: default [Ember, Wick, Candle] (1200, 900, 400); Name [Candle, Ember, Wick], reversed
  [Wick, Ember, Candle]; Gold short [Ember, Candle, Wick] (500, 400, 300), reversed
  [Wick, Candle, Ember]; Total profit reversed [Candle, Wick, Ember].

BOARD_T (ties), gold 300: Iron, Ash and Fig 9104 (commodity, vendor 100, (5,250) (5,150): per unit
50 and 30, margins 250 and 350, total 600; run@300: all of the 150 listing (350) then 3 of the 250
listing's 5 (floor(250 x 3 / 5) = 150) = 500). Default [Iron, Ash, Fig] (900, 600, 500); Total profit
(900, 600, 600) [Iron, Ash, Fig], reversed [Ash, Fig, Iron]: the Ash/Fig tie keeps the default
order in both directions (never [Fig, Ash, Iron]).
"""
from __future__ import annotations

from tests.addons.market.auction_flipper.auctionflipper_board import answer_with_own_listings
from tests.auctionflipper_mock import (
    click_row,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    stage_container_free_slots,
)
from tests.auctionflipper_tab import (
    frame,
    header_click,
    list_headers,
    rows_order,
    show_ah,
)
from tests.addons.market.auction_flipper.auctionflipper_variants import boot_board
from tests.ironledger_market_mock import forever_link, stage_item_info

IRON, ASH, MOSS = 9101, 9102, 9103
EMBER, WICK, CANDLE = 9201, 9202, 9203
FIG = 9104

NAMES = {IRON: "Iron", ASH: "Ash", MOSS: "Moss", EMBER: "Ember", WICK: "Wick", CANDLE: "Candle",
         FIG: "Fig"}
LINK = {i: forever_link(i, n) for i, n in NAMES.items()}
VENDOR = {IRON: 1000, ASH: 700, MOSS: 100, EMBER: 2000, WICK: 1500, CANDLE: 1100, FIG: 100}
KINDS = {IRON: False, ASH: False, MOSS: True, EMBER: False, WICK: False, CANDLE: False, FIG: True}

FLIPS_A = [(LINK[IRON], 1, 100), (LINK[ASH], 1, 100),
           (LINK[MOSS], 5, 200), (LINK[MOSS], 5, 210), (LINK[MOSS], 5, 220)]
CANT_A = [(LINK[EMBER], 1, 800), (LINK[WICK], 1, 600), (LINK[CANDLE], 1, 700)]
BOARD_A = FLIPS_A + CANT_A
BOARD_T = [(LINK[IRON], 1, 100), (LINK[ASH], 1, 100), (LINK[FIG], 5, 250), (LINK[FIG], 5, 150)]

FLIPS, CANT = "flips", "cant_afford"
NAME, RUN, TOTAL, SHORT = "Name", "Profit / run", "Total profit", "Gold short"


def key(item_id: int) -> str:
    """The row key of a plain fixture item (item level 1, no suffix)."""
    return f"{item_id}:1:0"


def keys(*item_ids: int) -> list:
    return [key(i) for i in item_ids]


def board(listings=BOARD_A, *, money: int = 300, kinds=KINDS, vendor=VENDOR, show: bool = True, **kw):
    a = boot_board(listings, kinds=kinds, vendor=vendor, money=money, **kw)
    if show:
        show_ah(a)
    return a


def click_header(a, which: str, text: str) -> None:
    header_click(a, which, text)


def arrows(a, which: str) -> dict:
    """`{header text: arrow}` of a list's headers; the arrow is None, "sorted" or "reversed"."""
    return {h["headerText"]: h["arrow"] for h in list_headers(a, which)}


def order(a, which: str = FLIPS) -> list:
    return rows_order(a, which)


def saved_sort(a):
    """`AuctionFlipperDB.sort` as plain Python, or None."""
    from tests.addons.market.auction_flipper.auctionflipper_board import flipper_db
    db = flipper_db(a)
    return db.get("sort") if isinstance(db, dict) else None


def buy_commodity_units(a, item_id: int, units: int, unit_price: int) -> None:
    """Drive one confirmed commodity buy of `units` at `unit_price` from the item's row: the gold is
    set to cover exactly `units` first (the click searches, the live answer (the row's own
    listings, ADR 0621 D1) arms it, and the next click asks for the quote, sized by the gold at
    that moment). The mock never debits gold; the caller sets what it wants
    next."""
    a.set_money(units * unit_price)
    stage_item_info(a, item_id, stack_count=1000)
    stage_container_free_slots(a, 0, 50)
    click_row(a, order(a).index(key(item_id)) + 1)
    answer_with_own_listings(a, item_id)
    click_row(a, order(a).index(key(item_id)) + 1)
    assert commodity_start_calls(a)[-1]["quantity"] == units, "arrange: the buy plans exactly `units`"
    fire_commodity_price_updated(a, unit_price, unit_price * units)
    btn = frame(a, "AuctionFlipperBuyButton")
    btn.Click(btn)
    assert commodity_confirm_calls(a)[-1]["quantity"] == units
    fire_commodity_purchase_succeeded(a)
