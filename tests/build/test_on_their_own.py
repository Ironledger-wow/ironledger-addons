"""Specs (PLAT-0012, PLAT-0023 D2): the command runs with nothing of `ironledger`, names a build by
its tag and commit, and builds a release's zip with its SHA-256 beside it.

  newest_version(tags) -> str
  main(["build", "--version", V, "--zip", FILE], ...) -> 0
  zip_addons(built, dest) -> Path      also writes `<dest>.sha256`

`ironledger_addons.build` is imported inside each test, so a missing feature reds each test,
never the collection. Hermetic: every checkout lives under tmp_path; git never runs.
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import zipfile

import pytest

from tests import REPO_ROOT
from tests.build_fixtures import ADDONS, fake_revision, make_checkout


def _a():
    return importlib.import_module("ironledger_addons.build")


# ---- D1: nothing of ironledger ----------------------------------------------------------------

def test_the_package_imports_nothing_of_ironledger():
    """D1: no module of `ironledger_addons` imports `ironledger`, so the public repository runs
    without it."""
    for path in sorted((REPO_ROOT / "ironledger_addons").glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                     [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                assert name.split(".")[0] != "ironledger", f"{path.name} imports {name}"


# ---- D3: the build's name ---------------------------------------------------------------------

@pytest.mark.parametrize("tags, want", [
    ([], "0.0.0"),
    (["v0.1.0"], "0.1.0"),
    (["v0.2.0", "v0.10.0", "v0.9.3"], "0.10.0"),
    (["v1.0", "release", "v0.1.0-rc1", "0.5.0", "v0.3.1"], "0.3.1"),
])
def test_newest_version_is_the_highest_version_tag(tags, want):
    assert _a().newest_version(tags) == want


def test_a_build_is_named_by_version_and_commit():
    a = _a()
    assert a.build_id("0.1.0", "abcdef12", False) == "0.1.0+abcdef12"
    assert a.build_id("0.1.0", "abcdef12", True) == "0.1.0+abcdef12.dirty"


# ---- D4: the release's zip --------------------------------------------------------------------

def _toc_build(text: str) -> str:
    return next(line.split(": ", 1)[1] for line in text.splitlines()
                if line.startswith("## X-Ironledger-Build: "))


def test_build_zips_each_addon_at_the_root_stamped_with_the_release_version(tmp_path, capsys):
    a = _a()
    co = make_checkout(tmp_path / "co")
    dest = tmp_path / "dist" / "Ironledger-addons-0.1.0.zip"
    rc = a.main(["build", "--version", "0.1.0", "--zip", str(dest)], checkout=co,
                revision=fake_revision("0.0.0", "abcdef12"))
    assert rc == 0
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
        assert sorted({n.split("/")[0] for n in names}) == list(ADDONS)
        assert not any(n.endswith(".md") for n in names)
        for addon in ADDONS:
            toc = z.read(f"{addon}/{addon}.toc").decode()
            assert _toc_build(toc) == "0.1.0+abcdef12"
        # a link in the checkout is a real file in the zip
        assert z.read("Ironledger_Loadouts/Libs/LibStub/LibStub.lua").decode() == "-- stub"
    assert "0.1.0+abcdef12" in capsys.readouterr().out


def test_build_without_a_version_takes_the_checkouts_and_writes_no_zip(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    rc = a.main(["build"], checkout=co, revision=fake_revision("0.2.0", "12345678", dirty=True))
    assert rc == 0
    toc = (co / "build" / "addons" / "Ironledger_Capture" / "Ironledger_Capture.toc").read_text()
    assert _toc_build(toc) == "0.2.0+12345678.dirty"
    assert not list(tmp_path.rglob("*.zip"))


def test_build_needs_no_game_folder(tmp_path, capsys):
    """D4: CI builds a release with no game folder anywhere."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    assert a.main(["build"], checkout=co, revision=fake_revision()) == 0
    assert capsys.readouterr().err == ""


# ---- PLAT-0023 D2: the zip holds the addons only, and its SHA-256 is beside it ----------------

def test_the_zip_holds_addon_folders_only(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    dest = tmp_path / "dist" / "Ironledger-addons-0.3.0.zip"
    assert a.main(["build", "--version", "0.3.0", "--zip", str(dest)], checkout=co,
                  revision=fake_revision("0.0.0", "abcdef12")) == 0
    with zipfile.ZipFile(dest) as z:
        tops = {n.split("/")[0] for n in z.namelist()}
    assert tops == set(ADDONS)
    assert ".ironledger-install.json" not in tops


def test_the_zip_gets_its_sha256_beside_it_in_sha256sum_form(tmp_path, capsys):
    """`<zip>.sha256` holds one line, `<64 hex>  <zip name>`, as `sha256sum` writes it, so
    `sha256sum -c` checks it in its folder and the desktop app reads its first word."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    dest = tmp_path / "dist" / "Ironledger-addons-0.3.0.zip"
    assert a.main(["build", "--version", "0.3.0", "--zip", str(dest)], checkout=co,
                  revision=fake_revision("0.0.0", "abcdef12")) == 0
    sums = tmp_path / "dist" / "Ironledger-addons-0.3.0.zip.sha256"
    want = hashlib.sha256(dest.read_bytes()).hexdigest()
    assert sums.read_text() == f"{want}  Ironledger-addons-0.3.0.zip\n"
    assert str(sums) in capsys.readouterr().out


def test_a_rebuild_replaces_the_zip_and_its_sha256(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    dest = tmp_path / "Ironledger-addons-0.3.0.zip"
    a.main(["build", "--version", "0.3.0", "--zip", str(dest)], checkout=co,
           revision=fake_revision("0.0.0", "abcdef12"))
    (co / "addons" / "Ironledger_Capture" / "Ironledger_Capture.lua").write_text("-- changed\n")
    a.main(["build", "--version", "0.3.0", "--zip", str(dest)], checkout=co,
           revision=fake_revision("0.0.0", "abcdef12"))
    sums = (tmp_path / "Ironledger-addons-0.3.0.zip.sha256").read_text()
    assert sums.split()[0] == hashlib.sha256(dest.read_bytes()).hexdigest()
