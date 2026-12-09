"""Host-side specs for the Ironledger_Capture guild membership + roster capture (ADRs 0123/0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert on
what it writes to ``Ironledger_CaptureDB``. Under ADR 0123 the addon gains:

  * a ``["guild"]`` LATEST-WINS facet ``{ts, guildName, rankName, rankIndex}`` written in the
    ``GUILD_ROSTER_UPDATE`` callback — nil-safe: if ``GetGuildInfo("player")`` returns nil
    (unguilded) NO guild block is written;
  * a ``["guildRoster"]`` LATEST-WINS snapshot: an array of
    ``{name, rankName, rankIndex, level, classStr, lastOnline}`` for each guild member,
    written in the SAME callback (overwrites the prior snapshot each flush);
  * always-on registration of ``PLAYER_GUILD_UPDATE`` and ``GUILD_ROSTER_UPDATE``; the addon
    calls ``C_GuildInfo.GuildRoster()`` on ``PLAYER_GUILD_UPDATE`` + ``PLAYER_LOGIN`` (async download) and
    SNAPSHOTS in ``GUILD_ROSTER_UPDATE``;
  * all roster API calls (``GetNumGuildMembers`` / ``GetGuildRosterInfo``) pcall-guarded, so a
    missing / erroring roster API leaves the guild block intact without crashing the addon.

The harness has no guild mock APIs today, so this spec INJECTS its own self-contained guild
mock into the booted Lua runtime (``_install_guild`` → ``a.lua.execute``), exactly the seam
each facet's mock occupies in ``wow_addon_harness``'s prelude. The mock is FLAGGED for a
future harness extension (see the agent return note) but is not required for these specs.

MOCK GUILD API pinned here (binding for the green-phase addon):
  * ``GetGuildInfo(unit)`` → ``guildName, rankName, rankIndex`` (all nil when unguilded).
  * ``GetNumGuildMembers()`` → member count (errors when the roster-error flag is set).
  * ``GetGuildRosterInfo(i)`` → the Classic Era multi-return; the facet reads slots 1-5
    (``name, rankName, rankIndex, level, classStr``). ``classStr`` is the LOCALE display
    string (the class TOKEN is not exposed for guild members — ADR 0123).
  * ``GetGuildRosterLastOnline(i)`` → the member's ``lastOnline`` value (pass-through).
  * ``C_GuildInfo.GuildRoster()`` → async-download trigger (Forever has no global
    ``GuildRoster``, issue #146); counts calls in ``MOCK_GUILD.requests``, roster pre-populated.

Every spec reds for the right reason: today the addon registers neither PLAYER_GUILD_UPDATE
nor GUILD_ROSTER_UPDATE, so ``fire("GUILD_ROSTER_UPDATE")`` is a client-faithful no-op — no
guild block or roster is ever written and ``_guild(a)`` stays ``None``.
"""
from __future__ import annotations

from tests.suite_defaults import GAME
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

GUILD = "Knights of Whitemane"

# Self-contained guild mock injected into the booted Lua runtime. Namespaced under MOCK_GUILD
# so it never collides with the harness's MOCK control surface.
_GUILD_MOCK = r"""
MOCK_GUILD = { name = nil, rankName = nil, rankIndex = nil, members = {}, rosterError = false, requests = 0 }
function MOCK_SET_GUILD(name, rankName, rankIndex)
    MOCK_GUILD.name = name; MOCK_GUILD.rankName = rankName; MOCK_GUILD.rankIndex = rankIndex
end
function MOCK_CLEAR_GUILD_MEMBERS() MOCK_GUILD.members = {} end
function MOCK_ADD_GUILD_MEMBER(name, rankName, rankIndex, level, classStr, lastOnline)
    MOCK_GUILD.members[#MOCK_GUILD.members + 1] = {
        name = name, rankName = rankName, rankIndex = rankIndex,
        level = level, classStr = classStr, lastOnline = lastOnline }
end
function MOCK_SET_ROSTER_ERROR(b) MOCK_GUILD.rosterError = b and true or false end

-- GetGuildInfo("player"): guild name is the FIRST return, rank name + index the 2nd/3rd
-- (ADR 0123). Returns nil for an unguilded character.
function GetGuildInfo(unit)
    if not MOCK_GUILD.name then return nil end
    return MOCK_GUILD.name, MOCK_GUILD.rankName, MOCK_GUILD.rankIndex
end
-- Forever-faithful (issue #146): no global GuildRoster, only C_GuildInfo.GuildRoster. The mock
-- pre-populates the roster, so the call only counts requests.
GuildRoster = nil
C_GuildInfo = C_GuildInfo or {}
C_GuildInfo.GuildRoster = function() MOCK_GUILD.requests = MOCK_GUILD.requests + 1 end
function GetNumGuildMembers()
    if MOCK_GUILD.rosterError then error("guild roster not ready") end
    return #MOCK_GUILD.members
end
-- Classic Era GetGuildRosterInfo return order; the facet reads slots 1-5 (name, rankName,
-- rankIndex, level, classStr). The trailing slots are faithful padding the facet ignores.
function GetGuildRosterInfo(i)
    if MOCK_GUILD.rosterError then error("guild roster not ready") end
    local m = MOCK_GUILD.members[i]
    if not m then return nil end
    return m.name, m.rankName, m.rankIndex, m.level, m.classStr,
           "Ironforge", "", "", true, "", "PRIEST"
end
-- The dedicated last-online read (relative int or absolute ts across patches; pass-through).
function GetGuildRosterLastOnline(i)
    local m = MOCK_GUILD.members[i]
    return m and m.lastOnline or nil
end
"""

# The canonical roster from the ADR's member shape: the player (self) + one guild-mate.
_DEFAULT_ROSTER = [
    ("Bob", "Officer", 1, 60, "Warrior", 0),
    ("Healbot", "Member", 4, 58, "Priest", 86400),
]


def _install_guild(a):
    """Inject the guild mock API into the already-booted Lua runtime."""
    a.lua.execute(_GUILD_MOCK)


def _stock_guild(a, name=GUILD, rank="Officer", rank_index=1, roster=_DEFAULT_ROSTER):
    a.g.MOCK_SET_GUILD(name, rank, rank_index)
    a.g.MOCK_CLEAR_GUILD_MEMBERS()
    for m in roster:
        a.g.MOCK_ADD_GUILD_MEMBER(*m)


def _snapshot(a):
    """Fire GUILD_ROSTER_UPDATE — the flush edge where the guild block + roster are written
    (only dispatches if the addon registered the event, so the registration is under test)."""
    a.fire("GUILD_ROSTER_UPDATE")


def _guild(a):
    """The character's ``["guild"]`` latest-wins block, or None if unwritten."""
    return a.char().get("guild")


def _roster(a):
    """The character's ``["guildRoster"]`` array flattened to a list in key order (parse_file
    yields a Lua array as {1:…, 2:…}); [] if unwritten."""
    raw = a.char().get("guildRoster")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


# ── always-on registration ────────────────────────────────────────────────────
def test_player_guild_update_registered_at_load():
    """ADR 0123: PLAYER_GUILD_UPDATE is registered at addon load (the join/leave/rank-change
    trigger that calls GuildRoster()). Reds now: today the addon has no guild handler."""
    a = load_addon()
    assert a.is_registered("PLAYER_GUILD_UPDATE") is True


def test_guild_roster_update_registered_at_load():
    """ADR 0123: GUILD_ROSTER_UPDATE is registered at addon load (the async-download callback
    where the guild block + roster snapshot are written). Reds now: no guild handler."""
    a = load_addon()
    assert a.is_registered("GUILD_ROSTER_UPDATE") is True


# ── guilded character: guild block ────────────────────────────────────────────
def test_guilded_character_writes_guild_block():
    """A guilded character's GUILD_ROSTER_UPDATE writes a ``["guild"]`` block carrying the
    guild name, rank name, and rank index from GetGuildInfo("player")."""
    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _stock_guild(a)
    _snapshot(a)
    g = _guild(a)
    assert g is not None
    assert g["guildName"] == GUILD
    assert g["rankName"] == "Officer"
    assert g["rankIndex"] == 1


def test_guild_block_stamps_capture_time():
    """The guild block carries ``ts`` == the capture time (GetTime()/time())."""
    a = load_addon()
    _install_guild(a)
    a.set_time(4242)
    _stock_guild(a)
    _snapshot(a)
    assert _guild(a)["ts"] == 4242


# ── guilded character: roster array ───────────────────────────────────────────
def test_guilded_character_writes_roster_array():
    """The same GUILD_ROSTER_UPDATE writes a ``["guildRoster"]`` array with one entry per
    guild member (the whole roster, self + mates)."""
    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _stock_guild(a)
    _snapshot(a)
    assert len(_roster(a)) == 2


def test_roster_member_fields_round_trip():
    """Each roster entry carries {name, rankName, rankIndex, level, classStr, lastOnline} —
    classStr is the LOCALE display string (verbatim, no token normalization in the addon)."""
    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _stock_guild(a)
    _snapshot(a)
    by_name = {m["name"]: m for m in _roster(a)}
    healbot = by_name["Healbot"]
    assert healbot["rankName"] == "Member"
    assert healbot["rankIndex"] == 4
    assert healbot["level"] == 58
    assert healbot["classStr"] == "Priest"       # locale string, not the token "PRIEST"
    assert healbot["lastOnline"] == 86400


# ── unguilded: nil-safe skip (paired with a positive assert so the RED is right-reason) ──
def test_unguilded_writes_no_block_but_guilded_does():
    """GetGuildInfo returns nil for an unguilded character → NO guild block written. Then the
    character joins a guild and the next GUILD_ROSTER_UPDATE DOES write a block (this second
    leg reds while the feature is absent, so the whole test reds for the right reason — not a
    trivial None==None pass)."""
    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _snapshot(a)                                  # unguilded (MOCK_GUILD.name nil) → no block
    assert _guild(a) is None

    _stock_guild(a)                               # now guilded
    a.set_time(2000)
    _snapshot(a)
    assert _guild(a) is not None                  # RED: feature absent → still None


# ── latest-wins overwrite (not append) ────────────────────────────────────────
def test_roster_snapshot_is_latest_wins_overwrite_not_append():
    """A second GUILD_ROSTER_UPDATE REPLACES the roster snapshot rather than appending to it —
    the guild-mate who left is gone, and only the current 1-member roster remains."""
    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _stock_guild(a, roster=[
        ("Bob", "Officer", 1, 60, "Warrior", 0),
        ("Healbot", "Member", 4, 58, "Priest", 86400),
    ])
    _snapshot(a)

    a.set_time(2000)
    _stock_guild(a, roster=[("Bob", "Guild Master", 0, 60, "Warrior", 0)])
    _snapshot(a)

    roster = _roster(a)
    assert len(roster) == 1                        # overwritten, not appended to 3
    assert roster[0]["name"] == "Bob"
    assert roster[0]["rankName"] == "Guild Master"
    assert _guild(a)["rankName"] == "Guild Master"  # the block refreshed too


# ── pcall guard tolerates an erroring roster API ──────────────────────────────
def test_pcall_guard_tolerates_erroring_roster_api():
    """When GetNumGuildMembers / GetGuildRosterInfo error (roster not yet downloaded across a
    patch), the pcall guard must keep the addon from crashing AND still write the guild block
    from the (working) GetGuildInfo, leaving the roster empty. Reds: feature absent → no
    block. At green a missing pcall guard would propagate the Lua error out of fire()."""
    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _stock_guild(a)
    a.g.MOCK_SET_ROSTER_ERROR(True)
    _snapshot(a)                                   # must not raise
    assert _guild(a) is not None                   # guild block still captured
    assert _guild(a)["guildName"] == GUILD
    assert _roster(a) == []                         # roster gracefully skipped


# ── cross-pipeline: addon emit → real ingest parser ───────────────────────────
def test_addon_output_feeds_the_real_ingest_parser():
    """The addon's ``["guild"]`` + ``["guildRoster"]`` emit shape feeds ``guilds_from_chars``
    directly (addon-logic + ingest pinned together, mirroring the dungeon/group cross-pipeline
    spec). Lazy import so this reds with ImportError while the ingest module is absent."""
    from ironledger.ingest.capture.guild import guilds_from_chars

    a = load_addon()
    _install_guild(a)
    a.set_time(1000)
    _stock_guild(a)
    _snapshot(a)

    records = guilds_from_chars(a.db()["chars"], GAME)
    assert len(records) == 1
    r = records[0]
    assert r["guild_name"] == GUILD
    assert r["scan_ts"] == 1000
    assert {m["member_name"] for m in r["members"]} == {"Bob", "Healbot"}


# ── issue #146: the roster is requested through C_GuildInfo (Forever has no global) ──
def _requests(a):
    return a.lua.eval("MOCK_GUILD.requests")


def test_player_login_requests_the_roster_through_c_guildinfo():
    """Issue #146: PLAYER_LOGIN calls C_GuildInfo.GuildRoster() exactly once (no global)."""
    a = load_addon()
    _install_guild(a)
    before = _requests(a)
    a.fire("PLAYER_LOGIN")
    assert _requests(a) - before == 1


def test_player_guild_update_requests_the_roster_through_c_guildinfo():
    """Issue #146: PLAYER_GUILD_UPDATE calls C_GuildInfo.GuildRoster() exactly once."""
    a = load_addon()
    _install_guild(a)
    before = _requests(a)
    a.fire("PLAYER_GUILD_UPDATE")
    assert _requests(a) - before == 1


def test_missing_c_guildinfo_roster_request_does_not_error():
    """Issue #146 guard: without C_GuildInfo.GuildRoster the request is skipped, no Lua error,
    and the GUILD_ROSTER_UPDATE snapshot still writes the guild block."""
    a = load_addon()
    _install_guild(a)
    a.lua.execute("C_GuildInfo.GuildRoster = nil")
    a.set_time(1000)
    _stock_guild(a)
    a.fire("PLAYER_GUILD_UPDATE")
    a.fire("PLAYER_LOGIN")
    _snapshot(a)
    assert _guild(a)["guildName"] == GUILD


def test_schema_version_is_at_least_133():
    """Issue #146: the roster-request fix bumps Ironledger_Capture SCHEMA_VERSION to 133."""
    assert SCHEMA_VERSION >= 133
