"""Host-side specs for ADR 0404, the item leg: a mail item collection is confirmed by what it
delivered (the carried-bag count), never by the inbox cache.

RED phase (red-phase agent, ADR 0139), authoring the ratified plan. Replaces
``tests/test_addon_mail_collection_confirm_0399.py`` (slot-keyed confirmation, superseded).
These drive the **real, unmodified** addon through the mock WoW client
(``wow_addon_harness``) and assert on the emitted ``Ironledger_CaptureDB``.

What ADR 0404 (D1, D2, D6, D7, rulings R1 to R3) pins on the item leg:
  * D1: the ``TakeInboxItem`` / ``AutoLootMailItem`` post-hooks ARM a pending entry (the row, the
    header fields and the invoice read at the hook). It is not keyed by slot. At
    ``BAG_UPDATE_DELAYED`` the rise of the item's carried count over its BASELINE (the count read
    when an entry was armed onto none pending), less what was already committed against that
    baseline, commits entries oldest first while their cumulative ``qty`` fits. The baseline is
    forgotten when the item's list empties.
  * D2: an entry older than the window is dropped unwritten BEFORE any commit;
    ``MAIL_FAILED(itemID)`` drops that item's entries; ``PLAYER_LOGOUT`` drops all;
    ``MAIL_CLOSED`` and ``MAIL_INBOX_UPDATE`` drop and commit NOTHING.
  * D6/D7: ``ns.walkCarried`` is shared; the window is 10 s inclusive (10 kept, 11 dropped).
  * R1 (operator): a hook arms NOTHING when it equals an entry that is pending, or was committed
    with a hook ``ts`` no more than the window before it. The comparison covers every row field
    but ``ts`` and ``wasRead``, the invoice, and the attachment slot number ``itemIndex``; the mail
    index is never compared (Open All re-indexes the inbox).
  * R2: commits follow ARMING order across items; within an item an entry that does not fit the
    rise stops the commit, it never skips to a younger one.
  * R3: an unreadable carried count confirms nothing.
  * D10: ``SCHEMA_VERSION`` 101.

Tag legend: **[RED]** fails today because the feature is missing (the commit still rides the inbox
slot, ``ns.walkCarried`` is nil, the version is 100). **[GUARD]** passes today and must stay green.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_auction_ledger import _boot
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

MAIL_RECEIVED_CAP = 1000

COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}
MALACHITE = {"item_id": 774, "name": "Malachite", "qty": 1}
BOAR = {"item_id": 769, "name": "Chunk of Boar Meat", "qty": 1}
MALLET = {"item_id": 15263, "name": "Royal Mallet of the Monkey", "qty": 1}
MALLET_SUBJ = "Auction won: Royal Mallet of the Monkey"
PBB = {"item_id": 2868, "name": "Patterned Bronze Bracers", "qty": 1}
PBB_SUBJ = "Auction won: Patterned Bronze Bracers"
PBB_INVOICE = ("buyer", "Patterned Bronze Bracers", "Sellername", 800, 800, 0, 0, 0, 0, 0, 1, False)
AH = "Alliance Auction House"
D_MAL = 29.99818229675293
T_MAL = 1791781273

DEFAULT_MAIL = {"sender": "Alt", "subject": "s", "items": [COPPER]}


def _ids(a):
    return [e["itemId"] for e in a.mail_received()]


def _stage(a, *mails):
    a.set_inbox([dict(m) for m in mails] if mails else [dict(DEFAULT_MAIL)])


def _mal_mail(**kw):
    return dict({"sender": AH, "subject": "Auction expired: Malachite", "items": [MALACHITE],
                 "days_left": D_MAL}, **kw)


# -- D1: the hook arms, a bag rise commits ---------------------------------------------------------

def test_hook_arms_only_and_a_bag_rise_commits_exact_row_once():
    """[RED] D1: nothing is written at the hook, at MAIL_INBOX_UPDATE (slot cleared) or at an
    unchanged bag event; the row lands exactly once when the carried count rises, stamped with
    the HOOK's ts although the rise arrives two seconds later, and a repeated bag event adds
    nothing."""
    a = load_addon()
    a.set_bag_item(0, 1, 774, 5)
    a.set_time(T_MAL)
    _stage(a, _mal_mail(was_read=False))
    a.take_inbox_item(1, 1)
    a.bag_update()
    a.inbox_clear_attachment(1, 1)
    a.fire("MAIL_INBOX_UPDATE")
    assert a.mail_received() == []
    a.set_time(T_MAL + 2)
    a.bag_add(774, 1, name="Malachite")
    a.bag_update()
    a.bag_update()
    assert a.mail_received() == [{
        "ts": T_MAL, "sender": AH, "itemId": 774, "name": "Malachite", "qty": 1,
        "subject": "Auction expired: Malachite", "daysLeft": D_MAL, "wasRead": False}]


def test_item_leg_bag_unchanged_inbox_update_never_commits():
    """[RED] D1/D2: with no carried-count rise neither an emptied inbox slot, nor any number of
    MAIL_INBOX_UPDATE events, nor a ``confirm_collected(bags=False)`` commits (0399 D2 is gone).
    Once the bags rise, exactly one row lands."""
    a = load_addon()
    a.set_time(1000)
    _stage(a)
    a.deliver_item(2770, 3, "Copper Ore")
    a.take_inbox_item(1, 1)
    a.inbox_clear_attachment(1, 1)
    for _ in range(3):
        a.fire("MAIL_INBOX_UPDATE")
    a.bag_update()
    assert a.mail_received() == []
    assert not a.char().get("mailReceived")

    b = load_addon()
    b.set_time(1000)
    _stage(b)
    b.take_inbox_item(1, 1)
    b.confirm_collected(bags=False)
    assert b.mail_received() == []

    a.deliver_item(2770, 8, "Copper Ore")
    assert a.mail_received() == [{"ts": 1000, "sender": "Alt", "itemId": 2770,
                                  "name": "Copper Ore", "qty": 8, "subject": "s",
                                  "daysLeft": 30.0}]


def test_open_all_retry_with_the_measured_2201_fixture_records_one_expiry():
    """[RED] The measured Cabbage Supreme 22:01 shape (issue #85): the Open All walk re-hooks the
    same Malachite mail one second later; only one Malachite arrives. One row (the first hook's
    ts), one callback. Order (a): the retry arrives while the entry is pending. Order (b): the
    retry arrives on the stale cache after the commit, inside the window: it arms nothing, so
    neither a later event nor an unrelated rise writes a second row."""
    a = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    a.register_mail_collected("cb")
    a.set_bag_item(0, 1, 774, 1)
    _stage(a, _mal_mail())
    a.set_time(T_MAL)
    a.take_inbox_item(1, 1)
    a.set_time(T_MAL + 1)
    a.take_inbox_item(1, 1)
    a.set_time(T_MAL + 2)
    a.bag_add(774, 1, name="Malachite")
    a.bag_update()
    assert a.mail_received() == [{
        "ts": T_MAL, "sender": AH, "itemId": 774, "name": "Malachite", "qty": 1,
        "subject": "Auction expired: Malachite", "daysLeft": D_MAL}]
    assert len(a.mail_collected_calls("cb")) == 1

    b = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    b.register_mail_collected("cb")
    b.set_bag_item(0, 1, 774, 1)
    _stage(b, _mal_mail())
    b.set_time(T_MAL)
    b.take_inbox_item(1, 1)
    b.set_time(T_MAL + 1)
    b.bag_add(774, 1, name="Malachite")
    b.bag_update()
    assert len(b.mail_received()) == 1
    b.take_inbox_item(1, 1)
    b.set_time(T_MAL + 12)
    b.bag_update()
    b.deliver_item(2770, 1, "Copper Ore")
    assert [(e["itemId"], e["ts"]) for e in b.mail_received()] == [(774, T_MAL)]
    assert len(b.mail_collected_calls("cb")) == 1


def test_open_all_batch_with_restarting_walk_writes_exactly_n_rows_not_n_plus_one():
    """[RED] The measured v100 06:24 to 06:28 shape: N auction-won mails collected by an Open All
    whose walk restarts after every deletion (each remaining mail is re-hooked at its NEW index).
    Exactly N ``mailReceived`` rows (never N+1) and, per ADR 0451 D6, no ``buyer`` ledger row at
    all (the purchase is recorded at the purchase call)."""
    days = [29.99989, 29.99988, 29.99987, 29.99986]
    t = 1791786000
    a = _boot()
    a.mail_show()
    mails = [{"sender": AH, "subject": PBB_SUBJ, "items": [dict(PBB)], "days_left": d}
             for d in days]
    a.set_inbox(mails)
    for i in range(1, 5):
        a.set_inbox_invoice(i, PBB_INVOICE)
    a.set_time(t)
    for i in range(1, 5):
        a.take_inbox_item(i, 1)
    for k in range(1, 5):
        a.set_time(t + k)
        a.deliver_item(2868, 1, "Patterned Bronze Bracers")
        a.inbox_remove_mail(1)
        for j in range(1, 4 - k + 1):
            a.take_inbox_item(j, 1)
    mr = a.mail_received()
    assert len(mr) == 4
    assert [e["daysLeft"] for e in mr] == days
    assert a.carried(2868) == 4
    assert [e for e in a.auction_ledger() if e["kind"] in ("buyer", "purchase")] == []


def test_partial_then_cumulative_rise_commits_oldest_first_against_one_baseline():
    """[RED] D1: the rise is measured against ONE baseline (read at the first arm); each bag
    event commits what the cumulative rise covers, oldest first, and a partial rise commits
    nothing. A single large rise commits both entries in one event, in order."""
    a = load_addon()
    a.set_bag_item(0, 1, 2770, 5)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.1},
                 {"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.2}])
    a.set_time(1000)
    a.take_inbox_item(1, 1)
    a.set_time(1001)
    a.take_inbox_item(2, 1)
    a.bag_add(2770, 5, name="Copper Ore")
    a.bag_update()
    assert a.mail_received() == []           # rise 5 < 8
    a.bag_add(2770, 3, name="Copper Ore")
    a.bag_update()
    assert [(e["ts"], e["daysLeft"]) for e in a.mail_received()] == [(1000, 29.1)]
    a.bag_update()
    assert len(a.mail_received()) == 1
    a.deliver_item(2770, 8, "Copper Ore")    # total 21: rise 16, 8 already committed
    assert [(e["ts"], e["daysLeft"]) for e in a.mail_received()] == [(1000, 29.1), (1001, 29.2)]

    b = load_addon()
    b.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5},
                 {"sender": "Alt", "subject": "s", "items": [dict(COPPER, qty=5)],
                  "days_left": 29.6}])
    b.set_time(1000)
    b.take_inbox_item(1, 1)
    b.set_time(1001)
    b.take_inbox_item(2, 1)
    b.deliver_item(2770, 13, "Copper Ore")
    assert [(e["ts"], e["qty"], e["daysLeft"]) for e in b.mail_received()] == [
        (1000, 8, 29.5), (1001, 5, 29.6)]


def test_rise_must_cover_the_oldest_entrys_qty_and_never_skips_to_a_younger_one():
    """[RED] R2: commits stop at the first entry whose cumulative qty exceeds the rise, even when
    a younger entry (qty 3) would fit the rise (3)."""
    a = load_addon()
    a.set_bag_item(0, 1, 2770, 1)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5},
                 {"sender": "Alt", "subject": "s", "items": [dict(COPPER, qty=3)],
                  "days_left": 29.6}])
    a.set_time(1000)
    a.take_inbox_item(1, 1)
    a.set_time(1001)
    a.take_inbox_item(2, 1)
    a.set_bag_count(0, 1, 4)
    a.bag_update()                            # rise 3
    assert a.mail_received() == []
    a.set_bag_count(0, 1, 9)
    a.bag_update()                            # rise 8
    mr = a.mail_received()
    assert [(e["qty"], e["daysLeft"], e["ts"]) for e in mr] == [(8, 29.5, 1000)]
    a.set_bag_count(0, 1, 12)
    a.bag_update()                            # rise 11
    mr = a.mail_received()
    assert [(e["qty"], e["daysLeft"], e["ts"]) for e in mr] == [(8, 29.5, 1000), (3, 29.6, 1001)]


def test_oversized_rise_commits_only_what_is_pending():
    """[RED] A rise bigger than all pending commits only the pending entries; the excess is loot,
    not mail. The list emptied, so a later same-size rise commits nothing."""
    a = load_addon()
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 100, "Copper Ore")
    a.bag_update()
    assert [e["qty"] for e in a.mail_received()] == [8]
    a.deliver_item(2770, 8, "Copper Ore")
    assert [e["qty"] for e in a.mail_received()] == [8]


def test_baseline_is_the_carried_count_when_armed_and_not_refreshed_by_a_second_arm():
    """[RED] D1: the rise is measured from the carried count read when the entry was armed, not
    from zero, and a second arm onto a non-empty list does not refresh it."""
    a = load_addon()
    a.set_bag_item(0, 1, 2770, 10)
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.bag_update()                            # count unchanged at 10
    assert a.mail_received() == []
    a.deliver_item(2770, 8, "Copper Ore")
    assert [(e["ts"], e["qty"]) for e in a.mail_received()] == [(1000, 8)]

    b = load_addon()
    b.set_bag_item(0, 1, 2770, 5)
    b.set_inbox([{"sender": "Alt", "subject": "s", "items": [dict(COPPER, qty=1)],
                  "days_left": 29.1},
                 {"sender": "Alt", "subject": "s", "items": [dict(COPPER, qty=1)],
                  "days_left": 29.2}])
    b.set_time(1000)
    b.take_inbox_item(1, 1)
    b.bag_add(2770, 1, name="Copper Ore")      # carried 6, the event not yet seen
    b.take_inbox_item(2, 1)                    # a second arm while the first is pending
    b.bag_update()
    assert [e["daysLeft"] for e in b.mail_received()] == [29.1]
    b.deliver_item(2770, 1, "Copper Ore")
    assert [e["daysLeft"] for e in b.mail_received()] == [29.1, 29.2]


def test_baseline_is_forgotten_when_the_pending_list_empties():
    """[RED] D1: when an item's pending list empties its baseline is forgotten; the next hook
    reads a fresh one (a stale baseline of 0 would commit the second entry immediately)."""
    a = load_addon()
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 20, "Copper Ore")
    assert len(a.mail_received()) == 1
    a.set_time(1100)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.bag_update()                            # no change
    assert len(a.mail_received()) == 1
    a.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in a.mail_received()] == [1000, 1100]


def test_rise_of_another_item_does_not_confirm_and_stacks_across_bags_sum():
    """[RED] D1/D6: the rise is per item id and aggregated over every carried stack. A loot-only
    rise of an item with nothing pending writes nothing, and a rise of item X never confirms
    item Y."""
    a = load_addon()
    a.set_bag_item(0, 1, 774, 3)
    a.set_bag_item(1, 2, 774, 2)
    _stage(a, {"sender": "Alt", "subject": "s", "items": [dict(MALACHITE, qty=2)]})
    a.set_time(1000)
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 5, "Copper Ore")
    a.deliver_item(555, 9, "Loot")
    assert a.mail_received() == []
    a.set_bag_item(1, 3, 774, 2)               # a second stack in another bag
    a.bag_update()
    assert [(e["itemId"], e["qty"], e["ts"]) for e in a.mail_received()] == [(774, 2, 1000)]

    b = load_addon()
    b.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.1},
                 {"sender": "Alt", "subject": "s", "items": [MALACHITE], "days_left": 29.2}])
    b.set_time(1000)
    b.take_inbox_item(1, 1)
    b.take_inbox_item(2, 1)
    b.deliver_item(774, 1, "Malachite")
    assert _ids(b) == [774]
    b.deliver_item(2770, 8, "Copper Ore")
    assert _ids(b) == [774, 2770]


def test_commits_across_items_follow_arming_order():
    """[RED] R2: several entries committed by ONE bag event append and call back in the order the
    hooks armed them, across item ids (never in table-iteration order)."""
    a = load_addon()
    a.register_mail_collected("cb")
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [BOAR], "days_left": 29.1},
                 {"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.2},
                 {"sender": "Alt", "subject": "s", "items": [MALACHITE], "days_left": 29.3}])
    a.set_time(1000)
    a.take_inbox_item(3, 1)
    a.set_time(1001)
    a.take_inbox_item(1, 1)
    a.set_time(1002)
    a.take_inbox_item(2, 1)
    assert a.mail_received() == []
    a.bag_add(769, 1, name="Chunk of Boar Meat")
    a.bag_add(2770, 8, name="Copper Ore")
    a.bag_add(774, 1, name="Malachite")
    a.bag_update()                             # ONE event confirms all three
    mr = a.mail_received()
    assert [e["itemId"] for e in mr] == [774, 769, 2770]
    assert [e["ts"] for e in mr] == [1000, 1001, 1002]
    calls = a.mail_collected_calls("cb")
    assert [c["record"]["itemId"] for c in calls] == [774, 769, 2770]
    assert [c["mailReceivedLen"] for c in calls] == [1, 2, 3]
    assert [c["seq"] for c in calls] == sorted(c["seq"] for c in calls)


# -- R1: the retry guard ---------------------------------------------------------------------------

def test_retry_hook_equal_row_and_invoice_arms_nothing_whatever_the_mail_index():
    """[RED] R1: a hook equal to a pending entry (every row field but ts and wasRead, the
    invoice and itemIndex) arms nothing, whatever the mail index (the inbox shifted) and the
    second. One delivered Malachite is one row at the FIRST hook's ts. Also holds when the
    repeat comes through AutoLootMailItem on a one-attachment mail."""
    a = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    _stage(a, _mal_mail())
    a.set_time(T_MAL)
    a.take_inbox_item(1, 1)
    a.set_time(T_MAL + 1)
    a.take_inbox_item(1, 1)
    _stage(a, dict(DEFAULT_MAIL), _mal_mail())
    a.set_time(T_MAL + 2)
    a.take_inbox_item(2, 1)
    a.deliver_item(774, 1, "Malachite")
    assert a.mail_received() == [{
        "ts": T_MAL, "sender": AH, "itemId": 774, "name": "Malachite", "qty": 1,
        "subject": "Auction expired: Malachite", "daysLeft": D_MAL}]
    a.bag_update()
    assert len(a.mail_received()) == 1

    b = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    _stage(b, {"sender": "Alliance Auction House", "subject": "Auction won: Item",
               "items": [dict(COPPER, qty=1)], "days_left": 29.5})
    b.set_inbox_invoice(1, ["buyer", "Item", "Seller", 800, 0, 0, 0, 0, 0, 0, 1, False])
    b.set_time(100)
    b.take_inbox_item(1, 1)
    b.set_time(101)
    b.take_inbox_item(1, 1)
    b.set_time(102)
    b.auto_loot_mail(1)
    b.deliver_item(2770, 1, "Copper Ore")
    assert [e["ts"] for e in b.mail_received()] == [100]
    b.deliver_item(2770, 1, "Copper Ore")
    assert len(b.mail_received()) == 1


def test_was_read_flip_alone_is_still_a_retry():
    """[RED] R1: the client flips wasRead on collection, so a hook that differs only in wasRead
    is the same mail and arms nothing: one entry, the first snapshot (wasRead False) wins."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5,
                  "was_read": False}])
    a.take_inbox_item(1, 1)
    a.set_time(1001)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5,
                  "was_read": True}])
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 16, "Copper Ore")
    mr = a.mail_received()
    assert len(mr) == 1
    assert (mr[0]["ts"], mr[0]["wasRead"]) == (1000, False)


@pytest.mark.parametrize("change", ["daysLeft", "invoice", "invoice_nil_vs_table", "subject",
                                    "sender", "qty", "item"])
def test_hook_differing_in_countdown_invoice_or_any_row_field_arms_a_second_entry(change):
    """[RED] R1: any difference in the compared fields (countdown, invoice, subject, sender,
    quantity, item) is a different mail: both entries arm and, once their items arrive, both
    commit oldest first with their own snapshots."""
    inv1 = ["buyer", "Copper Ore", "S", 100, 0, 0, 0, 0, 0, 0, 8, False]
    inv2 = ["buyer", "Copper Ore", "S", 200, 0, 0, 0, 0, 0, 0, 8, False]
    first = {"sender": "Alt", "subject": "s", "items": [dict(COPPER)], "days_left": 29.9997}
    second = {"sender": "Alt", "subject": "s", "items": [dict(COPPER)], "days_left": 29.9997}
    invoices = (inv1, inv1)
    if change == "daysLeft":
        second["days_left"] = 29.9998
    elif change == "invoice":
        invoices = (inv1, inv2)
    elif change == "invoice_nil_vs_table":
        invoices = (None, inv1)
    elif change == "subject":
        second["subject"] = "other"
    elif change == "sender":
        second["sender"] = "Guildie"
    elif change == "qty":
        second["items"] = [dict(COPPER, qty=9)]
    elif change == "item":
        second["items"] = [dict(MALACHITE, qty=3)]
    a = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    a.set_time(1000)
    a.set_inbox([first])
    a.set_inbox_invoice(1, invoices[0])
    a.take_inbox_item(1, 1)
    a.set_time(1001)
    a.set_inbox([second])
    a.set_inbox_invoice(1, invoices[1])
    a.take_inbox_item(1, 1)
    for mail in (first, second):
        it = mail["items"][0]
        a.deliver_item(it["item_id"], it["qty"], it["name"])
    mr = a.mail_received()
    assert [e["ts"] for e in mr] == [1000, 1001]
    if change == "daysLeft":
        assert [e["daysLeft"] for e in mr] == [29.9997, 29.9998]


def test_retry_after_commit_within_window_arms_nothing_after_eleven_seconds_arms_afresh():
    """[RED] R1: a hook equal to an entry COMMITTED with a hook ts no more than the window (10 s)
    before it arms nothing; 11 s later it arms afresh and its own delivery writes a second row."""
    a = load_addon()
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 8, "Copper Ore")
    assert len(a.mail_received()) == 1
    a.set_time(1005)
    a.take_inbox_item(1, 1)                    # the stale-cache retry, inside the window
    a.deliver_item(2770, 8, "Copper Ore")      # loot, not mail: nothing pending
    assert len(a.mail_received()) == 1
    a.set_time(1011)
    a.take_inbox_item(1, 1)                    # 11 s after the committed hook
    a.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in a.mail_received()] == [1000, 1011]

    b = load_addon()
    b.set_time(1000)
    _stage(b)
    b.take_inbox_item(1, 1)
    b.deliver_item(2770, 8, "Copper Ore")
    b.set_time(1010)                           # exactly the window: still a retry
    b.take_inbox_item(1, 1)
    b.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in b.mail_received()] == [1000]


def test_identical_attachments_in_two_slots_of_one_mail_both_record():
    """[RED] R1: the attachment slot number is compared, so two identical stacks in one mail both
    arm and both record; a repeat hook on the SAME slot still arms nothing."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER, COPPER], "days_left": 29.5}])
    a.auto_loot_mail(1)
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 16, "Copper Ore")
    mr = a.mail_received()
    assert [(e["itemId"], e["qty"], e["ts"]) for e in mr] == [(2770, 8, 1000), (2770, 8, 1000)]


def test_identical_distinct_mails_within_the_window_record_once_the_documented_floor():
    """[RED] R1 floor: two distinct mails identical to the countdown's last digit (seven Boar
    mails at the default 30.0), hooked pending or sequentially inside the window, record ONCE;
    a hook after the window records again."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": AH, "subject": "Auction expired: Chunk of Boar Meat",
                  "items": [BOAR]} for _ in range(7)])
    for i in range(1, 8):
        a.take_inbox_item(i, 1)
    a.deliver_item(769, 7, "Chunk of Boar Meat")
    assert len(a.mail_received()) == 1

    b = load_addon()
    b.set_inbox([{"sender": AH, "subject": "Auction expired: Chunk of Boar Meat",
                  "items": [BOAR]} for _ in range(2)])
    b.set_time(1000)
    b.take_inbox_item(1, 1)
    b.deliver_item(769, 1, "Chunk of Boar Meat")
    b.set_time(1001)
    b.take_inbox_item(2, 1)
    b.deliver_item(769, 1, "Chunk of Boar Meat")
    assert [e["ts"] for e in b.mail_received()] == [1000]
    b.set_time(1011)
    b.take_inbox_item(2, 1)
    b.deliver_item(769, 1, "Chunk of Boar Meat")
    assert [e["ts"] for e in b.mail_received()] == [1000, 1011]


def test_auto_loot_arms_one_entry_per_attachment_sharing_hook_ts_each_committing_on_its_own_item():
    """[RED] D1: AutoLootMailItem arms one entry per attachment sharing the hook ts, each
    committing on its own item's rise; a TakeInboxItem on slot 1 followed by AutoLootMailItem
    arms only the not-yet-pending attachment."""
    a = load_addon()
    a.set_time(2000)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER, MALACHITE]}])
    a.auto_loot_mail(1)
    a.deliver_item(2770, 8, "Copper Ore")
    assert _ids(a) == [2770]
    a.deliver_item(774, 1, "Malachite")
    mr = a.mail_received()
    assert [e["itemId"] for e in mr] == [2770, 774]
    assert [e["ts"] for e in mr] == [2000, 2000]

    b = load_addon()
    b.set_time(1000)
    b.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER, MALACHITE]}])
    b.take_inbox_item(1, 1)
    b.set_time(1001)
    b.auto_loot_mail(1)
    assert b.mail_received() == []
    b.confirm_collected()
    assert [(e["itemId"], e["ts"]) for e in b.mail_received()] == [(2770, 1000), (774, 1001)]


# -- D2/D7: the window, close, logout, failure ------------------------------------------------------

def test_commit_window_ten_seconds_inclusive_eleven_dropped_unwritten():
    """[RED] D2/D7: a rise seen at hook+10 commits; at hook+11 the entry is dropped BEFORE the
    commit check and is never resurrected: it leaves no baseline or ghost, so a fresh hook and
    delivery afterwards writes exactly one row."""
    a = load_addon()
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.set_time(1010)
    a.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in a.mail_received()] == [1000]

    b = load_addon()
    b.set_time(1000)
    _stage(b)
    b.take_inbox_item(1, 1)
    b.set_time(1011)
    b.deliver_item(2770, 8, "Copper Ore")
    assert b.mail_received() == []
    b.bag_update()
    assert b.mail_received() == []
    b.set_time(1012)
    _stage(b)
    b.take_inbox_item(1, 1)
    b.bag_update()
    assert b.mail_received() == []
    b.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in b.mail_received()] == [1012]


def test_mail_closed_and_inbox_update_drop_nothing_and_commit_survives_close():
    """[RED] D2: MAIL_CLOSED drops nothing and a delivery after the close still commits (the bags
    settle after the mailbox closes); MAIL_INBOX_UPDATE (slot cleared, mail removed, empty inbox)
    neither commits nor drops."""
    a = load_addon()
    a.register_mail_collected("cb")
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.inbox_clear_attachment(1, 1)
    for _ in range(3):
        a.fire("MAIL_INBOX_UPDATE")
    a.inbox_remove_mail(1)
    a.fire("MAIL_INBOX_UPDATE")
    a.mail_closed()
    assert a.mail_received() == []
    assert a.mail_collected_calls("cb") == []
    a.set_time(1004)
    a.deliver_item(2770, 8, "Copper Ore")
    assert [(e["ts"], e["itemId"], e["qty"]) for e in a.mail_received()] == [(1000, 2770, 8)]
    assert len(a.mail_collected_calls("cb")) == 1
    a.mail_show()
    a.mail_closed()
    a.bag_update()
    assert len(a.mail_received()) == 1
    assert len(a.mail_collected_calls("cb")) == 1


def test_logout_and_reload_drop_pending_and_persist_no_state():
    """[RED] D2/D3: PLAYER_LOGOUT drops the pending item and cash entries; pending is RAM only, so
    a /reload loses it, and nothing pending or baseline reaches Ironledger_CaptureDB."""
    def arm(x):
        x.set_money(1000)
        x.set_time(1000)
        x.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5},
                     {"sender": "Auction House", "subject": "Auction successful: W",
                      "money": 142, "items": [], "days_left": 30.0}])
        x.take_inbox_item(1, 1)
        x.take_inbox_money(2)

    a = load_addon()
    a.login()
    arm(a)
    a.fire("PLAYER_LOGOUT")
    a.bag_add(2770, 8, name="Copper Ore")
    a.bag_update()
    a.change_money(142)
    assert a.mail_received() == []
    assert a.mail_money() == []

    b = load_addon()
    arm(b)
    b.reload()
    b.bag_add(2770, 8, name="Copper Ore")
    b.bag_update()
    b.change_money(142)
    assert b.mail_received() == []
    assert b.mail_money() == []
    assert not any(("pending" in k) or ("baseline" in k) or ("mailGuard" in k) for k in b.char())


def test_mail_failed_item_drops_that_items_entries_noarg_and_unknown_id_drop_nothing():
    """[GUARD] D2/0399 R7 kept: MAIL_FAILED(itemID) drops that item's entries; the no-argument
    MAIL_FAILED (the send-failure path) and an unknown id drop nothing. Every pending entry of
    the failed item is dropped."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5},
                 {"sender": "Alt", "subject": "s", "items": [MALACHITE], "days_left": 29.6}])
    a.take_inbox_item(1, 1)
    a.take_inbox_item(2, 1)
    a.mail_failed_item(2770)
    a.mail_failed()
    a.mail_failed_item(999999)
    a.confirm_collected()
    assert _ids(a) == [774]

    b = load_addon()
    b.set_time(1000)
    b.set_inbox([{"sender": "Alt", "subject": "s", "items": [BOAR], "days_left": 29.5},
                 {"sender": "Alt", "subject": "s", "items": [BOAR], "days_left": 29.6}])
    b.take_inbox_item(1, 1)
    b.take_inbox_item(2, 1)
    b.mail_failed_item(769)
    b.confirm_collected()
    assert b.mail_received() == []


def test_refused_take_then_retry_arms_fresh_and_the_baseline_is_forgotten():
    """[RED] D2: the failed item's baseline is forgotten too: the retry after a refusal arms
    fresh at its own ts with a fresh baseline (the earlier delivery of the failed item does not
    commit it), and commits on its own rise."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5},
                 {"sender": "Alt", "subject": "s", "items": [MALACHITE], "days_left": 29.6}])
    a.take_inbox_item(1, 1)
    a.take_inbox_item(2, 1)
    a.mail_failed_item(2770)
    a.bag_add(2770, 8, name="Copper Ore")
    a.bag_add(774, 1, name="Malachite")
    a.bag_update()
    assert _ids(a) == [774]
    a.set_time(1010)
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER], "days_left": 29.5}])
    a.take_inbox_item(1, 1)
    a.bag_update()
    assert _ids(a) == [774]
    a.deliver_item(2770, 8, "Copper Ore")
    mr = a.mail_received()
    assert [e["itemId"] for e in mr] == [774, 2770]
    assert mr[1]["ts"] == 1010


def test_refused_take_then_honoured_take_of_another_same_item_mail_commits_the_earlier_entrys_content_floor():
    """[RED] Known floor: two same-item entries (different countdowns, so R1 does not merge
    them), the server honours one: the count is right and the row content (ts, countdown,
    subject) is the EARLIER entry's. The other stays pending and drops at the window."""
    a = load_addon()
    a.set_inbox([{"sender": "Alt", "subject": "S1", "items": [MALACHITE], "days_left": 29.5},
                 {"sender": "Alt", "subject": "S2", "items": [MALACHITE], "days_left": 29.6}])
    a.set_time(1000)
    a.take_inbox_item(1, 1)
    a.set_time(1001)
    a.take_inbox_item(2, 1)
    a.deliver_item(774, 1, "Malachite")
    mr = a.mail_received()
    assert [(e["ts"], e["daysLeft"], e["subject"]) for e in mr] == [(1000, 29.5, "S1")]
    a.set_time(1012)
    a.bag_update()
    a.deliver_item(774, 1, "Malachite")
    assert len(a.mail_received()) == 1


def test_carried_count_falls_while_pending_entry_may_expire_the_documented_floor():
    """[RED] Known floor: the item's carried count falls while the entry is pending (sold at the
    mailbox), so the net rise is below qty and the entry expires unconfirmed. Nothing raises."""
    a = load_addon()
    a.set_bag_item(0, 1, 2770, 10)
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.consume(2770, 8)
    a.bag_add(2770, 8, name="Copper Ore")
    a.set_time(1002)
    a.bag_update()
    assert a.mail_received() == []
    a.set_time(1020)
    a.bag_update()
    assert a.mail_received() == []
    a.set_time(1030)                            # teeth: a fresh, honoured take still lands
    _stage(a)
    a.take_inbox_item(1, 1)
    a.deliver_item(2770, 8, "Copper Ore")
    assert [e["ts"] for e in a.mail_received()] == [1030]

    b = load_addon()
    b.set_bag_item(0, 1, 2770, 10)
    b.set_time(1000)
    _stage(b)
    b.take_inbox_item(1, 1)
    b.set_bag_count(0, 1, 6)                   # sold 4
    b.bag_update()
    b.deliver_item(2770, 8, "Copper Ore")      # 14: rise 4 against baseline 10
    assert b.mail_received() == []
    b.set_time(1011)
    b.bag_update()
    assert b.mail_received() == []


def test_unreadable_carried_count_commits_nothing_and_raises_nothing():
    """[RED] R3: with the container accessors absent the entry has no baseline and never commits,
    even when the server's ack later empties the inbox slot (the old signal) and the window
    drops it. The mail block raises nothing (the only recorded errors name the bag facet's own
    C_Container read)."""
    a = load_addon(client="forever", absent_api=("C_Container",))
    a.set_time(1000)
    _stage(a)
    a.take_inbox_item(1, 1)
    a.bag_update()
    a.confirm_collected()
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(1020)
    a.bag_update()
    assert a.mail_received() == []
    assert all("C_Container" in m for m in a.error_handler_calls())


def test_non_arming_hooks_money_only_missing_slot_nil_item():
    """[GUARD] A money-only slot, a nonexistent mail or slot, and an attachment with a nil item id
    arm nothing on the item leg: no row and no callback after a bag rise."""
    a = load_addon()
    a.register_mail_collected("cb")
    a.set_time(1000)
    a.set_inbox([{"sender": "Auction House", "money": 5000, "subject": "x", "items": []},
                 {"sender": "Alt", "subject": "s",
                  "items": [{"item_id": None, "name": "??", "qty": 1, "link": None}]}])
    a.take_inbox_item(1, 1)
    a.auto_loot_mail(1)
    a.take_inbox_item(1, 3)
    a.take_inbox_item(9, 1)
    a.take_inbox_item(2, 1)
    a.deliver_item(2770, 8, "Copper Ore")
    a.deliver_item(769, 1, "Chunk of Boar Meat")
    assert a.mail_received() == []
    assert a.mail_collected_calls("cb") == []


# -- the callback ------------------------------------------------------------------------------------

def test_item_callback_record_is_the_hook_snapshot_fires_once_after_append_on_bag_commit():
    """[RED] 0399 D4/R1 to R4 on the new trigger: the record carries index, itemIndex, the row
    fields and the HOOK-time money/cod/itemCount/invoice (a later invoice change does not leak
    in); each callback runs once, after the append, in registration order, a raising one is
    isolated, a late registration runs, a non-function is ignored, and nothing fires on arm."""
    a = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    for name, boom in (("a", False), ("b", False), ("a", False), ("c", True), ("d", False)):
        a.register_mail_collected(name, raise_error=boom)
    inv = ["buyer", "Royal Mallet of the Monkey", "Seller", 5000, 0, 0, 0, 0, 0, 0, 1, False]
    a.set_time(1000)
    a.set_inbox([{"sender": "Horde Auction House", "subject": MALLET_SUBJ, "money": 0, "cod": 0,
                  "days_left": 29.99972152709961, "was_read": True,
                  "items": [COPPER, MALLET]}])
    a.set_inbox_invoice(1, inv)
    a.take_inbox_item(1, 2)
    a.register_mail_collected("e")
    a._ns.RegisterMailCollected(None)
    a._ns.RegisterMailCollected(42)
    names = ["a", "b", "c", "d", "e"]
    assert all(a.mail_collected_calls(n) == [] for n in names)
    a.set_time(1003)
    a.set_inbox_invoice(1, None)
    a.deliver_item(15263, 1, "Royal Mallet of the Monkey")
    a.bag_update()
    a.bag_update()
    calls = {n: a.mail_collected_calls(n) for n in names}
    assert {n: len(v) for n, v in calls.items()} == {n: 1 for n in names}
    seqs = [calls[n][0]["seq"] for n in names]
    assert seqs == sorted(seqs)
    r = calls["a"][0]["record"]
    assert (r["index"], r["itemIndex"], r["ts"]) == (1, 2, 1000)
    assert r["sender"] == "Horde Auction House"
    assert r["subject"] == MALLET_SUBJ
    assert (r["itemId"], r["name"], r["qty"]) == (15263, "Royal Mallet of the Monkey", 1)
    assert r["daysLeft"] == 29.99972152709961
    assert r["wasRead"] is True
    assert (r["money"], r["cod"], r["itemCount"]) == (0, 0, 2)
    assert r["invoice"] == inv
    assert calls["a"][0]["mailReceivedLen"] == 1
    assert len(a.mail_received()) == 1

    # the money / cod snapshot, on the default client with no Journalator gate
    b = load_addon()
    b.register_mail_collected("cb")
    b.set_time(1000)
    b.set_inbox([{"sender": "Alt", "subject": "COD", "money": 500, "cod": 120,
                  "items": [COPPER, MALACHITE]}])
    b.take_inbox_item(1, 1)
    b.deliver_item(2770, 8, "Copper Ore")
    r = b.mail_collected_calls("cb")[0]["record"]
    assert (r["money"], r["cod"], r["itemCount"]) == (500, 120, 2)

    # the invoice is nil when the accessor is absent or answers nothing; holes keep positions
    c = load_addon(absent_api=("GetInboxInvoiceInfo",))
    c.register_mail_collected("cb")
    c.set_time(1000)
    _stage(c)
    c.take_inbox_item(1, 1)
    c.deliver_item(2770, 8, "Copper Ore")
    assert len(c.mail_received()) == 1
    assert c.mail_collected_calls("cb")[0]["record"]["invoice"] is None

    d = load_addon(client="forever", present_api=("GetInboxInvoiceInfo",))
    d.register_mail_collected("cb")
    d.set_time(1000)
    _stage(d)
    d.set_inbox_invoice(1, ["buyer", None, "Seller", 600])
    d.take_inbox_item(1, 1)
    d.deliver_item(2770, 8, "Copper Ore")
    inv = d.mail_collected_calls("cb")[0]["record"]["invoice"]
    assert len(inv) == 4
    assert inv[0] == "buyer" and inv[1] is None and inv[2:] == ["Seller", 600]


def test_ring_cap_1000_enforced_on_bag_commit():
    """[RED] The 1000-entry ring cap with front eviction holds when each row commits via a bag
    rise (each iteration is a distinct quantity, so the retry guard does not apply)."""
    a = load_addon()
    for i in range(1, MAIL_RECEIVED_CAP + 2):
        a.set_time(1000 + i)
        a.set_inbox([{"sender": "Alt", "subject": "s",
                      "items": [{"item_id": 2770, "name": "Copper Ore", "qty": i}]}])
        a.take_inbox_item(1, 1)
        if i == 1:
            assert a.mail_received() == []
        a.deliver_item(2770, i, "Copper Ore")
    mr = a.mail_received()
    assert len(mr) == MAIL_RECEIVED_CAP
    assert (mr[0]["qty"], mr[0]["ts"]) == (2, 1002)
    assert mr[-1]["qty"] == MAIL_RECEIVED_CAP + 1


def test_bag_and_inbox_events_with_nothing_pending_are_noops():
    """[GUARD] BAG_UPDATE_DELAYED, MAIL_INBOX_UPDATE and MAIL_CLOSED with nothing pending write
    nothing and raise nothing; the 0065 inbox snapshot still runs on MAIL_INBOX_UPDATE while the
    mailbox is open."""
    a = load_addon()
    a.fire("MAIL_INBOX_UPDATE")
    a.bag_update()
    a.mail_closed()
    a.fire("MAIL_INBOX_UPDATE")
    assert a.mail_received() == []

    b = load_addon()
    b.mail_show()
    b.set_inbox([dict(DEFAULT_MAIL)])
    b.fire("MAIL_INBOX_UPDATE")
    assert len(b.char()["mail"]["list"]) == 1


def test_buyer_and_expired_rows_follow_the_bag_confirmed_commit_only():
    """[RED] The buyer and expired ledger rows ride ``ns.RegisterMailCollected`` so they exist only
    after the bag-confirmed commit: the 06:25 shape (four 800c purchases, two of them sharing a
    countdown 56 s apart, each with a retry hook) gives no buyer row (ADR 0451 D6); an expired Malachite hooked twice with a MAIL_CLOSED between
    the hook and the rise gives exactly one expired row."""
    from tests.addons.capture.test_auction_expiry import _stage_expiry

    shared = 29.9998950958252
    days = [shared, 29.99988, shared, 29.99986]
    t = 1791786321
    hooks = [t, t + 20, t + 56, t + 80]
    a = _boot()
    a.mail_show()
    for k in range(4):
        a.set_inbox([{"sender": AH, "subject": PBB_SUBJ, "items": [dict(PBB)],
                      "days_left": days[k]}])
        a.set_inbox_invoice(1, PBB_INVOICE)
        a.set_time(hooks[k])
        a.take_inbox_item(1, 1)
        a.set_time(hooks[k] + 1)
        a.take_inbox_item(1, 1)                 # the walk restart re-hook
        assert [e for e in a.auction_ledger() if e["kind"] == "buyer"] == []
        a.deliver_item(2868, 1, "Patterned Bronze Bracers")
    assert [e for e in a.auction_ledger() if e["kind"] == "buyer"] == []

    b = _boot()
    b.mail_show()
    _stage_expiry(b, item_id=774, name="Malachite", days_left=D_MAL,
                  subject="Auction expired: Malachite")
    b.set_time(T_MAL)
    b.take_inbox_item(1, 1)
    b.set_time(T_MAL + 1)
    b.take_inbox_item(1, 1)
    b.mail_closed()
    assert [e for e in b.auction_ledger() if e["kind"] == "expired"] == []
    b.deliver_item(774, 1, "Malachite")
    expired = [e for e in b.auction_ledger() if e["kind"] == "expired"]
    assert len(expired) == 1
    assert expired[0]["ts"] == T_MAL


def test_schema_version_is_101():
    """[RED] D10: this ADR bumps the addon SCHEMA_VERSION. The ADR text says 101, but 101 was
    already taken by ADR 0392 (group loot rolls) before this ADR was implemented, so the bump
    this ADR makes lands at 102 (FLAGGED to the orchestrator); later ADRs only move it up. The
    file carries the live version."""
    a = load_addon()
    a.login()
    assert SCHEMA_VERSION >= 102
    assert a.db()["v"] == SCHEMA_VERSION
