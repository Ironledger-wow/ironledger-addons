"""Host-side spec for the RETIREMENT of the Ironledger_Capture ``["trades"]`` section (ADR 0158).

ADR 0158 cutover (test-designer RED): face-to-face trades are now ingested from Journalator's
``Trades`` section (which carries the trade **item contents** the first-party facet held 0 rows
of), so the addon must STOP emitting its own ``["trades"]`` section. This spec drives the
**real, unmodified** addon (``addons/Ironledger_Capture/Ironledger_Capture.lua``) through the mock
WoW client (``wow_addon_harness``) along the addon's real trade flow —
``TRADE_SHOW`` → ``TRADE_ACCEPT_UPDATE`` (both accept) → ``UI_INFO_MESSAGE`` ==
``ERR_TRADE_COMPLETE`` — and asserts the emitted ``Ironledger_CaptureDB`` carries NO
``["trades"]`` section.

RED against the CURRENT addon: ``onTradeComplete`` still commits the both-accepted snapshot to
``c["trades"]`` (Ironledger_Capture.lua ~1256-1266), so the "no trades section" assertions red
now; green-phase deletes the trade handlers (``TRADE_SHOW`` / ``TRADE_ACCEPT_UPDATE`` /
``UI_INFO_MESSAGE`` / ``TRADE_CLOSED``) + the capture functions, and they flip green.

Harness note (the trade-window API the addon reads is not in the shared mock, since this is
the first spec to exercise the trade flow): the addon's ``captureTradeSnapshot`` early-returns
unless ``GetTradePlayerItemLink``/``GetTradeTargetItemLink`` exist, and ``onTradeComplete``
gates on the ``ERR_TRADE_COMPLETE`` global. We define these as plain globals on the addon's own
Lua runtime *after boot* (Lua resolves globals at call time), so the CURRENT addon actually
runs its full trade-commit path and writes ``["trades"]`` — which is exactly what must red.
Nothing here touches the addon Lua or the shared harness module.
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon

# The completion message the addon matches against the ERR_TRADE_COMPLETE global. Any
# non-nil sentinel works — the addon only compares UI_INFO_MESSAGE's arg to this value.
ERR_TRADE_COMPLETE = "Trade complete."


def _install_trade_api(a, *, gave_copper=5000, got_copper=0):
    """Define the trade-window WoW API the addon reads, on the addon's own Lua runtime.

    Item links return nil (so the snapshot's item legs are empty — irrelevant to whether a
    ``["trades"]`` row is written), money getters return the given values, and
    ``ERR_TRADE_COMPLETE`` is the completion sentinel. With these present the CURRENT addon
    runs its full snapshot+commit path and writes the section we assert is gone."""
    a.lua.execute(
        """
        ERR_TRADE_COMPLETE = "%s"
        function GetTradePlayerItemLink(i) return nil end
        function GetTradeTargetItemLink(i) return nil end
        function GetTradePlayerItemInfo(i) return nil, nil, nil end
        function GetTradeTargetItemInfo(i) return nil, nil, nil end
        function GetPlayerTradeMoney() return %d end
        function GetTargetTradeMoney() return %d end
        """ % (ERR_TRADE_COMPLETE, gave_copper, got_copper)
    )


def _drive_complete_trade(a, *, ts=2000):
    """Drive one complete face-to-face trade exactly as the live client would dispatch it:
    open the window, both parties accept (snapshot taken), then the server confirms with
    ERR_TRADE_COMPLETE (commit). Mirrors the addon's TRADE_* protocol (ADR 0107)."""
    _install_trade_api(a)
    a.set_time(ts)
    a.fire("TRADE_SHOW")
    a.fire("TRADE_ACCEPT_UPDATE", 1, 1)          # both accepted → captureTradeSnapshot()
    a.fire("UI_INFO_MESSAGE", ERR_TRADE_COMPLETE)  # server confirm → commit


def test_completed_trade_emits_no_trades_section():
    """A full TRADE_SHOW → both-accept → ERR_TRADE_COMPLETE cycle records NOTHING under ADR
    0158: the emitted DB has no ``["trades"]`` section. Reds now (the current addon commits
    the both-accepted snapshot to ``c["trades"]``)."""
    a = load_addon()
    _drive_complete_trade(a)
    assert "trades" not in a.char()


def test_completed_trade_keeps_character_identity_section():
    """Sanity / regression guard: removing the trade capture must not break the addon. The
    same completed-trade flow still produces a well-formed character row (the kept identity
    section entry() writes: realm/name/class/level), proving the addon ran end-to-end and
    only the ``["trades"]`` section is absent. This stays green now AND after green-phase.

    AMENDED by issue #50: the character row is seeded at login, as it is in game before any
    trade; Capture's own UI_INFO_MESSAGE handler, kept only to seed it, is gone."""
    a = load_addon()
    a.login()
    _drive_complete_trade(a)
    char = a.char()
    assert char.get("name") == "Bob"
    assert char.get("realm") == REALM
    assert char.get("class") == "DRUID"
    assert "trades" not in char


def test_two_completed_trades_emit_no_trades_section():
    """Two back-to-back completed trades (the append-only ledger's accumulation path) still
    emit no ``["trades"]`` section — the retirement is total, not just a first-row guard.
    Reds now (the current addon would append two trade rows)."""
    a = load_addon()
    _drive_complete_trade(a, ts=2000)
    _drive_complete_trade(a, ts=3000)
    assert "trades" not in a.char()
