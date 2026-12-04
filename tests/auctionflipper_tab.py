"""Test infrastructure for the Vendor Flips auction house TAB (ADR 0613).

Stands in, on the modern (Forever) client only, everything the tab touches that the real
client supplies: `AuctionHouseFrame` (with the three Blizzard tab buttons, `SetDisplayMode`,
`SetTitle`), the `PanelTemplates_*` calls, `hooksecurefunc`'s table form (already in the
harness), the Blizzard frame templates the addon creates (`AuctionHouseItemListTemplate`,
`AuctionHouseFrameDisplayModeTabTemplate`, `UIPanelButtonTemplate`,
`AuctionHouseTableMoneyDisplayTemplate`, the item and quantity cell templates) as recording
stand-ins, the browse half of `C_AuctionHouse` (`SendBrowseQuery`, `GetBrowseResults`,
`HasFullBrowseResults`, `RequestMoreBrowseResults`), and `Mixin`/`CreateFromMixins`.

The REAL vendored LibStub and LibAHTab run unmodified on top of it (never mocked): the
stand-ins are exactly what LibAHTab itself touches, read from
`addons/MarketScanner/Libs/LibAHTab/LibAHTab.lua`. Note LibAHTab never adds its tab to
`AuctionHouseFrame.Tabs`: its tabs live in `LibStub("LibAHTab-1-0").internalState.Tabs`.

Two further capabilities live here:

* the XML loader: a toc line ending `.xml` is not Lua. Its `<Frame name=.. inherits=..
  mixin=.. virtual="true"/>` declarations are registered so
  `CreateFrame(kind, name, parent, "<that template>")` mixes the named global mixin into the
  frame, the way the client does (`register_toc_templates`);
* the style recorder: every frame records `SetBackdrop`, `SetBackdropColor`, `SetFont`,
  `SetTextColor`, `SetTexture`, `SetColorTexture`, `SetVertexColor` and `CreateTexture`, so a
  spec can prove the tab draws nothing of its own (`style_calls_under_tab`).

ADR 0615 adds, on the same footing: the recorded `SetPoint` anchors and `SetSize`/`SetWidth`/
`SetHeight` calls of any frame or tab FontString (`frame_points`, `frame_size_calls`); the
`PanelTopTabButtonTemplate` stand-in the two mini tabs are made from (it records `SetID` and the
`PanelTemplates_*` selection); `AuctionHouseTableCellTextTemplate` with its `Text` FontString (the
name and profit cells inherit it); `GetMoneyString` (Blizzard's coin text, standing in as the same
text `gsc` returns); and `ITEM_QUALITY_COLORS` (Blizzard_Colors/Mainline/ColorConstants.lua and
ColorManager.lua: `ITEM_QUALITY_COLORS[q].hex` is the `|cffRRGGBB` markup, `.color` the ColorMixin).

Reading what is on the tab goes through the accessors at the foot of this module. The tab
frame is `AuctionFlipperTab`; the three lists are `AuctionFlipperFlipsList`,
`AuctionFlipperCantAffordList` and `AuctionFlipperAuctionsList`; the two mini tabs are
`AuctionFlipperFlipsMiniTab` and `AuctionFlipperCantAffordMiniTab`; the buttons keep
`AuctionFlipperScanButton` and
`AuctionFlipperBuyButton`. The summary line, the state line and the scan age are FontStrings
held on the tab as `scanSummaryText`, `stateText` and `scanAgeText` (the window's own field
names, which the tab inherits).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from tests.wow_addon_harness import Addon, _to_py, lua_type

__all__ = [
    "TAB_LUA", "register_toc_templates", "install_tab_stand_ins",
    "frame", "tab_frame", "flipper_tab_created", "libahtab", "libahtab_tab_count",
    "libahtab_tab_button", "libahtab_tab_texts", "select_flipper_tab", "ah_title",
    "ah_display_mode_is_none", "set_display_mode_calls", "select_blizzard_tab",
    "tab_shown", "ah_shown", "remove_ah_frame", "reinstall_ah_frame",
    "list_frames", "list_entries", "list_columns", "list_click", "list_highlighted",
    "list_state", "list_wiring", "list_has_selection_callback", "tab_fontstring_text",
    "tab_fontstring_font_object", "style_calls_under_tab", "created_frames_under_tab",
    "money_cell_amounts", "browse_query_calls", "stage_browse_results", "browse_more_calls",
    "fire_browse_results_updated", "fire_browse_results_added", "fire_browse_failure",
    "browse_result", "stage_item_name", "search_key_is_staged", "fire_ah_show",
    "fire_ah_close", "show_ah", "close_ah", "flip_slash", "gsc", "tab_button",
    "button_template", "tab_texts_under_tab", "frame_points", "frame_size_calls", "list_shown",
    "mini_tab_state", "click_mini_tab", "tab_field_is_frame", "cell_text", "cell_justify_h", "cell_style_calls",
    "money_string", "set_quality_colour", "tooltip_log", "line_log", "NameCell", "set_money",
]

# ── the Lua prelude, executed BEFORE the addon files (`Addon(pre_lua=TAB_LUA)`) ────────────
TAB_LUA = r"""
MOCK_TAB = MOCK_TAB or {}
MOCK_TAB.styleLog = {}
MOCK_TAB.browseCalls = {}
MOCK_TAB.browseMore = 0
MOCK_TAB.browseResults = {}
MOCK_TAB.browseFull = true
MOCK_TAB.setModeCalls = {}
MOCK_TAB.lastAdded = nil
MOCK_TAB.tpl = {}

-- Blizzard's shared font colours (SharedColorConstants.lua), with ColorMixin's
-- WrapTextInColorCode; hex as GenerateHexColorMarkup renders those RGB values.
local function mockColor(hex)
    return { hex = hex, WrapTextInColorCode = function(self, text)
        return "|c" .. self.hex .. text .. "|r" end }
end
GREEN_FONT_COLOR = GREEN_FONT_COLOR or mockColor("ff19ff19")
NORMAL_FONT_COLOR = NORMAL_FONT_COLOR or mockColor("ffffd100")
RED_FONT_COLOR = RED_FONT_COLOR or mockColor("ffff1919")
GRAY_FONT_COLOR = GRAY_FONT_COLOR or mockColor("ff7f7f7f")

-- Blizzard_Colors: ITEM_QUALITY_COLORS[quality] = { r, g, b, hex = "|cffRRGGBB", color = ColorMixin }.
ITEM_QUALITY_COLORS = {}
for q, hex in pairs({ [0] = "9d9d9d", [1] = "ffffff", [2] = "1eff00", [3] = "0070dd",
                      [4] = "a335ee", [5] = "ff8000", [6] = "e6cc80", [7] = "00ccff",
                      [8] = "00ccff" }) do
    ITEM_QUALITY_COLORS[q] = { hex = "|cff" .. hex, color = mockColor("ff" .. hex),
                               r = tonumber(hex:sub(1, 2), 16) / 255,
                               g = tonumber(hex:sub(3, 4), 16) / 255,
                               b = tonumber(hex:sub(5, 6), 16) / 255 }
end
function MOCK_SET_QUALITY_COLOUR(q, hex)
    ITEM_QUALITY_COLORS[q] = { hex = "|c" .. hex, color = mockColor(hex) }
end

-- Blizzard_SharedXML/FormattingUtil.lua GetMoneyString(money, separateThousands, ...): stands in
-- as the text the harness's `gsc` returns ("1g 40s 0c", "50s 0c", "5c").
function GetMoneyString(money, separateThousands)
    money = math.floor(money)
    if money >= 10000 then
        return math.floor(money / 10000) .. "g " .. math.floor((money % 10000) / 100) .. "s " .. (money % 100) .. "c"
    elseif money >= 100 then
        return math.floor(money / 100) .. "s " .. (money % 100) .. "c"
    end
    return money .. "c"
end

if Mixin == nil then
    function Mixin(object, ...)
        for i = 1, select("#", ...) do
            local m = select(i, ...)
            if m then for k, v in pairs(m) do object[k] = v end end
        end
        return object
    end
end
if CreateFromMixins == nil then
    function CreateFromMixins(...) return Mixin({}, ...) end
end
for _, name in ipairs({ "GameFontNormal", "GameFontNormalSmall", "GameFontHighlight",
                        "GameFontHighlightSmall", "GameFontDisable", "GameFontDisableSmall",
                        "GameFontNormalLarge", "GameFontHighlightLarge" }) do
    if _G[name] == nil then _G[name] = { _fontObjectName = name } end
end

-- ── PanelTemplates_* (Blizzard's tab selection helpers LibAHTab calls) ─────────────────
function PanelTemplates_SelectTab(tab) tab._selected = true; tab._selectCount = (rawget(tab, "_selectCount") or 0) + 1 end
function PanelTemplates_DeselectTab(tab) tab._selected = false; tab._deselectCount = (rawget(tab, "_deselectCount") or 0) + 1 end
function PanelTemplates_TabResize(tab, ...) tab._resized = true end

-- ── Blizzard's money cell mixin (the real one is `AuctionHouseTablePriceDisplayMixin`) ──────
AuctionHouseTablePriceDisplayMixin = CreateFromMixins({})
function AuctionHouseTablePriceDisplayMixin:Init(owner)
    self.owner = owner
    self.MoneyDisplay:ClearAllPoints()
    self.MoneyDisplay:SetPoint("LEFT")
end

local function newMoneyDisplay()
    local md = CreateFrame("Frame")
    md._amounts = {}
    md.SetAmount = function(self, v) self._amounts[#self._amounts + 1] = v end
    return md
end

-- ── the item list stand-in: `AuctionHouseItemListTemplate` ─────────────────────────────────
local function applyItemList(f)
    f._list = { providerSets = 0, layoutSets = 0, selectionSets = 0, highlightSets = 0,
                refresh = 0, dirty = 0 }
    f.Init = function(self) self.isInitialized = true end
    f.HeaderContainer = {}
    f.GetHeaderContainer = function(self) return self.HeaderContainer end
    f.SetDataProvider = function(self, searchStarted, getEntry, getNumEntries, hasFull)
        self.searchStartedFunc, self.getEntry, self.getNumEntries, self.hasFullResultsFunc =
            searchStarted, getEntry, getNumEntries, hasFull
        self._list.providerSets = self._list.providerSets + 1
    end
    f.SetTableBuilderLayout = function(self, fn)
        self.tableBuilderLayoutFunction = fn
        self._list.layoutSets = self._list.layoutSets + 1
    end
    f.SetSelectionCallback = function(self, fn)
        self.selectionCallback = fn
        self._list.selectionSets = self._list.selectionSets + 1
    end
    f.SetHighlightCallback = function(self, fn)
        self.highlightCallback = fn
        self._list.highlightSets = self._list.highlightSets + 1
    end
    f.SetSelectedEntry = function(self, rowData)
        if self.selectionCallback then
            if not self.selectionCallback(rowData) then return end
        end
        self.selectedRowData = rowData
        self:DirtyScrollFrame()
    end
    f.GetSelectedEntry = function(self) return self.selectedRowData end
    f.DirtyScrollFrame = function(self) self._list.dirty = self._list.dirty + 1 end
    f.RefreshScrollFrame = function(self) self._list.refresh = self._list.refresh + 1 end
end

MOCK_TAB.tpl["AuctionHouseItemListTemplate"] = { apply = applyItemList }
MOCK_TAB.tpl["AuctionHouseFrameDisplayModeTabTemplate"] = {}
MOCK_TAB.tpl["UIPanelButtonTemplate"] = {}
-- Blizzard_AuctionHouseTableBuilder.xml:124-170 and .lua:24-72, 687-735: the item display cell is
-- a Frame holding the textures `Icon` and `IconBorder` and the FontStrings `Text` and `ExtraInfo`,
-- its mixin deriving from `AuctionHouseTableCellItemKeyMixin`, whose own `Populate` fills the cell
-- in from `C_AuctionHouse.GetItemKeyInfo(rowData.itemKey)`. `HandleItemNameTruncation` is the
-- OnShow/OnSizeChanged script. The Icon records every `SetTexture` argument and its shown state;
-- any other call on a texture (colour, vertex colour, alpha ...) is a recorded style call.
local function newTexture()
    local t = { _shown = true, _texCalls = {} }
    t.SetTexture = function(self, v) self._texCalls[#self._texCalls + 1] = { v } end
    t.Show = function(self) self._shown = true end
    t.Hide = function(self) self._shown = false end
    t.IsShown = function(self) return self._shown end
    return setmetatable(t, { __index = function(_, m)
        if type(m) == "string" and m:match("^Set") then
            return function(self, ...)
                MOCK_TAB.styleLog[#MOCK_TAB.styleLog + 1] = { frame = self, method = m }
            end
        end
    end })
end
AuctionHouseTableCellItemKeyMixin = {}
function AuctionHouseTableCellItemKeyMixin:Populate(rowData, dataIndex)
    self.rowData = rowData
    local info = C_AuctionHouse.GetItemKeyInfo(rowData.itemKey)
    if info then self.Text:SetText(tostring(info.itemName)) else self.Text:SetText("") end
end
AuctionHouseTableCellItemDisplayMixin = CreateFromMixins and CreateFromMixins(AuctionHouseTableCellItemKeyMixin) or {}
for k, v in pairs(AuctionHouseTableCellItemKeyMixin) do AuctionHouseTableCellItemDisplayMixin[k] = v end
function AuctionHouseTableCellItemDisplayMixin:HandleItemNameTruncation() end
MOCK_TAB.tpl["AuctionHouseTableCellItemDisplayTemplate"] = {
    mixin = "AuctionHouseTableCellItemDisplayMixin",
    apply = function(f)
        f.Icon = newTexture()
        f.IconBorder = newTexture()
        f.Text = f:CreateFontString()
        f.Text:SetJustifyH("LEFT")   -- Blizzard_AuctionHouseTableBuilder.xml:143
        f.ExtraInfo = f:CreateFontString()
    end,
}
MOCK_TAB.tpl["AuctionHouseTableCellQuantityTemplate"] = {}
-- Blizzard_AuctionHouseUI/Shared/Blizzard_AuctionHouseTableBuilder.xml: a text cell is a Frame
-- holding one FontString child `Text` (parentKey), no mixin of its own.
MOCK_TAB.tpl["AuctionHouseTableCellTextTemplate"] = {
    apply = function(f)
        f.Text = f:CreateFontString()
        f.Text:SetJustifyH("LEFT")   -- Blizzard_AuctionHouseTableBuilder.xml:24
    end,
}
-- Auctionator's MiniTabButton.xml inherits PanelTopTabButtonTemplate: a Button whose id and text
-- the addon sets; selection goes through PanelTemplates_SelectTab / DeselectTab (above).
MOCK_TAB.tpl["PanelTopTabButtonTemplate"] = {
    apply = function(f)
        f.SetID = function(self, id) self._id = id end
        f.GetID = function(self) return self._id end
    end,
}
MOCK_TAB.tpl["AuctionHouseTableMoneyDisplayTemplate"] = {
    mixin = "AuctionHouseTablePriceDisplayMixin",
    apply = function(f) f.MoneyDisplay = newMoneyDisplay() end,
}

-- XML-declared virtual templates (the loader in Python calls this per declaration)
function MOCK_REGISTER_TEMPLATE(name, inherits, mixin, scripts, mouse)
    MOCK_TAB.tpl[name] = { inherits = inherits, mixin = mixin, scripts = scripts, mouse = mouse }
end

local function applyTemplate(f, name, seen)
    local t = MOCK_TAB.tpl[name]
    if not t or seen[name] then return end
    seen[name] = true
    for _, base in ipairs(t.inherits or {}) do applyTemplate(f, base, seen) end
    if t.apply then t.apply(f) end
    if t.mixin then
        local m = _G[t.mixin]
        if type(m) == "table" then for k, v in pairs(m) do rawset(f, k, v) end end
    end
    -- XML <Scripts><OnX method="M"/>: the script calls the frame's method M (after the mixin).
    if t.mouse then f:EnableMouse(true) end
    for ev, method in pairs(t.scripts or {}) do
        f:SetScript(ev, function(self, ...) return self[method](self, ...) end)
    end
end

-- A client that cached an item by its link answers `GetItemInfo(itemID)` for it too (the
-- flipper asks by id, the fixtures stage by link). An id staged by `stage_item_name` wins.
if C_Item and C_Item.GetItemInfo then
    local baseGetItemInfo = C_Item.GetItemInfo
    C_Item.GetItemInfo = function(id)
        if type(id) == "number" and MOCK.itemInfoFull[id] == nil then
            -- The first matching link in sorted order, so two variants of one id (Gorilla and
            -- Monkey) answer the same way on every run (pairs() order is not stable).
            local keys = {}
            for k, row in pairs(MOCK.itemInfoFull) do
                if type(k) == "string" and type(row) == "table" and type(row.link) == "string"
                   and tonumber(row.link:match("Hitem:(%d+)")) == id then
                    keys[#keys + 1] = k
                end
            end
            table.sort(keys)
            if keys[1] then return baseGetItemInfo(keys[1]) end
        end
        return baseGetItemInfo(id)
    end
end

-- ── CreateFrame: templates, parent tracking and the style recorder ────────────────────────
local STYLE_METHODS = { "SetBackdrop", "SetBackdropColor", "SetBackdropBorderColor",
                        "SetTexture", "SetColorTexture", "SetVertexColor", "SetFont",
                        "SetTextColor" }
local _tabOrigCreateFrame = CreateFrame
function CreateFrame(kind, name, parent, template)
    local f = _tabOrigCreateFrame(kind, name, parent, template)
    for _, m in ipairs(STYLE_METHODS) do
        local base = rawget(f, m)
        f[m] = function(self, ...)
            MOCK_TAB.styleLog[#MOCK_TAB.styleLog + 1] = { frame = self, method = m }
            if base then return base(self, ...) end
        end
    end
    f._sizeLog = { width = {}, height = {} }
    local baseSetSize, baseSetWidth, baseSetHeight = rawget(f, "SetSize"), rawget(f, "SetWidth"), rawget(f, "SetHeight")
    f.SetSize = function(self, w, h)
        if w ~= nil then self._sizeLog.width[#self._sizeLog.width + 1] = w end
        if h ~= nil then self._sizeLog.height[#self._sizeLog.height + 1] = h end
        return baseSetSize(self, w, h)
    end
    f.SetWidth = function(self, w)
        self._sizeLog.width[#self._sizeLog.width + 1] = w
        return baseSetWidth(self, w)
    end
    f.SetHeight = function(self, h)
        self._sizeLog.height[#self._sizeLog.height + 1] = h
        return baseSetHeight(self, h)
    end
    local baseCFS, baseCT = f.CreateFontString, f.CreateTexture
    f.CreateFontString = function(self, ...)
        local fs = baseCFS(self, ...)
        fs._parent = self
        return fs
    end
    f.CreateTexture = function(self, ...)
        MOCK_TAB.styleLog[#MOCK_TAB.styleLog + 1] = { frame = self, method = "CreateTexture" }
        local tex = baseCT(self, ...)
        tex._parent = self
        return tex
    end
    if type(template) == "string" then
        local seen = {}
        for tname in string.gmatch(template, "[^,%s]+") do applyTemplate(f, tname, seen) end
    end
    return f
end

-- ── the auction house frame stand-in ───────────────────────────────────────────────────────
function MOCK_INSTALL_AH_FRAME()
    local ah = CreateFrame("Frame", "AuctionHouseFrame", UIParent)
    ah._shown = false
    ah._title = "Auctions"
    ah.displayMode = { "ItemBuy" }
    ah.Tabs = {}
    for i, label in ipairs({ "Buy", "Sell", "Auctions" }) do
        local t = CreateFrame("Button", "AuctionHouseFrameTab" .. i, ah, "AuctionHouseFrameDisplayModeTabTemplate")
        t:SetText(label)
        t.displayMode = { label }
        ah.Tabs[i] = t
    end
    ah.SetDisplayMode = function(self, mode)
        self.displayMode = mode
        MOCK_TAB.setModeCalls[#MOCK_TAB.setModeCalls + 1] = mode
    end
    ah.SetTitle = function(self, t) self._title = t end
    ah.GetTitle = function(self) return self._title end
    return ah
end
function MOCK_REMOVE_AH_FRAME() AuctionHouseFrame = nil end

-- The client shows the auction house frame before it dispatches AUCTION_HOUSE_SHOW to
-- addons and hides it as the auction house closes.
local _tabOrigFIRE = FIRE
function FIRE(event, ...)
    if event == "AUCTION_HOUSE_SHOW" and AuctionHouseFrame then AuctionHouseFrame._shown = true end
    _tabOrigFIRE(event, ...)
    if event == "AUCTION_HOUSE_CLOSED" and AuctionHouseFrame then AuctionHouseFrame._shown = false end
end

-- ── the browse half of C_AuctionHouse ───────────────────────────────────────────────────────
local function deepcopy(v)
    if type(v) ~= "table" then return v end
    local out = {}
    for k, x in pairs(v) do out[k] = deepcopy(x) end
    return out
end
if C_AuctionHouse then
    C_AuctionHouse.SendBrowseQuery = function(query)
        MOCK_TAB.browseCalls[#MOCK_TAB.browseCalls + 1] = deepcopy(query)
    end
    C_AuctionHouse.GetBrowseResults = function() return MOCK_TAB.browseResults end
    C_AuctionHouse.HasFullBrowseResults = function() return MOCK_TAB.browseFull end
    C_AuctionHouse.RequestMoreBrowseResults = function() MOCK_TAB.browseMore = MOCK_TAB.browseMore + 1 end
end
function MOCK_TAB_BROWSE_CALLS() return MOCK_TAB.browseCalls end
function MOCK_TAB_BROWSE_MORE() return MOCK_TAB.browseMore end
function MOCK_TAB_SET_BROWSE(results, full)
    MOCK_TAB.browseResults = results
    MOCK_TAB.browseFull = full and true or false
end
function MOCK_TAB_SET_LAST_ADDED(t) MOCK_TAB.lastAdded = t end
function MOCK_TAB_SET_ITEM_NAME(id, name)
    if name == nil then MOCK.itemInfoFull[id] = false; return end
    MOCK_SET_ITEM_INFO_FULL(id, { name = name, link = "|cffffffff|Hitem:" .. id .. "|h[" .. name .. "]|h|r" })
end
-- Is the itemKey of SendSearchQuery call `callIdx` the very table of a staged browse result?
function MOCK_TAB_SEARCH_KEY_IS(callIdx, source, resultIdx)
    local call = MOCK_AUC_SEARCH_CALLS()[callIdx]
    if not call then return false end
    local list = source == "added" and MOCK_TAB.lastAdded or MOCK_TAB.browseResults
    local r = list and list[resultIdx]
    return r ~= nil and rawequal(call.itemKey, r.itemKey)
end

-- ── reading the tab ──────────────────────────────────────────────────────────────────────────
local function isNoop(t)
    if type(t) ~= "table" then return true end
    local mt = getmetatable(t)
    return mt ~= nil and mt.__call ~= nil
end
function MOCK_TAB_FS_TEXT(field)
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    if not tab then return nil end
    local fs = rawget(tab, field)
    if isNoop(fs) then return nil end
    return fs:GetText()
end
function MOCK_TAB_FS_FONT(field)
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    if not tab then return nil end
    local fs = rawget(tab, field)
    if isNoop(fs) then return nil end
    if type(fs._fontTemplate) == "string" then return fs._fontTemplate end
    local fo = fs._fontObject
    if type(fo) == "table" and fo._fontObjectName then return fo._fontObjectName end
    return nil
end
local function under(f, ancestor)
    local seen = 0
    while type(f) == "table" and seen < 50 do
        if f == ancestor then return true end
        f = rawget(f, "_parent")
        seen = seen + 1
    end
    return false
end
function MOCK_TAB_STYLE_CALLS()
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    local out = {}
    if not tab then return out end
    for _, e in ipairs(MOCK_TAB.styleLog) do
        if under(e.frame, tab) then
            out[#out + 1] = tostring(rawget(e.frame, "_name") or rawget(e.frame, "_kind") or "?") .. ":" .. e.method
        end
    end
    return out
end
function MOCK_TAB_FRAMES_UNDER()
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    local out = {}
    if not tab then return out end
    for _, f in ipairs(_MOCK_FRAMES) do
        if f ~= tab and under(f, tab) then
            out[#out + 1] = { name = rawget(f, "_name"), kind = rawget(f, "_kind"),
                              template = rawget(f, "_template") }
        end
    end
    return out
end
function MOCK_TAB_TEMPLATE_OF(name)
    local f = MOCK_FRAME_BY_NAME(name)
    return f and rawget(f, "_template") or nil
end
-- every text set on a frame or fontstring under the tab (and every column header)
function MOCK_TAB_TEXTS()
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    local out = {}
    if not tab then return out end
    for _, f in ipairs(_MOCK_FRAMES) do
        if under(f, tab) and type(rawget(f, "_text")) == "string" then out[#out + 1] = rawget(f, "_text") end
    end
    for _, name in ipairs({ "AuctionFlipperFlipsList", "AuctionFlipperCantAffordList",
                            "AuctionFlipperAuctionsList" }) do
        local list = MOCK_FRAME_BY_NAME(name)
        if list and list.tableBuilderLayoutFunction then
            for _, col in ipairs(MOCK_LIST_LAYOUT(list)) do
                if col.headerText then out[#out + 1] = col.headerText end
            end
            if list.searchStartedFunc then
                local ok, txt = list.searchStartedFunc()
                if type(txt) == "string" then out[#out + 1] = txt end
            end
        end
    end
    return out
end

-- ── list helpers ──────────────────────────────────────────────────────────────────────────────
function MOCK_LIST_ENTRIES(list)
    local out = {}
    if not list or not list.getNumEntries or not list.getEntry then return out end
    local n = list.getNumEntries()
    for i = 1, n do out[i] = list.getEntry(i) end
    return out
end

function MOCK_LIST_LAYOUT(list)
    local cols = {}
    if not list or type(list.tableBuilderLayoutFunction) ~= "function" then return cols end
    local function stub() return setmetatable({}, { __index = function() return function() end end }) end
    local function rec(kind, unsortable)
        return function(self, owner, padding, size, leftPad, rightPad, headerOrSort, cellTemplate, ...)
            local extra = {}
            for i = 1, select("#", ...) do extra[i] = (select(i, ...)) end
            cols[#cols + 1] = {
                kind = kind, headerText = unsortable and headerOrSort or nil,
                sortOrder = (not unsortable) and headerOrSort or nil,
                cellTemplate = cellTemplate, extra = extra, padding = padding, size = size,
                leftPad = leftPad, rightPad = rightPad,
            }
            return stub()
        end
    end
    local tb = {
        AddUnsortableFixedWidthColumn = rec("AddUnsortableFixedWidthColumn", true),
        AddUnsortableFillColumn = rec("AddUnsortableFillColumn", true),
        AddFixedWidthColumn = rec("AddFixedWidthColumn", false),
        AddFillColumn = rec("AddFillColumn", false),
        Reset = function() end, SetTableWidth = function() end, Arrange = function() end,
        SetColumnHeaderOverlap = function() end, SetHeaderContainer = function() end,
    }
    list.tableBuilderLayoutFunction(tb)
    return cols
end

-- A Blizzard line's left click: SetSelectedEntry(rowData), but only on an enabled line
-- (`button:SetEnabled(self.selectionCallback ~= nil)`).
function MOCK_LIST_CLICK(list, i)
    if not list or type(list.selectionCallback) ~= "function" then return false end
    local e = list.getEntry and list.getEntry(i)
    if e == nil then return false end
    list:SetSelectedEntry(e)
    return true
end

function MOCK_LIST_HIGHLIGHTED(list)
    local out = {}
    if not list or not list.getNumEntries then return out end
    for i = 1, list.getNumEntries() do
        local shown = false
        if type(list.highlightCallback) == "function" then
            shown = list.highlightCallback(list.getEntry(i), list.selectedRowData, nil) and true or false
        end
        out[i] = shown
    end
    return out
end

-- The state Blizzard's RefreshScrollFrame would put the list in, and the NoSearch text.
function MOCK_LIST_STATE(list)
    if not list or not list.searchStartedFunc then return nil end
    local ok, txt = list.searchStartedFunc()
    if not ok then return { state = "nosearch", text = txt } end
    if list.getNumEntries() == 0 then return { state = "noresults" } end
    return { state = "results" }
end

function MOCK_LIST_WIRING(list)
    if not list then return nil end
    return {
        providerSets = list._list.providerSets, layoutSets = list._list.layoutSets,
        selectionSets = list._list.selectionSets, highlightSets = list._list.highlightSets,
        refresh = list._list.refresh, dirty = list._list.dirty,
        providerFns = (type(list.searchStartedFunc) == "function" and type(list.getEntry) == "function"
            and type(list.getNumEntries) == "function" and type(list.hasFullResultsFunc) == "function"),
        hasFull = type(list.hasFullResultsFunc) == "function" and list.hasFullResultsFunc() or nil,
        template = rawget(list, "_template"),
        parentName = rawget(list, "_parent") and rawget(rawget(list, "_parent"), "_name") or nil,
    }
end

-- A money cell built through a registered template, initialised and populated.
function MOCK_CELL_AMOUNTS(template, field, rowData)
    local cell = CreateFrame("Frame", nil, nil, template)
    local owner = {}
    cell:Init(owner, field)
    cell:Populate(rowData)
    local out = {}
    for i, v in ipairs(cell.MoneyDisplay._amounts) do out[i] = v end
    return out
end

-- A text cell built through a registered template, initialised and populated: the text its
-- `Text` FontString holds, and how many style calls (SetTextColor, SetFont, ...) the build made.
function MOCK_CELL_JUSTIFY(template, field, rowData)
    local cell = CreateFrame("Frame", nil, nil, template)
    cell:Init({}, field)
    cell:Populate(rowData)
    return cell.Text:GetJustifyH()
end
function MOCK_CELL_TEXT(template, field, rowData)
    local before = #MOCK_TAB.styleLog
    local cell = CreateFrame("Frame", nil, nil, template)
    cell:Init({}, field)
    cell:Populate(rowData)
    local text = rawget(cell, "Text")
    return { text = (type(text) == "table" and rawget(text, "_text")) or nil,
             styleCalls = #MOCK_TAB.styleLog - before }
end


-- ── GameTooltip recorder, a list line stand-in, cells parented to a line (0615 D3 tooltip) ────
MOCK_TAB.tipLog = {}
MOCK_TAB.lineLog = {}
MOCK_TAB.lines = {}
function MOCK_TIP_INSTALL()
    MOCK_TAB.tipLog = {}
    local function log(s) MOCK_TAB.tipLog[#MOCK_TAB.tipLog + 1] = s end
    local tip = GameTooltip
    tip.SetOwner = function(self, owner, anchor)
        local id = 0
        for i, c in ipairs(MOCK_TAB.cells) do if rawequal(c, owner) then id = i end end
        log("SetOwner\t" .. id .. "\t" .. tostring(anchor))
    end
    tip.SetHyperlink = function(self, link) log("SetHyperlink\t" .. tostring(link)) end
    tip.Show = function(self) log("Show") end
    tip.Hide = function(self) log("Hide") end
    AuctionHouseUtil = AuctionHouseUtil or {}
    AuctionHouseUtil.LineOnEnterCallback = function(...) log("LineOnEnterCallback") end
end
function MOCK_TIP_LOG()
    local out = {}
    for i, s in ipairs(MOCK_TAB.tipLog) do out[i] = s end
    return out
end
-- Blizzard_AuctionHouseItemList.lua:9-31: a line's OnClick acts on LeftButton only (selecting
-- its entry), OnLineEnter shows the highlight, OnLineLeave hides it. Ours records the calls.
function MOCK_LINE_MAKE(list, i)
    local line = CreateFrame("Button", nil, list)
    local function log(s) MOCK_TAB.lineLog[#MOCK_TAB.lineLog + 1] = s end
    line.OnLineEnter = function(self) log("OnLineEnter") end
    line.OnLineLeave = function(self) log("OnLineLeave") end
    line.OnClick = function(self, button)
        log("OnClick\t" .. tostring(button))
        if button == "LeftButton" and list.selectionCallback then
            list:SetSelectedEntry(list.getEntry(i))
        end
    end
    MOCK_TAB.lines[#MOCK_TAB.lines + 1] = line
    return #MOCK_TAB.lines
end
function MOCK_LINE_LOG()
    local out = {}
    for i, s in ipairs(MOCK_TAB.lineLog) do out[i] = s end
    return out
end
function MOCK_CELL_MAKE_IN_LINE(lineId, template, field)
    local cell = CreateFrame("Frame", nil, MOCK_TAB.lines[lineId], template)
    cell:Init({}, field)
    MOCK_TAB.cells[#MOCK_TAB.cells + 1] = cell
    return #MOCK_TAB.cells
end
-- Run the cell's registered script `ev`; answers whether it had one.
function MOCK_CELL_FIRE(id, ev, ...)
    local cell = MOCK_TAB.cells[id]
    local fn = cell._scripts and cell._scripts[ev]
    if not fn then return false end
    fn(cell, ...)
    return true
end
function MOCK_CELL_MOUSE(id) return MOCK_TAB.cells[id]._mouse and true or false end

-- A persistent cell, so a spec can repopulate it as the list does on a repaint.
MOCK_TAB.cells = {}
function MOCK_CELL_MAKE(template, field)
    local cell = CreateFrame("Frame", nil, nil, template)
    cell:Init({}, field)
    MOCK_TAB.cells[#MOCK_TAB.cells + 1] = cell
    return #MOCK_TAB.cells
end
-- Populate; answers how many times `C_AuctionHouse.GetItemKeyInfo` was called by it.
function MOCK_CELL_POPULATE(id, rowData)
    local cell = MOCK_TAB.cells[id]
    local calls = 0
    local base = C_AuctionHouse and C_AuctionHouse.GetItemKeyInfo
    if C_AuctionHouse then
        C_AuctionHouse.GetItemKeyInfo = function(...) calls = calls + 1; return base and base(...) end
    end
    cell:Populate(rowData)
    if C_AuctionHouse then C_AuctionHouse.GetItemKeyInfo = base end
    return calls
end
function MOCK_CELL_STATE(id)
    local cell = MOCK_TAB.cells[id]
    local text = rawget(cell, "Text")
    local icon = rawget(cell, "Icon")
    local out = { text = type(text) == "table" and rawget(text, "_text") or nil, hasIcon = icon ~= nil }
    if icon then
        out.shown = icon:IsShown() and true or false
        local calls = {}
        for i, c in ipairs(icon._texCalls) do calls[i] = c[1] end
        out.textures = calls
    end
    local n = 0
    for _, e in ipairs(MOCK_TAB.styleLog) do
        if rawequal(rawget(e.frame, "_parent") or e.frame, cell) or rawequal(e.frame, cell.Icon)
           or rawequal(e.frame, cell.Text) then n = n + 1 end
    end
    out.styleCalls = n
    return out
end

-- ── anchors and sizes ────────────────────────────────────────────────────────────────────────
-- A target is a frame's global name, or "tab.<field>" for a FontString held on the tab.
local function resolveTarget(target)
    local fieldName = type(target) == "string" and target:match("^tab%.(.+)$")
    if fieldName then
        local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
        local v = tab and rawget(tab, fieldName)
        if type(v) == "table" and not isNoop(v) then return v end
        return nil
    end
    return MOCK_FRAME_BY_NAME(target)
end
local function nameOf(obj)
    if type(obj) == "string" then return obj end
    if type(obj) ~= "table" then return nil end
    local n = rawget(obj, "_name")
    if n then return n end
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    if tab then
        for k, v in pairs(tab) do
            if rawequal(v, obj) then return "tab." .. tostring(k) end
        end
    end
    return "?"
end
function MOCK_TAB_POINTS(target)
    local f = resolveTarget(target)
    if not f then return nil end
    local out = {}
    for i, p in ipairs(f._points) do
        out[i] = { point = p.point, rel = nameOf(p.relativeTo), relPoint = p.relativePoint,
                   x = p.x, y = p.y }
    end
    return out
end
function MOCK_TAB_SIZE_CALLS(target)
    local f = resolveTarget(target)
    if not f then return nil end
    return { width = f._sizeLog.width, height = f._sizeLog.height }
end
function MOCK_TAB_FIELD_IS_FRAME(field, name)
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    local f = MOCK_FRAME_BY_NAME(name)
    return tab ~= nil and f ~= nil and rawequal(rawget(tab, field), f)
end
function MOCK_MINI_TAB(name)
    local f = MOCK_FRAME_BY_NAME(name)
    if not f then return nil end
    return { text = f:GetText(), selected = rawget(f, "_selected") == true, id = rawget(f, "_id"),
             template = rawget(f, "_template"),
             parentName = rawget(f, "_parent") and rawget(rawget(f, "_parent"), "_name") or nil }
end
"""


def install_tab_stand_ins(a: Addon) -> None:
    """Install the stand-in auction house frame on a booted modern client. Done at boot by
    `boot_market_scanner` (the stand-ins are in `TAB_LUA`, the frame is created once here)."""
    a.g.MOCK_INSTALL_AH_FRAME()


def register_toc_templates(a: Addon, toc_files: list) -> None:
    """Register every virtual `<Frame .../>` declaration of the toc's `.xml` files
    (`inherits`, `mixin`), so a frame created from that template gets the named mixin."""
    for path in toc_files:
        root = ET.parse(path).getroot()
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag not in ("Frame", "Button", "CheckButton") or el.get("virtual") != "true":
                continue
            name = el.get("name")
            if not name:
                continue
            inherits = [s for s in re.split(r"[,\s]+", el.get("inherits") or "") if s]
            scripts = {}
            for sc in el:
                if sc.tag.split("}")[-1] != "Scripts":
                    continue
                for h in sc:
                    if h.get("method"):
                        scripts[h.tag.split("}")[-1]] = h.get("method")
            a.g.MOCK_REGISTER_TEMPLATE(name, a.lua.table_from(inherits), el.get("mixin"),
                                       a.lua.table_from(scripts), el.get("enableMouse") == "true")


# ── frames and the tab ────────────────────────────────────────────────────────────────────────
def frame(a: Addon, name: str):
    return a.g.MOCK_FRAME_BY_NAME(name)


def tab_frame(a: Addon):
    return frame(a, "AuctionFlipperTab")


def flipper_tab_created(a: Addon) -> bool:
    return libahtab_tab_count(a) > 0


def libahtab(a: Addon):
    """The live `LibAHTab-1-0` library table, or None."""
    return a.lua.eval("function() return (LibStub('LibAHTab-1-0', true)) end")()


def libahtab_tab_count(a: Addon) -> int:
    n = a.lua.eval(
        "function() local l = LibStub and LibStub('LibAHTab-1-0', true); "
        "if not l or not l.internalState then return 0 end; "
        "return #l.internalState.Tabs end")()
    return int(n)


def libahtab_tab_button(a: Addon, index: int = 1):
    return a.lua.eval(
        "function(i) local l = LibStub and LibStub('LibAHTab-1-0', true); "
        "if not l or not l.internalState then return nil end; "
        "return l.internalState.Tabs[i] end")(index)


def libahtab_tab_texts(a: Addon) -> list:
    out = a.lua.eval(
        "function() local l = LibStub and LibStub('LibAHTab-1-0', true); local t = {}; "
        "if l and l.internalState then for i, b in ipairs(l.internalState.Tabs) do "
        "t[i] = b:GetText() end end; return t end")()
    return [out[k] for k in sorted(out)]


def tab_button(a: Addon):
    """The Vendor Flips tab button LibAHTab made (the first tab LibAHTab holds), or None."""
    return libahtab_tab_button(a, 1)


def select_flipper_tab(a: Addon) -> None:
    """Click the Vendor Flips tab button: its registered OnClick, which LibAHTab wired."""
    btn = tab_button(a)
    assert btn is not None, "the Vendor Flips tab was never created"
    btn.Click(btn)


def ah_title(a: Addon):
    ah = a.g.AuctionHouseFrame
    return ah.GetTitle(ah) if ah is not None else None


def ah_display_mode_is_none(a: Addon) -> bool:
    # rawget: the stand-in's __index answers a no-op for any missing field.
    return a.g.rawget(a.g.AuctionHouseFrame, "displayMode") is None


def set_display_mode_calls(a: Addon) -> list:
    raw = _to_py(a.g.MOCK_TAB.setModeCalls)
    return [raw[k] for k in sorted(raw)] if isinstance(raw, dict) else []


def select_blizzard_tab(a: Addon, mode: str = "ItemBuy") -> None:
    """The auction house switches to one of Blizzard's own panes."""
    ah = a.g.AuctionHouseFrame
    ah.SetDisplayMode(ah, a.lua.table_from([mode]))


def tab_shown(a: Addon):
    t = tab_frame(a)
    return None if t is None else bool(t.IsShown(t))


def ah_shown(a: Addon) -> bool:
    ah = a.g.AuctionHouseFrame
    return ah is not None and bool(ah.IsShown(ah))


def remove_ah_frame(a: Addon) -> None:
    a.g.MOCK_REMOVE_AH_FRAME()


def reinstall_ah_frame(a: Addon) -> None:
    a.g.MOCK_INSTALL_AH_FRAME()


def fire_ah_show(a: Addon) -> None:
    a.fire("AUCTION_HOUSE_SHOW")


def fire_ah_close(a: Addon) -> None:
    a.fire("AUCTION_HOUSE_CLOSED")


show_ah = fire_ah_show
close_ah = fire_ah_close


def set_money(a: Addon, copper: int) -> None:
    """Set the gold `GetMoney()` answers (ADR 0616). The mock never debits gold on a purchase,
    so a spec that wants the balance to fall after a buy calls this itself."""
    a.g.MOCK_SET_MONEY(copper)


def flip_slash(a: Addon) -> bool:
    return bool(a.g.MOCK_RUN_SLASH("/flip"))


# ── the lists ─────────────────────────────────────────────────────────────────────────────────
_LIST_NAMES = {"flips": "AuctionFlipperFlipsList", "cant_afford": "AuctionFlipperCantAffordList",
               "auctions": "AuctionFlipperAuctionsList"}
_MINI_TAB_NAMES = {"flips": "AuctionFlipperFlipsMiniTab",
                   "cant_afford": "AuctionFlipperCantAffordMiniTab"}


def list_frames(a: Addon) -> dict:
    return {k: frame(a, n) for k, n in _LIST_NAMES.items()}


def list_shown(a: Addon, which: str):
    """Is the list shown (`IsShown`)? `None` when the list does not exist."""
    lst = frame(a, _LIST_NAMES[which])
    return None if lst is None else bool(lst.IsShown(lst))


def mini_tab_state(a: Addon, which: str) -> dict | None:
    """`{"text", "selected", "id", "template", "parentName"}` of a left pane mini tab
    (`"flips"` or `"cant_afford"`), or `None` when it does not exist. `selected` is True once
    `PanelTemplates_SelectTab` ran on it last."""
    raw = _to_py(a.g.MOCK_MINI_TAB(_MINI_TAB_NAMES[which]))
    return raw if isinstance(raw, dict) else None


def click_mini_tab(a: Addon, which: str) -> None:
    """Click a mini tab: its registered OnClick."""
    btn = frame(a, _MINI_TAB_NAMES[which])
    assert btn is not None, f"the {which} mini tab was never created"
    btn.Click(btn)


def tab_field_is_frame(a: Addon, field: str, name: str) -> bool:
    """Is `AuctionFlipperTab[field]` the very frame named `name`?"""
    return bool(a.g.MOCK_TAB_FIELD_IS_FRAME(field, name))


def frame_points(a: Addon, target: str) -> list | None:
    """Every `SetPoint` still standing on `target` (a frame's global name, or `"tab.<field>"`
    for a FontString held on the tab), in call order, as `{"point", "rel", "relPoint", "x",
    "y"}`: `rel` is the anchor frame's global name (`"tab.<field>"` for a tab FontString), `x`
    and `y` default to 0. `None` when the target does not exist."""
    raw = a.g.MOCK_TAB_POINTS(target)
    if lua_type(raw) != "table":
        return None
    out = []
    for p in _rows(_to_py(raw)):
        out.append({"point": p.get("point"), "rel": p.get("rel"), "relPoint": p.get("relPoint"),
                    "x": p.get("x") or 0, "y": p.get("y") or 0})
    return out


def frame_size_calls(a: Addon, target: str) -> dict | None:
    """`{"width": [...], "height": [...]}`: every width and height `SetSize`/`SetWidth`/
    `SetHeight` was ever called with on `target`. `None` when the target does not exist."""
    raw = a.g.MOCK_TAB_SIZE_CALLS(target)
    if lua_type(raw) != "table":
        return None
    d = _to_py(raw)
    return {"width": _rows(d.get("width")), "height": _rows(d.get("height"))}


def _list(a: Addon, which: str):
    return frame(a, _LIST_NAMES[which])


def _rows(raw) -> list:
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


def list_entries(a: Addon, which: str = "flips") -> list:
    """What the list's data provider hands Blizzard's list, entry by entry, as plain dicts."""
    lst = _list(a, which)
    if lst is None or lst.getNumEntries is None:
        return []
    return _rows(_to_py(a.g.MOCK_LIST_ENTRIES(lst)))


def list_columns(a: Addon, which: str = "flips") -> list:
    """The columns the list's layout function asks the table builder for, in order."""
    lst = _list(a, which)
    if lst is None:
        return []
    cols = _rows(_to_py(a.g.MOCK_LIST_LAYOUT(lst)))
    for c in cols:
        c["extra"] = _rows(c.get("extra"))
    return cols


def list_click(a: Addon, which: str, i: int) -> bool:
    lst = _list(a, which)
    if lst is None:
        return False
    return bool(a.g.MOCK_LIST_CLICK(lst, i))


def list_highlighted(a: Addon, which: str = "flips") -> list:
    lst = _list(a, which)
    if lst is None:
        return []
    return _rows(_to_py(a.g.MOCK_LIST_HIGHLIGHTED(lst)))


def list_state(a: Addon, which: str = "flips") -> dict | None:
    lst = _list(a, which)
    if lst is None:
        return None
    raw = _to_py(a.g.MOCK_LIST_STATE(lst))
    return raw if isinstance(raw, dict) else None


def list_wiring(a: Addon, which: str = "flips") -> dict | None:
    lst = _list(a, which)
    if lst is None:
        return None
    raw = _to_py(a.g.MOCK_LIST_WIRING(lst))
    return raw if isinstance(raw, dict) else None


def list_has_selection_callback(a: Addon, which: str = "flips") -> bool:
    lst = _list(a, which)
    return lst is not None and lua_type(lst.selectionCallback) == "function"


def button_template(a: Addon, name: str):
    """The template string the named frame was created with, or None."""
    t = a.g.MOCK_TAB_TEMPLATE_OF(name)
    return t if isinstance(t, str) else None


# ── text on the tab ───────────────────────────────────────────────────────────────────────────
def tab_fontstring_text(a: Addon, field: str):
    text = a.g.MOCK_TAB_FS_TEXT(field)
    return text if isinstance(text, str) else None


def tab_fontstring_font_object(a: Addon, field: str):
    text = a.g.MOCK_TAB_FS_FONT(field)
    return text if isinstance(text, str) else None


def tab_texts_under_tab(a: Addon) -> list:
    return _rows(_to_py(a.g.MOCK_TAB_TEXTS()))


def style_calls_under_tab(a: Addon) -> list:
    """Every `<frame>:<method>` call of the recorded style methods made on a frame at or
    under `AuctionFlipperTab` (empty means the tab draws nothing of its own)."""
    return _rows(_to_py(a.g.MOCK_TAB_STYLE_CALLS()))


def created_frames_under_tab(a: Addon) -> list:
    return _rows(_to_py(a.g.MOCK_TAB_FRAMES_UNDER()))


def money_cell_amounts(a: Addon, template: str, field: str, row_data: dict) -> list:
    """Create a cell from the registered template, `Init(owner, field)` it, `Populate(row_data)`
    it, and answer every amount its money display was set to."""
    return _rows(_to_py(a.g.MOCK_CELL_AMOUNTS(template, field, a._py_to_lua(row_data))))


def cell_text(a: Addon, template: str, field: str, row_data: dict):
    """Create a cell from the registered text-cell template, `Init(owner, field)` it,
    `Populate(row_data)` it, and answer the text its `Text` FontString holds (`None` when it
    holds none)."""
    raw = _to_py(a.g.MOCK_CELL_TEXT(template, field, a._py_to_lua(row_data)))
    text = raw.get("text") if isinstance(raw, dict) else None
    return text if isinstance(text, str) else None


def cell_justify_h(a: Addon, template: str, field: str, row_data: dict):
    """The horizontal justification of the `Text` FontString of a cell made from `template`,
    `Init(owner, field)`-ed and populated (the template's XML `justifyH`, then any `SetJustifyH`)."""
    return a.g.MOCK_CELL_JUSTIFY(template, field, a._py_to_lua(row_data))


def cell_style_calls(a: Addon, template: str, field: str, row_data: dict) -> int:
    """How many style calls (SetTextColor, SetFont, SetTexture, ...) building, initialising and
    populating that cell made."""
    raw = _to_py(a.g.MOCK_CELL_TEXT(template, field, a._py_to_lua(row_data)))
    return int(raw.get("styleCalls", 0)) if isinstance(raw, dict) else 0


class NameCell:
    """A cell made from a registered template, `Init(owner, field)`-ed once, repopulated at will."""

    def __init__(self, a: Addon, template: str, field: str, line_id: int | None = None):
        self._a = a
        self._id = (a.g.MOCK_CELL_MAKE(template, field) if line_id is None
                    else a.g.MOCK_CELL_MAKE_IN_LINE(line_id, template, field))

    @classmethod
    def in_line(cls, a: Addon, which: str, i: int, template="AuctionFlipperNameCellTemplate",
                field="name") -> "NameCell":
        """A cell parented to a line stand-in of list `which`'s entry `i` (1-based), populated with
        that entry, the way the list's table builder makes one."""
        a.g.MOCK_TIP_INSTALL()
        lst = _list(a, which)
        cell = cls(a, template, field, a.g.MOCK_LINE_MAKE(lst, i))
        cell.populate(list_entries(a, which)[i - 1])
        return cell

    def fire(self, script: str, *args) -> bool:
        """Run the cell's registered script (OnEnter/OnLeave/OnMouseUp); False if it has none."""
        return bool(self._a.g.MOCK_CELL_FIRE(self._id, script, *args))

    def takes_mouse(self) -> bool:
        return bool(self._a.g.MOCK_CELL_MOUSE(self._id))

    def id(self) -> int:
        return self._id

    def populate(self, row_data: dict) -> int:
        """`Populate(row_data)`; answers how many times `C_AuctionHouse.GetItemKeyInfo` ran."""
        return int(self._a.g.MOCK_CELL_POPULATE(self._id, self._a._py_to_lua(row_data)))

    def state(self) -> dict:
        raw = _to_py(self._a.g.MOCK_CELL_STATE(self._id))
        raw["textures"] = _rows(raw.get("textures"))
        return raw


def tooltip_log(a: Addon) -> list:
    """GameTooltip's calls since `NameCell.in_line`/`tooltip_install`, as tuples."""
    return [tuple(x.split("\t")) for x in _rows(_to_py(a.g.MOCK_TIP_LOG()))]


def line_log(a: Addon) -> list:
    """The line stand-ins' OnLineEnter/OnLineLeave/OnClick calls, as tuples."""
    return [tuple(x.split("\t")) for x in _rows(_to_py(a.g.MOCK_LINE_LOG()))]


def set_quality_colour(a: Addon, quality: int, hex_argb: str) -> None:
    """Replace Blizzard's `ITEM_QUALITY_COLORS[quality]` with the colour `hex_argb` (`ffRRGGBB`),
    so a spec proves the name reads the global rather than a colour of its own."""
    a.g.MOCK_SET_QUALITY_COLOUR(quality, hex_argb)


# ── the browse half ────────────────────────────────────────────────────────────────────────────
def browse_query_calls(a: Addon) -> list:
    return _rows(_to_py(a.g.MOCK_TAB_BROWSE_CALLS()))


def browse_more_calls(a: Addon) -> int:
    return int(a.g.MOCK_TAB_BROWSE_MORE())


def browse_result(item_id: int, level: int, suffix: int, species=0, qty: int = 1,
                  min_price: int = 100, **extra_key) -> dict:
    """One `BrowseResultInfo`. The client's `ItemKey.battlePetSpeciesID` is non-nilable with
    default 0 (AuctionHouseDocumentation.lua:1628), so it defaults to 0; `species=None` leaves it
    ABSENT for the edge case; `extra_key` adds fields to the `itemKey` (a marker)."""
    key = {"itemID": item_id, "itemLevel": level, "itemSuffix": suffix,
           "battlePetSpeciesID": species}
    key.update(extra_key)
    return {"itemKey": key, "totalQuantity": qty, "minPrice": min_price}


def stage_browse_results(a: Addon, rows, full: bool = True) -> None:
    """What `GetBrowseResults()` and `HasFullBrowseResults()` answer from now on. `rows=None`
    answers nil."""
    lua_rows = None if rows is None else a._py_to_lua(list(rows))
    a.g.MOCK_TAB_SET_BROWSE(lua_rows, full)


def fire_browse_results_updated(a: Addon) -> None:
    a.fire("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")


def fire_browse_results_added(a: Addon, rows) -> None:
    added = a._py_to_lua(list(rows))
    a.g.MOCK_TAB_SET_LAST_ADDED(added)
    a.fire("AUCTION_HOUSE_BROWSE_RESULTS_ADDED", added)


def fire_browse_failure(a: Addon) -> None:
    a.fire("AUCTION_HOUSE_BROWSE_FAILURE")


def stage_item_name(a: Addon, item_id: int, name) -> None:
    """What `C_Item.GetItemInfo(item_id)` answers as its first return (`None`: not cached)."""
    a.g.MOCK_TAB_SET_ITEM_NAME(item_id, name)


def search_key_is_staged(a: Addon, call_index: int, result_index: int, source: str = "browse") -> bool:
    """Is the `itemKey` of the `call_index`-th (1-based) `SendSearchQuery` the very table the
    `result_index`-th staged browse result (`source="browse"`) or added result
    (`source="added"`) carries?"""
    return bool(a.g.MOCK_TAB_SEARCH_KEY_IS(call_index, source, result_index))


# ── money text, in the copy standard a coin display shows ──────────────────────────────────────
def money_string(copper: int) -> str:
    """What the `GetMoneyString` stand-in answers: the text `gsc` returns."""
    return gsc(copper)


def gsc(copper: int) -> str:
    """`1g 40s 0c`, `50s 0c`, `5c`: the text a money display reads for an amount of copper."""
    copper = int(copper)
    if copper >= 10000:
        return f"{copper // 10000}g {(copper % 10000) // 100}s {copper % 100}c"
    if copper >= 100:
        return f"{copper // 100}s {copper % 100}c"
    return f"{copper}c"
