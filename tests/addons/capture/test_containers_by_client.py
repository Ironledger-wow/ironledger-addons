"""Host-side specs for ADR 0333: a container is filed where the client keeps it.

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on what it writes to `Ironledger_CaptureDB["bags"]` /
`["bank"]`: `captureBags`/`captureBank`/`buildConsumableCache` read the client's own
numbering (a live read of `Enum.BagIndex` + `NUM_TOTAL_EQUIPPED_BAG_SLOTS`, D1/D2/D3) and the
`BANK_TABS_CHANGED` bank trigger (D8).
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# ═══════════════════════════════════════════════════════════════════════════════════
# Modern arm (Forever) — D1/D2/D3
# ═══════════════════════════════════════════════════════════════════════════════════
def test_modern_arm_carries_backpack_through_reagent_bag_0_to_5():
    """[RED] D1/D2 headline fix: on the modern arm, containers 0..5 (backpack, four
    bags, the profession/reagent bag) are ALL captured as CARRIED inventory in one
    login."""
    a = load_addon(client="forever")
    for bag in range(0, 6):
        item_id = 3000 + bag
        a.g.MOCK_SET_BAG_ITEM(bag, 1, item_id, 1, f"|Hitem:{item_id}|h[Item{bag}]|h")
    a.login()
    bags = a.char()["bags"]
    assert set(bags["containers"].keys()) == {0, 1, 2, 3, 4, 5}
    assert bags["containers"][5]["slots"][1]["id"] == 3005
    assert bags["items"] == {3000: 1, 3001: 1, 3002: 1, 3003: 1, 3004: 1, 3005: 1}


def test_modern_arm_reagent_bag_captured_under_bags_and_main_grid_never_leaks_into_bags():
    """[RED] D2 headline fix + adjacent boundary: the reagent bag (5) lands under
    bags, and the very next container (6, the bank's own main grid — one above
    `NUM_TOTAL_EQUIPPED_BAG_SLOTS`) never leaks into bags by an off-by-one.

    DEVIATION: the plan's exact I/O compares the slot dict via `== {"id":.., "n":..,
    "link": None}`; a `MOCK_SET_BAG_ITEM` call with no hyperlink arg leaves the Lua
    table's `link` key genuinely ABSENT (Lua tables can't hold a stored nil), not
    present-with-`None` — so decomposed into per-field asserts via `.get("link")`,
    which is meaningful both before and after the green phase."""
    a = load_addon(client="forever")
    a.g.MOCK_SET_BAG_ITEM(5, 1, 2450, 4, None)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2770, 20, None)
    a.fire("BAG_UPDATE_DELAYED")
    bags = a.char()["bags"]
    assert 5 in bags["containers"]
    slot = bags["containers"][5]["slots"][1]
    assert slot["id"] == 2450
    assert slot["n"] == 4
    assert slot.get("link") is None
    assert bags["containers"][5]["size"] == 1
    assert 6 not in bags["containers"]


def test_modern_empty_reagent_bag_slot_omitted_from_bags():
    """[GUARD] D2 boundary: an unbought profession bag slot behaves like any empty
    bag ("An empty slot reports 0 slots and is skipped") — true both arms, since a
    0-slot container is skipped by `snapshotContainers` regardless of which set it
    walks."""
    a = load_addon(client="forever")  # bag 5 never stocked -> reports 0 slots
    a.fire("BAG_UPDATE_DELAYED")
    assert 5 not in a.char()["bags"].get("containers", {})


def test_modern_arm_bank_captures_only_enum_named_character_bank_tabs():
    """[RED] D1/D3: on the modern arm, the bank set is exactly the containers
    `Enum.BagIndex` names `CharacterBankTab_N` (main grid + a bought bag slot), read
    through the same `C_Container` calls.

    DEVIATION: the plan's literal arrangement (stage only 6 and 7) already passes
    UNMODIFIED — both 6 and 7 also sit inside today's hardcoded legacy bank range
    (5..11), so it can't fail for the missing feature. Also staging the reagent bag
    (5, which the legacy arm WOULD bank but the modern arm must not) makes the
    'ONLY enum-named tabs' claim in this test's own name actually load-bearing."""
    a = load_addon(client="forever")
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2840, 5, "|Hitem:2840|h[Copper Ore]|h")
    a.g.MOCK_SET_BAG_ITEM(7, 1, 4496, 1, "|Hitem:4496|h[Small Brown Pouch]|h")
    a.g.MOCK_SET_BAG_ITEM(5, 1, 9999, 1, None)  # reagent bag: legacy banks it, modern must not
    a.fire("BANKFRAME_OPENED")
    bank = a.char()["bank"]
    assert set(bank["containers"].keys()) == {6, 7}
    assert bank["containers"][6]["slots"][1]["id"] == 2840
    assert bank["containers"][7]["slots"][1]["id"] == 4496


def test_modern_arm_bank_excludes_reagent_bag_and_reaches_past_legacy_ceiling():
    """[RED] D2/D3 boundary that is also load-bearing for the contract: the reagent
    bag (container 5) must NEVER appear in the bank set on the modern arm even
    though the legacy list would have banked it, and a bank tab past the legacy
    ceiling of 11 (container 12, `CharacterBankTab_7`) IS captured — the eight
    purchasable slots are covered with no further code."""
    a = load_addon(client="forever")
    a.g.MOCK_SET_BAG_ITEM(5, 1, 7005, 4, "|Hitem:7005|h[Herb]|h")       # ReagentBag
    a.g.MOCK_SET_BAG_ITEM(12, 1, 7012, 1, "|Hitem:7012|h[Bag]|h")       # CharacterBankTab_7
    a.fire("BAG_UPDATE_DELAYED")     # drives captureBags + captureBank (no-ops, bank closed)
    a.fire("BANKFRAME_OPENED")
    assert 5 not in a.char()["bank"]["containers"]
    assert a.char()["bags"]["containers"][5]["slots"][1]["id"] == 7005
    assert a.char()["bank"]["containers"][12]["slots"][1]["id"] == 7012


def test_modern_arm_bank_never_reads_keyring_container_minus1():
    """[RED] D3/D4 out-of-scope boundary that must not misbehave: -1 is the keyring
    on the modern arm and must never be read from `captureBank`."""
    a = load_addon(client="forever")
    a.fire("BANKFRAME_OPENED")
    a.g.MOCK_SET_BAG_ITEM(-1, 1, 6948, 1, None)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2770, 48, None)
    a.fire("PLAYERBANKSLOTS_CHANGED")
    assert -1 not in a.char()["bank"]["containers"]
    assert 6 in a.char()["bank"]["containers"]


def test_modern_arm_bank_omits_many_unbought_charbanktab_slots():
    """[GUARD] D3 'many empty' boundary: seven consecutive empty `CharacterBankTab`
    entries (8..14) must all be skipped, not just a single empty one — true both
    arms (containers 8-14 are never stocked, so they report 0 slots and are
    skipped regardless of which set is walked)."""
    a = load_addon(client="forever")
    a.fire("BANKFRAME_OPENED")
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2770, 48, None)
    a.g.MOCK_SET_BAG_ITEM(7, 1, 4496, 1, None)
    # containers 8..14 never staged -> report 0 slots.
    a.fire("PLAYERBANKSLOTS_CHANGED")
    assert set(a.char()["bank"]["containers"]) == {6, 7}


def test_modern_arm_bank_boundary_bank_tab_9_included_account_bank_tab_1_excluded():
    """[RED] D3/D4 min/max off-by-one at the exact `CharacterBankTab_9` /
    `AccountBankTab_1` seam. Both containers report real, non-empty content, so
    only a correct NAME-based filter (not a numeric range guess that happens to
    end near 14) can pass this."""
    a = load_addon(client="forever")
    a.fire("BANKFRAME_OPENED")
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2770, 1, None)
    a.g.MOCK_SET_BAG_ITEM(14, 1, 1111, 1, None)  # CharacterBankTab_9
    a.g.MOCK_SET_BAG_ITEM(15, 1, 2222, 1, None)  # AccountBankTab_1 — deliberately non-empty
    a.fire("PLAYERBANKSLOTS_CHANGED")
    assert 14 in a.char()["bank"]["containers"]
    assert 15 not in a.char()["bank"]["containers"]


def test_modern_arm_bank_section_absent_until_bank_frame_opens():
    """[GUARD] the `bankOpen` gate applies unchanged to the modern arm — an easy
    regression if the new arm bypassed the existing guard."""
    a = load_addon(client="forever")  # bank never opened
    a.fire("BAG_UPDATE_DELAYED")
    assert a.char().get("bank") is None


def test_arm_selection_and_carried_bank_sets_are_a_live_read_not_hardcoded_forever_numbers():
    """[RED] D2/D3 genericity: forces an implementation to actually walk
    `Enum.BagIndex` / read `NUM_TOTAL_EQUIPPED_BAG_SLOTS` LIVE, rather than
    hardcoding Forever's measured 5 / 6..14 — an implementation that hardcodes
    'container 6 is the bank' or '0..5' would pass every other test in this suite
    (all use Forever's real numbers) while failing this one."""
    a = load_addon()  # synthesize a hypothetical client numbering on top
    a.g.Enum.BagIndex.CharacterBankTab_1 = 106
    a.g.NUM_TOTAL_EQUIPPED_BAG_SLOTS = 5
    a.g.MOCK_SET_BAG_ITEM(5, 1, 2450, 4, None)
    a.g.MOCK_SET_BAG_ITEM(106, 1, 9999, 1, None)
    a.fire("BANKFRAME_OPENED")
    a.fire("PLAYERBANKSLOTS_CHANGED")
    a.fire("BAG_UPDATE_DELAYED")
    assert 5 in a.char()["bags"]["containers"]
    assert a.char()["bags"]["containers"][5]["slots"][1]["id"] == 2450
    assert 106 in a.char()["bank"]["containers"]
    assert a.char()["bank"]["containers"][106]["slots"][1]["id"] == 9999
    assert 6 not in a.char().get("bank", {}).get("containers", {})


def test_consumable_cache_scans_reagent_bag_and_never_scans_keyring():
    """[RED] D2/D3 shared fix in `buildConsumableCache`: the cache build walks the same
    carried set, so it walks the profession bag and never treats the keyring as a bag.

    Observed at the cache build itself (which item ids it asks `C_Item.GetItemSpell` about),
    not through the consumables ledger (ADR 0352 moved that to the player's own cast, so
    this walk-set pin stays a direct probe of the lookup seam)."""
    a = load_addon(client="forever")
    a.lua.execute(
        """
        PROBE_ITEM_SPELL_ASKED = {}
        local base = C_Item.GetItemSpell
        C_Item.GetItemSpell = function(itemID)
            PROBE_ITEM_SPELL_ASKED[itemID] = true
            return base(itemID)
        end
        """
    )
    a.g.MOCK_SET_BAG_ITEM(0, 1, 2589, 1, "|Hitem:2589:0:0:0:0:0:0:0:60|h[Linen Cloth]|h|r")
    a.g.MOCK_SET_BAG_ITEM(5, 1, 13446, 1,
                          "|Hitem:13446:0:0:0:0:0:0:0:60|h[Major Healing Potion]|h|r")
    a.g.MOCK_SET_ITEM_SPELL_MODERN(13446, 17534, "Major Healing Potion")
    a.g.MOCK_SET_BAG_ITEM(-1, 1, 6948, 1, None)
    a.g.MOCK_SET_ITEM_SPELL_MODERN(6948, 8690, "Hearthstone")
    a.bag_update()
    asked = set(a.g.PROBE_ITEM_SPELL_ASKED.keys())
    assert 2589 in asked        # the walk ran at all (backpack)
    assert 13446 in asked       # the profession bag slot, container 5
    assert 6948 not in asked    # the keyring, container -1
    assert a.error_handler_calls() == []


# ═══════════════════════════════════════════════════════════════════════════════════
# Stateful (Forever) — sequencing / timing / recovery
# ═══════════════════════════════════════════════════════════════════════════════════
def test_forever_login_carries_reagent_bag_into_bags_not_bank():
    """[RED] D2 + D1 precondition: on the modern arm, container 5 (the
    profession/reagent bag slot) is captured under bags, never bank, from the
    very first login — the headline defect this ADR fixes, proven at the addon's
    own output before any bank visit even happens.

    DEVIATION: decomposed the container-5 dict-equality check via `.get("link")`
    (see the harness's nil-hyperlink-elision note above)."""
    a = load_addon(client="forever")
    a.g.MOCK_SET_BAG_ITEM(0, 1, 2840, 20, None)
    a.set_bag_size(5, 4)
    a.g.MOCK_SET_BAG_ITEM(5, 1, 765, 4, None)
    a.login()
    bags = a.char()["bags"]
    assert bags["items"] == {2840: 20, 765: 4}
    container5 = bags["containers"][5]
    assert container5["size"] == 4
    assert container5["slots"][1]["id"] == 765
    assert container5["slots"][1]["n"] == 4
    assert container5["slots"][1].get("link") is None
    assert a.char().get("bank") is None  # bank never opened this session
    assert a.db()["v"] == SCHEMA_VERSION  # no version bump, D5


def test_forever_bankframe_opened_zero_slot_then_delayed_recapture_gets_full_grid():
    """[GUARD] D8-adjacent timing: the pre-existing 0.3s `C_Timer.After` re-capture
    (unchanged by this ADR) must still fire correctly on the modern arm, exactly
    reproducing the measured real-client sequence where the main grid (container
    6) reports 0 slots at `BANKFRAME_OPENED` and 48 a beat later."""
    a = load_addon(client="forever")
    a.login()
    # Container 6 unset (default size 0) -- the just-opened, not-yet-populated main grid.
    a.fire("BANKFRAME_OPENED")
    assert 6 not in a.char()["bank"]["containers"]
    a.set_bag_size(6, 48)
    a.g.MOCK_SET_BAG_ITEM(6, 10, 6948, 1,
                          "|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r")
    a.flush_timers()
    bank = a.char()["bank"]
    assert bank["containers"][6] == {
        "size": 48,
        "slots": {10: {"id": 6948, "n": 1,
                       "link": "|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r"}},
    }
    assert bank["items"] == {6948: 1}


def test_forever_bank_tabs_changed_retriggers_capture_while_open():
    """[RED] D8: `BANK_TABS_CHANGED` is wired as a bank-capture trigger under the
    `bankOpen` gate, so the main grid's true size lands as soon as that event
    fires — not only via the 0.3s timer.

    DEVIATION: decomposed the container-6 dict-equality check via `.get("link")`."""
    a = load_addon(client="forever")
    a.login()
    a.fire("BANKFRAME_OPENED")  # bankOpen becomes true; container 6 still 0 slots
    assert 6 not in a.char()["bank"]["containers"]
    a.set_bag_size(6, 48)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2840, 5, None)
    a.fire("BANK_TABS_CHANGED")  # deliberately WITHOUT flush_timers()
    bank = a.char()["bank"]
    assert 6 in bank["containers"]
    container6 = bank["containers"][6]
    assert container6["size"] == 48
    assert container6["slots"][1]["id"] == 2840
    assert container6["slots"][1]["n"] == 5
    assert container6["slots"][1].get("link") is None
    assert a.is_event_registered("BANK_TABS_CHANGED") is True


def test_forever_bank_tabs_changed_noop_when_bank_closed():
    """[GUARD] D8's trigger respects the SAME `bankOpen` gate as every other bank
    trigger — firing it while the bank frame is closed must not write anything,
    exactly like `PLAYERBANKSLOTS_CHANGED` today."""
    a = load_addon(client="forever")
    a.login()  # bank never opened; bankOpen stays false
    a.set_bag_size(6, 48)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2840, 5, None)
    a.fire("BANK_TABS_CHANGED")
    assert a.char().get("bank") is None


def test_forever_playerbankslots_changed_double_fire_is_idempotent():
    """[GUARD] The measured real client fires `PLAYERBANKSLOTS_CHANGED` twice in the
    same second during a bank visit; two captures of an UNCHANGED container state
    must converge to the same result, never double-count quantities or duplicate
    slot rows."""
    a = load_addon(client="forever")
    a.login()
    a.fire("BANKFRAME_OPENED")
    a.set_bag_size(6, 48)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2840, 5, None)
    a.g.MOCK_SET_BAG_ITEM(6, 2, 2589, 3, None)
    a.fire("PLAYERBANKSLOTS_CHANGED")
    a.fire("PLAYERBANKSLOTS_CHANGED")  # no mock state change in between
    bank = a.char()["bank"]
    assert bank["items"] == {2840: 5, 2589: 3}
    assert len(bank["containers"][6]["slots"]) == 2


def test_forever_bank_close_then_reopen_drops_stale_container_from_savedvariables():
    """[GUARD] Restore/recover: closing and reopening the bank on a later visit
    where a container has become unreadable (its size regresses to 0) must not
    leave stale contents from the earlier visit sitting in the in-memory
    SavedVariables section."""
    a = load_addon(client="forever")
    a.login()
    a.fire("BANKFRAME_OPENED")
    a.set_bag_size(6, 48)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2840, 5, None)
    a.set_bag_size(7, 6)
    a.g.MOCK_SET_BAG_ITEM(7, 1, 2592, 2, None)  # a bought bag slot
    a.fire("PLAYERBANKSLOTS_CHANGED")
    assert set(a.char()["bank"]["containers"].keys()) == {6, 7}

    a.fire("BANKFRAME_CLOSED")
    a.set_bag_size(7, 0)  # container 7 becomes unreadable on the next visit
    a.fire("BANKFRAME_OPENED")

    assert set(a.char()["bank"]["containers"].keys()) == {6}


def test_forever_bought_bank_bag_slot_appears_on_next_capture_with_no_new_trigger():
    """[GUARD, not RED — see docstring] Consequence claim: 'the eight bag slots are
    covered when they are bought, with no further change' — an existing,
    already-wired trigger must pick up a mid-session bag-slot purchase.

    RED-vs-GUARD determination (plan asked to report which, and why): this passes
    UNMODIFIED today. Container 7 (the bought bag slot in this scenario) already
    sits inside today's hardcoded legacy bank range (5..11) — the SAME coincidence
    the ADR's own Context table calls out for container 6 ("bank, correctly, by
    coincidence of the legacy range"). So the sequencing property under test
    (an existing trigger re-walks the FULL set on every capture, picking up a
    newly-bought slot with no new code) already holds for the legacy arm too, and
    survives unchanged once the modern arm's own `CharacterBankTab_2` mapping
    takes over container 7. Kept as a GUARD, not weakened otherwise.

    DEVIATION: decomposed the container-7 dict-equality check via `.get("link")`."""
    a = load_addon(client="forever")
    a.login()
    a.fire("BANKFRAME_OPENED")
    a.set_bag_size(6, 48)
    a.g.MOCK_SET_BAG_ITEM(6, 1, 2840, 5, None)
    a.fire("PLAYERBANKSLOTS_CHANGED")
    assert set(a.char()["bank"]["containers"].keys()) == {6}  # 7 unbought, default 0 size

    # Simulate the purchase.
    a.set_bag_size(7, 6)
    a.g.MOCK_SET_BAG_ITEM(7, 1, 2592, 5, None)
    a.fire("PLAYERBANKSLOTS_CHANGED")  # the EXISTING trigger, not BANK_TABS_CHANGED

    bank = a.char()["bank"]
    assert set(bank["containers"].keys()) == {6, 7}
    c7 = bank["containers"][7]
    assert c7["size"] == 6
    assert c7["slots"][1]["id"] == 2592
    assert c7["slots"][1]["n"] == 5
    assert c7["slots"][1].get("link") is None
    assert bank["containers"][6]["slots"][1]["id"] == 2840  # unchanged in the same read


def test_forever_arm_selection_survives_reload():
    """[RED] Restore/recover: a `/reload` re-executes the addon's file-load-time
    code from scratch while world state (`MOCK`, `Enum`, `NUM_TOTAL_EQUIPPED_BAG_
    SLOTS`) persists — the modern arm must be re-derived identically, not
    silently falling back to the legacy (empty-here, on Forever) container set.

    DEVIATION: the plan's literal arrangement stages only container 6, which sits
    inside BOTH the legacy and modern bank sets — passing identically whichever
    arm runs, so it cannot fail for the missing feature. Also staging the
    reagent bag (5, exclusively MODERN-arm-carried) makes 'the same arm, not a
    reload-induced fallback' the property actually under test."""
    a = load_addon(client="forever")
    a.login()
    a.fire("BANKFRAME_OPENED")
    a.g.MOCK_SET_BAG_ITEM(6, 1, 6948, 1, None)
    a.g.MOCK_SET_BAG_ITEM(5, 1, 7654, 4, None)  # the reagent bag: modern-arm-carried only
    a.fire("PLAYERBANKSLOTS_CHANGED")
    a.fire("BAG_UPDATE_DELAYED")
    assert 5 not in a.char()["bank"]["containers"]
    assert a.char()["bags"]["containers"][5]["slots"][1]["id"] == 7654

    a.reload()
    a.login()
    a.fire("BANKFRAME_OPENED")
    a.fire("PLAYERBANKSLOTS_CHANGED")
    a.fire("BAG_UPDATE_DELAYED")

    assert set(a.char()["bank"]["containers"].keys()) == {6}
    assert 5 not in a.char()["bank"]["containers"]
    assert a.char()["bags"]["containers"][5]["slots"][1]["id"] == 7654
