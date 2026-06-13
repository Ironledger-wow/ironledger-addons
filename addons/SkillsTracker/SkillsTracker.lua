-- SkillsTracker — a first-party WoW Classic Era addon (ADR 0031).
--
-- Single job: snapshot THIS character's professions + skill ranks into an
-- account-wide SavedVariables table (`SkillsTrackerDB`), refreshed on login and
-- whenever a profession skill changes. The Python side (`app/ingest_skills.py`)
-- parses that file into the SQLite system of record (ADR 0003). We own this
-- schema, so it is shaped for a clean line-oriented parse from day one (mirrors
-- how we parse AHDB's AuctionDB.lua).
--
-- Scope (ADR 0031): CAPTURE only — rank + max per profession is enough to gate
-- "can this character make the play." Known-recipe capture is a later `["v"]`
-- bump. Nothing here consumes the data; the strategy engine (ADR 0026) does that
-- via a separate follow-up ADR.

local SCHEMA_VERSION = 1

-- We capture only trade skills, not weapon/armor/language skills. WoW groups the
-- skill list under localized headers; on this single enUS account these are the
-- two that hold professions. Header-based selection means we never enumerate
-- individual profession names — a newly trained profession is captured for free.
local PROFESSION_HEADERS = {
    ["Professions"] = true,       -- primary: Mining, Tailoring, Enchanting, ...
    ["Secondary Skills"] = true,  -- Cooking, First Aid, Fishing
}

-- Walk the skill lines and return a { [profession] = { rank=, max= } } table for
-- the current character. Headers are expanded bottom-up first so every skill is
-- visible; iterating from the end avoids the index shift ExpandSkillHeader causes.
local function snapshotSkills()
    for i = GetNumSkillLines(), 1, -1 do
        local _, isHeader, isExpanded = GetSkillLineInfo(i)
        if isHeader and not isExpanded then
            ExpandSkillHeader(i)
        end
    end

    local skills = {}
    local currentHeader = nil
    for i = 1, GetNumSkillLines() do
        local name, isHeader, _, rank, _, _, maxRank = GetSkillLineInfo(i)
        if isHeader then
            currentHeader = name
        elseif name and PROFESSION_HEADERS[currentHeader] then
            skills[name] = { ["rank"] = rank or 0, ["max"] = maxRank or 0 }
        end
    end
    return skills
end

-- Write the current character's snapshot into the account-wide SavedVariables.
-- Keyed by "Realm.Name" so one account-wide file holds every alt; the latest
-- login/skill-up for a character overwrites its own entry (ingest is idempotent).
local function recordCharacter()
    if not SkillsTrackerDB then
        SkillsTrackerDB = { ["v"] = SCHEMA_VERSION, ["chars"] = {} }
    end
    SkillsTrackerDB["v"] = SCHEMA_VERSION
    SkillsTrackerDB["chars"] = SkillsTrackerDB["chars"] or {}

    local realm = GetRealmName()
    local name = UnitName("player")
    local key = realm .. "." .. name

    SkillsTrackerDB["chars"][key] = {
        ["realm"] = realm,
        ["name"] = name,
        ["faction"] = UnitFactionGroup("player") or "Neutral",
        ["level"] = UnitLevel("player"),
        ["ts"] = time(),
        ["skills"] = snapshotSkills(),
    }
end

local frame = CreateFrame("Frame")
frame:RegisterEvent("PLAYER_LOGIN")          -- first capture once data is available
frame:RegisterEvent("SKILL_LINES_CHANGED")   -- rank-up / learning / training
frame:SetScript("OnEvent", function()
    recordCharacter()
end)
