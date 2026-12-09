"""Host-side specs for ADR 0331 D2's accessor-checked `buildConsumableCache`, D3's
open-profession fallback (`GetBaseProfessionInfo`), D4's accessor-gated
`COMBAT_LOG_EVENT_UNFILTERED` registration, and D5's Forever harness profile end to end.

RED phase (red-phase agent, ADR 0089/0139): the feature does not exist yet. These drive
the **real, unmodified** addon (`addons/Ironledger_Capture/Ironledger_Capture.lua`) through
the mock WoW client (`tests/wow_addon_harness.py`) and assert on the emitted
`Ironledger_CaptureDB` plus the event-registration readers (`Addon.is_event_registered()`,
`Addon.forbidden_registrations()`).

Today `snapshotTradeSkillUI()` calls `C_TradeSkillUI.GetTradeSkillLine()` UNCHECKED —
nil under `client="forever"` (measured absent) — so every [RED] recipe test under Forever
reds because that call itself raises "attempt to call a nil value", propagating uncaught
(right-reason red: the D3 fallback and the D2 existence guard around it are both missing).
`COMBAT_LOG_EVENT_UNFILTERED` is registered UNCONDITIONALLY today (the static registration
loop has no accessor check at all), so every [RED] D4 test reds on a plain assertion:
`is_event_registered("COMBAT_LOG_EVENT_UNFILTERED")` is `True` when the test expects
`False`, and the Forever profile's `restricted_events` mock rejects that registration —
recording it into `forbidden_registrations()` — exactly reproducing the client's forbidden-
action popup the ADR describes.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon


# ── D3: the GetBaseProfessionInfo fallback (Forever has no C_TradeSkillUI.GetTradeSkillLine) ──
def test_open_profession_via_base_profession_info_writes_known_recipes():
    """D3: positive control for the GetBaseProfessionInfo fallback path — a real open
    profession (the measured Alchemy window-open struct) is captured via the fallback."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui("Alchemy", [
        {"recipe_id": 1263078, "learned": True, "name": "Alchemy Laboratory"},
    ])
    a.set_base_profession_info({
        "professionName": "Alchemy", "professionID": 171,
        "skillLevel": 9, "maxSkillLevel": 75, "isPrimaryProfession": True,
    })

    a.trade_skill_show()

    assert a.recipes()["Alchemy"]["known"] == [
        {"spell": 1263078, "item": 0, "name": "Alchemy Laboratory"},
    ]


def test_empty_profession_name_from_base_profession_info_writes_nothing_and_preserves_prior():
    """D3: the measured no-window-open struct (professionName='', professionID=0) is
    treated exactly like an unknown profession today — nothing is written, and a PRIOR
    captured recipes snapshot for a DIFFERENT profession is left untouched."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui(None, recipes=[{"recipe_id": 1, "name": "Prior Recipe"}])
    a.set_base_profession_info({
        "professionName": "Tailoring", "professionID": 197,
        "skillLevel": 1, "maxSkillLevel": 75, "isPrimaryProfession": True,
    })
    a.trade_skill_show()
    before = a.recipes()
    assert before is not None and "Tailoring" in before

    a.set_base_profession_info({
        "professionName": "", "professionID": 0,
        "skillLevel": 0, "maxSkillLevel": 0, "isPrimaryProfession": False,
    })
    a.set_time(2000)
    a.trade_skill_show()

    assert a.recipes() == before  # identical to before the second fire


def test_base_profession_info_returning_nil_writes_nothing_no_error():
    """D3 robustness: GetBaseProfessionInfo() itself answering nil (not even a table,
    distinct from an empty-name struct) must not error and must write nothing."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui(None, recipes=[{"recipe_id": 1, "name": "X"}])
    a.set_base_profession_info(None)

    a.trade_skill_show()  # must not raise

    assert a.recipes() is None


def test_base_profession_info_struct_without_profession_name_field_treated_as_unknown():
    """D3 boundary: a struct present but missing the professionName key entirely (distinct
    from an empty-string name) — a missing key reads as nil exactly like an absent field,
    so the nil-vs-'UNKNOWN' guard must classify it as unknown too."""
    a = load_addon(client="forever")
    a.open_tradeskill_ui(None, recipes=[{"recipe_id": 1, "name": "X"}])
    a.set_base_profession_info({"professionID": 5})

    a.trade_skill_show()

    assert a.recipes() is None


def test_captureRecipes_with_no_profession_name_source_writes_nothing_and_does_not_error():
    """With C_TradeSkillUI.GetBaseProfessionInfo absent too (Forever already has no
    C_TradeSkillUI.GetTradeSkillLine), the recipe capture writes nothing and does not throw."""
    a = load_addon()
    a.open_tradeskill_ui("Alchemy", recipes=[{"recipe_id": 1, "name": "Rec"}])
    a.g.C_TradeSkillUI.GetBaseProfessionInfo = None

    a.trade_skill_show()  # must not raise

    assert a.recipes() is None


# ── D4: COMBAT_LOG_EVENT_UNFILTERED registered only when its accessor exists ──────────────
def test_combat_log_event_unfiltered_not_registered_on_forever_where_accessor_absent():
    """D4's headline fix: on a client lacking CombatLogGetCurrentEventInfo,
    COMBAT_LOG_EVENT_UNFILTERED is never registered at all."""
    a = load_addon(client="forever")

    a.login()

    assert a.is_event_registered("COMBAT_LOG_EVENT_UNFILTERED") is False


def test_forever_login_records_zero_forbidden_registrations():
    """The ADR's headline success outcome: a full login on Forever never triggers the
    mock's forbidden-registration path (the client's blocked-action popup never fires)."""
    a = load_addon(client="forever")

    a.login()

    assert a.forbidden_registrations() == []


def test_forbidden_action_never_recorded_across_a_full_forever_session():
    """D4/D5 integration: across a realistic multi-event Forever session (login, bag
    update, a skill-lines-changed tick), the forbidden-actions list stays empty throughout
    — not just immediately at boot."""
    a = load_addon(client="forever")

    a.login()
    assert a.forbidden_registrations() == []
    a.set_time(2000)
    a.fire("BAG_UPDATE_DELAYED")
    assert a.forbidden_registrations() == []
    a.set_time(3000)
    a.fire("SKILL_LINES_CHANGED")
    assert a.forbidden_registrations() == []


def test_reload_under_forever_never_reregisters_combat_log_or_records_forbidden_action():
    """L3 restore/recover: a /reload re-runs the addon's file-load-time registration loop
    from scratch — the skip must be re-derived correctly every time, not just on the very
    first boot."""
    a = load_addon(client="forever")
    assert a.is_event_registered("COMBAT_LOG_EVENT_UNFILTERED") is False
    assert a.forbidden_registrations() == []

    a.reload()
    assert a.is_event_registered("COMBAT_LOG_EVENT_UNFILTERED") is False
    assert a.forbidden_registrations() == []

    a.reload()
    assert a.is_event_registered("COMBAT_LOG_EVENT_UNFILTERED") is False
    assert a.forbidden_registrations() == []


def test_registering_a_restricted_event_directly_is_recorded_forbidden_and_never_registers():
    """[GUARD, harness pin] Mechanism-level negative control: registering a restricted
    event DIRECTLY on a raw mock frame (bypassing the addon entirely) IS recorded forbidden
    and never actually registers — proving the mock's own reject mechanism is live, so an
    empty `forbidden_registrations()` elsewhere is not ambiguous with 'the mechanism never
    fires at all'. Asserted as an INCREMENT (not an absolute `== [...]`) because under
    TODAY's unfixed addon the boot-time registration loop has ALREADY registered
    COMBAT_LOG_EVENT_UNFILTERED unconditionally — itself rejected into this same list — so
    this test's own pass/fail is independent of whether D4 is implemented yet."""
    a = load_addon(client="forever")
    before = list(a.forbidden_registrations())
    frame = a.g.CreateFrame("Frame")

    frame.RegisterEvent(frame, "COMBAT_LOG_EVENT_UNFILTERED")

    assert a.forbidden_registrations() == before + ["COMBAT_LOG_EVENT_UNFILTERED"]
    assert frame.IsEventRegistered(frame, "COMBAT_LOG_EVENT_UNFILTERED") is False


def test_unknown_events_do_not_break_addon_load_or_other_registrations():
    """[GUARD] D5 harness-capability / robustness: the seven events the beta measurement
    found genuinely unknown to the client (RegisterEvent raises) must not prevent the addon
    from loading or from registering every OTHER, known event — exactly the ADR's own
    framing ('fail quietly under the existing pcall... not this defect'). The
    forbidden-registrations count is DELIBERATELY not asserted here (that is D4's own
    concern, covered by `test_forever_login_records_zero_forbidden_registrations` above) —
    today's unfixed addon still registers the restricted combat-log event unconditionally
    at boot, which would make an `== []` assertion here red for D4's reason, not D5's."""
    a = load_addon(client="forever")  # construction alone exercises the registration loop

    assert a.is_event_registered("PLAYER_LOGIN") is True
    assert a.is_event_registered("SKILL_LINES_CHANGED") is True
    assert a.is_event_registered("CRAFT_SHOW") is False


# ── D5 integration smoke ───────────────────────────────────────────────────────────────
def test_forever_login_completes_without_raising_and_still_stamps_client_identity():
    """Full integration smoke: a login on Forever with a realistic druid skill/profession/
    quest state completes end to end with no crash, and composes correctly with ADR 0321's
    client stamp."""
    a = load_addon(client="forever", player_class="DRUID")
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11)
    a.set_completed_quests(1)

    a.login()  # must not raise

    assert a.char().get("client") == {
        "project": 1, "version": "1.60.1", "build": "69913", "toc": 16001,
    }


# ── ADR 0331 D2: buildConsumableCache checks its accessors first ──────────────────────────
# (ADR 0352 update: Forever has `C_Item.GetItemSpell`, so the cache builds there; the specs
# below pin "no error reported" on a login/bag-update under Forever.)
#
# The bare `GetItemSpell`/`GetItemInfo` globals are measured absent on Forever
# (forever_beta_1.60.1.69913.json's `exists` map: "GetItemSpell": "nil", "GetItemInfo":
# "nil"); a capture that called them unchecked raised "attempt to call a nil value" on every
# bag change (issue #42's Forever sibling). D2 requires the capture to check its accessors
# itself and quietly return when one is absent, so no error is reported at all.
def test_forever_login_and_bag_update_report_no_error_from_the_consumable_cache():
    """[RED] D2: a stocked bag item + PLAYER_LOGIN + two BAG_UPDATE_DELAYED fires under the
    Forever profile must report NO error at all — today `buildConsumableCache` calls
    `GetItemSpell` unchecked, which is nil under the (now Forever-accurate) profile, so the
    D1 guard catches and reports "attempt to call a nil value" on every one of these three
    calls; right-reason red until the capture gains its own D2 existence check."""
    a = load_addon(client="forever")
    a.stock_consumable(13446, 17534, item_name="Major Healing Potion")

    a.login()
    a.bag_update()
    a.bag_update()

    assert a.error_handler_calls() == []
    assert not any("attempt to call" in c for c in a.print_calls())


def test_forever_bag_update_still_captures_bags_when_the_consumable_cache_cannot_build():
    """[RED] D2 composed with D1: even though the consumable cache cannot build on Forever,
    the SIBLING `captureBags` step (D1 isolation) still writes the stocked item into
    `["bags"]["items"]` — bags assertion FIRST so a run shows which half of this test fails:
    the bags half already passes today (D1 is shipped), the no-error half is what is red."""
    a = load_addon(client="forever")
    a.stock_consumable(13446, 17534, item_name="Major Healing Potion")

    a.bag_update()

    assert a.char()["bags"]["items"] == {13446: 1}
    assert a.error_handler_calls() == []


# ── [GUARD] regression: the consumable cache still builds and records a use ───────────────
def test_consumable_cache_still_builds_and_records_a_consumable_use():
    """[GUARD] Regression pin: the consumable-use capture path (ADR 0122, trigger moved to
    the player's own UNIT_SPELLCAST_SUCCEEDED by ADR 0352) is unaffected by D2's existence
    check — a stocked, cached item's use is still recorded end to end."""
    a = load_addon()
    a.stock_consumable(13446, 17534, item_name="Major Healing Potion")
    a.bag_update()

    a.use_item(17534)

    assert len(a.consumables()) == 1
