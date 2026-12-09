"""ADR 0391 D5 -- a death carries its durability loss, Lua addon side (red phase, ADR 0139).

The death record (0114, closed by 0383) gains three sums over the worn slots that have
durability: `durBefore`, `durMax` (ONE read, taken when the death opens: the first
`PLAYER_DEAD`) and `durAfter` (the first SETTLED read after 0383's close).

Measured sequences (forever_beta_1.60.1.70338_durability.json): the first PLAYER_DEAD reads the
gear before the loss (242/271); UPDATE_INVENTORY_DURABILITY about 0.4 s later carries the loss
(217/271); the client then sends PLAYER_DEAD a second time; releasing and the corpse run change
nothing; a spirit-healer resurrection takes its further loss in the same frame as, and after,
PLAYER_UNGHOST.

Binding rulings:
  R1 the close ARMS a settled read even when no durability event follows; `durAfter` is the first
     settled read after the close, never a read inside the close handler.
  R2 `durBefore` and `durMax` come from ONE read taken at the open; a repeated PLAYER_DEAD inside
     an open death reads nothing; each side is independent (`durAfter` is stamped even when
     `durBefore` is absent); unreadable means ABSENT, never 0.
  R3 a new death opening while the previous death's `durAfter` is still pending cancels it: the
     previous death keeps `durAfter` absent.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today. Lens origin in
brackets (L1 contract, L2 adversarial, L3 stateful).
"""
from __future__ import annotations

from tests.kill_event_support import boot as boot_forever
from tests.kill_event_support import creature

T0 = 1790000000
EVENT = "UPDATE_INVENTORY_DURABILITY"
THORN = creature(3268, 1)

# The measured states (slot -> (cur, max)); sums 242, 217, 192 and 126 over a max of 271.
V242 = {5: (50, 55), 6: (18, 20), 7: (36, 40), 8: (22, 25), 9: (14, 16), 10: (17, 20),
        16: (44, 50), 18: (41, 45)}
V217 = {5: (45, 55), 6: (16, 20), 7: (32, 40), 8: (20, 25), 9: (13, 16), 10: (15, 20),
        16: (39, 50), 18: (37, 45)}
V192 = {5: (40, 55), 6: (14, 20), 7: (28, 40), 8: (18, 25), 9: (12, 16), 10: (13, 20),
        16: (34, 50), 18: (33, 45)}
V126 = {5: (27, 55), 6: (9, 20), 7: (18, 40), 8: (12, 25), 9: (8, 16), 10: (8, 20),
        16: (22, 50), 18: (22, 45)}
DUR_KEYS = ("durBefore", "durAfter", "durMax")


# -- helpers ---------------------------------------------------------------------------

def _boot(vec=V242, settled=True):
    """A Forever boot wearing `vec`; `settled` runs the first settled read (the snapshot a
    character has by the time it dies)."""
    a = boot_forever()
    a.set_time(T0)
    a.set_worn_durabilities(vec)
    if settled:
        a.fire(EVENT)
        a.flush_timers()
    return a


def _recap(ident):
    return [{"event": "SWING_DAMAGE", "sourceGUID": THORN, "timestamp": ident, "amount": 40,
             "overkill": 0}]


def _open(a, t, double=True):
    """The death opens: the recap identity staged, PLAYER_DEAD fired (twice as measured)."""
    a.set_death_recap(_recap(float(t) + 0.5))
    a.event_at(t, "PLAYER_DEAD", "dead")
    if double:
        a.event_at(t, "PLAYER_DEAD", "dead")


def _lose(a, vec, t):
    """The loss lands: the gear changes and the client sends the durability event."""
    a.set_worn_durabilities(vec)
    a.set_time(t)
    a.fire(EVENT)


def _release(a, t):
    a.event_at(t, "PLAYER_ALIVE", "ghost")


def _close(a, t):
    a.event_at(t, "PLAYER_UNGHOST", "alive")


def _corpse_run(a, t, after=V217, flush_before_close=True):
    """Open, the loss, the client's second PLAYER_DEAD, a settle while dead, the release (+1 s),
    then the close at +30 s (no settle after it). Returns the close time."""
    _open(a, t, double=False)
    _lose(a, after, t)
    a.event_at(t, "PLAYER_DEAD", "dead")
    if flush_before_close:
        a.flush_timers()
    _release(a, t + 1)
    _close(a, t + 30)
    return t + 30


def _rows(a):
    return a.deaths()


def _only(a):
    rows = a.deaths()
    assert len(rows) == 1, rows
    return rows[0]


def _dur(row):
    return {k: row.get(k) for k in DUR_KEYS}


# -- the measured paths ------------------------------------------------------------------

def test_corpse_run_carries_before_after_and_max():
    """[RED] L1/L2 D5: the corpse run reads 242/271 at the open, the loss to 217 settles, the
    event after the close stamps durAfter."""
    a = _boot()
    _corpse_run(a, T0 + 100)
    a.fire(EVENT)
    a.flush_timers()
    row = _only(a)
    assert _dur(row) == {"durBefore": 242, "durAfter": 217, "durMax": 271}
    assert row["rezRule"] == 1


def test_the_close_arms_a_settled_read_so_durAfter_lands_with_no_later_event():
    """[RED] R1: the last settle happened while a ghost; after the close, the debounce alone
    (no durability event) stamps durAfter."""
    a = _boot()
    _corpse_run(a, T0 + 100)
    a.flush_timers()
    assert _dur(_only(a)) == {"durBefore": 242, "durAfter": 217, "durMax": 271}


def test_durAfter_is_never_read_inside_the_close_handler():
    """[RED] L3 R1: the close reads no durability; the row is written with durBefore/durMax and
    NO durAfter until the settled read."""
    a = _boot()
    _open(a, T0 + 100)
    _lose(a, V217, T0 + 100)
    a.flush_timers()
    _release(a, T0 + 101)
    reads = a.durability_api_reads()
    _close(a, T0 + 130)
    assert a.durability_api_reads() == reads
    row = _only(a)
    assert row.get("durBefore") == 242 and row.get("durMax") == 271 and "durAfter" not in row
    a.flush_timers()
    assert _only(a).get("durAfter") == 217


def test_a_spirit_healer_loss_lands_inside_the_same_death():
    """[RED] L1/L2/L3 D5: the further loss arrives after PLAYER_UNGHOST; durAfter is the settled
    read that sees it (126), never the 217 the gear read at the close; still one death."""
    a = _boot()
    _open(a, T0 + 100)
    _lose(a, V217, T0 + 100)
    a.flush_timers()
    _release(a, T0 + 101)
    _close(a, T0 + 107)
    a.set_worn_durabilities(V126)
    a.fire(EVENT)
    a.flush_timers()
    row = _only(a)
    assert _dur(row) == {"durBefore": 242, "durAfter": 126, "durMax": 271}
    assert row["rezRule"] == 1


# -- the open read (R2) ----------------------------------------------------------------

def test_a_repeated_player_dead_reads_nothing_and_keeps_durBefore():
    """[RED] L1/L2/L3 R2: the loss is already applied when the second PLAYER_DEAD arrives; it
    reads no durability and durBefore stays 242 (not 217)."""
    a = _boot()
    _open(a, T0 + 100, double=False)
    _lose(a, V217, T0 + 100)
    a.flush_timers()
    reads = a.durability_api_reads()
    a.event_at(T0 + 100, "PLAYER_DEAD", "dead")
    assert a.durability_api_reads() == reads
    _release(a, T0 + 101)
    _close(a, T0 + 130)
    a.flush_timers()
    assert _dur(_only(a)) == {"durBefore": 242, "durAfter": 217, "durMax": 271}


def test_durBefore_is_a_live_read_at_the_open_not_the_last_snapshot():
    """[RED] L1 R2: the last settled snapshot sums 240; the gear is 242 when the death opens
    with no event pending; durBefore is 242."""
    stale = {**V242, 5: (48, 55)}
    a = _boot(stale)
    a.set_worn_durabilities(V242)                 # wear nobody was told about
    _open(a, T0 + 100)
    _lose(a, V217, T0 + 100)
    a.flush_timers()
    _release(a, T0 + 101)
    _close(a, T0 + 130)
    a.flush_timers()
    row = _only(a)
    assert row.get("durBefore") == 242 and row.get("durMax") == 271


def test_the_sums_cover_only_worn_slots_that_have_durability():
    """[RED] L2: a carried item with durability and an equipped ring add nothing to the sums."""
    a = _boot()
    a.set_worn_durability(11, None, None, item_id=3001)            # a ring
    a.set_bag_durability(0, 3, 2001, 10, 40)
    a.fire(EVENT)
    a.flush_timers()
    _corpse_run(a, T0 + 100)
    a.flush_timers()
    row = _only(a)
    assert row.get("durBefore") == 242 and row.get("durMax") == 271


def test_gear_without_durability_writes_none_of_the_three_fields():
    """[RED] L1/L3: nothing answers durability: no durBefore, durAfter or durMax (not 0). The
    control: the same death on gear that answers carries them."""
    a = _boot({}, settled=False)
    a.set_worn_durability(11, None, None, item_id=3001)
    _corpse_run(a, T0 + 100, after={})
    a.flush_timers()
    row = _only(a)
    assert all(k not in row for k in DUR_KEYS)
    b = _boot()
    _corpse_run(b, T0 + 100)
    b.flush_timers()
    assert _only(b).get("durMax") == 271


def test_an_unreadable_open_leaves_before_and_max_absent_but_after_is_stamped():
    """[RED] L2/L3 R2: died inside the login window (every slot nil): no durBefore, no durMax,
    never 0; once durability loads, the settled read after the close stamps durAfter."""
    a = _boot(settled=False)
    a.set_durability_loaded(False)
    _open(a, T0 + 100)
    _release(a, T0 + 101)
    _close(a, T0 + 130)
    a.set_worn_durabilities(V217)
    a.set_durability_loaded(True)
    a.fire(EVENT)
    a.flush_timers()
    row = _only(a)
    assert "durBefore" not in row and "durMax" not in row
    assert row.get("durAfter") == 217


# -- pending settle, later deaths and idempotence (R3) ------------------------------------

def test_a_new_death_opening_cancels_the_previous_deaths_pending_after():
    """[RED] R3: death one closed but its settle never ran; death two opens: death one keeps
    durAfter absent and death two carries its own before and after."""
    a = _boot()
    _corpse_run(a, T0 + 100)                  # closes with its settled read armed, not flushed
    _open(a, T0 + 500)
    _lose(a, V192, T0 + 500)
    a.flush_timers()
    _release(a, T0 + 501)
    _close(a, T0 + 530)
    a.flush_timers()
    first, second = _rows(a)
    assert first.get("durBefore") == 242 and "durAfter" not in first
    assert _dur(second) == {"durBefore": 217, "durAfter": 192, "durMax": 271}


def test_a_second_death_gets_its_own_before_and_the_first_after_is_not_overwritten():
    """[RED] L2/L3: death one (242 to 217) completes; death two starts from 217 and ends at 192;
    the first row keeps 217."""
    a = _boot()
    _corpse_run(a, T0 + 100)
    a.flush_timers()
    _open(a, T0 + 500)
    _lose(a, V192, T0 + 500)
    a.flush_timers()
    _release(a, T0 + 501)
    _close(a, T0 + 530)
    a.flush_timers()
    first, second = _rows(a)
    assert _dur(first) == {"durBefore": 242, "durAfter": 217, "durMax": 271}
    assert _dur(second) == {"durBefore": 217, "durAfter": 192, "durMax": 271}


def test_later_settled_reads_do_not_refill_a_stamped_after():
    """[RED] L3: once durAfter is stamped, further wear and settles leave it at 217."""
    a = _boot()
    _corpse_run(a, T0 + 100)
    a.flush_timers()
    a.set_worn_durabilities(V192)
    a.set_time(T0 + 200)
    a.fire(EVENT)
    a.flush_timers()
    assert _only(a).get("durAfter") == 217


# -- logout and reload -------------------------------------------------------------------

def test_an_open_death_flushed_at_logout_carries_before_and_max_without_after():
    """[RED] L2/L3: the logout flush reads no durability; the row has durBefore/durMax and no
    durAfter."""
    a = _boot()
    _open(a, T0 + 100)
    reads = a.durability_api_reads()
    a.logout()
    assert a.durability_api_reads() == reads
    row = _only(a)
    assert row.get("durBefore") == 242 and row.get("durMax") == 271 and "durAfter" not in row


def test_a_reload_with_an_open_death_leaves_no_stray_before_on_a_later_death():
    """[RED] L3: the open death is memory only (0114); after a reload, a later death carries
    the durBefore of ITS own open read."""
    a = _boot()
    _open(a, T0 + 100)
    a.reload()
    a.set_life_state("alive")
    assert a.deaths() == []
    a.login()
    a.set_worn_durabilities(V217)
    a.set_time(T0 + 400)
    a.fire(EVENT)
    a.flush_timers()
    _corpse_run(a, T0 + 500, after=V192)
    a.flush_timers()
    assert _dur(_only(a)) == {"durBefore": 217, "durAfter": 192, "durMax": 271}
