"""ADR 0476 -- "The Vendor Flips window never checks bag space". RED phase (`red-phase`,
ADR 0139), authoring the orchestrator's ratified plan. The feature is a REMOVAL: today
the modern arm caps a commodity buy by free bag room and refuses an item result with no
room ("No bag space for this item."); after 0476 neither reads a bag.

Every [RED] below fails today because the bag rail is still present (a commodity is
capped or refused, an item result is not armed, the addon source still reads bags).
[GUARD] tests pass now and must stay green.
"""
from __future__ import annotations

from tests.auctionflipper_mock import (
    FLIPPER_ADDON,
    buy_button_enabled,
    buy_button_label,
    candidates,
    click_row,
    commodity_start_calls,
    fire_commodity_search_results_updated,
    fire_item_search_results_updated,
    last_action,
    modern_bid_calls,
    row_of,
    stage_commodity_search_results,
    stage_container_free_slots,
    stage_item_family,
    stage_item_search_results,
    state_line_text,
)
from tests.ironledger_market_mock import (
    boot_ironledger_market,
    link,
    replicate_row,
    request_and_answer,
    stage_item_info,
    stage_replicate_rows,
)

ITEM = 2589          # Linen Cloth, the measured commodity
HUNT = 2976          # Hunting Gloves, a non-commodity item


def _stage_candidate(a, item_id=ITEM, name="Linen Cloth", vendor_price=100,
                     scan_buyout=1, scan_count=1):
    item_link = link(item_id, name)
    stage_item_info(a, item_link, name=name, sell_price=vendor_price)
    stage_replicate_rows(a, [replicate_row(item_id, item_link=item_link,
                                           count=scan_count, buyout=scan_buyout)])
    request_and_answer(a)


def _answer_commodity(a, item_id, tiers):
    click_row(a, row_of(a, item_id))
    stage_commodity_search_results(a, item_id, tiers)
    fire_commodity_search_results_updated(a, item_id)


def _answer_item(a, item_id, results):
    click_row(a, row_of(a, item_id))
    stage_item_search_results(a, item_id, results)
    fire_item_search_results_updated(a, item_id)


def _press(a):
    a.g.AuctionFlipper.Execute()


def _ids(a):
    return [c.get("itemId") for c in candidates(a)]


# ── commodity sizing ignores bags ───────────────────────────────────────────────

def test_commodity_with_zero_free_bag_slots_sizes_to_every_profitable_unit():
    """[RED] vendor 100, zero free slots, no id-keyed item info, tier 40x12."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_container_free_slots(a, 0, 0)

    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000}])

    assert state_line_text(a) == "Press to get a quote for 12 at up to 40c each."
    assert buy_button_enabled(a) is True
    assert buy_button_label(a) == "Get quote"
    _press(a)
    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 12, "unitPrice": 40}]


def test_commodity_ignores_free_slots_below_the_profitable_count():
    """[RED] one free slot, stack 20, tier 40x30 -> all 30."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_item_info(a, ITEM, stack_count=20)
    stage_container_free_slots(a, 0, 1)

    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 30, "timeLeftSeconds": 1000}])
    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 30, "unitPrice": 40}]


def test_commodity_ignores_a_partial_stack_of_the_same_item():
    """[RED] zero free slots, a partial stack in the bag, tier 40x30 -> all 30."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_item_info(a, ITEM, stack_count=20)
    stage_container_free_slots(a, 0, 0)
    a.g.MOCK_SET_BAG_ITEM(0, 1, ITEM, 5, link(ITEM, "Linen Cloth"))

    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 30, "timeLeftSeconds": 1000}])
    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 30, "unitPrice": 40}]


def test_commodity_ignores_bag_family():
    """[RED] bag 0 no room (family 0), bag 1 ample but family 8, item family 0:
    quantity is still every profitable unit."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_item_info(a, ITEM, stack_count=20)
    stage_item_family(a, ITEM, 0)
    stage_container_free_slots(a, 0, 0, family=0)
    stage_container_free_slots(a, 1, 50, family=8)

    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 1000,
                                 "timeLeftSeconds": 1000}])
    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 1000, "unitPrice": 40}]


def test_money_still_caps_a_commodity_with_no_bag_staging():
    """[GUARD] money 880, vendor 100, tiers 40x10, 60x15, 120x5, no bags -> 18 @ 60."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=880)
    _stage_candidate(a, vendor_price=100)

    _answer_commodity(a, ITEM, [
        {"unitPrice": 40, "quantity": 10, "timeLeftSeconds": 1000},
        {"unitPrice": 60, "quantity": 15, "timeLeftSeconds": 1000},
        {"unitPrice": 120, "quantity": 5, "timeLeftSeconds": 1000},
    ])
    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 18, "unitPrice": 60}]


def test_press_after_bags_shrink_still_asks_for_every_profitable_unit():
    """[RED] bags ample at answer, then 0 free + a partial stack before the press."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_item_info(a, ITEM, stack_count=20)
    stage_container_free_slots(a, 0, 10)
    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 30, "timeLeftSeconds": 1000}])
    stage_container_free_slots(a, 0, 0)
    a.g.MOCK_SET_BAG_ITEM(0, 1, ITEM, 7, link(ITEM, "Linen Cloth"))

    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 30, "unitPrice": 40}]


# ── item results ignore bags ─────────────────────────────────────────────────────

def test_grouped_item_result_with_no_bag_room_is_armed_and_bought():
    """[RED] Minor Wizard Oil, money 2706, 0 free in bags 0 and 1, one grouped result."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=2706)
    _stage_candidate(a, 20744, "Minor Wizard Oil", 500)
    stage_item_info(a, 20744, stack_count=1)
    stage_container_free_slots(a, 0, 0)
    stage_container_free_slots(a, 1, 0)

    _answer_item(a, 20744, [
        {"auctionID": 48809850, "buyoutAmount": 200, "quantity": 144, "timeLeft": 1},
    ])

    assert buy_button_enabled(a) is True
    assert buy_button_label(a) == "Buy"
    assert state_line_text(a) == "Press to buy for 2s 0c."
    _press(a)
    assert modern_bid_calls(a) == [{"auctionID": 48809850, "amount": 200}]


def test_uncached_item_with_ten_free_slots_is_armed_and_bought():
    """[RED] no id-keyed item info (an uncached item): the result is still armed."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, 3200, "Uncached Thing", 500)
    stage_container_free_slots(a, 0, 10)

    _answer_item(a, 3200, [
        {"auctionID": 700001, "buyoutAmount": 200, "quantity": 1, "timeLeft": 1},
    ])

    assert buy_button_enabled(a) is True
    _press(a)
    assert modern_bid_calls(a) == [{"auctionID": 700001, "amount": 200}]


def test_uncached_commodity_with_no_id_keyed_info_is_sized_to_every_unit():
    """[RED] the commodity twin: no id-keyed item info, tier 40x12 -> 12."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)
    stage_container_free_slots(a, 0, 10)

    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000}])
    _press(a)

    assert commodity_start_calls(a) == [{"itemID": ITEM, "quantity": 12, "unitPrice": 40}]


# ── what still refuses and retires ───────────────────────────────────────────────

def test_unaffordable_item_result_stays_on_the_board_and_names_the_limit():
    """[GUARD] money 150, vendor 500, buyout 200 -> disabled, no bid, row stays."""
    a = boot_ironledger_market(client="forever", with_flipper=True, money=150)
    _stage_candidate(a, 3101, "Plain Item", 500)

    _answer_item(a, 3101, [
        {"auctionID": 500002, "buyoutAmount": 200, "quantity": 1, "timeLeft": 1},
    ])

    assert buy_button_enabled(a) is False
    _press(a)
    assert modern_bid_calls(a) == []
    assert last_action(a) == {"ok": False, "reason": "unaffordable", "itemId": 3101}
    assert 3101 in _ids(a)


def test_item_result_at_or_above_vendor_retires_the_row_even_with_no_bags():
    """[GUARD] vendor 700, buyout 750, no bag staging -> row retired, no bid."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, HUNT, "Hunting Gloves", 700, scan_buyout=600)

    _answer_item(a, HUNT, [
        {"auctionID": 1, "buyoutAmount": 750, "quantity": 1, "timeLeft": 1},
    ])

    assert HUNT not in _ids(a)
    _press(a)
    assert modern_bid_calls(a) == []


def test_commodity_with_every_tier_at_or_above_vendor_retires_the_row():
    """[GUARD] every tier >= vendor -> row retired, nothing started."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    _stage_candidate(a, vendor_price=100)

    _answer_commodity(a, ITEM, [
        {"unitPrice": 100, "quantity": 10, "timeLeftSeconds": 1000},
        {"unitPrice": 150, "quantity": 10, "timeLeftSeconds": 1000},
    ])

    assert ITEM not in _ids(a)
    _press(a)
    assert commodity_start_calls(a) == []


# ── no bag read anywhere ─────────────────────────────────────────────────────────

def test_addon_source_contains_no_bag_space_logic():
    """[RED] 7a: the flipper source names no bag-space copy, helper or API."""
    src = FLIPPER_ADDON.read_text(encoding="utf-8")
    for needle in ("No bag space", "bag space", "computeBagCap", "GetContainerNumFreeSlots"):
        assert needle not in src, needle


def _install_free_slot_counter(a):
    a.lua.execute("""
        BAG_READS = 0
        local orig = C_Container.GetContainerNumFreeSlots
        C_Container.GetContainerNumFreeSlots = function(...)
            BAG_READS = BAG_READS + 1
            return orig(...)
        end
    """)


def test_a_full_click_answer_press_flow_reads_no_container_free_slots():
    """[RED] 7b: an item flow and a commodity flow call GetContainerNumFreeSlots 0
    times (the counter is installed after boot and board staging)."""
    a = boot_ironledger_market(client="forever", with_flipper=True)
    item_link = link(HUNT, "Hunting Gloves")
    stage_item_info(a, item_link, name="Hunting Gloves", sell_price=700)
    comm_link = link(ITEM, "Linen Cloth")
    stage_item_info(a, comm_link, name="Linen Cloth", sell_price=100)
    stage_replicate_rows(a, [
        replicate_row(HUNT, item_link=item_link, count=1, buyout=600),
        replicate_row(ITEM, item_link=comm_link, count=1, buyout=1),
    ])
    request_and_answer(a)
    stage_container_free_slots(a, 0, 10)
    _install_free_slot_counter(a)

    _answer_item(a, HUNT, [
        {"auctionID": 1, "buyoutAmount": 600, "quantity": 1, "timeLeft": 1},
    ])
    _press(a)
    _answer_commodity(a, ITEM, [{"unitPrice": 40, "quantity": 12, "timeLeftSeconds": 1000}])
    _press(a)

    assert a.g.BAG_READS == 0
    assert modern_bid_calls(a), "arrange: the item flow must have run"
    assert commodity_start_calls(a), "arrange: the commodity flow must have run"
