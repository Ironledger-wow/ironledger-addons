"""Host-side test harness for the Ironledger_Capture Lua addon (ADR 0110).

The TDD agents and coverage gate are Python/pytest-bound (ADRs 0089/0090/0105/0063),
but the addon (`addons/Ironledger_Capture/Ironledger_Capture.lua`) is the project's data-
capture frontier and shipped untested beyond a syntax check + an in-game pass. ADR 0110
closes that: this module boots the **real, unmodified** addon inside an embedded Lua
(`lupa`'s LuaJIT 2.1, pinned by name: ADR 0335) under a **mock WoW API**, then lets
a pytest drive the addon's event handlers and assert on the emitted `Ironledger_CaptureDB`.

The key move (ADR 0110): we don't extract or expose the addon's `local` functions. The
addon's real public surface is its event dispatch (`frame:SetScript("OnEvent", …)`) and
its output (the `Ironledger_CaptureDB` global). So we mock the client, fire events through
the captured `OnEvent` exactly as WoW would, and read back what the addon wrote — which
exercises the actual event-driven state machine (run open/close, kill-census dedup, the
talent snapshot, the loot stamp) end-to-end, host-side.

`db()` returns the SavedVariables as a pure-Python nested dict — byte-for-byte the shape
`ironledger.character_savedvars.parse_file` produces — so a spec can feed it straight into the
real ingest parsers (`dungeons_from_chars`, `ingest_talents.to_rows`, …) and assert on
DB rows, testing addon-logic + ingest in one pass.

Out of scope (operator-verified in-game, per ADR 0110): genuinely async/timing behaviour
the mock can't reproduce — `C_Timer` delays, the real SavedVariables flush, true client
event ordering. `FIRE` honours event registration (an unregistered event is a no-op, just
like the live client), so the addon's dynamic combat-log/roster (un)registration is itself
under test.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

# ADR 0335: the client's Lua, named. lupa's package-level `LuaRuntime` is "the newest Lua
# available" (5.5 today, climbing with each release); LuaJIT 2.1 is the build whose compile
# limits, `xpcall` argument forwarding and `bit` library match the game client. Every other
# module under tests/ takes `LuaRuntime`, `lua_type` and `LuaError` from here and never imports
# lupa itself (D4): lupa's objects do not cross implementations, so `lua_type` answers None
# for another runtime's table and a partial pin reads as "no data captured". No fallback: an
# environment without LuaJIT fails collection rather than booting a different Lua (D5).
from lupa import luajit21 as _lua

LuaRuntime = _lua.LuaRuntime
lua_type = _lua.lua_type
LuaError = _lua.LuaError

from tests.suite_defaults import CLIENT as DEFAULT_CLIENT, REALM as DEFAULT_REALM, REALM_ID as DEFAULT_REALM_ID

_ADDON = Path(__file__).resolve().parent.parent / "addons" / "Ironledger_Capture" / "Ironledger_Capture.lua"
_TOC = _ADDON.parent / "Ironledger_Capture.toc"


def addon_dir() -> Path:
    """Ironledger_Capture's own folder, where its toc and core file live. Never the first toc
    entry's folder: the toc lists the embedded library first (ADR 0381), under Libs."""
    return _ADDON.parent


def toc_entry_path(addon_folder: Path, entry: str) -> Path:
    """The path a `.toc` file-list entry names inside `addon_folder`. An entry may use
    backslash separators (`Libs\\LibStub\\LibStub.lua`, ADR 0381); they become path segments,
    walked through the Libs symlink (never `.resolve()`d)."""
    return addon_folder.joinpath(*entry.split("\\"))


# The toc entries a build generates and git ignores (absent on a fresh clone), by addon folder:
# Ironledger_Walk's walk list (ADR 0382) and Ironledger_Capture's currency catalog (ADR 0396).
GENERATED_TOC_ENTRIES = {
    "Ironledger_Walk": "HostSteps.lua",
    "Ironledger_Capture": "CurrencyCatalog.lua",
    "Ironledger_Professions": "RouteData.lua",   # ADR 0639: generated from the database, gitignored
}


def addon_files_from_toc() -> list[Path]:
    """The Ironledger_Capture `.lua` files the toc lists, in toc order (ADR 0336 D10), as paths.
    Comment (`#`) and blank lines are skipped, and so is `CurrencyCatalog.lua` (the harness
    stages that global itself through `currency_catalog=`)."""
    out = []
    for line in _TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".lua"):
            continue
        if line == GENERATED_TOC_ENTRIES["Ironledger_Capture"]:
            continue   # ADR 0396: `currency_catalog=` stages the global
        out.append(toc_entry_path(_ADDON.parent, line))
    return out


_toc_addon_files = addon_files_from_toc

_CAPTUREWALK_DIR = Path(__file__).resolve().parent.parent / "addons" / "Ironledger_Walk"
_CAPTUREWALK_TOC = _CAPTUREWALK_DIR / "Ironledger_Walk.toc"


def capture_walk_files_from_toc() -> list[Path]:
    """The Ironledger_Walk `.lua` files its toc lists, in toc order (ADR 0377), as paths.
    `HostSteps.lua` (ADR 0382) is skipped: it is generated from the operator's database and
    gitignored (absent on a fresh clone). A missing toc is NOT papered over:
    reading it raises, so a spec booting `capture_walk=True` before the addon exists reds
    on the missing file."""
    out = []
    for line in _CAPTUREWALK_TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".lua"):
            continue
        if line == GENERATED_TOC_ENTRIES["Ironledger_Walk"]:
            continue
        out.append(toc_entry_path(_CAPTUREWALK_DIR, line))
    return out

_LOADOUTS_DIR = Path(__file__).resolve().parent.parent / "addons" / "Ironledger_Loadouts"
_LOADOUTS_TOC = _LOADOUTS_DIR / "Ironledger_Loadouts.toc"


def loadouts_files_from_toc() -> list[Path]:
    """The Ironledger_Loadouts `.lua` files its toc lists, in toc order (ADR 0417), as paths. A missing
    toc is NOT papered over (same posture as `capture_walk_files_from_toc`): reading it
    raises, so a spec booting `loadouts=True` reds on the missing addon."""
    out = []
    for line in _LOADOUTS_TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".lua"):
            continue
        out.append(toc_entry_path(_LOADOUTS_DIR, line))
    return out


_PROBEKIT_DIR = Path(__file__).resolve().parent.parent / "addons" / "Ironledger_ProbeKit"
_PROBEKIT_TOC = _PROBEKIT_DIR / "Ironledger_ProbeKit.toc"


def probekit_files_from_toc() -> list[Path]:
    """The Ironledger_ProbeKit `.lua` files its toc lists, in toc order (ADR 0710), as paths. A missing toc
    is NOT papered over (same posture as `loadouts_files_from_toc`): reading it raises."""
    out = []
    for line in _PROBEKIT_TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".lua"):
            continue
        out.append(toc_entry_path(_PROBEKIT_DIR, line))
    return out


_MARKETSCANNER_DIR = Path(__file__).resolve().parent.parent / "addons" / "Ironledger_Market"
_PROFESSIONROUTE_DIR = Path(__file__).resolve().parent.parent / "addons" / "Ironledger_Professions"
_PROFESSIONROUTE_TOC = _PROFESSIONROUTE_DIR / "Ironledger_Professions.toc"


def profession_route_files_from_toc() -> list[Path]:
    """The Ironledger_Professions `.lua` files its toc lists, in toc order (ADR 0639 H1), as paths.
    `RouteData.lua` is skipped: it is generated from the database and gitignored (absent on a
    fresh clone), so a boot stages it through `route_data=` / `load_route_data`. A missing toc
    is NOT papered over (same posture as `capture_walk_files_from_toc`): reading it raises, so a
    spec booting `profession_route=True` reds on the missing addon."""
    out = []
    for line in _PROFESSIONROUTE_TOC.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not line.endswith(".lua"):
            continue
        if line == GENERATED_TOC_ENTRIES["Ironledger_Professions"]:
            continue
        out.append(toc_entry_path(_PROFESSIONROUTE_DIR, line))
    return out


def market_scanner_foundation_file() -> Path:
    """`Ironledger_Market.lua`, the foundation alone (ADR 0639 H1: Ironledger_Professions reads only its
    API, so the AuctionFlipper feature module is not booted beside it)."""
    return _MARKETSCANNER_DIR / "Ironledger_Market.lua"


# Single source of truth for the addon schema version. The addon's `SCHEMA_VERSION`
# (bumped once per new facet) is the ONLY place this number lives; specs derive the
# expected `Ironledger_CaptureDB["v"]` from it here, so a schema bump touches exactly one
# line (the addon Lua) and never drags the facet specs' version pins along with it.
# (Mirrors how the docs registry derives layer members / gap tables / counts rather than
# hand-typing them.) Parsed from source, not imported, since the addon is Lua.
SCHEMA_VERSION = int(re.search(r"SCHEMA_VERSION\s*=\s*(\d+)", _ADDON.read_text()).group(1))

# ── client profiles (ADR 0321 D6/D7) ────────────────────────────────────────────
_CLIENT_PROFILES_DIR = Path(__file__).resolve().parent / "client_profiles"

_PROFILE_REQUIRED_SCALARS = ("measured", "project_id", "build", "max_level", "faction")


def load_client_profile(name: str) -> dict:
    """Load a named client profile (`tests/client_profiles/<name>.json`) — the data a
    `Addon(client=...)` boot models a WoW client build from (ADR 0321 D6/D7): project
    id, the `GetBuildInfo()` tuple, max level, default faction, and the set of API
    namespaces/functions that client build defines (`api`).

    `FileNotFoundError` for an unknown name (no silent "start as a copy of Era"
    placeholder — D7 is explicit that a placeholder profile is a test that passes for
    the wrong reason). `ValueError` when a required scalar key
    (measured/project_id/build/max_level/faction) is missing. A missing `"api"` key
    means `[]` (a client build asserting no togglable namespace/function at all),
    never an error — every OTHER key is required, only `api` defaults."""
    path = _CLIENT_PROFILES_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"no client profile named {name!r} at {path}")
    profile = json.loads(path.read_text())
    for key in _PROFILE_REQUIRED_SCALARS:
        if key not in profile:
            raise ValueError(f"client profile {name!r} is missing required key {key!r}")
    profile.setdefault("api", [])
    # ADR 0331 D5: the events this client build declares "restricted" (accepted but
    # blocked, the forbidden-action popup) or "unknown" (RegisterEvent itself raises).
    # Both default to `[]` so every pre-0331 profile is byte-for-byte unaffected.
    profile.setdefault("restricted_events", [])
    profile.setdefault("unknown_events", [])
    # ADR 0333 D1/D2/D6/D7: the modern container-numbering surface a profile measures —
    # the client's own `Enum.BagIndex` name->number table and `NUM_TOTAL_EQUIPPED_BAG_
    # SLOTS`. Both default so every pre-0333 profile (and a profile that never measured
    # this, i.e. every classic_era* fixture pre-dating this ADR) is byte-for-byte
    # unaffected: `{}` means "no entries" (Enum.BagIndex still exists as a table, per
    # D6 — only its entries vary), `None` means "this client never publishes the
    # constant at all" (Era's own measured value).
    profile.setdefault("enum_bag_index", {})
    profile.setdefault("num_total_equipped_bag_slots", None)
    # ADR 0334 harness additions 2/3: the Edit Mode preset-name roster
    # (`EditModePresetLayoutManager:GetCopyOfPresetLayouts()`) and the client's own
    # `Enum.EditModeSystem` reverse-lookup table (D5's system-name resolution). Both
    # default so every pre-0334 profile is byte-for-byte unaffected: `[]` means "no
    # presets" (a client build with no preset manager reachable), `{}` means "no
    # system names known" (`Enum.EditModeSystem` still exists as a table, mirroring
    # D6's `Enum.BagIndex` rule -- only its entries vary).
    profile.setdefault("edit_mode_presets", [])
    profile.setdefault("enum_edit_mode_system", {})
    return profile

# Mock WoW client. Defined in Lua so the addon's `:method()` / multi-return call sites work
# with no Python↔Lua marshalling. `MOCK` is the control surface; `MOCK_*` are test setters.
# `FIRE(event, ...)` dispatches through the addon's real OnEvent, but only if the addon has
# the event registered — so dynamic (un)registration (ADR 0108 combat-log/roster) is tested.
_PRELUDE = r"""
-- The real client always exposes this global table for an addon to register a slash
-- command handler into (`SLASH_<KEY>1 = "/cmd"` + `SlashCmdList.<KEY> = fn`), typically
-- as a top-level (file-load-time) statement -- so it must exist BEFORE any addon loads,
-- not just be injectable afterward like a feature-specific mock. Generic WoW API, not
-- specific to any one addon (Ironledger_Capture registers no slash command and is
-- unaffected; ADR 0291's AuctionFlipper is the first addon this harness boots that
-- does).
SlashCmdList = {}

MOCK = {
    now = 1000,
    realm = nil,            -- staged by Addon.__init__ (the suite default, ADR 0424 D1)
    -- Client-profile-driven state (ADR 0321 D6/D7): faction, max level, and the
    -- GetBuildInfo() tuple are now MODEL data (a named client profile), not hardcoded
    -- constants -- MOCK_SET_FACTION/MOCK_SET_MAX_LEVEL/MOCK_SET_BUILD_INFO below are
    -- called by `Addon.__init__` from the loaded profile, before the addon chunk runs.
    faction = "Alliance",   -- UnitFactionGroup("player") -- was a hardcoded constant
    maxLevel = 60,          -- GetMaxPlayerLevel() -- was a hardcoded constant
    buildInfo = nil,        -- {version, build, date, toc} or nil -- GetBuildInfo()
    instance = nil,      -- nil = open world; else {id, name, type, difficulty}
    inRaid = false,
    groupNum = 0,
    units = {},          -- unit token -> {guid, name, class, level}
    clog = nil,          -- current combat-log event payload
    talentTabs = {},     -- { {id, name, spent, talents={ {name, rank, max, tier, col}, … }}, … }
    money = 0,
    -- Spell learning + trainer spend (ADR 0113). All empty/nil by default, so existing
    -- specs (which never set them) are unaffected — purely additive.
    spells = {},           -- spellID -> {name, rank}  (legacy GetSpellInfo multi-return source)
    trainerServices = {},  -- trainer service index -> service name (GetTrainerServiceInfo)
    -- Resting location (ADR 0097 / 0112). All nil by default so currentLocation() yields
    -- all-nil exactly as the pre-0112 harness did — existing session/dungeon specs (which
    -- never set a location) are unaffected.
    zone = nil,
    subzone = nil,
    x = nil,
    y = nil,
    mapid = nil,
    -- Rested-XP pool + rest state (ADR 0133). `rested` defaults to nil so GetXPExhaustion()
    -- returns nil (exercising the addon's nil→0 coercion below the cap exactly as the live
    -- client does when the character is not rested); `resting` defaults to false so
    -- IsResting() is falsy → the addon writes 0; `reststate` defaults to nil so
    -- GetRestState() yields the "normal" stateID (2). These defaults keep every pre-0133
    -- session/dungeon/teardown spec (which never sets them) green — purely additive.
    rested = nil,      -- number or nil (nil = not rested)  → GetXPExhaustion()
    resting = false,   -- bool                              → IsResting()
    reststate = nil,   -- number (1 rested / 2 normal) or nil → GetRestState() stateID
    -- Quest completion (ADR 0096 / 0160). `completedQuests` is the lifetime completed-id
    -- ARRAY C_QuestLog.GetAllCompletedQuestIDs() returns (nil = nothing queried yet, so
    -- the addon's empty-set guard fires). `currentQuestID` + `questChoiceLink` feed the
    -- GetQuestReward reward-choice hook (the picked reward item). All nil/empty by default
    -- so a login() with no quest set models the empty read — existing specs never fire it.
    completedQuests = nil,   -- array of quest ids, or nil
    currentQuestID = nil,    -- GetQuestID() — the quest whose reward is being chosen
    questChoiceLink = {},    -- choiceIndex -> item link (GetQuestItemLink("choice", idx))
    -- Consumable-use ledger (ADR 0122). The bag model the at-login/BAG_UPDATE_DELAYED
    -- spellId→itemId cache is scanned from, the item→use-spell / item→name lookups that
    -- cache is keyed by, and (via MOCK.clog) the SPELL_CAST_SUCCESS payload a consumable
    -- use fires. All empty/nil by default so every pre-0122 spec (which never stocks a bag
    -- or fires a cast) is byte-for-byte unaffected — purely additive.
    bags = {},         -- bag(0..4) -> { size = N, slots = { [slot] = {itemID, stackCount, hyperlink} } }
    itemSpells = {},   -- itemID -> { id = spellID, name = spellName }  (GetItemSpell reverse lookup)
    itemNames = {},    -- itemID -> itemName                            (GetItemInfo first return)
    -- itemID -> item link (GetItemInfo 2nd return, ADR 0260). nil (unset) models an item
    -- link uncached at capture time (D2/R7) — extending GetItemInfo to a 2nd return is
    -- purely additive: every pre-0260 caller reads only the first return and is unaffected.
    itemLinks = {},
    -- Crafting reagent-consumption capture (ADR 0121). The open TradeSkill (Profession)
    -- or Craft (legacy Enchanting) frame the UNIT_SPELLCAST_SUCCEEDED craft handler reads
    -- its SELECTED recipe from at cast time. BOTH default to nil (closed), so every pre-0121
    -- spec — none of which opens a craft frame — is byte-for-byte unaffected: all the
    -- Get{TradeSkill,Craft}* getters below return nil while their frame is closed, exactly
    -- as the live client does with no frame open. The addon's own recipe-list capture (ADR
    -- 0038, snapshotLegacyTradeSkill/snapshotLegacyCraft) stays a no-op because its guards
    -- (GetNumTradeSkills / GetNumTradeSkills / GetNumCrafts / GetCraftInfo) are LEFT
    -- UNDEFINED here — we mock only the SELECTION + PRODUCT + REAGENT reads the craft
    -- event needs, not the recipe enumeration.
    -- Shape: { profession=, selection=i, recipes = { [i] = {
    --            productLink=, productQty=, reagents = { {link=, req=}, … } } } }
    tradeskill = nil,  -- TradeSkill (Profession) frame model (primary path)
    craft = nil,       -- Craft frame model (Classic Enchanting fallback path)
    -- Skill-line model (ADR 0116). Ordered flat list mirroring the WoW skill window:
    -- localized HEADERS ("Professions" / "Secondary Skills") each followed by their skill
    -- rows. Empty by default so GetNumSkillLines() == 0 — the pre-0116 login-cascade no-op
    -- every existing spec relies on. Populated via MOCK_SET_SKILL; read via the skill-line
    -- getters below (GetNumSkillLines / GetSkillLineInfo / ExpandSkillHeader). Purely additive.
    skillLines = {},
    -- Known flight points (ADR 0127, flight-points half). The taxi-map node list the
    -- addon reads on TAXIMAP_OPENED via NumTaxiNodes()/TaxiNodeName(i)/TaxiNodeGetType(i).
    -- An ordered array of { name = <node name>, type = <"CURRENT"/"REACHABLE"/"NONE"> },
    -- representing the nodes visible for the character's CURRENT continent while the map is
    -- open. Empty by default so NumTaxiNodes() == 0 (the map-closed / no-op read) — every
    -- pre-0127 spec, none of which opens the taxi map, is byte-for-byte unaffected. The API
    -- only exposes the current continent's nodes per open (gotcha 1), which is exactly why
    -- the addon must ACCUMULATE by node NAME across opens rather than replace by index.
    taxiNodes = {},
    -- Received-mail item inflow (ADR 0129). The mailbox INBOX model the collect hooks
    -- (TakeInboxItem / AutoLootMailItem) read at collect time. An ordered array of mails,
    -- each { sender = <str>, money = <copper>, items = { [attachIndex] = {itemId, name,
    -- qty, link} } }. Empty by default so GetInboxNumItems() == 0 (no mail) — every pre-0129
    -- spec, none of which opens the inbox, is byte-for-byte unaffected. Modelled faithfully
    -- to the reliability note (ADR 0129): the local inbox cache is NOT cleared by the collect
    -- call itself (the server acks later via MAIL_INBOX_UPDATE), so the base TakeInboxItem/
    -- AutoLootMailItem no-ops below leave `inbox` intact — the hook reads the attachment that
    -- is still present at hook time. A mail with an empty `items` table models a money-only
    -- mail (GetInboxItem returns nil → the addon appends NO row; gotcha 1).
    inbox = {},
    -- Client CVar backing store (ADR 0319 D15, harness addition 5). `cvars` holds the
    -- string values `GetCVar` reads (a real CVar's value is always a string, e.g. "0"/
    -- "1" — never a Lua boolean); `setCvarCalls` records every `SetCVar` call so a spec
    -- can assert an addon NEVER rewrites the operator's client settings. Empty by
    -- default (an unset CVar reads back nil, exactly as the live client's `GetCVar` does
    -- for a name it has never heard of), so every pre-0319 spec — none of which reads or
    -- sets a CVar — is byte-for-byte unaffected.
    cvars = {},
    setCvarCalls = {},
}

-- ── test setters (called from Python) ──────────────────────────────────────
function MOCK_SET_TIME(t) MOCK.now = t end
function MOCK_SET_MAPID(m) MOCK.mapid = m end
function MOCK_SET_MAP_SECRET(b) MOCK.mapSecret = b and true or false end
function MOCK_SET_REALM(r) MOCK.realm = r end
-- Client-profile setters (ADR 0321 D6). Literal passthrough (no validation/coercion) --
-- MOCK_SET_FACTION("Scourge") stores "Scourge" verbatim, exactly as a real (if unusual)
-- UnitFactionGroup return would.
function MOCK_SET_FACTION(f) MOCK.faction = f end
function MOCK_SET_MAX_LEVEL(n) MOCK.maxLevel = n end
-- GetBuildInfo()'s 4-tuple. LITERAL passthrough per field (no `or` default), so a spec
-- can stage a genuinely short return (e.g. `date`/`toc` left nil) to model an older/
-- partial client build -- trailing Lua nils are indistinguishable from a short return
-- when captured positionally, so this alone can model GetBuildInfo returning only 2
-- values.
function MOCK_SET_BUILD_INFO(version, build, date, toc)
    MOCK.buildInfo = { version = version, build = build, date = date, toc = toc }
end
-- Stage a CVar value BEFORE an addon loads (ADR 0319 D15, harness addition 5) -- models
-- the real client, where CVars are already resolved before any addon's file executes.
function MOCK_SET_CVAR(name, value) MOCK.cvars[name] = value end
function MOCK_ENTER(id, name, itype, diff)
    MOCK.instance = { id = id, name = name, type = itype or "party", difficulty = diff or "Normal" }
end
function MOCK_LEAVE() MOCK.instance = nil end
-- `race` (ADR 0339 harness addition 1) is a trailing 6th field, stored VERBATIM (no
-- folding/validation, exactly like `class`) and may be nil — every pre-0339 5-arg
-- caller leaves it unset, so `MOCK.units[unit].race` reads nil for them exactly as
-- it always has (there was no `race` field at all before this addition).
-- `surname` / `realm` (ADR 0342 harness addition 1) are two further trailing optional
-- fields, stored verbatim; nil for every pre-0342 caller. They model the 70009 name split
-- (UnitName's first value is the first name only) and the Era cross-realm shape.
-- `race_id` (ADR 0419 harness addition) is a trailing 10th field, the client's numeric race id
-- (UnitRace's 3rd return), nil for every pre-0419 caller.
-- `sex` (ADR 0369 harness addition 1) is a trailing 9th field, stored VERBATIM (the
-- client's own integer: 1 unknown, 2 male, 3 female) and nil for every pre-0369 caller.
-- `role` (ADR 0449 harness addition) is a trailing 11th field: the group-assigned role
-- `UnitGroupRolesAssigned` answers (stored verbatim, nil -> the stub answers "NONE"; the
-- sentinel "__error__" makes the stub raise).
function MOCK_ADD_UNIT(unit, guid, name, class, level, race, surname, realm, sex, race_id, role)
    MOCK.units[unit] = { guid = guid, name = name, class = class, level = level, race = race,
                         surname = surname, realm = realm, sex = sex, race_id = race_id,
                         role = role }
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
-- A creature death, modelled the way the REAL WoW Era combat log emits it. Two DISTINCT
-- subevents fire for a kill you get credit for, and the harness stages each separately:
--
--   * PARTY_KILL (attribution) — carries `srcGUID` (the KILLER: the player, a pet, or a
--     groupmate) AND `destGUID`/`destName` (the victim). This is the ONLY subevent that
--     carries a source, so it is where killer attribution (ADR 0119 world census source
--     filter, ADR 0143 mob-level context) MUST come from.
--   * UNIT_DIED (the death itself) — carries ONLY destination fields (`destGUID`/
--     `destName`). In real WoW `srcGUID`/`srcName` are ALWAYS nil on UNIT_DIED, so a
--     `srcGUID == player` test can NEVER be true on it in-game. The run-gated dungeon
--     census (ADR 0108) counts UNIT_DIED and (correctly) ignores the source.
--
-- MOCK_PARTY_KILL stages the attribution subevent (srcGUID defaults to the player GUID for
-- the common "I killed it" case; pass another unit's GUID for a bystander/groupmate kill,
-- or UnitGUID("pet") for a pet kill). MOCK_UNIT_DIED stages a bare death with NO source —
-- the faithful UNIT_DIED shape. `Addon.kill()` fires BOTH in sequence; `Addon.unit_died()`
-- fires ONLY the bare death (a kill the player got no credit for — no PARTY_KILL).
function MOCK_PARTY_KILL(guid, name, srcGUID, srcName)
    local sg = srcGUID
    if sg == nil then sg = UnitGUID("player") end
    MOCK.clog = { subevent = "PARTY_KILL", srcGUID = sg, srcName = srcName or "Killer",
                  destGUID = guid, destName = name, ts = MOCK.now }
end
function MOCK_UNIT_DIED(guid, name)
    -- Real Era UNIT_DIED carries NO source — srcGUID/srcName are nil.
    MOCK.clog = { subevent = "UNIT_DIED", srcGUID = nil, srcName = nil,
                  destGUID = guid, destName = name, ts = MOCK.now }
end
-- Register a player PET unit so UnitGUID("pet") resolves (ADR 0119 pet-kill source filter).
-- Unlike MOCK_ADD_UNIT this does NOT bump groupNum (a pet is not a group member), so adding a
-- pet leaves dungeon roster counts untouched.
function MOCK_SET_PET(guid, name)
    MOCK.units["pet"] = { guid = guid, name = name }
end
-- Set a DAMAGE combat-log payload (ADR 0114 self-damage ring). `subevent` is a damage
-- type (SWING_DAMAGE / SPELL_DAMAGE / RANGE_DAMAGE / ENVIRONMENTAL_DAMAGE); srcGUID/
-- srcName are the attacker (nil srcGUID + srcName="Environment" models the fall/drown/fire
-- case, ADR 0114 gotcha 4); destGUID is the unit hit (pass the player's GUID for a self
-- hit, anything else to model damage to OTHER units that must be discarded); spellId/
-- spellName populate the spell prefix for SPELL_DAMAGE/RANGE_DAMAGE only. CombatLog-
-- GetCurrentEventInfo below lays these out at the AUTHENTIC variadic positions per subevent.
function MOCK_DAMAGE(subevent, srcGUID, srcName, destGUID, spellId, spellName)
    MOCK.clog = { subevent = subevent, srcGUID = srcGUID, srcName = srcName,
                  destGUID = destGUID, spellId = spellId, spellName = spellName, ts = MOCK.now }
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
-- Rested-XP pool + rest-state setters (ADR 0133). ----------------------------
-- Set the player's rested pool / resting flag / rest stateID. Any arg left nil leaves
-- that field at its default (rested nil, resting false, reststate nil). Mirrors set_xp:
-- the appendSession sample reads these on the same cadence as xp/xpmax.
function MOCK_SET_RESTED(rested, resting, reststate)
    MOCK.rested = rested
    MOCK.resting = resting and true or false
    MOCK.reststate = reststate
end
-- Spell learning + trainer spend setters (ADR 0113). --------------------------
function MOCK_SET_MONEY(c) MOCK.money = c end
-- ADR 0336 (repair ledger): GetMoney can answer the secret sentinel; GetRepairAllCost answers
-- (cost, canRepair) with cost a number / nil / the sentinel / a string, or raises; the BASE
-- RepairAllItems records each call (so a spec proves the ledger hook is a post-hook); UnitGUID("npc")
-- is staged WITHOUT touching the group size (MOCK_ADD_UNIT counts non-player units as members).
MOCK.moneySecret = false
MOCK.repairCost = 0
MOCK.repairCan = false
MOCK.repairErr = false
MOCK.repairReads = 0
MOCK.repairCalls = 0
function MOCK_SET_MONEY_SECRET(f) MOCK.moneySecret = f and true or false end
function MOCK_SET_REPAIR_COST(cost, can, err)
    MOCK.repairCost = cost; MOCK.repairCan = can and true or false; MOCK.repairErr = err and true or false
end
function MOCK_SET_NPC_GUID(guid)
    if guid == nil then MOCK.units["npc"] = nil else MOCK.units["npc"] = { guid = guid } end
end
-- ADR 0366 (trades ledger): the trade window. The partner is the "NPC" unit (UPPERCASE key, as
-- measured: UnitGUID("NPC") is a Player- GUID from TRADE_SHOW to the last open row, nil before and
-- after); each side is {items = {slot -> {id, qty}}, copper = n, err = bool}. Our accessor answers
-- 8 returns (itemID the 8th), the partner's 7 (itemID the 7th). Slots 1-7 (7 = "will not be
-- traded"). The four accessors count their reads in MOCK.tradeReads.
MOCK.tradeSide = { player = { items = {}, copper = 0, err = false },
                   target = { items = {}, copper = 0, err = false } }
MOCK.tradeReads = 0
function MOCK_SET_TRADE_PARTNER(guid, name, surname, nameSecret)
    if guid == nil and name == nil and not nameSecret then MOCK.units["NPC"] = nil
    else MOCK.units["NPC"] = { guid = guid, name = name, surname = surname,
                               nameSecret = nameSecret and true or nil } end
end
function MOCK_SET_TRADE_SIDE(side, items, copper, err)
    MOCK.tradeSide[side] = { items = items or {}, copper = copper, err = err and true or false }
end
function GetTradePlayerItemInfo(i)
    MOCK.tradeReads = MOCK.tradeReads + 1
    local s = MOCK.tradeSide.player
    if s.err then error("GetTradePlayerItemInfo (mock trade error)", 0) end
    local it = s.items[i]
    if not it then return nil, nil, 0, 0, nil, false, false, nil end
    return "Item " .. tostring(it[1]), 134843, it[2], 1, nil, false, false, it[1]
end
function GetTradeTargetItemInfo(i)
    MOCK.tradeReads = MOCK.tradeReads + 1
    local s = MOCK.tradeSide.target
    if s.err then error("GetTradeTargetItemInfo (mock trade error)", 0) end
    local it = s.items[i]
    if not it then return nil, nil, 0, 0, nil, nil, nil end
    return "Item " .. tostring(it[1]), 133727, it[2], 0, true, nil, it[1]
end
function GetPlayerTradeMoney()
    MOCK.tradeReads = MOCK.tradeReads + 1
    local s = MOCK.tradeSide.player
    if s.err then error("GetPlayerTradeMoney (mock trade error)", 0) end
    return s.copper
end
function GetTargetTradeMoney()
    MOCK.tradeReads = MOCK.tradeReads + 1
    local s = MOCK.tradeSide.target
    if s.err then error("GetTargetTradeMoney (mock trade error)", 0) end
    return s.copper
end
-- Register a spell so legacy GetSpellInfo(id) resolves it (name, rank). C_Spell is left
-- undefined for spells so the addon's resolver falls through to the legacy multi-return.
function MOCK_SET_SPELL(id, name, rank)
    MOCK.spells[id] = { name = name, rank = rank }
end
-- Register a trainer service so GetTrainerServiceInfo(index) returns its name.
function MOCK_SET_TRAINER_SERVICE(index, name)
    MOCK.trainerServices[index] = name
end
-- ADR 0336 (trainer ledger): GetTrainerServiceCost(i) / GetTrainerServiceSkillLine(i) answer per
-- index (nil when unset; any value verbatim, incl. the secret sentinel); a flag makes both raise;
-- the BASE BuyTrainerService records each index it saw; the two accessors count their reads.
MOCK.trainerCost = {}
MOCK.trainerLine = {}
MOCK.trainerErr = false
MOCK.trainerReads = 0
MOCK.trainerBuyCalls = {}
function MOCK_SET_TRAINER_COST(index, v) MOCK.trainerCost[index] = v end
function MOCK_SET_TRAINER_LINE(index, v) MOCK.trainerLine[index] = v end
function MOCK_SET_TRAINER_ERR(f) MOCK.trainerErr = f and true or false end
-- Quest completion setters (ADR 0096 / 0160). ---------------------------------
-- Set the lifetime completed-quest SET the login capture reads. Call with the ids as
-- varargs (built into the array C_QuestLog.GetAllCompletedQuestIDs() returns); call with
-- NO ids to model an empty/early read (the empty-set guard input).
function MOCK_SET_COMPLETED_QUESTS(...) MOCK.completedQuests = { ... } end
-- Stage a reward-choice: the quest GetQuestID() reports plus the link
-- GetQuestItemLink("choice", idx) resolves, for the GetQuestReward hook to stash.
function MOCK_SET_QUEST_CHOICE(qid, idx, link)
    MOCK.currentQuestID = qid
    if idx ~= nil then MOCK.questChoiceLink[idx] = link end
end

-- Consumable-use setters (ADR 0122). ------------------------------------------
-- Stock one bag slot with an item; the spellId→itemId cache is built by scanning bags via
-- C_Container.GetContainerNumSlots + GetContainerItemInfo (the SAME seam captureBags uses).
function MOCK_SET_BAG_ITEM(bag, slot, itemID, stackCount, hyperlink, quality, noValue)
    if not MOCK.bags[bag] then MOCK.bags[bag] = { size = 0, slots = {} } end
    local b = MOCK.bags[bag]
    if slot > b.size then b.size = slot end
    -- ADR 0337 harness addition: `quality` / `hasNoValue` are the vendor ledger's junk inputs;
    -- both stay absent (nil) unless a spec passes them, so every existing bag spec is unchanged.
    b.slots[slot] = { itemID = itemID, stackCount = stackCount or 1, hyperlink = hyperlink,
                      quality = quality, hasNoValue = noValue }
end
function MOCK_CLEAR_BAG_ITEM(bag, slot)
    local b = MOCK.bags[bag]
    if b then b.slots[slot] = nil end
end
-- Register an item's use-spell so GetItemSpell(itemID) -> (spellName, spellID) — the
-- reverse lookup that distinguishes an item-use cast from a regular spell cast (a cache
-- miss). An item with no registered use-spell models a non-usable item.
function MOCK_SET_ITEM_SPELL(itemID, spellID, spellName)
    MOCK.itemSpells[itemID] = { id = spellID, name = spellName }
end
-- Register an item's display name so GetItemInfo(itemID) returns it (the itemName stamped
-- onto each ["consumables"] entry at cast time).
function MOCK_SET_ITEM_NAME(itemID, name) MOCK.itemNames[itemID] = name end
-- Stage a SPELL_CAST_SUCCESS combat-log payload (a completed cast). srcGUID is the caster;
-- spellId is laid out at the AUTHENTIC variadic slot 12 by CombatLogGetCurrentEventInfo.
function MOCK_CAST_SUCCESS(srcGUID, spellID, spellName)
    MOCK.clog = { subevent = "SPELL_CAST_SUCCESS", srcGUID = srcGUID, srcName = "Caster",
                  destGUID = srcGUID, destName = "Caster", spellId = spellID,
                  spellName = spellName, ts = MOCK.now }
end

-- Crafting-frame setters (ADR 0121). ------------------------------------------
-- Open a TradeSkill (Profession) frame: profession name + SELECTED recipe index.
-- selection may be nil to model an open-but-nothing-selected frame (the getter then
-- returns nil, which the craft handler treats as "no selection" → skip).
function MOCK_OPEN_TRADESKILL(profession, selection)
    MOCK.tradeskill = { profession = profession, selection = selection, recipes = {} }
end
function MOCK_CLOSE_TRADESKILL() MOCK.tradeskill = nil end
-- Register recipe `i`'s product: its item link + number made (the first GetTradeSkillNumMade
-- return / min). Reagents are added separately (in slot order) via MOCK_TRADESKILL_REAGENT.
function MOCK_TRADESKILL_RECIPE(i, productLink, productQty)
    MOCK.tradeskill.recipes[i] = { productLink = productLink, productQty = productQty, reagents = {} }
end
-- Append reagent slot to recipe `i`: item link + required count (reqCount). Order is the
-- slot order the addon iterates GetTradeSkillReagentInfo(i, j) over.
function MOCK_TRADESKILL_REAGENT(i, link, req)
    local r = MOCK.tradeskill.recipes[i].reagents
    r[#r + 1] = { link = link, req = req }
end
-- Parallel Craft (legacy Enchanting) frame setters.
function MOCK_OPEN_CRAFT(profession, selection)
    MOCK.craft = { profession = profession, selection = selection, recipes = {} }
end
function MOCK_CLOSE_CRAFT() MOCK.craft = nil end
-- `spellId`/`name` (ADR 0269 D4) are the recipe's OWN fields — the values
-- `GetCraftItemLink` below synthesizes its enchant link from at call time. `productLink`
-- is kept only as a legacy fallback for `GetCraftInfo`'s display-name read when no `name`
-- is given (pre-0269 fixtures pass `product_name` only); it is NEVER read by
-- `GetCraftItemLink` (D4: the mock must not be satisfiable from a product id).
function MOCK_CRAFT_RECIPE(i, productLink, productQty, spellId, name)
    MOCK.craft.recipes[i] = { productLink = productLink, productQty = productQty,
                              reagents = {}, spellId = spellId, name = name }
end
function MOCK_CRAFT_REAGENT(i, link, req)
    local r = MOCK.craft.recipes[i].reagents
    r[#r + 1] = { link = link, req = req }
end

-- Skill-line setters (ADR 0116). ---------------------------------------------
-- Upsert one skill row (keyed by name) under a localized header, creating the header on
-- first use. Call again with a higher rank to model a ding the SKILL_LINES_CHANGED diff
-- (the safety-net path) must detect. Order within a header is irrelevant to the addon
-- (snapshotSkills groups by the header it last walked past). MOCK_CLEAR_SKILLS resets.
function MOCK_SET_SKILL(header, name, rank, max)
    local hi = nil
    for i = 1, #MOCK.skillLines do
        local ln = MOCK.skillLines[i]
        if ln.isHeader and ln.name == header then hi = i; break end
    end
    if not hi then
        MOCK.skillLines[#MOCK.skillLines + 1] = { name = header, isHeader = true, isExpanded = true }
        hi = #MOCK.skillLines
    end
    for i = hi + 1, #MOCK.skillLines do
        local ln = MOCK.skillLines[i]
        if ln.isHeader then break end
        if ln.name == name then ln.rank = rank; ln.max = max; return end
    end
    table.insert(MOCK.skillLines, hi + 1,
        { name = name, isHeader = false, isExpanded = false, rank = rank, max = max })
end
function MOCK_CLEAR_SKILLS() MOCK.skillLines = {} end
-- Collapse a header (ADR 0169): flip an existing header's isExpanded to false so its child
-- rows are HIDDEN from GetNumSkillLines/GetSkillLineInfo (the faithful skill-window behavior
-- the live client exposes) until the addon's walk calls ExpandSkillHeader. Set the header's
-- lines with MOCK_SET_SKILL first, then collapse it. A no-op if the header doesn't exist.
function MOCK_COLLAPSE_HEADER(header)
    for i = 1, #MOCK.skillLines do
        local ln = MOCK.skillLines[i]
        if ln.isHeader and ln.name == header then ln.isExpanded = false; return end
    end
end

-- Flight-point / taxi-node setters (ADR 0127). --------------------------------
-- Replace the taxi-node list the map exposes on the NEXT TAXIMAP_OPENED. This models
-- ONE continent's node set (the API only shows the current continent per open), so a
-- spec drives cross-continent accumulation by calling this again with a DISJOINT set
-- before a second taximap_opened() — the addon must keep both, keyed by name. Passing
-- an empty list models the map-closed read (NumTaxiNodes() == 0), which must NOT clear
-- the accumulated set. MOCK_ADD_TAXI_NODE appends one node; MOCK_CLEAR_TAXI_NODES resets.
function MOCK_CLEAR_TAXI_NODES() MOCK.taxiNodes = {} end
function MOCK_ADD_TAXI_NODE(name, ntype, cost)
    MOCK.taxiNodes[#MOCK.taxiNodes + 1] = { name = name, type = ntype, cost = cost }
end
-- ADR 0336 (taxi ledger): the modern node list C_TaxiMap.GetAllTaxiNodes answers (an array of
-- { nodeID, name, slotIndex, state } whose ORDER is independent of the legacy slot order),
-- the calls the BASE TakeTaxiNode saw, the mapIDs the node list was asked with, a counter of
-- taxi accessor reads (the "inert means no reads" spec) and per-accessor raise switches.
MOCK.taxiModern = {}
MOCK.taxiTakeCalls = {}
MOCK.taxiMapArgs = {}
MOCK.taxiApiReads = 0
MOCK.taxiErr = {}
function MOCK_SET_TAXI_MODERN(entries) MOCK.taxiModern = entries or {} end
function MOCK_TAXI_ERR(name, flag) MOCK.taxiErr[name] = flag and true or nil end

-- Received-mail inbox setters (ADR 0129 items; ADR 0202 cash; ADR 0270 daysLeft/wasRead).
-- Build the inbox the collect hooks read. MOCK_ADD_INBOX_MAIL appends one mail (sender +
-- optional money, and optional subject/cod — ADR 0202's cash-receipt hook reads the whole
-- GetInboxHeaderInfo header, not bare money) and returns its 1-based inbox index;
-- MOCK_ADD_INBOX_ITEM appends one item attachment to that mail (in attachment-slot order).
-- A mail with no attachments models a money-only mail (0129 gotcha 1). subject/cod default
-- to nil so every pre-0202 caller (which passes neither) reads the same "Subject"/0 the
-- header mock returned before — purely backward-compatible. MOCK_CLEAR_INBOX resets.
--
-- daysLeft/wasRead (ADR 0270 D8): stored by LITERAL PASSTHROUGH, deliberately with NO `or`
-- fallback here — a genuine Lua nil must reach the addon's GetInboxHeaderInfo read unaltered
-- (ADR 0270 S1), or D4's "NULL days_left never resolves" path is untestable. The
-- backward-compatible DEFAULT (30 when a spec never stages daysLeft at all) is applied on the
-- PYTHON side, by key PRESENCE, before this call — never here (see Addon.set_inbox).
function MOCK_CLEAR_INBOX() MOCK.inbox = {} end
--
-- money/cod/wasReturned (ADR 0398 harness addition): the same literal passthrough. The
-- default (0 money, 0 COD when a spec stages neither) is applied Python-side by key presence,
-- so a spec can stage a genuine nil money or COD (an unreadable header field). wasReturned is
-- the header's 10th return; the key absent serves nil.
--
-- canReply (ADR 0429 harness addition): the header's 12th return, the same literal passthrough
-- (no `or`). The default (false, an auction house mail) is applied Python-side by key presence.
function MOCK_ADD_INBOX_MAIL(sender, money, subject, cod, daysLeft, wasRead, wasReturned, canReply)
    MOCK.inbox[#MOCK.inbox + 1] = { sender = sender, money = money,
                                    subject = subject, cod = cod,
                                    daysLeft = daysLeft, wasRead = wasRead,
                                    wasReturned = wasReturned, canReply = canReply, items = {} }
    return #MOCK.inbox
end
function MOCK_ADD_INBOX_ITEM(mailIndex, itemId, name, qty, link)
    local m = MOCK.inbox[mailIndex]
    m.items[#m.items + 1] = { itemId = itemId, name = name, qty = qty or 1, link = link }
end
-- ADR 0399 inbox-evolution primitives (the server's ack, modelled). An attachment the server
-- has handed over becomes a HOLE (`false`, never table.remove: the attachment slots do not
-- shift); GetInboxItem / GetInboxItemLink read a hole as nil and the header's itemCount skips
-- it. A removed MAIL shifts every later mail down one index (the client's inbox cache).
function MOCK_CLEAR_INBOX_ITEM(mailIndex, itemIndex)
    local m = MOCK.inbox[mailIndex]
    if m and m.items[itemIndex] then m.items[itemIndex] = false end
end
function MOCK_REMOVE_INBOX_MAIL(mailIndex) table.remove(MOCK.inbox, mailIndex) end
function MOCK_SET_INBOX_DAYS_LEFT(mailIndex, days)
    local m = MOCK.inbox[mailIndex]
    if m then m.daysLeft = days end
end
function MOCK_INBOX_ITEM_COUNT(m)
    local n = 0
    for _, it in pairs(m.items) do if it then n = n + 1 end end
    return n
end

-- ── mocked WoW API the addon reads ─────────────────────────────────────────
function time() return MOCK.now end
-- ADR 0351 R1/H2: `GetTime()` is the client's FRAME clock (a float), separate from time().
-- Until a spec calls MOCK_SET_GETTIME it reads MOCK.now (every pre-0351 spec unaffected);
-- afterwards it only moves when the spec advances it BETWEEN mocked calls, never inside one.
MOCK.gt = nil
function GetTime() if MOCK.gt ~= nil then return MOCK.gt end return MOCK.now end
function MOCK_SET_GETTIME(x) MOCK.gt = x end
function MOCK_ADVANCE_FRAME(dt) MOCK.gt = (MOCK.gt or MOCK.now) + dt end
-- AHDB stamps `entry.ts = GetServerTime()` (`MoLibAH.lua:728`); tied to the same
-- settable MOCK.now clock as time()/GetTime() above, so ADR 0291's D15 age math
-- (`GetServerTime() - ts`) is drivable by `Addon.set_time` with no new Python setter.
function GetServerTime() return MOCK.now end
function GetRealmName() return MOCK.realm end
-- ADR 0481 harness addition: the three other realm calls. Their defaults are WRONG on purpose
-- (a non-empty normalized name, a non-zero id, regional names off), so a spec proves the addons
-- ignore them and read the realm id from the player GUID alone. The measured 71037 answers
-- (`""`, `0`, `true`) are staged with `Addon.stage_realm_71037`.
MOCK.realmApi = { normalized = "WrongNormalizedRealm", id = 999999, regional = false }
function GetNormalizedRealmName() return MOCK.realmApi.normalized end
function GetRealmID() return MOCK.realmApi.id end
function RegionalUniqueNamesEnabled() return MOCK.realmApi.regional end
function MOCK_SET_REALM_ID_API(normalized, id, regional)
    MOCK.realmApi = { normalized = normalized, id = id, regional = regional }
end
-- Re-stage the player's GUID in place (nil -> UnitGUID("player") answers nil), leaving name,
-- class and level alone: a realm switch or an unavailable GUID between two events.
function MOCK_SET_PLAYER_GUID(guid)
    if not MOCK.units["player"] then MOCK.units["player"] = {} end
    MOCK.units["player"].guid = guid
end
-- GetCurrentRegion (ADR 0323 harness addition 5): measured 90 on the Forever beta --
-- an id, not a name. Unconditional (every client answers it), defaulting to the
-- measured value so a spec that never calls MOCK_SET_REGION models the common case.
MOCK.region = 90
function GetCurrentRegion() return MOCK.region end
function MOCK_SET_REGION(n) MOCK.region = n end

-- Client CVar read/write (ADR 0319 D15, harness addition 5). `GetCVar` was NOT
-- previously stubbed at all -- an addon calling it before this addition would hit an
-- undefined-global Lua error, not a clean nil read. `SetCVar` records every call (never
-- silently swallowed) so a spec can assert the exact ADR 0319 D15 property: an addon may
-- READ the operator's audio settings but must NEVER WRITE them.
function GetCVar(name) return MOCK.cvars[name] end
function SetCVar(name, value)
    MOCK.setCvarCalls[#MOCK.setCvarCalls + 1] = { name = name, value = value }
    MOCK.cvars[name] = value
end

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
-- ADR 0342 harness additions 2/3: UnitName returns the FIRST name only as value 1 (the
-- 70009 split) with the surname (or, cross-realm, the realm) as value 2; GetUnitName
-- returns the client's full name and records every call for the showRealm contract.
function UnitName(u)
    local x = MOCK.units[u]
    if not x then return nil end
    if x.nameSecret then return MOCK.SECRET_VALUE end
    return x.name, (x.surname or x.realm)
end
MOCK.getUnitNameCalls = {}
function GetUnitName(u, showRealm)
    MOCK.getUnitNameCalls[#MOCK.getUnitNameCalls + 1] = { unit = u, showRealm = showRealm }
    local x = MOCK.units[u]
    if not x then return nil end
    if x.nameSecret then return MOCK.SECRET_VALUE end   -- ADR 0366: a secret name
    if x.name == nil then return nil end
    local full = x.name .. (x.surname and (" " .. x.surname) or "")
    if showRealm and x.realm then full = full .. "-" .. x.realm end
    return full
end
function UnitClass(u) local x = MOCK.units[u]; return (x and x.localizedClass or nil), (x and x.class or nil), (x and x.classId or nil) end  -- (localized, TOKEN, classID); ADR 0394 adds the 3rd return
function UnitLevel(u) local x = MOCK.units[u]; if x and x.levelSecret then return MOCK.SECRET_VALUE end; return x and x.level or nil end
function UnitFactionGroup(u) return MOCK.faction end
-- `UnitRace` (ADR 0339 harness addition 2) -- a core unit accessor present on every
-- client (D1), so unlike the togglable `api`-profile namespaces it is UNCONDITIONAL
-- in `_PRELUDE`, beside its three neighbours above. Three returns, mirroring the real
-- `UnitRace(unit) -> localizedName, englishToken, raceID`; only the 2nd (the token) is
-- ever read by the addon -- until ADR 0419, which also reads the 3rd (`x.race_id`, nil
-- when unset). Note Lua truthiness: an empty-string race is TRUTHY, so
-- `x.race or nil` with `x.race == ""` evaluates to `""`, not nil -- an "answered
-- empty" race survives distinct from a "never answered" (nil) one.
-- ADR 0449 harness addition: the 2nd and 3rd returns can each answer the secret sentinel
-- independently (`MOCK_SET_UNIT_SECRET(unit, "race" | "raceId" | "role", on)`), as the client's
-- per-return secrecy allows. Unset flags leave the answer exactly as before.
function UnitRace(u)
    local x = MOCK.units[u]
    local tok = x and x.race or nil
    local rid = x and x.race_id or nil
    if x and x.raceSecret then tok = MOCK.SECRET_VALUE end
    if x and x.raceIdSecret then rid = MOCK.SECRET_VALUE end
    return nil, tok, rid
end
-- `UnitGroupRolesAssigned(unit) -> "TANK" | "HEALER" | "DAMAGER" | "NONE"` (ADR 0449 harness
-- addition): the staged `role`, "NONE" when none is staged, the secret sentinel when the unit's
-- role is flagged secret, and a raised error when the staged role is the sentinel "__error__".
function UnitGroupRolesAssigned(u)
    local x = MOCK.units[u]
    if x and x.roleSecret then return MOCK.SECRET_VALUE end
    if x and x.role == "__error__" then error("UnitGroupRolesAssigned: staged failure") end
    if x and x.role ~= nil then return x.role end
    return "NONE"
end
function MOCK_SET_UNIT_ROLE(unit, role)
    if not MOCK.units[unit] then MOCK.units[unit] = {} end
    MOCK.units[unit].role = role
end
function MOCK_SET_UNIT_RACE(unit, race, race_id)
    if not MOCK.units[unit] then MOCK.units[unit] = {} end
    MOCK.units[unit].race = race
    MOCK.units[unit].race_id = race_id
end
function MOCK_SET_UNIT_SECRET(unit, field, on)
    if not MOCK.units[unit] then MOCK.units[unit] = {} end
    local key = ({ race = "raceSecret", raceId = "raceIdSecret", role = "roleSecret" })[field]
    MOCK.units[unit][key] = on and true or nil
end
-- `UnitSex` (ADR 0369 harness addition 2) -- a core unit accessor present on every client.
-- `UnitSex(unit) -> 1 unknown | 2 male | 3 female`; nil here when the unit has none staged.
function UnitSex(u) local x = MOCK.units[u]; return (x and x.sex or nil) end

function CombatLogGetCurrentEventInfo()
    local c = MOCK.clog
    if not c then return end
    local sub = c.subevent
    -- Base params 1..11: ts, subevent, hideCaster, srcGUID, srcName, srcFlags, srcRaidFlags,
    -- destGUID, destName, destFlags, destRaidFlags. The variadic tail (12+) is subevent-
    -- specific in the real WoW combat log; reproduce it faithfully so the addon's real
    -- unpacking is under test.
    if sub == "UNIT_DIED" then
        -- The death itself (ADR 0108 dungeon census). In real WoW UNIT_DIED carries NO
        -- source — srcGUID/srcName are ALWAYS nil (MOCK_UNIT_DIED leaves them nil), so a
        -- `srcGUID == player` gate can never fire on it in-game. Killer attribution comes
        -- from PARTY_KILL (below), not here. No subevent-specific tail for UNIT_DIED.
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0
    elseif sub == "PARTY_KILL" then
        -- Killer attribution (ADRs 0119/0143): PARTY_KILL DOES carry srcGUID (the killer)
        -- plus destGUID/destName (the victim). Same 11 base params as UNIT_DIED, no
        -- subevent-specific tail.
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0
    elseif sub == "SPELL_DAMAGE" or sub == "RANGE_DAMAGE" or sub == "SPELL_PERIODIC_DAMAGE" then
        -- 12=spellId, 13=spellName, 14=spellSchool, 15=amount, …
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0,
               c.spellId, c.spellName, 1, 100
    elseif sub == "ENVIRONMENTAL_DAMAGE" then
        -- 12=environmentalType (e.g. "FALLING"), 13=amount, … (no spellId/spellName)
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0,
               "FALLING", 100
    elseif sub == "SWING_DAMAGE" then
        -- 12=amount (a melee swing carries NO spell prefix — slot 12 is the damage number)
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0, 100
    elseif sub == "SPELL_CAST_SUCCESS" then
        -- 12=spellId, 13=spellName, 14=spellSchool (ADR 0122): a completed cast. The
        -- consumable-use ledger reads slot 12 for the spellId of the item-use cast.
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0,
               c.spellId, c.spellName, 1
    else
        return c.ts, sub, false, c.srcGUID, c.srcName, 0, 0, c.destGUID, c.destName, 0, 0
    end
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
function GetMoney()
    if MOCK.moneySecret then return MOCK.SECRET_VALUE end
    return MOCK.money
end
-- ADR 0336 (repair ledger): togglable (Forever lists both; see _TOGGLABLE_API).
function GetRepairAllCost()
    MOCK.repairReads = MOCK.repairReads + 1
    if MOCK.repairErr then error("GetRepairAllCost (mock repair error)", 0) end
    return MOCK.repairCost, MOCK.repairCan
end
function RepairAllItems() MOCK.repairCalls = MOCK.repairCalls + 1 end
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
function GetMaxPlayerLevel() return MOCK.maxLevel end
-- Client identity (ADR 0321 D3/D6): WOW_PROJECT_ID is a plain global (undefined here --
-- `Addon.__init__` sets it from the loaded client profile, then nils it right back out
-- if the profile's `api` list omits "WOW_PROJECT_ID", modelling a client build that
-- exposes no project constant at all). GetBuildInfo() returns the profile's 4-tuple
-- staged via MOCK_SET_BUILD_INFO above; togglable the same way via "GetBuildInfo" in
-- the profile's `api` list.
-- A full build (toc present) also carries the real client's TRAILING returns after the
-- toc -- localizedVersion and buildType, both strings -- so `select(4, GetBuildInfo())`
-- yields more than one value here exactly as in game. Without them the mock hid a
-- multi-return bug: `tonumber(select(4, GetBuildInfo()))` passes the localized version
-- as tonumber's BASE argument and raises on the real client only.
function GetBuildInfo()
    if not MOCK.buildInfo then return nil end
    local b = MOCK.buildInfo
    if b.toc == nil then return b.version, b.build, b.date, b.toc end
    return b.version, b.build, b.date, b.toc, b.version, "Release x64"
end
function RequestTimePlayed() end

-- ADR 0347: C_AddOns.GetAddOnInterfaceVersion(name), the client's own answer for the
-- `## Interface:` an addon's toc declares. Records each name asked in
-- MOCK.addOnInterfaceCalls. DEFAULT mode FOLLOWS the staged GetBuildInfo toc live (what a
-- real client answers when the toc lists the client's own number), so every spec that never
-- stages an answer sees a match and stays warning-free. MOCK_SET_ADDON_INTERFACE_VERSION
-- switches to a literal staged answer (nil included). Deliberately NOT in _TOGGLABLE_API /
-- the profile api lists: the nil toggles are Addon.remove_addon_interface_api().
MOCK.addOnInterfaceCalls = {}
MOCK.addOnInterface = { staged = false, value = nil }
C_AddOns = {}
function C_AddOns.GetAddOnInterfaceVersion(name)
    MOCK.addOnInterfaceCalls[#MOCK.addOnInterfaceCalls + 1] = name
    if MOCK.addOnInterface.staged then return MOCK.addOnInterface.value end
    return MOCK.buildInfo and MOCK.buildInfo.toc or nil
end
function MOCK_SET_ADDON_INTERFACE_VERSION(v)
    MOCK.addOnInterface = { staged = true, value = v }
end

-- ADR 0427: C_AddOns.DoesAddOnExist(name) and C_AddOns.GetAddOnMetadata(name, field), the
-- client's own answers for whether an addon is installed and what its toc states. Backed by
-- MOCK.addOns = { [name] = { Version = "1.0.6", ... } } (a staged addon with no Version key
-- is installed but states none). Nothing staged: DoesAddOnExist false, GetAddOnMetadata nil.
-- Every call is recorded in order as { fn, name, field } in MOCK.addOnCalls. Additive: the
-- GetAddOnInterfaceVersion mock above is untouched.
MOCK.addOns = {}
MOCK.addOnCalls = {}
function C_AddOns.DoesAddOnExist(name)
    MOCK.addOnCalls[#MOCK.addOnCalls + 1] = { fn = "DoesAddOnExist", name = name }
    return MOCK.addOns[name] ~= nil
end
function C_AddOns.GetAddOnMetadata(name, field)
    MOCK.addOnCalls[#MOCK.addOnCalls + 1] = { fn = "GetAddOnMetadata", name = name, field = field }
    local meta = MOCK.addOns[name]
    if not meta then return nil end
    return meta[field]
end
function MOCK_SET_ADDON(name, meta)
    MOCK.addOns[name] = meta
end

-- Native chat-logging toggle (ADR 0193). The addon's PLAYER_LOGIN handler enables WoW's
-- native chat logger — the /chatlog API — with a guarded `if LoggingChat then LoggingChat(true)
-- end` (mirroring the sibling `if GuildRoster then GuildRoster() end`), so `WoWChatLog.txt` is
-- written live. UNLIKE every other facet this emits an API CALL, not a Ironledger_CaptureDB write,
-- so the mock RECORDS the toggle for a spec to read back rather than staging input: chatLogging
-- holds the last set-value (nil until called → off/untouched), chatLoggingCalls counts the
-- enabling calls. LoggingChat(enable): with an argument it SETS + counts; with NO argument it
-- RETURNS the current state (the real API's read mode). Purely additive — every pre-0193 spec,
-- none of which references LoggingChat, is byte-for-byte unaffected: the pre-0193 addon never
-- calls it, so defining the global changes nothing until the green-phase adds the guarded line.
MOCK.chatLogging = nil
MOCK.chatLoggingCalls = 0
function LoggingChat(enable)
    if enable ~= nil then
        MOCK.chatLogging = enable and true or false
        MOCK.chatLoggingCalls = MOCK.chatLoggingCalls + 1
    end
    return MOCK.chatLogging
end

-- Rested-XP pool + rest-state reads (ADR 0133). All read off MOCK like UnitXP/UnitXPMax.
-- GetXPExhaustion() returns nil when MOCK.rested is unset — exactly as the live API does
-- when the character is not rested — so the addon's `rested or 0` coercion is exercised by
-- simply NOT setting rested. IsResting() returns the bool. GetRestState() returns its first
-- value as the exhaustionStateID (default 2 = normal) plus a name + multiplier.
function GetXPExhaustion() return MOCK.rested end
-- The player's buffs (ADR 0588's probe): C_UnitAuras.GetBuffDataByIndex(unit, index[, filter])
-- answers the index-th AuraData of MOCK.buffs for "player", nil past the end or for another unit.
MOCK.buffs = {}
C_UnitAuras = C_UnitAuras or {}
C_UnitAuras.GetBuffDataByIndex = function(unit, index)
    if unit ~= "player" then return nil end
    return MOCK.buffs[index]
end
function MOCK_SET_BUFFS(list) MOCK.buffs = list or {} end
function IsResting() return MOCK.resting end
function GetRestState()
    local state = MOCK.reststate or 2
    -- exhaustionStateID, exhaustionStateName, exhaustionStateMultiplier (3rd is out of scope)
    return state, (state == 1 and "Rested" or "Normal"), 2
end

-- Spell + trainer API the spell-learn / trainer-spend facets read (ADR 0113). --
-- Legacy GetSpellInfo(id): the addon's resolver tries C_Spell.GetSpellInfo first, then
-- falls through to this legacy multi-return (name first, rank second). We deliberately
-- DO NOT define C_Spell.GetSpellInfo, so the resolver exercises the legacy fall-through.
function GetSpellInfo(id)
    local s = MOCK.spells[id]
    if not s then return nil end
    -- name, rank, icon, castTime, minRange, maxRange, spellId (legacy Classic order)
    return s.name, s.rank, "icon", 0, 0, 0, id
end
-- ADR 0260 ground truth (Era 1.15.9, verified in-game 2026-07-24): GetSpellInfo's OWN rank
-- return is ALWAYS nil live (e.g. `GetSpellInfo(5187)` -> `("Healing Touch", nil, …)`); the
-- rank TEXT ("Rank 3") comes from this SEPARATE call. Deliberately independent of
-- MOCK.spells[id].rank (which the legacy GetSpellInfo mock above still serves unchanged,
-- for the ADR 0113 spell-learn facet's own, separately-verified resolver contract) — keyed
-- by its own table so a spec can stage the two sources to DIFFERENT values.
MOCK.spellSubtext = {}
function GetSpellSubtext(id) return MOCK.spellSubtext[id] end
function MOCK_SET_SPELL_SUBTEXT(id, rank) MOCK.spellSubtext[id] = rank end

-- ── C_Spell / C_Item modern arms (ADR 0334 D3, harness addition 4) ───────────
-- ONE shared modern lookup surface for BOTH the spell-learn resolver and the
-- action-bar slot entry (D3: neither call site keeps its own inline copy). Modern is
-- preferred wherever it exists; Era measures BOTH arms present (dual-arm), Forever
-- measures ONLY the modern arm (`GetSpellInfo`/`GetSpellSubtext`/`GetItemInfo` all nil
-- there — see `_TOGGLABLE_API` below, which now gates the legacy globals too).
-- `C_Spell.GetSpellInfo(id)` answers a TABLE (`.name`/`.iconID`/`.spellID`), never a
-- multi-return, exactly like the real modern accessor; a cache miss returns nil.
MOCK.spellModern = {}          -- id -> { name = , iconID =  }
MOCK.spellSubtextModern = {}   -- id -> rank text, kept SEPARATE from the legacy table
                                -- above so a spec can stage the two arms to DIFFERENT
                                -- values and prove which one answered (D3).
MOCK.itemModern = {}           -- id -> { name = , link =  }
C_Spell = {
    GetSpellInfo = function(id)
        local s = MOCK.spellModern[id]
        if not s then return nil end
        return { name = s.name, iconID = s.iconID, spellID = id }
    end,
    GetSpellSubtext = function(id) return MOCK.spellSubtextModern[id] end,
}
function MOCK_SET_SPELL_MODERN(id, name, iconID) MOCK.spellModern[id] = { name = name, iconID = iconID } end
function MOCK_SET_SPELL_SUBTEXT_MODERN(id, rank) MOCK.spellSubtextModern[id] = rank end
-- `C_Item.GetItemInfo(id)` answers the SAME positional shape (name, link, ...) the
-- legacy global does, from a namespace, per D3 — only the first two are modelled
-- (nothing downstream of D3's `itemInfoByID` reads a third).
-- ADR 0323 harness addition 4: the FULL legacy positional shape (name, link, rarity,
-- level, minLevel, type, subType, stackCount, equipLoc, icon, sellPrice, classID,
-- subClassID), keyed by whatever `C_Item.GetItemInfo` was actually called with (an
-- item id OR a link string -- Ironledger_Market calls it by link). Checked FIRST so a
-- staged full row answers every slot a capture-side reader needs (D4's itemDB CSV:
-- sellPrice=11, stackCount=8, classID=12, subClassID=13, rarity=3, minLevel=5); an
-- uncached item (never staged here) falls through to the existing two-value
-- `itemModern` table, or nil -- rarity (slot 3) reads nil either way, matching the
-- real client's "not yet cached" answer.
MOCK.itemInfoFull = {}
C_Item = {
    GetItemInfo = function(id)
        local full = MOCK.itemInfoFull[id]
        if full then
            return full.name, full.link, full.rarity, full.level, full.minLevel,
                   full.itemType, full.subType, full.stackCount, full.equipLoc,
                   full.icon, full.sellPrice, full.classID, full.subClassID
        end
        local it = MOCK.itemModern[id]
        if not it then return nil end
        return it.name, it.link
    end,
}
function MOCK_SET_ITEM_INFO_MODERN(id, name, link) MOCK.itemModern[id] = { name = name, link = link } end
function MOCK_SET_ITEM_INFO_FULL(key, row) MOCK.itemInfoFull[key] = row end
-- ADR 0323 harness addition (itemDB never-downgrades coverage): make a previously
-- RESOLVED link answer uncached again (nil, every return) -- models a client cache
-- quirk/eviction, the only way to exercise "a CSV catalog entry is never downgraded"
-- even though the live accessor stops answering it.
function MOCK_CLEAR_ITEM_INFO_FULL(key) MOCK.itemInfoFull[key] = nil end

-- ── C_AuctionHouse replicate-mode surface (ADR 0323 harness addition 2) ──────────
-- Measured on the Forever beta (tests/client_profiles/measurements/
-- forever_beta_1.60.1.69913_ledger_pass.json `replicate`): `GetReplicateItemInfo`'s 18
-- positional returns, in the measured order; a refusal (the server throttle) produces
-- NO event of any kind, so this models only the REQUEST half as a call-recording
-- counter -- a spec drives the "was it answered" half itself by choosing whether to
-- `FIRE("REPLICATE_ITEM_LIST_UPDATE")` afterward. Absent on every `classic_era*`
-- profile (via `_TOGGLABLE_API` below, mirroring every other togglable namespace),
-- present on `forever.json`.
MOCK.replicateCalls = 0
MOCK.getNumReplicateItemsCalls = 0   -- ADR 0323 R2: proves an unrequested answer is
                                      -- never even READ (no GetNumReplicateItems call)
-- ADR 0323 R10 harness addition: how many times `GetReplicateItemInfo(i)` has been
-- called so far -- the only way to prove a large answer is read a BATCH at a time
-- (at most 250 rows read before a spec flushes the next scheduled frame), never the
-- whole ~90,000-row snapshot in one pass.
MOCK.getReplicateItemInfoCalls = 0
MOCK.replicateRows = {}   -- 1-indexed array of row tables (18 fields + link + timeLeftBand)
C_AuctionHouse = {
    ReplicateItems = function() MOCK.replicateCalls = MOCK.replicateCalls + 1 end,
    GetNumReplicateItems = function()
        MOCK.getNumReplicateItemsCalls = MOCK.getNumReplicateItemsCalls + 1
        return #MOCK.replicateRows
    end,
    GetReplicateItemInfo = function(i)
        MOCK.getReplicateItemInfoCalls = MOCK.getReplicateItemInfoCalls + 1
        local r = MOCK.replicateRows[i]
        if not r then return end
        return r.name, r.texture, r.count, r.qualityID, r.usable, r.level, r.levelType,
               r.minBid, r.minIncrement, r.buyoutPrice, r.bidAmount, r.highBidder,
               r.bidderFullName, r.owner, r.ownerFullName, r.saleStatus, r.itemID,
               r.hasAllInfo
    end,
    GetReplicateItemLink = function(i)
        local r = MOCK.replicateRows[i]
        return r and r.link or nil
    end,
    GetReplicateItemTimeLeft = function(i)
        local r = MOCK.replicateRows[i]
        return r and r.timeLeftBand or nil
    end,
}
function MOCK_SET_REPLICATE_ROWS(rows) MOCK.replicateRows = rows end
function MOCK_REPLICATE_CALL_COUNT() return MOCK.replicateCalls end
-- ADR 0323 R2 (additive): how many times GetNumReplicateItems() has been called --
-- an unrequested REPLICATE_ITEM_LIST_UPDATE must leave this at its pre-fire value,
-- proving the answer was never read at all, not merely "read but not recorded".
function MOCK_GET_NUM_REPLICATE_ITEMS_CALL_COUNT() return MOCK.getNumReplicateItemsCalls end
-- ADR 0323 R10 harness addition (additive): how many times GetReplicateItemInfo(i)
-- has been called so far -- see the MOCK.getReplicateItemInfoCalls struct comment
-- above.
function MOCK_GET_REPLICATE_ITEM_INFO_CALL_COUNT() return MOCK.getReplicateItemInfoCalls end

-- ── C_AuctionHouse modern search/buy/owned surface (ADR 0322 harness addition 1) ──
-- Added onto the SAME `C_AuctionHouse` table defined above (ADR 0323 harness addition
-- 2) -- whole-namespace togglable via `_TOGGLABLE_API`'s existing "C_AuctionHouse"
-- entry, so every field below is present together on a client whose profile lists
-- "C_AuctionHouse" (Forever) and absent together on one that doesn't (every
-- `classic_era*` profile). Shapes pinned against
-- `tests/client_profiles/measurements/forever_beta_1.60.1.70291_auction_shapes.json`
-- (search results, owned rows, time-left bands) and
-- `forever_beta_1.60.1.69913_ledger_pass.json` (`auction.commodity_purchase`,
-- `auction.item_buyout`, `auction.post.GetOwnedAuctionInfo_row`).
MOCK.aucThrottleReady = true
MOCK.aucSearchCalls = {}               -- recorded SendSearchQuery(itemKey, sorts, separateOwnerItems)
MOCK.aucCommoditySearchResults = {}    -- itemID -> 1-indexed array of result tables
MOCK.aucItemSearchResults = {}         -- itemID -> 1-indexed array of result tables
MOCK.aucItemSearchResultsByKey = {}    -- "id:level:suffix" -> 1-indexed array (ADR 0607 H3)
MOCK.aucStartCalls = {}                -- recorded StartCommoditiesPurchase(itemID, quantity, unitPrice)
MOCK.aucConfirmCalls = {}              -- recorded ConfirmCommoditiesPurchase(itemID, quantity)
MOCK.aucCancelCalls = 0                -- CancelCommoditiesPurchase() takes no args (measured)
MOCK.aucPlaceBidCalls = {}             -- recorded PlaceBid(auctionID, amount) -- DISTINCT from
                                        -- the legacy PlaceAuctionBid, which stays its own global
MOCK.aucQueryOwnedCalls = 0
-- ADR 0623: each purchase/search stub below also records `{call, marker}`, the value of the Lua global
-- `Ironledger_Market.flipPurchase` at call time (nil -> a missing `marker` key), and raises when armed.
MOCK.aucMarks = {}
MOCK.aucRaise = {}                     -- call name -> true: record, then error("boom")
local function _aucMark(call)
    local m = nil
    if type(Ironledger_Market) == "table" then m = rawget(Ironledger_Market, "flipPurchase") end
    MOCK.aucMarks[#MOCK.aucMarks + 1] = { call = call, marker = m }
    if MOCK.aucRaise[call] then error("boom") end
end
MOCK.aucOwnedAuctions = {}             -- 1-indexed array of GetOwnedAuctionInfo_row-shaped tables
-- Measured bounds for bands 0/1 (forever_beta_1.60.1.70291_auction_shapes.json
-- `time_left_bands`); bands 2/3 are UNMEASURED defaults (plausible continuation of the
-- measured progression), clearly distinguished here so a spec overriding them via
-- MOCK_SET_TIMELEFT_BAND_INFO is modelling a deliberate choice, not a fixture.
MOCK.aucTimeLeftBandInfo = {
    [0] = { 0, 1800 },        -- measured: Short
    [1] = { 1800, 7200 },     -- measured: Medium
    [2] = { 7200, 43200 },    -- UNMEASURED default: Long
    [3] = { 43200, nil },     -- UNMEASURED default: VeryLong (unbounded)
}

-- ADR 0607 H1: the real `MakeItemKey(itemID, itemLevel, itemSuffix, battlePetSpeciesID)` answers
-- all four fields, each defaulting to 0 (AuctionHouseDocumentation.lua:825-827). The old mock
-- answered itemLevel 1 for a bare `MakeItemKey(id)`, the lie that let the 0607 bug pass every spec.
C_AuctionHouse.MakeItemKey = function(itemID, itemLevel, itemSuffix, battlePetSpeciesID)
    return { itemID = itemID, itemLevel = itemLevel or 0, itemSuffix = itemSuffix or 0,
             battlePetSpeciesID = battlePetSpeciesID or 0 }
end
C_AuctionHouse.IsThrottledMessageSystemReady = function() return MOCK.aucThrottleReady end
C_AuctionHouse.SendSearchQuery = function(itemKey, sorts, separateOwnerItems)
    _aucMark("SendSearchQuery")
    MOCK.aucSearchCalls[#MOCK.aucSearchCalls + 1] =
        { itemKey = itemKey, sorts = sorts, separateOwnerItems = separateOwnerItems }
end
C_AuctionHouse.GetNumCommoditySearchResults = function(itemID)
    local rows = MOCK.aucCommoditySearchResults[itemID]
    return rows and #rows or 0
end
C_AuctionHouse.GetCommoditySearchResultInfo = function(itemID, index)
    local rows = MOCK.aucCommoditySearchResults[itemID]
    return rows and rows[index] or nil
end
-- `itemKey` is the real argument shape (a table); accepting a bare numeric id too keeps
-- this mock callable the same way GetCommoditySearchResultInfo's itemID already is, for
-- a test that has the id handy without building a key table.
local function _itemKeyId(itemKey)
    if type(itemKey) == "table" then return itemKey.itemID end
    return itemKey
end
-- ADR 0607 H3: a table key looks up its full "id:level:suffix" rows first, then falls back to the
-- item-id table every pre-0607 spec stages.
local function _itemSearchRows(itemKey)
    if type(itemKey) == "table" then
        local full = MOCK.aucItemSearchResultsByKey[
            itemKey.itemID .. ":" .. (itemKey.itemLevel or 0) .. ":" .. (itemKey.itemSuffix or 0)]
        if full then return full end
    end
    return MOCK.aucItemSearchResults[_itemKeyId(itemKey)]
end
C_AuctionHouse.GetNumItemSearchResults = function(itemKey)
    local rows = _itemSearchRows(itemKey)
    return rows and #rows or 0
end
C_AuctionHouse.GetItemSearchResultInfo = function(itemKey, index)
    local rows = _itemSearchRows(itemKey)
    return rows and rows[index] or nil
end
C_AuctionHouse.StartCommoditiesPurchase = function(itemID, quantity, unitPrice)
    _aucMark("StartCommoditiesPurchase")
    MOCK.aucStartCalls[#MOCK.aucStartCalls + 1] =
        { itemID = itemID, quantity = quantity, unitPrice = unitPrice }
end
C_AuctionHouse.ConfirmCommoditiesPurchase = function(itemID, quantity)
    _aucMark("ConfirmCommoditiesPurchase")
    MOCK.aucConfirmCalls[#MOCK.aucConfirmCalls + 1] = { itemID = itemID, quantity = quantity }
end
C_AuctionHouse.CancelCommoditiesPurchase = function()
    _aucMark("CancelCommoditiesPurchase")
    MOCK.aucCancelCalls = MOCK.aucCancelCalls + 1
end
C_AuctionHouse.PlaceBid = function(auctionID, amount)
    _aucMark("PlaceBid")
    MOCK.aucPlaceBidCalls[#MOCK.aucPlaceBidCalls + 1] = { auctionID = auctionID, amount = amount }
end
C_AuctionHouse.QueryOwnedAuctions = function(sorts)
    MOCK.aucQueryOwnedCalls = MOCK.aucQueryOwnedCalls + 1
end
C_AuctionHouse.GetOwnedAuctions = function() return MOCK.aucOwnedAuctions end
C_AuctionHouse.GetTimeLeftBandInfo = function(band)
    local b = MOCK.aucTimeLeftBandInfo[band]
    if not b then return nil end
    return b[1], b[2]
end

function MOCK_SET_THROTTLE_READY(ready) MOCK.aucThrottleReady = ready and true or false end
function MOCK_SET_COMMODITY_SEARCH_RESULTS(itemID, rows) MOCK.aucCommoditySearchResults[itemID] = rows end
function MOCK_SET_ITEM_SEARCH_RESULTS(itemID, rows) MOCK.aucItemSearchResults[itemID] = rows end
function MOCK_SET_ITEM_SEARCH_RESULTS_BY_KEY(key, rows) MOCK.aucItemSearchResultsByKey[key] = rows end
function MOCK_AUC_SEARCH_CALLS() return MOCK.aucSearchCalls end
function MOCK_AUC_START_CALLS() return MOCK.aucStartCalls end
function MOCK_AUC_CONFIRM_CALLS() return MOCK.aucConfirmCalls end
function MOCK_AUC_CANCEL_CALL_COUNT() return MOCK.aucCancelCalls end
function MOCK_AUC_PLACE_BID_CALLS() return MOCK.aucPlaceBidCalls end
function MOCK_AUC_MARKS() return MOCK.aucMarks end
function MOCK_AUC_RAISE(call, on) MOCK.aucRaise[call] = on and true or nil end
function MOCK_AUC_QUERY_OWNED_CALL_COUNT() return MOCK.aucQueryOwnedCalls end
function MOCK_SET_OWNED_AUCTIONS(rows) MOCK.aucOwnedAuctions = rows end
function MOCK_SET_TIMELEFT_BAND_INFO(band, lo, hi) MOCK.aucTimeLeftBandInfo[band] = { lo, hi } end

-- ── ADR 0337 auction ledger (harness addition) ───────────────────────────────────
-- Measured on the Forever beta (forever_beta_1.60.1.69913_ledger_pass.json `auction`,
-- 69977 `auction_post`): the post calls `C_AuctionHouse.PostItem(itemLocation, duration,
-- quantity, bid, buyout)` / `PostCommodity(itemLocation, duration, quantity, unitPrice)` and
-- the cancel call `CancelAuction(auctionID)`. The BASE calls here only count themselves: they
-- move no money and fire no event (a spec drives AUCTION_HOUSE_AUCTION_CREATED /
-- AUCTION_HOUSE_SHOW_ERROR / AUCTION_CANCELED and PLAYER_MONEY itself), so a dotted post-hook
-- the addon installs wraps them. Each is a dotted `_TOGGLABLE_API` entry, so a profile that
-- omits the name nils it (the whole namespace stays governed by "C_AuctionHouse").
-- `C_Item.GetItemID(itemLocation)` answers the location's staged id (the client's own sell
-- frame reads it, `Blizzard_AuctionHouseCommoditiesSellFrame.lua:86`); an ItemLocation is an
-- opaque table built by MOCK_MAKE_ITEM_LOCATION. `MOCK.auctionReads` counts every read of the
-- three auction-ledger accessors (C_Item.GetItemID, C_AuctionHouse.GetOwnedAuctions,
-- GetInboxInvoiceInfo) for the "inert means no reads" spec.
MOCK.auctionReads = 0
MOCK.aucPostItemCalls = 0
MOCK.aucPostCommodityCalls = 0
MOCK.aucCancelAuctionCalls = 0
function MOCK_MAKE_ITEM_LOCATION(itemID, link) return { _mockItemLocation = true, _itemID = itemID, _link = link } end
C_Item.GetItemID = function(itemLocation)
    MOCK.auctionReads = MOCK.auctionReads + 1
    if type(itemLocation) ~= "table" then return nil end
    return itemLocation._itemID
end
-- ADR 0448 D7: `C_Item.GetItemLink(itemLocation)` answers the location's staged hyperlink (nil
-- when it has none, as an emptied slot does) and counts as an auction-ledger read. A location is
-- link-less unless a spec stages one, so every pre-0448 spec keeps writing link-less rows.
-- MOCK.itemLinkError makes it raise.
MOCK.itemLinkError = false
function MOCK_SET_ITEM_LINK_ERROR(b) MOCK.itemLinkError = b and true or false end
C_Item.GetItemLink = function(itemLocation)
    MOCK.auctionReads = MOCK.auctionReads + 1
    if MOCK.itemLinkError then error("GetItemLink unavailable") end
    if type(itemLocation) ~= "table" then return nil end
    return itemLocation._link
end
C_AuctionHouse.PostItem = function(itemLocation, duration, quantity, bid, buyout)
    MOCK.aucPostItemCalls = MOCK.aucPostItemCalls + 1
end
C_AuctionHouse.PostCommodity = function(itemLocation, duration, quantity, unitPrice)
    MOCK.aucPostCommodityCalls = MOCK.aucPostCommodityCalls + 1
end
C_AuctionHouse.CancelAuction = function(auctionID)
    MOCK.aucCancelAuctionCalls = MOCK.aucCancelAuctionCalls + 1
end
-- The 0322 owner-list mock, unchanged in what it answers; wrapped only to count the read.
local _mockBaseGetOwnedAuctions = C_AuctionHouse.GetOwnedAuctions
C_AuctionHouse.GetOwnedAuctions = function()
    MOCK.auctionReads = MOCK.auctionReads + 1
    return _mockBaseGetOwnedAuctions()
end
-- ADR 0451 harness addition: the item search-result readers the purchase hook walks count their
-- reads too, so the "inert means no reads" spec proves a Journalator-gated PlaceBid reads none.
local _mockBaseGetNumItemSearchResults = C_AuctionHouse.GetNumItemSearchResults
C_AuctionHouse.GetNumItemSearchResults = function(itemKey)
    MOCK.auctionReads = MOCK.auctionReads + 1
    return _mockBaseGetNumItemSearchResults(itemKey)
end
local _mockBaseGetItemSearchResultInfo = C_AuctionHouse.GetItemSearchResultInfo
C_AuctionHouse.GetItemSearchResultInfo = function(itemKey, index)
    MOCK.auctionReads = MOCK.auctionReads + 1
    return _mockBaseGetItemSearchResultInfo(itemKey, index)
end
-- GetInboxInvoiceInfo(index): the staged mail's positional returns VERBATIM (a spec stages
-- the measured tuple: a buyer item invoice reads `"buyer", name, seller, 600, 600, 0, 0, 0,
-- 0, 0, 1, false`; the client's own reader names them `invoiceType, itemName, playerName,
-- bid, buyout, deposit, consignment, moneyDelay, etaHour, etaMin, count, commerceAuction`,
-- `Blizzard_MailFrame/MailFrame.lua:785`). A mail with no staged invoice answers the measured
-- invoice-less shape (three nils then four zeros: cancellation and expiry mails, 69913/69977).
function MOCK_SET_INBOX_INVOICE(mailIndex, inv)
    local m = MOCK.inbox[mailIndex]
    if m then m.invoice = inv end
end
function GetInboxInvoiceInfo(index)
    MOCK.auctionReads = MOCK.auctionReads + 1
    local m = MOCK.inbox[index]
    if not m then return nil end
    local inv = m.invoice
    if inv == nil then return nil, nil, nil, 0, 0, 0, 0 end
    return unpack(inv, 1, inv.n)
end

-- ── Item tooltip capture (ADR 0345 harness addition) ─────────────────────────
-- C_Item.RequestLoadItemDataByID / C_Item.IsItemDataCachedByID / C_TooltipInfo.GetItemByID
-- are the three APIs the item-tooltip walk facet needs (0345 D2), each measured present on
-- the Forever beta and absent on Classic Era (existence-gated per 0321 D1) -- so all three
-- are dotted _TOGGLABLE_API entries below, nilled off C_Item/C_TooltipInfo individually on
-- any profile that omits them, never a whole-namespace toggle (C_Item.GetItemInfo, ADR
-- 0334, must stay independently controllable on the SAME namespace table).
MOCK.itemLoadRequestCalls = {}       -- ordered spy log of every RequestLoadItemDataByID(id)
MOCK.itemDataCached = {}             -- itemID -> bool, IsItemDataCachedByID's backing store
MOCK.itemTooltipData = {}            -- itemID -> lines array, or nil = "no data"/uncached
C_Item.RequestLoadItemDataByID = function(id)
    MOCK.itemLoadRequestCalls[#MOCK.itemLoadRequestCalls + 1] = id
end
C_Item.IsItemDataCachedByID = function(id) return MOCK.itemDataCached[id] == true end
function MOCK_SET_ITEM_DATA_CACHED(id, cached) MOCK.itemDataCached[id] = cached end
-- ADR 0323 R11 harness addition: `C_Item.DoesItemExistByID` -- the accessor the
-- foundation's batched replicate reader consults to tell "this item's data simply
-- hasn't loaded yet" (keep waiting / request it) apart from "the client says this
-- item id does not exist at all" (skip it outright, never request). Defaults to
-- `true` (an unstaged id "exists" -- the common case every test that never calls
-- `MOCK_SET_ITEM_EXISTS` keeps working unchanged); a spec stages `false` explicitly
-- to model the ghost-item case.
MOCK.itemExists = {}
C_Item.DoesItemExistByID = function(id)
    local v = MOCK.itemExists[id]
    if v == nil then return true end
    return v
end
function MOCK_SET_ITEM_EXISTS(id, exists) MOCK.itemExists[id] = exists and true or false end
-- ADR 0374 harness additions: per-id read counter + a read SEQUENCE (the nth GetItemByID
-- call answers reads[n], the last repeating; a `false` entry answers nil), so a spec can
-- model a tooltip whose lines load in late or flap. `set_tooltip_data` (the static answer)
-- clears any sequence for that id.
MOCK.itemTooltipSeq = {}             -- itemID -> array of (lines table | false)
MOCK.itemTooltipReads = {}           -- itemID -> number of GetItemByID calls so far
MOCK.linkTooltipData = {}            -- item string -> lines array
MOCK.linkTooltipSeq = {}             -- item string -> array of (lines table | false)
MOCK.linkTooltipReads = {}           -- item string -> number of GetHyperlink calls so far
local function _answer(data, seq, reads, key)
    reads[key] = (reads[key] or 0) + 1
    local s = seq[key]
    local lines
    if s then
        lines = s[math.min(reads[key], #s)]
        if lines == false then lines = nil end
    else
        lines = data[key]
    end
    if lines == nil then return nil end
    return { lines = lines }
end
C_TooltipInfo = {
    GetItemByID = function(id)
        return _answer(MOCK.itemTooltipData, MOCK.itemTooltipSeq, MOCK.itemTooltipReads, id)
    end,
    -- ADR 0374: keyed by the `item:...` segment of whatever link the addon passes (a full
    -- hyperlink or a bare item string), so a spec stages by item string.
    GetHyperlink = function(link)
        if type(link) ~= "string" then return nil end
        local key = link:match("|H(item:[^|]*)|") or link:match("^(item:[^|]*)$")
        if not key then return nil end
        return _answer(MOCK.linkTooltipData, MOCK.linkTooltipSeq, MOCK.linkTooltipReads, key)
    end,
}
function MOCK_SET_ITEM_TOOLTIP_DATA(id, lines)
    MOCK.itemTooltipData[id] = lines
    MOCK.itemTooltipSeq[id] = nil
end
function MOCK_SET_ITEM_TOOLTIP_SEQ(id, seq) MOCK.itemTooltipSeq[id] = seq end
function MOCK_SET_LINK_TOOLTIP_DATA(key, lines)
    MOCK.linkTooltipData[key] = lines
    MOCK.linkTooltipSeq[key] = nil
end
function MOCK_SET_LINK_TOOLTIP_SEQ(key, seq) MOCK.linkTooltipSeq[key] = seq end

-- ── Trait-entry tooltip capture (ADR 0379 harness addition) ──────────────────────
-- C_TooltipInfo.GetTraitEntry(entryId, rank): the Legacy-tree sibling of GetItemByID,
-- keyed "entryId:rank". A per-key MODE distinguishes the real answer from the three
-- defensive cases a spec must model distinctly: unset/nil -> the call answers nil (the
-- client genuinely has nothing to say); "error" -> the call itself raises (pcall-caught);
-- "malformed" -> answers a present table with NO `lines` field at all; otherwise (a lines
-- array) -> wraps as the measured shape { id, type = 1, dataInstanceID, lines = array }.
MOCK.traitEntryTooltipData = {}    -- "entryId:rank" -> lines array | "error" | "malformed"
MOCK.traitEntryTooltipCalls = {}   -- ordered spy log of every { entryId =, rank = } call
C_TooltipInfo.GetTraitEntry = function(entryId, rank)
    MOCK.traitEntryTooltipCalls[#MOCK.traitEntryTooltipCalls + 1] = { entryId = entryId, rank = rank }
    local mode = MOCK.traitEntryTooltipData[entryId .. ":" .. rank]
    if mode == nil then return nil end
    if mode == "error" then error("GetTraitEntry (mock trait entry error)", 0) end
    if mode == "malformed" then
        return { id = entryId, type = 1, dataInstanceID = entryId * 1000 + rank }
    end
    return { id = entryId, type = 1, dataInstanceID = entryId * 1000 + rank, lines = mode }
end
function MOCK_SET_TRAIT_ENTRY_TOOLTIP(entryId, rank, lines)
    MOCK.traitEntryTooltipData[entryId .. ":" .. rank] = lines
end

-- ADR 0374: C_Item meta accessors (name / quality / icon), each nil until staged.
MOCK.itemMeta = {}                   -- itemID -> { name =, quality =, icon = }
C_Item.GetItemNameByID = function(id)
    local m = MOCK.itemMeta[id]; return m and m.name or nil
end
C_Item.GetItemQualityByID = function(id)
    local m = MOCK.itemMeta[id]; return m and m.quality
end
C_Item.GetItemIconByID = function(id)
    local m = MOCK.itemMeta[id]; return m and m.icon or nil
end
-- ADR 0607 H2: `C_Item.GetDetailedItemLevelInfo(linkOrId)` answers the level staged for that exact
-- argument; an unstaged argument answers `MOCK.defaultDetailedItemLevel` (the mock's stand-in for "the
-- client answers this item's level"); staging nil (false here) answers nil. Togglable (forever lists it).
MOCK.detailedItemLevel = {}
MOCK.defaultDetailedItemLevel = 1
C_Item.GetDetailedItemLevelInfo = function(linkOrId)
    local v = MOCK.detailedItemLevel[linkOrId]
    if v == false then return nil end
    if v == nil then return MOCK.defaultDetailedItemLevel end
    return v
end
function MOCK_SET_DETAILED_ITEM_LEVEL(linkOrId, level)
    if level == nil then MOCK.detailedItemLevel[linkOrId] = false
    else MOCK.detailedItemLevel[linkOrId] = level end
end
-- ADR 0639 H4: `C_Item.GetItemCount(item, includeBank)` derived from the SAME bag staging
-- Ironledger_Capture's capture reads (one source feeds both). Bags only unless `includeBank`
-- (ItemDocumentation.lua:451 defaults it false). Calls are recorded for a spec.
_ITEM_COUNT_CALLS = {}
C_Item.GetItemCount = function(item, includeBank)
    _ITEM_COUNT_CALLS[#_ITEM_COUNT_CALLS + 1] = { item = item, includeBank = includeBank }
    local id = item
    if type(item) == "string" then id = tonumber(item:match("item:(%d+)")) or tonumber(item) end
    local carriedMax = (Enum and Enum.BagIndex and Enum.BagIndex.ReagentBag) or 4
    local n = 0
    for bag, b in pairs(MOCK.bags) do
        if (bag >= 0 and bag <= carriedMax) or includeBank then
            for _, it in pairs(b.slots) do
                if it.itemID == id then n = n + it.stackCount end
            end
        end
    end
    return n
end
function MOCK_ITEM_COUNT_CALLS() return _ITEM_COUNT_CALLS end
-- ADR 0639 H8: the client's own coin string (`GetMoneyString`, Blizzard_SharedXML/FormattingUtil.lua:72),
-- deterministic here and carrying the copper. A spec that needs the real gold/silver/copper split
-- (the AuctionFlipper tab) defines its own stand-in over this one. The global
-- `GetCoinTextureString` is NOT mocked: the Forever client has none (only
-- `C_CurrencyInfo.GetCoinTextureString`), and a mock of it once hid that from every spec.
function GetMoneyString(copper, separateThousands) return "[coin:" .. tostring(copper) .. "]" end
-- The client's quality colours (`ITEM_QUALITY_COLORS[q].hex` is the `|c` escape, `colorStr` the
-- AARRGGBB), the standard Common..Legendary values.
ITEM_QUALITY_COLORS = {}
for q, rgb in pairs({ [0] = "9d9d9d", [1] = "ffffff", [2] = "1eff00", [3] = "0070dd",
                      [4] = "a335ee", [5] = "ff8000" }) do
    ITEM_QUALITY_COLORS[q] = { r = tonumber(rgb:sub(1, 2), 16) / 255,
                               g = tonumber(rgb:sub(3, 4), 16) / 255,
                               b = tonumber(rgb:sub(5, 6), 16) / 255,
                               colorStr = "ff" .. rgb, hex = "|cff" .. rgb }
end

-- ADR 0487 probe: C_Item.GetItemLinkByGUID / GetItemIDByGUID (Blizzard_APIDocumentationGenerated/
-- ItemDocumentation.lua), keyed by the item GUID string; nil for an unstaged GUID.
MOCK.itemByGuid = {}                 -- guid -> { link =, id = }
C_Item.GetItemLinkByGUID = function(guid)
    local m = MOCK.itemByGuid[guid]; return m and m.link or nil
end
C_Item.GetItemIDByGUID = function(guid)
    local m = MOCK.itemByGuid[guid]; return m and m.id or nil
end
function MOCK_SET_ITEM_BY_GUID(guid, link, id) MOCK.itemByGuid[guid] = { link = link, id = id } end
function MOCK_SET_ITEM_META(id, name, quality, icon)
    MOCK.itemMeta[id] = { name = name, quality = quality, icon = icon }
end

-- ADR 0374: spell-data cache. A spell is "cached" unless a spec staged it uncached by
-- registering an item use-spell through `set_item_use_spell` (so every other path keeps
-- its pre-0374 behaviour); RequestLoadSpellData keeps a duplicate-preserving spy log.
MOCK.spellDataCached = {}            -- spellID -> bool (absent = cached)
MOCK.spellLoadRequests = {}
C_Spell.IsSpellDataCached = function(id) return MOCK.spellDataCached[id] ~= false end
C_Spell.RequestLoadSpellData = function(id)
    MOCK.spellLoadRequests[#MOCK.spellLoadRequests + 1] = id
end
function MOCK_SET_SPELL_DATA_CACHED(id, cached) MOCK.spellDataCached[id] = cached end

-- ADR 0374: GetInventoryItemLink('player', slot) is table-backed (default nil).
MOCK.equippedLinks = {}
function GetInventoryItemLink(unit, slot) return MOCK.equippedLinks[slot] end
function MOCK_SET_EQUIPPED_LINK(slot, link) MOCK.equippedLinks[slot] = link end

-- ADR 0374: the seven client strings the tooltip checks read, defined on the Forever boot.
function MOCK_SET_CLIENT_STRING(name, value) _G[name] = value end

-- InCombatLockdown() is a universal client accessor present on every build this addon
-- ships to (unlike the three above, it is NOT existence-gated / not in _TOGGLABLE_API) --
-- defaults false, settable per test.
MOCK.inCombat = false
function InCombatLockdown() return MOCK.inCombat end
function MOCK_SET_IN_COMBAT(flag) MOCK.inCombat = flag end

-- GetTrainerServiceInfo(index): name is the first return; the BuyTrainerService hook
-- reads it BEFORE the purchase moves money (ADR 0113 trainer protocol).
function GetTrainerServiceInfo(index)
    if MOCK.tsvc then
        -- ADR 0578: a staged list answers the client's real order: name, type, texture, level,
        -- subtext, category (Blizzard_TrainerUI.lua:634).
        local s = MOCK.tsvc[index]
        if not s then return nil end
        if s.raises.info then error("GetTrainerServiceInfo (mock error)", 0) end
        return s.name, s.type, nil, s.level, nil, nil
    end
    local name = MOCK.trainerServices[index]
    -- name, rank, category, expanded (Classic trainer-service order; only name matters here)
    return name, nil, "available", false
end
-- A base BuyTrainerService(index) so the addon's `if BuyTrainerService and hooksecurefunc`
-- guard installs its post-hook. The body is a no-op; the player money is moved by the test
-- via MOCK_SET_MONEY (the API mock can't know the per-service cost), mirroring the live
-- order: read service name on BuyTrainerService, observe the money drop at TRAINER_CLOSED.
function BuyTrainerService(index) MOCK.trainerBuyCalls[#MOCK.trainerBuyCalls + 1] = index end
-- ADR 0336 (trainer ledger): togglable (Forever lists both; see _TOGGLABLE_API).
function GetTrainerServiceCost(index)
    if MOCK.tsvc then
        MOCK.tsvcCostReads = MOCK.tsvcCostReads + 1
        local s = MOCK.tsvc[index]
        if not s then return nil end
        if s.raises.cost then error("GetTrainerServiceCost (mock error)", 0) end
        return s.cost
    end
    MOCK.trainerReads = MOCK.trainerReads + 1
    if MOCK.trainerErr then error("GetTrainerServiceCost (mock trainer error)", 0) end
    return MOCK.trainerCost[index]
end
function GetTrainerServiceSkillLine(index)
    MOCK.trainerReads = MOCK.trainerReads + 1
    if MOCK.trainerErr then error("GetTrainerServiceSkillLine (mock trainer error)", 0) end
    return MOCK.trainerLine[index]
end
-- ADR 0578 (trainer catalog): a staged service list (`MOCK.tsvc`, array of service tables built
-- by Addon.stage_trainer_services) backs the readers the capture uses. All togglable on Forever.
MOCK.tsvc = nil
MOCK.tsvcNumSet, MOCK.tsvcNum = false, nil
MOCK.tsvcCostReads, MOCK.tsvcTipReads, MOCK.tsvcFilterCalls = 0, 0, 0
MOCK.tradeskillTrainer = nil
function IsTradeskillTrainer()
    if MOCK.tradeskillTrainer == "__raises__" then error("IsTradeskillTrainer (mock error)", 0) end
    return MOCK.tradeskillTrainer
end
function GetNumTrainerServices()
    if MOCK.tsvcNumSet then return MOCK.tsvcNum end
    return MOCK.tsvc and #MOCK.tsvc or 0
end
function GetTrainerServiceSkillReq(index)
    local s = MOCK.tsvc and MOCK.tsvc[index]
    if not s then return nil end
    if s.raises.skillreq then error("GetTrainerServiceSkillReq (mock error)", 0) end
    if not s.req then return nil end
    return s.req.name, s.req.rank, s.req.met
end
function SetTrainerServiceTypeFilter(...) MOCK.tsvcFilterCalls = MOCK.tsvcFilterCalls + 1 end
C_TooltipInfo.GetTrainerService = function(index)
    MOCK.tsvcTipReads = MOCK.tsvcTipReads + 1
    local s = MOCK.tsvc and MOCK.tsvc[index]
    if not s then return nil end
    if s.raises.tooltip then error("C_TooltipInfo.GetTrainerService (mock error)", 0) end
    local kind = s.tip
    if kind == nil then return nil end
    local data = { id = s.spell }
    if kind == "spell" then data.type = Enum.TooltipDataType.Spell
    elseif kind == "item" then data.type = Enum.TooltipDataType.Item
    elseif kind ~= "absent" then data.type = kind end
    return data
end
function MOCK_STAGE_TRAINER_SERVICES(list) MOCK.tsvc = list end
function MOCK_SET_NUM_TRAINER_SERVICES(set, v) MOCK.tsvcNumSet, MOCK.tsvcNum = set, v end
function MOCK_SET_TRADESKILL_TRAINER(v) MOCK.tradeskillTrainer = v end
-- hooksecurefunc(name, post): wrap the global function so `post` runs after it with the
-- same args (the real client's secure post-hook). Used by the trainer-spend service hook
-- (and already by the quest-reward choice hook — additive, both share this one impl).
MOCK.hookOrig = {}   -- {tbl, name, orig} per hooked slot, restored on a modelled /reload
function hooksecurefunc(a, b, c)
    -- string form hooksecurefunc("Name", post) wraps a global; table form
    -- hooksecurefunc(tbl, "Name", post) wraps a field (ADR 0351 H1).
    local tbl, name, post
    if type(a) == "table" then tbl, name, post = a, b, c else tbl, name, post = _G, a, b end
    local orig = tbl[name]
    local seen = false
    for _, h in ipairs(MOCK.hookOrig) do
        if h.tbl == tbl and h.name == name then seen = true end
    end
    if not seen then MOCK.hookOrig[#MOCK.hookOrig + 1] = { tbl = tbl, name = name, orig = orig } end
    tbl[name] = function(...)
        if orig then orig(...) end
        post(...)
    end
end
-- A real /reload rebuilds the Lua state, so every hook the old chunk installed is gone.
function MOCK_RESET_HOOKS()
    for _, h in ipairs(MOCK.hookOrig) do h.tbl[h.name] = h.orig end
    MOCK.hookOrig = {}
end

-- Loot self-format globals the loot ledger reads (ADR 0070). At file-load time the addon's
-- addLootPrefix() derives each leading SELF prefix from these enUS `LOOT_*_SELF` format
-- strings (text before the first `%`); we define them so the REAL prefix-build path is under
-- test, not just addLootPrefix's hard-coded fallback. `%s` is the item link, `%d` the qty.
-- These are plain globals (not under MOCK) because the addon reads them as the live client
-- exposes them — bare globals set before the addon loads (the prelude runs first).
LOOT_ITEM_CREATED_SELF = "You create: %s."
LOOT_ITEM_SELF         = "You receive loot: %s."
LOOT_ITEM_PUSHED_SELF  = "You receive item: %s."

-- Quest API the ["quests"] capture reads (ADR 0096 / 0160). The login capture reads the
-- lifetime completed-quest SET SYNCHRONOUSLY via the MODERN core
-- C_QuestLog.GetAllCompletedQuestIDs() (an array of ids). Legacy GetQuestsCompleted is
-- intentionally LEFT UNDEFINED so the modern path is the one under test, mirroring the live
-- Era 1.15 client. GetQuestID/GetQuestItemLink/GetQuestReward feed the reward-choice hook
-- the addon installs at FILE-LOAD time (so GetQuestReward must exist before the addon
-- loads — the prelude runs first). These are bare globals, exactly as the live client
-- exposes them.
C_QuestLog = { GetAllCompletedQuestIDs = function() return MOCK.completedQuests end }
function GetQuestID() return MOCK.currentQuestID end
function GetQuestItemLink(which, idx) return MOCK.questChoiceLink[idx] end
function GetQuestReward(choiceIndex) end   -- base fn so the addon's hooksecurefunc post-hook wraps it

-- Active quest-log walk (ADR 0211; API VERIFIED IN-GAME — see the ADR amendment). Classic
-- Era 1.15 exposes the ENUMERATION + title/status through the LEGACY GLOBAL functions
-- GetNumQuestLogEntries()/GetQuestLogTitle(i) — NOT C_QuestLog (only GetQuestObjectives was
-- modernized). The original mock modeled C_QuestLog.GetNumQuestLogEntries/GetInfo/IsComplete/
-- IsFailed, which the real client LACKS, so the suite passed against an API that doesn't exist.
-- MOCK.questLog is an ORDERED ARRAY mirroring the entries GetNumQuestLogEntries()/
-- GetQuestLogTitle(i) enumerate: a HEADER entry {isHeader=true, title=<zone label>}; a real
-- QUEST entry {isHeader=false, questID=, title=, level=, frequency=, complete=, failed=,
-- objectives={ {text=,type=,numFulfilled=,numRequired=, finished=}, … }}; or the bare value
-- `false` for an UNREADABLE slot (GetQuestLogTitle(i) returns nil — the "nil mid-walk"
-- resilience case). `false` (not nil) keeps the slot inside the `#` sequence so
-- GetNumQuestLogEntries() still counts it, exactly like a real unreadable index.
-- MOCK.questLogObjErrors[questID]=true makes GetQuestObjectives(questID) error() (the inner-
-- pcall-degrades-one-quest case). MOCK.questLogApiAbsent, toggled via
-- MOCK_SET_QUESTLOG_API_ABSENT, NILS OUT the walk surface (the two globals + GetQuestObjectives)
-- entirely (not "return nil") so the addon's up-front guard sees a client build that lacks the
-- API, per ADR 0211's up-front-guard contract. `GetAllCompletedQuestIDs` above is left
-- untouched. All empty/false by default, so pre-0211 specs (none of which touch questlog) are
-- byte-for-byte unaffected.
MOCK.questLog = {}
MOCK.questLogObjErrors = {}
MOCK.questLogApiAbsent = false
-- ADR 0350 D5: ONE staged log serves BOTH arms. A header entry is {isHeader, title,
-- isCollapsed}; a quest entry may also carry isTask/isHidden/isBounty/isCollapsed
-- (namespace-only flags the legacy arm ignores), `infoOverrides` (merged into the
-- namespace GetInfo table) and `infoDeletes` (keys removed from it). Status faults:
-- questLogStatusErr[questID][which] makes C_QuestLog.IsComplete/IsFailed error;
-- questLogStatusRaw[questID][complete|failed] = {v=<lua value>} overrides the answer.
-- questLogCount overrides the namespace count read; questLogEnumErr is a GetInfo index
-- (number) or the string "count" (the count read itself) that raises.
MOCK.questLogStatusErr = {}
MOCK.questLogStatusRaw = {}
MOCK.questLogCount = nil
MOCK.questLogEnumErr = nil
MOCK.questLogSavedApi = nil
MOCK.questHeaderToggleCalls = 0

local function _QL_findQuest(questID)
    for _, e in ipairs(MOCK.questLog) do
        if e ~= false and not e.isHeader and e.questID == questID then return e end
    end
    return nil
end
-- Frequency (test-author friendly name, or a raw int passed through) -> each arm's own
-- numbering: Era's legacy GetQuestLogTitle is 1/2/3; the namespace Enum.QuestFrequency is
-- 0-based (Default=0, Daily=1, Weekly=2, ResetByScheduler=3).
local _QL_FREQ_TO_INT = { default = 1, daily = 2, weekly = 3 }
local _QL_FREQ_NS_INT = { default = 0, daily = 1, weekly = 2, resetbyscheduler = 3 }
local function _QL_freq(map, f)
    if type(f) == "number" then return f end
    if f == nil then return nil end
    return map[f]
end
local function _QL_GetNumQuestLogEntries()
    -- Classic Era GLOBAL: (numEntries, numQuests). numEntries counts headers + unreadable
    -- slots (the whole array); numQuests counts real quests only.
    local nq = 0
    for _, e in ipairs(MOCK.questLog) do
        if e ~= false and not e.isHeader then nq = nq + 1 end
    end
    return #MOCK.questLog, nq
end
local function _QL_GetQuestLogTitle(i)
    -- Classic Era GLOBAL, POSITIONAL return (verified in-game, ADR 0211 amendment):
    --   title, level, suggestedGroup, isHeader, isCollapsed, isComplete, frequency, questID
    -- isComplete: 1 complete / -1 failed / nil in-progress. frequency: 1/2/3 int.
    local e = MOCK.questLog[i]
    if e == nil or e == false then return nil end            -- unreadable slot -> nil
    if e.isHeader then return e.title, nil, nil, true, false end
    local isComplete = (e.complete and 1) or (e.failed and -1) or nil
    return e.title, e.level, nil, false, false, isComplete,
           _QL_freq(_QL_FREQ_TO_INT, e.frequency), e.questID
end
local function _QL_NS_GetNumQuestLogEntries()
    if MOCK.questLogEnumErr == "count" then
        error("C_QuestLog.GetNumQuestLogEntries unavailable")
    end
    local c = MOCK.questLogCount
    if c then
        if c.nilCount then return nil end
        local second = c.second
        if second == nil then
            local _, nq = _QL_GetNumQuestLogEntries()
            second = nq
        end
        return c.first, second
    end
    return _QL_GetNumQuestLogEntries()
end
local function _QL_NS_GetInfo(i)
    if MOCK.questLogEnumErr == i then
        error("C_QuestLog.GetInfo unavailable at " .. tostring(i))
    end
    local e = MOCK.questLog[i]
    if e == nil or e == false then return nil end
    local t
    if e.isHeader then
        -- measured header shape: questID 0, level 0, NO frequency key.
        t = { isHeader = true, questID = 0, level = 0, title = e.title,
              isCollapsed = e.isCollapsed or false,
              isTask = false, isHidden = false, isBounty = false }
    else
        t = { isHeader = false, questID = e.questID, title = e.title, level = e.level,
              frequency = _QL_freq(_QL_FREQ_NS_INT, e.frequency),
              isTask = e.isTask or false, isHidden = e.isHidden or false,
              isBounty = e.isBounty or false, isCollapsed = e.isCollapsed or false }
    end
    if e.infoOverrides then
        for k, v in pairs(e.infoOverrides) do t[k] = v end
    end
    if e.infoDeletes then
        for _, k in ipairs(e.infoDeletes) do t[k] = nil end
    end
    return t
end
local function _QL_NS_status(which, questID)
    local errs = MOCK.questLogStatusErr[questID]
    if errs and errs[which] then
        error("C_QuestLog." .. which .. " unavailable for questID " .. tostring(questID))
    end
    local key = (which == "IsComplete") and "complete" or "failed"
    local raw = MOCK.questLogStatusRaw[questID]
    if raw and raw[key] then return raw[key].v end
    local e = _QL_findQuest(questID)
    return (e and e[key]) == true
end
local function _QL_NS_IsComplete(questID) return _QL_NS_status("IsComplete", questID) end
local function _QL_NS_IsFailed(questID) return _QL_NS_status("IsFailed", questID) end
local function _QL_GetQuestObjectives(questID)
    if MOCK.questLogObjErrors[questID] then
        error("GetQuestObjectives unavailable for questID " .. tostring(questID))
    end
    local e = _QL_findQuest(questID)
    return (e and e.objectives) or {}
end
-- BOTH arms are defined here; MOCK_APPLY_API_PROFILE (ADR 0321 D6, ADR 0350 D5) nils
-- whichever arm the booted client profile does not list. Era lists the two legacy globals,
-- Forever lists the four C_QuestLog names; GetQuestObjectives is defined on both, always.
GetNumQuestLogEntries = _QL_GetNumQuestLogEntries
GetQuestLogTitle      = _QL_GetQuestLogTitle
C_QuestLog.GetNumQuestLogEntries = _QL_NS_GetNumQuestLogEntries
C_QuestLog.GetInfo       = _QL_NS_GetInfo
C_QuestLog.IsComplete    = _QL_NS_IsComplete
C_QuestLog.IsFailed      = _QL_NS_IsFailed
C_QuestLog.GetQuestObjectives = _QL_GetQuestObjectives
-- Spies: a capture must NEVER expand/collapse a header (it would change the player's UI).
local function _QL_toggleSpy() MOCK.questHeaderToggleCalls = MOCK.questHeaderToggleCalls + 1 end
ExpandQuestHeader = _QL_toggleSpy
CollapseQuestHeader = _QL_toggleSpy
C_QuestLog.ExpandQuestHeader = _QL_toggleSpy
C_QuestLog.CollapseQuestHeader = _QL_toggleSpy

local _QL_API_NAMES = {
    { nil, "GetNumQuestLogEntries" }, { nil, "GetQuestLogTitle" },
    { "C_QuestLog", "GetNumQuestLogEntries" }, { "C_QuestLog", "GetInfo" },
    { "C_QuestLog", "IsComplete" }, { "C_QuestLog", "IsFailed" },
    { "C_QuestLog", "GetQuestObjectives" },
}
local function _QL_apiGet(ns, field)
    if ns then return _G[ns] and _G[ns][field] end
    return _G[field]
end
local function _QL_apiSet(ns, field, v)
    if ns then
        if _G[ns] then _G[ns][field] = v end
    else
        _G[field] = v
    end
end

function MOCK_CLEAR_QUEST_LOG() MOCK.questLog = {} end
function MOCK_ADD_QUEST_HEADER(title, collapsed, overrides, deletes)
    MOCK.questLog[#MOCK.questLog + 1] = {
        isHeader = true, title = title, isCollapsed = collapsed and true or false,
        infoOverrides = overrides, infoDeletes = deletes,
    }
end
function MOCK_ADD_QUEST(id, title, level, freq, complete, failed,
                        isTask, isHidden, isBounty, isCollapsed, overrides, deletes)
    MOCK.questLog[#MOCK.questLog + 1] = {
        isHeader = false, questID = id, title = title, level = level,
        frequency = freq, complete = complete, failed = failed, objectives = {},
        isTask = isTask and true or false, isHidden = isHidden and true or false,
        isBounty = isBounty and true or false, isCollapsed = isCollapsed and true or false,
        infoOverrides = overrides, infoDeletes = deletes,
    }
end
function MOCK_ADD_UNREADABLE_ENTRY()
    MOCK.questLog[#MOCK.questLog + 1] = false
end
function MOCK_ADD_QUEST_OBJECTIVE(id, text, otype, numFulfilled, numRequired, finished, objectiveType)
    local e = _QL_findQuest(id)
    if not e then return end
    e.objectives[#e.objectives + 1] = {
        text = text, type = otype, numFulfilled = numFulfilled,
        numRequired = numRequired, finished = finished, objectiveType = objectiveType,
    }
end
function MOCK_SET_QUEST_OBJECTIVES_ERROR(id) MOCK.questLogObjErrors[id] = true end
function MOCK_SET_QUEST_STATUS_ERROR(id, which)
    MOCK.questLogStatusErr[id] = MOCK.questLogStatusErr[id] or {}
    MOCK.questLogStatusErr[id][which] = true
end
function MOCK_SET_QUEST_STATUS_RAW(id, key, value)
    MOCK.questLogStatusRaw[id] = MOCK.questLogStatusRaw[id] or {}
    MOCK.questLogStatusRaw[id][key] = { v = value }
end
function MOCK_SET_QUEST_COUNT_OVERRIDE(first, second, nilCount)
    MOCK.questLogCount = { first = first, second = second, nilCount = nilCount and true or false }
end
function MOCK_SET_QUEST_ENUM_ERROR(index)
    if index == nil then MOCK.questLogEnumErr = "count" else MOCK.questLogEnumErr = index end
end
-- "Quest-log API absent" (ADR 0350 D5): removes BOTH arms' accessors plus GetQuestObjectives;
-- restore puts back ONLY what the booted profile (and any later drop_api) left defined,
-- recorded at the moment of removal, so a Forever boot never grows the Era globals.
function MOCK_SET_QUESTLOG_API_ABSENT(b)
    MOCK.questLogApiAbsent = b and true or false
    if MOCK.questLogApiAbsent then
        if not MOCK.questLogSavedApi then
            MOCK.questLogSavedApi = {}
            for i, p in ipairs(_QL_API_NAMES) do
                MOCK.questLogSavedApi[i] = _QL_apiGet(p[1], p[2])
            end
        end
        for _, p in ipairs(_QL_API_NAMES) do _QL_apiSet(p[1], p[2], nil) end
    else
        if MOCK.questLogSavedApi then
            for i, p in ipairs(_QL_API_NAMES) do
                if MOCK.questLogSavedApi[i] ~= nil then
                    _QL_apiSet(p[1], p[2], MOCK.questLogSavedApi[i])
                end
            end
            MOCK.questLogSavedApi = nil
        end
    end
end

-- Login-cascade no-op stubs (ADR 0096 / 0160). PLAYER_LOGIN seeds EVERY readable section
-- (skills, bags, gear, …) before it reaches captureQuestsCompleted at the tail. These three
-- globals — absent from the pre-0160 harness, whose specs never fired PLAYER_LOGIN — let the
-- real login() driver run END-TO-END with the unrelated skills/bags/gear captures harmlessly
-- no-opping (0 skill lines, 0 container slots, no equipped links) so the quest capture
-- actually executes. captureReputation is pcall-guarded and captureTalents/appendMoney
-- already have mocks, so no further stubs are needed. Purely additive: no existing spec
-- fires PLAYER_LOGIN, so defining these changes nothing for them.
-- Skill-line reads (ADR 0116, collapsed-header model added by ADR 0169). MOCK.skillLines
-- defaults to empty, so GetNumSkillLines() returns 0 — the pre-0116 login-cascade no-op (0
-- skill lines). The skill window enumerates only VISIBLE rows: a header is always visible,
-- but a child row is hidden while its owning header is COLLAPSED (isExpanded == false), exactly
-- as the live client hides it — so the addon MUST ExpandSkillHeader before it can read the
-- children. `_visibleSkillLines()` computes that visible projection from the flat model, and
-- the getters index into it (headers default expanded, so a spec that never collapses one sees
-- the full list unchanged — pre-0169 skill/skill-event specs are byte-for-byte unaffected).
-- GetSkillLineInfo mirrors the live Classic multi-return the addon's snapshotSkills unpacks:
-- name, isHeader, isExpanded, rank(=skillRank), _, _, maxRank (slots 4 and 7). ExpandSkillHeader
-- expands the header at the given VISIBLE index (or ALL headers when index 0, the expand-all
-- convention), un-hiding its children on the next read.
local function _visibleSkillLines()
    local vis, shown = {}, true
    for i = 1, #MOCK.skillLines do
        local ln = MOCK.skillLines[i]
        if ln.isHeader then
            shown = (ln.isExpanded ~= false)
            vis[#vis + 1] = ln
        elseif shown then
            vis[#vis + 1] = ln
        end
    end
    return vis
end
function GetNumSkillLines() return #_visibleSkillLines() end
function GetSkillLineInfo(i)
    local ln = _visibleSkillLines()[i]
    if not ln then return end
    return ln.name, ln.isHeader or false, ln.isExpanded, ln.rank, 0, 0, ln.max
end
function ExpandSkillHeader(i)
    if i == 0 then
        for _, ln in ipairs(MOCK.skillLines) do
            if ln.isHeader then ln.isExpanded = true end
        end
        return
    end
    local ln = _visibleSkillLines()[i]
    if ln and ln.isHeader then ln.isExpanded = true end
end

-- ── modern skill-line model: C_SkillInfo (ADR 0331 D3) ───────────────────────
-- A SEPARATE flat model from the legacy MOCK.skillLines above (its own staging API —
-- `set_modern_skill_line`/`clear_modern_skills` — so a spec can stage BOTH arms at once
-- to prove precedence, the "modern preferred over legacy" test). Each row is the
-- MEASURED C_SkillInfo.GetSkillLineInfo(index) struct shape verbatim: skillID, name,
-- isHeader, isCollapsed, rank, maxRank, parentSkillLineID, skillLineCategoryID. Visible
-- rows are computed the SAME way as the legacy model above (a collapsed header hides its
-- children until C_SkillInfo.ExpandSkillHeader(index) — a VISIBLE LIST INDEX, per the
-- ADR's own citation of the client's SkillsFrame.lua `luaIndex` convention), so the
-- addon's modern arm must expand-then-read exactly like the legacy walk.
MOCK.modernSkillLines = {}
function MOCK_CLEAR_MODERN_SKILLS() MOCK.modernSkillLines = {} end
function MOCK_ADD_MODERN_SKILL_LINE(skillID, name, rank, maxRank, categoryID,
                                     isHeader, isCollapsed, parentSkillLineID)
    MOCK.modernSkillLines[#MOCK.modernSkillLines + 1] = {
        skillID = skillID, name = name, rank = rank, maxRank = maxRank,
        skillLineCategoryID = categoryID, isHeader = isHeader and true or false,
        isCollapsed = isCollapsed and true or false,
        parentSkillLineID = parentSkillLineID or 0,
    }
end
local function _visibleModernSkillLines()
    local vis, shown = {}, true
    for i = 1, #MOCK.modernSkillLines do
        local ln = MOCK.modernSkillLines[i]
        if ln.isHeader then
            shown = not ln.isCollapsed
            vis[#vis + 1] = ln
        elseif shown then
            vis[#vis + 1] = ln
        end
    end
    return vis
end
C_SkillInfo = {
    GetNumSkillLines = function() return #_visibleModernSkillLines() end,
    -- Returns ONE STRUCT TABLE (unlike the legacy multi-return above) — ADR 0331 D3's
    -- own explicit contract for C_SkillInfo.GetSkillLineInfo.
    GetSkillLineInfo = function(i)
        local ln = _visibleModernSkillLines()[i]
        if not ln then return nil end
        return {
            skillID = ln.skillID, name = ln.name, isHeader = ln.isHeader,
            isCollapsed = ln.isCollapsed, rank = ln.rank, maxRank = ln.maxRank,
            parentSkillLineID = ln.parentSkillLineID,
            skillLineCategoryID = ln.skillLineCategoryID,
        }
    end,
    ExpandSkillHeader = function(i)
        local ln = _visibleModernSkillLines()[i]
        if ln and ln.isHeader then ln.isCollapsed = false end
    end,
}

-- Taxi-node reads the flight-points capture queries on TAXIMAP_OPENED (ADR 0127). These
-- are valid only while the map is open in the live client; MOCK.taxiNodes defaults to empty
-- so NumTaxiNodes() returns 0 outside an open (the harmless no-op merge, gotcha). TaxiNodeName
-- returns the node's display name (the stable accumulation key); TaxiNodeGetType returns its
-- type string ("CURRENT" where the character stands / "REACHABLE" directly flyable / "NONE"
-- multi-hop-only). Bare globals, exactly as the live client exposes them.
function NumTaxiNodes() return #MOCK.taxiNodes end
local function _taxiEnter(name)
    MOCK.taxiApiReads = MOCK.taxiApiReads + 1
    if MOCK.taxiErr[name] then error(name .. " (mock taxi error)", 0) end
end
function TaxiNodeName(i)
    _taxiEnter("TaxiNodeName")
    local n = MOCK.taxiNodes[i]; return n and n.name or nil
end
function TaxiNodeGetType(i)
    _taxiEnter("TaxiNodeGetType")
    local n = MOCK.taxiNodes[i]; return n and n.type or nil
end
-- ADR 0336 (taxi ledger): the fare of slot i (togglable: Forever lists it), the BASE
-- TakeTaxiNode the addon's `if TakeTaxiNode and hooksecurefunc` guard post-hooks (it records
-- each call so a spec can prove the hook is a post-hook, never a replacement), and the modern
-- node list. All three are in _TOGGLABLE_API: absent on a profile that does not list them.
function TaxiNodeCost(i)
    _taxiEnter("TaxiNodeCost")
    local n = MOCK.taxiNodes[i]; return n and n.cost or nil
end
function TakeTaxiNode(slot) MOCK.taxiTakeCalls[#MOCK.taxiTakeCalls + 1] = { slot } end
C_TaxiMap = {
    GetAllTaxiNodes = function(mapID)
        _taxiEnter("GetAllTaxiNodes")
        MOCK.taxiMapArgs[#MOCK.taxiMapArgs + 1] = { mapID }
        return MOCK.taxiModern
    end,
}

-- Mailbox inbox reads + hookable collect calls the received-mail capture uses (ADR 0129).
-- These mirror the live Classic mail API the addon's snapshotInbox (ADR 0065) already reads,
-- so the shapes match what the addon expects. All return nil/0 while the inbox is empty
-- (MOCK.inbox defaults to {}), so every pre-0129 spec (none opens the inbox) is unaffected.
--
-- GetInboxNumItems() — number of MAILS in the inbox (numItems, numUnread). NOT the per-mail
-- attachment count; the addon bounds the attachment loop with ATTACHMENTS_MAX_RECEIVE.
function GetInboxNumItems() return #MOCK.inbox, 0 end
-- Classic GetInboxHeaderInfo(index): the sender is the THIRD return (the addon reads
-- `local _, _, sender, subject, money, cod, daysLeft, itemCount, wasRead = GetInboxHeaderInfo(i)`).
-- ADR 0202's cash-receipt hook reads sender(3)/subject(4)/money(5)/cod(6) here, so subject
-- and cod are served from the staged mail (defaulting to "Subject"/0 when a pre-0202 caller
-- staged neither — byte-for-byte the shape this getter returned before).
--
-- daysLeft(7)/wasRead(9) (ADR 0270 D8): served by LITERAL PASSTHROUGH from the staged mail —
-- NO `or` fallback. Before this change this getter returned a hardcoded `30` for daysLeft and
-- stopped at itemCount(8), so no spec could stage a mail of any other age and wasRead was
-- never returned at all — exactly the "harness agrees with the addon" failure mode ADR 0269
-- D4 already named once. The backward-compatible default (30 when a spec never stages
-- daysLeft) is applied Python-side by key presence (Addon.set_inbox), not here.
function GetInboxHeaderInfo(index)
    local m = MOCK.inbox[index]
    if not m then return end
    -- packageIcon, stationeryIcon, sender, subject, money, cod, daysLeft, itemCount, wasRead,
    -- wasReturned (ADR 0398: the 10th return; money/cod passed through literally, their
    -- default applied by key presence in Addon.set_inbox)
    -- textCreated (11th, nil), canReply (12th, ADR 0429: literal passthrough), isGM (13th, false)
    return nil, nil, m.sender, m.subject or "Subject", m.money, m.cod,
           m.daysLeft, MOCK_INBOX_ITEM_COUNT(m), m.wasRead, m.wasReturned, nil, m.canReply, false
end
-- Classic GetInboxItem(index, itemIndex) -> name, itemID, itemTexture, count, quality, canUse.
-- Returns nil for a money-only mail slot (no attachment) — the gotcha-1 gate input.
function GetInboxItem(index, itemIndex)
    local m = MOCK.inbox[index]; if not m then return nil end
    local it = m.items[itemIndex]; if not it then return nil end
    return it.name, it.itemId, "texture", it.qty, 1, true
end
-- The attachment's full item link (the itemIdFromLink fallback source when itemID is nil).
function GetInboxItemLink(index, itemIndex)
    local m = MOCK.inbox[index]; if not m then return nil end
    local it = m.items[itemIndex]; return it and it.link or nil
end
ATTACHMENTS_MAX_RECEIVE = 16
-- Base no-op collect calls so the addon's `hooksecurefunc("TakeInboxItem", …)` /
-- `hooksecurefunc("AutoLootMailItem", …)` wrap them. Faithful to the reliability note (ADR
-- 0129): the collect call does NOT clear the local inbox cache (the server acks later via
-- MAIL_INBOX_UPDATE), so these leave MOCK.inbox intact and the post-hook reads the still-
-- present attachment.
function TakeInboxItem(index, itemIndex) end
function AutoLootMailItem(index) end
-- Base no-op cash-collect call so the addon's `hooksecurefunc("TakeInboxMoney", …)` wraps it
-- (ADR 0202). Faithful to the same reliability note (ADR 0129/0202): TakeInboxMoney does NOT
-- clear the local inbox cache — the server acks the money move later via MAIL_INBOX_UPDATE —
-- so this leaves MOCK.inbox intact and the post-hook reads the still-present header via
-- GetInboxHeaderInfo at hook time. TakeInboxMoney takes ONLY `(index)`: there is no
-- per-attachment iteration (unlike TakeInboxItem's itemIndex), and OpenAllMail routes cash
-- collection through it, so the one hook covers the manual coin button and mass-collect alike.
function TakeInboxMoney(index) end
-- ADR 0389 harness addition: make either inbox reader the sale ledger's collect hooks call
-- (GetInboxHeaderInfo, GetInboxInvoiceInfo) RAISE, by name, so a spec can pin that a reader
-- error never escapes the hook. Wraps the base readers in place; the profile's api pass still
-- nils GetInboxInvoiceInfo on a client that lacks it (it runs later, at boot).
MOCK.mailApiErr = {}
function MOCK_SET_MAIL_API_ERR(name, flag) MOCK.mailApiErr[name] = flag and true or nil end
do
    local baseHeader, baseInvoice = GetInboxHeaderInfo, GetInboxInvoiceInfo
    GetInboxHeaderInfo = function(index)
        if MOCK.mailApiErr.GetInboxHeaderInfo then error("mock: GetInboxHeaderInfo raised") end
        return baseHeader(index)
    end
    GetInboxInvoiceInfo = function(index)
        if MOCK.mailApiErr.GetInboxInvoiceInfo then error("mock: GetInboxInvoiceInfo raised") end
        return baseInvoice(index)
    end
end
-- C_Container: bag-backed so the consumable-use cache (ADR 0122) and captureBags (ADR
-- 0036/0099) can scan stocked bags. Both default to empty (size 0) when no bag is
-- stocked, so every pre-0122 login-cascade spec keeps the old no-op behaviour.
C_Container = {
    GetContainerNumSlots = function(bag)
        local b = MOCK.bags[bag]; return (b and b.size) or 0
    end,
    GetContainerItemInfo = function(bag, slot)
        local b = MOCK.bags[bag]; return b and b.slots[slot] or nil
    end,
}

-- ── bag free-space + item family (ADR 0322 harness addition 2, generic WoW API) ──
-- `C_Container.GetContainerNumFreeSlots(bag)` -> (free, family); `C_Item.GetItemFamily`
-- and `bit.band` back the bag-space cap's family-restriction check (D4a). `bit` is the
-- runtime's own library (LuaJIT ships it, as the client does: ADR 0335), never a shim.
-- Measured: NUM_BAG_SLOTS = 4 (forever_beta_1.60.1.69913_facet_pass.json, matching Era too).
NUM_BAG_SLOTS = 4

MOCK.containerFreeSlots = {}   -- bag -> { free = , family =  }
C_Container.GetContainerNumFreeSlots = function(bag)
    local c = MOCK.containerFreeSlots[bag]
    if not c then return 0, 0 end
    return c.free, c.family
end
function MOCK_SET_CONTAINER_FREE_SLOTS(bag, free, family)
    MOCK.containerFreeSlots[bag] = { free = free, family = family or 0 }
end

MOCK.itemFamily = {}
C_Item.GetItemFamily = function(id) return MOCK.itemFamily[id] or 0 end
function MOCK_SET_ITEM_FAMILY(id, family) MOCK.itemFamily[id] = family end

-- ── modern Enum.BagIndex + NUM_TOTAL_EQUIPPED_BAG_SLOTS (ADR 0333 D1/D2/D6) ──────
-- `Enum` is a REAL, client-wide global namespace (not Ironledger_Capture-specific);
-- EVERY measured client (Forever and Classic Era alike) defines `Enum.BagIndex` as a
-- table, so it exists here UNCONDITIONALLY -- only its ENTRIES vary per client profile
-- (D6: "Enum.BagIndex is ALWAYS a table; only its entries vary"). `NUM_TOTAL_EQUIPPED_
-- BAG_SLOTS` is nil by default (Era's own measured value); `Addon.__init__` sets both
-- from whichever profile is loaded, AFTER the API-existence pass.
Enum = { BagIndex = {}, EditModeSystem = {},
         -- ADR 0555 harness addition: the client's own layout-type enum (ADR 0334 D6:
         -- Preset 0, Account 1, Character 2, Override 3), measured in EditModeManager.lua.
         EditModeLayoutType = { Preset = 0, Account = 1, Character = 2, Override = 3 },
         -- ADR 0376: the client's tooltip-data kind enum. Only Item=0 is measured on the beta;
         -- the rest are illustrative. Existence-gated per profile via _TOGGLABLE_API below.
         TooltipDataType = { Item = 0, Spell = 1, Unit = 2 },
         -- ADR 0491 H1: the client's tooltip line-type enum. SellPrice = 11 is the measured
         -- value (the "Sell Price:" line's type); existence-gated per profile like
         -- TooltipDataType (absent on Era).
         TooltipDataLineType = { SellPrice = 11 } }
NUM_TOTAL_EQUIPPED_BAG_SLOTS = nil
-- `Enum.AuctionHouseTimeLeftBand` (ADR 0323 harness addition 3) is deliberately NOT
-- staged per client profile -- unlike BagIndex/EditModeSystem above, no in-game
-- measurement of its real band names exists anywhere in this repo. `nil` by default
-- (the client has no such enum -- D4's "enum absent" case); a spec stages real-or-
-- synthetic band names per test via MOCK_SET_TIMELEFT_BAND_ENUM, never through
-- Addon.__init__'s profile pass.
function MOCK_SET_TIMELEFT_BAND_ENUM(t)
    Enum.AuctionHouseTimeLeftBand = {}
    for k, v in pairs(t) do
        Enum.AuctionHouseTimeLeftBand[k] = v
    end
end
-- Replace Enum.BagIndex's entries WHOLESALE from a profile's measured `enum_bag_index`
-- dict -- a full replace, never a merge, so a profile that omits a name genuinely lacks
-- it (mirrors MOCK_SET_UNKNOWN_EVENTS/MOCK_SET_RESTRICTED_EVENTS above).
function MOCK_SET_BAG_INDEX_ENUM(t)
    Enum.BagIndex = {}
    for k, v in pairs(t) do
        Enum.BagIndex[k] = v
    end
end
-- ADR 0376: replace Enum.TooltipDataType's entries WHOLESALE (a spec proves the addon compares
-- against the client's own Item value, not a literal 0).
function MOCK_SET_TOOLTIP_DATA_ENUM(t)
    Enum.TooltipDataType = {}
    for k, v in pairs(t) do
        Enum.TooltipDataType[k] = v
    end
end
-- ADR 0491 H1: replace Enum.TooltipDataLineType's entries WHOLESALE (a spec proves the addon
-- compares against the client's own SellPrice value, not a literal 11).
function MOCK_SET_TOOLTIP_LINE_TYPE_ENUM(t)
    Enum.TooltipDataLineType = {}
    for k, v in pairs(t) do
        Enum.TooltipDataLineType[k] = v
    end
end
function MOCK_SET_NUM_EQUIPPED_BAG_SLOTS(n) NUM_TOTAL_EQUIPPED_BAG_SLOTS = n end
-- ADR 0334 harness addition 3: `Enum.EditModeSystem` (name -> int), staged the SAME
-- way as `Enum.BagIndex` right above -- a REAL client-wide namespace, ALWAYS a table,
-- only its entries vary per client profile (D5's system-name reverse lookup reads it).
function MOCK_SET_EDITMODE_SYSTEM_ENUM(t)
    Enum.EditModeSystem = {}
    for k, v in pairs(t) do
        Enum.EditModeSystem[k] = v
    end
end
-- Model a SIZED-BUT-EMPTY (or emptied-back-to-0 / newly-unreadable) container: size is
-- otherwise only derivable from MOCK_SET_BAG_ITEM bumping it up to a stocked slot's
-- index, so a genuinely empty container (the just-opened bank main grid before its
-- slot data streams in, or a container that stops being readable on a later visit)
-- needs this explicit setter (ADR 0333 harness addition 2).
function MOCK_SET_BAG_SIZE(bag, size)
    if not MOCK.bags[bag] then MOCK.bags[bag] = { size = size, slots = {} } end
    MOCK.bags[bag].size = size
end
-- Consumable-use lookups (ADR 0122). GetItemSpell(itemID) is the reverse lookup mapping a
-- usable item to its cast spell — (spellName, spellID) for a registered item, nil for a
-- non-usable one (a cache miss). GetItemInfo(itemID) returns the item's display name as its
-- first value (the itemName stamped on each use entry). Both nil/empty by default.
-- ADR 0352 H1: per-arm failure staging (itemID -> true makes that arm RAISE) and the MODERN arm
-- `C_Item.GetItemSpell(itemID)` -> (spellName, spellID), the same order as the legacy global.
-- Backed by its own table so a spec can stage the two arms to DIFFERENT spells.
MOCK.itemSpellsModern = {}   -- itemID -> { id = spellID, name = spellName }
MOCK.itemSpellFail = { modern = {}, legacy = {} }
function GetItemSpell(itemID)
    if MOCK.itemSpellFail.legacy[itemID] then error("GetItemSpell failed") end
    local s = MOCK.itemSpells[itemID]
    if not s then return nil end
    return s.name, s.id   -- (spellName, spellID) — Classic return order
end
C_Item.GetItemSpell = function(itemID)
    if MOCK.itemSpellFail.modern[itemID] then error("C_Item.GetItemSpell failed") end
    local s = MOCK.itemSpellsModern[itemID]
    if not s then return nil end
    return s.name, s.id
end
function MOCK_SET_ITEM_SPELL_MODERN(itemID, spellID, spellName)
    MOCK.itemSpellsModern[itemID] = { id = spellID, name = spellName }
end
-- ADR 0352 H2: make one arm ("modern" | "legacy") answer NOTHING for an item, or RAISE for it.
function MOCK_CLEAR_ITEM_SPELL(itemID, arm)
    if arm == "modern" then MOCK.itemSpellsModern[itemID] = nil else MOCK.itemSpells[itemID] = nil end
end
function MOCK_SET_ITEM_SPELL_FAIL(itemID, arm)
    MOCK.itemSpellFail[arm][itemID] = true
end
-- ADR 0352 H4: pure bag-state mutators (NO event fired; the spec fires BAG_UPDATE_DELAYED).
function MOCK_SET_BAG_COUNT(bag, slot, count) MOCK.bags[bag].slots[slot].stackCount = count end
function MOCK_CLEAR_BAG_SLOT(bag, slot) MOCK.bags[bag].slots[slot] = nil end   -- size kept
function MOCK_CONSUME(itemID, n)
    local bags = {}
    for bag in pairs(MOCK.bags) do bags[#bags + 1] = bag end
    table.sort(bags)
    for _, bag in ipairs(bags) do
        local slots = MOCK.bags[bag].slots
        local idx = {}
        for sl in pairs(slots) do idx[#idx + 1] = sl end
        table.sort(idx)
        for _, sl in ipairs(idx) do
            local it = slots[sl]
            if n > 0 and it.itemID == itemID then
                local take = math.min(n, it.stackCount)
                n = n - take
                it.stackCount = it.stackCount - take
                if it.stackCount <= 0 then slots[sl] = nil end
            end
        end
    end
end
-- ADR 0404 harness additions (the server honouring a mail take). MOCK_BAG_ADD raises the
-- carried count of an item with NO event: it stacks onto the lowest (bag, slot) already holding
-- the item, else takes the first free slot of `bag` (default 0), registering the item link.
-- MOCK_CARRIED sums the carried count of an item over every mock container.
function MOCK_BAG_ADD(itemID, qty, bag, name)
    local bags = {}
    for b in pairs(MOCK.bags) do bags[#bags + 1] = b end
    table.sort(bags)
    for _, b in ipairs(bags) do
        local slots = MOCK.bags[b].slots
        local idx = {}
        for sl in pairs(slots) do idx[#idx + 1] = sl end
        table.sort(idx)
        for _, sl in ipairs(idx) do
            if slots[sl].itemID == itemID then
                slots[sl].stackCount = slots[sl].stackCount + qty
                return
            end
        end
    end
    bag = bag or 0
    if not MOCK.bags[bag] then MOCK.bags[bag] = { size = 0, slots = {} } end
    local slot = 1
    while MOCK.bags[bag].slots[slot] do slot = slot + 1 end
    MOCK_SET_BAG_ITEM(bag, slot, itemID, qty, "|Hitem:" .. itemID .. ":0|h[" .. (name or "Item") .. "]|h")
end
function MOCK_CARRIED(itemID)
    local n = 0
    for _, b in pairs(MOCK.bags) do
        for _, it in pairs(b.slots) do
            if it.itemID == itemID then n = n + it.stackCount end
        end
    end
    return n
end
-- The server hands over ONE attachment: when the slot holds one, (if `bags`) its item and
-- quantity land in the bags BEFORE the slot is cleared; returns true when something moved.
function MOCK_TAKE_INBOX_ITEM(mailIndex, itemIndex, bags)
    local m = MOCK.inbox[mailIndex]
    local it = m and m.items[itemIndex]
    if not it then return false end
    if bags then
        local id = it.itemId
        if id == nil and it.link then id = tonumber(string.match(it.link, "|Hitem:(%d+)")) end
        if id ~= nil then MOCK_BAG_ADD(id, it.qty or 1, 0, it.name) end
    end
    m.items[itemIndex] = false
    return true
end
-- The server pays the cash leg of one mail: the header money becomes 0 and the previous
-- amount is returned (nil when there was no positive numeric money to pay).
function MOCK_CLEAR_INBOX_MONEY(mailIndex)
    local m = MOCK.inbox[mailIndex]
    if not m or type(m.money) ~= "number" or m.money <= 0 then return nil end
    local paid = m.money
    m.money = 0
    return paid
end
-- ADR 0260: 2nd return is the item's full link (nil while uncached — R7 no-fabrication).
function GetItemInfo(itemID) return MOCK.itemNames[itemID], MOCK.itemLinks[itemID] end
function MOCK_SET_ITEM_LINK(itemID, link) MOCK.itemLinks[itemID] = link end

-- ── vendor ledger surface (ADR 0337 harness additions) ───────────────────────────────────
-- Measured on the Forever beta (forever_beta_1.60.1.69913_ledger_pass.json `vendor`):
-- BuyMerchantItem(index, qty), GetMerchantItemID(index), C_MerchantFrame.GetItemInfo(index) ->
-- a TABLE {price, stackCount, hasExtendedCost, ...}, BuybackItem(index), GetBuybackItemInfo(index)
-- -> name, texture, price, quantity, ..., GetBuybackItemLink(index), C_Container.UseContainerItem
-- (does NOT remove the item), C_MerchantFrame.SellAllJunkItems()/GetNumJunkItems().
-- `GetMerchantItemInfo` is deliberately NOT defined (absent on Forever). NONE of these moves
-- money: a spec drives set_money + player_money itself. Every accessor read is counted.
MOCK.merchant = {}
MOCK.buyback = {}
MOCK.sellPrice = {}        -- itemID -> the 11th GetItemInfo return (nil = uncached)
MOCK.numJunk = 0
MOCK.vendorReads = 0
MOCK.vendorErr = false
MOCK.buyCalls = 0
MOCK.useCalls = 0
MOCK.buybackCalls = 0
MOCK.junkCalls = 0
local function _vendorRead(what)
    MOCK.vendorReads = MOCK.vendorReads + 1
    if MOCK.vendorErr then error(what .. " (mock vendor error)", 0) end
end
function MOCK_SET_MERCHANT_ITEM(index, itemId, price, stackCount, name, ext)
    MOCK.merchant[index] = { itemId = itemId, price = price, stackCount = stackCount,
                             name = name, ext = ext and true or false }
end
function MOCK_SET_BUYBACK_ITEM(index, name, price, quantity, link)
    MOCK.buyback[index] = { name = name, price = price, quantity = quantity, link = link }
end
function MOCK_SET_SELL_PRICE(itemID, v) MOCK.sellPrice[itemID] = v end
function MOCK_SET_NUM_JUNK(n) MOCK.numJunk = n end
function MOCK_SET_VENDOR_ERR(f) MOCK.vendorErr = f and true or false end
function BuyMerchantItem(index, quantity) MOCK.buyCalls = MOCK.buyCalls + 1 end
function GetMerchantItemID(index)
    _vendorRead("GetMerchantItemID")
    local m = MOCK.merchant[index]; return m and m.itemId
end
function BuybackItem(index) MOCK.buybackCalls = MOCK.buybackCalls + 1 end
function GetBuybackItemInfo(index)
    _vendorRead("GetBuybackItemInfo")
    local b = MOCK.buyback[index]; if not b then return nil end
    return b.name, "icon", b.price, b.quantity, -1, true
end
function GetBuybackItemLink(index)
    _vendorRead("GetBuybackItemLink")
    local b = MOCK.buyback[index]; return b and b.link
end
C_MerchantFrame = {
    GetItemInfo = function(index)
        _vendorRead("C_MerchantFrame.GetItemInfo")
        local m = MOCK.merchant[index]; if not m then return nil end
        return { name = m.name, price = m.price, stackCount = m.stackCount,
                 hasExtendedCost = m.ext, numAvailable = -1, isUsable = true }
    end,
    SellAllJunkItems = function() MOCK.junkCalls = MOCK.junkCalls + 1 end,
    GetNumJunkItems = function() _vendorRead("C_MerchantFrame.GetNumJunkItems"); return MOCK.numJunk end,
}
C_Container.UseContainerItem = function(bag, slot, ...) MOCK.useCalls = MOCK.useCalls + 1 end
-- The sell price rides the 11th return of BOTH item-info arms; the first two returns stay
-- whatever the arm already answered. Reads are counted (a vendor-ledger spec diffs the counter).
local _baseGetItemInfo = GetItemInfo
function GetItemInfo(itemID)
    MOCK.vendorReads = MOCK.vendorReads + 1
    local sp = MOCK.sellPrice[itemID]
    if sp == nil then return _baseGetItemInfo(itemID) end
    local name, link = _baseGetItemInfo(itemID)
    return name, link, nil, nil, nil, nil, nil, nil, nil, nil, sp
end
local _baseCItemGetItemInfo = C_Item.GetItemInfo
C_Item.GetItemInfo = function(id)
    MOCK.vendorReads = MOCK.vendorReads + 1
    local sp = MOCK.sellPrice[id]
    if sp == nil then return _baseCItemGetItemInfo(id) end
    local name, link = _baseCItemGetItemInfo(id)
    return name, link, nil, nil, nil, nil, nil, nil, nil, nil, sp
end

-- ── item facts (ADR 0412 harness addition) ─────────────────────────────────────────────────
-- `C_Item.GetItemInfo` / `GetItemInfo` answer the 12 positional returns for an id a spec staged
-- through `set_item_facts`: name, link, rarity, itemLevel, itemMinLevel, itemType, itemSubType,
-- itemStackCount, itemEquipLoc, itemTexture, sellPrice, classID. The slots the walk must NOT read
-- carry decoy values (rarity 55, texture 77, classID 66) so an off-by-one read shows. A nil fact
-- is a nil slot; an id staged through `set_item_facts_error` raises. Checked FIRST (outermost).
MOCK.itemFacts = {}
MOCK.itemFactsErr = {}
function MOCK_SET_ITEM_FACTS(id, itemLevel, minLevel, stack, sellPrice)
    MOCK.itemFacts[id] = { itemLevel = itemLevel, minLevel = minLevel, stack = stack,
                           sellPrice = sellPrice }
    MOCK.itemFactsErr[id] = nil
end
function MOCK_SET_ITEM_FACTS_ERROR(id) MOCK.itemFactsErr[id] = true end
local function _factsRow(id)
    if MOCK.itemFactsErr[id] then error("GetItemInfo (mock item facts error)", 0) end
    return MOCK.itemFacts[id]
end
local function _factsName(id)
    local meta = MOCK.itemMeta and MOCK.itemMeta[id]
    return (meta and meta.name) or MOCK.itemNames[id]
end
local _prevGetItemInfo = GetItemInfo
function GetItemInfo(id)
    local f = _factsRow(id)
    if not f then return _prevGetItemInfo(id) end
    return _factsName(id), MOCK.itemLinks[id], 55, f.itemLevel, f.minLevel, "DecoyType",
           "DecoySubType", f.stack, "INVTYPE_DECOY", 77, f.sellPrice, 66
end
local _prevCItemGetItemInfo = C_Item.GetItemInfo
C_Item.GetItemInfo = function(id)
    local f = _factsRow(id)
    if not f then return _prevCItemGetItemInfo(id) end
    return _factsName(id), MOCK.itemLinks[id], 55, f.itemLevel, f.minLevel, "DecoyType",
           "DecoySubType", f.stack, "INVTYPE_DECOY", 77, f.sellPrice, 66
end

-- ── C_Item.GetItemInfo call log (ADR 0462 harness addition) ───────────────────────────────
-- The OUTERMOST layer over every item-info arm above: records the FIRST argument (an item id or
-- a link string; `n` counts calls so a nil argument still takes a slot) of every
-- `C_Item.GetItemInfo` call the addon makes, in call order, BEFORE delegating (so a call that
-- raises is logged too). A spec reads it through `WowAddon.item_info_calls()` to prove which
-- key (link or id) a read used.
MOCK.itemInfoCalls = { n = 0 }
local _loggedCItemGetItemInfo = C_Item.GetItemInfo
C_Item.GetItemInfo = function(id, ...)
    local log = MOCK.itemInfoCalls
    log.n = log.n + 1
    log[log.n] = id
    return _loggedCItemGetItemInfo(id, ...)
end
function MOCK_RESET_ITEM_INFO_CALLS() MOCK.itemInfoCalls = { n = 0 } end

-- ── sent-mail ledger surface (ADR 0337 harness additions) ────────────────────────────────
-- Measured on the Forever beta (forever_beta_1.60.1.69913_ledger_pass.json `mail_sent`):
-- SendMail(recipient, subject, body[, replyID]) is a post-hooked global; GetSendMailMoney(),
-- GetSendMailCOD(), GetSendMailPrice() and GetSendMailItem(i) -> name, itemID, texture, count,
-- quality still answer inside the post-hook. The send frame is cleared by the client when the
-- mail is confirmed (MAIL_SEND_SUCCESS) or fails (MAIL_FAILED), which the mock models in
-- MOCK_MAIL_CLEAR_FRAME (called by the python success / failed helpers before the event fires),
-- so a read AFTER the confirm sees an emptied frame. `ATTACHMENTS_MAX_SEND` is the client's
-- constant (12, MailFrame.lua:4). Every accessor read is counted. Staged values may be the
-- secret sentinel, nil (the "__mock_nil__" marker) or raise (`raises` is a set of "all",
-- "money", "cod", "price", "item" or "item:<slot>").
ATTACHMENTS_MAX_SEND = 12
MOCK.mailNil = "__mock_nil__"
MOCK.mailFrame = { money = 0, cod = 0, price = 30, items = {}, raises = {} }
MOCK.mailSendCalls = {}
MOCK.mailSentReads = 0
local function _mailRead(what, key)
    MOCK.mailSentReads = MOCK.mailSentReads + 1
    local r = MOCK.mailFrame.raises
    if r.all or r[what] or (key ~= nil and r[what .. ":" .. key]) then
        error(what .. " (mock send-mail error)", 0)
    end
end
local function _mailVal(v)
    if v == MOCK.mailNil then return nil end
    return v
end
function MOCK_SET_SEND_MAIL(money, cod, price, items, raises)
    MOCK.mailFrame = { money = money, cod = cod, price = price, items = items, raises = raises }
end
function MOCK_MAIL_CLEAR_FRAME()
    MOCK.mailFrame = { money = 0, cod = 0, price = 30, items = {}, raises = MOCK.mailFrame.raises }
end
function SendMail(recipient, subject, body, replyID)
    MOCK.mailSendCalls[#MOCK.mailSendCalls + 1] = { r = recipient, s = subject, b = body }
end
function GetSendMailMoney() _mailRead("money"); return _mailVal(MOCK.mailFrame.money) end
function GetSendMailCOD() _mailRead("cod"); return _mailVal(MOCK.mailFrame.cod) end
function GetSendMailPrice() _mailRead("price"); return _mailVal(MOCK.mailFrame.price) end
function GetSendMailItem(i)
    _mailRead("item", i)
    local slot = MOCK.mailFrame.items[i]
    if not slot then return nil end
    return "Item", _mailVal(slot[1]), "icon", _mailVal(slot[2]), 1
end

-- Location API the addon's currentLocation() reads (ADR 0097 / 0112). All return the MOCK
-- fields, which default to nil — so currentLocation() yields all-nil with no location set,
-- preserving the pre-0112 default behaviour for existing session/dungeon specs.
function GetRealZoneText() return MOCK.zone end
function GetSubZoneText() return MOCK.subzone end
C_Map = {
    GetBestMapForUnit = function(unit)
        if MOCK.mapSecret then return MOCK.SECRET_VALUE end   -- ADR 0336: secret map toggle
        return MOCK.mapid
    end,
    GetPlayerMapPosition = function(mapid, unit)
        -- Return nil (no position object) when coords are unset, so currentLocation()
        -- yields nil coords — the in-instance / teardown case.
        if MOCK.x == nil or MOCK.y == nil then return nil end
        local x, y = MOCK.x, MOCK.y
        return { GetXY = function(self) return x, y end }
    end,
}

-- ── Map exploration (ADR 0395 harness addition) ──────────────────────────────
-- The world-map data the exploration walk reads, modelled on the Forever beta UI source
-- (MapDocumentation.lua:80,198-213,696-705; MapExplorationDocumentation.lua:27-41,55-79):
-- `C_Map.GetFallbackWorldMapID()`, `C_Map.GetMapChildrenInfo(uiMapID, mapType, allDescendants)`
-- (answers the staged zones ONLY when asked as (fallback, Enum.UIMapType.Zone, true), else {}),
-- and `C_MapExplorationInfo.GetExploredMapTextures(uiMapID)` (the CURRENT staged answer; a
-- re-stage REPLACES it; an unstaged map answers {}). Existence-gated per client profile via
-- _TOGGLABLE_API below. Every call is logged so a spec can pin the zone set and the walk count.
Enum.UIMapType = { Cosmic = 0, World = 1, Continent = 2, Zone = 3, Dungeon = 4, Micro = 5,
                   Orphan = 6 }
MOCK.explore = { fallback = 947, zones = {}, zonesMode = nil, textures = {}, textureMode = {},
                 textureCalls = {}, childrenCalls = {} }
C_Map.GetFallbackWorldMapID = function() return MOCK.explore.fallback end
C_Map.GetMapChildrenInfo = function(mapID, mapType, allDescendants)
    local e = MOCK.explore
    e.childrenCalls[#e.childrenCalls + 1] = { mapID, mapType, allDescendants }
    if e.zonesMode == "nil" then return nil end
    if e.zonesMode == "error" then error("MOCK_MAP_CHILDREN_ERROR", 0) end
    if mapID ~= e.fallback or mapType ~= Enum.UIMapType.Zone or allDescendants ~= true then
        return {}
    end
    return e.zones
end
C_MapExplorationInfo = {
    GetExploredMapTextures = function(uiMapID)
        local e = MOCK.explore
        e.textureCalls[#e.textureCalls + 1] = uiMapID
        local mode = e.textureMode[uiMapID]
        if mode == "nil" then return nil end
        if mode == "error" then error("MOCK_EXPLORED_TEXTURES_ERROR", 0) end
        if mode == "secret" then return MOCK.SECRET_VALUE end
        return e.textures[uiMapID] or {}
    end,
}
function MOCK_SET_EXPLORE_ZONES(fallback, zones, mode)
    MOCK.explore.fallback = fallback
    MOCK.explore.zones = zones or {}
    MOCK.explore.zonesMode = mode
end
function MOCK_SET_EXPLORED_TEXTURES(uiMapID, list, mode)
    MOCK.explore.textures[uiMapID] = list
    MOCK.explore.textureMode[uiMapID] = mode
end
function MOCK_EXPLORE_CALLS() return MOCK.explore.textureCalls, MOCK.explore.childrenCalls end
function MOCK_RESET_EXPLORE_CALLS()
    MOCK.explore.textureCalls = {}
    MOCK.explore.childrenCalls = {}
end

-- ── Loot window (ADR 0336 loot ledger) ───────────────────────────────────────
-- The five loot accessors, measured on the Forever beta (forever_beta_1.60.1.69913_ledger_pass.json
-- `loot`): GetLootSlotInfo -> icon, name, quantity, currencyID, quality, locked, isQuestItem,
-- questID, isActive, isCoin; GetLootSourceInfo -> FLATTENED guid, qty pairs. A CLEARED slot answers
-- nothing from every accessor (that is why the addon must snapshot at LOOT_OPENED), and nothing
-- answers outside an open window. All five are togglable API (forever.json lists them).
MOCK.loot = nil             -- the open window: { slots = {...}, cleared = { [i] = true } }
MOCK.lootSecret = {}        -- field -> true: that value comes back as MOCK.SECRET_VALUE
MOCK.lootErr = {}           -- accessor name -> true: that accessor raises
MOCK.lootApiReads = 0       -- every loot accessor call, counted (the "inert means no reads" spec)
local function _lootEnter(name)
    MOCK.lootApiReads = MOCK.lootApiReads + 1
    if MOCK.lootErr[name] then error(name .. " (mock loot error)", 0) end
end
local function _lootLive(i)
    local w = MOCK.loot
    if not w or type(i) ~= "number" or w.cleared[i] then return nil end
    return w.slots[i]
end
function GetNumLootItems()
    _lootEnter("GetNumLootItems")
    local w = MOCK.loot
    return w and #w.slots or 0
end
function GetLootSlotType(i)
    _lootEnter("GetLootSlotType")
    local s = _lootLive(i)
    if not s then return end
    if MOCK.lootSecret.slot_type then return MOCK.SECRET_VALUE end
    return s.type
end
function GetLootSlotInfo(i)
    _lootEnter("GetLootSlotInfo")
    local s = _lootLive(i)
    if not s then return end
    local qty = s.quantity
    if MOCK.lootSecret.slot_qty then qty = MOCK.SECRET_VALUE end
    return s.icon, s.name, qty, s.currencyID, s.quality, s.locked, s.isQuestItem,
           s.questID, s.isActive, s.isCoin
end
function GetLootSlotLink(i)
    _lootEnter("GetLootSlotLink")
    local s = _lootLive(i)
    if not s then return end
    if MOCK.lootSecret.link and s.link ~= nil then return MOCK.SECRET_VALUE end
    return s.link
end
function GetLootSourceInfo(i)
    _lootEnter("GetLootSourceInfo")
    local s = _lootLive(i)
    if not s or not s.sources then return end
    local flat = {}
    for _, p in ipairs(s.sources) do
        flat[#flat + 1] = MOCK.lootSecret.source_guid and MOCK.SECRET_VALUE or p.guid
        flat[#flat + 1] = MOCK.lootSecret.source_qty and MOCK.SECRET_VALUE or p.qty
    end
    return unpack(flat, 1, #s.sources * 2)
end
function MOCK_LOOT_STAGE(slots) MOCK.loot = { slots = slots, cleared = {} } end
function MOCK_LOOT_CLEAR(i)
    if MOCK.loot and type(i) == "number" then MOCK.loot.cleared[i] = true end
end
function MOCK_LOOT_TEARDOWN() MOCK.loot = nil end
function MOCK_LOOT_SECRET(field, flag) MOCK.lootSecret[field] = flag and true or nil end
function MOCK_LOOT_ERR(name, flag) MOCK.lootErr[name] = flag and true or nil end

-- ADR 0430 (rolled loot slot): GetLootRollItemLink(rollID), the roll's item link. Staged per roll
-- id from Python (`Addon.start_loot_roll`); nil for an unstaged id. A staged value may be a
-- string, nil, MOCK.SECRET_VALUE, or the sentinel "__error__" (the call raises). Togglable
-- (`absent_api=("GetLootRollItemLink",)`); Forever lists it, Era does not.
MOCK.rollLinks = {}
function MOCK_ROLL_ITEM(rollID, link) MOCK.rollLinks[rollID] = link end
function GetLootRollItemLink(rollID)
    local v = MOCK.rollLinks[rollID]
    if v == "__error__" then error("GetLootRollItemLink (mock roll error)", 0) end
    return v
end

-- Crafting-frame reads the UNIT_SPELLCAST_SUCCEEDED craft handler queries (ADR 0121).
-- All return nil while the corresponding frame is closed (MOCK.tradeskill / MOCK.craft
-- nil), so a cast with no craft frame open reads no product → the handler skips. The
-- reagent name is parsed out of the reagent link ([Name]) so it matches what the ingest
-- resolves. GetTradeSkillReagentInfo returns (name, texture, reqCount, playerCount) — the
-- authentic Classic order — and Get*NumMade returns (min, max), the handler using the
-- FIRST return. Only the SELECTION/PRODUCT/REAGENT reads are mocked; the recipe-list
-- enumeration APIs (GetNumTradeSkills/GetTradeSkillInfo/GetNumCrafts/GetCraftInfo) are
-- deliberately UNDEFINED so the ADR 0038 recipe capture stays a no-op (no regression).
local function _linkName(link)
    return link and link:match("|h%[(.-)%]|h") or nil
end
function GetTradeSkillLine()
    return MOCK.tradeskill and MOCK.tradeskill.profession or nil
end
function GetTradeSkillSelectionIndex()
    return MOCK.tradeskill and MOCK.tradeskill.selection or nil
end
function GetTradeSkillItemLink(i)
    local ts = MOCK.tradeskill; if not ts then return nil end
    local r = ts.recipes[i]; return r and r.productLink or nil
end
function GetTradeSkillNumMade(i)
    local ts = MOCK.tradeskill; if not ts then return nil end
    local r = ts.recipes[i]; if not r then return nil end
    local q = r.productQty or 1
    return q, q   -- (minMade, maxMade) — handler reads the first return
end
function GetTradeSkillNumReagents(i)
    local ts = MOCK.tradeskill; if not ts then return nil end
    local r = ts.recipes[i]; if not r then return nil end
    return #r.reagents
end
function GetTradeSkillReagentInfo(i, j)
    local ts = MOCK.tradeskill; if not ts then return nil end
    local r = ts.recipes[i]; if not r then return nil end
    local g = r.reagents[j]; if not g then return nil end
    return _linkName(g.link), "texture", g.req, 99   -- name, texture, reqCount, playerCount
end
function GetTradeSkillReagentItemLink(i, j)
    local ts = MOCK.tradeskill; if not ts then return nil end
    local r = ts.recipes[i]; if not r then return nil end
    local g = r.reagents[j]; return g and g.link or nil
end
function GetCraftDisplaySkillLine()
    return MOCK.craft and MOCK.craft.profession or nil
end
function GetCraftSelectionIndex()
    return MOCK.craft and MOCK.craft.selection or nil
end
-- ADR 0269 D4: synthesize an ENCHANT link from the recipe's OWN spellId/name at call
-- time — never return a stored item-link (today's pre-0269 behaviour, `r.productLink`
-- verbatim). This mirrors the live probe (2026-08-04): every Craft-frame entry, including
-- the four that genuinely create items, answers an `|Henchant:<spell>|h[<name>]|h` link,
-- which the addon's `itemIdFromLink` (matches `|Hitem:` only) can never parse. No spec can
-- hand this mock a `|Hitem:` link — `product_id` has no bearing on what this returns.
function GetCraftItemLink(i)
    local cf = MOCK.craft; if not cf then return nil end
    local r = cf.recipes[i]; if not r then return nil end
    return "|Henchant:" .. tostring(r.spellId or 0) .. "|h[" .. (r.name or "") .. "]|h"
end
-- ADR 0269 D4 point 3: DEFINED (not absent), returns nil for every index — matching the
-- live probe's finding that the API exists but answers nil to addon callers. The counter
-- is a call-count SPY (D4 point 4): because the return is unconditionally nil, no
-- return-value assertion could ever detect a future re-introduced
-- `... or spellIdFromLink(GetCraftRecipeLink(i))` fallback (D1: the call must be DELETED,
-- not kept as a dead fallback) — only counting invocations can.
MOCK.craftRecipeLinkCalls = 0
function GetCraftRecipeLink(i)
    MOCK.craftRecipeLinkCalls = MOCK.craftRecipeLinkCalls + 1
    return nil
end
function GetCraftNumMade(i)
    local cf = MOCK.craft; if not cf then return nil end
    local r = cf.recipes[i]; if not r then return nil end
    return r.productQty or 1
end
function GetCraftNumReagents(i)
    local cf = MOCK.craft; if not cf then return nil end
    local r = cf.recipes[i]; if not r then return nil end
    return #r.reagents
end
function GetCraftReagentInfo(i, j)
    local cf = MOCK.craft; if not cf then return nil end
    local r = cf.recipes[i]; if not r then return nil end
    local g = r.reagents[j]; if not g then return nil end
    return _linkName(g.link), "texture", g.req, 99   -- name, texture, reqCount, playerCount
end
function GetCraftReagentItemLink(i, j)
    local cf = MOCK.craft; if not cf then return nil end
    local r = cf.recipes[i]; if not r then return nil end
    local g = r.reagents[j]; return g and g.link or nil
end

-- Recipe-ENUMERATION surfaces (ADR 0038 captureRecipes / ADR 0268 D4 guard-symmetry).
-- Distinct from the SELECTION+product/reagent reads the craft-event handler (ADR 0121/
-- 0268 D1) uses on the SAME MOCK.tradeskill/MOCK.craft tables above — these additional
-- getters expose the FULL recipe list each frame's captureRecipes() enumeration walks.
-- Reusing the existing recipe tables means `open_tradeskill()`/`open_craft()` (already
-- used to drive the craft-event tests) also drive these enumeration reads, with no new
-- Python-side recipe-staging method needed. Recipe *names* are recovered from each
-- recipe's product link (`_linkName`), matching what `_load_recipes` encodes there.
function GetNumTradeSkills()
    local ts = MOCK.tradeskill; if not ts then return 0 end
    return #ts.recipes
end
function GetTradeSkillInfo(i)
    local ts = MOCK.tradeskill; if not ts then return nil end
    local r = ts.recipes[i]; if not r then return nil end
    return _linkName(r.productLink) or "Recipe", nil   -- name, skillType (never "header")
end
function GetNumCrafts()
    local cf = MOCK.craft; if not cf then return 0 end
    return #cf.recipes
end
function GetCraftInfo(i)
    local cf = MOCK.craft; if not cf then return nil end
    local r = cf.recipes[i]; if not r then return nil end
    -- ADR 0269: prefer the recipe's own `name` (set whenever `product_id` is absent, i.e.
    -- a pure enchant with no product link to recover a name from); falls back to the
    -- product-link-derived name for pre-0269 fixtures that only set `product_id`.
    return r.name or _linkName(r.productLink) or "Recipe", "texture", nil   -- name, subText, craftType
end

-- Unified C_TradeSkillUI recipe-ENUMERATION path (ADR 0038 modern path; ADR 0268 D4
-- guard target). A SEPARATE mock table (MOCK.tradeSkillUI) from the legacy
-- GetTradeSkillLine()/MOCK.tradeskill model above, so a spec can stage the modern path
-- without disturbing the legacy SELECTION/product mocks the craft-event tests use.
-- GetRecipeItemLink is deliberately left undefined (existence-guarded in the addon), so
-- a captured recipe's `item` defaults to 0 — minimal fidelity, sufficient for the D4
-- guard-symmetry property this mock exists to test.
-- {id, learned, name, professionId?} — `professionId` models the recipe's OWNING
-- profession (ADR 0331 D3 amendment: `C_TradeSkillUI.IsRecipeInSkillLine`'s truth
-- source); omitted (nil), a recipe is treated as owned by whichever profession is
-- CURRENTLY staged in `MOCK.baseProfessionInfo` at call time (so every pre-amendment
-- spec that never sets it keeps behaving as "owned by the open profession").
MOCK.tradeSkillUI = nil   -- nil = closed/never opened; {profession=, recipes={ {id,learned,name,professionId?}, … }}
function MOCK_OPEN_TRADESKILLUI(profession, recipes)
    MOCK.tradeSkillUI = { profession = profession, recipes = recipes or {} }
end
function MOCK_CLOSE_TRADESKILLUI() MOCK.tradeSkillUI = nil end
-- Open-profession fallback source (ADR 0331 D3): the struct
-- `C_TradeSkillUI.GetBaseProfessionInfo()` answers, MEASURED to read a professionName of
-- "" / professionID 0 with NO profession window open (the exact struct the fixed
-- capture must treat as it treats an unknown profession today, and write nothing).
-- `Addon.set_base_profession_info` passes a dict verbatim (so a spec can omit
-- `professionName` entirely, modelling a struct missing that key) or `None` to make the
-- accessor answer nil outright.
MOCK.baseProfessionInfo = {
    professionName = "", professionID = 0, skillLevel = 0, maxSkillLevel = 0,
    isPrimaryProfession = false, expansionName = "", skillModifier = 0, sourceCounter = 0,
}
function MOCK_SET_BASE_PROFESSION_INFO(struct) MOCK.baseProfessionInfo = struct end
-- ADR 0331 D3 amendment: `IsRecipeInSkillLine` call-through spy count is not needed (its
-- truth is asserted on directly), but `IsRecipeInBaseSkillLine` IS spied on -- the
-- amendment measured it false for every recipe and "not used"; a guard spec proves the
-- fixed capture never even consults it.
MOCK.isRecipeInBaseSkillLineCalls = 0
-- ADR 0349 H1: `C_TradeSkillUI.GetProfessionInfoByRecipeID(recipeID)`. Answers the staged
-- value for that id (MOCK.recipeProfessions; MOCK_NIL_ANSWER = answer nil outright), raises
-- when the id is in MOCK.recipeProfessionErrors, and otherwise answers the MEASURED
-- non-recipe struct (forever_beta_1.60.1.70205_capture_probe.json `recipe_id_sweep`: every
-- field zeroed, professionName "", NO parentProfessionName). Every call is recorded.
MOCK_NIL_ANSWER = {}
MOCK.recipeProfessions = {}
MOCK.recipeProfessionErrors = {}
MOCK.recipeProfessionCalls = {}
local function _nonRecipeProfessionInfo()
    return {
        isPrimaryProfession = false, expansionName = "", professionID = 0,
        professionName = "", maxSkillLevel = 0, sourceCounter = 0,
        skillModifier = 0, skillLevel = 0,
    }
end
-- ADR 0443 D1: the window-kind accessors. Each answers the staged tuple verbatim (default a
-- single `false`; `IsTradeSkillLinked` is the one the client gives a second value, staged
-- explicitly by a spec that cares). Existence-gated through `_TOGGLABLE_API` + the profile.
MOCK.tsWindow = {
    linked = { n = 2, false, nil }, guild = { n = 1, false }, npc = { n = 1, false },
}
function MOCK_SET_TS_WINDOW_KIND(kind, ...)
    MOCK.tsWindow[kind] = { n = select("#", ...), ... }
end
-- ADR 0688 harness addition: `C_TradeSkillUI.GetTradeSkillTexture(professionID)` answers the
-- texture staged for that id (`Addon.set_trade_skill_texture`), nil when unstaged; every call is
-- recorded (the id as passed, nil included, as `{ id = ... , n = 1 }` entries) for a spec.
MOCK.tradeSkillTextures = {}
MOCK.tradeSkillTextureCalls = {}
C_TradeSkillUI = {
    GetTradeSkillTexture = function(professionID)
        MOCK.tradeSkillTextureCalls[#MOCK.tradeSkillTextureCalls + 1] = { id = professionID }
        if professionID == nil then return nil end
        return MOCK.tradeSkillTextures[professionID]
    end,
    IsTradeSkillLinked = function()
        local t = MOCK.tsWindow.linked
        return unpack(t, 1, t.n)
    end,
    IsTradeSkillGuild = function()
        local t = MOCK.tsWindow.guild
        return unpack(t, 1, t.n)
    end,
    IsNPCCrafting = function()
        local t = MOCK.tsWindow.npc
        return unpack(t, 1, t.n)
    end,
    GetProfessionInfoByRecipeID = function(recipeID)
        MOCK.recipeProfessionCalls[#MOCK.recipeProfessionCalls + 1] = { id = recipeID }
        if recipeID ~= nil and MOCK.recipeProfessionErrors[recipeID] then
            error("GetProfessionInfoByRecipeID failed")
        end
        local staged = recipeID ~= nil and MOCK.recipeProfessions[recipeID] or nil
        if staged == MOCK_NIL_ANSWER then return nil end
        if staged ~= nil then return staged end
        return _nonRecipeProfessionInfo()
    end,
    GetTradeSkillLine = function()
        local t = MOCK.tradeSkillUI
        if not t then return nil, nil end
        return nil, t.profession   -- (id, name) — the addon reads only the 2nd return
    end,
    GetAllRecipeIDs = function()
        local t = MOCK.tradeSkillUI
        local ids = {}
        if not t then return ids end
        for _, r in ipairs(t.recipes) do ids[#ids + 1] = r.id end
        return ids
    end,
    GetRecipeInfo = function(recipeID)
        local t = MOCK.tradeSkillUI; if not t then return nil end
        for _, r in ipairs(t.recipes) do
            if r.id == recipeID then return { learned = r.learned, name = r.name } end
        end
        return nil
    end,
    GetBaseProfessionInfo = function() return MOCK.baseProfessionInfo end,
    -- ADR 0331 D3 amendment: true iff `recipeID`'s OWNING profession (its staged
    -- `professionId`, defaulting to whichever profession is currently staged in
    -- `MOCK.baseProfessionInfo`) equals `skillLineID`. Measured true for every recipe of
    -- the open profession and false for a stale one carried over from a prior window.
    IsRecipeInSkillLine = function(recipeID, skillLineID)
        local t = MOCK.tradeSkillUI; if not t then return false end
        for _, r in ipairs(t.recipes) do
            if r.id == recipeID then
                local owner = r.professionId
                if owner == nil then
                    owner = MOCK.baseProfessionInfo and MOCK.baseProfessionInfo.professionID
                end
                return owner == skillLineID
            end
        end
        return false
    end,
    -- ADR 0331 D3 amendment: measured FALSE for every recipe on Forever and explicitly
    -- "not used" by the fixed capture; this spy only counts calls so a spec can pin that
    -- the fixed capture never consults it.
    IsRecipeInBaseSkillLine = function(recipeID, skillLineID)
        MOCK.isRecipeInBaseSkillLineCalls = MOCK.isRecipeInBaseSkillLineCalls + 1
        return false
    end,
}

-- Cursor (ADR 0125/0268 D2, rebuilt by ADR 0351 D4 from the Forever 70205 measurement,
-- tests/client_profiles/measurements/forever_beta_1.60.1.70205_capture_probe.json).
-- The mock answers ONLY what the client answers:
--   * GetCursorInfo() -> ("item", id, link) for an item: exactly THREE values, never a count.
--   * C_Container.PickupContainerItem / SplitContainerItem load the cursor from a bag slot.
--     Each fires CURSOR_CHANGED(false,1,0,0) BEFORE the cursor is loaded and before any
--     post-hook runs, all inside one GetTime() frame. The cursor's ItemLocation
--     (C_Cursor.GetCursorItem) points at the SOURCE slot, which keeps its full stack, so
--     C_Item.GetStackCount on it reads the source stack (20 for a split of 10 off 20).
--   * a pickup that puts down what the cursor holds fires CURSOR_CHANGED(true,0,1,0); a swap
--     fires (false,1,1,0) (CONSTRUCTED: no swap payload was measured, ADR 0351 R3).
--   * DeleteCursorItem()/ClearCursor() empty the cursor and fire CURSOR_CHANGED(true,0,1,0)
--     BEFORE their post-hooks. The destroyed items leave the source slot only at the next
--     cursor call or frame (the client moves bag counts at the BAG_UPDATE that follows).
--   * the cursor holds the item for the whole life of the delete dialog: DELETE_ITEM_CONFIRM
--     (fired by a spec via Addon.confirm_delete) does NOT touch the cursor.
-- Specs never advance GetTime() inside a mocked call (R1).
MOCK.cursor = nil           -- {infoType, id, link, count, loc={bag,slot}|nil, locMode}
MOCK.cursorLog = {}         -- ordered {kind, gt, args} entries, for ordering specs
MOCK.pendingBagRemoval = nil
local function _slotAt(bag, slot)
    local b = MOCK.bags[bag]
    return b and b.slots[slot] or nil
end
MOCK.muteCursor = false     -- a spec can silence the mock's own CURSOR_CHANGED (escape hatch)
local function _emitCursorChanged(...)
    if MOCK.muteCursor then return end
    MOCK.cursorLog[#MOCK.cursorLog + 1] = { kind = "CURSOR_CHANGED", gt = GetTime(),
                                            args = { ... }, n = select("#", ...) }
    FIRE("CURSOR_CHANGED", ...)
end
local function _flushBagRemoval()
    local p = MOCK.pendingBagRemoval
    MOCK.pendingBagRemoval = nil
    if not p or type(p.n) ~= "number" then return end
    local s = _slotAt(p.bag, p.slot)
    if s then
        s.stackCount = s.stackCount - p.n
        if s.stackCount <= 0 then MOCK.bags[p.bag].slots[p.slot] = nil end
    end
end
local function _linkOf(id, link) return link or ("|Hitem:%d:0|h[Item]|h"):format(id) end
local function _loadFromSlot(bag, slot, s, count)
    _emitCursorChanged(false, 1, 0, 0)
    MOCK.cursor = { infoType = "item", id = s.itemID, link = _linkOf(s.itemID, s.hyperlink),
                    count = count, loc = { bag = bag, slot = slot }, locMode = "bag" }
end
local function _leaveSource(c)
    if c.loc and type(c.count) == "number" then
        local s = _slotAt(c.loc.bag, c.loc.slot)
        if s then
            s.stackCount = s.stackCount - c.count
            if s.stackCount <= 0 then MOCK.bags[c.loc.bag].slots[c.loc.slot] = nil end
        end
    end
end
local function _putDown(bag, slot)
    local c = MOCK.cursor
    if c.loc and c.loc.bag == bag and c.loc.slot == slot then
        MOCK.cursor = nil; _emitCursorChanged(true, 0, 1, 0); return
    end
    local d = _slotAt(bag, slot)
    if d == nil then
        _leaveSource(c); MOCK.cursor = nil
        MOCK_SET_BAG_ITEM(bag, slot, c.id, c.count, c.link)
        _emitCursorChanged(true, 0, 1, 0)
    elseif d.itemID == c.id then
        _leaveSource(c); MOCK.cursor = nil
        d.stackCount = d.stackCount + c.count
        _emitCursorChanged(true, 0, 1, 0)
    else
        _leaveSource(c)
        local old = { id = d.itemID, link = d.hyperlink, n = d.stackCount }
        MOCK.bags[bag].slots[slot] = { itemID = c.id, stackCount = c.count, hyperlink = c.link }
        MOCK.cursor = { infoType = "item", id = old.id, link = _linkOf(old.id, old.link),
                        count = old.n, loc = { bag = bag, slot = slot }, locMode = "bag" }
        _emitCursorChanged(false, 1, 1, 0)
    end
end

function GetCursorInfo()
    local c = MOCK.cursor
    if not c then return nil end
    return c.infoType, c.id, c.link
end
function MOCK_SET_CURSOR(infoType, id, link)
    MOCK.cursor = { infoType = infoType, id = id, link = link, locMode = "none" }
end
function MOCK_CLEAR_CURSOR() MOCK.cursor = nil end
-- A cursor loaded WITHOUT a hooked call: with or without the CURSOR_CHANGED event, with or
-- without a source slot (nil bag: no ItemLocation at all).
function MOCK_RAW_LOAD_CURSOR(id, link, count, bag, slot, event, oldType)
    if event then _emitCursorChanged(false, 1, oldType or 0, 0) end
    if bag then MOCK_SET_BAG_ITEM(bag, slot, id, count, link) end
    MOCK.cursor = { infoType = "item", id = id, link = _linkOf(id, link), count = count,
                    loc = bag and { bag = bag, slot = slot } or nil,
                    locMode = bag and "bag" or "none" }
end
function MOCK_SET_CURSOR_LOCATION(bag, slot, mode)
    local c = MOCK.cursor
    c.loc = bag and { bag = bag, slot = slot } or nil
    c.locMode = mode or "bag"
end
function MOCK_SET_CURSOR_IDENTITY(id, link)
    MOCK.cursor.id = id
    MOCK.cursor.link = _linkOf(id, link)
end
function MOCK_FIRE_CURSOR_CHANGED(...) _emitCursorChanged(...) end

function ClearCursor()
    _flushBagRemoval()
    if MOCK.cursor == nil then return end
    MOCK.cursor = nil
    _emitCursorChanged(true, 0, 1, 0)
end
function DeleteCursorItem()
    _flushBagRemoval()
    local c = MOCK.cursor
    if c == nil then return end
    MOCK.cursor = nil
    if c.loc then MOCK.pendingBagRemoval = { bag = c.loc.bag, slot = c.loc.slot, n = c.count } end
    _emitCursorChanged(true, 0, 1, 0)
end
C_Container.PickupContainerItem = function(bag, slot)
    _flushBagRemoval()
    if MOCK.cursor == nil then
        local s = _slotAt(bag, slot)
        if not s then return end
        _loadFromSlot(bag, slot, s, s.stackCount)
    elseif MOCK.cursor.infoType == "item" then
        _putDown(bag, slot)
    end
end
-- Deliberately NO amount validation: the real call's argument checking is unmeasured, so a
-- spec can hand the addon any amount and the addon must not trust it.
C_Container.SplitContainerItem = function(bag, slot, amount)
    _flushBagRemoval()
    if MOCK.cursor ~= nil then return end
    local s = _slotAt(bag, slot)
    if not s then return end
    _loadFromSlot(bag, slot, s, amount)
end
function MOCK_ADVANCE_FRAME_FLUSH() _flushBagRemoval() end

C_Cursor = {
    GetCursorItem = function()
        local c = MOCK.cursor
        if not c or c.infoType ~= "item" or c.locMode == "none" then return nil end
        if c.locMode == "equip" or not c.loc then
            return { _bag = nil, _slot = nil, GetBagAndSlot = function() return nil end,
                     IsValid = function() return true end }
        end
        local bag, slot = c.loc.bag, c.loc.slot
        return { _bag = bag, _slot = slot,
                 GetBagAndSlot = function() return bag, slot end,
                 IsValid = function() return true end }
    end,
}
-- Measured (forever_beta_1.60.1.70205_capture_probe.json): the real client RAISES
-- "bad argument #1 ... Usage: local stackCount = C_Item.GetStackCount(itemLocation)" for a
-- missing location and for a location naming an empty slot; it never answers nil.
C_Item.GetStackCount = function(loc)
    local s = type(loc) == "table" and loc._bag ~= nil and _slotAt(loc._bag, loc._slot)
    if not s then
        error("bad argument #1 to '?' (Usage: local stackCount = C_Item.GetStackCount(itemLocation))")
    end
    return s.stackCount
end

-- ── error-isolation guard spies (ADR 0331 D1) ────────────────────────────────
-- `geterrorhandler()` is the REAL client's own global: the guard helper the addon adds
-- hands a caught error to it, matching the "reports the error exactly as it does today"
-- promise. The mock's default handler RECORDS the message (instead of formatting it to
-- a real chat frame) so a spec can assert on it directly; `print` is likewise overridden
-- to RECORD (not just emit to stdout) for the "geterrorhandler absent -> printed"
-- fallback path. `Addon.set_error_handler(mode)` selects between FOUR shapes: "present"
-- (the default — geterrorhandler exists and answers the recording handler), "absent"
-- (geterrorhandler itself is nil — no accessor to call at all), "returns_nil"
-- (geterrorhandler exists but answers no handler), and "raises" (geterrorhandler exists
-- and answers a handler that ITSELF errors — the doubly-broken case D1's guard must
-- still survive).
MOCK.errorHandlerCalls = {}
MOCK.printCalls = {}
local function _mockRecordingErrorHandler(msg)
    MOCK.errorHandlerCalls[#MOCK.errorHandlerCalls + 1] = msg
end
function MOCK_DEFAULT_GETERRORHANDLER() return _mockRecordingErrorHandler end
geterrorhandler = MOCK_DEFAULT_GETERRORHANDLER
function MOCK_GETERRORHANDLER_RETURNS_NIL() return nil end
function MOCK_RAISING_GETERRORHANDLER()
    return function(msg) error("handler itself broke on: " .. tostring(msg), 0) end
end
function print(...)
    local n = select("#", ...)
    local parts = {}
    for i = 1, n do parts[i] = tostring(select(i, ...)) end
    MOCK.printCalls[#MOCK.printCalls + 1] = table.concat(parts, " ")
end
-- Generic fault injector (`Addon.break_accessor`): replace ANY global or namespaced
-- function with one that raises `msg` when called, so a spec can inject a failure into
-- whichever capture accessor it needs without hand-writing a one-off `a.lua.execute(...)`
-- override each time.
function MOCK_MAKE_RAISER(msg)
    return function(...) error(msg, 0) end
end

-- ── client-declared event restrictions (ADR 0331 D5) ─────────────────────────
-- The set of events a NAMED client profile declares "unknown" (RegisterEvent itself
-- raises, mirroring a client build whose event table lacks the name entirely — fails
-- quietly under the addon's own existing `pcall(frame.RegisterEvent, ...)`, per the
-- ADR's explicit scope note, not the defect this ADR fixes) or "restricted" (the client
-- accepts the call but blocks the action — the real "blocked from an action only
-- available to the Blizzard UI" popup; MOCK.forbiddenRegistrations records each attempt
-- for a spec to assert never happened, WITHOUT actually registering it — the
-- registration silently doesn't happen, it doesn't error). Both default to the empty set
-- (`load_client_profile` backfills `[]` for every pre-0331 profile), so no existing
-- spec's RegisterEvent calls are affected. Staged by `Addon.__init__` from the loaded
-- profile, AFTER the API-existence pass.
MOCK.unknownEvents = {}
MOCK.restrictedEvents = {}
MOCK.forbiddenRegistrations = {}
function MOCK_SET_UNKNOWN_EVENTS(list)
    MOCK.unknownEvents = {}
    for i = 1, #list do MOCK.unknownEvents[list[i]] = true end
end
function MOCK_SET_RESTRICTED_EVENTS(list)
    MOCK.restrictedEvents = {}
    for i = 1, #list do MOCK.restrictedEvents[list[i]] = true end
end

-- frame: capture RegisterEvent / SetScript so FIRE can mimic the client's dispatch.
--
-- An addon with a real UI creates MANY frames (a window, its rows, its buttons), so this
-- keeps every frame rather than the single `_MOCK_FRAME` it used to overwrite per call,
-- and FIRE dispatches to each frame that registered the event, exactly like the client.
-- `_MOCK_FRAME` still points at the FIRST frame created, so every pre-existing spec that
-- reaches for it directly is unaffected.
--
-- Unknown methods resolve to a no-op through the metatable: a spec cares about event
-- dispatch, shown/hidden state and text, not about pixel geometry, and enumerating every
-- Blizzard widget method here would be a maintenance tax with no test value.
_MOCK_FRAME = nil
_MOCK_FRAMES = {}
-- The no-op stand-in must be BOTH callable and indexable: an addon does
-- `frame.TitleText:SetText(...)`, so a bare function here would be indexed and blow up.
-- Returning one self-referential object means any depth of unknown widget chain works.
local _noop
_noop = setmetatable({}, {
    __call  = function() return _noop end,
    __index = function() return _noop end,
})
local _frame_mt = { __index = function(_t, _k) return _noop end }
function CreateFrame(kind, name, parent, template)
    local f = {
        _events = {},
        _onevent = nil,
        _onclick = nil,
        _scripts = {},
        _parent = parent,
        _shown = true,
        _text = nil,
        -- Starts as an explicit `false`, never a bare absent key: a Lua table
        -- constructor treats `key = nil` as writing NOTHING at all, so an absent
        -- `_color` would fall through `_frame_mt`'s `__index` to the `_noop` stand-in
        -- on every read -- exactly the trap `GetTextColor` below exists to avoid.
        -- `false` is a real, distinctly-typed stored value `GetTextColor` can check for.
        _color = false,
        _kind = kind,
        _name = name,
        _template = template,
        _enabled = true,
        -- ADR 0331 D5: an UNKNOWN event raises (mirrors a client build whose event
        -- table doesn't have the name at all); a RESTRICTED event is recorded to
        -- MOCK.forbiddenRegistrations and never actually registered (mirrors the real
        -- client's forbidden-action popup — the call itself does not error).
        RegisterEvent   = function(self, e)
            if MOCK.unknownEvents[e] or MOCK.unknownEvents["*"] then
                error('Unknown event "' .. tostring(e) .. '"', 2)
            end
            if MOCK.restrictedEvents[e] then
                MOCK.forbiddenRegistrations[#MOCK.forbiddenRegistrations + 1] = e
                return
            end
            self._events[e] = true
        end,
        UnregisterEvent = function(self, e) self._events[e] = nil end,
        SetScript       = function(self, which, fn)
            -- WoW rejects a script the widget does not define: setting "OnClick" on a
            -- plain Frame raises "Attempted to set nonexistent script 'OnClick'".
            -- Only Buttons have it. The mock used to accept any name silently, which is
            -- how ADR 0319's alert card shipped as a Frame with an OnClick handler and
            -- errored on the operator's first live alert while 93 specs stayed green.
            -- Modelling the rejection is what makes that class of defect RED here
            -- instead of in the game.
            if which == "OnClick" and self._kind ~= "Button" and self._kind ~= "CheckButton" then
                error("Attempted to set nonexistent script 'OnClick' on a " ..
                      tostring(self._kind) .. " (only Button widgets have OnClick)", 2)
            end
            if which == "OnEvent" then self._onevent = fn
            elseif which == "OnClick" then self._onclick = fn end
            -- ADR 0377 harness addition: EVERY script name is stored (OnUpdate, OnEnter,
            -- OnDragStart, OnShow, ...), readable through GetScript and runnable through
            -- MOCK_RUN_SCRIPT. The OnEvent/OnClick mirrors above stay.
            self._scripts[which] = fn
        end,
        GetScript       = function(self, which)
            return self._scripts[which]
        end,
        -- ADR 0417 harness addition: HookScript records its handlers (it used to fall to the
        -- no-op stand-in); only `MOCK_SHOW_MACRO_FRAME`/`MOCK_HIDE_MACRO_FRAME` run them.
        _hooks = {},
        HookScript = function(self, which, fn)
            self._hooks[which] = self._hooks[which] or {}
            table.insert(self._hooks[which], fn)
        end,
        IsEventRegistered = function(self, e) return self._events[e] == true end,
        -- ADR 0377: a real Show/Hide fires OnShow/OnHide when the shown state CHANGES.
        Show   = function(self)
            local was = self._shown
            self._shown = true
            if not was and self._scripts.OnShow then self._scripts.OnShow(self) end
        end,
        Hide   = function(self)
            local was = self._shown
            self._shown = false
            if was and self._scripts.OnHide then self._scripts.OnHide(self) end
        end,
        SetShown = function(self, shown) if shown then self:Show() else self:Hide() end end,
        IsShown = function(self) return self._shown end,
        -- ADR 0377: anchoring geometry the minimap button and window read.
        ClearAllPoints = function(self) self._points = {} end,
        GetParent = function(self) return self._parent end,
        GetCenter = function(self)
            if self._center then return self._center[1], self._center[2] end
            return nil
        end,
        GetEffectiveScale = function(self) return 1 end,
        -- ADR 0305: a real Blizzard button defaults to enabled until something calls
        -- :Disable() on it. Without these, an addon's `:Enable()`/`:Disable()` call
        -- resolves through `_frame_mt`'s no-op stand-in and is swallowed unreadably --
        -- the same gap `MOCK_FLIPPER_SCAN_AGE_TEXT` was added to close for coloured text.
        Enable    = function(self) self._enabled = true end,
        Disable   = function(self) self._enabled = false end,
        IsEnabled = function(self) return self._enabled end,
        SetEnabled = function(self, enabled) self._enabled = enabled and true or false end,
        SetText = function(self, t) self._text = t end,
        GetText = function(self) return self._text end,
        -- ADR 0306 D6: a real FontString's `SetTextColor(r, g, b, a)`/`GetTextColor()`
        -- pair, added for the SAME reason `Enable`/`Disable` were above -- without it an
        -- addon's `:SetTextColor(...)` call resolves through `_frame_mt`'s no-op
        -- stand-in and is swallowed unreadably, so a spec asserting the state-line/row-
        -- marker colour (D6's whole point -- position and colour are independent) has
        -- nothing to read. Arity is FOUR, matching the REAL client's `GetTextColor`
        -- (r, g, b, a), on the ADR 0304 D7 precedent that the mock is corrected to the
        -- client's arity rather than to what the addon happens to pass -- the addon
        -- passes only three, so `a` simply comes back nil. `_color` starts nil (never
        -- set) so a spec can tell "SetTextColor never called" apart from an explicit
        -- white `(1, 1, 1)` -- the same "never coloured" vs. "coloured white" distinction
        -- the empty-slot guard test depends on.
        SetTextColor = function(self, r, g, b, a) self._color = { r, g, b, a } end,
        GetTextColor = function(self)
            if type(self._color) ~= "table" then return nil, nil, nil, nil end
            return self._color[1], self._color[2], self._color[3], self._color[4]
        end,
        -- ADR 0319 D13 (harness addition 4): geometry/appearance calls, recorded on the
        -- SAME "store on the frame table, expose a reader" precedent SetTextColor/
        -- GetTextColor set above. Before this addition, SetPoint/SetSize/SetWidth/
        -- SetHeight/SetFont/SetFontObject/SetJustifyH/SetWordWrap all resolved through
        -- `_frame_mt`'s `__index` no-op stand-in and were silently swallowed -- exactly
        -- how Ironledger_Chat's alert panel shipped with no size, no anchor and no font
        -- (ADR 0319 D13's own named root cause) while 66 specs stayed green, because a
        -- laid-out panel and a bare one were indistinguishable to the harness.
        -- `_points` starts as an empty ARRAY (never nil) so `#f._points` is always a
        -- valid count; `_width`/`_height` start at the real, falsy-for-"unset" number
        -- `0` (matching the `_color = false` discriminator idiom above) so a spec can
        -- tell "never sized" apart from an explicit zero-size call, the same way
        -- GetTextColor tells "never coloured" apart from explicit white.
        _points = {},
        _width = 0,
        _height = 0,
        _font = false,
        _fontObject = false,
        _justifyH = false,
        _wordWrap = false,
        _wordWrapSet = false,
        SetPoint = function(self, point, relativeTo, relativePoint, x, y)
            self._points[#self._points + 1] =
                { point = point, relativeTo = relativeTo, relativePoint = relativePoint, x = x, y = y }
        end,
        GetNumPoints = function(self) return #self._points end,
        -- ADR 0639 harness addition: a FontString measures its text at 6 px a visible character
        -- (colour escapes dropped, `||` drawn as one pipe), so a layout that sizes to its text
        -- can be checked.
        GetStringWidth = function(self)
            local t = type(rawget(self, "_text")) == "string" and self._text or ""
            t = t:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("||", "|")
            return 6 * #t
        end,
        GetPoint = function(self, index)
            local p = self._points[index or 1]
            if not p then return nil end
            return p.point, p.relativeTo, p.relativePoint, p.x, p.y
        end,
        SetSize   = function(self, w, h) self._width = w; self._height = h end,
        SetWidth  = function(self, w) self._width = w end,
        SetHeight = function(self, h) self._height = h end,
        GetSize   = function(self) return self._width, self._height end,
        GetWidth  = function(self) return self._width end,
        GetHeight = function(self) return self._height end,
        SetFont = function(self, path, size, flags)
            self._font = { path = path, size = size, flags = flags }
        end,
        GetFont = function(self)
            if type(self._font) ~= "table" then return nil, nil, nil end
            return self._font.path, self._font.size, self._font.flags
        end,
        SetFontObject = function(self, obj) self._fontObject = obj end,
        GetFontObject = function(self) return self._fontObject end,
        SetJustifyH = function(self, j) self._justifyH = j end,
        GetJustifyH = function(self) return self._justifyH end,
        SetWordWrap = function(self, wrap) self._wordWrap = wrap and true or false; self._wordWrapSet = true end,
        GetWordWrap = function(self) return self._wordWrap end,
        GetName = function(self) return self._name end,
        -- ADR 0318 -- button-aware, matching the REAL client's `OnClick(self, button,
        -- down)` signature: a right-click gesture (D2) cannot be driven at all through a
        -- `Click()` that never passes which button was pressed. Defaults to
        -- "LeftButton" so every pre-0318 caller (`f:Click()`, `MOCK_FLIPPER_CLICK_ROW`)
        -- is byte-for-byte unaffected -- the addon's own OnClick handlers that (today)
        -- take only `self` simply ignore the extra argument, exactly as Lua does for any
        -- uncollected trailing parameter.
        Click   = function(self, button)
            -- a real CheckButton flips its checked state BEFORE OnClick runs (ADR 0557)
            if self._kind == "CheckButton" then self._checked = not self._checked end
            if self._onclick then self._onclick(self, button or "LeftButton") end
        end,
        -- ADR 0318 -- records the RAW varargs a widget registered for
        -- (`row:RegisterForClicks("AnyUp")`, or a future "LeftButtonUp", "RightButtonUp"
        -- pair), as a Lua array table, so a spec can prove a row genuinely registered for
        -- both mouse buttons rather than merely trusting `OnClick` happens to be
        -- button-aware. `_noop` (the pre-existing no-op stand-in this same metatable
        -- falls back to for every OTHER unmocked widget method) already swallowed this
        -- call silently before -- unrelated to any other addon, so every pre-0318 spec is
        -- unaffected.
        RegisterForClicks = function(self, ...) self._registeredClicks = { ... } end,
        -- ADR 0630 harness addition: a region is created WITH its owner as parent (the real
        -- client's `frame:CreateFontString(name, layer, template)` / `CreateTexture(name, layer)`),
        -- so `region:GetParent()` answers the frame. Name and template are recorded; a name also
        -- becomes a `_G` entry, as it does in the client.
        CreateFontString = function(self, name, layer, template)
            local r = CreateFrame("FontString", name, self, template)
            r._layer = layer
            return r
        end,
        CreateTexture    = function(self, name, layer, template)
            local r = CreateFrame("Texture", name, self, template)
            r._layer = layer
            return r
        end,
        -- ADR 0639 H8: a StatusBar's range and value, readable (a skill bar).
        SetMinMaxValues = function(self, lo, hi) self._minmax = { lo, hi } end,
        GetMinMaxValues = function(self) local m = self._minmax or {}; return m[1], m[2] end,
        SetValue = function(self, v) self._value = v end,
        GetValue = function(self) return self._value end,
        -- ADR 0557 harness additions: a movable window's drag model (SetMovable /
        -- RegisterForDrag / SetClampedToScreen / EnableMouse / StartMoving /
        -- StopMovingOrSizing recorded and readable) and a CheckButton's checked state.
        _movable = false, _dragButtons = false, _clamped = false, _mouse = false,
        _moveStarts = 0, _moveStops = 0, _checked = false,
        SetMovable = function(self, v) self._movable = v and true or false end,
        IsMovable = function(self) return self._movable end,
        RegisterForDrag = function(self, ...) self._dragButtons = { ... } end,
        SetClampedToScreen = function(self, v) self._clamped = v and true or false end,
        IsClampedToScreen = function(self) return self._clamped end,
        EnableMouse = function(self, v) self._mouse = v and true or false end,
        IsMouseEnabled = function(self) return self._mouse end,
        StartMoving = function(self) self._moveStarts = self._moveStarts + 1 end,
        StopMovingOrSizing = function(self) self._moveStops = self._moveStops + 1 end,
        SetChecked = function(self, v) self._checked = v and true or false end,
        GetChecked = function(self) return self._checked end,
        -- ADR 0628 harness additions (the photo overlay's frame model): SetAllPoints, a colour
        -- texture, the frame strata, and GetRect. SetAllPoints/SetColorTexture/SetFrameStrata
        -- only RECORD (they used to fall to the no-op stand-in). GetRect answers the no-op
        -- stand-in exactly as before until a spec opts in with `set_screen_size`
        -- (MOCK.rects), then resolves from the recorded anchors (MOCK_RESOLVE_RECT).
        _allPoints = false, _colorTexture = false, _strata = "MEDIUM",
        SetAllPoints = function(self, rel) self._allPoints = rel or true end,
        SetColorTexture = function(self, r, g, b, a) self._colorTexture = { r, g, b, a } end,
        SetFrameStrata = function(self, s) self._strata = s end,
        GetFrameStrata = function(self) return self._strata end,
        -- ADR 0628: a frame's level, recorded so a spec can see what draws over what (the client
        -- gives every frame a numeric level; 1 stands in for an unset one).
        SetFrameLevel  = function(self, n) self._frameLevel = n end,
        GetFrameLevel  = function(self) return rawget(self, "_frameLevel") or 1 end,
        GetRect = function(self)
            if MOCK.rects then return MOCK_RESOLVE_RECT(self) end
            return _noop
        end,
        -- ADR 0629 harness addition: a Texture's path is recorded (it used to fall to the no-op
        -- stand-in) so a spec can tell which client art a frame was dressed in. `false` = never set.
        _texturePath = false,
        -- ADR 0688 harness additions: a Texture's atlas and a region's alpha, recorded and
        -- readable (they used to fall to the no-op stand-in). `false` = never set.
        _atlas = false, _alpha = false,
        SetAtlas = function(self, atlas) self._atlas = atlas or false end,
        GetAtlas = function(self) return self._atlas or nil end,
        SetAlpha = function(self, a) self._alpha = a end,
        GetAlpha = function(self) return self._alpha == false and 1 or self._alpha end,
        -- ADR 0639 harness addition: a Button's highlight texture, recorded and readable.
        SetHighlightTexture = function(self, path, blend)
            self._highlightPath, self._highlightBlend = path, blend
        end,
        GetHighlightTexture = function(self) return self._highlightPath end,
        SetTexture = function(self, path)
            self._texturePath = path or false
            -- ADR 0633 harness addition: the client answers whether the texture was set (false
            -- for a file it does not have, MOCK.missingTextures) and loads it later when a spec
            -- defers texture loads (`defer_texture_loads`), as IsObjectLoaded then reports.
            if path and MOCK.missingTextures and MOCK.missingTextures[path] then
                self._texturePath = false
                return false
            end
            self._textureLoaded = not (path and MOCK.deferTextureLoads)
            return true
        end,
        GetTexture = function(self) return self._texturePath or nil end,
        IsObjectLoaded = function(self) return rawget(self, "_textureLoaded") ~= false end,
    }
    setmetatable(f, _frame_mt)
    if kind == "EditBox" then MOCK_INIT_EDITBOX(f) end
    if kind == "Model" or kind == "PlayerModel" then MOCK_INIT_MODEL(f) end
    _MOCK_FRAMES[#_MOCK_FRAMES + 1] = f
    if _MOCK_FRAME == nil then _MOCK_FRAME = f end
    if name then _G[name] = f end
    if template == "ButtonFrameTemplate" then MOCK_INIT_BUTTON_FRAME(f, name) end
    -- ADR 0710 harness addition: the client's `UIPanelScrollFrameTemplate` stand-in, recording
    -- `SetScrollChild` and answering `GetScrollChild` (only a frame created from that template).
    if template == "UIPanelScrollFrameTemplate" then
        f.SetScrollChild = function(self, child) self._scrollChild = child end
        f.GetScrollChild = function(self) return self._scrollChild end
    end
    if template == "PortraitFrameTemplate" then MOCK_INIT_PORTRAIT_FRAME(f, name) end
    if template == "ColoredProgressBarTemplate" then MOCK_INIT_COLORED_BAR(f) end
    if template == "MiniMapButtonTemplate" then MOCK_INIT_MINIMAP_BUTTON(f) end
    return f
end
-- ADR 0629 harness additions: the client's `ColoredProgressBarTemplate` and
-- `MiniMapButtonTemplate` stand-ins (only a frame created from exactly that template string).
-- The bar records `SetFillPercent` (and RAISES on anything but a finite number in [0, 1], so a
-- NaN from a zero total is a red spec rather than an in-game error), `SetText`, and
-- `SetFillTextureByColorType`; unset readings are `false`, never absent. The minimap button
-- installs, at creation, the template's own OnMouseDown / OnMouseUp, which press and release
-- the `<name>Icon` global (Blizzard_Minimap/Shared/MinimapButtonTemplate.lua), recorded as
-- `icon._nudged`.
ColoredProgressBarMixin = { ColorType = { Red = 1, Green = 2, Blue = 3, White = 4 } }
function MOCK_INIT_COLORED_BAR(f)
    f._fill, f._fillCalls = false, {}
    f._barText = false
    f._colorType, f._colorTypeCalls = false, {}
    f.SetFillPercent = function(self, p)
        if type(p) ~= "number" or p ~= p or p == math.huge or p == -math.huge or p < 0 or p > 1 then
            error("SetFillPercent expects a number in [0, 1], got " .. tostring(p), 2)
        end
        self._fill = p
        self._fillCalls[#self._fillCalls + 1] = p
    end
    f.SetText = function(self, t) self._barText = t; self._text = t end
    f.GetText = function(self) return self._barText or nil end
    f.SetFillTextureByColorType = function(self, c)
        self._colorType = c
        self._colorTypeCalls[#self._colorTypeCalls + 1] = c
    end
end
function MOCK_INIT_MINIMAP_BUTTON(f)
    local function icon(self) return self._name and _G[self._name .. "Icon"] or nil end
    f._scripts.OnMouseDown = function(self) local i = icon(self); if i then i._nudged = true end end
    f._scripts.OnMouseUp = function(self) local i = icon(self); if i then i._nudged = false end end
end
-- ADR 0630 harness addition (ADR 0629 reuses it): the client's `ButtonFrameTemplate` stand-in.
-- Only a frame created from exactly that template string gets these children and methods; every
-- other template keeps the no-op stand-in. Mirrors the shipped template: `Inset` (an
-- `InsetFrameTemplate` child), `TitleContainer.TitleText` (also `_G[name .. "TitleText"]`), the
-- corner `CloseButton` (`UIPanelCloseButtonDefaultAnchors`, whose default click hides the frame
-- and which an addon's own `SetScript("OnClick")` overrides), `PortraitContainer.portrait`,
-- `SetPortraitToUnit` / `SetPortraitToAsset` / `GetPortrait` (PortraitFrameMixin has NO
-- `SetTitle` in build 70338, so none is provided), a button bar that stays shown until
-- `ButtonFrameTemplate_HideButtonBar(frame)` is called, and the template's 338 x 424 size.
function ButtonFrameTemplate_HideButtonBar(frame) frame._buttonBarHidden = true end
function MOCK_INIT_BUTTON_FRAME(f, name)
    f._width, f._height = 338, 424
    f._buttonBarHidden = false
    f._portraitCalls = {}
    f._portraitAssetCalls = {}
    f.Inset = CreateFrame("Frame", nil, f, "InsetFrameTemplate")
    f.TitleContainer = CreateFrame("Frame", nil, f)
    f.TitleContainer.TitleText = CreateFrame("FontString", nil, f.TitleContainer)
    if name then _G[name .. "TitleText"] = f.TitleContainer.TitleText end
    local close = CreateFrame("Button", nil, f, "UIPanelCloseButtonDefaultAnchors")
    close._onclick = function() f:Hide() end
    -- the real corner close carries no text: GetText answers nil, not the no-op stand-in
    close.GetText = function(self) return rawget(self, "_text") end
    f.CloseButton = close
    f.PortraitContainer = CreateFrame("Frame", nil, f)
    f.PortraitContainer.portrait = CreateFrame("Texture", nil, f.PortraitContainer)
    f.SetPortraitToUnit = function(self, unit)
        self._portraitCalls[#self._portraitCalls + 1] = { unit = unit, shown = self._shown }
    end
    f.SetPortraitToAsset = function(self, tex)
        self._portraitAsset = tex
        self._portraitAssetCalls[#self._portraitAssetCalls + 1] = tex
    end
    f.GetPortrait = function(self) return self.PortraitContainer.portrait end
end
-- ADR 0688 harness addition: the client's `PortraitFrameTemplate` stand-in (Blizzard_SharedXML
-- PortraitFrameTemplate; the Professions window's frame): everything the `ButtonFrameTemplate`
-- stand-in has, plus `SetTitle` (records `_title` and writes the title text) and
-- `SetPortraitShown` (records `_portraitShown`, true until told otherwise). `SetPortraitToAsset`
-- records every texture in `_portraitAssetCalls`.
function MOCK_INIT_PORTRAIT_FRAME(f, name)
    MOCK_INIT_BUTTON_FRAME(f, name)
    f._portraitShown = true
    f.SetTitle = function(self, t)
        self._title = t
        self.TitleContainer.TitleText:SetText(t)
    end
    f.SetPortraitShown = function(self, shown) self._portraitShown = shown and true or false end
end
-- ADR 0441 harness addition: the EditBox widget model. A real EditBox keeps text, a focus
-- state, a selection and fires OnEditFocusGained/Lost, OnTextChanged(self, userInput),
-- OnMouseUp, OnKeyDown, OnEscapePressed. Only `kind == "EditBox"` frames get it; every other
-- frame is untouched. `_autoFocus` starts true (the client default) so a missing
-- `SetAutoFocus(false)` is observable. `_hl` is the selection: false (none) or {start, end}.
MOCK.ctrlDown = false
MOCK.focusedEditBox = nil
GameFontHighlightSmall = GameFontHighlightSmall or { _fontObjectName = "GameFontHighlightSmall" }
-- ADR 0639 H8: the client's font objects a window sets, readable through GetFontObject.
GameFontNormal = GameFontNormal or { _fontObjectName = "GameFontNormal" }
GameFontHighlight = GameFontHighlight or { _fontObjectName = "GameFontHighlight" }
GameFontDisable = GameFontDisable or { _fontObjectName = "GameFontDisable" }
-- ADR 0688 H: the Professions window's own fonts (the recipe name, a recipe row's label).
GameFontHighlightMed2 = GameFontHighlightMed2 or { _fontObjectName = "GameFontHighlightMed2" }
-- The client's list of frames Escape closes (FrameXML UIParent.lua): a table, as in the client.
UISpecialFrames = UISpecialFrames or {}
GameFontHighlight_NoShadow = GameFontHighlight_NoShadow
    or { _fontObjectName = "GameFontHighlight_NoShadow" }
-- The client's ColorMixin (Blizzard_SharedXMLBase/Color.lua): one colour object per constant,
-- built from its "aarrggbb" hex, answering `GetRGB()` (ADR 0688 H) and
-- `WrapTextInColorCode(text)` / `GenerateHexColorMarkup()` (ADR 0613 D3). Every spec's colour
-- constant is made here, so a constant is never two mocks with different methods.
function MOCK_COLOR(hex)
    local c = { hex = hex,
                r = tonumber(hex:sub(3, 4), 16) / 255,
                g = tonumber(hex:sub(5, 6), 16) / 255,
                b = tonumber(hex:sub(7, 8), 16) / 255 }
    c.GetRGB = function(self) return self.r, self.g, self.b end
    c.GenerateHexColorMarkup = function(self) return "|c" .. self.hex end
    c.WrapTextInColorCode = function(self, text) return "|c" .. self.hex .. text .. "|r" end
    return c
end
-- The difficulty colours (ADR 0688 H) and Blizzard's shared font colours: distinct values so a
-- spec can tell them apart.
DIFFICULT_DIFFICULTY_COLOR = DIFFICULT_DIFFICULTY_COLOR or MOCK_COLOR("ffff8040")
FAIR_DIFFICULTY_COLOR = FAIR_DIFFICULTY_COLOR or MOCK_COLOR("ffffff00")
EASY_DIFFICULTY_COLOR = EASY_DIFFICULTY_COLOR or MOCK_COLOR("ff40c040")
TRIVIAL_DIFFICULTY_COLOR = TRIVIAL_DIFFICULTY_COLOR or MOCK_COLOR("ff808080")
GREEN_FONT_COLOR = GREEN_FONT_COLOR or MOCK_COLOR("ff19ff19")
NORMAL_FONT_COLOR = NORMAL_FONT_COLOR or MOCK_COLOR("ffffd100")
RED_FONT_COLOR = RED_FONT_COLOR or MOCK_COLOR("ffff1919")
GRAY_FONT_COLOR = GRAY_FONT_COLOR or MOCK_COLOR("ff7f7f7f")
function IsControlKeyDown() return MOCK.ctrlDown == true end
function MOCK_INIT_EDITBOX(f)
    f._text = ""
    f._focused = false
    f._autoFocus = true
    f._multiLine = false
    f._hl = false
    f._setTextCalls = 0
    f._focusGained = 0
    f._focusLost = 0
    f._textChanged = {}
    f.SetText = function(self, t)
        self._text = t
        self._setTextCalls = self._setTextCalls + 1
        self._hl = false
        if self._scripts.OnTextChanged then
            self._textChanged[#self._textChanged + 1] = false
            self._scripts.OnTextChanged(self, false)
        end
    end
    f.GetText = function(self) return self._text end
    f.HighlightText = function(self, s, e)
        if s == nil and e == nil then self._hl = { 0, #self._text }
        elseif s == e then self._hl = false
        else self._hl = { s, e } end
    end
    f.SetFocus = function(self)
        if self._focused then return end
        local other = MOCK.focusedEditBox
        if other and other ~= self then other:ClearFocus() end
        self._focused = true
        MOCK.focusedEditBox = self
        self._focusGained = self._focusGained + 1
        if self._scripts.OnEditFocusGained then self._scripts.OnEditFocusGained(self) end
    end
    f.ClearFocus = function(self)
        if not self._focused then return end
        self._focused = false
        if MOCK.focusedEditBox == self then MOCK.focusedEditBox = nil end
        self._focusLost = self._focusLost + 1
        if self._scripts.OnEditFocusLost then self._scripts.OnEditFocusLost(self) end
    end
    f.HasFocus = function(self) return self._focused end
    f.SetAutoFocus = function(self, b) self._autoFocus = b and true or false end
    f.IsAutoFocus = function(self) return self._autoFocus end
    f.SetMultiLine = function(self, b) self._multiLine = b and true or false end
    f.IsMultiLine = function(self) return self._multiLine end
end
-- A user typing/pasting: the text changes under the widget, then OnTextChanged(box, true).
function MOCK_EDITBOX_USER_EDIT(box, text)
    box._text = text
    box._textChanged[#box._textChanged + 1] = true
    if box._scripts.OnTextChanged then box._scripts.OnTextChanged(box, true) end
end
-- A left click: focus, the client then places the caret (selection gone), then OnMouseUp.
function MOCK_EDITBOX_CLICK(box)
    box:SetFocus()
    box._hl = false
    if box._scripts.OnMouseUp then box._scripts.OnMouseUp(box, "LeftButton") end
end
function MOCK_EDITBOX_KEY(box, key, ctrl)
    MOCK.ctrlDown = ctrl and true or false
    local ok, err = pcall(function()
        if box._scripts.OnKeyDown then box._scripts.OnKeyDown(box, key) end
    end)
    MOCK.ctrlDown = false
    if not ok then error(err, 0) end
end
function MOCK_EDITBOX_ESCAPE(box)
    if box._scripts.OnEscapePressed then box._scripts.OnEscapePressed(box) end
end
function MOCK_EDITBOX_SELECTION(box)
    if not box._hl then return nil end
    return box._hl[1], box._hl[2]
end
-- Drop every frame created so far. A /reload re-executes the addon in the SAME Lua
-- runtime, so without this the pre-reload frame stays in the dispatch list and receives
-- every event a second time, alongside the fresh one the reloaded addon just created.
function MOCK_RESET_FRAMES()
    _MOCK_FRAMES = {}
    _MOCK_FRAME = nil
end

-- Look up a created frame by its global name (a spec reading the addon's window/button).
function MOCK_FRAME_BY_NAME(name)
    for i = 1, #_MOCK_FRAMES do
        if _MOCK_FRAMES[i]._name == name then return _MOCK_FRAMES[i] end
    end
    return nil
end
-- ADR 0377 harness additions: run ANY stored script (OnUpdate/OnEnter/OnDragStart/...) the
-- way the client would, and the globals a minimap button + status window read.
function MOCK_RUN_SCRIPT(frame, which, ...)
    local fn = frame._scripts[which]
    if not fn then error("no " .. tostring(which) .. " script on " .. tostring(frame._name), 2) end
    return fn(frame, ...)
end
MOCK.mouse = { 0, 0 }   -- the screen pointer (MOCK.cursor is the item held on the cursor)
function GetCursorPosition() return MOCK.mouse[1], MOCK.mouse[2] end
function MOCK_SET_CURSOR_POSITION(x, y) MOCK.mouse = { x, y } end
do
    local keepFrames, keepFrame = _MOCK_FRAMES, _MOCK_FRAME
    -- Minimap: a frame with a settable centre and size (the addon positions a button on it).
    Minimap = CreateFrame("Frame", "Minimap")
    Minimap._center = { 500, 500 }
    Minimap._width, Minimap._height = 140, 140
    Minimap._shown = true
    function MOCK_SET_MINIMAP(cx, cy, w, h)
        Minimap._center = { cx, cy }
        if w then Minimap._width = w end
        if h then Minimap._height = h end
    end
    -- GameTooltip: SetOwner clears; AddLine/SetText/AddDoubleLine record lines in order.
    GameTooltip = CreateFrame("GameTooltip", "GameTooltip")
    GameTooltip._shown = false
    GameTooltip._lines = {}
    GameTooltip.SetOwner = function(self, owner, anchor)
        self._lines = {}
        self._owner = owner
        self._anchor = anchor
    end
    GameTooltip.ClearLines = function(self) self._lines = {} end
    GameTooltip.SetText = function(self, text) self._lines[#self._lines + 1] = text end
    GameTooltip.AddLine = function(self, text) self._lines[#self._lines + 1] = text end
    GameTooltip.AddDoubleLine = function(self, l, r)
        self._lines[#self._lines + 1] = tostring(l) .. "\t" .. tostring(r)
    end
    -- the addon under test creates its own frames; keep these two out of the "first frame" slot
    _MOCK_FRAMES, _MOCK_FRAME = keepFrames, keepFrame
    for i = #_MOCK_FRAMES, 1, -1 do
        local n = _MOCK_FRAMES[i]._name
        if n == "Minimap" or n == "GameTooltip" then table.remove(_MOCK_FRAMES, i) end
    end
end
-- C_Timer.After is delivered asynchronously by the live client; the harness can't run a
-- real event loop (ADR 0110). Instead of discarding the callback (the pre-0126 no-op), we
-- QUEUE it so a spec can deliver it ON DEMAND via FLUSH_TIMERS() — the stand-in for the
-- client firing a one-shot debounce timer (ADR 0126's debounced stat-sheet snapshot). This
-- is invisible to every pre-0126 spec: none calls FLUSH_TIMERS, so a queued callback still
-- never runs, exactly as before. Each Addon boots a fresh Lua state, so the queue is
-- per-instance.
_PENDING_TIMERS = {}
_PENDING_TIMER_DELAYS = {}   -- parallel to _PENDING_TIMERS: the `sec` each After was armed with
_PENDING_TIMER_DUE = {}      -- ADR 0355 H1, parallel too: GetTime() + sec at arming (the due time)
-- C_Timer.NewTicker is a REPEATING timer (unlike After's one-shot) -- ADR 0291's D15
-- ticker lifecycle needs it real, not the pre-0291 discarding stub, so a spec can drive a
-- repaint and prove a cancel. Mirrors the After/_PENDING_TIMERS/FLUSH_TIMERS idiom: the
-- entry itself is appended to _PENDING_TICKERS and :Cancel() closes over THAT SAME entry
-- table (never a copy) so flipping its `cancelled` flag is visible to FLUSH_TICKERS.
_PENDING_TICKERS = {}
C_Timer = {
    After = function(sec, fn)
        _PENDING_TIMERS[#_PENDING_TIMERS + 1] = fn
        _PENDING_TIMER_DELAYS[#_PENDING_TIMERS] = sec   -- ADR 0336: the armed delay, for specs
        _PENDING_TIMER_DUE[#_PENDING_TIMERS] = GetTime() + (tonumber(sec) or 0)
    end,
    NewTicker = function(sec, fn)
        local entry = { fn = fn, interval = sec, cancelled = false }
        _PENDING_TICKERS[#_PENDING_TICKERS + 1] = entry
        local handle = { Cancel = function() entry.cancelled = true end }
        entry.handle = handle   -- ADR 0439: the real client passes the ticker to its callback
        return handle
    end,
}
-- Run and clear the queued C_Timer.After callbacks (the debounce fire). A callback that
-- itself arms another timer lands in the FRESH queue and is NOT re-run this pass (no
-- infinite loop); flush again to settle a second wave.
function FLUSH_TIMERS()
    local pending = _PENDING_TIMERS
    _PENDING_TIMERS = {}
    _PENDING_TIMER_DELAYS = {}
    _PENDING_TIMER_DUE = {}
    for i = 1, #pending do pending[i]() end
end
-- ADR 0355 H1: move the frame clock by `dt`, then run every queued After whose due time has
-- been reached, earliest due first (ties by arming order), INCLUDING timers armed by those
-- callbacks that themselves fall due. Not-yet-due timers stay queued. A 1e-9 tolerance keeps
-- float sums of exact decimal steps (0.126 + 0.874) from missing their own due time.
function MOCK_ADVANCE_TIME(dt)
    MOCK_ADVANCE_FRAME(dt)
    while true do
        local now = GetTime() + 1e-9
        local best
        for i = 1, #_PENDING_TIMERS do
            local due = _PENDING_TIMER_DUE[i]
            if due ~= nil and due <= now and (best == nil or due < _PENDING_TIMER_DUE[best]) then
                best = i
            end
        end
        if best == nil then return end
        local fn = table.remove(_PENDING_TIMERS, best)
        table.remove(_PENDING_TIMER_DELAYS, best)
        table.remove(_PENDING_TIMER_DUE, best)
        fn()
    end
end
-- Deliver every non-cancelled ticker's callback ONCE -- the stand-in for the client
-- firing a repeating tick. Unlike FLUSH_TIMERS this does NOT clear the list: a ticker
-- repeats, so the same entries remain pending for the next flush.
function FLUSH_TICKERS()
    for i = 1, #_PENDING_TICKERS do
        local t = _PENDING_TICKERS[i]
        if not t.cancelled then t.fn(t.handle) end
    end
end
-- Number of tickers still running (not cancelled) -- lets a spec prove a lifecycle
-- (ShowWindow/HideWindow) starts/stops exactly one, never stacks a second.
function ACTIVE_TICKER_COUNT()
    local n = 0
    for i = 1, #_PENDING_TICKERS do
        if not _PENDING_TICKERS[i].cancelled then n = n + 1 end
    end
    return n
end
-- Every non-cancelled ticker's interval (seconds), in registration order (ADR 0323
-- harness addition 7) -- ACTIVE_TICKER_COUNT only counts; this also pins the EXACT
-- seconds argument a ticker was armed with (e.g. proving a minutes-to-seconds
-- conversion, or that an interval change re-arms at the new value).
function TICKER_INTERVALS()
    local out = {}
    for i = 1, #_PENDING_TICKERS do
        local t = _PENDING_TICKERS[i]
        if not t.cancelled then out[#out + 1] = t.interval end
    end
    return out
end

-- dispatch an event through the addon's OnEvent, but only if registered (like the client)
function FIRE(event, ...)
    for i = 1, #_MOCK_FRAMES do
        local f = _MOCK_FRAMES[i]
        if f._onevent and f._events[event] then f._onevent(f, event, ...) end
    end
end
function IS_REGISTERED(event)
    for i = 1, #_MOCK_FRAMES do
        if _MOCK_FRAMES[i]._events[event] == true then return true end
    end
    return false
end
-- Generic "type a slash command" dispatcher (ADR 0323 harness addition 6, promoted out
-- of `tests/auctionflipper_mock.py`'s former private copy -- addon-agnostic: it scans
-- EVERY registered `SLASH_<KEY><n>` global for the typed command, exactly like the
-- real client resolving `/flip` or `/marketscanner` to whichever addon registered it,
-- under whatever internal key name it chose) so a spec can drive a slash entry point
-- without presupposing the addon's own SlashCmdList key. Returns false when nothing
-- claimed the command.
--
-- Splits `cmd` on the FIRST run of whitespace and delivers the tail as the real
-- client's own `msg` argument (ADR 0323 harness addition, folded into this promotion:
-- the pre-0323 copy hardcoded `SlashCmdList[base]("", nil)`, which could never
-- deliver an argument -- `/marketscanner interval 10` needs "interval 10" reaching
-- the handler). A zero-argument command (every pre-0323 caller, e.g. "/flip") still
-- resolves `rest` to "" exactly as before -- byte-identical for that case.
function MOCK_RUN_SLASH(cmd)
    local command, rest = cmd:match("^(%S+)%s*(.*)$")
    command = command or cmd
    rest = rest or ""
    for k, v in pairs(_G) do
        if type(k) == "string" and v == command then
            local base = k:match("^SLASH_(.+)%d+$")
            if base and SlashCmdList and SlashCmdList[base] then
                SlashCmdList[base](rest, nil)
                return true
            end
        end
    end
    return false
end

-- ── Guild/arena charter petitions (ADR 0312) ─────────────────────────────────
-- MOCK.petition nil by default so every pre-0312 spec is byte-for-byte unaffected.
-- VERIFIED in-game 2026-08-28: the legacy globals GetPetitionInfo/SignPetition exist and
-- the modern C_PetitionInfo namespace does NOT (`/run print(GetPetitionInfo, SignPetition,
-- C_PetitionInfo)` -> function, function, nil). C_PetitionInfo is therefore deliberately
-- left UNDEFINED here: defining it would let an implementation pass against an API this
-- client does not have, exactly the ADR 0300 defect this ADR was written to not repeat.
MOCK.petition = nil
MOCK.petitionArity = 7      -- how many of the 7 values GetPetitionInfo actually returns
-- GetPetitionInfo() legacy multi-return (verified in-game 2026-08-28):
--   petitionType, title, bodyText, maxSigs, originator, isOriginator, minSigs
-- MOCK.petitionArity models a SHORT return (an older API build) by truncating the tail
-- positions to nil -- test A18 stages arity 2 to prove a short return nils the rest
-- rather than defaulting them to 0/"".
function GetPetitionInfo()
    if MOCK.petition == nil then return nil end
    local p = MOCK.petition
    local full = { p[1], p[2], p[3], p[4], p[5], p[6], p[7] }
    for i = MOCK.petitionArity + 1, 7 do full[i] = nil end
    return full[1], full[2], full[3], full[4], full[5], full[6], full[7]
end
-- Base no-op so hooksecurefunc("SignPetition", …) has a real function to wrap AT
-- FILE-LOAD TIME (mirrors BuyTrainerService/DeleteCursorItem's install guard) --
-- SignPetition must exist BEFORE the addon chunk loads, so it is defined here in the
-- prelude, not lazily.
function SignPetition() end
function MOCK_SET_PETITION(petitionType, title, bodyText, maxSigs, originator, isOriginator, minSigs)
    MOCK.petition = { petitionType, title, bodyText, maxSigs, originator, isOriginator, minSigs }
end
function MOCK_CLEAR_PETITION() MOCK.petition = nil end
function MOCK_SET_PETITION_ARITY(n) MOCK.petitionArity = n end
-- Models a client build lacking the petition-read API entirely: nils GetPetitionInfo,
-- the accessor the PETITION_SHOW handler depends on (mirrors MOCK_SET_QUESTLOG_API_ABSENT
-- / set_pvp_api_absent -- nil the global outright, not "return nil").
function MOCK_PETITION_API_ABSENT() GetPetitionInfo = nil end

-- ── PvP record: honor kills, rank standing, battlegrounds (ADR 0124) ─────────
-- Purely ADDITIVE. Every field defaults to empty/absent so pre-0124 specs (which never
-- touch PvP) are byte-for-byte unaffected: no PvP event is registered by the pre-0124
-- addon, so a FIRE of one is a no-op, and the getters below just sit unused. The
-- green-phase PvP capture must read the REAL Era honor globals defined here.
--   * MOCK.pvpApiAbsent = true makes the CORE rank reads (UnitPVPRank / GetPVPRankInfo)
--     ERROR, so the addon's pcall guard fails and the standing snapshot is skipped
--     WITHOUT clobbering any prior snapshot (ADR 0124 pcall-guard requirement).
--   * MOCK.bg is nil until a scoreboard is staged, so GetBattlefieldWinner() returns nil
--     (BG not ended / no BG) — the mid-BG / no-op read.
MOCK.pvp = {
    rank = 0, rankName = nil, rankProgress = 0,
    honorThisWeek = 0, honorLastWeek = 0, honorCurrency = 0,
    kills = 0, killsToday = 0, killsYesterday = 0,
}
MOCK.pvpApiAbsent = false
MOCK.bg = nil   -- {map, winner(0/1/nil), objectives, honorEarned, kills, deaths, healingDone, damageDone}

-- Setters (called from Python). Any nil arg leaves that standing field at its default.
function MOCK_SET_PVP_STANDING(rank, rankName, rankProgress, honorThisWeek,
                              honorLastWeek, honorCurrency, kills, killsToday,
                              killsYesterday)
    local p = MOCK.pvp
    if rank ~= nil then p.rank = rank end
    if rankName ~= nil then p.rankName = rankName end
    if rankProgress ~= nil then p.rankProgress = rankProgress end
    if honorThisWeek ~= nil then p.honorThisWeek = honorThisWeek end
    if honorLastWeek ~= nil then p.honorLastWeek = honorLastWeek end
    if honorCurrency ~= nil then p.honorCurrency = honorCurrency end
    if kills ~= nil then p.kills = kills end
    if killsToday ~= nil then p.killsToday = killsToday end
    if killsYesterday ~= nil then p.killsYesterday = killsYesterday end
end
function MOCK_SET_PVP_API_ABSENT(b) MOCK.pvpApiAbsent = b and true or false end
function MOCK_SET_BG_SCORE(map, winner, objectives, honorEarned, kills, deaths,
                          healingDone, damageDone)
    MOCK.bg = { map = map, winner = winner, objectives = objectives or 0,
                honorEarned = honorEarned or 0, kills = kills or 0, deaths = deaths or 0,
                healingDone = healingDone or 0, damageDone = damageDone or 0 }
end
function MOCK_CLEAR_BG() MOCK.bg = nil end

-- Real Era honor globals the standing snapshot reads (ADR 0124). The two CORE rank reads
-- ERROR when MOCK.pvpApiAbsent is set, so the addon's pcall guard fails → skip. The rest
-- source from MOCK.pvp. Return positions are the harness-pinned contract (see interface
-- spec); the green-phase addon must read through these slots:
--   UnitPVPRank("player")  -> rank
--   GetPVPRankInfo(rank)   -> (rankName, rankNumber)
--   GetPVPRankProgress()   -> rankProgress (0..1)
--   GetHonorCurrency()     -> honorCurrency
--   GetPVPThisWeekStats()  -> (killsThisWeek, honorThisWeek)
--   GetPVPLastWeekStats()  -> (killsLastWeek, honorLastWeek, standing)
--   GetPVPSessionStats()   -> (killsToday,    honorToday)
--   GetPVPYesterdayStats() -> (killsYesterday, dishonorable, honorYesterday)
--   GetPVPLifetimeStats()  -> (kills,          dishonorable, highestRank)
function UnitPVPRank(unit)
    if MOCK.pvpApiAbsent then error("UnitPVPRank unavailable on this client") end
    return MOCK.pvp.rank
end
function GetPVPRankInfo(rank, unit)
    if MOCK.pvpApiAbsent then error("GetPVPRankInfo unavailable on this client") end
    return MOCK.pvp.rankName, rank
end
function GetPVPRankProgress() return MOCK.pvp.rankProgress end
function GetHonorCurrency() return MOCK.pvp.honorCurrency end
function GetPVPThisWeekStats()  return MOCK.pvp.kills, MOCK.pvp.honorThisWeek end
function GetPVPLastWeekStats()  return MOCK.pvp.kills, MOCK.pvp.honorLastWeek, MOCK.pvp.rank end
-- ADR 0357 harness addition: a staged override per tally accessor (`lifetime`/`today`/
-- `yesterday`), consulted BEFORE the MOCK.pvp defaults, so the Forever rank-points arm
-- can stage an exact multi-return, a non-number first return, or a raise. An unset key
-- leaves every pre-0357 spec byte-for-byte unaffected.
MOCK.pvpTally = {}
local function _pvpTally(key, d1, d2, d3)
    local o = MOCK.pvpTally[key]
    if o == nil then return d1, d2, d3 end
    if o.raise then error("MOCK_PVP_TALLY_ERROR: " .. key) end
    return unpack(o.vals, 1, o.n)
end
function MOCK_SET_PVP_TALLY(key, vals, n) MOCK.pvpTally[key] = { vals = vals, n = n } end
function MOCK_SET_PVP_TALLY_RAISES(key, b)
    if b then MOCK.pvpTally[key] = { raise = true } else MOCK.pvpTally[key] = nil end
end
function GetPVPSessionStats()   return _pvpTally("today", MOCK.pvp.killsToday, 0) end
function GetPVPYesterdayStats() return _pvpTally("yesterday", MOCK.pvp.killsYesterday, 0, 0) end
function GetPVPLifetimeStats()  return _pvpTally("lifetime", MOCK.pvp.kills, 0, MOCK.pvp.rank) end

-- Battleground scoreboard globals the bgResults capture reads (ADR 0124). End-state is
-- confirmed via GetBattlefieldWinner() ~= nil (nil = still in progress / no BG). The
-- player's own scoreboard row is index 1 (name == UnitName("player")). Map name is the
-- 2nd return of GetBattlefieldStatus (Era shape). Objectives is the sum of the per-player
-- objective stat columns (GetBattlefieldStatData over GetNumBattlefieldStats). `kills` is
-- mirrored into BOTH the killingBlows (2) and honorableKills (3) scoreboard slots so
-- whichever the addon reads yields the same value (no slot trap). `winner` is 1 for
-- Alliance / 0 for Horde; UnitFactionGroup("player") is "Alliance" (win when winner==1).
function GetBattlefieldWinner()
    if MOCK.bg then return MOCK.bg.winner end
    return nil
end
function GetBattlefieldStatus(index)
    local map = MOCK.bg and MOCK.bg.map or nil
    -- status, mapName, teamSize, registeredMatch (Era order)
    return "active", map, 0, false
end
function GetNumBattlefieldScores() return MOCK.bg and 1 or 0 end
function GetBattlefieldScore(index)
    local b = MOCK.bg
    if not b then return nil end
    -- name, killingBlows, honorableKills, deaths, honorGained, faction, race, class,
    -- classToken, damageDone, healingDone (Classic order; kills mirrored into slots 2 & 3)
    return GetUnitName("player", false), b.kills, b.kills, b.deaths, b.honorEarned, 1,
           "Human", "Warrior", "WARRIOR", b.damageDone, b.healingDone
end
function GetNumBattlefieldStats() return MOCK.bg and 1 or 0 end
function GetBattlefieldStatData(playerIndex, statIndex)
    return MOCK.bg and MOCK.bg.objectives or 0
end

-- ── Secret values (ADR 0332 D4) ──────────────────────────────────────────────
-- The Forever client's restricted-value system: a combat-readable stat can succeed
-- (the accessor CALL does not error) yet answer a value the addon may hold but not
-- inspect. Modelled as ONE reusable sentinel table, defined UNCONDITIONALLY here (not
-- behind any profile toggle -- only `issecretvalue` itself, below, is togglable) so
-- every accessor mock in the stat-sheet section can return it. Its metatable raises
-- the EXACT message measured on the beta client (ADR 0332 Context) for every
-- arithmetic/comparison/concatenation metamethod; `__tostring` answers "<secret
-- number>" (also measured); a plain (non-metatable) `__secret__` field lets the
-- HOST-SIDE `_to_py` below detect it without needing a Lua call. Deliberately does
-- NOT touch `type()` (both design lenses agreed: unmeasured, and Lua's `type()` can't
-- be overridden per-value anyway) -- `type(MOCK.SECRET_VALUE)` stays "table", exactly
-- as `type()` of a real secret number reports "number" and is out of this harness's
-- concern.
local function _secretRaise() error("attempt to perform arithmetic on a secret number value") end
MOCK.SECRET_VALUE = setmetatable({ __secret__ = true }, {
    __add = _secretRaise, __sub = _secretRaise, __mul = _secretRaise, __div = _secretRaise,
    __mod = _secretRaise, __pow = _secretRaise, __unm = _secretRaise,
    __lt = _secretRaise, __le = _secretRaise, __concat = _secretRaise,
    __tostring = function() return "<secret number>" end,
})
-- `issecretvalue(v)` (ADR 0332 D1): true iff `v` IS the sentinel above. A bare global,
-- like `WOW_PROJECT_ID` -- present here unconditionally, then toggled off per client
-- profile via `_TOGGLABLE_API`/`MOCK_APPLY_API_PROFILE` below, so a profile that omits
-- "issecretvalue" from its `api` list (every classic_era* profile) correctly nils it
-- back out, modelling a client with no secret-value system at all.
function issecretvalue(v) return v == MOCK.SECRET_VALUE end

-- ── ADR 0393 (the hearthstone cooldown): C_Container.GetItemCooldown + GetBindLocation ──
-- `C_Container.GetItemCooldown(itemId)` -> (start, duration, enable): start is on the GetTime()
-- clock. Unstaged ids answer the measured ready stone (0, 0, 1). Each call is recorded in
-- MOCK.itemCooldownCalls (the id asked). A staged entry can answer the secret sentinel in any
-- slot, a non-number, nil, or raise. Defined on every client, removable with `absent_api`.
MOCK.itemCooldown = {}
MOCK.itemCooldownCalls = {}
function MOCK_SET_ITEM_COOLDOWN(id, entry) MOCK.itemCooldown[id] = entry end
C_Container.GetItemCooldown = function(itemId)
    MOCK.itemCooldownCalls[#MOCK.itemCooldownCalls + 1] = itemId
    local c = MOCK.itemCooldown[itemId]
    if not c then return 0, 0, 1 end
    if c.raises then error("GetItemCooldown failed") end
    return c.start, c.duration, c.enable
end
-- `GetBindLocation()` -> the inn name (a string); MOCK.bind is a string, nil, or the sentinel.
MOCK.bind = "The Crossroads"
MOCK.bindRaises = false
function GetBindLocation()
    if MOCK.bindRaises then error("GetBindLocation failed") end
    return MOCK.bind
end
function MOCK_SET_BIND_LOCATION(v, raises) MOCK.bind = v; MOCK.bindRaises = raises and true or false end

-- ── ADR 0391 (item durability) ─────────────────────────────────────────────────
-- Worn: `GetInventoryItemDurability(slot)` -> (cur, max), nil for an item without durability or
-- an empty slot. While MOCK.durabLoaded is false EVERY slot answers nil (the measured login
-- window: the client has not loaded durability yet). Carried: `C_Container.GetContainerItemDurability(
-- bag, slot)` -> (cur, max) | nil. Every call of either is counted (MOCK.durabReads) and the bag
-- reads are logged in order (MOCK.durabBagLog) so a spec can prove the bank is never read.
-- Values pass through verbatim (numbers, the secret sentinel, junk), staged by the Python side.
-- `C_TooltipInfo.GetInventoryItem(unit, slot)` / `GetBagItem(bag, slot)` answer a tooltip-data
-- table whose `repairCost` is the staged value (absent when none is staged, as measured for an
-- item with nothing to repair). `GetInventoryAlertStatus(index)` -> 0/1/2 over the eleven alert
-- slots; `C_GameRules.IsGameRuleActive(Enum.GameRule.RepairArmorDisabled)` -> MOCK.repairDisabled.
-- `GetInventoryItemID(unit, slot)` reads the equipped link. All are plain definitions, so an
-- Era profile has them too and `absent_api=` removes any one.
MOCK.durab = {}
MOCK.durabLoaded = true
MOCK.durabReads = 0
MOCK.durabBagLog = {}
MOCK.bagDurab = {}
MOCK.invCost = {}
MOCK.bagCost = {}
MOCK.invAlert = {}
MOCK.repairDisabled = false
function GetInventoryItemDurability(slot)
    MOCK.durabReads = MOCK.durabReads + 1
    if not MOCK.durabLoaded then return nil end
    local d = MOCK.durab[slot]
    if not d then return nil end
    return d[1], d[2]
end
C_Container.GetContainerItemDurability = function(bag, slot)
    MOCK.durabReads = MOCK.durabReads + 1
    MOCK.durabBagLog[#MOCK.durabBagLog + 1] = { bag, slot }
    local d = MOCK.bagDurab[tostring(bag) .. ":" .. tostring(slot)]
    if not d then return nil end
    return d[1], d[2]
end
function MOCK_TIP_WITH_COST(cost)
    if cost == nil then return { lines = {} } end
    return { lines = {}, repairCost = cost }
end
C_TooltipInfo.GetInventoryItem = function(unit, slot) return MOCK_TIP_WITH_COST(MOCK.invCost[slot]) end
C_TooltipInfo.GetBagItem = function(bag, slot)
    return MOCK_TIP_WITH_COST(MOCK.bagCost[tostring(bag) .. ":" .. tostring(slot)])
end
function GetInventoryAlertStatus(index) return MOCK.invAlert[index] or 0 end
Enum.GameRule = { RepairArmorDisabled = 17 }
-- ADR 0465: the Forever client has C_GameRules.IsHardcoreActive and answers a non-nilable
-- bool; the faithful default is false (a Normal/PvP/RP realm). MOCK_SET_HARDCORE bends it.
MOCK.hardcore = false
MOCK.hardcoreMode = "answer"
MOCK.hardcoreCalls = 0
MOCK.gameRules = {
    IsGameRuleActive = function(rule)
        return rule == Enum.GameRule.RepairArmorDisabled and MOCK.repairDisabled
    end,
    IsHardcoreActive = function()
        MOCK.hardcoreCalls = MOCK.hardcoreCalls + 1
        local m = MOCK.hardcoreMode
        if m == "raises" then error("IsHardcoreActive raised") end
        if m == "secret" then return MOCK.SECRET_VALUE end
        if m == "string" then return "yes" end
        if m == "number" then return 1 end
        if m == "nil" then return nil end
        return MOCK.hardcore
    end,
}
C_GameRules = MOCK.gameRules
function MOCK_SET_HARDCORE(mode, value)
    if mode == "no_namespace" then C_GameRules = nil; return end
    C_GameRules = MOCK.gameRules
    if mode == "no_function" then
        C_GameRules = { IsGameRuleActive = MOCK.gameRules.IsGameRuleActive }
        return
    end
    MOCK.hardcoreMode = mode
    if mode == "answer" then MOCK.hardcore = value end
end
function GetInventoryItemID(unit, slot)
    local link = MOCK.equippedLinks[slot]
    if type(link) ~= "string" then return nil end
    return tonumber(link:match("item:(%d+)"))
end
function MOCK_SET_WORN_DURABILITY(slot, cur, max)
    if cur == nil and max == nil then MOCK.durab[slot] = nil else MOCK.durab[slot] = { cur, max } end
end
function MOCK_SET_INV_COST(slot, cost) MOCK.invCost[slot] = cost end
function MOCK_SET_BAG_DURABILITY(bag, slot, cur, max)
    local k = tostring(bag) .. ":" .. tostring(slot)
    if cur == nil and max == nil then MOCK.bagDurab[k] = nil else MOCK.bagDurab[k] = { cur, max } end
end
function MOCK_SET_BAG_COST(bag, slot, cost) MOCK.bagCost[tostring(bag) .. ":" .. tostring(slot)] = cost end
function MOCK_SET_INV_ALERT(index, status) MOCK.invAlert[index] = status end
function MOCK_SET_REPAIR_DISABLED(flag)
    if flag == nil then C_GameRules = nil else C_GameRules = MOCK.gameRules; MOCK.repairDisabled = flag end
end

-- ── Character stat-sheet snapshot (ADR 0126, corrected by ADR 0300) ──────────
-- ADR 0300 D6: `captureStats` called five APIs Classic Era 1.15.9 does not have
-- (UnitSpellDamage, GetCombatRatingBonus via CR_CRIT_MELEE/CR_HIT_MELEE, UnitDodge,
-- UnitParry, UnitBlock). Those globals are DELETED here, not stubbed — the harness's
-- job is to be the client, and a mock that answers a call the real client refuses
-- manufactures a green (that is the whole bug this ADR fixes). A lingering call to
-- any of them now errors inside its own pcall, exactly like the real client.
--
-- Purely ADDITIVE otherwise. Every field defaults to a non-zero value (see
-- `_STAT_DEFAULTS`/`_SCHOOL_STAT_DEFAULTS` below) so a bare `set_stats()` + trigger +
-- `flush_timers()` writes a COMPLETE snapshot. The green-phase stat-sheet capture
-- must read the REAL Era stat APIs defined here; because it is DEBOUNCED (ADR 0126),
-- a spec arms the snapshot with a trigger (PLAYER_EQUIPMENT_CHANGED / UNIT_STATS /
-- COMBAT_RATING_UPDATE / PLAYER_LOGIN) then delivers the one-shot timer via FLUSH_TIMERS().
--
-- Multi-return APIs (UnitStat/UnitAttackPower/UnitArmor/UnitDefense) answer DISTINCT values
-- per slot, so reading the wrong one FAILS a spec (GitHub #28). They used to mirror one value
-- into every slot, which made the base-vs-effective choice unwriteable as a test and is how
-- `armor` shipped understated for two months across ADRs 0126 and 0300 (#24).
--
-- `MOCK.stats.<field>` is the number THE GAME SHOWS — the paperdoll value — and each stub
-- derives the other slots from it, so a spec asserting what it staged is asserting the
-- displayed value. The shapes below are the real Era 1.15.9 client's, measured in-game on a
-- buffed level 28 Paladin rather than taken from the API docs (ADR 0300's own lesson):
--
--   ARMOR 958 1233 1233 275 0   -> base, effective, armor, posBuff, negBuff; base+pos-neg == effective
--   AP    235 63 0              -> base, posBuff, negBuff; NO effective slot, the sum is the value
--   DEF   141 0                 -> base, modifier; the sum is the value
--   STA   100 100 48 0          -> slot 1 == slot 2 even with a live 48-point buff
--
-- UnitStat is the deliberate exception: slot 1 already carries the buffed total on this
-- client, so the mock mirrors it ON PURPOSE and keeps a non-zero posBuff beside it. Do not
-- "fix" that for symmetry with UnitArmor — the measurement above is why.
-- Resistance SCHOOL INDICES ARE the harness-pinned contract (WoW's standard mapping) the
-- green-phase must query through UnitResistance("player", school):
--   2 = Fire, 3 = Nature, 4 = Frost, 5 = Shadow, 6 = Arcane   (0 = Armor, 1 = Holy)
-- `MOCK.stats.schools` is a SEPARATE index — the SPELL SCHOOL mapping (1=Physical,
-- 2=Holy, 3=Fire, 4=Nature, 5=Frost, 6=Shadow, 7=Arcane, ADR 0300 D2) — and must NEVER
-- be wired to the UnitResistance mapping above: they number the same schools
-- differently (Fire is resist-index 2 but spell-school-index 3), so conflating them
-- is a real, catchable bug (tests/test_addon_stats.py's school-index test).
MOCK.stats = {
    str = 0, agi = 0, sta = 0, int = 0, spi = 0,
    ap = 0, rap = 0,
    meleeCritPct = 0, rangedCritPct = 0, meleeHitPct = 0, spellHitPct = 0,
    defense = 0, dodgePct = 0, parryPct = 0, blockPct = 0,
    armor = 0, hpMax = 0, manaMax = 0,
    -- The buff/modifier halves of the multi-return stat APIs (#28). Non-zero by default so
    -- the slots genuinely DIFFER and a wrong-slot read fails; see the shapes comment above.
    armorPosBuff = 0, apPosBuff = 0, defenseModifier = 0, statPosBuff = 0,
    resist = { [2] = 0, [3] = 0, [4] = 0, [5] = 0, [6] = 0 },
    schools = {
        [1] = { sp = 0, critPct = 0 }, [2] = { sp = 0, critPct = 0 },
        [3] = { sp = 0, critPct = 0 }, [4] = { sp = 0, critPct = 0 },
        [5] = { sp = 0, critPct = 0 }, [6] = { sp = 0, critPct = 0 },
        [7] = { sp = 0, critPct = 0 },
    },
}
-- Accessor names (or "Name(school)" for the two per-school ones, ADR 0300 R4) mapped
-- to true make that accessor ERROR — the pcall-skip path (mirrors MOCK.pvpApiAbsent's
-- UnitPVPRank error pattern, MOCK_SET_PVP_API_ABSENT precedent).
MOCK.statApiAbsent = {}
-- Accessor names (same keying as MOCK.statApiAbsent — bare name or "Name(school)")
-- mapped to true make that accessor return MOCK.SECRET_VALUE in place of EVERY
-- numeric value it returns, on every call (ADR 0332 D4, harness addition 3) — a
-- DIFFERENT client condition from statApiAbsent: the call SUCCEEDS (no error), it
-- just hands back something the addon may not compute on.
MOCK.statSecret = {}
function MOCK_SET_STAT(key, value) MOCK.stats[key] = value end
function MOCK_SET_RESIST(school, value) MOCK.stats.resist[school] = value end
function MOCK_SET_SCHOOL_STAT(school, sp, critPct)
    local s = MOCK.stats.schools[school]
    if not s then s = { sp = 0, critPct = 0 }; MOCK.stats.schools[school] = s end
    if sp ~= nil then s.sp = sp end
    if critPct ~= nil then s.critPct = critPct end
end
function MOCK_SET_STAT_API_ABSENT(name) MOCK.statApiAbsent[name] = true end
-- Mirrors MOCK_CLEAR_BG: models an accessor RECOVERING between two captures within the
-- same test (the harness's only way to prove the debounced snapshot wholesale-OVERWRITES
-- its degraded list rather than merging across captures).
function MOCK_CLEAR_STAT_API_ABSENT(name) MOCK.statApiAbsent[name] = nil end
function MOCK_SET_STAT_SECRET(name) MOCK.statSecret[name] = true end
function MOCK_CLEAR_STAT_SECRET(name) MOCK.statSecret[name] = nil end

-- Real Era stat APIs the snapshot reads (ADR 0126/0300 "Implementation impact"). Return
-- positions are the harness-pinned contract (see the interface spec); the green-phase
-- reads through them. Each now checks MOCK.statSecret FIRST (ADR 0332 D4): a secreted
-- accessor's CALL still succeeds (unlike statApiAbsent, which errors) — it just answers
-- MOCK.SECRET_VALUE in EVERY slot it would normally fill, faithfully modelling the
-- real client (the call doesn't fail; only arithmetic/inspection on the result does).
-- GitHub #44 (ADR 0300 D8 gap): these eight multi-return accessors are called by
-- `captureStats` through a RAW `pcall`, not the named `readStat()` helper, so until
-- that gap is closed a failing one is never appended to `["degraded"]`. Each now also
-- checks `MOCK.statApiAbsent` (mirroring the per-school `GetSpellBonusDamage`/
-- `GetSpellCritChance` idiom above, keyed the SAME way — bare name, or
-- "Name(arg)" where `captureStats` calls it with a distinguishing argument) so a spec
-- can model "this accessor is absent on this client build" for these eight too. This
-- is purely additive: nothing every pre-existing stats spec does sets these keys, so
-- their behaviour is unchanged for every caller that doesn't opt in.
function UnitStat(unit, i)
    if MOCK.statSecret["UnitStat"] then
        return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE
    end
    local key = "UnitStat(" .. tostring(i) .. ")"
    if MOCK.statApiAbsent[key] then error(key .. " unavailable on this client") end
    local s = MOCK.stats
    local v = ({ s.str, s.agi, s.sta, s.int, s.spi })[i] or 0
    -- Slots 1 and 2 BOTH carry the buffed total on the real client (measured: STA 100 100 48 0),
    -- so reading either is correct here; the non-zero posBuff is live beside them precisely so a
    -- capture that "corrects" this by adding it double-counts and fails.
    return v, v, MOCK.stats.statPosBuff, 0
end
-- UnitAttackPower has NO effective slot: the displayed value IS base + posBuff - negBuff, so
-- the base is derived back off the staged (displayed) number.
function UnitAttackPower(unit)
    if unit == "pet" then return MOCK_PET_UnitAttackPower() end   -- ADR 0394 harness addition
    if MOCK.statSecret["UnitAttackPower"] then
        return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE
    end
    if MOCK.statApiAbsent["UnitAttackPower"] then error("UnitAttackPower unavailable on this client") end
    return MOCK.stats.ap - MOCK.stats.apPosBuff, MOCK.stats.apPosBuff, 0
end
function UnitRangedAttackPower(unit)
    if MOCK.statSecret["UnitRangedAttackPower"] then
        return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE
    end
    if MOCK.statApiAbsent["UnitRangedAttackPower"] then error("UnitRangedAttackPower unavailable on this client") end
    return MOCK.stats.rap - MOCK.stats.apPosBuff, MOCK.stats.apPosBuff, 0
end

-- The seven Era 1.15.9 zero-arg accessors ADR 0300 D1 reads through (each cited
-- individually — every one is a base-client Classic Era API except GetSpellHitModifier,
-- which the wiki reports alongside a Patch 4.0.1 introduction; ADR 0300 D8 note).
function GetCritChance()          -- Era 1.15.9 base client: melee crit %
    if MOCK.statSecret["GetCritChance"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetCritChance"] then error("GetCritChance unavailable on this client") end
    return MOCK.stats.meleeCritPct
end
function GetRangedCritChance()    -- Era 1.15.9 base client: ranged crit %
    if MOCK.statSecret["GetRangedCritChance"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetRangedCritChance"] then error("GetRangedCritChance unavailable on this client") end
    return MOCK.stats.rangedCritPct
end
function GetHitModifier()         -- Era 1.15.9 base client: melee hit %
    if MOCK.statSecret["GetHitModifier"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetHitModifier"] then error("GetHitModifier unavailable on this client") end
    return MOCK.stats.meleeHitPct
end
function GetSpellHitModifier()    -- Era 1.15.9, Patch 4.0.1+ per the wiki: spell hit %
    if MOCK.statSecret["GetSpellHitModifier"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetSpellHitModifier"] then error("GetSpellHitModifier unavailable on this client") end
    return MOCK.stats.spellHitPct
end
function GetDodgeChance()         -- Era 1.15.9 base client: dodge %
    if MOCK.statSecret["GetDodgeChance"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetDodgeChance"] then error("GetDodgeChance unavailable on this client") end
    return MOCK.stats.dodgePct
end
function GetParryChance()         -- Era 1.15.9 base client: parry %
    if MOCK.statSecret["GetParryChance"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetParryChance"] then error("GetParryChance unavailable on this client") end
    return MOCK.stats.parryPct
end
function GetBlockChance()         -- Era 1.15.9 base client: block %
    if MOCK.statSecret["GetBlockChance"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["GetBlockChance"] then error("GetBlockChance unavailable on this client") end
    return MOCK.stats.blockPct
end

-- The two Era 1.15.9 one-arg (per-school) accessors ADR 0300 D2 reads through, over
-- ALL SEVEN spell schools (including Physical). Absence is keyed by the FORMATTED
-- "Name(school)" string (ADR 0300 R4), so ONE school can degrade independently of its
-- six siblings (MOCK_SET_STAT_API_ABSENT("GetSpellBonusDamage(3)")) — secrecy (ADR 0332)
-- is keyed the SAME way, so one school's spell power can be secret independently too.
function GetSpellBonusDamage(school)   -- Era 1.15.9 base client: spell power for `school`
    local key = "GetSpellBonusDamage(" .. tostring(school) .. ")"
    if MOCK.statSecret[key] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent[key] then error(key .. " unavailable on this client") end
    local s = MOCK.stats.schools[school]
    return s and s.sp or 0
end
function GetSpellCritChance(school)    -- Era 1.15.9 base client: spell crit % for `school`
    local key = "GetSpellCritChance(" .. tostring(school) .. ")"
    if MOCK.statSecret[key] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent[key] then error(key .. " unavailable on this client") end
    local s = MOCK.stats.schools[school]
    return s and s.critPct or 0
end

-- base, modifier — the displayed defense is their SUM, so the base is derived back off it.
function UnitDefense(unit)
    if MOCK.statSecret["UnitDefense"] then
        return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE
    end
    if MOCK.statApiAbsent["UnitDefense"] then error("UnitDefense unavailable on this client") end
    return MOCK.stats.defense - MOCK.stats.defenseModifier, MOCK.stats.defenseModifier
end
-- ADR 0415: Forever's defense accessor (skill rank, gear modifier; measured 53,0 / 53,1 in the
-- ledger pass `defense_skill`); absent on Era (1.15.9 facet pass). `MOCK.stats.defenseSkillAnswer`
-- is an optional raw override ({nil, 0} / {53}) for the non-number-answer specs.
function UnitDefenseSkill(unit)
    if MOCK.statSecret["UnitDefenseSkill"] then return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["UnitDefenseSkill"] then error("UnitDefenseSkill unavailable on this client") end
    if MOCK.stats.defenseSkillAnswer then
        local r = MOCK.stats.defenseSkillAnswer
        return r[1], r[2]
    end
    return MOCK.stats.defense - MOCK.stats.defenseModifier, MOCK.stats.defenseModifier
end
function UnitArmor(unit)
    if unit == "pet" then return MOCK_PET_UnitArmor() end   -- ADR 0394 harness addition
    if MOCK.statSecret["UnitArmor"] then
        return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE
    end
    if MOCK.statApiAbsent["UnitArmor"] then error("UnitArmor unavailable on this client") end
    local a = MOCK.stats.armor            -- what the paperdoll shows (effective)
    local pos = MOCK.stats.armorPosBuff
    return a - pos, a, a, pos, 0          -- base, effectiveArmor, armor, posBuff, negBuff
end
function UnitResistance(unit, school)
    if unit == "pet" then return MOCK_PET_UnitResistance(school) end   -- ADR 0394 harness addition
    if MOCK.statSecret["UnitResistance"] then return MOCK.SECRET_VALUE end
    local key = "UnitResistance(" .. tostring(school) .. ")"
    if MOCK.statApiAbsent[key] then error(key .. " unavailable on this client") end
    return MOCK.stats.resist[school] or 0
end
function UnitHealthMax(unit)
    if unit == "pet" then return MOCK_PET_UnitHealthMax() end   -- ADR 0394 harness addition
    if MOCK.statSecret["UnitHealthMax"] then return MOCK.SECRET_VALUE end
    if MOCK.statApiAbsent["UnitHealthMax"] then error("UnitHealthMax unavailable on this client") end
    return MOCK.stats.hpMax
end
function UnitPowerMax(unit, powerType)
    if unit == "pet" then return MOCK_PET_UnitPowerMax(powerType) end   -- ADR 0394 harness addition
    if MOCK.statSecret["UnitPowerMax"] then return MOCK.SECRET_VALUE end
    local key = "UnitPowerMax(" .. tostring(powerType) .. ")"
    if MOCK.statApiAbsent[key] then error(key .. " unavailable on this client") end
    return MOCK.stats.manaMax
end

-- ── Pets (ADR 0394 harness additions; additive, the "player" path above is untouched) ─────────
-- Pet scope is a SEPARATE staged world: `MOCK.petStats` (per-return, the shapes measured on the
-- Forever beta, forever_beta_1.60.1.70338_warlock_pets.json), `MOCK.petBook` (the pet bank of
-- C_SpellBook), `MOCK.petBar` (GetPetActionInfo) and the "pet" unit's family/hasUI/level.
-- UnitArmor / UnitAttackPower / UnitResistance / UnitHealthMax / UnitPowerMax branch on
-- unit == "pet" into the MOCK_PET_* readers below; every other unit keeps the player path.
-- Secrecy and absence are pet-scoped (`MOCK.petStatSecret` / `MOCK.petStatAbsent`, keyed by the
-- bare accessor name or "Name(arg)") so a player-stat spec is unaffected. Every pet read is
-- counted per accessor in `MOCK.petCalls` (observability for the debounce collapse).
MOCK.petStatDefaults = {
    armor = 362, armorPosBuff = 116,                  -- UnitArmor -> base 246, effective 362
    apBase = 44, apPos = 3, apNeg = 0,                -- UnitAttackPower -> 44, 3, 0 (no effective slot)
    dmgMin = 18.777730941772, dmgMax = 24.768741607666,
    dmgOffMin = 9.3888654708862, dmgOffMax = 12.384370803833,
    dmgPosBonus = 0, dmgNegBonus = 0, dmgPercent = 1,
    attackSpeed = 1.5,                                -- UnitAttackSpeed("pet") first return
    spellPower = 2, petHit = 5, petSpellHit = 6, petMeleeHaste = 7, spellHaste = 8,
    fireRes = 10, natureRes = 20, frostRes = 30, shadowRes = 40, arcaneRes = 50,
}
MOCK.petStats = {}
MOCK.petStatSecret = {}
MOCK.petStatAbsent = {}
MOCK.petCalls = {}
MOCK.petBook = nil
MOCK.petBookCalls = {}
MOCK.petBar = {}
function MOCK_PET_RESET_STATS()
    for k, v in pairs(MOCK.petStatDefaults) do MOCK.petStats[k] = v end
end
MOCK_PET_RESET_STATS()
function MOCK_PET_SET_STAT(key, value) MOCK.petStats[key] = value end
function MOCK_PET_SET_SECRET(name, flag) MOCK.petStatSecret[name] = flag and true or nil end
function MOCK_PET_SET_ABSENT(name, flag) MOCK.petStatAbsent[name] = flag and true or nil end
function MOCK_PET_CALLS(name) return MOCK.petCalls[name] or 0 end
-- Count the call; true when the accessor is staged secret, raise when staged absent.
function _petGate(name, key)
    MOCK.petCalls[name] = (MOCK.petCalls[name] or 0) + 1
    if MOCK.petStatSecret[name] or (key and MOCK.petStatSecret[key]) then return true end
    if MOCK.petStatAbsent[name] or (key and MOCK.petStatAbsent[key]) then
        error(name .. " unavailable on this client")
    end
    return false
end
function _petStats() return MOCK.petStats end
function _petSecret5() local v = MOCK.SECRET_VALUE; return v, v, v, v, v end
function MOCK_PET_UnitArmor()
    if _petGate("UnitArmor") then return _petSecret5() end
    local s = _petStats()
    return s.armor - s.armorPosBuff, s.armor, s.armor, s.armorPosBuff, 0   -- base, effective, armor, pos, neg
end
function MOCK_PET_UnitAttackPower()
    if _petGate("UnitAttackPower") then return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE, MOCK.SECRET_VALUE end
    local s = _petStats()
    return s.apBase, s.apPos, s.apNeg
end
function MOCK_PET_UnitResistance(school)
    if _petGate("UnitResistance", "UnitResistance(" .. tostring(school) .. ")") then return MOCK.SECRET_VALUE end
    local s = _petStats()
    local key = ({ [2] = "fireRes", [3] = "natureRes", [4] = "frostRes", [5] = "shadowRes", [6] = "arcaneRes" })[school]
    return key and s[key] or 0
end
function MOCK_PET_UnitHealthMax()
    if _petGate("UnitHealthMax") then return MOCK.SECRET_VALUE end
    local x = MOCK.units["pet"]
    return x and x.hpMax or 0
end
function MOCK_PET_UnitPowerMax(powerType)
    if _petGate("UnitPowerMax", "UnitPowerMax(" .. tostring(powerType) .. ")") then return MOCK.SECRET_VALUE end
    local x = MOCK.units["pet"]
    return x and x.powerMax or 0
end
-- UnitDamage -> min, max, offMin, offMax, posBonus, negBonus, percent (measured row `dmg`).
function UnitDamage(unit)
    if unit ~= "pet" then return 0, 0, 0, 0, 0, 0, 1 end
    if _petGate("UnitDamage") then
        local v = MOCK.SECRET_VALUE
        return v, v, v, v, v, v, v
    end
    local s = _petStats()
    return s.dmgMin, s.dmgMax, s.dmgOffMin, s.dmgOffMax, s.dmgPosBonus, s.dmgNegBonus, s.dmgPercent
end
-- UnitAttackSpeed -> mainhand, offhand (the client's pet damage line reads the first return).
function UnitAttackSpeed(unit)
    if unit ~= "pet" then return 2, 0 end
    if _petGate("UnitAttackSpeed") then return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE end
    return _petStats().attackSpeed, 0
end
function UnitSpellHaste(unit)
    if unit ~= "pet" then return 0 end
    if _petGate("UnitSpellHaste") then return MOCK.SECRET_VALUE end
    return _petStats().spellHaste
end
function GetPetSpellBonusDamage()
    if _petGate("GetPetSpellBonusDamage") then return MOCK.SECRET_VALUE end
    return _petStats().spellPower
end
function GetPetHitChanceModifier()
    if _petGate("GetPetHitChanceModifier") then return MOCK.SECRET_VALUE end
    return _petStats().petHit
end
function GetPetSpellHitChanceModifier()
    if _petGate("GetPetSpellHitChanceModifier") then return MOCK.SECRET_VALUE end
    return _petStats().petSpellHit
end
function GetPetMeleeHaste()
    if _petGate("GetPetMeleeHaste") then return MOCK.SECRET_VALUE end
    return _petStats().petMeleeHaste
end
-- The pet unit. HasPetUI answers (hasUI, isHunterPet) like the client (measured `true false`).
function MOCK_SET_PET_UNIT(guid, name, familyName, familyId, level, hpMax, powerMax, powerType, hasUI)
    MOCK.units["pet"] = { guid = guid, name = name, level = level, hpMax = hpMax, powerMax = powerMax,
        powerType = powerType, hasUI = hasUI and true or false,
        family = familyName ~= nil and { name = familyName, id = familyId } or nil }
end
function MOCK_DISMISS_PET() MOCK.units["pet"] = nil end
function MOCK_SET_PET_SECRET(field, flag)
    local x = MOCK.units["pet"]
    if not x then return end
    x[field .. "Secret"] = flag and true or nil
end
function MOCK_SET_CLASS(unit, token, classId)
    local x = MOCK.units[unit]
    if not x then x = {}; MOCK.units[unit] = x end
    x.class = token
    x.classId = classId
    x.localizedClass = token and (token:sub(1, 1) .. token:sub(2):lower()) or nil
end
function HasPetUI()
    local x = MOCK.units["pet"]
    return (x ~= nil and x.hasUI == true), false
end
function UnitCreatureFamily(unit)
    if unit == "pet" then MOCK.petCalls["UnitCreatureFamily"] = (MOCK.petCalls["UnitCreatureFamily"] or 0) + 1 end
    local x = MOCK.units[unit]
    if unit ~= "pet" or not x then return end
    if x.familySecret then return MOCK.SECRET_VALUE, MOCK.SECRET_VALUE end
    if not x.family then return end
    return x.family.name, x.family.id
end
function UnitPowerType(unit)
    local x = MOCK.units[unit]
    return (x and x.powerType) or 0, "MANA"
end
-- GetPetActionInfo(i) -> name, texture, isToken, isActive, autoCastAllowed, autoCastEnabled,
-- spellID, checksRange, inRange (measured order). An empty slot answers a single nil.
function GetPetActionInfo(i)
    local s = MOCK.petBar[i]
    if not s then return nil end
    return s.name, s.texture or 0, s.isToken and 1 or nil, s.isActive or false,
           s.autoCastAllowed or false, s.autoCastEnabled or false, s.spellID, false, false
end
function MOCK_SET_PET_BAR(slots) MOCK.petBar = slots or {} end
-- The pet bank of C_SpellBook: bank 1 (Enum.SpellBookSpellBank.Pet). Any other bank answers nil.
Enum.SpellBookSpellBank = { Player = 0, Pet = 1 }
C_SpellBook = {
    HasPetSpells = function()
        local b = MOCK.petBook
        if not b then return end
        local n = b.count
        if n == nil then n = b.n end
        if n == nil or (n == 0 and b.count == nil) then return end
        return n, "PET"
    end,
    GetSpellBookItemInfo = function(slot, bank)
        MOCK.petBookCalls[#MOCK.petBookCalls + 1] = { slot = slot, bank = bank }
        if bank ~= 1 then return nil end
        local b = MOCK.petBook
        local e = b and b.entries[slot]
        if not e then return nil end
        local out = {}
        for k, v in pairs(e) do out[k] = v end
        if out.itemType == nil then out.itemType = out.spellID and 1 or 2 end
        return out
    end,
}
-- ADR 0639 H3: `C_SpellBook.IsSpellKnown(spellID, bank)`, answering the staged set (false for
-- an unstaged spell) and recording every call.
_KNOWN_SPELLS = {}
_SPELL_KNOWN_CALLS = {}
C_SpellBook.IsSpellKnown = function(spellID, bank)
    _SPELL_KNOWN_CALLS[#_SPELL_KNOWN_CALLS + 1] = { spell = spellID, bank = bank }
    return _KNOWN_SPELLS[spellID] == true
end
function MOCK_SET_KNOWN_SPELLS(ids)
    _KNOWN_SPELLS = {}
    for _, id in ipairs(ids) do _KNOWN_SPELLS[id] = true end
end
function MOCK_SPELL_KNOWN_CALLS() return _SPELL_KNOWN_CALLS end
function MOCK_SET_PET_BOOK(entries, n, count)
    if entries == nil then MOCK.petBook = nil; return end
    MOCK.petBook = { entries = entries, n = n, count = count }
end
function MOCK_PET_BOOK_CALLS() return MOCK.petBookCalls end

-- ── Hunter pet facets (ADR 0397 harness additions; additive) ──────────────────────────────────
-- The five field accessors (GetPetExperience, C_PetInfo.GetPetLoyalty / GetPetHappiness /
-- GetPetTrainingPoints / GetPetFoodTypes) answer whatever `MOCK_SET_HUNTER_RET` staged (a packed
-- multi-return; nothing staged answers nothing). The stable (C_StableInfo.GetStablePetInfo(i),
-- GetNumStableSlots) answers `MOCK_SET_STABLE`'s slots. GetActivePetList / GetStabledPetList are
-- answered too but only COUNTED: the addon must never call them (ADR 0397 D2). Constants.PetConsts
-- carries the Forever values (PetConstantsDocumentation.lua PetConsts_Camelot).
MOCK.hunterRet = {}
MOCK.hunterCalls = {}
MOCK.stable = { slots = {}, numSlots = nil, calls = {}, numCalls = 0, listCalls = {} }
local function _hunterAnswer(name)
    MOCK.hunterCalls[name] = (MOCK.hunterCalls[name] or 0) + 1
    local r = MOCK.hunterRet[name]
    if not r then return end
    return unpack(r, 1, r.n)
end
function MOCK_SET_HUNTER_RET(name, packed) MOCK.hunterRet[name] = packed end
function MOCK_HUNTER_CALLS(name) return MOCK.hunterCalls[name] or 0 end
function GetPetExperience() return _hunterAnswer("GetPetExperience") end
C_PetInfo = C_PetInfo or {}
function C_PetInfo.GetPetLoyalty() return _hunterAnswer("GetPetLoyalty") end
function C_PetInfo.GetPetHappiness() return _hunterAnswer("GetPetHappiness") end
function C_PetInfo.GetPetTrainingPoints() return _hunterAnswer("GetPetTrainingPoints") end
function C_PetInfo.GetPetFoodTypes() return _hunterAnswer("GetPetFoodTypes") end
Constants = Constants or {}
Constants.PetConsts = { NUM_PET_SLOTS_HUNTER = 3, MAX_STABLE_SLOTS = 2, MAX_SUMMONABLE_HUNTER_PETS = 1 }
C_StableInfo = C_StableInfo or {}
function MOCK_SET_STABLE(slots, numSlots)
    MOCK.stable.slots = slots or {}
    MOCK.stable.numSlots = numSlots
end
function MOCK_STABLE_CALLS() return MOCK.stable.calls end
function MOCK_STABLE_NUM_CALLS() return MOCK.stable.numCalls end
function MOCK_STABLE_LIST_CALLS(name) return MOCK.stable.listCalls[name] or 0 end
function C_StableInfo.GetStablePetInfo(i)
    MOCK.stable.calls[#MOCK.stable.calls + 1] = i
    local s = MOCK.stable.slots[i]
    if not s then return nil end
    local out = {}
    for k, v in pairs(s) do out[k] = v end
    return out
end
function C_StableInfo.GetNumStableSlots()
    MOCK.stable.numCalls = MOCK.stable.numCalls + 1
    return MOCK.stable.numSlots
end
function C_StableInfo.GetActivePetList()
    MOCK.stable.listCalls.GetActivePetList = (MOCK.stable.listCalls.GetActivePetList or 0) + 1
    return {}
end
function C_StableInfo.GetStabledPetList()
    MOCK.stable.listCalls.GetStabledPetList = (MOCK.stable.listCalls.GetStabledPetList or 0) + 1
    return {}
end

-- ── Life-state accessors (ADR 0383 R4) ───────────────────────────────────────
-- `UnitIsDeadOrGhost` / `UnitIsGhost` / `UnitIsDead` / `UnitHealth` are long-standing unit-state
-- functions, so they are defined on EVERY profile (NOT in _TOGGLABLE_API); `forever.json` lists
-- the four as measured. Backed by `MOCK.lifeState` ("alive" default | "dead" | "ghost").
-- Plain booleans, as measured on Forever. `MOCK.lifeApiRaises[name]` makes one raise;
-- `MOCK.lifeApiSecret[name]` makes it answer MOCK.SECRET_VALUE. `UnitHealth` answers the staged
-- number, else the secret sentinel when `MOCK.healthDefaultSecret` (Forever: measured secret at
-- every read), else 0 when dead/ghost and 100 when alive.
MOCK.lifeState = "alive"
MOCK.lifeApiRaises = {}
MOCK.lifeApiSecret = {}
MOCK.healthOverride = nil
MOCK.healthDefaultSecret = false
local function _lifeGate(name)
    if MOCK.lifeApiRaises[name] then error(name .. " unavailable on this client") end
    if MOCK.lifeApiSecret[name] then return true end
    return false
end
function UnitIsDeadOrGhost(unit)
    if _lifeGate("UnitIsDeadOrGhost") then return MOCK.SECRET_VALUE end
    return unit == "player" and MOCK.lifeState ~= "alive"
end
function UnitIsGhost(unit)
    if _lifeGate("UnitIsGhost") then return MOCK.SECRET_VALUE end
    return unit == "player" and MOCK.lifeState == "ghost"
end
function UnitIsDead(unit)
    if _lifeGate("UnitIsDead") then return MOCK.SECRET_VALUE end
    return unit == "player" and MOCK.lifeState == "dead"
end
function UnitHealth(unit)
    if _lifeGate("UnitHealth") then return MOCK.SECRET_VALUE end
    if unit ~= "player" then return 100 end
    if MOCK.healthOverride == "secret" then return MOCK.SECRET_VALUE end
    if MOCK.healthOverride ~= nil then return MOCK.healthOverride end
    if MOCK.healthDefaultSecret then return MOCK.SECRET_VALUE end
    if MOCK.lifeState == "alive" then return 100 end
    return 0
end
function MOCK_SET_LIFE_STATE(state) MOCK.lifeState = state end
function MOCK_SET_UNIT_HEALTH(v) MOCK.healthOverride = v end
function MOCK_SET_LIFE_API(name, kind, flag)
    local t = (kind == "raise") and MOCK.lifeApiRaises or MOCK.lifeApiSecret
    if flag then t[name] = true else t[name] = nil end
end

-- ── Action bars, resolved UI geometry, Edit Mode metadata (ADR 0260) ─────────
-- Purely ADDITIVE. Every field defaults to empty/nil so pre-0260 specs (which never touch
-- action bars) are byte-for-byte unaffected: no action-bar/geometry/editmode event is
-- registered by the pre-0260 addon, so a FIRE of one is a no-op, and the getters below just
-- sit unused.
--
-- Bar/button frames are modeled as DATA-ONLY tables assigned directly into `_G[name]` — NOT
-- `CreateFrame()` results. Real action buttons are pre-existing Blizzard UI objects the
-- addon only READS (`GetRect`/`IsShown`/`GetEffectiveScale`/`.action`), never creates, so
-- this keeps the existing single-`_MOCK_FRAME` event-dispatch contract every OTHER facet's
-- specs depend on completely undisturbed. `MOCK_SEED_BAR` models a bar container frame
-- (e.g. "MainMenuBar" — see the frame-name note below); `MOCK_SEED_BUTTON` models one
-- action button (e.g. "ActionButton1"), carrying a resolvable (or, with `actionSlot=nil`,
-- UNRESOLVABLE per D3) `action` FIELD plus an optional keybinding COMMAND NAME consumed by
-- `GetBindingKey` below (not stored on the frame — real bindings are keyed by command name,
-- not by frame). `MOCK_CLEAR_FRAMES` removes every seeded frame from `_G` for test
-- isolation (mirrors `MOCK_CLEAR_TAXI_NODES`).
--
-- Ground truth (Era 1.15.9, verified in-game 2026-07-24):
--   1. A button's action slot is the plain FIELD `button.action` — NOT
--      `button:GetAttribute("action")`, which is nil on EVERY real action button
--      (`/run print(ActionButton1.action, ActionButton1:GetAttribute("action"))` -> `1 nil`).
--      So `f.action` is set directly on the frame table below; `GetAttribute` is left
--      GENERIC (reads `self._attrs`, which nothing ever populates the "action" key of) —
--      it faithfully returns nil for "action", exactly like the live client, so a
--      GetAttribute-based implementation CANNOT pass against this mock.
--   2. The frame named "ActionBar1" DOES NOT EXIST in the real client — the main bar's
--      actual container frame is "MainMenuBar" (`ActionBar1 MISSING`, `MainMenuBar
--      EXISTS`). The LOGICAL bar name "ActionBar1" stays a good name for captured data to
--      key off of; only the FRAME an implementation must consult for geometry changes. So
--      `MOCK_SEED_BAR` takes the frame NAME it assigns into `_G` directly — a spec seeds
--      under whatever frame name the real client actually exposes (e.g. "MainMenuBar"),
--      independent of whatever logical bar name the addon's own candidate table reports it
--      under.
MOCK.frames = {}   -- name -> seeded frame table (bar or button), tracked for MOCK_CLEAR_FRAMES
local function _MOCK_MAKE_FRAME(name, left, bottom, width, height, shown, scale)
    if shown == nil then shown = true end
    if scale == nil then scale = 1.0 end
    local f = {
        _left = left, _bottom = bottom, _width = width, _height = height,
        _shown = shown and true or false, _scale = scale, _name = name, _attrs = {},
        GetRect = function(self) return self._left, self._bottom, self._width, self._height end,
        IsShown = function(self) return self._shown end,
        GetEffectiveScale = function(self) return self._scale end,
        GetName = function(self) return self._name end,
        GetAttribute = function(self, key) return self._attrs[key] end,
    }
    _G[name] = f
    MOCK.frames[name] = f
    return f
end
-- `name` here is the FRAME name actually assigned into `_G` (ground truth point 2 above) —
-- callers pass whichever frame name the real client exposes for that bar (e.g.
-- "MainMenuBar" for the main bar, "MultiBarRight" for a real multibar frame).
function MOCK_SEED_BAR(name, left, bottom, width, height, shown, scale)
    return _MOCK_MAKE_FRAME(name, left, bottom, width, height, shown, scale)
end
-- `actionSlot` is exposed as the plain FIELD `f.action` (ground truth point 1 above) — NOT
-- staged into `_attrs`, so `GetAttribute("action")` stays nil exactly like the live client.
-- ADR 0603: `boxShown` models the button's `container` (the box the client draws around it).
-- nil seeds NO `container` field (every pre-0603 spec); true/false makes `container:IsShown()`
-- answer it; the string "error" makes `container:IsShown()` raise.
function MOCK_SET_BOX_SHOWN(name, boxShown)
    local f = _G[name]
    if boxShown == nil then
        f.container = nil
        return
    end
    f.container = {
        IsShown = function(self)
            if boxShown == "error" then error("container:IsShown boom") end
            return boxShown
        end,
    }
end
function MOCK_SEED_BUTTON(name, actionSlot, left, bottom, width, height, shown, scale, bindingCommand, boxShown)
    local f = _MOCK_MAKE_FRAME(name, left, bottom, width, height, shown, scale)
    f.action = actionSlot
    f._bindingCommand = bindingCommand
    if boxShown ~= nil then MOCK_SET_BOX_SHOWN(name, boxShown) end
    return f
end
function MOCK_CLEAR_FRAMES()
    for name, _ in pairs(MOCK.frames) do
        _G[name] = nil
    end
    MOCK.frames = {}
end

-- Screen dimensions + UIParent scale — D7's coordinate space every geometry snapshot
-- records. Defaults keep every pre-0260 spec (none reads them) unaffected.
MOCK.screen = { w = 1920.0, h = 1080.0, scale = 1.0 }
function GetScreenWidth() return MOCK.screen.w end
function GetScreenHeight() return MOCK.screen.h end
UIParent = { GetEffectiveScale = function(self) return MOCK.screen.scale end }
function MOCK_SET_SCREEN(w, h, scale)
    MOCK.screen.w = w
    MOCK.screen.h = h
    if scale ~= nil then MOCK.screen.scale = scale end
end

-- ADR 0628 harness additions: the Model/PlayerModel widgets, a GetRect resolver and the
-- Screenshot() mock. Purely additive: nothing here runs for a spec that never touches a Model
-- frame, `set_screen_size` or `Screenshot`.
function MOCK_INIT_MODEL(f)
    f._model, f._unit, f._zoom = false, false, false
    f._modelCalls = {}
    f._zoomCalls = 0
    f.SetModel = function(self, id)
        self._model = id or false
        self._loaded = false
        self._modelCalls[#self._modelCalls + 1] = id == nil and false or id
        MOCK.setModelCalls[#MOCK.setModelCalls + 1] = id == nil and false or id
        -- The client answers every SetModel with OnModelLoaded: at once for a model it already
        -- holds, later for one it must read (measured 2026-12-04, ADR 0628). Specs see the cached
        -- case unless they defer loads (`defer_model_loads`), then finish them by hand.
        if not id then return end
        if MOCK.deferModelLoads then
            MOCK.pendingModelLoads[#MOCK.pendingModelLoads + 1] = self
        else
            MOCK_MODEL_LOADED(self)
        end
    end
    f.SetUnit = function(self, u) self._unit = u or false end
    f.SetPortraitZoom = function(self, z) self._zoom = z; self._zoomCalls = self._zoomCalls + 1 end
    -- ADR 0634: the view's pan inside the frame (FrameAPI: SetViewTranslation(x, y), UI units).
    f._view = { 0, 0 }
    f.SetViewTranslation = function(self, x, y) self._view = { x, y } end
    f.GetPortraitZoom = function(self) return self._zoom or nil end
end
MOCK.setModelCalls = {}
MOCK.deferModelLoads = false
MOCK.missingTextures = {}
MOCK.deferTextureLoads = false
function MOCK_FINISH_TEXTURE_LOADS()
    MOCK.deferTextureLoads = false
    for i = 1, #_MOCK_FRAMES do
        local f = _MOCK_FRAMES[i]
        if rawget(f, "_textureLoaded") == false then f._textureLoaded = true end
    end
end
MOCK.pendingModelLoads = {}
-- The model a frame was last given has loaded: mark it and run the frame's OnModelLoaded.
function MOCK_MODEL_LOADED(f)
    f._loaded = f._model
    local fn = f._scripts and f._scripts.OnModelLoaded
    if fn then fn(f) end
end
function MOCK_FINISH_MODEL_LOADS()
    local pending = MOCK.pendingModelLoads
    MOCK.pendingModelLoads = {}
    for i = 1, #pending do MOCK_MODEL_LOADED(pending[i]) end
end
MOCK.rects = false          -- GetRect stays the no-op stand-in until set_screen_size()
MOCK.forcedRects = {}       -- frame kind or global name -> false (answer nil) | {l,b,w,h}
local function _anchor_rect(rel, owner, depth)
    if type(rel) == "string" then rel = _G[rel] end
    if rel == nil or type(rel) == "number" then rel = rawget(owner, "_parent") or UIParent end
    return MOCK_RESOLVE_RECT(rel, depth + 1)
end
function MOCK_RESOLVE_RECT(f, depth)
    depth = depth or 0
    if f == UIParent then return 0, 0, MOCK.screen.w, MOCK.screen.h end
    if type(f) ~= "table" or depth > 20 then return nil end
    for _, key in ipairs({ rawget(f, "_name") or "", f._kind }) do
        local forced = MOCK.forcedRects[key]
        if forced == false then return nil end
        if type(forced) == "table" then return forced[1], forced[2], forced[3], forced[4] end
    end
    if f._allPoints then
        local rel = f._allPoints
        if rel == true then rel = rawget(f, "_parent") or UIParent end
        return MOCK_RESOLVE_RECT(rel, depth + 1)
    end
    local tl, br, center
    for i = 1, #f._points do
        local p = f._points[i]
        if p.point == "TOPLEFT" then tl = p elseif p.point == "BOTTOMRIGHT" then br = p
        elseif p.point == "CENTER" then center = p end
    end
    local function off(p)
        if type(p.relativeTo) == "number" then return p.relativeTo, p.relativePoint or 0 end
        return p.x or 0, p.y or 0
    end
    if tl and br then
        local l, b, w, h = _anchor_rect(tl.relativeTo, f, depth)
        if not l then return nil end
        local tx, ty = off(tl)
        local bx, by = off(br)
        local left, top = l + tx, b + h + ty
        local right, bottom = l + w + bx, b + by
        return left, bottom, right - left, top - bottom
    end
    if center and (f._width or 0) > 0 and (f._height or 0) > 0 then
        local l, b, w, h = _anchor_rect(center.relativeTo, f, depth)
        if not l then return nil end
        local cx, cy = off(center)
        return l + w / 2 + cx - f._width / 2, b + h / 2 + cy - f._height / 2, f._width, f._height
    end
    return nil
end
function MOCK_SET_SCREEN_SIZE(w, h)
    MOCK.rects = true
    MOCK_SET_SCREEN(w, h, nil)
end
function MOCK_FORCE_RECT(key, mode, l, b, w, h)
    if mode == "clear" then MOCK.forcedRects[key] = nil
    elseif mode == "nil" then MOCK.forcedRects[key] = false
    else MOCK.forcedRects[key] = { l, b, w, h } end
end
local function _effectively_shown(f)
    while type(f) == "table" and f ~= UIParent do
        if not f._shown then return false end
        f = rawget(f, "_parent")
    end
    return true
end
-- Screenshot(): snapshots the photo overlay AT CALL TIME (the photo is whatever is drawn at
-- that instant), then records it. MOCK.screenshotRaises makes the call raise instead.
MOCK.screenshots = {}
MOCK.screenshotRaises = nil
function Screenshot()
    if MOCK.screenshotRaises then error(MOCK.screenshotRaises, 2) end
    local snap = { time = time(), overlay_shown = false, shown_player_models = 0,
                   shown_scene_models = 0, has_scene = false }
    local o = _G.Ironledger_CapturePhotoOverlay
    if type(o) == "table" then
        snap.overlay_shown = _effectively_shown(o)
        snap.strata = o._strata
        local ol, ob, ow, oh = MOCK_RESOLVE_RECT(o)
        if ol then snap.overlay_rect = { ol, ob, ow, oh } end
        local bd = rawget(o, "Backdrop")
        if type(bd) == "table" then snap.backdrop_color = bd._colorTexture or nil end
        local sc = rawget(o, "Scene")
        if type(sc) == "table" and sc._kind == "Model" and _effectively_shown(sc) and sc._model then
            snap.has_scene, snap.scene_file = true, sc._model
            snap.scene_loaded = sc._loaded == sc._model
            local sl, sb, sw, sh = MOCK_RESOLVE_RECT(sc)
            if sl then snap.scene_rect = { sl, sb, sw, sh } end
        end
        -- ADR 0633: the Dressing Room painting plate behind the head, as drawn at the call.
        local plate = rawget(o, "Plate")
        snap.plate_shown = false
        if type(plate) == "table" then
            snap.plate_shown = _effectively_shown(plate)
            snap.plate_size = { plate._width or false, plate._height or false }
            local p1 = plate._points[1]
            if p1 then
                snap.plate_point = { p1.point, p1.relativePoint, p1.x or 0, p1.y or 0 }
                snap.plate_on_player = p1.relativeTo == rawget(o, "Player")
            end
            snap.plate_level = plate:GetFrameLevel()
            local fill = rawget(plate, "Fill")
            if type(fill) == "table" then snap.plate_fill = fill._colorTexture or false end
            snap.tiles = {}
            local tiles = rawget(plate, "Tiles")
            for i = 1, (type(tiles) == "table" and #tiles or 0) do
                local t = tiles[i]
                local tp = t._points[1] or {}
                snap.tiles[i] = { path = t._texturePath, shown = _effectively_shown(t),
                                  loaded = t:IsObjectLoaded(), w = t._width or false,
                                  h = t._height or false, point = tp.point or false,
                                  on_plate = tp.relativeTo == plate, x = tp.x or 0, y = tp.y or 0 }
            end
        end
        if type(sc) == "table" then snap.scene_level = sc:GetFrameLevel() end
        local pl = rawget(o, "Player")
        if type(pl) == "table" then
            snap.player_level = pl:GetFrameLevel()
            snap.unit, snap.zoom = pl._unit, pl._zoom
            snap.view = { pl._view and pl._view[1] or 0, pl._view and pl._view[2] or 0 }
            local pl_l, pl_b, pl_w, pl_h = MOCK_RESOLVE_RECT(pl)
            if pl_l then snap.player_rect = { pl_l, pl_b, pl_w, pl_h } end
            snap.width, snap.height = pl_w or pl._width, pl_h or pl._height
        end
    end
    for i = 1, #_MOCK_FRAMES do
        local f = _MOCK_FRAMES[i]
        if _effectively_shown(f) then
            if f._kind == "PlayerModel" then snap.shown_player_models = snap.shown_player_models + 1
            elseif f._kind == "Model" then snap.shown_scene_models = snap.shown_scene_models + 1 end
        end
    end
    MOCK.screenshots[#MOCK.screenshots + 1] = snap
end

-- Per-button keybinding (D9). `GetBindingKey(command)` returns the staged key or nil
-- (unbound) — never an empty string. Keyed by the binding COMMAND NAME, not the frame.
MOCK.bindings = {}
function GetBindingKey(command) return MOCK.bindings[command] end
function MOCK_SET_BINDING(command, key) MOCK.bindings[command] = key end

-- Flat 1..N action-slot contents (D2/D3). `GetActionInfo`/`HasAction` need NO button
-- frame — contents are keyed by the flat slot id alone, independent of the frame walk.
MOCK.actions = {}
function GetActionInfo(slot)
    local a = MOCK.actions[slot]
    if not a then return nil end
    return a.type, a.id, a.subType
end
function HasAction(slot) return MOCK.actions[slot] ~= nil end
function MOCK_SET_ACTION(slot, atype, id, subType)
    MOCK.actions[slot] = { type = atype, id = id, subType = subType }
end
function MOCK_CLEAR_ACTION(slot) MOCK.actions[slot] = nil end

-- ADR 0583 harness additions: the texture the client DRAWS on a button
-- (`C_ActionBar.GetActionTexture(slot)`, global `GetActionTexture`) and the button's label
-- (`C_ActionBar.GetActionText(slot)`, global `GetActionText`). Each arm answers its OWN staged
-- table so a spec can stage the two to DIFFERENT values and prove which one answered. An
-- unstaged slot answers nil (nothing drawn). The values pass through untouched (number, 0,
-- string, boolean) so a spec can pin what the addon accepts. Every call is logged by slot so a
-- spec can assert "read once per occupied slot" and "never read at logout". Deliberately NOT in
-- _TOGGLABLE_API: a spec removes an arm with `drop_api`.
MOCK.actionTexture = { modern = {}, legacy = {} }
MOCK.actionText = { modern = {}, legacy = {} }
MOCK.actionApiError = { texture = false, text = false }
MOCK.actionTextureCalls = {}
MOCK.actionTextCalls = {}
MOCK.macroInfoCalls = {}
local function _actionTextureRead(arm, slot)
    MOCK.actionTextureCalls[#MOCK.actionTextureCalls + 1] = slot
    if MOCK.actionApiError.texture then error("MOCK_ACTION_TEXTURE_ERROR") end
    return MOCK.actionTexture[arm][slot]
end
local function _actionTextRead(arm, slot)
    MOCK.actionTextCalls[#MOCK.actionTextCalls + 1] = slot
    if MOCK.actionApiError.text then error("MOCK_ACTION_TEXT_ERROR") end
    return MOCK.actionText[arm][slot]
end
C_ActionBar = C_ActionBar or {}
C_ActionBar.GetActionTexture = function(slot) return _actionTextureRead("modern", slot) end
C_ActionBar.GetActionText = function(slot) return _actionTextRead("modern", slot) end
function GetActionTexture(slot) return _actionTextureRead("legacy", slot) end
function GetActionText(slot) return _actionTextRead("legacy", slot) end
function MOCK_SET_ACTION_TEXTURE(slot, v, modern, legacy)
    if modern then MOCK.actionTexture.modern[slot] = v end
    if legacy then MOCK.actionTexture.legacy[slot] = v end
end
function MOCK_SET_ACTION_TEXT(slot, v, modern, legacy)
    if modern then MOCK.actionText.modern[slot] = v end
    if legacy then MOCK.actionText.legacy[slot] = v end
end
function MOCK_SET_ACTION_API_ERROR(texture, text)
    MOCK.actionApiError.texture = texture and true or false
    MOCK.actionApiError.text = text and true or false
end
function MOCK_RESET_ACTION_CALL_LOGS()
    MOCK.actionTextureCalls = {}; MOCK.actionTextCalls = {}; MOCK.macroInfoCalls = {}
    -- ADR 0587: the tooltip, binding-text and macro-by-name logs share the reset.
    MOCK.actionTooltipCalls = {}; MOCK.bindingTextCalls = {}; MOCK.macroIndexCalls = {}
end

-- Macro durable identity (D4): `GetMacroInfo(index)` -> name, icon, body, keyed by the
-- UNSTABLE macro index — re-read at every capture, never cached.
MOCK.macros = {}
-- ADR 0417 harness additions: the macro LIST (GetNumMacros, the 120/30 limits, CreateMacro)
-- beside the existing per-index GetMacroInfo. Account macros live at 1..numAccount, character
-- macros at MAX_ACCOUNT_MACROS+1..MAX_ACCOUNT_MACROS+numCharacter, as on the real client.
MAX_ACCOUNT_MACROS = 120
MAX_CHARACTER_MACROS = 30
MOCK.macroState = { numAccount = 0, numCharacter = 0, apiError = false, countReads = 0,
                    createCalls = {}, mutationCalls = {}, failNames = {}, errorNames = {} }
local function _macroInfoRaw(index)
    if MOCK.macroState.apiError then error("macro API unavailable on this client") end
    local m = MOCK.macros[index]
    if not m then return nil end
    return m.name, m.icon, m.body
end
-- ADR 0583: every call the ADDON makes is logged by index; the Python `macro_info()` helper
-- reads through `MOCK_PEEK_MACRO_INFO`, which bypasses the log.
function GetMacroInfo(index)
    MOCK.macroInfoCalls[#MOCK.macroInfoCalls + 1] = index
    return _macroInfoRaw(index)
end
function MOCK_PEEK_MACRO_INFO(index) return _macroInfoRaw(index) end
function GetNumMacros()
    local s = MOCK.macroState
    s.countReads = s.countReads + 1
    if s.apiError then error("macro API unavailable on this client") end
    return s.numAccount, s.numCharacter
end
function MOCK_SET_MACRO(index, name, icon, body)
    MOCK.macros[index] = { name = name, icon = icon, body = body }
end
-- Stage one scope's whole list: `entries` is a Lua array (holes allowed), `n` the count
-- GetNumMacros answers for the scope.
function MOCK_SET_MACROS(kind, entries, n)
    local s = MOCK.macroState
    local base, limit = 0, MAX_ACCOUNT_MACROS
    if kind == "character" then base, limit = MAX_ACCOUNT_MACROS, MAX_CHARACTER_MACROS end
    for i = 1, limit do MOCK.macros[base + i] = nil end
    for i = 1, n do
        local e = entries[i]
        if e then MOCK.macros[base + i] = { name = e.name, icon = e.icon, body = e.body } end
    end
    if kind == "character" then s.numCharacter = n else s.numAccount = n end
end
function CreateMacro(name, icon, body, perCharacter)
    local s = MOCK.macroState
    s.createCalls[#s.createCalls + 1] =
        { name = name, icon = icon, body = body, perCharacter = perCharacter and true or false }
    if s.errorNames[name] then error("CreateMacro failed for " .. tostring(name), 2) end
    if s.failNames[name] then return nil end
    local base, count, limit = 0, s.numAccount, MAX_ACCOUNT_MACROS
    if perCharacter then base, count, limit = MAX_ACCOUNT_MACROS, s.numCharacter, MAX_CHARACTER_MACROS end
    if count >= limit then return nil end
    count = count + 1
    MOCK.macros[base + count] = { name = name, icon = icon, body = body }
    if perCharacter then s.numCharacter = count else s.numAccount = count end
    FIRE("UPDATE_MACROS")   -- the client fires it after a create
    return base + count
end
function EditMacro(...) local s = MOCK.macroState; s.mutationCalls[#s.mutationCalls + 1] = { "EditMacro", ... } end
function DeleteMacro(...) local s = MOCK.macroState; s.mutationCalls[#s.mutationCalls + 1] = { "DeleteMacro", ... } end

-- ADR 0417: MenuUtil.CreateContextMenu(owner, generator) records the CreateButton rows the
-- generator adds so a spec can read the labels and pick one (callback runs as the client would).
MOCK.menu = { buttons = {}, opens = 0 }
MenuUtil = {
    CreateContextMenu = function(owner, generator, ...)
        local root = { _buttons = {} }
        setmetatable(root, { __index = function() return function() end end })
        function root.CreateButton(self, text, callback, data)
            local b = { text = text, callback = callback, data = data }
            self._buttons[#self._buttons + 1] = b
            return b
        end
        generator(owner, root, ...)
        MOCK.menu.buttons = root._buttons
        MOCK.menu.opens = MOCK.menu.opens + 1
    end,
}
-- ADR 0417: the macro window. Load-on-demand (Blizzard_MacroUI), so MacroFrame is nil until the
-- addon-loaded event; materialised hidden. HookScript is recorded (see CreateFrame) and run here.
function MOCK_MATERIALIZE_MACRO_FRAME()
    if MacroFrame == nil then
        local f = CreateFrame("Frame", "MacroFrame", UIParent)
        f._shown = false
    end
end
function MOCK_SHOW_MACRO_FRAME()
    local was = MacroFrame._shown
    MacroFrame:Show()
    if not was then
        for _, fn in ipairs(MacroFrame._hooks.OnShow or {}) do fn(MacroFrame) end
    end
end
function MOCK_HIDE_MACRO_FRAME()
    local was = MacroFrame._shown
    MacroFrame:Hide()
    if was then
        for _, fn in ipairs(MacroFrame._hooks.OnHide or {}) do fn(MacroFrame) end
    end
end

-- ADR 0587 harness additions ------------------------------------------------------------
-- (1) Edit Mode registry: `EditModeManagerFrame.registeredSystemFrames`, an array of frame
-- tables carrying `.system`, `.systemIndex` (nil when single-instance) and the methods
-- GetSystemName / IsShown / GetEffectiveScale / GetRect, plus an optional `.totFrame` child
-- (IsShown / GetEffectiveScale / GetRect, NO GetSystemName). Absent by default. Each method
-- may be told to RAISE per frame (`frame._raises[method]`), and every call is counted per
-- frame key so a spec can pin "one walk per pass". `Enum.EditModeSystem` /
-- `Enum.EditModeUnitFrameSystemIndices` are MERGED into, never replaced.
MOCK.edit587 = { calls = {} }
function MOCK_SET_EDIT_MODE_ENUMS(sys, unit)
    Enum.EditModeSystem = Enum.EditModeSystem or {}
    for k, v in pairs(sys) do Enum.EditModeSystem[k] = v end
    Enum.EditModeUnitFrameSystemIndices = Enum.EditModeUnitFrameSystemIndices or {}
    for k, v in pairs(unit) do Enum.EditModeUnitFrameSystemIndices[k] = v end
end
function MOCK_DROP_UNIT_FRAME_INDICES() Enum.EditModeUnitFrameSystemIndices = nil end
function MOCK_BUILD_EM_FRAME(spec, part)
    local key = tostring(spec.system) .. ":" .. tostring(spec.systemIndex or "-")
    if part then key = key .. ":" .. part end
    local f = { system = spec.system, systemIndex = spec.systemIndex, _raises = {}, _emKey = key }
    if spec.bare then return f end
    local function count(self, m)
        local c = MOCK.edit587.calls[self._emKey]
        if not c then c = { GetRect = 0, IsShown = 0, GetSystemName = 0, GetEffectiveScale = 0 }
            MOCK.edit587.calls[self._emKey] = c end
        c[m] = c[m] + 1
        if self._raises[m] then error("MOCK_EDIT_MODE_" .. m .. "_ERROR") end
    end
    if not part then
        function f.GetSystemName(self) count(self, "GetSystemName"); return spec.name end
    end
    function f.IsShown(self) count(self, "IsShown"); return spec.shown end
    function f.GetEffectiveScale(self) count(self, "GetEffectiveScale"); return spec.scale or 1.0 end
    function f.GetRect(self)
        count(self, "GetRect")
        local r = spec.rect
        if r then return r[1], r[2], r[3], r[4] end
    end
    if spec.tot and not part then f.totFrame = MOCK_BUILD_EM_FRAME(
        { system = spec.system, systemIndex = spec.systemIndex, shown = spec.tot.shown,
          rect = spec.tot.rect, scale = spec.tot.scale }, "totFrame") end
    return f
end
function MOCK_SET_EM_FRAMES(specs)
    local arr = {}
    for i = 1, #specs do arr[i] = MOCK_BUILD_EM_FRAME(specs[i]) end
    EditModeManagerFrame = { registeredSystemFrames = arr }
end
function MOCK_EM_FAULT(index, method, on, child)
    local fr = EditModeManagerFrame.registeredSystemFrames[index]
    if child then fr = fr.totFrame end
    fr._raises[method] = on and true or nil
end
function MOCK_RESET_EM_COUNTS() MOCK.edit587.calls = {} end

-- (2) C_TooltipInfo.GetAction(slot): answers nil for every slot until a spec stages one.
MOCK.actionTooltip = {}
MOCK.actionTooltipCalls = {}
C_TooltipInfo.GetAction = function(slot)
    MOCK.actionTooltipCalls[#MOCK.actionTooltipCalls + 1] = slot
    local s = MOCK.actionTooltip[slot]
    if not s then return nil end
    if s.raises then error("MOCK_ACTION_TOOLTIP_ERROR") end
    if s.raw ~= nil then return s.raw end
    if s.lines == nil then return nil end
    return { lines = s.lines }
end
function MOCK_SET_ACTION_TOOLTIP(slot, spec) MOCK.actionTooltip[slot] = spec end
function MOCK_UNREGISTER_LIB(major)
    if LibStub then
        if LibStub.libs then LibStub.libs[major] = nil end
        if LibStub.minors then LibStub.minors[major] = nil end
    end
end

-- (3) GetBindingText(key, abbrev): the global is ABSENT until a spec stages a key.
MOCK.bindingText = {}
MOCK.bindingTextCalls = {}
function MOCK_SET_BINDING_TEXT(key, short, full, shortRaises, fullRaises)
    MOCK.bindingText[key] = { short = short, full = full, shortRaises = shortRaises,
                              fullRaises = fullRaises }
    function GetBindingText(k, abbrev)
        MOCK.bindingTextCalls[#MOCK.bindingTextCalls + 1] = { key = k, abbrev = abbrev }
        local e = MOCK.bindingText[k]
        if not e then return nil end
        if abbrev then
            if e.shortRaises then error("MOCK_BINDING_TEXT_ERROR") end
            return e.short
        end
        if e.fullRaises then error("MOCK_BINDING_TEXT_ERROR") end
        return e.full
    end
end

-- (4) GetMacroIndexByName(name): ABSENT until a spec stages a name.
MOCK.macroIndex = {}
MOCK.macroIndexCalls = {}
function MOCK_SET_MACRO_INDEX_BY_NAME(name, value, raises)
    MOCK.macroIndex[name] = { value = value, raises = raises }
    function GetMacroIndexByName(n)
        MOCK.macroIndexCalls[#MOCK.macroIndexCalls + 1] = n
        local e = MOCK.macroIndex[n]
        if not e then return nil end
        if e.raises then error("MOCK_MACRO_INDEX_ERROR") end
        return e.value
    end
end

-- C_EditMode mock (ADR 0334 D4/D7, harness addition 1). `GetLayouts()` mirrors the
-- MEASURED FLAT shape `{layouts={ {layoutName=,layoutType=,systems=}, … }, activeLayout=}`
-- (Era 1.15.9 and the Forever beta both measured this shape — the OLD nested
-- `{layoutInfo={...}}` read is retired; no client has ever been seen to answer it).
-- `layoutsKeyPresent=false` models a flat table with NO `layouts` key at all (distinct
-- from an explicit empty `{}`, which IS present -- zero layouts is a captured state,
-- D4). `apiAbsent` nils the WHOLE `C_EditMode` global (existence-guard path, mirrors
-- `MOCK_SET_QUESTLOG_API_ABSENT`/`MOCK_SET_PVP_API_ABSENT`); `apiError` makes
-- `GetLayouts()` error() while `C_EditMode` itself stays defined (pcall-guard path,
-- mirrors `MOCK.pvpApiAbsent`'s `UnitPVPRank` error pattern) — the two are deliberately
-- distinct failure modes. `readCallCount` lets a spec assert the "never polled" contract.
MOCK.editMode = { activeLayout = nil, layouts = {}, layoutsKeyPresent = true,
                  apiAbsent = false, apiError = false, readCallCount = 0, active = false }
local function _EM_GetLayouts()
    MOCK.editMode.readCallCount = MOCK.editMode.readCallCount + 1
    if MOCK.editMode.apiError then
        error("C_EditMode.GetLayouts unavailable on this client")
    end
    if not MOCK.editMode.layoutsKeyPresent then
        return { activeLayout = MOCK.editMode.activeLayout }
    end
    return { layouts = MOCK.editMode.layouts, activeLayout = MOCK.editMode.activeLayout }
end
local function _EM_IsEditModeActive() return MOCK.editMode.active end
-- ADR 0417 harness addition: `C_EditMode.ConvertLayoutInfoToString(layout)`, the client's own
-- opaque export encoding. Answers nil (no string) UNLESS a spec stages one: by layout name in
-- `strings`, or `default` ("EXPORT:" .. layoutName); `errors[name]` raises; `returns[name]` is a
-- `{v = <value>}` wrapper so an explicit nil/non-string answer can be scripted. `calls` logs the
-- layoutName of every conversion.
MOCK.editMode.convert = { calls = {}, strings = {}, errors = {}, returns = {}, default = false }
local function _EM_Convert(layout)
    local c = MOCK.editMode.convert
    local name = type(layout) == "table" and layout.layoutName or nil
    c.calls[#c.calls + 1] = name
    if c.errors[name] then error("ConvertLayoutInfoToString failed for " .. tostring(name), 2) end
    if c.returns[name] ~= nil then return c.returns[name].v end
    if c.strings[name] ~= nil then return c.strings[name] end
    if c.default then return "EXPORT:" .. tostring(name) end
    return nil
end
C_EditMode = { GetLayouts = _EM_GetLayouts, IsEditModeActive = _EM_IsEditModeActive,
               ConvertLayoutInfoToString = _EM_Convert }
-- `layouts` is a LIST of `{layoutName=,layoutType=,systems={ {system=,systemIndex=,
-- isInDefaultPosition=,anchorInfo=?,settings=?}, … }}` dicts (the client's own keys --
-- `anchorInfo`/`settings` may be staged too, to prove D5 never lets them leak into the
-- captured data). `activeLayout` is the client's NUMBER (never a layout name — D6).
function MOCK_SET_EDITMODE_LAYOUTS(activeLayout, layouts)
    MOCK.editMode.activeLayout = activeLayout
    MOCK.editMode.layouts = layouts or {}
    MOCK.editMode.layoutsKeyPresent = true
end
-- Model a flat `C_EditMode.GetLayouts()` table with NO `layouts` key at all (D4 — an
-- unmeasured/older client shape) — distinct from `MOCK_SET_EDITMODE_LAYOUTS(x, {})`,
-- which is a PRESENT, empty `layouts`.
function MOCK_SET_EDITMODE_LAYOUTS_KEY_ABSENT(activeLayout)
    MOCK.editMode.activeLayout = activeLayout
    MOCK.editMode.layoutsKeyPresent = false
end
function MOCK_SET_EDITMODE_API_ABSENT(b)
    MOCK.editMode.apiAbsent = b and true or false
    if MOCK.editMode.apiAbsent then
        C_EditMode = nil
    else
        C_EditMode = { GetLayouts = _EM_GetLayouts, IsEditModeActive = _EM_IsEditModeActive,
                       ConvertLayoutInfoToString = _EM_Convert }
    end
end
function MOCK_SET_EDITMODE_CONVERT_DEFAULT(b) MOCK.editMode.convert.default = b and true or false end
function MOCK_SET_EDITMODE_CONVERT_STRINGS(t)
    for k, v in pairs(t) do MOCK.editMode.convert.strings[k] = v end
end
function MOCK_SET_EDITMODE_CONVERT_ERROR(name) MOCK.editMode.convert.errors[name] = true end
function MOCK_SET_EDITMODE_CONVERT_RETURNS(name, wrapper) MOCK.editMode.convert.returns[name] = wrapper end
function MOCK_EDITMODE_CONVERT_CALLS() return MOCK.editMode.convert.calls end
function MOCK_SET_EDITMODE_ERROR(b) MOCK.editMode.apiError = b and true or false end
function MOCK_SET_EDITMODE_ACTIVE(b) MOCK.editMode.active = b and true or false end
function MOCK_EDITMODE_READ_CALL_COUNT() return MOCK.editMode.readCallCount end

-- ── EditModePresetLayoutManager mock (ADR 0334 D6, harness addition 2) ───────
-- `:GetCopyOfPresetLayouts()` answers a LIST of `{layoutName=}` dicts — a preset's
-- `layoutType` is UNMEASURED, so the default mock never invents one (a spec that wants
-- one calls `MOCK_SET_EDITMODE_PRESET_TYPE` for that one preset). `presetManagerAbsent`
-- nils the whole global (mirrors the C_EditMode existence-guard path above).
MOCK.editModePresets = { names = {}, types = {}, managerAbsent = false }
local function _EM_GetCopyOfPresetLayouts()
    local out = {}
    for i, presetName in ipairs(MOCK.editModePresets.names) do
        out[i] = { layoutName = presetName, layoutType = MOCK.editModePresets.types[presetName] }
    end
    return out
end
EditModePresetLayoutManager = { GetCopyOfPresetLayouts = _EM_GetCopyOfPresetLayouts }
-- `names`: an ordered list of preset NAMES (a Lua array — pass a Python list). A full
-- replace, never a merge (mirrors MOCK_SET_BAG_INDEX_ENUM's convention).
function MOCK_SET_EDITMODE_PRESETS(names)
    MOCK.editModePresets.names = names or {}
end
function MOCK_SET_EDITMODE_PRESET_TYPE(name, layoutType)
    MOCK.editModePresets.types[name] = layoutType
end
function MOCK_SET_EDITMODE_PRESET_MANAGER_ABSENT(b)
    MOCK.editModePresets.managerAbsent = b and true or false
    if MOCK.editModePresets.managerAbsent then
        EditModePresetLayoutManager = nil
    else
        EditModePresetLayoutManager = { GetCopyOfPresetLayouts = _EM_GetCopyOfPresetLayouts }
    end
end

-- Sound + taskbar-flash spy stubs (ADR 0319 D10, harness addition 1). Addon-agnostic WoW
-- API -- any addon could call these, not just Ironledger_Chat -- so they land in the shared
-- _PRELUDE rather than a per-addon mock file. Purely additive: no addon before Ironledger_Chat
-- calls PlaySoundFile/PlaySound/FlashClientIcon, so every pre-0319 spec is byte-for-byte
-- unaffected.
MOCK.playSoundFileCalls = {}
MOCK.playSoundCalls = {}
MOCK.flashClientIconCalls = 0
function PlaySoundFile(file, channel)
    MOCK.playSoundFileCalls[#MOCK.playSoundFileCalls + 1] = { path = file, channel = channel }
end
function PlaySound(id, channel)
    MOCK.playSoundCalls[#MOCK.playSoundCalls + 1] = { id = id, channel = channel }
end
function FlashClientIcon()
    MOCK.flashClientIconCalls = MOCK.flashClientIconCalls + 1
end

-- Frame-count-by-name (ADR 0319, harness addition 2): counts EVERY `_MOCK_FRAMES` entry
-- matching `name`, never deduping and never reading `_G[name]` (which holds only the
-- LATEST frame of that name) -- proves a widget is created ONCE and reused across repeated
-- calls, rather than merely that the latest global happens to look right.
function MOCK_FRAME_COUNT_BY_NAME(name)
    local n = 0
    for i = 1, #_MOCK_FRAMES do
        if _MOCK_FRAMES[i]._name == name then n = n + 1 end
    end
    return n
end

-- ── Reputation mock (ADR 0100 addon-level coverage) ──────────────────────────
-- The addon's `snapshotReputation` reads the LEGACY `GetFactionInfo(index)` (checked
-- first in `reputationRow`) and expands headers via whichever of
-- `C_Reputation.ExpandAllFactionHeaders` / the global `ExpandAllFactionHeaders` this
-- client exposes. `MOCK.factions` is a staged array of rows in ENUMERATION order
-- (headers + real factions); each row is `{name=, factionID=, standing=, min=, max=,
-- cur=, isHeader=}`. `GetFactionInfo`'s 14-value Classic Era return is mirrored
-- EXACTLY in the field order `reputationRow` destructures:
--   name, description, standingID, barMin, barMax, barValue, atWarWith,
--   canToggleAtWar, isHeader, isCollapsed, hasRep, isWatched, isChild, factionID
--
-- CRITICAL (the live bug this mock exists to expose): on the real client,
-- `ExpandAllFactionHeaders()` fires `UPDATE_FACTION` SYNCHRONOUSLY, re-entering the
-- addon's own event handler before the original call returns. `MOCK.expandRefire`
-- defaults to `true` so a spec that stages nothing special still reproduces this —
-- an addon with no recursion guard recurses UPDATE_FACTION -> captureReputation ->
-- ExpandAllFactionHeaders -> UPDATE_FACTION -> ... `MOCK.expandDepthLimit` bounds that
-- re-entrancy: past it, the mock `error()`s instead of recursing forever, so a broken
-- (unguarded) addon fails a plain call-count assertion rather than blowing the real C
-- stack / hanging pytest. Every recursive level's OWN `pcall(snapshotReputation)`
-- catches that error at whatever depth it fires, so the error never reaches Lua's
-- top level or Python — it shows up ONLY as an inflated `MOCK_EXPAND_CALLS()`.
--
-- `MOCK.repApi` selects which header-expansion surface is exposed — "c_reputation"
-- (default, forward-compat path) exposes ONLY `C_Reputation.ExpandAllFactionHeaders`;
-- "legacy" exposes ONLY the global `ExpandAllFactionHeaders` — so a spec can drive
-- either arm of the addon's `if C_Reputation... elseif ExpandAllFactionHeaders...`
-- fallback deliberately, one at a time.
MOCK.factions = {}
MOCK.expandCalls = 0
MOCK.expandRefire = true
MOCK.expandDepthLimit = 25
MOCK.repApi = "c_reputation"
-- Counts completed snapshot CYCLES, not header-expansion calls: `GetNumFactions()` is
-- read immediately after `ExpandAllFactionHeaders()` RETURNS, so a re-entrant level whose
-- own expansion call raised (past `expandDepthLimit`) never reaches this line -- distinct
-- from `expandCalls`, which counts every attempt including the one that aborts. A correctly
-- guarded addon reads this exactly once per real `UPDATE_FACTION`; today's unguarded one
-- reads it once per surviving level of the cascade.
MOCK.numFactionsCalls = 0

function MOCK_SET_FACTIONS(list) MOCK.factions = list end
function MOCK_EXPAND_CALLS() return MOCK.expandCalls end
function MOCK_NUM_FACTIONS_CALLS() return MOCK.numFactionsCalls end
function MOCK_SET_EXPAND_REFIRE(b) MOCK.expandRefire = b and true or false end

local function _doExpandAllFactionHeaders()
    MOCK.expandCalls = MOCK.expandCalls + 1
    if MOCK.expandCalls > MOCK.expandDepthLimit then
        error("MOCK_EXPAND_DEPTH_EXCEEDED: ExpandAllFactionHeaders re-fired " ..
              "UPDATE_FACTION " .. MOCK.expandCalls .. " times with no recursion " ..
              "guard -- this is the live bug under test, not a harness fault")
    end
    if MOCK.expandRefire then
        FIRE("UPDATE_FACTION")
    end
end

function GetNumFactions()
    MOCK.numFactionsCalls = MOCK.numFactionsCalls + 1
    return #MOCK.factions
end
function GetFactionInfo(i)
    if MOCK.repError then error("MOCK_REP_ERROR: GetFactionInfo") end
    local f = MOCK.factions[i]
    if not f then return nil end
    return f.name, f.description or "", f.standing, f.min or 0, f.max or 0,
           f.cur or f.currentStanding or 0, false, false, f.isHeader or false, false, true, true,
           false, f.factionID
end

-- ADR 0336 harness addition: the modern faction row (`C_Reputation.GetFactionDataByIndex`,
-- measured present on the Forever client) answers from the SAME staged `MOCK.factions`,
-- with `currentStanding` = the row's `currentStanding` (else its `cur`). `MOCK.repError`
-- makes every faction read raise (the "reputation walk failed" input).
MOCK.repError = false
function MOCK_SET_REP_ERROR(b) MOCK.repError = b and true or false end
-- Mutate ONE staged faction's standing mid-sequence WITHOUT firing UPDATE_FACTION (the
-- caller fires it, or not, to order the change against the quest events).
function MOCK_SET_FACTION_STANDING(factionID, v)
    for i = 1, #MOCK.factions do
        local f = MOCK.factions[i]
        if f.factionID == factionID then f.cur = v; f.currentStanding = v end
    end
end
C_Reputation = C_Reputation or {}
C_Reputation.GetFactionDataByIndex = function(i)
    if MOCK.repError then error("MOCK_REP_ERROR: GetFactionDataByIndex") end
    local f = MOCK.factions[i]
    if not f then return nil end
    return { name = f.name, factionID = f.factionID, reaction = f.standing,
             currentReactionThreshold = f.min or 0, nextReactionThreshold = f.max or 0,
             currentStanding = f.currentStanding or f.cur or 0, isHeader = f.isHeader or false }
end

local function _applyRepApi()
    C_Reputation = C_Reputation or {}
    if MOCK.repApi == "legacy" then
        C_Reputation.ExpandAllFactionHeaders = nil
        C_Reputation.GetNumFactions = nil
        ExpandAllFactionHeaders = _doExpandAllFactionHeaders
    else
        C_Reputation.ExpandAllFactionHeaders = _doExpandAllFactionHeaders
        C_Reputation.GetNumFactions = GetNumFactions
        ExpandAllFactionHeaders = nil
    end
end
function MOCK_SET_REPUTATION_API(which)
    MOCK.repApi = which
    _applyRepApi()
end
_applyRepApi()

-- ── Legacy System mock (ADR 0375 harness addition, red-phase #1) ────────────────
-- `Constants.LegacyConsts` / `C_Traits` / `C_MajorFactions` are the three surfaces ADR
-- 0375's capture gates on (D1) and reads (D2/D3/D4); all three are whole-namespace
-- togglable below (`_TOGGLABLE_API`), ABSENT by construction on every `classic_era*`
-- profile and PRESENT on `forever` (forever.json's own `api` list). Achievement/Legacy
-- Challenges enumeration (`GetCategoryList` and its siblings) is a generic, un-gated
-- Blizzard API that exists on every client (achievements predate Legacy), so those bare
-- globals stay UNCONDITIONAL here, exactly like `C_Timer`/`print`.
Constants = Constants or {}
C_Traits = C_Traits or {}
C_MajorFactions = C_MajorFactions or {}

function MOCK_SET_LEGACY_CONSTANTS(t) Constants.LegacyConsts = t end

-- config id per tree (`GetConfigIDByTreeID`), staged flag, pool (committed/staged), nodes.
MOCK.legacyConfigByTree = {}
MOCK.legacyStaged = {}
MOCK.legacyPool = {}          -- configId -> {committed={quantity,maxQuantity,spent}, staged=nil|{...}}
MOCK.legacyTreeNodes = {}     -- treeId -> array of node ids (nil = "not ready" / unset)
MOCK.legacyNodeInfo = {}      -- nodeId -> {activeRank, maxRanks, entryId, definitionId, spellId,
                               --            spellName, overrideName, error,
                               --            -- ADR 0380 D3 (Stage B): currentRank, ranksPurchased,
                               --            ranksIncreased, canPurchaseRank, isAvailable,
                               --            meetsEdgeRequirements, isVisible, isDisplayError,
                               --            isCascadeRepurchasable, secret (whole-answer secret,
                               --            mirrors MOCK.trait.nodes[config][node].secret below)}
MOCK.legacyNodeCost = {}      -- nodeId -> list of {id=,amount=} | "error" | nil (unstaged -> nil
                               --           answer, ADR 0380 D3)
MOCK.legacyNodeCostCalls = {} -- nodeId per C_Traits.GetNodeCost call, in call order
MOCK.legacyTreeInfo = {}      -- treeId -> {hideSingleRankNumbers=} | {missing=true} | "error" | nil
                               --           (ADR 0380 D3)
MOCK.legacyTreeInfoCalls = {} -- treeId per C_Traits.GetTreeInfo call, in call order
MOCK.legacyRenown = {}        -- factionId -> number | "secret" | "error"
MOCK.legacyCurrency = {}      -- currencyId -> {outOf=, cap=} (each number | "secret" | "error")
MOCK.legacyCategories = {}    -- array {id, name, parent}, GetCategoryList order
MOCK.legacyChallengesByCategory = {}   -- categoryId -> array of challenge rows
MOCK.legacyMutatorCalls = { CommitConfig = 0, PurchaseRank = 0, RefundRank = 0,
                            ResetTree = 0, RollbackConfig = 0 }

function MOCK_SET_LEGACY_TREE_CONFIG(treeId, configId) MOCK.legacyConfigByTree[treeId] = configId end
function MOCK_SET_LEGACY_STAGED(configId, flag) MOCK.legacyStaged[configId] = flag and true or false end
function MOCK_SET_LEGACY_POOL(configId, cq, cmq, cs, sq, smq, ss)
    local staged = nil
    if sq ~= nil then staged = { quantity = sq, maxQuantity = smq, spent = ss } end
    MOCK.legacyPool[configId] = { committed = { quantity = cq, maxQuantity = cmq, spent = cs },
                                  staged = staged }
end
function MOCK_SET_LEGACY_TREE_NODES(treeId, ids) MOCK.legacyTreeNodes[treeId] = ids end
function MOCK_SET_LEGACY_NODE_INFO(nodeId, info) MOCK.legacyNodeInfo[nodeId] = info end
function MOCK_SET_LEGACY_NODE_COST(nodeId, cost) MOCK.legacyNodeCost[nodeId] = cost end
function MOCK_LEGACY_NODE_COST_CALLS() return MOCK.legacyNodeCostCalls end
function MOCK_SET_LEGACY_TREE_INFO(treeId, info) MOCK.legacyTreeInfo[treeId] = info end
function MOCK_LEGACY_TREE_INFO_CALLS() return MOCK.legacyTreeInfoCalls end
function MOCK_SET_LEGACY_RENOWN(factionId, v) MOCK.legacyRenown[factionId] = v end
function MOCK_SET_LEGACY_CURRENCY(currencyId, outOf, cap)
    MOCK.legacyCurrency[currencyId] = { outOf = outOf, cap = cap }
end
function MOCK_SET_LEGACY_CATEGORIES(list) MOCK.legacyCategories = list end
function MOCK_SET_LEGACY_CHALLENGES(categoryId, list) MOCK.legacyChallengesByCategory[categoryId] = list end
function MOCK_LEGACY_MUTATOR_CALLS() return MOCK.legacyMutatorCalls end

-- "secret"/"error" are the two reserved string markers `set_legacy_account` (and friends)
-- pass for a figure that should come back as `MOCK.SECRET_VALUE` or raise -- never a real
-- reading (earned/outOf/cap are always a number or one of these two strings).
local function resolveLegacyValue(v, label)
    if v == "error" then error("MOCK_LEGACY_ERROR: " .. label) end
    if v == "secret" then return MOCK.SECRET_VALUE end
    return v
end

C_Traits.GetConfigIDByTreeID = function(treeId) return MOCK.legacyConfigByTree[treeId] end
C_Traits.ConfigHasStagedChanges = function(configId) return MOCK.legacyStaged[configId] or false end
C_Traits.GetTreeCurrencyInfo = function(configId, treeId, excludeStagedChanges)
    local p = MOCK.legacyPool[configId]
    if not p then return nil end
    local chosen = excludeStagedChanges and p.committed or (p.staged or p.committed)
    return { [1] = chosen }
end
C_Traits.GetMaxAvailableTraitCurrency = function(currencyId, respectCap)
    local c = MOCK.legacyCurrency[currencyId]
    if not c then return nil end
    return resolveLegacyValue(respectCap and c.cap or c.outOf, "GetMaxAvailableTraitCurrency")
end
C_MajorFactions.GetCurrentRenownLevel = function(factionId)
    local v = MOCK.legacyRenown[factionId]
    if v == nil then return nil end
    return resolveLegacyValue(v, "GetCurrentRenownLevel")
end

-- ── PvP rank points (ADR 0357 harness addition) ───────────────────────────────
-- The Forever rank system, measured in forever_beta_1.60.1.70291_pvp_probe.json. All of it is
-- existence-gated through `_TOGGLABLE_API` below (present on `forever`, absent on every
-- `classic_era*` profile). `C_MajorFactions.GetMajorFactionProgressionInfo` answers a staged
-- table ONLY for faction 2800 (nil for any other id); unstaged it answers nil.
MOCK.rankPoints = nil      -- nil | table | "raise"
MOCK.arenaSeason = 1       -- value | "raise"
MOCK.getText = {}          -- token -> value
MOCK.getTextRaises = false
MOCK.getTextCalls = {}
C_MajorFactions.GetMajorFactionProgressionInfo = function(factionId)
    if factionId ~= 2800 then return nil end
    if MOCK.rankPoints == "raise" then error("MOCK_RANK_POINTS_ERROR") end
    return MOCK.rankPoints
end
C_MajorFactions.GetMajorFactionData = function(factionId)
    if factionId ~= 2800 then return nil end
    return { factionID = 2800, name = "PvP Rank Points", maxLevel = 14 }
end
function MOCK_SET_RANK_POINTS(t) MOCK.rankPoints = t end
function MOCK_SET_RANK_POINTS_RAISES() MOCK.rankPoints = "raise" end
Enum.PvPRanks = { RankNone = 0, RankPariah = 1, RankOutlaw = 2, RankExiled = 3,
    RankDishonored = 4, Rank_1 = 5, Rank_2 = 6, Rank_3 = 7, Rank_4 = 8, Rank_5 = 9,
    Rank_6 = 10, Rank_7 = 11, Rank_8 = 12, Rank_9 = 13, Rank_10 = 14, Rank_11 = 15,
    Rank_12 = 16, Rank_13 = 17, Rank_14 = 18 }
PVP_RANK_0_NAME = "Civilian"
function GetText(token, sex)
    MOCK.getTextCalls[#MOCK.getTextCalls + 1] = { token, sex }
    if MOCK.getTextRaises then error("MOCK_GETTEXT_ERROR") end
    return MOCK.getText[token]
end
function MOCK_SET_RANK_TITLES(t) MOCK.getText = t end
function MOCK_SET_GETTEXT_RAISES(b) MOCK.getTextRaises = b and true or false end
function GetCurrentArenaSeason()
    if MOCK.arenaSeason == "raise" then error("MOCK_ARENA_SEASON_ERROR") end
    return MOCK.arenaSeason
end
function MOCK_SET_ARENA_SEASON(v) MOCK.arenaSeason = v end

C_Traits.GetTreeNodes = function(treeId) return MOCK.legacyTreeNodes[treeId] end
C_Traits.GetNodeInfo = function(configId, nodeId)
    local info = MOCK.legacyNodeInfo[nodeId]
    if not info then return nil end
    if info.error then error("MOCK_LEGACY_NODE_ERROR: " .. tostring(nodeId)) end
    if info.secret then return MOCK.SECRET_VALUE end
    return { activeRank = info.activeRank or 0, maxRanks = info.maxRanks,
             activeEntry = { entryID = info.entryId },
             -- ADR 0380 D3 (Stage B): every node's drawing-state input, not only taken ones.
             currentRank = info.currentRank, ranksPurchased = info.ranksPurchased,
             ranksIncreased = info.ranksIncreased, canPurchaseRank = info.canPurchaseRank,
             isAvailable = info.isAvailable, meetsEdgeRequirements = info.meetsEdgeRequirements,
             isVisible = info.isVisible, isDisplayError = info.isDisplayError,
             isCascadeRepurchasable = info.isCascadeRepurchasable }
end
-- ADR 0380 D3 (Stage B): the node's GetNodeCost answer -- nil when never staged (an
-- "unreadable"/unstaged cost), "error" to raise, otherwise the array of {id=,amount=} rows
-- verbatim, in order.
C_Traits.GetNodeCost = function(configId, nodeId)
    MOCK.legacyNodeCostCalls[#MOCK.legacyNodeCostCalls + 1] = nodeId
    local c = MOCK.legacyNodeCost[nodeId]
    if c == nil then return nil end
    if c == "error" then error("MOCK_LEGACY_NODE_COST_ERROR: " .. tostring(nodeId)) end
    return c
end
-- ADR 0380 D3 (Stage B): the tree's GetTreeInfo answer -- nil when never staged, "error" to
-- raise, a table with `missing=true` to model a present table genuinely lacking the
-- `hideSingleRankNumbers` field, otherwise the table verbatim (carries `hideSingleRankNumbers`).
C_Traits.GetTreeInfo = function(configId, treeId)
    MOCK.legacyTreeInfoCalls[#MOCK.legacyTreeInfoCalls + 1] = treeId
    local v = MOCK.legacyTreeInfo[treeId]
    if v == nil then return nil end
    if v == "error" then error("MOCK_LEGACY_TREE_INFO_ERROR: " .. tostring(treeId)) end
    if type(v) == "table" and v.missing then return { ID = treeId } end
    return v
end
C_Traits.GetEntryInfo = function(configId, entryId)
    for _, info in pairs(MOCK.legacyNodeInfo) do
        if info.entryId == entryId then return { definitionID = info.definitionId } end
    end
    return nil
end
C_Traits.GetDefinitionInfo = function(definitionId)
    for _, info in pairs(MOCK.legacyNodeInfo) do
        if info.definitionId == definitionId then
            return { spellID = info.spellId, overrideName = info.overrideName or "" }
        end
    end
    return nil
end
C_Spell.GetSpellName = function(spellId)
    for _, info in pairs(MOCK.legacyNodeInfo) do
        if info.spellId == spellId then return info.spellName end
    end
    return nil
end

-- Mutating entry points (ADR 0375 D4: the capture must never call any of these) -- spies
-- only, recording a call count; a correctly read-only capture leaves every one at 0.
C_Traits.CommitConfig = function(...) MOCK.legacyMutatorCalls.CommitConfig = MOCK.legacyMutatorCalls.CommitConfig + 1 end
C_Traits.PurchaseRank = function(...) MOCK.legacyMutatorCalls.PurchaseRank = MOCK.legacyMutatorCalls.PurchaseRank + 1 end
C_Traits.RefundRank = function(...) MOCK.legacyMutatorCalls.RefundRank = MOCK.legacyMutatorCalls.RefundRank + 1 end
C_Traits.ResetTree = function(...) MOCK.legacyMutatorCalls.ResetTree = MOCK.legacyMutatorCalls.ResetTree + 1 end
C_Traits.RollbackConfig = function(...) MOCK.legacyMutatorCalls.RollbackConfig = MOCK.legacyMutatorCalls.RollbackConfig + 1 end

-- ── Class talent trait-tree mock (ADR 0356 harness addition) ─────────────────────
-- The Forever class-talent surface, measured in forever_beta_1.60.1.70291_talents_probe.json.
-- CONFIG-KEYED (two spec groups share node ids and differ in rank): the node table is
-- configId -> nodeId -> staged node. `C_Traits.GetNodeInfo` / `GetEntryInfo` /
-- `GetDefinitionInfo` / `C_Spell.GetSpellName` answer a class node when one is staged for the
-- (config, node) / entry / definition / spell, and otherwise fall through to the Legacy
-- node-keyed model above, so the 0375 Legacy trees keep working beside a class tree.
-- `GetTreeNodes` and `ConfigHasStagedChanges` are the Legacy model's own tables (one staged
-- flag per config id, one node-id list per tree id), so a class tree and a Legacy tree share
-- no id. Every global here is existence-gated through `_TOGGLABLE_API` below.
MOCK.trait = {
    num = 1,              -- GetNumSpecGroups(): number | "secret" | "error" | nil
    active = 1,           -- GetActiveSpecGroup(): number | "secret" | "error" | nil
    activeConfig = nil,   -- GetActiveConfigID(): number | nil (nil = "not ready")
    combat = {},          -- specGroup -> config id (a missing key answers nil)
    configs = {},         -- config id -> { mode = nil|"nil"|"error", treeIDs = list | nil }
    groups = {},          -- tree id -> list of {groupID, orderIndex, displayName} | "error"
    nodes = {},           -- config id -> node id -> staged node (see MOCK_TRAIT_SET_NODES)
    entries = {},         -- entry id -> {definitionID, maxRanks}
    defs = {},            -- definition id -> {spellID, overrideName}
    spells = {},          -- spell id -> name
    currency = {},        -- config id -> { mode = nil|"nil"|"error", spent = {groupID -> n} | nil }
    nodeReads = {},       -- "config:node" -> GetNodeInfo call count
}
function MOCK_TRAIT_SET(key, value) MOCK.trait[key] = value end
function MOCK_TRAIT_SET_COMBAT(group, config) MOCK.trait.combat[group] = config end
function MOCK_TRAIT_CLEAR_COMBAT() MOCK.trait.combat = {} end
function MOCK_TRAIT_SET_CONFIG(config, spec) MOCK.trait.configs[config] = spec end
function MOCK_TRAIT_SET_GROUPS(tree, value) MOCK.trait.groups[tree] = value end
function MOCK_TRAIT_SET_CURRENCY(config, spec) MOCK.trait.currency[config] = spec end
function MOCK_TRAIT_SET_NODES(config, nodes, entries, defs, spells)
    MOCK.trait.nodes[config] = nodes
    for k, v in pairs(entries) do MOCK.trait.entries[k] = v end
    for k, v in pairs(defs) do MOCK.trait.defs[k] = v end
    for k, v in pairs(spells) do MOCK.trait.spells[k] = v end
end
function MOCK_TRAIT_NODE_READS() return MOCK.trait.nodeReads end
function MOCK_TRAIT_RESET_NODE_READS() MOCK.trait.nodeReads = {} end

local function _traitScalar(v, label)
    if v == "error" then error("MOCK_TRAIT_ERROR: " .. label) end
    if v == "secret" then return MOCK.SECRET_VALUE end
    return v
end

C_ClassTalents = C_ClassTalents or {}
C_SpecializationInfo = C_SpecializationInfo or {}
function GetNumSpecGroups() return _traitScalar(MOCK.trait.num, "GetNumSpecGroups") end
C_SpecializationInfo.GetActiveSpecGroup = function()
    return _traitScalar(MOCK.trait.active, "GetActiveSpecGroup")
end
C_SpecializationInfo.GetCombatConfigIDForSpecGroup = function(group)
    return MOCK.trait.combat[group]
end
C_ClassTalents.GetActiveConfigID = function() return MOCK.trait.activeConfig end
C_ClassTalents.CommitConfig = function(...)
    MOCK.legacyMutatorCalls.CommitConfig = MOCK.legacyMutatorCalls.CommitConfig + 1
end

C_Traits.GetConfigInfo = function(config)
    local c = MOCK.trait.configs[config]
    if not c or c.mode == "nil" then return nil end
    if c.mode == "error" then error("MOCK_TRAIT_ERROR: GetConfigInfo") end
    return { ID = config, name = "Class", type = 4, treeIDs = c.treeIDs }
end
C_Traits.GetGroupDisplayInfoByTreeID = function(tree)
    local g = MOCK.trait.groups[tree]
    if g == "error" then error("MOCK_TRAIT_ERROR: GetGroupDisplayInfoByTreeID") end
    if g == nil then return nil end
    local out = {}
    for i, row in ipairs(g) do
        out[i] = { groupID = row.groupID, orderIndex = row.orderIndex, displayName = row.displayName,
                   treeID = tree, icon = 1, skillLineID = 1 }
    end
    return out
end
C_Traits.GetGroupCurrencyInfo = function(config, groupIDs)
    local c = MOCK.trait.currency[config]
    if c and c.mode == "error" then error("MOCK_TRAIT_ERROR: GetGroupCurrencyInfo") end
    if c and c.mode == "nil" then return nil end
    local out = {}
    for _, gid in ipairs(groupIDs or {}) do
        local spent = 0
        if c and c.spent and c.spent[gid] ~= nil then
            spent = c.spent[gid]
        else
            for _, n in pairs(MOCK.trait.nodes[config] or {}) do
                for _, g in ipairs(n.groupIDs or {}) do
                    if g == gid then spent = spent + (n.activeRank or 0) end
                end
            end
        end
        -- measured: a group with nothing spent is simply ABSENT from the answer
        -- ADR 0555 harness addition: a staged `quantity` is the class pool's unspent count,
        -- answered for EVERY requested group (the pool is shared by the class trees), so a
        -- group with nothing spent still answers a row when a pool figure is staged.
        local q = c and c.quantity
        if spent > 0 or q ~= nil then
            out[#out + 1] = { traitNodeGroupID = gid,
                              currencyInfos = { { traitCurrencyID = 3820, quantity = q or 0,
                                                  maxQuantity = 12, spent = spent } } }
        end
    end
    return out
end

local _legacyGetNodeInfo = C_Traits.GetNodeInfo
C_Traits.GetNodeInfo = function(config, nodeId)
    local key = tostring(config) .. ":" .. tostring(nodeId)
    MOCK.trait.nodeReads[key] = (MOCK.trait.nodeReads[key] or 0) + 1
    local n = MOCK.trait.nodes[config] and MOCK.trait.nodes[config][nodeId]
    if not n then return _legacyGetNodeInfo(config, nodeId) end
    if n.error then error("MOCK_TRAIT_NODE_ERROR: " .. tostring(nodeId)) end
    if n.secret then return MOCK.SECRET_VALUE end
    local info = { ID = nodeId, posX = n.posX, posY = n.posY, type = 0, maxRanks = n.maxRanks,
                   activeRank = n.activeRank, currentRank = n.currentRank,
                   ranksPurchased = n.ranksPurchased, groupIDs = n.groupIDs }
    if n.entryId ~= nil then
        info.activeEntry = { entryID = n.entryId, rank = n.activeRank }
        info.entryIDs = { n.entryId }
    end
    return info
end
local _legacyGetEntryInfo = C_Traits.GetEntryInfo
C_Traits.GetEntryInfo = function(config, entryId)
    local e = MOCK.trait.entries[entryId]
    if e then return { definitionID = e.definitionID, maxRanks = e.maxRanks, type = 1 } end
    return _legacyGetEntryInfo(config, entryId)
end
local _legacyGetDefinitionInfo = C_Traits.GetDefinitionInfo
C_Traits.GetDefinitionInfo = function(definitionId)
    local d = MOCK.trait.defs[definitionId]
    if d then return { spellID = d.spellID, overrideName = d.overrideName } end
    return _legacyGetDefinitionInfo(definitionId)
end
local _legacyGetSpellName = C_Spell.GetSpellName
C_Spell.GetSpellName = function(spellId)
    local name = MOCK.trait.spells[spellId]
    if name ~= nil then return name end
    return _legacyGetSpellName(spellId)
end

-- ── ADR 0355 H4: the death recap, and C_Spell.GetSpellName answering from set_spell ──────────
-- `C_DeathRecap.GetRecapEvents(...)` answers the staged recap, NEWEST FIRST, as a fresh copy per
-- call: MOCK.recap.mode is "list" (answers MOCK.recap.entries), "nil" (answers nothing) or "error"
-- (raises). Every call's arguments are recorded. Existence-gated through `_TOGGLABLE_API`, so a
-- profile without `C_DeathRecap` in its `api` has the namespace nilled (Era), and `present_api`
-- puts it back.
MOCK.recap = { mode = "list", entries = {}, calls = {} }
C_DeathRecap = {
    GetRecapEvents = function(...)
        MOCK.recap.calls[#MOCK.recap.calls + 1] = { n = select("#", ...), ... }
        if MOCK.recap.mode == "error" then error("C_DeathRecap.GetRecapEvents failed") end
        if MOCK.recap.mode == "nil" then return nil end
        local out = {}
        for i, e in ipairs(MOCK.recap.entries) do
            local c = {}
            for k, v in pairs(e) do c[k] = v end
            out[i] = c
        end
        return out
    end,
    HasRecapEvents = function() return #MOCK.recap.entries > 0 end,
}
function MOCK_SET_RECAP(mode, entries)
    MOCK.recap.mode = mode
    MOCK.recap.entries = entries or {}
end
-- `C_Spell.GetSpellName(id)` also answers from the `set_spell(id, name)` registry (MOCK.spells),
-- after the trait / Legacy node models above; every call is recorded (the id as passed).
MOCK.spellNameCalls = {}
local _traitGetSpellName = C_Spell.GetSpellName
C_Spell.GetSpellName = function(spellId)
    MOCK.spellNameCalls[#MOCK.spellNameCalls + 1] = { id = spellId }
    local name = _traitGetSpellName(spellId)
    if name ~= nil then return name end
    local s = MOCK.spells[spellId]
    return s and s.name or nil
end
-- The player's TARGET without bumping the group roster (MOCK_ADD_UNIT counts every non-player
-- unit as a group member; a target is not one).
function MOCK_SET_TARGET(guid, name, level)
    MOCK.units["target"] = { guid = guid, name = name, class = "Beast", level = level }
end
function MOCK_CLEAR_TARGET() MOCK.units["target"] = nil end

-- Achievement / Legacy Challenges enumeration -- a generic, un-gated client-wide API,
-- staged purely from MOCK.legacyCategories / MOCK.legacyChallengesByCategory.
local function _legacyFindChallenge(id)
    for _, list in pairs(MOCK.legacyChallengesByCategory) do
        for i = 1, #list do
            if list[i].id == id then return list[i] end
        end
    end
    return nil
end
function GetCategoryList()
    local out = {}
    for i = 1, #MOCK.legacyCategories do out[i] = MOCK.legacyCategories[i].id end
    return out
end
function GetCategoryInfo(id)
    for i = 1, #MOCK.legacyCategories do
        local c = MOCK.legacyCategories[i]
        if c.id == id then return c.name, c.parent end
    end
    return nil
end
function GetCategoryNumAchievements(categoryId)
    local list = MOCK.legacyChallengesByCategory[categoryId]
    return list and #list or 0
end
function GetAchievementInfo(categoryId, index)
    local list = MOCK.legacyChallengesByCategory[categoryId]
    local row = list and list[index]
    if not row or row.unreadable then return nil end
    return row.id, row.name, 0, row.completed or false, row.month, row.day, row.year,
           row.description or "", 0, row.icon or 0, "", false, row.wasEarnedByMe or false,
           row.earnedBy, false
end
function GetAchievementNumCriteria(id)
    local row = _legacyFindChallenge(id)
    if not row then return 0 end
    if row.criteria == "error" then error("MOCK_LEGACY_CRITERIA_ERROR: " .. tostring(id)) end
    return row.criteria and #row.criteria or 0
end
function GetAchievementCriteriaInfo(id, k)
    local row = _legacyFindChallenge(id)
    if not row or row.criteria == "error" then return nil end
    local c = row.criteria[k]
    if not c then return nil end
    -- The client's own return order (Blizzard_AchievementUI.lua:1586): criteriaString,
    -- criteriaType, completed, quantity, reqQuantity, charName, flags, assetID. ADR 0395
    -- harness addition: `type` and `asset` ride on the staged criterion (type defaults to 0,
    -- an unstaged asset is nil, so every earlier legacy spec is unchanged).
    -- ADR 0431 harness addition: the client answers PER FACTION. A criterion staged with
    -- `textByFaction` / `assetByFaction` answers the entry for MOCK.faction (falling back to
    -- the plain `text` / `asset`); `secretText` / `secretAsset` answer the secret sentinel.
    local text, asset = c.text, c.asset
    if c.textByFaction then
        local t = c.textByFaction[MOCK.faction]
        if t ~= nil then text = t end
    end
    if c.assetByFaction then
        local a = c.assetByFaction[MOCK.faction]
        if a ~= nil then asset = a end
    end
    if c.secretText then text = MOCK.SECRET_VALUE end
    if c.secretAsset then asset = MOCK.SECRET_VALUE end
    return text, c.type or 0, c.completed or false, c.quantity or 0, c.required or 0,
           c.charName, c.flags or 0, asset
end
C_Traits.GetTraitCurrencyForAchievement = function(currencyId, achievementId)
    local row = _legacyFindChallenge(achievementId)
    if not row then return nil end
    if row.points == "error" then error("MOCK_LEGACY_POINTS_ERROR: " .. tostring(achievementId)) end
    return row.points
end

-- ── C_EquipmentSet (ADR 0359 harness addition) ───────────────────────────────
-- The saved-equipment-set surface, modelled on the Forever beta ForeverProbe measurements
-- (forever_beta_1.60.1.70291_loadout_probe.json): ids start at 0 and the lowest free id is
-- reused after a delete; a rename keeps the id; `GetEquipmentSetInfo` answers nine values;
-- `GetItemIDs` is slot-keyed with holes; `GetIgnoredSlots` answers a boolean for each of the
-- 19 slots; `GetEquipmentSetAssignedSpec` answers nothing for an unassigned set; a set reads
-- `isEquipped` when every non-ignored slot item is worn (so overlapping sets both read
-- equipped); a swap fires PENDING, FINISHED(result, setID), then one PLAYER_EQUIPMENT_CHANGED
-- per changed slot; a swap with a missing item still reports result true; a refused swap
-- fires only UI_ERROR_MESSAGE. The control surface is the MOCK_EQS_* functions (these do NOT
-- go through C_EquipmentSet, so the call log below records only what the ADDON called).
MOCK.eqs = { sets = {}, worn = {}, canUse = true, cold = false, secret = {}, calls = {} }
local function _eqLog(name) local c = MOCK.eqs.calls; c[#c + 1] = name end
local function _eqIsSecret(kind, id, slot)
    local s = MOCK.eqs.secret
    if s[kind] then return true end
    if id ~= nil and s[kind .. ":" .. tostring(id)] then return true end
    if id ~= nil and slot ~= nil and s[kind .. ":" .. tostring(id) .. ":" .. tostring(slot)] then
        return true
    end
    return false
end
local function _eqCounts(id)
    local set = MOCK.eqs.sets[id]
    local nItems, nEquipped, nIgnored = 0, 0, 0
    for slot, item in pairs(set.items) do
        if set.ignored[slot] then
            nIgnored = nIgnored + 1
        else
            nItems = nItems + 1
            if MOCK.eqs.worn[slot] == item then nEquipped = nEquipped + 1 end
        end
    end
    for slot in pairs(set.ignored) do
        if set.items[slot] == nil then nIgnored = nIgnored + 1 end
    end
    local lost = set.lost or 0
    local inBags = nItems - nEquipped - lost
    if inBags < 0 then inBags = 0 end
    if MOCK.eqs.cold then
        -- the measured fresh-login skew: bag-held items read as lost, numInInventory 0
        lost = lost + inBags
        inBags = 0
    end
    return nItems, nEquipped, inBags, lost, nIgnored
end
local function _eqIsEquipped(id)
    local nItems, nEquipped = _eqCounts(id)
    return nItems > 0 and nEquipped == nItems
end
local function _eqKnown(id)
    return type(id) == "number" and MOCK.eqs.sets[id] ~= nil
end
C_EquipmentSet = {
    CanUseEquipmentSets = function() _eqLog("CanUseEquipmentSets"); return MOCK.eqs.canUse end,
    GetNumEquipmentSets = function()
        _eqLog("GetNumEquipmentSets")
        local n = 0
        for _ in pairs(MOCK.eqs.sets) do n = n + 1 end
        return n
    end,
    GetEquipmentSetIDs = function()
        _eqLog("GetEquipmentSetIDs")
        local out = {}
        if not MOCK.eqs.canUse then return out end
        local ids = {}
        for id in pairs(MOCK.eqs.sets) do ids[#ids + 1] = id end
        table.sort(ids)
        for _, id in ipairs(ids) do
            if _eqIsSecret("ids", id) then out[#out + 1] = MOCK.SECRET_VALUE
            else out[#out + 1] = id end
        end
        return out
    end,
    GetEquipmentSetInfo = function(id)
        _eqLog("GetEquipmentSetInfo")
        if not _eqKnown(id) then return end
        local set = MOCK.eqs.sets[id]
        local nItems, nEq, nInv, nLost, nIgn = _eqCounts(id)
        local name, equipped, lost = set.name, _eqIsEquipped(id), nLost
        if _eqIsSecret("name", id) then name = MOCK.SECRET_VALUE end
        if _eqIsSecret("isEquipped", id) then equipped = MOCK.SECRET_VALUE end
        if _eqIsSecret("numLost", id) then lost = MOCK.SECRET_VALUE end
        return name, set.icon, id, equipped, nItems, nEq, nInv, lost, nIgn
    end,
    GetItemIDs = function(id)
        _eqLog("GetItemIDs")
        if not _eqKnown(id) then return end
        local out = {}
        for slot, item in pairs(MOCK.eqs.sets[id].items) do
            if _eqIsSecret("items", id, slot) then out[slot] = MOCK.SECRET_VALUE
            else out[slot] = item end
        end
        return out
    end,
    GetIgnoredSlots = function(id)
        _eqLog("GetIgnoredSlots")
        if not _eqKnown(id) then return end
        local out = {}
        for slot = 1, 19 do out[slot] = MOCK.eqs.sets[id].ignored[slot] and true or false end
        return out
    end,
    IsSlotIgnoredForSave = function(slot) _eqLog("IsSlotIgnoredForSave"); return false end,
    GetEquipmentSetAssignedSpec = function(id)
        _eqLog("GetEquipmentSetAssignedSpec")
        if not _eqKnown(id) then return end
        if _eqIsSecret("assignedSpec", id) then return MOCK.SECRET_VALUE end
        return MOCK.eqs.sets[id].assigned
    end,
    GetEquipmentSetForSpec = function(spec)
        _eqLog("GetEquipmentSetForSpec")
        for id, set in pairs(MOCK.eqs.sets) do
            if set.assigned == spec then return id end
        end
    end,
    GetEquipmentSetID = function(name)
        _eqLog("GetEquipmentSetID")
        for id, set in pairs(MOCK.eqs.sets) do
            if set.name == name then return id end
        end
    end,
    GetItemLocations = function(id) _eqLog("GetItemLocations"); return {} end,
    EquipmentSetContainsLockedItems = function(id)
        _eqLog("EquipmentSetContainsLockedItems"); return false
    end,
}
-- the mutators: logged and inert (the addon must never call one, ADR 0359 D13)
for _, mutator in ipairs({ "AssignSpecToEquipmentSet", "ClearIgnoredSlotsForSave",
        "CreateEquipmentSet", "DeleteEquipmentSet", "IgnoreSlotForSave", "ModifyEquipmentSet",
        "PickupEquipmentSet", "SaveEquipmentSet", "UnassignEquipmentSetSpec",
        "UnignoreSlotForSave", "UseEquipmentSet" }) do
    C_EquipmentSet[mutator] = function() _eqLog(mutator) end
end
local function _eqSlotSet(t)
    local out = {}
    for _, slot in pairs(t or {}) do out[slot] = true end
    return out
end
function MOCK_EQS_CREATE(name, items, ignored, icon, assigned, fire)
    local id = 0
    while MOCK.eqs.sets[id] ~= nil do id = id + 1 end
    local copy = {}
    for slot, item in pairs(items or {}) do copy[slot] = item end
    MOCK.eqs.sets[id] = { name = name, icon = icon, items = copy, ignored = _eqSlotSet(ignored),
                          assigned = assigned, lost = 0 }
    if fire then FIRE("EQUIPMENT_SETS_CHANGED") end
    return id
end
function MOCK_EQS_DELETE(id, fire)
    MOCK.eqs.sets[id] = nil
    if fire then FIRE("EQUIPMENT_SETS_CHANGED") end
end
function MOCK_EQS_RENAME(id, name, fire)
    MOCK.eqs.sets[id].name = name
    if fire then FIRE("EQUIPMENT_SETS_CHANGED") end
end
function MOCK_EQS_MODIFY(id, items, ignored, fire)
    local set = MOCK.eqs.sets[id]
    if items ~= nil then
        set.items = {}
        for slot, item in pairs(items) do set.items[slot] = item end
    end
    if ignored ~= nil then set.ignored = _eqSlotSet(ignored) end
    if fire then FIRE("EQUIPMENT_SETS_CHANGED") end
end
function MOCK_EQS_ASSIGN(id, spec, fire)
    MOCK.eqs.sets[id].assigned = spec
    if fire then FIRE("EQUIPMENT_SETS_CHANGED") end
end
function MOCK_EQS_LOST(id, n) MOCK.eqs.sets[id].lost = n end
function MOCK_EQS_WEAR(id)
    for slot, item in pairs(MOCK.eqs.sets[id].items) do MOCK.eqs.worn[slot] = item end
end
function MOCK_EQS_SET_WORN(slot, item)
    MOCK.eqs.worn[slot] = item
    FIRE("PLAYER_EQUIPMENT_CHANGED", slot, item ~= nil)
end
function MOCK_EQS_SWAP(id, ok, missing)
    local e = MOCK.eqs
    FIRE("EQUIPMENT_SWAP_PENDING")
    local changed = {}
    if ok and id ~= nil and e.sets[id] then
        local set = e.sets[id]
        local slots = {}
        for slot in pairs(set.items) do
            if not set.ignored[slot] then slots[#slots + 1] = slot end
        end
        table.sort(slots)
        local skip = missing and slots[#slots] or nil
        if missing then set.lost = 1 end
        for _, slot in ipairs(slots) do
            if slot ~= skip and e.worn[slot] ~= set.items[slot] then
                e.worn[slot] = set.items[slot]
                changed[#changed + 1] = slot
            end
        end
    end
    local result, sid = ok, id
    if e.secret["swap_result"] then result = MOCK.SECRET_VALUE end
    if e.secret["swap_setid"] then sid = MOCK.SECRET_VALUE end
    FIRE("EQUIPMENT_SWAP_FINISHED", result, sid)
    for _, slot in ipairs(changed) do FIRE("PLAYER_EQUIPMENT_CHANGED", slot, true) end
end
function MOCK_EQS_REFUSE()
    FIRE("UI_ERROR_MESSAGE", 50, "You can't do that right now.")
end
function MOCK_EQS_CAN_USE(flag) MOCK.eqs.canUse = flag end
function MOCK_EQS_COLD(flag) MOCK.eqs.cold = flag end
function MOCK_EQS_SECRET(key, flag) MOCK.eqs.secret[key] = flag or nil end
function MOCK_EQS_CALLS() return MOCK.eqs.calls end
function MOCK_EQS_RESET_CALLS() MOCK.eqs.calls = {} end
-- does the booted SavedVariables table hold the secret sentinel anywhere? (`_to_py` DROPS a
-- secret, so a stored secret would otherwise read as an absent key and pass vacuously)
function MOCK_DB_HOLDS_SECRET()
    local seen = {}
    local function walk(t)
        if seen[t] then return false end
        seen[t] = true
        for k, v in pairs(t) do
            if v == MOCK.SECRET_VALUE or k == MOCK.SECRET_VALUE then return true end
            if type(v) == "table" and walk(v) then return true end
        end
        return false
    end
    return type(Ironledger_CaptureDB) == "table" and walk(Ironledger_CaptureDB)
end

-- ── ADR 0396 (currencies beyond gold): C_CurrencyInfo.GetCurrencyInfo ──────────────────────
-- `GetCurrencyInfo(id)` answers the CurrencyInfo table staged for `id` (a nil field is simply
-- absent; a field may be the secret sentinel), or NOTHING for an id never staged (measured:
-- it answers exactly the client's own nine). Every call is recorded in MOCK.currency.calls (the
-- id asked, in order); an id marked `raises` errors. Existence-gated through `_TOGGLABLE_API`:
-- present on `forever`, absent on every `classic_era*` profile.
MOCK.currency = { info = {}, raises = {}, calls = {} }
C_CurrencyInfo = C_CurrencyInfo or {}
C_CurrencyInfo.GetCurrencyInfo = function(id)
    MOCK.currency.calls[#MOCK.currency.calls + 1] = id
    if MOCK.currency.raises[id] then error("GetCurrencyInfo (mock currency error)", 0) end
    return MOCK.currency.info[id]
end
function MOCK_SET_CURRENCY(id, t) MOCK.currency.info[id] = t end
function MOCK_SET_CURRENCY_RAISES(id, flag) MOCK.currency.raises[id] = flag or nil end
function MOCK_CURRENCY_CALLS() return MOCK.currency.calls end
function MOCK_CURRENCY_RESET_CALLS() MOCK.currency.calls = {} end

-- ── ADR 0392 (group loot rolls): C_LootHistory ──────────────────────────────────────────────
-- The client's loot history, staged from Python (`Addon.set_loot_history`). Every getter builds
-- FRESH tables on each call (the client re-sorts `rollInfos` between reads), `winner` / `currentLeader`
-- are the matching roll-info TABLE (LootHistoryDocumentation.lua:154-156), and a staged value equal
-- to the sentinel string below reads as MOCK.SECRET_VALUE. `GetInfoForEncounter` answers nil for an
-- encounter with no staged drop unless it was named explicitly (a `false` entry answers nil too).
-- Existence-gated through `_TOGGLABLE_API`: present on `forever`, absent on every `classic_era*`.
MOCK.lh = { drops = {}, encounters = {}, nowMs = nil, raises = {}, calls = {} }
local LH_SECRET = "<<secret>>"
local function lh_val(v) if v == LH_SECRET then return MOCK.SECRET_VALUE end return v end
local function lh_log(name, ...)
    MOCK.lh.calls[#MOCK.lh.calls + 1] = { name, ... }
    if MOCK.lh.raises[name] then error(name .. " (mock loot history error)", 0) end
end
local function lh_build(d)
    local info = { lootListKey = d.lootListKey, itemHyperlink = lh_val(d.itemHyperlink),
                   playerRollState = lh_val(d.playerRollState), isTied = d.isTied or false,
                   allPassed = d.allPassed or false, startTime = lh_val(d.startTime),
                   duration = lh_val(d.duration) }
    if d.rollers ~= nil then
        info.rollInfos = {}
        for i, r in ipairs(d.rollers) do
            local ri = { playerName = lh_val(r.name), playerGUID = lh_val(r.guid),
                         playerClass = lh_val(r.class), isSelf = r.isSelf or false,
                         state = lh_val(r.state), isWinner = r.isWinner or false,
                         roll = lh_val(r.roll) }
            info.rollInfos[i] = ri
            if d.winnerGuid ~= nil and r.guid == d.winnerGuid and info.winner == nil then info.winner = ri end
            if d.currentLeaderGuid ~= nil and r.guid == d.currentLeaderGuid and info.currentLeader == nil then
                info.currentLeader = ri
            end
        end
    end
    if d.winnerGuid ~= nil and info.winner == nil then info.winner = { playerGUID = d.winnerGuid } end
    if d.currentLeaderGuid ~= nil and info.currentLeader == nil then
        info.currentLeader = { playerGUID = d.currentLeaderGuid }
    end
    return info
end
C_LootHistory = C_LootHistory or {}
C_LootHistory.GetSortedInfoForDrop = function(enc, key)
    lh_log("GetSortedInfoForDrop", enc, key)
    for _, d in ipairs(MOCK.lh.drops) do
        if d.encounterID == enc and d.lootListKey == key then return lh_build(d) end
    end
    return nil
end
C_LootHistory.GetSortedDropsForEncounter = function(enc)
    lh_log("GetSortedDropsForEncounter", enc)
    local out = {}
    for _, d in ipairs(MOCK.lh.drops) do
        if d.encounterID == enc then out[#out + 1] = lh_build(d) end
    end
    if #out == 0 then return nil end
    return out
end
C_LootHistory.GetInfoForEncounter = function(enc)
    lh_log("GetInfoForEncounter", enc)
    local named = MOCK.lh.encounters[enc]
    if named == false then return nil end
    if named == nil then
        local staged = false
        for _, d in ipairs(MOCK.lh.drops) do if d.encounterID == enc then staged = true end end
        if not staged then return nil end
        named = "Miscellaneous"
    end
    return { encounterName = lh_val(named), encounterID = enc, startTime = 0, duration = 0 }
end
C_LootHistory.GetAllEncounterInfos = function()
    lh_log("GetAllEncounterInfos")
    return {}
end
C_LootHistory.GetLootHistoryTime = function()
    lh_log("GetLootHistoryTime")
    return lh_val(MOCK.lh.nowMs)
end
function MOCK_SET_LOOT_HISTORY(drops, nowMs, encounters)
    MOCK.lh.drops = drops; MOCK.lh.nowMs = nowMs; MOCK.lh.encounters = encounters
end
function MOCK_SET_LOOT_HISTORY_RAISES(name, flag) MOCK.lh.raises[name] = flag or nil end
function MOCK_LOOT_HISTORY_CALLS() return MOCK.lh.calls end
function MOCK_LOOT_HISTORY_RESET_CALLS() MOCK.lh.calls = {} end

-- ── Client-profile API existence (ADR 0321 D6) ───────────────────────────────
-- The single mechanism `Addon(client=...)` uses to model "this client build lacks X",
-- replacing four ad-hoc switches that predate it (`Addon(c_timer=False)`, the
-- `MOCK.reputationApi`/`repApi` toggle above, a `C_EditMode` nil toggle, and a
-- deliberately-undefined `C_PetitionInfo`) with one declarative registry a named
-- profile's `api` list drives. `MOCK_APPLY_API_PROFILE(apiSet)` nils every registered
-- name NOT present in `apiSet` (a set table `{name=true, ...}`); a dotted name
-- ("C_Reputation.ExpandAllFactionHeaders") nils that FIELD on the namespace table
-- (a no-op if the namespace itself is absent), everything else nils the bare global.
local _TOGGLABLE_API = {
    "C_Timer", "C_EditMode", "C_PetitionInfo", "C_Container",
    "C_Reputation.GetFactionDataByIndex", "C_Reputation.ExpandAllFactionHeaders",
    "C_QuestLog.GetAllCompletedQuestIDs", "C_Spell.GetSpellInfo", "C_TradeSkillUI",
    "GetAuctionItemInfo", "GetNumAuctionItems", "QueryAuctionItems", "PlaceAuctionBid",
    "GetTradeSkillInfo", "GetCraftInfo", "WOW_PROJECT_ID", "GetBuildInfo",
    -- ADR 0331 D3/D4/D5: the accessors measured absent on the Forever beta client.
    -- "C_SkillInfo" is NAMESPACE-LEVEL (absent means the bare global is nil, mirroring
    -- "C_TradeSkillUI" above) — its own methods are never toggled individually.
    "GetNumSkillLines", "GetSkillLineInfo", "ExpandSkillHeader", "GetTradeSkillLine",
    "CombatLogGetCurrentEventInfo", "C_TradeSkillUI.GetTradeSkillLine",
    "C_TradeSkillUI.GetBaseProfessionInfo", "C_SkillInfo",
    -- ADR 0331 D2: measured absent on Forever alongside the rest of this family
    -- (forever_beta_1.60.1.69913.json's `exists` map) — the consumable-use cache's
    -- own reverse-lookup accessors.
    "GetItemSpell", "GetItemInfo",
    -- ADR 0331 D3 amendment: measured PRESENT on Forever (the `C_TradeSkillUI` namespace
    -- list in forever_beta_1.60.1.69913.json), unmeasured on Era — the harness-derived
    -- Era profiles simply don't list it, so it's absent there by construction.
    "C_TradeSkillUI.IsRecipeInSkillLine",
    -- ADR 0443 D1: measured PRESENT on Forever (forever_beta_1.60.1.69913.json's
    -- `C_TradeSkillUI` namespace list), absent on every Era-family profile.
    "C_TradeSkillUI.IsTradeSkillLinked", "C_TradeSkillUI.IsTradeSkillGuild",
    "C_TradeSkillUI.IsNPCCrafting",
    -- ADR 0332 D1/D4: measured PRESENT on the Forever beta (ADR 0332 Context); the
    -- Classic Era client has no secret-value system at all, so every classic_era*
    -- profile simply omits it, leaving it nil there by construction (D1's own rule:
    -- detection is by existence).
    "issecretvalue",
    -- GitHub #44: measured ABSENT on the Forever beta
    -- (forever_beta_1.60.1.69913.json's `exists` map: "UnitDefense": "nil", `values`:
    -- "UnitDefense": "ABSENT") — every classic_era* profile lists it present (measured/
    -- harness-derived, unchanged from every pre-#44 caller), `forever.json` omits it.
    "UnitDefense",
    -- ADR 0415: Forever's defense accessor, measured in the ledger pass (`defense_skill`:
    -- 53,0 / 53,1); ABSENT on Era (1.15.9 facet pass), so only forever.json lists it.
    "UnitDefenseSkill",
    -- ADR 0334 D3/D7, harness addition 4: the shared spell/item lookup helper's two
    -- arms. "C_Spell.GetSpellInfo" is already registered above (ADR 0321-era entry);
    -- its modern sibling "C_Spell.GetSpellSubtext" and the item-side modern accessor
    -- join it here. The LEGACY globals "GetSpellInfo"/"GetSpellSubtext" become
    -- togglable for the FIRST time — previously unconditional bare globals, now
    -- measured ABSENT on Forever (forever_beta_1.60.1.69913_facet_pass.json's
    -- `action.exists`) alongside the already-toggled legacy "GetItemInfo" above.
    "C_Spell.GetSpellSubtext", "C_Item.GetItemInfo", "GetSpellInfo", "GetSpellSubtext",
    -- ADR 0345 D2/harness addition: the three item-tooltip-walk APIs, measured present
    -- on the Forever beta (forever_beta_1.60.1.69913.json) and absent from every
    -- classic_era* profile (existence-gated, 0321 D1).
    "C_TooltipInfo.GetItemByID", "C_Item.RequestLoadItemDataByID",
    "C_Item.IsItemDataCachedByID",
    -- ADR 0374: measured present on the Forever beta (forever_beta_1.60.1.69913.json), absent
    -- from every classic_era* profile.
    "C_Item.GetItemNameByID", "C_Item.GetItemQualityByID", "C_Item.GetItemIconByID",
    "C_Item.GetDetailedItemLevelInfo",   -- ADR 0607 H2: present on Forever, absent on Era
    "C_Spell.IsSpellDataCached", "C_Spell.RequestLoadSpellData", "C_TooltipInfo.GetHyperlink",
    -- ADR 0352 H1: measured PRESENT on the Forever beta (forever_beta_1.60.1.70205_capture_probe.json
    -- `item_spells`), absent on Era (unmeasured, out of scope): the item -> use-spell modern arm.
    "C_Item.GetItemSpell",
    -- ADR 0350 D5: the quest-log walk's two arms. Era lists the two legacy globals,
    -- Forever lists the four C_QuestLog names (each measured; no profile defines an
    -- accessor its client lacks). C_QuestLog.GetQuestObjectives stays UNCONDITIONAL.
    "GetNumQuestLogEntries", "GetQuestLogTitle",
    "C_QuestLog.GetNumQuestLogEntries", "C_QuestLog.GetInfo",
    "C_QuestLog.IsComplete", "C_QuestLog.IsFailed",
    -- ADR 0353 harness addition: the accessors a facet's requirement row names that the
    -- Forever beta lacks (measured: forever_beta_1.60.1.69913.json's `exists` map) and the
    -- Era client has. Every classic_era* profile lists them present, forever.json omits
    -- them (so Forever reports the facets and Era reports {}).
    "GetCraftDisplaySkillLine", "GetNumTalentTabs", "GetTalentTabInfo", "GetTalentInfo",
    "UnitPVPRank", "GetPVPRankInfo",
    -- ADR 0349 H1: measured PRESENT on the Forever beta (forever_beta_1.60.1.70205_capture_probe.json
    -- `recipe_id_sweep`), absent on Era (ADR 0269): the id-keyed profession read.
    "C_TradeSkillUI.GetProfessionInfoByRecipeID",
    -- ADR 0351 H11: the cursor-load surface, measured PRESENT on the Forever beta
    -- (forever_beta_1.60.1.70205_capture_probe.json `cursor_event_order`); the legacy
    -- globals PickupContainerItem/SplitContainerItem are measured ABSENT there. Era
    -- profiles do not list them (unmeasured and out of scope, ADR 0351 D6).
    "C_Cursor", "C_Cursor.GetCursorItem", "C_Item.GetStackCount",
    "C_Container.PickupContainerItem", "C_Container.SplitContainerItem",
    "DeleteCursorItem",
    -- ADR 0323 D3/D6 (harness addition 2): the modern replicate-scan surface, measured
    -- PRESENT on the Forever beta (issue #32) and absent from every `classic_era*`
    -- profile (unmeasured there; the legacy client has no such namespace at all).
    "C_AuctionHouse",
    -- ADR 0336 (loot ledger): the loot-window accessors, measured PRESENT on the Forever beta
    -- (forever_beta_1.60.1.69913_ledger_pass.json `loot`), unmeasured on Era (out of scope).
    "GetNumLootItems", "GetLootSlotType", "GetLootSlotInfo", "GetLootSlotLink",
    "GetLootSourceInfo",
    -- ADR 0430: the roll's item link (the group loot frame's own read).
    "GetLootRollItemLink",
    -- ADR 0376: the client's tooltip-data kind enum; measured PRESENT on the Forever beta,
    -- absent from every classic_era* profile.
    "Enum.TooltipDataType",
    -- ADR 0491 H1: the tooltip line-type enum (SellPrice), same gate.
    "Enum.TooltipDataLineType",
    -- ADR 0375 (Legacy System capture, red-phase #1): the three whole-namespace/dotted
    -- surfaces the facet's D1 existence gate (Constants.LegacyConsts AND
    -- C_Traits.GetConfigIDByTreeID) and D3 account reads (C_MajorFactions) depend on.
    -- Measured present on the Forever beta (forever_beta_1.60.1.70291_legacy.json),
    -- absent from every `classic_era*` profile (Legacy does not exist pre-Cataclysm).
    "Constants.LegacyConsts", "C_Traits", "C_MajorFactions",
    -- ADR 0357: the Forever PvP rank-points surface, measured PRESENT on the Forever beta
    -- (forever_beta_1.60.1.70291_pvp_probe.json `api_existence`), absent from every
    -- `classic_era*` profile (unmeasured there; Era keeps the UnitPVPRank arm).
    "C_MajorFactions.GetMajorFactionProgressionInfo", "C_MajorFactions.GetMajorFactionData",
    "Enum.PvPRanks", "PVP_RANK_0_NAME", "GetText", "GetCurrentArenaSeason",
    -- ADR 0379 (Legacy System tooltips): the trait-entry tooltip read, measured present on
    -- the Forever beta (forever_beta_1.60.1.70291_legacy.json `trait_tooltips`), absent from
    -- every `classic_era*` profile (Legacy does not exist pre-Cataclysm, same gate as above).
    "C_TooltipInfo.GetTraitEntry",
    -- ADR 0380 D3 (Legacy System Stage B -- every node's drawing-state inputs): the per-node
    -- cost and per-tree display-metadata reads, measured present on the Forever beta
    -- (forever_beta_1.60.1.70291_legacy.json `visual_states`), absent from every
    -- `classic_era*` profile (same Legacy existence gate as above).
    "C_Traits.GetNodeCost", "C_Traits.GetTreeInfo",
    -- ADR 0336 (taxi ledger): the fare accessor, the flight call the ledger post-hooks and the
    -- modern node list, measured PRESENT on the Forever beta (forever_beta_1.60.1.69977_ledger_pass.json
    -- `taxi`), unmeasured on Era (out of scope). TaxiNodeName/TaxiNodeGetType/NumTaxiNodes stay
    -- unconditional (the 0127 flight-points facet predates this).
    "TakeTaxiNode", "TaxiNodeCost", "C_TaxiMap", "C_TaxiMap.GetAllTaxiNodes",
    -- ADR 0336 (repair ledger): the repair-all call the ledger post-hooks and its cost accessor,
    -- measured PRESENT on the Forever beta (forever_beta_1.60.1.69913_ledger_pass.json `repair`),
    -- unmeasured on Era (out of scope).
    "RepairAllItems", "GetRepairAllCost",
    -- ADR 0337 (vendor ledger): the buy / sell / buyback / sell-junk calls the ledger post-hooks
    -- and their accessors, measured PRESENT on the Forever beta (forever_beta_1.60.1.69913_
    -- ledger_pass.json `vendor`), unmeasured on Era (out of scope). `GetMerchantItemInfo` is
    -- measured ABSENT and is never defined by the harness.
    "BuyMerchantItem", "GetMerchantItemID", "BuybackItem", "GetBuybackItemInfo",
    "GetBuybackItemLink", "C_MerchantFrame", "C_MerchantFrame.GetItemInfo",
    "C_MerchantFrame.SellAllJunkItems", "C_MerchantFrame.GetNumJunkItems",
    "C_Container.UseContainerItem",
    -- ADR 0337 (sent-mail ledger): the send call the ledger post-hooks and its four frame
    -- accessors, measured PRESENT on the Forever beta (69913 ledger_pass `mail_sent`),
    -- unmeasured on Era (out of scope).
    "SendMail", "GetSendMailMoney", "GetSendMailCOD", "GetSendMailPrice", "GetSendMailItem",
    -- ADR 0366 (trades ledger): the four trade-window accessors, measured PRESENT on the Forever
    -- beta (forever_beta_1.60.1.70338_trade_partner_side.json), unmeasured on Era (out of scope).
    "GetTradePlayerItemInfo", "GetTradeTargetItemInfo", "GetPlayerTradeMoney", "GetTargetTradeMoney",
    -- ADR 0336 (trainer ledger): the per-service cost and skill-line accessors, measured PRESENT on
    -- the Forever beta (forever_beta_1.60.1.69913_ledger_pass.json `trainer_spend`), unmeasured on Era.
    "GetTrainerServiceCost", "GetTrainerServiceSkillLine",
    -- ADR 0578 (trainer catalog): measured PRESENT on the Forever beta at a skinning trainer.
    "IsTradeskillTrainer", "GetNumTrainerServices", "GetTrainerServiceSkillReq",
    "C_TooltipInfo.GetTrainerService",
    -- ADR 0356 (talents read from the trait tree): the class-talent readers and the spec-group
    -- accessors, measured PRESENT on the Forever beta (forever_beta_1.60.1.70291_talents_probe.json
    -- `api_existence`; `GetNumSpecGroups` is the GLOBAL, C_SpecializationInfo.GetNumSpecGroups is
    -- measured nil), absent from every `classic_era*` profile (Era keeps the legacy talent
    -- globals; C_Traits.GetConfigInfo is a function there but C_ClassTalents.GetActiveConfigID
    -- is nil).
    "C_ClassTalents", "C_ClassTalents.GetActiveConfigID", "C_SpecializationInfo",
    "C_SpecializationInfo.GetActiveSpecGroup", "C_SpecializationInfo.GetCombatConfigIDForSpecGroup",
    "GetNumSpecGroups", "C_Spell.GetSpellName",
    -- ADR 0355: the death recap, measured present on the Forever beta (69913 `namespaces`,
    -- 70291 kill probe `api_existence`), absent from every `classic_era*` profile.
    "C_DeathRecap", "C_DeathRecap.GetRecapEvents",
    -- ADR 0359: the saved-equipment-set namespace, measured PRESENT on the Forever beta
    -- (forever_beta_1.60.1.70291_loadout_probe.json `api_existence`, the whole namespace in
    -- the ClientProbe) and listed on Classic Era too (D11); absent from `all_absent`.
    "C_EquipmentSet", "C_EquipmentSet.AssignSpecToEquipmentSet",
    "C_EquipmentSet.CanUseEquipmentSets", "C_EquipmentSet.ClearIgnoredSlotsForSave",
    "C_EquipmentSet.CreateEquipmentSet", "C_EquipmentSet.DeleteEquipmentSet",
    "C_EquipmentSet.EquipmentSetContainsLockedItems",
    "C_EquipmentSet.GetEquipmentSetAssignedSpec", "C_EquipmentSet.GetEquipmentSetForSpec",
    "C_EquipmentSet.GetEquipmentSetID", "C_EquipmentSet.GetEquipmentSetIDs",
    "C_EquipmentSet.GetEquipmentSetInfo", "C_EquipmentSet.GetIgnoredSlots",
    "C_EquipmentSet.GetItemIDs", "C_EquipmentSet.GetItemLocations",
    "C_EquipmentSet.GetNumEquipmentSets", "C_EquipmentSet.IgnoreSlotForSave",
    "C_EquipmentSet.IsSlotIgnoredForSave", "C_EquipmentSet.ModifyEquipmentSet",
    "C_EquipmentSet.PickupEquipmentSet", "C_EquipmentSet.SaveEquipmentSet",
    "C_EquipmentSet.UnassignEquipmentSetSpec", "C_EquipmentSet.UnignoreSlotForSave",
    "C_EquipmentSet.UseEquipmentSet",
    "C_Traits.GetConfigInfo", "C_Traits.GetTreeNodes", "C_Traits.GetNodeInfo",
    "C_Traits.GetEntryInfo", "C_Traits.GetDefinitionInfo",
    "C_Traits.GetGroupDisplayInfoByTreeID", "C_Traits.GetGroupCurrencyInfo",
    "C_Traits.ConfigHasStagedChanges",
    -- ADR 0323 R11: the modern replicate-scan reader's "does this item exist at
    -- all" accessor, existence-gated alongside the rest of the modern-only
    -- C_Item/C_AuctionHouse family (0321 D1) -- present on Forever, absent from
    -- every `classic_era*` profile.
    "C_Item.DoesItemExistByID",
    -- ADR 0337 (auction ledger): the post and cancel calls the ledger post-hooks, the item id
    -- of the posted location and the mail invoice accessor, measured PRESENT on the Forever
    -- beta (69913 ledger_pass `auction`), unmeasured on Era (out of scope). The owner list
    -- (`C_AuctionHouse.GetOwnedAuctions`) stays governed by the namespace entry, as 0322 left it.
    "C_AuctionHouse.PostItem", "C_AuctionHouse.PostCommodity", "C_AuctionHouse.CancelAuction",
    "C_Item.GetItemID", "C_Item.GetItemLink", "GetInboxInvoiceInfo",
    -- ADR 0451 (auction purchases): the buyout / commodity purchase calls the ledger post-hooks and
    -- the two item search-result readers, measured in the Forever UI source (build 1.60.1.70338).
    "C_AuctionHouse.PlaceBid", "C_AuctionHouse.StartCommoditiesPurchase",
    "C_AuctionHouse.ConfirmCommoditiesPurchase", "C_AuctionHouse.CancelCommoditiesPurchase",
    "C_AuctionHouse.GetItemSearchResultInfo", "C_AuctionHouse.GetNumItemSearchResults",
    -- ADR 0394 (pets): the pet identity, spellbook, action-bar and stat-sheet accessors, measured
    -- PRESENT on the Forever beta (forever_beta_1.60.1.70338_warlock_pets.json), unmeasured on Era
    -- (out of scope). UnitArmor / UnitAttackPower / UnitResistance / UnitHealthMax / UnitPowerMax
    -- are older, unconditional globals and stay out of this list.
    "HasPetUI", "UnitCreatureFamily", "GetPetActionInfo", "UnitDamage", "UnitAttackSpeed",
    "UnitSpellHaste", "GetPetSpellBonusDamage", "GetPetHitChanceModifier",
    "GetPetSpellHitChanceModifier", "GetPetMeleeHaste", "C_SpellBook",
    "C_SpellBook.HasPetSpells", "C_SpellBook.GetSpellBookItemInfo",
    -- ADR 0397 (Hunter pet facets): the pet XP / loyalty / happiness / training / diet accessors
    -- and the stable read, measured PRESENT on the Forever beta (ADR 0397 Measured), absent on Era.
    "GetPetExperience", "C_PetInfo", "C_PetInfo.GetPetLoyalty", "C_PetInfo.GetPetHappiness",
    "C_PetInfo.GetPetTrainingPoints", "C_PetInfo.GetPetFoodTypes", "C_StableInfo",
    "C_StableInfo.GetStablePetInfo", "C_StableInfo.GetNumStableSlots",
    "C_StableInfo.GetActivePetList", "C_StableInfo.GetStabledPetList",
    -- ADR 0396 (currencies): the by-id currency read, measured PRESENT on the Forever beta
    -- (forever_beta_1.60.1.70338_currencies.json), unmeasured on Era (out of scope).
    "C_CurrencyInfo", "C_CurrencyInfo.GetCurrencyInfo",
    -- ADR 0395 (map exploration): the zone enumeration and the explored-overlay read, measured
    -- in the Forever beta UI source (build 1.60.1.70338), absent from the Era profiles.
    "C_Map.GetFallbackWorldMapID", "C_Map.GetMapChildrenInfo", "C_MapExplorationInfo",
    "C_MapExplorationInfo.GetExploredMapTextures",
    -- ADR 0392 (group loot rolls): the loot history, measured PRESENT on the Forever beta
    -- (forever_beta_1.60.1.70338_loot_rolls.json), unmeasured on Era (out of scope).
    "C_LootHistory", "C_LootHistory.GetSortedInfoForDrop", "C_LootHistory.GetSortedDropsForEncounter",
    "C_LootHistory.GetInfoForEncounter", "C_LootHistory.GetAllEncounterInfos",
    "C_LootHistory.GetLootHistoryTime",
}
local function _nilTogglableApi(name)
    local ns, field = name:match("^([%a_]+)%.([%a_]+)$")
    if ns then
        local t = _G[ns]
        if t then t[field] = nil end
    else
        _G[name] = nil
    end
end
function MOCK_APPLY_API_PROFILE(apiSet)
    for _, name in ipairs(_TOGGLABLE_API) do
        if not apiSet[name] then
            _nilTogglableApi(name)
        end
    end
end
-- ADR 0350 harness addition: drop ONE API name (dotted or bare) after boot, and ask
-- whether one exists -- the per-arm "partial surface" and "re-evaluated each capture" specs.
function MOCK_DROP_API(name)
    local ns, field = name:match("^([%a_]+)%.([%a_]+)$")
    if ns then
        if _G[ns] then _G[ns][field] = nil end
    else
        _G[name] = nil
    end
end
function MOCK_API_EXISTS(name)
    local ns, field = name:match("^([%a_]+)%.([%a_]+)$")
    if ns then return _G[ns] ~= nil and _G[ns][field] ~= nil end
    return _G[name] ~= nil
end
"""


def _to_py(obj, _seen=None):
    """Recursively convert a Lua value to a pure-Python structure. Lua tables become
    dicts keyed by their Lua keys (a sequence reads back as {1:…, 2:…}, exactly as
    `ironledger.character_savedvars.parse_file` yields), so the result drops straight into the
    real ingest parsers.

    CYCLE-SAFE. A naive walk here blows the stack on any table that references itself,
    and that is not hypothetical: a UI frame holding a child FontString, anchored back
    to its parent, is an ordinary two-node cycle. When this function could not traverse
    one, the cost landed on PRODUCTION code — ADR 0319's alert panel anchored two font
    strings to `UIParent` with hardcoded screen offsets purely to keep the graph acyclic,
    which silently detaches them if the panel ever moves. A test harness must never
    dictate the shape of the thing it tests, so the cycle is handled here instead.

    Identity is `str(obj)` (lupa renders a table's address) because lupa hands back a
    FRESH wrapper object on every access: `is`, `id()` and `==` are all unusable, and
    `{table: ...}` would key on the wrapper rather than the table. The partially-built
    dict is registered BEFORE recursing, so a back-reference resolves to it and the
    Python result mirrors the Lua cycle rather than exploding.

    SECRET-DROPPING (ADR 0332 D4): a value carrying the `__secret__` marker field (the
    plain — not metatable — field `MOCK.SECRET_VALUE` is created with) is DROPPED from
    the output dict entirely, exactly as the real client's SavedVariables serializer
    renders a stored secret: the key goes missing, never `nil`/`None`. Checked by plain
    table indexing (no Lua call needed — `__secret__` is an ordinary field, not behind
    the sentinel's metatable), so this works regardless of whether the booted client
    profile even defines `issecretvalue` at all."""
    if lua_type(obj) != "table":
        return obj
    if _seen is None:
        _seen = {}
    key = str(obj)
    if key in _seen:
        return _seen[key]
    out: dict = {}
    _seen[key] = out
    for k, v in obj.items():
        if lua_type(v) == "table" and v["__secret__"]:
            continue
        out[k] = _to_py(v, _seen)
    return out


_UNSET = object()   # sentinel: "kwarg not supplied" (distinct from an explicit None/nil)


class Addon:
    """A booted Ironledger_Capture instance over a mock WoW client. Set state with the
    `mock_*` helpers, `fire()` events, and read `db()`."""

    # ADR 0374: the seven client globals the tooltip walk's checks read, defined on every
    # Forever boot (enUS values).
    FOREVER_CLIENT_STRINGS = {
        "RETRIEVING_ITEM_INFO": "Retrieving item information",
        "ITEM_SPELL_TRIGGER_ONUSE": "Use:",
        "ITEM_SPELL_TRIGGER_ONEQUIP": "Equip:",
        "ITEM_SPELL_TRIGGER_ONPROC": "Chance on hit:",
        "TRANSMOGRIFY_TOOLTIP_APPEARANCE_UNKNOWN": "You haven't collected this appearance",
        "TRANSMOGRIFY_TOOLTIP_APPEARANCE_KNOWN": "You've collected this appearance",
        "TRANSMOGRIFY_TOOLTIP_ITEM_UNKNOWN_APPEARANCE_KNOWN":
            "You've collected this appearance, but not from this item",
    }

    def __init__(self, client: str = DEFAULT_CLIENT,
                 addon_path: Path | list[Path] | None = None,
                 saved_vars: dict | None = None, cvars: dict | None = None,
                 item_list: "list[int] | None" = None,
                 item_list_receipt: "str | None" = "current",
                 absent_api: tuple = (), absent_events: tuple = (),
                 restricted_events: tuple = (), present_api: tuple = (),
                 capture_walk: bool = False, start_walk: bool = False,
                 known_events: tuple = (), capture_walk_only: bool = False,
                 defer_addon_loaded: bool = False,
                 currency_catalog: dict[str, "list[int] | str"] | None = None,
                 loadouts: bool = False, loadouts_only: bool = False,
                 probekit_only: bool = False,
                 pre_lua: str | None = None,
                 profession_route: bool = False, route_data: str | None = None):
        """`pre_lua` (ADR 0613 harness addition): Lua source executed in the fresh runtime
        right before the addon files run (after the client profile is applied), for
        stand-ins the real client has loaded before any addon file runs (`Mixin`,
        `CreateFromMixins`, the Blizzard frame templates and `AuctionHouseFrame`). Defaults
        to `None`, so every earlier caller is byte-for-byte unaffected.

        `profession_route` / `route_data` (ADR 0639 H1/H2 harness additions): boot, in ONE
        runtime, Ironledger_Capture's toc files, the Ironledger_Market foundation and Ironledger_Professions's
        toc files (`RouteData.lua` skipped as generated), each addon's files called with its own
        addon-name varargs and its own addon table. `route_data` is the generated `RouteData.lua`
        text, executed before any addon file (the real toc order); see also `load_route_data`.
        Both default off, so every other boot is byte-for-byte unaffected.

        `probekit_only` (ADR 0710 harness addition): boot ONLY Ironledger_ProbeKit's toc files, called with
        the addon name "Ironledger_ProbeKit" and their own shared addon table (the `Ironledger_Loadouts` pattern), so
        `ADDON_LOADED("Ironledger_ProbeKit")` is what fires. Defaults off: every other boot is unaffected.

        `loadouts` / `loadouts_only` (ADR 0417 harness addition): boot the Ironledger_Loadouts toc files
        beside Ironledger_Capture's (`loadouts`) or alone (`loadouts_only`), mirroring
        `capture_walk` / `capture_walk_only`. Both default False.

        `item_list` / `item_list_receipt` (ADR 0412 harness addition, replacing the retired
        `item_catalog=`): the finished Item list walk the item tooltip walk reads. `item_list` is a
        list of item ids staged as `Ironledger_WalkDB.walks.item_list = {build = <running
        "<version>.<build>">, shape = 1, count = n, data = {[id] = {classId = 0, subClassId = 0,
        equipLoc = "", icon = 1}}}` (merged into `saved_vars`, which still wins on a clash), and
        `item_list_receipt` names the receipt staged beside it: `"current"` (default) the
        receipt on the running build at the item_list kind's shape, `"old_build"` the same
        receipt for build `1.60.1.60000`, `"old_shape"` the running build at shape 0, `None`
        no receipt at all (a half-done walk). `item_list=None` stages nothing.

        `currency_catalog` (ADR 0396 harness addition): the mechanism
        for the global `Ironledger_CaptureCurrencyCatalog = { ["<version>"] = "<csv>" }`, staged
        before the addon chunk runs (list -> comma-joined verbatim, str -> verbatim, `{}` ->
        an empty table, `None` -> the global left entirely undefined).

        `capture_walk_only` (ADR 0382 D2): boot ONLY Ironledger_Walk's toc files, with no
        Ironledger_Capture at all (Ironledger_Walk no longer depends on it). `defer_addon_loaded`
        (ADR 0382): skip the automatic ADDON_LOADED(s) after the files run and `saved_vars`
        staging; the spec delivers them itself with :meth:`fire_addon_loaded`, so a foreign
        addon's ADDON_LOADED can arrive first (issue #72). `start_walk=True` (ADR 0382 D2)
        implies the Ironledger_Capture + Ironledger_Walk pair when no other boot is named: the item
        walk belongs to Ironledger_Walk now.

        `known_events` (ADR 0358 harness addition): event names REMOVED from the profile's
        own `unknown_events` for this boot, so a test can model a hypothetical client that
        knows an event the profile measures unknown (e.g. one that knows BOTH spell-learn
        events). Mirror of `absent_events`; default nothing.

        `capture_walk` (ADR 0377): when True and no explicit `addon_path` is given, boot
        Ironledger_Capture's toc files THEN Ironledger_Walk's toc files into the one runtime
        (`HostSteps.lua` skipped: it is generated). `start_walk` (ADR
        0377): when True, `login()` also calls `start_walk()` right after PLAYER_LOGIN, so a
        walk spec keeps its login-then-flush shape while the walk is started the way the
        engine now requires (explicitly). Both default False: every existing caller is
        unaffected.

        `present_api` (ADR 0352 H5): extra API names (dotted or bare) added to the profile's
        own `api` list, so the existence pass leaves them in place (mirror of `absent_api`;
        e.g. `C_Item.GetItemSpell` on an Era boot to stage both resolver arms). Default nothing.

        `absent_api` / `absent_events` (ADR 0353 harness addition): extra API names
        (dotted or bare; a dotted name whose namespace is already absent is a no-op) nilled
        AFTER the profile's own api pass and BEFORE the addon chunk runs, and extra event
        names the client refuses (appended to the profile's `unknown_events`); `restricted_events`
        likewise appends to the profile's `restricted_events` (accepted-but-blocked). Both default
        to nothing, so every earlier caller is byte-for-byte unaffected.

        `client` (ADR 0321 D6, replacing the retired `c_timer=` flag): the NAMED
        client profile (`tests/client_profiles/<client>.json`, loaded via
        `load_client_profile`) this boot models. Applied AFTER `_PRELUDE` and BEFORE
        the addon chunk executes: `WOW_PROJECT_ID`, the `GetBuildInfo()` tuple,
        `GetMaxPlayerLevel()`, and `UnitFactionGroup` all read the profile's values, and
        every togglable namespace/function ABSENT from the profile's `api` list is
        nilled (`C_Timer`, `C_EditMode`, `C_Container`, … — see `MOCK_APPLY_API_PROFILE`
        in `_PRELUDE`). Defaults to the suite's client, `forever` (ADR 0424 D1), and
        `GetRealmName()` to the suite's realm; a spec about another client names it.
        `c_timer=False` no longer exists; model that client build with
        `client="classic_era_no_timer"` instead (`TypeError` on the retired kwarg is
        the point — a removed switch must not silently no-op).

        `addon_path` (ADR 0291): boot a DIFFERENT addon `.lua` file into the SAME
        generic mock WoW client (`_PRELUDE`) instead of Ironledger_Capture. Defaults to
        `None`, which resolves to `_ADDON` (Ironledger_Capture) — every pre-0291 caller
        passes no `addon_path` and is byte-for-byte unaffected. The mock client itself
        (`CreateFrame`/`FIRE`/`IS_REGISTERED`, `C_Timer`, `GetMoney`, `GetRealmName`,
        `UnitFactionGroup`, …) is generic across addons, not Ironledger_Capture-specific,
        so a second addon boots into a FRESH `LuaRuntime` (each `Addon()` already gets
        its own) with the same mock surface plus whatever feature-specific mock a spec
        injects afterward (see `tests/auctionflipper_mock.py`).

        `addon_path` MAY ALSO be a `list[Path]` (ADR 0323 harness addition 1): each file
        is executed IN ORDER into the SAME Lua runtime, mirroring a toc's file list —
        e.g. `addon_path=[Ironledger_Market.lua, Features/AuctionFlipper.lua]` boots the
        foundation first (so its globals exist) then the feature module that reads them
        at file-load time. A bare `Path` (every pre-0323 caller) stays a single-file
        boot, byte-identical to before.

        `saved_vars` (ADR 0319, harness addition 3; order corrected for issue #72): a
        `{globalName: value}` dict staged as Lua globals AFTER the addon chunk(s) have
        EXECUTED and BEFORE `ADDON_LOADED` fires — modelling the real client's load order,
        where an addon's files run first (any `if not X then X = {} end` init guard sees
        X as nil, exactly as on a cold client with no saved file), and only THEN does the
        client assign the addon's SavedVariables globals from disk, immediately before
        `ADDON_LOADED`. (An earlier version of this harness staged `saved_vars` BEFORE the
        chunk — the reverse of the real order — which let a production bug that reads
        SavedVariables at file-load time go completely unseen by every spec.) Defaults to
        `None` (nothing staged). Converted py->Lua via `_py_to_lua` (a `None` field is
        dropped, i.e. stored as absent — models a genuinely missing key, not an explicit
        nil).

        `cvars` (ADR 0319 D15, harness addition 5): a `{cvarName: stringValue}` dict
        staged via `MOCK_SET_CVAR` AFTER `_PRELUDE` and BEFORE the addon chunk executes
        — modelling the real client, where every CVar is already resolved before any
        addon's file runs. Defaults to `None` (nothing staged, so `GetCVar` reads nil for
        anything not set), so every pre-0319 caller is byte-for-byte unaffected.
        """
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(_PRELUDE)
        profile = load_client_profile(client)
        g = self.lua.globals()
        g.MOCK_SET_REALM(DEFAULT_REALM)
        build = profile["build"]
        g.MOCK_SET_BUILD_INFO(build.get("version"), build.get("build"),
                              build.get("date"), build.get("toc"))
        g.MOCK_SET_MAX_LEVEL(profile["max_level"])
        g.MOCK_SET_FACTION(profile["faction"])
        # ADR 0383 R4: on a client with a secret-value system (Forever) `UnitHealth` answers the
        # secret sentinel at every read (measured); on Era it answers a number.
        g.MOCK.healthDefaultSecret = "issecretvalue" in profile["api"]
        # WOW_PROJECT_ID is a bare global (not behind a MOCK_* setter — mirrors how the
        # real client publishes it), set BEFORE the api-existence pass below so a profile
        # that omits "WOW_PROJECT_ID" from `api` correctly nils it right back out.
        g.WOW_PROJECT_ID = profile["project_id"]
        api_set = self.lua.table_from({name: True for name in
                                         list(profile["api"]) + list(present_api)})
        g.MOCK_APPLY_API_PROFILE(api_set)
        # ADR 0375: a client whose profile carries `Constants.LegacyConsts` publishes it
        # populated (measured on Forever: the table is always there with the five ids), so a
        # booted Forever client models the real one; `set_legacy_constants` overrides it.
        if "Constants.LegacyConsts" in list(profile["api"]) + list(present_api):
            g.MOCK_SET_LEGACY_CONSTANTS(self.lua.table_from(dict(self._LEGACY_DEFAULT_IDS)))
        # ADR 0333 D6: the modern container-numbering surface, staged right after the
        # API-existence pass (Enum.BagIndex is a REAL client-wide namespace, not one of
        # the togglable API names above — every profile gets it, only its entries vary).
        g.MOCK_SET_BAG_INDEX_ENUM(self.lua.table_from(profile["enum_bag_index"]))
        g.MOCK_SET_NUM_EQUIPPED_BAG_SLOTS(profile["num_total_equipped_bag_slots"])
        # ADR 0331 D5: stage the profile's restricted/unknown event sets AFTER the
        # API-existence pass (mirrors every other profile-driven MOCK_SET_* call above).
        g.MOCK_SET_RESTRICTED_EVENTS(self.lua.table_from(
            list(profile["restricted_events"]) + list(restricted_events)))
        g.MOCK_SET_UNKNOWN_EVENTS(self.lua.table_from(
            [e for e in profile["unknown_events"] if e not in set(known_events)]
            + list(absent_events)))
        # ADR 0334 harness additions 2/3: the Edit Mode preset-name roster and
        # Enum.EditModeSystem, staged the SAME way as Enum.BagIndex above — a real
        # client-wide namespace/manager, only its entries/roster vary per profile.
        g.MOCK_SET_EDITMODE_PRESETS(self.lua.table_from(profile["edit_mode_presets"]))
        g.MOCK_SET_EDITMODE_SYSTEM_ENUM(self.lua.table_from(profile["enum_edit_mode_system"]))
        # After every MOCK_SET_* stage above (they read tables this pass would nil).
        if profile.get("absent_all_but_api"):
            # ADR 0353 D6: a profile that nils EVERY harness-defined global except its own
            # `api` list (the identity essentials) -- the "client that exposes nothing" boot.
            for name in Addon.api_universe():
                if name not in api_set:
                    g.MOCK_DROP_API(name)
        for name in absent_api:
            g.MOCK_DROP_API(name)
        if client.startswith("forever"):
            for _name, _value in Addon.FOREVER_CLIENT_STRINGS.items():
                g.MOCK_SET_CLIENT_STRING(_name, _value)
        if cvars:
            for name, value in cvars.items():
                self.lua.globals().MOCK_SET_CVAR(name, value)
        if item_list is not None:
            saved_vars = self._with_item_list(saved_vars, build, item_list, item_list_receipt)
        if currency_catalog is not None:
            entries = []
            for version, ids in currency_catalog.items():
                csv = ids if isinstance(ids, str) else ",".join(str(i) for i in ids)
                entries.append('["%s"] = "%s"' % (version, csv))
            self.lua.execute(
                "Ironledger_CaptureCurrencyCatalog = {%s}" % ", ".join(entries)
            )
        # ADR 0336 D10 harness addition: Journalator is a third-party addon whose presence the
        # quest ledger gates on. Default: loaded on the Era profiles (where the operator runs
        # it), not on the Forever client (measured absent). Staged BEFORE the addon chunk
        # runs; `set_journalator_loaded()` flips it afterwards for a load-order spec.
        self.set_journalator_loaded(client.startswith("classic_era"))
        self._start_walk_on_login = start_walk
        self._profession_route = profession_route
        if route_data is not None:
            self.load_route_data(route_data)
        if addon_path is not None:
            self._addon_path = addon_path
        elif profession_route:
            self._addon_path = (_toc_addon_files()
                                + (capture_walk_files_from_toc() if capture_walk else [])
                                + [market_scanner_foundation_file()]
                                + profession_route_files_from_toc())
        elif probekit_only:
            self._addon_path = probekit_files_from_toc()
        elif loadouts_only:
            self._addon_path = loadouts_files_from_toc()
        elif loadouts:
            self._addon_path = (_toc_addon_files() + loadouts_files_from_toc()
                                + (capture_walk_files_from_toc() if (capture_walk or start_walk) else []))
        elif capture_walk_only:
            self._addon_path = capture_walk_files_from_toc()
        elif capture_walk or start_walk:
            self._addon_path = _toc_addon_files() + capture_walk_files_from_toc()
        else:
            self._addon_path = _toc_addon_files()
        if pre_lua:
            self.lua.execute(pre_lua)
        self._exec_addon_files()
        self.g = self.lua.globals()
        # ADR fix for issue #72 (harness fidelity): the REAL client assigns an addon's
        # SavedVariables only AFTER its files have executed, then fires `ADDON_LOADED` --
        # so `saved_vars` is staged here, AFTER `_exec_addon_files()`, not before it.
        # Staging it earlier (the pre-fix order) let a production bug that reads
        # SavedVariables at file-load time go completely unseen by every spec.
        if saved_vars:
            for name, value in saved_vars.items():
                self.lua.globals()[name] = self._py_to_lua(value)
        if not defer_addon_loaded:
            self._fire_addon_loaded()

    # ADR 0412 harness addition: the finished Item list walk the tooltip walk reads ---------
    ITEM_LIST_SHAPE = 1          # the item_list kind's shape (a receipt at another reads old)
    ITEM_LIST_OLD_BUILD = "1.60.1.60000"

    @staticmethod
    def _item_list_record(running_build: str, ids, shape: int = 1) -> dict:
        data = {i: {"classId": 0, "subClassId": 0, "equipLoc": "", "icon": 1} for i in ids}
        return {"build": running_build, "shape": shape, "count": len(data), "data": data}

    @staticmethod
    def _item_list_receipt_record(build_key: str, shape: int, n: int) -> dict:
        return {"build": build_key, "shape": shape, "total": n, "stored": n,
                "finishedAt": 1000, "seconds": 9}

    @classmethod
    def _with_item_list(cls, saved_vars, profile_build: dict, ids, receipt) -> dict:
        """`saved_vars` plus `Ironledger_WalkDB.walks.item_list` (and its receipt) for `ids`, merged
        beneath the caller's own `Ironledger_WalkDB` entries (theirs win on a clash)."""
        running = "%s.%s" % (profile_build.get("version"), profile_build.get("build"))
        ids = list(ids)
        walks = {"item_list": cls._item_list_record(running, ids, cls.ITEM_LIST_SHAPE)}
        receipts = {}
        if receipt == "current":
            receipts["item_list"] = cls._item_list_receipt_record(
                running, cls.ITEM_LIST_SHAPE, len(ids))
        elif receipt == "old_build":
            receipts["item_list"] = cls._item_list_receipt_record(
                cls.ITEM_LIST_OLD_BUILD, cls.ITEM_LIST_SHAPE, len(ids))
        elif receipt == "old_shape":
            receipts["item_list"] = cls._item_list_receipt_record(running, 0, len(ids))
        elif receipt is not None:
            raise ValueError("item_list_receipt must be 'current', 'old_build', 'old_shape' or None")
        merged = dict(saved_vars or {})
        db = dict(merged.get("Ironledger_WalkDB") or {})
        db["walks"] = {**walks, **(db.get("walks") or {})}
        db["receipts"] = {**receipts, **(db.get("receipts") or {})}
        merged["Ironledger_WalkDB"] = db
        return merged

    # ADR 0639 harness additions ---------------------------------------------------------
    def load_route_data(self, text: str) -> None:
        """Execute generated `RouteData.lua` text (H2), defining the global
        `Ironledger_ProfessionsData`. Call before Ironledger_Professions reads it: pass `route_data=` to the
        boot for a read at file-load or login time; calling this later serves a read at compute
        time. The global survives `reload()`, like data a client re-reads from disk unchanged."""
        run = self.lua.eval(
            "function(src) local f = assert((loadstring or load)(src, '=RouteData')) "
            "return f('Ironledger_Professions', {}) end")
        run(text)

    def set_known_spells(self, ids) -> None:
        """The spells `C_SpellBook.IsSpellKnown` answers true for (H3); every other spell is
        false. Replaces the staged set; no event fires."""
        self.g.MOCK_SET_KNOWN_SPELLS(self.lua.table_from(list(ids)))

    def spell_known_calls(self) -> list[dict]:
        """Every `C_SpellBook.IsSpellKnown(spell, bank)` call so far, as `{spell, bank}`."""
        raw = _to_py(self.g.MOCK_SPELL_KNOWN_CALLS())
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def item_count_calls(self) -> list[dict]:
        """Every `C_Item.GetItemCount(item, includeBank)` call so far, as `{item, includeBank}`
        (an omitted `includeBank` is absent from the dict)."""
        raw = _to_py(self.g.MOCK_ITEM_COUNT_CALLS())
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def _addon_files(self) -> list[Path]:
        """`self._addon_path` normalized to a list (ADR 0323 harness addition 1): a bare
        `Path` (every pre-0323 caller) becomes a single-element list, executed exactly as
        before -- byte-identical. A `list`/`tuple` of paths is executed IN ORDER into the
        SAME Lua runtime, modelling a toc's file list (e.g. the Ironledger_Market foundation
        must install its globals before a `Features/*.lua` module that reads them at
        file-load time runs)."""
        p = self._addon_path
        return list(p) if isinstance(p, (list, tuple)) else [p]

    def _exec_addon_files(self) -> None:
        """Run every addon file, in order, as a chunk CALLED with the client's varargs
        `("Ironledger_Capture", ns)` (ADR 0336 D10), one shared `ns` table per boot (a fresh one
        per `reload()`, like the real client's per-load addon table). A file that never reads
        its varargs (every pre-0336 file) behaves exactly as under `execute`."""
        run = self.lua.eval(
            "function(src, ns) local f = assert((loadstring or load)(src, '=addon')) "
            "return f('Ironledger_Capture', ns) end")
        run_lo = self.lua.eval(
            "function(src, ns) local f = assert((loadstring or load)(src, '=addon')) "
            "return f('Ironledger_Loadouts', ns) end")
        self._ns = self.lua.table()
        self._ns_loadouts = self.lua.table()   # ADR 0417: Ironledger_Loadouts gets its own addon table
        # ADR 0639 H1: a profession_route boot gives Ironledger_Market and Ironledger_Professions their own
        # addon name and table too; every other boot keeps one shared Ironledger_Capture identity.
        separate = {}
        if getattr(self, "_profession_route", False):
            for d, nm in ((_MARKETSCANNER_DIR, "Ironledger_Market"),
                          (_PROFESSIONROUTE_DIR, "Ironledger_Professions")):
                separate[d] = (nm, self.lua.table())
        self._ns_probekit = self.lua.table()   # ADR 0710: Ironledger_ProbeKit gets its own addon table
        run_named = self.lua.eval(
            "function(src, name, ns) local f = assert((loadstring or load)(src, '=addon')) "
            "return f(name, ns) end")
        # ADR 0381: a /reload rebuilds the Lua state, so the LibStub registry (and the
        # library's session request set) starts empty; the vendored LibStub re-creates it.
        self.lua.globals()["LibStub"] = None
        # the real client's `strmatch` alias (the vendored LibStub calls it); defined here, not
        # in _PRELUDE, so `api_universe()` and the all-absent profiles never see it
        self.lua.execute("if strmatch == nil then strmatch = string.match end")
        # ADR 0710: the client's `date` (a global the Ironledger_ProbeKit rows' wall stamp reads), defined
        # here, not in _PRELUDE, so `api_universe()` and the all-absent profiles never see it.
        # Like the client's it formats the time it is given (Ironledger_Chat stamps each card's
        # arrival with one), else now: the mock clock, `time()`.
        self.lua.execute(
            "if date == nil then date = function(f, t) return os.date(f, t or time()) end end")
        for p in self._addon_files():
            owner = next((separate[d] for d in separate if d in p.parents), None)
            if owner is not None:
                run_named(p.read_text(), owner[0], owner[1])
            elif _LOADOUTS_DIR in p.parents:
                run_lo(p.read_text(), self._ns_loadouts)
            elif _PROBEKIT_DIR in p.parents:
                run_named(p.read_text(), "Ironledger_ProbeKit", self._ns_probekit)
            else:
                run(p.read_text(), self._ns)

    # ADR 0381 harness additions -------------------------------------------------
    def lib(self, major: str = "LibCaptureTooltip-1.0"):
        """`LibStub(major, true)` from the live runtime: the library table, or None."""
        ls = self.lua.globals()["LibStub"]
        if ls is None:
            return None
        # LibStub(major, silent) answers (library, minor); the parentheses keep only the first.
        return self.lua.eval("function(m) return (LibStub(m, true)) end")(major)

    def lib_minor(self, major: str = "LibCaptureTooltip-1.0"):
        """The registered minor of `major`, or None."""
        ls = self.lua.globals()["LibStub"]
        if ls is None:
            return None
        return self.lua.eval(
            "function(m) return LibStub.minors and LibStub.minors[m] end")(major)

    def load_extra_lua(self, source: str, name: str = "=extra") -> None:
        """Execute a Lua chunk in the live runtime with a throwaway ns (a third addon
        embedding another copy of a library)."""
        run = self.lua.eval(
            "function(src, name, ns) local f = assert((loadstring or load)(src, name)) "
            "return f('Extra', ns) end")
        run(source, name, self.lua.table())

    def _addon_folder_name(self) -> str:
        """This boot's real client addon identity (fix for issue #72): the first addon
        file's parent directory name -- "Ironledger_Capture", "Ironledger_Chat",
        "Ironledger_Market" -- exactly the name a real client fires `ADDON_LOADED` with, and
        the name its own `.toc` lives under (`<name>/<name>.toc`)."""
        return self._addon_dir().name

    def _addon_dir(self) -> Path:
        """The directory of the toc that owns this boot's first file (ADR 0381): with a toc
        listing `Libs\\...` first, the first file's parent is `LibStub`, not the addon. Walk up
        (unresolved, through the symlink) to the nearest ancestor holding `<name>/<name>.toc`;
        a file with no such ancestor keeps the old answer, its own parent."""
        first = self._addon_files()[0]
        for anc in first.parents:
            if (anc / f"{anc.name}.toc").is_file():
                return anc
        return first.parent

    def _addon_dirs(self) -> list[Path]:
        """Every addon directory this boot's files belong to, in first-appearance order (ADR
        0382: a combined Ironledger_Capture + Ironledger_Walk boot owns two tocs). A file's owner is
        its nearest ancestor holding `<name>/<name>.toc` (the unresolved path, so an embedded
        `Libs` symlink belongs to the addon that lists it)."""
        out: list[Path] = []
        for i, f in enumerate(self._addon_files()):
            owner = None
            for anc in f.parents:
                if (anc / f"{anc.name}.toc").is_file():
                    owner = anc
                    break
            if owner is None and i == 0:
                owner = f.parent   # a lone file with no toc keeps its own folder's identity
            if owner is not None and owner not in out:
                out.append(owner)
        return out

    def _toc_saved_variable_names(self) -> list[str]:
        """The SavedVariables global names the `.toc` of EVERY addon in this boot declares (`##
        SavedVariables:` and `## SavedVariablesPerCharacter:`, comma-separated per the toc
        format) -- used by `reload()` (fix for issue #72) to nil them out while the addon's
        files re-execute, then restore them just before `ADDON_LOADED`, the same order
        `__init__` models on first boot. A combined boot preserves both `Ironledger_CaptureDB`
        and `Ironledger_WalkDB` (ADR 0382)."""
        names: list[str] = []
        for d in self._addon_dirs():
            toc = d / f"{d.name}.toc"
            for line in (toc.read_text().splitlines() if toc.is_file() else []):
                line = line.strip()
                for prefix in ("## SavedVariables:", "## SavedVariablesPerCharacter:"):
                    if line.startswith(prefix):
                        names.extend(n.strip() for n in line[len(prefix):].split(",")
                                     if n.strip() and n.strip() not in names)
        return names

    def _fire_addon_loaded(self) -> None:
        """Fire `ADDON_LOADED` with each of this boot's own addon folder names, in load order
        -- the real client's signal (fix for issue #72) that the addon's SavedVariables now
        hold their final, file-backed value. Dispatched through `FIRE`, so only a frame that
        actually registered for the event reacts. A combined boot fires one per addon (ADR
        0382 D2: Ironledger_Walk no longer rides on Ironledger_Capture's event)."""
        for d in self._addon_dirs():
            self.g.FIRE("ADDON_LOADED", d.name)

    def fire_addon_loaded(self, name: str) -> None:
        """Deliver `ADDON_LOADED(name)` by hand (pair with `defer_addon_loaded=True`).
        ADR 0417: `Blizzard_MacroUI` (load-on-demand) creates `MacroFrame` first, as the client
        does before it fires the event."""
        if name == "Blizzard_MacroUI":
            self.g.MOCK_MATERIALIZE_MACRO_FRAME()
        self.g.FIRE("ADDON_LOADED", name)

    # ADR 0353 harness additions ---------------------------------------------
    @staticmethod
    def api_universe() -> list[str]:
        """Every function/table GLOBAL the mock client defines (a fresh `_PRELUDE` boot,
        minus the Lua standard library and the harness's own control surface), sorted --
        the snapshot the `all_absent` profile nils everything outside its essentials from."""
        stock = LuaRuntime()
        stdlib = {k for k in stock.globals().keys()}
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(_PRELUDE)
        out = []
        for k in lua.globals().keys():
            if not isinstance(k, str) or k in stdlib or k.startswith("_"):
                continue
            if k.startswith(("MOCK", "FIRE", "IS_REGISTERED")) or k == "SlashCmdList":
                continue
            kind = lua_type(lua.globals()[k])
            if kind == "function" and k.upper() == k:
                continue   # harness control helper (ACTIVE_TICKER_COUNT, ...), not client API
            if kind in ("function", "table"):
                out.append(k)
        return sorted(out)

    def deliver(self, event: str, *args) -> None:
        """Dispatch `event` to every frame's OnEvent handler REGARDLESS of registration --
        for a client that refused every registration (the `all_absent` boot), where `fire()`
        would reach nothing, but a capture path (e.g. `entry()`) still has to run once."""
        for i in range(1, len(self.g._MOCK_FRAMES) + 1):
            f = self.g._MOCK_FRAMES[i]
            if f._onevent:
                f._onevent(f, event, *args)

    def unavailable(self, realm: str | None = None, name: str | None = None):
        """The character entry's `["unavailable"]` report as `{facet: [names]}` (arrays
        flattened to lists in key order), or `None` when the entry has no such key."""
        raw = self.char(realm or DEFAULT_REALM, name or "Bob").get("unavailable")
        if not isinstance(raw, dict):
            return None
        return {k: ([v[i] for i in sorted(v)] if isinstance(v, dict) else v)
                for k, v in raw.items()}

    @staticmethod
    def _serialize_saved_variable(global_name: str, table: dict) -> str:
        """`table` serialized the way the client writes one SavedVariables global (one entry
        per line, an empty table as `{` / `}`), so REAL addon output can be written to a file
        and fed to `parse_file` / `parse_root` / the ingest modules."""
        def esc(v: str) -> str:
            return (v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
                    .replace("\r", "\\r"))

        def scalar(v) -> str:
            if isinstance(v, bool):
                return "true" if v else "false"
            if isinstance(v, str):
                return '"%s"' % esc(v)
            if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
                return str(int(v))
            return repr(v)

        def emit(tbl: dict, indent: int, out: list) -> None:
            pad = "    " * indent
            for k, v in tbl.items():
                key = '["%s"]' % esc(k) if isinstance(k, str) else "[%d]" % int(k)
                if isinstance(v, dict):
                    out.append(f"{pad}{key} = {{")
                    emit(v, indent + 1, out)
                    out.append(f"{pad}}},")
                else:
                    out.append(f"{pad}{key} = {scalar(v)},")

        out = [f"{global_name} = {{"]
        emit(table, 1, out)
        out.append("}")
        return "\n".join(out) + "\n"

    def saved_variables_text(self) -> str:
        """The booted `Ironledger_CaptureDB` serialized the way the client writes SavedVariables."""
        return self._serialize_saved_variable("Ironledger_CaptureDB", self.db())

    def capturewalk_saved_variables_text(self) -> str:
        """The booted `Ironledger_WalkDB` serialized the same way (ADR 0382: ingest reads
        `Ironledger_Walk.lua`)."""
        return self._serialize_saved_variable("Ironledger_WalkDB", self.capturewalk_db() or {})

    def saved_vars(self) -> dict:
        """Every SavedVariables global this boot holds, as a `saved_vars=` dict for the NEXT
        boot (a new session on the same account): `Ironledger_CaptureDB` and/or `Ironledger_WalkDB`,
        whichever exist."""
        out = {}
        if lua_type(self.g.Ironledger_CaptureDB) == "table":
            out["Ironledger_CaptureDB"] = self.db()
        cw = self.capturewalk_db()
        if cw is not None:
            out["Ironledger_WalkDB"] = cw
        lo = self.loadouts_db()
        if lo is not None:
            out["Ironledger_LoadoutsDB"] = lo
        pk = self.probekit_db()
        if pk is not None:
            out["Ironledger_ProbeKitDB"] = pk
        return out

    # state setters ---------------------------------------------------------
    def set_time(self, t: int) -> None:
        self.g.MOCK_SET_TIME(t)

    # client-profile setters (ADR 0321 D6) -----------------------------------
    def set_faction(self, faction: str) -> None:
        """`UnitFactionGroup("player")` from here on — literal passthrough (no
        validation), so an unusual value (e.g. "Scourge") is stored verbatim."""
        self.g.MOCK_SET_FACTION(faction)

    def set_build_info(self, version, build, date, toc) -> None:
        """`GetBuildInfo()`'s 4-tuple from here on. Literal passthrough per field (pass
        `None` for a field to model a short/partial return — see `MOCK_SET_BUILD_INFO`
        in `_PRELUDE`)."""
        self.g.MOCK_SET_BUILD_INFO(version, build, date, toc)

    # addon-interface check (ADR 0347) ---------------------------------------
    def set_addon_interface_version(self, value) -> None:
        """Stage what `C_AddOns.GetAddOnInterfaceVersion("Ironledger_Capture")` answers from
        here on. Literal passthrough (int, str, or ``None`` = answers nil). Until this is
        called the mock FOLLOWS the staged build toc (a matching, warning-free client)."""
        self.g.MOCK_SET_ADDON_INTERFACE_VERSION(value)

    def remove_addon_interface_api(self, level: str) -> None:
        """``"function"``: nil `C_AddOns.GetAddOnInterfaceVersion`; ``"namespace"``: nil the
        global `C_AddOns` itself."""
        if level == "function":
            self.g.C_AddOns.GetAddOnInterfaceVersion = None
        elif level == "namespace":
            self.g.C_AddOns = None
        else:
            raise ValueError(f"unknown level {level!r} (expected function/namespace)")

    # installed-addon queries (ADR 0427) -------------------------------------
    def set_installed_addon(self, name: str, version: str | None = None, **metadata) -> None:
        """Stage `name` as an installed addon: `C_AddOns.DoesAddOnExist(name)` answers true
        and `C_AddOns.GetAddOnMetadata(name, "Version")` answers `version` (``None`` = the
        addon is installed but its toc states no Version; ``""`` answers the empty string).
        Other toc fields come from `metadata`. An unstaged name stays not installed."""
        fields = dict(metadata)
        if version is not None:
            fields["Version"] = version
        self.g.MOCK_SET_ADDON(name, self.lua.table_from(fields))

    def remove_addon_metadata_api(self, level: str) -> None:
        """``"DoesAddOnExist"`` / ``"GetAddOnMetadata"``: nil that one `C_AddOns` function;
        ``"namespace"``: nil the global `C_AddOns` itself (a client lacking the calls)."""
        if level in ("DoesAddOnExist", "GetAddOnMetadata"):
            self.g.C_AddOns[level] = None
        elif level == "namespace":
            self.g.C_AddOns = None
        else:
            raise ValueError(f"unknown level {level!r}")

    def addon_calls(self) -> list[tuple]:
        """Every `C_AddOns.DoesAddOnExist` / `GetAddOnMetadata` call so far, in call order:
        ``("DoesAddOnExist", name)`` or ``("GetAddOnMetadata", name, field)``."""
        raw = _to_py(self.g.MOCK.addOnCalls)
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            c = raw[k]
            out.append((c["fn"], c["name"]) if c["fn"] == "DoesAddOnExist"
                       else (c["fn"], c["name"], c["field"]))
        return out

    def addon_metadata_calls(self) -> list[tuple[str, str]]:
        """Just the `(name, field)` of each `GetAddOnMetadata` call, in call order."""
        return [(c[1], c[2]) for c in self.addon_calls() if c[0] == "GetAddOnMetadata"]

    def addon_interface_version_calls(self) -> list[str]:
        """Every addon name passed to `C_AddOns.GetAddOnInterfaceVersion` so far."""
        raw = _to_py(self.g.MOCK.addOnInterfaceCalls)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # sound / taskbar-flash spy readers (ADR 0319, harness addition 1) ------
    def play_sound_file_calls(self) -> list[dict]:
        """Every `PlaySoundFile(path, channel)` call so far, as `{path, channel}` dicts
        in call order."""
        raw = _to_py(self.g.MOCK.playSoundFileCalls)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def flash_client_icon_count(self) -> int:
        return int(self.g.MOCK.flashClientIconCalls)

    # CVar read/write spy reader (ADR 0319 D15, harness addition 5) --------
    def set_cvar_calls(self) -> list[dict]:
        """Every `SetCVar(name, value)` call so far, as `{name, value}` dicts in call
        order — must stay empty for an addon that may read but never write the
        operator's client settings (ADR 0319 D15)."""
        raw = _to_py(self.g.MOCK.setCvarCalls)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # frame-creation-count reader (ADR 0319, harness addition 2) -----------
    def frame_count_by_name(self, name: str) -> int:
        """How many `CreateFrame(..., name, ...)` calls have happened so far for this
        exact `name` — proves a widget is created ONCE and reused, not re-created per
        call."""
        return int(self.g.MOCK_FRAME_COUNT_BY_NAME(name))

    # geometry/appearance readers (ADR 0319 D13, harness addition 4) --------
    def _resolve_frame(self, frame):
        """Accept EITHER a global frame name (resolved via `MOCK_FRAME_BY_NAME`, the
        existing named-frame lookup) OR an already-resolved Lua frame table (e.g. an
        unnamed FontString read off a parent frame's field, `panel['senderText']` — a
        `CreateFontString(nil, ...)` call never gets a `_G` entry at all) — every
        reader below takes either, so a spec can reach an unnamed FontString child
        exactly as easily as a named frame."""
        if isinstance(frame, str):
            return self.g.MOCK_FRAME_BY_NAME(frame)
        return frame

    def frame_has_anchor(self, frame) -> bool:
        """True once at least one `SetPoint` call was recorded on `frame` — a frame
        with zero anchors is never positioned on screen, however it's sized."""
        f = self._resolve_frame(frame)
        if lua_type(f) != "table":
            return False
        pts = f["_points"]
        return lua_type(pts) == "table" and len(_to_py(pts) or {}) > 0

    def frame_size(self, frame) -> tuple | None:
        """`(width, height)` as last recorded via `SetSize`/`SetWidth`/`SetHeight` —
        `None` if `frame` doesn't resolve to a real mock frame at all (distinct from a
        resolved frame whose size is still the unset `(0, 0)` default)."""
        f = self._resolve_frame(frame)
        if lua_type(f) != "table":
            return None
        return (f["_width"], f["_height"])

    def frame_has_font(self, frame) -> bool:
        """True once `SetFont` or `SetFontObject` was recorded on `frame` — an
        unfonted FontString renders nothing, whatever text it holds."""
        f = self._resolve_frame(frame)
        if lua_type(f) != "table":
            return False
        return f["_font"] is not False or f["_fontObject"] is not False

    def frame_word_wraps(self, frame) -> bool:
        """True if `frame` will wrap long text: an explicit `SetWordWrap(true)`, OR an
        explicit non-zero width (wrapping is meaningless without a bound to wrap
        against)."""
        f = self._resolve_frame(frame)
        if lua_type(f) != "table":
            return False
        if f["_wordWrap"] is True:
            return True
        return bool(f["_width"])

    def enter_instance(self, instance_id: int, name: str = "Wailing Caverns",
                       itype: str = "party", difficulty: str = "Normal") -> None:
        self.g.MOCK_ENTER(instance_id, name, itype, difficulty)

    def leave_instance(self) -> None:
        self.g.MOCK_LEAVE()

    def add_unit(self, unit: str, guid: str, name: str, cls: str, level: int,
                 race: str | None = None, surname: str | None = None,
                 realm: str | None = None, sex: int | None = None,
                 race_id: int | None = None, role: str | None = None) -> None:
        """`role` (ADR 0449 harness addition): trailing optional arg, the group-assigned role
        `UnitGroupRolesAssigned` answers (None -> the stub answers "NONE").
        `sex` (ADR 0369 harness addition 3): trailing optional arg, verbatim, None by
        default. `race` (ADR 0339 harness addition 3): trailing optional arg forwarded to
        `MOCK_ADD_UNIT` verbatim (nil/None by default), so every existing 5-arg call
        site is unaffected. `surname` / `realm` (ADR 0342 harness addition 1) likewise."""
        self.g.MOCK_ADD_UNIT(unit, guid, name, cls, level, race, surname, realm, sex, race_id,
                             role)

    def set_unit_role(self, unit: str, role) -> None:
        """Re-stage what `UnitGroupRolesAssigned(unit)` answers (ADR 0449 harness addition):
        "TANK" / "HEALER" / "DAMAGER" / "NONE", any junk value verbatim, None for the default
        "NONE", or "__error__" to make the accessor raise."""
        self.g.MOCK_SET_UNIT_ROLE(unit, role)

    def set_unit_race(self, unit: str, race, race_id=None) -> None:
        """Re-stage a unit's race token and race id in place (ADR 0449 harness addition):
        `UnitRace` answers them verbatim from here on (None -> nil), without re-adding the unit
        (which would count it into the group again)."""
        self.g.MOCK_SET_UNIT_RACE(unit, race, race_id)

    def set_unit_secret(self, unit: str, field: str, on: bool = True) -> None:
        """Make one return of a unit's roster read answer the secret sentinel (ADR 0449
        harness addition). `field` is "race" (UnitRace's token), "raceId" (its id) or "role"
        (UnitGroupRolesAssigned); each is independent. `on=False` clears it."""
        if field not in ("race", "raceId", "role"):
            raise ValueError(f"unknown secret field {field!r}")
        self.g.MOCK_SET_UNIT_SECRET(unit, field, on)

    def get_unit_name_calls(self) -> list[tuple[str, object]]:
        """Every `GetUnitName(unit, showRealm)` call so far as `(unit, showRealm)` in call
        order (ADR 0342 harness addition 4); Lua false reads back as Python False."""
        calls = self.g.MOCK.getUnitNameCalls
        return [(calls[i].unit, calls[i].showRealm) for i in range(1, len(calls) + 1)]

    def reset_unit_name_calls(self) -> None:
        self.lua.execute("MOCK.getUnitNameCalls = {}")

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

    def set_rested(self, rested: int | None = None, resting: bool = False,
                   reststate: int | None = None) -> None:
        """Set the player's rested-XP pool (`GetXPExhaustion()`), resting flag
        (`IsResting()`), and rest stateID (`GetRestState()` first return) for the next
        session sample (ADR 0133). Leave `rested` None to model "not rested" — the live
        API returns nil there, so the addon's nil→0 coercion below the cap is exercised.
        Mirrors `set_xp` — read on the same cadence as xp/xpmax."""
        self.g.MOCK_SET_RESTED(rested, resting, reststate)

    def set_buffs(self, buffs: list[dict]) -> None:
        """Set the player's buffs `C_UnitAuras.GetBuffDataByIndex("player", i)` answers, in order
        (ADR 0588's probe). Each dict is an AuraData (`spellId`, `name`, `applications`,
        `duration`, `expirationTime`, `points`: a list). The string ``"secret"`` as a value, as a
        `points` element, or as a whole buff answers the secret sentinel there."""
        S = self.g.MOCK.SECRET_VALUE

        def conv(v):
            if v == "secret":
                return S
            if isinstance(v, list):
                return self.lua.table_from([conv(x) for x in v])
            return v

        self.g.MOCK_SET_BUFFS(self.lua.table_from(
            [conv(b) if b == "secret" else self.lua.table_from({k: conv(v) for k, v in b.items()})
             for b in buffs]))

    def set_location(self, zone: str | None, sub: str | None = None,
                     x: float | None = None, y: float | None = None,
                     mapid: int | None = None) -> None:
        """Set the player's resting location (ADR 0097 / 0112) the addon's
        `currentLocation()` reads. Leave x/y/mapid nil to model an in-instance ding —
        zone/subzone readable, coords nil (gotcha 2)."""
        self.g.MOCK_SET_LOCATION(zone, sub, x, y, mapid)

    def set_money(self, copper: int) -> None:
        """Set the player's current `GetMoney()` copper (ADR 0080/0113). The trainer-spend
        bracket diffs this across TRAINER_SHOW/TRAINER_CLOSED — drop it between the two to
        model a purchase."""
        self.g.MOCK_SET_MONEY(copper)

    def set_spell(self, spell_id: int, name: str, rank: str | None = None) -> None:
        """Register a spell so the addon's resolver (legacy `GetSpellInfo(id)`) returns
        `(name, rank)` for it (ADR 0113). `rank` may be a rank string ("Rank 2") or None.
        NOTE (ground truth, verified in-game 2026-07-24): the REAL Era 1.15.9 client's
        `GetSpellInfo` rank return is ALWAYS nil — this `rank` arg exists only to preserve
        the ADR 0113 spell-learn facet's own, separately-verified resolver contract
        unchanged. The action-bar facet's rank TEXT (ADR 0260 D5) comes from the
        independent `GetSpellSubtext` call — stage it with `set_spell_subtext`."""
        self.g.MOCK_SET_SPELL(spell_id, name, rank)

    def set_spell_subtext(self, spell_id: int, rank: str | None) -> None:
        """Register a spell's rank TEXT via `GetSpellSubtext(id)` — the REAL Era 1.15.9
        source of rank text (ground truth, verified in-game 2026-07-24: `GetSpellInfo`'s
        own rank return is ALWAYS nil, e.g. `GetSpellInfo(5187)` -> `("Healing Touch", nil,
        …)` while `GetSpellSubtext(5187)` -> `"Rank 3"`). Deliberately INDEPENDENT of
        `set_spell`'s `rank` arg (which feeds only the unrelated legacy `GetSpellInfo` mock,
        ADR 0113's concern) — so a spec can stage a DIFFERENT (or absent) `GetSpellInfo`
        rank to prove an implementation reads the correct API."""
        self.g.MOCK_SET_SPELL_SUBTEXT(spell_id, rank)

    def set_trainer_service(self, index: int, name, cost=None, skill_line=None,
                            raises: bool = False) -> None:
        """Register a trainer service so `GetTrainerServiceInfo(index)` returns its name —
        the value the `BuyTrainerService` hook captures into `pendingService` (ADR 0113).
        ADR 0336 additions (all optional, so the two-argument form is unchanged): `cost` is what
        `GetTrainerServiceCost(index)` answers and `skill_line` what `GetTrainerServiceSkillLine
        (index)` answers (None -> nil, "secret" -> the sentinel, anything else verbatim); `name`
        takes "secret" too. `raises=True` makes both accessors raise (global, every index).
        Calling it again for the same index overwrites it, which models the list re-indexing."""
        self.g.MOCK_SET_TRAINER_SERVICE(index, self._taxi_val(name))
        self.g.MOCK_SET_TRAINER_COST(index, self._taxi_val(cost))
        self.g.MOCK_SET_TRAINER_LINE(index, self._taxi_val(skill_line))
        self.g.MOCK_SET_TRAINER_ERR(raises)

    # trainer catalog (ADR 0578) -------------------------------------------------
    def stage_trainer_services(self, services, count="auto") -> None:
        """Stage the open trainer window's list (replaces any `set_trainer_service` list as the
        answer of every trainer reader). Each service is a dict: ``name``, ``type`` ("available"
        | "used" | "unavailable" | "header"; default "available"), ``level``, ``cost``,
        ``skill_req`` = (skillName, rank, met) or None, ``spell_id``, ``tooltip_type`` ("spell" |
        "item" | "absent" (data with no type) | None (the call answers nil) | a raw number
        verbatim; default "spell") and ``raises`` (a set of "info" / "cost" / "skillreq" /
        "tooltip": that reader raises for this service). Any value may be "secret" (the sentinel)
        or an odd raw value. ``count`` is what `GetNumTrainerServices()` answers ("auto" = the
        list length; None -> nil; "secret"; any number verbatim). Re-staging models the window's
        list changing (a filter, a purchase re-index)."""
        lst = self.lua.table()
        for i, sv in enumerate(services, start=1):
            t = self.lua.table()
            t["raises"] = self.lua.table_from({r: True for r in sv.get("raises", ())})
            t["type"] = self._taxi_val(sv.get("type", "available"))
            spell = sv.get("spell_id")
            t["name"] = self._taxi_val(sv.get("name", f"Service {spell}"))
            for key, lkey in (("level", "level"), ("cost", "cost"), ("spell_id", "spell")):
                if sv.get(key) is not None:
                    t[lkey] = self._taxi_val(sv[key])
            tip = sv.get("tooltip_type", "spell")
            if tip is not None:
                t["tip"] = tip
            req = sv.get("skill_req")
            if req is not None:
                rt = self.lua.table()
                for k, v in zip(("name", "rank", "met"), req):
                    if v is not None:
                        rt[k] = self._taxi_val(v)
                t["req"] = rt
            lst[i] = t
        self.g.MOCK_STAGE_TRAINER_SERVICES(lst)
        if count == "auto":
            self.g.MOCK_SET_NUM_TRAINER_SERVICES(False, None)
        else:
            self.g.MOCK_SET_NUM_TRAINER_SERVICES(True, self._taxi_val(count))

    def set_tradeskill_trainer(self, value) -> None:
        """What `IsTradeskillTrainer()` answers: True / False / None (nil) / "raises" (it errors).
        Unset = nil (a class trainer), so every older trainer spec reads nothing new."""
        self.g.MOCK_SET_TRADESKILL_TRAINER("__raises__" if value == "raises" else value)

    def trainer_cost_reads(self) -> int:
        """How many staged-list `GetTrainerServiceCost` calls were made."""
        return int(self.g.MOCK.tsvcCostReads)

    def trainer_tooltip_reads(self) -> int:
        """How many `C_TooltipInfo.GetTrainerService` calls were made."""
        return int(self.g.MOCK.tsvcTipReads)

    def trainer_filter_calls(self) -> int:
        """How many times `SetTrainerServiceTypeFilter` was called (the capture never may)."""
        return int(self.g.MOCK.tsvcFilterCalls)

    def trainer_recipes_present(self) -> bool:
        """Whether the account-wide ``["trainerRecipes"]`` section exists at all."""
        return "trainerRecipes" in self.db()

    def trainer_recipes(self) -> dict:
        """The account-wide ``["trainerRecipes"]`` section as ``{spell_id: entry}`` (``{}`` when
        absent). Keys are returned as the parser yields them (ints for integer keys)."""
        raw = self.db().get("trainerRecipes")
        if not isinstance(raw, dict):
            return {}
        return {(int(k) if isinstance(k, (int, float)) else k): v for k, v in raw.items()}

    def trainer_buy_calls(self) -> list[int]:
        """The indices the BASE `BuyTrainerService` saw, in order (proves the ledger is a post-hook)."""
        t = self.g.MOCK.trainerBuyCalls
        return [int(t[i]) for i in range(1, len(t) + 1)]

    def trainer_api_reads(self) -> int:
        """How many `GetTrainerServiceCost` / `GetTrainerServiceSkillLine` calls were made so far
        (the "inert means no reads" spec; `GetTrainerServiceInfo` is not counted: the older ADR 0113
        hook reads it unconditionally)."""
        return int(self.g.MOCK.trainerReads)

    def trainer_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["trainerLedger"]`` ring (ADR 0336) as a Python list in key order;
        empty when the section is unwritten."""
        raw = self.char(realm, name).get("trainerLedger")
        if not isinstance(raw, dict):
            return []
        return [dict(raw[k]) for k in sorted(raw)]

    # driving ----------------------------------------------------------------
    def fire(self, event: str, *args) -> None:
        self.g.FIRE(event, *args)

    def kill(self, guid: str, name: str, src_guid: str | None = None) -> None:
        """Record one creature death the way real WoW Era does: an ATTRIBUTED kill fires TWO
        combat-log subevents in sequence — first `PARTY_KILL` (attribution: carries the
        killer's `srcGUID` + the victim's destGUID/destName), then `UNIT_DIED` (the death
        itself, carrying NO source). Both dispatch through the real OnEvent.

        `src_guid` is the killer's GUID, stamped on the PARTY_KILL (the ADR 0119 source
        filter / ADR 0143 mob-level context: only the player's own or pet's GUID is
        credited). It DEFAULTS to the player's own GUID, so a bare `kill(guid, name)` models
        "I killed it". Pass another player's GUID for a bystander/groupmate kill (skipped by
        the world census) or `pet_guid()` for a pet kill (counted). Firing UNIT_DIED too
        keeps the run-gated dungeon census (ADR 0108, which counts UNIT_DIED and ignores the
        source) driven by one `kill()` call.

        To model a death the player did NOT get credit for (a bare UNIT_DIED with no
        accompanying PARTY_KILL — real WoW's shape for a mob someone else killed), use
        `unit_died()` instead."""
        self.g.MOCK_PARTY_KILL(guid, name, src_guid)
        self.fire("COMBAT_LOG_EVENT_UNFILTERED")
        self.g.MOCK_UNIT_DIED(guid, name)
        self.fire("COMBAT_LOG_EVENT_UNFILTERED")

    def unit_died(self, guid: str, name: str) -> None:
        """Fire a BARE `UNIT_DIED` — the death itself with NO source and NO accompanying
        `PARTY_KILL`. This is the faithful real-WoW shape for a creature death the player got
        no kill credit for (killed by someone outside the group): UNIT_DIED never carries a
        source, so nothing attributes the kill to the player. The run-gated dungeon census
        (ADR 0108) still counts it (it ignores the source), but the player/pet-gated world
        census (ADR 0119) and mob-level context (ADR 0143) must NOT — this is the regression
        guard for the ADR 0119 bug where block 2 was wrongly gated on UNIT_DIED."""
        self.g.MOCK_UNIT_DIED(guid, name)
        self.fire("COMBAT_LOG_EVENT_UNFILTERED")

    # ADR 0355 H1-H4: the native kill/death events, the due-aware clock, the death recap -------
    @property
    def SECRET(self):
        """The secret-value sentinel (`MOCK.SECRET_VALUE`) to pass as any event argument."""
        return self.g.MOCK.SECRET_VALUE

    def advance(self, dt: float) -> None:
        """Move the frame clock (`GetTime()`) by `dt`, then run every queued `C_Timer.After`
        whose due time (`GetTime()` at arming + its delay) has been reached, earliest due first
        (ties by arming order), including timers armed by those callbacks that fall due.
        Not-yet-due timers stay queued. Unlike `flush_timers()`, which ignores every delay.
        `time()` (row timestamps) does not move: use `set_time` for that."""
        self.g.MOCK_ADVANCE_TIME(dt)

    def party_kill(self, attacker_guid=None, target_guid=None) -> None:
        """The NATIVE `PARTY_KILL(attackerGUID, targetGUID)` event. `attacker_guid` defaults to
        the player's own GUID. Either argument may be `self.SECRET`."""
        if attacker_guid is None:
            attacker_guid = self.player_guid()
        self.fire("PARTY_KILL", attacker_guid, target_guid)

    def event_unit_died(self, guid) -> None:
        """The NATIVE `UNIT_DIED(unitGUID)` event (the combat-log `unit_died()` is a different
        path: it drives COMBAT_LOG_EVENT_UNFILTERED)."""
        self.fire("UNIT_DIED", guid)

    def xp_kill_line(self, mob: str, xp: int, rested: int | None = None) -> None:
        """The kill XP chat line `"<mob> dies, you gain N experience."` (plus the rested suffix
        when `rested` is given), with the sender-GUID argument nil, as measured."""
        text = f"{mob} dies, you gain {xp} experience."
        if rested is not None:
            text = f"{mob} dies, you gain {xp} experience. (+{rested} exp Rested bonus)"
        self.fire("CHAT_MSG_COMBAT_XP_GAIN", text)

    def set_target(self, guid, name: str, level: int) -> None:
        """Set `target` (no group-roster side effect)."""
        self.g.MOCK_SET_TARGET(guid, name, level)

    def clear_target(self) -> None:
        self.g.MOCK_CLEAR_TARGET()

    def xp_gains(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["xp_gains"]` array as a Python list in key order."""
        raw = self.char(realm, name).get("xp_gains")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def set_death_recap(self, entries) -> None:
        """Stage `C_DeathRecap.GetRecapEvents()`: a newest-first list of dicts (`event`,
        `sourceGUID`, `sourceName`, `spellId`, `spellName`, `timestamp`, `amount`, `overkill`;
        a field whose value is the string "secret" is the secret sentinel, None is absent), or
        `None` (the call answers nil), or `"error"` (the call raises)."""
        if entries is None:
            self.g.MOCK_SET_RECAP("nil", None)
            return
        if entries == "error":
            self.g.MOCK_SET_RECAP("error", None)
            return
        lua_entries = self.lua.table()
        for i, e in enumerate(entries, start=1):
            row = self.lua.table()
            for k, v in e.items():
                if v is None:
                    continue
                row[k] = self.g.MOCK.SECRET_VALUE if v == "secret" else v
            lua_entries[i] = row
        self.g.MOCK_SET_RECAP("list", lua_entries)

    def death_recap_calls(self) -> list[tuple]:
        """The argument tuple of every `C_DeathRecap.GetRecapEvents` call so far."""
        calls = self.g.MOCK.recap.calls
        out = []
        for i in range(1, len(calls) + 1):
            c = calls[i]
            out.append(tuple(c[k] for k in range(1, int(c["n"]) + 1)))
        return out

    def spell_name_calls(self) -> list:
        """The id of every `C_Spell.GetSpellName` call so far (the secret sentinel reads back as
        the string "secret")."""
        calls = self.g.MOCK.spellNameCalls
        out = []
        for i in range(1, len(calls) + 1):
            v = calls[i]["id"]
            out.append("secret" if lua_type(v) == "table" else v)
        return out

    def set_pet(self, guid: str, name: str = "Pet") -> None:
        """Register a player pet so `UnitGUID("pet")` resolves (ADR 0119 pet-kill source
        filter). Does not affect group/roster counts."""
        self.g.MOCK_SET_PET(guid, name)

    def pet_guid(self) -> str | None:
        """The current `UnitGUID("pet")` (None until `set_pet`)."""
        return self.g.UnitGUID("pet")

    def player_guid(self) -> str | None:
        """The current `UnitGUID("player")`."""
        return self.g.UnitGUID("player")

    def set_player_guid(self, guid: str | None) -> None:
        """Re-stage `UnitGUID("player")` in place (ADR 0481 harness addition); `None` makes it
        answer nil. Name, class and level are untouched, so a spec can switch the realm id
        mid-session or model an unavailable GUID."""
        self.g.MOCK_SET_PLAYER_GUID(guid)

    def stage_realm_71037(self) -> None:
        """The measured Forever build 1.60.1.71037 realm answers (ADR 0481; filed as
        `tests/client_profiles/measurements/forever_1.60.1.71037_realm_probe.json`):
        `GetRealmName()` and `GetNormalizedRealmName()` answer `""`, `GetRealmID()` answers 0,
        `RegionalUniqueNamesEnabled()` answers true. The player's GUID is left as staged."""
        self.g.MOCK_SET_REALM("")
        self.g.MOCK_SET_REALM_ID_API("", 0, True)

    # native chat-logging toggle (ADR 0193) ---------------------------------
    def chat_logging_enabled(self) -> bool | None:
        """The current native chat-logging state (ADR 0193): the mock's `LoggingChat()` called
        with NO argument returns the toggle's set-value — `True` once the addon's PLAYER_LOGIN
        handler enabled it, `None` (nil) until then. A direct read off the mock via `self.g`,
        mirroring `player_guid()`."""
        return self.g.LoggingChat()

    def chat_logging_calls(self) -> int:
        """How many times the addon has ENABLED native chat logging (ADR 0193): the mock's
        count of `LoggingChat(<arg>)` calls. 0 before any login; climbs once per PLAYER_LOGIN
        the guarded `LoggingChat(true)` fires on."""
        return int(self.g.MOCK.chatLoggingCalls)

    def self_damage(self, subevent: str = "SPELL_DAMAGE", src_guid: str | None = None,
                    src_name: str | None = None, spell_id: int | None = None,
                    spell_name: str | None = None, dest_guid: str | None = None) -> None:
        """Fire one COMBAT_LOG_EVENT_UNFILTERED *damage* event (ADR 0114 self-damage ring).

        `subevent` ∈ {SWING_DAMAGE, SPELL_DAMAGE, RANGE_DAMAGE, ENVIRONMENTAL_DAMAGE}. The
        destination defaults to the player's own GUID (a self hit that should rotate into the
        ring); pass `dest_guid` to model damage to ANOTHER unit (must be discarded). For an
        environmental death, pass `src_name="Environment"` with `src_guid=None` (gotcha 4).
        Like `kill()`, the event only dispatches if the addon has COMBAT_LOG_EVENT_UNFILTERED
        registered — so an always-on subscription (ADR 0114) is itself under test."""
        if dest_guid is None:
            dest_guid = self.g.UnitGUID("player")
        self.g.MOCK_DAMAGE(subevent, src_guid, src_name, dest_guid, spell_id, spell_name)
        self.fire("COMBAT_LOG_EVENT_UNFILTERED")

    def deaths(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["deaths"]` array as a Python list (parse_file yields a Lua array
        as {1:…, 2:…}; flatten to a list in key order). Empty if none yet. Mirrors
        `levelups()` / `session()` (ADR 0114)."""
        raw = self.char(realm, name).get("deaths")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def world_kills(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict:
        """The character's `["world_kills"]` coalesced census (ADR 0119) as a Python dict
        keyed by the string `"<npcID>:<zoneID>"`, each value
        `{npc, name, zone, n, firstTs, lastTs}`. Empty if no world kill has been captured
        yet (the section is unwritten). Unlike `deaths()`/`loot()` this is a flat keyed
        dict, not an array, so it reads back keyed by its string keys (not 1-indexed)."""
        raw = self.char(realm, name).get("world_kills")
        return raw if isinstance(raw, dict) else {}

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

    def learn_spell(self, spell_id, skill_line_index=2, is_guild_perk=False) -> None:
        """Fire LEARNED_SPELL_IN_SKILL_LINE(spellID, skillLineIndex, isGuildPerkSpell) — one
        spell learn (ADRs 0113/0358). Measured payloads on Forever 1.60.1.69913: (8017, 2,
        false) for a level 1 shaman's trainer learn; (5232, 2, false), (8924, 2, false)
        and (1058, 2, false) for a druid's three-spell visit (third arg false throughout); the second argument took 2 and 3 (a spellbook tab
        index). The handler resolves name+rank synchronously via the addon's spell resolver
        and stamps `source` ("trainer" if a trainer frame is open, else "unknown")."""
        self.fire("LEARNED_SPELL_IN_SKILL_LINE", spell_id, skill_line_index, is_guild_perk)

    def fire_legacy_learn(self, spell_id) -> None:
        """Fire the RETIRED LEARNED_SPELL_IN_TAB(spellID) (ADR 0358 D1). It exists only so a
        test can prove the old event writes nothing: no measured client knows it."""
        self.fire("LEARNED_SPELL_IN_TAB", spell_id)

    def trainer_show(self) -> None:
        """Fire TRAINER_SHOW — open the trainer-spend bracket (record openMoney=GetMoney(),
        reset pendingService; ADR 0113 trainer protocol)."""
        self.fire("TRAINER_SHOW")

    def buy_trainer_service(self, index: int) -> None:
        """Call the global BuyTrainerService(index) DIRECTLY so the addon's post-hook fires
        (it is a FUNCTION-CALL hook, not an event — ADR 0113). The hook reads
        GetTrainerServiceInfo(index).name into pendingService."""
        self.g.BuyTrainerService(index)

    def trainer_closed(self) -> None:
        """Fire TRAINER_CLOSED — close the bracket: copper = openMoney - GetMoney(); append a
        `["trainerSpend"]` entry {ts, copper, service} iff copper > 0, else discard the
        zero-spend session (ADR 0113)."""
        self.fire("TRAINER_CLOSED")

    # loot ledger (ADR 0070) -------------------------------------------------
    # Self-prefix per `kind`, mirroring the addon's SELF_LOOT_PREFIXES (built from the
    # enUS LOOT_*_SELF globals in the prelude): "loot"/"pushed" -> src "loot", "create"
    # -> src "create". The trailing space matches the format strings' text-before-%s.
    _LOOT_PREFIX = {
        "loot": "You receive loot: ",     # LOOT_ITEM_SELF
        "pushed": "You receive item: ",   # LOOT_ITEM_PUSHED_SELF (also src "loot")
        "create": "You create: ",         # LOOT_ITEM_CREATED_SELF -> src "create"
    }

    def loot_self(self, item_id: int, qty: int = 1, kind: str = "loot",
                  name: str = "Item") -> None:
        """Fire one SELF CHAT_MSG_LOOT line the addon's `captureLoot` records (ADR 0070).

        Builds the enUS message shape: the self-prefix for `kind`
        (loot|pushed|create), a parseable `|Hitem:<id>|h[<name>]|h` link (so
        `itemIdFromLink` yields `item_id`), and a trailing `x<qty>.` for qty>1 (so the
        `x(%d+)%.?$` qty match fires; a single item carries no `xN`)."""
        prefix = self._LOOT_PREFIX[kind]
        link = "|Hitem:%d:0|h[%s]|h" % (item_id, name)
        tail = ("x%d." % qty) if qty > 1 else "."
        self.fire("CHAT_MSG_LOOT", prefix + link + tail)

    def fire_loot(self, msg: str) -> None:
        """Raw escape hatch: dispatch a VERBATIM CHAT_MSG_LOOT message through the real
        OnEvent — for the negative cases (a groupmate's loot line, a currency/no-link
        message) where `loot_self`'s well-formed construction would get in the way."""
        self.fire("CHAT_MSG_LOOT", msg)

    # loot window (ADR 0336 loot ledger) -------------------------------------
    def _loot_slot(self, s: dict) -> dict:
        """One `open_loot` slot spec -> the mock's slot table fields. Keys: `type` (1 item / 2
        money, default 1), `name`, `qty` (default 1; a present-but-None `qty` answers nil),
        `item_id` (builds the measured link), `link` (verbatim, None allowed), `quality`,
        `quest`, `sources` (list of `(guid, qty)`), and `coin=N` (type 2, name 'N Copper',
        quantity 0, isCoin, no link). Raw values (e.g. `a.g.MOCK.SECRET_VALUE`) pass through."""
        coin = s.get("coin")
        is_coin = coin is not None or s.get("type") == 2
        item_id = s.get("item_id")
        if "link" in s:
            link = s["link"]
        elif item_id is not None and not is_coin:
            link = ("|cnIQ1:|Hitem:%d::::::::10:1484:::::::::|h[%s]|h|r"
                    % (item_id, s.get("name", "Item %d" % item_id)))
        else:
            link = None
        if "qty" in s:
            qty = s["qty"]
        else:
            qty = 0 if is_coin else 1
        default_name = ("%d Copper" % coin) if coin is not None else (
            "Item %d" % item_id if item_id is not None else "Item")
        return {
            "type": s.get("type", 2 if is_coin else 1),
            "icon": s.get("icon", 133939),
            "name": s.get("name", default_name),
            "quantity": qty,
            "quality": s.get("quality", 1),
            "locked": s.get("locked", False),
            "isQuestItem": bool(s.get("quest", False)),
            "isActive": True,
            "isCoin": is_coin,
            "link": link,
            "sources": [{"guid": g, "qty": q} for g, q in s.get("sources", [])],
        }

    def open_loot(self, slots: list[dict], *, auto: bool = True, from_item: bool = False) -> None:
        """Stage a loot window and fire the measured opening sequence: LOOT_READY(auto),
        LOOT_OPENED(auto, from_item), LOOT_READY(auto). Staging REPLACES any window still
        staged (a lost LOOT_CLOSED). See `_loot_slot` for the slot spec."""
        self.g.MOCK_LOOT_STAGE(self._py_to_lua([self._loot_slot(s) for s in slots]))
        self.fire("LOOT_READY", auto)
        self.fire("LOOT_OPENED", auto, from_item)
        self.fire("LOOT_READY", auto)

    def clear_loot_slot(self, slot) -> None:
        """Fire LOOT_SLOT_CLEARED(slot) and blank that slot's accessors (what the real client
        does once an item or coin is taken). Any value may be passed, valid or not."""
        self.g.MOCK_LOOT_CLEAR(slot)
        self.fire("LOOT_SLOT_CLEARED", slot)

    def close_loot(self, times: int = 2) -> None:
        """Fire LOOT_CLOSED `times` times (measured: 2 under auto-loot, 1 for a hand loot) and
        tear the staged window down after the first (every accessor answers nothing)."""
        for i in range(times):
            self.fire("LOOT_CLOSED")
            if i == 0:
                self.g.MOCK_LOOT_TEARDOWN()
        if times == 0:
            return

    def loot_window(self, slots: list[dict], *, take=None, closes: int = 2, auto: bool = True,
                    from_item: bool = False) -> None:
        """A whole loot: `open_loot`, `clear_loot_slot` for each 1-based index in `take`
        (default every slot, ascending; `[]` models everything left behind), `close_loot`."""
        self.open_loot(slots, auto=auto, from_item=from_item)
        for i in (range(1, len(slots) + 1) if take is None else take):
            self.clear_loot_slot(i)
        if closes:
            self.close_loot(closes)

    # group loot rolls (ADR 0430) --------------------------------------------
    @staticmethod
    def roll_item_link(item_id: int) -> str:
        """The measured roll item link shape (forever_beta_1.60.1.70338_loot_rolls.json)."""
        return "|cnIQ2:|Hitem:%d::::::::6:1490:::::::::|h[Item %d]|h|r" % (item_id, item_id)

    def start_loot_roll(self, roll_id, item_id=None, *, loot_handle, roll_time: int = 60000,
                        link="__unset__") -> None:
        """Stage `GetLootRollItemLink(roll_id)` then fire START_LOOT_ROLL(roll_id, roll_time,
        loot_handle). The link is the measured shape for `item_id`; `link=` passes verbatim
        (None answers nil, `"__error__"` raises, a raw value such as `a.g.MOCK.SECRET_VALUE`
        passes through); `item_id=None` with no `link=` answers nil. `loot_handle=None` fires
        the event with the third argument nil."""
        if link == "__unset__":
            link = None if item_id is None else self.roll_item_link(item_id)
        self.g.MOCK_ROLL_ITEM(roll_id, link)
        self.fire("START_LOOT_ROLL", roll_id, roll_time, loot_handle)

    def loot_roll_won(self, item_id=None, qty=1, *, roll_type: int = 2, roll: int = 83,
                      upgraded: bool = False, link="__unset__") -> None:
        """Fire LOOT_ITEM_ROLL_WON(itemLink, rollQuantity, rollType, roll, upgraded) on the
        winner's client. `link=` passes verbatim (None -> nil, a secret value passes through);
        `qty=None` passes a nil rollQuantity."""
        if link == "__unset__":
            link = None if item_id is None else self.roll_item_link(item_id)
        self.fire("LOOT_ITEM_ROLL_WON", link, qty, roll_type, roll, upgraded)

    def loot_rolls_complete(self, loot_handle) -> None:
        """Fire LOOT_ROLLS_COMPLETE(lootHandle)."""
        self.fire("LOOT_ROLLS_COMPLETE", loot_handle)

    def finish_loot_roll(self, loot_handle, *, won_item_id=None, qty=1) -> None:
        """The measured end-of-roll dispatch: the win (only on the winner's client), then the
        completion, with no clock move between them."""
        if won_item_id is not None:
            self.loot_roll_won(won_item_id, qty)
        self.loot_rolls_complete(loot_handle)

    def set_loot_secret(self, field: str, flag: bool = True) -> None:
        """Make the named loot value come back as `MOCK.SECRET_VALUE` (ADR 0332 idiom). `field`
        is one of `source_qty`, `slot_qty`, `link`, `source_guid`, `slot_type`."""
        self.g.MOCK_LOOT_SECRET(field, flag)

    def set_loot_api_error(self, *names: str, flag: bool = True) -> None:
        """Make the named loot accessors (`GetLootSlotInfo`, `GetNumLootItems`, ...) raise on
        every call (`flag=False` restores them)."""
        for n in names:
            self.g.MOCK_LOOT_ERR(n, flag)

    def loot_api_reads(self) -> int:
        """How many loot accessor calls the addon has made so far (all five, summed)."""
        return int(self.g.MOCK.lootApiReads)

    def set_item_by_guid(self, guid: str, link, item_id) -> None:
        """Stage what `C_Item.GetItemLinkByGUID(guid)` / `GetItemIDByGUID(guid)` answer
        (ADR 0487 probe); an unstaged GUID answers nil from both."""
        self.g.MOCK_SET_ITEM_BY_GUID(guid, link, item_id)

    def cast_spell(self, spell_id: int, unit: str = "player") -> None:
        """Fire UNIT_SPELLCAST_SUCCEEDED(unit, castGUID, spellID) — the gather-method
        context the loot ledger reads (ADR 0070 amendment). Register the spell's NAME
        first with `set_spell` so the addon's resolver maps it to a gather method; the
        method is credited to loot landing within GATHER_WINDOW_SEC of this cast (driven
        off `GetTime()`, which the mock ties to `set_time`)."""
        self.fire("UNIT_SPELLCAST_SUCCEEDED", unit, "Cast-1", spell_id)

    def merchant_show(self) -> None:
        """Fire MERCHANT_SHOW — open the merchant frame (sets `merchantOpen`, so a
        vendor-buy CHAT_MSG_LOOT is skipped by the loot ledger; ADR 0033/0070)."""
        self.fire("MERCHANT_SHOW")

    def merchant_closed(self) -> None:
        self.fire("MERCHANT_CLOSED")

    def mail_show(self) -> None:
        """Fire MAIL_SHOW — open a mailbox (sets `mailOpen`, so a mail-attachment
        CHAT_MSG_LOOT is skipped by the loot ledger; ADR 0065 owns mail)."""
        self.fire("MAIL_SHOW")

    def mail_closed(self) -> None:
        self.fire("MAIL_CLOSED")

    # received-mail item inflow (ADR 0129) -----------------------------------
    def set_inbox(self, mails: list[dict]) -> None:
        """Stage the mailbox inbox the collect hooks read (ADRs 0129 items / 0202 cash / 0270
        daysLeft+wasRead). ``mails`` is a list of ``{"sender": <str>, "items": [{"item_id",
        "name", "qty", "link"?}], "money"?, "subject"?, "cod"?, "days_left"?, "was_read"?,
        "was_returned"?}`` in
        inbox order (index 1 = first mail). Each item's attachment slot is its position in
        ``items``. A mail with an empty/absent ``items`` list models a MONEY-ONLY mail
        (``GetInboxItem`` returns nil → the 0129 item hook appends no row; gotcha 1).
        ``subject`` / ``cod`` are optional (default "Subject" / 0 in the header mock) — they
        feed ADR 0202's whole-header cash-receipt capture. If ``link`` is omitted a parseable
        ``|Hitem:<item_id>|h[<name>]|h`` link is synthesized so the addon's ``itemIdFromLink``
        fallback resolves it when ``item_id`` is nil.

        ``days_left`` / ``was_read`` (ADR 0270 D8): the DEFAULT lives HERE, applied by KEY
        PRESENCE, never in Lua (ruling S1 — a Lua ``m.daysLeft or 30`` idiom would make a
        genuine nil unstageable and defeat the whole point of the harness fix). The
        ``"days_left"`` key ABSENT means "this spec doesn't care" and serves today's
        byte-compatible ``30.0``; the key PRESENT with value ``None`` means "stage a genuine
        nil" and passes an actual Lua nil through untouched — the case D4 (a receipt whose
        arrival can never be derived) needs to be testable at all. ``was_read`` has no
        backward-compat constraint (the 9th return never existed before), so it simply
        defaults to ``None`` whether the key is absent or explicitly ``None`` (ruling S4).

        ``money`` / ``cod`` / ``was_returned`` (ADR 0398): ``money`` and ``cod`` follow the
        ``days_left`` rule, by KEY PRESENCE: absent serves the byte-compatible ``0``, present
        with ``None`` stages a genuine nil (an unreadable header field). ``money`` ``"secret"``
        stages the secret sentinel (ADR 0389). ``was_returned`` is the
        header's 10th return (``wasReturned``), new like ``was_read``: absent or ``None`` serves
        nil, ``True`` / ``False`` stage a returned / not-returned mail.

        ``can_reply`` (ADR 0429): the header's 12th return (``canReply``), by KEY PRESENCE like
        ``can_reply``: absent serves ``False`` (an auction house mail, which cannot be replied to;
        every expiry spec models one), present ``True`` a player mail, present ``None`` a genuine
        nil, any other value (``0``, ``""``) passes through untouched."""
        self.g.MOCK_CLEAR_INBOX()
        for m in mails:
            days_left = m["days_left"] if "days_left" in m else 30.0
            was_read = m.get("was_read")
            # ADR 0389: money "secret" stages the secret sentinel (an unreadable header money).
            money = self._taxi_val(m["money"]) if "money" in m else 0
            cod = m["cod"] if "cod" in m else 0
            # ADR 0429: can_reply by KEY PRESENCE; absent -> False (an auction house mail)
            can_reply = m["can_reply"] if "can_reply" in m else False
            idx = self.g.MOCK_ADD_INBOX_MAIL(m.get("sender"), money,
                                             m.get("subject"), cod,
                                             days_left, was_read, m.get("was_returned"),
                                             can_reply)
            for it in m.get("items", []) or []:
                item_id = it.get("item_id")
                name = it.get("name", "Item")
                link = it.get("link")
                if link is None and item_id is not None:
                    link = "|Hitem:%d:0|h[%s]|h" % (item_id, name)
                self.g.MOCK_ADD_INBOX_ITEM(idx, item_id, name, it.get("qty", 1), link)

    def take_inbox_item(self, index: int, item_index: int) -> None:
        """Collect ONE attachment: call the global ``TakeInboxItem(index, itemIndex)``
        directly so the addon's secure post-hook fires (a FUNCTION-CALL hook, not an event —
        like ``buy_trainer_service``). Stage the inbox with ``set_inbox`` first."""
        self.g.TakeInboxItem(index, item_index)

    def auto_loot_mail(self, index: int) -> None:
        """Collect ALL attachments of one mail: call the global ``AutoLootMailItem(index)``
        directly so the addon's post-hook fires. The hook iterates the mail's attachment slots
        and records EACH non-nil item as its own entry, sharing one ``ts`` (ADR 0129 gotcha
        2). Stage the inbox with ``set_inbox`` first."""
        self.g.AutoLootMailItem(index)

    def mail_received(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["mailReceived"]`` append-only item-inflow ring as a Python list
        in key order (ADR 0129). parse_file yields the bare array as {1:…, 2:…}; flatten to a
        list. Empty if no attachment has been collected yet. Each entry is
        ``{ts, sender, itemId, name, qty}``. Mirrors ``loot()`` / ``consumables()``."""
        raw = self.char(realm, name).get("mailReceived")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # cash-mail receipt capture (ADR 0202) -----------------------------------
    def take_inbox_money(self, index: int) -> None:
        """Collect the CASH leg of one mail: call the global ``TakeInboxMoney(index)`` directly
        so the addon's secure post-hook fires (a FUNCTION-CALL hook, not an event — like
        ``take_inbox_item``). ``TakeInboxMoney`` takes ONLY ``(index)`` — there is no
        per-attachment iteration, and OpenAllMail routes through it, so this one call covers
        both the manual coin button and mass-collect (ADR 0202). Stage the inbox with
        ``set_inbox`` first (a money-only mail: ``{"sender": …, "money": …, "items": []}``)."""
        self.g.TakeInboxMoney(index)

    def mail_money(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["mailMoney"]`` append-only cash-receipt ring as a Python list in
        key order (ADR 0202). parse_file yields the bare array as {1:…, 2:…}; flatten to a
        list. Empty if no cash mail has been collected yet. Each entry is
        ``{ts, sender, money, subject, cod}``. Mirrors ``mail_received()``."""
        raw = self.char(realm, name).get("mailMoney")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # quest completion (ADR 0096 / 0160) -------------------------------------
    def set_completed_quests(self, *quest_ids: int) -> None:
        """Set the mock lifetime completed-quest SET that
        `C_QuestLog.GetAllCompletedQuestIDs()` returns — the array the login capture reads
        (ADR 0096). Call with NO ids to model an empty/early read (the empty-set-guard
        input). Mirrors `set_spell` / `set_trainer_service`."""
        self.g.MOCK_SET_COMPLETED_QUESTS(*quest_ids)

    def login(self) -> None:
        """Fire PLAYER_LOGIN — the synchronous login seed that runs
        `captureQuestsCompleted()` (ADR 0096). The unrelated skills/bags/gear captures that
        run first under the same event no-op under the harness stubs, so the quest capture at
        the tail executes. Mirrors `logout()` (the teardown anchor)."""
        self.fire("PLAYER_LOGIN")
        if getattr(self, "_start_walk_on_login", False):
            self.start_walk()

    # ADR 0377 harness additions: the walk API, the status window and its settings --------
    def _catalog_version(self) -> str | None:
        """The running client version string (`GetBuildInfo()`'s first return)."""
        info = self.g.GetBuildInfo()
        return info[0] if isinstance(info, tuple) else info

    def _item_list_ids(self) -> list[int] | None:
        """The ids the Item list walk's stored record holds (positive integer keys of
        `Ironledger_WalkDB.walks.item_list.data`, ascending), or None when there is no such record."""
        db = self.g.Ironledger_WalkDB
        walks = db["walks"] if db is not None else None
        rec = walks["item_list"] if walks is not None else None
        data = rec["data"] if rec is not None else None
        if data is None or lua_type(data) != "table":
            return None
        out = []
        for k in data.keys():
            if isinstance(k, (int, float)) and not isinstance(k, bool) \
                    and k > 0 and k == int(k):
                out.append(int(k))
        return sorted(set(out))

    def set_item_list(self, ids, receipt: str | None = "current") -> None:
        """Replace the finished Item list walk (ADR 0412 D1) with `ids` as the keys of
        `Ironledger_WalkDB.walks.item_list.data` (junk keys reach the list reader as given), on the
        CURRENTLY running build (so call it again after `set_build_info`). `receipt` is as for
        `item_list_receipt=` (`"current"`, `"old_build"`, `"old_shape"` or None for none)."""
        info = self.g.GetBuildInfo()
        running = "%s.%s" % (info[0], info[1])
        ids = list(ids)
        self.lua.execute(
            "Ironledger_WalkDB = Ironledger_WalkDB or {}\n"
            "Ironledger_WalkDB.walks = Ironledger_WalkDB.walks or {}\n"
            "Ironledger_WalkDB.receipts = Ironledger_WalkDB.receipts or {}")
        data = self.lua.table()
        for i in ids:
            data[i] = True
        rec = self.lua.table_from({"build": running, "shape": self.ITEM_LIST_SHAPE,
                                   "count": len(ids)})
        rec["data"] = data
        db = self.g.Ironledger_WalkDB
        db["walks"]["item_list"] = rec
        staged = self._with_item_list({}, {"version": info[0], "build": info[1]}, [], receipt)
        r = staged["Ironledger_WalkDB"]["receipts"].get("item_list")
        if r is not None:
            r = dict(r, total=len(ids), stored=len(ids))
        db["receipts"]["item_list"] = self.lua.table_from(r) if r is not None else None

    def start_walk(self, ids=None):
        """Start the item tooltip walk the way Ironledger_Walk's Start button does (ADR 0382 D2: the
        walk is Ironledger_Walk's own). With `ids`, the finished Item list walk is first REPLACED
        by those ids (:meth:`set_item_list`, a current receipt); with `ids=None` the staged
        list is walked as it stands. Returns nothing: the caller reads `walk_state()` /
        `capturewalk_view()`."""
        cw = self.g.Ironledger_Walk
        assert cw is not None, "Ironledger_Walk is not booted (use capture_walk=True)"
        if ids is not None:
            self.set_item_list(ids)
        cw.startKind("item_tooltips")

    def pause_walk(self) -> None:
        """The Pause button's action on the item walk (`Ironledger_Walk.pauseKind`): pauses a
        running or combat-paused walk, resumes a paused one."""
        self.g.Ironledger_Walk.pauseKind("item_tooltips")

    def stop_walk(self) -> None:
        """The Stop button's action on the item walk (`Ironledger_Walk.stopKind`)."""
        self.g.Ironledger_Walk.stopKind("item_tooltips")

    def catalog_ids(self) -> list[int] | None:
        """The ids the Item list walk's record holds (ADR 0412 D1), ascending, or None."""
        return self._item_list_ids()

    def walk_state(self, kind_id: str = "item_tooltips") -> dict:
        """`Ironledger_Walk.viewModel(kind_id)` as a Python dict: the engine counts (`state`,
        `total`, `alreadyStored`, `captured`, `finished`, `remaining`, `elapsed`, `skipped`)
        plus the view's own fields."""
        return self.capturewalk_view(kind_id)

    def capturewalk_view(self, kind_id: str = "item_tooltips") -> dict:
        """`Ironledger_Walk.viewModel(kind_id)` as a Python dict (`skipText` is a 1-keyed dict of
        `{label, count}` dicts, as every Lua array reads back)."""
        view = _to_py(self.g.Ironledger_Walk.viewModel(kind_id))
        assert view is not None, "Ironledger_Walk has no %r kind" % kind_id
        return view

    def capturewalk_db(self):
        """The `Ironledger_WalkDB` SavedVariables global as plain Python (None if undefined)."""
        raw = self.g.Ironledger_WalkDB
        return None if raw is None else _to_py(raw)

    def capturewalk_walk(self, kind_id: str = "item_tooltips"):
        """`Ironledger_WalkDB.walks[kind_id]` as plain Python, or None when absent."""
        db = self.capturewalk_db()
        walks = db.get("walks") if isinstance(db, dict) else None
        rec = walks.get(kind_id) if isinstance(walks, dict) else None
        return rec if isinstance(rec, dict) else None

    def capturewalk_receipt(self, kind_id: str = "item_tooltips"):
        """`Ironledger_WalkDB.receipts[kind_id]` as plain Python, or None when absent."""
        db = self.capturewalk_db()
        rec = db.get("receipts") if isinstance(db, dict) else None
        rec = rec.get(kind_id) if isinstance(rec, dict) else None
        return rec if isinstance(rec, dict) else None

    def capturewalk_tick(self, n: int = 1, dt: float | None = None) -> None:
        """Deliver `n` engine steps to whatever drives Ironledger_Walk's walks: its runner frame's
        `OnUpdate` (the native kinds) AND every repeating ticker (the item walk's 0.2 s
        ticker), once each per step, so a spec does not depend on which one a kind rides."""
        self.lua.execute("""
            function CW_RUNNER_TICK(dt)
                local runner
                for i = 1, #_MOCK_FRAMES do
                    local f = _MOCK_FRAMES[i]
                    if f._kind == "Frame" and f._scripts and f._scripts.OnUpdate then runner = f end
                end
                if dt then MOCK_ADVANCE_FRAME(dt) end
                if runner then runner._scripts.OnUpdate(runner) end
            end""")
        for _ in range(n):
            self.g.CW_RUNNER_TICK(dt)
            self.flush_tickers()

    def capturewalk_drain(self, kind_id: str = "item_tooltips", limit: int = 200) -> None:
        """Step the walk until its state is `done` or `stopped` (`capturewalk_tick` per step);
        AssertionError past `limit` steps."""
        for _ in range(limit):
            if self.capturewalk_view(kind_id)["state"] in ("done", "stopped"):
                return
            self.capturewalk_tick()
        raise AssertionError("walk %s did not finish: %r" % (kind_id, self.capturewalk_view(kind_id)))

    # ── ADR 0630 harness additions: the ButtonFrameTemplate stand-in's readers ───────────────
    def same(self, x, y) -> bool:
        """Lua `rawequal(x, y)`: lupa wraps a Lua table afresh on each access, so identity of
        two frames is asked of Lua itself."""
        return bool(self.lua.eval("function(a, b) return rawequal(a, b) end")(x, y))

    def frames(self, parent=None, kind=None, template=None) -> list:
        """Every created mock frame/region, in creation order, optionally filtered by direct
        parent (identity), `_kind` and `_template`."""
        out = []
        frames = self.g._MOCK_FRAMES
        for i in range(1, len(frames) + 1):
            f = frames[i]
            if kind is not None and f._kind != kind:
                continue
            if template is not None and f._template != template:
                continue
            if parent is not None and not self.same(f._parent, parent):
                continue
            out.append(f)
        return out

    def portrait_calls(self, with_shown: bool = False) -> list:
        """The units `Ironledger_CaptureSetupFrame:SetPortraitToUnit` was called with, in order
        (`(unit, shown)` pairs with `with_shown`); `[]` while the frame is not built."""
        f = self.g.Ironledger_CaptureSetupFrame
        if f is None:
            return []
        raw = f._portraitCalls
        calls = [raw[i] for i in range(1, len(raw) + 1)]
        if with_shown:
            return [(c["unit"], bool(c["shown"])) for c in calls]
        return [c["unit"] for c in calls]

    # ── ADR 0629 harness additions: texture and colored-bar readers ──────────────────────────
    def textures(self, frame, recursive: bool = False) -> list:
        """Every Texture region owned by `frame` (direct children; with `recursive`, also those of
        its descendant frames), in creation order."""
        owners = [frame]
        out = []
        allf = self.frames()
        changed = True
        if recursive:
            while changed:
                changed = False
                for f in allf:
                    if f._kind == "Texture":
                        continue
                    if any(self.same(f._parent, o) for o in owners) and not any(
                            self.same(f, o) for o in owners):
                        owners.append(f)
                        changed = True
        for f in allf:
            if f._kind == "Texture" and any(self.same(f._parent, o) for o in owners):
                out.append(f)
        return out

    def texture_paths(self, frame, recursive: bool = False) -> list:
        """The `SetTexture` paths of `textures(frame)`, in creation order (unset ones skipped)."""
        return [t._texturePath for t in self.textures(frame, recursive) if t._texturePath]

    def bar_label(self, bar):
        """A ColoredProgressBarTemplate bar's `SetText` text, or None if never set."""
        t = bar._barText
        return t if isinstance(t, str) else None

    def bar_fill(self, bar):
        """A bar's last `SetFillPercent`, or None if never filled."""
        v = bar._fill
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def bar_fill_calls(self, bar) -> list:
        raw = bar._fillCalls
        return [raw[i] for i in range(1, len(raw) + 1)]

    def highlight_texture(self, button):
        """The path given to `button:SetHighlightTexture`, or None (ADR 0639 harness addition)."""
        p = button._highlightPath
        return p if isinstance(p, str) else None

    def texture_geometry(self, tex) -> dict:
        """A Texture's `{path, w, h, point, rel, rel_point, x, y, layer}` as last set (the first
        anchor), None for anything unset (ADR 0639 harness addition)."""
        pts = tex._points
        first = pts[1] if pts is not None and len(pts) >= 1 else None
        return {"path": tex._texturePath or None, "w": tex._width, "h": tex._height,
                "point": first["point"] if first else None, "rel": first["relativeTo"] if first else None,
                "rel_point": first["relativePoint"] if first else None,
                "x": first["x"] if first else None, "y": first["y"] if first else None,
                "layer": tex._layer}

    def run_script(self, frame, which: str, *args):
        """Run `frame`'s stored `which` script as the client would, `(frame, *args)`."""
        return self.g.MOCK_RUN_SCRIPT(frame, which, *args)

    # ── ADR 0441 harness additions: the EditBox model ───────────────────────────────────────
    def edit_boxes(self) -> list:
        """Every created EditBox frame, in creation order."""
        frames = self.g._MOCK_FRAMES
        return [frames[i] for i in range(1, len(frames) + 1) if frames[i]._kind == "EditBox"]

    def editbox_user_edit(self, box, text: str) -> None:
        """The user types/pastes `text`: the text changes, then OnTextChanged(box, true)."""
        self.g.MOCK_EDITBOX_USER_EDIT(box, text)

    def editbox_click(self, box) -> None:
        """A left click: focus, caret placement (selection cleared), then OnMouseUp."""
        self.g.MOCK_EDITBOX_CLICK(box)

    def editbox_key(self, box, key: str, ctrl: bool = False) -> None:
        """OnKeyDown(box, key) with `IsControlKeyDown()` answering `ctrl`."""
        self.g.MOCK_EDITBOX_KEY(box, key, ctrl)

    def editbox_escape(self, box) -> None:
        self.g.MOCK_EDITBOX_ESCAPE(box)

    def editbox_selection(self, box):
        """`(start, end)` of the box's selection, or None."""
        r = self.g.MOCK_EDITBOX_SELECTION(box)
        return tuple(r) if isinstance(r, tuple) else None

    def set_pointer(self, x: float, y: float) -> None:
        """`GetCursorPosition()` (the mouse pointer) answers `(x, y)` from here on."""
        self.g.MOCK_SET_CURSOR_POSITION(x, y)

    def set_minimap(self, cx: float, cy: float, width=None, height=None) -> None:
        """`Minimap:GetCenter()` answers `(cx, cy)`; optionally resize it."""
        self.g.MOCK_SET_MINIMAP(cx, cy, width, height)

    def tooltip_lines(self) -> list[str]:
        """The `GameTooltip` lines recorded since its last `SetOwner`, in order."""
        raw = self.g.GameTooltip._lines
        return [raw[i] for i in range(1, len(raw) + 1)]

    def choose_quest_reward(self, quest_id: int, choice_index: int,
                            item_link: str | None = None) -> None:
        """Pick a quest reward: stage the mock current quest + choice link, then CALL the
        global `GetQuestReward(choice_index)` directly so the addon's secure post-hook stashes
        the choice for the QUEST_TURNED_IN that follows (ADR 0096 amendment). It is a
        FUNCTION-CALL hook, not an event — like `buy_trainer_service`."""
        self.g.MOCK_SET_QUEST_CHOICE(quest_id, choice_index, item_link)
        self.g.GetQuestReward(choice_index)

    def quest_turned_in(self, quest_id: int, xp: int = 0, money: int = 0) -> None:
        """Fire QUEST_TURNED_IN(questID, xp, money) — one dated live turn-in (ADR 0096). The
        handler forwards the payload (like CHAT_MSG_LOOT) to append a `["quests"]["turnins"]`
        row."""
        self.fire("QUEST_TURNED_IN", quest_id, xp, money)

    # container layout setters (ADR 0333 harness addition 2) -----------------
    def set_bag_size(self, bag: int, size: int) -> None:
        """Model a SIZED-BUT-EMPTY container (or one that shrinks back to 0 slots on a
        later visit): `MOCK_SET_BAG_ITEM` only ever bumps a container's size UP to a
        stocked slot's index, so a container with no stocked slot at all — the bank's
        just-opened main grid before its contents stream in, or one that goes stale/
        unreadable on a later visit — needs this explicit setter to report a size other
        than the harness's own 0 default."""
        self.g.MOCK_SET_BAG_SIZE(bag, size)

    # consumable-use ledger (ADR 0122) --------------------------------------
    def stock_consumable(self, item_id: int, spell_id: int, *, item_name: str,
                         spell_name: str | None = None, bag: int = 0, slot: int = 1,
                         stack: int = 1, arm: str = "both") -> None:
        """Put a usable consumable in a bag slot and register its use-spell + display name,
        so a cache rebuild (`bag_update()` / `login()`) maps `spell_id -> item_id` (ADR
        0122). Register the item BEFORE firing the rebuild. `arm` (ADR 0352 H2): "both"
        (default) registers the legacy `GetItemSpell`/`GetItemInfo` AND the modern
        `C_Item.GetItemSpell`/`C_Item.GetItemInfo` answers (the name is identical on both);
        "legacy" or "modern" registers one arm only."""
        link = "|Hitem:%d:0|h[%s]|h" % (item_id, item_name)
        self.g.MOCK_SET_BAG_ITEM(bag, slot, item_id, stack, link)
        if arm in ("both", "legacy"):
            self.g.MOCK_SET_ITEM_SPELL(item_id, spell_id, spell_name or item_name)
            self.g.MOCK_SET_ITEM_NAME(item_id, item_name)
        if arm in ("both", "modern"):
            self.g.MOCK_SET_ITEM_SPELL_MODERN(item_id, spell_id, spell_name or item_name)
            self.g.MOCK_SET_ITEM_INFO_MODERN(item_id, item_name, None)

    def set_item_spell_nothing(self, item_id: int, arm: str = "both") -> None:
        """ADR 0352 H2: make `arm` ("modern" | "legacy" | "both") answer NOTHING for the item's
        use-spell (the lookup's `MayReturnNothing` case)."""
        for a in (("modern", "legacy") if arm == "both" else (arm,)):
            self.g.MOCK_CLEAR_ITEM_SPELL(item_id, a)

    def set_item_spell_error(self, item_id: int, arm: str) -> None:
        """ADR 0352 H2: make `arm` ("modern" | "legacy") RAISE when asked for the item's use-spell."""
        self.g.MOCK_SET_ITEM_SPELL_FAIL(item_id, arm)

    def register_non_usable_item(self, item_id: int, *, item_name: str, bag: int = 0,
                                 slot: int = 1, stack: int = 1) -> None:
        """Stock a bag item that has NO use-spell (GetItemSpell returns nil) — a regular
        (non-consumable) bag item the cache must NOT record (ADR 0122 gotcha 2)."""
        link = "|Hitem:%d:0|h[%s]|h" % (item_id, item_name)
        self.g.MOCK_SET_BAG_ITEM(bag, slot, item_id, stack, link)
        self.g.MOCK_SET_ITEM_NAME(item_id, item_name)

    def bag_update(self) -> None:
        """Fire BAG_UPDATE_DELAYED — the spellId→itemId cache-refresh trigger (ADR 0122)."""
        self.fire("BAG_UPDATE_DELAYED")

    # ADR 0352 H4: pure bag-state mutators — NO event fires; follow with `bag_update()`.
    def set_bag_count(self, bag: int, slot: int, count: int) -> None:
        """Set the stack count of the item already in `(bag, slot)`."""
        self.g.MOCK_SET_BAG_COUNT(bag, slot, count)

    def consume(self, item_id: int, n: int = 1) -> None:
        """Take `n` units of `item_id` from the carried stacks (lowest bag/slot first),
        clearing a slot that reaches 0. No event."""
        self.g.MOCK_CONSUME(item_id, n)

    def use_item(self, spell_id, *, unit: str = "player",
                 cast_guid: str = "Cast-3-0-0-0-0-0000000000", cast_bar_id=None) -> None:
        """Fire one UNIT_SPELLCAST_SUCCEEDED(unit, castGUID, spellID, castBarID) — the
        player's own cast (ADR 0352 H3; replaces the combat-log SPELL_CAST_SUCCESS this
        helper fired under ADR 0122, now `combat_log_cast`). Stock the item and rebuild the
        cache first, else the spell id has no candidate."""
        self.fire("UNIT_SPELLCAST_SUCCEEDED", unit, cast_guid, spell_id, cast_bar_id)

    def combat_log_cast(self, spell_id: int, src_guid: str | None = None,
                        spell_name: str | None = None) -> None:
        """Fire one COMBAT_LOG_EVENT_UNFILTERED SPELL_CAST_SUCCESS (ADR 0122's retired
        trigger, kept for specs proving the combat log no longer feeds the consumable
        ledger). `src_guid` defaults to the player's own GUID."""
        if src_guid is None:
            src_guid = self.g.UnitGUID("player")
        self.g.MOCK_CAST_SUCCESS(src_guid, spell_id, spell_name)
        self.fire("COMBAT_LOG_EVENT_UNFILTERED")

    def consumables(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["consumables"]`` append-only use-event array as a Python list
        in key order (ADR 0122). parse_file yields the bare array as {1:…, 2:…}; flatten to a
        list. Empty if no item-use has been captured yet. Mirrors `loot()` / `deaths()`."""
        raw = self.char(realm, name).get("consumables")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # crafting reagent-consumption capture (ADR 0121) ------------------------
    def open_tradeskill(self, profession: str, recipes: list[dict],
                        selection: int | None = 1) -> None:
        """Open a TradeSkill (Profession) frame with `recipes` and `selection` selected
        (ADR 0121, primary path). Each recipe dict is
        ``{product_id, product_qty, reagents=[{id, qty}]}`` (product_name / name optional).
        Product + reagent item links are synthesized from the ids so ``itemIdFromLink``
        resolves them. `selection` (1-based) is the SELECTED recipe index; pass ``None`` to
        model an open-but-nothing-selected frame. Leaving this uncalled = frame closed (all
        getters return nil)."""
        self.g.MOCK_OPEN_TRADESKILL(profession, selection)
        self._load_recipes(recipes, self.g.MOCK_TRADESKILL_RECIPE,
                           self.g.MOCK_TRADESKILL_REAGENT)

    def open_craft(self, profession: str, recipes: list[dict],
                   selection: int | None = 1) -> None:
        """Open a legacy Craft frame (Classic Enchanting fallback path, ADR 0121) — the
        parallel of ``open_tradeskill`` reading the ``GetCraft*`` API family.

        ADR 0269 D4 recipe-dict schema (distinct from ``open_tradeskill``'s): each dict is
        ``{"spell_id": <int, REQUIRED>, "product_id"?: <int>, "name"|"product_name"?: <str>,
        "product_qty"?: <int>, "reagents"?: [{"id", "qty", "name"?}, …]}``.

        ``spell_id`` is REQUIRED — raise loudly if a recipe dict omits it, so a silent
        0-fallback can't quietly re-open the exact capture gap this ADR closes.
        ``product_id`` is now OPTIONAL: all five live-probed Craft recipes create no item,
        and the pre-0269 harness could not express a pure enchant at all. ``name`` (or the
        legacy ``product_name``) is the display text baked into the synthesized enchant
        link's ``[…]`` body and into ``GetCraftInfo``'s name return — it is NOT derived
        from ``product_id`` (``GetCraftItemLink`` ignores ``product_id`` entirely; see the
        Lua prelude)."""
        self.g.MOCK_OPEN_CRAFT(profession, selection)
        for i, r in enumerate(recipes, start=1):
            if "spell_id" not in r:
                raise KeyError(
                    "open_craft() recipe dict missing required 'spell_id' (ADR 0269 D4) — "
                    "a silent 0-fallback would re-open the exact capture gap this ADR closes")
            spell_id = r["spell_id"]
            name = r.get("name", r.get("product_name", "Recipe"))
            product_id = r.get("product_id")
            plink = self._link(product_id, name) if product_id is not None else None
            self.g.MOCK_CRAFT_RECIPE(i, plink, r.get("product_qty", 1), spell_id, name)
            for g in r.get("reagents", []):
                self.g.MOCK_CRAFT_REAGENT(i, self._link(g["id"], g.get("name", "Reagent")),
                                         g["qty"])

    def craft_recipe_link_call_count(self) -> int:
        """How many times the mock's ``GetCraftRecipeLink`` has been invoked since
        ``load_addon()`` (ADR 0269 D4 point 4). Load-bearing regression guard for D1
        ("the ``GetCraftRecipeLink`` call is deleted, not kept as a fallback"): because the
        API is unconditionally nil, no return-value assertion could ever detect a future
        re-introduced ``... or spellIdFromLink(GetCraftRecipeLink(i))`` fallback — only a
        call-count spy can. Mirrors ``chat_logging_calls()``."""
        return int(self.g.MOCK.craftRecipeLinkCalls)

    @staticmethod
    def _link(item_id: int, item_name: str) -> str:
        return "|Hitem:%d:0|h[%s]|h" % (item_id, item_name)

    def _load_recipes(self, recipes, set_recipe, add_reagent) -> None:
        for i, r in enumerate(recipes, start=1):
            plink = self._link(r["product_id"], r.get("product_name", "Product"))
            set_recipe(i, plink, r.get("product_qty", 1))
            for g in r.get("reagents", []):
                add_reagent(i, self._link(g["id"], g.get("name", "Reagent")), g["qty"])

    def craft(self, spell_id: int = 0, unit: str = "player") -> None:
        """Fire UNIT_SPELLCAST_SUCCEEDED(unit, castGUID, spellID) — a completed cast (ADR
        0121, signature/body rewritten by ADR 0268 D1). The handler gates on
        ``unit == "player"``, then reads the live profession (``GetTradeSkillLine()``,
        falling back to ``GetCraftDisplaySkillLine()``); ``spell_id`` is now emitted
        VERBATIM as the row's ``spellId`` (no frame/selection read, no product/reagent
        resolution — that is ingest's job against the seeded spell map)."""
        self.fire("UNIT_SPELLCAST_SUCCEEDED", unit, "Cast-1", spell_id)

    def crafts(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["crafts"]`` append-only craft-event array as a Python list in
        key order (ADR 0121/0268). parse_file yields the bare array as {1:…, 2:…}; flatten
        to a list. Empty if no craft has been captured yet. Post-ADR-0268 each entry is
        exactly ``{ts, spellId, profession}``. Mirrors ``consumables()`` / ``loot()``."""
        raw = self.char(realm, name).get("crafts")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def seed_crafts(self, entries: list[dict], realm: str = DEFAULT_REALM,
                    name: str = "Bob") -> None:
        """Inject ``entries`` directly into the char record's ``["crafts"]`` array,
        bypassing the normal ``craft()``-driven emit path entirely (mirrors
        ``seed_open_run``). Lets a spec stage pre-existing legacy-shaped (``{ts,
        profession, productId, productQty, reagents}``) or ``UNKNOWN``-profession craft
        rows as pre-existing poisoned SavedVariables state — the v50 ``PLAYER_LOGIN``
        prune migration's input (ADR 0268)."""
        rec = self._char_shell(realm, name)
        rec["crafts"] = self._py_to_lua(entries)

    def seed_recipes(self, recipes: dict, realm: str = DEFAULT_REALM,
                     name: str = "Bob") -> None:
        """Inject ``recipes`` directly into the char record's ``["recipes"]`` map,
        bypassing ``captureRecipes()`` entirely (mirrors ``seed_crafts``). Lets a spec
        stage a stale pre-existing profession entry (e.g. ``{"UNKNOWN": {...}}``) the
        ``PLAYER_LOGIN`` self-heal must remove, independent of whichever recipe-capture
        path is (or isn't yet) guarded (ADR 0038/0268)."""
        rec = self._char_shell(realm, name)
        rec["recipes"] = self._py_to_lua(recipes)

    def seed_recipe_section(self, profession: str, ts: int, known: list[dict], *,
                            profession_id: int | None = None,
                            realm: str = DEFAULT_REALM, name: str = "Bob") -> None:
        """Write ONE ``["recipes"][profession]`` section verbatim (ADR 0443), leaving the
        char's other sections alone: ``{ts, known=[{spell,item,name}, ...]}`` plus a
        ``professionID`` key ONLY when ``profession_id`` is given. Callable after load and
        before the event under test (a pre-v112 section is one seeded without an id)."""
        rec = self._char_shell(realm, name)
        if lua_type(rec["recipes"]) != "table":
            rec["recipes"] = self.lua.table()
        section = {"ts": ts, "known": known}
        if profession_id is not None:
            section["professionID"] = profession_id
        rec["recipes"][profession] = self._py_to_lua(section)

    def seed_character_shell(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> None:
        """Ensure a bare character record exists for ``(realm, name)`` with NO facet data
        at all — models an account character already present in the SavedVariables file
        (has logged in before) but with no ``["crafts"]`` section yet (e.g. has never
        crafted). Thin wrapper over ``_char_shell`` that writes nothing further, unlike
        ``seed_crafts``/``seed_recipes``. Used to prove the v50 crafts-prune walk SKIPS a
        craft-less character without erroring, once that walk becomes account-wide (ADR
        0268 Purge)."""
        self._char_shell(realm, name)

    def recipes(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["recipes"]`` latest-wins map (ADR 0038), keyed by profession
        name, each value ``{ts, known=[{spell,item,name}, ...]}`` with ``known`` flattened
        to a Python list in slot order (parse_file yields it as {1:…, 2:…}). ``None`` if
        the section was never written. Mirrors ``questlog()``'s nested-array flattening."""
        raw = self.char(realm, name).get("recipes")
        if not isinstance(raw, dict):
            return None
        out = {}
        for prof, prof_entry in raw.items():
            if not isinstance(prof_entry, dict):
                continue
            prof_entry = dict(prof_entry)
            known = prof_entry.get("known")
            if isinstance(known, dict):
                prof_entry["known"] = [known[k] for k in sorted(known)]
            else:
                prof_entry["known"] = []
            out[prof] = prof_entry
        return out

    def open_tradeskill_ui(self, profession: str | None,
                          recipes: list[dict] | None = None) -> None:
        """Open the MODERN ``C_TradeSkillUI`` recipe-enumeration frame (ADR 0038's unified
        path; ADR 0268 D4 guard target) — independent of ``open_tradeskill()``'s legacy
        ``GetTradeSkillLine()``/selection model. ``recipes`` is a list of ``{"recipe_id",
        "learned"?, "name"?, "profession_id"?}``; each recipe's product link is left
        unmocked (``GetRecipeItemLink`` is not defined), so a captured ``item`` defaults to
        0. ``profession=None`` models the frame closed/not-ready (``GetTradeSkillLine()``
        answers a nil profession). ``profession_id`` (ADR 0331 D3 amendment) stages the
        recipe's OWNING profession id for ``C_TradeSkillUI.IsRecipeInSkillLine`` — models
        the measured stale-list defect when it disagrees with the currently-staged base
        profession (``set_base_profession_info``); omitted, the recipe is treated as owned
        by whichever profession is CURRENTLY staged there, so every pre-amendment call site
        that never passes it is unaffected."""
        payload = [
            {"id": r["recipe_id"], "learned": r.get("learned", True),
             "name": r.get("name", "Recipe"), "professionId": r.get("profession_id")}
            for r in (recipes or [])
        ]
        self.g.MOCK_OPEN_TRADESKILLUI(profession, self._py_to_lua(payload))

    def close_tradeskill_ui(self) -> None:
        """Close the modern ``C_TradeSkillUI`` frame (``GetTradeSkillLine()`` -> nil
        profession afterward)."""
        self.g.MOCK_CLOSE_TRADESKILLUI()

    def set_trade_skill_window_kind(self, *, linked=False, guild=False, npc=False) -> None:
        """Stage what ``C_TradeSkillUI.IsTradeSkillLinked`` / ``IsTradeSkillGuild`` /
        ``IsNPCCrafting`` answer (ADR 0443 D1). A value is one return, or a tuple staging
        several returns verbatim (``(False, "Someone")``, ``(True, None)``). Absence of an
        accessor is modelled with ``drop_api``."""
        for kind, value in (("linked", linked), ("guild", guild), ("npc", npc)):
            vals = value if isinstance(value, tuple) else (value,)
            self.g.MOCK_SET_TS_WINDOW_KIND(kind, *vals)

    def trade_skill_show(self) -> None:
        """Fire TRADE_SKILL_SHOW — the ADR 0038 recipe-capture trigger for the TradeSkill
        (Profession) frame family (both the modern ``C_TradeSkillUI`` and legacy
        ``GetNumTradeSkills`` paths)."""
        self.fire("TRADE_SKILL_SHOW")

    def trade_skill_data_source_changed(self) -> None:
        """Fire TRADE_SKILL_DATA_SOURCE_CHANGED (ADR 0331 D3 amendment): the event that
        carries the CORRECT recipe list for the now-open profession, measured to arrive
        after TRADE_SKILL_SHOW's stale one. A plain event name — dispatch is the generic
        ``fire()`` mechanism, a no-op today since the addon does not yet register it."""
        self.fire("TRADE_SKILL_DATA_SOURCE_CHANGED")

    def is_recipe_in_base_skill_line_call_count(self) -> int:
        """How many times the mock's ``C_TradeSkillUI.IsRecipeInBaseSkillLine`` has been
        invoked since ``load_addon()`` (ADR 0331 D3 amendment: measured false for every
        recipe and explicitly "not used"). Mirrors ``craft_recipe_link_call_count()``."""
        return int(self.g.MOCK.isRecipeInBaseSkillLineCalls)

    def craft_show(self) -> None:
        """Fire CRAFT_SHOW — the ADR 0038 recipe-capture trigger for the legacy Craft
        frame (Enchanting)."""
        self.fire("CRAFT_SHOW")

    # item-destroy capture (ADR 0125, split confirm/commit by ADR 0268 D2) ---
    def set_cursor(self, info_type: str, item_id: int | None = None, name: str = "Item") -> None:
        """Stage a NON-item cursor object (``"money"``, ``"spell"``, ...) with no source slot
        (ADR 0351 H8). ``GetCursorInfo()`` answers at most three values; there is no count
        argument, so a spec cannot supply a fourth return."""
        link = None if item_id is None else "|Hitem:%d:0|h[%s]|h" % (item_id, name)
        self.g.MOCK_SET_CURSOR(info_type, item_id, link)

    def clear_cursor(self) -> None:
        """Empty the mock cursor silently (no event, no hook): test setup only."""
        self.g.MOCK_CLEAR_CURSOR()

    def put_in_bag(self, bag: int, slot: int, item_id: int, name: str, count: int) -> None:
        """Stock one bag slot (ADR 0351 H3)."""
        self.g.MOCK_SET_BAG_ITEM(bag, slot, item_id, count,
                                 "|Hitem:%d:0|h[%s]|h" % (item_id, name))

    def clear_bag_slot(self, bag: int, slot: int) -> None:
        b = self.g.MOCK.bags[bag]
        if b is not None:
            b.slots[slot] = None

    def bag_stack(self, bag: int, slot: int):
        """The live stack count in a bag slot, or None when empty (the client raises there)."""
        ok, n = self.lua.eval(
            "function(b,s) return pcall(C_Item.GetStackCount, {_bag=b,_slot=s}) end")(bag, slot)
        return n if ok else None

    def pickup(self, bag: int, slot: int) -> None:
        """``C_Container.PickupContainerItem(bag, slot)``: loads an empty cursor, or puts
        down / merges / swaps what the cursor holds (ADR 0351 H5)."""
        self.g.C_Container.PickupContainerItem(bag, slot)

    place = pickup

    def split(self, bag: int, slot: int, amount) -> None:
        """``C_Container.SplitContainerItem(bag, slot, amount)`` (ADR 0351 H6). No amount
        validation, by design."""
        self.g.C_Container.SplitContainerItem(bag, slot, amount)

    def confirm_delete(self) -> None:
        """Fire ``DELETE_ITEM_CONFIRM`` only: the cursor stays loaded (the dialog is open)."""
        self.fire("DELETE_ITEM_CONFIRM")

    def accept_delete(self) -> None:
        """The dialog's OnAccept for a mouse destroy: ``DeleteCursorItem()``."""
        self.g.DeleteCursorItem()

    def delete_cursor_item(self) -> None:
        """Alias of ``accept_delete`` (the call the addon's post-hook wraps)."""
        self.g.DeleteCursorItem()

    def cancel_delete(self) -> None:
        """The dialog's OnCancel: ``ClearCursor()``."""
        self.g.ClearCursor()

    def cursor_info(self):
        """Exactly what ``GetCursorInfo()`` answers: a tuple, or None for an empty cursor."""
        r = self.g.GetCursorInfo()
        if r is None:
            return None
        return tuple(r) if isinstance(r, tuple) else (r,)

    def raw_load_cursor(self, item_id: int, count: int, source=None, event: bool = True,
                        name: str = "Item", old_cursor_type: int = 0) -> None:
        """Load the cursor WITHOUT a hooked call (ADR 0351 H10): with or without the
        ``CURSOR_CHANGED(false, 1, old_cursor_type, 0)`` event, and with a ``(bag, slot)``
        source (which is stocked with ``count``) or none (no ItemLocation)."""
        bag, slot = source if source else (None, None)
        self.g.MOCK_RAW_LOAD_CURSOR(item_id, "|Hitem:%d:0|h[%s]|h" % (item_id, name), count,
                                    bag, slot, event, old_cursor_type)

    def set_cursor_location(self, bag, slot, mode: str = "bag") -> None:
        """Re-point the cursor's ItemLocation. ``mode`` ``"equip"``: GetBagAndSlot answers
        nothing; ``"none"``: ``C_Cursor.GetCursorItem()`` answers nil."""
        self.g.MOCK_SET_CURSOR_LOCATION(bag, slot, mode)

    def set_cursor_identity(self, item_id: int, name: str = "Item") -> None:
        self.g.MOCK_SET_CURSOR_IDENTITY(item_id, "|Hitem:%d:0|h[%s]|h" % (item_id, name))

    def mute_cursor_events(self, muted: bool = True) -> None:
        """Silence (or restore) the CURSOR_CHANGED events the mocked cursor calls fire
        themselves, so a spec can run a hooked call or a DeleteCursorItem with NO event of its
        own (an escape hatch for "hook ran with no same-frame event" shapes)."""
        self.g.MOCK.muteCursor = bool(muted)

    def fire_cursor_changed(self, *payload) -> None:
        """Fire ``CURSOR_CHANGED`` with exactly this payload (none at all is allowed)."""
        self.g.MOCK_FIRE_CURSOR_CHANGED(*payload)

    def cursor_log(self) -> list[tuple]:
        """Ordered ``(kind, gt)`` log of every mocked ``CURSOR_CHANGED`` plus whatever a
        spec's own spy hooks append to ``MOCK.cursorLog``."""
        log = self.g.MOCK.cursorLog
        return [(log[i]["kind"], log[i]["gt"]) for i in range(1, len(log) + 1)]

    def cursor_events(self) -> list[tuple]:
        """Every ``CURSOR_CHANGED`` the mock fired, as its payload tuple."""
        log = self.g.MOCK.cursorLog
        out = []
        for i in range(1, len(log) + 1):
            e = log[i]
            if e["kind"] == "CURSOR_CHANGED":
                out.append(tuple(e["args"][k] for k in range(1, int(e["n"]) + 1)))
        return out

    # frame clock (ADR 0351 R1/H2) -----------------------------------------
    def set_gettime(self, x: float) -> None:
        self.g.MOCK_SET_GETTIME(x)

    # hearthstone cooldown (ADR 0393) ----------------------------------------
    def set_item_cooldown(self, item_id: int, start, duration, enable=1, *, secret=None,
                          raises: bool = False, nonnumeric=None) -> None:
        """Stage ``C_Container.GetItemCooldown(item_id)``'s ``(start, duration, enable)``.
        The string ``"secret"`` in any slot answers ``MOCK.SECRET_VALUE`` there; ``None`` answers
        nil. ``secret=`` ``"start"|"duration"|"enable"|"all"`` makes those slots the sentinel;
        ``nonnumeric=`` substitutes the duration with a string/table; ``raises=True`` makes the
        call raise. Unstaged ids answer ``(0, 0, 1)``."""
        S = self.g.MOCK.SECRET_VALUE
        vals = {"start": start, "duration": duration, "enable": enable}
        if nonnumeric is not None:
            vals["duration"] = (self._py_to_lua(nonnumeric) if isinstance(nonnumeric, dict)
                                else nonnumeric)
        for k in list(vals):
            if vals[k] == "secret" or secret == k or secret == "all":
                vals[k] = S
        entry = self.lua.table_from({"start": vals["start"], "duration": vals["duration"],
                                     "enable": vals["enable"], "raises": bool(raises)})
        self.g.MOCK_SET_ITEM_COOLDOWN(item_id, entry)

    def item_cooldown_calls(self) -> list[int]:
        """The item ids passed to ``C_Container.GetItemCooldown`` so far, in order."""
        calls = self.g.MOCK.itemCooldownCalls
        return [int(calls[i]) for i in range(1, len(calls) + 1)]

    def item_cooldown_reads(self) -> int:
        return len(self.item_cooldown_calls())

    def clear_item_cooldown_calls(self) -> None:
        self.g.MOCK.itemCooldownCalls = self.lua.table_from([])

    def set_bind_location(self, value, *, raises: bool = False) -> None:
        """Stage ``GetBindLocation()``: a string, ``None`` (nil) or ``"secret"`` (the sentinel)."""
        self.g.MOCK_SET_BIND_LOCATION(self.g.MOCK.SECRET_VALUE if value == "secret" else value,
                                      raises)

    def hearth(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict:
        """The character's ``["hearth"]`` section (ADR 0393) as a plain dict; ``{}`` when unwritten."""
        raw = self.char(realm, name).get("hearth")
        return dict(raw) if isinstance(raw, dict) else {}

    # item durability (ADR 0391) -----------------------------------------------
    _DURABILITY_WORN_SLOTS = range(1, 20)

    def _item_link(self, item_id: int) -> str:
        return "|cffffffff|Hitem:%d:0:0:0:0:0:0:0|h[Item %d]|h|r" % (item_id, item_id)

    def set_worn_durability(self, slot: int, cur, max, item_id: int | None = None,
                            cost=None) -> None:
        """Stage one worn slot: ``GetInventoryItemDurability(slot)`` -> ``(cur, max)`` (either may
        be ``None`` = nil, ``"secret"`` = the sentinel, or any junk value verbatim), the equipped
        item (``GetInventoryItemLink`` / ``GetInventoryItemID``) and the tooltip's ``repairCost``
        (``cost``; ``None`` = the field is absent, ``"secret"`` = the sentinel). ``item_id``
        defaults to ``1000 + slot`` when ``cur`` is given; ``cur=None, max=None`` with no
        ``item_id`` EMPTIES the slot. A slot with an ``item_id`` and ``cur=None`` is an equipped
        item without durability (a ring). No event."""
        if item_id is None and (cur is not None or max is not None):
            item_id = 1000 + slot
        self.g.MOCK_SET_WORN_DURABILITY(slot, self._taxi_val(cur), self._taxi_val(max))
        self.g.MOCK_SET_EQUIPPED_LINK(slot, None if item_id is None else self._item_link(item_id))
        self.g.MOCK_SET_INV_COST(slot, self._taxi_val(cost))

    def set_worn_durabilities(self, vec: dict, items: dict | None = None,
                              costs: dict | None = None) -> None:
        """Replace the WHOLE worn set: ``vec`` is ``{slot: (cur, max)}``; every other slot is
        emptied (answers nil, no item). ``items`` maps slot -> item id (default ``1000 + slot``),
        ``costs`` slot -> repairCost."""
        for slot in self._DURABILITY_WORN_SLOTS:
            if slot in vec:
                cur, mx = vec[slot]
                self.set_worn_durability(slot, cur, mx, (items or {}).get(slot),
                                         (costs or {}).get(slot))
            else:
                self.set_worn_durability(slot, None, None)

    def set_bag_durability(self, bag: int, slot: int, item_id: int, cur, max, cost=None) -> None:
        """Put `item_id` in a bag slot (``set_bag_item``) and stage
        ``C_Container.GetContainerItemDurability(bag, slot)`` -> ``(cur, max)`` (``None`` = nil)
        and ``C_TooltipInfo.GetBagItem(bag, slot).repairCost``. No event."""
        self.set_bag_item(bag, slot, item_id)
        self.g.MOCK_SET_BAG_DURABILITY(bag, slot, self._taxi_val(cur), self._taxi_val(max))
        self.g.MOCK_SET_BAG_COST(bag, slot, self._taxi_val(cost))

    def set_inventory_alert(self, index: int, status: int) -> None:
        """``GetInventoryAlertStatus(index)`` answers `status` (0 default, 1 yellow, 2 red)."""
        self.g.MOCK_SET_INV_ALERT(index, status)

    def set_repair_disabled(self, flag) -> None:
        """``C_GameRules.IsGameRuleActive(Enum.GameRule.RepairArmorDisabled)`` answers `flag`;
        ``None`` removes ``C_GameRules`` entirely (a client without the game-rule system)."""
        self.g.MOCK_SET_REPAIR_DISABLED(flag)

    def set_hardcore_active(self, value) -> None:
        """ADR 0465: stage ``C_GameRules.IsHardcoreActive()``. ``True``/``False`` answer that
        bool (and restore ``C_GameRules`` with the function present); ``"no_namespace"`` removes
        ``C_GameRules``; ``"no_function"`` keeps ``C_GameRules`` without the function;
        ``"raises"`` / ``"secret"`` / ``"string"`` / ``"number"`` model those bad answers;
        ``None`` answers nil. Callable between logins."""
        if value is True or value is False:
            self.g.MOCK_SET_HARDCORE("answer", value)
        elif value is None:
            self.g.MOCK_SET_HARDCORE("nil")
        elif value in ("no_namespace", "no_function", "raises", "secret", "string", "number"):
            self.g.MOCK_SET_HARDCORE(value)
        else:
            raise ValueError(f"set_hardcore_active: unknown mode {value!r}")

    def hardcore_calls(self) -> int:
        """How many times ``C_GameRules.IsHardcoreActive`` has been invoked since boot."""
        return int(self.g.MOCK.hardcoreCalls)

    def set_durability_loaded(self, flag: bool) -> None:
        """``False`` models the login window: every ``GetInventoryItemDurability`` answers nil
        even for staged values; ``True`` releases them."""
        self.g.MOCK.durabLoaded = bool(flag)

    def durability_api_reads(self) -> int:
        """Calls of ``GetInventoryItemDurability`` plus ``C_Container.GetContainerItemDurability``."""
        return int(self.g.MOCK.durabReads)

    def durability_bag_reads(self) -> list[tuple[int, int]]:
        """Every ``(bag, slot)`` ``C_Container.GetContainerItemDurability`` was asked, in order."""
        log = self.g.MOCK.durabBagLog
        return [(int(log[i][1]), int(log[i][2])) for i in range(1, len(log) + 1)]

    def durability(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["durability"]`` section as a plain dict (``worn``/``alerts`` keyed
        by integer slot / alert index, ``carried`` a list in order); ``None`` when unwritten."""
        raw = self.char(realm, name).get("durability")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        carried = raw.get("carried")
        if isinstance(carried, dict):
            out["carried"] = [dict(carried[k]) for k in sorted(carried)]
        return out

    def durability_log(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["durabilityLog"]`` ring as a list in key order; ``[]`` unwritten."""
        raw = self.char(realm, name).get("durabilityLog")
        if not isinstance(raw, dict):
            return []
        return [dict(raw[k]) for k in sorted(raw)]

    def advance_frame(self, dt: float = 0.5) -> None:
        self.g.MOCK_ADVANCE_FRAME(dt)
        self.g.MOCK_ADVANCE_FRAME_FLUSH()

    def replay_cursor_events(self, events: list[dict], item_names: dict[int, str]) -> None:
        """Drive one measured ``cursor_event_order`` sequence onto the mocks (ADR 0351 H12).
        Every row sets ``GetTime()`` to its recorded ``gt`` exactly. A ``CURSOR_CHANGED``
        row immediately followed, in the same frame, by a call row is skipped (the mock
        fires that event itself); a standalone one is fired verbatim."""
        calls = {"C_Container.PickupContainerItem", "C_Container.SplitContainerItem",
                 "DeleteCursorItem", "ClearCursor"}
        for i, e in enumerate(events):
            nxt = events[i + 1] if i + 1 < len(events) else None
            name = e["name"]
            self.set_gettime(e["gt"])
            if name == "CURSOR_CHANGED":
                if not (nxt and nxt["gt"] == e["gt"] and nxt["name"] in calls):
                    self.fire_cursor_changed(*e["args"])
            elif name == "DELETE_ITEM_CONFIRM":
                self.confirm_delete()
            elif name == "DeleteCursorItem":
                self.accept_delete()
            elif name == "ClearCursor":
                self.cancel_delete()
            elif name in ("C_Container.PickupContainerItem", "C_Container.SplitContainerItem"):
                bag, slot = e["args"][0], e["args"][1]
                loaded = e["cursor_item_after"][0]
                if loaded is None:
                    self.clear_bag_slot(bag, slot)       # a put-down into an empty slot
                else:
                    self.put_in_bag(bag, slot, loaded, item_names[loaded],
                                    e["source_slot_stack_after"])
                if name.endswith("PickupContainerItem"):
                    self.pickup(bag, slot)
                else:
                    self.split(bag, slot, e["args"][2])
            # StaticPopup_Show rows carry nothing the addon may read: ignored

    def destroyed(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["destroyed"]`` append-only destroy-event ring as a Python
        list in key order (ADR 0125/0268). parse_file yields the bare array as {1:…, 2:…};
        flatten to a list. Empty if no destroy has been committed yet. Mirrors
        ``crafts()``/``deaths()``."""
        raw = self.char(realm, name).get("destroyed")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # world group-formation capture (ADR 0128) ------------------------------
    def group_roster_update(self) -> None:
        """Fire GROUP_ROSTER_UPDATE — the group-composition change event (ADRs 0108/0128).
        Under ADR 0128 this is an always-on subscription: outside a party/raid instance it
        drives the world group-episode accumulator; during a dungeon run it refreshes the
        run roster (0108 preserved). Mutate the group first with ``add_unit`` /
        ``clear_group`` / ``set_raid`` and the zone with ``set_location(zone=…)``, then call
        this. (Only dispatches if the addon has the event registered — so the always-on
        registration is itself under test.)"""
        self.fire("GROUP_ROSTER_UPDATE")

    def group_sessions(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["groupSessions"]`` append-only world-episode array as a Python
        list in key order (ADR 0128). parse_file yields the bare array as {1:…, 2:…}; flatten
        to a list. Empty if no world group episode has been committed yet (the section is
        unwritten). Each entry's ``members`` sub-array reads back the same way ({1:…, 2:…}).
        Mirrors ``deaths()`` / ``consumables()`` / ``crafts()``."""
        raw = self.char(realm, name).get("groupSessions")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # guild/arena charter petition capture (ADR 0312) ------------------------
    def set_petition(self, *, petition_type: str, title: str, body_text: str = "...",
                      max_sigs: int, originator: str, is_originator: bool,
                      min_sigs: int) -> None:
        """Stage the next ``PETITION_SHOW``'s ``GetPetitionInfo()`` return -- the legacy
        7-value multi-return verified in-game 2026-08-28 (ADR 0312):
        ``petitionType, title, bodyText, maxSigs, originator, isOriginator, minSigs``.
        Keyword-only so a spec cannot silently swap ``max_sigs``/``min_sigs`` -- the
        highest-risk detail on this surface (a swapped read of return positions 4 and 7)."""
        self.g.MOCK_SET_PETITION(petition_type, title, body_text, max_sigs, originator,
                                  is_originator, min_sigs)

    def clear_petition(self) -> None:
        """Clear the staged petition so the next ``PETITION_SHOW`` reads a nil
        ``GetPetitionInfo()`` (the "unreadable info" edge, A17)."""
        self.g.MOCK_CLEAR_PETITION()

    def set_petition_arity(self, n: int) -> None:
        """Model a SHORT ``GetPetitionInfo()`` multi-return: only the first ``n`` of the 7
        positions carry a value: the rest read back nil (A18)."""
        self.g.MOCK_SET_PETITION_ARITY(n)

    def petition_api_absent(self) -> None:
        """Model a client build lacking the petition-read API entirely: nils
        ``GetPetitionInfo`` (A19)."""
        self.g.MOCK_PETITION_API_ABSENT()

    def petition_show(self) -> None:
        """Fire ``PETITION_SHOW`` -- the charter-solicitation frame opening (ADR 0312).
        Only dispatches if the addon has the event registered, so the STATIC
        (always-on) registration is itself under test (A0)."""
        self.fire("PETITION_SHOW")

    def sign_petition(self) -> None:
        """Call ``SignPetition()`` DIRECTLY -- NOT an event. There is no "you signed"
        event on the live client (ADR 0312 gotcha 1); the operator clicking Sign runs
        the global ``SignPetition()`` itself, and the addon's ``hooksecurefunc``
        post-hook is the mechanism under test."""
        self.g.SignPetition()

    def petition_closed(self) -> None:
        """Fire ``PETITION_CLOSED`` -- the charter-solicitation frame closing, signed or
        not (ADR 0312)."""
        self.fire("PETITION_CLOSED")

    def charters(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["charters"]`` append-only ring as a Python list in key
        order (ADR 0312). parse_file yields the bare array as {1:…, 2:…}; flatten to a
        list. Empty if no charter has been committed yet. Mirrors
        ``deaths()``/``crafts()``/``group_sessions()``."""
        raw = self.char(realm, name).get("charters")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # skill-up event stream (ADR 0116) --------------------------------------
    def set_skill(self, name: str, rank: int, max_rank: int = 300, *,
                  header: str = "Professions") -> None:
        """Upsert one skill line's rank/max under a localized header ("Professions" for
        primary professions, "Secondary Skills" for Cooking/First Aid/Fishing) the way the
        skill window exposes it (ADR 0116). Call again with a higher rank to model a ding the
        SKILL_LINES_CHANGED safety-net diff must detect. Leaving this uncalled = 0 skill lines
        (the pre-0116 login-cascade no-op)."""
        self.g.MOCK_SET_SKILL(header, name, rank, max_rank)

    def clear_skills(self) -> None:
        self.g.MOCK_CLEAR_SKILLS()

    def collapse_header(self, header: str) -> None:
        """Collapse a skill-window header so its child rows are HIDDEN from
        GetNumSkillLines/GetSkillLineInfo until the addon's walk calls ExpandSkillHeader —
        the live client's real collapsed-header behavior (ADR 0169). Set the header's lines
        with ``set_skill(..., header=<header>)`` first, then collapse it. A header defaults to
        EXPANDED, so a spec that never calls this sees the full skill list (pre-0169 behavior)."""
        self.g.MOCK_COLLAPSE_HEADER(header)

    def weapon_skills(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["weapon_skills"]`` latest-wins facet (ADR 0169): the lines under
        the "Weapon Skills" header, in the SAME name-keyed ``{<skill>: {rank, max}}`` shape as
        ``["skills"]``. Returns ``{}`` after a login with no Weapon Skills header (mirroring how
        ``["skills"]`` yields ``{}`` with no profession headers), or None if the section was
        never written. Read directly off the char record — the facet is a keyed MAP, not an
        append-only ring, so it reads back keyed by skill-name strings."""
        return self.char(realm, name).get("weapon_skills")

    def skill_up_message(self, skill: str, level: int) -> None:
        """Fire the enUS CHAT_MSG_SKILL skill-up line ("Your skill in <skill> has increased
        to <level>.") — the PRIMARY skill-event capture path (ADR 0116). Dispatches through
        the real OnEvent only if the addon registered CHAT_MSG_SKILL (so the registration is
        itself under test). For a non-enUS / non-matching line use the raw
        ``fire("CHAT_MSG_SKILL", verbatim)`` escape hatch."""
        self.fire("CHAT_MSG_SKILL", "Your skill in %s has increased to %d." % (skill, level))

    def skill_lines_changed(self) -> None:
        """Fire SKILL_LINES_CHANGED — the SAFETY-NET trigger (ADR 0116): the addon diffs the
        current skill snapshot against last-known ranks and appends a skill event for any gain
        not already captured by the chat handler this tick. Mutate a rank with ``set_skill``
        first. (Also the ADR 0031/0036 latest-wins snapshot refresh — unchanged.)"""
        self.fire("SKILL_LINES_CHANGED")

    def skill_events(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["skill_events"]`` append-only per-point skill-up ring as a
        Python list in key order (ADR 0116). parse_file yields the bare array as {1:…, 2:…};
        flatten to a list. Empty if no skill-up has been captured yet. Each entry is
        ``{ts, skill, level}``. Mirrors ``loot()`` / ``levelups()`` / ``group_sessions()``."""
        raw = self.char(realm, name).get("skill_events")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # known flight points (ADR 0127) ----------------------------------------
    def set_taxi_nodes(self, nodes: list[dict], *, modern_order: list[int] | None = None) -> None:
        """Set the taxi-node list the map exposes on the NEXT ``taximap_opened()`` (ADR
        0127). ``nodes`` is a list of ``{"name": <str>, "type": <str>}`` where ``type`` is
        ``"CURRENT"`` (where the character stands), ``"REACHABLE"`` (directly flyable /
        known), or ``"NONE"`` (multi-hop-only waypoint). This REPLACES the current list,
        modelling ONE continent's visible set — the live API only exposes the current
        continent per open, so drive cross-continent accumulation by calling this again with
        a DISJOINT set before a second ``taximap_opened()``. Pass ``[]`` to model the
        map-closed read (``NumTaxiNodes()`` == 0), which must NOT clear the accumulated set."""
        self.g.MOCK_CLEAR_TAXI_NODES()
        for n in nodes:
            self.g.MOCK_ADD_TAXI_NODE(self._taxi_val(n["name"]), n.get("type"),
                                      self._taxi_val(n.get("cost")))
        # ADR 0336 (taxi ledger): a node may also carry ``cost`` (copper TaxiNodeCost(i) answers;
        # None answers nil, "secret" answers the secret value) and ``node_id`` (the modern list's
        # nodeID). When any node has a node_id the modern list C_TaxiMap.GetAllTaxiNodes answers is
        # built as {nodeID, name, slotIndex = 1-based list position, state} per node (state 0 on
        # CURRENT, 2 on REACHABLE, 3 otherwise); ``modern_order`` (a list of slot indices)
        # permutes the array so list order differs from slot order. Otherwise it answers {}.
        entries = []
        if any("node_id" in n for n in nodes):
            state = {"CURRENT": 0, "REACHABLE": 2}
            for i, n in enumerate(nodes, start=1):
                if "node_id" not in n:
                    continue
                entries.append({"nodeID": n["node_id"], "name": n["name"], "slotIndex": i,
                                "state": state.get(n.get("type"), 3)})
            if modern_order is not None:
                by_slot = {e["slotIndex"]: e for e in entries}
                entries = [by_slot[i] for i in modern_order if i in by_slot]
        self.set_taxi_modern(entries)

    def _taxi_val(self, v):
        """A taxi mock value: the string ``"secret"`` becomes ``MOCK.SECRET_VALUE``."""
        return self.g.MOCK.SECRET_VALUE if v == "secret" else v

    def set_taxi_modern(self, entries) -> None:
        """Set what ``C_TaxiMap.GetAllTaxiNodes`` answers (ADR 0336): a list of
        ``{"nodeID", "name", "slotIndex", "state"?}`` dicts in the ARRAY order given (any value
        may be ``"secret"``). ``[]`` answers an empty table. To model the accessor missing or
        raising use ``absent_api=("C_TaxiMap.GetAllTaxiNodes",)`` / ``set_taxi_api_error``."""
        tbl = self.lua.table()
        for i, e in enumerate(entries or [], start=1):
            tbl[i] = self.lua.table_from({k: self._taxi_val(v) for k, v in e.items()})
        self.g.MOCK_SET_TAXI_MODERN(tbl)

    def taximap_opened(self) -> None:
        """Fire TAXIMAP_OPENED — the flight-point snapshot trigger (ADR 0127). The addon
        iterates ``1..NumTaxiNodes()``, reading ``TaxiNodeName(i)`` / ``TaxiNodeGetType(i)``,
        and MERGES each node (keyed by name) into the accumulated ``["flightpoints"]`` map
        (never clears). Set the visible nodes first with ``set_taxi_nodes``. Dispatches
        through the real OnEvent only if the addon registered TAXIMAP_OPENED (so the
        registration is itself under test)."""
        self.fire("TAXIMAP_OPENED")

    # taxi ledger (ADR 0336) ---------------------------------------------------
    def take_taxi_node(self, slot) -> None:
        """Call the global ``TakeTaxiNode(slot)`` DIRECTLY so the addon's post-hook fires (a
        function-call hook, like ``buy_trainer_service``). ``slot`` may be anything (``None``,
        ``"secret"`` for the secret value). A Lua error from the hook propagates."""
        self.g.TakeTaxiNode(self._taxi_val(slot))

    def taxi_closed(self, times: int = 2) -> None:
        """Fire TAXIMAP_CLOSED ``times`` times (measured: twice per flight, and once at /reload
        and logout with no map open)."""
        for _ in range(times):
            self.fire("TAXIMAP_CLOSED")

    def control_lost(self) -> None:
        """Fire PLAYER_CONTROL_LOST (the takeoff, but also any stun or fear)."""
        self.fire("PLAYER_CONTROL_LOST")

    def control_gained(self) -> None:
        """Fire PLAYER_CONTROL_GAINED (the landing)."""
        self.fire("PLAYER_CONTROL_GAINED")

    # repair ledger (ADR 0336) -------------------------------------------------
    def set_repair_cost(self, cost, can_repair: bool = True, raises: bool = False) -> None:
        """What ``GetRepairAllCost()`` answers: ``(cost, can_repair)``. ``cost`` may be a number,
        ``None`` (nil), ``"secret"`` (the secret sentinel) or any other value verbatim (a string,
        a negative). ``raises=True`` makes the accessor raise on every call."""
        self.g.MOCK_SET_REPAIR_COST(self._taxi_val(cost), can_repair, raises)

    def set_money_secret(self, flag: bool = True) -> None:
        """Make ``GetMoney()`` answer the secret sentinel (``False`` restores the number)."""
        self.g.MOCK_SET_MONEY_SECRET(flag)

    def set_npc_guid(self, guid) -> None:
        """What ``UnitGUID("npc")`` answers (``None`` -> nil, ``"secret"`` -> the sentinel, any
        other value verbatim). Does not touch the group size."""
        self.g.MOCK_SET_NPC_GUID(self._taxi_val(guid))

    def repair_all_items(self) -> None:
        """Call the global ``RepairAllItems()`` DIRECTLY so the addon's post-hook fires. A Lua
        error from the hook propagates."""
        self.g.RepairAllItems()

    def repair_all_calls(self) -> int:
        """How many times the BASE ``RepairAllItems`` ran (proves the hook is a post-hook)."""
        return int(self.g.MOCK.repairCalls)

    def repair_api_reads(self) -> int:
        """How many ``GetRepairAllCost`` calls were made so far (the "inert means no reads" spec)."""
        return int(self.g.MOCK.repairReads)

    def player_money(self) -> None:
        """Fire PLAYER_MONEY (set the new balance with ``set_money`` first)."""
        self.fire("PLAYER_MONEY")

    def repair_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["repairLedger"]`` ring (ADR 0336) as a Python list in key order;
        empty when the section is unwritten."""
        raw = self.char(realm, name).get("repairLedger")
        if not isinstance(raw, dict):
            return []
        return [dict(raw[k]) for k in sorted(raw)]

    # vendor ledger (ADR 0337) -------------------------------------------------
    def set_merchant_item(self, index: int, item_id, price, stack_count=1, name: str = "Item",
                          extended_cost: bool = False) -> None:
        """Stage merchant row `index`: ``GetMerchantItemID(index)`` -> `item_id` and
        ``C_MerchantFrame.GetItemInfo(index)`` -> a table with `price` (copper per STACK),
        `stackCount` and `hasExtendedCost`. Any of `item_id` / `price` / `stack_count` may be
        ``None`` (nil) to model an unreadable row. Moves no money."""
        self.g.MOCK_SET_MERCHANT_ITEM(index, item_id, price, stack_count, name, extended_cost)

    def buy_merchant_item(self, index: int, quantity=1) -> None:
        """Call the global ``BuyMerchantItem(index, quantity)`` directly (the post-hook fires;
        no money moves, no event)."""
        self.g.BuyMerchantItem(index, quantity)

    def set_bag_item(self, bag: int, slot: int, item_id: int, count: int = 1, quality=1,
                     no_value: bool = False, link: str | None = None) -> None:
        """Stock one bag slot as ``C_Container.GetContainerItemInfo`` answers it: `itemID`,
        `stackCount`, `quality` and `hasNoValue` (quality 0 = poor/junk). No event."""
        link = link or "|Hitem:%d:0|h[Item %d]|h" % (item_id, item_id)
        self.g.MOCK_SET_BAG_ITEM(bag, slot, item_id, count, link, quality, no_value or None)

    def clear_bag_item(self, bag: int, slot: int) -> None:
        """Empty one bag slot (``GetContainerItemInfo`` -> nil)."""
        self.g.MOCK_CLEAR_BAG_ITEM(bag, slot)

    def set_item_sell_price(self, key, copper) -> None:
        """The 11th return of ``C_Item.GetItemInfo`` AND ``GetItemInfo`` for `key` (the first
        two returns are unchanged). `key` is an item id OR a link string, looked up verbatim by
        whatever argument the addon passes (ADR 0462 H-2: stage the link and the bare id to
        DIFFERENT prices to see which one a read used). ``None`` -> uncached (nil), ``"secret"``
        -> the secret sentinel, any other value (a string, 12.5, 0, -5, True) verbatim."""
        self.g.MOCK_SET_SELL_PRICE(key, self._taxi_val(copper))

    def item_info_calls(self) -> list:
        """The first argument of every ``C_Item.GetItemInfo`` call the addon has made so far, in
        call order (ADR 0462 H-1): an item id (int), a link string, or ``None`` for a nil
        argument. May hold name reads as well as price reads: assert on membership, not on the
        whole list, unless a spec stages the rest."""
        log = self.g.MOCK.itemInfoCalls
        out = []
        for i in range(1, int(log.n) + 1):
            v = log[i]
            out.append(int(v) if isinstance(v, float) and v.is_integer() else v)
        return out

    def reset_item_info_calls(self) -> None:
        """Forget the ``C_Item.GetItemInfo`` call log (ADR 0462 H-1)."""
        self.g.MOCK_RESET_ITEM_INFO_CALLS()

    def use_container_item(self, bag: int, slot: int) -> None:
        """Call ``C_Container.UseContainerItem(bag, slot)`` directly. As measured it does NOT
        remove the item from the bag and moves no money."""
        self.g.C_Container.UseContainerItem(bag, slot)

    def set_buyback_item(self, index: int, item_id, name: str, price, quantity,
                         link: str | None = None) -> None:
        """Stage buyback row `index`: ``GetBuybackItemInfo`` -> name, icon, `price`, `quantity`
        and ``GetBuybackItemLink`` -> `link` (default a real-shaped link built from `item_id`;
        pass ``link="garbage"`` for an unparseable one, `item_id=None` for a nil link)."""
        if link is None and item_id is not None:
            link = "|cff1eff00|Hitem:%d::::::::60:::::::|h[%s]|h|r" % (item_id, name)
        self.g.MOCK_SET_BUYBACK_ITEM(index, name, price, quantity, link)

    def buyback_item(self, index: int) -> None:
        """Call the global ``BuybackItem(index)`` directly (post-hook fires; no money moves)."""
        self.g.BuybackItem(index)

    def set_num_junk(self, n: int) -> None:
        """What ``C_MerchantFrame.GetNumJunkItems()`` answers."""
        self.g.MOCK_SET_NUM_JUNK(n)

    def sell_all_junk(self) -> None:
        """Call ``C_MerchantFrame.SellAllJunkItems()`` directly. Does not empty the bags."""
        self.g.C_MerchantFrame.SellAllJunkItems()

    def set_vendor_api_error(self, flag: bool = True) -> None:
        """Make every merchant / buyback / junk-count accessor RAISE (``False`` restores)."""
        self.g.MOCK_SET_VENDOR_ERR(flag)

    def vendor_api_reads(self) -> int:
        """Reads of the vendor accessors so far: GetMerchantItemID, C_MerchantFrame.GetItemInfo,
        GetBuybackItemInfo/Link, GetNumJunkItems and BOTH GetItemInfo arms. Diff it around the
        action under test (the item-info arms are also read by unrelated captures)."""
        return int(self.g.MOCK.vendorReads)

    def vendor_base_calls(self) -> dict:
        """How many times each BASE call ran (proves the ledger hooks are post-hooks)."""
        m = self.g.MOCK
        return {"buy": int(m.buyCalls), "use": int(m.useCalls),
                "buyback": int(m.buybackCalls), "junk": int(m.junkCalls)}

    def vendor_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["vendorLedger"]`` ring (ADR 0337) as a Python list in key order;
        empty when the section is unwritten."""
        raw = self.char(realm, name).get("vendorLedger")
        if not isinstance(raw, dict):
            return []
        return [dict(raw[k]) for k in sorted(raw)]

    # sent-mail ledger (ADR 0337) ----------------------------------------------
    def _mail_val(self, v):
        """A staged send-frame value: ``None`` -> the nil marker, ``"secret"`` -> the secret
        sentinel, anything else verbatim."""
        if v is None:
            return self.g.MOCK.mailNil
        return self._taxi_val(v)

    def stage_send_mail(self, money=0, cod=0, price=None, items=None, raises=False) -> None:
        """Stage the send frame the way ``GetSendMailMoney`` / ``GetSendMailCOD`` /
        ``GetSendMailPrice`` / ``GetSendMailItem(i)`` answer it. ``items`` is ``{slot:
        (item_id, count)}`` (an unlisted slot answers all nil); ``money`` / ``cod`` / ``price`` /
        an item id / a count may be ``None`` (nil) or ``"secret"``. ``price`` defaults to
        ``money + 30 * len(items)`` (a numeric ``money`` only). ``raises``: ``True`` makes every
        accessor raise; an iterable of names among ``"money"``, ``"cod"``, ``"price"``,
        ``"item"`` (every slot) and ``"item:<slot>"`` makes just those raise. The mock ``SendMail``
        does not clear the frame (the client does that at the confirm: see ``mail_send_success``)."""
        items = dict(items or {})
        if price is None:
            price = (money if isinstance(money, int) else 0) + 30 * len(items)
        slots = self.lua.table()
        for slot, (item_id, count) in items.items():
            slots[slot] = self.lua.table_from({1: self._mail_val(item_id), 2: self._mail_val(count)})
        names = ["all"] if raises is True else list(raises or ())
        self.g.MOCK_SET_SEND_MAIL(self._mail_val(money), self._mail_val(cod), self._mail_val(price),
                                  slots, self.lua.table_from({n: True for n in names}))

    def send_mail(self, recipient="Alice", subject="", body="") -> None:
        """Call the global ``SendMail(recipient, subject, body)`` directly (the post-hook fires;
        no event). ``recipient`` / ``subject`` may be ``None`` (nil) or ``"secret"``."""
        self.g.SendMail(self._taxi_val(recipient), self._taxi_val(subject), body)

    def send_mail_calls(self) -> list:
        """The ``(recipient, subject, body)`` of every call the BASE ``SendMail`` saw (proves the
        ledger hook is a post-hook)."""
        t = self.g.MOCK.mailSendCalls
        return [(t[i]["r"], t[i]["s"], t[i]["b"]) for i in sorted(t.keys())]

    def mail_sent_api_reads(self) -> int:
        """How many send-frame accessor calls were made so far (GetSendMailMoney, GetSendMailCOD,
        GetSendMailPrice, GetSendMailItem): the "inert means no reads" spec diffs it."""
        return int(self.g.MOCK.mailSentReads)

    def mail_send_success(self, full: bool = False) -> None:
        """The client confirms the send: it clears the send frame, then ``MAIL_SEND_SUCCESS``
        fires. ``full=True`` also fires the measured companions ``MAIL_SUCCESS``,
        ``PLAYER_MONEY`` and ``UI_INFO_MESSAGE`` 472 (the money change arrives AFTER the
        confirm)."""
        self.g.MOCK_MAIL_CLEAR_FRAME()
        self.fire("MAIL_SEND_SUCCESS")
        if full:
            self.fire("MAIL_SUCCESS")
            self.fire("PLAYER_MONEY")
            self.fire("UI_INFO_MESSAGE", 472, "Mail sent.")

    def mail_failed(self) -> None:
        """The client reports the send failed: it clears the send frame, then ``MAIL_FAILED``."""
        self.g.MOCK_MAIL_CLEAR_FRAME()
        self.fire("MAIL_FAILED")

    # received-mail confirmation (ADR 0399) -----------------------------------
    def inbox_clear_attachment(self, index: int, item_index: int) -> None:
        """The server hands over one attachment: slot ``(index, item_index)`` becomes a hole
        (``GetInboxItem`` answers nil, the header's itemCount no longer counts it). Header
        fields are untouched and the other attachments do not shift."""
        self.g.MOCK_CLEAR_INBOX_ITEM(index, item_index)

    def inbox_remove_mail(self, index: int) -> None:
        """Remove one mail from the inbox cache: every later mail shifts down one index."""
        self.g.MOCK_REMOVE_INBOX_MAIL(index)

    def inbox_set_days_left(self, index: int, days) -> None:
        """Rewrite one staged mail's ``daysLeft`` header (a later inbox packet's countdown)."""
        self.g.MOCK_SET_INBOX_DAYS_LEFT(index, days)

    def bag_add(self, item_id: int, qty: int, bag: int = 0, name: str = "Item") -> None:
        """Raise the carried count of ``item_id`` by ``qty`` with NO event (ADR 0404): stack onto
        the lowest (bag, slot) already holding the item, else the first free slot of ``bag``.
        Follow with ``bag_update()`` (or use ``deliver_item``)."""
        self.g.MOCK_BAG_ADD(item_id, qty, bag, name)

    def deliver_item(self, item_id: int, qty: int, name: str = "Item") -> None:
        """The server puts ``qty`` of ``item_id`` in the bags: ``bag_add`` then ONE
        BAG_UPDATE_DELAYED. The inbox is untouched and MAIL_INBOX_UPDATE does not fire."""
        self.bag_add(item_id, qty, name=name)
        self.fire("BAG_UPDATE_DELAYED")

    def carried(self, item_id: int) -> int:
        """The carried count of ``item_id`` summed over every mock container (ADR 0404)."""
        return int(self.g.MOCK_CARRIED(item_id))

    def get_money(self) -> int:
        """The mock ``GetMoney()`` balance in copper."""
        return int(self.g.MOCK.money)

    def confirm_collected(self, index: int | None = None, item_index: int | None = None, *,
                          bags: bool = True) -> None:
        """The server's honouring of a collect (ADR 0404 redefinition; before it the ack was an
        inbox-slot clear alone): clear the named attachment (every attachment of every mail when
        ``index`` is None; every attachment of that mail when ``item_index`` is None), and when
        ``bags`` deliver each cleared attachment's item and quantity to the carried bags BEFORE
        clearing it. Then fire BAG_UPDATE_DELAYED ONCE (only when ``bags`` and something was
        delivered), then MAIL_INBOX_UPDATE. ``bags=False`` is the old inbox-only behaviour."""
        if index is None:
            targets = [(i, j) for i in range(1, int(self.g.GetInboxNumItems()[0]) + 1)
                       for j in range(1, 17)]
        elif item_index is None:
            targets = [(index, j) for j in range(1, 17)]
        else:
            targets = [(index, item_index)]
        delivered = False
        for i, j in targets:
            if self.g.MOCK_TAKE_INBOX_ITEM(i, j, bool(bags)) and bags:
                delivered = True
        if delivered:
            self.fire("BAG_UPDATE_DELAYED")
        self.fire("MAIL_INBOX_UPDATE")

    def confirm_money(self, index: int | None = None, *, coalesce: bool = False) -> None:
        """The server pays the cash leg (ADR 0404): for the named mail (every staged mail with
        positive header money when ``index`` is None) the header money is added to the mock
        balance and zeroed, and PLAYER_MONEY fires once per mail in index order; with
        ``coalesce`` all the rises are added first and PLAYER_MONEY fires ONCE."""
        indexes = (range(1, int(self.g.GetInboxNumItems()[0]) + 1) if index is None
                   else [index])
        total = 0
        for i in indexes:
            paid = self.g.MOCK_CLEAR_INBOX_MONEY(i)
            if paid is None:
                continue
            paid = int(paid)
            if coalesce:
                total += paid
            else:
                self.set_money(self.get_money() + paid)
                self.fire("PLAYER_MONEY")
        if coalesce and total:
            self.set_money(self.get_money() + total)
            self.fire("PLAYER_MONEY")

    def change_money(self, delta: int, at: int | None = None) -> None:
        """Move the mock balance by ``delta`` copper and fire PLAYER_MONEY (ADR 0404); ``at``
        sets the clock first."""
        if at is not None:
            self.set_time(at)
        self.set_money(self.get_money() + delta)
        self.fire("PLAYER_MONEY")

    def mail_failed_item(self, item_id) -> None:
        """``MAIL_FAILED(itemID)``: the client refused a take (bag full). No send frame is
        cleared: ``mail_failed()`` is the send-failure path and stays as it is."""
        self.fire("MAIL_FAILED", item_id)

    def register_mail_collected(self, name: str = "cb", raise_error: bool = False) -> None:
        """Register ONE Lua spy under ``name`` with ``ns.RegisterMailCollected`` (a second
        call with the same name re-registers the SAME function object). Each call appends
        ``{record, mailReceivedLen, seq}`` to the per-name list, raising after recording when
        ``raise_error``."""
        spies = self.__dict__.setdefault("_mc_spies", {})
        if name not in spies:
            mk = self.lua.eval("""
function(g, name, raise_error)
    g.MOCK_MC = g.MOCK_MC or { seq = 0, calls = {} }
    local st = g.MOCK_MC
    st.calls[name] = st.calls[name] or {}
    return function(record)
        st.seq = st.seq + 1
        local copy = {}
        for k, v in pairs(record) do copy[k] = v end
        if type(record.invoice) == "table" then
            local inv = {}
            for k, v in pairs(record.invoice) do inv[k] = v end
            copy.invoice = inv
        end
        local n = 0
        for _, ch in pairs(g.Ironledger_CaptureDB and g.Ironledger_CaptureDB.chars or {}) do
            if ch.mailReceived and #ch.mailReceived > n then n = #ch.mailReceived end
        end
        local lst = st.calls[name]
        lst[#lst + 1] = { record = copy, mailReceivedLen = n, seq = st.seq }
        if raise_error then error("boom from " .. name) end
    end
end
""")
            spies[name] = (mk(self.g, name, bool(raise_error)), raise_error)
        self._ns.RegisterMailCollected(spies[name][0])

    def mail_collected_calls(self, name: str = "cb") -> list[dict]:
        """The calls the ``register_mail_collected(name)`` spy recorded, in call order, as
        ``{record: dict, mailReceivedLen: int, seq: int}``; ``record['invoice']`` is a list by
        positions 1..n (None for holes) or None."""
        st = self.g.MOCK_MC
        if st is None or st.calls[name] is None:
            return []
        out = []
        lst = st.calls[name]
        for i in range(1, len(lst) + 1):
            c = lst[i]
            rec = {}
            for k, v in c.record.items():
                if k == "invoice" and v is not None:
                    n = int(v["n"]) if v["n"] is not None else max(int(x) for x in v.keys() if x != "n")
                    v = [v[j] for j in range(1, n + 1)]
                rec[k] = v
            # A Lua nil field is an ABSENT key, so a record whose invoice / wasRead /
            # subject / sender is nil (ADR 0399 R4: "invoice is nil when there is no
            # invoice") would otherwise be missing the key; a spec pins `is None`.
            for k in ("index", "itemIndex", "ts", "sender", "subject", "itemId", "name", "qty",
                      "daysLeft", "wasRead", "money", "cod", "itemCount", "invoice"):
                rec.setdefault(k, None)
            out.append({"record": rec, "mailReceivedLen": int(c.mailReceivedLen),
                        "seq": int(c.seq)})
        return out

    def register_mail_money_collected(self, name: str = "cb", raise_error: bool = False) -> None:
        """Twin of ``register_mail_collected`` for ``ns.RegisterMailMoneyCollected`` (ADR 0404):
        ONE Lua spy per ``name``; each call appends ``{record, mailMoneyLen, seq}`` (the seq is
        shared with the item spies), raising after recording when ``raise_error``."""
        spies = self.__dict__.setdefault("_mmc_spies", {})
        if name not in spies:
            mk = self.lua.eval("""
function(g, name, raise_error)
    g.MOCK_MC = g.MOCK_MC or { seq = 0, calls = {} }
    local st = g.MOCK_MC
    local key = "money:" .. name
    st.calls[key] = st.calls[key] or {}
    return function(record)
        st.seq = st.seq + 1
        local copy = {}
        for k, v in pairs(record) do copy[k] = v end
        if type(record.invoice) == "table" then
            local inv = {}
            for k, v in pairs(record.invoice) do inv[k] = v end
            copy.invoice = inv
        end
        local n = 0
        for _, ch in pairs(g.Ironledger_CaptureDB and g.Ironledger_CaptureDB.chars or {}) do
            if ch.mailMoney and #ch.mailMoney > n then n = #ch.mailMoney end
        end
        local lst = st.calls[key]
        lst[#lst + 1] = { record = copy, mailMoneyLen = n, seq = st.seq }
        if raise_error then error("boom from " .. name) end
    end
end
""")
            spies[name] = mk(self.g, name, bool(raise_error))
        self._ns.RegisterMailMoneyCollected(spies[name])

    def mail_money_collected_calls(self, name: str = "cb") -> list[dict]:
        """The calls the ``register_mail_money_collected(name)`` spy recorded, in call order, as
        ``{record: dict, mailMoneyLen: int, seq: int}``; ``record['invoice']`` is a list by
        positions 1..n (None for holes) or None, and absent fields read None."""
        st = self.g.MOCK_MC
        key = "money:" + name
        if st is None or st.calls[key] is None:
            return []
        out = []
        lst = st.calls[key]
        for i in range(1, len(lst) + 1):
            c = lst[i]
            rec = {}
            for k, v in c.record.items():
                if k == "invoice" and v is not None:
                    n = int(v["n"]) if v["n"] is not None else max(int(x) for x in v.keys() if x != "n")
                    v = [v[j] for j in range(1, n + 1)]
                rec[k] = v
            for k in ("ts", "sender", "money", "subject", "cod", "daysLeft", "wasRead",
                      "invoice"):
                rec.setdefault(k, None)
            out.append({"record": rec, "mailMoneyLen": int(c.mailMoneyLen), "seq": int(c.seq)})
        return out

    def remove_attachments_max_send(self) -> None:
        """Nil the client constant ``ATTACHMENTS_MAX_SEND`` (a client that does not define it)."""
        self.g.ATTACHMENTS_MAX_SEND = None

    def mail_sent_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["mailSentLedger"]`` ring (ADR 0337) as a Python list in key order,
        each entry's ``items`` flattened to a list of dicts in key order; empty when unwritten."""
        raw = self.char(realm, name).get("mailSentLedger")
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            entry = dict(raw[k])
            if isinstance(entry.get("items"), dict):
                entry["items"] = [dict(entry["items"][i]) for i in sorted(entry["items"])]
            out.append(entry)
        return out

    # auction ledger (ADR 0337) ------------------------------------------------
    def make_item_location(self, item_id, link=None):
        """An opaque ItemLocation stand-in whose ``C_Item.GetItemID`` answers `item_id`
        (``None`` -> nil, ``"secret"`` -> the secret sentinel, any other value verbatim) and
        whose ``C_Item.GetItemLink`` answers `link` (same encoding; the default is no link)."""
        return self.g.MOCK_MAKE_ITEM_LOCATION(self._taxi_val(item_id), self._taxi_val(link))

    def set_item_location_link(self, location, link) -> None:
        """Change the link a staged location answers (``None`` clears it), modelling the item
        leaving the slot between the PostItem hook and AUCTION_HOUSE_AUCTION_CREATED."""
        location["_link"] = self._taxi_val(link)

    def set_item_link_error(self, flag: bool = True) -> None:
        """Make ``C_Item.GetItemLink`` raise (``False`` restores it)."""
        self.g.MOCK_SET_ITEM_LINK_ERROR(bool(flag))

    def post_item(self, location, duration, quantity, bid, buyout) -> None:
        """Call ``C_AuctionHouse.PostItem(itemLocation, duration, quantity, bid, buyout)``
        directly (the post-hook fires; no money moves, no event). Any argument may be ``None``
        (nil) or ``"secret"``."""
        v = self._taxi_val
        self.g.C_AuctionHouse.PostItem(location, v(duration), v(quantity), v(bid), v(buyout))

    def post_commodity(self, location, duration, quantity, unit_price) -> None:
        """Call ``C_AuctionHouse.PostCommodity(itemLocation, duration, quantity, unitPrice)``
        directly (the post-hook fires; no money moves, no event)."""
        v = self._taxi_val
        self.g.C_AuctionHouse.PostCommodity(location, v(duration), v(quantity), v(unit_price))

    def cancel_auction(self, auction_id) -> None:
        """Call ``C_AuctionHouse.CancelAuction(auctionID)`` directly (the post-hook fires; no
        event: a spec fires ``auction_canceled`` itself)."""
        self.g.C_AuctionHouse.CancelAuction(self._taxi_val(auction_id))

    def set_owned_auctions(self, rows) -> None:
        """What ``C_AuctionHouse.GetOwnedAuctions()`` answers: a list of owner-list rows in the
        measured shape (``{"auctionID", "itemKey": {"itemID", ...}, "quantity",
        "buyoutAmount", "timeLeftSeconds", "status"}``), nested dicts converted to Lua tables
        (a ``None`` field is absent)."""
        self.g.MOCK_SET_OWNED_AUCTIONS(self._py_to_lua(list(rows or [])))

    def auction_created(self, auction_id) -> None:
        """Fire ``AUCTION_HOUSE_AUCTION_CREATED(auctionID)``."""
        self.fire("AUCTION_HOUSE_AUCTION_CREATED", auction_id)

    def auction_error(self, code: int = 10) -> None:
        """Fire ``AUCTION_HOUSE_SHOW_ERROR(code)`` (10 is the measured ``DatabaseError``)."""
        self.fire("AUCTION_HOUSE_SHOW_ERROR", code)

    def auction_canceled(self, arg=111) -> None:
        """Fire ``AUCTION_CANCELED(arg)`` (measured 111 on 69913, the auction id on 69977, and
        0 or a bought auction's id after a purchase)."""
        self.fire("AUCTION_CANCELED", arg)

    def auction_notification(self, notification=4, text="", auction_id=None) -> None:
        """Fire ``AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION(notification, text, auctionID)``
        (ADR 0389 D1; type 4 is ``Enum.AuctionHouseNotification.AuctionSold``). Any argument may
        be ``None`` (a real Lua nil) or ``"secret"`` (the secret sentinel); everything else is
        passed verbatim (a float, a string)."""
        v = self._taxi_val
        self.fire("AUCTION_HOUSE_SHOW_FORMATTED_NOTIFICATION", v(notification), v(text),
                  v(auction_id))

    def set_mail_api_error(self, *names: str, flag: bool = True) -> None:
        """Make the named inbox readers RAISE (``GetInboxHeaderInfo``, ``GetInboxInvoiceInfo``;
        both when no name is given); ``flag=False`` restores them (ADR 0389: a reader error
        must never escape the collect hooks)."""
        for name in names or ("GetInboxHeaderInfo", "GetInboxInvoiceInfo"):
            self.g.MOCK_SET_MAIL_API_ERR(name, flag)

    def set_inbox_invoice(self, index: int, returns) -> None:
        """Stage what ``GetInboxInvoiceInfo(index)`` answers for an inbox mail already staged
        with ``set_inbox``: ``returns`` is the positional return tuple VERBATIM (``None``
        entries are nils, ``"secret"`` the secret sentinel). ``returns=None`` restores the
        measured invoice-less shape (three nils then four zeros), which every mail without a
        staged invoice answers."""
        if returns is None:
            self.g.MOCK_SET_INBOX_INVOICE(index, None)
            return
        t = self.lua.table()
        for i, v in enumerate(returns, start=1):
            if v is not None:
                t[i] = self._taxi_val(v)
        t["n"] = len(returns)
        self.g.MOCK_SET_INBOX_INVOICE(index, t)

    # auction purchases (ADR 0451) ---------------------------------------------
    def _secret_lua(self, obj):
        """Deep-convert a Python structure to Lua like ``_py_to_lua``, but the leaf string
        ``"secret"`` becomes the secret sentinel (a ``None`` dict value is absent)."""
        if obj == "secret" and isinstance(obj, str):
            return self.g.MOCK.SECRET_VALUE
        if isinstance(obj, dict):
            t = self.lua.table()
            for k, v in obj.items():
                if v is not None:
                    t[k] = self._secret_lua(v)
            return t
        if isinstance(obj, (list, tuple)):
            t = self.lua.table()
            for i, v in enumerate(obj, start=1):
                if v is not None:
                    t[i] = self._secret_lua(v)
            return t
        return obj

    def set_item_search_results(self, item_id: int, rows) -> None:
        """What ``GetNumItemSearchResults`` / ``GetItemSearchResultInfo`` answer for an item key
        whose ``itemID`` is `item_id`: a list of ``ItemSearchResultInfo``-shaped dicts
        (``{"auctionID", "itemKey": {...}, "quantity", "buyoutAmount", "owners": [..]}``), nested
        tables converted, a leaf ``"secret"`` the secret sentinel, a ``None`` field absent. A row
        may itself be a non-dict (``"junk"``), served verbatim."""
        self.g.MOCK_SET_ITEM_SEARCH_RESULTS(item_id, self._secret_lua(list(rows or [])))

    def item_search_results_updated(self, item_key) -> None:
        """Fire ``ITEM_SEARCH_RESULTS_UPDATED(itemKey)``: `item_key` is an ItemKey dict (a leaf
        ``"secret"`` is the sentinel), ``None`` (nil) or ``"secret"``."""
        self.fire("ITEM_SEARCH_RESULTS_UPDATED", self._secret_lua(item_key))

    def place_bid(self, auction_id, amount) -> None:
        """Call ``C_AuctionHouse.PlaceBid(auctionID, bidAmount)`` directly (the post-hook fires;
        no money moves, no event). Any argument may be ``None`` or ``"secret"``."""
        v = self._taxi_val
        self.g.C_AuctionHouse.PlaceBid(v(auction_id), v(amount))

    def start_commodities_purchase(self, item_id, quantity) -> None:
        """Call ``C_AuctionHouse.StartCommoditiesPurchase(itemID, quantity)`` directly."""
        v = self._taxi_val
        self.g.C_AuctionHouse.StartCommoditiesPurchase(v(item_id), v(quantity))

    def confirm_commodities_purchase(self, item_id, quantity) -> None:
        """Call ``C_AuctionHouse.ConfirmCommoditiesPurchase(itemID, quantity)`` directly."""
        v = self._taxi_val
        self.g.C_AuctionHouse.ConfirmCommoditiesPurchase(v(item_id), v(quantity))

    def cancel_commodities_purchase(self) -> None:
        """Call ``C_AuctionHouse.CancelCommoditiesPurchase()`` directly."""
        self.g.C_AuctionHouse.CancelCommoditiesPurchase()

    def purchase_completed(self, auction_id) -> None:
        """Fire ``AUCTION_HOUSE_PURCHASE_COMPLETED(auctionID)`` (``None`` / ``"secret"`` allowed)."""
        self.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", self._taxi_val(auction_id))

    def commodity_price_updated(self, unit_price, total_price) -> None:
        """Fire ``COMMODITY_PRICE_UPDATED(updatedUnitPrice, updatedTotalPrice)`` (either may be
        ``None`` or ``"secret"``)."""
        v = self._taxi_val
        self.fire("COMMODITY_PRICE_UPDATED", v(unit_price), v(total_price))

    def commodity_purchase_succeeded(self) -> None:
        """Fire ``COMMODITY_PURCHASE_SUCCEEDED`` (measured: no arguments)."""
        self.fire("COMMODITY_PURCHASE_SUCCEEDED")

    def commodity_purchase_failed(self) -> None:
        """Fire ``COMMODITY_PURCHASE_FAILED``."""
        self.fire("COMMODITY_PURCHASE_FAILED")

    def auction_house_closed(self) -> None:
        """Fire ``AUCTION_HOUSE_CLOSED``."""
        self.fire("AUCTION_HOUSE_CLOSED")

    def purchase_base_calls(self) -> dict:
        """How many times each BASE purchase call ran (proves the ledger hooks are post-hooks)."""
        m = self.g.MOCK
        return {"place_bid": len(m.aucPlaceBidCalls), "start": len(m.aucStartCalls),
                "confirm": len(m.aucConfirmCalls), "cancel": int(m.aucCancelCalls)}

    def purchase_search_queries_sent(self) -> int:
        """How many ``SendSearchQuery`` calls the addon made (a purchase hook sends none)."""
        return len(self.g.MOCK_AUC_SEARCH_CALLS())

    def auction_base_calls(self) -> dict:
        """How many times each BASE auction call ran (proves the ledger hooks are post-hooks)."""
        m = self.g.MOCK
        return {"post_item": int(m.aucPostItemCalls),
                "post_commodity": int(m.aucPostCommodityCalls),
                "cancel": int(m.aucCancelAuctionCalls)}

    def auction_api_reads(self) -> int:
        """Reads so far of ``C_Item.GetItemID``, ``C_Item.GetItemLink``, ``C_AuctionHouse.GetOwnedAuctions`` and
        ``GetInboxInvoiceInfo`` (the "inert means no reads" spec diffs it)."""
        return int(self.g.MOCK.auctionReads)

    def auction_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["auctionLedger"]`` ring (ADR 0337) as a Python list in key order;
        empty when the section is unwritten."""
        raw = self.char(realm, name).get("auctionLedger")
        if not isinstance(raw, dict):
            return []
        return [dict(raw[k]) for k in sorted(raw)]

    # trades ledger (ADR 0366) -------------------------------------------------
    def set_trade_partner(self, guid, name=None, surname=None, name_secret: bool = False) -> None:
        """Stage the ``"NPC"`` unit (UPPERCASE; the existing ``set_npc_guid`` writes lowercase
        ``"npc"``): ``UnitGUID("NPC")`` -> ``guid`` (``None`` -> nil, ``"secret"`` -> the secret
        sentinel, a number/"" verbatim), ``UnitName("NPC")`` -> ``name, surname`` and
        ``GetUnitName("NPC", false)`` -> ``"name surname"``. ``name_secret=True`` makes both name
        accessors answer the secret sentinel. ``set_trade_partner(None)`` clears the unit (nil, as
        at TRADE_CLOSED)."""
        self.g.MOCK_SET_TRADE_PARTNER(self._taxi_val(guid), name, surname, name_secret)

    def set_trade_side(self, side: str, items=None, copper=0, raises: bool = False) -> None:
        """Stage one side of the trade window. ``side`` is ``"player"`` or ``"target"``;
        ``items`` is ``{slot: (item_id, qty)}`` for slots 1..7 (``None``/``{}`` = empty side;
        ``item_id``/``qty`` may be ``"secret"`` or any value verbatim); ``copper`` backs
        ``GetPlayerTradeMoney``/``GetTargetTradeMoney`` (``"secret"`` allowed). ``raises=True``
        makes that side's two accessors raise. Our item id is the 8th return of
        ``GetTradePlayerItemInfo``, the partner's the 7th of ``GetTradeTargetItemInfo``."""
        tbl = self.lua.table()
        for slot, (item_id, qty) in (items or {}).items():
            tbl[slot] = self.lua.table_from({1: self._taxi_val(item_id), 2: self._taxi_val(qty)})
        self.g.MOCK_SET_TRADE_SIDE(side, tbl, self._taxi_val(copper), raises)

    def trade_event(self, name: str, *args) -> None:
        """Fire one trade event (a thin ``fire``)."""
        self.fire(name, *args)

    def trade_show(self) -> None:
        self.fire("TRADE_SHOW")

    def trade_closed(self, times: int = 2) -> None:
        """Fire TRADE_CLOSED ``times`` times (measured: twice). Does NOT clear the staged sides."""
        for _ in range(times):
            self.fire("TRADE_CLOSED")

    def ui_info_message(self, code, text: str = "Trade complete.") -> None:
        self.fire("UI_INFO_MESSAGE", self._taxi_val(code), text)

    def ui_error_message(self, code, text: str = "Gold may only be offered by one trader.") -> None:
        self.fire("UI_ERROR_MESSAGE", self._taxi_val(code), text)

    def trade_api_reads(self) -> int:
        """How many calls the four trade accessors saw so far, plus every
        ``GetUnitName("NPC", ...)`` call (the "inert means no reads" spec)."""
        npc = sum(1 for unit, _ in self.get_unit_name_calls() if unit == "NPC")
        return int(self.g.MOCK.tradeReads) + npc

    def trade_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["tradeLedger"]`` ring (ADR 0366) as a Python list in key order, each
        entry's ``items`` flattened to a list of dicts in key order; empty when unwritten."""
        raw = self.char(realm, name).get("tradeLedger")
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            entry = dict(raw[k])
            if isinstance(entry.get("items"), dict):
                entry["items"] = [dict(entry["items"][i]) for i in sorted(entry["items"])]
            out.append(entry)
        return out

    def taxi_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["taxiLedger"]`` ring (ADR 0336) as a Python list in key order;
        empty when the section is unwritten."""
        raw = self.char(realm, name).get("taxiLedger")
        if not isinstance(raw, dict):
            return []
        return [dict(raw[k]) for k in sorted(raw)]

    def taxi_take_calls(self) -> list:
        """The slots the BASE ``TakeTaxiNode`` saw (proves the ledger hook is a post-hook)."""
        t = self.g.MOCK.taxiTakeCalls
        return [t[i][1] for i in sorted(t.keys())]

    def taxi_map_args(self) -> list:
        """Every mapID ``C_TaxiMap.GetAllTaxiNodes`` was called with, in order."""
        t = self.g.MOCK.taxiMapArgs
        return [t[i][1] for i in sorted(t.keys())]

    def taxi_api_reads(self) -> int:
        """How many taxi accessor calls were made so far (TaxiNodeName, TaxiNodeGetType,
        TaxiNodeCost, GetAllTaxiNodes; ``NumTaxiNodes`` is not counted). NOTE the 0127
        flight-points facet also reads names on TAXIMAP_OPENED, so inert specs must not
        open the map."""
        return int(self.g.MOCK.taxiApiReads)

    def set_taxi_api_error(self, *names: str, flag: bool = True) -> None:
        """Make the named taxi accessors (``TaxiNodeName``, ``TaxiNodeGetType``,
        ``TaxiNodeCost``, ``GetAllTaxiNodes``) raise on every call (``flag=False`` restores)."""
        for n in names:
            self.g.MOCK_TAXI_ERR(n, flag)

    def flightpoints(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["flightpoints"]`` latest-wins accumulator (ADR 0127) as a
        Python dict ``{ts, nodes={<nodeName>: {type, ts}}}``, or None if no TAXIMAP_OPENED has
        written it yet (the section is unwritten). Unlike the append-only ledgers this is a
        keyed MAP, so ``nodes`` reads back keyed by node-name strings (not 1-indexed)."""
        raw = self.char(realm, name).get("flightpoints")
        return raw if isinstance(raw, dict) else None

    # ADR 0395 harness additions: map exploration --------------------------------------------
    def set_exploration_zones(self, zones: list[dict] | None, fallback_map_id: int = 947,
                              error: bool = False) -> None:
        """Stage the zone enumeration the exploration walk reads: `C_Map.GetFallbackWorldMapID()`
        answers `fallback_map_id` and `C_Map.GetMapChildrenInfo(mapID, mapType, allDescendants)`
        answers `zones` (each `{mapID, name, mapType=3, parentMapID}`) ONLY when asked as
        `(fallback_map_id, 3, True)`, else `{}`. `[]` answers an empty table (the zone list not
        loaded yet); `None` answers nil; `error=True` makes the call raise."""
        mode = "error" if error else ("nil" if zones is None else None)
        rows = []
        for z in (zones or []):
            rows.append({"mapID": z["mapID"], "name": z.get("name", ""),
                         "mapType": z.get("mapType", 3), "parentMapID": z.get("parentMapID", 0),
                         "flags": z.get("flags", 0)})
        self.g.MOCK_SET_EXPLORE_ZONES(fallback_map_id, self._py_to_lua(rows), mode)

    def set_explored_textures(self, ui_map_id: int, overlays=None) -> None:
        """Stage what `C_MapExplorationInfo.GetExploredMapTextures(ui_map_id)` answers from here
        on; a later call REPLACES the earlier one (the client's current answer). `overlays` is a
        list of `{fileDataIDs, offsetX=0, offsetY=0, textureWidth=0, textureHeight=0}`; `[]` or
        `None`-less default answers an empty table; the markers `"nil"`, `"error"` (the call
        raises) and `"secret"` (answers `MOCK.SECRET_VALUE`) model a failed read. A map never
        staged answers `{}`."""
        if isinstance(overlays, str):
            self.g.MOCK_SET_EXPLORED_TEXTURES(ui_map_id, None, overlays)
            return
        rows = []
        for o in (overlays or []):
            row = dict(o)
            row.setdefault("offsetX", 0)
            row.setdefault("offsetY", 0)
            row.setdefault("textureWidth", 0)
            row.setdefault("textureHeight", 0)
            row.setdefault("isShownByMouseOver", False)
            row.setdefault("isDrawOnTopLayer", False)
            row.setdefault("hitRect", {})
            rows.append(row)
        self.g.MOCK_SET_EXPLORED_TEXTURES(ui_map_id, self._py_to_lua(rows), None)

    def exploration_api_calls(self) -> dict:
        """`{"textures": [uiMapID, ...], "children": [(mapID, mapType, allDescendants), ...]}`:
        every `GetExploredMapTextures` / `GetMapChildrenInfo` call since boot or the last
        `reset_exploration_api_calls()`, in order."""
        textures, children = self.g.MOCK_EXPLORE_CALLS()
        t = _to_py(textures)
        c = _to_py(children)
        return {"textures": [t[k] for k in sorted(t)] if isinstance(t, dict) else [],
                "children": [(c[k][1], c[k][2], c[k][3]) for k in sorted(c)]
                if isinstance(c, dict) else []}

    def reset_exploration_api_calls(self) -> None:
        self.g.MOCK_RESET_EXPLORE_CALLS()

    def exploration(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's `["exploration"]` section as `{ts, maps={uiMapID: {firstFileDataID:
        {fileDataIDs=[...], offsetX, offsetY, textureWidth, textureHeight, firstSeen,
        baseline?}}}}` (each `fileDataIDs` array flattened to a list in key order), or None when
        the section is unwritten."""
        raw = self.char(realm, name).get("exploration")
        if not isinstance(raw, dict):
            return None
        out = {k: v for k, v in raw.items() if k != "maps"}
        out["maps"] = {}
        for ui_map, overlays in (raw.get("maps") or {}).items():
            out["maps"][ui_map] = {}
            for first, entry in overlays.items():
                entry = dict(entry)
                ids = entry.get("fileDataIDs")
                if isinstance(ids, dict):
                    entry["fileDataIDs"] = [ids[i] for i in sorted(ids)]
                out["maps"][ui_map][first] = entry
        return out

    # open-run recovery across disconnect (ADR 0136) ------------------------
    def reload(self) -> None:
        """Model a ``/reload`` (or a hard disconnect + relogin) by RE-EXECUTING the addon
        Lua chunk in the SAME ``self.lua`` runtime (ADR 0136). Every addon file-local —
        ``openRun``, ``frame``, ``DYNAMIC_EVENTS``, the money/session/stat caches, … — resets
        to its initial value, while the SavedVariables globals THIS addon's own ``.toc``
        declares and ALL ``MOCK.*`` world state PERSIST — exactly the state a real reload
        leaves (SV on disk, client world unchanged). Order corrected for issue #72 to match
        the real client, the same fix `__init__` carries: the SavedVariables globals are
        stashed and set to ``nil`` BEFORE the files re-execute (so a file-load-time read, or
        the addon's own ``if not X then X = {} end`` init guard, sees exactly what a cold
        client load sees — nothing), then restored to their pre-reload value, THEN
        ``ADDON_LOADED`` fires — never staged before the re-execute, the reverse order that
        let the same production bug `__init__`'s fix exposes hide from every reload spec
        too. The re-run ``CreateFrame(...)`` yields a FRESH mock frame, so ``is_registered()``
        / ``fire()`` reflect the fresh registration slate the re-executed file repopulates.
        Queued ``C_Timer.After`` closures AND ``C_Timer.NewTicker`` entries from before the
        reload are DISCARDED (a real reload drops pre-reload timers, one-shot or repeating
        alike — ADR 0291 D15). ``self.g`` is refreshed.

        This does NOT fire PLAYER_LOGIN — call ``login()`` afterwards to drive the login
        cascade (and, once ADR 0136's feature exists, its orphan-recovery step). The in-memory
        ``openRun`` is gone after this, so a run only survives across it via the SV slot.

        Re-executes whichever addon file(s) THIS instance was booted with
        (`self._addon_path`, ADR 0291; a list re-executes each in order, ADR 0323
        harness addition 1) — Ironledger_Capture for every pre-0291 caller, unaffected."""
        self.g.MOCK_RESET_FRAMES()   # the pre-reload frame must stop receiving events
        self.g.MOCK_RESET_HOOKS()    # a real reload drops every hook the old chunk installed
        sv_names = self._toc_saved_variable_names()
        prior = {name: self.g[name] for name in sv_names}
        for name in sv_names:
            self.g[name] = None   # nil -- the files must re-execute seeing it absent
        self._exec_addon_files()
        self.g = self.lua.globals()
        for name, value in prior.items():
            self.g[name] = value   # restore from the "SV store", just before ADDON_LOADED
        self._fire_addon_loaded()
        self.g._PENDING_TIMERS = self.lua.table()    # drop pre-reload timer closures
        self.g._PENDING_TIMER_DELAYS = self.lua.table()
        self.g._PENDING_TIMER_DUE = self.lua.table()
        self.g._PENDING_TICKERS = self.lua.table()   # drop pre-reload ticker entries too

    def _py_to_lua(self, obj):
        """Recursively convert a pure-Python structure into a Lua table — the inverse of the
        module-level ``_to_py``. Dicts become key/value tables; lists/tuples become 1-indexed
        arrays; a ``None`` value is DROPPED (Lua tables can't hold nil), which faithfully
        models an ABSENT field. Scalars pass through unchanged."""
        if isinstance(obj, dict):
            t = self.lua.table()
            for k, v in obj.items():
                if v is None:
                    continue
                t[k] = self._py_to_lua(v)
            return t
        if isinstance(obj, (list, tuple)):
            t = self.lua.table()
            for i, v in enumerate(obj, start=1):
                t[i] = self._py_to_lua(v)
            return t
        return obj

    def _char_shell(self, realm: str, name: str):
        """Return the char record TABLE for (realm, name), building the
        ``Ironledger_CaptureDB``/``["chars"]`` shell first if no capture has created it yet
        (the same bootstrap ``seed_open_run`` inlines). Used by ``seed_crafts``/
        ``seed_recipes`` to stage pre-existing SavedVariables state without going through
        the normal capture path."""
        if lua_type(self.g.Ironledger_CaptureDB) != "table":
            shell = self.lua.table()
            shell["v"] = 0
            shell["chars"] = self.lua.table()
            self.g.Ironledger_CaptureDB = shell
        db = self.g.Ironledger_CaptureDB
        if lua_type(db["chars"]) != "table":
            db["chars"] = self.lua.table()
        key = f"{realm}.{name}"
        rec = db["chars"][key]
        if lua_type(rec) != "table":
            rec = self.lua.table()
            db["chars"][key] = rec
        return rec

    def open_run_slot(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["openRun"]`` write-through SV scratch slot (ADR 0136) as a
        pure-Python dict, or None when the slot is absent/cleared. This is the recoverable
        marker the addon mirrors the live ``openRun`` into as it mutates (open / roster / kill)
        and clears on a clean close or a login-time recovery — read straight off the char
        record (parse_file-shaped), like ``flightpoints()`` / ``pvp_standing()``."""
        return self.char(realm, name).get("openRun")

    def seed_open_run(self, slot: dict, realm: str = DEFAULT_REALM,
                      name: str = "Bob") -> None:
        """Inject ``slot`` directly into the char record's ``["openRun"]`` (ADR 0136) WITHOUT
        running the addon's write-through, so a spec can stage ADVERSARIAL leftover slots — a
        malformed one (missing id) or an empty-but-valid one (no roster/kills) — that the
        PLAYER_LOGIN recovery must handle. Builds the
        ``Ironledger_CaptureDB["chars"]["<realm>.<name>"]`` shell if no capture has created it
        yet (a fresh ``load_addon()`` hasn't). ``slot`` is converted py->Lua by ``_py_to_lua``
        (a ``None`` field is dropped, i.e. stored as absent)."""
        if lua_type(self.g.Ironledger_CaptureDB) != "table":
            shell = self.lua.table()
            shell["v"] = 0
            shell["chars"] = self.lua.table()
            self.g.Ironledger_CaptureDB = shell
        db = self.g.Ironledger_CaptureDB
        if lua_type(db["chars"]) != "table":
            db["chars"] = self.lua.table()
        key = f"{realm}.{name}"
        rec = db["chars"][key]
        if lua_type(rec) != "table":
            rec = self.lua.table()
            db["chars"][key] = rec
        rec["openRun"] = self._py_to_lua(slot)

    def is_registered(self, event: str) -> bool:
        return bool(self.g.IS_REGISTERED(event))

    def is_event_registered(self, event: str) -> bool:
        """Alias of ``is_registered`` (ADR 0331 harness addition 4) — some ADR 0331
        specs read more naturally against this name; both check the SAME
        ``IS_REGISTERED`` mechanism."""
        return self.is_registered(event)

    def forbidden_registrations(self) -> list[str]:
        """Every event name the mock recorded as a REJECTED-but-not-erroring
        ``RegisterEvent`` call so far (ADR 0331 D5): the client's own "blocked from an
        action only available to the Blizzard UI" popup, modelled as "recorded, never
        actually registered" rather than a raised error. Empty for a client build with
        no `restricted_events` at all (every pre-0331 profile)."""
        raw = _to_py(self.g.MOCK.forbiddenRegistrations)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # error-isolation guard (ADR 0331 D1) ------------------------------------
    def error_handler_calls(self) -> list[str]:
        """Every message string handed to `geterrorhandler()`'s returned handler so
        far, in call order — the guard helper's success path (ADR 0331 D1)."""
        raw = _to_py(self.g.MOCK.errorHandlerCalls)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def print_calls(self) -> list[str]:
        """Every message string passed to `print(...)` so far, joined per call
        (space-separated, like the real `print`) — the guard helper's fallback path
        when `geterrorhandler` is absent (ADR 0331 D1)."""
        raw = _to_py(self.g.MOCK.printCalls)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def set_error_handler(self, mode: str) -> None:
        """Select which of the FOUR `geterrorhandler` shapes the mock exposes from here
        on (ADR 0331 D1): ``"present"`` (the default — answers the recording handler),
        ``"absent"`` (the global itself is nil), ``"returns_nil"`` (the accessor exists
        but answers no handler), or ``"raises"`` (the accessor exists and answers a
        handler that ITSELF errors)."""
        if mode == "present":
            self.g.geterrorhandler = self.g.MOCK_DEFAULT_GETERRORHANDLER
        elif mode == "absent":
            self.g.geterrorhandler = None
        elif mode == "returns_nil":
            self.g.geterrorhandler = self.g.MOCK_GETERRORHANDLER_RETURNS_NIL
        elif mode == "raises":
            self.g.geterrorhandler = self.g.MOCK_RAISING_GETERRORHANDLER
        else:
            raise ValueError(
                f"unknown error handler mode {mode!r} (expected present/absent/"
                f"returns_nil/raises)")

    def break_accessor(self, dotted_name: str, message: str) -> None:
        """Replace the named global (``"GetNumSkillLines"``) or namespaced function
        (``"C_TradeSkillUI.GetTradeSkillLine"``) with one that raises `message` when
        called — a generic fault injector for any capture accessor (ADR 0331 D1/D2
        tests), sparing a spec a one-off ``a.lua.execute(...)`` override. A no-op if the
        namespace itself doesn't resolve (mirrors `_nilTogglableApi`'s own guard)."""
        raiser = self.g.MOCK_MAKE_RAISER(message)
        if "." in dotted_name:
            ns, field = dotted_name.split(".", 1)
            table = self.g[ns]
            if table is not None:
                table[field] = raiser
        else:
            self.g[dotted_name] = raiser

    # modern skill-line model: C_SkillInfo (ADR 0331 D3) ---------------------
    def set_modern_skill_line(self, skill_id: int, name: str, *, rank: int | None = 0,
                              max_rank: int | None = 0, category_id: int = 0,
                              is_header: bool = False, is_collapsed: bool = False,
                              parent_skill_line_id: int = 0) -> None:
        """Stage one ``C_SkillInfo.GetSkillLineInfo`` row (ADR 0331 D3), the MEASURED
        struct shape verbatim. Pass ``rank=None``/``max_rank=None`` to model the live
        API's nil-rank/nil-max return (the addon's ``rank or 0`` coercion). A header row
        (``is_header=True``) HIDES its non-header children while ``is_collapsed=True``,
        exactly like the legacy ``set_skill``/``collapse_header`` pair, until the
        addon's walk calls ``C_SkillInfo.ExpandSkillHeader``."""
        self.g.MOCK_ADD_MODERN_SKILL_LINE(skill_id, name, rank, max_rank, category_id,
                                          is_header, is_collapsed, parent_skill_line_id)

    def clear_modern_skills(self) -> None:
        self.g.MOCK_CLEAR_MODERN_SKILLS()

    # open-profession fallback source (ADR 0331 D3) --------------------------
    def set_base_profession_info(self, struct: dict | None) -> None:
        """Stage ``C_TradeSkillUI.GetBaseProfessionInfo()``'s return (ADR 0331 D3): a
        dict, converted VERBATIM (so a caller can omit ``"professionName"`` entirely to
        model a struct missing that key), or ``None`` to make the accessor answer nil
        outright. Defaults (before this is ever called) to the MEASURED empty struct
        (``professionName=""``, ``professionID=0``) — the real client's own
        no-window-open answer."""
        if struct is None:
            self.g.MOCK_SET_BASE_PROFESSION_INFO(None)
        else:
            self.g.MOCK_SET_BASE_PROFESSION_INFO(self._py_to_lua(struct))

    # id-keyed profession read: C_TradeSkillUI.GetProfessionInfoByRecipeID (ADR 0349) -----
    def stage_recipe_profession(self, spell_id: int, parent: str, *,
                                profession_id: int = 0, parent_id: int = 0,
                                profession_name: str | None = None) -> None:
        """Stage the MEASURED answer for a learned RECIPE (``recipe_id_sweep``: 2330, 7183,
        8604): ``professionName`` and ``parentProfessionName`` both set (``profession_name``
        defaults to ``parent``, as measured), ``isPrimaryProfession`` true."""
        self.g.MOCK.recipeProfessions[spell_id] = self._py_to_lua({
            "isPrimaryProfession": True, "expansionName": parent,
            "professionID": profession_id, "parentProfessionID": parent_id,
            "skillLevel": 0, "maxSkillLevel": 0,
            "professionName": parent if profession_name is None else profession_name,
            "skillModifier": 0, "sourceCounter": 0, "parentProfessionName": parent,
        })

    def stage_window_open_spell(self, spell_id: int, profession: str) -> None:
        """Stage the MEASURED answer for a profession-window-open spell
        (``profession_window_spells``: 3104, 2550, 2656, 3273): ``professionName`` set,
        ``parentProfessionName`` ABSENT."""
        self.g.MOCK.recipeProfessions[spell_id] = self._py_to_lua({
            "isPrimaryProfession": True, "expansionName": "Unknown",
            "professionID": 165, "skillLevel": 59, "professionName": profession,
            "maxSkillLevel": 150, "sourceCounter": 0, "skillModifier": 0,
        })

    def set_recipe_profession_raw(self, spell_id: int, value) -> None:
        """Stage ``GetProfessionInfoByRecipeID(spell_id)``'s return VERBATIM: ``None`` makes it
        answer nil outright; a str/int answers that bare scalar; a dict answers that struct
        (a ``None`` field is dropped, i.e. absent)."""
        if value is None:
            self.g.MOCK.recipeProfessions[spell_id] = self.g.MOCK_NIL_ANSWER
        else:
            self.g.MOCK.recipeProfessions[spell_id] = self._py_to_lua(value)

    def set_recipe_profession_error(self, spell_id: int) -> None:
        """Make ``GetProfessionInfoByRecipeID(spell_id)`` raise."""
        self.g.MOCK.recipeProfessionErrors[spell_id] = True

    def recipe_profession_calls(self) -> list:
        """Every ``GetProfessionInfoByRecipeID`` call's argument, in order (``None`` for a
        call made with nil)."""
        calls = self.g.MOCK.recipeProfessionCalls
        return [calls[i]["id"] for i in range(1, len(calls) + 1)]

    def define_global_function(self, name: str, returns) -> None:
        """Define (or restore) the bare global ``name`` as a function that answers
        ``returns`` -- e.g. ``define_global_function("GetTradeSkillLine", "Tailoring")`` on a
        Forever boot, which measured the legacy accessor absent."""
        self.g[name] = self.lua.eval("function(v) return function() return v end end")(returns)

    # reading ----------------------------------------------------------------
    def db(self) -> dict:
        """The whole `Ironledger_CaptureDB` as a Python dict (parse_file-shaped). Returns
        `{}` if the addon hasn't created it yet (no capture has called `entry()`)."""
        d = self.g.Ironledger_CaptureDB
        return _to_py(d) if lua_type(d) == "table" else {}

    def char(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict:
        """The one character's sub-table (the `{realm,name,…,dungeons,talents}` dict)."""
        return self.db().get("chars", {}).get(f"{realm}.{name}", {})

    def session(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["session"]` array as a Python list (parse_file yields it as a
        1-indexed dict {1:…, 2:…}; flatten to a list in key order). Empty if none yet."""
        raw = self.char(realm, name).get("session")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def levelups(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["levelups"]` array as a Python list (parse_file yields it as a
        1-indexed dict {1:…, 2:…}; flatten to a list in key order). Empty if none yet.
        Mirrors `session()` (ADR 0112)."""
        raw = self.char(realm, name).get("levelups")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def spell_learns(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["spellLearns"]` array as a Python list (parse_file yields it as
        a 1-indexed dict {1:…, 2:…}; flatten to a list in key order). Empty if none yet.
        Mirrors `levelups()` (ADR 0113)."""
        raw = self.char(realm, name).get("spellLearns")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def trainer_spends(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["trainerSpend"]` array as a Python list (parse_file yields it as
        a 1-indexed dict {1:…, 2:…}; flatten to a list in key order). Empty if none yet.
        Mirrors `levelups()` (ADR 0113)."""
        raw = self.char(realm, name).get("trainerSpend")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def loot(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["loot"]` ring buffer as a Python list in key order (ADR
        0070). parse_file yields the bare array as a 1-indexed dict {1:…, 2:…}; flatten
        to a list. Empty if no self loot/create line has been captured yet. Mirrors
        `session()` / `levelups()`."""
        raw = self.char(realm, name).get("loot")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def loot_coords(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["lootCoords"]`` append-only coordinate-context stream (ADR
        0118) as a Python list in key order. parse_file yields the bare array as a
        1-indexed dict {1:…, 2:…}; flatten to a list. Empty if no self open-world loot
        coord has been captured yet (the section is unwritten). Mirrors `loot()` /
        `session()`."""
        raw = self.char(realm, name).get("lootCoords")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def loot_ledger(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["lootLedger"]`` ring (ADR 0336) as a Python list in key order,
        each row's ``items`` array flattened to a list (an empty table reads back as ``[]``).
        Empty when the section is unwritten."""
        raw = self.char(realm, name).get("lootLedger")
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            row = dict(raw[k])
            items = row.get("items")
            if isinstance(items, dict):
                row["items"] = [items[i] for i in sorted(items)]
            out.append(row)
        return out

    def quests_completed(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's `["quests"]["completed"]` sub-table (`{queried, ts, ids}`) as a
        Python dict, or None if no completed set has been captured yet (the empty-set guard
        leaves it unwritten). `ids` reads back as `{quest_id: True}` (ADR 0096)."""
        q = self.char(realm, name).get("quests")
        if not isinstance(q, dict):
            return None
        completed = q.get("completed")
        return completed if isinstance(completed, dict) else None

    def quest_turnins(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's `["quests"]["turnins"]` append-only array as a Python list in key
        order (ADR 0096). parse_file yields the array as a 1-indexed dict {1:…, 2:…}; flatten
        to a list. Empty when no live turn-in has been captured (the state ADR 0160 narrows
        the addon back to). Mirrors `loot()` / `session()`."""
        q = self.char(realm, name).get("quests")
        if not isinstance(q, dict):
            return []
        raw = q.get("turnins")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # active quest-log snapshot (ADR 0211) -----------------------------------
    def clear_quest_log(self) -> None:
        """Empty the staged quest-log entries (headers + quests). ``set_quest_log`` calls
        this before restaging; use directly to model turning in/abandoning down to zero."""
        self.g.MOCK_CLEAR_QUEST_LOG()

    def add_quest_header(self, title: str | None, *, collapsed: bool = False,
                         info_overrides: dict | None = None) -> None:
        """Stage a zone-group HEADER entry (no questID) -- the walk must skip it. Namespace
        arm: ``GetInfo`` answers the measured header table (``questID = 0``, ``level = 0``,
        no ``frequency``, ``isCollapsed = collapsed``); ``info_overrides`` merges into it
        (a ``None`` value DELETES the key). The legacy arm ignores both extras."""
        ov, dl = self._split_overrides(info_overrides)
        self.g.MOCK_ADD_QUEST_HEADER(title, collapsed, ov, dl)

    def _split_overrides(self, info_overrides: dict | None):
        if not info_overrides:
            return None, None
        keep = {k: v for k, v in info_overrides.items() if v is not None}
        gone = [k for k, v in info_overrides.items() if v is None]
        return (self.lua.table_from(keep) if keep else None,
                self.lua.table_from(gone) if gone else None)

    def add_quest(self, quest_id: int, title: str | None = "Quest", level: int | None = 10,
                 frequency: "str | int | None" = "default", complete: bool | None = False,
                 failed: bool | None = False, *, task: bool = False, hidden: bool = False,
                 bounty: bool = False, collapsed: bool = False,
                 info_overrides: dict | None = None) -> None:
        """Stage one real quest-log entry (ADR 0211/0350). Both arms serve it: the legacy
        ``GetQuestLogTitle`` (1/2/3 frequency, ``isComplete`` 1/-1/nil) and the namespace
        ``C_QuestLog.GetInfo`` (0-based frequency, ``isTask``/``isHidden``/``isBounty``/
        ``isCollapsed`` booleans; ``IsComplete``/``IsFailed`` answer booleans from
        ``complete``/``failed``). ``frequency`` is a name (``"default"``/``"daily"``/
        ``"weekly"``/``"resetbyscheduler"``) or a raw int passed through on both arms;
        ``"resetbyscheduler"`` has no legacy number, so staging it on a client without the
        namespace arm raises ``ValueError``. ``info_overrides`` merges into the namespace
        ``GetInfo`` table (``None`` deletes the key); the legacy arm ignores the flags and
        the overrides. Any field left ``None`` models the live API's nil return."""
        if frequency == "resetbyscheduler" and not self.api_exists("C_QuestLog.GetInfo"):
            raise ValueError("'resetbyscheduler' has no legacy GetQuestLogTitle number")
        ov, dl = self._split_overrides(info_overrides)
        self.g.MOCK_ADD_QUEST(quest_id, title, level, frequency, complete, failed,
                              task, hidden, bounty, collapsed, ov, dl)

    def add_quest_objective(self, quest_id: int, text: str | None = None,
                            obj_type: str | None = None, fulfilled: int | None = None,
                            required: int | None = None,
                            finished: bool | None = None,
                            objective_type: int | None = None) -> None:
        """Append one objective to ``quest_id`` (must already be staged via ``add_quest``).
        Field names mirror the RATIFIED output names (``fulfilled``/``required``); the mock
        stores them under the live API's own ``numFulfilled``/``numRequired`` slots, so the
        addon's rename is exercised, not bypassed. ``objective_type`` is the client's own
        ``objectiveType`` int (measured; the section never stores it)."""
        self.g.MOCK_ADD_QUEST_OBJECTIVE(quest_id, text, obj_type, fulfilled, required,
                                        finished, objective_type)

    def add_unreadable_quest_slot(self) -> None:
        """Stage an UNREADABLE log slot (``GetQuestLogTitle(i)`` / ``GetInfo(i)`` return nil
        for it) -- the "nil mid-walk" resilience case (ADR 0211): the walk must skip it and
        keep reading past it."""
        self.g.MOCK_ADD_UNREADABLE_ENTRY()

    def set_quest_objectives_error(self, quest_id: int) -> None:
        """Make ``GetQuestObjectives(quest_id)`` ERROR -- the inner-pcall-degrades-one-quest
        case (ADR 0211): that quest's ``objectives`` must land ``[]`` while every OTHER quest
        is unaffected."""
        self.g.MOCK_SET_QUEST_OBJECTIVES_ERROR(quest_id)

    def set_quest_status_error(self, quest_id: int, which: str) -> None:
        """Make ``C_QuestLog.IsComplete(quest_id)`` (``which="IsComplete"``) or
        ``C_QuestLog.IsFailed(quest_id)`` (``"IsFailed"``) ERROR (ADR 0350 D2)."""
        if which not in ("IsComplete", "IsFailed"):
            raise ValueError(which)
        self.g.MOCK_SET_QUEST_STATUS_ERROR(quest_id, which)

    def set_quest_status_raw(self, quest_id: int, complete=_UNSET, failed=_UNSET) -> None:
        """Override what ``IsComplete``/``IsFailed`` return for ``quest_id`` with ANY Lua
        value (``None`` = nil, ``1``, ``"yes"``...), independent of the staged flags.
        A kwarg left unset keeps the staged answer."""
        if complete is not _UNSET:
            self.g.MOCK_SET_QUEST_STATUS_RAW(quest_id, "complete", complete)
        if failed is not _UNSET:
            self.g.MOCK_SET_QUEST_STATUS_RAW(quest_id, "failed", failed)

    def set_quest_count_override(self, first, second=None, *, nil_count: bool = False) -> None:
        """Override ``C_QuestLog.GetNumQuestLogEntries()``'s returns: ``first`` is the entry
        count, ``second`` the quest count (defaults to the real one). ``nil_count=True``
        makes it answer nil."""
        self.g.MOCK_SET_QUEST_COUNT_OVERRIDE(first, second, nil_count)

    def set_quest_enum_error(self, index: int | None = None) -> None:
        """``C_QuestLog.GetInfo(index)`` errors; with ``index=None`` the count read
        (``C_QuestLog.GetNumQuestLogEntries``) errors instead."""
        self.g.MOCK_SET_QUEST_ENUM_ERROR(index)

    def quest_header_toggle_calls(self) -> int:
        """How many times ``ExpandQuestHeader``/``CollapseQuestHeader`` (global or
        ``C_QuestLog``) were called -- a capture must leave this at 0 (ADR 0350 D3)."""
        return int(self.g.MOCK.questHeaderToggleCalls)

    def drop_api(self, dotted: str) -> None:
        """Nil one API name (``"C_QuestLog.GetInfo"`` or a bare global) from here on."""
        self.g.MOCK_DROP_API(dotted)

    # ADR 0396 harness additions: currencies ------------------------------------------------
    _CURRENCY_FIELDS = (
        ("quantity", "quantity"), ("max_quantity", "maxQuantity"), ("discovered", "discovered"),
        ("is_account_wide", "isAccountWide"), ("is_account_transferable", "isAccountTransferable"),
        ("is_tradeable", "isTradeable"), ("total_earned", "totalEarned"),
        ("use_total_earned_for_max", "useTotalEarnedForMax"),
        ("can_earn_per_week", "canEarnPerWeek"),
        ("earned_this_week", "quantityEarnedThisWeek"), ("max_weekly", "maxWeeklyQuantity"),
        ("icon_file_id", "iconFileID"), ("quality", "quality"))

    def set_currency(self, currency_id: int, *, quantity=None, max_quantity=None,
                     discovered=True, is_account_wide=None, is_account_transferable=None,
                     is_tradeable=None, total_earned=None, use_total_earned_for_max=None,
                     can_earn_per_week=None, earned_this_week=None, max_weekly=None,
                     icon_file_id=None, quality=None, secret: tuple = ()) -> None:
        """Stage what `C_CurrencyInfo.GetCurrencyInfo(currency_id)` answers, with the client's
        own CurrencyInfo field names (`quantityEarnedThisWeek`, `maxWeeklyQuantity`,
        `iconFileID` ...). A `None` kwarg leaves that field nil. Names in `secret` (the kwarg
        names, e.g. `("quantity",)`) answer the secret-value sentinel for those fields. An id
        never staged answers nothing."""
        given = {"quantity": quantity, "max_quantity": max_quantity, "discovered": discovered,
                 "is_account_wide": is_account_wide,
                 "is_account_transferable": is_account_transferable,
                 "is_tradeable": is_tradeable, "total_earned": total_earned,
                 "use_total_earned_for_max": use_total_earned_for_max,
                 "can_earn_per_week": can_earn_per_week, "earned_this_week": earned_this_week,
                 "max_weekly": max_weekly, "icon_file_id": icon_file_id, "quality": quality}
        info = {"name": f"Currency {currency_id}"}
        for kwarg, lua_name in self._CURRENCY_FIELDS:
            if kwarg in secret:
                info[lua_name] = self.g.MOCK.SECRET_VALUE
            elif given[kwarg] is not None:
                info[lua_name] = given[kwarg]
        self.g.MOCK_SET_CURRENCY(currency_id, self.lua.table_from(info))

    def clear_currency(self, currency_id: int) -> None:
        """Make `GetCurrencyInfo(currency_id)` answer nothing again."""
        self.g.MOCK_SET_CURRENCY(currency_id, None)

    def set_currency_raises(self, currency_id: int, flag: bool = True) -> None:
        """Make `GetCurrencyInfo(currency_id)` raise a Lua error."""
        self.g.MOCK_SET_CURRENCY_RAISES(currency_id, flag)

    def currency_calls(self) -> list[int]:
        """Every id passed to `GetCurrencyInfo` since boot / the last `reset_currency_calls()`."""
        raw = _to_py(self.g.MOCK_CURRENCY_CALLS())
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def reset_currency_calls(self) -> None:
        self.g.MOCK_CURRENCY_RESET_CALLS()

    def currencies(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's `["currencies"]` latest-wins section as `{ts, list: [entry dicts in
        written order]}`, or None when it has not been written."""
        raw = self.char(realm, name).get("currencies")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        lst = out.get("list")
        out["list"] = [lst[k] for k in sorted(lst)] if isinstance(lst, dict) else []
        return out

    # ── ADR 0392 harness additions: the client's loot history (C_LootHistory) ───────────────
    LH_SECRET = "<<secret>>"   # a staged value equal to this reads as the secret sentinel
    _LH_SECRET_FIELDS = {"item_link": ("drop", "itemHyperlink"), "own_state": ("drop", "playerRollState"),
                         "start_time": ("drop", "startTime"), "duration": ("drop", "duration"),
                         "roller_name": ("roller", "name"), "roller_class": ("roller", "class"),
                         "roller_roll": ("roller", "roll"), "roller_guid": ("roller", "guid"),
                         "now_ms": ("time", None)}

    def _lh_state(self) -> dict:
        st = self.__dict__.get("_lh")
        if st is None:
            st = self.__dict__["_lh"] = {"drops": [], "now_ms": None, "encounters": {},
                                         "secret": set()}
        return st

    def _lh_push(self) -> None:
        """Rebuild the Lua-side staging from the Python-side copy (secrecy applied here)."""
        st = self._lh_state()
        sec = st["secret"]

        def sv(value, field):
            return self.LH_SECRET if field in sec else value

        drops = []
        for d in st["drops"]:
            out = {"encounterID": d.get("encounter_id"), "lootListKey": d.get("loot_list_key"),
                   "itemHyperlink": sv(d.get("item_link"), "item_link"),
                   "playerRollState": sv(d.get("own_state"), "own_state"),
                   "startTime": sv(d.get("start_time"), "start_time"),
                   "duration": sv(d.get("duration"), "duration"),
                   "isTied": bool(d.get("is_tied", False)),
                   "allPassed": bool(d.get("all_passed", False)),
                   "winnerGuid": d.get("winner_guid"),
                   "currentLeaderGuid": d.get("current_leader_guid")}
            rollers = d.get("rollers", [])
            if rollers is not None:
                out["rollers"] = [
                    {"guid": sv(r.get("guid"), "roller_guid"), "name": sv(r.get("name"), "roller_name"),
                     "class": sv(r.get("class"), "roller_class"),
                     "isSelf": bool(r.get("is_self", False)), "state": r.get("state"),
                     "isWinner": bool(r.get("is_winner", False)),
                     "roll": sv(r.get("roll"), "roller_roll")} for r in rollers]
            drops.append(out)
        encounters = {k: (False if v is None else v) for k, v in st["encounters"].items()}
        now_ms = self.LH_SECRET if "now_ms" in sec else st["now_ms"]
        self.g.MOCK_SET_LOOT_HISTORY(self._py_to_lua(drops), now_ms, self._py_to_lua(encounters))

    def set_loot_history(self, drops: list[dict], now_ms=None, encounters: dict | None = None) -> None:
        """Stage the client's loot history (ADR 0392), replacing any prior staging (secrecy and
        raise toggles are kept). Each drop: ``encounter_id``, ``loot_list_key``, ``item_link``,
        ``own_state`` (playerRollState), ``start_time`` and ``duration`` (ms), ``all_passed``,
        ``is_tied``, ``winner_guid`` (the roller whose guid matches becomes the API's ``winner``
        roll-info TABLE), ``current_leader_guid`` and ``rollers`` (``None`` -> no ``rollInfos``),
        each roller ``{guid, name, class, is_self, state, roll, is_winner}`` in the client's order.
        ``now_ms`` is what ``GetLootHistoryTime()`` answers (``None`` -> nil). ``encounters`` maps
        an encounter id to its name (``None`` -> ``GetInfoForEncounter`` answers nil); an encounter
        with a staged drop and no entry answers ``Miscellaneous``. Fires NO event."""
        st = self._lh_state()
        st["drops"] = copy.deepcopy(list(drops))
        st["now_ms"] = now_ms
        st["encounters"] = dict(encounters or {})
        self._lh_push()

    def set_loot_history_time(self, now_ms) -> None:
        """Move what ``GetLootHistoryTime()`` answers, keeping the staged drops."""
        self._lh_state()["now_ms"] = now_ms
        self._lh_push()

    def update_loot_history_drop(self, encounter_id, loot_list_key, **changes) -> None:
        """Mutate one staged drop (any ``set_loot_history`` drop key) without firing an event."""
        for d in self._lh_state()["drops"]:
            if d.get("encounter_id") == encounter_id and d.get("loot_list_key") == loot_list_key:
                d.update(copy.deepcopy(changes))
                self._lh_push()
                return
        raise KeyError((encounter_id, loot_list_key))

    def remove_loot_history_drop(self, encounter_id, loot_list_key) -> None:
        """Drop one staged drop from the history without firing an event."""
        st = self._lh_state()
        st["drops"] = [d for d in st["drops"] if not (
            d.get("encounter_id") == encounter_id and d.get("loot_list_key") == loot_list_key)]
        self._lh_push()

    def clear_loot_history(self) -> None:
        """Empty the staged history (every getter answers nil / empty) WITHOUT firing
        LOOT_HISTORY_CLEAR_HISTORY: the spec fires it, or not, to control ordering."""
        st = self._lh_state()
        st["drops"] = []
        st["encounters"] = {}
        self._lh_push()

    def set_loot_history_secret(self, *fields: str, flag: bool = True) -> None:
        """Make the named staged fields read as the secret sentinel (``flag=False`` clears them):
        drop-level ``item_link`` / ``own_state`` / ``start_time`` / ``duration``, roller-level
        ``roller_name`` / ``roller_class`` / ``roller_roll`` / ``roller_guid`` (on every roller) and
        ``now_ms`` (``GetLootHistoryTime``). One roller or drop can instead carry
        ``Addon.LH_SECRET`` as a field value."""
        st = self._lh_state()
        for f in fields:
            if f not in self._LH_SECRET_FIELDS:
                raise KeyError(f)
            (st["secret"].add if flag else st["secret"].discard)(f)
        self._lh_push()

    def set_loot_history_raises(self, name: str, flag: bool = True) -> None:
        """Make ``C_LootHistory.<name>`` raise a Lua error (``GetSortedInfoForDrop`` ...)."""
        self.g.MOCK_SET_LOOT_HISTORY_RAISES(name, flag)

    def loot_history_calls(self) -> list[tuple]:
        """Every C_LootHistory call since boot / the last reset, as ``(name, *args)`` in order."""
        raw = _to_py(self.g.MOCK_LOOT_HISTORY_CALLS())
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            row = raw[k]
            out.append(tuple(row[i] for i in sorted(row)) if isinstance(row, dict) else (row,))
        return out

    def reset_loot_history_calls(self) -> None:
        self.g.MOCK_LOOT_HISTORY_RESET_CALLS()

    def loot_rolls(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["lootRolls"]`` section (ADR 0392) as a Python list in array order,
        each entry's ``rollers`` array flattened to a list (an empty table reads back ``[]``).
        Empty when the section is unwritten or not a table. Mirror of ``loot_ledger()``."""
        raw = self.char(realm, name).get("lootRolls")
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            row = dict(raw[k]) if isinstance(raw[k], dict) else raw[k]
            if isinstance(row, dict) and isinstance(row.get("rollers"), dict):
                row["rollers"] = [row["rollers"][i] for i in sorted(row["rollers"])]
            out.append(row)
        return out

    def api_exists(self, dotted: str) -> bool:
        """Whether the dotted/bare API name is non-nil in the booted client."""
        return bool(self.g.MOCK_API_EXISTS(dotted))

    def set_questlog_api_absent(self, absent: bool = True) -> None:
        """Nil out the whole quest-log walk surface -- BOTH arms (the legacy globals and the
        ``C_QuestLog`` namespace names) plus ``C_QuestLog.GetQuestObjectives`` -- modelling a
        client build without it; the up-front guard must return WITHOUT writing. Restoring
        puts back only what the booted profile defined (ADR 0350 D5)."""
        self.g.MOCK_SET_QUESTLOG_API_ABSENT(absent)

    def set_quest_log(self, quests: list[dict]) -> None:
        """Convenience: clear the staged log, then stage each entry of ``quests`` in order.
        Each entry is either ``{"header": <title>[, "collapsed": True]}`` or a full quest
        dict ``{"id", "title"?, "level"?, "frequency"?, "complete"?, "failed"?, "task"?,
        "hidden"?, "bounty"?, "collapsed"?, "info_overrides"?, "objectives"?}`` where
        ``objectives`` is a list of ``{"text"?, "type"?, "fulfilled"?, "required"?,
        "finished"?, "objective_type"?}``. Pass ``[]`` to model a fully empty active log."""
        self.clear_quest_log()
        for q in quests:
            if "header" in q:
                self.add_quest_header(q["header"], collapsed=q.get("collapsed", False),
                                      info_overrides=q.get("info_overrides"))
                continue
            self.add_quest(
                q["id"], q.get("title", "Quest"), q.get("level", 10),
                q.get("frequency", "default"), q.get("complete", False),
                q.get("failed", False), task=q.get("task", False),
                hidden=q.get("hidden", False), bounty=q.get("bounty", False),
                collapsed=q.get("collapsed", False),
                info_overrides=q.get("info_overrides"),
            )
            for obj in q.get("objectives", []):
                self.add_quest_objective(
                    q["id"], obj.get("text"), obj.get("type"),
                    obj.get("fulfilled"), obj.get("required"), obj.get("finished"),
                    obj.get("objective_type"),
                )

    def quest_accepted(self, quest_id: int) -> None:
        """Fire QUEST_ACCEPTED(questID) — one of the six arm sources feeding the ONE shared
        debounce flag (ADR 0211)."""
        self.fire("QUEST_ACCEPTED", quest_id)

    def quest_removed(self, quest_id: int) -> None:
        """Fire QUEST_REMOVED(questID) — a turn-in OR an abandon; either way an arm source."""
        self.fire("QUEST_REMOVED", quest_id)

    def unit_quest_log_changed(self, unit: str = "player") -> None:
        """Fire UNIT_QUEST_LOG_CHANGED(unit). Only ``unit == "player"`` may arm the snapshot
        (ADR 0211) — pass another unit token to model the must-NOT-capture guard."""
        self.fire("UNIT_QUEST_LOG_CHANGED", unit)

    def quest_log_update(self) -> None:
        """Fire the broad, spammy QUEST_LOG_UPDATE — an arm source that must debounce, not
        re-snapshot per fire (ADR 0211)."""
        self.fire("QUEST_LOG_UPDATE")

    def pending_timer_count(self) -> int:
        """Number of queued ``C_Timer.After`` closures awaiting a ``flush_timers()`` — lets a
        spec prove a burst of arm sources collapses onto ONE shared debounce timer (ADR
        0211), not one per trigger."""
        return len(self.g._PENDING_TIMERS)

    def active_ticker_count(self) -> int:
        """Number of ``C_Timer.NewTicker`` handles still running (not ``:Cancel()``ed) —
        lets a spec prove a lifecycle (``ShowWindow``/``HideWindow``) starts and stops
        exactly one repeating ticker, never stacks a second on a re-show (ADR 0291 D15)."""
        return int(self.g.ACTIVE_TICKER_COUNT())

    def questlog(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["questlog"]`` latest-wins active-quest-log snapshot (ADR 0211)
        as a Python dict ``{captured, ts, quests}``, or None if no walk has ever written the
        section (never captured). ``quests`` stays keyed by int questID (a keyed map, like
        `world_kills()` — not 1-indexed); each quest's ``objectives`` — a 1-indexed Lua array
        — is flattened to a Python list in position order, mirroring `loot()` / `deaths()`."""
        raw = self.char(realm, name).get("questlog")
        if not isinstance(raw, dict):
            return None
        quests_raw = raw.get("quests")
        quests = {}
        if isinstance(quests_raw, dict):
            for qid, q in quests_raw.items():
                if not isinstance(q, dict):
                    continue
                q = dict(q)
                objs = q.get("objectives")
                if isinstance(objs, dict):
                    q["objectives"] = [objs[k] for k in sorted(objs)]
                else:
                    q["objectives"] = []
                quests[qid] = q
        return {"captured": raw.get("captured"), "ts": raw.get("ts"), "quests": quests}

    # PvP record: honor kills, rank standing, battlegrounds (ADR 0124) -------
    def honor_gain(self, message: str) -> None:
        """Fire CHAT_MSG_COMBAT_HONOR_GAIN(arg1=message) — one honorable-kill combat line
        the ``["pvpKills"]`` capture parses (ADR 0124). Dispatches through the real OnEvent
        only if the addon registered the event (so the registration is itself under test)."""
        self.fire("CHAT_MSG_COMBAT_HONOR_GAIN", message)

    def honor_kill(self, victim: str, honor: int, rank: str | None = None) -> None:
        """Convenience wrapper over ``honor_gain`` that builds the enUS Classic honor
        message shape and fires it. With ``rank``:
        ``"<victim> dies, honorable kill Rank: <rank> (Estimated Honor Points: <honor>)"``;
        without (the low-level / no-rank victim):
        ``"<victim> dies, honorable kill (Estimated Honor Points: <honor>)"``. The parser
        must recover victim, victimRank (nil when absent), and the integer honor."""
        if rank is not None:
            msg = ("%s dies, honorable kill Rank: %s (Estimated Honor Points: %d)"
                   % (victim, rank, honor))
        else:
            msg = "%s dies, honorable kill (Estimated Honor Points: %d)" % (victim, honor)
        self.honor_gain(msg)

    def set_pvp_standing(self, *, rank: int = 8, rank_name: str = "Knight",
                         rank_progress: float = 0.5, honor_this_week: int = 12000,
                         honor_last_week: int = 20000, honor_currency: int = 3500,
                         kills: int = 4200, kills_today: int = 30,
                         kills_yesterday: int = 45) -> None:
        """Stage a readable PvP standing snapshot (ADR 0124) the addon reads through the
        Era honor globals. Defaults are a full, non-zero snapshot so a bare
        ``set_pvp_standing()`` + trigger writes a complete row; pass any field to override.
        Mirrors ``set_pvp_api_absent`` (the pcall-skip path)."""
        self.g.MOCK_SET_PVP_STANDING(rank, rank_name, rank_progress, honor_this_week,
                                     honor_last_week, honor_currency, kills, kills_today,
                                     kills_yesterday)

    # ADR 0357 harness additions: the Forever rank-points surface --------------
    def set_rank_points(self, renown_level=0, earned=0, threshold=750, week_cap=None,
                        season_cap=14) -> None:
        """Stage ``C_MajorFactions.GetMajorFactionProgressionInfo(2800)`` (nil for any other
        id) as a table with keys ``renownLevel``, ``renownReputationEarned``,
        ``renownLevelThreshold``, ``currentWeekProgressiveMaxLevel``, ``maxLevel``. A ``None``
        argument OMITS its key; any other value (a string, say) is passed through verbatim."""
        t = {"renownLevel": renown_level, "renownReputationEarned": earned,
             "renownLevelThreshold": threshold, "currentWeekProgressiveMaxLevel": week_cap,
             "maxLevel": season_cap}
        t = {k: v for k, v in t.items() if v is not None}
        self.g.MOCK_SET_RANK_POINTS(self._py_to_lua(t))

    def set_rank_points_answer(self, answer=None) -> None:
        """Make the progression call answer ``answer`` (default nil) outright."""
        self.g.MOCK_SET_RANK_POINTS(None if answer is None else self._py_to_lua(answer))

    def set_rank_points_raises(self) -> None:
        """Make the progression call RAISE."""
        self.g.MOCK_SET_RANK_POINTS_RAISES()

    def set_rank_titles(self, titles: dict) -> None:
        """Stage ``GetText(token, sex)``: ``{"PVP_RANK_5_0": "Scout", ...}``; unknown tokens
        answer nil. A non-string value is passed through verbatim."""
        self.g.MOCK_SET_RANK_TITLES(self._py_to_lua(titles))

    def set_get_text_raises(self, raises: bool = True) -> None:
        self.g.MOCK_SET_GETTEXT_RAISES(raises)

    def get_text_calls(self) -> list[tuple]:
        """Every ``GetText(token, sex)`` call so far, in order, as ``(token, sex)``."""
        raw = _to_py(self.g.MOCK.getTextCalls)
        return [(raw[k][1], raw[k][2]) for k in sorted(raw)] if isinstance(raw, dict) else []

    def set_arena_season(self, value=1) -> None:
        """Stage ``GetCurrentArenaSeason()``: a number, a non-number, ``None`` (nil) or the
        string ``"raise"``, which makes it raise."""
        self.g.MOCK_SET_ARENA_SEASON(value)

    def set_pvp_tallies(self, lifetime=None, today=None, yesterday=None) -> None:
        """Stage the multi-return of ``GetPVPLifetimeStats`` / ``GetPVPSessionStats`` /
        ``GetPVPYesterdayStats`` as tuples (first element is the honorable-kill count; a
        non-number first element stages a malformed answer; ``()`` answers nothing). ``None``
        leaves that accessor as it was."""
        for key, vals in (("lifetime", lifetime), ("today", today), ("yesterday", yesterday)):
            if vals is not None:
                vals = tuple(vals)
                self.g.MOCK_SET_PVP_TALLY(key, self._py_to_lua(
                    {i + 1: v for i, v in enumerate(vals)}), len(vals))

    def set_pvp_tally_raises(self, which: str, raises: bool = True) -> None:
        """Make one tally accessor (``"lifetime"``/``"today"``/``"yesterday"``) RAISE."""
        self.g.MOCK_SET_PVP_TALLY_RAISES(which, raises)

    def set_pvp_api_absent(self, absent: bool = True) -> None:
        """Make the CORE rank reads (``UnitPVPRank`` / ``GetPVPRankInfo``) ERROR, modelling
        a client build without the Era honor API (ADR 0124). The addon's pcall guard must
        then skip the standing snapshot WITHOUT clobbering any prior snapshot."""
        self.g.MOCK_SET_PVP_API_ABSENT(absent)

    def honor_xp_update(self) -> None:
        """Fire HONOR_XP_UPDATE — a standing-snapshot refresh trigger (ADR 0124)."""
        self.fire("HONOR_XP_UPDATE")

    def player_entering_world(self) -> None:
        """Fire PLAYER_ENTERING_WORLD — the fallback standing-snapshot trigger (ADR 0124)."""
        self.fire("PLAYER_ENTERING_WORLD")

    def set_bg_score(self, *, map: str = "Warsong Gulch", win: bool = True,
                     objectives: int = 2, honor_earned: int = 200, kills: int = 10,
                     deaths: int = 3, healing_done: int = 0,
                     damage_done: int = 50000) -> None:
        """Stage the end-state battleground scoreboard the ``["bgResults"]`` capture reads
        (ADR 0124). Staging a scoreboard sets the BG's end-state (``GetBattlefieldWinner()``
        returns non-nil), so the next ``battlefield_score_update()`` is an END fire (appends).
        ``win`` maps to winner 1 (Alliance, the mock player faction) / 0 (Horde). Leave the
        scoreboard UNSTAGED (or call ``clear_bg()``) to model a mid-BG /reload fire (winner
        nil → the addon must NOT append)."""
        self.g.MOCK_SET_BG_SCORE(map, 1 if win else 0, objectives, honor_earned,
                                 kills, deaths, healing_done, damage_done)

    def clear_bg(self) -> None:
        """Clear the staged scoreboard → ``GetBattlefieldWinner()`` returns nil (mid-BG /
        no BG). A ``battlefield_score_update()`` in this state must append nothing."""
        self.g.MOCK_CLEAR_BG()

    def battlefield_score_update(self) -> None:
        """Fire UPDATE_BATTLEFIELD_SCORE — the BG scoreboard trigger (ADR 0124). Dispatches
        through the real OnEvent only if the addon registered the event (so the registration
        is itself under test). Stage the scoreboard with ``set_bg_score`` first for an END
        fire; leave it unstaged for a mid-BG fire."""
        self.fire("UPDATE_BATTLEFIELD_SCORE")

    def pvp_kills(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["pvpKills"]`` append-only honor-kill ring as a Python list in
        key order (ADR 0124). parse_file yields the bare array as {1:…, 2:…}; flatten to a
        list. Empty if no honor kill has been captured yet. Each entry is
        ``{ts, victim, victimRank, honor}``. Mirrors ``loot()`` / ``deaths()``."""
        raw = self.char(realm, name).get("pvpKills")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def pvp_standing(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["pvpStanding"]`` latest-wins snapshot (ADR 0124) as a Python
        dict ``{ts, rank, rankName, rankProgress, honorThisWeek, honorLastWeek,
        honorCurrency, kills, killsToday, killsYesterday}``, or None if no snapshot has been
        written yet (the section is unwritten). Mirrors ``flightpoints()``."""
        raw = self.char(realm, name).get("pvpStanding")
        return raw if isinstance(raw, dict) else None

    def bg_results(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The character's ``["bgResults"]`` append-only battleground ring as a Python list
        in key order (ADR 0124). parse_file yields the bare array as {1:…, 2:…}; flatten to
        a list. Empty if no BG result has been captured yet. Each entry is
        ``{ts, map, win, objectives, honorEarned, kills, deaths, healingDone, damageDone}``.
        Mirrors ``pvp_kills()`` / ``loot()``."""
        raw = self.char(realm, name).get("bgResults")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # character stat-sheet snapshot (ADR 0126, corrected by ADR 0300) --------
    # A full, non-zero default sheet so a bare set_stats() + trigger + flush_timers() writes a
    # COMPLETE snapshot; pass any field to override. Resistances map to the harness-pinned WoW
    # school indices (fire=2, nature=3, frost=4, shadow=5, arcane=6). ADR 0300 R1 renamed/
    # removed the flat crit/hit keys: `sp`/`critPct`/`hitPct` are GONE (a stale kwarg now
    # raises TypeError below, rather than silently masking a writer typo), replaced by
    # `meleeCritPct`/`rangedCritPct`/`meleeHitPct`/`spellHitPct`. `dodgePct`/`parryPct`/
    # `blockPct` keep their names (now read through the real Era accessors, not the deleted
    # combat-rating/pre-8.0 globals).
    _STAT_DEFAULTS = {
        "str": 45, "agi": 30, "sta": 80, "int": 200, "spi": 150,
        "ap": 220, "rap": 110,
        "meleeCritPct": 12.5, "rangedCritPct": 9.0,
        "meleeHitPct": 6.0, "spellHitPct": 3.0,
        "defense": 315, "dodgePct": 8.2, "parryPct": 0.0, "blockPct": 0.0,
        "armor": 3500, "hpMax": 3200, "manaMax": 4800,
        "fireRes": 60, "natureRes": 20, "frostRes": 25, "shadowRes": 15, "arcaneRes": 10,
        # The buff/modifier halves (#28). Non-zero and mutually distinct, so every
        # multi-return accessor's slots differ and a wrong-slot read cannot pass. The
        # staged `armor`/`ap`/`rap`/`defense` above are what the GAME SHOWS; these are how
        # much of it came from an aura, and the stubs derive each base by subtraction.
        "armorPosBuff": 275, "apPosBuff": 63, "defenseModifier": 17, "statPosBuff": 48,
    }
    _RESIST_SCHOOL = {"fireRes": 2, "natureRes": 3, "frostRes": 4,
                      "shadowRes": 5, "arcaneRes": 6}

    # Non-zero, MUTUALLY DISTINCT (sp, critPct) defaults for all SEVEN spell-school indices
    # (ADR 0300 D2/R2) — distinct from each other AND from the UnitResistance mock's own
    # values, so a bare set_stats() yields a COMPLETE, unambiguous per-school snapshot too
    # (nothing here could be confused with a different school or with a resistance read).
    _SCHOOL_STAT_DEFAULTS = {
        1: (11, 1.1), 2: (22, 2.2), 3: (33, 3.3), 4: (44, 4.4),
        5: (55, 5.5), 6: (66, 6.6), 7: (77, 7.7),
    }

    def set_stats(self, **overrides) -> None:
        """Stage the readable character stat sheet (ADR 0126/0300) the debounced capture
        reads through the Era stat APIs (``UnitStat`` / ``UnitAttackPower`` /
        ``UnitRangedAttackPower`` / ``GetCritChance`` / ``GetRangedCritChance`` /
        ``GetHitModifier`` / ``GetSpellHitModifier`` / ``GetDodgeChance`` /
        ``GetParryChance`` / ``GetBlockChance`` / ``UnitDefense`` / ``UnitArmor`` /
        ``UnitResistance`` / ``UnitHealthMax`` / ``UnitPowerMax``). Defaults are a full
        non-zero sheet — including all seven spell schools (``set_school_stat``'s defaults,
        reseeded on every call so a bare ``set_stats()`` stays complete); pass any field name
        (see ``_STAT_DEFAULTS``) to override. Resistances land at the pinned WoW school
        indices. An unknown keyword (e.g. the retired ``sp``/``critPct``/``hitPct``) raises
        ``TypeError`` rather than silently doing nothing — ADR 0300 D6's whole point is that a
        stale mock must not manufacture a green. Mirrors ``set_pvp_standing``."""
        invalid = set(overrides) - set(self._STAT_DEFAULTS)
        if invalid:
            raise TypeError(
                "set_stats() got unexpected keyword argument(s): "
                f"{sorted(invalid)} (ADR 0300 removed sp/critPct/hitPct — did you mean "
                "meleeCritPct/rangedCritPct/meleeHitPct/spellHitPct, or "
                "set_school_stat() for per-school spell power/crit?)")
        fields = dict(self._STAT_DEFAULTS)
        fields.update(overrides)
        for k, v in fields.items():
            if k in self._RESIST_SCHOOL:
                self.g.MOCK_SET_RESIST(self._RESIST_SCHOOL[k], v)
            else:
                self.g.MOCK_SET_STAT(k, v)
        for school, (sp, crit_pct) in self._SCHOOL_STAT_DEFAULTS.items():
            self.g.MOCK_SET_SCHOOL_STAT(school, sp, crit_pct)

    def set_school_stat(self, school: int, *, spell_power: float, crit_pct: float) -> None:
        """Stage ONE magic school's spell power / spell crit % (ADR 0300 D2), read through
        ``GetSpellBonusDamage(school)`` / ``GetSpellCritChance(school)``. ``school`` is the
        SPELL SCHOOL index (1=Physical, 2=Holy, 3=Fire, 4=Nature, 5=Frost, 6=Shadow,
        7=Arcane) — NOT the ``UnitResistance`` index ``set_stats``' ``fireRes``/etc.
        overrides use; the two must never be conflated. Call AFTER ``set_stats()`` to
        override just one school away from its distinct default."""
        self.g.MOCK_SET_SCHOOL_STAT(school, spell_power, crit_pct)

    def set_stat_api_absent(self, *names: str) -> None:
        """Make one or more Era stat accessors ERROR (ADR 0300 D6/D8), modelling a client
        build without that API — the addon's per-read pcall guard must then nil just that
        field and append its name to the snapshot's ``degraded`` list, without skipping the
        rest of the snapshot. Each ``name`` is the bare accessor name for a zero-arg
        accessor (``"GetCritChance"``) or ``"Name(school)"`` for a per-school one
        (``"GetSpellBonusDamage(3)"``) — the exact string ADR 0300 R4 requires the addon to
        append to ``degraded``. Mirrors ``set_pvp_api_absent``. GitHub #44: this same keying
        also covers the eight multi-return accessors `captureStats` reads through a raw
        `pcall` rather than `readStat()` — ``"UnitStat(1)"``..``"UnitStat(5)"``,
        ``"UnitAttackPower"``, ``"UnitRangedAttackPower"``, ``"UnitDefense"``,
        ``"UnitArmor"``, ``"UnitResistance(2)"``..``"UnitResistance(6)"``,
        ``"UnitHealthMax"``, ``"UnitPowerMax(0)"`` — so a spec can model one of those going
        absent independent of its siblings, the same way it already could for the seven
        zero-arg / two per-school accessors above."""
        for name in names:
            self.g.MOCK_SET_STAT_API_ABSENT(name)

    def clear_stat_api_absent(self, *names: str) -> None:
        """Un-mark one or more accessors staged absent by ``set_stat_api_absent`` —
        models an accessor RECOVERING between two captures within the same test (the only
        way to prove the debounced snapshot wholesale-OVERWRITES its ``degraded`` list
        rather than merging across captures). Mirrors ``clear_bg``."""
        for name in names:
            self.g.MOCK_CLEAR_STAT_API_ABSENT(name)

    # secret-value staging (ADR 0332 D4, harness addition 3) --------------------
    # life state (ADR 0383) --------------------------------------------------
    _LIFE_STATES = ("alive", "dead", "ghost")

    def set_life_state(self, state: str) -> None:
        """Stage the player's life state for `UnitIsDeadOrGhost` / `UnitIsGhost` / `UnitIsDead` /
        `UnitHealth`: "alive" (the default on every boot), "dead" (corpse) or "ghost"
        (released). Plain booleans, as measured on Forever. Raises on an unknown state."""
        if state not in self._LIFE_STATES:
            raise ValueError(f"unknown life state {state!r}; expected one of {self._LIFE_STATES}")
        self.g.MOCK_SET_LIFE_STATE(state)

    def set_unit_health(self, value) -> None:
        """Stage `UnitHealth("player")`: an int, `"secret"` (the sentinel), or `None` to restore
        the default. The default is the secret sentinel on a profile that lists `issecretvalue`
        (Forever: measured secret at every read), a number on Era (0 dead/ghost, 100 alive)."""
        self.g.MOCK_SET_UNIT_HEALTH(value)

    def set_life_api_error(self, *names: str, flag: bool = True) -> None:
        """Make the named life accessors RAISE (flag False restores). Mirrors
        `set_stat_api_absent`."""
        for n in names:
            self.g.MOCK_SET_LIFE_API(n, "raise", flag)

    def set_life_api_secret(self, *names: str, flag: bool = True) -> None:
        """Make the named life accessors answer the secret sentinel (flag False restores).
        Mirrors `set_stat_secret`."""
        for n in names:
            self.g.MOCK_SET_LIFE_API(n, "secret", flag)

    def event_at(self, t: int, event: str, state: str | None = None, *args) -> None:
        """`set_time(t)`, then `set_life_state(state)` when given, then `fire(event, *args)`."""
        self.set_time(t)
        if state is not None:
            self.set_life_state(state)
        self.fire(event, *args)

    def set_stat_secret(self, *names: str) -> None:
        """Make one or more Era stat accessors answer ``MOCK.SECRET_VALUE`` in place of
        EVERY numeric value they normally return, on every call (ADR 0332 D1/D4) — the
        call itself still SUCCEEDS (unlike ``set_stat_api_absent``, which makes the call
        error), it just hands back the sentinel. Whole-accessor granularity, keyed
        exactly like ``set_stat_api_absent``: the bare accessor name (``"UnitArmor"``)
        or ``"Name(school)"`` for a per-school one (``"GetSpellBonusDamage(3)"``)."""
        for name in names:
            self.g.MOCK_SET_STAT_SECRET(name)

    def clear_stat_secret(self, *names: str) -> None:
        """Un-mark one or more accessors staged secret by ``set_stat_secret`` — models
        the restriction lifting for just that accessor. Mirrors ``clear_stat_api_absent``."""
        for name in names:
            self.g.MOCK_CLEAR_STAT_SECRET(name)

    # Every accessor name `captureStats` reads (mirrors the accessor set `set_stats`
    # stages values for / `set_stat_api_absent` can degrade), so `set_stats_restricted`
    # can mark or clear ALL of them in one call — the harness's model of "the whole
    # stat sheet is unreadable right now" (ADR 0332 Context: every predicate answers
    # secret at once, in combat).
    _STAT_ACCESSOR_NAMES = (
        "UnitStat", "UnitAttackPower", "UnitRangedAttackPower",
        "GetCritChance", "GetRangedCritChance", "GetHitModifier", "GetSpellHitModifier",
        "UnitDefense", "UnitDefenseSkill", "GetDodgeChance", "GetParryChance", "GetBlockChance",
        "UnitArmor", "UnitResistance", "UnitHealthMax", "UnitPowerMax",
        *(f"GetSpellBonusDamage({school})" for school in range(1, 8)),
        *(f"GetSpellCritChance({school})" for school in range(1, 8)),
    )

    def set_stats_restricted(self, flag: bool) -> None:
        """Mark (``flag=True``) or unmark (``flag=False``) EVERY stat accessor
        ``captureStats`` reads as secret in one call (ADR 0332 D1/D2/D4) — the harness's
        model of "the client is in combat, so the whole stat sheet reads secret right
        now." ``flag`` is required (no default) so a call site always states its intent
        explicitly."""
        if flag:
            self.set_stat_secret(*self._STAT_ACCESSOR_NAMES)
        else:
            self.clear_stat_secret(*self._STAT_ACCESSOR_NAMES)

    def equipment_changed(self) -> None:
        """Fire PLAYER_EQUIPMENT_CHANGED — a stat-sheet snapshot trigger (ADR 0126). Arms the
        debounced capture; call ``flush_timers()`` to settle it. Dispatches through the real
        OnEvent only if the addon registered the event (so registration is under test)."""
        self.fire("PLAYER_EQUIPMENT_CHANGED")

    def unit_stats(self) -> None:
        """Fire UNIT_STATS — a stat-sheet snapshot trigger (ADR 0126)."""
        self.fire("UNIT_STATS")

    def combat_rating_update(self) -> None:
        """Fire COMBAT_RATING_UPDATE — a stat-sheet snapshot trigger (ADR 0126)."""
        self.fire("COMBAT_RATING_UPDATE")

    def player_regen_enabled(self) -> None:
        """Fire PLAYER_REGEN_ENABLED — "combat has ended" (ADR 0332 D3). Registered on
        every client (the event itself is universal, not accessor-gated), so on a client
        that never skipped a snapshot (nothing pending) this is a no-op. When a prior
        stat-sheet capture was skipped for being secret, this arms the ORDINARY
        debounced snapshot (``flush_timers()`` still settles it) — if that retry is
        itself still secret, nothing is written and the retry stays owed for the next
        firing."""
        self.fire("PLAYER_REGEN_ENABLED")

    def flush_timers(self) -> None:
        """Deliver the addon's queued one-shot ``C_Timer.After`` callbacks — the harness
        stand-in for the client firing the debounce timer (ADR 0126). Arm a snapshot with a
        trigger (``equipment_changed`` / ``unit_stats`` / ``combat_rating_update`` /
        ``login``) then call this to write the settled stat sheet."""
        self.g.FLUSH_TIMERS()

    def flush_tickers(self) -> None:
        """Deliver every non-cancelled ``C_Timer.NewTicker`` handle's callback ONCE — the
        harness stand-in for the client firing a repeating tick (ADR 0291 D15). Unlike
        ``flush_timers`` this does NOT clear the underlying queue: a ticker repeats, so
        calling this again delivers the SAME entries again (call ``set_time`` between
        flushes to model the clock actually advancing a tick)."""
        self.g.FLUSH_TICKERS()

    def ticker_intervals(self) -> list[float]:
        """Every non-cancelled ``C_Timer.NewTicker`` interval (seconds), in registration
        order (ADR 0323 harness addition 7) — ``ACTIVE_TICKER_COUNT()`` only counts; this
        also pins the EXACT seconds argument each running ticker was armed with (e.g.
        proving a minutes-to-seconds conversion, or that changing a setting re-arms the
        ticker at the new value rather than leaving the old one running)."""
        raw = _to_py(self.g.TICKER_INTERVALS())
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def run_slash(self, cmd: str) -> bool:
        """Type a slash command through the client's generic resolution (ADR 0323
        harness addition 6, promoted out of ``tests/auctionflipper_mock.py``'s former
        private ``MOCK_RUN_SLASH`` copy): scans every registered ``SLASH_<KEY><n>``
        global for ``cmd``, exactly like the real client resolving ``/flip`` or
        ``/marketscanner`` to whichever addon registered it. Returns ``False`` if
        nothing claimed the command."""
        return bool(self.g.MOCK_RUN_SLASH(cmd))

    def stats(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["stats"]`` latest-wins stat-sheet snapshot (ADR 0126/0300) as a
        Python dict ``{ts, str, agi, sta, int, spi, ap, rap, meleeCritPct, rangedCritPct,
        meleeHitPct, spellHitPct, defense, dodgePct, parryPct, blockPct, armor, fireRes,
        frostRes, arcaneRes, shadowRes, natureRes, hpMax, manaMax, schools, degraded}``, or
        None if no snapshot has been written yet (the section is unwritten). ``schools`` (ADR
        0300 D2), if present, is coerced to a dict keyed by PYTHON INT (never trust lupa's own
        key typing — a Lua array index can round-trip as a float) mapping to ``{sp, critPct}``.
        ``degraded`` (ADR 0300 D8), if present, is flattened from the Lua-array-as-dict shape
        into a Python list in key order, mirroring ``session()``/``levelups()`` — an EMPTY Lua
        array (``{}``) flattens to ``[]``, not dropped. A section from before this ADR (no
        ``schools``/``degraded`` key at all) is passed through as-is — neither key is
        fabricated. Mirrors ``pvp_standing()``."""
        raw = self.char(realm, name).get("stats")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        schools = out.get("schools")
        if isinstance(schools, dict):
            out["schools"] = {int(k): v for k, v in schools.items()}
        degraded = out.get("degraded")
        if isinstance(degraded, dict):
            out["degraded"] = [degraded[k] for k in sorted(degraded)]
        return out

    # reputation (ADR 0100 addon-level coverage) -----------------------------
    def set_reputation_factions(self, factions: list[dict]) -> None:
        """Stage the faction list ``GetFactionInfo``/``GetNumFactions`` enumerate, in
        ENUMERATION order. Each entry: ``{name, factionID, standing, min=0, max=0, cur=0,
        isHeader=False}`` — a pure organizational header omits ``factionID``/``standing``
        (or passes them as ``None``, which ``_py_to_lua`` drops as an absent field), matching
        the real client. Replaces any previously staged list wholesale."""
        self.g.MOCK_SET_FACTIONS(self._py_to_lua(factions))

    def set_faction_standing(self, faction_id: int, standing) -> None:
        """Mutate ONE staged faction's standing (`cur` / `currentStanding`) mid-sequence WITHOUT
        firing `UPDATE_FACTION` (ADR 0336) -- the caller fires it, or not, to order the change
        against the quest events. Pass `a.g.MOCK.SECRET_VALUE` to stage a secret standing."""
        self.g.MOCK_SET_FACTION_STANDING(faction_id, standing)

    def set_reputation_error(self, b: bool = True) -> None:
        """Make every faction read (`GetFactionInfo` and `C_Reputation.GetFactionDataByIndex`)
        raise (ADR 0336: the "reputation walk failed" input)."""
        self.g.MOCK_SET_REP_ERROR(b)

    def set_map_id(self, map_id) -> None:
        """Set what `C_Map.GetBestMapForUnit("player")` answers, without touching the
        zone/coordinate state `set_location` also stages (ADR 0336). `None` answers nil."""
        self.g.MOCK_SET_MAPID(map_id)

    def set_map_secret(self, flag: bool = True) -> None:
        """Make `C_Map.GetBestMapForUnit` answer `MOCK.SECRET_VALUE` (ADR 0332 idiom,
        reused for the ADR 0336 map read)."""
        self.g.MOCK_SET_MAP_SECRET(flag)

    def set_journalator_loaded(self, loaded: bool) -> None:
        """Define (`True`) or nil (`False`) the global `Journalator` table (ADR 0336 D6):
        Journalator's own `Source/Objects.lua` defines `Journalator = {...}`, which is the
        existence test the quest ledger gates on. Default at boot: loaded on the
        `classic_era*` profiles, not on `forever`. Callable after boot (the gate is read at
        event time)."""
        g = self.lua.globals()
        g.Journalator = self.lua.table() if loaded else None

    # ── ADR 0623 harness additions: the Ironledger_Market flip marker Ironledger_Capture reads ────
    def set_flip_marker(self, value=None) -> None:
        """Make the Lua global `Ironledger_Market` a table `{flipPurchase = value}` (the marker the
        flipper raises around its purchase calls; ADR 0623 D1). `None` -> an EMPTY table (the
        field nil); `"secret"` -> the secret sentinel; a dict -> a Lua table; any other value
        verbatim. A rawset, so a hostile metatable can't interfere."""
        g = self.lua.globals()
        t = self.lua.table()
        if value is not None:
            if isinstance(value, dict):
                value = self.lua.table_from(value)
            t["flipPurchase"] = self._taxi_val(value)
        g.Ironledger_Market = t

    def remove_market_scanner(self) -> None:
        """Nil the global `Ironledger_Market` (Ironledger_Market not loaded)."""
        self.lua.globals().Ironledger_Market = None

    def set_market_scanner_global(self, value) -> None:
        """Make the global `Ironledger_Market` a NON-table value (`"x"`, `5`, `True`)."""
        self.lua.globals().Ironledger_Market = value

    def set_hostile_market_scanner(self) -> None:
        """Make `Ironledger_Market` a table whose metatable `__index` raises, so reading
        `Ironledger_Market.flipPurchase` errors."""
        self.lua.execute(
            'Ironledger_Market = setmetatable({}, { __index = function() error("hostile marker") end })')

    def flip_marks(self) -> list[dict]:
        """Every recorded auction call's `{call, marker}` (the value of `Ironledger_Market.flipPurchase`
        at call time, nil -> None), in call order, across the purchase and search stubs."""
        raw = _to_py(self.g.MOCK_AUC_MARKS())
        rows = [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else list(raw or [])
        return [{"call": r["call"], "marker": r.get("marker")} for r in rows]

    def make_auction_call_raise(self, call: str, on: bool = True) -> None:
        """Make the stubbed `C_AuctionHouse.<call>` record its mark and then `error("boom")`."""
        self.g.MOCK_AUC_RAISE(call, on)

    def pending_timer_delays(self) -> list:
        """The `sec` argument of every queued `C_Timer.After`, in arming order (ADR 0336) --
        `flush_timers()` hides the delay value; this pins the settle window itself."""
        raw = _to_py(self.g._PENDING_TIMER_DELAYS)
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    # ── ADR 0394 harness additions: pets, the shared GUID helper, the class id ──────────────
    def ns_call(self, name: str, *args):
        """Call `ns.<name>(*args)` on this boot's shared addon namespace table (the `ns` every
        toc file receives as its second vararg) and return the Lua result: a multi-return as a
        tuple, a single value bare, no return (or a lone nil) as None. Raises AttributeError
        when the addon never defined `ns.<name>`."""
        fn = self._ns[name]
        if fn is None:
            raise AttributeError(f"ns.{name} is not defined by the addon")
        return fn(*args)

    def set_class(self, token: str, class_id: int | None, unit: str = "player") -> None:
        """Stage `UnitClass(unit)` as (localizedName, TOKEN, classID) like the real client
        (Warlock = ("WARLOCK", 9), Hunter = ("HUNTER", 3), Mage = ("MAGE", 8)). `class_id=None`
        models a client that answers no third return. Call AFTER any `add_unit` of the same unit."""
        self.g.MOCK_SET_CLASS(unit, token, class_id)

    def set_pet_unit(self, guid, name, family_name, family_id, level=17, hp_max=0, power_max=0,
                     power_type=0, has_ui: bool = True) -> None:
        """Stage the player's pet unit: `UnitGUID("pet")`, `UnitName("pet")`, `UnitLevel("pet")`,
        `UnitCreatureFamily("pet")` -> (family_name, family_id) (nothing when `family_name` is
        None; just the name when `family_id` is None), `UnitHealthMax` / `UnitPowerMax("pet")`,
        `UnitPowerType("pet")` and `HasPetUI()` -> `has_ui`. Replaces the whole unit (any pet
        secrecy is cleared); does NOT fire an event."""
        self.g.MOCK_SET_PET_UNIT(guid, name, family_name, family_id, level, hp_max, power_max,
                                 power_type, bool(has_ui))

    def set_pet_unit_secret(self, *fields: str, flag: bool = True) -> None:
        """Make the staged pet unit's `family` (UnitCreatureFamily, both returns), `name`
        (UnitName) or `level` (UnitLevel) answer the secret sentinel. Call after `set_pet_unit`."""
        for f in fields:
            if f not in ("family", "name", "level"):
                raise ValueError(f"unknown pet unit field {f!r}")
            self.g.MOCK_SET_PET_SECRET(f, bool(flag))

    def dismiss_pet(self) -> None:
        """Remove the pet unit: `UnitGUID("pet")` is nil, `UnitCreatureFamily("pet")` answers
        nothing and `HasPetUI()` is false. Fires nothing."""
        self.g.MOCK_DISMISS_PET()

    def set_pet_book(self, entries, count=None) -> None:
        """Stage the pet bank of `C_SpellBook`: `HasPetSpells()` -> (len(entries), "PET") (nothing
        for an empty list or None; `count` overrides the answer, 0 included) and
        `GetSpellBookItemInfo(slot, Enum.SpellBookSpellBank.Pet)` -> the entry table. Entries use
        the client's key names: `spellID` (omit for a command or stance), `actionID`, `name`,
        `subName`, `isPassive`, `itemType`. A `None` entry is a slot the client answers nil for.
        Any other bank answers nil."""
        if entries is None:
            self.g.MOCK_SET_PET_BOOK(None, None, None)
            return
        lua_entries = self.lua.table()
        for i, e in enumerate(entries, start=1):
            if e is not None:
                lua_entries[i] = self._py_to_lua(e)
        self.g.MOCK_SET_PET_BOOK(lua_entries, len(entries), count)

    def pet_book_calls(self) -> list[tuple]:
        """Every `C_SpellBook.GetSpellBookItemInfo` call as `(slot, bank)`, in order."""
        raw = _to_py(self.g.MOCK_PET_BOOK_CALLS())
        if not isinstance(raw, dict):
            return []
        return [(int(raw[k]["slot"]), raw[k].get("bank")) for k in sorted(raw)]

    def set_pet_bar(self, slots) -> None:
        """Stage `GetPetActionInfo(1..10)`. `slots` maps slot -> a dict or None (an empty slot,
        which answers a single nil). Dict keys: `name`, `texture`, `isToken` (True for a command
        or stance token), `isActive`, `autoCastAllowed`, `autoCastEnabled`, `spellID`. Values may
        be `self.SECRET`."""
        t = self.lua.table()
        for i, s in (slots or {}).items():
            if s is not None:
                t[int(i)] = self._py_to_lua(s)
        self.g.MOCK_SET_PET_BAR(t)

    # Every pet stat field `set_pet_stats` stages (Lua `MOCK.petStatDefaults`): per-return values,
    # distinct from each other, so a wrong-slot or wrong-accessor read fails a spec.
    _PET_STAT_FIELDS = (
        "armor", "armorPosBuff", "apBase", "apPos", "apNeg", "dmgMin", "dmgMax", "dmgOffMin",
        "dmgOffMax", "dmgPosBonus", "dmgNegBonus", "dmgPercent", "attackSpeed", "spellPower",
        "petHit", "petSpellHit", "petMeleeHaste", "spellHaste", "fireRes", "natureRes",
        "frostRes", "shadowRes", "arcaneRes")

    def set_pet_stats(self, **overrides) -> None:
        """Reset the pet stat sheet to its distinct defaults, then apply `overrides`. `armor` is
        the EFFECTIVE value (the base is `armor - armorPosBuff`); `apBase` / `apPos` / `apNeg` are
        the three `UnitAttackPower("pet")` returns; resistances are `fireRes` (school 2) ..
        `arcaneRes` (6). An unknown keyword raises TypeError."""
        invalid = set(overrides) - set(self._PET_STAT_FIELDS)
        if invalid:
            raise TypeError(f"set_pet_stats() got unexpected keyword argument(s): {sorted(invalid)}")
        self.g.MOCK_PET_RESET_STATS()
        for k, v in overrides.items():
            self.g.MOCK_PET_SET_STAT(k, v)

    def set_pet_stat_secret(self, *names: str, flag: bool = True) -> None:
        """Make pet-scope accessors answer the secret sentinel in every slot (the call succeeds).
        Keyed by bare accessor name (`"UnitArmor"`, `"GetPetMeleeHaste"`, `"UnitResistance"`) or
        `"UnitResistance(4)"` / `"UnitPowerMax(0)"` for one argument. Player stats unaffected."""
        for n in names:
            self.g.MOCK_PET_SET_SECRET(n, bool(flag))

    def set_pet_stat_absent(self, *names: str, flag: bool = True) -> None:
        """Make pet-scope accessors RAISE (same keying as `set_pet_stat_secret`)."""
        for n in names:
            self.g.MOCK_PET_SET_ABSENT(n, bool(flag))

    def pet_stat_calls(self, name: str) -> int:
        """How many times the pet-scope accessor `name` was called (`UnitCreatureFamily` counts
        only calls for unit "pet")."""
        return int(self.g.MOCK_PET_CALLS(name))

    # ── ADR 0397 harness additions: Hunter pet accessors and the stable ────────────────────
    _HUNTER_FIELDS = (("experience", "GetPetExperience"), ("loyalty", "GetPetLoyalty"),
                      ("happiness", "GetPetHappiness"), ("training", "GetPetTrainingPoints"),
                      ("food", "GetPetFoodTypes"))

    def set_hunter_pet_info(self, experience=(0, 1900), loyalty="Rebellious", happiness=(3, 125, 20),
                            training=(0, 0), food=("Meat",)) -> None:
        """Stage the five Hunter pet accessors with the values measured on the Forever beta:
        `GetPetExperience()` -> `experience` (xp, xpNeeded), `C_PetInfo.GetPetLoyalty()` ->
        `loyalty` (a string), `GetPetHappiness()` -> `happiness` (happiness, damagePct, loyaltyRate),
        `GetPetTrainingPoints()` -> `training` (total, used), `GetPetFoodTypes()` -> a 1-indexed
        table of `food`. `None` makes that accessor answer nothing; `self.SECRET` answers the
        secret sentinel (for a tuple field, a tuple containing it). Replaces prior staging; fires
        no event."""
        staged = {"experience": experience, "loyalty": loyalty, "happiness": happiness,
                  "training": training, "food": food}
        for key, fn in self._HUNTER_FIELDS:
            val = staged[key]
            if val is None:
                self.g.MOCK_SET_HUNTER_RET(fn, None)
                continue
            if key == "food":
                rets = [self._py_to_lua(list(val)) if isinstance(val, (list, tuple)) else val]
            elif isinstance(val, tuple):
                rets = list(val)
            else:
                rets = [val]
            packed = self.lua.table()
            for i, v in enumerate(rets, start=1):
                packed[i] = v
            packed["n"] = len(rets)
            self.g.MOCK_SET_HUNTER_RET(fn, packed)

    def hunter_pet_calls(self, name: str) -> int:
        """How many times the Hunter accessor `name` ('GetPetExperience', 'GetPetLoyalty', ...)
        was called."""
        return int(self.g.MOCK_HUNTER_CALLS(name))

    def set_stable_pets(self, slots: dict, num_slots=2) -> None:
        """Stage `C_StableInfo.GetStablePetInfo(i)` -> the PetInfo dict for `slots[i]` (nothing
        for a missing slot or None) and `GetNumStableSlots()` -> `num_slots` (None answers
        nothing). PetInfo keys follow StableInfoDocumentation.lua: petNumber, creatureID, name,
        familyName, level, loyaltyLevel, loyaltyName, happinessLevel, experience,
        experienceNeeded, petAbilities (a list of spell ids). A field value may be `self.SECRET`.
        Replaces the whole stable; fires no event."""
        t = self.lua.table()
        for i, info in (slots or {}).items():
            if info is not None:
                t[int(i)] = self._py_to_lua(info)
        self.g.MOCK_SET_STABLE(t, num_slots)

    def stable_calls(self) -> list[int]:
        """Every index passed to `C_StableInfo.GetStablePetInfo`, in call order."""
        raw = _to_py(self.g.MOCK_STABLE_CALLS())
        if not isinstance(raw, dict):
            return []
        return [int(raw[k]) for k in sorted(raw)]

    def stable_num_slots_calls(self) -> int:
        """How many times `C_StableInfo.GetNumStableSlots` was called."""
        return int(self.g.MOCK_STABLE_NUM_CALLS())

    def stable_list_calls(self, name: str) -> int:
        """How many times `C_StableInfo.GetActivePetList` / `GetStabledPetList` was called
        (the addon must never call either, ADR 0397 D2)."""
        return int(self.g.MOCK_STABLE_LIST_CALLS(name))

    def pets(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's `["pets"]` section as plain Python, or None while it is unwritten:
        `{activeKey (None when absent), pets: {key: record}}` where each record's `spells` is a
        list in book order, `bar` a dict keyed by int slot, `stats.res` a dict keyed by int
        school and `stats.degraded` a list. An empty Lua table under any of those reads as
        `[]` / `{}`."""
        raw = self.char(realm, name).get("pets")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        out.setdefault("activeKey", None)
        pets = out.get("pets")
        if isinstance(pets, dict):
            fixed = {}
            for key, rec in pets.items():
                rec = dict(rec) if isinstance(rec, dict) else rec
                if isinstance(rec, dict):
                    sp = rec.get("spells")
                    if isinstance(sp, dict):
                        rec["spells"] = [sp[k] for k in sorted(sp)]
                    bar = rec.get("bar")
                    if isinstance(bar, dict):
                        rec["bar"] = {int(k): v for k, v in bar.items()}
                    hunter = rec.get("hunter")
                    if isinstance(hunter, dict):
                        hunter = dict(hunter)
                        if isinstance(hunter.get("diet"), dict):
                            hunter["diet"] = [hunter["diet"][k] for k in sorted(hunter["diet"])]
                        rec["hunter"] = hunter
                    st = rec.get("stats")
                    if isinstance(st, dict):
                        st = dict(st)
                        if isinstance(st.get("res"), dict):
                            st["res"] = {int(k): v for k, v in st["res"].items()}
                        if isinstance(st.get("degraded"), dict):
                            st["degraded"] = [st["degraded"][k] for k in sorted(st["degraded"])]
                        rec["stats"] = st
                fixed[key] = rec
            out["pets"] = fixed
        return out

    # ── ADR 0359 harness additions: the C_EquipmentSet mock ───────────────────────
    def create_equipment_set(self, name, items=None, ignored=(), icon=132341,
                             assigned_spec=None, fire_events=True) -> int:
        """Save a set: the LOWEST FREE id from 0 (a deleted id is reused, measured), `items`
        a `{slot: item_id}` dict, `ignored` the ignored slots. Fires EQUIPMENT_SETS_CHANGED
        unless `fire_events=False` (a change the addon does not see). Returns the id."""
        return int(self.g.MOCK_EQS_CREATE(
            name, self._py_to_lua(dict(items or {})), self._py_to_lua(list(ignored)),
            icon, assigned_spec, bool(fire_events)))

    def delete_equipment_set(self, set_id, fire_events=True) -> None:
        self.g.MOCK_EQS_DELETE(set_id, bool(fire_events))

    def rename_equipment_set(self, set_id, name, fire_events=True) -> None:
        """A rename keeps the id (measured)."""
        self.g.MOCK_EQS_RENAME(set_id, name, bool(fire_events))

    def modify_equipment_set(self, set_id, items=None, ignored=None, fire_events=True) -> None:
        """Replace the set's `{slot: item_id}` items and/or its ignored slots."""
        self.g.MOCK_EQS_MODIFY(
            set_id, None if items is None else self._py_to_lua(dict(items)),
            None if ignored is None else self._py_to_lua(list(ignored)), bool(fire_events))

    def assign_spec_to_set(self, set_id, spec, fire_events=True) -> None:
        """`AssignSpecToEquipmentSet(set_id, spec)`; `None` clears the assignment."""
        self.g.MOCK_EQS_ASSIGN(set_id, spec, bool(fire_events))

    def set_equipment_set_lost(self, set_id, n: int) -> None:
        """The set's settled `numLost` (items neither worn nor in the bags)."""
        self.g.MOCK_EQS_LOST(set_id, n)

    def wear_equipment_set(self, set_id) -> None:
        """Put every item of the set on the worn-slot table, firing nothing (the start state
        'this set is worn')."""
        self.g.MOCK_EQS_WEAR(set_id)

    def set_worn(self, slot: int, item_id) -> None:
        """A HAND change of one slot (`item_id=None` unequips): fires only
        PLAYER_EQUIPMENT_CHANGED(slot), never a swap event (measured)."""
        self.g.MOCK_EQS_SET_WORN(slot, item_id)

    def swap_equipment_set(self, set_id, ok: bool = True, missing_item: bool = False) -> None:
        """A swap: EQUIPMENT_SWAP_PENDING, the worn slots change to the set's non-ignored
        items, EQUIPMENT_SWAP_FINISHED(ok, set_id), then one PLAYER_EQUIPMENT_CHANGED per
        changed slot. `set_id=None` is the nil-payload swap; `ok=False` changes nothing;
        `missing_item=True` leaves one slot unequipped, raises the set's numLost to 1 and
        still reports result true (measured)."""
        self.g.MOCK_EQS_SWAP(set_id, bool(ok), bool(missing_item))

    def refuse_swap(self, set_id=None) -> None:
        """A swap the client refuses: only UI_ERROR_MESSAGE fires (measured)."""
        self.g.MOCK_EQS_REFUSE()

    def set_can_use_equipment_sets(self, flag: bool) -> None:
        """`CanUseEquipmentSets()` answers `flag`; when False the id list also answers empty."""
        self.g.MOCK_EQS_CAN_USE(bool(flag))

    def set_bags_cold(self, flag: bool = True) -> None:
        """The measured fresh-login skew: while cold, a set's bag-held items read as lost
        (`numInInventory` 0, `numLost` raised). `settle_item_data()` ends it."""
        self.g.MOCK_EQS_COLD(bool(flag))

    def settle_item_data(self) -> None:
        self.g.MOCK_EQS_COLD(False)

    def set_equipment_secret(self, *what: str) -> None:
        """Make reads secret. Each `what` is `kind`, `kind:setId` or `items:setId:slot` with
        kind in ids, isEquipped, name, numLost, assignedSpec, items; plus the bare
        `swap_setid` / `swap_result` (the EQUIPMENT_SWAP_FINISHED payload)."""
        for key in what:
            self.g.MOCK_EQS_SECRET(key, True)

    def clear_equipment_secret(self, *what: str) -> None:
        for key in what:
            self.g.MOCK_EQS_SECRET(key, False)

    def equipment_set_calls(self) -> list[str]:
        """Every `C_EquipmentSet.<name>` call the ADDON has made, by name, in order."""
        raw = _to_py(self.g.MOCK_EQS_CALLS())
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def db_holds_secret(self) -> bool:
        """True when the SavedVariables table holds the secret sentinel anywhere (`db()` drops
        a secret, so a stored one would read as an absent key)."""
        return bool(self.g.MOCK_DB_HOLDS_SECRET())

    def equipment_sets(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The `["equipmentSets"]` section, or None when unwritten. Lua arrays are flattened:
        `sets` is a list (in written order), each set's `ignored` a list, `items` a
        `{slot: item_id}` dict (an empty table reads `{}`, an absent key stays absent)."""
        raw = self.char(realm, name).get("equipmentSets")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        if "sets" in out:
            sets = out["sets"]
            out["sets"] = [dict(sets[k]) for k in sorted(sets)] if isinstance(sets, dict) else sets
            for s in out["sets"]:
                if isinstance(s.get("ignored"), dict):
                    ig = s["ignored"]
                    s["ignored"] = [ig[k] for k in sorted(ig)]
        return out

    def equipment_swaps(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The `["equipmentSwaps"]` array as a list (empty when unwritten)."""
        raw = self.char(realm, name).get("equipmentSwaps")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def set_reputation_api(self, which: str) -> None:
        """Select which header-expansion surface is exposed: ``"c_reputation"`` (default —
        only ``C_Reputation.ExpandAllFactionHeaders``/``GetNumFactions`` exist) or
        ``"legacy"`` (only the global ``ExpandAllFactionHeaders`` exists) — drives one arm at
        a time of the addon's ``if C_Reputation... elseif ExpandAllFactionHeaders...``
        fallback."""
        self.g.MOCK_SET_REPUTATION_API(which)

    def set_reputation_expand_refire(self, b: bool) -> None:
        """Whether the mock ``ExpandAllFactionHeaders`` re-fires ``UPDATE_FACTION``
        synchronously, modelling the real client (default ``True`` — set ``False`` only to
        isolate a spec from the live re-entrancy bug this mock exists to expose)."""
        self.g.MOCK_SET_EXPAND_REFIRE(b)

    def reputation_expand_calls(self) -> int:
        """How many times the mock ``ExpandAllFactionHeaders`` has been called so far
        (across BOTH the ``c_reputation`` and ``legacy`` surfaces — only one is ever wired at
        a time)."""
        return int(self.g.MOCK_EXPAND_CALLS())

    def reputation_snapshot_reads(self) -> int:
        """How many times the mock ``GetNumFactions`` has been read so far — a completed
        snapshot CYCLE, distinct from ``reputation_expand_calls()``: a re-entrant level whose
        OWN ``ExpandAllFactionHeaders`` call raised (past the mock's depth limit) never
        reaches this read, so this counts only cycles that ran all the way to a write. A
        correctly guarded addon reads this exactly once per real ``UPDATE_FACTION``."""
        return int(self.g.MOCK_NUM_FACTIONS_CALLS())

    def reputation(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["reputation"]`` latest-wins snapshot (ADR 0100) as a Python
        dict ``{ts, factions}``, with ``factions`` flattened from the Lua-array-as-dict shape
        into a Python list of ``{id, name, group, standing, min, max, cur, seq}`` dicts in
        enumeration order (mirrors ``session()``/``levelups()``). ``None`` if no snapshot has
        been written yet (the section is unwritten). An empty array flattens to ``[]``, not
        dropped."""
        raw = self.char(realm, name).get("reputation")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        factions = out.get("factions")
        if isinstance(factions, dict):
            out["factions"] = [factions[k] for k in sorted(factions)]
        elif factions is None:
            out["factions"] = []
        return out

    # ── Legacy System (ADR 0375, red-phase #1 harness addition) ─────────────
    # Measured ids (forever_beta_1.60.1.70291_legacy.json `constants`): the professions/
    # adventure/progression tree ids, the points trait-currency id, and the reward-track
    # (renown) faction id. `set_legacy_constants` remembers the last-staged ids on the
    # instance so `set_legacy_config`/`set_legacy_account` can default to "whichever tree/
    # currency/faction id Constants.LegacyConsts currently names" without repeating them.
    _LEGACY_DEFAULT_IDS = {
        "LEGACY_TREE_PROFESSIONS_ID": 1187,
        "LEGACY_TREE_ADVENTURE_ID": 1188,
        "LEGACY_TREE_PROGRESSION_ID": 1189,
        "LEGACY_POINTS_TRAIT_CURRENCY_ID": 4225,
        "LEGACY_REWARD_TRACK_FACTION_ID": 2802,
    }

    def set_legacy_constants(self, **overrides) -> None:
        """Stage ``Constants.LegacyConsts`` (ADR 0375 D2): defaults to the measured ids
        (professions 1187, adventure 1188, progression 1189, currency 4225, faction 2802)
        — override any by keyword; pass ``None`` for a key to model it MISSING from the
        table entirely (D2: "any nil... that capture pass writes nothing"). Remembered on
        this instance so later ``set_legacy_config``/``set_legacy_account`` calls default
        to the CURRENT ids without repeating them."""
        invalid = set(overrides) - set(self._LEGACY_DEFAULT_IDS)
        if invalid:
            raise TypeError("set_legacy_constants() got unexpected keyword argument(s): "
                             f"{sorted(invalid)}")
        ids = dict(self._LEGACY_DEFAULT_IDS)
        ids.update(overrides)
        self._legacy_ids = ids
        self.g.MOCK_SET_LEGACY_CONSTANTS(self._py_to_lua(ids))

    def _legacy_current_ids(self) -> dict:
        return getattr(self, "_legacy_ids", dict(self._LEGACY_DEFAULT_IDS))

    def set_legacy_account(self, *, earned=16, out_of=81, cap=16) -> None:
        """Stage ``C_MajorFactions.GetCurrentRenownLevel``/``C_Traits.
        GetMaxAvailableTraitCurrency`` (ADR 0375 D3) for the CURRENT faction/currency id
        (``set_legacy_constants``'s last staging, or the measured defaults) — the measured
        beta grant (16 earned / 81 out of / 16 cap) is the bare-call default. Any of the
        three may be the literal string ``"secret"`` (the accessor answers
        ``MOCK.SECRET_VALUE``) or ``"error"`` (the accessor raises)."""
        ids = self._legacy_current_ids()
        self.g.MOCK_SET_LEGACY_RENOWN(ids.get("LEGACY_REWARD_TRACK_FACTION_ID"), earned)
        self.g.MOCK_SET_LEGACY_CURRENCY(ids.get("LEGACY_POINTS_TRAIT_CURRENCY_ID"), out_of, cap)

    def set_legacy_config(self, config_id, trees: dict | None = None) -> None:
        """Stage ``C_Traits.GetConfigIDByTreeID(treeId)`` (ADR 0375 D4): every one of the
        CURRENT three Legacy tree ids answers ``config_id`` unless ``trees`` overrides
        specific tree ids with their own answer — a ``{treeId: configId}`` dict (a
        ``configId`` of ``None`` models that tree's config as nil; a dict lets a spec model
        disagreement across trees)."""
        ids = self._legacy_current_ids()
        tree_ids = [ids.get("LEGACY_TREE_PROFESSIONS_ID"), ids.get("LEGACY_TREE_ADVENTURE_ID"),
                    ids.get("LEGACY_TREE_PROGRESSION_ID")]
        answers = {t: config_id for t in tree_ids if t is not None}
        if trees:
            answers.update(trees)
        for tree_id, cfg in answers.items():
            self.g.MOCK_SET_LEGACY_TREE_CONFIG(tree_id, cfg)

    def set_legacy_pool(self, config_id, quantity, max_quantity, spent, staged: dict | None = None) -> None:
        """Stage ``C_Traits.GetTreeCurrencyInfo(config_id, treeId, excludeStagedChanges)[1]``
        (ADR 0375 D4): the committed ``{quantity, maxQuantity, spent}`` triple answers when
        ``excludeStagedChanges`` is truthy; ``staged`` (a like-shaped dict, or ``None`` to
        mean "nothing staged yet") answers otherwise. The ``treeId`` argument is IGNORED —
        measured: one shared pool answers for all three trees."""
        sq = smq = ss = None
        if staged is not None:
            sq, smq, ss = staged["quantity"], staged["maxQuantity"], staged["spent"]
        self.g.MOCK_SET_LEGACY_POOL(config_id, quantity, max_quantity, spent, sq, smq, ss)

    def set_legacy_staged(self, config_id, flag: bool) -> None:
        """Stage ``C_Traits.ConfigHasStagedChanges(config_id)`` (ADR 0375 D4/0356 D3:
        a staged, uncommitted edit withholds the whole build read)."""
        self.g.MOCK_SET_LEGACY_STAGED(config_id, flag)

    def set_legacy_nodes(self, tree_id: int, nodes: list[dict] | None) -> None:
        """Stage ``C_Traits.GetTreeNodes(tree_id)`` plus each listed node's ``GetNodeInfo``/
        ``GetEntryInfo``/``GetDefinitionInfo``/``C_Spell.GetSpellName`` (ADR 0375 D4, the
        shared ``ns.readTraitNodes`` read) AND (ADR 0380 D3, Stage B) its full drawing-state
        input. ``nodes=None`` makes ``GetTreeNodes`` answer nil (the tree answered no nodes
        at all — D4's "no snapshot for the whole read" input); ``nodes=[]`` makes it answer
        an empty array (a tree that genuinely has zero node ids). Each dict: ``{node_id,
        active_rank, max_ranks, entry_id=, definition_id=, spell_id=, spell_name=,
        override_name=, error=False, secret=False, info_nil=False, current_rank=<active_rank>,
        ranks_purchased=<active_rank>, ranks_increased=0, can_purchase_rank=False,
        is_available=True, meets_edge_requirements=True, is_visible=True,
        is_display_error=False, is_cascade_repurchasable=False, cost=<unset>}``.
        ``error=True`` makes THAT node's ``GetNodeInfo`` raise (a per-node fault, D4's "a
        single node ... is dropped, not fatal to the build"); ``info_nil=True`` makes
        ``GetTreeNodes`` still list the id while ``GetNodeInfo`` answers nil outright (a
        DISTINCT failure mode from raising); ``secret=True`` makes ``GetNodeInfo`` answer the
        WHOLE struct as ``MOCK.SECRET_VALUE`` (ADR 0332 — models "any one field came back
        secret"), mirroring the class-talent mock's own ``n.secret`` idiom. ``name`` resolves
        to a non-empty ``override_name`` else ``C_Spell.GetSpellName(spell_id)``
        (``spell_name``). ``cost``, when the key is PRESENT in the dict, stages that node's
        ``GetNodeCost`` via ``set_legacy_node_cost`` (``None`` models "unstaged"/unreadable,
        ``"error"`` makes it raise, a list of ``{"id":, "amount":}`` dicts stages it verbatim,
        ``[]`` stages a genuinely empty cost); when the key is ABSENT entirely, cost is left
        untouched (defaults to nil — "unstaged" — unless already staged by a prior call)."""
        if nodes is None:
            self.g.MOCK_SET_LEGACY_TREE_NODES(tree_id, None)
            return
        ids = [n["node_id"] for n in nodes]
        self.g.MOCK_SET_LEGACY_TREE_NODES(tree_id, self._py_to_lua(ids))
        for n in nodes:
            node_id = n["node_id"]
            if n.get("info_nil"):
                self.g.MOCK_SET_LEGACY_NODE_INFO(node_id, None)
            else:
                active_rank = n.get("active_rank", 0)
                info = {
                    "activeRank": active_rank,
                    "maxRanks": n.get("max_ranks"),
                    "entryId": n.get("entry_id"),
                    "definitionId": n.get("definition_id"),
                    "spellId": n.get("spell_id"),
                    "spellName": n.get("spell_name"),
                    "overrideName": n.get("override_name"),
                    "error": bool(n.get("error", False)),
                    "secret": bool(n.get("secret", False)),
                    "currentRank": n.get("current_rank", active_rank),
                    "ranksPurchased": n.get("ranks_purchased", active_rank),
                    "ranksIncreased": n.get("ranks_increased", 0),
                    "canPurchaseRank": bool(n.get("can_purchase_rank", False)),
                    "isAvailable": bool(n.get("is_available", True)),
                    "meetsEdgeRequirements": bool(n.get("meets_edge_requirements", True)),
                    "isVisible": bool(n.get("is_visible", True)),
                    "isDisplayError": bool(n.get("is_display_error", False)),
                    "isCascadeRepurchasable": bool(n.get("is_cascade_repurchasable", False)),
                }
                self.g.MOCK_SET_LEGACY_NODE_INFO(node_id, self._py_to_lua(info))
            if "cost" in n:
                self.set_legacy_node_cost(node_id, n["cost"])

    def set_legacy_node_cost(self, node_id: int, cost) -> None:
        """Stage ``C_Traits.GetNodeCost(configId, node_id)`` STANDALONE (ADR 0380 D3),
        independent of ``set_legacy_nodes`` — so a spec can re-stage just the cost without
        re-staging the whole node. ``cost=None`` models "unstaged"/unreadable (the accessor
        answers nil); ``cost="error"`` makes it raise; otherwise ``cost`` is a list of
        ``{"id":, "amount":}`` dicts, stored and returned VERBATIM in order (``[]`` stages a
        genuinely empty, non-fatal cost — distinct from the unstaged ``None``)."""
        if cost is None:
            self.g.MOCK_SET_LEGACY_NODE_COST(node_id, None)
            return
        if cost == "error":
            self.g.MOCK_SET_LEGACY_NODE_COST(node_id, "error")
            return
        rows = [{"id": c["id"], "amount": c["amount"]} for c in cost]
        self.g.MOCK_SET_LEGACY_NODE_COST(node_id, self._py_to_lua(rows))

    def legacy_node_cost_calls(self) -> list[int]:
        """Every node id ``C_Traits.GetNodeCost`` was called with since boot, in call order,
        duplicates kept (ADR 0380 D3 — proves a withheld build makes zero new cost reads)."""
        raw = _to_py(self.g.MOCK_LEGACY_NODE_COST_CALLS())
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def set_legacy_tree_info(self, tree_id: int, hide_single_rank_numbers=False) -> None:
        """Stage ``C_Traits.GetTreeInfo(configId, tree_id)`` (ADR 0380 D3):
        ``hide_single_rank_numbers`` a bool stages ``{hideSingleRankNumbers=<bool>}``;
        ``None`` makes the WHOLE call answer nil; ``"error"`` makes it raise; ``"missing"``
        stages a present table genuinely LACKING the ``hideSingleRankNumbers`` field (a
        distinct failure mode from a nil answer)."""
        if hide_single_rank_numbers is None:
            self.g.MOCK_SET_LEGACY_TREE_INFO(tree_id, None)
            return
        if hide_single_rank_numbers == "error":
            self.g.MOCK_SET_LEGACY_TREE_INFO(tree_id, "error")
            return
        if hide_single_rank_numbers == "missing":
            self.g.MOCK_SET_LEGACY_TREE_INFO(tree_id, self._py_to_lua({"missing": True}))
            return
        self.g.MOCK_SET_LEGACY_TREE_INFO(
            tree_id, self._py_to_lua({"hideSingleRankNumbers": bool(hide_single_rank_numbers)}))

    def legacy_tree_info_calls(self) -> list[int]:
        """Every tree id ``C_Traits.GetTreeInfo`` was called with since boot, in call order,
        duplicates kept (ADR 0380 D3 — proves a withheld build makes zero new tree-info
        reads)."""
        raw = _to_py(self.g.MOCK_LEGACY_TREE_INFO_CALLS())
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def set_legacy_categories(self, categories: list[dict]) -> None:
        """Stage ``GetCategoryList()``/``GetCategoryInfo(id)`` (ADR 0375 D5), in
        ENUMERATION order. Each entry ``{id, name, parent}``. ``[]`` models the list not
        having loaded yet (D5: write nothing, treated as absent)."""
        self.g.MOCK_SET_LEGACY_CATEGORIES(self._py_to_lua(categories))

    def set_legacy_challenges(self, category_id: int, challenges: list[dict]) -> None:
        """Stage one category's achievement walk (ADR 0375 D5):
        ``GetCategoryNumAchievements``/``GetAchievementInfo(category_id, index)``/
        ``GetAchievementNumCriteria``/``GetAchievementCriteriaInfo``/``C_Traits.
        GetTraitCurrencyForAchievement``. Each dict: ``{id, name, description=, icon=,
        completed=False, month=, day=, year=, was_earned_by_me=False, points=0 (or
        ``"error"`` to make the points read raise), criteria=[{text, completed, quantity,
        required}] (or ``"error"`` to make the criteria reads raise), unreadable=False
        (``GetAchievementInfo`` answers nil for this index, modelling a nil mid-walk),
        earned_by=None (ADR 0418 harness addition: ``GetAchievementInfo``'s 14th return, the
        earner's first name; nil when omitted, any other value -- an empty string, a number --
        is passed through unchanged so a spec can stage the non-string case)}``."""
        rows = []
        for c in challenges:
            row = {
                "id": c["id"], "name": c.get("name"), "description": c.get("description", ""),
                "icon": c.get("icon", 0), "completed": bool(c.get("completed", False)),
                "month": c.get("month"), "day": c.get("day"), "year": c.get("year"),
                "wasEarnedByMe": bool(c.get("was_earned_by_me", False)),
                "earnedBy": c.get("earned_by"),
                "points": c.get("points", 0),
                "unreadable": bool(c.get("unreadable", False)),
            }
            criteria = c.get("criteria", [])
            if criteria == "error":
                row["criteria"] = "error"
            else:
                row["criteria"] = [
                    {"text": cc.get("text"), "completed": bool(cc.get("completed", False)),
                     "quantity": cc.get("quantity", 0), "required": cc.get("required", 0),
                     # ADR 0395: the criterion's type (2nd return, default 0) and asset id (8th
                     # return, `asset_id`; omitted = nil). A None value is dropped by _py_to_lua.
                     "type": cc.get("type", 0), "asset": cc.get("asset_id"),
                     # ADR 0431: per-faction answers and secret-value flags (None dropped).
                     "textByFaction": cc.get("text_by_faction"),
                     "assetByFaction": cc.get("asset_by_faction"),
                     "secretText": cc.get("secret_text") or None,
                     "secretAsset": cc.get("secret_asset") or None}
                    for cc in criteria
                ]
            rows.append(row)
        self.g.MOCK_SET_LEGACY_CHALLENGES(category_id, self._py_to_lua(rows))

    def legacy_mutator_calls(self) -> dict:
        """Call counts for the five MUTATING ``C_Traits`` entry points (ADR 0375 D4: the
        capture must never call any of them) since boot: ``{CommitConfig, PurchaseRank,
        RefundRank, ResetTree, RollbackConfig}``."""
        return _to_py(self.g.MOCK_LEGACY_MUTATOR_CALLS())

    def read_trait_nodes(self, config_id, tree_id):
        """Call the shared ``ns.readTraitNodes(configId, treeId)`` helper DIRECTLY (ADR
        0375 D4) — published on the addon's private ``ns`` table alongside ``ns.entry``/
        ``ns.guarded``, for 0356 to reuse. Returns ``None`` when the real function answers
        nil (tree not ready), else a Python list of ``{nodeId, entryId, definitionId,
        spellId, name=?, rank, maxRanks}`` rows in call order. Raises ``AttributeError`` if
        ``ns.readTraitNodes`` is not published yet (the feature-missing red reason)."""
        fn = self._ns.readTraitNodes
        if fn is None:
            raise AttributeError("ns.readTraitNodes is not published (ADR 0375 D4 not yet "
                                  "implemented)")
        result = fn(config_id, tree_id)
        if result is None:
            return None
        rows = _to_py(result)
        if not isinstance(rows, dict):
            return []
        return [rows[k] for k in sorted(rows)]

    # ── Class talent trait tree (ADR 0356 harness addition) ───────────────────
    def set_spec_groups(self, num=1, active=1, combat_configs=None, active_config=_UNSET) -> None:
        """Stage the spec-group surface: the GLOBAL ``GetNumSpecGroups()`` (``num``: a number,
        ``None`` for nil, ``"secret"``, or ``"error"``), ``C_SpecializationInfo.
        GetActiveSpecGroup()`` (``active``, same markers), ``C_SpecializationInfo.
        GetCombatConfigIDForSpecGroup(g)`` (``combat_configs`` = ``{group: config_id}``, a
        missing group answers nil as a locked group does), and ``C_ClassTalents.
        GetActiveConfigID()`` (``active_config``; ``None`` = nil = "not ready"; left as it was
        when omitted)."""
        self.g.MOCK_TRAIT_SET("num", num)
        self.g.MOCK_TRAIT_SET("active", active)
        self.g.MOCK_TRAIT_CLEAR_COMBAT()
        for group, cfg in (combat_configs or {}).items():
            self.g.MOCK_TRAIT_SET_COMBAT(group, cfg)
        if active_config is not _UNSET:
            self.g.MOCK_TRAIT_SET("activeConfig", active_config)

    def set_trait_config(self, config_id, tree_ids=(1116,), staged: bool = False,
                         mode: str | None = None) -> None:
        """Stage one class config: ``C_Traits.GetConfigInfo(config_id)`` answers ``{treeIDs =
        tree_ids}`` (``tree_ids=None``: the field is absent; ``()``: an empty list), or nil
        (``mode="nil"``), or raises (``mode="error"``); and ``C_Traits.ConfigHasStagedChanges
        (config_id)`` answers ``staged`` (the same per-config flag ``set_legacy_staged``
        writes, so one config id has one staged flag)."""
        spec = {"mode": mode}
        if tree_ids is not None:
            spec["treeIDs"] = list(tree_ids)
        self.g.MOCK_TRAIT_SET_CONFIG(config_id, self._py_to_lua(spec))
        self.g.MOCK_SET_LEGACY_STAGED(config_id, staged)

    def set_trait_groups(self, tree_id, groups) -> None:
        """Stage ``C_Traits.GetGroupDisplayInfoByTreeID(tree_id)``: ``groups`` is a list of
        ``{group_id, order_index, display_name}`` answered IN THE ORDER GIVEN (so a spec can
        hand them over unsorted), ``None`` for nil, ``[]`` for an empty table, ``"error"`` to
        raise."""
        if groups is None or groups == "error":
            self.g.MOCK_TRAIT_SET_GROUPS(tree_id, groups)
            return
        rows = [{"groupID": g["group_id"], "orderIndex": g["order_index"],
                 "displayName": g["display_name"]} for g in groups]
        self.g.MOCK_TRAIT_SET_GROUPS(tree_id, self._py_to_lua(rows))

    def set_trait_nodes(self, config_id, tree_id, nodes, tree_node_ids=None) -> None:
        """Stage one config's class-tree nodes (CONFIG-KEYED: another config of the same tree
        may hold the same node id at another rank) and the tree's ``GetTreeNodes(tree_id)``
        list (the node ids in the order given, or ``tree_node_ids`` verbatim; ``nodes=None``
        makes ``GetTreeNodes`` answer nil). Each node dict: ``{node_id, group_ids, pos_x=0,
        pos_y=0, active_rank=0, max_ranks=1, current_rank=<active_rank>, ranks_purchased=
        <active_rank>, entry_id, definition_id, spell_id, spell_name, override_name=None,
        entry_max_ranks=<max_ranks>, error=False, secret=False}``. ``error`` makes that
        node's ``GetNodeInfo`` raise; ``secret`` makes it answer a secret value; a node with
        no ``entry_id`` has no ``activeEntry`` (an id-less node). Entry, definition and spell
        resolve by id from these rows."""
        if nodes is None:
            self.g.MOCK_SET_LEGACY_TREE_NODES(tree_id, None)
            self.g.MOCK_TRAIT_SET_NODES(config_id, self.lua.table(), self.lua.table(),
                                        self.lua.table(), self.lua.table())
            return
        staged, entries, defs, spells = {}, {}, {}, {}
        for n in nodes:
            rank = n.get("active_rank", 0)
            staged[n["node_id"]] = {
                "posX": n.get("pos_x", 0), "posY": n.get("pos_y", 0),
                "maxRanks": n.get("max_ranks", 1), "activeRank": rank,
                "currentRank": n.get("current_rank", rank),
                "ranksPurchased": n.get("ranks_purchased", rank),
                "groupIDs": list(n.get("group_ids", [])) if n.get("group_ids") is not None else None,
                "entryId": n.get("entry_id"),
                "error": bool(n.get("error", False)), "secret": bool(n.get("secret", False)),
            }
            if n.get("entry_id") is not None:
                entries[n["entry_id"]] = {
                    "definitionID": n.get("definition_id"),
                    "maxRanks": n.get("entry_max_ranks", n.get("max_ranks", 1))}
            if n.get("definition_id") is not None:
                defs[n["definition_id"]] = {
                    "spellID": n.get("spell_id"), "overrideName": n.get("override_name")}
            if n.get("spell_id") is not None and n.get("spell_name") is not None:
                spells[n["spell_id"]] = n["spell_name"]
        ids = list(tree_node_ids) if tree_node_ids is not None else [n["node_id"] for n in nodes]
        self.g.MOCK_SET_LEGACY_TREE_NODES(tree_id, self._py_to_lua(ids))
        self.g.MOCK_TRAIT_SET_NODES(config_id, self._py_to_lua(staged), self._py_to_lua(entries),
                                    self._py_to_lua(defs), self._py_to_lua(spells))

    def set_group_currency(self, config_id, spent_by_group: dict | None = None,
                           mode: str | None = None, quantity: int | None = None) -> None:
        """Stage ``C_Traits.GetGroupCurrencyInfo(config_id, groupIDs)``. By default it answers
        the measured shape: one ``{traitNodeGroupID, currencyInfos = {{spent}}}`` entry per
        REQUESTED group whose spent is above 0 (the sum of that config's staged node
        ``activeRank`` in the group), and an EMPTY table when nothing requested was spent.
        ``spent_by_group`` forces a group's figure (to model disagreement with the rank sum);
        ``mode="nil"`` answers nil, ``mode="error"`` raises. ``quantity`` (ADR 0555) stages the
        class pool's unspent count: every requested group answers a row whose
        ``currencyInfos[1].quantity`` is that figure."""
        spec = {"mode": mode}
        if quantity is not None:
            spec["quantity"] = quantity
        if spent_by_group:
            spec["spent"] = dict(spent_by_group)
        self.g.MOCK_TRAIT_SET_CURRENCY(config_id, self._py_to_lua(spec))

    def trait_node_reads(self) -> dict:
        """``{"config:node": GetNodeInfo call count}`` since boot / the last reset."""
        return _to_py(self.g.MOCK_TRAIT_NODE_READS()) or {}

    def reset_trait_node_reads(self) -> None:
        self.g.MOCK_TRAIT_RESET_NODE_READS()

    def trait_mutator_calls(self) -> dict:
        """Alias of ``legacy_mutator_calls`` (the class path must never call a mutator either)."""
        return self.legacy_mutator_calls()

    def talents(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["talents"]`` section, or ``None`` when unwritten."""
        raw = self.char(realm, name).get("talents")
        return raw if isinstance(raw, dict) else None

    def talent_builds(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The ``["talentBuilds"]`` build store (a MAP keyed by fingerprint, ADR 0356 D14) as a
        list of its entries ordered by fingerprint, each entry's key asserted equal to its own
        ``fingerprint``. Empty when unwritten."""
        raw = self.char(realm, name).get("talentBuilds")
        if not isinstance(raw, dict):
            return []
        for key, entry in raw.items():
            assert key == entry.get("fingerprint"), f"talentBuilds[{key!r}] is not keyed by its fingerprint"
        return [raw[k] for k in sorted(raw)]

    def respec_entries(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> list[dict]:
        """The ``["respecs"]`` array as a list in key order (empty when unwritten)."""
        raw = self.char(realm, name).get("respecs")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def build_tooltip_lines(self, raw_lines: list[dict] | None):
        """Call the library's ``buildTooltipLines(rawLines)`` helper DIRECTLY (ADR 0381) (mirrors
        :meth:`read_trait_nodes`'s direct-``ns``-call idiom) -- proves Legacy.lua's
        trait-tooltip rows and the item-tooltip walk's rows go through the SAME
        implementation (ADR 0379 D1: "never a second copy"). Returns the real
        ``(lines, secret)`` pair, ``lines`` as a Python dict keyed 1, 2, ... (``item_
        tooltips()``'s own shape) or ``None`` when secret. Raises ``AttributeError`` if
        ``ns.buildTooltipLines`` is not published yet (the feature-missing red reason)."""
        lib = self.lib()
        fn = lib.buildTooltipLines if lib is not None else None
        if fn is None:
            raise AttributeError("LibCaptureTooltip-1.0 buildTooltipLines is not published "
                                  "(ADR 0381 not yet implemented)")
        lines, secret = fn(self._py_to_lua(raw_lines if raw_lines is not None else []))
        if lua_type(lines) == "table":
            lines = _to_py(lines)
        return lines, bool(secret)

    def legacy_points(self) -> list[dict]:
        """The ACCOUNT-WIDE, append-only ``Ironledger_CaptureDB.legacyPoints`` array (ADR
        0375 D3/D8) as a Python list, in append order. ``[]`` if unwritten."""
        raw = self.db().get("legacyPoints")
        if not isinstance(raw, dict):
            return []
        return [raw[k] for k in sorted(raw)]

    def legacy_build(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["legacyBuild"]`` latest-wins snapshot (ADR 0375 D4, extended by
        ADR 0380 D3) as a Python dict ``{ts, ids, config, pool, trees}``, with ``trees``
        keyed by PYTHON INT tree id (never trust lupa's own key typing) and each tree's
        ``nodes`` flattened from the Lua-array-as-dict shape into a Python list in node order
        (mirrors ``reputation()``'s ``factions`` flatten). Each tree's ``states`` (ADR 0380
        D3, Stage B — EVERY node's drawing-state input, not only taken ones) is flattened
        into a Python dict keyed by PYTHON INT node id (never a list — ``states`` has no
        inherent order), and each entry's ``cost`` sub-array (when present) is flattened into
        a plain Python list of ``{id, amount}`` dicts in array order; a tree with no
        ``states`` key at all (a pre-Stage-B snapshot, or a withheld tree) leaves the key
        ABSENT — never fabricated as ``{}``. Each tree's ``hideSingleRankNumbers`` (ADR 0380
        D3) passes through verbatim (a plain bool, or absent). ``None`` if no snapshot has
        been written."""
        raw = self.char(realm, name).get("legacyBuild")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        trees = out.get("trees")
        if isinstance(trees, dict):
            new_trees = {}
            for k, v in trees.items():
                tv = dict(v) if isinstance(v, dict) else {}
                nodes = tv.get("nodes")
                if isinstance(nodes, dict):
                    tv["nodes"] = [nodes[i] for i in sorted(nodes)]
                elif nodes is None:
                    tv["nodes"] = []
                states = tv.get("states")
                if isinstance(states, dict):
                    new_states = {}
                    for sk, sv in states.items():
                        state = dict(sv) if isinstance(sv, dict) else {}
                        cost = state.get("cost")
                        if isinstance(cost, dict):
                            state["cost"] = [cost[i] for i in sorted(cost)]
                        new_states[int(sk)] = state
                    tv["states"] = new_states
                new_trees[int(k)] = tv
            out["trees"] = new_trees
        return out

    def legacy_challenges(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The CHARACTER's own ``chars[<realm>.<name>].legacyChallenges`` latest-wins snapshot
        (ADR 0418 D1; before it, an ACCOUNT-WIDE root section, ADR 0375 D5) as a Python dict
        ``{ts, challenges}``, each challenge ``{completed, wasEarnedByMe, month?, day?, year?,
        earnedBy?, criteria = [{completed, quantity}]}``; the definitions (names, categories,
        points, criteria text) are Ironledger_Walk's ``legacy_challenges`` walk. ``challenges`` is
        keyed by PYTHON INT achievement id with ``criteria`` flattened; an absent
        ``categories`` reads ``[]``. ``None`` if unwritten. The root section is no longer
        written: assert on ``a.db().get("legacyChallenges")`` for its absence."""
        raw = self.char(realm, name).get("legacyChallenges")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        cats = out.get("categories")
        if isinstance(cats, dict):
            out["categories"] = [cats[k] for k in sorted(cats)]
        elif cats is None:
            out["categories"] = []
        challenges = out.get("challenges")
        if isinstance(challenges, dict):
            new_ch = {}
            for k, v in challenges.items():
                cv = dict(v) if isinstance(v, dict) else {}
                crit = cv.get("criteria")
                if isinstance(crit, dict):
                    cv["criteria"] = [crit[i] for i in sorted(crit)]
                elif crit is None:
                    cv["criteria"] = []
                new_ch[int(k)] = cv
            out["challenges"] = new_ch
        return out

    # trait-entry tooltip capture (ADR 0379 harness addition) ---------------
    def set_trait_entry_tooltip(self, entry_id: int, rank: int,
                                 lines: list[dict] | None | str) -> None:
        """Stage ``C_TooltipInfo.GetTraitEntry(entry_id, rank)``'s answer -- the Legacy-tree
        sibling of :meth:`set_tooltip_data`. ``lines=None`` models a nil answer (the client
        genuinely has nothing to say for this rank); the literal string ``"error"`` makes
        the call itself raise (pcall-caught); the literal string ``"malformed"`` models a
        present TooltipData table with NO ``lines`` field at all -- the defensive case
        ``ns.buildTooltipLines`` must never be handed directly. Otherwise ``lines`` is a
        list of raw line dicts (``leftText``/``rightText``/``leftColor``/``rightColor``/
        ``price``, exactly :meth:`set_tooltip_data`'s idiom -- a field may be
        ``a.g.MOCK.SECRET_VALUE`` to stage the ADR 0332 secret-value hazard), wrapped as the
        measured shape ``{id=entry_id, type=1, dataInstanceID=<synthetic>, lines=<array>}``."""
        if lines is None or lines in ("error", "malformed"):
            value = lines
        else:
            value = self._py_to_lua(lines)
        self.g.MOCK_SET_TRAIT_ENTRY_TOOLTIP(entry_id, rank, value)

    def trait_entry_tooltip_calls(self) -> list[tuple[int, int]]:
        """Every ``(entryId, rank)`` pair ``C_TooltipInfo.GetTraitEntry`` was called with,
        in call order, duplicates kept (mirrors :meth:`item_load_requests`)."""
        raw = self.g.MOCK.traitEntryTooltipCalls
        if lua_type(raw) != "table":
            return []
        out = []
        for i in range(1, len(raw) + 1):
            pair = raw[i]
            out.append((int(pair["entryId"]), int(pair["rank"])))
        return out

    # action bars, resolved UI geometry, Edit Mode metadata (ADR 0260) -----
    def seed_bar(self, name: str, rect: tuple[float, float, float, float],
                shown: bool = True, scale: float = 1.0,
                frame_name: str | None = None) -> None:
        """Seed a bar container frame with a resolved rect/shown/scale — a DATA-ONLY table,
        NOT a ``CreateFrame()`` result (D6/D7). ``rect`` is ``(left, bottom, width,
        height)``. ``name`` is the LOGICAL bar name (e.g. "ActionBar1" — the name captured
        data is keyed under); ``frame_name``, if given, is the REAL frame name assigned into
        ``_G`` instead (e.g. "MainMenuBar" — ground truth, verified in-game 2026-07-24: no
        frame named "ActionBar1" exists live; the main bar's actual container is
        "MainMenuBar"). Defaults to ``name`` for bars whose logical name IS its real frame
        name (e.g. "MultiBarRight", confirmed to exist as such in-game)."""
        left, bottom, width, height = rect
        self.g.MOCK_SEED_BAR(frame_name or name, left, bottom, width, height, shown, scale)

    def seed_button(self, name: str, action_slot: int | None,
                    rect: tuple[float, float, float, float], shown: bool = True,
                    scale: float = 1.0, binding_command: str | None = None,
                    box_shown: bool | str | None = None) -> None:
        """Seed a named action BUTTON frame (``_G[name]``, e.g. "ActionButton1") whose
        ``action`` FIELD (ground truth, verified in-game 2026-07-24 — NOT
        ``GetAttribute("action")``, which is nil on every real button) resolves to
        ``action_slot`` (D3) — pass ``action_slot=None`` to model a button with no
        resolvable action (the D3 bar=NULL case). ``binding_command``, if given, is the
        binding COMMAND NAME (e.g. "ACTIONBUTTON1") this button's key is registered under
        (D9), consumed by ``GetBindingKey`` — not stored on the frame itself."""
        left, bottom, width, height = rect
        self.g.MOCK_SEED_BUTTON(name, action_slot, left, bottom, width, height, shown,
                                scale, binding_command, box_shown)

    def set_button_box_shown(self, name: str, box_shown: bool | str | None) -> None:
        """ADR 0603: change a seeded button's ``container:IsShown()`` answer (True/False), make it
        raise (``"error"``), or drop the ``container`` field (None)."""
        self.g.MOCK_SET_BOX_SHOWN(name, box_shown)

    def clear_frames(self) -> None:
        """Remove every frame seeded via ``seed_bar``/``seed_button`` from ``_G`` (mirrors
        ``MOCK_CLEAR_TAXI_NODES``'s isolation role)."""
        self.g.MOCK_CLEAR_FRAMES()

    def set_screen(self, w: float, h: float, scale: float | None = None) -> None:
        """Set ``GetScreenWidth()``/``GetScreenHeight()`` and (optionally) ``UIParent``'s
        ``GetEffectiveScale()`` — D7's coordinate space every geometry snapshot records."""
        self.g.MOCK_SET_SCREEN(w, h, scale)

    # ADR 0628 harness additions: the photo overlay's frame model --------------------------------
    def set_screen_size(self, w: float, h: float) -> None:
        """Set the screen size AND turn on the ``GetRect`` resolver: from here a frame made by
        ``CreateFrame`` answers the rect its recorded anchors imply (``SetAllPoints``,
        TOPLEFT+BOTTOMRIGHT, or CENTER with a size), ``UIParent`` answers ``(0, 0, w, h)``, and
        a frame with no resolvable anchor answers nil. Before this call every frame's
        ``GetRect`` is the old no-op stand-in, so no earlier spec changes."""
        self.g.MOCK_SET_SCREEN_SIZE(float(w), float(h))

    def force_rect_nil(self, key: str) -> None:
        """Make ``GetRect`` answer nil on every frame whose global name or widget kind is ``key``
        (``"Ironledger_CapturePhotoOverlay"``, ``"PlayerModel"``), whenever it is created."""
        self.g.MOCK_FORCE_RECT(key, "nil")

    def force_rect(self, key: str, left: float, bottom: float, width: float, height: float) -> None:
        """Make ``GetRect`` answer ``(left, bottom, width, height)`` on every frame named ``key``."""
        self.g.MOCK_FORCE_RECT(key, "set", float(left), float(bottom), float(width), float(height))

    def clear_forced_rect(self, key: str) -> None:
        self.g.MOCK_FORCE_RECT(key, "clear")

    def set_screenshot_raises(self, message: str | None) -> None:
        """Make the global ``Screenshot()`` raise ``message`` (None restores it)."""
        self.g.MOCK.screenshotRaises = message

    def screenshots(self) -> list[dict]:
        """Every ``Screenshot()`` call so far, in order, each a snapshot taken AT the call:
        ``time``, ``overlay_shown``, ``strata``, ``unit``/``zoom``/``width``/``height`` of the
        overlay's ``.Player`` model, ``has_scene``/``scene_file`` of its ``.Scene`` model,
        ``backdrop_color``, the resolved ``overlay_rect``/``player_rect``/``scene_rect`` (when
        ``set_screen_size`` was called), and ``shown_player_models``/``shown_scene_models``."""
        raw = _to_py(self.g.MOCK.screenshots)
        if not isinstance(raw, dict):
            return []
        out = []
        for k in sorted(raw):
            snap = raw[k]
            for key in ("backdrop_color", "overlay_rect", "player_rect", "scene_rect"):
                v = snap.get(key)
                if isinstance(v, dict):
                    snap[key] = tuple(v[i] for i in sorted(v))
            out.append(snap)
        return out

    def set_model_calls(self) -> list:
        """The argument of every ``SetModel`` call on any Model/PlayerModel frame (False for nil)."""
        raw = _to_py(self.g.MOCK.setModelCalls)
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def screenshot_succeeded(self) -> None:
        """The client answers a ``Screenshot()`` with ``SCREENSHOT_SUCCEEDED``, then the queued
        ``C_Timer.After`` callbacks run (a poll that waits for the clock to move on)."""
        self.fire("SCREENSHOT_SUCCEEDED")
        self.flush_timers()

    def screenshot_failed(self) -> None:
        """The client answers a ``Screenshot()`` with ``SCREENSHOT_FAILED``, then flushes timers."""
        self.fire("SCREENSHOT_FAILED")
        self.flush_timers()

    def stage_character_frame(self, close_level: int = 510):
        """Create the client's ``CharacterFrame`` (hidden, a child of ``UIParent``), as Forever
        loads it before any addon runs. Call after boot and before login; returns the frame."""
        cf = self.g.CreateFrame("Frame", "CharacterFrame", self.g.UIParent)
        cf.Hide(cf)
        # Its close button sits above the window's border art (the client's NineSlice is level 500
        # and CloseButton 510 on Forever, measured 2026-12-04).
        close = self.g.CreateFrame("Button", "CharacterFrameCloseButton", cf)
        close.SetFrameLevel(close, close_level)
        cf.CloseButton = close
        return cf

    def press_photo_button(self) -> None:
        """Click ``Ironledger_CapturePhotoButton`` (the photo button on the character window), then
        let the next frame come (the queued ``C_Timer.After`` callbacks run)."""
        b = self.g.Ironledger_CapturePhotoButton
        assert b is not None and b._kind == "Button", "there is no Ironledger_CapturePhotoButton"
        b.Click(b)
        self.flush_timers()

    def defer_model_loads(self) -> None:
        """From now on a ``SetModel`` loads later, as for a model the client must read: its
        ``OnModelLoaded`` waits for ``finish_model_loads``."""
        self.g.MOCK.deferModelLoads = True

    def missing_texture(self, path: str) -> None:
        """The client has no file at ``path``: ``SetTexture(path)`` answers false (ADR 0633)."""
        self.g.MOCK.missingTextures[path] = True

    def defer_texture_loads(self) -> None:
        """From now on a set texture loads later: ``IsObjectLoaded`` answers false until
        ``finish_texture_loads``."""
        self.g.MOCK.deferTextureLoads = True

    def finish_texture_loads(self) -> None:
        """Every deferred texture finishes loading (no timers run)."""
        self.g.MOCK_FINISH_TEXTURE_LOADS()

    def finish_model_loads(self) -> None:
        """Every deferred model finishes loading: each frame's ``OnModelLoaded`` runs (no timers)."""
        self.g.MOCK_FINISH_MODEL_LOADS()

    def click_photo_overlay(self) -> None:
        """A left click on ``Ironledger_CapturePhotoOverlay``: its mouse-down, mouse-up and click
        scripts, whichever it has, in the order the client runs them."""
        o = self.g.Ironledger_CapturePhotoOverlay
        assert o is not None, "there is no Ironledger_CapturePhotoOverlay"
        ran = False
        for which in ("OnMouseDown", "OnMouseUp"):
            if o._scripts[which] is not None:
                self.run_script(o, which, "LeftButton")
                ran = True
        if o._onclick is not None:
            o.Click(o)
            ran = True
        assert ran, "the photo overlay has no mouse script to click"

    def gameplay_calls(self) -> list:
        """Every call the harness records that changes the game or the operator's client: a
        CVar write, an addon enable/disable, a sound, a mail send, a trainer purchase, a repair,
        a taxi flight. Reuses the existing recorders; empty means the addon only drew and read."""
        calls = []
        calls += [("SetCVar", c) for c in self.set_cvar_calls()]
        calls += [("addon", c) for c in self.addon_calls()]
        calls += [("PlaySoundFile", c) for c in self.play_sound_file_calls()]
        calls += [("SendMail", c) for c in self.send_mail_calls()]
        calls += [("trainer_buy", c) for c in self.trainer_buy_calls()]
        calls += [("taxi", c) for c in self.taxi_take_calls()]
        if self.repair_all_calls():
            calls.append(("RepairAllItems", self.repair_all_calls()))
        return calls

    def set_binding(self, command: str, key: str | None) -> None:
        """Register ``GetBindingKey(command)`` (D9). ``key=None`` models an unbound
        command — ``GetBindingKey`` returns nil, never an empty string."""
        self.g.MOCK_SET_BINDING(command, key)

    def set_action(self, slot: int, action_type: str, action_id: int,
                   sub_type: str | None = None) -> None:
        """Stage one action slot's contents (``GetActionInfo(slot)``/``HasAction(slot)``,
        D2/D3) — needs NO button frame; contents are keyed by the flat slot id alone,
        independent of the frame walk."""
        self.g.MOCK_SET_ACTION(slot, action_type, action_id, sub_type)

    def clear_action(self, slot: int) -> None:
        """Clear one staged action slot (models a slot cleared in game — D1 latest-wins)."""
        self.g.MOCK_CLEAR_ACTION(slot)

    def set_macro(self, index: int, name: str, icon, body: str) -> None:
        """Register ``GetMacroInfo(index)`` (D4) — the durable name+icon+body identity,
        keyed by the UNSTABLE macro index; re-register at a NEW index to model a renumber
        (the addon must re-read through the current index, not cache the old one)."""
        self.g.MOCK_SET_MACRO(index, name, icon, body)

    # ADR 0417 harness additions: the Ironledger_Loadouts macro list, menu, macro window, edit-mode strings ---
    def set_macros(self, account=None, character=None) -> None:
        """Stage the macro LISTS ``GetNumMacros()``/``GetMacroInfo`` answer (ADR 0417): ``account``
        at indexes 1..n, ``character`` at 121..120+n (``MAX_ACCOUNT_MACROS`` 120). Each list item
        is a ``{"name", "icon", "body"}`` dict, or ``None`` for a HOLE (counted, but the index
        answers nil); a dict without ``"name"`` answers no name. ``None`` for a whole scope leaves
        it as staged; ``[]`` empties it. A scope replaces the previous one wholesale."""
        for kind, lst in (("account", account), ("character", character)):
            if lst is not None:
                self.g.MOCK_SET_MACROS(kind, self._py_to_lua(list(lst)), len(lst))

    def macro_info(self, index: int):
        """``GetMacroInfo(index)`` as a ``(name, icon, body)`` tuple, or None when it answers nil."""
        got = self.g.MOCK_PEEK_MACRO_INFO(index)
        return tuple(got) if isinstance(got, tuple) else None

    # ADR 0583 harness additions: the button texture / label the client draws ---------------
    def set_action_texture(self, slot: int, fdid, *, namespace: bool = True,
                           legacy_global: bool = True) -> None:
        """Stage what ``C_ActionBar.GetActionTexture(slot)`` (``namespace``) and/or the global
        ``GetActionTexture(slot)`` (``legacy_global``) answer. The value passes through
        untouched (a number, 0, a string path, a boolean); ``None`` answers nil. An unstaged
        slot answers nil. Stage the two arms to different values with two calls."""
        self.g.MOCK_SET_ACTION_TEXTURE(slot, fdid, namespace, legacy_global)

    def set_action_text(self, slot: int, text, *, namespace: bool = True,
                        legacy_global: bool = True) -> None:
        """Stage what ``C_ActionBar.GetActionText(slot)`` / global ``GetActionText(slot)``
        answer (the button's label: a macro's name). ``None`` answers nil."""
        self.g.MOCK_SET_ACTION_TEXT(slot, text, namespace, legacy_global)

    def set_action_api_error(self, texture: bool = False, text: bool = False) -> None:
        """Make every texture arm and/or every text arm RAISE when called."""
        self.g.MOCK_SET_ACTION_API_ERROR(texture, text)

    def _call_log(self, name: str) -> list:
        raw = self.g.MOCK[name]
        if lua_type(raw) != "table":
            return []
        return [raw[i] for i in range(1, len(raw) + 1)]

    def action_texture_calls(self) -> list:
        """Every slot the ADDON asked a texture of (either arm), in call order, duplicates kept."""
        return self._call_log("actionTextureCalls")

    def action_text_calls(self) -> list:
        """Every slot the ADDON asked a label of (either arm), in call order, duplicates kept."""
        return self._call_log("actionTextCalls")

    def macro_info_calls(self) -> list:
        """Every index the ADDON passed to ``GetMacroInfo`` (the Python ``macro_info`` helper
        is not counted), in call order, duplicates kept."""
        return self._call_log("macroInfoCalls")

    def macro_info_call_count(self, index=None) -> int:
        """How many times the addon called ``GetMacroInfo`` (for ``index`` only when given)."""
        calls = self.macro_info_calls()
        return len(calls) if index is None else sum(1 for c in calls if c == index)

    # ADR 0587 harness additions: Edit Mode frame registry, slot tooltips, binding text, macro name lookup ---
    EDIT_MODE_SYSTEM = {"ActionBar": 0, "CastBar": 1, "Minimap": 2, "UnitFrame": 3,
                        "ChatFrame": 8, "ObjectiveTracker": 12, "MicroMenu": 13, "Bags": 14,
                        "DamageMeter": 23}
    EDIT_MODE_UNIT_FRAME_INDEX = {"Player": 1, "Target": 2, "Focus": 3, "Party": 4, "Pet": 8}

    def set_edit_mode_systems(self, entries) -> None:
        """Stage ``EditModeManagerFrame.registeredSystemFrames`` (array order = ``entries`` order).
        ``None`` removes ``EditModeManagerFrame`` entirely; ``[]`` is a present, empty registry.
        Each entry: ``{system, system_index|None, name|None, shown, rect|None, scale=1.0,
        tot={shown, rect|None}|None, bare=False}``. ``rect`` is ``(l, b, w, h)``; ``None`` makes
        ``GetRect`` answer nothing. ``bare`` makes a frame with only ``.system``/``.systemIndex``
        (no methods). Merges the Edit Mode enums into ``Enum`` (call :meth:`drop_unit_frame_indices`
        afterwards to model that enum's absence)."""
        if entries is None:
            self.g.EditModeManagerFrame = None
            return
        self.g.MOCK_SET_EDIT_MODE_ENUMS(self.lua.table_from(self.EDIT_MODE_SYSTEM),
                                        self.lua.table_from(self.EDIT_MODE_UNIT_FRAME_INDEX))
        specs = []
        for e in entries:
            spec = {"system": e["system"], "systemIndex": e.get("system_index"),
                    "name": e.get("name"), "shown": e.get("shown", True),
                    "scale": e.get("scale"), "bare": e.get("bare") or None}
            if e.get("rect") is not None:
                spec["rect"] = list(e["rect"])
            tot = e.get("tot")
            if tot is not None:
                t = {"shown": tot.get("shown", True), "scale": tot.get("scale")}
                if tot.get("rect") is not None:
                    t["rect"] = list(tot["rect"])
                spec["tot"] = t
            specs.append(spec)
        self.g.MOCK_SET_EM_FRAMES(self._py_to_lua(specs))

    def set_edit_mode_registry_absent(self) -> None:
        """``EditModeManagerFrame`` exists but carries no ``registeredSystemFrames`` field."""
        self.lua.execute("EditModeManagerFrame = {}")

    def drop_unit_frame_indices(self) -> None:
        """Nil ``Enum.EditModeUnitFrameSystemIndices`` only."""
        self.g.MOCK_DROP_UNIT_FRAME_INDICES()

    def set_edit_mode_system_fault(self, index: int, method: str, on: bool = True,
                                   child: bool = False) -> None:
        """Make ``method`` (GetSystemName / IsShown / GetRect / GetEffectiveScale) RAISE on the
        ``index``th (1-based) registered frame, or on its ``totFrame`` child when ``child``."""
        self.g.MOCK_EM_FAULT(index, method, on, child)

    def edit_mode_read_counts(self) -> dict:
        """``{(system, system_index|None[, 'totFrame']): {GetRect, IsShown, GetSystemName,
        GetEffectiveScale}}`` read counts since staging / the last reset."""
        out = {}
        raw = _to_py(self.g.MOCK.edit587.calls)
        for key, counts in raw.items():
            parts = key.split(":")
            idx = None if parts[1] == "-" else int(parts[1])
            tup = (int(parts[0]), idx) + ((parts[2],) if len(parts) > 2 else ())
            out[tup] = counts
        return out

    def reset_edit_mode_read_counts(self) -> None:
        self.g.MOCK_RESET_EM_COUNTS()

    def ui_frame_systems(self, realm: str = DEFAULT_REALM, name: str = "Bob"):
        """``["uiframes"]["systems"]`` as an ordered Python list (each ``rect`` a 4-element list),
        or None when the key is absent."""
        uf = self.ui_frames(realm, name)
        if uf is None:
            return None
        return uf.get("systems")

    def set_action_tooltip(self, slot: int, lines=None, *, raises: bool = False, raw=_UNSET) -> None:
        """Back ``C_TooltipInfo.GetAction(slot)``. ``lines=None`` answers nil; a list of line dicts
        (``leftText``/``rightText``/``leftColor``/``rightColor``/``price``, as in
        :meth:`set_tooltip_data`) answers ``{lines=<array>}``; ``[]`` answers ``{lines={}}``;
        ``raw=<value>`` answers that table verbatim; ``raises`` makes the call error. An unstaged
        slot answers nil."""
        spec = {}
        if raises:
            spec["raises"] = True
        elif raw is not _UNSET:
            spec["raw"] = self._py_to_lua(raw)
        elif lines is not None:
            spec["lines"] = self._py_to_lua(list(lines))
        self.g.MOCK_SET_ACTION_TOOLTIP(slot, self.lua.table_from(spec))

    def action_tooltip_calls(self) -> list:
        """Every slot the ADDON passed to ``C_TooltipInfo.GetAction``, in order, duplicates kept."""
        return self._call_log("actionTooltipCalls")

    def unregister_lib(self, major: str = "LibCaptureTooltip-1.0") -> None:
        """Make ``LibStub(major, true)`` answer nil from here on."""
        self.g.MOCK_UNREGISTER_LIB(major)

    def set_binding_text(self, key: str, short=None, full=None, *, raises: bool = False,
                         short_raises: bool = False, full_raises: bool = False) -> None:
        """Define the global ``GetBindingText`` (ABSENT until first staged) so ``(key, 1)`` answers
        ``short`` and ``(key)`` answers ``full``; values pass through untouched (a string, ``''``,
        a number, a boolean; ``None`` answers nil). ``raises`` errors both arms."""
        self.g.MOCK_SET_BINDING_TEXT(key, short, full, short_raises or raises,
                                     full_raises or raises)

    def binding_text_calls(self) -> list:
        """Every ``(key, abbrev)`` the ADDON passed to ``GetBindingText`` (abbrev None when the
        second argument was not passed), in order."""
        raw = self.g.MOCK.bindingTextCalls
        if lua_type(raw) != "table":
            return []
        out = []
        for i in range(1, len(raw) + 1):
            c = raw[i]
            out.append((c["key"], c["abbrev"]))
        return out

    def set_macro_index_by_name(self, name: str, index, *, raises: bool = False) -> None:
        """Define the global ``GetMacroIndexByName`` (ABSENT until first staged); ``name`` answers
        ``index`` verbatim (a number, 0, -1, a string, None for nil)."""
        self.g.MOCK_SET_MACRO_INDEX_BY_NAME(name, index, raises)

    def macro_index_by_name_calls(self) -> list:
        """Every name the ADDON passed to ``GetMacroIndexByName``, in order."""
        return self._call_log("macroIndexCalls")

    def reset_macro_info_calls(self) -> None:
        self.reset_action_call_logs()

    def reset_action_call_logs(self) -> None:
        """Clear the texture, label and ``GetMacroInfo`` call logs."""
        self.g.MOCK_RESET_ACTION_CALL_LOGS()

    def macro_counts(self) -> tuple:
        """The live ``(numAccount, numCharacter)`` without counting as an addon read."""
        st = self.g.MOCK.macroState
        return (int(st.numAccount), int(st.numCharacter))

    def macro_list_read_count(self) -> int:
        """How many times ``GetNumMacros()`` has been called (one capture pass reads it once)."""
        return int(self.g.MOCK.macroState.countReads)

    def set_macro_api_error(self, flag: bool = True) -> None:
        """Make ``GetNumMacros``/``GetMacroInfo`` raise (an error is not an empty read)."""
        self.g.MOCK.macroState.apiError = bool(flag)

    def set_create_macro_fails(self, *names: str) -> None:
        """``CreateMacro`` answers nil for these macro names (the call is still recorded)."""
        for n in names:
            self.g.MOCK.macroState.failNames[n] = True

    def set_create_macro_errors(self, *names: str) -> None:
        """``CreateMacro`` raises for these macro names (the call is still recorded)."""
        for n in names:
            self.g.MOCK.macroState.errorNames[n] = True

    def create_macro_calls(self) -> list[tuple]:
        """Every ``CreateMacro(name, icon, body, perCharacter)`` call, in order, as
        ``(name, icon, body, per_character)`` tuples (attempts, whether or not they succeeded)."""
        raw = _to_py(self.g.MOCK.macroState.createCalls)
        return [(raw[k]["name"], raw[k]["icon"], raw[k]["body"], raw[k]["perCharacter"])
                for k in sorted(raw)]

    def macro_mutations(self) -> list:
        """Every ``EditMacro``/``DeleteMacro`` call (names only), in order; the addon never makes one."""
        raw = _to_py(self.g.MOCK.macroState.mutationCalls)
        return [raw[k][1] for k in sorted(raw)]

    def chat_lines(self) -> list[str]:
        """Every chat line the addon ``print``ed, in order (alias of :meth:`print_calls`)."""
        return self.print_calls()

    def define_macro_frame(self, load_on_demand: bool = False) -> None:
        """``MacroFrame`` already exists (``load_on_demand=False``: Blizzard_MacroUI was loaded
        before the addon ran, a hidden frame), or stays nil until ``Blizzard_MacroUI``'s
        ADDON_LOADED (``True``, the real load-on-demand order)."""
        if not load_on_demand:
            self.g.MOCK_MATERIALIZE_MACRO_FRAME()

    def show_macro_frame(self) -> None:
        """Show ``MacroFrame`` as opening the macro window does; if it does not exist yet,
        deliver ``Blizzard_MacroUI``'s ADDON_LOADED first (it loads on demand). OnShow handlers
        and hooks run when the shown state changes."""
        if self.g.MacroFrame is None:
            self.fire_addon_loaded("Blizzard_MacroUI")
        self.g.MOCK_SHOW_MACRO_FRAME()

    def hide_macro_frame(self) -> None:
        self.g.MOCK_HIDE_MACRO_FRAME()

    def frame_state(self, name: str) -> dict | None:
        """A created frame's observable state, ``{"exists", "shown", "enabled", "text",
        "parent_is_macro_frame"}``, or None when no frame of that global name exists."""
        f = self.g.MOCK_FRAME_BY_NAME(name)
        if f is None:
            return None
        is_child = self.lua.eval(
            "function(f) return f:GetParent() ~= nil and f:GetParent() == MacroFrame end")(f)
        return {"exists": True, "shown": bool(f.IsShown(f)), "enabled": bool(f.IsEnabled(f)),
                "text": f.GetText(f), "parent_is_macro_frame": bool(is_child)}

    def click_frame(self, name: str) -> None:
        """Click a named button as the player does (a disabled button does nothing)."""
        f = self.g.MOCK_FRAME_BY_NAME(name)
        if f is not None and f.IsEnabled(f):
            f.Click(f)

    def menu_labels(self) -> list[str]:
        """The labels of the CreateButton rows of the LAST ``MenuUtil.CreateContextMenu`` opened."""
        raw = _to_py(self.g.MOCK.menu.buttons)
        return [raw[k]["text"] for k in sorted(raw)]

    def menu_open_count(self) -> int:
        return int(self.g.MOCK.menu.opens)

    def open_load_menu(self) -> list[str]:
        """Click ``Ironledger_LoadoutsLoadButton`` (nothing if disabled) and return the menu labels it opened
        (empty when no menu opened this click)."""
        self.g.MOCK.menu.buttons = self.lua.table()
        self.click_frame("Ironledger_LoadoutsLoadButton")
        return self.menu_labels()

    def pick_menu(self, label: str) -> None:
        """Pick the row of the open menu with exactly ``label`` (runs its callback)."""
        btns = self.g.MOCK.menu.buttons
        for i in range(1, len(btns) + 1):
            if btns[i].text == label:
                cb = btns[i].callback
                if cb is not None:
                    cb(btns[i].data, None, None)
                return
        raise AssertionError(f"no menu row {label!r}; rows: {self.menu_labels()}")

    # ADR 0710 harness additions: Ironledger_ProbeKit's saved variable and its pending-test list ----------
    def probekit_db(self) -> dict | None:
        """The ``Ironledger_ProbeKitDB`` SavedVariables global as plain Python, None if undefined."""
        raw = self.g.Ironledger_ProbeKitDB
        return None if raw is None else _to_py(raw)

    def probekit_rows(self, prefix: str = "") -> list[dict]:
        """``Ironledger_ProbeKitDB.rows`` in order, those whose ``tag`` starts with `prefix`."""
        raw = (self.probekit_db() or {}).get("rows")
        rows = [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []
        return [r for r in rows if str(r.get("tag", "")).startswith(prefix)]

    def probekit_tests(self) -> list[dict]:
        """Ironledger_ProbeKit's ordered ``ns.tests`` ({adr, name, who, steps (list), saves}) as plain
        Python; ``[]`` when the addon table holds none (ADR 0710 D4)."""
        raw = self._ns_probekit["tests"]
        if raw is None:
            return []
        py = _to_py(raw)
        out = []
        for k in sorted(py):
            e = dict(py[k])
            st = e.get("steps")
            if isinstance(st, dict):
                e["steps"] = [st[i] for i in sorted(st)]
            out.append(e)
        return out

    def probekit_set_tests(self, tests: list) -> None:
        """Replace Ironledger_ProbeKit's ``ns.tests`` (an empty list models an empty pending list), before
        the event that reads it. Test infrastructure only; the addon never calls this."""
        self._ns_probekit["tests"] = self._py_to_lua(list(tests))

    def loadouts_db(self) -> dict | None:
        """The ``Ironledger_LoadoutsDB`` SavedVariables global as plain Python, None if undefined."""
        raw = self.g.Ironledger_LoadoutsDB
        return None if raw is None else _to_py(raw)

    @staticmethod
    def _macro_list(macros) -> list[dict]:
        if not isinstance(macros, dict):
            return []
        return [macros[k] for k in sorted(macros, key=lambda x: int(x))]

    def loadouts_set(self, product: str, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """One captured character set ``Ironledger_LoadoutsDB.products[product].chars["realm.name"]`` with its
        ``macros`` flattened to an ordered list, or None."""
        db = self.loadouts_db() or {}
        rec = ((db.get("products") or {}).get(product) or {}).get("chars", {}).get(f"{realm}.{name}")
        if not isinstance(rec, dict):
            return None
        return dict(rec, macros=self._macro_list(rec.get("macros")))

    def loadouts_account(self, product: str) -> dict | None:
        """``Ironledger_LoadoutsDB.products[product].account`` with ``macros`` flattened, or None."""
        db = self.loadouts_db() or {}
        rec = ((db.get("products") or {}).get(product) or {}).get("account")
        if not isinstance(rec, dict):
            return None
        return dict(rec, macros=self._macro_list(rec.get("macros")))

    def loadouts_menu_entries(self) -> list[dict]:
        """``Ironledger_Loadouts.menuEntries()`` as an ordered list of ``{key, product, label, count}``."""
        raw = _to_py(self.g.Ironledger_Loadouts.menuEntries())
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def loadouts_load(self, product: str, key: str) -> tuple:
        """``Ironledger_Loadouts.load(product, key)`` -> ``(created, [{"name", "reason"}, ...])``."""
        got = self.g.Ironledger_Loadouts.load(product, key)
        created, skipped = got if isinstance(got, tuple) else (got, None)
        raw = _to_py(skipped)
        skipped_list = [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []
        return created, skipped_list

    def set_edit_mode_export_default(self, on: bool = True) -> None:
        """Make ``C_EditMode.ConvertLayoutInfoToString`` answer ``"EXPORT:" .. layoutName`` for every
        layout without a staged string (off by default: it answers nil)."""
        self.g.MOCK_SET_EDITMODE_CONVERT_DEFAULT(on)

    def set_edit_mode_export_strings(self, mapping: dict) -> None:
        """Stage the string ``ConvertLayoutInfoToString`` answers per layout name."""
        self.g.MOCK_SET_EDITMODE_CONVERT_STRINGS(self.lua.table_from(mapping))

    def set_edit_mode_export_errors(self, *names: str) -> None:
        """``ConvertLayoutInfoToString`` raises for these layout names."""
        for n in names:
            self.g.MOCK_SET_EDITMODE_CONVERT_ERROR(n)

    def set_edit_mode_export_returns(self, name: str, value) -> None:
        """``ConvertLayoutInfoToString`` answers exactly ``value`` (None, a number, a table, ``""``)
        for layout ``name``, overriding any staged string."""
        wrapper = self.lua.table()
        if value is not None:
            wrapper["v"] = self._py_to_lua(value) if isinstance(value, (dict, list)) else value
        self.g.MOCK_SET_EDITMODE_CONVERT_RETURNS(name, wrapper)

    def edit_mode_convert_calls(self) -> list[str]:
        """The layout name of every ``ConvertLayoutInfoToString`` call, in order."""
        raw = _to_py(self.g.MOCK_EDITMODE_CONVERT_CALLS())
        return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []

    def set_item_info(self, item_id: int, name: str, link: str | None = None) -> None:
        """Register an item's ``GetItemInfo(itemID)`` name + (optionally) link — the
        fixture an occupied item slot resolves against. ``link=None`` models an item link
        uncached at capture time (D2/R7: no fabrication)."""
        self.g.MOCK_SET_ITEM_NAME(item_id, name)
        if link is not None:
            self.g.MOCK_SET_ITEM_LINK(item_id, link)

    def set_spell_modern(self, spell_id: int, name: str, icon_id=None) -> None:
        """Register a spell on the MODERN arm — ``C_Spell.GetSpellInfo(id)`` (ADR 0334
        D3, harness addition 4) — a table return (``.name``/``.iconID``), independent of
        the legacy ``set_spell`` table so a spec can stage the two arms to DIFFERENT
        values and prove which one answered."""
        self.g.MOCK_SET_SPELL_MODERN(spell_id, name, icon_id)

    def set_spell_subtext_modern(self, spell_id: int, rank: str | None) -> None:
        """Register a spell's rank TEXT on the MODERN arm — ``C_Spell.GetSpellSubtext(id)``
        (ADR 0334 D3) — kept independent of the legacy ``set_spell_subtext`` table."""
        self.g.MOCK_SET_SPELL_SUBTEXT_MODERN(spell_id, rank)

    def set_item_info_modern(self, item_id: int, name: str, link: str | None = None) -> None:
        """Register an item on the MODERN arm — ``C_Item.GetItemInfo(id)`` (ADR 0334 D3,
        harness addition 4) — the SAME positional (name, link) shape the legacy global
        answers, from a namespace, independent of the legacy ``set_item_info`` table."""
        self.g.MOCK_SET_ITEM_INFO_MODERN(item_id, name, link)

    # item-tooltip walk (ADR 0345 harness addition) --------------------------
    def item_load_requests(self) -> list[int]:
        """Every ``C_Item.RequestLoadItemDataByID(id)`` call so far, in call order —
        MAY contain duplicates (the mock is a raw spy log; a spec asserting dedup
        checks the LIST, the mock never dedups for it)."""
        raw = self.g.MOCK.itemLoadRequestCalls
        if lua_type(raw) != "table":
            return []
        return [int(raw[i]) for i in range(1, len(raw) + 1)]

    def set_item_data_cached(self, item_id: int, cached: bool = True) -> None:
        """Back ``C_Item.IsItemDataCachedByID(item_id)``'s return from here on (default
        ``False``/unset for any id never staged)."""
        self.g.MOCK_SET_ITEM_DATA_CACHED(item_id, cached)

    def set_item_exists(self, item_id: int, exists: bool = True) -> None:
        """Back ``C_Item.DoesItemExistByID(item_id)``'s return from here on (ADR 0323
        R11 harness addition) — default ``True``/unset for any id never staged (the
        common case); stage ``False`` to model a ghost item id the client says does
        not exist at all."""
        self.g.MOCK_SET_ITEM_EXISTS(item_id, exists)

    def set_tooltip_data(self, item_id: int, lines: list[dict] | None) -> None:
        """Back ``C_TooltipInfo.GetItemByID(item_id)``'s return: ``None`` models "no
        data" (a nil return, even if cached — the defensive/malformed-answer case); a
        list of line dicts (``leftText``, optional ``rightText``/``leftColor``/
        ``rightColor``/``price``) models a real tooltip answer, wrapped as
        ``{lines = <array>}`` (the real ``TooltipData`` shape). A line's colour may be
        an ordinary ``{"r":, "g":, "b":}`` dict OR an object returned by
        :meth:`color_mixin` (passed through as-is); a field value may also be
        ``a.g.MOCK.SECRET_VALUE`` to stage the ADR 0332 secret-value hazard."""
        value = self._py_to_lua(lines) if lines is not None else None
        self.g.MOCK_SET_ITEM_TOOLTIP_DATA(item_id, value)

    def color_mixin(self, r: float, g: float, b: float):
        """A Lua table exposing ``:GetRGB()`` returning ``(r, g, b)`` — the ColorMixin
        shape (ADR 0345 R3) — as opposed to a plain ``{r=, g=, b=}`` table; the addon
        must read either. Pass the returned object as a line's ``leftColor``/
        ``rightColor`` in :meth:`set_tooltip_data`."""
        return self.lua.eval(
            "(function(r,g,b) return { GetRGB = function(self) return r,g,b end } end)(%r,%r,%r)"
            % (r, g, b)
        )

    def set_tooltip_data_enum(self, mapping: dict) -> None:
        """Replace ``Enum.TooltipDataType``'s members wholesale (ADR 0376)."""
        self.g.MOCK_SET_TOOLTIP_DATA_ENUM(self.lua.table_from(mapping))

    def set_tooltip_line_type_enum(self, mapping: dict) -> None:
        """Replace ``Enum.TooltipDataLineType``'s members wholesale (ADR 0491 H1)."""
        self.g.MOCK_SET_TOOLTIP_LINE_TYPE_ENUM(self.lua.table_from(mapping))

    def item_data_load_result(self, item_id: int, success: bool = True) -> None:
        """Sugar for ``self.fire("ITEM_DATA_LOAD_RESULT", item_id, success)`` — the
        client's own delivery event once a requested item's data finishes loading."""
        self.fire("ITEM_DATA_LOAD_RESULT", item_id, success)

    def spell_data_load_result(self, spell_id: int, success: bool = True) -> None:
        """Sugar for ``self.fire("SPELL_DATA_LOAD_RESULT", spell_id, success)`` -- the
        client's own delivery event once a requested spell's data finishes (or fails)
        loading. Fires the event only: it never touches ``MOCK.spellDataCached``, so a spec
        that wants the cache to answer true calls :meth:`set_spell_data_cached` itself."""
        self.fire("SPELL_DATA_LOAD_RESULT", spell_id, success)

    def set_in_combat(self, flag: bool) -> None:
        """Back ``InCombatLockdown()``'s return from here on (default ``False``)."""
        self.g.MOCK_SET_IN_COMBAT(flag)

    # ADR 0374 harness additions ---------------------------------------------
    @staticmethod
    def _item_string_of(link: str) -> str:
        """The `item:...` segment of a hyperlink (verbatim, up to the next `|`), or the
        argument itself when it already is a bare item string."""
        import re
        m = re.search(r"\|H(item:[^|]*)\|", link) or re.match(r"(item:[^|]*)$", link)
        return m.group(1)

    def set_client_string(self, name: str, value) -> None:
        """Define one client global such as ``RETRIEVING_ITEM_INFO``; ``None`` makes it
        nil. Callable before ``login()``."""
        self.g.MOCK_SET_CLIENT_STRING(name, value)

    def set_item_meta(self, item_id: int, name=None, quality=None, icon=None) -> None:
        """Back ``C_Item.GetItemNameByID`` / ``GetItemQualityByID`` / ``GetItemIconByID``
        for ``item_id``. ``None`` makes that accessor answer nil; a raw value (e.g.
        ``a.g.MOCK.SECRET_VALUE``) passes through."""
        self.g.MOCK_SET_ITEM_META(item_id, name, quality, icon)

    def set_trade_skill_texture(self, profession_id: int, texture) -> None:
        """Back ``C_TradeSkillUI.GetTradeSkillTexture(profession_id)`` (ADR 0688); ``None``
        makes it answer nil. Unstaged ids answer nil."""
        self.lua.execute(
            "MOCK.tradeSkillTextures[%d] = %s" % (
                profession_id, "nil" if texture is None else '"%s"' % texture))

    def trade_skill_texture_calls(self) -> list:
        """Every ``C_TradeSkillUI.GetTradeSkillTexture(id)`` argument so far, in order (a nil
        argument reads ``None``)."""
        n = int(self.lua.eval("#MOCK.tradeSkillTextureCalls"))
        return [self.lua.eval("MOCK.tradeSkillTextureCalls[%d].id" % i) for i in range(1, n + 1)]

    def set_item_facts(self, item_id: int, item_level=None, min_level=None, stack=None,
                       sell_price=None) -> None:
        """Back ``C_Item.GetItemInfo(item_id)`` (and the legacy global) with the full 12-slot
        answer whose 4th, 5th, 8th and 11th returns are `item_level`, `min_level`, `stack` and
        `sell_price` (ADR 0412). ``None`` leaves that slot nil (the client did not answer it); a
        raw value (``a.g.MOCK.SECRET_VALUE``, a string, a boolean) passes through. Every other
        slot is a decoy (rarity 55, texture 77, classID 66) so a read of a neighbouring return
        shows; the name slot is whatever :meth:`set_item_meta` staged."""
        self.g.MOCK_SET_ITEM_FACTS(item_id, item_level, min_level, stack, sell_price)

    def set_item_facts_error(self, item_id: int) -> None:
        """Make ``C_Item.GetItemInfo(item_id)`` (and the legacy global) RAISE from here on."""
        self.g.MOCK_SET_ITEM_FACTS_ERROR(item_id)

    def set_item_use_spell(self, item_id: int, spell_id, name: str = "Spell") -> None:
        """Register ``C_Item.GetItemSpell(item_id)`` -> ``(name, spell_id)`` (``spell_id``
        ``None`` allowed: answers ``(name, nil)``) and, for a real spell id, stage the spell
        as NOT yet cached (see :meth:`set_spell_data_cached`)."""
        self.g.MOCK_SET_ITEM_SPELL_MODERN(item_id, spell_id, name)
        if spell_id is not None:
            self.g.MOCK_SET_SPELL_DATA_CACHED(spell_id, False)

    def set_spell_data_cached(self, spell_id: int, cached: bool = True) -> None:
        """Back ``C_Spell.IsSpellDataCached(spell_id)`` from here on."""
        self.g.MOCK_SET_SPELL_DATA_CACHED(spell_id, cached)

    def spell_load_requests(self) -> list[int]:
        """Every ``C_Spell.RequestLoadSpellData(id)`` call so far, in order, duplicates kept."""
        raw = self.g.MOCK.spellLoadRequests
        if lua_type(raw) != "table":
            return []
        return [int(raw[i]) for i in range(1, len(raw) + 1)]

    def _reads_to_lua(self, reads: list):
        return self.lua.table_from(
            [False if r is None else self._py_to_lua(r) for r in reads])

    def set_tooltip_sequence(self, item_id: int, reads: list) -> None:
        """The nth ``C_TooltipInfo.GetItemByID(item_id)`` call answers ``reads[n-1]`` (a line
        list, or ``None`` for a nil answer); the last read repeats forever."""
        self.g.MOCK_SET_ITEM_TOOLTIP_SEQ(item_id, self._reads_to_lua(reads))

    def tooltip_reads(self, item_id: int) -> int:
        """How many times ``C_TooltipInfo.GetItemByID(item_id)`` has been called."""
        n = self.g.MOCK.itemTooltipReads[item_id]
        return int(n) if n is not None else 0

    def set_link_tooltip_data(self, link: str, lines) -> None:
        """Back ``C_TooltipInfo.GetHyperlink`` for the item string inside ``link``
        (``None`` = nil answer)."""
        value = self._py_to_lua(lines) if lines is not None else None
        self.g.MOCK_SET_LINK_TOOLTIP_DATA(self._item_string_of(link), value)

    def set_link_tooltip_sequence(self, link: str, reads: list) -> None:
        """Sequence variant of :meth:`set_link_tooltip_data` (see :meth:`set_tooltip_sequence`)."""
        self.g.MOCK_SET_LINK_TOOLTIP_SEQ(self._item_string_of(link), self._reads_to_lua(reads))

    def link_reads(self, item_string: str) -> int:
        """How many times ``C_TooltipInfo.GetHyperlink`` has been called for ``item_string``."""
        n = self.g.MOCK.linkTooltipReads[item_string]
        return int(n) if n is not None else 0

    def set_equipped_link(self, slot: int, link) -> None:
        """Back ``GetInventoryItemLink("player", slot)`` (default nil)."""
        self.g.MOCK_SET_EQUIPPED_LINK(slot, link)

    def put_in_bag_link(self, bag: int, slot: int, item_id: int, link, count: int = 1) -> None:
        """Stock one container slot with an explicit hyperlink (may be nil/garbage/secret).
        For the bank, use a bank container id (e.g. 6 on Forever) and fire
        ``BANKFRAME_OPENED``."""
        self.g.MOCK_SET_BAG_ITEM(bag, slot, item_id, count, link)

    def _top_section(self, key: str, build):
        raw = self.db().get(key)
        if not isinstance(raw, dict):
            return None
        return raw if build is None else raw.get(build)

    # ADR 0382 D3/D8: the item walk's data, skips and client strings live in Ironledger_Walk's
    # walk record. `build` is the bare build number ("69913"); the record is keyed by the full
    # "<version>.<build>", so these accessors answer only when the held walk is on that build.
    def _item_walk_part(self, part: str, build: str | None):
        w = self.capturewalk_walk("item_tooltips")
        if not isinstance(w, dict):
            return None
        if build is not None and not str(w.get("build", "")).endswith("." + str(build)):
            return None
        raw = w.get(part)
        return raw if isinstance(raw, dict) and raw else None

    def item_tooltip_skipped(self, build: str | None = None):
        """The item walk's skipped table `{id: reason}` (ADR 0382 D8), `None` if empty or
        absent, or if the held walk is on another build."""
        return self._item_walk_part("skipped", build)

    def link_tooltips(self, build: str | None = None):
        """``Ironledger_CaptureDB.linkTooltips`` (or one build's sub-dict), ``None`` if absent."""
        return self._top_section("linkTooltips", build)

    def item_tooltip_strings(self, build: str | None = None):
        """The item walk's client-strings record `{values, missing}` (ADR 0382 D8); `missing`
        is normalised to a Python list (an empty Lua table -> ``[]``). `None` if the walk or
        record is absent or on another build."""
        w = self.capturewalk_walk("item_tooltips")
        if not isinstance(w, dict):
            return None
        if build is not None and not str(w.get("build", "")).endswith("." + str(build)):
            return None
        rec = w.get("strings")
        if not isinstance(rec, dict):
            return None
        miss = rec.get("missing")
        if isinstance(miss, dict):
            rec = dict(rec, missing=[miss[k] for k in sorted(miss)])
        return rec

    def item_tooltips(self, build: str | None = None):
        """The item walk's stored tooltips `{id: {lines, name, quality, icon}}` (ADR 0382 D3:
        ``Ironledger_WalkDB.walks.item_tooltips.data``), `None` when nothing is stored or the held
        walk is on another build (pass `build` as the bare build number)."""
        return self._item_walk_part("data", build)

    def set_edit_mode_layouts(self, active_layout: int | None,
                              layouts: list[dict]) -> None:
        """Stage ``C_EditMode.GetLayouts()``'s FLAT readable content (ADR 0334 D4/D7,
        harness addition 1 — BREAKING: previously took a layout NAME; the client
        answers a NUMBER, D6). ``layouts`` is a list of the client's own-keyed dicts:
        ``{"layoutName", "layoutType"?, "systems"?}``, each system
        ``{"system", "systemIndex"?, "isInDefaultPosition"?, "anchorInfo"?, "settings"?}``
        — omit ``"layoutType"``/``"systemIndex"`` to model shape drift or the measured
        single-instance-system case (D4/D5's honor-API posture); stage ``"anchorInfo"``/
        ``"settings"`` on a system to prove D5 never lets them leak into captured data."""
        self.g.MOCK_SET_EDITMODE_LAYOUTS(active_layout, self._py_to_lua(layouts))

    def set_edit_mode_layouts_key_missing(self, active_layout: int | None = None) -> None:
        """Model a flat ``C_EditMode.GetLayouts()`` table with NO ``layouts`` key at all
        (D4 — an unmeasured/older client shape) — distinct from
        ``set_edit_mode_layouts(x, [])``, which is a PRESENT, empty ``layouts`` (a
        captured state, per D4)."""
        self.g.MOCK_SET_EDITMODE_LAYOUTS_KEY_ABSENT(active_layout)

    def set_edit_mode_api_absent(self, absent: bool = True) -> None:
        """Nil out the whole ``C_EditMode`` global (D8 existence-guard path). Mirrors
        ``set_pvp_api_absent``/``set_questlog_api_absent``."""
        self.g.MOCK_SET_EDITMODE_API_ABSENT(absent)

    def set_edit_mode_error(self, error: bool = True) -> None:
        """Make ``C_EditMode.GetLayouts()`` error() while ``C_EditMode`` itself stays
        defined (D8 pcall-guard path — distinct from outright absence)."""
        self.g.MOCK_SET_EDITMODE_ERROR(error)

    def set_edit_mode_presets(self, names: list[str] | None) -> None:
        """Stage ``EditModePresetLayoutManager:GetCopyOfPresetLayouts()`` (ADR 0334 D6,
        harness addition 2) — an ORDERED list of preset NAMES; a preset object carries
        ``layoutName`` ONLY by default (a preset's ``layoutType`` is unmeasured — see
        ``set_edit_mode_preset_type`` for the one-off test that wants one). ``None``
        clears to no presets (still a PRESENT, empty-roster manager — see
        ``set_edit_mode_preset_manager_absent`` for the existence-guard path)."""
        self.g.MOCK_SET_EDITMODE_PRESETS(self.lua.table_from(names or []))

    def set_edit_mode_preset_type(self, name: str, layout_type: int) -> None:
        """Stage ONE preset's ``layoutType`` (unmeasured on every real client so far —
        the default mock never invents one; call this only where a spec genuinely needs
        to pin an ``activePreset.type``)."""
        self.g.MOCK_SET_EDITMODE_PRESET_TYPE(name, layout_type)

    def set_edit_mode_preset_manager_absent(self, absent: bool = True) -> None:
        """Nil out the whole ``EditModePresetLayoutManager`` global (D6 existence-guard
        path — distinct from a present manager with an empty preset roster)."""
        self.g.MOCK_SET_EDITMODE_PRESET_MANAGER_ABSENT(absent)

    def editmode_read_call_count(self) -> int:
        """How many times ``C_EditMode.GetLayouts()`` has been called — lets a spec assert
        the "never polled" contract (D8/R12: read only on PLAYER_LOGIN +
        EDIT_MODE_LAYOUTS_UPDATED)."""
        return int(self.g.MOCK_EDITMODE_READ_CALL_COUNT())

    def edit_mode_layouts_updated(self) -> None:
        """Fire EDIT_MODE_LAYOUTS_UPDATED — the editmode-metadata refresh trigger (D8)."""
        self.fire("EDIT_MODE_LAYOUTS_UPDATED")

    def actionbar_slot_changed(self, slot: int | None = None) -> None:
        """Fire ACTIONBAR_SLOT_CHANGED (optionally with the changed slot number)."""
        if slot is None:
            self.fire("ACTIONBAR_SLOT_CHANGED")
        else:
            self.fire("ACTIONBAR_SLOT_CHANGED", slot)

    def update_macros(self) -> None:
        """Fire UPDATE_MACROS — a contents-refresh trigger (D1)."""
        self.fire("UPDATE_MACROS")

    def update_bindings(self) -> None:
        """Fire UPDATE_BINDINGS — a contents-refresh trigger (D1/D9)."""
        self.fire("UPDATE_BINDINGS")

    def ui_scale_changed(self) -> None:
        """Fire UI_SCALE_CHANGED — a geometry-refresh trigger (D6/D7; ADR 0260 amendment
        A3)."""
        self.fire("UI_SCALE_CHANGED")

    def display_size_changed(self) -> None:
        """Fire DISPLAY_SIZE_CHANGED — a geometry-refresh trigger (D6/D7; ADR 0260
        amendment A3)."""
        self.fire("DISPLAY_SIZE_CHANGED")

    @staticmethod
    def _rect_to_list(v):
        """A Lua bare rect array (``{left,bottom,w,h}``, read back as ``{1:.,2:.,3:.,4:.}``
        per the harness's Lua-table-keying convention) -> a plain 4-element Python list,
        matching the ADR's own worked rect samples. Narrowly targeted (only ``rect`` values
        and ``["uiframes"]["buttons"]`` entries are rects) so it never mis-flattens a
        genuinely keyed map (``bars``/``slots``/``layouts``)."""
        if isinstance(v, dict) and v:
            return [v.get(i) for i in range(1, 5)]
        return v

    def action_bars(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["actionbars"]`` latest-wins contents snapshot (ADR 0260) as a
        Python dict ``{ts, bars={barName:{first,n}}, slots={slotNum:{t,id,name,...}}}``, or
        None if never written. Mirrors ``stats()``/``pvp_standing()``."""
        raw = self.char(realm, name).get("actionbars")
        if not isinstance(raw, dict):
            return None
        slots = raw.get("slots")
        if isinstance(slots, dict):
            # ADR 0587: a slot's `tooltip` is a Lua array; flatten it to an ordered list.
            raw = dict(raw)
            raw["slots"] = {
                n: ({**e, "tooltip": [e["tooltip"][i] for i in sorted(e["tooltip"])]}
                    if isinstance(e, dict) and isinstance(e.get("tooltip"), dict) else e)
                for n, e in slots.items()}
        return raw

    def ui_frames(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["uiframes"]`` latest-wins resolved-geometry snapshot (ADR
        0260) as a Python dict ``{ts, screen={w,h,scale}, bars={barName:{shown,scale,
        rect=[l,b,w,h]}}, buttons={slotNum:[l,b,w,h]}}``, or None if never written. Each
        ``rect`` and each ``buttons`` entry is flattened to a plain 4-element list via
        ``_rect_to_list`` (everything else — ``bars``/``buttons`` keys, ``screen`` fields —
        is a direct passthrough of the raw char record, like ``stats()``)."""
        raw = self.char(realm, name).get("uiframes")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        bars = out.get("bars")
        if isinstance(bars, dict):
            new_bars = {}
            for bar_name, bar in bars.items():
                if isinstance(bar, dict) and "rect" in bar:
                    bar = dict(bar)
                    bar["rect"] = self._rect_to_list(bar["rect"])
                new_bars[bar_name] = bar
            out["bars"] = new_bars
        buttons = out.get("buttons")
        if isinstance(buttons, dict):
            out["buttons"] = {slot: self._rect_to_list(rect) for slot, rect in buttons.items()}
        systems = out.get("systems")
        if isinstance(systems, dict):
            flat = []
            for i in sorted(systems):
                entry = dict(systems[i])
                if "rect" in entry:
                    entry["rect"] = self._rect_to_list(entry["rect"])
                flat.append(entry)
            out["systems"] = flat
        return out

    def edit_mode(self, realm: str = DEFAULT_REALM, name: str = "Bob") -> dict | None:
        """The character's ``["editmode"]`` latest-wins metadata snapshot (ADR 0334
        D4-D6), or None if never captured OR omitted (an absent or erroring
        ``C_EditMode`` read). Ratified emitted shape::

            {"ts", "activeLayout": int, "presetCount": int (KEY ABSENT if unknown),
             "activePreset": {"name", "type"} | (KEY ABSENT), "layouts": [
                 {"name", "type", "systems": [
                     {"system", "systemIndex"?, "systemName"?, "isInDefaultPosition"},
                     ...]}, ...]}

        Harness addition 5: ``layouts`` and each layout's ``systems`` arrive from the
        Lua->Python conversion as a Lua-array-as-dict (``{1: {...}, 2: {...}}`` — 0260
        A6) — FLATTENED here into ordered Python lists (sorted by the original 1..n
        key) so a spec compares against a plain list, never a dict keyed by string/int
        position. Every OTHER key is a direct passthrough."""
        raw = self.char(realm, name).get("editmode")
        if not isinstance(raw, dict):
            return None
        out = dict(raw)
        raw_layouts = out.get("layouts")
        if isinstance(raw_layouts, dict):
            ordered_layouts = []
            for k in sorted(raw_layouts, key=lambda x: int(x)):
                layout = raw_layouts[k]
                if isinstance(layout, dict):
                    layout = dict(layout)
                    raw_systems = layout.get("systems")
                    if isinstance(raw_systems, dict):
                        layout["systems"] = [
                            raw_systems[j] for j in sorted(raw_systems, key=lambda x: int(x))]
                ordered_layouts.append(layout)
            out["layouts"] = ordered_layouts
        return out


def load_addon(player_guid: str = f"Player-{DEFAULT_REALM_ID}-0000A", player_name: str = "Bob",
               player_class: str = "DRUID", player_level: int = 21,
               realm: str = DEFAULT_REALM, client: str = DEFAULT_CLIENT,
               player_race: str | None = None,
               player_surname: str | None = None,
               player_sex: int | None = None,
               player_race_id: int | None = None,
               item_list: "list[int] | None" = None,
               item_list_receipt: "str | None" = "current",
               saved_vars: dict | None = None,
               absent_api: tuple = (), absent_events: tuple = (),
               restricted_events: tuple = (), present_api: tuple = (),
               capture_walk: bool = False, start_walk: bool = False,
               known_events: tuple = (),
               addon_path: "list[Path] | None" = None,
               capture_walk_only: bool = False,
               defer_addon_loaded: bool = False,
               currency_catalog: dict[str, "list[int] | str"] | None = None,
               loadouts: bool = False, loadouts_only: bool = False,
               probekit_only: bool = False,
               cvars: dict | None = None,
               profession_route: bool = False, route_data: str | None = None) -> Addon:
    """Boot the addon with a player unit already present (the minimum every capture path
    needs: `entry()` reads realm/name/class to key the SavedVariables row). Pass
    ``client="classic_era_no_timer"`` to model a client build lacking ``C_Timer``
    entirely (ADR 0211 sync-fallback case) — see ``Addon.__init__`` (ADR 0321 D6;
    replaces the retired ``c_timer=False`` flag). `player_race` (ADR 0339 harness
    addition 4) forwards to the internal `add_unit`; defaults to `None`, so every
    existing spec keeps capturing no race at all. `item_list` / `saved_vars` (ADR
    0345 harness addition) forward verbatim to `Addon.__init__`, both defaulting to
    `None` — every existing caller (neither kwarg given) is byte-for-byte unaffected;
    a test that needs one gets a player unit set up for free (login() otherwise fires
    unrelated captures — e.g. the periodic money ticker — that need `player` to
    resolve, independent of whatever this ADR's own facet is doing)."""
    a = Addon(client=client, item_list=item_list, item_list_receipt=item_list_receipt,
              saved_vars=saved_vars,
              absent_api=absent_api, absent_events=absent_events,
              restricted_events=restricted_events, present_api=present_api,
              capture_walk=capture_walk, start_walk=start_walk,
              known_events=known_events, addon_path=addon_path,
              capture_walk_only=capture_walk_only, defer_addon_loaded=defer_addon_loaded,
              currency_catalog=currency_catalog, loadouts=loadouts,
              loadouts_only=loadouts_only, probekit_only=probekit_only, cvars=cvars,
              profession_route=profession_route, route_data=route_data)
    a.g.MOCK_SET_REALM(realm)   # wire the advertised realm kwarg to GetRealmName()
    a.add_unit("player", player_guid, player_name, player_class, player_level, player_race,
               player_surname, sex=player_sex, race_id=player_race_id)
    return a
