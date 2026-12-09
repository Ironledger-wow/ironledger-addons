"""ADR 0323 D2/D5 — spend confinement and the no-direct-read rule (red phase,
ADR 0139).

Static source-text specs, following this project's own `test_no_em_dashes.py`/
`test_no_internal_doc_refs.py` idiom: Lua comments (`--` line and `--[[ ]]` block)
are stripped FIRST, so a comment naming a forbidden API never trips the guard.

D2: the foundation's own source (everything under `addons/Ironledger_Market/` OUTSIDE
`Features/`) never calls/references a purchase API. D5 (carried from 0291 D1):
`Features/AuctionFlipper.lua` never references `AuctionDBSaved`/`AuctionDB`/
`Ironledger_MarketDB` directly -- it reads only the foundation's public API.

`addons/Ironledger_Market/` does not exist yet, so the two `[RED]` tests below fail with
a `FileNotFoundError` reading the not-yet-created source file -- the feature is
missing, not the harness. `test_comment_mention_does_not_trip_the_confinement_guard`
is a `[GUARD]`: it exercises the checker's own comment-stripping logic against a
synthetic snippet, never the real (absent) file, so it passes vacuously today and
must stay green once the foundation ships its own doc comments naming these APIs
(ADR 0291's header already does exactly that for the retired `AuctionFlipper.lua`).
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import re
from pathlib import Path

ROOT = REPO_ROOT
FOUNDATION_LUA = ROOT / "addons" / "Ironledger_Market" / "Ironledger_Market.lua"
FLIPPER_FEATURE_LUA = ROOT / "addons" / "Ironledger_Market" / "Features" / "AuctionFlipper.lua"

_PURCHASE_APIS = ("PlaceAuctionBid", "C_AuctionHouse.PlaceBid",
                   "StartCommoditiesPurchase", "ConfirmCommoditiesPurchase")
_DIRECT_READ_GLOBALS = ("AuctionDBSaved", "AuctionDB", "Ironledger_MarketDB")

_BLOCK_COMMENT = re.compile(r"--\[\[.*?\]\]", re.DOTALL)
_LINE_COMMENT = re.compile(r"--.*?$", re.MULTILINE)


def _strip_comments(text: str) -> str:
    """Lua comments stripped (block first, then line), mirroring the ADR's own
    `D2`: 'a spec enforces it over the foundation's source' -- a comment naming the
    API (this project's own doc-comment style, see ADR 0291's header) must never
    trip the guard."""
    text = _BLOCK_COMMENT.sub("", text)
    text = _LINE_COMMENT.sub("", text)
    return text


def _matches(text: str, needles: tuple[str, ...]) -> dict[str, int]:
    code = _strip_comments(text)
    return {needle: code.count(needle) for needle in needles if code.count(needle)}


def test_foundation_source_never_references_a_purchase_api():
    """[RED] D2: none of the four named purchase calls appear anywhere in
    `Ironledger_Market.lua`'s comment-stripped source."""
    text = FOUNDATION_LUA.read_text()

    assert _matches(text, _PURCHASE_APIS) == {}


def test_auctionflipper_feature_never_references_a_recorder_global_directly():
    """[RED] D5 (carried from 0291 D1): `Features/AuctionFlipper.lua` reads ONLY
    the foundation's public lookup API -- never `AuctionDBSaved`, `AuctionDB` or
    `Ironledger_MarketDB` directly."""
    text = FLIPPER_FEATURE_LUA.read_text()

    assert _matches(text, _DIRECT_READ_GLOBALS) == {}


def test_comment_mention_does_not_trip_the_confinement_guard():
    """[GUARD] A decoy mention of a forbidden API inside a `--` line comment (this
    project's own doc-comment style, e.g. ADR 0291's real
    `addons/AuctionFlipper/AuctionFlipper.lua` header) must not trip the checker --
    exercised against a synthetic snippet, not the (still-absent) real file, so this
    passes vacuously today and must stay green once the foundation ships comments
    naming these APIs."""
    snippet = (
        "-- never calls PlaceAuctionBid, see ADR 0291\n"
        "--[[ also never touches AuctionDBSaved or AuctionDB directly ]]\n"
        "local function ok() end\n"
    )

    assert _matches(snippet, _PURCHASE_APIS) == {}
    assert _matches(snippet, _DIRECT_READ_GLOBALS) == {}
