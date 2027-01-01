-- Ironledger_Professions (this repository's ADR 0010, amending Ironledger ADRs 0639 and 0688): a
-- window that follows a fixed profession route from 1 to 300, the one `Routes.lua` carries. It
-- shows progress along the route from the client's own skill, each remaining step's expected
-- crafts, colour ranges and how its recipe is learned, and a shopping list of the remaining
-- steps' reagents, grouped by the milestones 150 and 225, netted against every character's bags
-- and bank.
--
-- It stands alone (D6): no other Ironledger addon is read, nothing is priced, and nothing is
-- written into the addon by an ingest. The skill and the bag and bank counts are read only through
-- LibCharacterState-1.0; the bags and bank of every character are cached in this addon's own
-- account-wide SavedVariables (D4). It buys nothing.
local Ironledger_Professions = {}
_G.Ironledger_Professions = Ironledger_Professions

local CharacterState = LibStub("LibCharacterState-1.0")

local GREEN_HEX = "|cff00ff00"
local NO_ROUTES = "No routes in this copy of the addon."
local ROUTE_MAX = 300                     -- D3.2: the skill is shown against 300
local MILESTONES = { 150, 225 }           -- ADR 0014: the ranks a profession's trainers raise it past
local ALTERNATIVES_SHOWN = 5              -- D1.2 (Ironledger ADR 0602's number)
local CHAT_PREFIX = "Ironledger Professions: "
-- Colour of each skill-up range (the dashboard's range colours).
local RANGE_HEX = { orange = "|cffff8040", yellow = "|cffffff00", green = "|cff40bf40",
                    grey = "|cff808080" }

-- ── exact arithmetic, as much as the expected crafts need ─────────────────────────────────
-- Magnitudes are arrays of base-1e7 limbs, least significant first, no leading zero limb (zero is
-- the empty array). A limb product stays under 1e14 and a carry adds less than 1e7, so every
-- intermediate is an exact double.
local BASE = 10000000

local function mTrim(a)
    local n = #a
    while n > 0 and a[n] == 0 do a[n] = nil; n = n - 1 end
    return a
end
local function mToNumber(a)
    local n = 0
    for i = #a, 1, -1 do n = n * BASE + a[i] end
    return n
end
local function mCmp(a, b)
    if #a ~= #b then return #a < #b and -1 or 1 end
    for i = #a, 1, -1 do
        if a[i] ~= b[i] then return a[i] < b[i] and -1 or 1 end
    end
    return 0
end
local function mAdd(a, b)
    local out, carry = {}, 0
    for i = 1, math.max(#a, #b) do
        local cur = (a[i] or 0) + (b[i] or 0) + carry
        if cur >= BASE then out[i] = cur - BASE; carry = 1 else out[i] = cur; carry = 0 end
    end
    if carry > 0 then out[#out + 1] = carry end
    return out
end
local function mSub(a, b)          -- a >= b
    local out, borrow = {}, 0
    for i = 1, #a do
        local cur = a[i] - (b[i] or 0) - borrow
        if cur < 0 then out[i] = cur + BASE; borrow = 1 else out[i] = cur; borrow = 0 end
    end
    return mTrim(out)
end
local function mMulSmall(a, m)     -- m a non-negative integer up to 1e8
    if m == 0 or #a == 0 then return {} end
    local out, carry = {}, 0
    for i = 1, #a do
        local cur = a[i] * m + carry
        local r = cur % BASE
        out[i] = r
        carry = (cur - r) / BASE
    end
    while carry > 0 do
        local r = carry % BASE
        out[#out + 1] = r
        carry = (carry - r) / BASE
    end
    return out
end
local function mDivSmall(a, m)     -- m a positive integer up to 1e7
    local out, rem = {}, 0
    for i = #a, 1, -1 do
        local cur = rem * BASE + a[i]
        local q = (cur - cur % m) / m
        out[i] = q
        rem = cur - q * m
    end
    return mTrim(out), rem
end
-- Quotient and remainder of a / b (b non-zero), digit by digit with a binary search per digit.
local function mDivMod(a, b)
    if mCmp(a, b) < 0 then return {}, a end
    if #b == 1 then
        local q, r = mDivSmall(a, b[1])
        return q, r > 0 and { r } or {}
    end
    local q, rem = {}, {}
    for i = #a, 1, -1 do
        table.insert(rem, 1, a[i])
        mTrim(rem)
        local lo, hi = 0, 0
        if mCmp(rem, b) >= 0 then hi = BASE - 1 end
        while lo < hi do
            local mid = math.floor((lo + hi + 1) / 2)
            if mCmp(mMulSmall(b, mid), rem) <= 0 then lo = mid else hi = mid - 1 end
        end
        q[i] = lo
        if lo > 0 then rem = mSub(rem, mMulSmall(b, lo)) end
    end
    return mTrim(q), rem
end

local function gcdNumber(a, b)
    while b ~= 0 do a, b = b, a % b end
    return a
end

local function idivFloor(a, b)
    return (a - a % b) / b
end

-- ── skill-up arithmetic (Ironledger ADRs 0492 D3, 0592 D2) ────────────────────────────────
-- `yellow` is the recipe's trivial low and `grey` its trivial high.
local function greenThreshold(yellow, grey) return idivFloor(yellow + grey, 2) end

-- recipe_colour: orange below yellow, yellow below the green threshold, green below grey, grey.
local function recipeColour(skill, yellow, grey)
    if skill < yellow then return "orange" end
    if skill >= grey then return "grey" end
    return skill < greenThreshold(yellow, grey) and "yellow" or "green"
end

-- skill_up_chance as a whole percentage rounded half up: 100 * (grey - s) / (grey - yellow).
local function chancePercent(s, yellow, grey)
    if s < yellow then return 100 end
    if s >= grey then return 0 end
    local d = grey - yellow
    return idivFloor(200 * (grey - s) + d, 2 * d)
end

local function colourRanges(start, finish, yellow, grey)
    local runs = {}
    for s = start, finish - 1 do
        local colour = recipeColour(s, yellow, grey)
        local last = runs[#runs]
        if last and last[1] == colour then last[3] = s else runs[#runs + 1] = { colour, s, s } end
    end
    local out, frm = {}, start
    for i, run in ipairs(runs) do
        local to = runs[i + 1] and runs[i + 1][2] or finish
        out[#out + 1] = { colour = run[1], ["from"] = frm, to = to,
                          chance_first = chancePercent(run[2], yellow, grey),
                          chance_last = chancePercent(run[3], yellow, grey) }
        frm = to + 1
    end
    return out
end

-- expected_crafts: the sum of 1 / skill_up_chance over max(from, skill) .. to - 1, rounded up
-- once, exact. A craft below `yellow` is 1; from `yellow` it is (grey - yellow) / (grey - s). nil
-- when a remaining point is at or past `grey`.
local crafts_cache = {}
local function expectedCrafts(from, to, skill, yellow, grey)
    local key = from .. ":" .. to .. ":" .. skill .. ":" .. yellow .. ":" .. grey
    local hit = crafts_cache[key]
    if hit ~= nil then return hit or nil end
    local whole, ks, seen = 0, {}, {}
    local result
    for s = math.max(from, skill), to - 1 do
        if s >= grey then
            result = false
            break
        end
        if s < yellow then
            whole = whole + 1
        else
            local k = grey - s
            if not seen[k] then seen[k] = true; ks[#ks + 1] = k end
        end
    end
    if result == nil then
        if #ks == 0 then
            result = whole
        else
            local lcm = { 1 }
            for _, k in ipairs(ks) do
                local _, rem = mDivSmall(lcm, k)
                lcm = mMulSmall(lcm, k / gcdNumber(rem, k))
            end
            local sum = {}
            for s = math.max(from, skill, yellow), to - 1 do
                sum = mAdd(sum, (mDivSmall(lcm, grey - s)))
            end
            sum = mMulSmall(sum, grey - yellow)
            local q, r = mDivMod(sum, lcm)
            result = whole + mToNumber(q) + (#r > 0 and 1 or 0)
        end
    end
    crafts_cache[key] = result
    return result or nil
end

-- ── the routes (D1, D2) ───────────────────────────────────────────────────────────────────
local function tableOf(v) return type(v) == "table" and v or {} end
local function isNum(v) return type(v) == "number" and v == v end
local function isWhole(v) return isNum(v) and v == math.floor(v) and v > -1e9 and v < 1e9 end

-- The routes Routes.lua defines, nil when it is absent or not the shape it is rendered in.
local function routesData()
    local r = rawget(_G, "Ironledger_ProfessionsRoutes")
    if type(r) ~= "table" or type(r.professions) ~= "table" then return nil end
    return r
end

-- One profession's route: its skill line and its well-formed steps (a step a spell over a
-- half-open range of skill, `from <= s < to`). nil when it has none.
local function routeOf(data, name)
    local p = data.professions[name]
    if type(name) ~= "string" or type(p) ~= "table" or type(p.steps) ~= "table" then return nil end
    local steps = {}
    for _, s in ipairs(p.steps) do
        if type(s) == "table" and isWhole(s.spell_id) and isWhole(s["from"]) and isWhole(s.to)
           and s.to > s["from"] then
            steps[#steps + 1] = s
        end
    end
    if #steps == 0 then return nil end
    return { skill_line_id = isWhole(p.skill_line_id) and p.skill_line_id or nil, steps = steps }
end

-- ── the live world, read through LibCharacterState and the client ─────────────────────────
-- D3.1: the skill from the client, by skill line id; nil when the character has none.
local function skillOf(skillLineId)
    if skillLineId == nil then return nil end
    local ok, rank = pcall(CharacterState.SkillRank, CharacterState, skillLineId)
    return ok and isNum(rank) and rank or nil
end

-- C_SpellBook.IsSpellKnown(spellID, spellBank): SpellBookDocumentation.lua:738, the bank an
-- Enum.SpellBookSpellBank (SpellBookConstantsDocumentation.lua:35, Player = 0). Read live at
-- every compute, never cached.
local function spellKnown(spellId)
    if not (C_SpellBook and C_SpellBook.IsSpellKnown) then return false end
    local bank = Enum and Enum.SpellBookSpellBank and Enum.SpellBookSpellBank.Player or 0
    return C_SpellBook.IsSpellKnown(spellId, bank) == true
end

-- `{ [itemID] = count }` of the given containers, empty when the client cannot say.
local function countIn(containersOf)
    local ok, items = pcall(function()
        return CharacterState:CountItems(containersOf(CharacterState))
    end)
    return ok and type(items) == "table" and items or nil
end
local function carriedNow() return countIn(CharacterState.CarriedContainers) end
local function bankNow() return countIn(CharacterState.BankContainers) end

-- The realm id the player's GUID embeds (Player-<realmId>-<serial>), nil without one.
local function realmId()
    local guid = UnitGUID and UnitGUID("player")
    local m = type(guid) == "string" and guid:match("^Player%-(%d+)%-") or nil
    return m and tonumber(m) or nil
end

-- The player's faction group, nil when the client cannot say.
local function playerFaction()
    return UnitFactionGroup and UnitFactionGroup("player") or nil
end

-- ── the cache of every character's bags and bank (D4) ─────────────────────────────────────
local function charsTable()
    if type(Ironledger_ProfessionsDB) ~= "table" then Ironledger_ProfessionsDB = {} end
    if type(Ironledger_ProfessionsDB.chars) ~= "table" then Ironledger_ProfessionsDB.chars = {} end
    return Ironledger_ProfessionsDB.chars
end

-- The logged-in character's entry, its name, realm id and faction refreshed; nil without a GUID.
local function myRecord()
    local guid = UnitGUID and UnitGUID("player")
    if type(guid) ~= "string" or guid == "" then return nil end
    local chars = charsTable()
    local rec = chars[guid]
    if type(rec) ~= "table" then rec = {}; chars[guid] = rec end
    rec.name = UnitName and UnitName("player") or rec.name
    rec.realm = realmId()
    rec.faction = playerFaction()
    return rec
end

-- D4.1: the bags, at login and on BAG_UPDATE_DELAYED.
local function cacheBags()
    local items = carriedNow()
    if not items then return end
    local rec = myRecord()
    if rec then rec.bags = items end
end

-- D4.2: the bank, only while it is open: a closed bank reads empty and must never overwrite
-- what was cached when it was last open.
local bankOpen = false
local function cacheBank()
    if not bankOpen then return end
    local items = bankNow()
    if not items then return end
    local rec = myRecord()
    if rec then rec.bank = items end
end

-- D4.3: what the characters of the logged-in character's realm and faction hold, per item:
-- { total, holders = { { name, qty } } }, the holders most first, then by name.
local function holdings()
    local realm, faction = realmId(), playerFaction()
    local byItem = {}
    if realm == nil then return byItem end
    for _, rec in pairs(tableOf(tableOf(rawget(_G, "Ironledger_ProfessionsDB")).chars)) do
        if type(rec) == "table" and rec.realm == realm and rec.faction == faction then
            local per = {}
            for _, section in ipairs({ tableOf(rec.bags), tableOf(rec.bank) }) do
                for id, n in pairs(section) do
                    if isNum(id) and isNum(n) and n > 0 then per[id] = (per[id] or 0) + n end
                end
            end
            for id, n in pairs(per) do
                local h = byItem[id]
                if not h then h = { total = 0, holders = {} }; byItem[id] = h end
                h.total = h.total + n
                h.holders[#h.holders + 1] = { name = tostring(rec.name or "?"), qty = n }
            end
        end
    end
    for _, h in pairs(byItem) do
        table.sort(h.holders, function(x, y)
            if x.qty ~= y.qty then return x.qty > y.qty end
            return x.name < y.name
        end)
    end
    return byItem
end

-- D4.3: `/professions forget <name>` removes that character of this realm and faction.
local function forget(name)
    local realm, faction = realmId(), playerFaction()
    local want = name:lower()
    local chars = charsTable()
    local gone = {}
    for guid, rec in pairs(chars) do
        if type(rec) == "table" and type(rec.name) == "string" and rec.name:lower() == want
           and rec.realm == realm and rec.faction == faction then
            gone[#gone + 1] = guid
        end
    end
    for _, guid in ipairs(gone) do chars[guid] = nil end
    return #gone > 0
end

-- ── the view: the route, progress and the shopping list (D3, D5) ──────────────────────────
function Ironledger_Professions.ComputeView(profession)
    local data = routesData()
    if not data then return nil end
    local route = routeOf(data, profession)
    if not route then return nil end
    local spells, items = tableOf(data.spells), tableOf(data.items)
    local function itemName(id)
        local it = items[id]
        return type(it) == "table" and type(it.name) == "string" and it.name or ("Item " .. id)
    end
    local function itemQuality(id)
        local it = items[id]
        return type(it) == "table" and isNum(it.quality) and it.quality or nil
    end
    local function spellName(id)
        local sp = spells[id]
        return type(sp) == "table" and type(sp.name) == "string" and sp.name or ("Spell " .. id)
    end

    local rank = skillOf(route.skill_line_id)
    local skill = rank or 0
    local held = holdings()
    local bags = carriedNow() or {}

    -- ADR 0011 D2: a recipe's colour at the current skill. Red below its minimum skill when that
    -- is known, else the client's difficulty by its trivial levels, grey when they are unknown.
    local function colourAt(sp)
        if isWhole(sp.min_skill) and skill < sp.min_skill then return "red" end
        local yellow, grey = sp.trivial_low, sp.trivial_high
        if not (isWhole(yellow) and isWhole(grey) and grey >= yellow) then return "grey" end
        return recipeColour(skill, yellow, grey)
    end

    -- One recipe over the skill range `frm..to`, as a step or an alternative shows it: its name,
    -- product, colour, whether it is known, its colour ranges and expected crafts from the skill
    -- on, how it is learned, and its reagents with their totals and the account's holdings.
    local function recipe(spellId, frm, to, done)
        local sp = tableOf(spells[spellId])
        local yellow, grey = sp.trivial_low, sp.trivial_high
        local measured = isWhole(yellow) and isWhole(grey) and grey >= yellow
        local crafts, ranges = nil, {}
        if not done and measured then
            crafts = expectedCrafts(frm, to, skill, yellow, grey)
            ranges = colourRanges(math.max(frm, skill), to, yellow, grey)
        end
        local trainer
        if type(sp.trainer) == "table" then
            trainer = { skill = isNum(sp.trainer.skill) and sp.trainer.skill or nil,
                        cost = isNum(sp.trainer.cost) and sp.trainer.cost or nil }
        end
        local teachers = {}
        for _, id in ipairs(tableOf(sp.teachers)) do
            if isWhole(id) then
                teachers[#teachers + 1] = { item_id = id, name = itemName(id), quality = itemQuality(id) }
            end
        end
        local reagents = {}
        for _, r in ipairs(tableOf(sp.reagents)) do
            if type(r) == "table" and isWhole(r.item_id) and isWhole(r.qty) and r.qty > 0 then
                local h = held[r.item_id]
                reagents[#reagents + 1] = { item_id = r.item_id, name = itemName(r.item_id),
                                            quality = itemQuality(r.item_id), per_craft = r.qty,
                                            total = crafts and r.qty * crafts or nil,
                                            have = h and h.total or 0 }
            end
        end
        local product = isWhole(sp.product_id) and sp.product_id or nil
        return {
            spell_id = spellId, name = spellName(spellId), product_id = product,
            quality = product and itemQuality(product) or nil,
            colour = (not done) and colourAt(sp) or nil,
            known = (not done) and spellKnown(spellId) or false,
            expected_crafts = crafts, colour_ranges = ranges,
            trainer = trainer, teachers = teachers, reagents = reagents,
        }
    end

    -- ADR 0014 D2: the shopping list's groups, one to each milestone the skill has not reached and
    -- one to the route's end; each its items' needs, in route order of first need.
    local routeEnd = route.steps[#route.steps].to
    local groups = {}
    for _, m in ipairs(MILESTONES) do
        if skill < m and m < routeEnd then groups[#groups + 1] = { to = m, order = {}, need = {} } end
    end
    groups[#groups + 1] = { to = routeEnd, order = {}, need = {} }

    -- Adds a remaining step's reagents to the groups its skills fall in. A step that crosses a
    -- milestone is divided there, the later group taking the rest of its crafts, so that the
    -- groups add up to the step's own number.
    local function addToGroups(st, sp)
        if st.expected_crafts == nil then return end
        local counted = 0
        for _, g in ipairs(groups) do
            local crafts = 0
            if g.to >= st.to then
                crafts = st.expected_crafts - counted
            elseif g.to > st["from"] then
                crafts = expectedCrafts(st["from"], g.to, skill, sp.trivial_low, sp.trivial_high) - counted
            end
            counted = counted + crafts
            if crafts > 0 then
                for _, r in ipairs(st.reagents) do
                    if g.need[r.item_id] == nil then
                        g.order[#g.order + 1] = r.item_id
                        g.need[r.item_id] = 0
                    end
                    g.need[r.item_id] = g.need[r.item_id] + r.per_craft * crafts
                end
            end
        end
    end

    local steps, current = {}, nil
    for i, s in ipairs(route.steps) do
        local done = skill >= s.to
        local isCurrent = false
        if not done and current == nil then current = i; isCurrent = true end
        local st = recipe(s.spell_id, s["from"], s.to, done)
        st.index, st["from"], st.to = i, s["from"], s.to
        st.done, st.current = done, isCurrent
        -- D1.2, ADR 0011 D4.5: the alternatives in preference order, each as a recipe over the
        -- step's range
        local alternatives, seen = {}, { [s.spell_id] = true }
        for _, id in ipairs(tableOf(s.alternatives)) do
            if #alternatives >= ALTERNATIVES_SHOWN then break end
            if isWhole(id) and not seen[id] then
                seen[id] = true
                alternatives[#alternatives + 1] = recipe(id, s["from"], s.to, done)
            end
        end
        st.alternatives = alternatives
        -- D5.1: the remaining steps' reagents times their crafts, in route order (the step's own
        -- recipe only, ADR 0011 D4.5)
        addToGroups(st, tableOf(spells[s.spell_id]))
        -- D4.4: can craft now, for the current step, from the logged-in character's bags alone
        local craftable
        if isCurrent and #st.reagents > 0 then
            for _, r in ipairs(st.reagents) do
                local n = idivFloor(bags[r.item_id] or 0, r.per_craft)
                if craftable == nil or n < craftable then craftable = n end
            end
        end
        st.craftable_now = craftable
        steps[i] = st
    end

    -- ADR 0014 D2.3: what the account holds counts once, toward the earliest group that needs it.
    -- A line's `have` is what the groups above it leave, `counted` what they already count.
    local shopping, counted = {}, {}
    for _, g in ipairs(groups) do
        local lines = {}
        for _, id in ipairs(g.order) do
            local h, need = held[id], g.need[id]
            local before = counted[id] or 0
            local have = (h and h.total or 0) - before
            local get = math.max(0, need - have)
            counted[id] = before + math.min(need, have)
            lines[#lines + 1] = { item_id = id, name = itemName(id), quality = itemQuality(id),
                                  need = need, have = have, get = get, done = get == 0,
                                  holders = h and h.holders or {}, counted = before }
        end
        if #lines > 0 then shopping[#shopping + 1] = { to = g.to, lines = lines } end
    end

    -- ADR 0014 D1: each milestone's marker stands before the first step that starts at or past it;
    -- a route that starts past it has none.
    local milestones = {}
    for _, m in ipairs(MILESTONES) do
        for i, s in ipairs(route.steps) do
            if s["from"] >= m then
                if i > 1 then
                    milestones[#milestones + 1] = { skill = m, before = i, reached = skill >= m }
                end
                break
            end
        end
    end

    return { profession = profession, skill = rank, trained = rank ~= nil,
             route_max = ROUTE_MAX, route_end = routeEnd, milestones = milestones,
             complete = current == nil, current = current, steps = steps, shopping = shopping }
end

-- ── the picker's list and the window's selection ──────────────────────────────────────────
-- Every profession with a route, alphabetical, each with its live skill.
function Ironledger_Professions.Professions()
    local out = {}
    local data = routesData()
    if not data then return out end
    local names = {}
    for name in pairs(data.professions) do
        if routeOf(data, name) then names[#names + 1] = name end
    end
    table.sort(names)
    for _, name in ipairs(names) do
        local skill = skillOf(routeOf(data, name).skill_line_id)
        -- ADR 0011 D1: the picker reads the rank, or that the profession is not trained
        out[#out + 1] = { name = name, skill = skill,
                          label = skill ~= nil and (name .. " (" .. skill .. ")")
                              or (name .. " (not trained)") }
    end
    return out
end

-- The profession last viewed on this character is kept under its GUID (identity by id).
local function rememberedFor(guid)
    local db = type(Ironledger_ProfessionsDB) == "table" and Ironledger_ProfessionsDB or nil
    local chars = db and type(db.chars) == "table" and db.chars or nil
    local mine = chars and guid and chars[guid] or nil
    return type(mine) == "table" and mine.profession or nil
end

local function remember(profession)
    local guid = UnitGUID("player")
    if not guid then return end
    local chars = charsTable()
    local mine = chars[guid]
    if type(mine) ~= "table" then mine = {}; chars[guid] = mine end
    mine.profession = profession
end

-- The remembered profession if still offered, else the highest-skill trained one (ties
-- alphabetical), else the first offered.
local function initialSelection()
    local offered = Ironledger_Professions.Professions()
    if #offered == 0 then return nil end
    local want = rememberedFor(UnitGUID("player"))
    for _, p in ipairs(offered) do
        if p.name == want then return p.name end
    end
    local best
    for _, p in ipairs(offered) do
        if p.skill ~= nil and (best == nil or p.skill > best.skill) then best = p end
    end
    return (best or offered[1]).name
end

-- ── the window (PortraitFrameTemplate, the client's Professions window; Ironledger ADR 0688) ─
local WIDTH, HEIGHT, LINE = 800, 600, 14
local LIST_W, ROW_H = 274, 20      -- the client's recipe list: 274 wide, rows 20 high
local LIST_CONTENT_W = LIST_W - 28 -- its scroll child: the list less its scroll bar
local DETAILS_W, SLOT_W = 480, 230 -- the details' text width, a reagent slot's width
local DETAILS_H = 300              -- ADR 0011 D4.6: the details pane's height
local NAME_X = 102                 -- the name and marks, right of the two icons
local ALT_W, ALT_H = 238, 20       -- ADR 0011 D4.5: an alternative's cell, two to a row
local SHOP_W = 480                 -- the shopping pane's scroll child
local ANCHORS = { TOPLEFT = true, TOP = true, TOPRIGHT = true, LEFT = true, CENTER = true,
                  RIGHT = true, BOTTOMLEFT = true, BOTTOM = true, BOTTOMRIGHT = true }

local frame, picker, bar, barText
local selected = nil     -- the profession shown
local selectedKey = nil  -- the selected step, by its index in the route (session state)
local lastView = nil     -- the view the window last computed, re-drawn by a click
local ui = {}            -- the panes: list, details, shopping and their pools

local function newPool(parent)
    return { parent = parent, text = {}, nText = 0, hover = {}, nHover = 0 }
end

-- A pooled FontString on the pool's parent: placed at (x, -y), the font object set every time
-- (a pooled string must not keep the last use's). Returns it and its height.
local function put(pool, font, x, y, width, str, justify)
    pool.nText = pool.nText + 1
    local fs = pool.text[pool.nText]
    if not fs then
        fs = pool.parent:CreateFontString(nil, "OVERLAY")
        pool.text[pool.nText] = fs
    end
    fs:SetFontObject(font)
    fs:ClearAllPoints()
    fs:SetPoint("TOPLEFT", pool.parent, "TOPLEFT", x, -y)
    fs:SetWidth(width)
    fs:SetJustifyH(justify or "LEFT")
    fs:SetText(str)
    fs:Show()
    local h = fs:GetStringHeight()
    if type(h) ~= "number" or h < LINE then h = LINE end
    return fs, h
end

-- A pooled hoverable text: a button over its label, its tooltip the `tip` lines (the first as the
-- title), or what the function `tip(GameTooltip)` puts there (ADR 0011: the client's own spell or
-- item tooltip). With no tip it says nothing on hover.
local function putHover(pool, font, x, y, width, str, tip, justify)
    pool.nHover = pool.nHover + 1
    local b = pool.hover[pool.nHover]
    if not b then
        b = CreateFrame("Button", nil, pool.parent)
        b.label = b:CreateFontString(nil, "OVERLAY")
        b.label:SetAllPoints(b)
        b:SetScript("OnEnter", function(self)
            local lines = self.tip
            if type(lines) == "function" then
                GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
                lines(GameTooltip)
                GameTooltip:Show()
                return
            end
            if type(lines) ~= "table" or #lines == 0 then return end
            GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
            GameTooltip:SetText(lines[1])
            for i = 2, #lines do GameTooltip:AddLine(lines[i]) end
            GameTooltip:Show()
        end)
        b:SetScript("OnLeave", function() GameTooltip:Hide() end)
        pool.hover[pool.nHover] = b
    end
    b:ClearAllPoints()
    b:SetPoint("TOPLEFT", pool.parent, "TOPLEFT", x, -y)
    b.tip = tip
    b.label:SetFontObject(font)
    b.label:SetJustifyH(justify or "LEFT")
    b.label:SetText(str)
    -- no width: the button is as wide as its text (a colour range, a mark)
    b:SetSize(width or b.label:GetStringWidth(), LINE)
    b.label:Show()
    b:Show()
    return b
end

local function clearPool(pool)
    for i = 1, #pool.text do
        pool.text[i]:SetText("")
        pool.text[i]:Hide()
    end
    for i = 1, #pool.hover do
        local b = pool.hover[i]
        b.tip = nil
        b.label:SetText("")
        b.label:Hide()
        b:Hide()
    end
    pool.nText, pool.nHover = 0, 0
end

-- A scroll frame the client's way, its bar `barX` from the scroll frame's right edge: positive in
-- a margin the caller leaves right of it, negative inside it where its scroll child is narrower than
-- the frame. Either way the bar never covers the scrolled text.
local function scrollIn(parent, tpl, barX)
    local s = CreateFrame("ScrollFrame", nil, parent, tpl)
    local scrollBar = s.ScrollBar
    if type(scrollBar) == "table" and scrollBar.ClearAllPoints then
        scrollBar:ClearAllPoints()
        scrollBar:SetPoint("TOPLEFT", s, "TOPRIGHT", barX, -16)
        scrollBar:SetPoint("BOTTOMLEFT", s, "BOTTOMRIGHT", barX, 16)
    end
    return s
end

-- ADR 0011: the client's own tooltips and icons for a recipe (its spell) and an item.
local function spellTip(id) return function(tt) tt:SetSpellByID(id) end end
local function itemTip(id) return function(tt) tt:SetItemByID(id) end end
local function spellIcon(id)
    local info = id ~= nil and C_Spell and C_Spell.GetSpellInfo and C_Spell.GetSpellInfo(id) or nil
    return type(info) == "table" and info.iconID or nil
end
local function itemIcon(id)
    return id ~= nil and C_Item and C_Item.GetItemIconByID and C_Item.GetItemIconByID(id) or nil
end

-- An icon that shows a tooltip on hover: a button holding its texture.
local function makeIcon(parent, size)
    local b = CreateFrame("Button", nil, parent)
    b:SetSize(size, size)
    b.tex = b:CreateTexture(nil, "ARTWORK")
    b.tex:SetAllPoints(b)
    b:SetScript("OnEnter", function(self)
        if not self.tipFn then return end
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        self.tipFn(GameTooltip)
        GameTooltip:Show()
    end)
    b:SetScript("OnLeave", function() GameTooltip:Hide() end)
    b:Hide()
    return b
end

-- Shows `b` at (x, -y) of `parent` with `texture` and its tooltip; hides it when the client
-- answered no texture (ADR 0011 D4.1).
local function placeIcon(b, parent, x, y, texture, tipFn)
    b:ClearAllPoints()
    b:SetPoint("TOPLEFT", parent, "TOPLEFT", x, -y)
    if texture == nil then
        b.tipFn = nil
        b:Hide()
        return
    end
    b.tex:SetTexture(texture)
    b.tex:Show()
    b.tipFn = tipFn
    b:Show()
end

-- ADR 0011 D2: the client's colour object of a recipe colour.
local DIFFICULTY = { orange = "DIFFICULT_DIFFICULTY_COLOR", yellow = "FAIR_DIFFICULTY_COLOR",
                     green = "EASY_DIFFICULTY_COLOR", grey = "TRIVIAL_DIFFICULTY_COLOR",
                     red = "RED_FONT_COLOR" }
local SKILL_ICON = { orange = "Professions-Icon-Skill-High", yellow = "Professions-Icon-Skill-Medium",
                     green = "Professions-Icon-Skill-Low" }
local STAR = "Interface\\TargetingFrame\\UI-RaidTargetingIcon_1"   -- ADR 0011 D3.2
local function difficultyHex(colour)
    local c = rawget(_G, DIFFICULTY[colour] or DIFFICULTY.grey)
    if not c then return "|cffffffff" end
    local r, g, b = c:GetRGB()
    return string.format("|cff%02x%02x%02x", math.floor(r * 255 + 0.5), math.floor(g * 255 + 0.5),
                         math.floor(b * 255 + 0.5))
end

local function createFrame()
    local ok, f = pcall(CreateFrame, "Frame", "Ironledger_ProfessionsFrame", UIParent,
                        "PortraitFrameTemplate")
    if not ok or not f then f = CreateFrame("Frame", "Ironledger_ProfessionsFrame", UIParent) end
    f:SetSize(WIDTH, HEIGHT)
    f:SetFrameStrata("DIALOG")
    -- #28: drawn above any other window when shown or clicked, children included (toplevel:
    -- the client raises it on a click; Raise on show, as Blizzard's own frames do, e.g.
    -- CinematicsMenu.lua:87). Two DIALOG windows at one level otherwise draw interleaved.
    f:SetToplevel(true)
    f:SetMovable(true)
    f:EnableMouse(true)
    -- #123: the wheel stays in the window. A frame takes it apart from the clicks; one that does not
    -- lets it run what the player bound to it. The lists take it first. Blizzard's menus do the
    -- same (<OnMouseWheel function="nop"/>, Blizzard_Menu/Menu.xml:17).
    f:EnableMouseWheel(true)
    f:SetScript("OnMouseWheel", function() end)
    f:RegisterForDrag("LeftButton")
    f:SetClampedToScreen(true)
    f:SetScript("OnDragStart", function(self) self:StartMoving() end)
    f:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, relPoint, x, y = self:GetPoint(1)
        if type(point) == "string" and type(relPoint) == "string"
           and type(x) == "number" and type(y) == "number" then
            if type(Ironledger_ProfessionsDB) ~= "table" then Ironledger_ProfessionsDB = {} end
            Ironledger_ProfessionsDB.point = { point = point, relPoint = relPoint, x = x, y = y }
        end
    end)
    if type(f.SetTitle) == "function" then
        f:SetTitle("Ironledger Professions")
    else
        local title = f.TitleContainer and f.TitleContainer.TitleText or rawget(f, "TitleText")
        if not title then
            title = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
            title:SetPoint("TOP", f, "TOP", 0, -6)
        end
        title:SetText("Ironledger Professions")
    end

    picker = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
    picker:SetSize(170, 22)
    picker:SetPoint("TOPLEFT", f, "TOPLEFT", 60, -30)
    picker:SetScript("OnClick", function(self)
        -- MenuUtil.CreateContextMenu(owner, generator): Blizzard_Menu/MenuUtil.lua:151; each row is
        -- rootDescription:CreateButton(text, callback).
        MenuUtil.CreateContextMenu(self, function(_, rootDescription)
            for _, p in ipairs(Ironledger_Professions.Professions()) do
                rootDescription:CreateButton(p.label, function() Ironledger_Professions.Select(p.name) end)
            end
        end)
    end)
    f.Picker = picker

    -- ADR 0011 D1: no head line under the picker; the picker reads the rank itself

    -- the skill bar where the client draws its rank bar: a StatusBar filled to the skill of 300
    bar = CreateFrame("StatusBar", nil, f)
    bar:SetSize(300, 14)
    bar:SetPoint("TOPLEFT", f, "TOPLEFT", 280, -40)
    bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
    bar:SetStatusBarColor(0.0, 0.6, 0.0)
    local back = bar:CreateTexture(nil, "BACKGROUND")
    back:SetAllPoints(bar)
    back:SetColorTexture(0, 0, 0, 0.5)
    barText = bar:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    barText:SetPoint("CENTER", bar, "CENTER", 0, 0)

    -- the left pane: the route's steps as recipes, over the client's recipe-list atlas
    local list = CreateFrame("Frame", nil, f, "InsetFrameTemplate")
    list:SetPoint("TOPLEFT", f, "TOPLEFT", 5, -72)
    list:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", 5, 30)
    list:SetWidth(LIST_W)
    local listBg = list:CreateTexture(nil, "BACKGROUND", nil, 1)
    listBg:SetAtlas("Professions-background-summarylist")
    listBg:SetAllPoints(list)
    local listScroll = scrollIn(list, "UIPanelScrollFrameTemplate", 4)
    listScroll:SetPoint("TOPLEFT", list, "TOPLEFT", 2, -4)
    listScroll:SetPoint("BOTTOMRIGHT", list, "BOTTOMRIGHT", -24, 4)
    list.Content = CreateFrame("Frame", nil, listScroll)
    list.Content:SetSize(LIST_CONTENT_W, 10)
    listScroll:SetScrollChild(list.Content)
    list.rows = {}
    list.markers = {}
    list.note = list.Content:CreateFontString(nil, "OVERLAY")
    list.note:SetFontObject(GameFontNormal)
    list.note:SetPoint("TOPLEFT", list.Content, "TOPLEFT", 4, -4)
    list.note:SetJustifyH("LEFT")
    f.List = list
    ui.list = list

    -- the right pane's top half: the selected step's details, over `common-insideframe`
    local details = CreateFrame("Frame", nil, f)
    details:SetPoint("TOPLEFT", f, "TOPLEFT", 283, -72)
    details:SetPoint("TOPRIGHT", f, "TOPRIGHT", -8, -72)
    details:SetHeight(DETAILS_H)
    local detailsBg = details:CreateTexture(nil, "BACKGROUND")
    detailsBg:SetAtlas("common-insideframe")
    detailsBg:SetAllPoints(details)
    -- ADR 0011 D4.1: the recipe's spell icon, then the product's item icon, each with its tooltip
    details.recipeButton = makeIcon(details, 40)
    details.recipeIcon = details.recipeButton.tex
    details.productButton = makeIcon(details, 40)
    details.icon = details.productButton.tex
    details.slots = {}
    details.alts = {}
    f.Details = details
    ui.details = details
    ui.detailsPool = newPool(details)

    -- the right pane's bottom half: the route's shopping list, scrolling
    local shopping = scrollIn(f, "UIPanelScrollFrameTemplate", -18)
    shopping:SetPoint("TOPLEFT", f, "TOPLEFT", 283, -(72 + DETAILS_H + 6))
    shopping:SetPoint("BOTTOMRIGHT", f, "BOTTOMRIGHT", -8, 30)
    shopping.Content = CreateFrame("Frame", nil, shopping)
    shopping.Content:SetSize(SHOP_W, 10)
    shopping:SetScrollChild(shopping.Content)
    f.Shopping = shopping
    ui.shopping = shopping
    ui.shoppingPool = newPool(shopping.Content)

    f:SetScript("OnShow", function(self) self:Raise(); Ironledger_Professions.OnShow() end)
    if type(UISpecialFrames) == "table" then
        UISpecialFrames[#UISpecialFrames + 1] = "Ironledger_ProfessionsFrame"
    end
    f:Hide()
    return f
end

-- The client's quality colour of an item number, white when unknown.
local function qualityHex(quality)
    local c = quality ~= nil and ITEM_QUALITY_COLORS and ITEM_QUALITY_COLORS[quality] or nil
    return c and c.hex or "|cffffffff"
end

-- A name is data (the routes, a character's name): its pipes are escaped so the client prints
-- it literally.
local function esc(s) return (tostring(s):gsub("|", "||")) end

local function coloured(text, quality)
    return qualityHex(quality) .. esc(text) .. "|r"
end


-- The trainer's fee in gold, silver and copper, ASCII (the client's fonts draw no coin glyph in
-- every place this is shown): 15000 reads "1g 50s", 150 reads "1s 50c".
local function fee(copper)
    local g = math.floor(copper / 10000)
    local s = math.floor(copper / 100) % 100
    local c = copper % 100
    local parts = {}
    if g > 0 then parts[#parts + 1] = g .. "g" end
    if s > 0 then parts[#parts + 1] = s .. "s" end
    if c > 0 then parts[#parts + 1] = c .. "c" end
    return table.concat(parts, " ")
end

-- D3.3: how a recipe not yet known is learned, one line each: its trainer (with the required
-- skill and the fee when recorded), the items that teach it, or that neither is recorded.
local function sourceLines(st)
    local lines = {}
    if st.trainer then
        local text = "Trainer"
        if st.trainer.skill ~= nil then text = text .. ", skill " .. st.trainer.skill end
        if st.trainer.cost ~= nil and st.trainer.cost > 0 then text = text .. ", " .. fee(st.trainer.cost) end
        lines[#lines + 1] = text
    end
    if #st.teachers > 0 then
        local names = {}
        for _, t in ipairs(st.teachers) do names[#names + 1] = coloured(t.name, t.quality) end
        lines[#lines + 1] = "Taught by " .. table.concat(names, " or ")
    end
    if #lines == 0 then lines[1] = "Source not recorded" end
    return lines
end

-- ADR 0011 D4.5: an alternative's details, on hover: its name, its colour ranges over the step's
-- range with their chances, Known or how it is learned, its crafts, its reagents as have/need.
local function alternativeTip(alt)
    local lines = { coloured(alt.name, alt.quality) }
    for _, r in ipairs(alt.colour_ranges) do
        local name = r.colour:sub(1, 1):upper() .. r.colour:sub(2)
        lines[#lines + 1] = string.format("%s%s %d-%d|r: %d%% to %d%% chance to skill up",
            RANGE_HEX[r.colour] or "|cffffffff", name, r["from"], r.to, r.chance_first,
            r.chance_last)
    end
    if alt.known then
        lines[#lines + 1] = GREEN_HEX .. "Known|r"
    else
        for _, line in ipairs(sourceLines(alt)) do lines[#lines + 1] = line end
    end
    lines[#lines + 1] = alt.expected_crafts ~= nil and ("Crafts: ~" .. alt.expected_crafts)
        or "Crafts: unknown"
    for _, r in ipairs(alt.reagents) do
        local count = r.total ~= nil and string.format("%d/%d", r.have, r.total) or ("x" .. r.per_craft)
        lines[#lines + 1] = count .. " " .. coloured(r.name, r.quality)
    end
    return lines
end

local function selectedStep(view)
    if not view then return nil end
    return view.steps[selectedKey or 0] or view.steps[view.current or 1]
end

-- ── the right pane's top half: the selected step's details (Ironledger ADR 0688 D4) ──────────
local function drawStep(st)
    local d = ui.details
    local pool = ui.detailsPool
    -- ADR 0011 D4.1: the recipe's icon, the product's icon, then the recipe's name in the
    -- product's quality colour
    placeIcon(d.recipeButton, d, 8, 8, spellIcon(st.spell_id), spellTip(st.spell_id))
    placeIcon(d.productButton, d, 54, 8, itemIcon(st.product_id),
              st.product_id ~= nil and itemTip(st.product_id) or nil)
    put(pool, GameFontHighlightMed2, NAME_X, 8, DETAILS_W - NAME_X, coloured(st.name, st.quality))
    -- the mark line: the colour ranges, each in its colour and as wide as its text, then Known,
    -- Current or Done
    local GAP = 8
    local x = NAME_X
    local y = 30
    local function mark(font, str, tip)
        local b = putHover(pool, font, x, y, nil, str, tip)
        x = x + b:GetWidth() + GAP
    end
    for _, r in ipairs(st.colour_ranges) do
        local name = r.colour:sub(1, 1):upper() .. r.colour:sub(2)
        mark(GameFontHighlight, (RANGE_HEX[r.colour] or "|cffffffff") .. r["from"] .. "-" .. r.to .. "|r",
             { string.format("%s: %d%% to %d%% chance to skill up", name, r.chance_first,
                             r.chance_last) })
    end
    if st.done then
        mark(GameFontDisable, "Done")
    else
        if st.current then mark(GameFontNormal, "Current step") end
        if st.known then mark(GameFontHighlight, GREEN_HEX .. "Known|r") end
    end
    y = 56
    if st.done then return end
    -- how the recipe is learned, muted, beside the icons
    if not st.known then
        y = 48
        for _, line in ipairs(sourceLines(st)) do
            put(pool, GameFontDisable, NAME_X, y, DETAILS_W - NAME_X, line)
            y = y + LINE + 2
        end
        y = math.max(y, 56)
    end
    -- ADR 0011 D4.3: the crafts and what can be crafted now share one line
    put(pool, GameFontHighlight, 8, y, 200,
        st.expected_crafts ~= nil and ("Crafts: ~" .. st.expected_crafts) or "Crafts: unknown")
    if st.craftable_now ~= nil then
        put(pool, GameFontHighlight, 246, y, 200, "Can craft " .. st.craftable_now .. " now")
    end
    y = y + LINE + 6
    if #st.reagents > 0 then
        put(pool, GameFontNormal, 8, y, 200, "Reagents")
        y = y + LINE + 4
        for i, r in ipairs(st.reagents) do
            local slot = d.slots[i]
            if not slot then
                slot = CreateFrame("Frame", nil, d)
                slot:SetSize(SLOT_W, 32)
                slot.icon = slot:CreateTexture(nil, "ARTWORK")
                slot.icon:SetSize(32, 32)
                slot.icon:SetPoint("TOPLEFT", slot, "TOPLEFT", 0, 0)
                slot.count = slot:CreateFontString(nil, "OVERLAY")
                slot.count:SetPoint("TOPLEFT", slot, "TOPLEFT", 38, -3)
                slot.count:SetWidth(60)
                slot.count:SetJustifyH("LEFT")
                slot.name = slot:CreateFontString(nil, "OVERLAY")
                slot.name:SetPoint("TOPLEFT", slot, "TOPLEFT", 100, -3)
                slot.name:SetWidth(SLOT_W - 100)
                slot.name:SetJustifyH("LEFT")
                d.slots[i] = slot
            end
            local col, row = (i - 1) % 2, math.floor((i - 1) / 2)
            slot:ClearAllPoints()
            slot:SetPoint("TOPLEFT", d, "TOPLEFT", col == 0 and 8 or 246, -(y + row * 34))
            local pic = C_Item and C_Item.GetItemIconByID and C_Item.GetItemIconByID(r.item_id) or nil
            slot.icon:SetTexture(pic)
            local held = r.have
            slot.count:SetFontObject(GameFontHighlightSmall)
            if r.total ~= nil then
                slot.count:SetText(string.format("%d/%d", held, r.total))
                if held < r.total then
                    slot.count:SetTextColor(RED_FONT_COLOR:GetRGB())
                else
                    slot.count:SetTextColor(1, 1, 1)
                end
            else
                slot.count:SetText("x" .. r.per_craft)
                slot.count:SetTextColor(1, 1, 1)
            end
            slot.name:SetFontObject(GameFontHighlightSmall)
            slot.name:SetText(coloured(r.name, r.quality))
            slot:Show()
        end
        y = y + math.ceil(#st.reagents / 2) * 34 + 2
    end
    -- ADR 0011 D4.5: the alternatives in preference order, two to a row, each its two icons and
    -- its name in its colour, starred when not learned, its details on hover
    if #st.alternatives > 0 then
        put(pool, GameFontNormal, 8, y, 200, "Alternatives")
        y = y + LINE + 4
        for i, alt in ipairs(st.alternatives) do
            local cell = d.alts[i]
            if not cell then
                cell = { recipe = makeIcon(d, 18), product = makeIcon(d, 18) }
                d.alts[i] = cell
            end
            local col, row = (i - 1) % 2, math.floor((i - 1) / 2)
            local cx, cy = 8 + col * ALT_W, y + row * ALT_H
            placeIcon(cell.recipe, d, cx, cy, spellIcon(alt.spell_id), spellTip(alt.spell_id))
            placeIcon(cell.product, d, cx + 20, cy, itemIcon(alt.product_id),
                      alt.product_id ~= nil and itemTip(alt.product_id) or nil)
            local label = difficultyHex(alt.colour) .. esc(alt.name) .. "|r"
            if not alt.known then label = label .. " |T" .. STAR .. ":12|t" end
            putHover(pool, GameFontHighlightSmall, cx + 42, cy + 3, ALT_W - 46, label,
                     alternativeTip(alt))
        end
    end
end

local function paintDetails(view)
    local d = ui.details
    clearPool(ui.detailsPool)
    d.recipeButton:Hide()
    d.productButton:Hide()
    for i = 1, #d.alts do
        d.alts[i].recipe:Hide()
        d.alts[i].product:Hide()
    end
    for i = 1, #d.slots do
        local s = d.slots[i]
        s.count:SetText("")
        s.name:SetText("")
        s:Hide()
    end
    if not view then
        put(ui.detailsPool, GameFontHighlight, 8, 8, DETAILS_W, NO_ROUTES)
        return
    end
    local st = selectedStep(view)
    if st then drawStep(st) end
end

-- ── the left pane: the route's steps as recipes (Ironledger ADR 0688 D2) ─────────────────────
local function makeRow(list)
    local row = CreateFrame("Button", nil, list.Content)
    row.icon = row:CreateTexture(nil, "ARTWORK")
    row.icon:SetSize(16, 16)
    row.icon:SetPoint("LEFT", row, "LEFT", 4, 0)
    row.selected = row:CreateTexture(nil, "BACKGROUND")
    row.selected:SetAtlas("Professions_Recipe_Active")
    row.selected:SetAllPoints(row)
    row.selected:Hide()
    row.hover = row:CreateTexture(nil, "BACKGROUND")
    row.hover:SetAtlas("Professions_Recipe_Hover")
    row.hover:SetAlpha(0.5)
    row.hover:SetAllPoints(row)
    row.hover:Hide()
    -- ADR 0011 D3: no arrow; a star, where the arrow was, marks a recipe not learned
    row.star = row:CreateTexture(nil, "OVERLAY")
    row.star:SetTexture(STAR)
    row.star:SetSize(12, 12)
    row.star:SetPoint("RIGHT", row, "RIGHT", -66, 0)
    row.star:Hide()
    row.range = row:CreateFontString(nil, "OVERLAY")
    row.range:SetFontObject(GameFontDisable)
    row.range:SetPoint("RIGHT", row, "RIGHT", -4, 0)
    row.range:SetWidth(60)
    row.range:SetJustifyH("RIGHT")
    row.range:SetWordWrap(false)
    row.label = row:CreateFontString(nil, "OVERLAY")
    row.label:SetPoint("LEFT", row, "LEFT", 24, 0)
    row.label:SetWidth(LIST_CONTENT_W - 24 - 80)
    row.label:SetJustifyH("LEFT")
    row.label:SetWordWrap(false)
    row:SetScript("OnClick", function(self) ui.choose(self.key) end)
    -- ADR 0011 D3.3: the hover highlight and the recipe's own spell tooltip
    row:SetScript("OnEnter", function(self)
        self.hover:Show()
        if self.spellId == nil then return end
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:SetSpellByID(self.spellId)
        GameTooltip:Show()
    end)
    row:SetScript("OnLeave", function(self)
        self.hover:Hide()
        GameTooltip:Hide()
    end)
    row:SetScript("OnHide", function(self) self.hover:Hide() end)
    return row
end

-- ADR 0014 D1: a milestone's marker, its skill between two rules; not a step, so it takes no click.
local function makeMarker(list)
    local marker = CreateFrame("Frame", nil, list.Content)
    marker.label = marker:CreateFontString(nil, "OVERLAY")
    marker.label:SetPoint("CENTER", marker, "CENTER", 0, 0)
    for _, side in ipairs({ "LEFT", "RIGHT" }) do
        local rule = marker:CreateTexture(nil, "ARTWORK")
        rule:SetColorTexture(0.5, 0.5, 0.5, 0.5)
        rule:SetHeight(1)
        rule:SetPoint(side, marker, side, side == "LEFT" and 4 or -4, 0)
        rule:SetPoint(side == "LEFT" and "RIGHT" or "LEFT", marker.label, side,
                      side == "LEFT" and -8 or 8, 0)
    end
    return marker
end

local function paintList(view)
    local list = ui.list
    local y = 4
    local steps = view and view.steps or {}
    if view and view.complete then
        list.note:SetText("Route complete")
        list.note:Show()
        y = y + LINE + 4
    else
        list.note:SetText("")
        list.note:Hide()
    end
    local shownMarkers = 0
    for i, st in ipairs(steps) do
        for _, m in ipairs(view.milestones) do
            if m.before == i then
                shownMarkers = shownMarkers + 1
                local marker = list.markers[shownMarkers]
                if not marker then
                    marker = makeMarker(list)
                    list.markers[shownMarkers] = marker
                end
                marker:ClearAllPoints()
                marker:SetPoint("TOPLEFT", list.Content, "TOPLEFT", 0, -y)
                marker:SetSize(LIST_CONTENT_W, ROW_H)
                marker.label:SetFontObject(m.reached and GameFontDisable or GameFontNormal)
                marker.label:SetText(tostring(m.skill))
                marker:Show()
                y = y + ROW_H
            end
        end
        local row = list.rows[i]
        if not row then
            row = makeRow(list)
            list.rows[i] = row
        end
        row.key = i
        row:ClearAllPoints()
        row:SetPoint("TOPLEFT", list.Content, "TOPLEFT", 0, -y)
        row:SetSize(LIST_CONTENT_W, ROW_H)
        row.range:SetText(st["from"] .. "-" .. st.to)
        if st.done then
            -- D3.2: a step below the skill is done, drawn muted
            row.label:SetFontObject(GameFontDisable)
            if DISABLED_FONT_COLOR then row.label:SetTextColor(DISABLED_FONT_COLOR:GetRGB()) end
            row.icon:Hide()
        else
            -- ADR 0011 D2: the colour at the current skill, red below the minimum skill
            local colour = st.colour or "grey"
            row.label:SetFontObject(GameFontHighlight_NoShadow)
            local c = rawget(_G, DIFFICULTY[colour] or DIFFICULTY.grey)
            if c then row.label:SetTextColor(c:GetRGB()) end
            if SKILL_ICON[colour] then
                row.icon:SetAtlas(SKILL_ICON[colour])
                row.icon:Show()
            else
                row.icon:Hide()
            end
        end
        row.label:SetText(esc(st.name))
        row.spellId = st.spell_id
        row.star:SetShown(not st.done and not st.known)
        row.selected:SetShown(row.key == selectedKey)
        row:Show()
        y = y + ROW_H
    end
    for i = #steps + 1, #list.rows do
        local row = list.rows[i]
        row.key = nil
        row.label:SetText("")
        row.range:SetText("")
        row.selected:Hide()
        row:Hide()
    end
    for i = shownMarkers + 1, #list.markers do list.markers[i]:Hide() end
    list.Content:SetSize(LIST_CONTENT_W, y + 4)
end

-- ── the right pane's bottom half: the shopping list (D5, Ironledger ADR 0688 D5) ─────────────
local COLUMNS = { { "Item", 0, 200 }, { "Need", 220, 60, true }, { "Have", 290, 60, true },
                  { "Get", 360, 60, true } }

local ITEM_W = COLUMNS[1][3]

-- One line of a group at `y`: the item, need, have and get. Returns the line's height.
local function drawShoppingLine(pool, y, line)
    -- ADR 0011 D5: the item's own tooltip on its name; a name too long for the column wraps, and
    -- its cell is as tall as its text
    local cell = putHover(pool, GameFontHighlight, 0, y, ITEM_W, coloured(line.name, line.quality),
                          itemTip(line.item_id))
    cell.label:ClearAllPoints()
    cell.label:SetPoint("TOPLEFT", cell, "TOPLEFT", 0, 0)
    cell.label:SetWidth(ITEM_W)
    local rowH = math.max(cell.label:GetStringHeight() or 0, LINE)
    cell:SetHeight(rowH)
    put(pool, GameFontHighlight, 220, y, 60, tostring(line.need), "RIGHT")
    local tip
    if #line.holders > 0 then
        tip = { "Held by" }
        for _, holder in ipairs(line.holders) do
            tip[#tip + 1] = esc(holder.name) .. ": " .. holder.qty
        end
        if line.counted > 0 then tip[#tip + 1] = "Counted above: " .. line.counted end
    end
    if line.have > 0 then
        putHover(pool, GameFontHighlight, 290, y, 60, GREEN_HEX .. line.have .. "|r", tip, "RIGHT")
    else
        putHover(pool, GameFontDisable, 290, y, 60, "0", tip, "RIGHT")
    end
    if line.done then
        put(pool, GameFontHighlight, 360, y, 60, GREEN_HEX .. "Done|r", "RIGHT")
    else
        put(pool, GameFontNormal, 360, y, 60, tostring(line.get), "RIGHT")
    end
    return rowH
end

local function drawShopping(view)
    local pool = ui.shoppingPool
    local y = 0
    if view.complete or #view.shopping == 0 then return y end
    local _, h = put(pool, GameFontHighlight, 0, y, SHOP_W, "Shopping List")
    y = y + h + 2
    for _, c in ipairs(COLUMNS) do
        put(pool, GameFontNormal, c[2], y, c[3], c[1], c[4] and "RIGHT" or nil)
    end
    y = y + LINE + 2
    -- ADR 0014 D2: a group to each milestone, headed by the skill it leads to
    for i, group in ipairs(view.shopping) do
        if i > 1 then y = y + 6 end
        put(pool, GameFontNormal, 0, y, ITEM_W, "To " .. group.to)
        y = y + LINE + 2
        for _, line in ipairs(group.lines) do y = y + drawShoppingLine(pool, y, line) + 2 end
    end
    return y
end

local function paintShopping(view)
    clearPool(ui.shoppingPool)
    local y = view and drawShopping(view) or 0
    ui.shopping.Content:SetSize(SHOP_W, y + 8)
end

-- A click on a row re-draws the left and the details panes from the view already computed.
ui.choose = function(key)
    selectedKey = key
    paintList(lastView)
    paintDetails(lastView)
end

-- The portrait is the selected profession's texture, as the client's own window draws it
-- (Blizzard_ProfessionsFrame.lua:291); a profession the client has no texture for draws none.
local function paintPortrait()
    local tex
    local data = selected and routesData() or nil
    local route = data and routeOf(data, selected) or nil
    local line = route and route.skill_line_id or nil
    if line ~= nil and C_TradeSkillUI and C_TradeSkillUI.GetTradeSkillTexture then
        tex = C_TradeSkillUI.GetTradeSkillTexture(line)
    end
    if tex ~= nil and type(frame.SetPortraitToAsset) == "function" then
        frame:SetPortraitToAsset(tex)
    end
    local shown = tex ~= nil
    if type(frame.SetPortraitShown) == "function" then
        frame:SetPortraitShown(shown)
    elseif frame.PortraitContainer then
        frame.PortraitContainer:SetShown(shown)
    end
end

local function redraw()
    if not (frame and frame:IsShown()) then return end
    local view = selected and Ironledger_Professions.ComputeView(selected) or nil
    lastView = view
    paintPortrait()
    if not view then
        selectedKey = nil
        picker:Hide()
        bar:Hide()
    else
        picker:Show()
        for _, p in ipairs(Ironledger_Professions.Professions()) do
            if p.name == selected then picker:SetText(p.label) end
        end
        local skill = view.skill or 0
        bar:Show()
        bar:SetMinMaxValues(0, view.route_max)
        bar:SetValue(math.min(skill, view.route_max))
        barText:SetText(skill .. " / " .. view.route_max)
        -- the selected step stays selected while it is in the route, else the current one is
        local st = selectedStep(view)
        selectedKey = st and st.index or nil
    end
    paintList(view)
    paintDetails(view)
    paintShopping(view)
end

local function applySavedPlace()
    local saved = type(Ironledger_ProfessionsDB) == "table" and Ironledger_ProfessionsDB.point or nil
    frame:ClearAllPoints()
    if type(saved) == "table" and ANCHORS[saved.point] and ANCHORS[saved.relPoint]
       and type(saved.x) == "number" and type(saved.y) == "number" then
        frame:SetPoint(saved.point, UIParent, saved.relPoint, saved.x, saved.y)
    else
        frame:SetPoint("CENTER", UIParent, "CENTER", 0, 0)
    end
end

-- Opening the window: its place, its profession, the current step selected, then a full draw.
function Ironledger_Professions.OnShow()
    applySavedPlace()
    selected = initialSelection()
    selectedKey = nil
    redraw()
end

function Ironledger_Professions.Select(name)
    for _, p in ipairs(Ironledger_Professions.Professions()) do
        if p.name == name then
            selected = name
            selectedKey = nil    -- a picked profession selects its current step
            remember(name)
            redraw()
            return
        end
    end
end

function Ironledger_Professions.Show()
    if frame:IsShown() then redraw() else frame:Show() end
end

function Ironledger_Professions.Toggle()
    if frame:IsShown() then frame:Hide() else frame:Show() end
end

-- ── following what changes (Ironledger ADR 0639 D5, this repository's ADR 0010 D4) ──────────
-- A change only schedules a redraw, and only while the window is shown; a burst coalesces into
-- the one timer. Each event is one the shipped client documents: SKILL_LINES_CHANGED
-- (SkillInfoDocumentation.lua:103), NEW_RECIPE_LEARNED (TradeSkillUIDocumentation.lua:1237),
-- LEARNED_SPELL_IN_SKILL_LINE (SpellBookDocumentation.lua:849), BAG_UPDATE_DELAYED
-- (ContainerDocumentation.lua:675). The holdings cache is written whatever the window does.
local redrawPending = false
local function scheduleRedraw()
    if redrawPending or not frame:IsShown() then return end
    redrawPending = true
    C_Timer.After(0, function()
        redrawPending = false
        redraw()
    end)
end

frame = createFrame()

local minimapButton
local handlers = {
    PLAYER_LOGIN = cacheBags,
    BAG_UPDATE_DELAYED = cacheBags,
    -- The main bank's slot contents stream in a frame or two after it opens, so it is read
    -- again shortly after (Ironledger ADR 0333 D8).
    BANKFRAME_OPENED = function()
        bankOpen = true
        cacheBank()
        C_Timer.After(0.3, function()
            cacheBank()
            scheduleRedraw()
        end)
    end,
    BANKFRAME_CLOSED = function() bankOpen = false end,
    PLAYERBANKSLOTS_CHANGED = cacheBank,
    BANK_TABS_CHANGED = cacheBank,
    SKILL_LINES_CHANGED = false,
    NEW_RECIPE_LEARNED = false,
    LEARNED_SPELL_IN_SKILL_LINE = false,
}

local events = CreateFrame("Frame")
for e in pairs(handlers) do events:RegisterEvent(e) end
events:RegisterEvent("ADDON_LOADED")

events:SetScript("OnEvent", function(self, event, name)
    if event == "ADDON_LOADED" then
        if name ~= "Ironledger_Professions" then return end
        -- the saved variables are final now (the client assigns them just before this event)
        if type(Ironledger_ProfessionsDB) ~= "table" then Ironledger_ProfessionsDB = {} end
        minimapButton:Place()
        self:UnregisterEvent("ADDON_LOADED")
        return
    end
    local handler = handlers[event]
    if handler then handler() end
    scheduleRedraw()
end)

-- ── opening it: a slash command and the shared minimap button (Ironledger ADR 0639 D6) ──────
local function say(text) print(CHAT_PREFIX .. text) end

SLASH_IRONLEDGER_PROFESSIONS1 = "/professions"
SlashCmdList["IRONLEDGER_PROFESSIONS"] = function(msg)
    msg = (msg or ""):match("^%s*(.-)%s*$")
    if msg == "" then
        Ironledger_Professions.Toggle()
        return
    end
    local name = msg:match("^[Ff][Oo][Rr][Gg][Ee][Tt]%s+(.+)$")
    if name then
        if forget(name) then
            say("forgot " .. esc(name) .. ".")
            scheduleRedraw()
        else
            say("No character named " .. esc(name) .. " on this realm and faction.")
        end
        return
    end
    say("type /professions to open the window, or /professions forget <name> to forget a character.")
end

minimapButton = LibStub("LibMinimapButton-1.0"):New("Ironledger_ProfessionsMinimapButton", {
    icon = "Interface\\Icons\\INV_Misc_Note_01",
    tooltip = "Ironledger Professions",
    onClick = function() Ironledger_Professions.Toggle() end,
    getDB = function() return Ironledger_ProfessionsDB end,
    key = "minimapAngle",
    default = 200,
})
