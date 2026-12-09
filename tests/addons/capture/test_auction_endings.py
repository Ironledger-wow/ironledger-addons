"""RED phase (red-phase agent, ADR 0139), authoring the synthesized/ratified test plan
verbatim for ADR 0288 (`docs/decisions/0288-the-owner-list-diff-prices-an-auction-ending.md`),
FILE 1 of 3 — the addon half.

`captureAuctions()` (`addons/Ironledger_Capture/Ironledger_Capture.lua`) must diff the fresh
owner list against the PRIOR `["auctions"]["list"]` BEFORE replacing it, and append one row
per disappeared auction to a new append-only `["auctionEndings"]` ring (mirrors the
`mailMoney`/`mailReceived` idiom: lazily created, FIFO-capped at `AUCTION_ENDING_CAP = 1000`).
Endings are found by a monotone-timeleft match within the stable identity group
`item:count:buyout` (ADR 0288 D3) — never by subtracting list lengths, which would silently
lose an ending whenever a same-price repost masks it (the operator's routine posting
behaviour, D3's headline). `SCHEMA_VERSION` 53 -> 54.

HARNESS NOTE (same posture as `tests/test_addon_auction_link_capture.py` /
`tests/test_addon_bids.py`): the shared harness has no auction mock, so this spec injects an
owner-list mock + the legacy auction API the addon reads as ADDITIONAL Lua into the SAME
booted runtime via the harness's exposed `self.lua`/`self.g`. The real, unmodified addon is
never touched; we only stub the WoW API and fire the real `AUCTION_HOUSE_SHOW` /
`AUCTION_HOUSE_CLOSED` / `AUCTION_OWNED_LIST_UPDATE` events through its real OnEvent, then
read back `Ironledger_CaptureDB` exactly as the other addon specs do.

These FAIL today for the right reason: the addon has no `["auctionEndings"]` section at all
(the diff/append logic does not exist), and `SCHEMA_VERSION` is still 53 (must become 54).
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon


# ──────────────────────────────────────────────────────────────────────────────
# 14. the schema-version ratchet
# ──────────────────────────────────────────────────────────────────────────────
def test_schema_version_ratchet_54():
    a = load_addon()
    a.login()
    assert SCHEMA_VERSION >= 54, f"ADR 0288 bumps SCHEMA_VERSION 53 -> 54, got {SCHEMA_VERSION}"
    assert a.db().get("v") == SCHEMA_VERSION


