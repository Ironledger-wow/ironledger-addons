"""ADR 0366 -- the first-party TRADES ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per completed player trade into a new per-character
`["tradeLedger"]` section. The capture
lives in a NEW file, `addons/Ironledger_Capture/TradeLedger.lua`, listed in the toc after
`RepairLedger.lua` and sharing the private namespace `ns`. Specs drive the REAL addon through
`tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.70338, `tests/client_profiles/measurements/
forever_beta_1.60.1.70338_trade_partner_side.json`): InitiateTrade, TRADE_SHOW,
TRADE_TARGET_ITEM_CHANGED / TRADE_UPDATE / TRADE_MONEY_CHANGED while offers are made,
TRADE_ACCEPT_UPDATE(1, 0), then our side emptying one event before the partner's, TRADE_CLOSED x2
and only THEN UI_INFO_MESSAGE(251, "Trade complete."). `UnitGUID("NPC")` is a `Player-` GUID from
TRADE_SHOW and nil from TRADE_CLOSED.

Binding rulings (R1-R3, orchestrator plan): TRADE_SHOW starts a snapshot (discarding any); the
partner is read there (`partnerGuid` only for a string starting `Player-`; `partner` through
`GetUnitName("NPC", false)` where it exists, else `UnitName("NPC")`). The five trade events each
read BOTH sides (slots 1-6; our item id the 8th return, the partner's the 7th; quantity floored at
1; copper through `cleanNumber`; an unreadable item id drops that leg). "latest" per side is the
latest NON-EMPTY reading; "accepted" is the reading of both sides taken AT each
TRADE_ACCEPT_UPDATE (empty included). Commit only on UI_INFO_MESSAGE 251, using "accepted" when
any TRADE_ACCEPT_UPDATE fired, else "latest"; nothing moved -> no row; ts is the 251's time.
New TRADE_SHOW, UI_INFO_MESSAGE 250, UI_ERROR_MESSAGE 276, PLAYER_LOGOUT, or a 251 more than
TRADE_COMMIT_WINDOW_SEC = 10 after the last TRADE_CLOSED discard. Entry `{ts, partner?,
partnerGuid?, moneyOut?, moneyIn?, items?={{side, itemId, qty}...}}`, out legs then in legs; ring
`TRADE_LEDGER_CAP = 500`.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and
must stay green once it lands.
"""
from __future__ import annotations

import re


from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
TRADE_API = ("GetTradePlayerItemInfo", "GetTradeTargetItemInfo", "GetPlayerTradeMoney",
             "GetTargetTradeMoney")
T0 = 1790000000
G = "Player-4619-0A1B2C3D"
OURS = {1: (5997, 8)}
THEIRS = {1: (5115, 1)}
FIVE = ("TRADE_PLAYER_ITEM_CHANGED", "TRADE_TARGET_ITEM_CHANGED", "TRADE_MONEY_CHANGED",
        "TRADE_UPDATE", "TRADE_ACCEPT_UPDATE")


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon with the clock at T0 and the measured partner staged."""
    a = load_addon(client=client, **kw)
    a.set_time(T0)
    a.set_trade_partner(G, "Jaina")
    return a


def _sides(a, ours=None, theirs=None, ours_copper=0, theirs_copper=0):
    a.set_trade_side("player", ours, ours_copper)
    a.set_trade_side("target", theirs, theirs_copper)


def _empty_and_close(a):
    """The measured close: our side empties one event before the partner's, then TRADE_CLOSED x2,
    and the NPC unit is nil."""
    a.set_trade_side("player")
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.set_trade_side("target")
    a.trade_closed(2)
    a.set_trade_partner(None)


def _open(a, ours=OURS, theirs=THEIRS, ours_copper=0, theirs_copper=0, guid=G, name="Jaina",
          accept=True):
    """TRADE_SHOW with the partner staged, the offers made and (by default) the final accept."""
    a.set_trade_partner(guid, name)
    a.trade_show()
    _sides(a, ours, theirs, ours_copper, theirs_copper)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.trade_event("TRADE_UPDATE")
    a.trade_event("TRADE_MONEY_CHANGED")
    if accept:
        a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)


def _trade(a, ts=T0 + 18, **kw):
    """One whole completed trade: offers, accept, the measured close, then 251 at `ts`."""
    _open(a, **kw)
    a.set_time(ts - 1)
    _empty_and_close(a)
    a.set_time(ts)
    a.ui_info_message(251)


def _row(ts=T0 + 18, items=None, **kw):
    row = {"ts": ts, "partner": "Jaina", "partnerGuid": G}
    row.update(kw)
    if items is None:
        items = [{"side": "out", "itemId": 5997, "qty": 8}, {"side": "in", "itemId": 5115, "qty": 1}]
    if items:
        row["items"] = items
    return row


def _first(a) -> dict:
    """The first booked row, with a readable failure when the ledger wrote nothing."""
    rows = a.trade_ledger()
    assert rows, "no tradeLedger row was written"
    return rows[0]


def _then_a_healthy_trade_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal trade books exactly
    ONE row, and nothing of the discarded trade leaked into it."""
    _trade(a, ts=T0 + 5000, ours={1: (777, 3)}, theirs={2: (888, 2)}, guid="Player-4619-FEEDFACE",
           name="Thrall")
    assert a.trade_ledger() == [{
        "ts": T0 + 5000, "partner": "Thrall", "partnerGuid": "Player-4619-FEEDFACE",
        "items": [{"side": "out", "itemId": 777, "qty": 3},
                  {"side": "in", "itemId": 888, "qty": 2}]}]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(T0 + 90000 + n)
    a.set_money(90000 + n)
    a.player_money()
    a.flush_timers()


# -- 1-3: the measured trade and the read points ---------------------------------------------

def test_measured_completed_trade_writes_exactly_one_row_only_at_251():
    """[RED] The 70338 sequence (partner item + 1 copper, our 8 x 5997, our side emptying one
    event before theirs, 251 after both closes) yields ONE row {ts, partner, partnerGuid, moneyIn,
    items}: nothing exists before 251, no moneyOut key (we offered 0), the texture ids never
    appear as an itemId."""
    a = _boot()
    a.set_time(T0 + 4)
    a.set_trade_partner(G, "Jaina")
    a.trade_show()
    a.set_trade_side("target")
    a.trade_event("TRADE_TARGET_ITEM_CHANGED", 1)
    a.set_trade_side("player", OURS)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.set_time(T0 + 7)
    a.set_trade_side("target", THEIRS)
    a.trade_event("TRADE_UPDATE")
    a.set_time(T0 + 11)
    a.set_trade_side("target", THEIRS, 1)
    a.trade_event("TRADE_MONEY_CHANGED")
    a.set_time(T0 + 17)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.flush_timers()
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char(), "nothing before the 251"
    a.ui_info_message(251, "Trade complete.")
    a.flush_timers()
    assert a.trade_ledger() == [_row(moneyIn=1)]
    assert "moneyOut" not in _first(a)
    assert 134843 not in [leg["itemId"] for leg in _first(a)["items"]]


def test_each_of_the_five_trade_events_alone_reads_both_sides():
    """[RED] D5: TRADE_PLAYER_ITEM_CHANGED, TRADE_TARGET_ITEM_CHANGED, TRADE_MONEY_CHANGED,
    TRADE_UPDATE and TRADE_ACCEPT_UPDATE are each a read point for BOTH sides (the partner's item
    first answers on TRADE_UPDATE, not on the TARGET event 0.028 s earlier)."""
    for event in FIVE:
        a = _boot()
        a.trade_show()                      # both sides still empty at the show
        _sides(a, {2: (2589, 5)}, {3: (5115, 2)})
        a.trade_event(event, 1)
        a.set_time(T0 + 5)
        _empty_and_close(a)
        a.ui_info_message(251)
        assert a.trade_ledger() == [{
            "ts": T0 + 5, "partner": "Jaina", "partnerGuid": G,
            "items": [{"side": "out", "itemId": 2589, "qty": 5},
                      {"side": "in", "itemId": 5115, "qty": 2}]}], event


def test_partner_side_only_trade_books_money_in_and_in_legs_only():
    """[RED] The half the ADR was blocked on: the partner puts in an item and 250 copper, we put
    in nothing: moneyIn 250, one 'in' leg, no moneyOut key, no 'out' leg."""
    a = _boot()
    _open(a, ours=None, theirs={1: (5115, 1)}, theirs_copper=250)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row(moneyIn=250, items=[{"side": "in", "itemId": 5115, "qty": 1}])]
    assert "moneyOut" not in _first(a)


def test_our_side_only_trade_books_money_out_and_out_legs_never_swapped():
    """[RED] Our copper (GetPlayerTradeMoney) is moneyOut and the partner's is moneyIn, never
    swapped: we give 500 copper and 8 x 5997, they give nothing."""
    a = _boot()
    _open(a, ours=OURS, theirs=None, ours_copper=500)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row(moneyOut=500, items=[{"side": "out", "itemId": 5997, "qty": 8}])]
    assert "moneyIn" not in _first(a)


def test_money_only_and_item_only_trades_each_book_a_row_without_the_other_keys():
    """[RED] A gold-only trade (partner 5000 copper) has no items key; an item-only trade has no
    money keys: an absent leg is omitted, never 0 or an empty table."""
    a = _boot()
    _trade(a, ts=T0 + 10, ours=None, theirs=None, theirs_copper=5000)
    _trade(a, ts=T0 + 20, ours={1: (5997, 8)}, theirs=None)
    rows = a.trade_ledger()
    assert rows == [_row(ts=T0 + 10, moneyIn=5000, items=[]),
                    _row(ts=T0 + 20, items=[{"side": "out", "itemId": 5997, "qty": 8}])]
    assert "items" not in rows[0]
    assert "moneyIn" not in rows[1] and "moneyOut" not in rows[1]


def test_a_trade_where_nothing_moved_writes_no_row_and_no_section():
    """[RED] A 251 with no item and no copper on either side is not a datum; a healthy trade
    afterwards lands alone."""
    a = _boot()
    _trade(a, ours=None, theirs=None)
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    _then_a_healthy_trade_lands_alone(a)


def test_slot_seven_is_never_a_leg_and_legs_come_out_in_slot_order_out_then_in():
    """[RED] Slots 1-6 become legs in slot order with gaps skipped, ours first; slot 7 ("will
    not be traded") never is a leg on either side."""
    a = _boot()
    _trade(a, ours={1: (100, 1), 3: (300, 3), 7: (777, 1)},
           theirs={2: (200, 2), 6: (600, 6), 7: (888, 1)})
    items = _first(a)["items"]
    assert items == [{"side": "out", "itemId": 100, "qty": 1}, {"side": "out", "itemId": 300, "qty": 3},
                     {"side": "in", "itemId": 200, "qty": 2}, {"side": "in", "itemId": 600, "qty": 6}]


def test_item_id_is_the_8th_return_for_ours_and_the_7th_for_theirs():
    """[RED] The asymmetry the measurement called out: ours has isBound at 7 and the itemID at 8,
    the partner's has isUsable at 5 and the itemID at 7; no texture, quality or boolean leaks into
    itemId or qty."""
    a = _boot()
    _trade(a, ours={1: (5997, 8)}, theirs={1: (5115, 1)})
    items = _first(a)["items"]
    assert items == [{"side": "out", "itemId": 5997, "qty": 8}, {"side": "in", "itemId": 5115, "qty": 1}]
    for leg in items:
        assert set(leg) == {"side", "itemId", "qty"}


# -- 4-7: what traded is the snapshot at the last accept ----------------------------------------

def test_an_item_removed_before_the_final_accept_is_not_booked():
    """[RED] ADR 0366 "what traded": both items offered (accept resets, fires TRADE_ACCEPT_UPDATE),
    one is taken back (the change fires it again) and the trade is accepted: only the item still
    on offer is booked."""
    a = _boot()
    a.trade_show()
    _sides(a, {1: (5997, 8), 2: (2589, 1)}, THEIRS)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.trade_event("TRADE_ACCEPT_UPDATE", 0, 0)
    _sides(a, {1: (5997, 8)}, THEIRS)                  # slot 2 taken back
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 2)
    a.trade_event("TRADE_ACCEPT_UPDATE", 0, 0)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row()]


def test_a_side_emptied_before_the_final_accept_contributes_nothing():
    """[RED] The accepted reading includes an EMPTY side: we offered 5997, took it back before the
    final accept, so only the partner's leg is booked (the latest-non-empty fallback would wrongly
    book ours)."""
    a = _boot()
    a.trade_show()
    _sides(a, OURS, THEIRS)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.trade_event("TRADE_ACCEPT_UPDATE", 0, 0)
    _sides(a, None, THEIRS)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.trade_event("TRADE_ACCEPT_UPDATE", 0, 0)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row(items=[{"side": "in", "itemId": 5115, "qty": 1}])]


def test_a_re_accept_after_a_change_books_the_changed_offer_whole():
    """[RED] A change after the first accept replaces both sides whole, never slot by slot: 2 x
    5997 and no copper becomes 8 x 5997 plus 2589 and 30 copper; no 5997 x 2 leg survives."""
    a = _boot()
    a.trade_show()
    _sides(a, {1: (5997, 2)}, THEIRS)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    _sides(a, {1: (5997, 8), 2: (2589, 1)}, THEIRS, ours_copper=30)
    a.trade_event("TRADE_MONEY_CHANGED")
    a.trade_event("TRADE_ACCEPT_UPDATE", 0, 0)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row(moneyOut=30, items=[
        {"side": "out", "itemId": 5997, "qty": 8}, {"side": "out", "itemId": 2589, "qty": 1},
        {"side": "in", "itemId": 5115, "qty": 1}])]


def test_the_accepted_reading_wins_over_a_later_non_empty_reading():
    """[RED] After the last accept the closing events are not read as the trade: a stray later
    reading of a different stack (a partial emptying at close) does not replace the accepted one."""
    a = _boot()
    _open(a)                                         # ends with the accept
    _sides(a, {1: (5997, 1)}, {1: (5115, 1)}, theirs_copper=9)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row()]


def test_without_any_accept_update_each_sides_latest_non_empty_reading_is_booked():
    """[RED] A trade that completes with no TRADE_ACCEPT_UPDATE falls back to each side's latest
    NON-EMPTY reading: the early empty at close does not erase it, per side independently, and a
    later offer replaces an earlier one whole (2 x 5997 -> 8 x 5997 plus 2589 and 30 copper)."""
    a = _boot()
    a.trade_show()
    _sides(a, {1: (5997, 2)}, THEIRS)
    a.trade_event("TRADE_PLAYER_ITEM_CHANGED", 1)
    _sides(a, {1: (5997, 8), 2: (2589, 1)}, THEIRS, ours_copper=30, theirs_copper=1)
    a.trade_event("TRADE_MONEY_CHANGED")
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row(moneyOut=30, moneyIn=1, items=[
        {"side": "out", "itemId": 5997, "qty": 8}, {"side": "out", "itemId": 2589, "qty": 1},
        {"side": "in", "itemId": 5115, "qty": 1}])]


# -- 8-12: the commit and the discards -----------------------------------------------------------

def test_a_251_arriving_after_both_closes_commits_once_stamped_at_the_251():
    """[RED] The snapshot survives TRADE_CLOSED x2 (every accessor empty by then); the row's time
    is the 251 message's; a second 251 adds nothing and TRADE_CLOSED itself never discards."""
    a = _boot()
    _open(a)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.set_time(T0 + 19)
    a.ui_info_message(251)
    a.ui_info_message(251)
    a.flush_timers()
    assert a.trade_ledger() == [_row(ts=T0 + 19)]


def test_only_message_251_commits_and_it_is_matched_by_number_not_text():
    """[RED] A localized text commits; the English text under another code, 251 as a string, nil
    and a secret code neither commit nor discard nor raise (a real 251 afterwards still books);
    other UI_ERROR_MESSAGE codes do not discard either."""
    a = _boot()
    _open(a)
    a.set_time(T0 + 18)  # the window closes at the completion second, inside the 10 s wait
    _empty_and_close(a)
    a.ui_info_message(252, "Trade complete.")
    a.ui_info_message("251", "Trade complete.")
    a.ui_info_message(None, "Trade complete.")
    a.ui_info_message("secret", "Trade complete.")
    a.ui_error_message(50, "You can't do that right now.")
    assert a.trade_ledger() == []
    a.ui_info_message(251, "Handel abgeschlossen.")
    assert a.trade_ledger() == [_row()]
    assert "__secret__" not in a.saved_variables_text()


def test_a_cancelled_250_writes_nothing_and_does_not_leak_into_the_next_trade():
    """[RED] UI_INFO_MESSAGE(250, 'Trade canceled.') discards the snapshot, even a fully accepted
    one; a later 251 with no new window books nothing; a healthy trade lands alone."""
    a = _boot()
    _open(a)
    _empty_and_close(a)
    a.ui_info_message(250, "Trade canceled.")
    a.ui_info_message(251)
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    _then_a_healthy_trade_lands_alone(a)


def test_a_refused_276_writes_nothing_even_with_both_sides_offering_gold():
    """[RED] The measured refusal (our 500 copper and their 1, UI_ERROR_MESSAGE 276, no 251)
    books nothing; a stray later 251 books nothing; a healthy trade lands alone."""
    a = _boot()
    _open(a, ours=None, theirs={1: (3530, 7)}, ours_copper=500, theirs_copper=1)
    _empty_and_close(a)
    a.ui_error_message(276, "Gold may only be offered by one trader.")
    a.ui_info_message(251)
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    _then_a_healthy_trade_lands_alone(a)


def test_a_window_closed_without_251_never_commits_and_a_new_trade_show_discards_it():
    """[RED] No 251 means no row, however complete the snapshot; a different trade opened after
    it books only its own partner and legs (the stale snapshot never leaks)."""
    a = _boot()
    _open(a)
    a.set_time(T0 + 60)
    _empty_and_close(a)
    a.flush_timers()
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    a.set_trade_partner("Player-4619-0000BBBB", "Thrall")
    a.set_time(T0 + 100)
    a.trade_show()
    _sides(a, None, {1: (5115, 1)})
    a.trade_event("TRADE_UPDATE")
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 110)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [{"ts": T0 + 110, "partner": "Thrall",
                                 "partnerGuid": "Player-4619-0000BBBB",
                                 "items": [{"side": "in", "itemId": 5115, "qty": 1}]}]


def test_a_new_trade_show_discards_an_open_snapshot_before_any_close():
    """[RED] A second TRADE_SHOW with no close between (the first window never ended): the first
    window's legs and copper never reach the row."""
    a = _boot()
    _open(a, ours={1: (5997, 8)}, theirs={1: (5115, 1)}, ours_copper=99)
    a.trade_show()
    _sides(a, None, {2: (2589, 4)})
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    row = _first(a)
    assert row["items"] == [{"side": "in", "itemId": 2589, "qty": 4}]
    assert "moneyOut" not in row


def test_logout_discards_an_unfinished_snapshot():
    """[RED] PLAYER_LOGOUT drops a snapshot: a later 251 books nothing."""
    a = _boot()
    _open(a)
    _empty_and_close(a)
    a.logout()
    a.ui_info_message(251)
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    _then_a_healthy_trade_lands_alone(a)


def test_the_commit_window_after_the_last_close_is_ten_seconds():
    """[RED] A 251 at close+0 and close+10 commits; at close+11 writes nothing and a later 251
    with no new window writes nothing either (the stale snapshot was discarded)."""
    rows = {}
    for delay in (0, 10, 11):
        a = _boot()
        _open(a)
        a.set_time(T0 + 20)
        _empty_and_close(a)
        a.set_time(T0 + 20 + delay)
        a.ui_info_message(251)
        rows[delay] = a.trade_ledger()
        if delay == 11:
            a.set_time(T0 + 40)
            a.ui_info_message(251)
            assert a.trade_ledger() == []
    assert rows[0] == [_row(ts=T0 + 20)] and rows[10] == [_row(ts=T0 + 30)]
    assert rows[11] == []


def test_a_251_with_no_trade_window_seen_writes_nothing():
    """[RED] A stray 251 (a /reload with the window open, or no TRADE_SHOW), and trade events
    with no TRADE_SHOW, book no row and never fabricate an empty one."""
    a = _boot()
    a.ui_info_message(251)
    _sides(a, OURS, THEIRS, theirs_copper=3)
    for event in FIVE:
        a.trade_event(event, 1)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    _then_a_healthy_trade_lands_alone(a)


# -- 13-17: partner identity ---------------------------------------------------------------------

def test_partner_identity_is_read_at_trade_show_and_survives_the_unit_going_nil():
    """[RED] The GUID and name are read once at TRADE_SHOW: the NPC unit is nil by the 251
    (measured), and a different unit staged afterwards does not relabel the row."""
    a = _boot()
    _trade(a)                                          # _empty_and_close nils the unit
    assert a.trade_ledger() == [_row()]
    b = _boot()
    _open(b)
    b.set_trade_partner("Player-4619-DEADBEEF", "Mallory")
    b.set_time(T0 + 18)
    _empty_and_close(b)
    b.ui_info_message(251)
    assert b.trade_ledger() == [_row()]


def test_a_unit_unreadable_at_the_show_is_not_reread_later():
    """[RED] A nil NPC unit at TRADE_SHOW gives a row with both identity keys ABSENT even when the
    unit is staged by the 251."""
    a = _boot()
    a.set_trade_partner(None)
    a.trade_show()
    _sides(a, OURS, THEIRS)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_trade_partner(G, "Jaina")
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [{"ts": T0 + 18, "items": _row()["items"]}]


def test_only_a_player_guid_string_is_stored_and_the_trade_is_kept_without_one():
    """[RED] A nil, secret, number, empty, Creature- or truncated GUID gives a row with the
    partnerGuid key ABSENT (never 0, '' or the sentinel); the trade itself is real and the name
    is still stored."""
    for guid in (None, "secret", 12345, "", "Creature-0-4621-2991-81990-271465-00003012FF",
                 "GameObject-0-4621-2991-81990-1618-000030B545", "player-4619-0A1B2C3D",
                 "Pet-0-4621-2991-81990-1-0000000001"):
        a = _boot()
        _trade(a, guid=guid, name="Jaina")
        expected = _row()
        expected.pop("partnerGuid")
        assert a.trade_ledger() == [expected], guid
        assert "__secret__" not in a.saved_variables_text(), guid


def test_the_partner_name_keeps_a_surname_through_the_full_name_accessor():
    """[RED] D5 / 0342: `GetUnitName("NPC", false)` is the read, so a surname is kept (the first
    return of UnitName alone would store 'Jaina'); the realm flag is the client's false; a
    non-ASCII name is stored verbatim; identity stays the GUID."""
    a = _boot()
    a.set_trade_partner(G, "Jaina", "Proudmoore")
    a.trade_show()
    _sides(a, OURS, THEIRS)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert _first(a)["partner"] == "Jaina Proudmoore"
    assert ("NPC", False) in a.get_unit_name_calls()
    assert ("NPC", True) not in a.get_unit_name_calls()
    b = _boot()
    _trade(b, name="Ârthas")
    assert _first(b)["partner"] == "Ârthas"


def test_an_unreadable_partner_name_is_omitted_and_the_row_kept():
    """[RED] A secret or empty name stores no partner key (never '' or the sentinel); the GUID
    and the trade are still stored."""
    a = _boot()
    a.set_trade_partner(G, None, name_secret=True)
    a.trade_show()
    _sides(a, OURS, THEIRS)
    a.trade_event("TRADE_ACCEPT_UPDATE", 1, 0)
    a.set_time(T0 + 18)
    _empty_and_close(a)
    a.ui_info_message(251)
    expected = _row()
    expected.pop("partner")
    assert a.trade_ledger() == [expected]
    assert "__secret__" not in a.saved_variables_text()
    b = _boot()
    _trade(b, name="")
    expected = _row()
    expected.pop("partner")
    assert b.trade_ledger() == [expected]


# -- 18-20: degraded reads -------------------------------------------------------------------------

def test_unreadable_item_ids_drop_the_leg_and_quantities_floor_at_one():
    """[RED] A secret or non-numeric item id drops THAT leg only; a secret, zero or negative
    quantity floors to 1 as in the other ledgers; nothing secret is stored."""
    a = _boot()
    _trade(a, ours={1: (5997, 8), 2: ("secret", 1), 3: ("abc", 1), 4: (2589, "secret"),
                    5: (2590, 0), 6: (2591, -4)},
           theirs={1: ("secret", 1), 2: (5115, 2)})
    assert _first(a)["items"] == [
        {"side": "out", "itemId": 5997, "qty": 8}, {"side": "out", "itemId": 2589, "qty": 1},
        {"side": "out", "itemId": 2590, "qty": 1}, {"side": "out", "itemId": 2591, "qty": 1},
        {"side": "in", "itemId": 5115, "qty": 2}]
    assert "__secret__" not in a.saved_variables_text()


def test_copper_that_is_secret_nonpositive_or_not_a_number_is_omitted():
    """[RED] A secret, zero, negative or string copper stores no money key; the legs still land."""
    for bad in ("secret", 0, -5, "abc"):
        a = _boot()
        _trade(a, ours_copper=bad, theirs_copper=bad)
        row = _first(a)
        assert "moneyOut" not in row and "moneyIn" not in row, bad
        assert row["items"] == _row()["items"], bad
        assert "__secret__" not in a.saved_variables_text(), bad


def test_raising_accessors_never_propagate_and_write_nothing():
    """[GUARD] Every trade accessor raising on both sides, at every trade event, never raises out
    of a handler and books no row; one raising side never raises either."""
    a = _boot()
    a.trade_show()
    a.set_trade_side("player", OURS, 5, raises=True)
    a.set_trade_side("target", THEIRS, 5, raises=True)
    for event in FIVE:
        a.trade_event(event, 1)
    _empty_and_close(a)
    a.ui_info_message(251)
    assert a.trade_ledger() == [] and "tradeLedger" not in a.char()
    b = _boot()
    b.trade_show()
    b.set_trade_side("player", OURS, 0, raises=True)
    b.set_trade_side("target", THEIRS)
    for event in FIVE:
        b.trade_event(event, 1)                        # must not raise
    _empty_and_close(b)
    b.ui_info_message(251)                             # must not raise


# -- 21-24: the ring, lifecycle, ordering -----------------------------------------------------------

def test_two_trades_are_two_rows_in_order_each_with_its_own_partner_and_legs():
    """[RED] Consecutive windows are independent, including a trade opened on the same second as
    the previous 251, and two trades in one second with one partner are two rows."""
    a = _boot()
    _trade(a, ts=T0 + 10, ours={1: (1, 1)}, theirs=None, guid="Player-4619-00000001", name="Ann")
    _trade(a, ts=T0 + 10, ours={1: (2, 2)}, theirs=None, guid="Player-4619-00000001", name="Ann")
    _trade(a, ts=T0 + 2000, ours=None, theirs={1: (3, 3)}, guid="Player-4619-00000002", name="Bo")
    rows = a.trade_ledger()
    assert [(r["ts"], r["partnerGuid"]) for r in rows] == [
        (T0 + 10, "Player-4619-00000001"), (T0 + 10, "Player-4619-00000001"),
        (T0 + 2000, "Player-4619-00000002")]
    assert [r["items"] for r in rows] == [[{"side": "out", "itemId": 1, "qty": 1}],
                                           [{"side": "out", "itemId": 2, "qty": 2}],
                                           [{"side": "in", "itemId": 3, "qty": 3}]]


def test_ring_is_capped_at_500_and_evicts_the_oldest_first():
    """[RED] TRADE_LEDGER_CAP = 500, FIFO: 501 trades leave 500 rows, the first evicted."""
    a = _boot()
    for i in range(1, 502):
        _trade(a, ts=T0 + 10 * i, ours=None, theirs=None, theirs_copper=i)
    rows = a.trade_ledger()
    assert len(rows) == 500
    assert rows[0]["moneyIn"] == 2 and rows[-1]["moneyIn"] == 501


def test_reload_drops_a_pending_trade_keeps_rows_and_installs_one_listener_set():
    """[RED] After Addon.reload() earlier rows persist, an unfinished snapshot is gone (a 251
    books nothing) and a healthy trade writes exactly ONE row (no doubled listener)."""
    a = _boot()
    _trade(a, ts=T0 + 10)
    _open(a)
    _empty_and_close(a)
    a.reload()
    a.ui_info_message(251)
    assert a.trade_ledger() == [_row(ts=T0 + 10)]
    _trade(a, ts=T0 + 2000)
    assert a.trade_ledger() == [_row(ts=T0 + 10), _row(ts=T0 + 2000)]




# -- 27-30: files, capability report, version, guards ---------------------------------------------------

def test_toc_lists_the_trade_ledger_after_the_other_ledgers_and_the_default_boot_runs_it():
    """[RED] One file per ledger, toc-listed AFTER Ironledger_Capture.lua and RepairLedger.lua,
    starting with the private-namespace line; the default boot executes the toc's list and the
    ledger works."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "TradeLedger.lua" in toc
    assert toc.index("TradeLedger.lua") > toc.index("RepairLedger.lua") \
        > toc.index("Ironledger_Capture.lua")
    text = (LUA_DIR / "TradeLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _trade(a)
    assert len(a.trade_ledger()) == 1


def test_forever_profile_knows_the_trade_api_and_a_missing_required_one_is_reported():
    """[RED] The measured accessors are in the Forever profile; a client lacking a REQUIRED event
    or accessor reports `tradeLedger` unavailable (ADR 0353) without bricking the addon, and the
    default boot registers the events."""
    profile = load_client_profile("forever")
    assert set(TRADE_API) <= set(profile["api"])
    a = _boot()
    a.login()
    assert a.is_registered("TRADE_SHOW") and a.is_registered("UI_INFO_MESSAGE")
    _refresh(a)
    assert "tradeLedger" not in (a.unavailable() or {})

    for event in ("TRADE_SHOW", "UI_INFO_MESSAGE"):
        b = _boot(absent_events=(event,))
        _refresh(b)
        assert b.db().get("chars"), "an unknown event must not brick the addon"
        assert "tradeLedger" in (b.unavailable() or {}), event
    for accessor in TRADE_API:
        c = _boot(absent_api=(accessor,))
        _refresh(c)
        assert "tradeLedger" in (c.unavailable() or {}), accessor
        assert c.trade_ledger() == []


def test_schema_version_is_bumped_and_written():
    """[RED] SCHEMA_VERSION moves past the 86 at HEAD when this spec was written and is
    the version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 87
    assert a.db().get("v") == SCHEMA_VERSION


def test_guard_money_history_is_unchanged_by_the_trade_listeners():
    """[GUARD] The ledger adds listeners only: PLAYER_MONEY 31 ms after the trade still records
    the balance in the existing money history."""
    a = _boot()
    a.set_money(7603)
    _trade(a, ours=None, theirs=None, theirs_copper=1)
    a.set_money(7604)
    a.player_money()
    a.flush_timers()
    money = a.char().get("money")
    last = money[max(money)] if isinstance(money, dict) else money[-1]
    assert last["copper"] == 7604
