-- Ironledger_Capture pet capture: a Warlock's demons (ADR 0394) and a Hunter's pets (ADR 0397).
--
-- One latest-wins section, ["pets"]: a record per pet the character has had out. A demon is keyed
-- "family:<id>" (the second return of UnitCreatureFamily("pet"); a Warlock has at most one demon of
-- each family); a Hunter's pet is keyed "petNumber:<n>" (the server's id, from the slot 1
-- C_StableInfo.GetStablePetInfo PetInfo, since a Hunter can own two pets of one family).
-- `activeKey` names the pet out at the last read:
--
--   ["pets"] = { activeKey = "family:23"|"petNumber:4061363"|nil, stableSlots = n?, pets = { [key] = {
--       kind = "family"|"petNumber", key = 23, familyName, creatureId?, name, level, hpMax, powerMax,
--       powerType, firstSeen, lastSeen,
--       spells = { { spellId, actionId, name, subName, passive }, ... },
--       bar    = { [1..10] = {} | { name, isToken?, spellId?, autoCastAllowed, autoCastEnabled } },
--       stats  = { armor, apBase, apPos, apNeg, dmgMin, dmgMax, dmgSpeed, spellPower, meleeHit,
--                  spellHit, meleeHaste, spellHaste, res = { [2..6] = n }, degraded = { names } },
--       -- Hunter only:
--       stableSlot = 1..3,
--       hunter = { loyaltyName?, loyaltyLevel, happiness, damagePct, loyaltyRate, xp, xpNeeded,
--                  trainingTotal, trainingUsed, diet = { "<food type>", ... } },
--   } } }
--
-- Read for a Warlock (classID 9) or a Hunter (classID 3), on a DEBOUNCED settle after UNIT_PET (the
-- player's), PET_BAR_UPDATE, SPELLS_CHANGED, PET_UI_UPDATE, PET_STATS_UPDATE and
-- LOCALPLAYER_PET_RENAMED, and for a Hunter also UNIT_PET_EXPERIENCE, PET_STABLE_SHOW and
-- PET_STABLE_UPDATE. A pet is read only while HasPetUI() answers true; a Hunter's stable events and
-- every Hunter read also walk stable slots 1..NUM_PET_SLOTS_HUNTER (ADR 0397 D3), so a stabled pet
-- is a record built from its PetInfo alone (no bar, no stats; hunter = { loyaltyLevel, happiness,
-- xp, xpNeeded }). A read replaces the active pet's record whole and keeps its firstSeen.
-- Dismissal (no pet UI) clears activeKey and keeps every record. A secret value anywhere in the
-- read skips the whole read (ADR 0332) and re-arms it on PLAYER_REGEN_ENABLED. A pet with no
-- identity (no family id for a demon, no slot 1 PetInfo for a Hunter pet) writes no record. The pet
-- sheet's Crit line is the PLAYER's crit on the client, so no crit is stored; movement speed is a
-- moment, not a state, and is not stored either.

local _, ns = ...

local PET_DEBOUNCE_SEC = 0.5          -- the stats debounce interval (STAT_DEBOUNCE_SEC)
local PET_BANK = 1                    -- Enum.SpellBookSpellBank.Pet
local NUM_PET_ACTION_SLOTS = 10       -- PetActionBar.lua
local RESIST_SCHOOLS = { 2, 3, 4, 5, 6 }   -- fire, nature, frost, shadow, arcane

local secretPending = false           -- a read was skipped for a secret value; PLAYER_REGEN_ENABLED retries

local function isSecret(v) return ns.isSecret(v) end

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
        familyId = familyId, familyName = ns.cleanString(familyName), creatureId = creatureId,
        name = okName and ns.cleanString(name) or nil, level = okLevel and ns.cleanNumber(level) or nil,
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
                        ["name"] = ns.cleanString(name), ["subName"] = ns.cleanString(subName),
                        ["passive"] = passive == true,
                    }
                end
            end
        end
    end
    return spells
end

-- A client global that holds a non-empty string (a command slot's icon path or label), else nil.
local function globalString(key)
    if type(key) ~= "string" then return nil end
    local v = _G[key]
    if isSecret(v) or type(v) ~= "string" or v == "" then return nil end
    return v
end

-- The lower-cased basename of an icon path, extension stripped:
-- "Interface\\Icons\\Ability_GhoulFrenzy" -> "ability_ghoulfrenzy".
local function iconBasename(path)
    local base = path:match("[^\\/]*$") or path
    base = base:gsub("%.%w+$", ""):lower()
    if base == "" then return nil end
    return base
end

-- The ten pet-bar slots; an empty slot is {}. Returns the bar, or nil on a secret value.
local function readBar()
    local bar = {}
    for i = 1, NUM_PET_ACTION_SLOTS do
        local ok, name, texture, isToken, _, allowed, enabled, spellId = pcall(GetPetActionInfo, i)
        if ok and (isSecret(name) or isSecret(texture) or isSecret(isToken) or isSecret(allowed) or isSecret(enabled)
                   or isSecret(spellId)) then
            return nil
        end
        if ok and name ~= nil then
            local slot = {
                ["name"] = ns.cleanString(name), ["spellId"] = ns.cleanNumber(spellId),
                ["autoCastAllowed"] = allowed == true, ["autoCastEnabled"] = enabled == true,
            }
            if isToken then
                -- ADR 0394 ruling 8: `texture` and `name` are global NAMES on a command slot.
                slot["isToken"] = true
                local path = globalString(texture)
                slot["icon"] = path and iconBasename(path) or nil
                slot["label"] = globalString(name)
            else
                -- ... and the icon FileDataID on a spell slot (0 or negative means no icon).
                local fdid = ns.cleanNumber(texture)
                if fdid and fdid > 0 then slot["iconFileId"] = fdid end
            end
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

local DEFAULT_HUNTER_SLOTS = 3        -- Constants.PetConsts.NUM_PET_SLOTS_HUNTER on Forever

-- The PetInfo a stable slot answers, reduced to clean values. Returns the table, nil (the slot
-- does not answer: no table, or no petNumber above 0), or false + "secret".
local function readPetInfo(info)
    if isSecret(info) then return false, "secret" end
    if type(info) ~= "table" then return nil end
    local fields = { "petNumber", "creatureID", "name", "familyName", "level", "loyaltyLevel",
                     "happinessLevel", "experience", "experienceNeeded" }
    for _, f in ipairs(fields) do
        if isSecret(info[f]) then return false, "secret" end
    end
    local abilities = info.petAbilities
    if isSecret(abilities) then return false, "secret" end
    local spells = {}
    if type(abilities) == "table" then
        for _, id in ipairs(abilities) do
            if isSecret(id) then return false, "secret" end
            id = ns.cleanNumber(id)
            if id then spells[#spells + 1] = { ["spellId"] = id } end
        end
    end
    local number = ns.cleanNumber(info.petNumber)
    if not number or number <= 0 then return nil end
    return {
        petNumber = number, creatureId = ns.cleanNumber(info.creatureID), name = ns.cleanString(info.name),
        familyName = ns.cleanString(info.familyName), level = ns.cleanNumber(info.level),
        loyaltyLevel = ns.cleanNumber(info.loyaltyLevel), happiness = ns.cleanNumber(info.happinessLevel),
        xp = ns.cleanNumber(info.experience), xpNeeded = ns.cleanNumber(info.experienceNeeded),
        spells = spells,
    }
end

-- The stable walk (ADR 0397 D3): slots 1..NUM_PET_SLOTS_HUNTER by C_StableInfo.GetStablePetInfo, and
-- the slot count. Returns { slots = { [i] = petInfo }, numSlots = n|nil }, or nil + "secret".
-- A slot that does not answer is absent; a petNumber answered by two slots keeps the lower slot.
local function readStable()
    local slots, seen, numSlots = {}, {}, nil
    if type(C_StableInfo) == "table" and type(C_StableInfo.GetStablePetInfo) == "function" then
        local last = DEFAULT_HUNTER_SLOTS
        if type(Constants) == "table" and type(Constants.PetConsts) == "table" then
            last = ns.cleanNumber(Constants.PetConsts.NUM_PET_SLOTS_HUNTER) or last
        end
        for i = 1, last do
            local ok, raw = pcall(C_StableInfo.GetStablePetInfo, i)
            if ok then
                local info, why = readPetInfo(raw)
                if info == false then return nil, why end
                if info and not seen[info.petNumber] then
                    seen[info.petNumber] = true
                    slots[i] = info
                end
            end
        end
    end
    if type(C_StableInfo) == "table" and type(C_StableInfo.GetNumStableSlots) == "function" then
        local ok, n = pcall(C_StableInfo.GetNumStableSlots)
        if ok then
            if isSecret(n) then return nil, "secret" end
            numSlots = ns.cleanNumber(n)
        end
    end
    return { slots = slots, numSlots = numSlots }
end

-- One pcall'd accessor's returns as a packed table, or nil when it errored; false when a secret came back.
local function callAccessor(fn)
    if type(fn) ~= "function" then return nil end
    local function pack(...) return { ... }, select("#", ...) end
    local r, n = pack(pcall(fn))
    if not r[1] then return nil end
    for i = 2, n do
        if isSecret(r[i]) then return false end
        if type(r[i]) == "table" then
            for _, v in pairs(r[i]) do
                if isSecret(v) then return false end
            end
        end
    end
    return r
end

-- The pet that is out's `hunter` sub-table (ADR 0397 D1). Returns the table, nil when the facet's
-- accessors are absent (the pet is still written without it, R3), or false on a secret value.
local function readHunter(info)
    if not ns.captureOk("pets.hunter") then return nil end
    local xp = callAccessor(GetPetExperience)
    local loyalty = callAccessor(C_PetInfo.GetPetLoyalty)
    local happy = callAccessor(C_PetInfo.GetPetHappiness)
    local training = callAccessor(C_PetInfo.GetPetTrainingPoints)
    local food = callAccessor(C_PetInfo.GetPetFoodTypes)
    if xp == false or loyalty == false or happy == false or training == false or food == false then
        return false
    end
    local h = { ["loyaltyLevel"] = info.loyaltyLevel }
    if loyalty then h["loyaltyName"] = ns.cleanString(loyalty[2]) end
    if happy then
        h["happiness"] = ns.cleanNumber(happy[2]); h["damagePct"] = ns.cleanNumber(happy[3])
        h["loyaltyRate"] = ns.cleanNumber(happy[4])
    end
    if xp then h["xp"] = ns.cleanNumber(xp[2]); h["xpNeeded"] = ns.cleanNumber(xp[3]) end
    if training then
        h["trainingTotal"] = ns.cleanNumber(training[2]); h["trainingUsed"] = ns.cleanNumber(training[3])
    end
    if food and type(food[2]) == "table" then
        local diet = {}
        for _, v in ipairs(food[2]) do
            v = ns.cleanString(v)
            if v then diet[#diet + 1] = v end
        end
        h["diet"] = diet
    end
    return h
end

-- A stabled (or no-longer-out) pet from its PetInfo alone (ADR 0397 R4): updates the pet's record in
-- place, or creates it. Fields the walk does not carry (bar, stats, hunter extras) are left as they were.
local function applyStabled(pets, slot, info, now)
    local key = "petNumber:" .. info.petNumber
    local rec = pets[key]
    if type(rec) ~= "table" then
        rec = { ["kind"] = "petNumber", ["key"] = info.petNumber, ["firstSeen"] = now }
        pets[key] = rec
    end
    rec["familyName"], rec["creatureId"], rec["name"], rec["level"] =
        info.familyName, info.creatureId, info.name, info.level
    rec["stableSlot"], rec["lastSeen"], rec["spells"] = slot, now, info.spells
    local h = type(rec["hunter"]) == "table" and rec["hunter"] or {}
    h["loyaltyLevel"], h["happiness"], h["xp"], h["xpNeeded"] =
        info.loyaltyLevel, info.happiness, info.xp, info.xpNeeded
    rec["hunter"] = h
end

local function readPets()
    local hunter = ns.playerIsHunter()
    if not (hunter or ns.playerIsWarlock()) or not ns.captureOk("pets") then return end
    local okUi, hasUi = pcall(HasPetUI)
    if not okUi then return end
    if isSecret(hasUi) then secretPending = true; return end
    local c = ns.entry()

    local stable = nil
    if hunter then
        local why
        stable, why = readStable()
        if not stable then
            if why == "secret" then secretPending = true end
            return
        end
    end

    -- Everything below is gathered before anything is written, so a secret skips the whole read.
    local active = nil
    if hasUi then
        local ident, why
        local info = hunter and stable.slots[1] or nil
        if hunter then
            if info then
                ident = { familyName = info.familyName, creatureId = info.creatureId, name = info.name,
                          level = info.level }
            end
        else
            ident, why = readIdentity()
            if not ident then
                if why == "secret" then secretPending = true end
                return
            end
        end
        if ident then
            local okType, powerType = pcall(UnitPowerType, "pet")
            if isSecret(powerType) then secretPending = true; return end
            powerType = okType and ns.cleanNumber(powerType) or nil
            local spells = readSpells()
            if spells == nil then secretPending = true; return end
            local bar = readBar()
            if bar == nil then secretPending = true; return end
            local stats, hpMax, powerMax = readStats(powerType or 0)
            if stats == nil then secretPending = true; return end
            local h = nil
            if hunter then
                h = readHunter(info)
                if h == false then secretPending = true; return end
            end
            active = { ident = ident, powerType = powerType, spells = spells, bar = bar, stats = stats,
                       hpMax = hpMax, powerMax = powerMax, hunter = h, info = info }
        end
    end
    secretPending = false

    local now = time()
    local section = c["pets"]
    if not hasUi and type(section) == "table" then
        -- Dismissal: no pet is out; every record stays.
        section["activeKey"] = nil
    end
    local anyStabled = false
    if hunter then
        for _, info in pairs(stable.slots) do
            if info then anyStabled = true; break end
        end
    end
    if not active and not anyStabled and type(section) ~= "table" then return end
    if type(section) ~= "table" then section = { ["pets"] = {} }; c["pets"] = section end
    if type(section["pets"]) ~= "table" then section["pets"] = {} end
    local pets = section["pets"]

    if hunter then
        for slot, info in pairs(stable.slots) do
            if not (active and slot == 1) then applyStabled(pets, slot, info, now) end
        end
        if stable.numSlots then section["stableSlots"] = stable.numSlots end
    end
    if not active then return end

    local ident = active.ident
    local key, kind, keyValue
    if hunter then
        kind, keyValue = "petNumber", active.info.petNumber
        key = "petNumber:" .. keyValue
    else
        kind, keyValue = "family", ident.familyId
        key = "family:" .. keyValue
    end
    local prior = pets[key]
    local firstSeen = type(prior) == "table" and prior["firstSeen"] or now
    pets[key] = {
        ["kind"] = kind, ["key"] = keyValue, ["familyName"] = ident.familyName,
        ["creatureId"] = ident.creatureId, ["name"] = ident.name, ["level"] = ident.level,
        ["hpMax"] = active.hpMax, ["powerMax"] = active.powerMax, ["powerType"] = active.powerType,
        ["firstSeen"] = firstSeen, ["lastSeen"] = now,
        ["spells"] = active.spells, ["bar"] = active.bar, ["stats"] = active.stats,
        ["stableSlot"] = hunter and 1 or nil, ["hunter"] = active.hunter,
    }
    section["activeKey"] = key
end

local arm = ns.debounce(PET_DEBOUNCE_SEC, readPets)

ns.on("UNIT_PET", function(unit) if unit == "player" then arm() end end)
-- ADR 0397 R6: the Hunter-only triggers arm the same read. UNIT_PET_EXPERIENCE is armed whatever its
-- unit, as the client's own pet XP bar does; none of them arms anything for another class.
for _, event in ipairs({ "UNIT_PET_EXPERIENCE", "PET_STABLE_SHOW", "PET_STABLE_UPDATE" }) do
    ns.on(event, function() if ns.playerIsHunter() then arm() end end)
end
for _, event in ipairs({ "PET_BAR_UPDATE", "SPELLS_CHANGED", "PET_UI_UPDATE", "PET_STATS_UPDATE",
                         "LOCALPLAYER_PET_RENAMED" }) do
    ns.on(event, function() arm() end)
end
ns.on("PLAYER_REGEN_ENABLED", function() if secretPending then arm() end end)
