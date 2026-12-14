"""Specs (PLAT-0012): the command runs with nothing of `ironledger`, reads its game folders from
`installs.toml`, names a build by its tag and commit, and builds a release's zip.

  config_path() -> Path; load_config(path=None) -> dict; resolved_install(entry) -> Path
  newest_version(tags) -> str
  main(["build", "--version", V, "--zip", FILE], ...) -> 0
  zip_addons(built, dest) -> Path

`ironledger_addons.install` is imported inside each test, so a missing feature reds each test,
never the collection. Hermetic: the suite's `conftest` points `XDG_CONFIG_HOME` at an empty folder;
every checkout and install lives under tmp_path; git never runs.
"""
from __future__ import annotations

import ast
import importlib
import zipfile
from pathlib import Path

import pytest

from tests import REPO_ROOT
from tests.install_fixtures import ADDONS, addons_dir, fake_revision, fixed_now, make_checkout, make_install
from tests.suite_defaults import GAME


def _a():
    return importlib.import_module("ironledger_addons.install")


@pytest.fixture(autouse=True)
def _declared_paths_verbatim(monkeypatch):
    """The suite points WOW_INSTALL_ROOT at a missing folder; these specs declare real paths."""
    monkeypatch.delenv("WOW_INSTALL_ROOT", raising=False)


def _write_installs(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config" / "ironledger-addons" / "installs.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return path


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


# ---- D2: installs.toml ------------------------------------------------------------------------

def test_config_path_is_under_xdg_config_home(tmp_path, monkeypatch):
    a = _a()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert a.config_path() == tmp_path / "xdg" / "ironledger-addons" / "installs.toml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert a.config_path() == tmp_path / "home" / ".config" / "ironledger-addons" / "installs.toml"


def test_load_config_reads_installs_and_is_empty_when_there_is_no_file(tmp_path):
    a = _a()
    assert a.load_config() == {}
    _write_installs(tmp_path, '[[installs]]\nproduct = "wowf"\npath = "/games/forever"\n')
    assert a.load_config() == {"installs": [{"product": "wowf", "path": "/games/forever"}]}


@pytest.mark.parametrize("body", ['[[installs]]\nproduct = "wowf"\n',
                                  '[[installs]]\npath = "/x"\n',
                                  'installs = [ "not a table" ]\n',
                                  "[[installs]\n"])
def test_load_config_refuses_a_malformed_file_naming_it(tmp_path, body):
    a = _a()
    path = _write_installs(tmp_path, body)
    with pytest.raises(a.PackagingError) as e:
        a.load_config()
    assert str(path) in str(e.value)


def test_install_reads_installs_toml_when_no_config_is_injected(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, "wow", product=GAME)
    _write_installs(tmp_path, f'[[installs]]\nproduct = "{GAME}"\npath = "{inst}"\n')
    rc = a.main(["install"], checkout=co, revision=fake_revision(), now=fixed_now())
    assert rc == 0
    assert sorted(p.name for p in addons_dir(inst).iterdir()
                  if p.name.startswith("Ironledger_")) == list(ADDONS)


def test_install_with_no_installs_toml_names_the_file_and_an_example(tmp_path, capsys):
    a = _a()
    co = make_checkout(tmp_path / "co")
    assert a.main(["install"], checkout=co, revision=fake_revision(), now=fixed_now()) == 1
    err = capsys.readouterr().err
    assert str(a.config_path()) in err
    assert "[[installs]]" in err and "product = " in err and "path = " in err


def test_resolved_install_expands_home(tmp_path, monkeypatch):
    a = _a()
    monkeypatch.setenv("HOME", str(tmp_path))
    assert a.resolved_install({"product": GAME, "path": "~/wow"}) == tmp_path / "wow"


def test_an_undeclared_install_must_name_a_forever_product(tmp_path):
    """D2: the Forever products the addons are built for are the package's own."""
    a = _a()
    assert a.FOREVER_PRODUCTS == frozenset({"wowf"})
    inst = make_install(tmp_path, "classic", product="wow_classic")
    with pytest.raises(a.PackagingError) as e:
        a.resolve_targets({}, inst)
    assert "wow_classic" in str(e.value)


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
        assert z.read("Ironledger_Walk/Libs/LibStub/LibStub.lua").decode() == "-- stub"
    assert "0.1.0+abcdef12" in capsys.readouterr().out


def test_build_without_a_version_takes_the_checkouts_and_writes_no_zip(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    rc = a.main(["build"], checkout=co, revision=fake_revision("0.2.0", "12345678", dirty=True))
    assert rc == 0
    toc = (co / "build" / "addons" / "Ironledger_Capture" / "Ironledger_Capture.toc").read_text()
    assert _toc_build(toc) == "0.2.0+12345678.dirty"
    assert not list(tmp_path.rglob("*.zip"))


def test_build_needs_no_installs_toml(tmp_path, capsys):
    """D4: CI builds a release with no game folder declared."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    assert a.main(["build"], checkout=co, revision=fake_revision()) == 0
    assert capsys.readouterr().err == ""
