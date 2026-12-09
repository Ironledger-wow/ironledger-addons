"""Host-side specs for the Ironledger_Capture ``["crafts"]`` capture (ADRs 0121/0268/0110).

RED PHASE (ADR 0089/0139): ADR 0268 replaces the ADR 0121 craft-event handler wholesale.
The addon still fires ``onCraftSpellcastSucceeded(unit)`` off the STALE selected-recipe
reads these specs' predecessors pinned; ADR 0268 rewrites it to
``onCraftSpellcastSucceeded(unit, castGUID, spellID)``, which emits the RAW ``spellID``
plus the LIVE profession — no frame-selection read, no product/reagent resolution. This
file is REWRITTEN wholesale (per the ratified red plan) to test the new binding shape;
the old assertions (selected-recipe reads, product/reagent resolution, partial-reagent
capture) tested behaviour ADR 0268 deliberately removes.

## The defect this fixes (ADR 0268 Context)

``GetTradeSkillLine()``/``GetCraftDisplaySkillLine()`` keep answering after their frame
closes — the former returns the literal string ``"UNKNOWN"``, and the OLD code's
selection-index read (``GetTradeSkillSelectionIndex()``) still answers a stale value. So
the OLD handler wrote a phantom craft row for whatever recipe was last highlighted, on
EVERY subsequent spell cast — a heal, a bandage, a buff. ~75% of the historical craft
ledger was fabricated this way.

## D1 — the new binding shape

  * Trigger stays ``UNIT_SPELLCAST_SUCCEEDED``, still player-gated (``unit == "player"``).
  * Profession: the cast spell's own ``parentProfessionName``
    (``C_TradeSkillUI.GetProfessionInfoByRecipeID``, ADR 0349); a cast no profession
    answers for writes nothing.
  * ``spellID`` falsy (nil) → no row. The addon performs **zero validation** that
    ``spellID`` is an actual craft spell — that resolution is ingest's job against the
    seeded ``craft_spell`` map. A genuine non-craft spell cast while a real profession
    frame is open therefore STILL writes a row (Option E's accepted residual) — this file
    pins that explicitly so nobody "helpfully" adds an addon-side spell allowlist later.
  * Entry shape: **exactly** ``{ts = time(), spellId = spellID, profession}`` — no
    ``productId``/``productQty``/``reagents``. There is **no** frame-open state machine
    (ADR Option B rejected) — a craft records even with nothing selected in the frame.
  * FIFO ring at ``CRAFT_BUFFER_CAP`` (1000, unchanged), append-only, never coalesced —
    two casts of the identical spellId in the same second are two distinct entries
    (contrast with the loot ledger's within-second coalescing).

## v50 migration

A new ``PLAYER_LOGIN`` prune keeps only ``["crafts"]`` entries that carry BOTH a
``spellId`` key AND a non-nil, non-``"UNKNOWN"`` profession — an old-shape entry (no
``spellId``) is pruned regardless of profession, since ingest's new raise-on-
unresolvable-spell-id path would abort the whole run on it otherwise. Idempotent across
repeated logins. ``SCHEMA_VERSION`` 49 -> 50.

FLAG (transparent coverage note, not a red-phase bug): the plan tags
``test_v50_prune_preserves_well_formed_new_shape_entry`` [RED], but since NO crafts prune
exists at all yet, a well-formed entry trivially survives an untouched login today too —
this test is a genuine positive control (paired with the removal tests) but does not
itself fail against the current addon. Flagged for the orchestrator; not something this
writer can or should force red.

## Production bug fix: the prune must be ACCOUNT-WIDE, not per-current-character

A v50 prune has since shipped, but it cleaned ONLY the character logging in
(``Ironledger_CaptureDB["chars"][GetRealmName() .. "." .. UnitName("player")]``) — a
symptom-shaped copy of the ``recipes`` self-heal's per-character scope. But
``Ironledger_CaptureDB`` is ACCOUNT-WIDE and the host-side ingest reads EVERY character in
the file, so logging in on one character left legacy pre-v50 entries across every OTHER
character untouched (found in production: Balltickler / Fóóttickler / Germtheory, 1000
legacy entries each), and a single poisoned entry aborted the whole craft ingest. The
block below (``test_v50_prune_removes_legacy_entry_on_other_character`` onward) pins the
fix: the prune must walk EVERY character in ``Ironledger_CaptureDB["chars"]``, applying the
same keep-rule to each, compacting each character's array in place — order-preserving,
dense, idempotent (ADR 0268 Purge section).
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

CRAFT_BUFFER_CAP = 1000                     # ADR 0121 gotcha 6 "≈1000" → formalised value
PLAYER_GUID = "Player-4620-0000A"           # matches load_addon's default player GUID



# ── registration + schema version ────────────────────────────────────────────
def test_unit_spellcast_succeeded_registered():
    """The event stays registered under the new signature/body (D1 rewrite must not drop
    the subscription)."""
    a = load_addon()
    assert a.is_registered("UNIT_SPELLCAST_SUCCEEDED") is True


def test_schema_version_is_stamped_into_savedvariables():
    """Pins that the addon stamps its SCHEMA_VERSION into the emitted DB.

    DERIVED from the addon source, not a hand-typed literal. This replaced an
    exact pin named `test_schema_version_bumps_to_50` (ADR 0268), which ADR 0269's
    bump to 51 made permanently false — the exact rot `test_addon_actionbars.py`
    and `test_addon_bid_placed_ts.py` already documented when they abandoned their
    own literals ("the literal-pin variant this replaced asserted 49"). The single
    live exact-value ratchet lives in the spec file of whichever ADR last bumped it
    (currently `test_addon_recipes_spell_id.py`, v51)."""
    a = load_addon()
    a.login()
    assert a.db()["v"] == SCHEMA_VERSION


# ── D1 coverage item 1: the new entry shape, exactly 3 keys ─────────────────
def test_craft_entry_shape_is_ts_spellid_profession_only():
    """The binding entry shape: {ts, spellId, profession} — nothing else. A craft records
    even with NOTHING selected in the frame (selection=None), proving Option B's
    frame-selection state machine is genuinely gone, not just unused."""
    a = load_addon()
    a.stage_recipe_profession(3871, "Tailoring")
    a.set_time(500)
    a.craft(spell_id=3871)
    assert a.crafts() == [{"ts": 500, "spellId": 3871, "profession": "Tailoring"}]


# ── D1 coverage item 3: neither frame ever opened ────────────────────────────
def test_no_profession_frame_ever_opened_emits_nothing():
    """No profession answers for the cast spell → nothing."""
    a = load_addon()
    a.set_time(1000)
    a.craft(spell_id=12345)
    assert a.crafts() == []


# ── D1 coverage item 5: unit gate survives the rewrite ───────────────────────
def test_non_player_unit_cast_is_skipped_but_player_cast_records():
    """A UNIT_SPELLCAST_SUCCEEDED whose unit is not the player (a groupmate's cast) is
    skipped even with a real profession frame open; the player's own cast right after
    records exactly one entry."""
    a = load_addon()
    a.stage_recipe_profession(17560, "Alchemy")
    a.set_time(1000)
    a.craft(spell_id=17560, unit="party1")
    a.set_time(1002)
    a.craft(spell_id=17560)
    assert a.crafts() == [{"ts": 1002, "spellId": 17560, "profession": "Alchemy"}]


# ── D1 coverage item 6: nil spellID ───────────────────────────────────────────
def test_nil_spell_id_with_valid_profession_emits_nothing():
    """A falsy (nil) spellID with a genuinely open, valid profession frame must not write
    a row — the payload's own identity is now load-bearing, not discarded."""
    a = load_addon()
    a.stage_recipe_profession(2540, "Cooking")
    a.set_time(1000)
    a.craft(spell_id=None)
    assert a.crafts() == []


# ── D1 coverage item 7: append-only, never coalesced ─────────────────────────
def test_repeated_casts_same_second_are_not_coalesced():
    """Two casts of the SAME spellId in the same second append TWO entries — contrast
    with the loot ledger's within-second coalescing; the craft ledger never merges."""
    a = load_addon()
    a.stage_recipe_profession(17560, "Alchemy")
    a.set_time(1000)
    a.craft(spell_id=17560)
    a.craft(spell_id=17560)
    assert len(a.crafts()) == 2
    assert [e["spellId"] for e in a.crafts()] == [17560, 17560]


# ── D1 coverage item 8 [GUARD]: ring cap unchanged ───────────────────────────
def test_crafts_buffer_capped_fifo():
    """[GUARD] CRAFT_BUFFER_CAP (1000) FIFO eviction is unchanged by the D1 shape
    rewrite — oldest evicted first, regardless of the new entry's smaller field count."""
    a = load_addon()
    a.stage_recipe_profession(3871, "Alchemy")
    overflow = 5
    for i in range(CRAFT_BUFFER_CAP + overflow):
        a.set_time(10000 + i)
        a.craft(spell_id=3871)
    entries = a.crafts()
    assert len(entries) == CRAFT_BUFFER_CAP
    assert entries[0]["ts"] == 10000 + overflow
    assert entries[-1]["ts"] == 10000 + CRAFT_BUFFER_CAP + overflow - 1


# ── v50 migration: PLAYER_LOGIN prunes poisoned ["crafts"] entries ───────────
def test_v50_prune_removes_old_shape_entry_with_real_profession():
    """Coverage item 27: a legacy (pre-0268) entry with the OLD shape (no ``spellId``) is
    removed even though it carries a real profession — an old-shape entry has no
    ``spellId`` at all, so ingest's new raise-on-unresolvable-spell-id path would abort the
    whole run on it if left in place."""
    a = load_addon()
    a.seed_crafts([{"ts": 1000, "profession": "Cooking", "productId": 4457,
                    "productQty": 1, "reagents": [{"id": 4655, "qty": 3}]}])
    a.login()
    assert a.crafts() == []


def test_v50_prune_removes_unknown_profession_entry():
    """Coverage item 28: an entry with ``profession == "UNKNOWN"`` is removed even under
    the NEW shape (carries a ``spellId``)."""
    a = load_addon()
    a.seed_crafts([{"ts": 1001, "spellId": 3871, "profession": "UNKNOWN"}])
    a.login()
    assert a.crafts() == []


def test_v50_prune_preserves_well_formed_new_shape_entry():
    """Coverage item 29: a well-formed new-shape entry (``spellId`` + real profession)
    survives the prune verbatim — the positive control making the two removal tests above
    meaningful rather than vacuous (the prune is surgical, not a blanket wipe)."""
    a = load_addon()
    a.seed_crafts([{"ts": 2000, "spellId": 3871, "profession": "Tailoring"}])
    a.login()
    assert a.crafts() == [{"ts": 2000, "spellId": 3871, "profession": "Tailoring"}]


def test_v50_prune_mixed_array_preserves_only_well_formed_in_order():
    """Coverage item 30: a mixed array keeps only the well-formed entries, in their
    original chronological order, with no nil holes in the surviving array."""
    a = load_addon()
    a.seed_crafts([
        {"ts": 1000, "spellId": 1, "profession": "Tailoring"},
        {"ts": 1001, "profession": "UNKNOWN", "productId": 1, "productQty": 1, "reagents": []},
        {"ts": 1002, "spellId": 2, "profession": "Alchemy"},
        {"ts": 1003, "profession": "Cooking", "productId": 2, "productQty": 1, "reagents": []},
        {"ts": 1004, "spellId": 3, "profession": "Enchanting"},
    ])
    a.login()
    assert [e["ts"] for e in a.crafts()] == [1000, 1002, 1004]


def test_v50_prune_idempotent_across_repeated_logins():
    """Coverage item 31: running the prune twice (two PLAYER_LOGIN fires) leaves the same
    surviving set — a reload/relog fires PLAYER_LOGIN repeatedly and must not re-mutate an
    already-clean ledger."""
    a = load_addon()
    a.seed_crafts([
        {"ts": 1000, "profession": "UNKNOWN", "productId": 1, "productQty": 1, "reagents": []},
        {"ts": 1001, "spellId": 10, "profession": "Tailoring"},
    ])
    a.login()
    first = a.crafts()
    a.login()
    second = a.crafts()
    assert first == [{"ts": 1001, "spellId": 10, "profession": "Tailoring"}]
    assert second == first


def test_v50_recipes_unknown_self_heal_still_runs():
    """Coverage item 33 [GUARD]: the pre-existing ``c["recipes"]["UNKNOWN"] = nil``
    self-heal (PLAYER_LOGIN) must keep running unmodified alongside the new crafts
    prune."""
    a = load_addon()
    a.seed_recipes({"UNKNOWN": {"ts": 500, "known": []}})
    a.login()
    assert "UNKNOWN" not in (a.recipes() or {})


# ── v50 migration — ACCOUNT-WIDE walk (production bug fix, ADR 0268 Purge) ───────
#
# THE BUG (found in production, ADR 0268 Purge section): the FIRST SHIPPED v50 prune
# cleaned ONLY the character logging in —
#
#     local c = Ironledger_CaptureDB["chars"][GetRealmName() .. "." .. UnitName("player")]
#     if c and c["crafts"] then ... end
#
# — but ``Ironledger_CaptureDB`` is ACCOUNT-WIDE and the host-side ingest reads EVERY
# character in the file. Logging in on one character left 3,000 legacy pre-v50 entries
# across three OTHER characters (the real file: Balltickler / Fóóttickler / Germtheory,
# 1000 entries each, 0 with spellId), and a single poisoned entry aborted the entire
# craft ingest run. The fix: the prune must walk EVERY character in
# ``Ironledger_CaptureDB["chars"]``, applying the SAME keep-rule (spellId present AND a
# real, non-``"UNKNOWN"`` profession) to each, compacting each character's array in
# place — order-preserving, dense, idempotent.


def test_v50_prune_removes_legacy_entry_on_other_character():
    """THE regression this ADR documents: a legacy (pre-0268) entry with no ``spellId``
    on a character OTHER than the one logging in must still be pruned — the prune's
    scope is the whole account-wide file, not just the character logging in."""
    a = load_addon()   # logs in as realm Whitemane / player Bob
    a.seed_crafts([{"ts": 1000, "profession": "Cooking", "productId": 4457,
                    "productQty": 1, "reagents": [{"id": 4655, "qty": 3}]}],
                  name="Alice")
    a.login()
    assert a.crafts(name="Alice") == []


def test_v50_prune_removes_poisoned_entries_across_several_other_characters_same_login():
    """The production-scale case: several OTHER characters each carry poisoned legacy
    entries; ONE login (on Bob) must prune ALL of them in the same pass — mirroring the
    real file (Balltickler / Fóóttickler / Germtheory)."""
    a = load_addon()
    for other in ("Balltickler", "Fóóttickler", "Germtheory"):
        a.seed_crafts([
            {"ts": 100, "profession": "Tailoring", "productId": 1, "productQty": 1, "reagents": []},
            {"ts": 101, "profession": "UNKNOWN", "productId": 2, "productQty": 1, "reagents": []},
        ], name=other)
    a.login()
    for other in ("Balltickler", "Fóóttickler", "Germtheory"):
        assert a.crafts(name=other) == []


def test_v50_prune_current_character_pruned_when_other_characters_present_too():
    """[GUARD] The pre-existing per-character prune keeps working once the walk becomes
    account-wide: the LOGGING-IN character (Bob) is still pruned, and a well-formed
    entry on a DIFFERENT character is left untouched, in the same multi-character
    file — no regression on the current-character behaviour the earlier tests in this
    file already pin."""
    a = load_addon()
    a.seed_crafts([{"ts": 1000, "profession": "Cooking", "productId": 4457,
                    "productQty": 1, "reagents": [{"id": 4655, "qty": 3}]}])   # Bob
    a.seed_crafts([{"ts": 2000, "spellId": 3871, "profession": "Tailoring"}], name="Alice")
    a.login()
    assert a.crafts() == []
    assert a.crafts(name="Alice") == [{"ts": 2000, "spellId": 3871, "profession": "Tailoring"}]


def test_v50_prune_preserves_well_formed_entries_on_other_character_mixed_array():
    """A mixed array on an OTHER character keeps only its well-formed entries, in
    original order, verbatim — the same surgical guarantee
    ``test_v50_prune_mixed_array_preserves_only_well_formed_in_order`` pins for the
    current character, extended to a non-current one."""
    a = load_addon()
    a.seed_crafts([
        {"ts": 1000, "spellId": 1, "profession": "Tailoring"},
        {"ts": 1001, "profession": "UNKNOWN", "productId": 1, "productQty": 1, "reagents": []},
        {"ts": 1002, "spellId": 2, "profession": "Alchemy"},
        {"ts": 1003, "profession": "Cooking", "productId": 2, "productQty": 1, "reagents": []},
        {"ts": 1004, "spellId": 3, "profession": "Enchanting"},
    ], name="Alice")
    a.login()
    assert a.crafts(name="Alice") == [
        {"ts": 1000, "spellId": 1, "profession": "Tailoring"},
        {"ts": 1002, "spellId": 2, "profession": "Alchemy"},
        {"ts": 1004, "spellId": 3, "profession": "Enchanting"},
    ]


def test_v50_prune_character_with_no_crafts_section_untouched_no_error():
    """[GUARD] A character present in the file (has logged in before) but with NO
    ``["crafts"]`` section at all (never crafted) is skipped without erroring — the same
    ``c and c["crafts"]`` guard the current-character prune already applies must hold
    per-character across the account-wide walk, not just for the character logging in."""
    a = load_addon()
    a.seed_character_shell(name="Carol")
    a.login()
    assert "crafts" not in a.char(name="Carol")


def test_v50_prune_idempotent_across_repeated_logins_all_characters():
    """Extends ``test_v50_prune_idempotent_across_repeated_logins`` account-wide: running
    the prune twice (two PLAYER_LOGIN fires) leaves the same surviving set for EVERY
    character, not just the one logging in."""
    a = load_addon()
    a.seed_crafts([
        {"ts": 1000, "profession": "UNKNOWN", "productId": 1, "productQty": 1, "reagents": []},
        {"ts": 1001, "spellId": 10, "profession": "Tailoring"},
    ])   # Bob
    a.seed_crafts([
        {"ts": 2000, "profession": "Cooking", "productId": 2, "productQty": 1, "reagents": []},
        {"ts": 2001, "spellId": 20, "profession": "Enchanting"},
    ], name="Alice")
    a.login()
    first_bob, first_alice = a.crafts(), a.crafts(name="Alice")
    a.login()
    second_bob, second_alice = a.crafts(), a.crafts(name="Alice")
    assert first_alice == [{"ts": 2001, "spellId": 20, "profession": "Enchanting"}]
    assert second_alice == first_alice
    assert first_bob == [{"ts": 1001, "spellId": 10, "profession": "Tailoring"}]
    assert second_bob == first_bob


def test_v50_prune_order_and_density_preserved_for_every_character():
    """[GUARD] Structural guarantee only (content correctness is pinned by the RED tests
    above): whatever set of entries survives the login for EACH character, the
    per-character ``["crafts"]`` array stays order-preserving and DENSE (no nil holes in
    the underlying Lua array), for every character the walk visits — not just the
    current one. Reads the RAW per-character table (not the flattened Python list) so a
    gapped index would actually surface."""
    a = load_addon()
    a.seed_crafts([
        {"ts": 1000, "spellId": 1, "profession": "Tailoring"},
        {"ts": 1001, "profession": "UNKNOWN", "productId": 1, "productQty": 1, "reagents": []},
        {"ts": 1002, "spellId": 2, "profession": "Alchemy"},
    ])   # Bob
    a.seed_crafts([
        {"ts": 2000, "profession": "Cooking", "productId": 2, "productQty": 1, "reagents": []},
        {"ts": 2001, "spellId": 20, "profession": "Enchanting"},
        {"ts": 2002, "profession": "UNKNOWN", "productId": 3, "productQty": 1, "reagents": []},
        {"ts": 2003, "spellId": 21, "profession": "Mining"},
    ], name="Alice")
    a.login()
    for name in ("Bob", "Alice"):
        raw = a.char(name=name).get("crafts")
        assert isinstance(raw, dict) and raw, f"{name}: expected a non-empty crafts table"
        n = len(raw)
        assert sorted(raw.keys()) == list(range(1, n + 1)), f"{name}: nil hole in crafts array"
        ts_in_key_order = [raw[k]["ts"] for k in sorted(raw)]
        assert ts_in_key_order == sorted(ts_in_key_order), f"{name}: order not preserved"
