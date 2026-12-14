"""Specs (Ironledger ADR 0735 D1, D2): the `ironledger-addons` command.

  main(argv=None, *, cfg=None, checkout=None, revision=None, now=None) -> int
      `install [--install PATH] [--link]`, `status [--install PATH]`;
      exit 0 ok, 1 refusal / failed target / unsound status, 2 usage error.

`ironledger_addons.install` is
imported inside each test, so a missing feature reds each test, never the collection.
Hermetic: `cfg`, `checkout`, `revision` and `now` are injected, so no spec reads installs.toml or
runs git; every install lives under tmp_path.
"""
from __future__ import annotations

import importlib
import json
import subprocess

import pytest

from tests.install_fixtures import (ADDONS, addons_dir, fake_revision, fixed_now,
                                                     make_checkout, make_install, snapshot_tree,
                                                     installs_cfg)
from tests.suite_defaults import GAME

TEST = "wow_forever_test"   # a second Forever product

MANIFEST = ".ironledger-install.json"


def _a():
    return importlib.import_module("ironledger_addons.install")


@pytest.fixture(autouse=True)
def _declared_paths_verbatim(monkeypatch):
    """The suite points WOW_INSTALL_ROOT at a missing folder; these specs declare real paths."""
    monkeypatch.delenv("WOW_INSTALL_ROOT", raising=False)


def _rc(main, argv, **kw) -> int:
    """The exit code, whether main returns it or argparse raises SystemExit."""
    try:
        return main(argv, **kw)
    except SystemExit as e:
        return e.code


def test_cli_usage_errors(tmp_path):
    """D1: no subcommand, an unknown one, --link on status and --install with no folder are
    usage errors (exit 2), and nothing is written."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME)
    snaps = {p: snapshot_tree(p) for p in (co, inst)}
    kw = dict(cfg=installs_cfg((inst, GAME)), checkout=co, revision=fake_revision(), now=fixed_now())
    for argv in ([], ["frobnicate"], ["status", "--link"], ["install", "--install"]):
        assert _rc(a.main, argv, **kw) == 2, argv
    assert {p: snapshot_tree(p) for p in snaps} == snaps


def test_cli_install_uses_injected_revision_and_dirty_suffix(tmp_path, monkeypatch):
    """D4: the build id comes from the injected revision (no subprocess at all): a dirty
    checkout's id carries '.dirty' in both manifests and every installed toc."""
    a = _a()

    def no_subprocess(*args, **kwargs):
        raise AssertionError("main ran a subprocess")

    monkeypatch.setattr(subprocess, "run", no_subprocess)
    monkeypatch.setattr(subprocess, "Popen", no_subprocess)
    co = make_checkout(tmp_path / "co")
    one = make_install(tmp_path / "one", GAME)
    two = make_install(tmp_path / "two", GAME)
    rc = a.main(["install"], cfg=installs_cfg((one, GAME), (two, GAME)), checkout=co,
                revision=fake_revision("0.1.0", "abc1234", True), now=fixed_now())
    assert rc == 0
    for inst in (one, two):
        assert json.loads((addons_dir(inst) / MANIFEST).read_text())["build"] == "0.1.0+abc1234.dirty"
        for name in ADDONS:
            lines = (addons_dir(inst) / name / f"{name}.toc").read_text().splitlines()
            assert lines.count("## X-Ironledger-Build: 0.1.0+abc1234.dirty") == 1


def test_install_with_no_args_targets_every_declared_source_in_order(tmp_path, monkeypatch, capsys):
    """D2: `install` with no argument installs into every declared source (two Forever
    products here), each manifest naming the build, and prints each install in declared order."""
    a = _a()
    monkeypatch.setattr(a, "FOREVER_PRODUCTS", a.FOREVER_PRODUCTS | {TEST})
    co = make_checkout(tmp_path / "co")
    first = make_install(tmp_path / "a", GAME)
    second = make_install(tmp_path / "b", TEST, product=TEST)
    rc = a.main(["install"], cfg=installs_cfg((first, GAME), (second, TEST)), checkout=co,
                revision=fake_revision(), now=fixed_now())
    assert rc == 0
    for inst in (first, second):
        assert sorted(p.name for p in addons_dir(inst).iterdir()
                      if p.name.startswith("Ironledger_")) == list(ADDONS)
        assert json.loads((addons_dir(inst) / MANIFEST).read_text())["build"] == "0.1.0+abc1234"
    out = capsys.readouterr().out
    assert str(first) in out and str(second) in out
    assert out.index(str(first)) < out.index(str(second))
