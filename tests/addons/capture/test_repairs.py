"""Host-side spec for the RETIREMENT of the Ironledger_Capture ``["repairs"]`` section (ADR 0158).

ADR 0158 cutover (test-designer RED): vendor repairs are now ingested from Journalator's
``VendorRepairs`` (a superset of the first-party ledger), so the addon must STOP emitting its
own ``["repairs"]`` section. This spec drives the **real, unmodified** addon
(``addons/Ironledger_Capture/Ironledger_Capture.lua``) through the mock WoW client
(``wow_addon_harness``) along the addon's real repair-capture flow — open the merchant
(``MERCHANT_SHOW`` baselines ``GetRepairAllCost()``), then a durability change while open whose
all-cost DROPPED (``UPDATE_INVENTORY_DURABILITY`` → ``onDurabilityChanged``) — and asserts the
emitted ``Ironledger_CaptureDB`` carries NO ``["repairs"]`` section.

RED against the CURRENT addon: ``onDurabilityChanged`` still calls ``appendRepair`` which
writes ``c["repairs"]`` (Ironledger_Capture.lua ~914-936), so the "no repairs section" assertion
reds now; green-phase deletes the repair-cost capture (``appendRepair`` /
``onDurabilityChanged`` / ``repairBaseline`` / the ``UPDATE_INVENTORY_DURABILITY`` handler), and
it flips green.

Note (ADR 0160): the ``merchantOpen`` vendor-buy-skip that this suite originally co-pinned is
RETIRED along with the gathered-loot capture itself — a vendor-buy is ``src='loot'``, now dropped
unconditionally by ``captureLoot``'s src filter, so the merchant guard protects nothing and is
removed. Those two merchant-skip specs were deleted here; the surviving loot behavior (create-only
capture, captured even while a merchant/mailbox is open) is pinned in ``tests/addons/capture/test_loot.py``.

Harness note (the repair API is not in the shared mock): the addon's ``GetRepairAllCost`` is a
WoW global absent from the harness, so the CURRENT addon's repair path no-ops under the bare
harness. We define a controllable ``GetRepairAllCost`` on the addon's own Lua runtime *after
boot* (Lua resolves globals at call time) so the CURRENT addon actually runs its repair-commit
path and writes ``["repairs"]`` — exactly what must red. Nothing here touches the addon Lua or
the shared harness module.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon


def _install_repair_api(a, initial=None):
    """Define a controllable ``GetRepairAllCost`` on the addon's Lua runtime, plus a setter
    so the test can drop the all-cost across a repair. With it present the CURRENT addon runs
    its full repair-capture path and writes ``["repairs"]`` — what must red."""
    a.lua.execute(
        """
        MOCK_REPAIR_COST = nil
        function GetRepairAllCost() return MOCK_REPAIR_COST end
        function MOCK_SET_REPAIR_COST(c) MOCK_REPAIR_COST = c end
        """
    )
    if initial is not None:
        a.g.MOCK_SET_REPAIR_COST(initial)


def test_repair_at_merchant_emits_no_repairs_section():
    """Open the merchant (baseline all-cost 500), then a durability change drops it to 0 (a
    repair-all). Under ADR 0158 this records NOTHING: no ``["repairs"]`` section. Reds now
    (the current addon's onDurabilityChanged writes a {copper=500} repair row)."""
    a = load_addon()
    _install_repair_api(a, initial=500)
    a.set_time(2000)
    a.fire("MERCHANT_SHOW")                 # repairBaseline = 500
    a.g.MOCK_SET_REPAIR_COST(0)             # the repair cleared the durability cost
    a.fire("UPDATE_INVENTORY_DURABILITY")   # OLD: appendRepair(500); NEW: nothing
    assert "repairs" not in a.char()


def test_partial_repair_emits_no_repairs_section():
    """A single-item (partial) repair drops the all-cost by an item's share (500 → 320), not
    to 0. Under ADR 0158 this too records no ``["repairs"]`` section. Reds now (the current
    addon writes a {copper=180} row). Drives the non-zero-residual branch onDurabilityChanged
    distinguished, to pin the retirement is total."""
    a = load_addon()
    _install_repair_api(a, initial=500)
    a.set_time(2500)
    a.fire("MERCHANT_SHOW")                 # repairBaseline = 500
    a.g.MOCK_SET_REPAIR_COST(320)           # partial repair: cost dropped by 180
    a.fire("UPDATE_INVENTORY_DURABILITY")   # OLD: appendRepair(180); NEW: nothing
    assert "repairs" not in a.char()
