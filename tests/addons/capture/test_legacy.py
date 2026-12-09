"""ADR 0375 -- the Legacy System capture, Lua addon side, Stage A (red phase, ADR 0139).

Ironledger_Capture captures the account-wide Legacy points reading, a per-character Legacy
build (committed trait-tree spend) and the account-wide Legacy Challenges set into THREE
NEW SavedVariables locations. The capture lives in a NEW file,
`addons/Ironledger_Capture/Legacy.lua`, listed in the toc after `Ironledger_Capture.lua` and
sharing the addon's private namespace `ns`. Specs drive the REAL addon through
`tests/wow_addon_harness.py` and assert on the emitted `Ironledger_CaptureDB`.

Measured (Forever beta 1.60.1.70291, `tests/client_profiles/measurements/
forever_beta_1.60.1.70291_legacy.json`): ids 1187/1188/1189/4225/2802 (professions/
adventure/progression trees, points currency, reward-track faction); one committed config
(6714372) answers `GetConfigIDByTreeID` for all three trees; one shared pool (`{quantity,
maxQuantity, spent}`) answers `GetTreeCurrencyInfo` regardless of which tree is asked;
`TRAIT_CONFIG_UPDATED` also fires for an UNRELATED class-talent config (9962034) in the same
session, so a Legacy capture triggered by it must filter on the config id; a full respec
arrives as a single committed `TRAIT_CONFIG_UPDATED`, with NONE of the mutating `C_Traits`
calls (PurchaseRank/ResetTree/RollbackConfig/CommitConfig) having actually run; the beta
account was granted 16 points via one completed achievement (64283 in this suite,
"Played in the WoW: Forever Beta"), 65 challenges worth 1 point and 46 zone-exploration
challenges worth a REAL 0.

Binding shapes (ADR 0375 Stage A plan section 1, ratified):
  * `Ironledger_CaptureDB.legacyPoints` -- ROOT, append-only array, one row per CHANGED
    account reading: `{ts, earned, outOf, cap, currencyId, factionId, realm, name}`.
  * `Ironledger_CaptureDB.chars[<realm>.<name>].legacyBuild` -- per character, latest-wins,
    wholesale overwrite: `{ts, ids={professions,adventure,progression,currency,faction},
    config, pool={quantity,maxQuantity,spent}, trees={[treeId]={nodes=[...]}}}`.
  * (ADR 0418 moved this section from the ROOT onto the character: it is now
    `Ironledger_CaptureDB.chars[<realm>.<name>].legacyChallenges`, same shape plus `earnedBy`,
    and the root section is never written; the harness's `legacy_challenges()` reads the
    character's. The per-character contract is pinned in
    `tests/addons/capture/test_legacy_per_character_0418.py`.)
  * `Ironledger_CaptureDB.legacyChallenges` -- ROOT, latest-wins, wholesale overwrite:
    `{ts, categories=[{id,name,parent}], challenges={[achievementId]={category, index,
    name, description, icon, points, completed, month?, day?, year?, wasEarnedByMe,
    criteria=[{text,completed,quantity,required}]}}}`. ADR 0382 D8/D10/D11 split this:
    Ironledger_Capture keeps PROGRESS only (`{ts, challenges={[id]={completed, wasEarnedByMe,
    month?, day?, year?, criteria=[{completed, quantity}]}}}`) and the DEFINITIONS
    (categories with `order`, and each challenge's category, index, name, description,
    flags, icon, points, criteria text/type/required) live in Ironledger_Walk's
    `legacy_challenges` walk, so the challenge specs below boot both addons.
  * The shared trait-node read `ns.readTraitNodes(configId, treeId)`, published on `ns`
    beside `ns.entry`/`ns.guarded` for ADR 0356 to reuse: emits a row
    `{nodeId, entryId, definitionId, spellId, name=?, rank, maxRanks}` per node whose
    `activeRank > 0`; `nil` (never `{}`) when the tree isn't ready, `{}` when ready but
    nothing is spent.

Every `[RED]` fails today because `addons/Ironledger_Capture/Legacy.lua` does not exist (no
`legacy` facet, no `ns.readTraitNodes`, `SCHEMA_VERSION` still 74); every `[GUARD]` passes
today and must stay green once it lands.
"""
from __future__ import annotations


import re

from tests.wow_addon_harness import addon_dir, SCHEMA_VERSION, load_addon, load_client_profile

LUA_DIR = addon_dir()

# the three measured Legacy tree ids (professions/adventure/progression), used throughout
# to fully stage a readable build (`set_legacy_nodes` must be told about all three, or the
# missing one reads as "not ready" and withholds the whole build per D4).
TREE_IDS = (1187, 1188, 1189)


def _stage_empty_build(a, config_id: int = 6714372) -> None:
    """A minimal, fully-readable build: one config, an unspent pool, every tree answering
    zero spent nodes (not nil -- `[]` on all three, never withheld)."""
    a.set_legacy_constants()
    a.set_legacy_config(config_id)
    a.set_legacy_pool(config_id, 16, 16, 0)
    a.set_legacy_staged(config_id, False)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])


def _boot_both():
    """ADR 0382 D8/D10/D11: challenge DEFINITIONS live in Ironledger_Walk's `legacy_challenges`
    walk, PROGRESS stays on Ironledger_Capture's `legacyChallenges`, so a spec that pins both
    boots the pair into one runtime."""
    return load_addon(client="forever", ironledger_walk=True)


def _flat(arr):
    """A Lua 1-keyed array read back as a Python list (an empty table reads back as [])."""
    if isinstance(arr, dict):
        return [arr[k] for k in sorted(arr)]
    return arr


def _walk_challenge_definitions(a) -> dict:
    """Run Ironledger_Walk's `legacy_challenges` walk to done over the staged client answers and
    return `Ironledger_WalkDB.walks.legacy_challenges.data` (shape 2), criteria flattened."""
    a.set_legacy_constants()
    a.g.Ironledger_Walk.startKind("legacy_challenges")
    a.ironledger_walk_drain("legacy_challenges")
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "done"
    walk = a.ironledger_walk_walk("legacy_challenges")
    assert walk is not None and walk["shape"] == 3
    out = {}
    for k, v in (walk.get("data") or {}).items():
        v = dict(v)
        if "criteria" in v:
            v["criteria"] = _flat(v["criteria"])
        out[k] = v
    return out


# ═══ L1-contract ══════════════════════════════════════════════════════════════════


def test_legacy_facet_exists_and_satisfies_capture_ok_on_forever():
    """[RED] The positive mirror of the Era gate: with both required globals present and a
    fully readable account/build/challenge snapshot staged, Forever actually WRITES all
    three Legacy sections, and the facet is reported neither missing nor degraded."""
    a = load_addon(client="forever")
    _stage_empty_build(a)
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Played in the WoW: Forever Beta",
                                 "completed": True, "was_earned_by_me": True, "points": 16,
                                 "criteria": []}])
    a.login()
    a.flush_timers()
    assert a.legacy_build() is not None
    assert a.legacy_points() != []
    assert a.legacy_challenges() is not None
    assert "legacy" not in (a.unavailable() or {})


def test_account_points_reading_pins_the_measured_triple_and_field_names():
    """[RED] D3/D8 AMEND: the account points reading lands as ONE row at the ROOT
    `Ironledger_CaptureDB.legacyPoints`, the measured beta triple (16 earned / 81 out of /
    16 cap), the ids, and the OBSERVING character (D3: "each reading is stored with the
    character and time that observed it")."""
    a = load_addon(client="forever", realm="Whitemane", player_name="Bob")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.login()
    rows = a.legacy_points()
    assert len(rows) == 1
    row = rows[0]
    assert row["earned"] == 16 and row["outOf"] == 81 and row["cap"] == 16
    assert row["currencyId"] == 4225 and row["factionId"] == 2802
    assert row["realm"] == "Whitemane" and row["name"] == "Bob"
    assert set(row) == {"ts", "earned", "outOf", "cap", "currencyId", "factionId", "realm", "name",
                        "hardcore"}
    assert row["hardcore"] is False   # ADR 0465 D1: the pool the reading was taken in


def test_ids_are_read_from_constants_never_hardcoded():
    """[RED] D2: a renumbered id set must be followed, not a hardcoded 1187/4225/2802 --
    the build's own `ids` records exactly what Constants.LegacyConsts named at capture
    time."""
    a = load_addon(client="forever")
    a.set_legacy_constants(
        LEGACY_TREE_PROFESSIONS_ID=9003, LEGACY_TREE_ADVENTURE_ID=9004,
        LEGACY_TREE_PROGRESSION_ID=9005, LEGACY_POINTS_TRAIT_CURRENCY_ID=9002,
        LEGACY_REWARD_TRACK_FACTION_ID=9001,
    )
    a.set_legacy_config(777)
    a.set_legacy_pool(777, 16, 16, 0)
    for tree_id in (9003, 9004, 9005):
        a.set_legacy_nodes(tree_id, [])
    a.login()
    build = a.legacy_build()
    assert build["ids"] == {"professions": 9003, "adventure": 9004, "progression": 9005,
                            "currency": 9002, "faction": 9001}
    assert build["config"] == 777
    assert set(build["trees"]) == {9003, 9004, 9005}


def test_one_config_serves_all_three_trees():
    """[RED] D4: `config` is stored as a single scalar (measured: GetConfigIDByTreeID
    answers the SAME id for all three trees), never a per-tree map."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.login()
    build = a.legacy_build()
    assert build["config"] == 6714372
    assert isinstance(build["config"], int)


def test_pool_is_one_shared_value_read_once_not_per_tree():
    """[RED] D4: the committed pool is read ONCE (`excludeStagedChanges` true) and stored
    as a single `{quantity, maxQuantity, spent}` -- the measured post-spend reading (0/16/16
    -- 6 in Professions + 10 in Adventure)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])
    a.login()
    assert a.legacy_build()["pool"] == {"quantity": 0, "maxQuantity": 16, "spent": 16}


def test_committed_build_nodes_match_the_measured_adventure_tree():
    """[RED] D4 AMEND: the Adventure tree's two measured spent nodes (Talented 5/5, Well
    Rested 5/5) are emitted WITH `name`, in ascending nodeId order; the tree's other
    (unspent) nodes are omitted entirely."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    unspent = [{"node_id": nid, "active_rank": 0, "max_ranks": 1} for nid in range(110302, 110309)]
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371,
         "definition_id": 900001, "spell_id": 12345, "spell_name": "Talented"},
        {"node_id": 110301, "active_rank": 5, "max_ranks": 5, "entry_id": 136855,
         "definition_id": 900002, "spell_id": 12346, "spell_name": "Well Rested"},
        *unspent,
    ])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.login()
    nodes = a.legacy_build()["trees"][1188]["nodes"]
    assert nodes == [
        {"nodeId": 110298, "entryId": 137371, "definitionId": 900001, "spellId": 12345,
         "name": "Talented", "rank": 5, "maxRanks": 5},
        {"nodeId": 110301, "entryId": 136855, "definitionId": 900002, "spellId": 12346,
         "name": "Well Rested", "rank": 5, "maxRanks": 5},
    ]


def test_trait_config_updated_for_the_legacy_config_resnapshots_the_build():
    """[RED] D4: TRAIT_CONFIG_UPDATED(configId) re-snapshots the build when `configId`
    matches the Legacy config -- the measured commit trigger, synchronous, no debounce."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.login()   # unspent baseline
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371,
         "definition_id": 900001, "spell_id": 12345, "spell_name": "Talented"},
        {"node_id": 110301, "active_rank": 5, "max_ranks": 5, "entry_id": 136855,
         "definition_id": 900002, "spell_id": 12346, "spell_name": "Well Rested"},
    ])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    build = a.legacy_build()
    assert build["pool"] == {"quantity": 0, "maxQuantity": 16, "spent": 16}
    assert len(build["trees"][1188]["nodes"]) == 2


def test_trait_config_updated_for_the_class_talent_config_is_ignored():
    """[RED] D4: the measured cross-event hazard -- TRAIT_CONFIG_UPDATED ALSO fires for the
    unrelated class-talent config; a Legacy capture triggered by it must act only for the
    Legacy config id."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.login()
    baseline = a.legacy_build()
    assert baseline is not None   # the baseline capture must actually have succeeded
    a.set_legacy_pool(6714372, 1, 16, 15)
    a.fire("TRAIT_CONFIG_UPDATED", 9962034)   # the measured, unrelated class-talent config id
    assert a.legacy_build() == baseline


def test_staged_changes_mean_no_snapshot_whole_read():
    """[RED] D4/0356 D3: a staged (uncommitted) edit must never be mistaken for the build --
    `ConfigHasStagedChanges` true withholds the WHOLE read, checked fresh on every
    trigger."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.login()
    baseline = a.legacy_build()
    assert baseline is not None   # the baseline capture must actually have succeeded
    a.set_legacy_staged(6714372, True)
    a.set_legacy_pool(6714372, 0, 16, 16,
                      staged={"quantity": 10, "maxQuantity": 16, "spent": 6})
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    assert a.legacy_build() == baseline


def test_account_points_series_appends_only_on_change():
    """[RED] D8: the series is "one row whenever the reading changes", not one row per
    capture event -- a benign re-capture with an unchanged reading appends nothing."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _stage_empty_build(a, 6714372)
    a.login()
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)   # account/pool both unchanged
    assert len(a.legacy_points()) == 1


def test_account_points_series_appends_a_new_row_when_the_reading_changes():
    """[RED] D8: the series is genuinely append-only (history preserved), not
    latest-wins."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.login()
    a.set_legacy_account(earned=17, out_of=82, cap=17)
    a.fire("PLAYER_LOGIN")   # models a relogin after an off-session earn
    rows = [{"earned": r["earned"], "outOf": r["outOf"], "cap": r["cap"]}
            for r in a.legacy_points()]
    assert rows == [{"earned": 16, "outOf": 81, "cap": 16},
                    {"earned": 17, "outOf": 82, "cap": 17}]


def test_challenge_set_pins_the_measured_category_and_challenge_shapes():
    """[RED] D5 AMEND, migrated by ADR 0382 D8/D11: the measured category/challenge set,
    pinned against the measured beta grant (achievement 64283, 16 points). PROGRESS lands at
    the CHARACTER's `legacyChallenges` (completed, month/day/year, wasEarnedByMe,
    criteria; ADR 0418 D1 moved it off the root); the category and challenge DEFINITIONS (name, parent, order; category, index,
    name, description, flags, icon, points, criteria) land in Ironledger_Walk's walk."""
    a = _boot_both()
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1},
                             {"id": 11, "name": "Explorer", "parent": 1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Played in the WoW: Forever Beta",
                                 "description": "...", "icon": 123456, "completed": True,
                                 "year": 26, "month": 10, "day": 8, "was_earned_by_me": True,
                                 "points": 16, "criteria": []}])
    a.login()
    out = a.legacy_challenges()
    assert out["challenges"][64283] == {
        "completed": True, "month": 10, "day": 8, "year": 26, "wasEarnedByMe": True,
        "criteria": [],
    }
    data = _walk_challenge_definitions(a)
    assert data["category:1"] == {"name": "Adventure", "parent": -1, "order": 1}
    assert data["category:11"] == {"name": "Explorer", "parent": 1, "order": 2}
    assert data["challenge:64283"] == {
        "category": 1, "index": 1, "name": "Played in the WoW: Forever Beta",
        "description": "...", "flags": 0, "icon": 123456, "points": 16, "criteria": [],
    }


def test_challenge_criteria_pin_text_completed_quantity_required():
    """[RED] D5, migrated by ADR 0382 D8/D11: the measured zero-point, completed exploration
    challenge. A criterion's progress (completed, quantity) stays on Ironledger_Capture; its
    definition (text, type, required) and the challenge's points move to the walk."""
    a = _boot_both()
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64400, "name": "Explore Durotar", "description": "...",
                                 "icon": 1, "completed": True, "was_earned_by_me": True,
                                 "points": 0,
                                 "criteria": [{"text": "Explore Durotar", "completed": True,
                                              "quantity": 1, "required": 1}]}])
    a.login()
    challenge = a.legacy_challenges()["challenges"][64400]
    assert challenge["criteria"] == [{"completed": True, "quantity": 1, "text": "Explore Durotar"}]
    definition = _walk_challenge_definitions(a)["challenge:64400"]
    assert definition["criteria"] == [{"text": "Explore Durotar", "type": 0, "required": 1}]
    assert definition["points"] == 0


def test_challenges_refresh_on_achievement_earned_and_criteria_update_debounced():
    """[RED] D5: challenge PROGRESS refreshes on CRITERIA_UPDATE, DEBOUNCED -- the write
    settles only after `flush_timers()`, not synchronously on the firing event. (ADR 0382:
    the criterion's text and required are definitions, pinned on the walk below.)"""
    a = _boot_both()
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 70000, "name": "Kill 10 boars", "completed": False,
                                 "was_earned_by_me": False, "points": 1,
                                 "criteria": [{"text": "Kill 10 boars", "completed": False,
                                              "quantity": 4, "required": 10}]}])
    a.login()
    a.flush_timers()
    assert a.legacy_challenges()["challenges"][70000]["completed"] is False
    a.set_legacy_challenges(1, [{"id": 70000, "name": "Kill 10 boars", "completed": True,
                                 "was_earned_by_me": True, "points": 1,
                                 "criteria": [{"text": "Kill 10 boars", "completed": True,
                                              "quantity": 10, "required": 10}]}])
    a.fire("CRITERIA_UPDATE")
    assert a.legacy_challenges()["challenges"][70000]["completed"] is False   # not yet settled
    a.flush_timers()
    assert a.legacy_challenges()["challenges"][70000]["completed"] is True
    assert a.legacy_challenges()["challenges"][70000]["criteria"] == [
        {"completed": True, "quantity": 10, "text": "Kill 10 boars"}]
    assert _walk_challenge_definitions(a)["challenge:70000"]["criteria"] == [
        {"text": "Kill 10 boars", "type": 0, "required": 10}]


def test_schema_version_bumped_past_74_and_toc_lists_the_file():
    """[RED] One file (`Legacy.lua`), toc-listed after `Ironledger_Capture.lua`, sharing the
    private namespace; SCHEMA_VERSION moves past 74."""
    toc = [ln.strip() for ln in (LUA_DIR / "Ironledger_Capture.toc").read_text().splitlines()
           if ln.strip().endswith(".lua")]
    assert "Legacy.lua" in toc
    assert toc.index("Legacy.lua") > toc.index("Ironledger_Capture.lua")
    for name in ("Ironledger_Capture.lua", "Legacy.lua"):
        text = (LUA_DIR / name).read_text()
        assert re.search(r"^local _, ns = \.\.\.", text, re.M), name
    assert SCHEMA_VERSION >= 75
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account()
    a.login()
    assert a.db().get("v") >= 75


# ═══ L2-adversarial ═══════════════════════════════════════════════════════════════

def test_one_of_two_required_globals_present_is_still_insufficient():
    """[RED] D1 is an AND gate, not an OR: Constants.LegacyConsts present but
    C_Traits.GetConfigIDByTreeID absent must still report the facet missing, naming only
    the absent one."""
    a = load_addon(client="forever", absent_api=("C_Traits.GetConfigIDByTreeID",))
    a.set_legacy_constants()
    a.login()
    assert "legacyBuild" not in a.char()
    unavailable = (a.unavailable() or {}).get("legacy", [])
    assert "C_Traits.GetConfigIDByTreeID" in unavailable
    assert "Constants.LegacyConsts" not in unavailable


def test_missing_individual_constant_id_skips_the_whole_capture_without_clobbering():
    """[RED] D2: a partially-loaded Constants.LegacyConsts (one id missing) is treated as
    not-ready -- the whole capture pass is skipped, never clobbering a prior good
    snapshot."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _stage_empty_build(a, 6714372)
    a.login()
    before_build, before_points = a.legacy_build(), a.legacy_points()
    assert before_build is not None and before_points   # the baseline capture must have succeeded
    a.set_legacy_constants(LEGACY_POINTS_TRAIT_CURRENCY_ID=None)
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    assert a.legacy_build() == before_build
    assert a.legacy_points() == before_points


def test_account_points_row_skipped_when_a_figure_is_secret_or_errors():
    """[RED] D3: a half-readable account snapshot writes no row at all (all-or-nothing)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _stage_empty_build(a, 6714372)
    a.login()
    a.set_legacy_account(earned="secret", out_of=81, cap=16)
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    assert len(a.legacy_points()) == 1
    assert "__secret__" not in a.saved_variables_text()


def test_account_points_zero_earned_is_a_real_zero_not_skipped():
    """[RED] A loud, valid zero (earned=0) must not be conflated with "unreadable"."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=0, out_of=0, cap=16)
    a.login()
    rows = a.legacy_points()
    assert len(rows) == 1
    assert rows[0]["earned"] == 0 and rows[0]["outOf"] == 0 and rows[0]["cap"] == 16


def test_nodes_emitted_only_when_active_rank_positive():
    """[RED] D4: a node is emitted iff activeRank > 0."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 15, 16, 1)
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371,
         "definition_id": 900001, "spell_id": 201, "spell_name": "Talented"},
        {"node_id": 110299, "active_rank": 0, "max_ranks": 3},
    ])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.login()
    assert a.legacy_build()["trees"][1188]["nodes"] == [
        {"nodeId": 110298, "entryId": 137371, "definitionId": 900001, "spellId": 201,
         "name": "Talented", "rank": 5, "maxRanks": 5},
    ]


def test_build_skipped_when_any_tree_config_is_nil():
    """[RED] D4: a nil config on ANY ONE tree withholds the WHOLE build -- never a partial
    build with only two trees. The account points reading (independent of the build) is
    ALSO staged and asserted present, so the test cannot pass merely because nothing in
    the facet is wired at all -- it proves the build specifically was withheld."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_config(6714372, trees={1189: None})
    a.set_legacy_pool(6714372, 16, 16, 0)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])
    a.login()
    assert len(a.legacy_points()) == 1   # the facet IS live; only the build is withheld
    assert "legacyBuild" not in a.char()


def test_build_skipped_when_a_tree_has_no_nodes():
    """[RED] D4: a tree that answers ZERO node ids at all (not merely zero spent) withholds
    the whole build. The account points reading is ALSO staged and asserted present, so the
    test proves the build specifically was withheld, not that nothing is wired at all."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_nodes(1187, None)   # GetTreeNodes answers nil outright
    a.set_legacy_nodes(1188, [])
    a.set_legacy_nodes(1189, [])
    a.login()
    assert len(a.legacy_points()) == 1
    assert "legacyBuild" not in a.char()


def test_build_skipped_while_staged_changes_are_pending():
    """[RED] 0356 D3's readiness rule, reused by D4: an edit in progress must never leak
    into the stored build. The account points reading is ALSO staged and asserted present,
    so the test proves the build specifically was withheld, not that nothing is wired."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])
    a.set_legacy_staged(6714372, True)
    a.login()
    assert len(a.legacy_points()) == 1
    assert "legacyBuild" not in a.char()


def test_build_skipped_when_a_pool_figure_reads_secret():
    """[GUARD] ADR 0332: a secret value is never stored. A pool figure that reads secret makes
    the pool unreadable, so the whole build is withheld like any other malformed pool; the
    points reading (staged separately) still lands, proving only the build was withheld.
    (The harness sentinel is a table, so a bare type check also rejects it; on the client a
    secret number reports type "number", which is why the read uses ns.cleanNumber.)"""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.lua.execute("MOCK.legacyPool[6714372].committed.quantity = MOCK.SECRET_VALUE")
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])
    a.login()
    assert len(a.legacy_points()) == 1
    assert "legacyBuild" not in a.char()


def test_trees_disagreeing_on_config_id_skips_the_whole_build():
    """[RED] Adversarial: the measured invariant (one config for all three trees)
    violated -- disagreement means inconsistent, skip (never pick one arbitrarily). The
    account points reading is ALSO staged and asserted present, so the test proves the
    build specifically was withheld, not that nothing is wired."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_config(111, trees={1187: 111, 1188: 222, 1189: 111})
    a.set_legacy_pool(111, 16, 16, 0)
    a.set_legacy_pool(222, 16, 16, 0)
    for tree_id in TREE_IDS:
        a.set_legacy_nodes(tree_id, [])
    a.login()
    assert len(a.legacy_points()) == 1
    assert "legacyBuild" not in a.char()


def test_a_malformed_single_node_is_dropped_not_fatal_to_the_build():
    """[RED] A single node whose GetNodeInfo raises is a FIELD-LEVEL fault -- dropped, not
    fatal: the build is still written with the surviving node."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 6, 16, 10)
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371,
         "definition_id": 900001, "spell_id": 12345, "spell_name": "Talented"},
        {"node_id": 110301, "active_rank": 5, "max_ranks": 5, "error": True},
    ])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.login()
    build = a.legacy_build()
    assert build is not None
    assert build["trees"][1188]["nodes"] == [
        {"nodeId": 110298, "entryId": 137371, "definitionId": 900001, "spellId": 12345,
         "name": "Talented", "rank": 5, "maxRanks": 5},
    ]


def test_per_tree_spend_is_never_stored_as_a_second_figure():
    """[RED] D4: no per-tree spend figure is ever stored beside the nodes -- only
    `pool.spent` exists; per-tree spend is DERIVED (query-layer), never duplicated here."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_nodes(1187, [
        {"node_id": 110291, "active_rank": 5, "max_ranks": 5, "entry_id": 1, "spell_id": 1},
        {"node_id": 110293, "active_rank": 1, "max_ranks": 2, "entry_id": 2, "spell_id": 2},
    ])
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 3, "spell_id": 3},
        {"node_id": 110301, "active_rank": 5, "max_ranks": 5, "entry_id": 4, "spell_id": 4},
    ])
    a.set_legacy_nodes(1189, [])
    a.login()
    build = a.legacy_build()
    assert "spent" not in build["trees"][1187]
    assert "spent" not in build["trees"][1188]
    assert build["pool"]["spent"] == 16


def test_committed_respec_refund_rewrites_the_whole_pool_and_empties_every_tree():
    """[RED] The measured whole-account respec shape (no per-rank refund exists): a single
    TRAIT_CONFIG_UPDATED carries the fully-refunded pool and every tree's nodes gone."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 1, "spell_id": 1}])
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 3, "spell_id": 3}])
    a.set_legacy_nodes(1189, [])
    a.login()
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 0, "max_ranks": 5,
                              "entry_id": 1, "spell_id": 1}])
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 0, "max_ranks": 5,
                              "entry_id": 3, "spell_id": 3}])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    build = a.legacy_build()
    assert build["pool"] == {"quantity": 16, "maxQuantity": 16, "spent": 0}
    assert build["trees"][1187]["nodes"] == []
    assert build["trees"][1188]["nodes"] == []
    assert build["trees"][1189]["nodes"] == []


def test_zero_point_challenge_is_a_real_zero_not_omitted():
    """[RED] A genuine zero-point challenge (measured: all 46 zone-exploration
    challenges) must not be coerced away -- the `points` key is present with value 0.
    (ADR 0382 D8/D11: points are a definition, recorded by the walk.)"""
    a = _boot_both()
    a.set_legacy_categories([{"id": 1, "name": "Explorer", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64401, "name": "Explore Westfall", "completed": False,
                                 "was_earned_by_me": False, "points": 0, "criteria": []}])
    a.login()
    definition = _walk_challenge_definitions(a)["challenge:64401"]
    assert "points" in definition
    assert definition["points"] == 0


def test_points_omitted_when_trait_currency_accessor_fails_for_one_achievement():
    """[RED] D5: points come ONLY from GetTraitCurrencyForAchievement -- a per-achievement
    failure OMITS the key (never fabricated), and never cascades to a healthy sibling.
    (ADR 0382 D8/D11: points are a definition, recorded by the walk.)"""
    a = _boot_both()
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [
        {"id": 64402, "name": "Broken", "completed": False, "was_earned_by_me": False,
         "points": "error", "criteria": []},
        {"id": 64403, "name": "Healthy", "completed": False, "was_earned_by_me": False,
         "points": 1, "criteria": []},
    ])
    a.login()
    data = _walk_challenge_definitions(a)
    assert "points" not in data["challenge:64402"]
    assert data["challenge:64402"]["name"] == "Broken"
    assert data["challenge:64403"]["points"] == 1


def test_empty_category_list_writes_nothing_treated_as_not_loaded():
    """[RED] D5: GetCategoryList() empty/nil is treated as "not loaded yet" -- writes
    nothing (prior kept), the project's standing "empty list = not loaded" convention. The
    account points reading is ALSO staged and asserted present, so the test proves the
    challenges section specifically was withheld, not that nothing is wired at all."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_categories([])
    a.login()
    assert len(a.legacy_points()) == 1
    assert a.db().get("legacyChallenges") is None
    assert "legacyChallenges" not in a.char()   # ADR 0418: and not on the character either


def test_category_with_zero_achievements_is_still_recorded():
    """[RED] A present category with zero achievements must not be conflated with the
    whole list never loading -- ALL categories are recorded, including 0-challenge
    ones. (ADR 0382 D8/D11: categories are definitions, recorded by the walk.)"""
    a = _boot_both()
    a.set_legacy_categories([{"id": 20, "name": "Ranks", "parent": -1}])
    a.set_legacy_challenges(20, [])
    a.login()
    data = _walk_challenge_definitions(a)
    assert data["category:20"] == {"name": "Ranks", "parent": -1, "order": 1}
    assert not any(k.startswith("challenge:") and v.get("category") == 20
                   for k, v in data.items())


def test_unreadable_achievement_index_is_skipped_mid_walk():
    """[RED] GetAchievementInfo answering nil for one index mid-walk is skipped, not
    fatal -- the surrounding indices still land."""
    a = load_addon(client="forever")
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [
        {"id": 64404, "name": "One", "completed": False, "was_earned_by_me": False,
         "points": 1, "criteria": []},
        {"id": 64405, "name": "Two", "completed": False, "was_earned_by_me": False,
         "points": 1, "criteria": [], "unreadable": True},
        {"id": 64406, "name": "Three", "completed": False, "was_earned_by_me": False,
         "points": 1, "criteria": []},
    ])
    a.login()
    challenges = a.legacy_challenges()["challenges"]
    assert set(challenges) & {64404, 64405, 64406} == {64404, 64406}


def test_criteria_read_error_yields_empty_list_not_abort():
    """[RED] A criteria-read error yields `criteria = []`, never aborts the achievement's
    other fields and never affects a sibling -- on BOTH halves after ADR 0382: the
    progress row on Ironledger_Capture and the definition on the walk."""
    a = _boot_both()
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [
        {"id": 64407, "name": "Broken criteria", "completed": False,
         "was_earned_by_me": False, "points": 1, "criteria": "error"},
        {"id": 64408, "name": "Healthy", "completed": False, "was_earned_by_me": False,
         "points": 1,
         "criteria": [{"text": "x", "completed": False, "quantity": 0, "required": 1}]},
    ])
    a.login()
    out = a.legacy_challenges()["challenges"]
    assert out[64407]["criteria"] == []
    assert out[64407]["completed"] is False
    assert out[64408]["criteria"] == [{"completed": False, "quantity": 0, "text": "x"}]
    data = _walk_challenge_definitions(a)
    assert data["challenge:64407"]["criteria"] == []
    assert data["challenge:64407"]["name"] == "Broken criteria"
    assert data["challenge:64408"]["criteria"] == [{"text": "x", "type": 0, "required": 1}]


def test_zero_criteria_achievement_records_an_empty_list_not_an_absent_key():
    """[RED] A genuinely criteria-less achievement still carries the `criteria` key,
    present and empty -- never absent."""
    a = load_addon(client="forever")
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64409, "name": "No criteria", "completed": False,
                                 "was_earned_by_me": False, "points": 1, "criteria": []}])
    a.login()
    challenge = a.legacy_challenges()["challenges"][64409]
    assert "criteria" in challenge
    assert challenge["criteria"] == []


def test_duplicate_achievement_id_across_two_categories_collapses_to_one_latest_row():
    """[RED] D8: a duplicate achievement id across categories keeps ONE row -- the LATER
    category in GetCategoryList walk order wins. After ADR 0382 that holds for the progress
    row on Ironledger_Capture and for the walk's one `challenge:<id>` definition."""
    a = _boot_both()
    a.set_legacy_categories([{"id": 10, "name": "Classes", "parent": -1},
                             {"id": 11, "name": "Tradeskills", "parent": -1}])
    a.set_legacy_challenges(10, [{"id": 7000, "name": "Old", "completed": False,
                                  "was_earned_by_me": False, "points": 1, "criteria": []}])
    a.set_legacy_challenges(11, [{"id": 7000, "name": "New", "completed": False,
                                  "was_earned_by_me": False, "points": 1, "criteria": []}])
    a.login()
    out = a.legacy_challenges()
    assert len(out["challenges"]) == 1
    assert 7000 in out["challenges"]
    data = _walk_challenge_definitions(a)
    assert [k for k in data if k.startswith("challenge:")] == ["challenge:7000"]
    assert data["challenge:7000"]["category"] == 11
    assert data["challenge:7000"]["name"] == "New"


def test_do_not_display_category_is_captured_not_filtered_by_the_addon():
    """[RED] D9's hide rule is a DASHBOARD/query-layer concern -- the addons capture
    EVERYTHING GetCategoryList returns, including "Do Not Display": its definitions in the
    walk (ADR 0382) and its challenge's progress on Ironledger_Capture."""
    a = _boot_both()
    a.set_legacy_categories([{"id": 99, "name": "Do Not Display", "parent": -1}])
    a.set_legacy_challenges(99, [{"id": 64410, "name": "Hidden", "completed": False,
                                  "was_earned_by_me": False, "points": 1, "criteria": []}])
    a.login()
    assert 64410 in a.legacy_challenges()["challenges"]
    data = _walk_challenge_definitions(a)
    assert data["category:99"] == {"name": "Do Not Display", "parent": -1, "order": 1}
    assert data["challenge:64410"]["category"] == 99


def test_achievement_earned_event_resnapshots_challenges_only_not_the_build():
    """[RED] ACHIEVEMENT_EARNED is wired to its own challenge sub-capture, never a shared
    do-everything handler that would waste a full trait-tree walk on every achievement
    tick."""
    a = load_addon(client="forever")
    _stage_empty_build(a, 6714372)
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Beta grant", "completed": False,
                                 "was_earned_by_me": False, "points": 16, "criteria": []}])
    a.login()
    build_before = a.legacy_build()
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Beta grant", "completed": True,
                                 "was_earned_by_me": True, "points": 16, "criteria": []}])
    a.fire("ACHIEVEMENT_EARNED")
    a.flush_timers()
    assert a.legacy_build() == build_before
    assert a.legacy_challenges()["challenges"][64283]["completed"] is True


def test_forever_profile_declares_every_new_accessor_and_one_missing_is_reported_without_bricking():
    """[RED] The forever.json fixture declares every new Legacy accessor; dropping one of
    the two gating accessors degrades gracefully (ADR 0331's whole point) -- the facet is
    reported missing, but the rest of the login cascade is unaffected."""
    profile = load_client_profile("forever")
    for name in ("Constants.LegacyConsts", "C_Traits", "C_MajorFactions"):
        assert name in profile["api"]
    a = load_addon(client="forever", absent_api=("Constants.LegacyConsts",))
    a.login()
    a.flush_timers()
    assert "legacyBuild" not in a.char()
    assert a.char().get("class") is not None
    assert "Constants.LegacyConsts" in (a.unavailable() or {}).get("legacy", [])


# ═══ L3-stateful ══════════════════════════════════════════════════════════════════

def test_build_readable_at_player_login_before_window_ever_opens():
    """[RED] The character build is captured synchronously at PLAYER_LOGIN even though the
    Legacy window (Blizzard_LegacySystem) has never loaded this session -- measured:
    `never_opened_character`."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(11985454)
    a.set_legacy_staged(11985454, False)
    a.set_legacy_pool(11985454, 16, 16, 0)
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371,
         "definition_id": 900001, "spell_id": 12345, "spell_name": "Talented"},
        {"node_id": 110301, "active_rank": 5, "max_ranks": 5, "entry_id": 136855,
         "definition_id": 900002, "spell_id": 12346, "spell_name": "Well Rested"},
    ])
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1189, [])
    a.login()   # PLAYER_LOGIN only -- no window-open call exists in the harness
    build = a.legacy_build()
    assert build["config"] == 11985454
    assert build["pool"] == {"quantity": 16, "maxQuantity": 16, "spent": 0}
    assert build["trees"][1188]["nodes"] == [
        {"nodeId": 110298, "entryId": 137371, "definitionId": 900001, "spellId": 12345,
         "name": "Talented", "rank": 5, "maxRanks": 5},
        {"nodeId": 110301, "entryId": 136855, "definitionId": 900002, "spellId": 12346,
         "name": "Well Rested", "rank": 5, "maxRanks": 5},
    ]
    assert build["trees"][1187]["nodes"] == []
    assert build["trees"][1189]["nodes"] == []


def test_committed_reset_sequence_reacts_only_to_the_final_event_in_one_write():
    """[RED] The measured full-respec event burst (CRITERIA_UPDATE, PLAYER_MONEY, 4x
    TRAIT_TREE_CURRENCY_INFO_UPDATED, then exactly one TRAIT_CONFIG_UPDATED) produces
    exactly one updated snapshot, driven by the one filtered trigger -- immune to the
    surrounding, unsubscribed burst."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_nodes(1187, [
        {"node_id": 110291, "active_rank": 5, "max_ranks": 5, "entry_id": 200001,
         "spell_id": 400001},
        {"node_id": 110293, "active_rank": 1, "max_ranks": 2, "entry_id": 200002,
         "spell_id": 400002},
    ])
    a.set_legacy_nodes(1188, [
        {"node_id": 110298, "active_rank": 5, "max_ranks": 5, "entry_id": 137371,
         "definition_id": 900001, "spell_id": 12345, "spell_name": "Talented"},
        {"node_id": 110301, "active_rank": 5, "max_ranks": 5, "entry_id": 136855,
         "definition_id": 900002, "spell_id": 12346, "spell_name": "Well Rested"},
    ])
    a.set_legacy_nodes(1189, [])
    a.login()
    a.fire("CRITERIA_UPDATE")
    a.fire("PLAYER_MONEY")
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1188, [])
    a.fire("TRAIT_TREE_CURRENCY_INFO_UPDATED", 1118)
    a.fire("TRAIT_TREE_CURRENCY_INFO_UPDATED", 1187)
    a.fire("TRAIT_TREE_CURRENCY_INFO_UPDATED", 1188)
    a.fire("TRAIT_TREE_CURRENCY_INFO_UPDATED", 1189)
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    build = a.legacy_build()
    assert build["config"] == 6714372
    assert build["pool"] == {"quantity": 16, "maxQuantity": 16, "spent": 0}
    assert build["trees"][1187]["nodes"] == []
    assert build["trees"][1188]["nodes"] == []
    assert build["trees"][1189]["nodes"] == []


def test_a_committed_reset_never_calls_the_mutating_c_traits_entry_points():
    """[RED] Measured gotcha: a genuine respec reaches the client as a bare committed
    config change -- none of PurchaseRank/ResetTree/RollbackConfig/CommitConfig actually
    ran. The capture is read-only and must never call any of the four mutators itself."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_config(6714372)
    a.set_legacy_pool(6714372, 0, 16, 16)
    a.set_legacy_nodes(1187, [{"node_id": 110291, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 1, "spell_id": 1}])
    a.set_legacy_nodes(1188, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 3, "spell_id": 3}])
    a.set_legacy_nodes(1189, [])
    a.login()
    a.set_legacy_pool(6714372, 16, 16, 0)
    a.set_legacy_nodes(1187, [])
    a.set_legacy_nodes(1188, [])
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    assert a.legacy_mutator_calls() == {"CommitConfig": 0, "PurchaseRank": 0,
                                        "RefundRank": 0, "ResetTree": 0, "RollbackConfig": 0}
    assert a.legacy_build()["pool"] == {"quantity": 16, "maxQuantity": 16, "spent": 0}


def test_account_points_series_is_shared_across_a_second_character_of_the_same_account():
    """[RED] AMEND: the points series is an ACCOUNT fact living at the ROOT, outside any
    one character's record; a second character of the same account reading an UNCHANGED
    value extends nothing, and each character's own `legacyBuild` stays independent."""
    a = load_addon(client="forever", realm="Whitemane", player_name="Bob")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _stage_empty_build(a, 6714372)
    a.login()

    b = load_addon(client="forever", realm="Whitemane", player_name="Bob",
                   saved_vars={"Ironledger_CaptureDB": a.db()})
    b.add_unit("player", "Player-Alice", "Alice", "ROGUE", 11)
    b.set_legacy_constants()
    b.set_legacy_account(earned=16, out_of=81, cap=16)   # same account reading
    b.set_legacy_config(9962037)
    b.set_legacy_pool(9962037, 16, 16, 0)
    for tree_id in TREE_IDS:
        b.set_legacy_nodes(tree_id, [])
    b.login()

    assert len(b.legacy_points()) == 1   # unchanged reading, not duplicated for Alice's login
    assert b.legacy_build("Whitemane", "Alice")["config"] == 9962037
    assert b.legacy_build("Whitemane", "Bob")["config"] == 6714372   # Bob's prior build, untouched


def test_reload_preserves_the_series_and_build_with_no_duplicate_write_on_relogin():
    """[RED] A /reload + relogin with an unchanged reading must not duplicate the points
    row or double-register the trigger (mirrors QuestLedger's proven reload regression)."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _stage_empty_build(a, 6714372)
    a.login()
    a.reload()
    assert a.is_registered("TRAIT_CONFIG_UPDATED") is True
    a.login()   # same reading
    assert len(a.legacy_points()) == 1
    assert a.legacy_build()["config"] == 6714372
    assert a.legacy_build()["pool"] == {"quantity": 16, "maxQuantity": 16, "spent": 0}


def test_achievement_earned_and_criteria_update_share_one_timer_not_one_each():
    """[RED] ACHIEVEMENT_EARNED and CRITERIA_UPDATE are two different trigger events that
    must collapse onto the SAME shared debounce -- never one timer per event name."""
    a = load_addon(client="forever")
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Beta grant", "completed": False,
                                 "was_earned_by_me": False, "points": 16, "criteria": []}])
    a.login()
    a.flush_timers()
    a.fire("ACHIEVEMENT_EARNED")
    a.fire("CRITERIA_UPDATE")
    assert len(a.pending_timer_delays()) == 1


def test_earn_event_is_not_yet_subscribed_a_mid_session_renown_change_waits_for_the_next_subscribed_trigger():
    """[RED] Q1: the obviously-named MAJOR_FACTION_RENOWN_LEVEL_CHANGED is DELIBERATELY
    not wired -- a renown change sits uncaptured until the NEXT event this ADR DOES
    subscribe to."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    _stage_empty_build(a, 6714372)
    a.login()
    a.set_legacy_account(earned=17, out_of=82, cap=17)
    a.fire("MAJOR_FACTION_RENOWN_LEVEL_CHANGED", 2802, 17)
    assert len(a.legacy_points()) == 1
    a.fire("TRAIT_CONFIG_UPDATED", 6714372)
    assert len(a.legacy_points()) == 2
    assert a.legacy_points()[1]["earned"] == 17


# ═══ NEW (orchestrator) ═══════════════════════════════════════════════════════════

def test_received_achievement_list_arms_the_challenge_walk():
    """[RED] RECEIVED_ACHIEVEMENT_LIST arms the SAME shared challenge debounce as
    ACHIEVEMENT_EARNED/CRITERIA_UPDATE -- the measured post-login event (fired 1.8s after
    login)."""
    a = load_addon(client="forever")
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Beta grant", "completed": False,
                                 "was_earned_by_me": False, "points": 16, "criteria": []}])
    a.login()
    a.flush_timers()
    assert a.legacy_challenges()["challenges"][64283]["completed"] is False
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Beta grant", "completed": True,
                                 "was_earned_by_me": True, "points": 16, "criteria": []}])
    a.fire("RECEIVED_ACHIEVEMENT_LIST")
    assert len(a.pending_timer_delays()) == 1
    a.flush_timers()
    assert a.legacy_challenges()["challenges"][64283]["completed"] is True


def test_settled_challenge_walk_also_reads_points():
    """[RED] The settled walk ALSO reads points (D5/D8): a changed account triple at walk
    time appends one points row, even though CRITERIA_UPDATE is not a build trigger on its
    own."""
    a = load_addon(client="forever")
    a.set_legacy_constants()
    a.set_legacy_account(earned=16, out_of=81, cap=16)
    a.set_legacy_categories([{"id": 1, "name": "Adventure", "parent": -1}])
    a.set_legacy_challenges(1, [{"id": 64283, "name": "Beta grant", "completed": False,
                                 "was_earned_by_me": False, "points": 16, "criteria": []}])
    a.login()
    a.flush_timers()
    assert len(a.legacy_points()) == 1
    a.set_legacy_account(earned=17, out_of=82, cap=17)
    a.fire("CRITERIA_UPDATE")
    a.flush_timers()
    assert len(a.legacy_points()) == 2
    assert a.legacy_points()[1]["earned"] == 17


# ═══ Shared helper (ns.readTraitNodes, ADR 0375 D4 / ADR 0356 reuse) ═════════════════

def test_read_trait_nodes_is_published_on_ns_and_returns_nil_for_an_empty_tree_and_empty_table_for_unspent():
    """[RED] `ns.readTraitNodes(configId, treeId)` is published on `ns` for 0356 to reuse:
    `nil` (never `{}`) for a tree that answers no nodes at all, `{}` for a tree with nodes
    but none spent, and spent-node rows carrying `name` through `spellName`."""
    a = load_addon(client="forever")
    a.set_legacy_nodes(5001, None)
    assert a.read_trait_nodes(999999, 5001) is None

    a.set_legacy_nodes(5002, [{"node_id": 1, "active_rank": 0, "max_ranks": 3}])
    assert a.read_trait_nodes(999999, 5002) == []

    a.set_legacy_nodes(5003, [{"node_id": 110298, "active_rank": 5, "max_ranks": 5,
                              "entry_id": 137371, "definition_id": 900001,
                              "spell_id": 12345, "spell_name": "Talented"}])
    assert a.read_trait_nodes(999999, 5003) == [
        {"nodeId": 110298, "entryId": 137371, "definitionId": 900001, "spellId": 12345,
         "name": "Talented", "rank": 5, "maxRanks": 5},
    ]
