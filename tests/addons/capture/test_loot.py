"""Host-side specs for the Ironledger_Capture ``["loot"]`` ledger, NARROWED to create-only
(ADRs 0070/0158/0160).

ADR 0160 (the deferred remainder of ADR 0158's cutover) narrows ``captureLoot`` to emit
``src='create'`` (crafted output) rows ONLY: the ``src='create'`` path is unique to
Ironledger_Capture (`loot_totals()`'s created side; the retired recipe_pnl consumed it too),
so it must survive byte-for-byte. The ``src='loot'`` / ``src='pushed'`` gathered/looted inflow (now
canonical in ``journal_loot``) is RETIRED in every context — plain pickup, gathered, vendor-buy,
mail attachment. With it go the gather-method classification (it only ever tagged ``src='loot'``)
and the ``merchantOpen`` / ``mailOpen`` guards inside ``captureLoot`` (a vendor-buy is
``src='loot'``, now dropped unconditionally by the src filter, so the guards protect nothing).

These drive the **real, unmodified** addon through the mock WoW client (``wow_addon_harness``)
and pin BOTH halves of the narrowing:

  * KEPT (green now AND after green-phase): ``src='create'`` capture with ``m='craft'``, the
    within-second coalescing, the dungeon ``instanceId`` stamp, the ``LOOT_BUFFER_CAP`` ring
    buffer, and the self-only negatives (groupmate / currency / no-link → no row).
  * RETIRED (RED until green-phase): no ``src='loot'`` / ``src='pushed'`` row is ever emitted —
    including a ``create`` pickup that now lands WHILE a merchant or mailbox is open (the guards
    are gone).

RED-for-the-right-reason: the current addon still files ``src='loot'`` rows and still blocks any
pickup while a merchant/mailbox is open, so the "loot retired" + "create-while-open captured"
assertions red NOW; green-phase narrows ``captureLoot`` and they flip green. Expected values are
derived from the ADR 0070/0160 contract, not by copying addon logic. Where it makes sense the
emitted shape is fed through the real ingest parser (``ironledger.ingest.capture.loot.to_rows``), pinned at the
post-ADR-0158 ``source='create'``-only behavior.
"""
from __future__ import annotations

from ironledger.ingest.capture.loot import to_rows
from tests.suite_defaults import GAME
from tests.wow_addon_harness import load_addon

# Real-ish item ids (an item id is just an integer to captureLoot).
SILK = 765        # Silk Cloth
LINEN = 2589      # Linen Cloth
COPPER_ORE = 2770


# ── RETIRED: gathered/looted inflow is no longer emitted (RED until green-phase) ────────────
def test_self_receive_loot_is_not_emitted():
    """"You receive loot: …" (src='loot') is now canonical in journal_loot — the addon must not
    file it. REDS NOW (the current addon records it as src='loot')."""
    a = load_addon()
    a.loot_self(SILK, kind="loot")
    assert a.loot() == []


def test_self_receive_item_pushed_is_not_emitted():
    """"You receive item: …" (the PUSHED prefix, also src='loot') is retired likewise. REDS
    NOW."""
    a = load_addon()
    a.loot_self(SILK, kind="pushed")
    assert a.loot() == []


def test_loot_line_alongside_create_in_same_second_yields_only_create():
    """A gathered line and a crafted line in the SAME second: only the ``create`` row survives
    the narrowing. REDS NOW (the current addon records both the loot and the create row)."""
    a = load_addon()
    a.set_time(1000)
    a.loot_self(SILK, kind="loot")          # retired
    a.loot_self(LINEN, kind="create")       # kept
    loot = a.loot()
    assert len(loot) == 1
    assert (loot[0]["id"], loot[0]["src"]) == (LINEN, "create")


# ── self-only negatives (ADR 0070) — never a row, green now AND after ───────────────────────
def test_groupmate_loot_line_is_ignored():
    a = load_addon()
    # No SELF prefix ("Friend receives loot:" != "You receive loot:") -> not captured.
    a.fire_loot("Friend receives loot: |Hitem:765:0|h[Silk Cloth]|h.")
    assert a.loot() == []


def test_currency_or_no_item_link_message_is_ignored():
    a = load_addon()
    # A self CREATE prefix but no |Hitem link (a currency-style line) -> skipped.
    a.fire_loot("You create: 5 Silver.")
    assert a.loot() == []


def test_self_prefix_without_parseable_item_link_is_skipped():
    a = load_addon()
    a.fire_loot("You create: something with no link.")
    assert a.loot() == []


# ── KEPT: src='create' capture (ADR 0070, green now AND after) ──────────────────────────────
def test_self_create_is_recorded_as_src_create():
    a = load_addon()
    a.loot_self(LINEN, kind="create")
    loot = a.loot()
    assert len(loot) == 1
    assert (loot[0]["id"], loot[0]["src"]) == (LINEN, "create")


def test_create_method_is_craft():
    a = load_addon()
    a.loot_self(LINEN, kind="create")
    assert a.loot()[0]["m"] == "craft"


def test_create_item_id_is_parsed_from_the_item_link():
    a = load_addon()
    a.loot_self(COPPER_ORE, kind="create", name="Copper Ore")
    assert a.loot()[0]["id"] == COPPER_ORE


def test_create_quantity_defaults_to_one_for_a_single_item():
    a = load_addon()
    a.loot_self(SILK, kind="create")            # no trailing xN
    assert a.loot()[0]["qty"] == 1


def test_create_quantity_is_the_trailing_xN():
    a = load_addon()
    a.loot_self(SILK, kind="create", qty=3)     # "...x3."
    assert a.loot()[0]["qty"] == 3


# ── KEPT: within-second coalescing (ADR 0070 gotcha 2), recast onto create ──────────────────
def test_same_second_same_create_sums_into_one_entry():
    a = load_addon()
    a.set_time(1000)
    a.loot_self(SILK, kind="create", qty=2)
    a.loot_self(SILK, kind="create", qty=3)     # same (id, src) same second -> SUM
    loot = a.loot()
    assert len(loot) == 1
    assert loot[0]["qty"] == 5


def test_interleaved_creates_in_one_second_still_coalesce_the_pair():
    a = load_addon()
    a.set_time(1000)
    a.loot_self(SILK, kind="create", qty=1)     # A
    a.loot_self(LINEN, kind="create", qty=1)    # B (interleaves)
    a.loot_self(SILK, kind="create", qty=1)     # A again -> must find the earlier A, not stop at B
    loot = {e["id"]: e for e in a.loot()}
    assert len(loot) == 2
    assert loot[SILK]["qty"] == 2
    assert loot[LINEN]["qty"] == 1


def test_same_create_different_second_is_two_entries():
    a = load_addon()
    a.set_time(1000)
    a.loot_self(SILK, kind="create", qty=1)
    a.set_time(1001)
    a.loot_self(SILK, kind="create", qty=1)     # new second -> separate entry
    loot = a.loot()
    assert len(loot) == 2
    assert [e["ts"] for e in loot] == [1000, 1001]


# ── RETIRED guards removed: create captured even while merchant/mailbox open (RED now) ──────
def test_create_pickup_while_merchant_open_is_captured():
    """The merchant guard inside captureLoot is removed (a vendor-buy is src='loot', already
    dropped by the src filter, so the guard protects nothing). A ``create`` pickup while the
    merchant is open IS now captured. REDS NOW (the current merchant guard blocks every pickup,
    create included)."""
    a = load_addon()
    a.merchant_show()
    a.loot_self(LINEN, kind="create")
    loot = a.loot()
    assert len(loot) == 1
    assert (loot[0]["id"], loot[0]["src"]) == (LINEN, "create")


def test_create_pickup_while_mailbox_open_is_captured():
    """The mail guard is removed likewise — a ``create`` pickup while a mailbox is open IS
    captured. REDS NOW (the current mail guard blocks it)."""
    a = load_addon()
    a.mail_show()
    a.loot_self(LINEN, kind="create")
    loot = a.loot()
    assert len(loot) == 1
    assert (loot[0]["id"], loot[0]["src"]) == (LINEN, "create")


def test_loot_src_line_not_emitted_while_merchant_open():
    """A gathered/vendor-buy ``src='loot'`` line is not recorded regardless of merchant state —
    here WHILE the merchant is open. Green now (the merchant guard skips it) AND after (the src
    filter drops it)."""
    a = load_addon()
    a.merchant_show()
    a.loot_self(SILK, kind="loot")
    assert a.loot() == []


def test_loot_src_line_not_emitted_after_merchant_closed():
    """…and also AFTER the merchant closes — no merchant state should ever let a ``src='loot'``
    line through. REDS NOW (with the merchant closed the current addon records it)."""
    a = load_addon()
    a.merchant_show()
    a.merchant_closed()
    a.loot_self(SILK, kind="loot")
    assert a.loot() == []


def test_loot_src_line_not_emitted_while_mailbox_open():
    """A ``src='loot'`` mail-attachment line is not recorded while a mailbox is open. Green now
    (mail guard) AND after (src filter)."""
    a = load_addon()
    a.mail_show()
    a.loot_self(SILK, kind="loot")
    assert a.loot() == []


def test_loot_src_line_not_emitted_after_mailbox_closed():
    """…and also after the mailbox closes. REDS NOW (the current addon records it once closed)."""
    a = load_addon()
    a.mail_show()
    a.mail_closed()
    a.loot_self(SILK, kind="loot")
    assert a.loot() == []


# ── KEPT: dungeon attribution (ADR 0108 instanceId stamp), recast onto create ───────────────
def test_create_inside_an_open_run_is_stamped_with_the_instance_id():
    a = load_addon()
    a.set_time(1000)
    a.enter_instance(43, "Wailing Caverns")
    a.fire("PLAYER_ENTERING_WORLD")
    a.loot_self(LINEN, kind="create")
    assert a.loot()[0]["instanceId"] == 43


def test_create_outside_an_instance_has_no_instance_id():
    a = load_addon()
    a.loot_self(LINEN, kind="create")
    assert a.loot()[0].get("instanceId") in (None, False)


# ── KEPT: ring buffer (LOOT_BUFFER_CAP = 2000, ADR 0070), recast onto create ────────────────
def test_ring_buffer_evicts_oldest_beyond_the_cap():
    """LOOT_BUFFER_CAP is 2000 (a published addon constant; we assert the invariant, not a
    magic number we own). Distinct (ts, id) per create pickup so each is its own entry (no
    coalescing): after CAP+5 appends the buffer holds exactly CAP rows and the oldest 5 were
    evicted oldest-first."""
    cap = 2000
    a = load_addon()
    overflow = 5
    for i in range(cap + overflow):
        a.set_time(1000 + i)                     # distinct second -> never coalesces
        a.loot_self(100000 + i, kind="create")   # distinct id
    loot = a.loot()
    assert len(loot) == cap
    ids = {e["id"] for e in loot}
    # oldest `overflow` ids evicted, newest present
    assert (100000 + 0) not in ids
    assert (100000 + overflow - 1) not in ids
    assert (100000 + overflow) in ids
    assert (100000 + cap + overflow - 1) in ids


# ── cross-pipeline: addon emit -> real ingest parser (ADR 0158 narrowing) ───────────────────
def test_create_rows_reach_ingest_but_loot_rows_are_dropped_now():
    """ADR 0158 narrowed ``ingest_loot.to_rows`` to ``source='create'`` only (gathered/looted
    inflow is now canonical in journal_loot). Pin the CURRENT behavior: a create pickup yields
    one ingest row; a src='loot' pickup yields none (dropped at the ingest seam regardless of
    the addon narrowing)."""
    a = load_addon()
    a.set_time(1000)
    a.loot_self(LINEN, kind="create")           # -> survives ingest
    a.loot_self(SILK, kind="loot")              # -> dropped by the narrowed parser (and, post-0160, never emitted)
    rows = to_rows(a.db()["chars"], GAME)
    assert len(rows) == 1
    realm, name, ts, iid, src, qty, method, instance_id = rows[0]
    assert (iid, src, method) == (LINEN, "create", "craft")
    assert instance_id is None


def test_create_row_carries_instance_id_through_ingest():
    a = load_addon()
    a.set_time(1000)
    a.enter_instance(43, "Wailing Caverns")
    a.fire("PLAYER_ENTERING_WORLD")
    a.loot_self(LINEN, kind="create")
    rows = to_rows(a.db()["chars"], GAME)
    assert len(rows) == 1
    assert rows[0][7] == 43                       # instance_id (8th element)
