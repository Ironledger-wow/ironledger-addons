"""One item-id-from-link parser per addon (the house rule: duplication is a bug).

Ironledger_Capture parsed an item id out of an item hyperlink inline in ten places across six
files, and Ironledger_Market in two (the foundation and its AuctionFlipper feature). Each addon
now has ONE parser and every other site calls it:

  * Ironledger_Capture: `ns.itemIdFromLink(link)`, defined in `Ironledger_Capture.lua` and
    published on the addon namespace. nil for a non-string, a secret value, or a string with
    no `|Hitem:<digits>`; else the id as a number.
  * Ironledger_Market: the foundation's own `itemIdFromLink`; the AuctionFlipper feature reads
    item ids from the foundation's API and parses no link itself.

An item STRING (`item:123:...`, no `|H`) is a different input; the core file's walk that
anchors on `^item:` keeps its own match and is not counted here.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import addon_dir, load_addon

LUA_DIR = addon_dir()
MS_DIR = LUA_DIR.parent / "Ironledger_Market"
LINK = "|cff1eff00|Hitem:2589::::::::6:::::::::|h[Linen Cloth]|h|r"

# An inline link parse: a `:match("...item:(%d+)")` whose pattern is not anchored on `^item:`.
_INLINE = re.compile(r"""match\(\s*["'](?!\^)[^"']*item:\(%d\+\)""")


def _ns(link):
    return load_addon(client="forever").ns_call("itemIdFromLink", link)


def test_a_link_answers_its_item_id():
    assert _ns(LINK) == 2589


def test_a_chat_line_carrying_a_link_answers_the_links_id():
    assert _ns("You receive loot: " + LINK + "x2.") == 2589


def test_non_links_answer_nil():
    for value in (None, 42, "", "[Linen Cloth]", "|Henchant:7418|h[Minor Health]|h",
                  "item:2589:0:0"):
        assert _ns(value) is None, value


def test_a_secret_value_answers_nil_without_raising():
    a = load_addon(client="forever")
    assert a.ns_call("itemIdFromLink", a.g.MOCK.SECRET_VALUE) is None
    assert a.error_handler_calls() == []


def _sources(folder):
    return {p.relative_to(folder).as_posix(): p.read_text()
            for p in sorted(folder.rglob("*.lua")) if "Libs/" not in p.as_posix()}


def test_ironledger_capture_has_one_inline_parse_and_it_is_the_helper():
    sources = _sources(LUA_DIR)
    hits = {name: len(_INLINE.findall(text)) for name, text in sources.items()}
    assert {n: c for n, c in hits.items() if c} == {"Ironledger_Capture.lua": 1}
    assert re.search(r"\bns\.itemIdFromLink\s*=", sources["Ironledger_Capture.lua"])


def test_the_ledgers_call_the_shared_helper():
    sources = _sources(LUA_DIR)
    for name in ("DisenchantLedger.lua", "Durability.lua", "QuestLedger.lua", "VendorLedger.lua",
                 "LootLedger.lua", "LootRolls.lua"):
        assert "ns.itemIdFromLink(" in sources[name], name


def test_ironledger_market_has_one_inline_parse_in_the_foundation():
    sources = _sources(MS_DIR)
    hits = {name: len(_INLINE.findall(text)) for name, text in sources.items()}
    assert {n: c for n, c in hits.items() if c} == {"Ironledger_Market.lua": 1}
    assert re.search(r"local function itemIdFromLink", sources["Ironledger_Market.lua"])
    assert not re.search(r"local function itemIdFromLink", sources["Features/AuctionFlipper.lua"])
