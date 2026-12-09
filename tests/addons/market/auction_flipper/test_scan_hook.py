"""ADR 0291 D10's quiet rule on the Forever client: `AUCTION_HOUSE_SHOW` with no scan landed
yet stages silently (having no scan is an ordinary startup state, not something to report),
while `/flip` stays vocal because there the operator asked and deserves to know why nothing
happened. The restage after each landed scan is the foundation's scan callback, pinned by the
ironledger_market specs.
"""
from __future__ import annotations


from tests.auctionflipper_mock import candidates, messages, run_slash_flip
from tests.ironledger_market_mock import boot_ironledger_market


def boot_flipper(money):
    """The flipper on the Forever client, its foundation beside it (ADR 0717 D7)."""
    return boot_ironledger_market(with_flipper=True, money=money)



# ──────────────────────────────────────────────────────────────────────────────
# 5. AUCTION_HOUSE_SHOW with no scan stages silently (the operator's in-game defect)
# ──────────────────────────────────────────────────────────────────────────────
def test_auction_house_show_with_no_scan_stages_silently():
    """Opening the AH before any scan exists is an ORDINARY startup state on the
    automatic trigger -- no "no market scan available" style message. This is the exact
    defect the operator hit in-game: opening the AH started a 44,705-item sweep and the
    addon immediately announced it had nothing to stage from."""
    a = boot_flipper(money=10_000_000)
    a.fire("AUCTION_HOUSE_SHOW")  # no scan ever added

    assert candidates(a) == [], "setup: nothing scanned, nothing should stage"
    assert not any("no market scan available" in m for m in messages(a)), (
        "AUCTION_HOUSE_SHOW with no scan must stage silently -- no message on the "
        f"automatic path: {messages(a)!r}")


# ──────────────────────────────────────────────────────────────────────────────
# 6. GUARD — /flip with no scan still reports (the operator asked)
# ──────────────────────────────────────────────────────────────────────────────
def test_slash_flip_with_no_scan_still_reports():
    """Unchanged by D10: on the MANUAL `/flip` entry point, "no market scan available"
    stays -- the operator asked and deserves to know why nothing happened. Must PASS
    today (unaffected by the AUCTION_HOUSE_SHOW-only quiet rule) and stay green once
    D10 lands."""
    a = boot_flipper(money=10_000_000)
    assert run_slash_flip(a), "/flip must be a registered slash command"
    assert any("no market scan available" in m for m in messages(a)), (
        f"a manual /flip with no scan must still tell the operator why nothing "
        f"happened: {messages(a)!r}")


