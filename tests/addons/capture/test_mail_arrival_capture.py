"""Host-side specs for the Ironledger_Capture ``daysLeft``/``wasRead`` mail-arrival capture
(ADR 0270 D1/D7 — bid outcome resolution gates on mail ARRIVAL, never on collection).

RED phase (red-phase agent, ADR 0139), authoring the synthesized/ratified test plan
verbatim (see PART C File 1 of the synthesized plan). These drive the **real, unmodified**
addon through the mock WoW client (``wow_addon_harness``) and assert on what it writes to
``Ironledger_CaptureDB``. The harness's D8 fix (``tests/wow_addon_harness.py`` — see its
``set_inbox``/``GetInboxHeaderInfo``/``MOCK_ADD_INBOX_MAIL`` docstrings) already lands, so
what reds here is the ADDON, not the harness.

What ADR 0270 D1/D7 pins (Decision — Capture):
  * ``captureMailReceived(index, itemIndex, ts)`` destructures the 7th (``daysLeft``) AND
    9th (``wasRead``) returns of the ``GetInboxHeaderInfo(index)`` call it ALREADY makes,
    and stores them on the entry as ``daysLeft``/``wasRead``. Entry shape: 0243's 6 keys
    (``ts, sender, itemId, name, qty, subject``) -> 8.
  * ``captureMailMoney(index, ts)`` does the identical two-field destructure from the SAME
    call. Entry shape: 0202's 5 keys -> 7.
  * Literal storage — a genuinely nil ``daysLeft``/``wasRead`` (a pre-bump client reading,
    or in this harness a spec that stages ``days_left=None``) must reach the entry as a
    GENUINELY ABSENT key, never coerced to a fallback value inside the addon (ruling S1 —
    the harness supplies the backward-compatible default; the addon does literal
    passthrough).
  * ``SCHEMA_VERSION`` 51 -> 52 (0269 shipped and already took 51).
  * The ADR 0247 double-capture fingerprint (``sender|subject|itemId|count``) is NOT
    extended with the new fields — ring caps, the ``itemId == nil`` money-only gate, and the
    shared-``ts`` multi-attachment path are all untouched.

Every [RED] spec reds for the right reason: today ``captureMailReceived``/
``captureMailMoney`` destructure only through ``subject``/``cod`` — ``daysLeft``/``wasRead``
are never read at all — so a captured entry is missing both keys regardless of what the
(now-fixed) harness serves, and an assertion pinning a REAL staged value against the entry
fails. (Two specs — ``test_days_left_explicit_none_reaches_the_entry_as_absent`` and
``test_was_read_absent_defaults_to_none`` — pin an "entry has no key" outcome that would be
trivially, wrongly true against ANY unmodified addon regardless of the feature; each carries
a companion real-value assertion in the SAME mail set so the test still reds for the
feature-missing reason today, per the plan's own framing: "This is the test D8 exists for.")
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}
MALACHITE = {"item_id": 774, "name": "Malachite", "qty": 2}
TIGERSEYE = {"item_id": 818, "name": "Tigerseye", "qty": 1}

WON_COPPER_SUBJECT = "Auction won: Copper Ore"


# ── happy path: one collect, daysLeft + wasRead ride the entry ────────────────
def test_take_inbox_item_entry_includes_days_left_and_was_read():
    """[RED] Collecting one attachment via TakeInboxItem appends an entry carrying the
    staged ``daysLeft``/``wasRead`` alongside the pre-existing 6 keys, unchanged. Reds
    now: captureMailReceived does not read daysLeft/wasRead, so both are absent from
    the entry and the equality assertions fail."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT, "items": [COPPER],
                  "days_left": 29.5, "was_read": True}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399: committed on the server's ack
    mr = a.mail_received()
    assert len(mr) == 1
    assert mr[0] == {
        "ts": 1749760000, "sender": "Alt", "itemId": 2770, "name": "Copper Ore",
        "qty": 8, "subject": WON_COPPER_SUBJECT, "daysLeft": 29.5, "wasRead": True,
    }


def test_take_inbox_money_entry_includes_days_left_and_was_read():
    """[RED] Collecting a money-only mail via TakeInboxMoney appends a ``mailMoney``
    entry carrying the staged ``daysLeft``/``wasRead`` alongside the pre-existing 5
    keys. Reds now: captureMailMoney does not read daysLeft/wasRead."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alliance Auction House", "money": 693,
                  "subject": "Auction successful: Widget", "items": [],
                  "days_left": 29.84391212463379, "was_read": False}])
    a.take_inbox_money(1)
    a.confirm_money()    # ADR 0404: the receipt is booked on the balance rise
    mm = a.mail_money()
    assert len(mm) == 1
    assert mm[0] == {
        "ts": 1000, "sender": "Alliance Auction House", "money": 693,
        "subject": "Auction successful: Widget", "cod": 0,
        "daysLeft": 29.84391212463379, "wasRead": False,
    }


# ── AutoLootMailItem: every item of one collect shares the mail's ONE header ──
def test_auto_loot_multi_item_entries_share_one_days_left_and_was_read():
    """[RED] AutoLootMailItem collects ALL of one mail's attachments at once; each of
    the resulting entries carries the SAME ``daysLeft`` AND the same ``ts`` (0129
    gotcha 2, preserved). Reds now: daysLeft is absent from every entry."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT,
                  "items": [COPPER, MALACHITE, TIGERSEYE], "days_left": 29.8}])
    a.auto_loot_mail(1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 3
    assert all(e["ts"] == 1749760000 for e in mr)
    assert all(e.get("daysLeft") == 29.8 for e in mr)


# ── the harness must serve distinct staged values, not a hardcoded 30 ─────────
def test_harness_serves_distinct_staged_days_left_not_hardcoded_30():
    """[RED] Two mails staged with genuinely DIFFERENT ``days_left`` readings (the R3
    snapshot values) must produce two entries carrying DIFFERENT ``daysLeft``. Reds
    now: captureMailReceived never reads daysLeft at all, so both entries have it
    absent (``None == None``), not merely equal-by-coincidence to a hardcoded 30."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Alliance Auction House", "subject": "Auction successful: Tin Ore",
         "items": [{"item_id": 2840, "name": "Tin Ore", "qty": 2}], "days_left": 29.93483734130859},
        {"sender": "Alliance Auction House", "subject": "Auction successful: Boar Meat",
         "items": [{"item_id": 4655, "name": "Chunk of Boar Meat", "qty": 2}], "days_left": 29.80254554748535},
    ])
    a.take_inbox_item(1, 1)
    a.take_inbox_item(2, 1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 2
    assert mr[0].get("daysLeft") != mr[1].get("daysLeft")
    assert mr[0].get("daysLeft") == 29.93483734130859
    assert mr[1].get("daysLeft") == 29.80254554748535


# ── S1 key-presence default: days_left omitted -> 30 (back-compat) ────────────
def test_days_left_absent_defaults_to_30_for_specs_that_omit_it():
    """[RED] A spec that stages a mail with no ``days_left`` key at all (every
    pre-0270 spec in the suite) must still see the entry carry ``daysLeft == 30`` —
    the harness's byte-compatible default (ruling S1). Reds now: the entry has no
    daysLeft key at all (the addon doesn't capture it), so ``None != 30``."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT, "items": [COPPER]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 1
    assert mr[0].get("daysLeft") == 30


# ── S1 key-presence default: days_left explicit None -> genuine nil (D4's case) ─
def test_days_left_explicit_none_reaches_the_entry_as_absent():
    """[RED] Staging ``{"days_left": None}`` must serve a GENUINE Lua nil through to
    the entry — the entry carries NO ``daysLeft`` key at all. This is the test D8
    exists for: without the harness's key-presence mechanism (a literal ``m.daysLeft
    or 30`` in Lua would make this unstageable), a genuinely nil daysLeft could never
    be distinguished from "unset". A companion mail in the SAME collect, staged with
    a REAL days_left, proves the addon capture itself is what's under test here (an
    "absent key" assertion alone would trivially, wrongly pass against ANY
    unmodified addon) — reds now on the companion's real-value assertion, since
    captureMailReceived doesn't read daysLeft at all yet."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Alt", "subject": "control", "items": [COPPER], "days_left": 29.9},
        {"sender": "Alt", "subject": "nil case", "items": [MALACHITE], "days_left": None},
    ])
    a.take_inbox_item(1, 1)
    a.take_inbox_item(2, 1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 2
    assert mr[0].get("daysLeft") == 29.9          # real value captured
    assert "daysLeft" not in mr[1]                 # genuine nil -> genuinely absent key


# ── S4: was_read absent (or explicit None) -> None, no fabricated default ─────
def test_was_read_absent_defaults_to_none():
    """[RED] A mail staged with no ``was_read`` key must see its entry carry NO
    ``wasRead`` key (S4 — the harness must not fabricate a read-state a spec never
    staged). A companion mail staged WITH a real ``was_read`` value proves the addon
    capture is under test (the "absent" half alone would trivially, wrongly pass
    against any unmodified addon) — reds now on the companion's real-value
    assertion, since captureMailReceived doesn't read wasRead at all yet."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Alt", "subject": "control", "items": [COPPER], "was_read": True},
        {"sender": "Alt", "subject": "unset", "items": [MALACHITE]},
    ])
    a.take_inbox_item(1, 1)
    a.take_inbox_item(2, 1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 2
    assert mr[0].get("wasRead") is True            # real value captured
    assert "wasRead" not in mr[1]                   # never staged -> genuinely absent key


# ── schema version ratchet ────────────────────────────────────────────────────
def test_schema_version_ratchet_54():
    """ADR 0288 (own-auction endings ledger) advances SCHEMA_VERSION 53 -> 54.
    login() writes the DB (via the capture cascade), so the top-level ["v"] is
    observable and equals the addon's own SCHEMA_VERSION (parsed live from source by
    the harness, so this pin auto-follows the bump rather than hard-coding a
    number)."""
    a = load_addon()
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION
    assert SCHEMA_VERSION >= 54


# ── GUARD: the 0247 double-capture fingerprint is NOT extended with the new fields ─
def test_double_capture_guard_unaffected_by_new_fields():
    """[GUARD] Retrying TakeInboxItem over the SAME unchanged slot (no clearing event
    between calls), with daysLeft/wasRead staged, must still append ONE entry — the
    ADR 0247 fingerprint (``sender|subject|itemId|count``) is not extended with the
    new fields, so this behavior is unaffected by ADR 0270 either way. Passes today
    (the pre-existing guard already suppresses identical retries) and must stay
    green once daysLeft/wasRead capture lands."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT, "items": [COPPER],
                  "days_left": 29.5, "was_read": True}])
    a.take_inbox_item(1, 1)
    a.take_inbox_item(1, 1)   # retry, same unchanged slot, nothing between
    a.confirm_collected()     # ADR 0399: one pending slot, one committed row
    mr = a.mail_received()
    assert len(mr) == 1
