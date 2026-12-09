"""Shared fixtures and board-driving helpers for the ADR 0607 specs (a Vendor Flips row is one
auction house item key).

The measured pair (build 1.60.1.70338, 2026-12-03): Rough Bronze Leggings 2865 browse to the
key `(2865, 21, 0)`; Edged Bastard Sword 3196 "of the Gorilla" to `(3196, 18, 14303)`, whose
link carries bonus list 12723 (`client_item_bonus`: a name bonus, type 5, value 14303). The
Monkey variant (bonus list 12724, suffix 14302) and the unmapped list 99999 are INVENTED
fixtures: the specs need a second mapped variant and an unmapped one, nothing measured
supplies them.

Everything here drives the real addon through the mock client. The row keys, levels and
suffixes below are the specs' expected values, written literally, never derived from the addon.
"""
from __future__ import annotations

import re

from tests.auctionflipper_mock import (
    candidates,
    click_row,
    fire_item_search_results_updated,
    stage_detailed_item_level,
    stage_item_key_info,
    stage_item_search_results,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    drain_timers,
    fire_replicate_update,
    forever_link,
    replicate_row,
    request_and_answer,
    request_scan,
    stage_item_info,
    stage_replicate_rows,
)

SWORD = 3196
LEGGINGS = 2865
LINEN = 2589          # the measured commodity

GORILLA_BONUS, GORILLA_SUFFIX = 12723, 14303      # measured
MONKEY_BONUS, MONKEY_SUFFIX = 12724, 14302        # INVENTED second mapped variant
UNMAPPED_BONUS = 99999                            # INVENTED: absent from the map
SUFFIX_MAP = {GORILLA_BONUS: GORILLA_SUFFIX, MONKEY_BONUS: MONKEY_SUFFIX}

GORILLA_NAME = "Edged Bastard Sword of the Gorilla"
MONKEY_NAME = "Edged Bastard Sword of the Monkey"
LEGGINGS_NAME = "Rough Bronze Leggings"

GORILLA = forever_link(SWORD, GORILLA_NAME, bonus=(GORILLA_BONUS,))
GORILLA_MOD = forever_link(SWORD, GORILLA_NAME, bonus=(GORILLA_BONUS,),
                           modifiers=((28, 5240),))
MONKEY = forever_link(SWORD, MONKEY_NAME, bonus=(MONKEY_BONUS,))
LEGGINGS_LINK = forever_link(LEGGINGS, LEGGINGS_NAME)

G_KEY = f"{SWORD}:18:{GORILLA_SUFFIX}"      # "3196:18:14303"
M_KEY = f"{SWORD}:18:{MONKEY_SUFFIX}"       # "3196:18:14302"
L_KEY = f"{LEGGINGS}:21:0"                  # "2865:21:0"

SEARCHING = "Searching the auction house."
TIMEOUT = "No answer from the auction house. Click the row again."
NOT_READY = "The auction house is not ready. Click the row again."
WAITING = "Waiting for the auction house to be ready."
NONE_PROFITABLE = "No profitable listing is up now."


VENDOR = {SWORD: 500, LEGGINGS: 500, LINEN: 100}
LEVELS = {GORILLA: 18, GORILLA_MOD: 18, MONKEY: 18, LEGGINGS_LINK: 21}


def item_key(item_id: int, level: int, suffix: int, species: int = 0) -> dict:
    """An item key payload, all four fields."""
    return {"itemID": item_id, "itemLevel": level, "itemSuffix": suffix,
            "battlePetSpeciesID": species}


def boot_variants(*, money: int = 10_000_000, suffix_map: dict | None = None):
    """A Forever board booted with a fixture bonus-list map (never the committed file)."""
    return boot_ironledger_market(client="forever", with_flipper=True, money=money,
                               bonus_suffix=SUFFIX_MAP if suffix_map is None else suffix_map)


def _id_of(link: str) -> int:
    return int(re.search(r"Hitem:(\d+)", link).group(1))


def _name_of(link: str) -> str:
    return re.search(r"\[(.*)\]", link).group(1)


def stage_scan(a, listings, *, vendor, levels=None, land: bool = True, quality=None):
    """Stage and land one scan. `listings`: `(link, count, buyout)` in scan order; `vendor`:
    `{item_id: vendor sell price}`; `levels`: `{link: level or None}` for what
    `C_Item.GetDetailedItemLevelInfo(link)` answers (a link not named answers the mock's
    default, 1). `quality` (ADR 0615): `{item_id: item quality}`, staged everywhere the client
    answers an item's quality (the item info, the scan row, `C_Item.GetItemQualityByID`); an item
    not named keeps the default quality 1."""
    rows = []
    for link, count, buyout in listings:
        item_id = _id_of(link)
        q = (quality or {}).get(item_id)
        extra = {} if q is None else {"rarity": q}
        stage_item_info(a, link, name=_name_of(link), sell_price=vendor[item_id], **extra)
        if q is not None:
            a.set_item_meta(item_id, name=_name_of(link), quality=q)
        rows.append(replicate_row(item_id, name=_name_of(link), item_link=link,
                                  count=count, buyout=buyout,
                                  **({} if q is None else {"quality_id": q})))
    for link, level in (levels or {}).items():
        stage_detailed_item_level(a, link, level)
    stage_replicate_rows(a, rows)
    if land:
        request_and_answer(a)


def boot_board(listings, *, vendor=None, levels=None, quality=None, kinds=None, **boot_kw):
    """Boot a variants board and land one scan of `listings` (default vendor prices and
    item levels: `VENDOR`, `LEVELS`). `quality`: `{item_id: quality}` (see `stage_scan`); `kinds`:
    `{item_id: is_commodity}` staged as `GetItemKeyInfo`'s answer before the scan lands."""
    a = boot_variants(**boot_kw)
    for item_id, is_commodity in (kinds or {}).items():
        stage_item_key_info(a, item_id, is_commodity)
    stage_scan(a, listings, vendor=vendor or VENDOR, levels=LEVELS if levels is None else levels,
               quality=quality)
    return a


def rescan(a, listings, *, vendor=None, levels=None, dt: int = 1000):
    """Land a NEW scan (the harness server clock is constant, so it moves first) of `listings`."""
    a.set_time(int(a.g.GetServerTime()) + dt)
    stage_scan(a, listings, vendor=vendor or VENDOR,
               levels=LEVELS if levels is None else levels, land=False)
    request_scan(a)
    fire_replicate_update(a)
    drain_timers(a)


def keys(a) -> list:
    """The board's row keys, in board order."""
    return [c.get("rowKey") for c in candidates(a)]


def row(a, row_key: str) -> dict:
    for c in candidates(a):
        if c.get("rowKey") == row_key:
            return c
    raise AssertionError(f"row {row_key!r} is not on the board: {keys(a)!r}")


def index_of(a, row_key: str) -> int:
    """The 1-based board position of the row with `row_key`."""
    board = keys(a)
    assert row_key in board, f"row {row_key!r} is not on the board: {board!r}"
    return board.index(row_key) + 1


def click(a, row_key: str) -> bool:
    return click_row(a, index_of(a, row_key))


def answer(a, key: dict, results: list, *, stage: bool = True) -> None:
    """Stage the live results under the full `key` and deliver the client's answer for it."""
    if stage:
        stage_item_search_results(a, key["itemID"], results, item_level=key["itemLevel"],
                                  suffix=key["itemSuffix"])
    fire_item_search_results_updated(a, key)


def auction(auction_id: int, buyout: int, quantity: int = 1) -> dict:
    return {"auctionID": auction_id, "buyoutAmount": buyout, "quantity": quantity,
            "timeLeft": 1, "containsOwnerItem": False, "containsAccountItem": False}


def press(a) -> None:
    a.g.AuctionFlipper.Execute()
