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
`addons/Ironledger_Market/Libs/LibAHTab/LibAHTab.lua`. Note LibAHTab never adds its tab to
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
    "tab_fontstring_font_object", "tab_fontstring_justify_h", "style_calls_under_tab", "created_frames_under_tab",
    "money_cell_amounts", "browse_query_calls", "stage_browse_results", "browse_more_calls",
    "fire_browse_results_updated", "fire_browse_results_added", "fire_browse_failure",
    "browse_result", "stage_item_name", "search_key_is_staged", "fire_ah_show",
    "fire_ah_close", "show_ah", "close_ah", "flip_slash", "gsc", "tab_button",
    "button_template", "tab_texts_under_tab", "frame_points", "frame_size_calls", "list_shown",
    "mini_tab_state", "click_mini_tab", "tab_field_is_frame", "cell_text", "cell_justify_h", "cell_style_calls",
    "list_headers", "header_click", "rows_order", "frame_shown", "rebuild_list_layout", "owner_contract",
    "money_string", "set_quality_colour", "tooltip_log", "line_log", "NameCell", "set_money",
    "frame_alpha", "alpha_calls", "header_alphas", "row_frames", "row_alphas", "scroll_list",
    "set_list_capacity", "line_click", "scroll_parts", "scan_button_press", "scan_answered", "scan_abandoned",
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

-- Blizzard's shared font colours are the harness's (`MOCK_COLOR`, wow_addon_harness.py).

-- Blizzard_Colors: ITEM_QUALITY_COLORS[quality] = { r, g, b, hex = "|cffRRGGBB", color = ColorMixin }.
ITEM_QUALITY_COLORS = {}
for q, hex in pairs({ [0] = "9d9d9d", [1] = "ffffff", [2] = "1eff00", [3] = "0070dd",
                      [4] = "a335ee", [5] = "ff8000", [6] = "e6cc80", [7] = "00ccff",
                      [8] = "00ccff" }) do
    ITEM_QUALITY_COLORS[q] = { hex = "|cff" .. hex, color = MOCK_COLOR("ff" .. hex),
                               r = tonumber(hex:sub(1, 2), 16) / 255,
                               g = tonumber(hex:sub(3, 4), 16) / 255,
                               b = tonumber(hex:sub(5, 6), 16) / 255 }
end
function MOCK_SET_QUALITY_COLOUR(q, hex)
    ITEM_QUALITY_COLORS[q] = { hex = "|c" .. hex, color = MOCK_COLOR(hex) }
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

-- ── the list's ScrollBox: a pooled line model, from the exported Forever UI source ──────────
-- Blizzard_AuctionHouseUI/Shared/Blizzard_AuctionHouseItemList.lua:141-154: the list builds a
-- ScrollBoxListLinearView whose element factory acquires a line (AuctionHouseItemListLineTemplate)
-- and runs an Initializer (`button:SetEnabled(self.selectionCallback ~= nil)`), then
-- ScrollUtil.InitScrollBoxListWithScrollBar(self.ScrollBox, self.ScrollBar, view).
-- Blizzard_SharedXML/Shared/Scroll/ScrollBoxListView.lua:392 and :409 fire OnAcquiredFrame and
-- OnInitializedFrame on EVERY acquire (a scroll, a data provider change); :150 ForEachFrame calls
-- `func(frame, frame:GetElementData())` and stops on a truthy answer. Pooled frames are reused and
-- nothing resets a frame's alpha. ScrollUtil.lua:21 AddInitializedFrameCallback is copied below.
ScrollBoxListMixin = { Event = { OnInitializedFrame = "OnInitializedFrame", OnAcquiredFrame = "OnAcquiredFrame",
                                 OnReleasedFrame = "OnReleasedFrame" } }
ScrollUtil = ScrollUtil or {}
function ScrollUtil.AddInitializedFrameCallback(scrollBox, callback, owner, iterateExisting)
    if iterateExisting then
        scrollBox:ForEachFrame(callback)
    end
    local function OnInitialized(o, frame, elementData)
        callback(o, frame, elementData)
    end
    scrollBox:RegisterCallback(ScrollBoxListMixin.Event.OnInitializedFrame, OnInitialized, owner)
end

MOCK_TAB.lines = MOCK_TAB.lines or {}
MOCK_TAB.lineLog = MOCK_TAB.lineLog or {}
function MOCK_NEW_SCROLLBOX(list)
    local sb = CreateFrame("Frame", nil, list)
    sb._list, sb._callbacks, sb._pool, sb._first, sb._capacity = list, {}, {}, 1, 8
    sb.RegisterCallback = function(self, event, fn, owner)
        local t = self._callbacks[event]
        if not t then t = {}; self._callbacks[event] = t end
        t[#t + 1] = { fn = fn, owner = owner }
    end
    sb.TriggerEvent = function(self, event, ...)
        for _, c in ipairs(self._callbacks[event] or {}) do c.fn(c.owner, ...) end
    end
    -- ScrollBox.lua:595: `self:GetView():ForEachFrame(func)`. The view is set only by the list's
    -- Init (Blizzard_AuctionHouseItemList.lua:136-154), so before it the call errors (#37).
    sb.ForEachFrame = function(self, fn)
        if not rawget(self._list, "isInitialized") then
            error("attempt to index a nil value (the ScrollBox has no view before the list's Init)")
        end
        for _, line in ipairs(self._pool) do
            if line._acquired then
                local result = fn(line, line.elementData)
                if result then return result end
            end
        end
        return nil
    end
    return sb
end

-- A pooled line: a Button whose left click selects its entry on an enabled line (the same path as
-- MOCK_LINE_MAKE), its entry kept as `elementData`.
local function newPooledLine(sb)
    local list = sb._list
    local line = CreateFrame("Button", nil, sb)
    line.OnLineEnter = function(self) MOCK_TAB.lineLog[#MOCK_TAB.lineLog + 1] = "OnLineEnter" end
    line.OnLineLeave = function(self) MOCK_TAB.lineLog[#MOCK_TAB.lineLog + 1] = "OnLineLeave" end
    line.OnClick = function(self, button)
        MOCK_TAB.lineLog[#MOCK_TAB.lineLog + 1] = "OnClick\t" .. tostring(button)
        if button == "LeftButton" and list.selectionCallback and self.elementData ~= nil then
            list:SetSelectedEntry(self.elementData)
        end
    end
    line.GetElementData = function(self) return self.elementData end
    sb._pool[#sb._pool + 1] = line
    return line
end

-- Acquire the window of entries [first, first + capacity) into the pool (a refresh, a data change
-- or a scroll), firing OnAcquiredFrame then OnInitializedFrame per acquired frame.
function MOCK_SCROLLBOX_SYNC(sb)
    local list = sb._list
    local n = (type(list.getNumEntries) == "function" and type(list.getEntry) == "function")
        and list.getNumEntries() or 0
    if sb._first > n then sb._first = math.max(1, n) end
    local count = math.max(0, math.min(sb._capacity, n - sb._first + 1))
    local acquired = {}
    for i = 1, count do
        local line = sb._pool[i] or newPooledLine(sb)
        line.elementData = list.getEntry(sb._first + i - 1)
        line.dataIndex = sb._first + i - 1
        line._acquired = true
        line:Show()
        acquired[i] = line
    end
    for i = count + 1, #sb._pool do
        sb._pool[i]._acquired = false
        sb._pool[i]:Hide()
    end
    for _, line in ipairs(acquired) do sb:TriggerEvent(ScrollBoxListMixin.Event.OnAcquiredFrame, line, line.elementData, false) end
    for _, line in ipairs(acquired) do sb:TriggerEvent(ScrollBoxListMixin.Event.OnInitializedFrame, line, line.elementData) end
end
function MOCK_SCROLLBOX_SCROLL(sb, first) sb._first = first; MOCK_SCROLLBOX_SYNC(sb) end
function MOCK_SCROLLBOX_CAPACITY(sb, n) sb._capacity = n end
function MOCK_SCROLLBOX_FRAMES(sb)
    local out = {}
    for i, line in ipairs(sb._pool) do
        local e = line.elementData
        local calls = {}
        for j, v in ipairs(line._alphaCalls) do calls[j] = v end
        out[i] = { rowKey = type(e) == "table" and e.rowKey or nil, alpha = line:GetAlpha(),
                   shown = line._acquired and true or false, calls = calls }
    end
    return out
end
function MOCK_SCROLLBOX_LINE_CLICK(sb, i, button)
    local shown = {}
    for _, line in ipairs(sb._pool) do if line._acquired then shown[#shown + 1] = line end end
    local line = shown[i]
    if not line then return false end
    line:OnClick(button)
    return true
end

-- ── the item list stand-in: `AuctionHouseItemListTemplate` ─────────────────────────────────
-- A frame is drawn only while it and every parent up to UIParent are shown.
function MOCK_TAB_EFFECTIVELY_SHOWN(f)
    while type(f) == "table" and f ~= UIParent do
        if not rawget(f, "_shown") then return false end
        f = rawget(f, "_parent")
    end
    return true
end

local function applyItemList(f)
    f._list = { providerSets = 0, layoutSets = 0, selectionSets = 0, highlightSets = 0,
                refresh = 0, dirty = 0 }
    f.Init = function(self) self.isInitialized = true end
    -- Blizzard_AuctionHouseItemList.xml: the headers' own frame, inset from the list's right edge by
    -- its scroll bar. The client gives it no global name; `_name` is only how a spec reads an anchor.
    f.HeaderContainer = CreateFrame("Frame", nil, f)
    f.HeaderContainer._name = tostring(rawget(f, "_name")) .. ".HeaderContainer"
    f.GetHeaderContainer = function(self) return self.HeaderContainer end
    f.SetDataProvider = function(self, searchStarted, getEntry, getNumEntries, hasFull)
        self.searchStartedFunc, self.getEntry, self.getNumEntries, self.hasFullResultsFunc =
            searchStarted, getEntry, getNumEntries, hasFull
        self._list.providerSets = self._list.providerSets + 1
    end
    -- Blizzard_AuctionHouseItemList.lua:90-110: the layout function runs ONCE per set, when the
    -- list is next painted (the table builder is reset first, then the function fills it).
    f.SetTableBuilderLayout = function(self, fn)
        self.tableBuilderLayoutFunction = fn
        self._layoutDirty = true
        self._list.layoutSets = self._list.layoutSets + 1
    end
    f.UpdateTableBuilderLayout = function(self)
        if not rawget(self, "_layoutDirty") or type(rawget(self, "tableBuilderLayoutFunction")) ~= "function" then return end
        if not rawget(self, "tableBuilder") then self.tableBuilder = MOCK_NEW_TABLE_BUILDER(self) end
        self.tableBuilder:Reset()
        self.tableBuilderLayoutFunction(self.tableBuilder)
        self._layoutDirty = false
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
    -- Blizzard_AuctionHouseItemList.lua:335-338: a shown, initialized list with no data provider
    -- raises the client's own error ("Data provider not set") the moment it refreshes (#33).
    f.RefreshScrollFrame = function(self)
        if rawget(self, "isInitialized") and MOCK_TAB_EFFECTIVELY_SHOWN(self)
           and not rawget(self, "getNumEntries") then
            error("Data provider not set. Use AuctionHouseItemListMixin:SetDataProvider.")
        end
        self._list.refresh = self._list.refresh + 1
        self:UpdateTableBuilderLayout()
        MOCK_SCROLLBOX_SYNC(self.ScrollBox)
    end
    -- Blizzard_AuctionHouseItemList.xml: the list holds a ScrollBox (the line pool) and a ScrollBar.
    f.ScrollBox = MOCK_NEW_SCROLLBOX(f)
    f.ScrollBar = CreateFrame("Frame", nil, f)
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
    -- ADR 0619: SetAlpha / GetAlpha recorded on every frame, FontString and texture (the client's
    -- default alpha is 1); `_alphaCalls` lists every value SetAlpha was ever called with.
    f._alpha, f._alphaCalls = 1, {}
    f.SetAlpha = function(self, v) self._alpha = v; self._alphaCalls[#self._alphaCalls + 1] = v end
    f.GetAlpha = function(self) return self._alpha end
    for _, m in ipairs(STYLE_METHODS) do
        local base = rawget(f, m)
        f[m] = function(self, ...)
            MOCK_TAB.styleLog[#MOCK_TAB.styleLog + 1] = { frame = self, method = m }
            if base then return base(self, ...) end
        end
    end
    -- The client keeps ONE anchor per point: a SetPoint naming a point the frame already has
    -- replaces it (the base mock appends). A frame re-anchored by a later SetPoint therefore
    -- reads as the client's would.
    f.SetPoint = function(self, point, relativeTo, relativePoint, x, y)
        local entry = { point = point, relativeTo = relativeTo, relativePoint = relativePoint, x = x, y = y }
        for i, p in ipairs(self._points) do
            if p.point == point then self._points[i] = entry; return end
        end
        self._points[#self._points + 1] = entry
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
        -- Blizzard_AuctionHouseItemList.lua:233-236: the list's OnShow (Init, the layout, a
        -- refresh) runs inside CreateFrame when the new list is drawn at once, that is when every
        -- parent is shown, before the caller can set its data provider (#33).
        if rawget(f, "_list") and MOCK_TAB_EFFECTIVELY_SHOWN(f) then
            f:Init(); f:UpdateTableBuilderLayout(); f:RefreshScrollFrame()
        end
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
-- The horizontal justification recorded on a FontString held on the tab (false when never set).
function MOCK_TAB_FS_JUSTIFY(field)
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    if not tab then return nil end
    local fs = rawget(tab, field)
    if isNoop(fs) then return nil end
    return fs:GetJustifyH()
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

-- ── the table builder, as Blizzard builds it ─────────────────────────────────────────────────
-- Blizzard_SharedXML/TableBuilder.lua:59-115 (a column: ConstructHeader runs the header's Init
-- with the extra args and shows it; ConstructCells keeps template + args, `Init(owner, ...)`
-- runs per cell) and Blizzard_AuctionHouseUI/Shared/Blizzard_AuctionHouseTableBuilder.lua:915-964
-- (AddColumnInternal takes the header text from `AuctionHouseUtil.GetHeaderNameFromSortOrder`,
-- which knows only Enum.AuctionHouseSortOrder, so a custom sort token through an Add*Column
-- builds a BLANK header; AddUnsortableColumnInternal builds the same header with the given text
-- and no sort order: a disabled button with no arrow).
AuctionHouseSortOrderState = { None = 1, PrimarySorted = 2, PrimaryReversed = 3, Sorted = 4, Reversed = 5 }
Enum = Enum or {}
Enum.AuctionHouseSortOrder = { Price = 0, Name = 1, Level = 2, Bid = 3, Buyout = 4, TimeRemaining = 5 }
AuctionHouseUtil = AuctionHouseUtil or {}
function AuctionHouseUtil.GetHeaderNameFromSortOrder(sortOrder)
    local E = Enum.AuctionHouseSortOrder
    if sortOrder == E.Price then return "Price"
    elseif sortOrder == E.Name then return "Item"
    elseif sortOrder == E.Bid then return "Bid"
    elseif sortOrder == E.Buyout then return "Buyout"
    end
    return ""
end

-- Blizzard_AuctionHouseTableBuilder.lua:877-913 (OnClick/Init/UpdateArrow/SetArrowState).
AuctionHouseTableHeaderStringMixin = {}
function AuctionHouseTableHeaderStringMixin:OnClick()
    self.owner:SetSortOrder(self.sortOrder)
    self:UpdateArrow()
end
function AuctionHouseTableHeaderStringMixin:Init(owner, headerText, sortOrder)
    self:SetText(headerText)
    local interactiveHeader = owner.RegisterHeader and sortOrder ~= nil
    self:SetEnabled(interactiveHeader and true or false)
    self.owner = owner
    self.sortOrder = sortOrder
    if interactiveHeader then
        owner:RegisterHeader(self)
        self:UpdateArrow()
    else
        self.Arrow:Hide()
    end
end
function AuctionHouseTableHeaderStringMixin:UpdateArrow()
    local state = self.owner:GetSortOrderState(self.sortOrder)
    self:SetArrowState(state)
end
function AuctionHouseTableHeaderStringMixin:SetArrowState(state)
    local S = AuctionHouseSortOrderState
    self.Arrow:SetShown(state == S.PrimarySorted or state == S.PrimaryReversed)
    if state == S.PrimarySorted then
        self.Arrow:SetTexCoord(0, 1, 1, 0)
    elseif state == S.PrimaryReversed then
        self.Arrow:SetTexCoord(0, 1, 0, 1)
    end
end
MOCK_TAB.tpl["AuctionHouseTableHeaderStringTemplate"] = {
    mixin = "AuctionHouseTableHeaderStringMixin",
    apply = function(f)
        local arrow = newTexture()
        arrow.SetShown = function(self, v) self._shown = v and true or false end
        arrow.SetTexCoord = function(self, ...) self._texCoord = { ... } end
        f.Arrow = arrow
        f:SetScript("OnClick", function(self) self:OnClick() end)
        -- a disabled button swallows the click, as the client's does
        f.Click = function(self, button)
            if not self._enabled then return end
            if self._onclick then self._onclick(self, button or "LeftButton") end
        end
    end,
}

MOCK_TAB.ownerIds, MOCK_TAB.nextOwnerId = {}, 0
local function ownerId(owner)
    if type(owner) ~= "table" then return nil end
    if not MOCK_TAB.ownerIds[owner] then
        MOCK_TAB.nextOwnerId = MOCK_TAB.nextOwnerId + 1
        MOCK_TAB.ownerIds[owner] = MOCK_TAB.nextOwnerId
    end
    return MOCK_TAB.ownerIds[owner]
end

local function newColumn(builder)
    local col = { kind = "AddColumn" }
    function col:ConstructHeader(kind, template, ...)
        -- the client's frame types are case-insensitive ("BUTTON"); the mock keys on "Button"
        local h = CreateFrame(kind:sub(1, 1):upper() .. kind:sub(2):lower(), nil, builder.headerContainer, template)
        self.headerFrame = h
        if h.Init then h:Init(...) end
        h:Show()
        builder.headers[#builder.headers + 1] = h
    end
    function col:ConstructCells(kind, template, ...)
        self.cellTemplate = template
        self.cellArgs = { n = select("#", ...), ... }
    end
    function col:GetHeaderFrame() return self.headerFrame end
    function col:SetFixedConstraints(width, padding) self.constraint, self.width, self.padding = "fixed", width, padding end
    function col:SetFillConstraints(coef, padding) self.constraint, self.fill, self.padding = "fill", coef, padding end
    function col:SetCellPadding(l, r) self.leftPad, self.rightPad = l, r end
    return col
end

-- Blizzard_AuctionHouseTableBuilder.lua:915-964.
function MOCK_NEW_TABLE_BUILDER(list)
    local b = { columns = {}, headers = {}, headerContainer = list:GetHeaderContainer() }
    local noop = function() end
    function b:AddColumn()
        local c = newColumn(self)
        self.columns[#self.columns + 1] = c
        return c
    end
    function b:Reset()
        for _, h in ipairs(self.headers) do h:Hide() end
        self.columns, self.headers = {}, {}
    end
    function b:SetHeaderContainer(c) self.headerContainer = c end
    function b:GetColumns() return self.columns end
    function b:AddColumnInternal(owner, sortOrder, cellTemplate, ...)
        local column = self:AddColumn()
        if sortOrder then
            local headerName = AuctionHouseUtil.GetHeaderNameFromSortOrder(sortOrder)
            column:ConstructHeader("BUTTON", "AuctionHouseTableHeaderStringTemplate", owner, headerName, sortOrder)
        end
        column:ConstructCells("FRAME", cellTemplate, owner, ...)
        return column
    end
    function b:AddUnsortableColumnInternal(owner, headerText, cellTemplate, ...)
        local column = self:AddColumn()
        column:ConstructHeader("BUTTON", "AuctionHouseTableHeaderStringTemplate", owner, headerText, nil)
        column:ConstructCells("FRAME", cellTemplate, owner, ...)
        return column
    end
    function b:AddFixedWidthColumn(owner, padding, width, l, r, sortOrder, cellTemplate, ...)
        local c = self:AddColumnInternal(owner, sortOrder, cellTemplate, ...)
        c.kind = "AddFixedWidthColumn"
        c:SetFixedConstraints(width, padding); c:SetCellPadding(l, r)
        return c
    end
    function b:AddFillColumn(owner, padding, coef, l, r, sortOrder, cellTemplate, ...)
        local c = self:AddColumnInternal(owner, sortOrder, cellTemplate, ...)
        c.kind = "AddFillColumn"
        c:SetFillConstraints(coef, padding); c:SetCellPadding(l, r)
        return c
    end
    function b:AddUnsortableFixedWidthColumn(owner, padding, width, l, r, headerText, cellTemplate, ...)
        local c = self:AddUnsortableColumnInternal(owner, headerText, cellTemplate, ...)
        c.kind = "AddUnsortableFixedWidthColumn"
        c:SetFixedConstraints(width, padding); c:SetCellPadding(l, r)
        return c
    end
    function b:AddUnsortableFillColumn(owner, padding, coef, l, r, headerText, cellTemplate, ...)
        local c = self:AddUnsortableColumnInternal(owner, headerText, cellTemplate, ...)
        c.kind = "AddUnsortableFillColumn"
        c:SetFillConstraints(coef, padding); c:SetCellPadding(l, r)
        return c
    end
    -- layout configuration the real builder takes and the harness does not model
    return setmetatable(b, { __index = function(_, k)
        if type(k) == "string" and (k:match("^Set") or k == "Arrange") then return noop end
        return nil
    end })
end

-- The list's columns as the builder holds them now (built, once, on first need), as plain data.
function MOCK_LIST_LAYOUT(list)
    local out = {}
    if not list or type(list.tableBuilderLayoutFunction) ~= "function" then return out end
    list:UpdateTableBuilderLayout()
    local tab = MOCK_FRAME_BY_NAME("AuctionFlipperTab")
    for i, c in ipairs(list.tableBuilder.columns) do
        local h = c.headerFrame
        local extra = {}
        local args = c.cellArgs or { n = 0 }
        for j = 2, args.n do extra[j - 1] = args[j] end
        local owner = h and h.owner
        out[i] = {
            kind = c.kind, constraint = c.constraint, padding = c.padding, size = c.width,
            leftPad = c.leftPad, rightPad = c.rightPad, cellTemplate = c.cellTemplate, extra = extra,
            headerText = h and h:GetText() or nil, sortOrder = h and h.sortOrder or nil,
            ownerId = ownerId(owner), cellOwnerId = ownerId(args[1]),
            ownerIsTab = owner ~= nil and tab ~= nil and rawequal(owner, tab),
        }
    end
    return out
end

-- Each column's header as a client user sees it: its text, whether it takes a click, its arrow.
function MOCK_LIST_HEADERS(list)
    local out = {}
    if not list or type(list.tableBuilderLayoutFunction) ~= "function" then return out end
    list:UpdateTableBuilderLayout()
    for i, c in ipairs(list.tableBuilder.columns) do
        local h = c.headerFrame
        local arrow = "none"
        if h.Arrow:IsShown() then
            local tc = h.Arrow._texCoord
            arrow = (tc and tc[3] == 1 and tc[4] == 0) and "sorted" or "reversed"
        end
        out[i] = { headerText = h:GetText(), enabled = h:IsEnabled() and true or false, arrow = arrow,
                   ownerId = ownerId(h.owner), sortOrder = h.sortOrder }
    end
    return out
end

-- The header whose text is `text`: its registered click (inert while disabled).
function MOCK_LIST_HEADER_CLICK(list, text)
    list:UpdateTableBuilderLayout()
    for _, c in ipairs(list.tableBuilder.columns) do
        local h = c.headerFrame
        if h and h:GetText() == text then
            local fired = h._enabled and true or false
            h:Click(h)
            return fired
        end
    end
    return nil
end

-- What the tab's owner of a list hands the cells and headers (Blizzard's cells ask their owner
-- for `GetAuctionHouseFrame`, its headers for RegisterHeader/SetSortOrder/GetSortOrderState).
function MOCK_LIST_OWNER_CONTRACT(list)
    list:UpdateTableBuilderLayout()
    local out = {}
    for i, c in ipairs(list.tableBuilder.columns) do
        local owner = c.headerFrame and c.headerFrame.owner
        local function isFn(k) return type(owner) == "table" and type(owner[k]) == "function" end
        out[i] = {
            registerHeader = isFn("RegisterHeader"), setSortOrder = isFn("SetSortOrder"),
            getSortOrderState = isFn("GetSortOrderState"), getAuctionHouseFrame = isFn("GetAuctionHouseFrame"),
            frameOk = isFn("GetAuctionHouseFrame") and rawequal(owner:GetAuctionHouseFrame(), AuctionHouseFrame) or false,
        }
    end
    return out
end

-- A /reload-less repaint of the layout, as `SetTableBuilderLayout` does on a shown list.
function MOCK_LIST_REBUILD(list)
    list._layoutDirty = true
    list:UpdateTableBuilderLayout()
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

-- ── ADR 0619: alpha readers ─────────────────────────────────────────────────────────────────
function MOCK_TAB_ALPHA(target)
    local f = resolveTarget(target)
    if not f then return nil end
    return f:GetAlpha()
end
function MOCK_TAB_ALPHA_CALLS(target)
    local f = resolveTarget(target)
    if not f then return nil end
    local out = {}
    for i, v in ipairs(f._alphaCalls) do out[i] = v end
    return out
end
-- every header button's alpha of a list, and its header container's alpha
function MOCK_LIST_HEADER_ALPHAS(list)
    local out = {}
    if not list or type(list.tableBuilderLayoutFunction) ~= "function" then return out end
    list:UpdateTableBuilderLayout()
    for i, c in ipairs(list.tableBuilder.columns) do
        out[i] = { alpha = c.headerFrame:GetAlpha(), calls = #c.headerFrame._alphaCalls,
                   half = (function() for _, v in ipairs(c.headerFrame._alphaCalls) do if v == 0.5 then return true end end return false end)() }
    end
    return out
end
"""


def install_tab_stand_ins(a: Addon) -> None:
    """Install the stand-in auction house frame on a booted modern client. Done at boot by
    `boot_ironledger_market` (the stand-ins are in `TAB_LUA`, the frame is created once here)."""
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


def list_headers(a: Addon, which: str = "flips") -> list:
    """Each column's header as the client shows it, in order: `{"headerText", "enabled",
    "arrow" (None | "sorted" | "reversed": Blizzard's arrow shown for PrimarySorted /
    PrimaryReversed only), "owner_id" (one id per distinct sort owner), "sortOrder"}`."""
    lst = _list(a, which)
    if lst is None:
        return []
    out = []
    for h in _rows(_to_py(a.g.MOCK_LIST_HEADERS(lst))):
        out.append({"headerText": h.get("headerText"), "enabled": bool(h.get("enabled")),
                    "arrow": None if h.get("arrow") == "none" else h.get("arrow"),
                    "owner_id": h.get("ownerId"), "sortOrder": h.get("sortOrder")})
    return out


def header_click(a: Addon, which: str, text: str, *, allow_disabled: bool = False) -> bool:
    """Click the column header reading `text`: its registered OnClick (the header mixin's
    `owner:SetSortOrder(sortOrder)` then its own arrow update). A disabled header swallows the
    click, as the client's does; unless `allow_disabled`, this asserts the header is enabled."""
    lst = _list(a, which)
    assert lst is not None, f"the {which} list was never created"
    fired = a.g.MOCK_LIST_HEADER_CLICK(lst, text)
    assert fired is not None, f"no {text!r} header on the {which} list"
    if not allow_disabled:
        assert fired, f"the {text!r} header on the {which} list is disabled"
    return bool(fired)


def rows_order(a: Addon, which: str = "flips") -> list:
    """The list's row keys, in list order."""
    return [e["rowKey"] for e in list_entries(a, which)]


def frame_shown(a: Addon, name: str):
    """Is the named frame shown (`IsShown`)? `name` is a frame's global name, or `"tab.<field>"` for
    a FontString held on the tab (`stateText`, ...). `None` when it does not exist."""
    if name.startswith("tab."):
        t = tab_frame(a)
        v = None if t is None else a.g.rawget(t, name[4:])
        return None if lua_type(v) != "table" or a.g.getmetatable(v) is not None and a.lua.eval(
            "function(v) local mt = getmetatable(v); return mt ~= nil and mt.__call ~= nil end")(v) else bool(v.IsShown(v))
    f = frame(a, name)
    return None if f is None else bool(f.IsShown(f))


def rebuild_list_layout(a: Addon, which: str) -> None:
    """Run the list's layout function again on a fresh builder (what `SetTableBuilderLayout`
    does on a shown list): the headers are rebuilt and re-read their sort state."""
    lst = _list(a, which)
    assert lst is not None
    a.g.MOCK_LIST_REBUILD(lst)


def owner_contract(a: Addon, which: str) -> list:
    """Per column: what the header's owner provides (`registerHeader`, `setSortOrder`,
    `getSortOrderState`, `getAuctionHouseFrame`) and whether its `GetAuctionHouseFrame()` answers
    the auction house frame (`frameOk`)."""
    lst = _list(a, which)
    return _rows(_to_py(a.g.MOCK_LIST_OWNER_CONTRACT(lst))) if lst is not None else []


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


def tab_fontstring_justify_h(a: Addon, field: str):
    """The `SetJustifyH` value of a FontString held on the tab (`stateText`, ...), or `None`
    when it never set one or does not exist."""
    j = a.g.MOCK_TAB_FS_JUSTIFY(field)
    return j if isinstance(j, str) else None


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


# ── ADR 0619: alpha, the list's ScrollBox pool, the scan phases ────────────────────────────────
def frame_alpha(a: Addon, target: str):
    """`GetAlpha()` of `target` (a frame's global name, or `"tab.<field>"` for a FontString held on
    the tab); 1 until something calls `SetAlpha`. `None` when the target does not exist."""
    v = a.g.MOCK_TAB_ALPHA(target)
    return v if isinstance(v, (int, float)) else None


def alpha_calls(a: Addon, target: str):
    """Every value `SetAlpha` was ever called with on `target`, in order (`None`: no such target)."""
    raw = a.g.MOCK_TAB_ALPHA_CALLS(target)
    return None if lua_type(raw) != "table" else _rows(_to_py(raw))


def header_alphas(a: Addon, which: str) -> list:
    """Per column header button of list `which`: `{"alpha", "calls", "half"}` (`half`: SetAlpha(0.5)
    was ever called on it)."""
    lst = _list(a, which)
    if lst is None:
        return []
    return _rows(_to_py(a.g.MOCK_LIST_HEADER_ALPHAS(lst)))


def scroll_parts(a: Addon, which: str) -> dict:
    """The alpha of list `which`'s ScrollBox container and ScrollBar, and whether SetAlpha(0.5) was
    ever called on either: `{"box", "bar", "box_half", "bar_half"}`."""
    lst = _list(a, which)
    assert lst is not None, f"the {which} list was never created"
    box, bar = lst.ScrollBox, lst.ScrollBar
    ever = a.lua.eval("function(f) for _, v in ipairs(f._alphaCalls) do if v == 0.5 then return true end end "
                      "return false end")
    return {"box": box.GetAlpha(box), "bar": bar.GetAlpha(bar),
            "box_half": bool(ever(box)), "bar_half": bool(ever(bar))}


def row_frames(a: Addon, which: str) -> list:
    """Every pooled line frame of list `which`'s ScrollBox, in pool order, as `{"rowKey", "alpha",
    "shown", "calls"}` (`shown`: acquired for an entry now; a released frame keeps its alpha;
    `calls`: every value SetAlpha was ever called with on it)."""
    lst = _list(a, which)
    if lst is None:
        return []
    return [{"rowKey": f.get("rowKey"), "alpha": f.get("alpha"), "shown": bool(f.get("shown")),
             "calls": _rows(f.get("calls"))}
            for f in _rows(_to_py(a.g.MOCK_SCROLLBOX_FRAMES(lst.ScrollBox)))]


def row_alphas(a: Addon, which: str) -> list:
    """The alpha of every row frame now showing an entry of list `which`, top to bottom."""
    return [f["alpha"] for f in row_frames(a, which) if f["shown"]]


def scroll_list(a: Addon, which: str, first_index: int) -> None:
    """Scroll list `which` so entry `first_index` (1-based) is its first visible row: the pooled
    frames are re-acquired for the new window and fire OnInitializedFrame."""
    a.g.MOCK_SCROLLBOX_SCROLL(_list(a, which).ScrollBox, first_index)


def set_list_capacity(a: Addon, which: str, n: int) -> None:
    """How many rows list `which` shows at once (default 8); takes effect at the next acquire."""
    a.g.MOCK_SCROLLBOX_CAPACITY(_list(a, which).ScrollBox, n)


def line_click(a: Addon, which: str, i: int, button: str = "LeftButton") -> bool:
    """Click the i-th (1-based) showing row frame of list `which` with `button`: the line's own
    OnClick (a left click on an enabled line selects its entry). False when no such frame."""
    return bool(a.g.MOCK_SCROLLBOX_LINE_CLICK(_list(a, which).ScrollBox, i, button))


# the scan phases, over the real Scan button and the real answer / abandon / close routes
def scan_button_press(a: Addon) -> None:
    """Press the on-screen Scan button (the tab's own)."""
    btn = frame(a, "AuctionFlipperScanButton")
    assert btn is not None, "the Scan button was never created"
    btn.Click(btn)


def scan_answered(a: Addon) -> None:
    """Deliver the auction house's answer to the outstanding scan and let its batches run."""
    from tests.ironledger_market_mock import fire_replicate_update, settle
    fire_replicate_update(a)
    settle(a)


def scan_abandoned(a: Addon) -> None:
    """Let the 60 s answer wait lapse with no answer (ADR 0475 D1)."""
    from tests.ironledger_market_mock import pass_time
    pass_time(a, 60)
