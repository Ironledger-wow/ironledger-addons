"""Specs (Ironledger ADR 0735 D8): `status` reports what is installed, and whether it is sound.

  status_of(checkout, target, build) -> StatusReport   read-only
      ok = error is None and not missing and not broken_links; stale is informational (R11);
      no manifest: Ironledger_ entries are `unmanaged` (R10); a corrupt manifest is an error.
  main(["status", "--install", PATH], ...) -> 0 sound, 1 unsound or refused

`ironledger_addons.install` is
imported inside each test, so a missing feature reds each test, never the collection.
Hermetic: the checkout and every install live under tmp_path; git never runs.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil

import pytest

from tests.install_fixtures import (ADDONS, addons_dir, fake_revision, fixed_now,
                                                     make_checkout, make_install, snapshot_tree,
                                                     installs_cfg)
from tests.suite_defaults import GAME

B = "0.1.0+abc1234"
MANIFEST = ".ironledger-install.json"


def _a():
    return importlib.import_module("ironledger_addons.install")


@pytest.fixture(autouse=True)
def _declared_paths_verbatim(monkeypatch):
    """The suite points WOW_INSTALL_ROOT at a missing folder; these specs declare real paths."""
    monkeypatch.delenv("WOW_INSTALL_ROOT", raising=False)


def _setup(tmp_path, *, build=B, link=False, **install_kw):
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME, **install_kw)
    target = a.Target(inst, GAME)
    a.install_addons(co, [target], build, link=link, now=fixed_now())
    return a, co, inst, target


def _status(a, co, inst, capsys, *, commit="abc1234", dirty=False):
    rc = a.main(["status", "--install", str(inst)], cfg=installs_cfg((inst, GAME)), checkout=co,
                revision=fake_revision(commit=commit, dirty=dirty))
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_status_after_install_reports_sound_exit_zero(tmp_path, capsys):
    """D8: a fresh copy install is sound: the manifest is printed (build, mode, checkout,
    every addon), nothing is missing or broken, the build is current, exit 0."""
    a, co, inst, target = _setup(tmp_path)
    report = a.status_of(co, target, B)
    assert report.target == target
    assert report.manifest == json.loads((addons_dir(inst) / MANIFEST).read_text())
    assert (report.installed, report.missing, report.broken_links, report.unmanaged) == (
        ADDONS, (), (), ())
    assert (report.stale, report.error, report.ok) == (False, None, True)
    rc, out, _ = _status(a, co, inst, capsys)
    assert rc == 0
    for needle in (B, "copy", str(co.resolve())) + ADDONS:
        assert needle in out, needle
    assert "missing" not in out and "broken" not in out


def test_status_missing_addon_exits_nonzero(tmp_path, capsys):
    """D8: a recorded addon that is gone, or replaced by a plain file, is missing: not ok,
    exit 1, named in the output."""
    a, co, inst, target = _setup(tmp_path)
    shutil.rmtree(addons_dir(inst) / "Ironledger_Market")
    report = a.status_of(co, target, B)
    assert report.missing == ("Ironledger_Market",)
    assert report.ok is False
    rc, out, _ = _status(a, co, inst, capsys)
    assert rc == 1
    assert "Ironledger_Market" in out and "missing" in out

    other = make_install(tmp_path / "other", GAME)
    t2 = a.Target(other, GAME)
    a.install_addons(co, [t2], B)
    walk = addons_dir(other) / "Ironledger_Walk"
    shutil.rmtree(walk)
    walk.write_text("a file")
    report = a.status_of(co, t2, B)
    assert report.missing == ("Ironledger_Walk",)
    assert report.ok is False
    rc, out, _ = _status(a, co, other, capsys)
    assert rc == 1 and "Ironledger_Walk" in out


def test_status_broken_link_exits_nonzero(tmp_path, capsys):
    """D8: in a link install whose checkout folder is gone, the link is broken (not
    missing: the entry is there): not ok, exit 1."""
    a, co, inst, target = _setup(tmp_path, link=True)
    shutil.rmtree(co / "addons" / "Ironledger_Walk")
    report = a.status_of(co, target, B)
    assert report.broken_links == ("Ironledger_Walk",)
    assert report.missing == ()
    assert report.ok is False
    rc, out, _ = _status(a, co, inst, capsys)
    assert rc == 1
    assert "broken" in out and "Ironledger_Walk" in out


def test_status_stale_build_is_reported_but_does_not_fail(tmp_path, capsys):
    """D8, R11: an installed build other than the checkout's is stale, reported as older,
    never a failure; a '.dirty' install against the clean build of the same commit is stale; with
    no commit known nothing is stale."""
    a, co, inst, target = _setup(tmp_path, build="0.1.0+aaa1111")
    report = a.status_of(co, target, "0.1.0+bbb2222")
    assert (report.stale, report.ok) == (True, True)
    assert a.status_of(co, target, "0.1.0+aaa1111").stale is False
    assert a.status_of(co, target, "0.1.0+unknown").stale is False
    rc, out, _ = _status(a, co, inst, capsys, commit="bbb2222")
    assert rc == 0
    assert "aaa1111" in out and "older" in out
    rc, out, _ = _status(a, co, inst, capsys, commit="aaa1111")
    assert rc == 0 and "older" not in out

    dirty = make_install(tmp_path / "dirty", GAME)
    t2 = a.Target(dirty, GAME)
    a.install_addons(co, [t2], "0.1.0+abc1234.dirty")
    assert a.status_of(co, t2, "0.1.0+abc1234").stale is True
    assert a.status_of(co, t2, "0.1.0+abc1234").ok is True


def test_status_without_manifest_lists_ironledger_entries_as_not_installed_by_this_command(tmp_path, capsys):
    """D8, R10: with no manifest the Ironledger_ entries (a folder, a hand-made link) are
    listed as not installed by this command, third-party addons are not; sound while the links
    resolve, unsound once one dangles."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME, third_party=("Questie",),
                        stale=("Ironledger_Capture",))
    walk_src = tmp_path / "src" / "Ironledger_Walk"
    walk_src.mkdir(parents=True)
    os.symlink(walk_src, addons_dir(inst) / "Ironledger_Walk")
    target = a.Target(inst, GAME)
    report = a.status_of(co, target, B)
    assert report.manifest is None
    assert report.unmanaged == ("Ironledger_Capture", "Ironledger_Walk")
    assert report.missing == () and report.ok is True
    rc, out, _ = _status(a, co, inst, capsys)
    assert rc == 0
    assert "Ironledger_Capture" in out and "not installed by this command" in out
    assert "Questie" not in out
    shutil.rmtree(walk_src)
    assert a.status_of(co, target, B).ok is False
    rc, _, _ = _status(a, co, inst, capsys)
    assert rc == 1


def test_status_manifest_less_with_dangling_link_is_unsound(tmp_path, capsys):
    """R10: no manifest and a dangling Ironledger_ link: broken, not ok, exit 1."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME)
    os.symlink(tmp_path / "missing", addons_dir(inst) / "Ironledger_Walk")
    report = a.status_of(co, a.Target(inst, GAME), B)
    assert report.broken_links == ("Ironledger_Walk",)
    assert report.ok is False
    rc, _, _ = _status(a, co, inst, capsys)
    assert rc == 1


def test_status_nothing_installed_at_all(tmp_path, capsys):
    """R10: an install with no AddOns folder: no manifest, nothing installed, sound, exit 0,
    and no folder created."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME, addons_dir=False)
    before = snapshot_tree(inst)
    report = a.status_of(co, a.Target(inst, GAME), B)
    assert (report.manifest, report.installed, report.unmanaged, report.ok) == (None, (), (), True)
    rc, out, err = _status(a, co, inst, capsys)
    assert rc == 0
    assert "Traceback" not in out + err
    assert snapshot_tree(inst) == before


@pytest.mark.parametrize("body", [
    b"{not json",
    b"{}",
    b"[]",
    json.dumps({"build": B, "mode": "copy", "checkout": "/x", "installed_at": "2026-12-09T12:00:00Z",
                "addons": ["Ironledger_Walk", "../evil"]}).encode(),
], ids=["not-json", "empty-object", "list", "escaping-name"])
def test_status_corrupt_or_partial_manifest_is_handled(tmp_path, capsys, body):
    """R10: a corrupt, wrong-shaped or path-escaping manifest is an error that mentions the
    manifest: not ok, exit 1, no traceback, nothing outside AddOns resolved or created."""
    a, co, inst, target = _setup(tmp_path)
    (addons_dir(inst) / MANIFEST).write_bytes(body)
    before = snapshot_tree(tmp_path / "wow")
    report = a.status_of(co, target, B)
    assert report.error and "manifest" in report.error
    assert report.ok is False
    rc, out, err = _status(a, co, inst, capsys)
    assert rc == 1
    assert "manifest" in err
    assert "Traceback" not in out + err
    assert snapshot_tree(tmp_path / "wow") == before
    assert not os.path.lexists(inst / "Interface" / "evil")


def test_status_is_read_only(tmp_path, capsys):
    """D8: status, healthy or not, writes nothing to the install or the checkout."""
    a, co, inst, target = _setup(tmp_path)
    linked = make_install(tmp_path / "linked", GAME)
    t2 = a.Target(linked, GAME)
    a.install_addons(co, [t2], B, link=True)
    shutil.rmtree(addons_dir(inst) / "Ironledger_Market")
    os.unlink(addons_dir(linked) / "Ironledger_Walk")
    os.symlink(tmp_path / "missing", addons_dir(linked) / "Ironledger_Walk")
    snaps = {p: snapshot_tree(p) for p in (inst, linked, co)}
    for _ in range(2):
        a.status_of(co, target, B)
        a.status_of(co, t2, B)
        _status(a, co, inst, capsys)
        _status(a, co, linked, capsys)
    assert {p: snapshot_tree(p) for p in snaps} == snaps


def test_status_refuses_non_forever_install(tmp_path, capsys):
    """R10: status applies the flavor check: an install with no .flavor.info is an error,
    not ok, exit 1."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME, product=None)
    report = a.status_of(co, a.Target(inst, GAME), B)
    assert report.error and "no .flavor.info" in report.error
    assert report.ok is False
    rc, _, err = _status(a, co, inst, capsys)
    assert rc == 1
    assert "no .flavor.info" in err
