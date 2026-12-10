"""ADR 0710 D4: the content of Ironledger_ProbeKit's pending-test list (`Tests.lua`'s `ns.tests`), read
through the harness's `probekit_tests()`. [RED] until `Tests.lua` exists."""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import re
from pathlib import Path

from tests.wow_addon_harness import load_addon

INDEX = REPO_ROOT / "docs" / "decisions" / "README.md"

EXPECTED = [
    {"adr": "0588", "name": "XP from buff food and the sleeping bag",
     "who": "A character with a Cozy Sleeping Bag (Kuuter Tooter has one). Being rested is fine.",
     "steps": ["Choose one kind of mob that gives good XP, and kill only that kind throughout.",
               "Kill 3 with no food buff and no sleeping bag buff.",
               "Rest in the sleeping bag until its buff has 1 stack, then kill 3.",
               "Rest in it again until the buff has 3 stacks, then kill 3.",
               "Eat a buff food until you are Well Fed, then kill 3.",
               "Right-click the sleeping bag buff to cancel it, then kill 3.",
               "Log out."],
     "saves": "Recorded on its own and saved when you log out. Log out soon after: it keeps "
              "only its newest 300 entries."},
    {"adr": "0709", "name": "A wipe on a dungeon boss", "who": "Any character in a group dungeon.",
     "steps": ["If your group dies to a boss, carry on with the run.", "Log out after the run."],
     "saves": "Recorded on its own and saved when you log out. Nothing to press."},
    {"adr": "0378", "name": "An honorable kill in the open world",
     "who": "Any character that can fight an enemy-faction player outside a battleground.",
     "steps": ["Kill an enemy-faction player who awards honor, outside a battleground.",
               "Leave combat and wait a few seconds.", "Log out."],
     "saves": "Recorded on its own and saved when you log out."},
    {"adr": "0402", "name": "A currency gain", "who": "Any character.",
     "steps": ["Gain any currency: Honor from a kill, a Darkmoon Prize Ticket, or a Merchant's "
               "Favor turn-in.", "If a vendor that takes that currency is nearby, spend some.",
               "Log out."],
     "saves": "Recorded on its own and saved when you log out."},
    {"adr": "0464", "name": "Hardcore and normal Legacy",
     "who": "One character on a Hardcore realm and one on any other realm.",
     "steps": ["Log in the Hardcore character, wait a minute, and press Probe snapshot.",
               "Log out, log in the other character, wait a minute, and press Probe snapshot.",
               "Log out."],
     "saves": "Saved when you log out."},
    {"adr": "0736", "name": "Vendor stock", "who": "Any character.",
     "steps": ["Open a trade supplies or general goods vendor that sells Empty Vial or Coarse Thread.",
               "Open an alchemy supplier that sells Peacebloom in limited stock (the number shown on "
               "its icon).",
               "Log out."],
     "saves": "Recorded on its own when a vendor window opens, and saved when you log out."},
]


def pending():
    return load_addon(probekit_only=True).probekit_tests()


def test_every_entry_names_a_proposed_adr():
    """[RED] Each entry's ADR has a decision-index row whose status is Proposed, so a test whose
    decision was accepted or dropped cannot stay listed."""
    entries = pending()
    assert entries, "ns.tests is empty or missing"
    rows = INDEX.read_text().splitlines()
    for e in entries:
        row = next((r for r in rows if r.startswith(f"| [{e['adr']}](")), None)
        assert row is not None, f"no index row for {e['adr']}"
        assert row.rstrip().endswith("| Proposed |"), f"{e['adr']} is not Proposed"


def test_entries_match_the_plan():
    """[RED] The entries, exactly, in order (pins the operator-facing copy)."""
    got = pending()
    assert [{k: e.get(k) for k in ("adr", "name", "who", "steps", "saves")} for e in got] == EXPECTED


def test_copy_has_no_em_dash_or_doc_reference():
    """[RED] No shown string holds an em dash, the word ADR, or a four-digit number."""
    entries = pending()
    assert entries, "ns.tests is empty or missing"
    for e in entries:
        for s in [e["name"], e["who"], e["saves"], *e["steps"]]:
            assert "—" not in s, s
            assert not re.search(r"\badr\b", s, re.I), s
            assert not re.search(r"\b\d{4}\b", s), s
