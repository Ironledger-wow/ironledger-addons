"""Specs (ADR 0008): a measuring tool stays out of a release.

  D1: an addon whose root `.toc` carries `## X-Ironledger-Dev: true` is dev-only.
  D2: `ironledger-addons build` (the release zip) leaves every dev-only addon out; a dev build
      holds it as any other (PLAT-0023 D5, D6: a linked checkout, or a build without `release`).
  D4: the repository's own release zip holds no dev-only addon, no `Ironledger_ProbeKit` and no
      `*Probe*.lua`.

`ironledger_addons.build` is imported inside each test, so a missing feature reds each test,
never the collection. Hermetic: every checkout lives under tmp_path; git never runs.
"""
from __future__ import annotations

import importlib
import zipfile

import pytest

from tests import REPO_ROOT
from tests.build_fixtures import ADDONS, fake_revision, make_checkout

DEV = "Ironledger_Tools"
DEV_LINE = "## X-Ironledger-Dev: true\n"


def _a():
    return importlib.import_module("ironledger_addons.build")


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


def test_a_dev_build_holds_the_dev_only_addon(tmp_path):
    """D2: a build that is not a release holds the dev-only addon with the rest."""
    a = _a()
    co = _checkout(tmp_path)
    built = a.build_addons(co, "0.2.0+abcdef12", tmp_path / "dev")
    assert (built / DEV / f"{DEV}.toc").is_file()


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


def test_build_dev_holds_the_dev_only_addon_in_the_folder_and_the_zip(tmp_path, capsys):
    """D2, PLAT-0023 D5: `build --dev` is the dev build CI publishes: every addon, the dev-only one too,
    zipped with its .sha256 like a release, and stamped with the dev build's version."""
    a = _a()
    co = _checkout(tmp_path)
    dest = tmp_path / "dist" / "Ironledger-addons-0.2.0-dev.4.zip"
    rc = a.main(["build", "--dev", "--version", "0.2.0-dev.4", "--zip", str(dest)], checkout=co,
                revision=fake_revision("0.0.0", "abcdef12"))
    assert rc == 0
    assert sorted(p.name for p in (co / "build" / "addons").iterdir()) == sorted(ADDONS + (DEV,))
    assert _zip_tops(dest) == sorted(ADDONS + (DEV,))
    assert (tmp_path / "dist" / "Ironledger-addons-0.2.0-dev.4.zip.sha256").is_file()
    with zipfile.ZipFile(dest) as z:
        toc = z.read(f"{DEV}/{DEV}.toc").decode()
    assert "## X-Ironledger-Build: 0.2.0-dev.4+abcdef12" in toc.splitlines()
    assert DEV in capsys.readouterr().out


def test_the_repositorys_dev_build_holds_probekit(tmp_path):
    """D4's other side: built from this repository with --dev, the zip holds Ironledger_ProbeKit."""
    a = _a()
    dest = tmp_path / "dev.zip"
    built = a.build_addons(REPO_ROOT, "0.0.0-dev.1+test", tmp_path / "built", release=False)
    a.zip_addons(built, dest)
    assert "Ironledger_ProbeKit" in _zip_tops(dest)
