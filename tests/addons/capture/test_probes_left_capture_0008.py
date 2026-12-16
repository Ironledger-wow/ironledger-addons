"""ADR 0008 D3: the XP-buff and encounter recorders left Ironledger_Capture for Ironledger_ProbeKit.
Capture records neither any more, and holds no `*Probe*.lua`."""
from __future__ import annotations

from tests import REPO_ROOT
from tests.wow_addon_harness import load_addon

CAPTURE = REPO_ROOT / "addons" / "Ironledger_Capture"


def test_capture_records_no_xp_buff_or_encounter_probe():
    a = load_addon()
    a.set_level(25)
    a.set_xp(1000, 30000)
    a.xp_kill_line("Zhevra Runner", 400)
    a.fire("PLAYER_XP_UPDATE", "player")
    a.fire("ENCOUNTER_START", 1, "Boss", 1, 5)
    a.fire("ENCOUNTER_END", 1, "Boss", 1, 5, 0)
    a.fire("PLAYER_LOGOUT")
    probes = a.db().get("probes") or {}
    assert "xpBuffs" not in probes
    assert "encounters" not in probes


def test_capture_holds_no_probe_file():
    assert not sorted(p.name for p in CAPTURE.glob("*Probe*.lua"))
    toc = (CAPTURE / "Ironledger_Capture.toc").read_text()
    assert "Probe" not in toc
