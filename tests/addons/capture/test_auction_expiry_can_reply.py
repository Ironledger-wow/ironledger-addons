"""ADR 0429 -- an auction expiry is a mail that cannot be replied to, Lua addon side (red phase).

`armMailReceived` reads `canReply`, the 12th return of `GetInboxHeaderInfo`, in the same call as
money/cod; `commitCollection` carries it on the collection record; `recordExpiry` requires
`canReply == false` (strict: nil, true, 0 and "" all reject). The buyer branch ignores it. The
emitted `expired` row keys are unchanged. SCHEMA_VERSION >= 113.

Every `[RED]` fails today because `recordExpiry` never reads `canReply`; every `[GUARD]` passes
today and must stay green once the feature lands. The harness default for a mail that stages no
`can_reply` is False (an auction house mail), so every existing expiry spec is unaffected.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_auction_expiry import (EXP_DAYS, _expired_row, _stage_expiry,
                                             _then_healthy_expiry_lands_alone)
from tests.addons.capture.test_auction_ledger import (AH, BUYER_COMMODITY_INVOICE, T0, _auto_loot, _boot,
                                             _buyer_row, _refresh, _take)
from tests.wow_addon_harness import SCHEMA_VERSION

ROUGH = {"item_id": 2835, "name": "Rough Stone", "qty": 6}
_PLAYER = "Tittee Supreme"


def _stage_gift(a, money=0, can_reply=True, days_left=30.5):
    """The measured issue #89 mail: a player's mail of gold and one item, no invoice."""
    a.set_inbox([{"sender": _PLAYER, "subject": "Rough Stone (6)", "money": money,
                  "cod": 0, "days_left": days_left, "was_returned": False,
                  "can_reply": can_reply, "items": [dict(ROUGH)]}])
    a.set_inbox_invoice(1, None)


def _nothing(a):
    return a.auction_ledger() == [] and "auctionLedger" not in a.char()


# -- the player mail is not an expiry -------------------------------------------------------------

def test_open_all_gold_first_then_item_player_mail_writes_no_expiry():
    """[RED] Issue #89: Open All takes the gold first (TakeInboxMoney), the server update zeroes the
    header's money, then the item is taken. The mail can be replied to, so it is no expiry; the
    gift is still in the mailReceived log; a healthy AH expiry afterwards lands alone."""
    a = _boot()
    a.mail_show()
    _stage_gift(a, money=200)
    a.take_inbox_money(1)
    _stage_gift(a, money=0)
    a.take_inbox_item(1, 1)
    a.confirm_collected(1, 1)
    assert _nothing(a)
    assert len(a.mail_received()) == 1
    _then_healthy_expiry_lands_alone(a)


def test_player_mail_can_reply_true_money_zero_is_not_an_expiry_on_both_take_paths():
    """[RED] A money-0 player mail (canReply true) with the rest of the 0398 shape writes nothing by
    TakeInboxItem and (fresh boot) by AutoLootMailItem; a healthy expiry afterwards lands alone."""
    for i, collect in enumerate((_take, _auto_loot)):
        a = _boot()
        a.mail_show()
        _stage_gift(a)
        collect(a)
        assert _nothing(a), i
        _then_healthy_expiry_lands_alone(a)


def test_autoloot_player_mail_with_money_on_header_is_not_an_expiry():
    """[GUARD] Shift-click takes both at once with the money still on the header: nothing."""
    a = _boot()
    a.mail_show()
    _stage_gift(a, money=200)
    _auto_loot(a)
    assert _nothing(a)


@pytest.mark.parametrize("can_reply", [None, True, 0, ""])
def test_can_reply_must_be_literal_false(can_reply):
    """[RED] Only a literal false proves an auction house mail: nil, true, 0 and "" write nothing
    (a healthy expiry afterwards lands alone). Control: the key absent (harness default false) and
    an explicit False book exactly the expected row."""
    a = _boot()
    a.mail_show()
    a.set_inbox([{"sender": AH, "subject": "Auction expired: Scroll: CWAL", "days_left": EXP_DAYS,
                  "was_returned": False, "can_reply": can_reply,
                  "items": [{"item_id": 211785, "name": "Scroll: CWAL", "qty": 1}]}])
    a.set_inbox_invoice(1, None)
    _take(a)
    assert _nothing(a)
    _then_healthy_expiry_lands_alone(a)


@pytest.mark.parametrize("staged", ["absent", False])
def test_can_reply_absent_or_false_control_books_the_row(staged):
    """[GUARD] The control of the literal-false rule: absent and explicit False book the row."""
    a = _boot()
    a.mail_show()
    if staged == "absent":
        _stage_expiry(a)
    else:
        a.set_inbox([{"sender": AH, "subject": "Auction expired: Scroll: CWAL",
                      "days_left": EXP_DAYS, "was_returned": False, "can_reply": False,
                      "items": [{"item_id": 211785, "name": "Scroll: CWAL", "qty": 1}]}])
        a.set_inbox_invoice(1, None)
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0)]


# -- the auction house mail still is --------------------------------------------------------------

def test_can_reply_false_ah_expiry_books_on_both_take_paths_row_keys_unchanged():
    """[GUARD] canReply false books the exact row by both take paths, no canReply key in the ring row
    nor in the mailReceived log entry."""
    for collect in (_take, _auto_loot):
        a = _boot()
        a.mail_show()
        _stage_expiry(a)
        collect(a)
        assert a.auction_ledger() == [_expired_row(T0)]
        assert set(a.auction_ledger()[0]) == {"kind", "ts", "daysLeft", "itemId", "name", "qty"}
        log = a.mail_received()
        assert log and all("canReply" not in e for e in log)


def test_cancellation_mail_can_reply_false_stays_a_candidate():
    """[GUARD] A cancellation return is an auction house mail too: one expired row (the ingest
    drops it, as today)."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a, item_id=2589, name="Linen Cloth", count=5,
                  subject="Auction cancelled: Linen Cloth")
    _take(a)
    assert a.auction_ledger() == [_expired_row(T0, 2589, 5, "Linen Cloth")]


# -- where and when canReply is read --------------------------------------------------------------

def test_can_reply_read_from_the_12th_return_not_a_neighbour():
    """[RED] The mock serves wasReturned(10) false, textCreated(11) nil, canReply(12), isGM(13)
    false. canReply true with the neighbours falsy writes nothing (a reader of the 11th would see
    nil, of the 13th false and book the gift); canReply false with the same neighbours books."""
    a = _boot()
    a.mail_show()
    _stage_gift(a)
    _take(a)
    assert _nothing(a)

    b = _boot()
    b.mail_show()
    _stage_expiry(b)
    _take(b)
    assert b.auction_ledger() == [_expired_row(T0)]


def test_can_reply_is_taken_at_the_hook_not_reread_at_confirm():
    """[RED] canReply travels on the pending record from the hook: true at the hook and false by the
    confirm writes nothing; false at the hook and true by the confirm books one candidate."""
    a = _boot()
    a.mail_show()
    _stage_expiry(a)
    a.set_inbox([{"sender": AH, "subject": "x", "days_left": EXP_DAYS, "was_returned": False,
                  "can_reply": True, "items": [{"item_id": 211785, "name": "Scroll: CWAL"}]}])
    a.set_inbox_invoice(1, None)
    a.take_inbox_item(1, 1)
    _stage_expiry(a)                                  # canReply false by the confirm
    a.confirm_collected(1, 1)
    assert _nothing(a)

    b = _boot()
    b.mail_show()
    _stage_expiry(b)                                  # false at the hook
    b.take_inbox_item(1, 1)
    b.set_inbox([{"sender": AH, "subject": "x", "days_left": EXP_DAYS, "was_returned": False,
                  "can_reply": True, "items": [{"item_id": 211785, "name": "Scroll: CWAL"}]}])
    b.set_inbox_invoice(1, None)
    b.confirm_collected(1, 1)
    assert b.auction_ledger() == [_expired_row(T0)]


def test_mixed_inbox_gift_then_ah_expiry_books_only_the_expiry():
    """[RED] Two mails in one inbox session, the gift then the AH expiry, collected in order:
    exactly one expired row (the AH one); a repeated hook on the gift writes nothing later."""
    a = _boot()
    a.mail_show()
    a.set_inbox([
        {"sender": _PLAYER, "subject": "Rough Stone (6)", "days_left": 30.5,
         "was_returned": False, "can_reply": True, "items": [dict(ROUGH)]},
        {"sender": AH, "subject": "Auction expired: Scroll: CWAL", "days_left": EXP_DAYS,
         "was_returned": False, "can_reply": False,
         "items": [{"item_id": 211785, "name": "Scroll: CWAL", "qty": 1}]},
    ])
    a.set_inbox_invoice(1, None)
    a.set_inbox_invoice(2, None)
    a.take_inbox_item(1, 1)
    a.take_inbox_item(1, 1)                           # the repeated hook on the gift
    a.confirm_collected(1, 1)
    _take(a, 2)
    assert a.auction_ledger() == [_expired_row(T0)]


def test_buyer_branch_ignores_can_reply():
    """[RED until green, then a GUARD] A buyer invoice mail writes no auction-ledger row (ADR 0451
    D6) whatever canReply reads (true, then nil on a fresh boot), and is never an expiry."""
    for can_reply in (True, None):
        a = _boot()
        a.mail_show()
        a.set_inbox([{"sender": AH, "subject": "Auction won: Linen Cloth (5)",
                      "days_left": 29.998046875, "was_returned": False, "can_reply": can_reply,
                      "items": [{"item_id": 2589, "name": "Linen Cloth", "qty": 5}]}])
        a.set_inbox_invoice(1, BUYER_COMMODITY_INVOICE)
        _take(a)
        assert a.auction_ledger() == [] and "auctionLedger" not in a.char()


def test_schema_version_is_113_and_written():
    """[RED] The capture change bumps Ironledger_Capture's SCHEMA_VERSION to 113 and the booted addon
    writes it."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 113
    assert a.db().get("v") == SCHEMA_VERSION


# -- the Lua -> parser -> ingest round trip ---------------------------------------------------------

def test_roundtrip_gift_never_reaches_the_ledger(tmp_path):
    """[RED] The real addon posts 2675 x3 (8 h), a player's gift of the same stack (gold first, then
    the item, ending after the listing) is collected, then the genuine AH expiry. Through the
    real parser and ingest exactly ONE expired row lands, at the genuine mail's derived arrival
    (T0+33180), never at the gift's (T0+28810)."""
    from ironledger.ingest.capture.auction_ledger import ingest
    from tests.ironledger.ingest.capture.test_auction_ledger import BETA, _conn, _parse
    from tests.addons.capture.test_auction_ledger import _created, _move, _post_commodity

    a = _boot()
    _post_commodity(a, 2675, 3, 15, duration=2, at=T0)
    _created(a, 5497906, at=T0 + 1)
    _move(a, -100, at=T0 + 2)
    a.set_time(T0 + 37450)
    a.mail_show()
    gift = {"sender": _PLAYER, "subject": "Crawler Claw", "money": 200, "days_left": 29.9,
            "was_returned": False, "can_reply": True,
            "items": [{"item_id": 2675, "name": "Crawler Claw", "qty": 3}]}
    a.set_inbox([gift])
    a.set_inbox_invoice(1, None)
    a.take_inbox_money(1)
    a.set_inbox([dict(gift, money=0)])
    a.set_inbox_invoice(1, None)
    a.take_inbox_item(1, 1)
    a.confirm_collected(1, 1)
    a.set_inbox([])
    a.fire("MAIL_INBOX_UPDATE")
    a.set_time(T0 + 37500)
    _stage_expiry(a, item_id=2675, name="Crawler Claw", count=3, days_left=29.95,
                  subject="Auction expired: Crawler Claw")
    _take(a)

    root = _parse(a, tmp_path)
    conn = _conn()
    ingest(conn, root, BETA)
    assert conn.execute("SELECT item_id, quantity, event_ts FROM journal_event "
                        "WHERE event_type = 'expired'").fetchall() == [(2675, 3, T0 + 33180)]
