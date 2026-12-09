"""Host-side specs for ADR 0404 D5, D6 and D7: one balance reader, one balance-rise queue, one
shared carried-count walk and one window constant.

RED phase (red-phase agent, ADR 0139), authoring the ratified plan. Specs drive the **real,
unmodified** addon through the mock WoW client; the static guards read the addon sources named by
the ``.toc`` ("no inline copy remains" is a hard ADR sentence only a source scan can pin).

Ratified interface (plan, binding), all on the addon namespace ``ns`` (reached in specs as
``a._ns``):
  * ``ns.readBalance()``: the pcall'd, cleaned ``GetMoney()`` as an integer, ``nil`` when
    ``GetMoney`` is absent, raises, answers the secret sentinel or a non-number; ``0`` for a zero
    balance; NOT ledger-gated.
  * ``ns.walkCarried(visit)``: the 0352 walk moved unchanged: ``visit(itemId, count)`` once per
    occupied carried slot in bag-then-slot order, nothing when the container accessors are absent.
  * ``ns.LEDGER_WINDOW_SEC = 10``: VendorLedger's ``VENDOR_COMMIT_WINDOW_SEC`` is gone and reads
    it; Trainer, Repair and Auction keep their own constants.
  * ``ns.newBalanceQueue()`` returns an independent queue ``q`` with ``q:push(amount, book)``
    (``amount`` signed; an element is ``{ts = time(), amount = amount}``; pushing onto an EMPTY
    queue reads the baseline through ``ns.readBalance``), ``q:onPlayerMoney()`` (change = balance
    minus baseline; the baseline is refreshed when readable; elements older than the window are
    dropped; then the OLDEST element whose amount equals the change is removed and
    ``book(element)`` called, at most one per event; a zero change books nothing; an unreadable
    balance at either end books nothing) and ``q:clear()``.

Tag legend: **[RED]** fails today because the interface is missing. **[GUARD]** passes today and
must stay green after the refactor.
"""
from __future__ import annotations

import re

from tests.addons.capture.test_vendor_ledger import T0, _boot as _vendor_boot, _buy, _ledger as _vledger, _move
from tests.wow_addon_harness import addon_dir, addon_files_from_toc, load_addon

LUA_DIR = addon_dir()
LEDGER_FILES = ("VendorLedger.lua", "AuctionLedger.lua", "TrainerLedger.lua", "RepairLedger.lua")


def _src(name: str) -> str:
    return (LUA_DIR / name).read_text(encoding="utf-8")


def _int(v):
    return None if v is None else int(v)


# -- D5: the one balance reader ---------------------------------------------------------------------

def test_ns_readBalance_contract():
    """[RED] D5: ``ns.readBalance`` returns the cleaned copper (``0`` for a zero balance, never
    nil), and is ``nil`` for the secret
    sentinel and when ``GetMoney`` raises."""
    a = load_addon()
    a.set_money(4321)
    assert _int(a._ns.readBalance()) == 4321
    a.set_money(0)
    assert _int(a._ns.readBalance()) == 0
    a.set_money(123456)
    a.set_money_secret(True)
    assert a._ns.readBalance() is None
    a.set_money_secret(False)
    assert _int(a._ns.readBalance()) == 123456

    b = load_addon()
    b.break_accessor("GetMoney", "boom")
    assert b._ns.readBalance() is None


def test_balance_queue_unit_via_ns_signed_amounts_zero_change_and_clear():
    """[RED] D5/R4: the helper directly. The baseline is read when an element is pushed onto an
    empty queue; a signed amount books on the equal fall or rise; a change matching nothing books
    nothing and keeps the element; the window drops an element older than 10 s before any
    booking; a zero change books nothing; an unreadable balance books nothing and does not
    destroy the pending element; ``clear`` empties the queue; instances are independent."""
    a = load_addon()
    a.set_time(T0)
    a.set_money(1000)
    booked = []

    def book(element):
        booked.append(int(element.amount))

    q = a._ns.newBalanceQueue()
    el = q.push(q, -200, book)
    assert int(el.amount) == -200 and int(el.ts) == T0
    a.set_money(800)
    q.onPlayerMoney(q)
    assert booked == [-200]
    q.onPlayerMoney(q)
    assert booked == [-200]

    q.push(q, 50, book)                       # baseline 800
    a.set_money(851)
    q.onPlayerMoney(q)                        # +51 matches nothing, baseline refreshed to 851
    assert booked == [-200]
    a.set_time(T0 + 11)
    a.set_money(901)
    q.onPlayerMoney(q)                        # +50, but the element is 11 s old: dropped
    assert booked == [-200]

    q.push(q, 0, book)
    q.onPlayerMoney(q)                        # a zero change books nothing
    assert booked == [-200]

    q.clear(q)
    q.push(q, 100, book)
    a.set_money_secret(True)
    q.onPlayerMoney(q)
    assert booked == [-200]
    a.set_money_secret(False)
    a.set_money(1001)
    q.onPlayerMoney(q)                        # the readable +100 books the still-pending element
    assert booked == [-200, 100]

    q.push(q, 10, book)
    q.clear(q)
    a.set_money(1011)
    q.onPlayerMoney(q)
    assert booked == [-200, 100]

    q1, q2 = a._ns.newBalanceQueue(), a._ns.newBalanceQueue()
    got = []
    q1.push(q1, 5, lambda e: got.append("q1"))
    q2.push(q2, 5, lambda e: got.append("q2"))
    a.set_money(1016)
    q1.onPlayerMoney(q1)
    q2.onPlayerMoney(q2)
    assert got == ["q1", "q2"]


# -- D5/D7: no inline copy remains -------------------------------------------------------------------

def test_shared_window_constant_and_no_inline_readBalance_or_queue_copies_remain():
    """[RED] D5/D7: ``ns.LEDGER_WINDOW_SEC`` is 10; VendorLedger no longer owns
    ``VENDOR_COMMIT_WINDOW_SEC``; none of the four ledger files defines its own ``readBalance`` or
    calls ``GetMoney`` itself, each reads ``readBalance``; ``ns.readBalance`` and
    ``ns.newBalanceQueue`` are each defined exactly once across the addon."""
    a = load_addon()
    assert int(a._ns.LEDGER_WINDOW_SEC) == 10
    assert "VENDOR_COMMIT_WINDOW_SEC" not in _src("VendorLedger.lua")
    for name in LEDGER_FILES:
        text = _src(name)
        assert not re.search(r"local\s+function\s+readBalance", text), name
        assert "GetMoney" not in text, name
        assert "readBalance" in text, name
    sources = [p.read_text(encoding="utf-8") for p in addon_files_from_toc()]
    assert sum(len(re.findall(r"ns\.readBalance\s*=", t)) for t in sources) == 1
    assert sum(len(re.findall(r"ns\.newBalanceQueue\s*=", t)) for t in sources) == 1
    assert sum(len(re.findall(r"function\s+ns\.newBalanceQueue", t)) for t in sources) <= 1
    assert not any(re.search(r"local\s+function\s+walkCarried", t) for t in sources)


# -- the refactor keeps behaviour, the queues stay independent ---------------------------------------

def test_vendor_queue_refactor_is_behaviour_identical_and_queues_are_independent():
    """[RED] D5: VendorLedger and the mail cash leg each own a queue. A pending vendor purchase
    (a fall of 25) and a pending cash receipt (a rise of 300): the fall books the purchase and
    NOT the receipt, the rise books the receipt and NOT a vendor row; a +25 rise never books the
    purchase; the vendor window stays 10 s inclusive, 11 s dropped. The receipt is not written
    at the hook."""
    a = _vendor_boot(present_api=("GetInboxInvoiceInfo",))
    a.set_inbox([{"sender": "Auction House", "subject": "paid", "money": 300, "items": []}])
    a.take_inbox_money(1)
    assert a.mail_money() == []
    _buy(a, at=T0)
    _move(a, -25, at=T0 + 1)
    assert len(_vledger(a)) == 1
    assert a.mail_money() == []
    _move(a, +300, at=T0 + 2)
    assert [e["money"] for e in a.mail_money()] == [300]
    assert len(_vledger(a)) == 1

    b = _vendor_boot(present_api=("GetInboxInvoiceInfo",))
    b.set_inbox([{"sender": "Auction House", "subject": "paid", "money": 25, "items": []}])
    b.take_inbox_money(1)
    _buy(b, at=T0)
    _move(b, +25, at=T0 + 1)
    assert _vledger(b) == []
    assert [e["money"] for e in b.mail_money()] == [25]

    c = _vendor_boot()
    _buy(c, at=T0)
    _move(c, -25, at=T0 + 10)
    assert len(_vledger(c)) == 1
    d = _vendor_boot()
    _buy(d, at=T0)
    _move(d, -25, at=T0 + 11)
    assert _vledger(d) == []


# -- D6: the shared carried walk -----------------------------------------------------------------------

def test_ns_walkCarried_contract_and_consumables_still_work():
    """[RED] D6: the walk is a namespace helper with its 0352 semantics: ``visit(itemId, count)``
    once per occupied carried slot in bag-then-slot order, nothing when the container accessors
    are absent, and no addon file defines a second copy. A consumable delivered by mail records no
    use (the consumable ledger and the mail commit share BAG_UPDATE_DELAYED) and the mail row still
    commits."""
    a = load_addon()
    a.set_bag_item(0, 1, 774, 5)
    a.set_bag_item(0, 2, 774, 3)
    a.set_bag_item(1, 1, 2770, 8)
    seen = []
    a._ns.walkCarried(lambda i, n: seen.append((int(i), int(n))))
    assert seen == [(774, 5), (774, 3), (2770, 8)]

    b = load_addon(client="forever", absent_api=("C_Container",))
    seen = []
    b._ns.walkCarried(lambda i, n: seen.append((int(i), int(n))))
    assert seen == []

    c = load_addon()
    c.stock_consumable(118, 439, item_name="Minor Healing Potion", stack=2)
    c.set_time(1000)
    c.set_inbox([{"sender": "Alt", "subject": "s",
                  "items": [{"item_id": 118, "name": "Minor Healing Potion", "qty": 1}]}])
    c.take_inbox_item(1, 1)
    c.set_bag_count(0, 1, 3)
    c.bag_update()
    assert c.consumables() == []
    assert [e["itemId"] for e in c.mail_received()] == [118]
