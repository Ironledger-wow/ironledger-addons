"""ADR 0323 D5 — the foundation's lookup API (red phase, ADR 0139).

`addons/Ironledger_Market/Ironledger_Market.lua` does not exist yet, so every test below
fails with a `FileNotFoundError` on that path (via `boot_ironledger_market` ->
`Addon(addon_path=[...])`) — the right-reason red for a missing feature, not a
harness/typo bug. Once the foundation exists but a named function is still missing,
the same boot instead raises `AttributeError`/`TypeError` reaching through
`a.g.Ironledger_Market.<Name>` — also right-reason red.

Ratified interface (0323_red_plan.md §1.2), AS AMENDED by the operator's "Rulings
at implementation" (R1): `Ironledger_Market.GetScanState()`, `.GetItemIds()`,
`.GetItemLink(itemId)`, `.GetVendorPrice(itemId)`, `.GetListings(itemId)`,
`.GetIntervalSeconds()`, `.RegisterScanCallback(fn)`, `.RequestScan()`.
`.GetIntervalMinutes()`/`.SetIntervalMinutes(n)` are REMOVED by R1 (the interval
setting no longer exists) — covered here as nil, not as callables.

[GUARD] `test_single_path_addon_boot_is_unaffected_by_the_multi_file_addition` pins
the harness-addition regression guard (§2 item 1): a bare `Path` `addon_path` must
stay byte-identical after adding list support.
"""
from __future__ import annotations


from tests.ironledger_market_mock import (
    boot_ironledger_market,
    callback_count,
    request_and_answer,
    get_interval_seconds,
    get_item_ids,
    get_item_link,
    get_listings,
    get_scan_state,
    get_vendor_price,
    item_link_to_v4key,
    link,
    register_counting_callback,
    replicate_row,
    stage_item_info,
    stage_replicate_rows,
)
from tests.wow_addon_harness import _LOADOUTS_DIR, Addon

LINEN = 2589   # Linen Cloth
ORE = 2770     # Copper Ore


def test_foundation_boots_exposing_the_lookup_api():
    """[RED] D5 happy path: the foundation alone loads and exposes every named
    function as a callable, before any behavior is exercised."""
    a = boot_ironledger_market()

    ms = a.g.Ironledger_Market
    assert ms is not None
    for name in ("GetScanState", "GetItemIds", "GetItemLink", "GetVendorPrice",
                 "GetListings", "GetIntervalSeconds", "RegisterScanCallback",
                 "RequestScan"):
        assert callable(getattr(ms, name)), name


def test_scan_state_is_no_scan_before_any_scan_has_landed():
    """[RED] D5 fresh-boot boundary: before any answer has ever landed."""
    a = boot_ironledger_market()

    state = get_scan_state(a)

    assert state == {"state": "no_scan"} or state.get("state") == "no_scan"
    assert state.get("ts") is None


def test_latest_scan_reports_timestamp_and_ok_state_once_one_has_landed():
    """[RED] D5 happy path: scan metadata once a scan has landed."""
    a = boot_ironledger_market()
    a.set_time(1700000500)
    stage_replicate_rows(a, [replicate_row(LINEN, count=5, buyout=215)])

    request_and_answer(a)
    state = get_scan_state(a)

    assert state["ts"] == 1700000500
    assert state["state"] == "ok"


def test_listings_for_item_returns_the_latest_scans_rows_and_empty_for_unknown():
    """[RED] D5 happy path: lookup by item id, never a name or link; an unknown id
    (or no scan) answers `{}` (an empty array), never nil."""
    a = boot_ironledger_market()
    stage_replicate_rows(a, [
        replicate_row(LINEN, count=5, buyout=215),
        replicate_row(LINEN, count=10, buyout=430),
    ])

    request_and_answer(a)

    rows = get_listings(a, LINEN)
    assert len(rows) == 2
    assert {(r["quantity"], r["buyoutTotal"]) for r in rows} == {(5, 215), (10, 430)}
    assert get_listings(a, 999999) == []


def test_vendor_price_returns_known_value_or_nil_when_absent():
    """[RED] D5 happy path + ADR 0289's standing "absent is not zero" rule: a
    resolved item answers its sell price; an uncached one answers nil, never 0."""
    a = boot_ironledger_market()
    known_link = link(LINEN, "Linen Cloth")
    bare_link = link(ORE, "Copper Ore")
    stage_item_info(a, known_link, name="Linen Cloth", rarity=1, sell_price=3,
                     class_id=7, sub_class_id=5, min_level=0)
    stage_replicate_rows(a, [
        replicate_row(LINEN, item_link=known_link, count=1, buyout=10),
        replicate_row(ORE, item_link=bare_link, count=1, buyout=10),
    ])

    request_and_answer(a)

    assert get_vendor_price(a, LINEN) == 3
    assert get_vendor_price(a, ORE) is None


def test_get_interval_minutes_and_set_interval_minutes_are_removed():
    """[RED] R1: the interval setting is removed entirely -- `GetIntervalMinutes`
    and `SetIntervalMinutes` are nil on the foundation, not merely refusing every
    input."""
    a = boot_ironledger_market()

    assert a.g.Ironledger_Market.GetIntervalMinutes is None
    assert a.g.Ironledger_Market.SetIntervalMinutes is None


def test_get_interval_seconds_is_900_on_the_modern_arm():
    """[RED] ADR 0388 D5/R6 (replaces 0323 R1's nil): the modern arm answers the
    measured 15-minute scan interval in seconds, the cadence the age colouring ages
    against."""
    a = boot_ironledger_market(client="forever")

    assert get_interval_seconds(a) == 900


def test_get_item_ids_is_ascending_and_deduplicated_across_shared_v4keys():
    """[RED] D5: several v4keys sharing one item id (e.g. random-property suffixes)
    yield ONE id in the catalog, and the result is sorted ascending."""
    a = boot_ironledger_market()
    bare = link(LINEN, "Linen Cloth")
    suffixed = "|cff1eff00|Hitem:2589::::::1030:1342993792:1::::::::::|h[Linen Cloth of the Whale]|h|r"
    stage_replicate_rows(a, [
        replicate_row(ORE, item_link=link(ORE, "Copper Ore"), count=1, buyout=10),
        replicate_row(LINEN, item_link=bare, count=1, buyout=10),
        replicate_row(LINEN, item_link=suffixed, count=1, buyout=20),
    ])

    request_and_answer(a)

    assert get_item_ids(a) == [ORE, LINEN]


def test_get_item_link_resolves_the_lowest_v4key_in_string_order():
    """[RED] D5: when several v4keys share an id, `GetItemLink` answers the one
    with the LOWEST v4key in string order -- here the bare link (v4key "i2589")
    sorts below the suffixed one (v4key "i2589?1030")."""
    a = boot_ironledger_market()
    bare = link(LINEN, "Linen Cloth")
    suffixed = "|cff1eff00|Hitem:2589::::::1030:1342993792:1::::::::::|h[Linen Cloth of the Whale]|h|r"
    assert item_link_to_v4key(bare) < item_link_to_v4key(suffixed)
    stage_replicate_rows(a, [
        replicate_row(LINEN, item_link=suffixed, count=1, buyout=20),
        replicate_row(LINEN, item_link=bare, count=1, buyout=10),
    ])

    request_and_answer(a)

    assert get_item_link(a, LINEN) == bare


def test_register_scan_callback_runs_after_each_scan_in_registration_order():
    """[RED] D5 happy path: two registrants both run, in registration order, once
    per landed scan."""
    a = boot_ironledger_market()
    order = []
    a.lua.execute("MOCK_ORDER = {}")
    a.lua.execute('function MOCK_CB_1() MOCK_ORDER[#MOCK_ORDER + 1] = "cb1" end')
    a.lua.execute('function MOCK_CB_2() MOCK_ORDER[#MOCK_ORDER + 1] = "cb2" end')
    a.g.Ironledger_Market.RegisterScanCallback(a.g.MOCK_CB_1)
    a.g.Ironledger_Market.RegisterScanCallback(a.g.MOCK_CB_2)
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])

    request_and_answer(a)

    raw = a.g.MOCK_ORDER
    order = [raw[i] for i in range(1, len(raw) + 1)]
    assert order == ["cb1", "cb2"]


def test_register_scan_callback_same_function_twice_is_idempotent():
    """[RED] D5 registration idempotency (0323_red_plan.md §3): registering the
    IDENTICAL function reference twice must not double-fire it."""
    a = boot_ironledger_market()
    name = register_counting_callback(a)
    a.g.Ironledger_Market.RegisterScanCallback(a.g[name])   # same function object, again
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])

    request_and_answer(a)

    assert callback_count(a, name) == 1


def test_register_scan_callback_ignores_a_non_function_argument():
    """[RED] D5: a non-function argument is ignored (never errors, never registers
    a bogus entry that blows up on the next scan)."""
    a = boot_ironledger_market()

    a.g.Ironledger_Market.RegisterScanCallback("not a function")
    stage_replicate_rows(a, [replicate_row(LINEN, count=1, buyout=10)])
    request_and_answer(a)   # must not raise


def test_single_path_addon_boot_is_unaffected_by_the_multi_file_addition():
    """[GUARD] ADR 0323 harness addition 1: `Addon(addon_path=<bare Path>)` (every
    pre-0323 caller) must stay byte-identical. Boots a one-file addon via a
    single-element LIST, proving the new normalization path produces the same
    result as the old bare-Path path. Ironledger_Loadouts is the one-file addon:
    Ironledger_Capture.lua needs the libraries its toc lists first (issue #74)."""
    lone = _LOADOUTS_DIR / "Ironledger_Loadouts.lua"
    a_list = Addon(addon_path=[lone])
    a_bare = Addon(addon_path=lone)
    a_list.login()
    a_bare.login()

    assert a_list.loadouts_db() == a_bare.loadouts_db()
