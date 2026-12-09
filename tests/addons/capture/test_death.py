"""Host-side specs for the Ironledger_Capture ``["deaths"]`` capture (ADRs 0114/0110).

These specs drive the **real, unmodified** addon through the mock WoW client
(``wow_addon_harness``) and assert on what it writes to
``Ironledger_CaptureDB[...]["deaths"]``, the append-only death-event ledger (ADR 0114).

Capture protocol under test:

  * On load the addon registers ``PLAYER_DEAD``, ``PLAYER_ALIVE`` and ``PLAYER_UNGHOST``.
  * ``PLAYER_DEAD`` snapshots ``{ts, level, zone, subzone, x, y, mapid}`` and holds it open
    (the killer is read from the death recap, ADR 0355; see ``test_addon_event_arms.py``).
  * ``PLAYER_ALIVE`` / ``PLAYER_UNGHOST`` — the first at which ``UnitIsDeadOrGhost`` is false
    (ADR 0383 D1; the harness mock defaults to alive, so these specs' bare fires close at the
    first event) — stamps ``rezTs`` and appends the entry to ``["deaths"]``; the second is a
    no-op (gotcha 2). The ghost/dead sequences live in ``test_addon_death_rez.py``.
  * ``PLAYER_LOGOUT`` with a death still open appends it with ``rezTs = nil`` (flush).
  * ``["deaths"]`` is a bounded ring buffer (``DEATH_BUFFER_CAP = 200``, FIFO eviction).

The location field is lowercase ``mapid`` (reusing ``currentLocation()``), matching the
existing location-facet house idiom.
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# The player's own GUID (matches load_addon's default) — the self-damage destGUID filter.
PLAYER_GUID = "Player-4620-0000A"


def _one_death(a, **assert_against):
    """Drive the minimal open→close cycle and return the single death row, asserting
    exactly one was appended."""
    deaths = a.deaths()
    assert len(deaths) == 1, f"expected exactly one death row, got {deaths!r}"
    return deaths[0]


def test_death_lifecycle_events_registered():
    """ADR 0114: the addon registers PLAYER_DEAD / PLAYER_ALIVE / PLAYER_UNGHOST at boot,
    so the harness FIRE dispatches them. Reds now: none of the three is registered yet."""
    a = load_addon()
    assert a.is_registered("PLAYER_DEAD") is True
    assert a.is_registered("PLAYER_ALIVE") is True
    assert a.is_registered("PLAYER_UNGHOST") is True


def test_schema_version_is_current_after_capture():
    """Ratchet pin on the addon's current SCHEMA_VERSION (0114 death capture → 24; 0160 narrow
    loot/quest → 25). After a death capture (which creates the DB), the top-level ["v"] must
    read the current value (25)."""
    a = load_addon()
    a.set_time(1000)
    a.set_time(1005); a.fire("PLAYER_DEAD")
    a.set_time(1060); a.fire("PLAYER_ALIVE")
    assert a.db().get("v") == SCHEMA_VERSION   # derived from the addon SCHEMA_VERSION (single source of truth)


# ── happy path: open → close ─────────────────────────────────────────────────
def test_death_open_close_appends_one_entry():
    """PLAYER_DEAD (open) + PLAYER_ALIVE (close) appends exactly ONE entry to ["deaths"]."""
    a = load_addon()
    a.set_time(1000)
    a.set_time(1005); a.fire("PLAYER_DEAD")
    a.set_time(1060); a.fire("PLAYER_ALIVE")
    assert len(a.deaths()) == 1


def test_death_snapshots_location_and_level():
    """PLAYER_DEAD snapshots level + zone/subzone/x/y/mapid at the death instant
    (ADR 0114 data shape — lowercase `mapid` via the existing currentLocation() idiom)."""
    a = load_addon(player_level=34)
    a.set_location("Redridge Mountains", "Lakeshire", 0.45, 0.67, 44)
    a.set_time(1500); a.fire("PLAYER_DEAD")
    a.set_time(1600); a.fire("PLAYER_UNGHOST")
    d = _one_death(a)
    assert d["level"] == 34
    assert d["zone"] == "Redridge Mountains"
    assert d["subzone"] == "Lakeshire"
    assert d["x"] == 0.45
    assert d["y"] == 0.67
    assert d["mapid"] == 44


def test_death_ts_is_player_dead_time_and_rez_ts_is_close_time():
    """`ts` is the PLAYER_DEAD timestamp (the stable array-mirror key); `rezTs` is the
    close (PLAYER_ALIVE/UNGHOST) timestamp."""
    a = load_addon()
    a.set_time(2000); a.fire("PLAYER_DEAD")
    a.set_time(2090); a.fire("PLAYER_ALIVE")
    d = _one_death(a)
    assert d["ts"] == 2000
    assert d["rezTs"] == 2090


# ── null killer (gotcha 1) ───────────────────────────────────────────────────
def test_null_killer_when_no_recap():
    """No death recap at PLAYER_DEAD → all killer
    fields nil, but the row is still a valid located death (ADR 0114 gotcha 1)."""
    a = load_addon()
    a.set_location("Elwynn Forest", "Northshire", 0.5, 0.5, 37)
    a.set_time(3000); a.fire("PLAYER_DEAD")
    a.set_time(3100); a.fire("PLAYER_ALIVE")
    d = _one_death(a)
    assert d.get("killerGuid") is None
    assert d.get("killerName") is None
    assert d.get("spellId") is None
    assert d.get("spellName") is None
    assert d["zone"] == "Elwynn Forest"     # location still captured
    assert d["ts"] == 3000


# ── UNGHOST vs ALIVE ordering (gotcha 2) ─────────────────────────────────────
def test_unghost_closes_the_record():
    """PLAYER_UNGHOST alone closes an open death (corpse-run resurrection path)."""
    a = load_addon()
    a.set_time(4000); a.fire("PLAYER_DEAD")
    a.set_time(4200); a.fire("PLAYER_UNGHOST")
    d = _one_death(a)
    assert d["rezTs"] == 4200


def test_alive_then_unghost_no_duplicate():
    """With the character alive at both events (the harness default, ADR 0383 D1), ALIVE closes
    first; the following UNGHOST is a no-op (open record already cleared) — exactly ONE entry,
    stamped with the ALIVE time (ADR 0114 gotcha 2, restated by 0383: the close is the first
    event at which the character is neither dead nor a ghost)."""
    a = load_addon()
    a.set_time(5000); a.fire("PLAYER_DEAD")
    a.set_time(5100); a.fire("PLAYER_ALIVE")
    a.set_time(5200); a.fire("PLAYER_UNGHOST")
    assert len(a.deaths()) == 1
    assert a.deaths()[0]["rezTs"] == 5100


def test_unghost_then_alive_no_duplicate():
    """With the character alive at both events (the harness default, ADR 0383 D1), UNGHOST closes
    first; the following ALIVE is a no-op — exactly ONE entry, stamped with the UNGHOST time
    (ADR 0114 gotcha 2, restated by 0383)."""
    a = load_addon()
    a.set_time(6000); a.fire("PLAYER_DEAD")
    a.set_time(6100); a.fire("PLAYER_UNGHOST")
    a.set_time(6200); a.fire("PLAYER_ALIVE")
    assert len(a.deaths()) == 1
    assert a.deaths()[0]["rezTs"] == 6100


def test_logout_with_no_open_death_appends_nothing():
    """A clean logout with no death open must not invent a death row. The is_registered
    assertion reds for the right reason now (the lifecycle isn't wired); the negative stays
    green once the feature ships."""
    a = load_addon()
    assert a.is_registered("PLAYER_DEAD") is True   # reds now
    a.set_time(8000); a.fire("PLAYER_LOGOUT")
    assert a.deaths() == []


# ── append-only ordering + close edge + bounded buffer ───────────────────────
def test_deaths_accumulate_in_array_order():
    """Two full death cycles append two entries in array (chronological) order, each its own
    ts (append-only — ADR 0114 idempotency/array-mirror)."""
    a = load_addon()
    a.set_time(9000); a.fire("PLAYER_DEAD")
    a.set_time(9100); a.fire("PLAYER_ALIVE")
    a.set_time(9500); a.fire("PLAYER_DEAD")
    a.set_time(9600); a.fire("PLAYER_ALIVE")
    deaths = a.deaths()
    assert len(deaths) == 2
    assert deaths[0]["ts"] == 9000
    assert deaths[1]["ts"] == 9500


def test_close_without_open_death_is_noop():
    """PLAYER_ALIVE with no prior PLAYER_DEAD records nothing (open record is nil). The
    is_registered assertion reds for the right reason now; the negative stays green later."""
    a = load_addon()
    assert a.is_registered("PLAYER_ALIVE") is True   # reds now
    a.set_time(10000); a.fire("PLAYER_ALIVE")
    assert a.deaths() == []


def test_deaths_buffer_capped_at_200():
    """["deaths"] is a bounded ring buffer: past DEATH_BUFFER_CAP=200 the OLDEST is evicted
    (FIFO, table.remove(log,1)), exactly like the other append-only rings. The cap value 200
    is DECIDED in ADR 0114 (matching the dungeon-run cap)."""
    a = load_addon()
    cap = 200
    overflow = 5
    for i in range(cap + overflow):
        # ts is the per-death identity; one full open/close cycle per death.
        a.set_time(20000 + i); a.fire("PLAYER_DEAD")
        a.set_time(20000 + i); a.fire("PLAYER_ALIVE")
    deaths = a.deaths()
    assert len(deaths) == cap                       # never exceeds the cap
    # FIFO eviction: the first `overflow` deaths (ts 20000..20000+overflow-1) are gone.
    assert deaths[0]["ts"] == 20000 + overflow
    assert deaths[-1]["ts"] == 20000 + cap + overflow - 1
