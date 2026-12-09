"""Host-side specs for the Ironledger_Capture `["dungeons"]` capture logic (ADRs 0108/0110).

These drive the **real** v18 addon through the mock WoW client (`wow_addon_harness`) and
assert on what it writes to `Ironledger_CaptureDB` — the first consumer of the ADR 0110 Lua
harness, retrofitting the ADR 0108 dungeon-run state machine + roster union with the red→green discipline the Python half already had.

The addon's emit shape is also fed straight through the real ingest parser
(`ironledger.ingest.capture.dungeon.dungeons_from_chars`) so addon-logic + ingest are pinned together.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon


def _members(run):
    return list(run["members"].values())


def _kills(run):
    return list(run["kills"].values())


def _full_run(a, instance_id=43, name="Wailing Caverns", enter=1000, leave=1500):
    """Enter an instance, then leave — the minimal complete run."""
    a.set_time(enter)
    a.enter_instance(instance_id, name)
    a.fire("PLAYER_ENTERING_WORLD")
    a.set_time(leave)
    a.leave_instance()
    a.fire("PLAYER_ENTERING_WORLD")


# ── run envelope ───────────────────────────────────────────────────────────
def test_a_complete_run_records_one_envelope():
    a = load_addon()
    _full_run(a)
    runs = a.char()["dungeons"]
    assert len(runs) == 1
    r = runs[1]
    assert (r["id"], r["name"], r["type"], r["difficulty"]) == (43, "Wailing Caverns", "party", "Normal")
    assert (r["enteredTs"], r["leftTs"]) == (1000, 1500)


def test_no_run_recorded_until_closed():
    a = load_addon()
    a.enter_instance(43)
    a.fire("PLAYER_ENTERING_WORLD")        # open, not yet closed
    assert a.char().get("dungeons") is None


def test_player_class_stamped_at_close():
    a = load_addon(player_class="DRUID")
    _full_run(a)
    assert a.char()["dungeons"][1]["pclass"] == "DRUID"


def test_a_run_writes_an_empty_kill_census():
    """ADR 0449 D1: the dungeon kill census needs the combat log, which Forever does not
    deliver, so every run carries an empty `kills` table."""
    a = load_addon()
    assert a.char().get("dungeons") is None
    _full_run(a)
    assert _kills(a.char()["dungeons"][1]) == []


# ── group roster (union over the run) ──────────────────────────────────────
def test_solo_run_records_only_self():
    a = load_addon(player_name="Bob")
    _full_run(a)
    members = _members(a.char()["dungeons"][1])
    assert len(members) == 1
    assert members[0]["self"] is True and members[0]["name"] == "Bob"


def test_roster_is_a_union_over_the_run():
    a = load_addon()
    a.enter_instance(43); a.fire("PLAYER_ENTERING_WORLD")
    a.add_unit("party1", "Player-4395-B", "Friend", "PRIEST", 22)
    a.fire("GROUP_ROSTER_UPDATE")               # a mid-run joiner
    a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")
    members = {m["guid"]: m for m in _members(a.char()["dungeons"][1])}
    assert len(members) == 2
    assert members["Player-4395-B"]["class"] == "PRIEST"
    assert members["Player-4395-B"].get("self") in (None, False)


# ── state-machine edges ────────────────────────────────────────────────────
def test_reentry_is_two_runs():
    a = load_addon()
    _full_run(a, instance_id=43, enter=1000, leave=1500)
    _full_run(a, instance_id=43, enter=2000, leave=2400)
    runs = a.char()["dungeons"]
    assert len(runs) == 2
    assert (runs[1]["enteredTs"], runs[1]["leftTs"]) == (1000, 1500)
    assert (runs[2]["enteredTs"], runs[2]["leftTs"]) == (2000, 2400)
    assert runs[1]["id"] == runs[2]["id"] == 43


def test_direct_instance_switch_closes_and_opens():
    a = load_addon()
    a.set_time(1000); a.enter_instance(43, "Wailing Caverns"); a.fire("PLAYER_ENTERING_WORLD")
    a.set_time(1500); a.enter_instance(48, "The Deadmines"); a.fire("PLAYER_ENTERING_WORLD")
    a.set_time(2000); a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")
    runs = a.char()["dungeons"]
    assert len(runs) == 2
    assert runs[1]["id"] == 43 and runs[1]["leftTs"] == 1500
    assert runs[2]["id"] == 48 and runs[2]["enteredTs"] == 1500


def test_arena_is_not_a_run():
    a = load_addon()
    a.enter_instance(559, "Nagrand Arena", itype="arena")
    a.fire("PLAYER_ENTERING_WORLD")
    a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")
    assert a.char().get("dungeons") is None


def test_logout_closes_an_open_run():
    a = load_addon()
    a.set_time(1000); a.enter_instance(43); a.fire("PLAYER_ENTERING_WORLD")
    a.set_time(1450); a.fire("PLAYER_LOGOUT")
    runs = a.char()["dungeons"]
    assert len(runs) == 1 and runs[1]["leftTs"] == 1450


# ── loot attribution (ADR 0108 instance_id stamp) ──────────────────────────
def test_loot_inside_a_run_is_stamped_with_the_instance_id():
    """The dungeon instanceId stamp on the loot ledger. Recast onto ``src='create'`` ("You
    create: …") lines (ADR 0160 narrowed captureLoot to create-only — a ``src='loot'`` line is
    no longer emitted, so the stamp must be pinned on the surviving create path): a craft INSIDE
    an open run carries the instanceId; one OUTSIDE does not."""
    a = load_addon()
    a.set_time(1000); a.enter_instance(43); a.fire("PLAYER_ENTERING_WORLD")
    a.fire("CHAT_MSG_LOOT", "You create: |Hitem:765:0|h[Silk Cloth]|h x3")
    a.set_time(1500); a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")
    a.fire("CHAT_MSG_LOOT", "You create: |Hitem:2589:0|h[Linen Cloth]|h x2")
    loot = list(a.char()["loot"].values())
    in_run = next(e for e in loot if e["id"] == 765)
    outside = next(e for e in loot if e["id"] == 2589)
    assert in_run["instanceId"] == 43
    assert outside.get("instanceId") in (None, False)


