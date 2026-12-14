"""Manifest invariants for the first-party addons' `.toc` files.

`.toc` files are declarative config and review-only under the house rules (ADR 0110),
so this file deliberately stays small: it pins only the invariants whose violation is
INVISIBLE to review and loud in the game.

`Bindings.xml` is the case that earned this file. The client loads that file
automatically for any addon that ships one. Listing it in the `.toc` as well makes the
client parse it a SECOND time under the UI XML schema, where `<Binding>` is not a valid
element, so every login prints:

    Interface/AddOns/AuctionFlipper/Bindings.xml:9 Unrecognized XML: Binding
    Interface/AddOns/AuctionFlipper/Bindings.xml:9 Unrecognized XML attribute: name
    ...

The XML itself is perfectly well-formed, which is exactly why review missed it: the
defect is in the `.toc`, one file away from the errors. Measured against the operator's
own client, six installed addons ship a `Bindings.xml` and NONE lists it.
"""
from __future__ import annotations

from tests import REPO_ROOT

from pathlib import Path

import pytest

from tests.wow_addon_harness import CURRENCY_CATALOG, GENERATED_TOC_ENTRIES, toc_entry_path

ADDONS = REPO_ROOT / "addons"
_GITIGNORE = ADDONS.parent / ".gitignore"
_TOCS = sorted(ADDONS.glob("*/*.toc"))


def _load_lines(toc: Path) -> list[str]:
    """The .toc's file-list lines: no blanks, no `#` comments, no `##` directives."""
    out = []
    for raw in toc.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line)
    return out


def test_there_is_at_least_one_first_party_toc():
    """Guard: a glob that silently matches nothing would make every test below vacuous."""
    assert _TOCS, "no addon .toc files found; the glob or the layout changed"


@pytest.mark.parametrize("toc", _TOCS, ids=lambda p: p.parent.name)
def test_bindings_xml_is_never_listed_in_the_toc(toc: Path):
    """An addon shipping Bindings.xml must NOT list it; the client loads it itself."""
    listed = [l for l in _load_lines(toc) if l.lower() == "bindings.xml"]
    assert not listed, (
        f"{toc.parent.name}/{toc.name} lists Bindings.xml. The client loads that file "
        f"automatically, so listing it makes the client parse it again under the UI XML "
        f"schema and print 'Unrecognized XML: Binding' on every login. Remove the line.")


@pytest.mark.parametrize("toc", _TOCS, ids=lambda p: p.parent.name)
def test_every_listed_file_actually_exists(toc: Path):
    """A .toc naming a missing file loads a partial addon, silently. A generated entry is
    built, not tracked, so a clone need not hold it."""
    for name in _load_lines(toc):
        if GENERATED_TOC_ENTRIES.get(toc.parent.name) == name:
            continue
        assert toc_entry_path(toc.parent, name).exists(), (
            f"{toc.parent.name}/{toc.name} lists {name!r}, which does not exist")


@pytest.mark.parametrize("folder,entry", sorted(GENERATED_TOC_ENTRIES.items()))
def test_a_generated_toc_entry_is_listed_and_gitignored(folder: str, entry: str):
    """The existence exemption above holds only for a file the toc lists and git ignores."""
    assert entry in _load_lines(ADDONS / folder / f"{folder}.toc")
    ignored = {line.strip() for line in _GITIGNORE.read_text().splitlines()}
    assert f"addons/{folder}/{entry}" in ignored


def test_the_currency_catalog_is_committed_and_listed():
    """PLAT-0014 D2: Ironledger_Capture's currency catalog is built from the game client and
    committed, so every clone and every release zip holds it; git does not ignore it."""
    folder = "Ironledger_Capture"
    assert CURRENCY_CATALOG in _load_lines(ADDONS / folder / f"{folder}.toc")
    assert CURRENCY_CATALOG not in GENERATED_TOC_ENTRIES.values()
    body = (ADDONS / folder / CURRENCY_CATALOG).read_text(encoding="utf-8")
    assert "Ironledger_CaptureCurrencyCatalog = {" in body
    ignored = {line.strip() for line in _GITIGNORE.read_text().splitlines()}
    assert f"addons/{folder}/{CURRENCY_CATALOG}" not in ignored
