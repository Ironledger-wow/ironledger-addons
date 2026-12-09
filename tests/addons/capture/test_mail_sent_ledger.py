"""ADR 0337 -- the first-party SENT-MAIL ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per mail the character sent into a new per-character
`["mailSentLedger"]` section. The capture
lives in a NEW file, `addons/Ironledger_Capture/MailSentLedger.lua`, listed in the toc right after
`VendorLedger.lua`. Specs drive the REAL addon through `tests/wow_addon_harness.py` and assert on the
emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69913, `forever_beta_1.60.1.69913_ledger_pass.json` `mail_sent`): money 500,
COD 0, price 590, three attachments 252022 x11, 252030 x2, 255663 x12, subject "Galestrider Jerky
(11)" -> postage 90. `SendMail` is post-hooked; the send-frame accessors still answer inside the
hook; the client clears the frame at the confirm; `MAIL_SEND_SUCCESS` precedes the `PLAYER_MONEY`.

Binding rulings (plan + ADR 0337 D8, M1-M5): the post-hook arms ONE pending send (a later hook
replaces it) from `GetSendMailMoney/COD/Price` and `GetSendMailItem(i)` for `i = 1 ..
ATTACHMENTS_MAX_SEND`; `MAIL_SEND_SUCCESS` within MAIL_SENT_COMMIT_WINDOW_SEC = 10 of the hook books
the row (ts = the hook time); `MAIL_FAILED`, `PLAYER_LOGOUT` and the window's expiry drop it. An
unreadable money, COD or price, `price < money`, or a recipient that is not a non-empty string arms
nothing (M3, M4); a leg without a positive integer item id and count is skipped, the mail kept (M1).
Entry `{ts, recipient, subject?, money, cod, postage, items?}` with `items = [{itemId, qty}]`; ring
cap 500.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and must
stay green once it lands.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
MAIL_API = ("SendMail", "GetSendMailMoney", "GetSendMailCOD", "GetSendMailPrice",
            "GetSendMailItem")
NIL = "__mock_nil__"       # the harness's nil marker (stage_send_mail(price=None) is the default)
T0 = 1790000000
START = 757
RECIPIENT = "Alice"
SUBJECT = "Galestrider Jerky (11)"
MEASURED_ITEMS = {1: (252022, 11), 2: (252030, 2), 3: (255663, 12)}
MEASURED_LEGS = [{"itemId": 252022, "qty": 11}, {"itemId": 252030, "qty": 2},
                 {"itemId": 255663, "qty": 12}]


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon with the send API present (so a spec never depends on
    the profile listing; spec 23 pins that) and the clock at T0."""
    present = tuple(kw.pop("present_api", ())) + MAIL_API
    a = load_addon(client=client, present_api=present, **kw)
    a.set_time(T0)
    a.set_money(START)
    return a


def _stage_measured(a):
    """The measured frame: money 500, COD 0, price 590, three attachments."""
    a.stage_send_mail(money=500, cod=0, price=590, items=MEASURED_ITEMS)


def _entry(ts, recipient=RECIPIENT, subject=SUBJECT, money=500, cod=0, postage=90,
           items=MEASURED_LEGS):
    """The expected section entry; `subject` / `items` of None are omitted keys."""
    e = {"ts": ts, "recipient": recipient, "money": money, "cod": cod, "postage": postage}
    if subject is not None:
        e["subject"] = subject
    if items is not None:
        e["items"] = [dict(leg) for leg in items]
    return e


def _send(a, recipient=RECIPIENT, subject=SUBJECT, at=None):
    """Press send: call the hooked global (no event, no money moves)."""
    if at is not None:
        a.set_time(at)
    a.send_mail(recipient, subject, "body")


def _confirm(a, at=None, full=False):
    if at is not None:
        a.set_time(at)
    a.mail_send_success(full=full)


def _sent(a, at, **kw):
    """One whole send: hook at `at`, the confirm a second later."""
    _send(a, at=at, **kw)
    _confirm(a, at=at + 1, full=True)


def _then_healthy_send_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal measured send books
    exactly ONE row (and the earlier rejection left nothing behind)."""
    a.g.ATTACHMENTS_MAX_SEND = 12
    _stage_measured(a)
    _send(a, at=T0 + 5000)
    _confirm(a, at=T0 + 5002)
    assert a.mail_sent_ledger() == [_entry(T0 + 5000)]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(T0 + 90000 + n)
    a.set_money(900000 + n)
    a.player_money()
    a.flush_timers()


# -- 1-6: the measured sequence, the commit rule, postage, strings ---------------------------

def test_measured_sequence_writes_exactly_one_row_with_hook_time_values():
    """[RED] The measured send (money 500, COD 0, price 590, three attachments) books exactly one
    row stamped at the hook with those values; the base SendMail still ran with its arguments."""
    a = _boot()
    _stage_measured(a)
    _send(a, at=T0)
    _confirm(a, at=T0 + 1, full=True)
    a.flush_timers()
    assert a.mail_sent_ledger() == [_entry(T0)]
    assert a.send_mail_calls() == [(RECIPIENT, SUBJECT, "body")]


def test_values_are_read_in_the_hook_before_the_send_frame_clears():
    """[RED] The accessors are read when SendMail is called (D8), not at the confirm: the client
    clears the frame before MAIL_SEND_SUCCESS, so a late read would store zeros. The hook alone
    reads the frame; the confirm reads nothing more; the row still carries the measured values."""
    a = _boot()
    _stage_measured(a)
    before = a.mail_sent_api_reads()
    _send(a, at=T0)
    assert a.mail_sent_api_reads() > before, "the hook must read the send frame"
    after_hook = a.mail_sent_api_reads()
    _confirm(a, at=T0 + 1)
    assert a.mail_sent_api_reads() == after_hook, "the confirm must not read the cleared frame"
    assert a.mail_sent_ledger() == [_entry(T0)]


def test_nothing_written_before_success_and_ts_is_hook_time():
    """[RED] The hook alone, a flush and a PLAYER_MONEY write no row and no section; the row, once
    the confirm arrives seven seconds later, is stamped with the hook's time, not the confirm's."""
    a = _boot()
    _stage_measured(a)
    _send(a, at=T0)
    a.flush_timers()
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    a.set_time(T0 + 3)
    a.set_money(START - 590)
    a.player_money()
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    _confirm(a, at=T0 + 7)
    assert a.mail_sent_ledger() == [_entry(T0)]


def test_postage_for_item_only_cash_only_and_text_only_mails():
    """[RED] Postage is the price less the money sent, for each mail shape: item-only (money 0,
    price 90 -> 90, items kept), cash-only (money 500, price 530 -> 30, no `items` key) and
    text-only (money 0, COD 0, price 30 -> 30, no `items` key, money / cod stored as 0)."""
    a = _boot()
    a.stage_send_mail(money=0, cod=0, price=90, items={1: (252022, 11), 2: (252030, 2),
                                                        3: (255663, 12)})
    _sent(a, T0)
    assert a.mail_sent_ledger() == [_entry(T0, money=0, postage=90)]

    b = _boot()
    b.stage_send_mail(money=500, cod=0, price=530)
    _sent(b, T0)
    assert b.mail_sent_ledger() == [_entry(T0, money=500, postage=30, items=None)]

    c = _boot()
    c.stage_send_mail(money=0, cod=0, price=30)
    _sent(c, T0)
    got = c.mail_sent_ledger()
    assert got == [_entry(T0, money=0, postage=30, items=None)]
    assert "items" not in got[0]


def test_cod_mail_records_cod_and_postage_excludes_it():
    """[RED] A COD mail (money 0, COD 1234, price 60, one attachment) stores the COD in its own
    field and postage is the price less the MONEY only, never netted with the COD."""
    a = _boot()
    a.stage_send_mail(money=0, cod=1234, price=60, items={1: (252022, 11)})
    _sent(a, T0)
    assert a.mail_sent_ledger() == [
        _entry(T0, money=0, cod=1234, postage=60, items=[{"itemId": 252022, "qty": 11}])]


def test_recipient_verbatim_subject_blank_or_secret_omitted():
    """[RED] M4: the recipient is stored as typed (case and spaces untouched, no realm added); a
    blank, nil or secret subject is omitted from the entry (never stored as "" or the secret) and
    the mail is kept."""
    a = _boot()
    a.stage_send_mail(money=500, cod=0, price=530)
    _sent(a, T0, recipient="alice smith", subject="Hello")
    assert a.mail_sent_ledger() == [_entry(T0, recipient="alice smith", subject="Hello",
                                           items=None, postage=30)]
    for i, subject in enumerate(("", None, "secret"), start=1):
        b = _boot()
        b.stage_send_mail(money=500, cod=0, price=530)
        _sent(b, T0 + 10 * i, subject=subject)
        got = b.mail_sent_ledger()
        assert got == [_entry(T0 + 10 * i, subject=None, items=None, postage=30)], subject
        assert "subject" not in got[0]
        assert "__secret__" not in b.saved_variables_text(), subject


# -- 7-11: arming rules and attachment legs --------------------------------------------------

def test_blank_or_secret_recipient_arms_nothing():
    """[RED] M4: an empty, nil, secret or non-string recipient arms nothing, so the confirm books
    nothing and no secret reaches SavedVariables; a healthy send afterwards lands alone."""
    for recipient in ("", None, "secret", 5):
        a = _boot()
        _stage_measured(a)
        _send(a, recipient=recipient, at=T0)
        _confirm(a, at=T0 + 1)
        assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char(), recipient
        assert "__secret__" not in a.saved_variables_text(), recipient
        _then_healthy_send_lands_alone(a)


def test_unreadable_money_cod_or_price_arms_nothing_and_never_raises():
    """[RED] M3: each of money, COD and price unreadable (nil, secret, raising) arms nothing, as
    do a negative or fractional figure and a price below the money; nothing raises into the
    caller of the hooked SendMail, the base call ran, and a healthy send afterwards lands alone."""
    def frame(field, how):
        kw = dict(money=500, cod=0, price=590, items=MEASURED_ITEMS)
        if how == "raises":
            return dict(kw, raises=[field])
        # `price=None` means "the default price" to the helper, so a nil price is its marker.
        return dict(kw, **{field: {"nil": NIL if field == "price" else None,
                                   "secret": "secret"}[how]})

    cases = [frame(f, h) for f in ("money", "cod", "price") for h in ("nil", "secret", "raises")]
    cases += [dict(money=-5, cod=0, price=590, items=MEASURED_ITEMS),
              dict(money=500, cod=2.5, price=590, items=MEASURED_ITEMS),
              dict(money=500, cod=0, price=590.5, items=MEASURED_ITEMS),
              dict(money=500, cod=-1, price=590, items=MEASURED_ITEMS),
              dict(money=500, cod=0, price=400, items=MEASURED_ITEMS)]
    for case in cases:
        a = _boot()
        a.stage_send_mail(**case)
        _send(a, at=T0)
        assert len(a.send_mail_calls()) == 1, case
        _confirm(a, at=T0 + 1)
        assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char(), case
        assert "__secret__" not in a.saved_variables_text(), case
        _then_healthy_send_lands_alone(a)


def test_attachment_slots_read_to_twelve_skip_gaps_and_bad_slots():
    """[RED] M1: slots 1, 5 and 12 are read in slot order with the empty slots between skipped
    (the scan does not stop at a gap) and slot 13 ignored. A slot with item id 0, a secret or nil
    id, a count of 0, a negative, fractional, secret or nil count, or a raising accessor is
    skipped alone and the mail is kept. A mail with no surviving leg is kept without an `items`
    key."""
    a = _boot()
    a.stage_send_mail(money=0, cod=0, price=120,
                      items={1: (100, 3), 5: (200, 4), 12: (300, 5), 13: (400, 6)})
    _sent(a, T0)
    assert a.mail_sent_ledger() == [_entry(T0, money=0, postage=120, items=[
        {"itemId": 100, "qty": 3}, {"itemId": 200, "qty": 4}, {"itemId": 300, "qty": 5}])]

    b = _boot()
    b.stage_send_mail(money=0, cod=0, price=300, raises=["item:8"], items={
        1: (0, 3), 2: ("secret", 3), 3: (300, 0), 4: (400, "secret"), 5: (500, -1),
        6: (600, 1.5), 7: (700, 2), 8: (800, 1), 9: (900, 1), 10: (None, 3), 11: (1100, None)})
    _send(b, at=T0)
    assert len(b.send_mail_calls()) == 1
    _confirm(b, at=T0 + 1)
    assert b.mail_sent_ledger() == [_entry(T0, money=0, postage=300, items=[
        {"itemId": 700, "qty": 2}, {"itemId": 900, "qty": 1}])]
    assert "__secret__" not in b.saved_variables_text()

    c = _boot()
    c.stage_send_mail(money=0, cod=0, price=60, items={1: (0, 1), 2: (5, 0)})
    _sent(c, T0)
    got = c.mail_sent_ledger()
    assert got == [_entry(T0, money=0, postage=60, items=None)]
    assert "items" not in got[0]


def test_absent_attachments_max_send_arms_nothing():
    """[RED] M1: the slot count is the client's constant; where the global is not defined the hook
    arms nothing (no fallback number), so the confirm books nothing; once the constant is back a
    healthy send lands alone."""
    a = _boot()
    a.remove_attachments_max_send()
    _stage_measured(a)
    _send(a, at=T0)
    assert len(a.send_mail_calls()) == 1
    _confirm(a, at=T0 + 1)
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    _then_healthy_send_lands_alone(a)


def test_duplicate_item_in_two_slots_stays_two_legs():
    """[RED] The same item in two slots is two legs in slot order, never merged."""
    a = _boot()
    a.stage_send_mail(money=0, cod=0, price=60, items={1: (252022, 11), 2: (252022, 11)})
    _sent(a, T0)
    assert a.mail_sent_ledger() == [_entry(T0, money=0, postage=60, items=[
        {"itemId": 252022, "qty": 11}, {"itemId": 252022, "qty": 11}])]


# -- 12-17: the pending lifecycle ------------------------------------------------------------

def test_mail_failed_drops_pending_and_a_late_success_writes_nothing():
    """[RED] M2: MAIL_FAILED drops the pending send unwritten, and a success that arrives after it
    (with no new hook) books nothing; a healthy send afterwards lands alone."""
    a = _boot()
    _stage_measured(a)
    _send(a, at=T0)
    a.mail_failed()
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    _confirm(a, at=T0 + 1)
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    _then_healthy_send_lands_alone(a)


def test_a_second_sendmail_replaces_the_pending_and_one_success_books_the_second():
    """[RED] M2: the send frame holds one mail, so a second SendMail before any confirm replaces
    the first; the one confirm books exactly the second mail, stamped at its own hook."""
    a = _boot()
    a.stage_send_mail(money=100, cod=0, price=130)
    _send(a, recipient="Alice", subject="first", at=T0)
    a.stage_send_mail(money=200, cod=0, price=250, items={1: (252022, 11)})
    _send(a, recipient="Bob", subject="second", at=T0 + 2)
    _confirm(a, at=T0 + 3)
    assert a.mail_sent_ledger() == [_entry(T0 + 2, recipient="Bob", subject="second", money=200,
                                           postage=50, items=[{"itemId": 252022, "qty": 11}])]
    _confirm(a, at=T0 + 4)
    assert len(a.mail_sent_ledger()) == 1


def test_success_without_hook_and_double_success_book_nothing_extra():
    """[RED] A confirm with no pending send writes nothing and no section; one send then two
    confirms (the second with the PLAYER_MONEY companions) books one row."""
    a = _boot()
    _confirm(a, at=T0, full=True)
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    _stage_measured(a)
    _send(a, at=T0 + 1)
    _confirm(a, at=T0 + 2)
    _confirm(a, at=T0 + 3, full=True)
    a.player_money()
    assert a.mail_sent_ledger() == [_entry(T0 + 1)]


def test_commit_window_ten_seconds_commits_eleven_does_not():
    """[RED] A confirm 10 s after the hook books the row stamped at the hook; 11 s after (outside
    MAIL_SENT_COMMIT_WINDOW_SEC = 10) books nothing, and a later confirm with no new hook books
    nothing either (the stale pending was dropped)."""
    a = _boot()
    _stage_measured(a)
    _send(a, at=T0)
    _confirm(a, at=T0 + 10)
    assert a.mail_sent_ledger() == [_entry(T0)]

    b = _boot()
    _stage_measured(b)
    _send(b, at=T0)
    _confirm(b, at=T0 + 11)
    assert b.mail_sent_ledger() == [] and "mailSentLedger" not in b.char()
    _confirm(b, at=T0 + 12)
    assert b.mail_sent_ledger() == []
    _then_healthy_send_lands_alone(b)


def test_two_back_to_back_sends_each_book_their_own_row():
    """[RED] Two sends each followed by its own confirm book two rows with their own ts; two sends
    in the SAME second to the same recipient book two rows in send order, each its own money."""
    a = _boot()
    a.stage_send_mail(money=100, cod=0, price=130)
    _sent(a, T0)
    a.stage_send_mail(money=300, cod=0, price=330)
    _sent(a, T0 + 5, recipient="Bob")
    assert a.mail_sent_ledger() == [
        _entry(T0, money=100, postage=30, items=None),
        _entry(T0 + 5, recipient="Bob", money=300, postage=30, items=None)]

    b = _boot()
    b.stage_send_mail(money=100, cod=0, price=130)
    _send(b, at=T0)
    _confirm(b, at=T0)
    b.stage_send_mail(money=200, cod=0, price=230)
    _send(b, at=T0)
    _confirm(b, at=T0)
    assert b.mail_sent_ledger() == [_entry(T0, money=100, postage=30, items=None),
                                    _entry(T0, money=200, postage=30, items=None)]


def test_logout_and_reload_drop_pending_keep_rows_and_install_one_hook():
    """[RED] A hook with no confirm is lost at PLAYER_LOGOUT and at a reload: a later confirm
    books nothing. After a reload earlier rows persist and exactly ONE hook is installed (a new
    send writes one row, not two)."""
    a = _boot()
    _stage_measured(a)
    _send(a, at=T0)
    a.logout()
    _confirm(a, at=T0 + 1)
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()

    b = _boot()
    _stage_measured(b)
    _send(b, at=T0)
    b.reload()
    _confirm(b, at=T0 + 1)
    assert b.mail_sent_ledger() == []

    c = _boot()
    _stage_measured(c)
    _sent(c, T0)
    c.reload()
    c.stage_send_mail(money=0, cod=0, price=30)
    _sent(c, T0 + 2000, recipient="Bob")
    assert c.mail_sent_ledger() == [_entry(T0), _entry(T0 + 2000, recipient="Bob", money=0,
                                                       postage=30, items=None)]


# -- ring, errors, guard ------------------------------------------

def test_ring_is_capped_at_500_fifo():
    """[RED] 501 sends leave 500 rows, the first evicted (money 1 gone, money 2 first, 501 last)."""
    a = _boot()
    for i in range(1, 502):
        a.stage_send_mail(money=i, cod=0, price=i + 30)
        _sent(a, T0 + 10 * i)
    rows = a.mail_sent_ledger()
    assert len(rows) == 500
    assert rows[0]["money"] == 2 and rows[-1]["money"] == 501


def test_every_accessor_raising_never_propagates_and_a_later_healthy_send_lands():
    """[RED] Every send-frame accessor raising never reaches the caller of the hooked SendMail
    (the base call ran once), arms nothing, and a healthy send afterwards still lands alone."""
    a = _boot()
    a.stage_send_mail(money=500, cod=0, price=590, items=MEASURED_ITEMS, raises=True)
    _send(a, at=T0)
    assert len(a.send_mail_calls()) == 1
    _confirm(a, at=T0 + 1)
    assert a.mail_sent_ledger() == [] and "mailSentLedger" not in a.char()
    _then_healthy_send_lands_alone(a)


def test_guard_money_history_and_sendmail_base_unchanged():
    """[GUARD] The ledger adds a hook and listeners only: the base SendMail still runs with its
    arguments, and a PLAYER_MONEY right after the confirm still records the balance in the
    existing money history."""
    a = _boot()
    a.set_money(7603)
    _stage_measured(a)
    _send(a, at=T0)
    _confirm(a, at=T0 + 1)
    assert a.send_mail_calls() == [(RECIPIENT, SUBJECT, "body")]
    a.set_money(7013)
    a.player_money()
    a.flush_timers()
    money = a.char().get("money")
    last = money[max(money)] if isinstance(money, dict) else money[-1]
    assert last["copper"] == 7013


# -- 22-24: files, capability report, version ------------------------------------------------

def test_toc_lists_mail_sent_ledger_after_vendor_ledger():
    """[RED] One file for the ledger, toc-listed right after VendorLedger.lua and before
    Legacy.lua, opening with the private-namespace line; the default boot executes the toc's list
    and the ledger works."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "MailSentLedger.lua" in toc
    assert toc.index("MailSentLedger.lua") == toc.index("VendorLedger.lua") + 1
    assert toc.index("MailSentLedger.lua") < toc.index("Legacy.lua")
    text = (LUA_DIR / "MailSentLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _stage_measured(a)
    _sent(a, T0)
    assert len(a.mail_sent_ledger()) == 1


def test_forever_profile_knows_the_send_api_and_a_missing_one_is_reported():
    """[RED] The measured names are in the Forever profile and the default boot registers
    MAIL_SEND_SUCCESS (and MAIL_FAILED); a client lacking any required accessor or the
    MAIL_SEND_SUCCESS event reports `mailSentLedger` unavailable (ADR 0353) without bricking the
    addon and writes no row, while a client lacking only the optional MAIL_FAILED still captures."""
    profile = load_client_profile("forever")
    assert set(MAIL_API) <= set(profile["api"])
    a = _boot()
    a.login()
    assert a.is_registered("MAIL_SEND_SUCCESS") and a.is_registered("MAIL_FAILED")
    _refresh(a)
    assert "mailSentLedger" not in (a.unavailable() or {})

    for name in MAIL_API:
        b = _boot(absent_api=(name,))
        _refresh(b)
        assert b.db().get("chars"), "an unknown name must not brick the addon"
        assert "mailSentLedger" in (b.unavailable() or {}), name
        assert b.mail_sent_ledger() == [], name

    c = _boot(absent_events=("MAIL_SEND_SUCCESS",))
    _refresh(c)
    assert c.db().get("chars")
    assert "mailSentLedger" in (c.unavailable() or {})

    d = _boot(absent_events=("MAIL_FAILED",))
    _refresh(d)
    assert "mailSentLedger" not in (d.unavailable() or {})
    _stage_measured(d)
    _sent(d, T0)
    assert len(d.mail_sent_ledger()) == 1


def test_schema_version_is_89_and_written():
    """[RED] SCHEMA_VERSION moves past the 88 the vendor ledger took and is the version the booted
    addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 89
    assert a.db().get("v") == SCHEMA_VERSION
