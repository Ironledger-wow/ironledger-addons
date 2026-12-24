"""Host-side specs for ADR 0376 D3 + D7, the held-link half: a link's tooltip is whole only once the item
it embeds (its product) has loaded, and a product the client refuses or never answers ends the link.

A held link is Ironledger_Capture's (`linkTooltips`) and its skip is recorded nowhere (ADR 0382 D10), so
these assert what follows from it: not stored, and not read again. The same rules for a walked item are
specced with `Ironledger_Walk` in `ironledger-game-data`. One `flush_tickers()` is one tick; a cached link is
stored only when a read equals the previous one.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon

BUILD = "69913"
RETRIEVING = "Retrieving item information"
LINK = "|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h[Sturdy Quarterstaff of Magic]|h|r"
ISTR = "item:4566::::::::16:1490:::1:12918"


def line(text, **kw):
    return {"leftText": text, **kw}


def nested(product_id, **kw):
    """The nested-block line measured on the beta (type 19, tooltipType 0, empty text)."""
    return {"leftText": "", "type": 19, "tooltipType": 0, "tooltipID": product_id, **kw}


def flush(a, n=1):
    for _ in range(n):
        a.flush_tickers()


def link_addon(lines, item_id=4566, link=LINK, cached=True, **kw):
    a = load_addon(client="forever", **kw)
    a.put_in_bag_link(0, 1, item_id, link)
    a.set_item_data_cached(item_id, cached)
    a.set_link_tooltip_data(link, lines)
    return a


def test_link_capture_requests_product_and_stores_only_when_cached():
    """[RED] A link naming an uncached product requests it (not the link's own item) and
    stores only once it is cached, block line stripped."""
    a = link_addon([line("Plans: X"), nested(200), line(RETRIEVING)])
    a.set_item_data_cached(200, False)
    a.login()
    flush(a, 6)
    assert a.item_load_requests() == [200]
    assert a.link_tooltips() is None
    a.set_item_data_cached(200, True)
    a.set_link_tooltip_data(LINK, [line("Plans: X"), nested(200), line("Helm"),
                                   line("Head")])
    flush(a, 4)
    assert a.link_tooltips(BUILD) == {ISTR: {1: {"left": "Plans: X"}, 2: {"left": "Helm"},
                                             3: {"left": "Head"}}}
    assert a.item_load_requests().count(200) == 1


def test_link_product_not_found_finishes_the_link_and_records_nothing():
    """[RED] A refused product finishes the link (never stored, not read again); ADR 0382
    D10: the 'not_found' skip is recorded nowhere."""
    a = link_addon([line("Plans: X"), nested(200), line(RETRIEVING)])
    a.set_item_data_cached(200, False)
    a.login()
    flush(a, 2)
    reads = a.link_reads(ISTR)
    a.item_data_load_result(200, False)
    flush(a, 40)
    assert "itemTooltipSkipped" not in a.db()   # ADR 0382 D10: a link's skip is not recorded
    assert a.link_tooltips() is None
    assert a.link_reads(ISTR) == reads


def test_link_product_never_answers_is_finished_at_tick_26_and_recorded_nowhere():
    """[RED] The product's clock applies to a link host: it is still read through tick 25 and
    finished on tick 26 (no further reads), never stored, and (ADR 0382 D10) its 'not_loaded'
    skip is recorded nowhere."""
    a = link_addon([line("Plans: X"), nested(200), line(RETRIEVING)])
    a.set_item_data_cached(200, False)
    a.login()
    flush(a, 5)
    early = a.link_reads(ISTR)
    flush(a, 20)
    assert a.link_reads(ISTR) > early          # still being read at tick 25
    flush(a)
    done_reads = a.link_reads(ISTR)
    flush(a, 15)
    assert a.link_reads(ISTR) == done_reads    # finished on tick 26: never read again
    assert a.link_tooltips() is None
    assert "itemTooltipSkipped" not in a.db()


def test_link_own_uncached_item_gets_no_not_loaded_timer():
    """[GUARD] A link's own item is never requested or timed out: it waits however long."""
    a = link_addon([line("Quarterstaff")], cached=False)
    a.login()
    flush(a, 40)
    assert "itemTooltipSkipped" not in a.db()
    assert a.link_reads(ISTR) == 0
    assert a.item_load_requests() == []
    a.set_item_data_cached(4566, True)
    flush(a, 2)
    assert list(a.link_tooltips(BUILD)) == [ISTR]


# -- D7 gate: Enum.TooltipDataType ----------------------------------------------------------------
def _assert_inert(a):
    a.login()
    flush(a, 5)
    assert a.item_load_requests() == []
    assert "linkTooltips" not in a.db()
    assert a.link_reads(ISTR) == 0
    assert a.error_handler_calls() == []
    assert a.char()["bags"]["containers"][0]["slots"][1]["link"] == LINK


def test_without_enum_tooltipdatatype_no_link_is_captured():
    """[RED] A client with no Enum.TooltipDataType captures no link."""
    _assert_inert(link_addon([line("Quarterstaff")], absent_api=("Enum.TooltipDataType",)))


@pytest.mark.parametrize("members", [{"Spell": 1}, {"Item": "0", "Spell": 1}],
                         ids=["no-item-member", "item-not-a-number"])
def test_enum_without_numeric_item_member_does_nothing(members):
    """[RED] The gate is Enum.TooltipDataType.Item being a number."""
    a = link_addon([line("Quarterstaff")])
    a.set_tooltip_data_enum(members)
    _assert_inert(a)
