"""Audit/backfill spec for GitHub issue #44 ("A marker gap"), against ADR 0300 D8 and
ADR 0332 D5's explicit punt of this exact gap.

D8's rule: **every** accessor `captureStats` reads that fails gets its name appended to
``["degraded"]``, and the field it feeds goes nil while every sibling field is still
captured. `captureStats` (`addons/Ironledger_Capture/Ironledger_Capture.lua`) only honours
that rule for reads that go through its nested `readStat(accessorName, fn, ...)` helper.
Sixteen reads (the addon's own inline comment undercounts them as "fifteen" — see the
red-phase report) are raw `pcall`s whose failure is silently dropped instead:

    pcall(UnitStat, "player", 1..5)              -- str/agi/sta/int/spi
    pcall(UnitAttackPower, "player")
    pcall(UnitRangedAttackPower, "player")
    pcall(UnitDefense, "player")
    pcall(UnitArmor, "player")
    pcall(UnitResistance, "player", 2..6)        -- fire/nature/frost/shadow/arcane
    pcall(UnitHealthMax, "player")
    pcall(UnitPowerMax, "player", 0)

Measured on the real Forever beta client: `UnitDefense` is ABSENT (nil global),
`stats.defense` came back nil, and `stats.degraded` came back EMPTY — the field goes
missing exactly as D8 predicts, but with no name to explain why.

Ratified interface (naming mirrors the addon's existing "Name(arg)" convention, e.g. the
already-shipped ``"GetSpellBonusDamage(3)"``): ``"UnitStat(1)"``..``"UnitStat(5)"``,
``"UnitAttackPower"``, ``"UnitRangedAttackPower"``, ``"UnitDefense"``, ``"UnitArmor"``,
``"UnitResistance(2)"``..``"UnitResistance(6)"``, ``"UnitHealthMax"``,
``"UnitPowerMax(0)"``.

Harness addition this pass makes (`tests/wow_addon_harness.py`, additive, GUARD-checked
below): the eight multi-return mock accessors above now also check `MOCK.statApiAbsent`
(mirroring the pre-existing `GetSpellBonusDamage`/`GetSpellCritChance` per-argument-key
idiom), so `Addon.set_stat_api_absent(...)` can model one of them going absent
independent of its siblings, exactly as it already could for the seven zero-arg / two
per-school accessors ADR 0300 D8 already covers. This is pure plumbing: nothing any
pre-existing spec does sets these keys, so every other spec is unaffected (see the
`test_addon_stats.py`/`test_addon_stats_secret.py` full run in the red-phase report).

The committed measurement `tests/client_profiles/measurements/forever_beta_1.60.1.69913.json`'s
`exists` map reads ``"UnitDefense": "nil"``; the harness defines no `UnitDefense`, so
`load_addon(client="forever")` has none — no per-test override needed for the point-5 test
below. (ADR 0415 later moved defense to `UnitDefenseSkill`.)

At authoring time `captureStats` does not append any of these sixteen names to
``degraded`` under any condition — so every [RED] test below fails because the naming is
MISSING (an assertion on ``degraded``'s contents), never because of a harness/mock bug:
`test_harness_can_model_each_previously_unnamed_accessor_going_absent` (a GUARD, added
this pass) independently proves the mock plumbing itself works, isolating "the harness
can express this" from "the addon does the naming".

Two contract points from the ratified interface are already pinned elsewhere and are
NOT duplicated here (see the red-phase report for the full inventory):
  * Point 3 (a fully-answering snapshot leaves ``degraded`` empty) —
    `test_addon_stats.py::test_degraded_list_is_empty_on_a_fully_resolved_snapshot`.
  * Point 4 (a SECRET return is never a degraded name, ADR 0332) —
    `test_addon_stats_secret.py::test_all_stat_accessors_secret_skips_the_whole_sheet_and_preserves_prior`
    (covers all sixteen of these accessors via `set_stats_restricted`, since a
    whole-sheet skip cannot produce any new `degraded` entry at all) plus its
    `UnitAttackPower`/`UnitArmor`-specific siblings.
"""
from __future__ import annotations

import pytest

from tests.wow_addon_harness import load_addon

_TRIGGERS = ["equipment_changed", "unit_stats", "combat_rating_update", "login"]


def _snapshot(a, trigger="equipment_changed"):
    """Arm the debounced snapshot with one trigger, deliver the one-shot timer, read it."""
    getattr(a, trigger)()
    a.flush_timers()
    return a.stats()


# Each case: (accessor identity, field it feeds, an unrelated sibling field + its
# staged default value, proving independence per ADR 0300 D8's per-read guarantee).
_CASES = [
    ("UnitStat(1)", "str", "agi", 30),
    ("UnitStat(2)", "agi", "str", 45),
    ("UnitStat(3)", "sta", "str", 45),
    ("UnitStat(4)", "int", "str", 45),
    ("UnitStat(5)", "spi", "str", 45),
    ("UnitAttackPower", "ap", "rap", 110),
    ("UnitRangedAttackPower", "rap", "ap", 220),
    ("UnitDefenseSkill", "defense", "armor", 3500),
    ("UnitArmor", "armor", "defense", 315),
    ("UnitResistance(2)", "fireRes", "natureRes", 20),
    ("UnitResistance(3)", "natureRes", "fireRes", 60),
    ("UnitResistance(4)", "frostRes", "fireRes", 60),
    ("UnitResistance(5)", "shadowRes", "fireRes", 60),
    ("UnitResistance(6)", "arcaneRes", "fireRes", 60),
    ("UnitHealthMax", "hpMax", "manaMax", 4800),
    ("UnitPowerMax(0)", "manaMax", "hpMax", 3200),
]
_CASE_IDS = [identity for identity, *_ in _CASES]


# ══════════════════════════════════════════════════════════════════════════════
# Harness pin [GUARD] — the new mock plumbing itself, independent of the addon
# ══════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("identity, field, sibling, sibling_value", _CASES, ids=_CASE_IDS)
def test_harness_can_model_each_previously_unnamed_accessor_going_absent(
        identity, field, sibling, sibling_value):
    """[GUARD, harness plumbing only] Isolates "the mock can express this accessor as
    absent" from "the addon names it" — asserts directly against the mock's own state
    (MOCK.statApiAbsent), never against captureStats. If this were false every RED test
    below would be meaningless (it would be failing on a broken mock, the wrong reason)."""
    a = load_addon(client="forever")
    a.set_stat_api_absent(identity)
    assert a.g.MOCK.statApiAbsent[identity] is True


# ══════════════════════════════════════════════════════════════════════════════
# Issue #44 [RED] — each of the sixteen raw-pcall reads must now be NAMED on failure
# ══════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("identity, field, sibling, sibling_value", _CASES, ids=_CASE_IDS)
def test_absent_accessor_is_named_in_degraded_and_only_its_own_field_goes_nil(
        identity, field, sibling, sibling_value):
    """[RED] Ratified interface point 1: an ABSENT accessor (the mock's `pcall` fails,
    modelling a client build without that API) is named in `degraded`, the field it
    feeds goes nil, and an unrelated sibling field is still captured (ADR 0300's
    per-read independence, unaffected by this gap)."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent(identity)
    s = _snapshot(a)
    assert s is not None
    assert field not in s, f"{field!r} should be nil once {identity} fails"
    assert s[sibling] == sibling_value
    assert s["degraded"] == [identity], (
        f"{identity} failed but was not named in degraded: {s['degraded']!r}")


def test_a_genuinely_nil_global_is_named_exactly_like_a_defined_accessor_that_errors():
    """[RED] Ratified interface point 2, contrasted directly with point 1's mechanism:
    an accessor that EXISTS (as a Lua global) but raises is named the same way as one
    that is truly ABSENT (the global itself is nil) — the two must not be distinguishable
    in the stored data, per D8's own wording ("the failing accessor's name"). This test
    nils the real Lua global directly (not the `MOCK.statApiAbsent` error-injection path
    used above), reproducing the EXACT condition ADR 0332's sibling issue measured on the
    real Forever client for `UnitDefense`: "UnitDefense is ABSENT (nil global)"."""
    a = load_addon(client="forever")
    a.set_stats()
    assert a.g.UnitDefenseSkill is not None  # sanity: Forever defines it before we nil it
    a.g.UnitDefenseSkill = None
    s = _snapshot(a)
    assert s is not None
    assert "defense" not in s
    assert s["armor"] == 3500          # sibling field unaffected
    assert s["degraded"] == ["UnitDefenseSkill"]


def test_multiple_previously_unnamed_accessors_failing_together_are_each_named_independently():
    """[RED] Generalizes the per-read independence guarantee (ADR 0300 D8) across THREE
    of the sixteen previously-unnamed accessors at once, spanning three different
    families (a UnitStat slot, a UnitResistance school, and a bare zero-arg accessor):
    each is named, and none of the other thirteen (nor any of the seven already-covered
    zero-arg/per-school accessors) is affected."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("UnitStat(3)", "UnitResistance(4)", "UnitHealthMax")
    s = _snapshot(a)
    assert s is not None
    assert "sta" not in s
    assert "frostRes" not in s
    assert "hpMax" not in s
    assert s["str"] == 45
    assert s["agi"] == 30
    assert s["fireRes"] == 60
    assert s["manaMax"] == 4800
    assert sorted(s["degraded"]) == sorted(
        ["UnitStat(3)", "UnitResistance(4)", "UnitHealthMax"])


def test_a_previously_unnamed_accessor_recovering_shrinks_degraded_on_the_next_capture():
    """[RED] Mirrors `test_addon_stats.py`'s wholesale-overwrite pin
    (`test_degraded_list_shrinks_when_accessor_recovers_on_next_capture`) for one of the
    sixteen accessors this issue adds naming for, proving the fix must honour the SAME
    latest-wins semantics `degraded` already has, not a special case."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("UnitArmor")
    s1 = _snapshot(a, "equipment_changed")
    assert s1["degraded"] == ["UnitArmor"]
    assert "armor" not in s1

    a.clear_stat_api_absent("UnitArmor")
    s2 = _snapshot(a, "unit_stats")
    assert s2["degraded"] == []
    assert s2["armor"] == 3500


def test_a_previously_unnamed_accessor_failing_alongside_an_already_named_one_are_both_listed():
    """[RED] Proves the fix composes with the EXISTING readStat()-backed naming path
    (ADR 0300 D8, already green) rather than replacing or short-circuiting it: one
    already-covered zero-arg accessor (GetBlockChance) and one of this issue's
    previously-silent reads (UnitPowerMax(0)) fail in the SAME snapshot, and both names
    land in `degraded`."""
    a = load_addon(client="forever")
    a.set_stats()
    a.set_stat_api_absent("GetBlockChance", "UnitPowerMax(0)")
    s = _snapshot(a)
    assert s is not None
    assert "blockPct" not in s
    assert "manaMax" not in s
    assert sorted(s["degraded"]) == sorted(["GetBlockChance", "UnitPowerMax(0)"])


# ══════════════════════════════════════════════════════════════════════════════
# Ratified interface point 5 [RED] — the Forever client profile's own measured absence
# ══════════════════════════════════════════════════════════════════════════════
# `UnitDefense` is measured ABSENT on the real Forever beta client
# (tests/client_profiles/measurements/forever_beta_1.60.1.69913.json's `exists` map:
# "UnitDefense": "nil"; `values`: "UnitDefense": "ABSENT"), and the harness defines none.
def test_forever_profile_login_capture_captures_defense_and_is_not_degraded():
    """[RED] ADR 0415 inverts the #44 shape: purely from `load_addon(client="forever")`
    a login stats capture stores `defense` (UnitDefenseSkill's skill + modifier, the
    315 default) and `degraded` is empty, siblings intact."""
    a = load_addon(client="forever")
    a.set_stats()
    s = _snapshot(a, "login")
    assert s is not None
    assert s["defense"] == 315
    assert s["armor"] == 3500
    assert s["str"] == 45
    assert "UnitDefenseSkill" not in s["degraded"]
    assert s["degraded"] == []
