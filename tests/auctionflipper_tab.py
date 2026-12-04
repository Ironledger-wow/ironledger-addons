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

Reading what is on the tab goes through the accessors at the foot of this module. The tab
frame is `AuctionFlipperTab`; the two lists are `AuctionFlipperFlipsList` and
`AuctionFlipperCantAffordList`; the buttons keep `AuctionFlipperScanButton` and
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
    "button_template", "tab_texts_under_tab",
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
MOCK_TAB.tpl["AuctionHouseTableCellItemDisplayTemplate"] = {}
MOCK_TAB.tpl["AuctionHouseTableCellQuantityTemplate"] = {}
MOCK_TAB.tpl["AuctionHouseTableMoneyDisplayTemplate"] = {
    mixin = "AuctionHouseTablePriceDisplayMixin",
    apply = function(f) f.MoneyDisplay = newMoneyDisplay() end,
}

-- XML-declared virtual templates (the loader in Python calls this per declaration)
function MOCK_REGISTER_TEMPLATE(name, inherits, mixin)
    MOCK_TAB.tpl[name] = { inherits = inherits, mixin = mixin }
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
end

-- A client that cached an item by its link answers `GetItemInfo(itemID)` for it too (the
-- flipper asks by id, the fixtures stage by link). An id staged by `stage_item_name` wins.
if C_Item and C_Item.GetItemInfo then
    local baseGetItemInfo = C_Item.GetItemInfo
    C_Item.GetItemInfo = function(id)
        if type(id) == "number" and MOCK.itemInfoFull[id] == nil then
            for k, row in pairs(MOCK.itemInfoFull) do
                if type(k) == "string" and type(row) == "table" and type(row.link) == "string"
                   and tonumber(row.link:match("Hitem:(%d+)")) == id then
                    return baseGetItemInfo(k)
                end
            end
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
    for _, name in ipairs({ "AuctionFlipperFlipsList", "AuctionFlipperCantAffordList" }) do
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
            a.g.MOCK_REGISTER_TEMPLATE(name, a.lua.table_from(inherits), el.get("mixin"))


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


def flip_slash(a: Addon) -> bool:
    return bool(a.g.MOCK_RUN_SLASH("/flip"))


# ── the lists ─────────────────────────────────────────────────────────────────────────────────
_LIST_NAMES = {"flips": "AuctionFlipperFlipsList", "cant_afford": "AuctionFlipperCantAffordList"}


def list_frames(a: Addon) -> dict:
    return {k: frame(a, n) for k, n in _LIST_NAMES.items()}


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
def gsc(copper: int) -> str:
    """`1g 40s 0c`, `50s 0c`, `5c`: the text a money display reads for an amount of copper."""
    copper = int(copper)
    if copper >= 10000:
        return f"{copper // 10000}g {(copper % 10000) // 100}s {copper % 100}c"
    if copper >= 100:
        return f"{copper // 100}s {copper % 100}c"
    return f"{copper}c"
