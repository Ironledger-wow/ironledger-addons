"""Host-side RED specs for the Ironledger_Capture action-bar / Edit Mode capture
(ADR 0260, addon-Lua half; ADRs 0089/0090/0105/0110/0139 process).

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on the three new sibling sections ADR 0260 says the addon
must emit per character:

  * ``["actionbars"]`` — ``{ts, bars={barName:{first,n}}, slots={slotNum:{t,id,name,rank?,
    icon?,link?,body?,key?,bar?}}}``. ``bars`` lists EVERY walked bar frame (even one with
    zero occupied slots, R5); ``slots`` carries OCCUPIED slots ONLY (R2), each with an
    explicit ``bar`` field (nil when the owning bar frame can't be resolved, D3/R6).
  * ``["uiframes"]`` — ``{ts, screen={w,h,scale}, bars={barName:{shown,scale,rect=[l,b,w,h]}},
    buttons={slotNum:[l,b,w,h]}}``. ``buttons`` carries a rect for EVERY walked button frame,
    occupied or not (D6, amendment A2, R2) — geometry coverage is independent of contents
    coverage.
  * ``["editmode"]`` — ``{ts, activeLayout, layouts={i:{name,type?,systems?}}}``, present ONLY
    when ``C_EditMode`` exists and every read succeeds; OMITTED ENTIRELY (never partial, never
    throwing) on absence or error (D8/R11) — while ``["actionbars"]``/``["uiframes"]`` still
    capture normally, since geometry no longer depends on Edit Mode being readable.

**Amendment A1 (operator, 2026-07-24):** ``["actionbars"]`` and ``["uiframes"]`` are written by
ONE shared one-shot debounce timer, carrying the SAME ``ts`` (R1) — they are one coupled
snapshot, not two independent races. ``["editmode"]`` keeps its own trigger set/clock
(PLAYER_LOGIN + EDIT_MODE_LAYOUTS_UPDATED only, never polled — D8/R12).

**Amendment A3 (operator, 2026-07-24 — SUPERSEDES the original ADR's Edit-Mode-exit geometry
trigger):** geometry now captures on ``PLAYER_LOGIN``, ``PLAYER_LOGOUT``, ``UI_SCALE_CHANGED``
and ``DISPLAY_SIZE_CHANGED`` — all documented, verified events. There is no Edit-Mode-exit
seam and no ``IsEditModeActive`` guard: ``PLAYER_LOGIN`` fires on every ``/reload`` and Edit
Mode cannot be open across one, so "read geometry outside Edit Mode" is satisfied by
construction rather than by an unverified event binding.

At authoring time the addon has NO action-bar/geometry/editmode capture at all (SCHEMA_VERSION
is still 48; none of the new events are registered; no new section is ever written), so every
[RED] test here fails because the feature is MISSING — the triggers arm nothing and
``a.action_bars()``/``a.ui_frames()``/``a.edit_mode()`` stay ``None``. GREEN once the
implementer adds the debounced capture. The harness action-bar mocks
(``tests/wow_addon_harness.py``) import + boot cleanly, so the red is the missing capture,
never a broken mock. The single [GUARD] test (the standing no-write-APIs invariant, Requirement
1) PASSES now and must never go red.

Two design notes carried over from the ratified test-design plan:
  * D3's bar-mapping derivation is exercised with a button whose ``action`` attribute
    deliberately DISAGREES with the conventional 1-12/61-72 slot-range convention, so a
    hardcoded-range implementation cannot pass by coincidence.
  * Only the ``spell``/``item``/``macro`` ``GetActionInfo`` type strings are pinned —
    ``flyout``/``equipmentset``/``companion`` are unverified against the real Era API and are
    explicitly out of scope for this pass.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

from pathlib import Path

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

_ADDON_SOURCE = REPO_ROOT / "addons" / "Ironledger_Capture" / "Ironledger_Capture.lua"


# ── L1-contract: happy path / shape ═══════════════════════════════════════════
def test_schema_version_is_stamped_into_savedvariables():
    """Pins that the addon stamps its SCHEMA_VERSION into the emitted DB — the header
    line every downstream ingest freshness-gate keys off.

    DERIVED from the addon source, not a hand-typed literal (the idiom used by
    test_addon_session/levelup/training/zone/open_run_recovery, which call it the
    single source of truth). The literal-pin variant this replaced asserted 49 and
    broke the moment ADR 0268 bumped it to 50; the live ratchet for a given bump
    belongs in that ADR's own facet spec (here, test_addon_craft.py), exactly once."""
    a = load_addon()
    a.login()
    a.flush_timers()
    assert a.db()["v"] == SCHEMA_VERSION


def test_occupied_spell_slot_captures_id_name_rank_icon_key():
    """Pins the ADR's worked spell-slot sample verbatim: slot 1, Fireball, Rank 1, key '1'.

    D5/ground truth (verified in-game 2026-07-24): the rank TEXT comes from
    ``C_Spell.GetSpellSubtext``, staged here via ``set_spell_subtext_modern``."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (660.5, 20.0, 36.0, 36.0),
                  binding_command="ACTIONBUTTON1")
    a.set_action(1, "spell", 133)
    # ADR 0583 D1: the icon is the texture the client draws, never the spell resolver's
    # iconID (staged here as a decoy).
    a.set_spell_modern(133, "Fireball", "icon")
    a.set_action_texture(1, 135812)
    a.set_spell_subtext_modern(133, "Rank 1")
    a.set_binding("ACTIONBUTTON1", "1")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1] == {
        "t": "spell", "id": 133, "name": "Fireball", "rank": "Rank 1",
        "icon": 135812, "key": "1",
    }


def test_occupied_item_slot_captures_link_not_just_id():
    """Item slots carry the full link (random-suffix fidelity, ADR 0021 precedent), not a
    bare itemID."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton2", 2, (701.0, 20.0, 36.0, 36.0))
    a.set_action(2, "item", 858)
    link = "|cffffffff|Hitem:858:0:0:0:0:0:0:0|h[Lesser Healing Potion]|h|r"
    a.set_item_info_modern(858, "Lesser Healing Potion", link=link)
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    s = ab["slots"][2]
    assert s["t"] == "item" and s["id"] == 858
    assert s["name"] == "Lesser Healing Potion"
    assert s["link"].startswith("|cff")
    assert "item:858:" in s["link"]


def test_occupied_macro_slot_captures_name_body_icon_not_index():
    """Pins the ADR's worked macro sample: durable name+body+icon captured ALONGSIDE the
    unstable macro index, never instead of it.

    The binding here is incidental to the macro assertion, but it does exercise the
    multibar branch of the keybinding lookup. NOTE the command/key split: a binding
    COMMAND never carries a modifier prefix — modifiers live only in the KEY the command
    resolves to. So the command is `MULTIACTIONBAR1BUTTON1` and the key is `SHIFT-3`.

    `MultiBarBottomLeft -> MULTIACTIONBAR1BUTTON*` (BottomLeft=1, BottomRight=2, Right=3,
    Left=4) is **VERIFIED against the live client** (2026-07-24): the operator's mouse
    bindings on the UI's "Action Bar 2" captured as MOUSEWHEELUP / MOUSEWHEELDOWN /
    BUTTON5 / BUTTON4 on slots 61-64, which are MultiBarBottomLeft's range. So the UI's
    "Action Bar 2" IS MultiBarBottomLeft, and this prefix mapping is real, not assumed.
    """
    a = load_addon()
    a.seed_bar("MultiBarBottomLeft", (660.5, 62.0, 500.0, 40.0))
    a.seed_button("MultiBarBottomLeftButton1", 61, (660.5, 62.0, 36.0, 36.0),
                  binding_command="MULTIACTIONBAR1BUTTON1")
    a.set_action(61, "macro", 3)
    # ADR 0583 D1: the icon is the texture the client draws, never GetMacroInfo's icon
    # (staged here as a decoy).
    a.set_macro(3, "Bandage", 999999, "/use Netherweave Bandage\n/target player")
    a.set_action_texture(61, 133680)
    a.set_binding("MULTIACTIONBAR1BUTTON1", "SHIFT-3")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][61] == {
        "t": "macro", "id": 3, "name": "Bandage",
        "body": "/use Netherweave Bandage\n/target player",
        "icon": 133680, "key": "SHIFT-3",
    }


def test_bar_mapping_derived_from_button_attribute_walk():
    """D3: the bar->{first,n} mapping is DERIVED from walking real button frames and reading
    each button's `action` attribute, never a hardcoded slot-range convention. MultiBarRight
    (conventionally slots 25-36) is seeded with a button whose `action` attribute
    deliberately DISAGREES with that convention (99, not 25), so a hardcoded-range
    implementation cannot pass this by coincidence."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    for i in range(1, 13):
        a.seed_button(f"ActionButton{i}", i, (0.0, 0.0, 36.0, 36.0))
    a.seed_bar("MultiBarRight", (1840.0, 300.0, 40.0, 500.0))
    a.seed_button("MultiBarRightButton1", 99, (1840.0, 300.0, 36.0, 36.0))
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["bars"]["ActionBar1"] == {"first": 1, "n": 12}
    assert ab["bars"]["MultiBarRight"] == {"first": 99, "n": 1}


def test_uiframes_captures_bar_rect_shown_scale():
    """Pins the ADR's worked geometry sample: a shown bar and a hidden bar, distinct
    scales. Driven by PLAYER_LOGIN — a documented geometry trigger under amendment A3."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), shown=True, scale=1.0, frame_name="MainActionBar")
    a.seed_bar("MultiBarRight", (1840.0, 300.0, 40.0, 500.0), shown=False, scale=0.9)
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["bars"]["ActionBar1"] == {"shown": True, "scale": 1.0,
                                        "rect": [660.5, 20.0, 500.0, 40.0]}
    assert uf["bars"]["MultiBarRight"] == {"shown": False, "scale": 0.9,
                                           "rect": [1840.0, 300.0, 40.0, 500.0]}


def test_uiframes_captures_per_button_rects_for_every_button_including_empty_slots():
    """D6/A2: geometry is captured for EVERY button, occupied or not — the coverage
    diverges by design from D2's 'occupied slots only' contents rule."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (660.5, 20.0, 36.0, 36.0))
    a.seed_button("ActionButton2", 2, (701.0, 20.0, 36.0, 36.0))
    # slot 2 deliberately left CONTENT-empty (no set_action call) to prove geometry
    # capture is independent of contents.
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["buttons"][1] == [660.5, 20.0, 36.0, 36.0]
    assert uf["buttons"][2] == [701.0, 20.0, 36.0, 36.0]


def test_uiframes_records_screen_dimensions_and_ui_scale():
    """Pins D7 verbatim at the ADR's exact worked values — without this the web app's
    fraction-of-screen normalization has no denominator."""
    a = load_addon()
    a.set_screen(1920.0, 1080.0, 0.7111)
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["screen"] == {"w": 1920.0, "h": 1080.0, "scale": 0.7111}


def test_editmode_captured_on_player_login_when_api_present():
    """D8 happy path (RE-TARGETED to ADR 0334 D4/D5's flat, measured shape — this test
    used to pin the unverified nested `{layoutInfo={...}}` read with a NAME
    `activeLayout` and name/type-keyed layouts; the client answers a FLAT table with a
    NUMBER `activeLayout` and `layoutName`/`layoutType`-keyed layouts, D4/D6). With
    C_EditMode present and readable, PLAYER_LOGIN populates the metadata section, using
    the emitted (not the read-side) field names — `name`/`type` per D5."""
    a = load_addon()
    a.set_edit_mode_layouts(1, [
        {"layoutName": "Raid", "layoutType": 2,
         "systems": [{"system": 0, "systemIndex": 1, "isInDefaultPosition": True}]},
    ])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["activeLayout"] == 1
    assert em["layouts"][0]["name"] == "Raid"
    assert em["layouts"][0]["type"] == 2


def test_editmode_recaptured_on_edit_mode_layouts_updated():
    """EDIT_MODE_LAYOUTS_UPDATED is a live, independent trigger and the section is
    latest-wins — a later layout swap replaces the earlier one wholesale. RE-TARGETED
    (fixture shape): flat, measured keys per D4/D6, `activeLayout` a position number."""
    a = load_addon()
    a.set_edit_mode_layouts(1, [{"layoutName": "Raid", "layoutType": 2, "systems": []}])
    a.login()
    a.flush_timers()
    a.set_edit_mode_layouts(1, [{"layoutName": "Solo", "layoutType": 1, "systems": []}])
    a.edit_mode_layouts_updated()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["layouts"][0]["name"] == "Solo"


def test_debounced_write_deferred_to_timer_like_stats_and_questlog():
    """Pins the ADR's explicit reuse of the shared one-shot C_Timer pattern ["stats"]/
    ["questlog"] already use, as an observable contract of the public surface."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    assert a.action_bars() is None
    a.flush_timers()
    assert a.action_bars() is not None


# ── Ground-truth corrections (operator, in-game verified 2026-07-24) ═════════
def test_button_action_sourced_from_field_not_getattribute():
    """Correction 1: a single button whose ONLY action source is the `.action` FIELD (never
    populated into `GetAttribute`) is still WALKED into D3's derived bar mapping. Real Era
    action buttons expose the slot as `button.action`; `button:GetAttribute("action")` is
    nil on every real button, so an implementation reading GetAttribute derives NO first
    slot here (the button is seen — n=1 — but its action resolves to nothing), never
    ``{"first": 1, "n": 1}``."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["bars"]["ActionBar1"] == {"first": 1, "n": 1}


def test_bar_geometry_read_from_distinct_frame_name_reports_logical_bar_name():
    """Correction 2: no frame named "ActionBar1" exists live — the main bar's real
    container frame is "MainActionBar". The logical bar name reported in captured data stays
    "ActionBar1" (a good name for downstream ingest/query to key off), but its geometry
    must be read from the REAL frame "MainActionBar", never from a nonexistent
    `_G["ActionBar1"]`."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    for i in range(1, 13):
        a.seed_button(f"ActionButton{i}", i, (0.0, 0.0, 36.0, 36.0))
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["bars"]["ActionBar1"]["rect"] == [660.5, 20.0, 500.0, 40.0]


def test_spell_slot_rank_sourced_from_getspellsubtext_not_getspellinfo():
    """Correction 3: the rank TEXT comes from `C_Spell.GetSpellSubtext(spellID)`, never from
    the spell-info read (whose table carries no rank)."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 5187)
    a.set_spell_modern(5187, "Healing Touch")
    a.set_spell_subtext_modern(5187, "Rank 3")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    s = ab["slots"][1]
    assert s["name"] == "Healing Touch"
    assert s["rank"] == "Rank 3"


# ── A3 geometry triggers (supersede the original Edit-Mode-exit trigger) ═════
def test_geometry_captured_on_player_login():
    """Amendment A3: PLAYER_LOGIN is a geometry trigger — this is also the /reload path,
    and Edit Mode cannot be open across a reload."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["bars"]["ActionBar1"]["rect"] == [660.5, 20.0, 500.0, 40.0]


def test_geometry_captured_on_player_logout():
    """Amendment A3: PLAYER_LOGOUT is a geometry trigger, so the capture lands in the same
    SavedVariables flush that persists it at session end.

    ADR 0268 D3: deliberately NO ``flush_timers()`` call here. The pre-fix code arms a 1s
    ``C_Timer.After`` that a real client exits before it ever fires — a call to
    ``flush_timers()`` (which unconditionally delivers whatever is queued) would MASK
    exactly that bug, since it would let this test pass under both the broken and the
    fixed implementation. Dropping it makes this test itself the D3 regression guard: it
    must see the captured geometry AND zero pending timers, proving a synchronous capture
    rather than a same-tick-flushed debounced one."""
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.logout()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["bars"]["ActionBar1"]["rect"] == [660.5, 20.0, 500.0, 40.0]
    assert a.pending_timer_count() == 0


def test_geometry_recaptured_on_ui_scale_and_display_size_change():
    """Amendment A3: UI_SCALE_CHANGED and DISPLAY_SIZE_CHANGED each re-walk and
    wholesale-replace the coordinate space."""
    a = load_addon()
    a.set_screen(1920.0, 1080.0, 1.0)
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.ui_scale_changed()
    a.flush_timers()
    uf1 = a.ui_frames()
    assert uf1 is not None
    assert uf1["screen"] == {"w": 1920.0, "h": 1080.0, "scale": 1.0}

    a.set_screen(2560.0, 1440.0, 0.75)
    a.seed_bar("ActionBar1", (900.0, 30.0, 500.0, 40.0), frame_name="MainActionBar")
    a.display_size_changed()
    a.flush_timers()
    uf2 = a.ui_frames()
    assert uf2 is not None
    assert uf2["screen"] == {"w": 2560.0, "h": 1440.0, "scale": 0.75}
    assert uf2["bars"]["ActionBar1"]["rect"] == [900.0, 30.0, 500.0, 40.0]


# ── L2-adversarial: boundaries ═════════════════════════════════════════════════
def test_unresolvable_bar_still_records_slot_contents():
    """D3: a slot whose owning bar frame can't be resolved still writes a slot row with
    bar=NULL — partial data beats a dropped row."""
    a = load_addon()
    a.seed_button("OrphanActionButton1", 5, (10.0, 10.0, 36.0, 36.0))
    a.set_action(5, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert 5 in ab["slots"]
    assert ab["slots"][5]["t"] == "spell" and ab["slots"][5]["id"] == 133
    assert ab["slots"][5].get("bar") is None


def test_bars_walk_lists_a_bar_with_zero_occupied_slots():
    """R5: an entirely empty bar still appears in ["bars"] (derived from the frame walk),
    even though none of its slots appear in ["slots"]."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    for i in range(1, 13):
        a.seed_button(f"ActionButton{i}", i, (0.0, 0.0, 36.0, 36.0))
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["bars"]["ActionBar1"] == {"first": 1, "n": 12}
    assert ab["slots"] == {}


def test_slots_table_contains_only_occupied_slots():
    """R2: unoccupied slots inside a shown, resolvable bar are ABSENT from ["slots"]
    rather than present with null/empty fields."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    for i in range(1, 13):
        a.seed_button(f"ActionButton{i}", i, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert list(ab["slots"].keys()) == [1]
    assert 2 not in ab["slots"] and 12 not in ab["slots"]


def test_macro_body_preserves_raw_newlines_and_pipes():
    """D2/D4: a macro body containing literal newline and pipe characters is stored
    VERBATIM — no ABS-style `\\n -> /n`, `| -> /124` escaping."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "macro", 3)
    body = "/use Netherweave Bandage\n/target player | /cancelaura Bandage"
    a.set_macro(3, "Bandage", 133680, body)
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1]["body"] == body


def test_macro_identity_survives_index_renumber():
    """D4: the same logical macro captured at two different macro indices across two
    captures is recognized by content, not by a cached index."""
    a = load_addon()
    a.seed_bar("MultiBarBottomLeft", (0.0, 0.0, 480.0, 40.0))
    a.seed_button("MultiBarBottomLeftButton1", 61, (0.0, 0.0, 36.0, 36.0))
    a.set_action(61, "macro", 3)
    a.set_macro(3, "Bandage", 133680, "/use Netherweave Bandage")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    first = dict(ab["slots"][61])

    a.set_macro(7, "Bandage", 133680, "/use Netherweave Bandage")
    a.set_action(61, "macro", 7)
    a.update_macros()
    a.flush_timers()
    second = a.action_bars()["slots"][61]
    assert second["name"] == first["name"] == "Bandage"
    assert second["body"] == first["body"] == "/use Netherweave Bandage"


def test_two_distinct_macros_same_name_different_body_not_collapsed():
    """D4: two macro slots sharing a display name but different bodies are captured as
    two distinct rows — not deduplicated by name."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.seed_button("ActionButton2", 2, (36.0, 0.0, 36.0, 36.0))
    a.set_action(1, "macro", 3)
    a.set_macro(3, "Heal", 1, "/cast Lesser Heal")
    a.set_action(2, "macro", 4)
    a.set_macro(4, "Heal", 2, "/cast Flash Heal")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1]["body"] == "/cast Lesser Heal"
    assert ab["slots"][2]["body"] == "/cast Flash Heal"
    assert ab["slots"][1]["name"] == ab["slots"][2]["name"] == "Heal"


def test_spell_rank_text_absent_not_fabricated():
    """D5/R7: no live rank text -> `rank` is nil/absent, never a fabricated default."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 2050)
    a.set_spell_modern(2050, "Lesser Heal")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    s = ab["slots"][1]
    assert s["id"] == 2050
    assert s.get("rank") is None


def test_item_slot_records_null_link_when_uncached():
    """R7: an uncached item link still records type/id/name, with `link` nil — no crash,
    no fabricated link."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "item", 858)
    a.set_item_info_modern(858, "Lesser Healing Potion", link=None)
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    s = ab["slots"][1]
    assert s["t"] == "item" and s["id"] == 858
    assert s.get("link") is None


def test_possession_slots_121_to_132_excluded_even_when_occupied():
    """D10/R14: possession slots (121-132), even staged with content, never produce a row
    in ["actionbars"]["slots"] nor ["uiframes"]["buttons"]."""
    a = load_addon()
    a.seed_button("PossessActionButton1", 121, (0.0, 0.0, 36.0, 36.0))
    a.set_action(121, "spell", 99999)
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    uf = a.ui_frames()
    assert ab is not None
    assert 121 not in ab["slots"]
    assert uf is not None
    assert 121 not in uf["buttons"]


def test_pet_and_stance_bar_frames_excluded_from_bars_map():
    """D10/R14: pet-bar and stance/form-bar buttons never contribute to ["bars"] in
    either section, even though they are real named frames with a resolvable `action`."""
    a = load_addon()
    a.seed_button("PetActionButton1", 1001, (0.0, 0.0, 30.0, 30.0))
    a.seed_button("ShapeshiftButton1", 1002, (0.0, 0.0, 30.0, 30.0))
    a.login()
    a.flush_timers()
    ab = a.action_bars()
    uf = a.ui_frames()
    assert ab is not None
    assert uf is not None
    assert "PetActionButton1" not in str(ab) + str(uf)
    assert "ShapeshiftButton1" not in str(ab) + str(uf)
    assert 1001 not in ab.get("slots", {}) and 1002 not in ab.get("slots", {})


def test_hidden_bar_records_shown_false_with_rect_still_present():
    """D6: a bar with IsShown() == false still gets a full geometry entry — not omitted,
    not a partial/zeroed rect. The web app, not the capture, decides to hide it."""
    a = load_addon()
    a.seed_bar("MultiBarRight", (1840.0, 300.0, 40.0, 500.0), shown=False, scale=0.9)
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    b = uf["bars"]["MultiBarRight"]
    assert b["shown"] is False
    assert b["rect"] == [1840.0, 300.0, 40.0, 500.0]
    assert b["scale"] == 0.9


def test_zero_size_button_rect_recorded_without_crash():
    """R10: a degenerate (0,0) button rect is recorded verbatim, not skipped or defaulted."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (660.5, 20.0, 0.0, 0.0))
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["buttons"][1] == [660.5, 20.0, 0.0, 0.0]


def test_negative_offscreen_rect_recorded_verbatim():
    """R10: a bar dragged partially off-screen (negative left/bottom) is recorded with the
    negative coordinate, not clamped to 0 — the Y-flip/normalization happens downstream."""
    a = load_addon()
    a.seed_bar("ActionBar1", (-40.0, -10.0, 480.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    uf = a.ui_frames()
    assert uf is not None
    assert uf["bars"]["ActionBar1"]["rect"] == [-40.0, -10.0, 480.0, 40.0]


def test_editmode_section_omitted_when_c_editmode_absent():
    """R11a: when C_EditMode does not exist at all, ["editmode"] is entirely absent while
    ["actionbars"]/["uiframes"] are still written normally."""
    a = load_addon(absent_api=("C_EditMode",))
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    assert a.edit_mode() is None
    assert a.action_bars() is not None
    assert a.ui_frames() is not None


def test_editmode_section_omitted_not_partial_when_read_errors_mid_walk():
    """R11b: when C_EditMode.GetLayouts() exists but errors, the resulting DB has NO
    ["editmode"] key — never a half-written table."""
    a = load_addon()
    a.set_edit_mode_error(True)
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    assert a.edit_mode() is None
    assert a.action_bars() is not None
    assert a.ui_frames() is not None


def test_editmode_layout_missing_type_field_tolerated():
    """R11c: a layout entry lacking a `layoutType` field (upstream API shape drift) does
    not crash the capture — the missing field lands nil, not an aborted write.
    RE-TARGETED (fixture shape): flat, measured keys per D4/D6."""
    a = load_addon()
    a.set_edit_mode_layouts(1, [{"layoutName": "Raid", "systems": []}])
    a.login()
    a.flush_timers()
    em = a.edit_mode()
    assert em is not None
    assert em["layouts"][0]["name"] == "Raid"
    assert em["layouts"][0].get("type") is None


def test_editmode_not_read_on_unrelated_action_bar_events():
    """D8/R12 'never polled': C_EditMode.GetLayouts() is read on exactly its two licensed
    triggers (PLAYER_LOGIN, EDIT_MODE_LAYOUTS_UPDATED) and NEVER by an action-bar-only or
    geometry-only trigger. Establishes a REAL baseline read on login first (rather than
    just asserting a still-zero count), so this reds now for read-never-happens, not
    vacuously passing because nothing reads C_EditMode at all yet. RE-TARGETED (fixture
    shape): flat, measured keys per D4/D6."""
    a = load_addon()
    a.set_edit_mode_layouts(1, [{"layoutName": "Raid", "layoutType": 2, "systems": []}])
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    baseline = a.editmode_read_call_count()
    assert baseline == 1   # PLAYER_LOGIN is a licensed read

    a.actionbar_slot_changed()
    a.update_macros()
    a.update_bindings()
    a.ui_scale_changed()
    a.display_size_changed()
    a.flush_timers()
    assert a.editmode_read_call_count() == baseline   # unrelated triggers: no extra read

    a.edit_mode_layouts_updated()
    a.flush_timers()
    assert a.editmode_read_call_count() == baseline + 1   # the other licensed trigger


def test_keybinding_absent_for_unbound_button_is_nil_not_empty_string():
    """D9: a button with no assigned keybinding records key=nil, never an empty string."""
    a = load_addon()
    a.seed_bar("ActionBar1", (0.0, 0.0, 480.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    s = ab["slots"][1]
    assert s.get("key") is None
    assert s.get("key") != ""


# ── L3-stateful: sequencing ═════════════════════════════════════════════════════
def test_actionbar_and_uiframes_share_one_debounce_timer_and_write_together():
    """R1/A1: ONE shared one-shot timer collapses the sibling contents+geometry write
    into a single flush, carrying the same `ts`."""
    a = load_addon()
    a.seed_button("ActionButton1", 1, (660.5, 20.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    pending_before = a.pending_timer_count()
    a.flush_timers()
    assert pending_before == 1
    ab = a.action_bars()
    uf = a.ui_frames()
    assert ab is not None and uf is not None
    assert ab["slots"][1]["id"] == 133
    assert uf["buttons"][1] == [660.5, 20.0, 36.0, 36.0]
    assert ab["ts"] == uf["ts"]


def test_rapid_fire_slot_changes_collapse_to_one_actionbar_write():
    """A burst of per-slot ACTIONBAR_SLOT_CHANGED fires collapses to one settled write
    carrying only the final state."""
    a = load_addon()
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "item", 100)
    a.actionbar_slot_changed()
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    a.actionbar_slot_changed()
    assert a.action_bars() is None
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1]["t"] == "spell"
    assert ab["slots"][1]["id"] == 133
    assert ab["slots"][1]["name"] == "Fireball"


def test_write_deferred_until_the_timer_fires_actionbars():
    """Arming a trigger must not write immediately, independent of the burst-collapse
    test."""
    a = load_addon()
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "item", 858)
    a.actionbar_slot_changed()
    assert a.action_bars() is None
    a.flush_timers()
    assert a.action_bars() is not None


def test_latest_wins_wholesale_overwrite_drops_a_cleared_slot():
    """A slot cleared in game disappears from the section on the next capture — wholesale
    replace, not a merge."""
    a = load_addon()
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.seed_button("ActionButton2", 2, (36.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.set_action(2, "item", 858)
    a.actionbar_slot_changed()
    a.flush_timers()

    a.clear_action(2)
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert 1 in ab["slots"] and ab["slots"][1]["name"] == "Fireball"
    assert 2 not in ab["slots"]


def test_editmode_section_omitted_entirely_when_api_absent_geometry_still_captures():
    """D8/R11 pairing: a client build lacking C_EditMode omits ["editmode"] outright
    while ["actionbars"]/["uiframes"] still capture normally (login must not break)."""
    a = load_addon(absent_api=("C_EditMode",))
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.login()
    a.flush_timers()
    assert a.edit_mode() is None
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1]["id"] == 133
    assert a.ui_frames() is not None


def test_double_fire_same_state_is_idempotent_not_duplicated():
    """Firing the same trigger twice with unchanged state produces the same single flat
    section, never a duplicate/appended entry (latest-wins, not a ring)."""
    a = load_addon()
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball")
    a.actionbar_slot_changed()
    a.flush_timers()
    snap1 = a.action_bars()
    assert snap1 is not None
    a.actionbar_slot_changed()
    a.flush_timers()
    snap2 = a.action_bars()
    assert snap2 is not None
    assert snap2["slots"] == snap1["slots"]
    assert list(snap2["slots"].keys()) == [1]


def test_reload_discards_an_unflushed_pending_actionbar_timer():
    """A debounce timer armed before a /reload is dropped (ADR 0136 precedent); the addon
    re-arms cleanly on the next real trigger afterward."""
    a = load_addon()
    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "item", 858)
    a.actionbar_slot_changed()
    assert a.pending_timer_count() == 1
    a.reload()
    assert a.pending_timer_count() == 0
    a.flush_timers()
    assert a.action_bars() is None

    a.seed_button("ActionButton1", 1, (0.0, 0.0, 36.0, 36.0))
    a.set_action(1, "item", 858)
    a.actionbar_slot_changed()
    a.flush_timers()
    ab = a.action_bars()
    assert ab is not None
    assert ab["slots"][1]["id"] == 858


def test_viewport_and_button_rects_wholesale_replaced_on_resolution_change():
    """D7: a later geometry capture at a different resolution/UI-scale fully REPLACES the
    recorded coordinate space, not merges/averages it. Driven by the resize events per
    amendment A3 (no Edit Mode edge involved)."""
    a = load_addon()
    a.set_screen(1920.0, 1080.0, 0.7111)
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.login()
    a.flush_timers()
    snap1 = a.ui_frames()
    assert snap1 is not None
    assert snap1["screen"] == {"w": 1920.0, "h": 1080.0, "scale": 0.7111}

    a.set_screen(2560.0, 1440.0, 1.0)
    a.seed_bar("ActionBar1", (900.0, 30.0, 500.0, 40.0), frame_name="MainActionBar")
    a.display_size_changed()
    a.flush_timers()
    snap2 = a.ui_frames()
    assert snap2 is not None
    assert snap2["screen"] == {"w": 2560.0, "h": 1440.0, "scale": 1.0}
    assert snap2["bars"]["ActionBar1"]["rect"] == [900.0, 30.0, 500.0, 40.0]


# ── GUARD: standing invariant (Requirement 1) ══════════════════════════════════
def test_addon_source_contains_no_forbidden_write_calls():
    """[GUARD] The addon must never round-trip/edit game state — Requirement 1 is a
    permanent, standing invariant. Static source scan; PASSES now and must stay green
    forever (this is not a feature under test)."""
    source = _ADDON_SOURCE.read_text()
    forbidden = ["PlaceAction(", "PickupSpell(", "PickupItem(", "PickupMacro(",
                 "SetBinding(", "C_EditMode.SaveLayouts("]
    hits = [f for f in forbidden if f in source]
    assert hits == []
