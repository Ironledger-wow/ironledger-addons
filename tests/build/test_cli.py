"""Specs (PLAT-0023 D1): the `ironledger-addons` command only builds.

  main(argv=None, *, checkout=None, revision=None) -> int
      `build [--version VERSION] [--zip FILE]`; exit 0 ok, 1 refusal, 2 usage error.

The desktop app is the one installer, so `install` and `status` are gone: asking for either is a
usage error that writes nothing. `ironledger_addons.build` is imported inside each test, so a
missing feature reds each test, never the collection. Hermetic: `checkout` and `revision` are
injected, so no spec runs git.
"""
from __future__ import annotations

import importlib
import subprocess

from tests.build_fixtures import ADDONS, fake_revision, make_checkout, snapshot_tree


def _a():
    return importlib.import_module("ironledger_addons.build")


def _rc(main, argv, **kw) -> int:
    """The exit code, whether main returns it or argparse raises SystemExit."""
    try:
        return main(argv, **kw)
    except SystemExit as e:
        return e.code


def test_cli_usage_errors_write_nothing(tmp_path):
    """D1: no subcommand, an unknown one, the retired `install` and `status`, and --zip with no
    file are usage errors (exit 2), and nothing is written."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    before = snapshot_tree(tmp_path)
    for argv in ([], ["frobnicate"], ["install"], ["install", "--link"], ["status"],
                 ["build", "--zip"]):
        assert _rc(a.main, argv, checkout=co, revision=fake_revision()) == 2, argv
    assert snapshot_tree(tmp_path) == before


def test_the_help_offers_build_only(capsys):
    a = _a()
    assert _rc(a.main, ["--help"]) == 0
    assert "{build}" in capsys.readouterr().out


def test_build_uses_the_injected_revision_and_its_dirty_suffix(tmp_path, monkeypatch):
    """The build id comes from the injected revision, with no subprocess at all: a dirty
    checkout's id carries '.dirty' in every built toc."""
    a = _a()

    def no_subprocess(*args, **kwargs):
        raise AssertionError("main ran a subprocess")

    monkeypatch.setattr(subprocess, "run", no_subprocess)
    monkeypatch.setattr(subprocess, "Popen", no_subprocess)
    co = make_checkout(tmp_path / "co")
    assert a.main(["build"], checkout=co, revision=fake_revision("0.1.0", "abc1234", True)) == 0
    for name in ADDONS:
        lines = (co / "build" / "addons" / name / f"{name}.toc").read_text().splitlines()
        assert lines.count("## X-Ironledger-Build: 0.1.0+abc1234.dirty") == 1
