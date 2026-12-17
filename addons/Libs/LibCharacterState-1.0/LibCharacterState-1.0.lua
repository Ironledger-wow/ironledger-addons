-- LibCharacterState-1.0 (issue #74, this repository's ADR 0010): the one embedded library that
-- reads the logged-in character's skill lines and the item counts of its bags and bank, for the
-- first-party addons (Ironledger_Capture, and Ironledger_Professions after ADR 0010), so these
-- rules are written once. The rules were Ironledger_Capture's, moved here unchanged.
--
-- It owns NO storage: it writes no SavedVariables, creates no frame and registers no event.
-- Every call reads the client live; nothing is cached.
--
-- Embedded by LibStub: every addon that lists it in its toc loads this same file; the highest
-- MINOR wins and an equal or lower one returns at the guard below. Bump MINOR on any change.
local MINOR = 1
local lib = LibStub:NewLibrary("LibCharacterState-1.0", MINOR)
if not lib then return end

-- ── skills (Ironledger ADRs 0031, 0169, 0331 D3, 0365 D1, 0373 D1) ──────────────────────────
-- The skill-line categories read: 11 (Professions), 9 (Secondary Skills), 6 (Weapon Skills).
local CATEGORIES = { [11] = true, [9] = true, [6] = true }

-- SkillLines() -> array of { id =, name =, rank =, max =, category = }, in the client's order:
-- the top-level profession, secondary and weapon skill lines. GetSkillLineInfo(index) returns
-- ONE STRUCT. Each profession/weapon is listed TWICE (a parent line plus a child whose
-- `parentSkillLineID` names the parent); the child is skipped so the parent's value always
-- wins. Collapsed headers are expanded bottom-up first so every skill is visible; iterating
-- from the end avoids the index shift ExpandSkillHeader causes. An unset rank or max reads 0.
--
-- Ironledger ADR 0331 D2: nil when the accessors are absent, so a caller writes nothing,
-- rather than the {} an existing-but-empty API legitimately answers.
function lib:SkillLines()
    if not (C_SkillInfo and C_SkillInfo.GetNumSkillLines and C_SkillInfo.GetSkillLineInfo) then
        return nil
    end

    for i = C_SkillInfo.GetNumSkillLines(), 1, -1 do
        local info = C_SkillInfo.GetSkillLineInfo(i)
        if info and info.isHeader and info.isCollapsed and C_SkillInfo.ExpandSkillHeader then
            C_SkillInfo.ExpandSkillHeader(i)
        end
    end

    local lines = {}
    for i = 1, C_SkillInfo.GetNumSkillLines() do
        local info = C_SkillInfo.GetSkillLineInfo(i)
        if info and not info.isHeader and (info.parentSkillLineID or 0) == 0
           and CATEGORIES[info.skillLineCategoryID] then
            lines[#lines + 1] = {
                id = info.skillID,
                name = info.name,
                rank = info.rank or 0,
                max = info.maxRank or 0,
                category = info.skillLineCategoryID,
            }
        end
    end
    return lines
end

-- SkillRank(skillLineId) -> the character's rank in the skill line with that id (matched on the
-- client's `skillID`, never on the name), or nil when it has none or the API is absent.
function lib:SkillRank(skillLineId)
    if skillLineId == nil then return nil end
    local lines = self:SkillLines()
    if lines == nil then return nil end
    for _, line in ipairs(lines) do
        if line.id == skillLineId then return line.rank end
    end
    return nil
end

-- ── containers (Ironledger ADR 0333 D2/D3) ─────────────────────────────────────────────────
-- Containers are read LIVE from the client's own published numbering, never from a hardcoded
-- list, and never cached, so a live client value or a fresh derivation after /reload is always
-- reflected. A bank container only reports real slots while the bank frame is open.

-- D2: the carried set, 0..NUM_TOTAL_EQUIPPED_BAG_SLOTS (bags 0-5, the profession bag included).
function lib:CarriedContainers()
    local set = {}
    for bag = 0, NUM_TOTAL_EQUIPPED_BAG_SLOTS do set[#set + 1] = bag end
    return set
end

-- D3: the bank set: every `Enum.BagIndex` entry whose key matches `CharacterBankTab_N`, never
-- -1 (the keyring, D4) and never an `AccountBankTab_N` (the account bank is not offered, D4),
-- sorted ascending so a caller never depends on `pairs()` order.
function lib:BankContainers()
    local set = {}
    for key, bag in pairs(Enum.BagIndex) do
        if type(key) == "string" and key:match("^CharacterBankTab_%d+$") then
            set[#set + 1] = bag
        end
    end
    table.sort(set)
    return set
end

-- ── item counts (Ironledger ADR 0036) ──────────────────────────────────────────────────────
-- CountItems(containers) -> { [itemID] = summed stack count } over the given container ids
-- (a stack with no count is one item). An empty or unsized container adds nothing.
function lib:CountItems(containers)
    local items = {}
    for _, bag in ipairs(containers) do
        local size = C_Container.GetContainerNumSlots(bag)
        if size and size > 0 then
            for slot = 1, size do
                local info = C_Container.GetContainerItemInfo(bag, slot)
                if info and info.itemID then
                    local id = info.itemID
                    items[id] = (items[id] or 0) + (info.stackCount or 1)
                end
            end
        end
    end
    return items
end
