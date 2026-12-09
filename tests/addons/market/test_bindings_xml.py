"""Every first-party addon's Bindings.xml is well-formed XML.

The client parses Bindings.xml on load and rejects the whole file on a
well-formedness error, so every binding in it silently disappears. Measured on
the Forever beta (2026-10-07): a `--` inside an XML comment (illegal in XML)
failed Ironledger_Market's file with "not well-formed (invalid token)".

ADR 0323 R4 (2026-10-08, "actions are on-screen buttons; there are no key
bindings") retired Ironledger_Market's own Bindings.xml outright -- `test_bindings_files_are_discovered`'s
old assertion ("Ironledger_Market ships one") is exactly backwards now, so it is replaced below
by its mirror, `test_ironledger_market_ships_no_bindings_xml` (red until the file is actually
removed). `BINDINGS` can legitimately glob to an empty list once that lands -- no other
first-party addon ships a Bindings.xml today -- so `test_bindings_glob_executes_without_error`
guards against the parametrized well-formedness test below going vacuous with silent
confidence in that case, the same way `test_there_is_at_least_one_first_party_toc` guards
`tests/addons/capture/test_toc.py`'s own glob.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = REPO_ROOT
BINDINGS = sorted(ROOT.glob("addons/**/Bindings.xml"))


def test_bindings_glob_executes_without_error():
    """Guard: the glob ran and returned a list (however empty), rather than raising --
    what keeps the parametrized test below from going vacuous with silent confidence
    once no first-party addon ships a Bindings.xml at all."""
    assert isinstance(BINDINGS, list)


def test_ironledger_market_ships_no_bindings_xml():
    """[RED] ADR 0323 R4: there are no key bindings any more -- Ironledger_Market ships no
    Bindings.xml at all (actions are on-screen buttons)."""
    assert not any(p.parent.name == "Ironledger_Market" for p in BINDINGS)


@pytest.mark.parametrize("path", BINDINGS, ids=[str(p.relative_to(ROOT)) for p in BINDINGS])
def test_bindings_xml_is_well_formed(path):
    root = ET.parse(path).getroot()
    assert root.tag == "Bindings"
