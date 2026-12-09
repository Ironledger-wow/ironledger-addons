"""Host-side specs for ADR 0334 D1/D2/D3: action bars are captured in the shapes the
Forever client answers.

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on `["actionbars"]`/`["uiframes"]`.

D1 — the main bar's container is `MainActionBar` (logical name stays `ActionBar1`),
plus `MultiBar5`/`MultiBar6`/`MultiBar7` (button prefixes `MultiBar5Button`..
`MultiBar7Button`, bind prefixes `MULTIACTIONBAR5BUTTON`..`MULTIACTIONBAR7BUTTON`).
D2 — the contents walk is slots 1..120 PLUS every slot a walked button's `.action`
names — no second ceiling constant.
D3 — one shared `spellInfoByID`/`itemInfoByID`, used by the action-bar slot entry
AND the spell-learn resolver, reading `C_Spell`/`C_Item`, never a fabricated
name/rank/link on total absence.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon

# ═══════════════════════════════════════════════════════════════════════════════
# D1 — the main bar resolves to MainActionBar
# ═══════════════════════════════════════════════════════════════════════════════
def test_main_bar_resolves_to_main_action_bar():
    """D1: `MainMenuBar` is nil on Forever (measured, forever_beta_1.60.1.69913_facet_pass),
    so the main bar's geometry AND contents resolve via `MainActionBar`."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    ab = a.action_bars()
    assert uf is not None and ab is not None
    assert uf["bars"]["ActionBar1"] == {"shown": True, "scale": 1.0,
                                        "rect": [0.0, 0.0, 480.0, 40.0]}
    assert ab["bars"]["ActionBar1"] == {"first": 1, "n": 1}


def test_main_bar_yields_nothing_when_neither_candidate_frame_exists():
    """MainActionBar not seeded -> no main-bar row at all, never a fabricated empty one."""
    a = load_addon()
    a.seed_bar("MultiBarRight", (1840.0, 300.0, 40.0, 500.0))
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    ab = a.action_bars()
    assert uf is not None and ab is not None
    assert "ActionBar1" not in uf["bars"]
    assert "ActionBar1" not in ab["bars"]


# ═══════════════════════════════════════════════════════════════════════════════
# D1 — MultiBar5/6/7 candidates
# ═══════════════════════════════════════════════════════════════════════════════
def test_multibar5_button_captured_with_measured_prefixes_and_binding():
    """[RED] D1/Q4: MultiBar5 is a new candidate; button prefix "MultiBar5Button",
    bind prefix "MULTIACTIONBAR5BUTTON" (measured)."""
    a = load_addon()
    a.seed_bar("MultiBar5", (0.0, 300.0, 480.0, 40.0))
    a.seed_button("MultiBar5Button1", 145, (0.0, 300.0, 36.0, 36.0),
                  binding_command="MULTIACTIONBAR5BUTTON1")
    a.set_action(145, "item", 6948)
    a.set_item_info_modern(6948, "Hearthstone",
                    link="|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r")
    a.set_binding("MULTIACTIONBAR5BUTTON1", "BUTTON5")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["bars"]["MultiBar5"] == {"first": 145, "n": 1}
    assert ab["slots"][145] == {
        "t": "item", "id": 6948, "name": "Hearthstone",
        "link": "|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r",
        "key": "BUTTON5",
    }


def test_multibar6_and_multibar7_captured_with_measured_slot_ranges():
    """[RED] D1: MultiBar6 (157-168) and MultiBar7 (169-180) are candidates too,
    each owning its measured slot range — spell/item ids from the Forever
    measurement's own probe_slots_1_to_180."""
    a = load_addon()
    a.seed_bar("MultiBar6", (0.0, 0.0, 1.0, 1.0))
    a.seed_button("MultiBar6Button1", 157, (0.0, 0.0, 36.0, 36.0),
                  binding_command="MULTIACTIONBAR6BUTTON1")
    a.seed_bar("MultiBar7", (0.0, 0.0, 1.0, 1.0))
    a.seed_button("MultiBar7Button12", 180, (0.0, 0.0, 36.0, 36.0),
                  binding_command="MULTIACTIONBAR7BUTTON12")
    a.set_action(157, "spell", 8921)
    a.set_spell_modern(8921, "Moonfire")
    a.set_spell_subtext_modern(8921, "Rank 1")
    a.set_action(180, "item", 1181)
    a.set_item_info_modern(1181, "Copper Bar")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["bars"]["MultiBar6"] == {"first": 157, "n": 1}
    assert ab["bars"]["MultiBar7"] == {"first": 180, "n": 1}
    assert ab["slots"][157]["name"] == "Moonfire"
    assert ab["slots"][180]["name"] == "Copper Bar"


# ═══════════════════════════════════════════════════════════════════════════════
# D2 — contents walk: 1..120 PLUS every slot a walked button's .action names
# ═══════════════════════════════════════════════════════════════════════════════
def test_slot_owned_by_multibar_button_beyond_120_is_captured_while_untouched_gap_is_not():
    """[RED] D2 headline fix: 180 is captured (a MultiBar7 button claims it) while
    130 (in the untouched gap between the 120 ceiling and 145) is not — no second
    ceiling constant, only button ownership extends the walk."""
    a = load_addon()
    a.seed_button("MultiBar7Button12", 180, (0.0, 0.0, 36.0, 36.0))
    a.set_action(180, "spell", 8921)
    a.set_spell_modern(8921, "Moonfire")
    a.set_spell_subtext_modern(8921, "Rank 1")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert 180 in ab["slots"] and ab["slots"][180]["name"] == "Moonfire"
    assert 130 not in ab["slots"]


def test_slot_121_excluded_even_when_occupied_and_no_owning_button():
    """[GUARD] D2/D10 boundary: the transient possession range (121-144) stays
    excluded even sandwiched between two captured ranges — a slot with contents but
    NO owning button is never read above 120."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 1.0, 1.0), frame_name="MainActionBar")
    a.set_action(121, "spell", 999)
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert 121 not in ab["slots"]


def test_slot_exactly_120_still_captured_via_ceiling_range_with_no_button():
    """[GUARD] Boundary preservation: slot 120 (top of the raw 1..120 ceiling, a
    paged slot with no dedicated button frame) is still captured by the
    unconditional range walk."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 1.0, 1.0), frame_name="MainActionBar")
    a.set_action(120, "item", 858)
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][120]["t"] == "item"
    assert ab["slots"][120]["id"] == 858


# ═══════════════════════════════════════════════════════════════════════════════
# D3 — one shared spellInfoByID/itemInfoByID
# ═══════════════════════════════════════════════════════════════════════════════
def test_spell_slot_resolves_via_c_spell():
    """[RED] D3: on Forever (GetSpellInfo/GetSpellSubtext measured nil), the
    action-bar slot resolves name+rank+icon via the shared spellInfoByID helper's
    C_Spell accessors. Uses the ADR's own measured sample_spell_row (slot 1,
    spellID 6603, 'Attack', iconID 454058)."""
    a = load_addon(client="forever")
    a.seed_button("MainActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 6603)
    a.set_spell_modern(6603, "Attack", icon_id=454058)
    a.set_action_texture(1, 454058)   # ADR 0583 D1: the icon is the texture the client draws
    a.set_spell_subtext_modern(6603, "")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1] == {"t": "spell", "id": 6603, "name": "Attack",
                              "rank": "", "icon": 454058}


def test_item_slot_resolves_via_c_item():
    """[RED] D3: on Forever, an item slot resolves name+link via C_Item.GetItemInfo
    through the shared itemInfoByID helper. Uses the ADR's own measured
    sample_item_row (slot 25, itemID 6948, Hearthstone)."""
    a = load_addon(client="forever")
    a.seed_button("MultiBarRightButton1", 25, (0.0, 0.0, 36.0, 36.0))
    a.set_action(25, "item", 6948)
    a.set_item_info_modern(
        6948, "Hearthstone",
        link="|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    s = ab["slots"][25]
    assert s["t"] == "item" and s["id"] == 6948
    assert s["name"] == "Hearthstone"
    assert s["link"] == "|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r"


def test_shared_spell_and_item_lookup_used_at_actionbar_site():
    """D3: the shared spellInfoByID/itemInfoByID helper is used at the action-bar call
    site too, for spell AND item."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 1.0, 1.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.seed_button("ActionButton2", 2, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 6603)
    a.set_spell_modern(6603, "Attack", icon_id=454058)
    a.set_spell_subtext_modern(6603, "MODERN RANK")
    a.set_action(2, "item", 858)
    a.set_item_info_modern(858, "Lesser Healing Potion",
                           link="|cffffffff|Hitem:858::::::::60|h[Lesser Healing Potion]|h|r")
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1]["name"] == "Attack"
    assert ab["slots"][1]["rank"] == "MODERN RANK"
    assert ab["slots"][2]["name"] == "Lesser Healing Potion"
    assert ab["slots"][2]["link"] == "|cffffffff|Hitem:858::::::::60|h[Lesser Healing Potion]|h|r"


def test_absent_both_arms_leaves_name_rank_link_nil_never_fabricated():
    """Total-absence case: with no spell data staged, the slot's type+id are still
    captured but name/rank/icon stay entirely absent, never a synthesized placeholder."""
    a = load_addon(client="forever")
    a.seed_bar("ActionBar1", (0.0, 0.0, 1.0, 1.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 9999)   # no set_spell_modern/set_spell call at all
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1] == {"t": "spell", "id": 9999}
    assert "name" not in ab["slots"][1]
    assert "rank" not in ab["slots"][1]
    assert "icon" not in ab["slots"][1]


def test_forever_profile_captures_action_bar_content_with_no_legacy_apis_defined_at_all():
    """[RED] D7: on the Forever profile, GetSpellInfo/GetSpellSubtext/GetItemInfo/
    MainMenuBar are all nil — capture must not error when the modern-only path is
    the only one available (an un-guarded legacy call site would hard-error the
    whole login cascade)."""
    a = load_addon(client="forever")
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "item", 6948)
    a.set_item_info_modern(
        6948, "Hearthstone",
        link="|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r")
    a.login()
    a.flush_timers()   # must not raise a Lua error (calling a nil global would)
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1] == {
        "t": "item", "id": 6948, "name": "Hearthstone",
        "link": "|cnIQ1:|Hitem:6948::::::::9:1484:::::::::|h[Hearthstone]|h|r",
    }


def test_spell_learn_resolver_uses_the_shared_lookup_on_a_modern_only_client():
    """D3: the spell-learn resolver reads the shared `spellInfoByID` (`C_Spell`). The learn
    trigger is LEARNED_SPELL_IN_SKILL_LINE (ADR 0358)."""
    a = load_addon()
    a.set_spell_modern(5187, "Healing Touch", icon_id=136048)
    a.set_spell_subtext_modern(5187, "Rank 3")
    a.learn_spell(5187)
    learns = a.spell_learns()
    assert len(learns) == 1, f"no spellLearns entry was recorded at all: {learns!r}"
    assert learns[0]["name"] == "Healing Touch"
    assert learns[0]["rank"] == "Rank 3"
