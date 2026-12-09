"""Host-side specs for the Ironledger_Capture ``["mailMoney"]`` cash-mail receipt capture
(ADRs 0202 / 0203 / 0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert on
what it writes to ``Ironledger_CaptureDB``.

What ADR 0202 pins (Decision + Capture protocol):
  * A new append-only ``["mailMoney"]`` array — one entry per CASH collect action,
    ``{ts, sender, money, subject, cod}`` — populated by a SECURE POST-HOOK on
    ``TakeInboxMoney(index)`` (the sole call that moves cash out of a mail; ``OpenAllMail``
    routes through it, so the one hook covers both the manual coin button and mass-collect).
  * On each collect the hook reads ``GetInboxHeaderInfo(index)`` whose Classic return order is
    ``packageIcon, stationeryIcon, sender, subject, money, CODAmount, daysLeft, itemCount`` —
    so sender=arg3, subject=arg4, money=arg5, cod=arg6. It captures the WHOLE header (not bare
    money) — the subject is load-bearing for a future 0065 in-transit match.
  * GATE: if ``money`` is nil or 0 the hook appends NOTHING (a money-only receipt is scoped to
    ``money > 0``; the mailMoney analog of 0129's item gate).
  * ``ts`` defaults to the hook-time ``time()`` (``TakeInboxMoney`` takes only ``(index)`` —
    no per-attachment iteration, unlike ``TakeInboxItem(index, itemIndex)``).
  * CONTENT-KEYED per ADR 0203: two IDENTICAL same-second receipts produce TWO array entries
    (disambiguated downstream by an ordinal derived from array order — at the addon layer that
    just means both are appended, order preserved; NO dedup here).
  * FIFO cap: the ring is capped at a new constant ``MAIL_MONEY_CAP`` (1000, mirroring
    ``MAIL_RECEIVED_CAP``); once it exceeds the cap the oldest entry is dropped.
  * Guarded install: the hook installs only when BOTH ``TakeInboxMoney`` and ``hooksecurefunc``
    exist (exactly like 0129's ``TakeInboxItem`` install).
  * ``SCHEMA_VERSION`` bumps 43 → 44 for the new facet.

Every behavioral spec reds for the right reason: today the addon installs no ``TakeInboxMoney``
hook, so calling it is a client-faithful no-op — nothing is written and ``mail_money()`` stays
empty. (The version-ratchet spec is a green invariant that auto-follows the harness-parsed
``SCHEMA_VERSION``; see its docstring.)
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# ADR 0202 addon cap constant (FIFO ring on ["mailMoney"], mirroring MAIL_RECEIVED_CAP=1000).
# Pinned here as the loop bound for the eviction test; the implementer sets
# `MAIL_MONEY_CAP = 1000` in the addon. Mirrors test_addon_mail_received.py's MAIL_RECEIVED_CAP.
MAIL_MONEY_CAP = 1000

# An item mail from an alt — used only to prove the cash and item facets are disjoint.
COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}


# ── schema version ratchet ────────────────────────────────────────────────────
def test_schema_version_ratchet():
    """ADR 0202 (cash-mail receipt facet) advances SCHEMA_VERSION 43 → 44. login() writes the
    DB (via the capture cascade), so the top-level ["v"] is observable and equals the addon's
    own SCHEMA_VERSION (parsed live from source by the harness, so this pin auto-follows the
    bump rather than hard-coding a number — mirrors test_addon_skill_events.py's version pin.
    A green invariant, not a red: it documents that this facet advanced the version."""
    a = load_addon()
    a.login()                                   # runs entry() → creates/stamps the DB
    assert a.db().get("v") == SCHEMA_VERSION


# ── happy path: money-only cash mail → one receipt ────────────────────────────
def test_take_inbox_money_appends_one_receipt_with_fields():
    """Collecting the cash leg of one money-only mail via TakeInboxMoney appends exactly one
    ["mailMoney"] entry carrying {ts, sender, money} snapshotted at collect time. Reds now: no
    hook, so mail_money() is empty."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Auction House", "money": 50000, "items": []}])
    a.take_inbox_money(1)
    a.confirm_money()       # ADR 0404: booked on the balance rise, stamped with the hook's ts
    mm = a.mail_money()
    assert len(mm) == 1
    e = mm[0]
    assert e["ts"] == 1749760000
    assert e["sender"] == "Auction House"
    assert e["money"] == 50000


# ── whole-header capture: sender / money / subject / cod ──────────────────────
def test_receipt_captures_full_header_not_bare_money():
    """The hook reads the WHOLE GetInboxHeaderInfo header — sender(3), subject(4), money(5),
    cod(6) — not just money (ADR 0202). A mail with a DISTINCT subject and a NONZERO cod lands
    an entry carrying all four fields at their correct arg positions; the subject is load-
    bearing for a future 0065 in-transit match (two mails from one sender for one sum are
    otherwise indistinguishable). Reds now: no hook."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Thaelis", "money": 12345,
                  "subject": "Auction won: Copper Ore", "cod": 250, "items": []}])
    a.take_inbox_money(1)
    a.confirm_money()       # ADR 0404: booked on the balance rise
    mm = a.mail_money()
    assert len(mm) == 1
    e = mm[0]
    assert e["sender"] == "Thaelis"
    assert e["money"] == 12345
    assert e["subject"] == "Auction won: Copper Ore"   # arg 4, not confused with sender/money
    assert e["cod"] == 250                             # arg 6 (CODAmount), read distinctly


# ── money==0 gate (the mailMoney analog of 0129's item gate) ──────────────────
def test_money_zero_receipt_appends_nothing_gate():
    """A receipt whose header money is 0 appends NOTHING — a money-only receipt is scoped to
    money > 0 (ADR 0202, mirroring Journalator's own gate). Collect a money==0 mail AND a real
    cash mail; only the real one lands — proving the gate fires (not just that nothing was
    captured, which would pass trivially while the hook is absent). Reds now: no hook, so even
    the real cash mail lands nothing."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Guildie", "money": 0, "items": []},             # money==0 → gated out
        {"sender": "Auction House", "money": 50000, "items": []},   # real cash → one receipt
    ])
    a.take_inbox_money(1)   # money==0 → arms nothing (the gate)
    a.take_inbox_money(2)   # real cash → one pending receipt
    a.confirm_money()       # ADR 0404: the balance rise books it (a zero-money mail pays nothing)
    assert [e["money"] for e in a.mail_money()] == [50000]   # the zero-money receipt skipped


# ── ADR 0404 R1: two identical same-second receipts arm ONE entry ────────────
def test_two_identical_same_second_receipts_append_one_entry():
    """ADR 0404 R1 (superseding ADR 0203's two-entry rule at the addon layer): two receipts
    identical in every compared field (sender, money, subject, cod, countdown, invoice)
    collected in the SAME second arm ONE pending receipt, so one balance rise books one entry
    and the second rise books nothing (the documented floor; the Open All restart re-hooks the
    same mail, and a retry cannot be told from a twin). The ingest still keys ``mailMoney`` by
    content + tail ordinal."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([
        {"sender": "Auction House", "money": 30000, "items": []},
        {"sender": "Auction House", "money": 30000, "items": []},   # a second, identical mail
    ])
    a.take_inbox_money(1)
    a.take_inbox_money(2)
    a.confirm_money()
    mm = a.mail_money()
    assert len(mm) == 1
    assert [e["sender"] for e in mm] == ["Auction House"]
    assert [e["money"] for e in mm] == [30000]
    assert [e["ts"] for e in mm] == [1749760000]


# ── FIFO ring: evicts oldest at MAIL_MONEY_CAP ────────────────────────────────
def test_ring_evicts_oldest_at_cap():
    """The ["mailMoney"] ring is FIFO-capped at MAIL_MONEY_CAP: collecting past the cap evicts
    the oldest entry, holding length at the cap (loop one past the cap). Reds now: no hook, so
    the ring never grows at all."""
    a = load_addon()
    for i in range(1, MAIL_MONEY_CAP + 2):           # one past the cap
        a.set_time(1000 + i)
        # ADR 0404 R1: a distinct amount per iteration (an identical receipt inside the window
        # is a retry), and each receipt is booked by its own balance rise.
        a.set_inbox([{"sender": "Auction House", "money": 100 + i, "items": []}])
        a.take_inbox_money(1)
        a.confirm_money()
    mm = a.mail_money()
    assert len(mm) == MAIL_MONEY_CAP
    assert mm[0]["ts"] == 1000 + 2                    # the very first (ts 1001) was evicted
    assert mm[-1]["ts"] == 1000 + (MAIL_MONEY_CAP + 1)


# ── disjoint facets / guarded install ─────────────────────────────────────────
def test_cash_and_item_facets_are_disjoint():
    """The two mail-collect facets are disjoint: collecting an ITEM via the 0129 path
    (TakeInboxItem) writes only ["mailReceived"], never ["mailMoney"]; collecting CASH via the
    0202 path (TakeInboxMoney) writes only ["mailMoney"], never ["mailReceived"]. Pairing the
    two proves the disjointness AND reds for the right reason — the item leg is captured today
    (0129 shipped) but the cash leg is not (the TakeInboxMoney hook is not installed), so the
    mail_money assertion fails while the mail_received one holds. (Not a trivial-emptiness
    pass.)"""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Alt", "money": 0, "items": [COPPER]},           # item-only mail (0129)
        {"sender": "Auction House", "money": 50000, "items": []},   # cash-only mail (0202)
    ])
    a.take_inbox_item(1, 1)     # 0129 path → one mailReceived row, and NOTHING in mailMoney
    a.take_inbox_money(2)       # 0202 path → one mailMoney row, and NOTHING in mailReceived
    a.confirm_collected(1, 1)   # ADR 0404: the item leg commits on the bag rise
    a.confirm_money(2)          # ADR 0404: the cash leg commits on the balance rise
    # The item leg lands exactly one row and no cash row; the cash leg lands exactly one row
    # and no item row. The mail_money assertion is the red-bearing one — empty until the hook
    # lands — while mail_received holds today (0129 shipped), so this reds for the right reason.
    assert [e["itemId"] for e in a.mail_received()] == [2770]   # item leg captured (0129)
    assert [e["money"] for e in a.mail_money()] == [50000]      # cash leg captured (0202)
