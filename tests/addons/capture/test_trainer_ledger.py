"""ADR 0336 -- the first-party TRAINER ledger, Lua addon side (red phase, ADR 0139).

Ironledger_Capture captures one dated row per paid or free trainer purchase into a new
per-character `["trainerLedger"]` section. The capture lives in a NEW file, `addons/Ironledger_Capture/TrainerLedger.lua`, listed
in the toc after `RepairLedger.lua` and sharing the private namespace `ns`. Specs drive the REAL
addon through `tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever 1.60.1.69913, `tests/client_profiles/measurements/
forever_beta_1.60.1.69913_ledger_pass.json` `trainer_spend`): TRAINER_SHOW, TRAINER_UPDATE,
`BuyTrainerService(1)`, CHAT_MSG_SYSTEM "You have learned how to create a new item", TRAINER_UPDATE
x2, PLAYER_MONEY (0.4 s after the call, 1130 -> 980), TRAINER_CLOSED. In the post-hook
`GetTrainerServiceInfo(1)` -> "Cerulean Dye", `GetTrainerServiceCost(1)` -> 150,
`GetTrainerServiceSkillLine(1)` -> "Alchemy", `UnitGUID("npc")` ->
`Creature-0-4621-2991-81990-257005-00003012FF`. Both purchases were `BuyTrainerService(1)`: the
list re-indexes after a purchase.

Binding rulings (R1-R5, orchestrator plan). The `BuyTrainerService` post-hook (`ns.onLedgerHook`)
reads service (first return of GetTrainerServiceInfo; unreadable/empty -> nothing), cost
(`ns.cleanNumber(GetTrainerServiceCost(i))`; nil/secret/negative -> nothing), profession
(`GetTrainerServiceSkillLine`, unreadable -> absent), npcId (a `Creature-` GUID's 6th dash field,
id > 0, else absent), balance (`ns.cleanNumber(GetMoney())`, unreadable -> not queued) and
`time()`. Cost 0 commits at once. Cost > 0 QUEUES a pending purchase (never replaced); on
PLAYER_MONEY with a readable balance entries older than TRAINER_WINDOW_SEC = 10 s are dropped,
then fall = (oldest remaining entry's balance) - (current balance) and queued entries commit
oldest first while their cumulative cost <= fall (committed copper = each entry's own hook cost).
A non-fall commits nothing; PLAYER_LOGOUT discards the queue; TRAINER_SHOW / TRAINER_CLOSED never
touch it. Row keys: ts, service, profession?, copper, npcId?. Ring `TRAINER_LEDGER_CAP = 500`;
FACETS `trainerLedger`: required
BuyTrainerService, GetTrainerServiceInfo, GetTrainerServiceCost, GetMoney, event:PLAYER_MONEY;
optional GetTrainerServiceSkillLine, UnitGUID. The older ADR 0113 BuyTrainerService hook is
unchanged.

Every `[RED]` fails today because the ledger does not exist; every `[GUARD]` passes today and
must stay green once it lands.
"""
from __future__ import annotations

import re


from tests.wow_addon_harness import (addon_dir, SCHEMA_VERSION, addon_files_from_toc, load_addon,
                                     load_client_profile)

LUA_DIR = addon_dir()
TRAINER_API = ("GetTrainerServiceCost", "GetTrainerServiceSkillLine")
T0 = 1790000000
NPC = 257005
GUID = "Creature-0-4621-2991-81990-257005-00003012FF"
BALANCE = 1130
COST = 150
SERVICE = "Cerulean Dye"
LINE = "Alchemy"
ROW = {"ts": T0, "service": SERVICE, "profession": LINE, "copper": COST, "npcId": NPC}


# -- helpers -------------------------------------------------------------------

def _boot(client: str = "forever", **kw):
    """A booted addon with the
    measured balance (1130), service 1 (Cerulean Dye, 150, Alchemy) and trainer GUID staged, the
    clock at T0."""
    a = load_addon(client=client, **kw)
    a.set_time(T0)
    a.set_money(BALANCE)
    a.set_trainer_service(1, SERVICE, COST, LINE)
    a.set_npc_guid(GUID)
    return a


def _fall(a, to=BALANCE - COST):
    """The charge: the balance drops and PLAYER_MONEY fires."""
    a.set_money(to)
    a.player_money()


def _learn(a, ts=T0, service=SERVICE, cost=COST, line=LINE, before=BALANCE):
    """One whole purchase: hook at `ts`, charge a moment later."""
    a.set_time(ts)
    a.set_money(before)
    a.set_trainer_service(1, service, cost, line)
    a.buy_trainer_service(1)
    a.set_time(ts + 1)
    _fall(a, before - cost)


def _then_a_healthy_purchase_lands_alone(a):
    """Give a "writes nothing" spec teeth: after the discarded input a normal purchase books
    exactly ONE row (and the earlier rejection left nothing behind)."""
    a.set_npc_guid(GUID)
    _learn(a, ts=T0 + 5000, service="Healthy", cost=20, before=5000)
    assert [(r["ts"], r["service"], r["copper"]) for r in a.trainer_ledger()] \
        == [(T0 + 5000, "Healthy", 20)]


def _refresh(a, n=1):
    """One debounced money capture so the character entry carries its report/version keys."""
    a.set_time(T0 + 90000 + n)
    a.set_money(90000 + n)
    a.player_money()
    a.flush_timers()


# -- 1-5: the row and when it lands ------------------------------------------------------

def test_measured_sequence_writes_exactly_one_row_with_hook_time_and_reads():
    """[RED] The measured sequence yields ONE row with exactly {ts, service, profession, copper,
    npcId}; the ts is the hook's (not the later money event's), the npc id is the 6th dash field
    of the GUID, the base BuyTrainerService still ran (the hook is a post-hook)."""
    a = _boot()
    a.trainer_show()
    a.fire("TRAINER_UPDATE")
    a.buy_trainer_service(1)
    a.fire("CHAT_MSG_SYSTEM", "You have learned how to create a new item: Cerulean Dye.")
    a.fire("TRAINER_UPDATE")
    a.fire("TRAINER_UPDATE")
    a.set_time(T0 + 1)
    _fall(a)
    a.trainer_closed()
    a.flush_timers()
    assert a.trainer_ledger() == [ROW]
    assert a.trainer_buy_calls() == [1]


def test_nothing_is_written_at_the_hook_before_the_money_falls():
    """[RED] A purchase that never charges (not enough gold) writes no row and no section; the
    hook alone, a flush and a PLAYER_MONEY that did not move the balance add nothing; a healthy
    purchase afterwards lands alone."""
    a = _boot()
    a.buy_trainer_service(1)
    a.flush_timers()
    assert a.trainer_ledger() == [] and "trainerLedger" not in a.char()
    a.set_time(T0 + 1)
    a.player_money()                      # balance unchanged at 1130
    assert a.trainer_ledger() == [] and "trainerLedger" not in a.char()
    _then_a_healthy_purchase_lands_alone(a)


def test_free_service_commits_at_once_and_a_later_money_event_adds_nothing():
    """[RED] R2: a cost-0 service is a row immediately (copper 0), with no money check, and is not
    committed twice by a following PLAYER_MONEY (unchanged or a later fall)."""
    a = _boot()
    a.set_trainer_service(1, "Parry", 0, "Combat")
    a.buy_trainer_service(1)
    free = {"ts": T0, "service": "Parry", "profession": "Combat", "copper": 0, "npcId": NPC}
    assert a.trainer_ledger() == [free]
    a.player_money()
    _fall(a, 400)
    assert a.trainer_ledger() == [free]


def test_free_service_does_not_consume_or_reorder_a_paid_pending():
    """[RED] A free buy while a paid buy awaits its fall writes the free row now and the paid row
    only on the fall: ring order is commit order, each row stamped with its own hook time."""
    a = _boot()
    a.buy_trainer_service(1)                              # paid, queued
    a.set_time(T0 + 1)
    a.set_trainer_service(1, "Free Two", 0, LINE)
    a.buy_trainer_service(1)
    free = {"ts": T0 + 1, "service": "Free Two", "profession": LINE, "copper": 0, "npcId": NPC}
    assert a.trainer_ledger() == [free]
    a.set_time(T0 + 2)
    _fall(a)
    assert a.trainer_ledger() == [free, ROW]


def test_two_sequential_purchases_re_indexed_each_become_one_row():
    """[RED] The measured re-indexing: two buys, both BuyTrainerService(1), each settled by its
    own PLAYER_MONEY, give two rows in order (identity is the name read at the hook)."""
    a = _boot()
    _learn(a, ts=T0)
    assert a.trainer_ledger() == [ROW]
    _learn(a, ts=T0 + 5, service="Second Recipe", before=BALANCE - COST)
    assert a.trainer_ledger() == [
        ROW, {"ts": T0 + 5, "service": "Second Recipe", "profession": LINE, "copper": COST,
              "npcId": NPC}]


# -- 6-11: the queue ---------------------------------------------------------------------

def test_two_buys_inside_the_money_lag_both_survive_one_event_at_a_time():
    """[RED] R3: a second hook before the first fall QUEUES (never replaces): the first fall
    covers only the oldest purchase, the next fall (measured from the oldest remaining entry's
    own hook balance) commits the second."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_trainer_service(1, "Second Recipe", COST, LINE)    # the list re-indexed; money still lags
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    _fall(a, BALANCE - COST)
    assert [r["service"] for r in a.trainer_ledger()] == [SERVICE]
    a.set_time(T0 + 2)
    _fall(a, BALANCE - 2 * COST)
    rows = a.trainer_ledger()
    assert [(r["service"], r["copper"], r["ts"]) for r in rows] \
        == [(SERVICE, COST, T0), ("Second Recipe", COST, T0)]


def test_two_buys_settled_by_one_coalesced_money_event():
    """[RED] One PLAYER_MONEY whose fall covers both queued costs commits both, oldest first; a
    repeated event adds nothing."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_trainer_service(1, "Second Recipe", COST, LINE)
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    _fall(a, BALANCE - 2 * COST)
    a.player_money()
    rows = a.trainer_ledger()
    assert [(r["service"], r["copper"]) for r in rows] \
        == [(SERVICE, COST), ("Second Recipe", COST)]


def test_a_second_hook_that_reads_the_updated_balance_settles_from_its_own_baseline():
    """[RED] The second hook ran after the balance had already dropped (baseline 980): the first
    fall commits only the oldest; the second settles against its OWN baseline."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_money(BALANCE - COST)                              # money already moved, event not yet
    a.set_trainer_service(1, "Second Recipe", COST, LINE)
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    a.player_money()
    assert [r["service"] for r in a.trainer_ledger()] == [SERVICE]
    a.set_time(T0 + 2)
    _fall(a, BALANCE - 2 * COST)
    assert [r["service"] for r in a.trainer_ledger()] == [SERVICE, "Second Recipe"]


def test_a_fall_smaller_than_the_cost_commits_nothing_until_it_covers_it():
    """[RED] R3: a fall of 50 against a 150 cost covers nothing, so no row and the entry stays
    queued; once the balance has fallen the full 150 the row books the hook's cost."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    _fall(a, BALANCE - 50)
    assert a.trainer_ledger() == []
    a.set_time(T0 + 2)
    _fall(a, BALANCE - COST)
    assert a.trainer_ledger() == [ROW]


def test_stored_copper_is_the_hook_cost_never_the_money_delta():
    """[RED] A fall of 201 (the purchase plus an unrelated spend in the window) still stores the
    150 the hook read, once."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    _fall(a, BALANCE - 201)
    a.player_money()
    assert a.trainer_ledger() == [ROW]


def test_a_balance_rise_commits_nothing_and_keeps_the_pending_for_the_real_fall():
    """[RED] A coin pickup between the call and the charge (balance ABOVE the hook balance)
    neither commits nor kills the queued purchase; the later fall books ONE row at the hook's ts
    and cost."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    _fall(a, BALANCE + 100)
    assert a.trainer_ledger() == []
    a.set_time(T0 + 2)
    _fall(a, BALANCE - COST)
    assert a.trainer_ledger() == [ROW]


def test_one_fall_commits_once_and_a_later_fall_adds_nothing():
    """[RED] After the commit the queue is empty: further falls add nothing."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_time(T0 + 1)
    _fall(a)
    a.set_time(T0 + 2)
    _fall(a, 700)
    a.set_time(T0 + 3)
    _fall(a, 100)
    assert a.trainer_ledger() == [ROW]


# -- 12-15: the window and the lifecycle -------------------------------------------------

def test_commit_window_two_seconds_commits_eleven_does_not():
    """[RED] A fall 2 s after the hook commits the row stamped at the hook; 11 s after (outside
    TRAINER_WINDOW_SEC = 10) writes nothing, and a later fall with no new hook writes nothing
    either (the stale entry was dropped)."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_time(T0 + 2)
    _fall(a)
    assert a.trainer_ledger() == [ROW]
    b = _boot()
    b.buy_trainer_service(1)
    b.set_time(T0 + 11)
    _fall(b)
    assert b.trainer_ledger() == [] and "trainerLedger" not in b.char()
    b.set_time(T0 + 12)
    _fall(b, 100)
    assert b.trainer_ledger() == []


def test_a_stale_pending_is_dropped_and_the_next_hook_settles_alone():
    """[RED] An expired queued purchase never leaks into a later one: after the first went
    unsettled for 100 s, a fresh hook and its fall book ONLY the fresh purchase."""
    a = _boot()
    a.buy_trainer_service(1)                                  # Old: never settled
    a.set_time(T0 + 100)
    a.set_trainer_service(1, "New Recipe", 200, LINE)
    a.buy_trainer_service(1)
    a.set_time(T0 + 101)
    _fall(a, BALANCE - 200)
    assert a.trainer_ledger() == [
        {"ts": T0 + 100, "service": "New Recipe", "profession": LINE, "copper": 200,
         "npcId": NPC}]


def test_trainer_frame_events_neither_commit_nor_discard_a_pending_purchase():
    """[RED] TRAINER_CLOSED fires before the lagging PLAYER_MONEY as often as after it, and a
    TRAINER_SHOW is no reset: closing and reopening between the call and the charge still books
    the row."""
    a = _boot()
    a.trainer_show()
    a.buy_trainer_service(1)
    a.trainer_closed()
    a.trainer_show()
    a.fire("TRAINER_UPDATE")
    a.trainer_closed()
    assert a.trainer_ledger() == []
    _fall(a)
    assert a.trainer_ledger() == [ROW]


def test_logout_and_reload_drop_a_pending_purchase_and_never_resurrect_it():
    """[RED] A hook with no charge is lost at PLAYER_LOGOUT and at a reload (nothing about the
    queue reaches SavedVariables): a later fall books nothing."""
    a = _boot()
    a.buy_trainer_service(1)
    a.logout()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.trainer_ledger() == [] and "trainerLedger" not in a.char()
    b = _boot()
    b.buy_trainer_service(1)
    assert "pending" not in b.saved_variables_text().lower()
    b.reload()
    b.set_time(T0 + 1)
    _fall(b)
    assert b.trainer_ledger() == [] and "trainerLedger" not in b.char()
    _then_a_healthy_purchase_lands_alone(a)
    _then_a_healthy_purchase_lands_alone(b)


def test_values_are_the_hooks_even_if_the_trainer_state_changes_before_the_fall():
    """[RED] Service, profession, cost and npc are read at the hook, not at the money event: the
    list re-indexing and the target clearing before the fall cannot relabel the row."""
    a = _boot()
    a.buy_trainer_service(1)
    a.set_trainer_service(1, "Something Else", 999, "Mining")
    a.set_npc_guid(None)
    a.trainer_closed()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.trainer_ledger() == [ROW]


# -- 16-20: unreadable and degenerate reads ----------------------------------------------

def test_an_unreadable_cost_writes_nothing_queues_nothing_and_never_raises():
    """[RED] R1: a nil, secret, negative or non-numeric cost and a raising accessor record no
    purchase, so even a following money fall books nothing and no secret reaches SavedVariables;
    a healthy purchase afterwards lands alone."""
    for bad in (None, "secret", -5, "abc"):
        a = _boot()
        a.set_trainer_service(1, SERVICE, bad, LINE)
        a.buy_trainer_service(1)
        a.set_time(T0 + 1)
        _fall(a, 800)
        assert a.trainer_ledger() == [] and "trainerLedger" not in a.char(), bad
        assert "__secret__" not in a.saved_variables_text(), bad
        _then_a_healthy_purchase_lands_alone(a)
    b = _boot()
    b.set_trainer_service(1, SERVICE, COST, LINE, raises=True)
    b.buy_trainer_service(1)                              # must not raise
    b.set_time(T0 + 1)
    _fall(b)
    assert b.trainer_ledger() == []
    b.set_trainer_service(1, SERVICE, COST, LINE, raises=False)
    _then_a_healthy_purchase_lands_alone(b)


def test_an_unreadable_service_name_writes_nothing():
    """[RED] R1: a service name that is nil, empty or secret is unlabelable: no row and nothing
    queued for a later fall (free or paid)."""
    for bad in (None, "", "secret"):
        for cost in (COST, 0):
            a = _boot()
            a.set_trainer_service(1, bad, cost, LINE)
            a.buy_trainer_service(1)
            a.set_time(T0 + 1)
            _fall(a, 800)
            assert a.trainer_ledger() == [] and "trainerLedger" not in a.char(), (bad, cost)
            assert "__secret__" not in a.saved_variables_text(), (bad, cost)
            _then_a_healthy_purchase_lands_alone(a)


def test_an_unreadable_skill_line_leaves_the_profession_absent_but_keeps_the_row():
    """[RED] The profession degrades alone: a nil, empty or secret skill line gives a row with no
    `profession` key (never a blank or a placeholder)."""
    for bad in (None, "", "secret"):
        a = _boot()
        a.set_trainer_service(1, SERVICE, COST, bad)
        a.buy_trainer_service(1)
        a.set_time(T0 + 1)
        _fall(a)
        assert a.trainer_ledger() == [
            {"ts": T0, "service": SERVICE, "copper": COST, "npcId": NPC}], bad
        assert "__secret__" not in a.saved_variables_text(), bad


def test_only_a_creature_guid_yields_an_npc_id_and_the_row_is_kept_without_one():
    """[RED] A nil, secret, non-string, empty, Player-, GameObject-, Vehicle-, truncated or
    non-numeric GUID gives a row with the npcId key ABSENT (never 0 or a string); the cost is
    still real spend. A Creature GUID with id 0 stores no id either."""
    for guid in (None, "secret", 12345, "", "Player-4621-0000ABCD",
                 "GameObject-0-4621-2991-81990-1618-000030B545",
                 "Vehicle-0-4621-2991-81990-4210-0000000001",
                 "Creature-0-4621-2991-81990-abc-00003012FF", "Creature-0-4621",
                 "Creature-0-1-1-1-0-00000000AA"):
        a = _boot()
        a.set_npc_guid(guid)
        a.buy_trainer_service(1)
        a.set_time(T0 + 1)
        _fall(a)
        assert a.trainer_ledger() == [
            {"ts": T0, "service": SERVICE, "profession": LINE, "copper": COST}], guid
        assert "__secret__" not in a.saved_variables_text(), guid


def test_a_secret_balance_cannot_prove_a_fall():
    """[RED] A secret GetMoney() at the hook queues nothing; a clean hook followed by a secret
    PLAYER_MONEY commits nothing but keeps the purchase, and the real fall inside the window then
    books the row. Nothing secret is stored."""
    a = _boot()
    a.set_money_secret(True)
    a.buy_trainer_service(1)
    a.set_money_secret(False)
    a.set_time(T0 + 1)
    _fall(a, 1)
    assert a.trainer_ledger() == []

    b = _boot()
    b.buy_trainer_service(1)
    b.set_money_secret(True)
    b.set_time(T0 + 1)
    b.player_money()
    assert b.trainer_ledger() == []
    b.set_money_secret(False)
    b.set_time(T0 + 2)
    _fall(b)
    assert b.trainer_ledger() == [ROW]
    assert "__secret__" not in a.saved_variables_text()
    assert "__secret__" not in b.saved_variables_text()


def test_a_money_fall_with_no_trainer_purchase_writes_nothing():
    """[GUARD] A trainer window opened, a durability event and a plain money fall without any
    BuyTrainerService: nothing is booked."""
    a = _boot()
    a.trainer_show()
    a.set_time(T0 + 1)
    _fall(a)
    assert a.trainer_ledger() == [] and "trainerLedger" not in a.char()


# -- 21-23: ring, gate, existing hook ----------------------------------------------------

def test_ring_is_capped_at_500_and_evicts_the_oldest_first():
    """[RED] TRAINER_LEDGER_CAP = 500, FIFO: 501 free purchases leave 500 rows, the first evicted."""
    a = _boot()
    for i in range(1, 502):
        a.set_time(T0 + i)
        a.set_trainer_service(1, "S%d" % i, 0, LINE)
        a.buy_trainer_service(1)
    rows = a.trainer_ledger()
    assert len(rows) == 500
    assert rows[0]["service"] == "S2" and rows[-1]["service"] == "S501"


def test_guard_the_older_spell_learn_hook_and_money_history_are_unchanged():
    """[GUARD] The ledger adds a post-hook and a listener only: the ADR 0113 spell-learn source
    heuristic still stamps `trainer` inside the frame, the retired trainerSpend section stays
    unwritten, and the debounced money capture still records the post-purchase balance."""
    a = _boot()          # the learn trigger is LEARNED_SPELL_IN_SKILL_LINE (ADR 0358)
    a.set_spell_modern(1180, "Daggers")
    a.trainer_show()
    a.buy_trainer_service(1)
    a.learn_spell(1180)
    a.set_time(T0 + 1)
    _fall(a)
    a.trainer_closed()
    a.flush_timers()
    assert a.spell_learns()[-1]["source"] == "trainer"
    assert a.trainer_spends() == [] and "trainerSpend" not in a.char()
    money = a.char().get("money")
    last = money[max(money)] if isinstance(money, dict) else money[-1]
    assert last["copper"] == BALANCE - COST


# -- 24-27: files, capability report, version --------------------------------------------

def test_toc_lists_the_trainer_ledger_after_the_other_ledgers_and_the_default_boot_runs_it():
    """[RED] One file per ledger, toc-listed AFTER Ironledger_Capture.lua and the four earlier
    ledgers, starting with the private-namespace line; the default boot executes the toc's list
    and the ledger works."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "TrainerLedger.lua" in toc
    assert toc.index("TrainerLedger.lua") > toc.index("RepairLedger.lua") \
        > toc.index("TaxiLedger.lua") > toc.index("LootLedger.lua") \
        > toc.index("QuestLedger.lua") > toc.index("Ironledger_Capture.lua")
    text = (LUA_DIR / "TrainerLedger.lua").read_text()
    assert re.search(r"^local _, ns = \.\.\.", text, re.M)
    a = _boot()
    assert [p.name for p in a._addon_files()] == [p.name for p in addon_files_from_toc()]
    _learn(a)
    assert len(a.trainer_ledger()) == 1


def test_forever_profile_knows_the_trainer_api_and_a_missing_required_one_is_reported():
    """[RED] The measured names are in the Forever profile; a client lacking a REQUIRED
    accessor reports `trainerLedger` unavailable (ADR 0353) without bricking the addon, while the
    missing optional skill line does not, and a purchase then still books a row with no
    profession."""
    profile = load_client_profile("forever")
    assert set(TRAINER_API) <= set(profile["api"])
    a = _boot()
    a.login()
    assert a.is_registered("PLAYER_MONEY")
    _refresh(a)
    assert "trainerLedger" not in (a.unavailable() or {})

    for accessor in ("BuyTrainerService", "GetTrainerServiceInfo", "GetTrainerServiceCost"):
        c = _boot(absent_api=(accessor,))
        _refresh(c)
        assert "trainerLedger" in (c.unavailable() or {}), accessor
        assert c.trainer_ledger() == []

    d = _boot(absent_api=("GetTrainerServiceSkillLine",))
    d.buy_trainer_service(1)
    d.set_time(T0 + 1)
    _fall(d)
    _refresh(d, 2)
    assert "trainerLedger" not in (d.unavailable() or {})
    assert d.trainer_ledger() == [
        {"ts": T0, "service": SERVICE, "copper": COST, "npcId": NPC}]


def test_schema_version_is_bumped_and_written():
    """[RED] SCHEMA_VERSION moves past the 77 the repair ledger took (HEAD at plan time) and is the
    version the booted addon writes."""
    a = _boot()
    _refresh(a)
    assert SCHEMA_VERSION >= 78
    assert a.db().get("v") == SCHEMA_VERSION
