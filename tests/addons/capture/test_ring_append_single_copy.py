"""CLAUDE.md duplication rule for the Ironledger_Capture addon's FIFO ring trim.

The canonical helper is `ns.ringAppendTo(target, sectionName, row, cap)` /
`ns.ringAppend(sectionName, row, cap)` in Ironledger_Capture.lua. The FIFO trim
(`while #log > CAP do table.remove(log, 1) end`) lives only there; every capped
ledger appends through the helper. Static source checks, no addon boot.
"""
from __future__ import annotations

import re

from tests.wow_addon_harness import addon_dir

LUA_DIR = addon_dir()
CORE = LUA_DIR / "Ironledger_Capture.lua"

INLINE_TRIM = re.compile(r"while\s+#\s*[\w\.\[\]\"']+\s*>\s*[\w\.]+\s+do\s+table\.remove\(")

# *_CAP names legitimately used for something other than a ring trim.
_CAP_NON_RING_USES = {
    "RUN_KILL_CAP": "bounds the distinct npcIDs recorded per run (a comparison, not a FIFO trim)",
    "WORLD_KILL_CAP": "bounds distinct (npc,zone) buckets; new keys are dropped, never evicted",
}


def _addon_sources():
    return sorted(p for p in LUA_DIR.glob("*.lua"))


def test_no_inline_ring_trim_in_ironledger_capture():
    """[RED] the FIFO trim lives only in ns.ringAppendTo, never inline."""
    hits = []
    for path in _addon_sources():
        for no, line in enumerate(path.read_text().splitlines(), 1):
            if INLINE_TRIM.search(line):
                hits.append(f"{path.name}:{no}: {line.strip()}")
    assert not hits, f"{len(hits)} inline ring trims:\n" + "\n".join(hits)


def test_ring_append_helpers_defined_once():
    """[GUARD] each helper is assigned once, in Ironledger_Capture.lua, nowhere else."""
    for name in ("ringAppendTo", "ringAppend"):
        pat = re.compile(rf"ns\.{name}\s*=(?!=)")
        assert len(pat.findall(CORE.read_text())) == 1, name
        for path in _addon_sources():
            if path != CORE:
                assert not pat.search(path.read_text()), (name, path.name)


def test_xp_ledger_uses_shared_ring_append():
    """[RED] every use of XP_GAIN_CAP besides its definition goes through ns.ringAppend."""
    bad = []
    for no, line in enumerate(CORE.read_text().splitlines(), 1):
        if "XP_GAIN_CAP" not in line or line.lstrip().startswith("--"):
            continue
        if re.match(r"\s*local XP_GAIN_CAP\s*=", line) or "ns.ringAppend" in line:
            continue
        bad.append(f"{no}: {line.strip()}")
    assert not bad, "XP_GAIN_CAP used outside the shared helper:\n" + "\n".join(bad)
    assert "local function pushXpRow" not in CORE.read_text()


def test_every_capped_ring_goes_through_the_helper():
    """[RED] every non-definition code use of a `local X_CAP = n` is a shared-helper call."""
    text = CORE.read_text()
    names = re.findall(r"^local ([A-Z][A-Z0-9_]*_CAP)\s*=\s*\d+", text, re.M)
    assert names
    bad = []
    for name in names:
        if name in _CAP_NON_RING_USES:
            continue
        for no, line in enumerate(text.splitlines(), 1):
            if not re.search(rf"\b{name}\b", line):
                continue
            if line.lstrip().startswith("--") or re.match(rf"\s*local {name}\s*=", line):
                continue
            if any(h in line for h in ("ns.ringAppend", "ns.ringUpsertTo", "ns.ringAppendTo")):
                continue
            bad.append(f"{name} @ {no}: {line.strip()}")
    assert not bad, f"{len(bad)} capped rings bypass the helper:\n" + "\n".join(bad)
