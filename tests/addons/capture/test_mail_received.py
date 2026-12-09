"""Host-side specs for the Ironledger_Capture ``["mailReceived"]`` received-mail item-inflow
capture (ADRs 0129 / 0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert on
what it writes to ``Ironledger_CaptureDB``.

What ADR 0129 pins (Decision + Capture protocol + gotchas):
  * A new append-only ``["mailReceived"]`` array, one entry per ITEM per collect action,
    ``{ts, sender, itemId, name, qty}``, populated by SECURE POST-HOOKS on the two calls the
    UI makes to collect a mail attachment — ``TakeInboxItem(index, itemIndex)`` (one
    attachment) and ``AutoLootMailItem(index)`` (ALL of one mail's attachments at once).
  * On each collect: read ``GetInboxItem(index, itemIndex)`` → ``name, itemID, _, count`` and
    ``GetInboxHeaderInfo(index)`` (sender = Classic arg 3); resolve
    ``itemId = itemID or itemIdFromLink(GetInboxItemLink(index, itemIndex))``. Append ONLY
    when ``itemId ~= nil`` — a money-only mail has no item slot (``GetInboxItem`` returns
    nil), so it produces NO row (gotcha 1; Journalator ``BasicMailReceived`` covers the cash
    leg).
  * ``AutoLootMailItem(index)`` takes only ``(index)`` — the hook iterates the mail's
    attachment slots and records EACH non-nil item as its OWN entry with the SAME ``ts``
    (gotcha 2).
  * ``SCHEMA_VERSION`` bumps 33 → 34; ``["mailReceived"]`` is a FIFO ring capped at
    ``MAIL_RECEIVED_CAP`` (1000).

Every spec reds for the right reason: today the addon installs no ``TakeInboxItem`` /
``AutoLootMailItem`` hooks, so calling them is a client-faithful no-op — nothing is written,
``mail_received()`` stays empty, and the version stays 33.
"""
from __future__ import annotations

from tests.suite_defaults import GAME, REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# ADR 0129 addon cap constant (FIFO ring on ["mailReceived"]). Pinned here as the loop bound
# for the eviction test; the implementer sets `MAIL_RECEIVED_CAP = 1000` in the addon.
MAIL_RECEIVED_CAP = 1000

# A copper-ore mail from an alt — the canonical item-inflow the ADR names.
COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}
MALACHITE = {"item_id": 774, "name": "Malachite", "qty": 2}
TIGERSEYE = {"item_id": 818, "name": "Tigerseye", "qty": 1}


# ── schema version ────────────────────────────────────────────────────────────
def test_schema_version_is_36():
    """ADR 0129 (received-mail item facet) bumped SCHEMA_VERSION 33 → 34; ADR 0115
    (respec history) advanced it to 35; ADR 0123 (guild membership + roster) advances
    it further, 35 → 36. A collect writes the DB (via entry()), so the top-level
    ["v"] is observable; bumped by each new facet's green phase alongside the
    sibling pins."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "items": [COPPER]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399: the row (and the DB write) lands on the server's ack
    assert a.db().get("v") == SCHEMA_VERSION


# ── TakeInboxItem: one attachment → one entry, fields pinned ──────────────────
def test_take_inbox_item_appends_one_entry_with_fields():
    """Collecting one attachment via TakeInboxItem appends exactly one entry carrying
    {ts, sender, itemId, name, qty} snapshotted at collect time. Reds now: no hook, so
    mail_received() is empty."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Alt", "items": [COPPER]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399: committed on the server's ack
    mr = a.mail_received()
    assert len(mr) == 1
    e = mr[0]
    assert e["ts"] == 1749760000
    assert e["sender"] == "Alt"
    assert e["itemId"] == 2770
    assert e["name"] == "Copper Ore"
    assert e["qty"] == 8


def test_multiple_take_inbox_item_collects_append_in_order():
    """Successive TakeInboxItem collects append in call order — an append-only ledger, never
    reordered."""
    a = load_addon()
    for i, it in enumerate([COPPER, MALACHITE, TIGERSEYE], start=1):
        a.set_time(1000 + i)
        a.set_inbox([{"sender": "Alt", "items": [it]}])
        a.take_inbox_item(1, 1)
        a.confirm_collected()    # ADR 0399: each collect is acked before the next
    mr = a.mail_received()
    assert [e["itemId"] for e in mr] == [2770, 774, 818]
    assert [e["ts"] for e in mr] == [1001, 1002, 1003]


def test_sender_captured_from_inbox_header_info():
    """The sender is read from GetInboxHeaderInfo (Classic arg 3), not from the item — a
    distinct sender per mail rides onto its entry."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Thaelis", "items": [COPPER]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399
    assert a.mail_received()[0]["sender"] == "Thaelis"


def test_item_id_resolved_from_link_when_get_inbox_item_id_nil():
    """When GetInboxItem returns a nil itemID (some Classic reads), the id falls back to
    itemIdFromLink(GetInboxItemLink(...)) — the entry still lands with the resolved id."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([{"sender": "Alt", "items": [
        {"item_id": None, "name": "Copper Ore", "qty": 5,
         "link": "|Hitem:2770:0|h[Copper Ore]|h"}]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 1
    assert mr[0]["itemId"] == 2770


# ── money-only mail → NO entry (gotcha 1) ─────────────────────────────────────
def test_money_only_mail_take_appends_no_entry():
    """A money-only mail has no item slot: GetInboxItem returns nil → the hook appends NO row
    (gotcha 1; Journalator BasicMailReceived covers the cash leg). Collect a money-only mail
    AND an item mail; only the item lands — proving the gate (not just that nothing captured,
    which would pass trivially in the red phase)."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Auction House", "money": 50000, "items": []},   # money-only
        {"sender": "Alt", "items": [COPPER]},                        # a real item attachment
    ])
    a.take_inbox_item(1, 1)   # money-only slot → GetInboxItem nil → NO row (gotcha 1)
    a.take_inbox_item(2, 1)   # the item → one row
    a.confirm_collected()     # ADR 0399: the ack commits the pending item slot only
    assert [e["itemId"] for e in a.mail_received()] == [2770]   # money-only skipped


def test_money_only_mail_auto_loot_appends_no_entry():
    """AutoLootMailItem on a money-only mail appends nothing (no non-nil item slot to iterate);
    auto-looting an item mail after it still lands only the item — the money-only leg is
    skipped (gotcha 1). Pairing the two makes this red now (nothing captured yet) rather than
    pass trivially on emptiness."""
    a = load_addon()
    a.set_time(1000)
    a.set_inbox([
        {"sender": "Auction House", "money": 50000, "items": []},   # money-only
        {"sender": "Alt", "items": [MALACHITE]},                     # a real item attachment
    ])
    a.auto_loot_mail(1)   # money-only → NO row
    a.auto_loot_mail(2)   # the item → one row
    a.confirm_collected()     # ADR 0399
    assert [e["itemId"] for e in a.mail_received()] == [774]     # money-only skipped


# ── AutoLootMailItem: N attachments → N entries, same ts (gotcha 2) ───────────
def test_auto_loot_mail_appends_one_entry_per_item_sharing_ts():
    """AutoLootMailItem collects ALL of one mail's attachments at once (only takes `index`).
    The hook records each non-nil item as its OWN entry, all sharing the SAME ts (gotcha 2)."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_inbox([{"sender": "Alt", "items": [COPPER, MALACHITE, TIGERSEYE]}])
    a.auto_loot_mail(1)
    a.confirm_collected()    # ADR 0399
    mr = a.mail_received()
    assert len(mr) == 3
    assert {e["itemId"] for e in mr} == {2770, 774, 818}
    assert all(e["ts"] == 1749760000 for e in mr)   # one collect action, one ts
    assert all(e["sender"] == "Alt" for e in mr)
    by_id = {e["itemId"]: e for e in mr}
    assert by_id[2770]["qty"] == 8
    assert by_id[774]["qty"] == 2


# ── FIFO ring: evicts oldest at MAIL_RECEIVED_CAP ─────────────────────────────
def test_ring_evicts_oldest_at_cap():
    """The ["mailReceived"] ring is FIFO-capped at MAIL_RECEIVED_CAP: collecting past the cap
    evicts the oldest entry, holding length at the cap (loop one past the cap).

    Each iteration fires MAIL_INBOX_UPDATE (the server's ack) before the collect, so the
    ADR 0247 per-slot double-capture guard sees a genuinely fresh slot occupancy each time —
    i.e. these are CAP+1 distinct collects, not one attachment re-read CAP+1 times (which the
    guard now suppresses to a single row). This is the real per-collect cadence; without the
    ack the guard would correctly collapse the loop to len==1."""
    a = load_addon()
    for i in range(1, MAIL_RECEIVED_CAP + 2):        # one past the cap
        a.set_time(1000 + i)
        # ADR 0404 R1: an identical hook inside the window is a retry, so each collect is a
        # distinct mail (a distinct quantity) and commits on its own bag rise.
        a.set_inbox([{"sender": "Alt", "items": [dict(COPPER, qty=i)]}])
        a.take_inbox_item(1, 1)
        a.confirm_collected(1, 1)                    # ADR 0404: the delivery commits it
    mr = a.mail_received()
    assert len(mr) == MAIL_RECEIVED_CAP
    assert mr[0]["ts"] == 1000 + 2                   # the very first (ts 1001) was evicted
    assert mr[-1]["ts"] == 1000 + (MAIL_RECEIVED_CAP + 1)


# ── cross-pipeline: addon emit → real ingest parser ───────────────────────────
def test_addon_output_feeds_the_real_ingest_parser():
    """The addon's ``["mailReceived"]`` emit shape feeds ``mail_received_from_chars`` directly
    (addon-logic + ingest pinned together). Lazy import so this test reds with ImportError
    while the module is absent; every other spec reds on the absent hook.

    Identity is ``tail_ordinal`` — 1-based within the character's
    ``(scan_ts, sender, item_id, qty)`` CONTENT group and counted from the group's END — never
    the array position (ADR 0203, restoring the 0108/0116/0124 rule; the ring evicts from the
    front and a rename relocates a foreign character's rows into the same position space, so a
    position is a coordinate, not an identity). The tail anchor is ADR 0203's 2026-09-06
    amendment: the addon's ring only ever evicts from the FRONT, so a stored group is always a
    SUFFIX of the true group and only a count measured from the tail is stable.

    These two collects differ in every content field, so each opens its OWN group, and a group
    of one is ordinal 1 either way. That is the discriminating assertion: a naive global counter
    would emit [1, 2]."""
    from ironledger.ingest.capture.mail_received import mail_received_from_chars

    a = load_addon()
    a.set_time(1749000000)
    a.set_inbox([{"sender": "Alt", "items": [COPPER]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399
    a.set_time(1749000100)
    a.set_inbox([{"sender": "Guildie", "items": [{"item_id": 4306, "name": "Silk Cloth",
                                                  "qty": 20}]}])
    a.take_inbox_item(1, 1)
    a.confirm_collected()    # ADR 0399

    rows = mail_received_from_chars(a.db()["chars"], GAME)
    assert len(rows) == 2
    assert [r["tail_ordinal"] for r in rows] == [1, 1]
    assert "seq" not in rows[0]  # the position column is dropped, not merely de-keyed
    first = rows[0]
    assert (first["realm"], first["name"]) == (REALM, "Bob")
    assert first["scan_ts"] == 1749000000
    assert first["sender"] == "Alt"
    assert first["item_id"] == 2770
    assert first["item_name"] == "Copper Ore"
    assert first["qty"] == 8
    assert rows[1]["sender"] == "Guildie"
    assert rows[1]["item_id"] == 4306
