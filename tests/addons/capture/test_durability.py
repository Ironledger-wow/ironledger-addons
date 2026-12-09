"""ADR 0391 -- item durability capture, Lua addon side (red phase, ADR 0139).

Ironledger_Capture records how worn each item is: a latest-wins `["durability"]` snapshot and a
settled, change-deduped `["durabilityLog"]` ring. Specs drive the REAL addon through
`tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Ground truth for values and event order is the measurement
`tests/client_profiles/measurements/forever_beta_1.60.1.70338_durability.json`.

Binding rulings (orchestrator, R1-R13; the ones this file pins):
  R5  `ns.DURABILITY_LOG_CAP` bounds the log ring (oldest rows drop first); the specs read the
      constant from `ns`, never a literal.
  R6  `["durability"].ts` is the time of the latest SETTLED read, rewritten on every settle,
      even an unchanged one; only the LOG is change-deduped.
  R7  a read in which every worn slot answers nil (the login window) writes nothing and
      replaces nothing.
  R8  `cost`: a real 0 is kept, nil is omitted.
  R9  the section stores alert index -> status (non-zero only).
  R12 facets `durability` and `durability.cost` (0353).
  R13 bags walked: exactly the carried containers; the bank is never read.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay
green. Lens origin in brackets: L1 contract, L2 adversarial, L3 stateful.
"""
from __future__ import annotations

import pytest

from tests.kill_event_support import boot as boot_forever
from tests.wow_addon_harness import SCHEMA_VERSION, addon_dir

T0 = 1790000000

# The measured loadout (forever_beta_1.60.1.70338_durability.json): slot -> (cur, max), the sum
# 242/271; each item's repairCost (summing to 547 copper).
VEC = {5: (50, 55), 6: (18, 20), 7: (36, 40), 8: (22, 25), 9: (14, 16), 10: (17, 20),
       16: (44, 50), 18: (41, 45)}
COSTS = {5: 112, 6: 41, 7: 66, 8: 52, 9: 24, 10: 48, 16: 112, 18: 92}
EVENT = "UPDATE_INVENTORY_DURABILITY"


# -- helpers ---------------------------------------------------------------------------

def _boot(**kw):
    """A Forever boot with the row clock at T0 and the boot's own timers flushed."""
    a = boot_forever(**kw)
    a.set_time(T0)
    return a


def _stage(a, vec=VEC, costs=None):
    a.set_worn_durabilities(vec, costs=costs)


def _settle(a, event=EVENT):
    """One trigger, then the debounce timer: a settled read."""
    a.fire(event)
    a.flush_timers()


def _entry(cur, mx, slot, cost=None):
    e = {"item": 1000 + slot, "cur": cur, "max": mx}
    if cost is not None:
        e["cost"] = cost
    return e


def _vector(vec=VEC):
    """The log-row shape of `vec`: slot -> {item, cur, max}, no cost."""
    return {s: _entry(c, m, s) for s, (c, m) in vec.items()}


def _sec(a):
    """The `["durability"]` section, failing with the feature-missing message when unwritten."""
    d = a.durability()
    assert d is not None, 'no ["durability"] section was written'
    return d


def _log(a):
    log = a.durability_log()
    assert log, 'no ["durabilityLog"] row was written'
    return log


def _refresh(a):
    """One debounced money capture so the character entry carries its `unavailable` report."""
    a.set_time(T0 + 90000)
    a.set_money(90000)
    a.fire("PLAYER_MONEY")
    a.flush_timers()


def _report(a):
    _refresh(a)
    report = a.unavailable()
    assert report is not None, "the character entry carries no `unavailable` report"
    return report


def _values_named(obj, keys=("cur", "max")):
    """Every value stored under a `cur`/`max` key anywhere in `obj`."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys:
                out.append(v)
            out.extend(_values_named(v, keys))
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out.extend(_values_named(v, keys))
    return out


# -- registration and the four triggers (D3) --------------------------------------------

@pytest.mark.parametrize("event", [EVENT, "UPDATE_INVENTORY_ALERTS", "PLAYER_EQUIPMENT_CHANGED",
                                   "BAG_UPDATE_DELAYED"])
def test_the_four_settle_events_are_registered(event):
    """[RED] L1 D3: no registration means no capture."""
    assert _boot().is_event_registered(event)


@pytest.mark.parametrize("event", [EVENT, "UPDATE_INVENTORY_ALERTS", "PLAYER_EQUIPMENT_CHANGED",
                                   "BAG_UPDATE_DELAYED"])
def test_each_of_the_four_triggers_arms_a_settled_read(event):
    """[RED] L3: every trigger, once its debounce settles, writes the worn reading."""
    a = _boot()
    a.set_worn_durability(9, 8, 16, item_id=333)
    _settle(a, event)
    assert _sec(a)["worn"][9] == {"item": 333, "cur": 8, "max": 16}


def test_login_logout_and_money_never_read_durability():
    """[GUARD] L3 D3: "There is no separate login or logout read." Staged gear, a login, a
    PLAYER_MONEY and a logout, each settled, read durability nowhere and write nothing."""
    a = _boot()
    _stage(a)
    a.login()
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    a.logout()
    a.flush_timers()
    assert a.durability_api_reads() == 0
    assert a.durability() is None and a.durability_log() == []


# -- the snapshot (D2) ------------------------------------------------------------------

def test_settled_read_writes_the_worn_section_with_the_measured_vector():
    """[RED] L1 D2/D3: the measured loadout lands as {item, cur, max, cost} per worn slot, ts
    is the settle time, the costs sum to 547, no carried entry, repairs not disabled."""
    a = _boot()
    _stage(a, costs=COSTS)
    _settle(a)
    d = _sec(a)
    assert d["ts"] == T0
    assert set(d["worn"]) == set(VEC)
    assert d["worn"][5] == {"item": 1005, "cur": 50, "max": 55, "cost": 112}
    assert d["worn"][18] == {"item": 1018, "cur": 41, "max": 45, "cost": 92}
    assert sum(e["cost"] for e in d["worn"].values()) == 547
    assert not d.get("carried")
    assert d.get("repairDisabled") is not True


def test_an_item_without_durability_writes_no_entry():
    """[RED] L1/L2 D1: a ring (equipped, nil durability) and an empty slot write nothing."""
    a = _boot()
    a.set_worn_durability(5, 50, 55)
    a.set_worn_durability(11, None, None, item_id=3001)      # a ring: equipped, no durability
    _settle(a)
    worn = _sec(a)["worn"]
    assert set(worn) == {5}
    assert 0 not in _values_named(worn)


def test_an_unequipped_slot_leaves_the_snapshot_and_the_next_log_row():
    """[RED] L2: unequipping the only changed slot drops it from the section and the log row."""
    a = _boot()
    a.set_worn_durability(5, 50, 55)
    a.set_worn_durability(7, 36, 40)
    _settle(a)
    assert set(_sec(a)["worn"]) == {5, 7}
    a.set_worn_durability(5, None, None)                      # unequipped
    a.set_time(T0 + 5)
    a.equipment_changed()
    a.flush_timers()
    assert set(_sec(a)["worn"]) == {7}
    assert set(_log(a)[-1]["worn"]) == {7}


def test_carried_bag_items_are_read_with_bag_slot_item_cur_max_and_cost():
    """[RED] L1/L2 D1: the backpack and an equipped bag are walked; an item without durability
    in a walked bag writes no entry."""
    a = _boot()
    _stage(a, {5: (50, 55)})
    a.set_bag_durability(0, 3, 2001, 10, 20, cost=30)
    a.set_bag_durability(2, 1, 2002, 40, 40, cost=0)
    a.set_bag_durability(0, 4, 2003, None, None)              # a stack of cloth: no durability
    _settle(a)
    carried = _sec(a)["carried"]
    assert sorted(carried, key=lambda e: (e["bag"], e["slot"])) == [
        {"bag": 0, "slot": 3, "item": 2001, "cur": 10, "max": 20, "cost": 30},
        {"bag": 2, "slot": 1, "item": 2002, "cur": 40, "max": 40, "cost": 0},
    ]


def test_the_bank_is_never_read():
    """[RED] L1/L2 R13: bank containers staged with durability are neither read nor recorded;
    the control (a carried item) proves the walk ran."""
    a = _boot()
    _stage(a, {5: (50, 55)})
    a.set_bag_durability(0, 3, 2001, 10, 20)
    for bag in (6, 7, -2):                                   # Forever bank tabs and the bank slot
        a.set_bag_durability(bag, 1, 4000 + bag, 1, 50)
    _settle(a)
    carried = _sec(a)["carried"]
    assert [(e["bag"], e["slot"]) for e in carried] == [(0, 3)]
    read_bags = {b for b, _ in a.durability_bag_reads()}
    assert read_bags and read_bags <= set(range(0, 6))


def test_a_real_zero_cost_is_kept_and_a_missing_or_secret_cost_is_omitted():
    """[RED] L1/L2/L3 R8: cost 0 is a figure; nil and the secret sentinel are absent, and the
    entry keeps its cur/max."""
    a = _boot()
    a.set_worn_durability(5, 50, 55, cost=None)
    a.set_worn_durability(6, 18, 20, cost=41)
    a.set_worn_durability(7, 36, 40, cost="secret")
    a.set_worn_durability(8, 22, 25, cost=0)
    _settle(a)
    worn = _sec(a)["worn"]
    assert "cost" not in worn[5] and worn[5]["cur"] == 50
    assert worn[6]["cost"] == 41
    assert "cost" not in worn[7] and worn[7]["max"] == 40
    assert worn[8]["cost"] == 0


def test_a_secret_or_non_number_reading_is_absent_never_zero():
    """[RED] L2/L3 D2: a secret or non-number cur is absent, never 0, in the section and the log;
    the readable slot beside it is recorded."""
    a = _boot()
    a.set_worn_durability(5, "secret", 55)
    a.set_worn_durability(6, "x", 20)
    a.set_worn_durability(7, 36, 40)
    _settle(a)
    d = _sec(a)
    assert d["worn"][7] == {"item": 1007, "cur": 36, "max": 40}
    for slot in (5, 6):
        assert slot not in d["worn"] or "cur" not in d["worn"][slot]
    assert 0 not in _values_named(d)
    assert 0 not in _values_named(a.durability_log())


def test_a_broken_item_at_zero_is_recorded_not_dropped():
    """[RED] L2: cur 0 is a real reading (a broken item); the alert slot is recorded beside it."""
    a = _boot()
    a.set_worn_durability(5, 0, 55)
    a.set_worn_durability(6, 18, 20)
    a.set_inventory_alert(3, 2)
    _settle(a)
    _settle(a, "UPDATE_INVENTORY_ALERTS")
    d = _sec(a)
    assert d["worn"][5] == {"item": 1005, "cur": 0, "max": 55}
    assert d["alerts"] == {3: 2}
    assert _log(a)[0]["worn"][5]["cur"] == 0


def test_zero_max_everywhere_is_not_a_reading_and_a_real_read_still_lands():
    """[RED] L2: every worn slot answering (0, 0) writes nothing; the next real read writes."""
    a = _boot()
    _stage(a, {s: (0, 0) for s in VEC})
    _settle(a)
    assert a.durability() is None and a.durability_log() == []
    _stage(a)
    a.set_time(T0 + 5)
    _settle(a)
    assert set(_sec(a)["worn"]) == set(VEC)


# -- alerts and the game rule (D2) ---------------------------------------------------------

def test_the_alerts_section_holds_non_zero_statuses_only():
    """[RED] L1 R9: the section stores alert index -> status; zeros are not stored."""
    a = _boot()
    _stage(a)
    a.set_inventory_alert(3, 1)
    a.set_inventory_alert(9, 2)
    _settle(a, "UPDATE_INVENTORY_ALERTS")
    assert _sec(a)["alerts"] == {3: 1, 9: 2}


def test_alerts_degrade_to_absent_when_the_alert_reader_is_missing():
    """[RED] L2/L3: with no GetInventoryAlertStatus the section still lands, without alerts, no
    Lua error, and the reader is not reported as a missing requirement."""
    a = _boot(absent_api=("GetInventoryAlertStatus",))
    _stage(a)
    _settle(a)
    d = _sec(a)
    assert set(d["worn"]) == set(VEC)
    assert not d.get("alerts")
    assert a.error_handler_calls() == []
    assert "durability" not in _report(a)


@pytest.mark.parametrize("flag", [True, False, None])
def test_repair_disabled_true_false_and_absent_are_distinct(flag):
    """[RED] L1/L2/L3: the game rule's answer is recorded as asked; a client without the
    game-rule system leaves the field absent (not false)."""
    a = _boot()
    a.set_repair_disabled(flag)
    _stage(a)
    _settle(a)
    d = _sec(a)
    if flag is None:
        assert "repairDisabled" not in d and set(d["worn"]) == set(VEC)
    else:
        assert d["repairDisabled"] is flag


# -- the debounce, the login window and latest-wins (D3) -----------------------------------

def test_a_burst_of_events_collapses_to_one_settled_read():
    """[RED] L1/L2/L3: eight triggers write nothing and read nothing until the timer fires, then
    exactly one pass runs (the same number of reads as one lone trigger would cost)."""
    a = _boot()
    _stage(a, costs=COSTS)
    for _ in range(5):
        a.fire(EVENT)
    a.fire("UPDATE_INVENTORY_ALERTS")
    a.equipment_changed()
    a.bag_update()
    assert a.durability() is None and a.durability_api_reads() == 0
    a.flush_timers()
    burst_reads = a.durability_api_reads()
    assert burst_reads > 0 and _sec(a)["ts"] == T0
    a.flush_timers()
    assert a.durability_api_reads() == burst_reads            # nothing left armed
    lone = _boot()
    _stage(lone, costs=COSTS)
    _settle(lone)
    assert lone.durability_api_reads() == burst_reads


def test_five_wear_events_inside_the_window_log_only_the_settled_state():
    """[RED] L2: 49, 48, 47, 46, 45 inside one debounce window log one row (45), not five."""
    a = _boot()
    _stage(a)
    _settle(a)
    for cur in (49, 48, 47, 46, 45):
        a.set_worn_durability(5, cur, 55)
        a.fire(EVENT)
    a.flush_timers()
    log = a.durability_log()
    assert len(log) == 2 and log[1]["worn"][5]["cur"] == 45


def test_the_login_window_is_not_a_reading_and_the_first_real_event_is():
    """[RED] L1/L2/L3 R7: while the client answers nil for every slot nothing is written; the
    first settled read after durability loads writes the section and ONE log row."""
    a = _boot()
    _stage(a)
    a.set_durability_loaded(False)
    a.login()
    _settle(a)
    assert a.durability() is None and a.durability_log() == []
    a.set_durability_loaded(True)
    a.set_time(T0 + 5)
    _settle(a)
    assert set(_sec(a)["worn"]) == set(VEC)
    assert len(a.durability_log()) == 1


def test_an_unreadable_read_replaces_nothing():
    """[RED] L1/L2/L3 R7: after a good read, a read where no worn slot answers leaves the
    section (ts included) and the log as they were."""
    a = _boot()
    _stage(a)
    _settle(a)
    before = _sec(a)
    a.set_durability_loaded(False)
    a.set_time(T0 + 30)
    _settle(a)
    assert a.durability() == before
    assert len(a.durability_log()) == 1


def test_the_snapshot_is_latest_wins_and_replaced_wholesale():
    """[RED] L1: a later read replaces the section: a changed cur, a vanished slot, a new ts."""
    a = _boot()
    _stage(a)
    _settle(a)
    a.set_worn_durability(18, None, None)
    a.set_worn_durability(5, 49, 55)
    a.set_time(T0 + 40)
    _settle(a)
    d = _sec(a)
    assert d["worn"][5]["cur"] == 49 and 18 not in d["worn"] and d["ts"] == T0 + 40


def test_carried_wear_updates_the_section_on_a_bag_update():
    """[RED] L2/L3: BAG_UPDATE_DELAYED alone refreshes the carried readings."""
    a = _boot()
    _stage(a)
    a.set_bag_durability(0, 3, 4444, 20, 30)
    _settle(a)
    a.set_bag_durability(0, 3, 4444, 15, 30)
    a.set_time(T0 + 5)
    a.bag_update()
    a.flush_timers()
    assert _sec(a)["carried"] == [{"bag": 0, "slot": 3, "item": 4444, "cur": 15, "max": 30}]


# -- the history ring (D4) ----------------------------------------------------------------

def test_the_first_settled_change_appends_one_log_row_with_no_cost_and_no_carried():
    """[RED] L1 D4: one row {ts, worn} of {item, cur, max}."""
    a = _boot()
    _stage(a, costs=COSTS)
    a.set_bag_durability(0, 3, 2001, 10, 20, cost=30)
    _settle(a)
    assert a.durability_log() == [{"ts": T0, "worn": _vector()}]


def test_unchanged_reads_append_nothing_but_rewrite_the_section_ts():
    """[RED] L1/L2/L3 R6: twenty unchanged settled reads leave one row; the snapshot ts is the
    latest read's."""
    a = _boot()
    _stage(a)
    _settle(a)
    for i in range(1, 20):
        a.set_time(T0 + i)
        _settle(a)
    assert len(a.durability_log()) == 1
    assert _sec(a)["ts"] == T0 + 19


def test_a_changed_vector_appends_the_full_vector_and_keeps_the_first_row():
    """[RED] L1/L3 D4: one point of wear (also mid-fight) appends a row holding ALL slots."""
    a = _boot()
    _stage(a)
    _settle(a)
    first = _log(a)[0]
    a.fire("PLAYER_REGEN_DISABLED")
    a.set_worn_durability(9, 13, 16)
    a.set_time(T0 + 30)
    _settle(a)
    _settle(a)
    log = a.durability_log()
    assert len(log) == 2 and log[0] == first
    assert log[1] == {"ts": T0 + 30, "worn": _vector({**VEC, 9: (13, 16)})}


def test_an_item_swap_with_identical_numbers_is_a_change():
    """[RED] L1/L2/L3: the item id is part of the vector, so a same-number swap logs a row."""
    a = _boot()
    _stage(a)
    _settle(a)
    a.set_worn_durability(5, 50, 55, item_id=1999)
    a.set_time(T0 + 5)
    a.equipment_changed()
    a.flush_timers()
    log = a.durability_log()
    assert len(log) == 2 and log[1]["worn"][5] == {"item": 1999, "cur": 50, "max": 55}
    assert _sec(a)["worn"][5]["item"] == 1999


def test_a_carried_change_alone_does_not_log():
    """[RED] L1/L2/L3 D4: carried items do not wear into the log: no row, no `carried` key."""
    a = _boot()
    _stage(a)
    a.set_bag_durability(0, 3, 2001, 10, 20)
    _settle(a)
    a.set_bag_durability(0, 3, 2001, 9, 20)
    a.set_time(T0 + 5)
    a.bag_update()
    a.flush_timers()
    assert _sec(a)["carried"][0]["cur"] == 9
    log = a.durability_log()
    assert len(log) == 1 and all(set(r) == {"ts", "worn"} for r in log)


def test_the_log_ring_is_capped_and_drops_the_oldest_rows_first():
    """[RED] L2 R5: cap + 3 distinct states leave exactly `ns.DURABILITY_LOG_CAP` rows, the
    first three dropped, timestamps non-decreasing."""
    a = _boot()
    cap = a._ns["DURABILITY_LOG_CAP"]
    assert isinstance(cap, (int, float)) and cap >= 1, "ns.DURABILITY_LOG_CAP is not defined"
    cap = int(cap)
    for i in range(1, cap + 4):
        a.set_time(T0 + i)
        a.set_worn_durability(5, i, cap + 10, item_id=1005)
        _settle(a)
    log = a.durability_log()
    assert len(log) == cap
    assert log[0]["worn"][5]["cur"] == 4 and log[-1]["worn"][5]["cur"] == cap + 3
    stamps = [r["ts"] for r in log]
    assert stamps == sorted(stamps)


# -- facets (D10, 0353) --------------------------------------------------------------------

def test_a_healthy_forever_client_reports_neither_durability_facet():
    """[GUARD] L1/L3 D10: a client with every requirement reports nothing for the two facets."""
    report = _report(_boot())
    assert "durability" not in report and "durability.cost" not in report


@pytest.mark.parametrize("kw,missing", [
    ({"absent_api": ("GetInventoryItemDurability",)}, "GetInventoryItemDurability"),
    ({"absent_api": ("C_Container.GetContainerItemDurability",)},
     "C_Container.GetContainerItemDurability"),
    ({"absent_events": (EVENT,)}, "event:UPDATE_INVENTORY_DURABILITY"),
])
def test_a_missing_required_accessor_is_reported_not_left_silent(kw, missing):
    """[RED] L2/L3 D10: the facet names the missing requirement; no section is fabricated
    from a reader that is not there; the addon raises no Lua error."""
    a = _boot(**kw)
    a.login()
    _stage(a)
    if "absent_events" not in kw:
        _settle(a)
        if missing == "GetInventoryItemDurability":
            assert a.durability() is None
    assert missing in _report(a).get("durability", [])
    assert a.error_handler_calls() == []


@pytest.mark.parametrize("missing", ["C_TooltipInfo.GetInventoryItem", "C_TooltipInfo.GetBagItem"])
def test_a_missing_cost_reader_reports_the_cost_facet_and_keeps_the_section(missing):
    """[RED] L2/L3 D10: `durability.cost` is reported (not `durability`); the section is still
    written, with no cost on any entry."""
    a = _boot(absent_api=(missing,))
    _stage(a)
    a.set_bag_durability(0, 3, 2001, 10, 20)
    _settle(a)
    d = _sec(a)
    assert set(d["worn"]) == set(VEC)
    assert all("cost" not in e for e in list(d["worn"].values()) + list(d["carried"]))
    report = _report(a)
    assert missing in report.get("durability.cost", []) and "durability" not in report


# -- the schema stamp and the addon README ---------------------------------------------------

def test_a_settled_read_is_stamped_with_the_addon_schema_version():
    """[RED] L1/L3: the saved variables carry the harness's SCHEMA_VERSION beside the new
    section (never an exact literal)."""
    a = _boot()
    _stage(a)
    _settle(a)
    assert _sec(a)
    assert a.db()["v"] == SCHEMA_VERSION


def test_the_addon_readme_documents_the_durability_sections():
    """[RED] L2 impl-impact: the addon README names both sections."""
    text = (addon_dir() / "README.md").read_text()
    assert "durabilityLog" in text and "durability" in text.replace("durabilityLog", "")
