"""Shared board-driving helpers for the AuctionFlipper modern arm (ADR 0456 red phase).

The Vendor Flips board's specs each grew their own `_stage` / `_cols` / `_buy_commodity`
copies (ADR 0452's `test_auctionflipper_total_profit.py` is the original). ADR 0456's two
new spec files need all of them plus the events and clock moves a remembered verdict is
tested through, so they live here once, as public names, instead of becoming a fifth and
sixth inline copy. The existing specs keep their own local copies untouched.

Everything here drives the REAL addon through the mock client; nothing reads the addon's
internals except the one documented global the feature owns, `AuctionFlipperDB` (ADR 0456
D4/R5).
"""
from __future__ import annotations

from tests.auctionflipper_mock import (
    candidates,
    click_row,
    commodity_confirm_calls,
    commodity_start_calls,
    fire_commodity_price_updated,
    fire_commodity_purchase_succeeded,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    modern_bid_calls,
    row_count_text,
    row_of,
    row_price_text,
    row_profit_text,
    row_total_profit_text,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_search_results,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    fire_replicate_update,
    link,
    drain_timers,
    replicate_call_count,
    replicate_row,
    request_and_answer,
    request_scan,
    stage_item_info,
    stage_replicate_rows,
    unstage_item_info,
)
from tests.wow_addon_harness import _to_py, lua_type

# ── the shared world ────────────────────────────────────────────────────────────────

GOOEY = 2251          # board_tracking's measured Gooey Spider Leg, vendor 12
GOOEY_VENDOR = 12
FILLER_HIGH = 3001    # vendor 200, buyout 100 -> total margin 100
FILLER_LOW = 3002     # vendor 200, buyout 195 -> total margin 5
B2 = 3500             # total_profit's multi-tier commodity, V=20: 3@30 (10c each), 4@64
B2_NAME = "Test Belt"  # (16c each), 2@38 (19c each); 9 units, total margin 48
HUNT = 2976           # Hunting Gloves, V=700, three one-unit item auctions
HUNT_NAME = "Hunting Gloves"


def boot():
    return boot_ironledger_market(client="forever", with_flipper=True)


def stage_board(a, items):
    """Land one scan. `items`: (item_id, name, vendor, [(count, buyout), ...]); the scan's
    rows keep the order given."""
    rows = []
    for item_id, name, vendor, listings in items:
        item_link = link(item_id, name)
        stage_item_info(a, item_link, name=name, sell_price=vendor)
        for count, buyout in listings:
            rows.append(replicate_row(item_id, item_link=item_link, count=count,
                                      buyout=buyout))
    stage_replicate_rows(a, rows)
    request_and_answer(a)


def world_w(a):
    """B2 + HUNT + the two fillers, all in ONE scan."""
    stage_board(a, [
        (B2, B2_NAME, 20, [(2, 38), (3, 30), (4, 64)]),
        (HUNT, HUNT_NAME, 700, [(1, 500), (1, 600), (1, 650)]),
        (FILLER_HIGH, "Filler High", 200, [(1, 100)]),
        (FILLER_LOW, "Filler Low", 200, [(1, 195)]),
    ])


def gooey_board(a):
    """Gooey: a profitable 3-stack for 30c and 6-stack for 60c, two unprofitable one-unit
    12c listings, plus the two fillers."""
    stage_board(a, [
        (GOOEY, "Gooey Spider Leg", GOOEY_VENDOR, [(3, 30), (6, 60), (1, 12), (1, 12)]),
        (FILLER_HIGH, "Filler High", 200, [(1, 100)]),
        (FILLER_LOW, "Filler Low", 200, [(1, 195)]),
    ])


def cols(a, item_id):
    """(count, price each, profit each, total profit) as rendered on the item's row."""
    r = row_of(a, item_id)
    return (row_count_text(a, r), row_price_text(a, r), row_profit_text(a, r),
            row_total_profit_text(a, r))


def count_of(a, item_id):
    return row_count_text(a, row_of(a, item_id))


def ids(a):
    return [c.get("itemId") for c in candidates(a)]


def press(a):
    a.g.AuctionFlipper.Execute()


def bags(a, item_id):
    stage_item_info(a, item_id, stack_count=1000)
    stage_container_free_slots(a, 0, 50)


def item_bags(a, item_id):
    stage_item_info(a, item_id, stack_count=1)
    stage_container_free_slots(a, 0, 10)


def answer_commodity(a, item_id, tiers):
    click_row(a, row_of(a, item_id))
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)


def _own_tiers(a, item_id):
    """The row's remaining listings as live tiers, cheapest first."""
    row = next(c for c in candidates(a) if c.get("itemId") == item_id)
    tiers = [{"unitPrice": l["buyoutPerUnit"], "quantity": l["remaining"],
              "timeLeftSeconds": 1000}
             for _, l in sorted(row["listings"].items()) if l["remaining"] > 0]
    tiers.sort(key=lambda t: t["unitPrice"])
    return tiers


def answer_with_own_listings(a, item_id):
    """ADR 0621 D1/D2: a click on a commodity row sends its search, and the live answer
    rebuilds the row. Answer the clicked row's search with exactly the tiers the row already
    holds (each listing's units at its per-unit buyout, cheapest first), so the rebuild leaves
    the row as the scan staged it and a spec about the quote that follows keeps its own
    numbers."""
    tiers = _own_tiers(a, item_id)
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)


def click_to_quote(a, item_id):
    """The first press of a known-commodity row under ADR 0621: the click searches, the live
    answer (the row's own listings) arms it, and a further click on the same row asks for the
    quote (0322 R10), as it always did for a row whose kind its own answer had named."""
    click_row(a, row_of(a, item_id))
    answer_with_own_listings(a, item_id)
    click_row(a, row_of(a, item_id))


def buy_commodity(a, item_id, qty, live_unit_price, tiers=None):
    """Click the row, answer its search with the row's own listings (ADR 0621 D2: the answer
    REBUILDS the row, so an answer holding only the units bought would empty it), then Start,
    quote and Confirm `qty` units through to COMMODITY_PURCHASE_SUCCEEDED. The plan is the
    profitable units the gold covers (0322 D4a), so the gold is set to cover exactly the
    cheapest `qty` units for the press and restored after the purchase lands. `tiers`
    overrides the answer (a live answer holding more or other units than the scan)."""
    bags(a, item_id)
    click_row(a, row_of(a, item_id))
    tiers = tiers if tiers is not None else _own_tiers(a, item_id)
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)
    cost, left = 0, qty
    for t in tiers:
        take = min(left, t["quantity"])
        cost += take * t["unitPrice"]
        left -= take
    a.set_money(cost)
    press(a)
    assert commodity_start_calls(a)[-1]["quantity"] == qty, "arrange: Start must plan qty"
    fire_commodity_price_updated(a, live_unit_price, qty * live_unit_price)
    press(a)
    assert commodity_confirm_calls(a)[-1]["quantity"] == qty
    fire_commodity_purchase_succeeded(a)
    a.set_money(10_000_000)


def answer_item_with_own_listings(a, item_id, first_auction_id=1, *, click=True):
    """The item-side twin of `answer_with_own_listings` (ADR 0621 D2): answer the item's
    search with one one-unit auction per unit the row's listings still hold, each at its
    per-unit buyout, cheapest first (auction ids count up from `first_auction_id`). The
    rebuild then leaves the row's units and margins as staged. Returns the auction ids."""
    tiers = _own_tiers(a, item_id)
    results, ids = [], []
    next_id = first_auction_id
    for t in tiers:
        for _ in range(t["quantity"]):
            results.append({"auctionID": next_id, "buyoutAmount": t["unitPrice"],
                            "quantity": 1, "timeLeft": 1})
            ids.append(next_id)
            next_id += 1
    answer_item(a, item_id, results, click=click)
    return ids


def answer_item(a, item_id, results, *, click=True):
    """Click the item's row (unless `click=False`: the item is already current and the
    client's own search answer simply refreshes) and answer its live search with
    `results` (each a dict with auctionID / buyoutAmount / quantity / timeLeft)."""
    item_bags(a, item_id)
    if click:
        click_row(a, row_of(a, item_id))
    stage_item_search_results(a, item_id, results)
    fire_item_search_results_updated(a, item_id)


def buy_item(a, item_id, auction_id, buyout, *, complete=True, click=True):
    """Answer the item's live search with the row's own listings, one auction per unit
    (ADR 0621 D2: the answer REBUILDS the row, so an answer holding only the auction bought
    would empty it), the cheapest numbered `auction_id`; press (it buys that cheapest one at
    `buyout`) and, by default, deliver the client's `AUCTION_HOUSE_PURCHASE_COMPLETED` for it."""
    ids = answer_item_with_own_listings(a, item_id, first_auction_id=auction_id, click=click)
    assert ids[0] == auction_id
    press(a)
    assert modern_bid_calls(a)[-1] == {"auctionID": auction_id, "amount": buyout}, \
        "arrange: the press must buy the cheapest auction at its buyout"
    if complete:
        fire_purchase_completed(a, auction_id)


# ── the two events ADR 0456 D2 listens to ───────────────────────────────────────────

def fire_purchase_completed(a, auction_id=None):
    """Deliver `AUCTION_HOUSE_PURCHASE_COMPLETED(auctionID)` (None sends no argument's
    worth of identity, i.e. nil)."""
    a.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", auction_id)


def fire_show_error(a, code=10):
    """Deliver `AUCTION_HOUSE_SHOW_ERROR(code)` (10 is the measured DatabaseError)."""
    a.fire("AUCTION_HOUSE_SHOW_ERROR", code)


# ── the saved record (ADR 0456 D4/R5) ───────────────────────────────────────────────

def flipper_db(a):
    """`AuctionFlipperDB` as plain Python: the dict for a table, the raw scalar otherwise,
    None when nil."""
    obj = a.g.AuctionFlipperDB
    if lua_type(obj) == "table":
        return _to_py(obj)
    return obj


def record_of(a):
    """`AuctionFlipperDB.record` as a dict, or None when there is none."""
    db = flipper_db(a)
    if isinstance(db, dict) and isinstance(db.get("record"), dict):
        return db["record"]
    return None


def seed_flipper_db(a, value):
    """Assign any Python value to the Lua global `AuctionFlipperDB` (scalars pass through,
    lists become 1-indexed tables, None clears it). Nothing is restaged."""
    a.g.AuctionFlipperDB = a._py_to_lua(value) if value is not None else None


def current_realm_id(a):
    """The realm id the player's GUID carries now (`Player-<id>-...`), or None."""
    import re
    m = re.match(r"^Player-(\d+)-", str(a.player_guid() or ""))
    return int(m.group(1)) if m else None


def plain_row_key(item_id: int) -> str:
    """The Vendor Flips row key (ADR 0607 I3) of a plain fixture item: no bonus list, so
    suffix 0, at the item level the harness answers for an unstaged link (1). A remembered
    verdict in `AuctionFlipperDB.record` is keyed by this string."""
    return f"{item_id}:1:0"


def matching_record(a, *, bought=None, gone=None, omit_realm_id=False, **overrides):
    """A record shaped per R5 (ADR 0481: it carries `realmId`) for the board CURRENTLY
    staged on `a` (its realm, faction and scan ts), ready for
    `seed_flipper_db(a, {"record": ...})`. `omit_realm_id=True` builds the pre-0481 shape."""
    from tests.auctionflipper_mock import staged_scan_ts
    rec = {
        "realm": str(a.g.GetRealmName()),
        **({} if omit_realm_id else {"realmId": current_realm_id(a)}),
        "faction": str(a.g.UnitFactionGroup("player")),
        "ts": staged_scan_ts(a),
        "bought": bought if bought is not None else {},
        "gone": gone if gone is not None else {},
    }
    rec.update(overrides)
    return rec


def restage(a):
    """A restage from the SAME scan (what every AUCTION_HOUSE_SHOW does)."""
    a.g.AuctionFlipper.Stage(True)


def reopen_ah(a):
    """Close and reopen the auction house inside the scan interval: the open attempts no
    scan (ADR 0455), so the restage is from the SAME scan."""
    n0 = replicate_call_count(a)
    a.fire("AUCTION_HOUSE_CLOSED")
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == n0, "arrange: the reopen must not start a new scan"


def reload_ah(a):
    """A `/reload` with the auction house still open (no AUCTION_HOUSE_CLOSED first), then
    the open that follows. SavedVariables the .toc declares come back as saved."""
    n0 = replicate_call_count(a)
    a.reload()
    a.fire("AUCTION_HOUSE_SHOW")
    assert replicate_call_count(a) == n0, "arrange: the reload must not start a new scan"


def land_newer_scan(a, dt=1000):
    """Land a NEW scan, strictly later than the last (the staged rows are read again):
    the harness server clock is constant, so a scan landed without moving it first would
    share the old scan's timestamp and be the SAME scan."""
    a.set_time(int(a.g.GetServerTime()) + dt)
    request_scan(a)
    fire_replicate_update(a)
    drain_timers(a)


def set_live_vendor_price(a, item_id, price, *, name="Item", stack_count=1000):
    """Change (or, with None, withdraw) the client's LIVE vendor price answer for an item
    after staging, in both the link-keyed and the id-keyed form the addon may read."""
    item_link = link(item_id, name)
    if price is None:
        unstage_item_info(a, item_link)
        unstage_item_info(a, item_id)
        return
    stage_item_info(a, item_link, name=name, sell_price=price)
    stage_item_info(a, item_id, sell_price=price, stack_count=stack_count)
