"""ADR 0391 D7 -- a single-item repair is a repair row, and every repair row names its kind
(red phase, ADR 0139). Lua addon side: `RepairLedger.lua`.

Measured (forever_beta_1.60.1.70338_durability.json `single_repair`): at a merchant,
`GetRepairAllCost()` read 693; repairing one item (wrists, slot 9, 8/16 to 16/16) charged 24
copper (PLAYER_MONEY 6068 to 6044, in the SAME frame as the durability update, the money event
first) and `GetRepairAllCost()` fell 693 to 669. Away from a merchant `GetRepairAllCost()` reads 0.

Binding rulings (R10, R11):
  * while a merchant is open, the baseline is the first SETTLED read after MERCHANT_SHOW with
    canRepair true; a reading taken with no merchant open is never a baseline.
  * a settled read whose cost fell below the baseline, paired with a PLAYER_MONEY fall within the
    repair ledger's existing commit window (10 s) on EITHER side, books ONE row: copper = the cost
    fall, kind = 'item', ts = the PLAYER_MONEY time, npcId as the ledger already resolves it.
  * several items repaired between two settles book one row with the total fall; the baseline
    re-bases after each booked row; MERCHANT_CLOSED clears it; a pending RepairAllItems record
    suppresses item booking (that row books as kind = 'all').
  * a repair-all row carries kind = 'all' from the bump on.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay green.
Lens origin in brackets (L1 contract, L2 adversarial, L3 stateful).
"""
from __future__ import annotations

from tests.kill_event_support import boot as boot_forever

T0 = 1790000000
NPC = 271465
GUID = "Creature-0-4621-2991-81990-271465-00003012FF"
EVENT = "UPDATE_INVENTORY_DURABILITY"
BALANCE = 6068
TOTAL = 693

# The worn state at the merchant (the measured 126/271 loadout) and each item's repairCost.
WORN = {5: (27, 55), 6: (9, 20), 7: (18, 40), 8: (12, 25), 9: (8, 16), 10: (8, 20),
        16: (22, 50), 18: (22, 45)}
COSTS = {5: 112, 6: 41, 7: 66, 8: 52, 9: 24, 10: 48, 16: 112, 18: 92}


# -- helpers ---------------------------------------------------------------------------

def _settle(a, t):
    a.set_time(t)
    a.fire(EVENT)
    a.flush_timers()


def _boot(*, open_merchant=True, baseline=True):
    """Forever, the measured balance and merchant: at the merchant with the
    first settled read taken (the baseline) at T0."""
    a = boot_forever()
    a.set_time(T0)
    a.set_money(BALANCE)
    a.set_npc_guid(GUID)
    a.set_repair_cost(TOTAL)
    a.set_worn_durabilities(WORN, costs=COSTS)
    if open_merchant:
        a.merchant_show()
        if baseline:
            _settle(a, T0)
    return a


def _repair_wrists(a, *, cost=TOTAL - 24, money=BALANCE - 24):
    """The wrists are repaired: the item is at full, its repairCost 0, the merchant's quote fell."""
    a.set_worn_durability(9, 16, 16, cost=0)
    a.set_repair_cost(cost)
    return money


def _money_then_settle(a, money, t_money=T0 + 3, t_settle=T0 + 4):
    """The measured order: PLAYER_MONEY first, the settled read after it."""
    a.set_time(t_money)
    a.set_money(money)
    a.player_money()
    _settle(a, t_settle)


def _settle_then_money(a, money, t_settle=T0 + 2, t_money=T0 + 3):
    """The ADR's order: the settled read sees the cost fall, then PLAYER_MONEY."""
    _settle(a, t_settle)
    a.set_time(t_money)
    a.set_money(money)
    a.player_money()


ITEM_ROW = {"ts": T0 + 3, "copper": 24, "npcId": NPC, "kind": "item"}


# -- the single-item row (D7 / R10) --------------------------------------------------------

def test_the_measured_order_books_one_item_row_with_the_cost_fall():
    """[RED] L1/L3: PLAYER_MONEY then the settled read; one row {ts = the money time,
    copper = the 24 copper cost fall, npcId, kind = 'item'}."""
    a = _boot()
    money = _repair_wrists(a)
    _money_then_settle(a, money)
    assert a.repair_ledger() == [ITEM_ROW]


def test_the_adr_order_settle_then_money_books_the_same_row():
    """[RED] L3 R10: order-agnostic; nothing is booked before the money event."""
    a = _boot()
    money = _repair_wrists(a)
    _settle(a, T0 + 2)
    assert a.repair_ledger() == []
    _settle_then_money(a, money)
    assert a.repair_ledger() == [ITEM_ROW]


def test_the_row_copper_is_the_cost_fall_not_the_money_fall():
    """[RED] L1/L2/L3: a purchase in the same window moves the balance by more (24 + 100); the
    row is still 24 copper, kind 'item'."""
    a = _boot()
    money = _repair_wrists(a, money=BALANCE - 24 - 100)
    _money_then_settle(a, money)
    rows = a.repair_ledger()
    assert [(r["copper"], r.get("kind")) for r in rows] == [(24, "item")]


def test_a_settle_nine_seconds_after_the_money_fall_still_books():
    """[RED] R10: the commit window applies on either side of PLAYER_MONEY (10 s)."""
    a = _boot()
    money = _repair_wrists(a)
    _money_then_settle(a, money, t_money=T0 + 3, t_settle=T0 + 12)
    assert a.repair_ledger() == [ITEM_ROW]


def test_a_settle_twelve_seconds_after_the_money_fall_books_nothing():
    """[GUARD] L2/L3: outside the window the money fall and the cost fall are unrelated."""
    a = _boot()
    money = _repair_wrists(a)
    _money_then_settle(a, money, t_money=T0 + 3, t_settle=T0 + 15)
    assert a.repair_ledger() == []


def test_a_money_fall_eleven_seconds_after_the_settle_books_nothing():
    """[GUARD] L3: the cost fall settled at T0 + 2; the money fall at T0 + 13 is outside."""
    a = _boot()
    money = _repair_wrists(a)
    _settle_then_money(a, money, t_settle=T0 + 2, t_money=T0 + 13)
    assert a.repair_ledger() == []


def test_several_items_between_two_settles_book_one_row_with_the_total_fall():
    """[RED] R10: wrists (24) and waist-side item 6 (41) repaired before one settle; one row of 65."""
    a = _boot()
    a.set_worn_durability(9, 16, 16, cost=0)
    a.set_worn_durability(6, 20, 20, cost=0)
    a.set_repair_cost(TOTAL - 65)
    _money_then_settle(a, BALANCE - 65)
    rows = a.repair_ledger()
    assert [(r["copper"], r.get("kind")) for r in rows] == [(65, "item")]


def test_two_repairs_in_one_visit_book_two_rows_and_the_baseline_re_bases():
    """[RED] L2/L3 R10: 24 then 41 (not 24 then 65), and repeated durability events with an
    unchanged quote book nothing more."""
    a = _boot()
    money = _repair_wrists(a)
    _money_then_settle(a, money)
    for i in range(5):
        _settle(a, T0 + 10 + i)
    a.set_worn_durability(6, 20, 20, cost=0)
    a.set_repair_cost(TOTAL - 24 - 41)
    _money_then_settle(a, money - 41, t_money=T0 + 30, t_settle=T0 + 31)
    rows = a.repair_ledger()
    assert [(r["ts"], r["copper"], r.get("kind")) for r in rows] == [
        (T0 + 3, 24, "item"), (T0 + 30, 41, "item")]


# -- when no row is booked -----------------------------------------------------------------

def test_no_item_row_without_an_open_merchant():
    """[GUARD] L1/L2/L3: a repair by spell or any other route away from a merchant (the quote
    reads 0) books nothing."""
    a = _boot(open_merchant=False)
    a.set_repair_cost(0, can_repair=False)
    _settle(a, T0 + 1)
    a.set_worn_durability(9, 16, 16, cost=0)
    _money_then_settle(a, BALANCE - 24)
    assert a.repair_ledger() == []


def test_a_quote_read_away_from_the_merchant_is_never_a_baseline():
    """[GUARD] L3: 0 away from the merchant, then 693 at it, is a rise, not a fall; a money fall
    afterwards (a purchase) books nothing."""
    a = _boot(open_merchant=False)
    a.set_repair_cost(0, can_repair=False)
    _settle(a, T0 + 1)
    a.set_repair_cost(TOTAL)
    a.merchant_show()
    _settle(a, T0 + 2)
    a.set_time(T0 + 3)
    a.set_money(BALANCE - 500)
    a.player_money()
    _settle(a, T0 + 4)
    assert a.repair_ledger() == []


def test_closing_the_merchant_clears_the_baseline():
    """[GUARD] L3 R10: after MERCHANT_CLOSED a repair by another route (the quote reads 0
    away, durability rises) and a money fall book nothing; reopening starts a new baseline."""
    a = _boot()
    a.merchant_closed()
    a.set_repair_cost(0, can_repair=False)
    a.set_worn_durability(9, 16, 16, cost=0)
    _money_then_settle(a, BALANCE - 24)
    assert a.repair_ledger() == []
    a.set_repair_cost(TOTAL - 24)
    a.merchant_show()
    _settle(a, T0 + 20)
    a.set_time(T0 + 21)
    a.set_money(BALANCE - 24 - 300)
    a.player_money()
    _settle(a, T0 + 22)
    assert a.repair_ledger() == []


def test_a_vendor_purchase_moves_the_money_but_not_the_repair_quote():
    """[GUARD] L1/L2/L3: buying from the merchant is not a repair (0080 Part B)."""
    a = _boot()
    a.set_time(T0 + 3)
    a.set_money(BALANCE - 500)
    a.player_money()
    _settle(a, T0 + 4)
    assert a.repair_ledger() == []


def test_a_cost_fall_without_a_money_fall_books_nothing():
    """[GUARD] L1/L2/L3: a damaged carried item leaves the bags (the quote falls), no gold moves."""
    a = _boot()
    a.set_repair_cost(TOTAL - 93)
    _settle(a, T0 + 2)
    a.set_time(T0 + 20)
    a.player_money()                              # the balance did not move
    _settle(a, T0 + 21)
    assert a.repair_ledger() == []


def test_an_unreadable_quote_or_balance_writes_no_row_and_the_snapshot_still_lands():
    """[RED] L2: the quote raising (or secret) books nothing and breaks nothing; the durability
    snapshot is written regardless."""
    for quote in ({"raises": True}, {"cost": "secret"}):
        a = _boot()
        a.set_worn_durability(9, 16, 16, cost=0)
        a.set_repair_cost(quote.get("cost"), raises=bool(quote.get("raises")))
        _money_then_settle(a, BALANCE - 24)
        assert a.repair_ledger() == []
        assert a.durability() is not None, "no [\"durability\"] section was written"
        assert a.error_handler_calls() == []


# -- the repair-all path (kind = 'all') -------------------------------------------------------

def test_a_repair_all_row_carries_kind_all():
    """[RED] L1/L3 R11: the measured repair-all sequence; the row gains kind = 'all' and keeps
    the hook time, the hook cost and the npc id."""
    a = _boot()
    a.set_time(T0 + 1)
    a.set_money(BALANCE)
    a.set_repair_cost(TOTAL)
    a.repair_all_items()
    for _ in range(5):
        a.fire(EVENT)
    a.set_time(T0 + 2)
    a.set_money(BALANCE - TOTAL)
    a.player_money()
    assert a.repair_ledger() == [{"ts": T0 + 1, "copper": TOTAL, "npcId": NPC, "kind": "all"}]


def test_a_pending_repair_all_suppresses_the_item_row():
    """[RED] L1/L2/L3 R10: after RepairAllItems the quote falls to 0 and the settle sees it; only
    the repair-all row books (kind 'all', 693), no second 'item' row."""
    a = _boot()
    a.set_time(T0 + 1)
    a.repair_all_items()
    a.set_worn_durabilities({s: (m, m) for s, (c, m) in WORN.items()},
                            costs={s: 0 for s in WORN})
    a.set_repair_cost(0)
    for _ in range(5):
        a.fire(EVENT)
    a.flush_timers()
    a.set_time(T0 + 2)
    a.set_money(BALANCE - TOTAL)
    a.player_money()
    a.flush_timers()
    rows = a.repair_ledger()
    assert [(r["copper"], r.get("kind")) for r in rows] == [(TOTAL, "all")]
