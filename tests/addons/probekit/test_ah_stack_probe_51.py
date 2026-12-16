"""Issue #51 (what a vendor flip's margin is judged over): the temporary auction-stack probe recorder,
in Ironledger_ProbeKit (ADR 0008 D1: every measuring tool for a decision not yet built lives there).

Ironledger ADR 0322 R6 left one fact unmeasured: how many units one auction of a stacking
non-commodity item holds, and so whether an item search result's `buyoutAmount` and `quantity` are
per auction, per unit or per group. On ITEM_SEARCH_RESULTS_UPDATED and COMMODITY_SEARCH_RESULTS_UPDATED
the addon appends to `Ironledger_ProbeKitDB.probes.ahStacks` (200 newest) the event, a sequence number,
time(), the item key, whether the item is a commodity, its stack size and vendor price, the number of
results, and each of the first 50 results as the client answers it. Owners are kept as a count, never
names. Silent in chat. Removed when #51 is decided and built.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon

POTION = 858
LINEN = 2589

KEY = {"itemID": POTION, "itemLevel": 13, "itemSuffix": 0, "battlePetSpeciesID": 0}


def _boot():
    a = load_addon(probekit_only=True)
    a.set_time(1797444500)
    a.lua.execute("""
        MOCK_KEY_INFO = {}
        C_AuctionHouse.GetItemKeyInfo = function(itemKey)
            return MOCK_KEY_INFO[itemKey.itemID]
        end
    """)
    return a


def _key_info(a, item_id, commodity):
    a.lua.execute(f"MOCK_KEY_INFO[{item_id}] = {{ itemID = {item_id}, "
                  f"isCommodity = {'true' if commodity else 'false'} }}")


def _item_info(a, item_id, stack, sell):
    a.g.MOCK_SET_ITEM_INFO_FULL(item_id, a.lua.table_from(
        {"name": "Item", "link": "|cnIQ1:|Hitem:%d|h[Item]|h|r" % item_id,
         "stackCount": stack, "sellPrice": sell}))


def _probe(a):
    raw = (a.probekit_db() or {}).get("probes", {}).get("ahStacks", {})
    return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else list(raw)


def _list(v):
    return [v[k] for k in sorted(v)] if isinstance(v, dict) else list(v or [])


def _item_rows(a, rows):
    a.g.MOCK_SET_ITEM_SEARCH_RESULTS(POTION, a.lua.table_from(
        [a.lua.table_from({k: (a.lua.table_from(v) if isinstance(v, (dict, list)) else v)
                           for k, v in r.items()}) for r in rows]))


def _fire_item(a, key=KEY):
    a.fire("ITEM_SEARCH_RESULTS_UPDATED", a.lua.table_from(key))


FIVE = {"auctionID": 48900001, "itemKey": KEY, "buyoutAmount": 125, "bidAmount": 100,
        "minBid": 90, "quantity": 460, "timeLeft": 2, "totalNumberOfOwners": 30,
        "owners": ["A Player", "Another Player"], "containsOwnerItem": False,
        "containsAccountItem": False, "itemLink": "|cnIQ1:|Hitem:858|h[Lesser Healing Potion]|h|r"}
ONE = {"auctionID": 48900002, "itemKey": KEY, "buyoutAmount": 24, "quantity": 1, "timeLeft": 3,
       "totalNumberOfOwners": 1, "owners": ["A Player"], "containsOwnerItem": True}


def test_an_item_search_records_the_item_and_every_result_as_answered():
    a = _boot()
    _key_info(a, POTION, False)
    _item_info(a, POTION, 5, 25)
    _item_rows(a, [FIVE, ONE])
    _fire_item(a)
    rows = _probe(a)
    assert len(rows) == 1
    e = rows[0]
    assert e["ev"] == "item" and e["seq"] == 1 and e["ts"] == 1797444500
    assert e["key"] == {"id": POTION, "lvl": 13, "sfx": 0}
    assert e["commodity"] is False and e["stack"] == 5 and e["vendor"] == 25 and e["n"] == 2
    five, one = _list(e["rows"])
    assert five == {"auction": 48900001, "buyout": 125, "bid": 100, "minBid": 90, "qty": 460,
                    "band": 2, "owners": 30, "own": False, "account": False,
                    "link": "|cnIQ1:|Hitem:858|h[Lesser Healing Potion]|h|r"}
    assert one == {"auction": 48900002, "buyout": 24, "qty": 1, "band": 3, "owners": 1, "own": True}


def test_owner_names_are_never_kept():
    a = _boot()
    _item_rows(a, [FIVE])
    _fire_item(a)
    assert "Player" not in repr(a.probekit_db())


def test_a_commodity_search_records_each_price_tier():
    a = _boot()
    _key_info(a, LINEN, True)
    _item_info(a, LINEN, 20, 13)
    a.g.MOCK_SET_COMMODITY_SEARCH_RESULTS(LINEN, a.lua.table_from([a.lua.table_from(
        {"auctionID": 48194464, "itemID": LINEN, "unitPrice": 31, "quantity": 973,
         "timeLeftSeconds": 86165, "totalNumberOfOwners": 33, "numOwnerItems": 0,
         "containsOwnerItem": False, "containsAccountItem": False})]))
    a.fire("COMMODITY_SEARCH_RESULTS_UPDATED", LINEN)
    (e,) = _probe(a)
    assert e["ev"] == "commodity" and e["key"] == {"id": LINEN}
    assert e["commodity"] is True and e["stack"] == 20 and e["vendor"] == 13 and e["n"] == 1
    (tier,) = _list(e["rows"])
    assert tier == {"auction": 48194464, "unit": 31, "qty": 973, "secs": 86165, "owners": 33,
                    "ownQty": 0, "own": False, "account": False}


def test_only_the_first_50_results_are_kept_but_n_counts_them_all():
    a = _boot()
    _item_rows(a, [dict(ONE, auctionID=i) for i in range(1, 61)])
    _fire_item(a)
    (e,) = _probe(a)
    assert e["n"] == 60 and len(_list(e["rows"])) == 50


def test_unknown_kind_and_uncached_item_are_left_absent():
    a = _boot()
    _item_rows(a, [ONE])
    _fire_item(a)
    (e,) = _probe(a)
    assert "commodity" not in e and "stack" not in e and "vendor" not in e
    assert "error" not in e


def test_a_secret_value_is_left_absent_and_marked():
    a = _boot()
    a.g.MOCK_SET_ITEM_SEARCH_RESULTS(POTION, a._secret_lua([dict(ONE, buyoutAmount="secret")]))
    _fire_item(a)
    (e,) = _probe(a)
    (r,) = _list(e["rows"])
    assert "buyout" not in r and r["secret"] is True and r["qty"] == 1


def test_a_failure_records_an_error_entry_and_nothing_reaches_chat():
    a = _boot()
    _item_rows(a, [ONE])
    _fire_item(a)
    assert a.chat_lines() == []
    a.lua.execute("C_AuctionHouse.GetNumItemSearchResults = function() error('boom') end")
    _fire_item(a)
    e = _probe(a)[-1]
    assert e["ev"] == "item" and "boom" in e["error"]
    assert a.chat_lines() == []


def test_only_the_200_newest_entries_are_kept():
    a = _boot()
    _item_rows(a, [ONE])
    for _ in range(205):
        _fire_item(a)
    rows = _probe(a)
    assert len(rows) == 200 and rows[0]["seq"] == 6 and rows[-1]["seq"] == 205
