"""Host-side specs for the Ironledger_Capture stat-sheet snapshot (ADRs 0126/0110/0300).

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on the single ``["stats"]`` **latest-wins** section.

ADR 0126 shipped the facet's trigger/debounce protocol (unchanged, out of scope here —
the event-registration / per-trigger / primary-stat / resistance / ts-stamp / debounce /
latest-wins tests below are pre-existing GUARDS that stay green). ADR 0300 corrects the
STAT-VALUE half of the facet: five APIs the addon called (`UnitSpellDamage`,
`GetCombatRatingBonus` via `CR_CRIT_MELEE`/`CR_HIT_MELEE`, `UnitDodge`, `UnitParry`,
`UnitBlock`) do not exist on the Classic Era 1.15.9 client at all, so `crit_pct`,
`hit_pct`, `spell_power`, `dodge_pct`, `parry_pct` and `block_pct` have been NULL in
every row ever written. D6 DELETES those five globals from the harness (not stubs —
a mock answering a call the real client refuses manufactures a green) and adds the real
Era accessors instead (`GetCritChance`, `GetRangedCritChance`, `GetHitModifier`,
`GetSpellHitModifier`, `GetDodgeChance`, `GetParryChance`, `GetBlockChance`,
`GetSpellBonusDamage(school)`, `GetSpellCritChance(school)`). D1 renames the flat Lua
keys: `meleeCritPct`/`rangedCritPct`/`meleeHitPct`/`spellHitPct` replace the retired
`sp`/`critPct`/`hitPct`; `dodgePct`/`parryPct`/`blockPct` keep their names but now read
through the real accessors. D2 adds a NEW `["schools"]` sub-table — per-school
`{sp, critPct}` over all seven spell-school indices (1 Physical … 7 Arcane). D8 adds a
`["degraded"]` list naming any accessor whose pcall failed this capture (the accessor's
plain name, or `"Name(school)"` for a per-school read — R4).

At authoring time the addon still calls the FIVE NOW-DELETED globals and still writes the
RETIRED flat keys — every ADR-0300 test below is RED because the feature is MISSING: a
call to a deleted global now genuinely errors inside its own pcall (nils that field, per
the pre-existing per-read pcall guard), and the addon never calls the seven new accessors
or writes `schools`/`degraded` at all. GREEN once the implementer swaps in the corrected
API calls. The harness stat mocks (`tests/wow_addon_harness.py`) import + boot cleanly and
`test_harness_no_longer_exposes_removed_stat_accessors` is a GUARD proving the harness
edit itself landed independent of the addon — so every other red here is the missing
capture, never a broken mock.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# The four snapshot triggers ADR 0126 binds the implementer to register (unchanged by
# ADR 0300 — trigger set / debounce are out of scope, CLAUDE.md/ADR text).
_TRIGGERS = ["equipment_changed", "unit_stats", "combat_rating_update", "login"]


def _snapshot(a, trigger="equipment_changed"):
    """Arm the debounced snapshot with one trigger, deliver the one-shot timer, read it."""
    getattr(a, trigger)()
    a.flush_timers()
    return a.stats()


# ── event registration (ADR 0126, unchanged — GUARD) ────────────────────────────
def test_all_four_stat_events_registered():
    a = load_addon(client="forever")
    assert a.is_registered("PLAYER_LOGIN")
    assert a.is_registered("PLAYER_EQUIPMENT_CHANGED")
    assert a.is_registered("UNIT_STATS")
    assert a.is_registered("COMBAT_RATING_UPDATE")


# ── each trigger fires the (debounced) snapshot (ADR 0126, unchanged — GUARD) ────
def test_snapshot_written_on_equipment_changed():
    a = load_addon(client="forever")
    a.set_stats()
    assert _snapshot(a, "equipment_changed") is not None


def test_snapshot_written_on_unit_stats():
    a = load_addon(client="forever")
    a.set_stats()
    assert _snapshot(a, "unit_stats") is not None


def test_snapshot_written_on_combat_rating_update():
    a = load_addon(client="forever")
    a.set_stats()
    assert _snapshot(a, "combat_rating_update") is not None


def test_snapshot_written_on_player_login():
    a = load_addon(client="forever")
    a.set_stats()
    assert _snapshot(a, "login") is not None


# ── fields ADR 0300 leaves UNCHANGED (GUARD, ported off the retired sp/critPct/hitPct
# kwargs the harness now rejects) ────────────────────────────────────────────────
def test_snapshot_captures_all_primary_stats():
    a = load_addon(client="forever")
    a.set_stats(str=45, agi=30, sta=80, int=200, spi=150)
    s = _snapshot(a)
    assert s["str"] == 45
    assert s["agi"] == 30
    assert s["sta"] == 80
    assert s["int"] == 200
    assert s["spi"] == 150


def test_snapshot_captures_attack_and_ranged_power():
    """ap/rap are UNCHANGED by ADR 0300 — spell power moves out entirely, into the new
    per-school table (see test_snapshot_no_longer_carries_the_retired_flat_names /
    test_snapshot_captures_spell_power_and_crit_for_all_seven_schools)."""
    a = load_addon(client="forever")
    a.set_stats(ap=220, rap=110)
    s = _snapshot(a)
    assert s["ap"] == 220
    assert s["rap"] == 110


def test_snapshot_captures_defense():
    a = load_addon(client="forever")
    a.set_stats(defense=315)
    s = _snapshot(a)
    assert s["defense"] == 315


def test_snapshot_captures_armor():
    a = load_addon(client="forever")
    a.set_stats(armor=3500)
    s = _snapshot(a)
    assert s["armor"] == 3500


def test_snapshot_captures_each_resistance_by_school():
    """Each resistance must land under its OWN field — a mislabel (reading the wrong school
    index) is a real bug. Distinct values per school force the mapping to be exact
    (fire=2, nature=3, frost=4, shadow=5, arcane=6 — the pinned WoW UnitResistance
    indices, distinct from the NEW spell-school indices below)."""
    a = load_addon(client="forever")
    a.set_stats(fireRes=60, natureRes=20, frostRes=25, shadowRes=15, arcaneRes=10)
    s = _snapshot(a)
    assert s["fireRes"] == 60
    assert s["natureRes"] == 20
    assert s["frostRes"] == 25
    assert s["shadowRes"] == 15
    assert s["arcaneRes"] == 10


def test_snapshot_captures_hp_and_mana_max():
    a = load_addon(client="forever")
    a.set_stats(hpMax=3200, manaMax=4800)
    s = _snapshot(a)
    assert s["hpMax"] == 3200
    assert s["manaMax"] == 4800


def test_snapshot_stamps_ts_from_the_settle_time():
    """``ts`` is ``time()`` read at the timer fire (the settled moment), not at the event."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_time(1000)
    a.equipment_changed()          # armed at t=1000
    a.set_time(1050)               # …the burst settles later
    a.flush_timers()               # timer fires at t=1050
    assert a.stats()["ts"] == 1050


# ── debounce: the write is DEFERRED to the timer, and bursts collapse to one (GUARD) ──
def test_write_is_deferred_until_the_timer_fires():
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()
    assert a.stats() is None       # armed, but not yet settled → nothing written
    a.flush_timers()
    assert a.stats() is not None


def test_rapid_fire_events_collapse_to_one_settled_snapshot():
    a = load_addon(client="forever")
    a.set_stats(str=10)
    a.set_time(2000)
    a.equipment_changed()
    a.unit_stats()
    a.combat_rating_update()       # rapid-fire — all arm the same one-shot timer
    a.set_stats(str=42)            # the value that has settled by the time it fires
    a.set_time(2100)
    a.flush_timers()               # one settled fire
    s = a.stats()
    assert s is not None
    assert s["str"] == 42
    assert s["ts"] == 2100


# ── latest-wins overwrite (GUARD) ────────────────────────────────────────────────
def test_latest_wins_second_snapshot_replaces_first():
    a = load_addon(client="forever")
    a.set_stats(str=10, ap=100)
    a.set_time(3000)
    assert _snapshot(a, "equipment_changed")["str"] == 10

    a.set_stats(str=20, ap=250)
    a.set_time(3100)
    s = _snapshot(a, "unit_stats")
    assert s["str"] == 20          # overwritten
    assert s["ap"] == 250
    assert s["ts"] == 3100         # ts advanced (wholesale replace)


# ══════════════════════════════════════════════════════════════════════════════
# ADR 0300 — the corrected stat accessors
# ══════════════════════════════════════════════════════════════════════════════

# ── D1: the seven flat accessor-backed fields ────────────────────────────────
def test_snapshot_uses_the_seven_new_flat_stat_accessors():
    """[RED] (L1) — set all seven, assert exact echo."""
    a = load_addon(client="forever")
    a.set_stats(meleeCritPct=22.5, rangedCritPct=17.25, meleeHitPct=7.75,
                spellHitPct=4.5, dodgePct=9.1, parryPct=6.6, blockPct=3.3)
    s = _snapshot(a)
    assert s["meleeCritPct"] == 22.5
    assert s["rangedCritPct"] == 17.25
    assert s["meleeHitPct"] == 7.75
    assert s["spellHitPct"] == 4.5
    assert s["dodgePct"] == 9.1
    assert s["parryPct"] == 6.6
    assert s["blockPct"] == 3.3


def test_snapshot_no_longer_carries_the_retired_flat_names():
    """[RED] (L1/L2) — critPct/hitPct/sp must be ABSENT outright, not merely renamed
    elsewhere: a lingering key would mean the addon still writes the retired shape
    alongside the new one. Checked TOGETHER with the corrected replacements' presence —
    deleting the phantom globals alone already makes the retired keys vanish (they were
    only ever populated by those now-deleted calls), so absence alone cannot prove the
    RENAME landed; only a genuine replacement can."""
    a = load_addon(client="forever")
    a.set_stats()
    s = _snapshot(a)
    assert s is not None
    assert "critPct" not in s
    assert "hitPct" not in s
    assert "sp" not in s
    assert "meleeCritPct" in s
    assert "meleeHitPct" in s


def test_snapshot_reads_melee_and_ranged_crit_as_distinct_fields():
    """[RED] (L2) — distinct values must not alias to the same field."""
    a = load_addon(client="forever")
    a.set_stats(meleeCritPct=30.0, rangedCritPct=12.0)
    s = _snapshot(a)
    assert s["meleeCritPct"] == 30.0
    assert s["rangedCritPct"] == 12.0


def test_snapshot_reads_melee_and_spell_hit_as_distinct_fields():
    """[RED] (L2) — same, for hit."""
    a = load_addon(client="forever")
    a.set_stats(meleeHitPct=8.0, spellHitPct=2.0)
    s = _snapshot(a)
    assert s["meleeHitPct"] == 8.0
    assert s["spellHitPct"] == 2.0


def test_dodge_parry_block_keep_their_field_names_under_the_new_accessors():
    """[RED] (L1) — dodgePct/parryPct/blockPct are UNCHANGED field names, now sourced
    from GetDodgeChance/GetParryChance/GetBlockChance rather than the deleted
    UnitDodge/UnitParry/UnitBlock."""
    a = load_addon(client="forever")
    a.set_stats(dodgePct=11.1, parryPct=4.4, blockPct=2.2)
    s = _snapshot(a)
    assert s["dodgePct"] == 11.1
    assert s["parryPct"] == 4.4
    assert s["blockPct"] == 2.2


# ── D2: per-school spell power / crit ────────────────────────────────────────
def test_snapshot_captures_spell_power_and_crit_for_all_seven_schools():
    """[RED] (L1/L2) — 7 entries, exact values."""
    a = load_addon(client="forever")
    a.set_stats()
    for school in range(1, 8):
        a.set_school_stat(school, spell_power=100 + school, crit_pct=1.0 * school)
    s = _snapshot(a)
    assert len(s["schools"]) == 7
    for school in range(1, 8):
        assert s["schools"][school] == {"sp": 100 + school, "critPct": 1.0 * school}


def test_school_index_uses_the_spell_school_mapping_not_the_resist_mapping():
    """[RED] (L1) — seed distinct per-school values AND distinct resistances; assert no
    cross-contamination. Fire is UnitResistance-index 2 but spell-school-index 3 — a
    conflated read would leak a resistance value into the school table or vice versa."""
    a = load_addon(client="forever")
    a.set_stats(fireRes=601, natureRes=602, frostRes=603, shadowRes=604, arcaneRes=605)
    for school in range(1, 8):
        a.set_school_stat(school, spell_power=700 + school, crit_pct=0.0)
    s = _snapshot(a)
    assert s["fireRes"] == 601
    assert s["natureRes"] == 602
    assert s["frostRes"] == 603
    assert s["shadowRes"] == 604
    assert s["arcaneRes"] == 605
    for school in range(1, 8):
        assert s["schools"][school]["sp"] == 700 + school
    # Fire's resistance (601) must never leak into ANY school slot's spell power.
    assert 601 not in {s["schools"][school]["sp"] for school in range(1, 8)}


def test_school_reads_are_independently_indexed_not_aliased():
    """[RED] (L2) — school 3 != school 6."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_school_stat(3, spell_power=310, crit_pct=3.1)
    a.set_school_stat(6, spell_power=610, crit_pct=6.1)
    s = _snapshot(a)
    assert s["schools"][3] == {"sp": 310, "critPct": 3.1}
    assert s["schools"][6] == {"sp": 610, "critPct": 6.1}
    assert s["schools"][3] != s["schools"][6]


# ── D6: the harness no longer certifies calls the real client refuses ───────────
def test_harness_no_longer_exposes_removed_stat_accessors():
    """[GUARD after harness edit] — the globals D6 deletes (ADR 0300) are nil in the
    mock. GREEN NOW: proves the harness edit landed, independent of the addon — a
    mock that still answered these would manufacture a green the way the pre-0300
    harness did."""
    a = load_addon(client="forever")
    assert a.g.UnitSpellDamage is None
    assert a.g.GetCombatRatingBonus is None
    assert a.g.UnitDodge is None
    assert a.g.UnitParry is None
    assert a.g.UnitBlock is None
    assert a.g.CR_CRIT_MELEE is None
    assert a.g.CR_HIT_MELEE is None


def test_snapshot_stays_complete_without_the_five_retired_globals_defined():
    """[RED] (L3) — with the five retired globals genuinely gone from the client
    (harness), the snapshot must still be COMPLETE: every field, including the ones
    that used to come from those five globals, is present under its corrected name.
    Generalizes "one erroring accessor never aborts the snapshot" to "an accessor
    that no longer exists at all never aborts the snapshot" either."""
    a = load_addon(client="forever")
    a.set_stats()
    s = _snapshot(a)
    assert s is not None
    assert s["ts"] is not None
    for key in ("meleeCritPct", "rangedCritPct", "meleeHitPct", "spellHitPct",
                "dodgePct", "parryPct", "blockPct"):
        assert key in s, key


# ── D8: degraded-reads observability ─────────────────────────────────────────
def test_degraded_list_is_empty_on_a_fully_resolved_snapshot():
    """[RED] (L1) — degraded == [] when every accessor resolves."""
    a = load_addon(client="forever")
    a.set_stats()
    s = _snapshot(a)
    assert s["degraded"] == []


def test_degraded_accessor_produces_nil_field_and_degraded_entry():
    """[RED] (L3) — one absent accessor -> that field nil, its accessor name in degraded."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("GetSpellHitModifier")
    s = _snapshot(a)
    assert "spellHitPct" not in s
    assert s["degraded"] == ["GetSpellHitModifier"]


def test_a_single_degraded_top_level_accessor_nils_only_that_field():
    """[RED] (L2) — of the nine corrected accessors (seven zero-arg + the two
    per-school families), degrading just ONE (GetCritChance) leaves the other eight
    populated: the six remaining zero-arg fields, plus one school's sp AND critPct."""
    a = load_addon(client="forever")
    a.set_stats(meleeCritPct=1.0, rangedCritPct=2.0, meleeHitPct=3.0, spellHitPct=4.0,
                dodgePct=5.0, parryPct=6.0, blockPct=7.0)
    a.set_school_stat(1, spell_power=81, crit_pct=8.1)
    a.set_stat_api_absent("GetCritChance")
    s = _snapshot(a)
    assert "meleeCritPct" not in s
    assert s["rangedCritPct"] == 2.0
    assert s["meleeHitPct"] == 3.0
    assert s["spellHitPct"] == 4.0
    assert s["dodgePct"] == 5.0
    assert s["parryPct"] == 6.0
    assert s["blockPct"] == 7.0
    assert s["schools"][1] == {"sp": 81, "critPct": 8.1}
    assert s["degraded"] == ["GetCritChance"]


def test_multiple_simultaneous_degraded_reads_are_each_named_independently():
    """[RED] (L3)"""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("GetCritChance", "GetParryChance", "GetSpellHitModifier")
    s = _snapshot(a)
    assert "meleeCritPct" not in s
    assert "parryPct" not in s
    assert "spellHitPct" not in s
    assert sorted(s["degraded"]) == sorted(
        ["GetCritChance", "GetParryChance", "GetSpellHitModifier"])


def test_school_spell_power_degrades_independently_by_school():
    """[RED] (L3) — GetSpellBonusDamage(3) absent -> only school 3's sp nil, entry
    "GetSpellBonusDamage(3)"."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("GetSpellBonusDamage(3)")
    s = _snapshot(a)
    assert "sp" not in s["schools"][3]
    assert s["schools"][3]["critPct"] is not None
    for school in (1, 2, 4, 5, 6, 7):
        assert s["schools"][school]["sp"] is not None
    assert s["degraded"] == ["GetSpellBonusDamage(3)"]


def test_a_degraded_school_accessor_nils_only_that_accessors_field_across_all_schools():
    """[RED] (L2) — critPct survives when sp fails, for EVERY school: the failure
    granularity is per (school, accessor), never a whole-school or whole-accessor wipe."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent(*[f"GetSpellBonusDamage({school})" for school in range(1, 8)])
    s = _snapshot(a)
    for school in range(1, 8):
        assert "sp" not in s["schools"][school], school
        assert s["schools"][school]["critPct"] is not None, school
    assert sorted(s["degraded"]) == sorted(
        f"GetSpellBonusDamage({school})" for school in range(1, 8))


def test_every_new_stat_accessor_absent_still_writes_a_full_snapshot():
    """[RED] (L2) — all nine corrected accessors absent (the seven zero-arg + one
    school's two per-school reads) still writes a full snapshot: ts set, primaries
    intact, and exactly nine degraded entries. The root-cause pin: an absent API must
    never mean no row."""
    a = load_addon(client="forever")
    a.set_stats(str=77)
    a.set_stat_api_absent(
        "GetCritChance", "GetRangedCritChance", "GetHitModifier", "GetSpellHitModifier",
        "GetDodgeChance", "GetParryChance", "GetBlockChance",
        "GetSpellBonusDamage(1)", "GetSpellCritChance(1)")
    s = _snapshot(a)
    assert s is not None
    assert s["ts"] is not None
    assert s["str"] == 77
    assert len(s["degraded"]) == 9


def test_degraded_list_shrinks_when_accessor_recovers_on_next_capture():
    """[RED] (L3) — wholesale-overwrite semantics: a later, fully-resolved snapshot
    REPLACES the earlier degraded list, it does not merge with or accumulate over it."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("GetCritChance")
    s1 = _snapshot(a, "equipment_changed")
    assert s1["degraded"] == ["GetCritChance"]

    a.clear_stat_api_absent("GetCritChance")   # the accessor "recovers"
    s2 = _snapshot(a, "unit_stats")
    assert s2["degraded"] == []
    assert "meleeCritPct" in s2


def test_degraded_list_grows_when_accessor_newly_fails():
    """[RED] (L3)"""
    a = load_addon(client="forever")
    a.set_stats()
    s1 = _snapshot(a, "equipment_changed")
    assert s1["degraded"] == []

    a.set_stat_api_absent("GetBlockChance")
    s2 = _snapshot(a, "unit_stats")
    assert s2["degraded"] == ["GetBlockChance"]


def test_burst_where_accessor_fails_only_on_the_settling_read_degrades_the_final_snapshot():
    """[RED] (L3) — debounce interaction: only the settled (timer-fire) read counts."""
    a = load_addon(client="forever")
    a.set_stats()
    a.equipment_changed()                       # armed while GetHitModifier still resolves
    a.set_stat_api_absent("GetHitModifier")      # fails by the time the timer settles
    a.flush_timers()
    s = a.stats()
    assert s is not None
    assert "meleeHitPct" not in s
    assert s["degraded"] == ["GetHitModifier"]


# ── D9: schema version pin ───────────────────────────────────────────────────
def test_addon_schema_version_is_at_least_55():
    """[RED] (L3, contract pin) — a RATCHET, not an equality: ADR 0300's stats capture
    requires 55 or later, and later ADRs (0312 -> 56) keep bumping the same constant."""
    assert SCHEMA_VERSION >= 55
