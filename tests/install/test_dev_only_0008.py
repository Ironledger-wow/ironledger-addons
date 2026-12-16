"""Specs (ADR 0008): a measuring tool stays out of a release.

  D1: an addon whose root `.toc` carries `## X-Ironledger-Dev: true` is dev-only.
  D2: `ironledger-addons build` (the release zip) leaves every dev-only addon out;
      `ironledger-addons install` from a checkout (a dev build) installs it as any other.
  D4: the repository's own release zip holds no dev-only addon, no `Ironledger_ProbeKit` and no
      `*Probe*.lua`.

`ironledger_addons.install` is imported inside each test, so a missing feature reds each test,
never the collection. Hermetic: every checkout and install lives under tmp_path; git never runs.
"""
from __future__ import annotations

import importlib
import zipfile

import pytest

from tests import REPO_ROOT
from tests.install_fixtures import ADDONS, addons_dir, fake_revision, make_checkout, make_install
from tests.suite_defaults import GAME

DEV = "Ironledger_Tools"
DEV_LINE = "## X-Ironledger-Dev: true\n"


def _a():
    return importlib.import_module("ironledger_addons.install")


@pytest.fixture(autouse=True)
def _declared_paths_verbatim(monkeypatch):
    monkeypatch.delenv("WOW_INSTALL_ROOT", raising=False)


def _checkout(tmp_path, dev_line=DEV_LINE):
    co = make_checkout(tmp_path / "co", addons=ADDONS + (DEV,))
    toc = co / "addons" / DEV / f"{DEV}.toc"
    text = toc.read_text()
    toc.write_text(text.replace("## Version:", dev_line + "## Version:", 1))
    return co


def _zip_tops(dest):
    with zipfile.ZipFile(dest) as z:
        return sorted({n.split("/")[0] for n in z.namelist()})


def test_the_release_zip_leaves_a_dev_only_addon_out(tmp_path, capsys):
    """D2: the zip holds every addon but the dev-only one, and the line says so."""
    a = _a()
    co = _checkout(tmp_path)
    dest = tmp_path / "dist" / "Ironledger-addons-0.2.0.zip"
    rc = a.main(["build", "--version", "0.2.0", "--zip", str(dest)], checkout=co,
                revision=fake_revision("0.0.0", "abcdef12"))
    assert rc == 0
    assert _zip_tops(dest) == sorted(ADDONS)
    out = capsys.readouterr().out
    assert DEV not in out.split("(build")[0].split("built", 1)[1]


def test_the_release_build_folder_holds_no_dev_only_addon(tmp_path):
    """D2: `build` without a zip leaves it out of build/addons too."""
    a = _a()
    co = _checkout(tmp_path)
    assert a.main(["build"], checkout=co, revision=fake_revision()) == 0
    built = sorted(p.name for p in (co / "build" / "addons").iterdir())
    assert built == sorted(ADDONS)


def test_a_dev_build_installs_the_dev_only_addon(tmp_path):
    """D2: `install` from a checkout installs the dev-only addon with the rest."""
    a = _a()
    co = _checkout(tmp_path)
    inst = make_install(tmp_path, "game")
    (r,) = a.install_addons(co, [a.Target(inst, GAME)], "0.2.0+abcdef12")
    assert r.ok
    assert (addons_dir(inst) / DEV / f"{DEV}.toc").is_file()


@pytest.mark.parametrize("line", ["## X-Ironledger-Dev: false\n", "## X-Ironledger-Devx: true\n",
                                  "# X-Ironledger-Dev: true\n"])
def test_only_the_exact_header_marks_an_addon_dev_only(tmp_path, line):
    """D1: another value, another key, or a comment line is not the mark."""
    a = _a()
    co = _checkout(tmp_path, dev_line=line)
    assert a.main(["build"], checkout=co, revision=fake_revision()) == 0
    assert DEV in [p.name for p in (co / "build" / "addons").iterdir()]


def test_the_repositorys_release_holds_no_measuring_tool(tmp_path):
    """D4: built from this repository, the release zip holds no Ironledger_ProbeKit, no addon
    marked dev-only and no *Probe*.lua; ProbeKit itself is marked."""
    a = _a()
    probekit_toc = (REPO_ROOT / "addons" / "Ironledger_ProbeKit" / "Ironledger_ProbeKit.toc").read_text()
    assert "## X-Ironledger-Dev: true" in probekit_toc.splitlines()
    dest = tmp_path / "Ironledger-addons-0.0.0.zip"
    built = a.build_addons(REPO_ROOT, "0.0.0+test", tmp_path / "built", release=True)
    a.zip_addons(built, dest)
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
    assert "Ironledger_ProbeKit" not in {n.split("/")[0] for n in names}
    assert not [n for n in names if "Probe" in n.rsplit("/", 1)[-1]]
    for n in names:
        if n.endswith(".toc"):
            with zipfile.ZipFile(dest) as z:
                assert "X-Ironledger-Dev: true" not in z.read(n).decode("utf-8", "replace")
