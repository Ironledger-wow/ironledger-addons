"""Host-side specs for Ironledger_Capture's D4 guard fix (ADR 0268), against the
learned-recipes facet (``["recipes"]``, ADR 0038).

D4 (ADR 0268): the open-profession snapshot rejects a nil/``"UNKNOWN"`` profession
(``if not profName or profName == "UNKNOWN" then return nil end``). Comparison is exact-case
(``"UNKNOWN"``); no case-insensitive variant.
"""
from __future__ import annotations


from tests.wow_addon_harness import load_addon


# ── D4: the C_TradeSkillUI open-profession snapshot ─────────────────────────────
def test_tradeskillui_profession_unknown_writes_nothing():
    """The C_TradeSkillUI path rejects the literal "UNKNOWN" profession."""
    a = load_addon()
    a.open_tradeskill_ui("UNKNOWN", [{"recipe_id": 3871, "learned": True,
                                      "name": "Formal White Shirt"}])
    a.trade_skill_show()
    assert a.recipes() is None


# ── D4 coverage items 24/25: snapshotLegacyCraft (Craft frame — Enchanting) ─────