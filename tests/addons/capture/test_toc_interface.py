"""ADR 0321 D2, narrowed by ADR 0717 D7: one `.toc` per addon, its `## Interface:` the
Forever client's number (16001, read off its own `GetBuildInfo()` 4th return), and nothing
else: every first-party addon is verified on Forever alone.
"""
from __future__ import annotations

from ironledger.store.paths import ROOT as REPO_ROOT

import re
from pathlib import Path

import pytest

_ROOT = REPO_ROOT
_TOCS = sorted((_ROOT / "addons").glob("Ironledger_*/Ironledger_*.toc"))


def _interface_tokens(path: Path) -> list[str]:
    """The `## Interface:` line's comma-separated tokens, stripped of whitespace."""
    for line in path.read_text().splitlines():
        if line.startswith("## Interface:"):
            value = line.split(":", 1)[1]
            return [tok.strip() for tok in value.split(",")]
    raise AssertionError(f"{path} has no '## Interface:' line")


def test_every_first_party_addon_has_a_toc():
    assert {p.parent.name for p in _TOCS} >= {"Ironledger_Capture", "Ironledger_Market"}


@pytest.mark.parametrize("toc", _TOCS, ids=lambda p: p.parent.name)
def test_every_addon_declares_the_forever_interface_alone(toc):
    # Forever build 70170 refuses an addon whose list lacks 16001 outright: the
    # "load out of date addons" toggle does not override it.
    assert _interface_tokens(toc) == ["16001"]
