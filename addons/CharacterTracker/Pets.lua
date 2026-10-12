-- CharacterTracker Warlock pet capture (ADR 0394).
--
-- One latest-wins section, ["pets"]: a record per demon the character has had out, keyed
-- "family:<id>" (the second return of UnitCreatureFamily("pet"); a Warlock has at most one demon
-- of each family), with `activeKey` naming the demon out at the last read:
--
--   ["pets"] = { activeKey = "family:23"|nil, pets = { ["family:23"] = {
--       kind = "family", key = 23, familyName, creatureId?, name, level, hpMax, powerMax,
--       powerType, firstSeen, lastSeen,
--       spells = { { spellId, actionId, name, subName, passive }, ... },
--       bar    = { [1..10] = {} | { name, isToken?, spellId?, autoCastAllowed, autoCastEnabled } },
--       stats  = { armor, apBase, apPos, apNeg, dmgMin, dmgMax, dmgSpeed, spellPower, meleeHit,
--                  spellHit, meleeHaste, spellHaste, res = { [2..6] = n }, degraded = { names } },
--   } } }
--
-- Read only for a Warlock (classID 9), only while HasPetUI() answers true, on a DEBOUNCED settle
-- after UNIT_PET (the player's), PET_BAR_UPDATE, SPELLS_CHANGED, PET_UI_UPDATE, PET_STATS_UPDATE
-- and LOCALPLAYER_PET_RENAMED. A read replaces the pet's record whole and keeps its firstSeen.
-- Dismissal (no pet UI) clears activeKey and keeps every record. A secret value anywhere in the
-- read skips the whole read (ADR 0332) and re-arms it on PLAYER_REGEN_ENABLED. A pet with no
-- family id writes nothing. The pet sheet's Crit line is the PLAYER's crit on the client, so no
-- crit is stored; movement speed is a moment, not a state, and is not stored either.

local _, ns = ...

local PET_DEBOUNCE_SEC = 0.5          -- the stats debounce interval (STAT_DEBOUNCE_SEC)
local PET_BANK = 1                    -- Enum.SpellBookSpellBank.Pet
local NUM_PET_ACTION_SLOTS = 10       -- PetActionBar.lua
local RESIST_SCHOOLS = { 2, 3, 4, 5, 6 }   -- fire, nature, frost, shadow, arcane

local secretPending = false           -- a read was skipped for a secret value; PLAYER_REGEN_ENABLED retries

local function isSecret(v) return ns.isSecret(v) end

-- A plain string, else nil.
local function cleanString(v)
    if isSecret(v) or type(v) ~= "string" then return nil end
    return v
end

-- The pet's identity and display fields. Returns `ident` (a table), or nil + a reason:
-- "secret" (retry after combat), or "none" (no pet / unidentifiable, write nothing).
local function readIdentity()
    local okFam, familyName, familyId = pcall(UnitCreatureFamily, "pet")
    if not okFam then return nil, "none" end
    if isSecret(familyName) or isSecret(familyId) then return nil, "secret" end
    local okName, name = pcall(UnitName, "pet")
    local okLevel, level = pcall(UnitLevel, "pet")
    local okGuid, guid = pcall(UnitGUID, "pet")
    if (okName and isSecret(name)) or (okLevel and isSecret(level)) or (okGuid and isSecret(guid)) then
        return nil, "secret"
    end
    familyId = ns.cleanNumber(familyId)
    if familyId == nil then return nil, "none" end
    local creatureId = nil
    if okGuid then
        local kind, id = ns.parseGuid(guid)
        if kind == "Pet" then creatureId = id end
    end
    return {
        familyId = familyId, familyName = cleanString(familyName), creatureId = creatureId,
        name = okName and cleanString(name) or nil, level = okLevel and ns.cleanNumber(level) or nil,
    }
end

-- The pet bank's abilities (rank-specific spell id; commands and stances carry none and are
-- skipped). Returns the list, or nil on a secret value.
local function readSpells()
    local spells = {}
    local okN, n = pcall(C_SpellBook.HasPetSpells)
    if not okN then return spells end
    if isSecret(n) then return nil end
    n = ns.cleanNumber(n) or 0
    for slot = 1, n do
        local ok, info = pcall(C_SpellBook.GetSpellBookItemInfo, slot, PET_BANK)
        if ok then
            if isSecret(info) then return nil end
            if type(info) == "table" then
                local spellId, actionId, name, subName, passive =
                    info.spellID, info.actionID, info.name, info.subName, info.isPassive
                if isSecret(spellId) or isSecret(actionId) or isSecret(name) or isSecret(subName)
                    or isSecret(passive) then
                    return nil
                end
                spellId = ns.cleanNumber(spellId)
                if spellId then
                    spells[#spells + 1] = {
                        ["spellId"] = spellId, ["actionId"] = ns.cleanNumber(actionId),
                        ["name"] = cleanString(name), ["subName"] = cleanString(subName),
                        ["passive"] = passive == true,
                    }
                end
            end
        end
    end
    return spells
end

-- The ten pet-bar slots; an empty slot is {}. Returns the bar, or nil on a secret value.
local function readBar()
    local bar = {}
    for i = 1, NUM_PET_ACTION_SLOTS do
        local ok, name, _, isToken, _, allowed, enabled, spellId = pcall(GetPetActionInfo, i)
        if ok and (isSecret(name) or isSecret(isToken) or isSecret(allowed) or isSecret(enabled)
                   or isSecret(spellId)) then
            return nil
        end
        if ok and name ~= nil then
            local slot = {
                ["name"] = cleanString(name), ["spellId"] = ns.cleanNumber(spellId),
                ["autoCastAllowed"] = allowed == true, ["autoCastEnabled"] = enabled == true,
            }
            if isToken then slot["isToken"] = true end
            bar[i] = slot
        else
            bar[i] = {}
        end
    end
    return bar
end

-- The pet sheet. Returns the stats table, hpMax, powerMax, or nil on a secret value. A failing
-- (non-secret) accessor names itself in stats.degraded and leaves its fields absent.
local function readStats(powerType)
    local degraded, secretFound = {}, false
    local function note(ok, name, ...)
        if not ok then degraded[#degraded + 1] = name; return false end
        for i = 1, select("#", ...) do
            if isSecret((select(i, ...))) then secretFound = true end
        end
        return true
    end
    local function single(name, fn, ...)
        local ok, v = pcall(fn, ...)
        if not note(ok, name, v) then return nil end
        return v
    end

    local okArmor, _, armor = pcall(UnitArmor, "pet")
    note(okArmor, "UnitArmor", armor)
    local okAp, apBase, apPos, apNeg = pcall(UnitAttackPower, "pet")
    note(okAp, "UnitAttackPower", apBase, apPos, apNeg)
    local okDmg, dmgMin, dmgMax = pcall(UnitDamage, "pet")
    note(okDmg, "UnitDamage", dmgMin, dmgMax)
    local dmgSpeed = single("UnitAttackSpeed", UnitAttackSpeed, "pet")
    local spellPower = single("GetPetSpellBonusDamage", GetPetSpellBonusDamage)
    local meleeHit = single("GetPetHitChanceModifier", GetPetHitChanceModifier)
    local spellHit = single("GetPetSpellHitChanceModifier", GetPetSpellHitChanceModifier)
    local meleeHaste = single("GetPetMeleeHaste", GetPetMeleeHaste)
    local spellHaste = single("UnitSpellHaste", UnitSpellHaste, "pet")
    local res = {}
    for _, school in ipairs(RESIST_SCHOOLS) do
        res[school] = single("UnitResistance(" .. school .. ")", UnitResistance, "pet", school)
    end
    local hpMax = single("UnitHealthMax", UnitHealthMax, "pet")
    local powerMax = single("UnitPowerMax", UnitPowerMax, "pet", powerType)

    if secretFound then return nil end
    local clean = ns.cleanNumber
    local stats = {
        ["armor"] = okArmor and clean(armor) or nil,
        ["apBase"] = okAp and clean(apBase) or nil, ["apPos"] = okAp and clean(apPos) or nil,
        ["apNeg"] = okAp and clean(apNeg) or nil,
        ["dmgMin"] = okDmg and clean(dmgMin) or nil, ["dmgMax"] = okDmg and clean(dmgMax) or nil,
        ["dmgSpeed"] = clean(dmgSpeed), ["spellPower"] = clean(spellPower),
        ["meleeHit"] = clean(meleeHit), ["spellHit"] = clean(spellHit),
        ["meleeHaste"] = clean(meleeHaste), ["spellHaste"] = clean(spellHaste),
        ["res"] = res, ["degraded"] = degraded,
    }
    return stats, clean(hpMax), clean(powerMax)
end

local function readPets()
    if not ns.playerIsWarlock() or not ns.captureOk("pets") then return end
    local okUi, hasUi = pcall(HasPetUI)
    if not okUi then return end
    if isSecret(hasUi) then secretPending = true; return end
    local c = ns.entry()
    if not hasUi then
        -- Dismissal: no pet is out; every record stays.
        local section = c["pets"]
        if type(section) == "table" then section["activeKey"] = nil end
        secretPending = false
        return
    end

    local ident, why = readIdentity()
    if not ident then
        if why == "secret" then secretPending = true end
        return
    end
    local okType, powerType = pcall(UnitPowerType, "pet")
    if isSecret(powerType) then secretPending = true; return end
    powerType = okType and ns.cleanNumber(powerType) or nil
    local spells = readSpells()
    if spells == nil then secretPending = true; return end
    local bar = readBar()
    if bar == nil then secretPending = true; return end
    local stats, hpMax, powerMax = readStats(powerType or 0)
    if stats == nil then secretPending = true; return end
    secretPending = false

    local now = time()
    local key = "family:" .. ident.familyId
    local section = c["pets"]
    if type(section) ~= "table" then section = { ["pets"] = {} }; c["pets"] = section end
    if type(section["pets"]) ~= "table" then section["pets"] = {} end
    local prior = section["pets"][key]
    local firstSeen = type(prior) == "table" and prior["firstSeen"] or now
    section["pets"][key] = {
        ["kind"] = "family", ["key"] = ident.familyId, ["familyName"] = ident.familyName,
        ["creatureId"] = ident.creatureId, ["name"] = ident.name, ["level"] = ident.level,
        ["hpMax"] = hpMax, ["powerMax"] = powerMax, ["powerType"] = powerType,
        ["firstSeen"] = firstSeen, ["lastSeen"] = now,
        ["spells"] = spells, ["bar"] = bar, ["stats"] = stats,
    }
    section["activeKey"] = key
end

local arm = ns.debounce(PET_DEBOUNCE_SEC, readPets)

ns.on("UNIT_PET", function(unit) if unit == "player" then arm() end end)
for _, event in ipairs({ "PET_BAR_UPDATE", "SPELLS_CHANGED", "PET_UI_UPDATE", "PET_STATS_UPDATE",
                         "LOCALPLAYER_PET_RENAMED" }) do
    ns.on(event, function() arm() end)
end
ns.on("PLAYER_REGEN_ENABLED", function() if secretPending then arm() end end)
