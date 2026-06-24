"""Host-side test harness for the CharacterTracker Lua addon (ADR 0110).

The TDD agents and coverage gate are Python/pytest-bound (ADRs 0089/0090/0105/0063),
but the addon (`addons/CharacterTracker/CharacterTracker.lua`) is the project's data-
capture frontier and shipped untested beyond a syntax check + an in-game pass. ADR 0110
closes that: this module boots the **real, unmodified** addon inside an embedded Lua
(`lupa`/LuaJIT, 5.1-compatible — already in the venv) under a **mock WoW API**, then lets
a pytest drive the addon's event handlers and assert on the emitted `CharacterTrackerDB`.

The key move (ADR 0110): we don't extract or expose the addon's `local` functions. The
addon's real public surface is its event dispatch (`frame:SetScript("OnEvent", …)`) and
its output (the `CharacterTrackerDB` global). So we mock the client, fire events through
the captured `OnEvent` exactly as WoW would, and read back what the addon wrote — which
exercises the actual event-driven state machine (run open/close, kill-census dedup, the
talent snapshot, the loot stamp) end-to-end, host-side.

`db()` returns the SavedVariables as a pure-Python nested dict — byte-for-byte the shape
`app.character_savedvars.parse_file` produces — so a spec can feed it straight into the
real ingest parsers (`dungeons_from_chars`, `ingest_talents.to_rows`, …) and assert on
DB rows, testing addon-logic + ingest in one pass.

Out of scope (operator-verified in-game, per ADR 0110): genuinely async/timing behaviour
the mock can't reproduce — `C_Timer` delays, the real SavedVariables flush, true client
event ordering. `FIRE` honours event registration (an unregistered event is a no-op, just
like the live client), so the addon's dynamic combat-log/roster (un)registration is itself
under test.
"""
from __future__ import annotations

from pathlib import Path

import lupa
from lupa import LuaRuntime

_ADDON = Path(__file__).resolve().parent.parent / "addons" / "CharacterTracker" / "CharacterTracker.lua"

# Mock WoW client. Defined in Lua so the addon's `:method()` / multi-return call sites work
# with no Python↔Lua marshalling. `MOCK` is the control surface; `MOCK_*` are test setters.
# `FIRE(event, ...)` dispatches through the addon's real OnEvent, but only if the addon has
# the event registered — so dynamic (un)registration (ADR 0108 combat-log/roster) is tested.
_PRELUDE = r"""
MOCK = {
    now = 1000,
    realm = "Whitemane",
    instance = nil,      -- nil = open world; else {id, name, type, difficulty}
    inRaid = false,
    groupNum = 0,
    units = {},          -- unit token -> {guid, name, class, level}
    clog = nil,          -- current combat-log event payload
    talentTabs = {},     -- { {id, name, spent, talents={ {name, rank, max, tier, col}, … }}, … }
    money = 0,
    -- Resting location (ADR 0097 / 0112). All nil by default so currentLocation() yields
    -- all-nil exactly as the pre-0112 harness did — existing session/dungeon specs (which
    -- never set a location) are unaffected.
    zone = nil,
    subzone = nil,
    x = nil,
    y = nil,
    mapid = nil,
}

-- ── test setters (called from Python) ──────────────────────────────────────
function MOCK_SET_TIME(t) MOCK.now = t end
function MOCK_ENTER(id, name, itype, diff)
    MOCK.instance = { id = id, name = name, type = itype or "party", difficulty = diff or "Normal" }
end
function MOCK_LEAVE() MOCK.instance = nil end
function MOCK_ADD_UNIT(unit, guid, name, class, level)
    MOCK.units[unit] = { guid = guid, name = name, class = class, level = level }
    if unit ~= "player" then MOCK.groupNum = MOCK.groupNum + 1 end
end
-- Mutate an existing unit's level in place (e.g. drop the player's UnitLevel to a stale
-- value between events, simulating the one-lower logout-teardown read — ADR 0080).
function MOCK_SET_LEVEL(unit, level)
    if not MOCK.units[unit] then MOCK.units[unit] = {} end
    MOCK.units[unit].level = level
end
-- The player's session XP state (ADR 0080). UnitXP/UnitXPMax read these; unset = 0, so the
-- dungeon-teardown stubs that rely on a 0 default keep working.
function MOCK_SET_XP(xp, xpmax)
    if not MOCK.units["player"] then MOCK.units["player"] = {} end
    MOCK.units["player"].xp = xp
    MOCK.units["player"].xpmax = xpmax
end
function MOCK_CLEAR_GROUP()
    local p = MOCK.units["player"]
    MOCK.units = {}; MOCK.groupNum = 0; MOCK.inRaid = false
    if p then MOCK.units["player"] = p end
end
function MOCK_SET_RAID(b) MOCK.inRaid = b and true or false end
function MOCK_KILL(guid, name)
    MOCK.clog = { subevent = "UNIT_DIED", destGUID = guid, destName = name, ts = MOCK.now }
end
function MOCK_ADD_TALENT_TAB(name, spent, id)
    MOCK.talentTabs[#MOCK.talentTabs + 1] = { id = id, name = name, spent = spent or 0, talents = {} }
end
function MOCK_ADD_TALENT(tabIdx, name, rank, max, tier, col)
    local tab = MOCK.talentTabs[tabIdx]
    tab.talents[#tab.talents + 1] = { name = name, rank = rank, max = max, tier = tier, col = col }
end
function MOCK_CLEAR_TALENTS() MOCK.talentTabs = {} end
-- Set the player's resting location (ADR 0097 / 0112). Pass nil x/y/mapid to model an
-- in-instance ding (zone/subzone readable, coords nil — gotcha 2).
function MOCK_SET_LOCATION(zone, sub, x, y, mapid)
    MOCK.zone = zone; MOCK.subzone = sub
    MOCK.x = x; MOCK.y = y; MOCK.mapid = mapid
end

-- ── mocked WoW API the addon reads ─────────────────────────────────────────
function time() return MOCK.now end
function GetTime() return MOCK.now end
function GetRealmName() return MOCK.realm end

function IsInInstance()
    if MOCK.instance then return true, MOCK.instance.type end
    return false, "none"
end
function GetInstanceInfo()
    local i = MOCK.instance or {}
    -- name, instanceType, difficultyID, difficultyName, maxPlayers, dynDiff, isDynamic, instanceID
    return i.name, i.type, 1, i.difficulty, 5, 0, false, i.id
end
function IsInRaid() return MOCK.inRaid end
function GetNumGroupMembers() return MOCK.groupNum end

function UnitGUID(u) local x = MOCK.units[u]; return x and x.guid or nil end
function UnitName(u) local x = MOCK.units[u]; return x and x.name or nil end
function UnitClass(u) local x = MOCK.units[u]; return nil, (x and x.class or nil) end  -- (localized, TOKEN)
function UnitLevel(u) local x = MOCK.units[u]; return x and x.level or nil end
function UnitFactionGroup(u) return "Alliance" end

function CombatLogGetCurrentEventInfo()
    local c = MOCK.clog
    if not c then return end
    -- ts, subevent, hideCaster, srcGUID, srcName, srcFlags, srcRaidFlags, destGUID, destName, …
    return c.ts, c.subevent, false, "src", "Src", 0, 0, c.destGUID, c.destName, 0, 0
end

function GetNumTalentTabs() return #MOCK.talentTabs end
function GetTalentTabInfo(t)
    local tab = MOCK.talentTabs[t]; if not tab then return end
    -- WoW Classic Era (Anniversary, 4.4.0+ API) authoritative return order:
    --   id, name, description, icon, pointsSpent, background, previewPointsSpent, isUnlocked
    -- `id` defaults to the tab index when a test doesn't set it, but specs deliberately
    -- set id ≠ name to expose addons that grab the wrong return slot.
    local id = tab.id or t
    return id, tab.name, "", "icon", tab.spent or 0, "bg", 0, true
end
function GetNumTalents(t)
    local tab = MOCK.talentTabs[t]; return tab and #tab.talents or 0
end
function GetTalentInfo(t, i)
    local tab = MOCK.talentTabs[t]; if not tab then return end
    local tal = tab.talents[i]; if not tal then return end
    return tal.name, "icon", tal.tier, tal.col, tal.rank, tal.max
end

-- harmless stubs so teardown paths (PLAYER_LOGOUT → appendMoney/appendSession) don't error
function GetMoney() return MOCK.money end
-- Session XP reads (ADR 0080): driven off the player unit's mock state when a test sets it,
-- defaulting to 0 when unset so existing dungeon/teardown specs (which never set XP) keep the
-- old behaviour the addon's zero-read guard expects.
function UnitXP(u)
    local p = MOCK.units[u or "player"]
    return (p and p.xp) or 0
end
function UnitXPMax(u)
    local p = MOCK.units[u or "player"]
    return (p and p.xpmax) or 0
end
function GetMaxPlayerLevel() return 60 end
function RequestTimePlayed() end

-- Location API the addon's currentLocation() reads (ADR 0097 / 0112). All return the MOCK
-- fields, which default to nil — so currentLocation() yields all-nil with no location set,
-- preserving the pre-0112 default behaviour for existing session/dungeon specs.
function GetRealZoneText() return MOCK.zone end
function GetSubZoneText() return MOCK.subzone end
C_Map = {
    GetBestMapForUnit = function(unit) return MOCK.mapid end,
    GetPlayerMapPosition = function(mapid, unit)
        -- Return nil (no position object) when coords are unset, so currentLocation()
        -- yields nil coords — the in-instance / teardown case.
        if MOCK.x == nil or MOCK.y == nil then return nil end
        local x, y = MOCK.x, MOCK.y
        return { GetXY = function(self) return x, y end }
    end,
}

-- frame: capture RegisterEvent / SetScript so FIRE can mimic the client's dispatch
_MOCK_FRAME = nil
function CreateFrame(kind)
    _MOCK_FRAME = {
        _events = {},
        _onevent = nil,
        RegisterEvent   = function(self, e) self._events[e] = true end,
        UnregisterEvent = function(self, e) self._events[e] = nil end,
        SetScript       = function(self, which, fn) if which == "OnEvent" then self._onevent = fn end end,
        IsEventRegistered = function(self, e) return self._events[e] == true end,
    }
    return _MOCK_FRAME
end
C_Timer = {
    After = function(sec, fn) end,                       -- async → out of scope (ADR 0110)
    NewTicker = function(sec, fn) return { Cancel = function() end } end,
}

-- dispatch an event through the addon's OnEvent, but only if registered (like the client)
function FIRE(event, ...)
    local f = _MOCK_FRAME
    if f and f._onevent and f._events[event] then f._onevent(f, event, ...) end
end
function IS_REGISTERED(event)
    local f = _MOCK_FRAME
    return f ~= nil and f._events[event] == true
end
"""


def _to_py(obj):
    """Recursively convert a Lua value to a pure-Python structure. Lua tables become
    dicts keyed by their Lua keys (a sequence reads back as {1:…, 2:…}, exactly as
    `app.character_savedvars.parse_file` yields), so the result drops straight into the
    real ingest parsers."""
    if lupa.lua_type(obj) == "table":
        return {k: _to_py(v) for k, v in obj.items()}
    return obj


class Addon:
    """A booted CharacterTracker instance over a mock WoW client. Set state with the
    `mock_*` helpers, `fire()` events, and read `db()`."""

    def __init__(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(_PRELUDE)
        self.lua.execute(_ADDON.read_text())
        self.g = self.lua.globals()

    # state setters ---------------------------------------------------------
    def set_time(self, t: int) -> None:
        self.g.MOCK_SET_TIME(t)

    def enter_instance(self, instance_id: int, name: str = "Wailing Caverns",
                       itype: str = "party", difficulty: str = "Normal") -> None:
        self.g.MOCK_ENTER(instance_id, name, itype, difficulty)

    def leave_instance(self) -> None:
        self.g.MOCK_LEAVE()

    def add_unit(self, unit: str, guid: str, name: str, cls: str, level: int) -> None:
        self.g.MOCK_ADD_UNIT(unit, guid, name, cls, level)

    def clear_group(self) -> None:
        self.g.MOCK_CLEAR_GROUP()

    def set_raid(self, is_raid: bool) -> None:
        self.g.MOCK_SET_RAID(is_raid)

    def add_talent_tab(self, name: str, spent: int, tab_id: int | None = None) -> None:
        """Register a mock talent tab. `tab_id` mirrors the real client's tab *id*
        (e.g. Assassination=182), which `GetTalentTabInfo` returns SEPARATELY from the
        display `name` — set it distinct from `name` to expose a wrong-slot read."""
        self.g.MOCK_ADD_TALENT_TAB(name, spent, tab_id)

    def add_talent(self, tab_index: int, name: str, rank: int, max_rank: int,
                   tier: int, col: int) -> None:
        self.g.MOCK_ADD_TALENT(tab_index, name, rank, max_rank, tier, col)

    def clear_talents(self) -> None:
        self.g.MOCK_CLEAR_TALENTS()

    def set_level(self, level: int, unit: str = "player") -> None:
        """Mutate a unit's `UnitLevel` in place between events — e.g. drop the player to a
        stale one-lower value to simulate the logout-teardown read (ADR 0080)."""
        self.g.MOCK_SET_LEVEL(unit, level)   # Lua arg order is (unit, level)

    def set_xp(self, xp: int, xpmax: int) -> None:
        """Set the player's `UnitXP`/`UnitXPMax`. Drop both to 0 to simulate the
        logout/reload teardown zero-read (ADR 0080)."""
        self.g.MOCK_SET_XP(xp, xpmax)

    def set_location(self, zone: str | None, sub: str | None = None,
                     x: float | None = None, y: float | None = None,
                     mapid: int | None = None) -> None:
        """Set the player's resting location (ADR 0097 / 0112) the addon's
        `currentLocation()` reads. Leave x/y/mapid nil to model an in-instance ding —
        zone/subzone readable, coords nil (gotcha 2)."""
        self.g.MOCK_SET_LOCATION(zone, sub, x, y, mapid)

    # driving ----------------------------------------------------------------
    def fire(self, event: str, *args) -> None:
        self.g.FIRE(event, *args)

    def kill(self, guid: str, name: str) -> None:
        """Record one creature death: set the combat-log payload and fire the event."""
        self.g.MOCK_KILL(guid, name)
        self.fire("COMBAT_LOG_EVENT_UNFILTERED")

    def time_played(self, total_time: int) -> None:
        """Fire TIME_PLAYED_MSG(totalTime, levelTime) — the /played anchor (ADR 0080) that
        seeds `cachedPlayed` and appends a session sample. Until this fires `appendSession`
        no-ops, so it is the login/heartbeat anchor every session sample needs."""
        self.fire("TIME_PLAYED_MSG", total_time, 0)

    def logout(self) -> None:
        """Fire PLAYER_LOGOUT — the teardown anchor that appends the final session sample."""
        self.fire("PLAYER_LOGOUT")

    def level_up(self, new_level: int, hp_delta: int = 0, mana_delta: int = 0,
                 talent_pts: int = 0, str_delta: int = 0, agi_delta: int = 0,
                 sta_delta: int = 0, int_delta: int = 0, spi_delta: int = 0) -> None:
        """Fire PLAYER_LEVEL_UP with the **Classic Era arg order** (ADR 0112 gotcha 3):
        arg1=newLevel, arg2=hpDelta, arg3=manaDelta, arg4=talentPts, arg5=strDelta,
        arg6=agiDelta, arg7=staDelta, arg8=intDelta, arg9=spiDelta. Note talentPts
        PRECEDES the five stat deltas — a wrong-slot read is the gotcha this exposes."""
        self.fire("PLAYER_LEVEL_UP", new_level, hp_delta, mana_delta, talent_pts,
                  str_delta, agi_delta, sta_delta, int_delta, spi_delta)

    def is_registered(self, event: str) -> bool:
        return bool(self.g.IS_REGISTERED(event))

    # reading ----------------------------------------------------------------
    def db(self) -> dict:
        """The whole `CharacterTrackerDB` as a Python dict (parse_file-shaped). Returns
        `{}` if the addon hasn't created it yet (no capture has called `entry()`)."""
        d = self.g.CharacterTrackerDB
        return _to_py(d) if lupa.lua_type(d) == "table" else {}

    def char(self, realm: str = "Whitemane", name: str = "Bob") -> dict:
        """The one character's sub-table (the `{realm,name,…,dungeons,talents}` dict)."""
        return self.db().get("chars", {}).get(f"{realm}.{name}", {})

    def session(self, realm: str = "Whitemane", name: str = "Bob") -> list[dict]:
        """The character's `["session"]` array as a Python list (parse_file yields it as a
        1-indexed dict {1:…, 2:…}; flatten to a list in key order). Empty if none yet."""
        raw = self.char(realm, name).get("session")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def levelups(self, realm: str = "Whitemane", name: str = "Bob") -> list[dict]:
        """The character's `["levelups"]` array as a Python list (parse_file yields it as a
        1-indexed dict {1:…, 2:…}; flatten to a list in key order). Empty if none yet.
        Mirrors `session()` (ADR 0112)."""
        raw = self.char(realm, name).get("levelups")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]


def load_addon(player_guid: str = "Player-4395-0000A", player_name: str = "Bob",
               player_class: str = "DRUID", player_level: int = 21,
               realm: str = "Whitemane") -> Addon:
    """Boot the addon with a player unit already present (the minimum every capture path
    needs: `entry()` reads realm/name/class to key the SavedVariables row)."""
    a = Addon()
    a.add_unit("player", player_guid, player_name, player_class, player_level)
    return a
