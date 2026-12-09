"""Parity specs (ADR 0639 D7): the Python route view and the in-game route window must compute the
same plan from the same world, to the copper.

One JSON per case under `tests/fixtures/ironledger_professions/` holds a hermetic world, a few HAND-DERIVED
`pins` and the full `expected` view captured from the Python reference (see
`tests/ironledger_professions_fixtures.py`).

  test_fixture_set_is_exactly_the_planned_set       [GUARD]  the plan's cases, each hand-derived
  test_the_golden_agrees_with_the_hand_pins[case]   [GUARD]  a wrong golden cannot pass
  test_parity_python[case]                          [GUARD]  `query_layer.route_for_profession` is the
                                                             reference: it passes every case today
  test_parity_lua[case]                             [RED]    the addon's `ComputeView`, fed by the
                                                             GENERATED file (the generator is under
                                                             test in every case), reproduces it
  test_compute_is_pure_and_repeatable               [RED]    ComputeView leaves the fixed inputs and
                                                             the world alone and answers the same twice
"""
from __future__ import annotations

import pytest

from ironledger.query import layer as query_layer
from tests.ironledger_professions_fixtures import (REQUIRED_CASES, boot_case, build_world, load_cases,
                                             project, subset)
from tests.suite_defaults import REALM

CASES = load_cases()


def test_fixture_set_is_exactly_the_planned_set():
    """[GUARD] Every planned case is a file and nothing else is; every case carries a derivation,
    hand pins and the expected view, and none carries a product-only recipe row (the client can
    only answer by spell, ADR 0639 scope)."""
    assert len(set(REQUIRED_CASES)) == len(REQUIRED_CASES)
    assert set(CASES) == set(REQUIRED_CASES)
    for name, case in CASES.items():
        assert case["derivation"] and case["pins"] and "expected" in case, name
        assert "known_products" not in case, name
        assert all(isinstance(s, int) for s in case["known_spells"]), name


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_golden_agrees_with_the_hand_pins(name):
    """[GUARD] The hand-derived pins (picks, crafts, net cost, fees, totals) hold in the stored
    golden, so a golden that is merely the Python reference's output is also right by hand."""
    assert subset(CASES[name]["pins"], CASES[name]["expected"]) == []


@pytest.mark.parametrize("name", sorted(CASES))
def test_parity_python(name, db, monkeypatch, tmp_path):
    """[GUARD] `route_for_profession` reproduces the stored golden."""
    case = CASES[name]
    me = build_world(case, db, monkeypatch, tmp_path)
    view = query_layer.route_for_profession(db, case["profession"], REALM, me)
    assert project(view) == case["expected"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_parity_lua(name, db, monkeypatch, tmp_path):
    """[RED] The addon's `ComputeView` reproduces the case from the generated data and the live
    state: skill by skill line id, known spells, bags, this character's bank, the other
    characters' Ironledger_CaptureDB entries (hidden, other-faction and other-realm ones included),
    and the scan the case lists (none when `listings` is null)."""
    from ironledger.ingest.addon_data.professions_data import render_lua
    from tests.ironledger_professions_lua import compute

    case = CASES[name]
    me = build_world(case, db, monkeypatch, tmp_path)
    a = boot_case(case, render_lua(db), me)
    view = compute(a, case["profession"])
    assert view is not None
    assert project(view) == case["expected"]


def test_compute_is_pure_and_repeatable(db, monkeypatch, tmp_path):
    """[RED] Two computes of the same state answer the same, and the shared fixed inputs
    (`Ironledger_ProfessionsData`) are exactly what they were: a plan never edits what it reads."""
    from ironledger.ingest.addon_data.professions_data import render_lua
    from tests.ironledger_professions_lua import compute, route_data_snapshot

    case = CASES["full_route_stress"]
    me = build_world(case, db, monkeypatch, tmp_path)
    a = boot_case(case, render_lua(db), me)
    before = route_data_snapshot(a)
    first = project(compute(a, case["profession"]))
    second = project(compute(a, case["profession"]))
    assert first == second == case["expected"]
    assert route_data_snapshot(a) == before
