"""ADR 0736's in-game check through Ironledger_ProbeKit (ADR 0710 D2, D4): when a merchant window
opens, ProbeKit records each row's stock, so the operator's visit to a trade supplies vendor and an
alchemy supplier shows how the Forever client answers `numAvailable` for unlimited and limited stock.

The read follows the client's own merchant frame: `GetMerchantNumItems()` rows, each
`GetMerchantItemID(index)` and `C_MerchantFrame.GetItemInfo(index).numAvailable`
(`Blizzard_UIPanels_Game/Mainline/MerchantFrame.lua:278-300`). One row per item, tagged
`stock:<why>`, values `{npc guid, index, item id, numAvailable, name}`.

Tags: [RED] fails until ProbeKit reads merchant stock and lists the test.
"""
from __future__ import annotations

from tests.addons.probekit.test_probekit_0710 import boot, tags

NPC = "Creature-0-4620-0-1-3335-0000A"
VIAL, PEACEBLOOM = 3371, 2447


def _merchant(a):
    a.set_npc_guid(NPC)
    a.set_merchant_item(1, VIAL, 20, 5, "Empty Vial")
    a.set_merchant_item(2, PEACEBLOOM, 50, 1, "Peacebloom", num_available=3)


def _stock(a, why):
    return [r["v"] for r in a.probekit_rows(f"stock:{why}")]


def test_merchant_show_records_each_rows_stock_now_and_half_a_second_later():
    """[RED] the event row, then one stock row per item; the same again tagged +0.5s."""
    a = boot()
    _merchant(a)
    a.fire("MERCHANT_SHOW")
    assert tags(a) == ["event:MERCHANT_SHOW", "stock:MERCHANT_SHOW", "stock:MERCHANT_SHOW"]
    want = [{"n": 5, 1: NPC, 2: 1, 3: VIAL, 4: -1, 5: "Empty Vial"},
            {"n": 5, 1: NPC, 2: 2, 3: PEACEBLOOM, 4: 3, 5: "Peacebloom"}]
    assert _stock(a, "MERCHANT_SHOW") == want
    a.advance(0.5)
    assert _stock(a, "MERCHANT_SHOW+0.5s") == want


def test_a_merchant_with_no_rows_records_only_the_event():
    """[RED] an empty merchant logs its event and no stock row."""
    a = boot()
    a.set_npc_guid(NPC)
    a.fire("MERCHANT_SHOW")
    a.advance(0.5)
    assert tags(a) == ["event:MERCHANT_SHOW"]


def test_a_failing_read_is_recorded_not_raised():
    """[RED] an accessor that raises is logged as an error row; nothing reaches the error handler."""
    a = boot()
    _merchant(a)
    a.g.MOCK_SET_VENDOR_ERR(True)
    a.fire("MERCHANT_SHOW")
    rows = a.probekit_rows("stock:MERCHANT_SHOW")
    assert rows and rows[0]["v"][1] == "<error>"
    assert a.error_handler_calls() == []


def test_the_pending_test_is_listed():
    """[RED] the merchant stock test is listed for ADR 0736."""
    names = [(t["adr"], t["name"]) for t in boot().probekit_tests()]
    assert ("0736", "Vendor stock") in names
