"""ADR 0013: every change to worn gear is a row of ["gearLog"], whichever event the client fires for
it, compared against the last settled read in ["gearLogState"]."""
from __future__ import annotations

import re

import pytest

from tests.wow_addon_harness import addon_dir, load_addon

T = 1_797_000_000
HEAD, CHEST, NECK, MAINHAND = 1, 5, 2, 16
G1, G2 = "Item-6923-0-4000000000000001", "Item-6923-0-4000000000000002"
EVENTS = [("PLAYER_EQUIPMENT_CHANGED", (CHEST, False)), ("UNIT_INVENTORY_CHANGED", ("player",))]


def link(item: int, *, enchant="", gem="", suffix="", level=20, spec=1490, name="Tunic") -> str:
    return (f"|cnIQ1:|Hitem:{item}:{enchant}:{gem}::::{suffix}::{level}:{spec}:::::::::"
            f"|h[{name}]|h|r")


def start(a, ts: int = T):
    """A session: login, the world, then the six second gate."""
    a.set_time(ts)
    a.login()
    a.player_entering_world()
    a.advance(6.0)


def settle(a, ts: int, event="PLAYER_EQUIPMENT_CHANGED", args=(CHEST, False)):
    a.set_time(ts)
    a.fire(event, *args)
    a.advance(1.0)


@pytest.fixture
def a():
    a = load_addon()
    a.wear(CHEST, link(100), G1)
    a.wear(HEAD, link(50), "Item-6923-0-40000000000000AA")
    start(a)
    return a


def relogin(a, ts: int):
    b = load_addon(saved_vars=a.saved_vars())
    return b


# the baseline (D4) ---------------------------------------------------------------------------------

def test_the_first_read_is_a_baseline_and_writes_no_row(a):
    assert a.gear_log() == []
    state = a.gear_log_state()
    assert state["since"] == state["ts"] == T
    assert state["worn"][CHEST] == {"link": link(100), "guid": G1}
    assert set(state["worn"]) == {HEAD, CHEST}


def test_nothing_is_read_before_the_gate():
    a = load_addon()
    a.wear(CHEST, link(100), G1)
    a.set_time(T)
    a.login()
    a.player_entering_world()
    a.fire("PLAYER_EQUIPMENT_CHANGED", CHEST, False)
    a.advance(5.0)
    assert a.gear_log_state() is None


def test_a_later_loading_screen_starts_no_second_session_read(a):
    a.wear(CHEST, link(200), G2)
    settle(a, T + 100)
    a.player_entering_world()
    a.advance(6.0)
    assert len(a.gear_log()) == 1


# what a change is (D1, D3) -------------------------------------------------------------------------

@pytest.mark.parametrize("event,args", EVENTS)
def test_an_item_replaced_is_a_row_with_both_links_whole(a, event, args):
    a.wear(CHEST, link(200), G2)
    settle(a, T + 100, event, args)
    assert a.gear_log() == [{"ts": T + 100, "slot": CHEST, "old": {"link": link(100), "guid": G1},
                             "new": {"link": link(200), "guid": G2}}]


@pytest.mark.parametrize("event,args", EVENTS)
def test_an_enchant_on_a_worn_item_is_a_row_whichever_event_the_client_fires(a, event, args):
    a.wear(CHEST, link(100, enchant=15), G1)
    settle(a, T + 100, event, args)
    (row,) = a.gear_log()
    assert row["old"]["link"] == link(100) and row["new"]["link"] == link(100, enchant=15)


def test_an_enchant_that_fires_no_event_is_found_by_the_next_read(a):
    a.wear(CHEST, link(100, enchant=15), G1)
    b = relogin(a, T)
    b.wear(CHEST, link(100, enchant=15), G1)
    b.wear(HEAD, link(50), "Item-6923-0-40000000000000AA")
    start(b, T + 5000)
    (row,) = b.gear_log()
    assert row["slot"] == CHEST and row["after"] == T


@pytest.mark.parametrize("change", [{"gem": 7}, {"suffix": 1200}])
def test_a_gem_or_a_suffix_is_a_change(a, change):
    a.wear(CHEST, link(100, **change), G1)
    settle(a, T + 100)
    assert len(a.gear_log()) == 1


def test_another_copy_of_the_same_item_is_a_change(a):
    a.wear(CHEST, link(100), G2)
    settle(a, T + 100)
    (row,) = a.gear_log()
    assert (row["old"]["guid"], row["new"]["guid"]) == (G1, G2)


def test_the_links_level_and_spec_are_not_a_change(a):
    a.wear(CHEST, link(100, level=21, spec=1491), G1)
    settle(a, T + 100)
    assert a.gear_log() == []


def test_a_guid_the_client_does_not_give_is_not_a_change_and_is_not_forgotten(a):
    a.wear(CHEST, link(100), None)
    settle(a, T + 100)
    a.wear(CHEST, link(100), G1)
    settle(a, T + 200)
    assert a.gear_log() == []
    a.wear(CHEST, link(100), None)
    settle(a, T + 300)
    a.wear(CHEST, link(100), G2)
    settle(a, T + 400)
    (row,) = a.gear_log()
    assert row["old"]["guid"] == G1


def test_a_slot_emptied_and_filled_is_two_rows(a):
    a.wear(CHEST, None)
    settle(a, T + 100)
    a.wear(CHEST, link(100), G1)
    settle(a, T + 200)
    off, on = a.gear_log()
    assert "new" not in off and off["old"]["link"] == link(100)
    assert "old" not in on and on["new"]["link"] == link(100)


def test_a_swap_of_several_slots_is_a_row_each(a):
    a.wear(CHEST, link(200), G2)
    a.wear(HEAD, link(51))
    settle(a, T + 100)
    assert [(r["ts"], r["slot"]) for r in a.gear_log()] == [(T + 100, HEAD), (T + 100, CHEST)]


def test_an_item_worn_for_a_few_seconds_is_recorded(a):
    a.wear(CHEST, link(200), G2)
    settle(a, T + 100)
    a.wear(CHEST, link(100), G1)
    settle(a, T + 103)
    assert [r["ts"] for r in a.gear_log()] == [T + 100, T + 103]


def test_another_units_inventory_and_an_event_with_no_change_write_nothing(a):
    a.wear(CHEST, link(200), G2)
    settle(a, T + 100, "UNIT_INVENTORY_CHANGED", ("party1",))
    assert a.gear_log() == []
    settle(a, T + 101)
    settle(a, T + 102)
    assert len(a.gear_log()) == 1


# links the client has not loaded, and values it will not say (D2) ----------------------------------

def test_an_incomplete_link_is_kept_waiting_and_read_when_the_item_arrives(a):
    a.wear(CHEST, link(200, name=""), G2)
    settle(a, T + 100)
    assert a.gear_log() == [], "an incomplete link is never recorded"
    a.wear(CHEST, link(200), G2)
    settle(a, T + 102, "GET_ITEM_INFO_RECEIVED", (200, True))
    (row,) = a.gear_log()
    assert row["new"]["link"] == link(200) and "after" not in row


def test_item_info_reads_nothing_when_no_link_is_waited_for(a):
    a.wear(CHEST, link(200), G2)
    settle(a, T + 100, "GET_ITEM_INFO_RECEIVED", (200, True))
    assert a.gear_log() == []


def test_a_slot_unread_at_the_first_read_joins_the_baseline_without_a_row():
    a = load_addon()
    a.wear(CHEST, link(100, name=""), G1)
    start(a)
    a.wear(CHEST, link(100), G1)
    settle(a, T + 10, "GET_ITEM_INFO_RECEIVED", (100, True))
    assert a.gear_log() == []
    assert a.gear_log_state()["worn"][CHEST]["link"] == link(100)
    a.wear(CHEST, link(200), G2)
    settle(a, T + 20)
    assert len(a.gear_log()) == 1


def test_a_slot_with_an_item_id_but_no_link_is_not_empty(a):
    a.wear(CHEST, None, G1, item_id=100)
    settle(a, T + 100)
    assert a.gear_log() == []


def test_a_secret_link_or_guid_is_not_recorded(a):
    a.wear(CHEST, a.SECRET, G1)
    settle(a, T + 100)
    assert a.gear_log() == []
    a.wear(CHEST, link(200), a.SECRET)
    settle(a, T + 200)
    (row,) = a.gear_log()
    assert row["new"] == {"link": link(200)}


# across sessions (D2, D3) --------------------------------------------------------------------------

def test_a_change_made_while_the_addon_was_off_carries_when_the_old_item_was_last_seen(a):
    b = relogin(a, T)
    b.wear(CHEST, link(200), G2)
    b.wear(HEAD, link(50), "Item-6923-0-40000000000000AA")
    start(b, T + 5000)
    assert b.gear_log() == [{"ts": T + 5000, "after": T, "slot": CHEST,
                             "old": {"link": link(100), "guid": G1},
                             "new": {"link": link(200), "guid": G2}}]
    b.wear(CHEST, link(300))
    settle(b, T + 5100)
    assert "after" not in b.gear_log()[1], "seen this session, so its time is exact"


def test_an_unchanged_login_or_reload_writes_nothing(a):
    a.reload()
    start(a, T + 500)
    assert a.gear_log() == []
    assert a.gear_log_state()["since"] == T and a.gear_log_state()["ts"] == T + 500


def test_a_change_just_before_logout_is_found_at_the_next_login(a):
    a.wear(CHEST, link(200), G2)
    a.set_time(T + 100)
    a.fire("PLAYER_EQUIPMENT_CHANGED", CHEST, False)
    a.logout()
    assert a.gear_log() == []
    a.reload()
    start(a, T + 500)
    (row,) = a.gear_log()
    assert (row["after"], row["ts"]) == (T, T + 500)


def test_a_new_character_with_a_deleted_ones_name_starts_its_own_baseline(a):
    b = load_addon(player_guid="Player-6923-0000B", saved_vars=a.saved_vars())
    b.wear(CHEST, link(900), G2)
    start(b, T + 5000)
    assert b.gear_log() == [] and b.gear_log_state()["since"] == T + 5000


# the present gear, and the bound (D2, D6) ----------------------------------------------------------

def test_the_same_read_refreshes_the_present_gear(a):
    a.wear(CHEST, link(100, enchant=15), G1)
    settle(a, T + 100, "UNIT_INVENTORY_CHANGED", ("player",))
    gear = a.char()["gear"]
    assert gear["ts"] == T + 100 and gear["items"][CHEST]["link"] == link(100, enchant=15)


def test_the_newest_2000_rows_are_kept(a):
    source = (addon_dir() / "GearLedger.lua").read_text()
    assert re.search(r"local GEAR_LOG_CAP = 2000\b", source)
    for i in range(1, 2003):
        a.wear(CHEST, link(1000 + i % 2), G1)
        settle(a, T + 2 * i)
    rows = a.gear_log()
    assert len(rows) == 2000
    assert rows[-1]["ts"] == T + 2 * 2002 and rows[0]["ts"] == T + 2 * 3
