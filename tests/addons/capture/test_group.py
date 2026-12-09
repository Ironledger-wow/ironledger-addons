"""Host-side specs for the Ironledger_Capture ``["groupSessions"]`` world group-formation
capture (ADRs 0128/0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real** addon through the mock WoW client (`wow_addon_harness`) and assert on what it
writes to ``Ironledger_CaptureDB``. Under ADR 0128 the addon:

  * bumps ``SCHEMA_VERSION`` 30 → 31;
  * registers ``GROUP_ROSTER_UPDATE`` **always** (moved OUT of ``DYNAMIC_EVENTS``), so it
    is subscribed at load and stays subscribed before/during/after a dungeon run — while
    STILL refreshing the run roster when a run is open (ADR 0108 preserved);
  * maintains a world-episode accumulator that OPENS when, OUTSIDE a party/raid instance,
    the roster walk (``forEachGroupUnit``) contains >=1 non-self member and no episode is
    open (`{startTs=time(), zone=GetRealZoneText(), members={}}`), unions members by GUID
    (last-seen name/class/level wins, each `{guid,name,class,level,self}`), and CLOSES —
    stamping ``endTs``, serializing the member map to an ARRAY, appending
    ``{startTs, endTs, zone, members=[…]}`` to ``["groupSessions"]`` and clearing the
    accumulator — when the non-self count drops to 0, on instance entry (handoff), or on
    ``PLAYER_LOGOUT``;
  * solo-guard: never opens with only self present;
  * ring-caps ``["groupSessions"]`` at ``GROUP_SESSION_CAP = 300`` (FIFO).

OPEN/CLOSE CONVENTION pinned (see agent return note): the open/close transition is driven
by the **count of non-self units that resolve a GUID in the ``forEachGroupUnit`` roster
walk**, NOT the exact ``GetNumGroupMembers()`` integer (which is self-inclusive on the live
client but non-self-count in the harness — an ambiguous seam the addon must not depend on).

Every spec reds for the right reason: today ``GROUP_ROSTER_UPDATE`` is DYNAMIC (unregistered
outside a dungeon run), so ``fire("GROUP_ROSTER_UPDATE")`` is a client-faithful no-op and no
world episode is ever written — ``group_sessions()`` stays ``[]`` and the version stays 30.
"""
from __future__ import annotations

from tests.suite_defaults import GAME, REALM_ID
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# Default player identity (matches load_addon) + a couple of real-ish groupmate GUIDs.
PLAYER = f"Player-{REALM_ID}-0000A"
FRIEND = "Player-4395-B"
FRIEND2 = "Player-4395-C"


def _members(ep):
    """Flatten an episode's ``members`` array (parse_file yields it as {1:…, 2:…})."""
    raw = ep.get("members") or {}
    return [raw[k] for k in sorted(raw)]


# ── always-on registration + schema version ──────────────────────────────────
def test_group_roster_update_registered_at_load():
    """ADR 0128: GROUP_ROSTER_UPDATE is now a STATIC, always-on subscription — registered
    at addon load, BEFORE any dungeon run. Reds now: today it is DYNAMIC (registered only
    while a run is open), so it is unregistered at boot."""
    a = load_addon()
    assert a.is_registered("GROUP_ROSTER_UPDATE") is True


def test_group_roster_update_stays_registered_through_a_dungeon_run():
    """ADR 0128 makes GROUP_ROSTER_UPDATE always-on: registered before, during, AND after a
    dungeon run (contrast the pre-0128 dynamic behaviour where it toggled off at run close).
    The COMBAT_LOG subscription stays always-on (ADR 0114) throughout."""
    a = load_addon()
    assert a.is_registered("GROUP_ROSTER_UPDATE") is True
    a.enter_instance(43); a.fire("PLAYER_ENTERING_WORLD")
    assert a.is_registered("GROUP_ROSTER_UPDATE") is True          # on during a run
    a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")
    assert a.is_registered("GROUP_ROSTER_UPDATE") is True          # STILL on after (0128)


def test_schema_version_is_current_after_dungeon_run():
    """Ratchet pin on the addon's live SCHEMA_VERSION (ADR 0128 introduced the groupSessions
    facet at v31; later facets advance it — 0116 skill_events → 32). A committed dungeon run
    creates the DB so the top-level ["v"] is observable; bumped by each new facet's green
    phase alongside the sibling pins."""
    a = load_addon()
    a.enter_instance(43); a.fire("PLAYER_ENTERING_WORLD")
    a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")            # commits a run → writes DB
    assert a.db().get("v") == SCHEMA_VERSION   # derived from the addon SCHEMA_VERSION (single source of truth)


# ── world episode: open / commit shape ────────────────────────────────────────
def test_open_episode_is_committed_only_at_close():
    """The accumulator holds an open episode in memory; ``["groupSessions"]`` gets the entry
    only at CLOSE (mirrors the dungeon run's commit-on-close). The open edge writes nothing;
    the close edge writes exactly one entry (this second assert reds while the feature is
    absent, so the whole test reds for the right reason — not a trivial empty-list pass)."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()                                       # opens; not committed
    assert a.group_sessions() == []                              # nothing at the open edge
    a.set_time(1600)
    a.clear_group(); a.group_roster_update()                      # close → commit
    assert len(a.group_sessions()) == 1                          # exactly one at close


def test_episode_committed_when_group_empties():
    """OPEN on the first non-self joiner outside an instance; CLOSE (commit) when the
    non-self member count drops to 0 (group dissolved). startTs/endTs/zone stamped."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()                                       # open @ 1000
    a.set_time(1600)
    a.clear_group()
    a.group_roster_update()                                       # non-self → 0 → close @ 1600
    eps = a.group_sessions()
    assert len(eps) == 1
    assert eps[0]["startTs"] == 1000
    assert eps[0]["endTs"] == 1600
    assert eps[0]["zone"] == "Elwynn Forest"


def test_zone_stamped_from_formation_not_close():
    """The zone is captured at FORMATION (open edge), so a mid-episode zone change does not
    rewrite it — GetRealZoneText() at open is the world context."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()                                       # opens, zone = Elwynn
    a.set_location("Westfall")                                    # player travels mid-episode
    a.set_time(1600)
    a.clear_group(); a.group_roster_update()
    assert a.group_sessions()[0]["zone"] == "Elwynn Forest"


# ── member union / dedup by GUID ──────────────────────────────────────────────
def test_member_union_dedup_by_guid_last_seen_wins():
    """Members keyed by GUID across multiple roster updates; last-seen name/class/level wins;
    a second distinct member unions in. Mirrors the ADR 0108 run member union."""
    a = load_addon()
    a.set_location("Westfall")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 20)
    a.group_roster_update()                                       # open
    a.add_unit("party1", FRIEND, "Friendly", "PRIEST", 22)        # same GUID, updated attrs
    a.group_roster_update()
    a.add_unit("party2", FRIEND2, "Buddy", "MAGE", 25)            # a second joiner
    a.group_roster_update()
    a.set_time(1600)
    a.clear_group(); a.group_roster_update()                      # close
    members = {m["guid"]: m for m in _members(a.group_sessions()[0])}
    assert set(members) == {PLAYER, FRIEND, FRIEND2}
    assert members[FRIEND]["name"] == "Friendly"                 # last-seen wins
    assert members[FRIEND]["level"] == 22
    assert members[FRIEND]["class"] == "PRIEST"
    assert members[FRIEND2]["class"] == "MAGE"


def test_self_recorded_with_self_flag_others_without():
    """The member set includes the player, flagged ``self=true`` (mirror addRunMember); other
    members carry no self flag. Ingest maps this to is_self, so the UI can show 'me + N'."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()
    a.set_time(1600); a.clear_group(); a.group_roster_update()
    members = {m["guid"]: m for m in _members(a.group_sessions()[0])}
    assert members[PLAYER]["self"] is True
    assert members[PLAYER]["name"] == "Bob"
    assert members[FRIEND].get("self") in (None, False)


# ── solo guard ────────────────────────────────────────────────────────────────
def test_solo_only_roster_opens_no_episode_but_a_real_joiner_does():
    """A group of one (self only) is not a social event: a solo roster update opens nothing.
    A subsequent real joiner opens exactly ONE episode (the solo fire did not open a second).
    Reds now: no episode is written at all (feature absent)."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.group_roster_update()                                       # solo → NO open
    assert a.group_sessions() == []
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()                                       # real joiner → open
    a.set_time(1600)
    a.clear_group(); a.group_roster_update()                      # close
    eps = a.group_sessions()
    assert len(eps) == 1                                          # exactly one, not two
    assert {m["guid"] for m in _members(eps[0])} == {PLAYER, FRIEND}


# ── instance handoff (ADR 0108 interaction, gotcha 2) ─────────────────────────
def test_instance_entry_hands_off_closing_world_episode_before_run_opens():
    """On PLAYER_ENTERING_WORLD into a party/raid instance, the open world episode is CLOSED
    (endTs = entry time) BEFORE the dungeon-run open edge fires, so the two legs are disjoint
    time windows. Proof of ordering: a member who joins AFTER entry lands in the DUNGEON
    member set, not the world episode."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()                                       # world episode open, FRIEND in
    a.set_time(1600)
    a.enter_instance(43, "Wailing Caverns")
    a.fire("PLAYER_ENTERING_WORLD")                              # handoff: close world, open run
    a.set_time(1700)
    a.add_unit("party2", FRIEND2, "Buddy", "MAGE", 25)           # joins INSIDE the instance
    a.fire("GROUP_ROSTER_UPDATE")                               # feeds the run roster, not world
    a.set_time(2000)
    a.leave_instance(); a.fire("PLAYER_ENTERING_WORLD")         # close the run

    eps = a.group_sessions()
    assert len(eps) == 1
    assert eps[0]["endTs"] == 1600                              # closed at instance entry
    wmembers = {m["guid"] for m in _members(eps[0])}
    assert FRIEND in wmembers
    assert FRIEND2 not in wmembers                              # instance-leg joiner not in world

    runs = a.char()["dungeons"]
    assert len(runs) == 1
    dmembers = {m["guid"] for m in runs[1]["members"].values()}
    assert FRIEND2 in dmembers                                  # instance-leg joiner IS in the run


# ── logout anchor ─────────────────────────────────────────────────────────────
def test_logout_closes_open_world_episode():
    """PLAYER_LOGOUT closes any open world episode with endTs = logout time (the teardown
    anchor, mirroring the dungeon run's logout close and ADRs 0093/0097)."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()
    a.set_time(1900)
    a.logout()
    eps = a.group_sessions()
    assert len(eps) == 1
    assert eps[0]["startTs"] == 1000
    assert eps[0]["endTs"] == 1900


# ── append-only across episodes + ring eviction ───────────────────────────────
def test_append_only_across_multiple_episodes():
    """Each completed episode appends to ``["groupSessions"]`` (append-only); two disjoint
    formations produce two entries in document order with their own member sets."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000); a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()
    a.set_time(1500); a.clear_group(); a.group_roster_update()
    a.set_time(2000); a.add_unit("party1", FRIEND2, "Buddy", "MAGE", 25)
    a.group_roster_update()
    a.set_time(2600); a.clear_group(); a.group_roster_update()
    eps = a.group_sessions()
    assert len(eps) == 2
    assert (eps[0]["startTs"], eps[0]["endTs"]) == (1000, 1500)
    assert (eps[1]["startTs"], eps[1]["endTs"]) == (2000, 2600)
    assert {m["guid"] for m in _members(eps[0])} == {PLAYER, FRIEND}
    assert {m["guid"] for m in _members(eps[1])} == {PLAYER, FRIEND2}


def test_ring_evicts_oldest_at_group_session_cap():
    """``["groupSessions"]`` is a bounded ring (``GROUP_SESSION_CAP = 300``, FIFO): the 301st
    committed episode evicts the oldest, so the array holds 300 and the earliest startTs is
    gone."""
    a = load_addon()
    a.set_location("Elwynn Forest")
    t = 1000
    for _ in range(301):
        a.set_time(t); a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
        a.group_roster_update()
        a.set_time(t + 10); a.clear_group(); a.group_roster_update()
        t += 100
    eps = a.group_sessions()
    assert len(eps) == 300
    assert eps[0]["startTs"] == 1100               # 1000 (the oldest) evicted


# ── cross-pipeline: addon emit → real ingest parser ───────────────────────────
def test_addon_output_feeds_the_real_ingest_parser():
    """The addon's ``["groupSessions"]`` emit shape feeds ``groups_from_chars`` directly
    (addon-logic + ingest pinned together, mirroring the dungeon cross-pipeline spec). Lazy
    import so this test reds with ImportError while every other spec reds on the absent
    feature."""
    from ironledger.ingest.capture.group import groups_from_chars

    a = load_addon()
    a.set_location("Elwynn Forest")
    a.set_time(1000); a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()
    a.set_time(1500); a.clear_group(); a.group_roster_update()

    sessions = groups_from_chars(a.db()["chars"], GAME)
    assert len(sessions) == 1
    s = sessions[0]
    assert s["scan_ts"] == s["start_ts"] == 1000
    assert s["duration_sec"] == 500
    assert {m["member_guid"] for m in s["members"]} == {PLAYER, FRIEND}


# ── PvP-instance edge — PINNED to the operator's binding (FLAGGED for adjudication) ──
def test_pvp_instance_group_is_excluded_not_a_world_episode():
    """PvP instances are EXCLUDED — the world episode only tracks OPEN-WORLD play (ADR 0128
    gotcha 3: "PvP instances are excluded (as in ADR 0108)"). The world-episode guard is
    therefore "the player is in the open world" (``IsInInstance()`` false / type "none"),
    NOT merely "not a party/raid instance": a battleground (``IsInInstance()`` type "pvp")
    IS an instance, so a BG group is NOT captured as a ``["groupSessions"]`` episode. This
    resolves gotcha 3's internal tension — "capture all group types *outside instances*" and
    "PvP instances are excluded" agree once a BG is recognized as an instance (adjudicated)."""
    a = load_addon()
    a.enter_instance(559, "Warsong Gulch", itype="pvp")
    a.set_location("Warsong Gulch")
    a.set_time(1000)
    a.add_unit("party1", FRIEND, "Friend", "PRIEST", 22)
    a.group_roster_update()
    a.set_time(1600); a.clear_group(); a.group_roster_update()
    assert a.group_sessions() == []   # BG group is not an open-world social episode
