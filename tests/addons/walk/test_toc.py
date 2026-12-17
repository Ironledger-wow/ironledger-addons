"""Pure file checks for ADR 0377 (a walk is started from its own addon, with a status
window): the two tocs. No Lua is booted here.

D1: `addons/Ironledger_Walk/Ironledger_Walk.toc` declares `## SavedVariables: Ironledger_WalkDB` (never
Ironledger_CaptureDB), and (ADR 0382 D2) NO dependency on Ironledger_Capture, and lists the
the engine and the walks (#72, PLAT-0023 D4.1: no generated host steps; ADR 0412 D2: the generated `ItemCatalog.lua` is
retired on every client, so no toc lists it and the file does not exist).
D2: `addons/Ironledger_Capture/Ironledger_Capture.toc` no longer lists `ItemCatalog.lua`.
"""
from __future__ import annotations

from tests import REPO_ROOT

from pathlib import Path

ROOT = REPO_ROOT
CT_TOC = ROOT / "addons" / "Ironledger_Capture" / "Ironledger_Capture.toc"
CW_DIR = ROOT / "addons" / "Ironledger_Walk"
CW_TOC = CW_DIR / "Ironledger_Walk.toc"


def _parse(path):
    headers, files = {}, []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("##"):
            key, _, value = line[2:].partition(":")
            headers[key.strip()] = value.strip()
        elif not line.startswith("#"):
            files.append(line)
    return headers, files


def test_ironledger_capture_toc_no_longer_lists_the_item_catalog():
    """[RED] D2: Ironledger_Capture never walks, so the list leaves its toc; the engine file
    stays."""
    headers, files = _parse(CT_TOC)
    assert "ItemCatalog.lua" not in files
    assert "Ironledger_Capture.lua" in files
    assert headers["SavedVariables"] == "Ironledger_CaptureDB"


def test_ironledger_walk_toc_exists_and_declares_no_dependency_on_ironledger_capture():
    """[RED] ADR 0382 D2: Ironledger_Walk walks on its own engine and loads without
    Ironledger_Capture, so its toc declares no dependency (required, optional or otherwise)."""
    assert CW_TOC.is_file()
    headers, _files = _parse(CW_TOC)
    for key in ("Dependencies", "RequiredDeps", "OptionalDeps"):
        assert key not in headers, key
    assert "Ironledger_Capture" not in " ".join(
        v for k, v in headers.items() if k.lower() in ("dependencies", "requireddeps", "optionaldeps"))


def test_ironledger_walk_toc_saves_only_its_own_db():
    """[RED] D1: Ironledger_WalkDB is the only SavedVariables entry (ADR 0382: it now also holds
    the walks and receipts; Ironledger_CaptureDB holds none of them)."""
    headers, _files = _parse(CW_TOC)
    assert headers["SavedVariables"] == "Ironledger_WalkDB"
    assert "Ironledger_CaptureDB" not in headers["SavedVariables"]


def test_ironledger_walk_toc_lists_exactly_its_five_files():
    """ADR 0412 D2 (0639 D6 adds the minimap library): the three libraries, the engine and the walks
    (ADR 0382), in that order, and nothing else: no `ItemCatalog.lua` entry, and no `HostSteps.lua`
    (#72, PLAT-0023 D4.1: nothing is written into an installed addon)."""
    _headers, files = _parse(CW_TOC)
    assert files == ["Libs\\LibStub\\LibStub.lua",
                     "Libs\\LibCaptureTooltip-1.0\\LibCaptureTooltip-1.0.lua",
                     "Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua",
                     "Ironledger_Walk.lua", "Walks.lua"]


def test_the_host_steps_file_its_ignore_rule_and_its_global_are_gone():
    """#72 (PLAT-0023 D4.1): Ironledger_Walk works as it is unzipped. No `HostSteps.lua` is read, so
    `.gitignore` carries no rule for it, and no addon file names the `Ironledger_WalkHostSteps`
    global or the window's "Run in terminal" section."""
    ignore = (ROOT / ".gitignore").read_text().splitlines()
    assert not [ln for ln in ignore if "HostSteps.lua" in ln]
    hits = [str(p.relative_to(ROOT)) for p in (ROOT / "addons").rglob("*")
            if p.is_file() and p.suffix in (".lua", ".toc", ".xml") and not p.is_symlink()
            and any(s in p.read_text(errors="ignore")
                    for s in ("Ironledger_WalkHostSteps", "HostSteps.lua", "Run in terminal"))]
    assert hits == []


def test_the_generated_item_list_file_and_its_ignore_rule_are_gone():
    """[RED] ADR 0412 D2: `addons/Ironledger_Walk/ItemCatalog.lua` is not produced any more, so it
    is not on disk and `.gitignore` carries no rule for it."""
    assert not (CW_DIR / "ItemCatalog.lua").exists()
    ignore = (ROOT / ".gitignore").read_text().splitlines()
    assert not [ln for ln in ignore if "ItemCatalog.lua" in ln]


def test_nothing_under_addons_mentions_the_retired_item_catalog_global():
    """[RED] ADR 0412 D2: no addon file reads or writes `Ironledger_CaptureItemCatalog`."""
    hits = [str(p.relative_to(ROOT)) for p in (ROOT / "addons").rglob("*")
            if p.is_file() and p.suffix in (".lua", ".toc", ".xml") and not p.is_symlink()
            and "Ironledger_CaptureItemCatalog" in p.read_text(errors="ignore")]
    assert hits == []


def test_ironledger_walk_lua_file_exists():
    """[RED] D1: the addon's own source file is in the new addon directory."""
    assert (CW_DIR / "Ironledger_Walk.lua").is_file()
