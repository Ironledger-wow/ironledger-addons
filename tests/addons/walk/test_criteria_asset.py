"""ADR 0395 D7 -- Ironledger_Walk's `legacy_challenges` walk keeps each criterion's asset id (red phase).

Since ADR 0382 D8/D10 the challenge DEFINITIONS (criterion text, type, required) live in
Ironledger_Walk's `legacy_challenges` walk, which already stores the criterion `type` (the 2nd
return of `GetAchievementCriteriaInfo`) and discards the 8th (`assetID`). Red plan R1 puts the
asset id there: the criterion record becomes `{text, type, required, asset}`. Ironledger_Capture's
per-character PROGRESS criteria are not definitions; ADR 0431 D1 later gave them the
per-faction `text` and `asset`, pinned in `tests/addons/capture/test_legacy_faction_text_0431.py`.

Measured (`tests/client_profiles/measurements/forever_beta_1.60.1.70338_exploration_criteria.json`,
2026-10-11): criterion 6 of 62355 ("Explore Kalimdor") is type 8 with asset 728 (the zone
challenge's achievement id); criterion 1 of 728 ("Explore Durotar") is type 43 with asset 262
(a `WorldMapOverlay` id). A real asset of 0 is kept; an UNSTAGED asset is absent (not
fabricated as 0), so ingest can store NULL.

The Ironledger_Walk spec idiom is `tests/addons/capture/test_legacy.py`'s: boot the Ironledger_Capture +
Ironledger_Walk pair, stage categories and challenges, run the `legacy_challenges` walk to done.
The Ironledger_Walk version is never pinned. Tags: [RED] fails today because the asset is dropped,
[GUARD] passes today and must stay green.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon


def _boot():
    return load_addon(client="forever", ironledger_walk=True)


def _flat(arr):
    return [arr[k] for k in sorted(arr)] if isinstance(arr, dict) else arr


def _walk_definitions(a) -> dict:
    """Run the `legacy_challenges` walk to done and return its `data`, criteria flattened."""
    a.set_legacy_constants()
    a.g.Ironledger_Walk.startKind("legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "done"
    walk = a.ironledger_walk_walk("legacy_challenges")
    assert walk is not None
    out = {}
    for k, v in (walk.get("data") or {}).items():
        v = dict(v)
        if "criteria" in v:
            v["criteria"] = _flat(v["criteria"])
        out[k] = v
    return out


def _stage(a, challenges):
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, challenges)


def test_the_measured_explore_chain_keeps_its_criterion_type_and_asset_id():
    """[RED] A type 8 criterion carries the zone challenge's achievement id and a type 43
    criterion carries a WorldMapOverlay id, beside the text and required it already stored."""
    a = _boot()
    _stage(a, [
        {"id": 62355, "name": "Explore Kalimdor", "points": 0,
         "criteria": [{"text": "Durotar", "type": 8, "asset_id": 728, "required": 1}]},
        {"id": 728, "name": "Explore Durotar", "points": 0,
         "criteria": [{"text": "Orgrimmar", "type": 43, "asset_id": 262, "required": 1}]},
    ])
    a.login()
    data = _walk_definitions(a)
    assert data["challenge:62355"]["criteria"] == [
        {"text": "Durotar", "type": 8, "asset": 728, "required": 1}]
    assert data["challenge:728"]["criteria"] == [
        {"text": "Orgrimmar", "type": 43, "asset": 262, "required": 1}]


def test_a_real_zero_type_and_zero_asset_are_kept_as_zero():
    """[RED] A criterion the client answers with type 0 and asset 0 keeps both zeros."""
    a = _boot()
    _stage(a, [{"id": 70000, "name": "Kill boars", "points": 1,
                "criteria": [{"text": "Kill boars", "type": 0, "asset_id": 0, "required": 10}]}])
    a.login()
    assert _walk_definitions(a)["challenge:70000"]["criteria"] == [
        {"text": "Kill boars", "type": 0, "asset": 0, "required": 10}]


def test_criteria_keep_their_order_and_each_its_own_asset():
    """[RED] Several criteria of one challenge keep their ordinal order, each its own type and
    asset id (the continent challenges name their zones one criterion each)."""
    a = _boot()
    _stage(a, [{"id": 62355, "name": "Explore Kalimdor", "points": 0, "criteria": [
        {"text": "Durotar", "type": 8, "asset_id": 728, "required": 1},
        {"text": "Mulgore", "type": 8, "asset_id": 729, "required": 1},
        {"text": "Teldrassil", "type": 8, "asset_id": 730, "required": 1}]}])
    a.login()
    crit = _walk_definitions(a)["challenge:62355"]["criteria"]
    assert [(c["text"], c["type"], c["asset"]) for c in crit] == [
        ("Durotar", 8, 728), ("Mulgore", 8, 729), ("Teldrassil", 8, 730)]


def test_an_unstaged_asset_is_absent_not_fabricated_as_zero():
    """[GUARD] A criterion the client answers without an asset id (the existing specs' shape)
    still reads type 0 and carries no `asset` key, so ingest stores NULL, not 0."""
    a = _boot()
    _stage(a, [{"id": 64400, "name": "Explore Durotar", "points": 0,
                "criteria": [{"text": "Explore Durotar", "completed": True, "quantity": 1,
                              "required": 1}]}])
    a.login()
    assert _walk_definitions(a)["challenge:64400"]["criteria"] == [
        {"text": "Explore Durotar", "type": 0, "required": 1}]

