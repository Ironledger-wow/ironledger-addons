"""Specs (#113, PLAT-0039): this repository holds only the addons players get. The addons that read
the client for its game data are `ironledger-game-data`'s.

`ironledger_addons.build` is imported inside each test, so a missing feature reds each test, never
the collection. Hermetic: every build lands under tmp_path; git never runs.
"""
from __future__ import annotations

import importlib
import zipfile

import pytest

from tests import REPO_ROOT
from tests.build_fixtures import ADDONS, fake_revision, make_checkout

PLAYERS = ["Ironledger_Capture", "Ironledger_Loadouts", "Ironledger_Market", "Ironledger_Professions"]


def _a():
    return importlib.import_module("ironledger_addons.build")


def test_the_repository_holds_exactly_the_players_addons():
    """A linked checkout gives the game every addon here, so none that extracts game data is here."""
    assert _a().discover_addons(REPO_ROOT) == PLAYERS
    assert sorted(p.name for p in (REPO_ROOT / "addons").iterdir() if p.is_dir()) == PLAYERS + ["Libs"]


def test_the_release_zip_holds_exactly_the_players_addons(tmp_path):
    a = _a()
    dest = a.zip_addons(a.build_addons(REPO_ROOT, "0.0.0+test", tmp_path / "built"), tmp_path / "a.zip")
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
    assert sorted({n.split("/")[0] for n in names}) == PLAYERS
    assert not [n for n in names if "Probe" in n.rsplit("/", 1)[-1]]


def test_the_build_has_no_dev_option(tmp_path, capsys):
    """Every build holds the same addons, so `build --dev` is a usage error."""
    co = make_checkout(tmp_path / "co")
    with pytest.raises(SystemExit) as e:
        _a().main(["build", "--dev"], checkout=co, revision=fake_revision())
    assert e.value.code == 2
    assert "--dev" in capsys.readouterr().err


def test_a_dev_mark_in_a_toc_keeps_no_addon_out(tmp_path):
    """The retired `## X-Ironledger-Dev: true` line means nothing to the build."""
    co = make_checkout(tmp_path / "co")
    toc = co / "addons" / ADDONS[0] / f"{ADDONS[0]}.toc"
    toc.write_text("## X-Ironledger-Dev: true\n" + toc.read_text())
    assert _a().main(["build"], checkout=co, revision=fake_revision()) == 0
    assert sorted(p.name for p in (co / "build" / "addons").iterdir()) == sorted(ADDONS)
