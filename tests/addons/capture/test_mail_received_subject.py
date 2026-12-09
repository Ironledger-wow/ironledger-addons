"""Host-side specs for the Ironledger_Capture ``["mailReceived"]`` subject capture
(ADR 0243 — held-bid outcome resolution from mail).

RED phase (red-phase agent, ADR 0139), authoring the synthesized/ratified test plan
verbatim. These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on what it writes to ``Ironledger_CaptureDB``.

What ADR 0243 §1 pins (Decision — Capture):
  * ``captureMailReceived(index, itemIndex, ts)`` destructures ``subject`` from the
    ``GetInboxHeaderInfo(index)`` call it ALREADY makes for ``sender`` (the exact
    field ``captureMailMoney`` — ADR 0202 — already keeps from the SAME call), and
    stores it on the entry. Entry shape becomes ``{ts, sender, itemId, name, qty,
    subject}``.
  * ``SCHEMA_VERSION`` 46 -> 47; addon ``.toc`` 4.8.0 -> 4.9.0.
  * Every other 0129 behaviour (the ``itemId == nil`` money-only gate, the shared-ts
    multi-attachment gotcha, the FIFO ring eviction) is UNCHANGED — subject rides
    along, it does not gate or reshape anything else.

Every spec reds for the right reason: today ``captureMailReceived`` does not
destructure ``subject`` at all, so every captured entry is missing the key — a dict
comparison / membership assertion against the ratified 6-key entry shape fails.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# Mirrors test_addon_mail_received.py's own pin (that file predates 0243, so its own
# ring-cap constant is untouched by this ADR).
MAIL_RECEIVED_CAP = 1000

COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}
MALACHITE = {"item_id": 774, "name": "Malachite", "qty": 2}
TIGERSEYE = {"item_id": 818, "name": "Tigerseye", "qty": 1}

WON_COPPER_SUBJECT = "Auction won: Copper Ore"


# ── happy path: one collect, subject rides the entry ───────────────────────────
def test_take_inbox_item_entry_includes_subject_from_header():
    """Collecting one attachment via TakeInboxItem appends an entry carrying the
    mail's subject alongside the existing fields — the whole 6-key shape, exact.
    Reds now: captureMailReceived does not read subject, so the entry is missing
    the key and the dict comparison fails."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT, "items": [COPPER]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399: committed on the server's ack
    mr = a.mail_received()
    assert len(mr) == 1
    assert mr[0] == {
        "ts": 1749760000, "sender": "Alt", "itemId": 2770, "name": "Copper Ore",
        "qty": 8, "subject": WON_COPPER_SUBJECT,
        # ADR 0270 D1 widened the entry: this spec stages no `days_left`, so the
        # harness serves its back-compat default (30.0). `wasRead` stays ABSENT —
        # its default is None, which reaches Lua as nil and omits the key.
        "daysLeft": 30.0,
    }


# ── AutoLootMailItem: every item of one collect shares the mail's ONE subject ──
def test_auto_loot_mail_multi_item_entries_share_one_subject():
    """AutoLootMailItem collects ALL of one mail's attachments at once; each of the
    resulting entries carries the SAME subject (one mail, one subject) alongside
    the pre-existing shared-ts gotcha (ADR 0129 gotcha 2). Reds now: subject is
    absent from every entry."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT,
                  "items": [COPPER, MALACHITE, TIGERSEYE]}])
    a.auto_loot_mail(1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 3
    assert all(e["ts"] == 1749760000 for e in mr)
    assert all(e.get("subject") == WON_COPPER_SUBJECT for e in mr)


# ── money-only slot: itemId == nil guard still fires (gotcha 1 unregressed) ────
def test_money_only_slot_still_appends_no_item_row():
    """A money-only mail (no item slot) still appends NO ``mailReceived`` row even
    when a subject is present on the header (gotcha 1 unregressed by this ADR) —
    and the real item collect that follows still carries its subject. Reds now on
    the subject assertion; the gate itself is unaffected (would already pass)."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Auction House", "money": 50000,
         "subject": "Auction successful: Widget", "items": []},   # money-only
        {"sender": "Alt", "subject": WON_COPPER_SUBJECT, "items": [COPPER]},
    ])
    a.take_inbox_item(1, 1)   # money-only slot -> NO row (gotcha 1, unchanged)
    a.take_inbox_item(2, 1)   # the item -> one row, carrying its own subject
    a.confirm_collected()     # ADR 0399
    mr = a.mail_received()
    assert [e["itemId"] for e in mr] == [2770]        # money-only skipped, as before
    assert mr[0].get("subject") == WON_COPPER_SUBJECT


# ── FIFO ring eviction: unaffected by the new field ─────────────────────────────
def test_ring_eviction_at_cap_unaffected_by_subject_field():
    """The ``["mailReceived"]`` ring is still FIFO-capped at MAIL_RECEIVED_CAP with
    subject present on every entry — eviction still trims from the front, and the
    surviving entries still carry their subject. Reds now on the subject
    assertion; the eviction mechanics themselves are unaffected (would already
    pass)."""
    a = load_addon()
    for i in range(1, MAIL_RECEIVED_CAP + 2):        # one past the cap
        a.set_time(1000 + i)
        # ADR 0404 R1: each collect is a distinct mail (a distinct quantity); an identical hook
        # inside the window is a retry and arms nothing.
        a.set_inbox([{"sender": "Alt", "subject": WON_COPPER_SUBJECT,
                      "items": [dict(COPPER, qty=i)]}])
        a.take_inbox_item(1, 1)
        a.confirm_collected(1, 1)                     # ADR 0404: the delivery commits it
    mr = a.mail_received()
    assert len(mr) == MAIL_RECEIVED_CAP
    assert mr[0]["ts"] == 1000 + 2                    # the very first (ts 1001) evicted
    assert mr[-1]["ts"] == 1000 + (MAIL_RECEIVED_CAP + 1)
    assert mr[-1].get("subject") == WON_COPPER_SUBJECT


# ── schema version ratchet ────────────────────────────────────────────────────
def test_schema_version_ratchet_47():
    """ADR 0243 (mailReceived subject capture) advances SCHEMA_VERSION 46 -> 47.
    login() writes the DB (via the capture cascade), so the top-level ["v"] is
    observable and equals the addon's own SCHEMA_VERSION (parsed live from source
    by the harness, so this pin auto-follows the bump rather than hard-coding a
    number — mirrors test_addon_mail_money.py::test_schema_version_ratchet).
    A green invariant, not a red: it documents that this facet advanced the
    version, and stays true whatever the source currently says."""
    a = load_addon()
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION
