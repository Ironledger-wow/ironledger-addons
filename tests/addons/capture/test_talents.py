"""Host-side specs for the Ironledger_Capture `["talents"]` capture logic (ADRs 0108/0110).

Drives the real v18 addon through the mock WoW client and asserts on the emitted
`["talents"]` snapshot, plus that the run-close path stamps the dominant spec. The emit
shape is fed through the real `ironledger.ingest.capture.talents.to_rows` so addon-logic + ingest are
pinned together.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon


def test_no_talent_tabs_writes_no_section():
    a = load_addon()
    a.fire("CHARACTER_POINTS_CHANGED")           # talent API not ready (no tabs)
    assert a.char().get("talents") is None


