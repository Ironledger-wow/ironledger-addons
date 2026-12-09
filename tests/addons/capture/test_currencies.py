"""RED-phase specs (red-phase, ADR 0139) for ADR 0396 D3/D4/D5: Ironledger_Capture's `currencies`
facet, driven through the REAL addon on the mock client (`tests/wow_addon_harness.py`).

Ratified interface (orchestrator rulings R4, R5):
  * section `chars[<realm>.<name>].currencies = { ts, list = { {id, quantity, maxQuantity,
    discovered, isAccountWide, isAccountTransferable, isTradeable, totalEarned,
    useTotalEarnedForMax, canEarnPerWeek, earnedThisWeek, maxWeekly, iconFileId, quality}, ... } }`
    in catalog order; a nil field is omitted, never stored as 0.
  * reads `C_CurrencyInfo.GetCurrencyInfo(id)` under pcall per id over the running version's
    `Ironledger_CaptureCurrencyCatalog` entry; a raising, secret or empty answer skips that id;
    malformed tokens are skipped and duplicates dropped; a walk that yields zero entries writes
    nothing (never an empty list that would erase held rows).
  * triggers: PLAYER_LOGIN, debounced CURRENCY_DISPLAY_UPDATE (any payload, including the nil login
    burst), PLAYER_LOGOUT.
  * facet `currencies` requires `C_CurrencyInfo.GetCurrencyInfo`; a missing catalog global or
    missing version entry writes nothing and reports `currencies` with the bare string
    `Ironledger_CaptureCurrencyCatalog[<version>]` (plus any missing API); an entry that exists but is
    the empty string is available: no section, no report.

Harness additions (this pass): `load_addon(currency_catalog=...)`, `Addon.set_currency`,
`clear_currency`, `set_currency_raises`, `currency_calls`, `reset_currency_calls`, `currencies`,
and a `C_CurrencyInfo.GetCurrencyInfo` mock gated by the client profile's `api` list.

The running version on the `forever` profile is 1.60.1. No debounce duration is pinned: specs flush
the queued timers (`flush_timers`) or advance well past any "short" delay (`advance(5)`).

Tags: [RED] fails today because the addon has no currencies facet; [GUARD] passes now.
"""
from __future__ import annotations

import pytest

from tests.addons.capture.test_capture_unavailable import _refresh
from tests.wow_addon_harness import load_addon

VERSION = "1.60.1"
REPORT = f"Ironledger_CaptureCurrencyCatalog[{VERSION}]"
API = "C_CurrencyInfo.GetCurrencyInfo"
T0 = 1781500000


def boot(catalog=None, **kw):
    """A Forever boot. `catalog`: ids staged for 1.60.1 (list or raw csv string); None = no
    catalog global at all."""
    cc = None if catalog is None else {VERSION: catalog}
    a = load_addon(client="forever", currency_catalog=cc, **kw)
    a.set_time(T0)
    return a


def ids_of(a):
    return [e["id"] for e in a.currencies()["list"]]


def entry(a, cid):
    return next(e for e in a.currencies()["list"] if e["id"] == cid)


def login(a):
    a.login()
    a.flush_timers()


# =============================================================================
# The snapshot: shape, omission, skips
# =============================================================================
def test_login_writes_the_section_with_the_exact_fields_in_catalog_order():  # [RED]
    a = boot([515, 1792])
    a.set_currency(1792, quantity=250, max_quantity=4000, discovered=True, is_account_wide=False,
                   is_account_transferable=False, is_tradeable=True, total_earned=900,
                   use_total_earned_for_max=False, can_earn_per_week=True, earned_this_week=40,
                   max_weekly=500, icon_file_id=133785, quality=1)
    a.set_currency(515, quantity=3, discovered=True, is_account_wide=True)
    login(a)
    s = a.currencies()
    assert s["ts"] == T0
    assert [e["id"] for e in s["list"]] == [515, 1792]
    assert s["list"][1] == {
        "id": 1792, "quantity": 250, "maxQuantity": 4000, "discovered": True,
        "isAccountWide": False, "isAccountTransferable": False, "isTradeable": True,
        "totalEarned": 900, "useTotalEarnedForMax": False, "canEarnPerWeek": True,
        "earnedThisWeek": 40, "maxWeekly": 500, "iconFileId": 133785, "quality": 1}
    assert s["list"][0] == {"id": 515, "quantity": 3, "discovered": True, "isAccountWide": True}
    assert a.currency_calls() == [515, 1792]


def test_a_nil_field_is_omitted_and_an_explicit_zero_is_kept():  # [RED]
    a = boot([515, 1792])
    a.set_currency(515, quantity=7, discovered=True, is_account_wide=False, icon_file_id=1234)
    a.set_currency(1792, quantity=0, max_quantity=0, earned_this_week=0, discovered=True)
    login(a)
    assert entry(a, 515) == {"id": 515, "quantity": 7, "discovered": True,
                             "isAccountWide": False, "iconFileId": 1234}
    assert entry(a, 1792) == {"id": 1792, "quantity": 0, "maxQuantity": 0, "earnedThisWeek": 0,
                              "discovered": True}


def test_an_id_that_answers_nothing_is_skipped_and_an_undiscovered_answer_is_stored():  # [RED]
    a = boot([515, 1792, 3402, 9999])
    a.set_currency(515, quantity=5, max_quantity=0)
    a.set_currency(1792, quantity=0, discovered=False)
    a.set_currency(3402, quantity=1)
    a.clear_currency(3402)   # 9999 was never staged either
    login(a)
    assert ids_of(a) == [515, 1792]
    assert entry(a, 1792)["discovered"] is False and entry(a, 1792)["quantity"] == 0


def test_only_catalog_ids_are_ever_read():  # [RED]
    a = boot([1792, 3402])
    for cid in (1792, 3402, 3473, 3485, 3498, 3499):   # the client would answer the hidden four
        a.set_currency(cid, quantity=16, is_account_wide=(cid == 3485))
    login(a)
    assert a.currency_calls() == [1792, 3402]
    assert ids_of(a) == [1792, 3402]


def test_malformed_catalog_tokens_are_skipped_and_duplicates_read_once():  # [RED]
    a = boot("515,,abc,-4,0,1792, 3402 ,515,")
    for cid in (515, 1792, 3402):
        a.set_currency(cid, quantity=1)
    login(a)
    assert a.currency_calls() == [515, 1792, 3402]
    assert ids_of(a) == [515, 1792, 3402]


def test_a_secret_value_skips_only_that_currency_and_is_never_stored():  # [RED]
    a = boot([515, 1792, 3402])
    a.set_currency(515, quantity=1)
    a.set_currency(1792, quantity=9, secret=("quantity",))
    a.set_currency(3402, quantity=4)
    login(a)
    assert ids_of(a) == [515, 3402]
    assert a.db_holds_secret() is False


def test_a_raising_read_skips_only_that_currency():  # [RED]
    a = boot([515, 1792, 3402])
    a.set_currency(515, quantity=1)
    a.set_currency(1792, quantity=2)
    a.set_currency(3402, quantity=3)
    a.set_currency_raises(1792)
    login(a)
    assert ids_of(a) == [515, 3402]


def test_an_account_wide_flag_is_carried_on_the_entry_and_no_root_key_is_added():  # [RED]
    a = boot([3402])
    a.set_currency(3402, quantity=4, is_account_wide=True)
    login(a)
    assert entry(a, 3402)["isAccountWide"] is True
    assert "currencies" not in a.db() and "accountCurrencies" not in a.db()


def test_a_walk_with_zero_entries_writes_nothing_and_keeps_the_previous_snapshot():  # [RED]
    prev = boot([1792])
    prev.set_time(500)
    prev.set_currency(1792, quantity=7)
    login(prev)
    assert prev.currencies()["ts"] == 500
    b = load_addon(client="forever", currency_catalog={VERSION: [1792]},
                   saved_vars={"Ironledger_CaptureDB": prev.db()})
    b.set_time(T0)
    b.set_currency(1792, quantity=9, secret=("quantity",))
    b.login()
    b.flush_timers()
    b.logout()
    assert b.currencies()["ts"] == 500 and b.currencies()["list"] == [{"id": 1792, "quantity": 7, "discovered": True}]


def test_a_walk_with_zero_entries_on_a_fresh_character_writes_no_section():  # [RED]
    a = boot([1792])   # nothing staged: every id answers nothing
    login(a)
    a.logout()
    assert a.currency_calls()[:1] == [1792], "the catalog id was never even read"
    assert a.currencies() is None


# =============================================================================
# Triggers (D4)
# =============================================================================
def test_the_logout_read_is_the_snapshot_that_survives():  # [RED]
    a = boot([1792])
    a.set_currency(1792, quantity=10)
    a.set_time(1000)
    login(a)
    a.set_time(2000)
    a.set_currency(1792, quantity=25)   # no event fired
    a.logout()
    assert a.currencies()["ts"] == 2000 and entry(a, 1792)["quantity"] == 25


@pytest.mark.parametrize("deliver", ["flush_timers", "advance"])
def test_a_display_update_is_debounced_then_re_reads(deliver):  # [RED]
    a = boot([515])
    a.set_currency(515, quantity=1)
    login(a)
    a.set_currency(515, quantity=2)
    a.fire("CURRENCY_DISPLAY_UPDATE")
    assert entry(a, 515)["quantity"] == 1, "the read must be debounced, not synchronous"
    a.flush_timers() if deliver == "flush_timers" else a.advance(5)
    assert entry(a, 515)["quantity"] == 2


def test_a_nil_argument_burst_schedules_exactly_one_read_pass():  # [RED]
    a = boot([515, 1792])
    a.set_currency(515, quantity=1)
    a.set_currency(1792, quantity=1)
    login(a)
    a.reset_currency_calls()
    for _ in range(3):
        a.fire("CURRENCY_DISPLAY_UPDATE")
    assert a.currency_calls() == []
    a.flush_timers()
    assert a.currency_calls() == [515, 1792]


def test_a_display_update_with_a_payload_also_reads_the_staged_balance():  # [RED]
    a = boot([1792])
    a.set_currency(1792, quantity=10)
    login(a)
    a.set_currency(1792, quantity=60)
    a.fire("CURRENCY_DISPLAY_UPDATE", 1792, 60, 50, 3)
    a.flush_timers()
    assert entry(a, 1792)["quantity"] == 60


def test_a_display_update_before_login_is_harmless_and_login_reads_current_balances():  # [RED]
    a = boot([1792])
    a.set_currency(1792, quantity=5)
    a.fire("CURRENCY_DISPLAY_UPDATE")
    a.fire("CURRENCY_DISPLAY_UPDATE")
    a.flush_timers()
    a.login()
    a.flush_timers()
    assert [e["quantity"] for e in a.currencies()["list"]] == [5]
    assert ids_of(a) == [1792]


def test_a_pending_debounce_at_logout_does_not_clobber_the_logout_snapshot():  # [RED]
    a = boot([1792])
    a.set_currency(1792, quantity=10)
    login(a)
    a.set_currency(1792, quantity=30)
    a.fire("CURRENCY_DISPLAY_UPDATE")   # timer not flushed
    a.logout()
    assert entry(a, 1792)["quantity"] == 30
    a.flush_timers()
    assert entry(a, 1792)["quantity"] == 30


def test_a_second_login_replaces_the_section_instead_of_appending():  # [RED]
    a = boot([515, 1792])
    a.set_currency(515, quantity=1)
    a.set_currency(1792, quantity=2)
    login(a)
    first = a.currencies()["list"]
    login(a)   # /reload
    assert a.currencies()["list"] == first and ids_of(a) == [515, 1792]


def test_a_currency_that_stops_answering_leaves_the_next_snapshot():  # [RED]
    a = boot([515, 1792])
    a.set_currency(515, quantity=1)
    a.set_currency(1792, quantity=2)
    login(a)
    assert ids_of(a) == [515, 1792]
    a.clear_currency(515)
    a.logout()
    assert ids_of(a) == [1792]


# =============================================================================
# Capture requirements (D5, 0353)
# =============================================================================
def test_a_missing_catalog_global_writes_nothing_and_reports_the_bare_name():  # [RED]
    a = boot(None)
    a.set_currency(515, quantity=3)
    a.login()
    _refresh(a)
    assert a.currencies() is None
    assert a.currency_calls() == []
    assert a.unavailable()["currencies"] == [REPORT]


def test_a_catalog_without_the_running_version_reports_unavailable():  # [RED]
    a = load_addon(client="forever", currency_catalog={"1.59.9": [515]})
    a.set_currency(515, quantity=3)
    a.login()
    _refresh(a)
    assert a.currencies() is None and a.currency_calls() == []
    assert a.unavailable()["currencies"] == [REPORT]


def test_an_empty_string_entry_is_available_writes_no_section_and_reports_nothing():  # [GUARD]
    a = boot("")
    a.set_currency(515, quantity=3)
    a.login()
    _refresh(a)
    assert a.currencies() is None and a.currency_calls() == []
    assert "currencies" not in (a.unavailable() or {})


def test_a_working_catalog_is_not_reported_and_other_facets_are_unaffected():  # [RED]
    ok = boot([515])
    ok.set_currency(515, quantity=1)
    ok.login()
    _refresh(ok)
    missing = boot(None)
    missing.login()
    _refresh(missing)
    assert "currencies" not in ok.unavailable()
    assert "currencies" in missing.unavailable()
    rest_ok = {k: v for k, v in ok.unavailable().items() if k != "currencies"}
    rest_missing = {k: v for k, v in missing.unavailable().items() if k != "currencies"}
    assert rest_ok == rest_missing


@pytest.mark.parametrize("dropped", ["C_CurrencyInfo.GetCurrencyInfo", "C_CurrencyInfo"])
def test_a_missing_api_reports_the_function_and_writes_nothing(dropped):  # [RED]
    a = boot([515])
    a.set_currency(515, quantity=1)
    a.drop_api(dropped)
    a.login()
    _refresh(a)
    assert a.currencies() is None
    assert API in a.unavailable()["currencies"]


def test_a_missing_catalog_and_a_missing_api_name_both_sorted():  # [RED]
    a = boot(None)
    a.drop_api("C_CurrencyInfo.GetCurrencyInfo")
    a.login()
    _refresh(a)
    report = a.unavailable()["currencies"]
    assert set(report) >= {API, REPORT}
    assert report == sorted(report)


def test_a_previous_sessions_section_survives_a_session_that_cannot_capture():  # [RED]
    prev = boot([1792])
    prev.set_time(500)
    prev.set_currency(1792, quantity=7)
    login(prev)
    b = load_addon(client="forever", saved_vars={"Ironledger_CaptureDB": prev.db()})
    b.set_time(T0)
    b.login()
    _refresh(b)
    b.logout()
    assert b.currencies() == {"ts": 500, "list": [{"id": 1792, "quantity": 7, "discovered": True}]}
    assert b.unavailable()["currencies"] == [REPORT]


