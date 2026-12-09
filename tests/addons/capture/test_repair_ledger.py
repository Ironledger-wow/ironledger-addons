"""ADR 0336 -- the first-party REPAIR ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per vendor repair-all into a new per-character
`["repairLedger"]` section. The capture
lives in a NEW file, `addons/Ironledger_Capture/RepairLedger.lua`, listed in the toc after
`TaxiLedger.lua` and sharing the private namespace `ns`. Specs drive the REAL addon through
`tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69913, `tests/client_profiles/measurements/
forever_beta_1.60.1.69913_ledger_pass.json` `repair`): MERCHANT_SHOW (npc GUID
`Creature-0-4621-2991-81990-271465-00003012FF`), `RepairAllItems()`, UPDATE_INVENTORY_DURABILITY
x5, PLAYER_MONEY (0.6 s after the call, 351 -> 338), MERCHANT_CLOSED x2. `GetRepairAllCost()`
still answers `(13, true)` in the post-hook.

Binding rulings (R1-R3, orchestrator plan): the `RepairAllItems` post-hook (`ns.onLedgerHook`)
reads cost = `ns.cleanNumber(GetRepairAllCost())` and balance = `ns.cleanNumber(GetMoney())` and
arms ONE pending {ts, cost, balance, npcId}; a cost that is nil / secret / <= 0 or an unreadable
balance arms nothing. A later hook replaces it; PLAYER_LOGOUT discards it; MERCHANT_CLOSED never
touches it (it only forgets the remembered merchant). MERCHANT_SHOW remembers an npc id only from
a `Creature-` GUID (7th dash field), anything else clears it. PLAYER_MONEY commits
`{ts = hook time, copper = the HOOK cost (never the delta), npcId?}` when the balance is readable,
LOWER than the hook balance, and within REPAIR_COMMIT_WINDOW_SEC = 10 of the hook; a non-fall
leaves the pending alone; a fall after the window clears it and writes nothing. Ring
`REPAIR_LEDGER_CAP = 500`.
FACETS `repairLedger`: required `event:PLAYER_MONEY`, `event:MERCHANT_SHOW`, `RepairAllItems`,
`GetRepairAllCost`, `GetMoney`; optional `UnitGUID`.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and
must stay green once it lands.
"""
from __future__ import annotations

import re


from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
REPAIR_API = ("RepairAllItems", "GetRepairAllCost")
T0 = 1790000000
NPC = 271465
GUID = "Creature-0-4621-2991-81990-271465-00003012FF"
BALANCE = 351
COST = 13


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon with the
    measured balance (351), repair cost (13) and merchant GUID staged, the clock at T0."""
    a = load_addon(client=client, **kw)
    a.set_time(T0)
    a.set_money(BALANCE)
    a.set_repair_cost(COST)
    a.set_npc_guid(GUID)
    return a


def _hook(a):
    """Open the merchant (reads the staged GUID) and press repair-all: the hook arms a pending
    repair, nothing is written yet."""
    a.merchant_show()
    a.repair_all_items()


def _fall(a, to=BALANCE - COST):
    """The charge: the balance drops and PLAYER_MONEY fires."""
    a.set_money(to)
    a.player_money()


def _repair(a, ts=T0, cost=COST, before=BALANCE):
    """One whole visit: hook at `ts`, charge a moment later."""
    a.set_time(ts)
    a.set_money(before)
    a.set_repair_cost(cost)
    _hook(a)
    a.set_time(ts + 1)
    _fall(a, before - cost)


def _then_a_healthy_repair_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal repair books exactly
    ONE row (and the earlier rejection left nothing behind)."""
    a.set_repair_cost(COST)
    a.set_npc_guid(GUID)
    _repair(a, ts=T0 + 5000, before=5000)
    assert [(r["ts"], r["copper"]) for r in a.repair_ledger()] == [(T0 + 5000, COST)]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(T0 + 90000 + n)
    a.set_money(90000 + n)
    a.player_money()
    a.flush_timers()


ROW = {"ts": T0, "copper": COST, "npcId": NPC, "kind": "all"}


# -- 1-4: the row and when it lands ------------------------------------------------------

def test_measured_sequence_writes_exactly_one_row_with_hook_time_cost_and_npc_id():
    """[RED] The measured sequence yields ONE row {ts, copper, npcId} (those three keys); the
    ts is the hook's, the npc id is the 7th dash field of the GUID (not the zone or instance
    fields), the base RepairAllItems still ran (the hook is a post-hook)."""
    a = _boot()
    a.fire("PLAYER_INTERACTION_MANAGER_FRAME_SHOW", 3)
    a.merchant_show()
    a.fire("PLAYER_INTERACTION_MANAGER_FRAME_SHOW", 5)
    a.fire("MERCHANT_UPDATE")
    a.repair_all_items()
    for _ in range(5):
        a.fire("UPDATE_INVENTORY_DURABILITY")
    a.set_time(T0 + 1)
    _fall(a)
    a.merchant_closed()
    a.merchant_closed()
    a.flush_timers()
    assert a.repair_ledger() == [ROW]
    assert a.repair_all_calls() == 1


def test_nothing_is_written_at_the_hook_before_the_money_falls():
    """[RED] A repair that never charges (a guild-bank repair, a refused one) writes no row and
    no section; the hook alone, a flush and a PLAYER_MONEY that did not move the balance add
    nothing; a healthy repair afterwards lands alone."""
    a = _boot()
    _hook(a)
    a.flush_timers()
    assert a.repair_ledger() == [] and "repairLedger" not in a.char()
    a.set_time(T0 + 1)
    a.player_money()                      # balance unchanged at 351
    a.set_time(T0 + 20)
    a.player_money()
    assert a.repair_ledger() == [] and "repairLedger" not in a.char()
    _then_a_healthy_repair_lands_alone(a)


def test_a_balance_rise_commits_nothing_and_keeps_the_pending_for_the_real_fall():
    """[RED] A coin pickup between the call and the charge (balance ABOVE the hook balance)
    neither commits nor kills the pending repair; the later fall below the hook balance books
    ONE row at the hook's ts and cost."""
    a = _boot()
    _hook(a)
    a.set_time(T0 + 1)
    a.set_money(BALANCE + 5)
    a.player_money()
    assert a.repair_ledger() == []
    a.set_time(T0 + 2)
    _fall(a, BALANCE - COST)
    assert a.repair_ledger() == [ROW]


def test_stored_copper_is_the_hook_cost_never_the_money_delta():
    """[RED] A fall of 51 (the repair plus an unrelated spend in the window) still stores the
    13 the hook read."""
    a = _boot()
    _hook(a)
    a.set_time(T0 + 1)
    _fall(a, BALANCE - 51)
    assert a.repair_ledger() == [ROW]


# -- 5-8: the commit window and the one-row rules ----------------------------------------

def test_commit_window_two_and_ten_seconds_commit_eleven_does_not():
    """[RED] R2: a fall 2 s and 10 s after the hook commits the row stamped at the hook; 11 s
    after (outside REPAIR_COMMIT_WINDOW_SEC = 10) writes nothing, and a later fall with no new
    hook writes nothing either (the stale pending was cleared)."""
    rows = {}
    for delay in (2, 10, 11):
        a = _boot()
        _hook(a)
        a.set_time(T0 + delay)
        _fall(a)
        rows[delay] = a.repair_ledger()
        if delay == 11:
            a.set_time(T0 + 12)
            _fall(a, 100)
            assert a.repair_ledger() == []
    assert rows[2] == [ROW] and rows[10] == [ROW]
    assert rows[11] == []


def test_an_unrelated_fall_after_the_window_is_not_attributed_to_a_stale_repair():
    """[RED] A hook with no fall, then a vendor purchase 500 s later, books nothing and clears
    the stale pending; a healthy repair afterwards lands alone."""
    a = _boot()
    _hook(a)
    a.set_time(T0 + 500)
    _fall(a, 200)
    assert a.repair_ledger() == [] and "repairLedger" not in a.char()
    _then_a_healthy_repair_lands_alone(a)


def test_one_hook_books_one_row_and_a_second_visit_books_a_second():
    """[RED] After the commit the pending is gone: further falls add nothing; a later separate
    repair at another merchant is a second row with its own cost and npc id."""
    a = _boot()
    _hook(a)
    a.set_time(T0 + 1)
    _fall(a)
    a.set_time(T0 + 2)
    _fall(a, 300)
    a.set_time(T0 + 3)
    _fall(a, 200)
    assert a.repair_ledger() == [ROW]
    a.merchant_closed()
    a.set_npc_guid("Creature-0-4621-2991-81990-999-0000000001")
    _repair(a, ts=T0 + 2000, cost=7, before=1000)
    assert a.repair_ledger() == [ROW, {"ts": T0 + 2000, "copper": 7, "npcId": 999, "kind": "all"}]


def test_a_second_hook_replaces_the_pending_repair():
    """[RED] A double click before the charge: only the later hook's ts and cost are booked,
    once."""
    a = _boot()
    a.set_repair_cost(20)
    _hook(a)
    a.set_time(T0 + 2)
    a.set_repair_cost(COST)
    a.repair_all_items()
    a.set_time(T0 + 3)
    _fall(a)
    assert a.repair_ledger() == [{"ts": T0 + 2, "copper": COST, "npcId": NPC, "kind": "all"}]


# -- 9-11: unreadable and degenerate reads -----------------------------------------------

def test_a_cost_that_is_zero_negative_or_unreadable_writes_nothing_and_never_raises():
    """[RED] R1: cost 0 (nothing to repair), a nil, secret, negative or non-numeric cost and a
    raising accessor arm no pending, so even a following money fall books nothing and no secret
    reaches SavedVariables; a healthy repair afterwards lands alone."""
    for bad in (0, None, "secret", -5, "abc"):
        a = _boot()
        a.set_repair_cost(bad, can_repair=bad != 0)
        _hook(a)
        a.set_time(T0 + 1)
        _fall(a, 300)
        assert a.repair_ledger() == [] and "repairLedger" not in a.char(), bad
        assert "__secret__" not in a.saved_variables_text(), bad
        _then_a_healthy_repair_lands_alone(a)
    b = _boot()
    b.set_repair_cost(COST, raises=True)
    _hook(b)                                   # must not raise
    b.set_time(T0 + 1)
    _fall(b)
    assert b.repair_ledger() == []
    b.set_repair_cost(COST, raises=False)
    _then_a_healthy_repair_lands_alone(b)


def test_a_secret_balance_cannot_prove_a_fall():
    """[RED] A secret GetMoney() at the hook arms nothing; a clean hook followed by a secret
    PLAYER_MONEY commits nothing but keeps the pending, and the real fall inside the window then
    books the row. Nothing secret is stored."""
    a = _boot()
    a.set_money_secret(True)
    _hook(a)
    a.set_money_secret(False)
    a.set_time(T0 + 1)
    _fall(a, 1)
    assert a.repair_ledger() == []

    b = _boot()
    _hook(b)
    b.set_money_secret(True)
    b.set_time(T0 + 1)
    b.player_money()
    assert b.repair_ledger() == []
    b.set_money_secret(False)
    b.set_time(T0 + 2)
    _fall(b)
    assert b.repair_ledger() == [ROW]
    assert "__secret__" not in a.saved_variables_text()
    assert "__secret__" not in b.saved_variables_text()


def test_a_money_fall_with_no_repair_call_writes_nothing():
    """[GUARD] A durability event, a cursor (single item) repair and a vendor purchase all move
    money without RepairAllItems: the floor is deliberate, nothing is booked."""
    a = _boot()
    a.merchant_show()
    a.fire("UPDATE_INVENTORY_DURABILITY")
    a.set_time(T0 + 1)
    _fall(a)
    assert a.repair_ledger() == [] and "repairLedger" not in a.char()


# -- 12-17: the merchant id --------------------------------------------------------------

def test_npc_id_is_read_at_merchant_show_and_snapshotted_at_the_hook():
    """[RED] UnitGUID("npc") may be nil by the hook (read at MERCHANT_SHOW, not at the hook), and
    a different merchant opening between the call and the charge cannot relabel the row."""
    a = _boot()
    a.merchant_show()
    a.set_npc_guid(None)
    a.repair_all_items()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.repair_ledger() == [ROW]

    b = _boot()
    _hook(b)
    b.set_npc_guid("Creature-0-4621-2991-81990-888-0000000002")
    b.merchant_show()
    b.set_time(T0 + 1)
    _fall(b)
    assert b.repair_ledger() == [ROW]


def test_merchant_closed_never_commits_or_discards_a_pending_repair():
    """[RED] MERCHANT_CLOSED fires before the lagging PLAYER_MONEY as often as after it: closing
    twice between the call and the charge still books the row, with its npc id."""
    a = _boot()
    _hook(a)
    a.merchant_closed()
    a.merchant_closed()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.repair_ledger() == [ROW]


def test_merchant_closed_forgets_the_remembered_merchant_and_the_latest_show_wins():
    """[RED] A hook after the merchant closed carries no npc id (never the previous merchant's);
    two shows without a close keep the second; a hook with no show at all has none."""
    a = _boot()
    a.merchant_show()
    a.merchant_closed()
    a.repair_all_items()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.repair_ledger() == [{"ts": T0, "copper": COST, "kind": "all"}]

    b = _boot()
    b.set_npc_guid("Creature-0-4621-2991-81990-111-0000000001")
    b.merchant_show()
    b.set_npc_guid("Creature-0-4621-2991-81990-222-0000000002")
    b.merchant_show()
    b.repair_all_items()
    b.set_time(T0 + 1)
    _fall(b)
    assert b.repair_ledger() == [{"ts": T0, "copper": COST, "npcId": 222, "kind": "all"}]

    c = _boot()
    c.repair_all_items()                       # never saw MERCHANT_SHOW (a /reload with the window open)
    c.set_time(T0 + 1)
    _fall(c)
    assert c.repair_ledger() == [{"ts": T0, "copper": COST, "kind": "all"}]


def test_only_a_creature_guid_yields_an_npc_id_and_the_row_is_kept_without_one():
    """[RED] A nil, secret, non-string, empty, Player-, GameObject-, truncated or non-numeric
    GUID gives a row with the npcId key ABSENT (never 0 or a string); the cost is still real
    spend. A Creature GUID with id 0 stores no id either."""
    for guid in (None, "secret", 12345, "", "Player-4621-0000ABCD",
                 "GameObject-0-4621-2991-81990-1618-000030B545",
                 "Creature-0-4621-2991-81990-abc-00003012FF", "Creature-0-4621",
                 "Creature-0-1-1-1-0-00000000AA"):
        a = _boot()
        a.set_npc_guid(guid)
        _hook(a)
        a.set_time(T0 + 1)
        _fall(a)
        assert a.repair_ledger() == [{"ts": T0, "copper": COST, "kind": "all"}], guid
        assert "__secret__" not in a.saved_variables_text(), guid


# -- 18-20: logout, reload, rows survive -------------------------------------------------

def test_logout_and_reload_drop_a_pending_repair_and_never_resurrect_it():
    """[RED] A hook with no charge is lost at PLAYER_LOGOUT and at a reload: a later fall books
    nothing."""
    a = _boot()
    _hook(a)
    a.logout()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.repair_ledger() == [] and "repairLedger" not in a.char()
    b = _boot()
    _hook(b)
    b.reload()
    b.set_time(T0 + 1)
    _fall(b)
    assert b.repair_ledger() == []
    _then_a_healthy_repair_lands_alone(a)
    _then_a_healthy_repair_lands_alone(b)


def test_reload_keeps_rows_installs_one_hook_and_the_ring_keeps_appending_in_order():
    """[RED] After Addon.reload() earlier rows persist and a new repair writes exactly ONE row
    (no doubled hook or listener)."""
    a = _boot()
    _repair(a, ts=T0, cost=13, before=1000)
    a.reload()
    a.set_npc_guid(GUID)
    _repair(a, ts=T0 + 2000, cost=7, before=1000)
    assert a.repair_ledger() == [ROW, {"ts": T0 + 2000, "copper": 7, "npcId": NPC, "kind": "all"}]


def test_ring_is_capped_at_500_and_evicts_the_oldest_first():
    """[RED] REPAIR_LEDGER_CAP = 500, FIFO: 501 repairs leave 500 rows, the first evicted."""
    a = _boot()
    for i in range(1, 502):
        _repair(a, ts=T0 + 10 * i, cost=i, before=100000)
    rows = a.repair_ledger()
    assert len(rows) == 500
    assert rows[0]["copper"] == 2 and rows[-1]["copper"] == 501


# -- the existing facets ---------------------------------------------------------


def test_guard_money_history_and_the_original_repair_call_are_unchanged():
    """[GUARD] The ledger adds a listener and a post-hook only: the base RepairAllItems still
    runs and the debounced money capture still records the post-repair balance."""
    a = _boot()
    _hook(a)
    a.set_time(T0 + 1)
    _fall(a)
    a.flush_timers()
    assert a.repair_all_calls() == 1
    money = a.char().get("money")
    last = money[max(money)] if isinstance(money, dict) else money[-1]
    assert last["copper"] == BALANCE - COST


# -- 24-26: files, capability report, version --------------------------------------------

def test_toc_lists_the_repair_ledger_after_the_other_ledgers_and_the_default_boot_runs_it():
    """[RED] One file per ledger, toc-listed AFTER Ironledger_Capture.lua, QuestLedger.lua,
    LootLedger.lua and TaxiLedger.lua, starting with the private-namespace line; the default
    boot executes the toc's list and the ledger works."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "RepairLedger.lua" in toc
    assert toc.index("RepairLedger.lua") > toc.index("TaxiLedger.lua") \
        > toc.index("LootLedger.lua") > toc.index("QuestLedger.lua") \
        > toc.index("Ironledger_Capture.lua")
    text = (LUA_DIR / "RepairLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _repair(a)
    assert len(a.repair_ledger()) == 1


def test_forever_profile_knows_the_repair_api_and_a_missing_required_one_is_reported():
    """[RED] The measured names are in the Forever profile; a client lacking a REQUIRED event or
    accessor reports `repairLedger` unavailable (ADR 0353) without bricking the addon. (GetMoney and
    UnitGUID cannot be dropped in this harness: the existing core calls both unguarded, so a boot
    without them captures nothing to report; both stay required/optional in FACETS unspecced here.)"""
    profile = load_client_profile("forever")
    assert set(REPAIR_API) <= set(profile["api"])
    a = _boot()
    a.login()
    assert a.is_registered("MERCHANT_SHOW") and a.is_registered("PLAYER_MONEY")
    _refresh(a)
    assert "repairLedger" not in (a.unavailable() or {})

    b = _boot(absent_events=("MERCHANT_SHOW",))
    _refresh(b)
    assert b.db().get("chars"), "an unknown event must not brick the addon"
    assert "repairLedger" in (b.unavailable() or {})
    for accessor in REPAIR_API:
        c = _boot(absent_api=(accessor,))
        _refresh(c)
        assert "repairLedger" in (c.unavailable() or {}), accessor
        assert c.repair_ledger() == []


def test_schema_version_is_bumped_and_written():
    """[RED] SCHEMA_VERSION moves past the 76 the taxi ledger took (HEAD at plan time) and is the
    version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 77
    assert a.db().get("v") == SCHEMA_VERSION
