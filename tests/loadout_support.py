"""Shared fixtures for the ADR 0359 specs (the active loadout is recorded with what it did).

Test support, not a spec. A Forever client with the measured Warlock build staged (the ADR 0356
fixtures) and the `C_EquipmentSet` mock of `tests/wow_addon_harness.py`. The frame clock is
pinned at `T0` so the sets snapshot's 6 s login gate is driven with the due-aware
`Addon.advance`; row timestamps (`time()`) move only with `set_time`.

Expected fingerprints come from the ADR 0356 D13 oracle (`talent_trait_support.fp`), never read
back from the addon.
"""
from __future__ import annotations

from tests.talent_trait_support import (
    CFG, MEASURED_FP, MEASURED_RANKS, TREE, boot as trait_boot, canonical_trait, fp, warlock_nodes,
    with_ranks)
from tests.wow_addon_harness import load_addon

T0 = 5000.0                 # the frame clock every spec starts from
WALL = 2000                 # the wall clock (`time()`) of the login read

# Slots: 1 head, 5 chest, 8 feet, 13/14 trinkets, 16 main hand.
TANK = {1: 16846, 5: 16845, 8: 2569}
HEAL = {1: 16847, 5: 16848, 8: 2570}
LEAF = {1: 4001, 5: 4002}

FP_A = MEASURED_FP                                     # the measured Warlock build
RANKS_B = {**MEASURED_RANKS, 105924: 4}                # one point fewer in Improved Corruption
FP_B = fp(canonical_trait(RANKS_B))

SECTION_KEYS = {"ts", "canUse", "equipped", "lastSwap", "sets"}
SET_KEYS = {"set", "since", "name", "icon", "assignedSpec", "numLost", "present", "equipped",
            "items", "ignored"}


def boot(client: str = "forever", **kw):
    """A booted Forever client with the measured Warlock staged and ready, frame clock at `T0`,
    wall clock at 1000."""
    a = trait_boot(client=client, **kw)
    a.set_gettime(T0)
    a.set_time(1000)
    return a


def boot_era(**kw):
    """A booted Classic Era client (the legacy talent arm), frame clock at `T0`."""
    a = load_addon(client="classic_era", **kw)
    a.set_gettime(T0)
    a.set_time(1000)
    return a


def new_set(a, name, items, **kw):
    """Save a set the addon has not been told about (no event): the start state of a session."""
    kw.setdefault("fire_events", False)
    return a.create_equipment_set(name, items, **kw)


def enter(a, wall: int = WALL) -> None:
    """Login and the session's first PLAYER_ENTERING_WORLD, wall clock `wall`, with the 6 s
    gate not yet elapsed."""
    a.set_time(wall)
    a.login()
    a.player_entering_world()


def login_read(a, wall: int = WALL) -> dict:
    """`enter`, then let the 6 s gate elapse; returns the first sets snapshot (fails, the
    feature being missing, when the addon wrote none)."""
    enter(a, wall)
    a.advance(6.0)
    sec = a.equipment_sets()
    assert sec is not None, "no ['equipmentSets'] snapshot was written by the login read"
    return sec


def read_at(a, ts: int, event: str = "EQUIPMENT_SETS_CHANGED", *args) -> dict:
    """Move the wall clock to `ts`, fire a snapshot event and return the section."""
    a.set_time(ts)
    a.fire(event, *args)
    sec = a.equipment_sets()
    assert sec is not None, "no ['equipmentSets'] section"
    return sec


def by_gen(sec, set_id, since=None):
    """The one `sets` entry for `set_id` (and `since`, when given)."""
    hits = [s for s in sec["sets"] if s["set"] == set_id and (since is None or s["since"] == since)]
    assert len(hits) == 1, (set_id, since, sec["sets"])
    return hits[0]


def commit_build(a, ranks=None, ts=None) -> None:
    """Re-talent the (only) spec group to `ranks` ({node id: rank}) and commit it."""
    if ts is not None:
        a.set_time(ts)
    a.set_trait_nodes(CFG, TREE, with_ranks(warlock_nodes(), ranks or MEASURED_RANKS))
    a.fire("PLAYER_TALENT_UPDATE")


def die(a, ts: int = 3000, rez: int | None = None, capped: bool = False) -> dict:
    """One death, opened at `ts` and closed `rez` later; returns the appended row."""
    before = len(a.deaths())
    a.set_time(ts)
    a.fire("PLAYER_DEAD")
    a.set_time(ts + (rez if rez is not None else 60))
    a.fire("PLAYER_ALIVE")
    rows = a.deaths()
    if not capped:   # at the ring cap the length cannot grow
        assert len(rows) == before + 1, rows
    return rows[-1]


def kill_xp(a, ts: int = 3500, mob: str = "Kobold Vermin", amount: int = 45) -> dict:
    """One named kill XP line; returns the appended row."""
    before = len(a.xp_gains())
    a.set_time(ts)
    a.xp_kill_line(mob, amount)
    rows = a.xp_gains()
    assert len(rows) == before + 1, rows
    return rows[-1]


def stamp(row) -> dict:
    """A row's loadout stamp ({} when the key is omitted)."""
    return row.get("loadout") or {}


def stamp_now(a) -> dict:
    """`ns.loadoutStamp()` (R1) as a Python dict; {} when it answers nil or an empty table."""
    fn = a._ns.loadoutStamp
    assert fn is not None, "ns.loadoutStamp is not exported (ADR 0359 R1)"
    from tests.wow_addon_harness import _to_py
    out = fn()
    return _to_py(out) if out is not None else {}
