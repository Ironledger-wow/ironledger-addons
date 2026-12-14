"""Specs (Ironledger ADR 0735 D2, D3, D5, D6, D7): the targets, the copy and link installs, the
swap, ownership of the `Ironledger_` name and the carry of the generated files.

  resolve_targets(cfg, install=None) -> list[Target]
  install_addons(checkout, targets, build, *, link=False, now=None) -> list[InstallResult]
      refusals (flavor, missing folder, no addons) raise PackagingError before any write (R2, R3);
      a failure during one target's install is that target's ok=False, the others go on (R2).

`ironledger_addons.install` is
imported inside each test, so a missing feature reds each test, never the collection.
Hermetic: the checkout and every install live under tmp_path; git never runs; read-only folders
are a real chmod (R13); faults are injected with `fail_on_dest` (R14).
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
from pathlib import Path

import pytest

from tests.install_fixtures import (ADDONS, addons_dir, fail_on_dest,
                                                     fake_revision, fixed_now, make_checkout,
                                                     make_install, read_only, snapshot_tree,
                                                     installs_cfg)
from tests.suite_defaults import GAME

B = "0.1.0+abc1234"
MANIFEST = ".ironledger-install.json"
NOON = "2026-12-09T12:00:00Z"


def _a():
    return importlib.import_module("ironledger_addons.install")


@pytest.fixture(autouse=True)
def _declared_paths_verbatim(monkeypatch):
    """The suite points WOW_INSTALL_ROOT at a missing folder; these specs declare real paths."""
    monkeypatch.delenv("WOW_INSTALL_ROOT", raising=False)


def _install(co, inst, build=B, **kw):
    a = _a()
    return a.install_addons(co, [a.Target(inst, GAME)], build, **kw)


def _manifest(inst) -> dict:
    return json.loads((addons_dir(inst) / MANIFEST).read_text())


def _ironledger_entries(inst) -> list[str]:
    return sorted(n for n in os.listdir(addons_dir(inst)) if n.startswith("Ironledger_"))


def _staging(inst) -> list[str]:
    return sorted(n for n in os.listdir(addons_dir(inst)) if n.startswith(".Ironledger_"))


def _build_line(path: Path) -> list[str]:
    return [ln for ln in path.read_text().splitlines() if ln.startswith("## X-Ironledger-Build")]


def _skip_as_root():
    if os.geteuid() == 0:
        pytest.skip("a chmod denies nothing to root (R13)")


# ---- refusals ---------------------------------------------------------------------------------

def test_empty_checkout_installs_nothing_and_removes_nothing(tmp_path):
    """R3: a checkout with zero addons (or no addons/ at all) is refused before the game
    folder changes, so its Ironledger_ entries are not swept away as retired."""
    a = _a()
    co = tmp_path / "co"
    (co / "addons" / "Libs" / "LibStub").mkdir(parents=True)
    bare = tmp_path / "bare"
    bare.mkdir()
    inst = make_install(tmp_path / "wow", GAME, third_party=("Questie",),
                        stale=("Ironledger_Capture",))
    before = snapshot_tree(inst)
    for checkout in (co, bare):
        with pytest.raises(a.PackagingError):
            a.install_addons(checkout, [a.Target(inst, GAME)], B)
        assert snapshot_tree(inst) == before
    assert not (addons_dir(inst) / MANIFEST).exists()


def test_install_refuses_non_forever_target_before_writing_anything_to_any_install(tmp_path):
    """D2, R2: a target whose .flavor.info names another product, one with no .flavor.info
    and one that does not exist are each refused before anything is written to ANY target (the
    good one listed first included); the CLI exits 1."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    good = make_install(tmp_path, GAME)
    bad = make_install(tmp_path, "wowx", product="other", addons_dir=False)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.txt").write_text("a")
    nope = tmp_path / "nope"
    snaps = {p: snapshot_tree(p) for p in (good, bad, plain)}

    with pytest.raises(a.PackagingError) as e:
        a.install_addons(co, [a.Target(good, GAME), a.Target(bad, "wowx")], B)
    assert "declared product 'wowx' but the install's own .flavor.info says 'other'" in str(e.value)
    with pytest.raises(a.PackagingError) as e:
        a.install_addons(co, [a.Target(good, GAME), a.Target(plain, GAME)], B)
    assert "has no .flavor.info" in str(e.value)
    with pytest.raises(a.PackagingError) as e:
        a.install_addons(co, [a.Target(good, GAME), a.Target(nope, GAME)], B)
    assert str(nope) in str(e.value)

    assert {p: snapshot_tree(p) for p in snaps} == snaps
    assert not (bad / "Interface").exists() and not (plain / "Interface").exists()
    assert not nope.exists()
    rc = a.main(["install", "--install", str(bad)], cfg=installs_cfg((good, GAME)), checkout=co,
                revision=fake_revision(), now=fixed_now())
    assert rc == 1
    assert snapshot_tree(good) == snaps[good]


# ---- resolve_targets --------------------------------------------------------------------------

def test_install_dash_dash_install_names_one_and_ignores_the_other_declared(tmp_path):
    """D2: without --install every declared source is a target, in order; --install names
    exactly one, and the other declared install is not touched."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    one = make_install(tmp_path / "one", GAME)
    two = make_install(tmp_path / "two", GAME)
    cfg = installs_cfg((one, GAME), (two, GAME))
    assert a.resolve_targets(cfg) == [a.Target(one, GAME), a.Target(two, GAME)]
    assert a.resolve_targets(cfg, one) == [a.Target(one, GAME)]
    before = snapshot_tree(two)
    rc = a.main(["install", "--install", str(one)], cfg=cfg, checkout=co,
                revision=fake_revision(), now=fixed_now())
    assert rc == 0
    assert _ironledger_entries(one) == list(ADDONS)
    assert (addons_dir(one) / MANIFEST).is_file()
    assert snapshot_tree(two) == before


def test_wow_install_root_remaps_declared_installs(tmp_path, monkeypatch):
    """D2: a declared install resolves through resolved_install, WOW_INSTALL_ROOT
    included; the declared path is never created."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    mounts = tmp_path / "mounts"
    monkeypatch.setenv("WOW_INSTALL_ROOT", str(mounts))
    make_install(mounts, GAME)
    cfg = {"installs": [{"product": GAME, "path": "/nonexistent/declared"}]}
    assert a.resolve_targets(cfg) == [a.Target(mounts / GAME, GAME)]
    rc = a.main(["install"], cfg=cfg, checkout=co, revision=fake_revision(), now=fixed_now())
    assert rc == 0
    assert (mounts / GAME / "Interface" / "AddOns" / "Ironledger_Walk").is_dir()
    assert not Path("/nonexistent/declared").exists()


def test_resolve_targets_install_flag_unknown_product_refused(tmp_path):
    """D2: an undeclared --install folder takes its product from its own .flavor.info only
    when that is a Forever product; otherwise it is refused, naming what it found."""
    a = _a()
    forever = make_install(tmp_path, "f", product=GAME)
    assert a.resolve_targets({}, forever) == [a.Target(forever, GAME)]
    inst = make_install(tmp_path, "x", product="notaproduct")
    with pytest.raises(a.PackagingError) as e:
        a.resolve_targets({}, inst)
    assert "notaproduct" in str(e.value)


def test_resolve_targets_no_installs_no_install_is_an_error(tmp_path, capsys):
    """D2: no declared source and no --install is an error: PackagingError, the CLI exits 1
    with a message, and nothing is written."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    before = snapshot_tree(co)
    for cfg in ({}, {"installs": []}):
        with pytest.raises(a.PackagingError):
            a.resolve_targets(cfg)
        assert a.main(["install"], cfg=cfg, checkout=co, revision=fake_revision(),
                      now=fixed_now()) == 1
        assert capsys.readouterr().err.strip()
    assert snapshot_tree(co) == before


# ---- copy install -----------------------------------------------------------------------------

def test_install_copy_places_built_addons_manifest_and_touches_nothing_else(tmp_path):
    """D2, D3, D5: the four built addons are real folders carrying the build line, the
    manifest is exact, a file named Ironledger_* is swept as retired, and third-party addons,
    prefix lookalikes and WTF (SavedVariables included) are untouched, by a copy install and by a
    link install after it."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    lookalikes = ("Questie", "Bartender4", "Bagnon", "ironledger_lower", "Ironledger",
                  "IronledgerX_Foo", "MyIronledger_Foo")
    inst = make_install(tmp_path / "wow", GAME, third_party=lookalikes)
    ad = addons_dir(inst)
    (ad / "Ironledger.txt").write_text("not ours")
    (ad / "Ironledger_Notes.txt").write_text("ours by name")
    sv = inst / "WTF" / "Account" / "ACCT" / "SavedVariables"
    (sv / "Ironledger_CaptureDB.lua").write_text("SV")
    kept = {n: snapshot_tree(ad / n) for n in lookalikes}
    wtf = snapshot_tree(inst / "WTF")

    results = a.install_addons(co, [a.Target(inst, GAME)], B, now=fixed_now())
    assert [(r.target, r.ok, r.error, r.addons) for r in results] == [
        (a.Target(inst, GAME), True, None, ADDONS)]
    assert set(os.listdir(ad)) == set(lookalikes) | {"Ironledger.txt", MANIFEST} | set(ADDONS)
    for name in ADDONS:
        assert (ad / name).is_dir() and not (ad / name).is_symlink()
        assert _build_line(ad / name / f"{name}.toc") == [f"## X-Ironledger-Build: {B}"]
    assert _staging(inst) == []
    assert _manifest(inst) == {"build": B, "mode": "copy", "checkout": str(co.resolve()),
                               "installed_at": NOON, "addons": list(ADDONS)}
    assert {n: snapshot_tree(ad / n) for n in lookalikes} == kept
    assert (ad / "Ironledger.txt").read_text() == "not ours"
    assert snapshot_tree(inst / "WTF") == wtf

    a.install_addons(co, [a.Target(inst, GAME)], B, link=True, now=fixed_now())
    assert {n: snapshot_tree(ad / n) for n in lookalikes} == kept
    assert (ad / "Ironledger.txt").read_text() == "not ours"
    assert snapshot_tree(inst / "WTF") == wtf


def test_install_creates_missing_interface_addons_folder(tmp_path):
    """D2: an install with no Interface/AddOns gets one."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME, addons_dir=False)
    _install(co, inst)
    for name in ADDONS:
        assert (addons_dir(inst) / name).is_dir() and not (addons_dir(inst) / name).is_symlink()
    assert (addons_dir(inst) / "Ironledger_Walk" / "Ironledger_Walk.toc").is_file()
    assert (addons_dir(inst) / MANIFEST).is_file()


def test_reinstall_is_idempotent_and_changes_only_manifest_time_and_build(tmp_path):
    """D5: the same install twice leaves AddOns identical; a later run of the same build
    changes only installed_at; a new build changes every build line and the manifest's build."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst, now=fixed_now())
    snap1 = snapshot_tree(addons_dir(inst))
    m1 = _manifest(inst)
    _install(co, inst, now=fixed_now())
    assert snapshot_tree(addons_dir(inst)) == snap1

    _install(co, inst, now=fixed_now("2026-12-09T12:30:00+00:00"))
    snap2 = snapshot_tree(addons_dir(inst))
    assert {k: v for k, v in snap2.items() if k != MANIFEST} == {
        k: v for k, v in snap1.items() if k != MANIFEST}
    m2 = _manifest(inst)
    assert {k: v for k, v in m2.items() if k != "installed_at"} == {
        k: v for k, v in m1.items() if k != "installed_at"}
    assert m2["installed_at"] == "2026-12-09T12:30:00Z"

    _install(co, inst, "0.1.0+def5678", now=fixed_now("2026-12-09T12:30:00+00:00"))
    for name in ADDONS:
        assert _build_line(addons_dir(inst) / name / f"{name}.toc") == [
            "## X-Ironledger-Build: 0.1.0+def5678"]
    assert _manifest(inst)["build"] == "0.1.0+def5678"
    assert _manifest(inst)["installed_at"] == "2026-12-09T12:30:00Z"
    assert _staging(inst) == []


def test_install_removes_retired_ironledger_entries_and_keeps_lookalikes(tmp_path):
    """D3, R6, R7: every entry named Ironledger_* the checkout does not install (folder, plain
    file, dangling link, link to a folder elsewhere, a checkout folder with no toc of its own) is
    removed; removing a link never touches its target; lookalike names stay."""
    co = make_checkout(tmp_path / "co")
    (co / "addons" / "Ironledger_Foo").mkdir()
    (co / "addons" / "Ironledger_Foo" / "x.lua").write_text("x")
    lookalikes = ("Ironledger", "IronledgerLike", "ironledger_lower", "MyIronledger_X")
    inst = make_install(tmp_path / "wow", GAME, third_party=(),
                        stale=("Ironledger_Retired", "Ironledger_Foo"))
    ad = addons_dir(inst)
    for n in lookalikes:
        (ad / n).mkdir()
        (ad / n / "keep.txt").write_text(n)
    (ad / "Ironledger_Old.txt").write_text("old")
    os.symlink(tmp_path / "gone", ad / "Ironledger_OldLink")
    ext = tmp_path / "elsewhere" / "Ironledger_Linked"
    ext.mkdir(parents=True)
    (ext / "data.txt").write_text("keep me")
    (ext / "keep.lua").write_text("-- keep")
    os.symlink(ext, ad / "Ironledger_Linked")

    results = _install(co, inst)
    assert results[0].ok and results[0].addons == ADDONS
    for gone in ("Ironledger_Retired", "Ironledger_Foo", "Ironledger_Old.txt",
                 "Ironledger_OldLink", "Ironledger_Linked"):
        assert not os.path.lexists(ad / gone), gone
    assert _ironledger_entries(inst) == list(ADDONS)
    for n in lookalikes:
        assert (ad / n / "keep.txt").read_text() == n
    assert (ext / "data.txt").read_text() == "keep me"
    assert (ext / "keep.lua").read_text() == "-- keep"
    assert not os.path.lexists(tmp_path / "gone")


def test_install_cleans_leftover_staging_folders(tmp_path):
    """R6: dot-prefixed staging entries a crashed run left behind are removed."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    ad = addons_dir(inst)
    (ad / ".Ironledger_Walk.new").mkdir()
    (ad / ".Ironledger_Walk.new" / "partial.lua").write_text("p")
    (ad / ".Ironledger_Walk.old").mkdir()
    (ad / ".Ironledger_Walk.old" / "x.lua").write_text("x")
    _install(co, inst)
    assert not os.path.lexists(ad / ".Ironledger_Walk.new")
    assert not os.path.lexists(ad / ".Ironledger_Walk.old")
    assert (ad / "Ironledger_Walk" / "Ironledger_Walk.toc").is_file()
    assert (ad / "Ironledger_Walk" / "Ironledger_Walk.lua").is_file()


def test_install_replaces_regular_file_and_dangling_link_in_destination(tmp_path):
    """D5: a plain file and a dangling link (the repository move) in an addon's place are
    replaced, by a copy install and by a link install."""
    co = make_checkout(tmp_path / "co")
    for mode, link in (("copy", False), ("link", True)):
        inst = make_install(tmp_path / mode, GAME)
        ad = addons_dir(inst)
        (ad / "Ironledger_Walk").write_text("a file")
        os.symlink(tmp_path / "moved" / "Ironledger_Capture", ad / "Ironledger_Capture")
        results = _install(co, inst, link=link)
        assert results[0].ok, results[0].error
        for name in ("Ironledger_Walk", "Ironledger_Capture"):
            if link:
                assert (ad / name).is_symlink() and (ad / name).resolve().is_dir()
            else:
                assert (ad / name).is_dir() and not (ad / name).is_symlink()
                assert (ad / name / f"{name}.toc").is_file()


def test_install_writes_manifest_last_with_exact_keys(tmp_path):
    """D5: the manifest has exactly the five keys, the checkout as its resolved absolute
    path, the time in UTC with a trailing Z, and survives a second install (never swept)."""
    co = make_checkout(tmp_path / "my repo")
    inst = make_install(tmp_path, GAME)
    _install(co, inst, now=fixed_now())
    path = addons_dir(inst) / MANIFEST
    assert json.loads(path.read_text()) == {
        "build": B, "mode": "copy", "checkout": str((tmp_path / "my repo").resolve()),
        "installed_at": NOON, "addons": list(ADDONS)}
    _install(co, inst, now=fixed_now())
    assert path.is_file()


def test_manifest_is_ignored_names_and_survives_a_second_install_in_another_install(tmp_path):
    """D5, D7: each install keeps its own manifest: a copy install in one and a link install
    in another record their own mode, build and addons."""
    co = make_checkout(tmp_path / "co")
    one = make_install(tmp_path / "one", GAME)
    two = make_install(tmp_path / "two", GAME)
    _install(co, one, "0.1.0+aaa1111")
    _install(co, two, "0.1.0+bbb2222", link=True)
    m1, m2 = _manifest(one), _manifest(two)
    assert (m1["mode"], m1["build"], m1["addons"]) == ("copy", "0.1.0+aaa1111", list(ADDONS))
    assert (m2["mode"], m2["build"], m2["addons"]) == ("link", "0.1.0+bbb2222", list(ADDONS))


# ---- failures during an install ---------------------------------------------------------------

def test_failed_swap_of_one_addon_leaves_the_old_addon_and_no_partial_state(tmp_path, monkeypatch):
    """D5, R2, R14: a swap that fails for one addon leaves that addon's old folder whole, no
    staging entry, the old manifest bytes and the retired entry; the result is ok=False naming
    the addon. Addons swapped before it are whole new builds; the one after it is untouched."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    ad = addons_dir(inst)
    _install(co, inst, "0.1.0+aaa1111")
    m1 = (ad / MANIFEST).read_bytes()
    for name in ADDONS:
        (ad / name / "old.lua").write_text("old")
    (ad / "Ironledger_Retired").mkdir()
    (ad / "Ironledger_Retired" / "old.txt").write_text("old")
    walk = snapshot_tree(ad / "Ironledger_Walk")

    failed = fail_on_dest(monkeypatch, "Ironledger_Professions", parent=ad)
    results = a.install_addons(co, [a.Target(inst, GAME)], "0.1.0+bbb2222")
    assert failed
    assert results[0].ok is False
    assert "Ironledger_Professions" in results[0].error
    prof = ad / "Ironledger_Professions"
    assert (prof / "old.lua").read_text() == "old"
    assert _build_line(prof / "Ironledger_Professions.toc") == ["## X-Ironledger-Build: 0.1.0+aaa1111"]
    assert _staging(inst) == []
    assert not any(n.startswith("Ironledger_Professions.") for n in os.listdir(ad))
    assert (ad / MANIFEST).read_bytes() == m1
    assert (ad / "Ironledger_Retired" / "old.txt").is_file()
    for name in ("Ironledger_Capture", "Ironledger_Market"):
        assert not (ad / name / "old.lua").exists()
        assert _build_line(ad / name / f"{name}.toc") == ["## X-Ironledger-Build: 0.1.0+bbb2222"]
    assert snapshot_tree(ad / "Ironledger_Walk") == walk


def test_copy_failure_on_rename_back_restores_old_when_new_cannot_be_placed(tmp_path, monkeypatch):
    """D5: when the staged new folder cannot be renamed into place, the old addon is back
    where it was."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    ad = addons_dir(inst)
    _install(co, inst, "0.1.0+aaa1111")
    (ad / "Ironledger_Capture" / "old.txt").write_text("old")
    failed = fail_on_dest(monkeypatch, src_name=".Ironledger_Capture.new", parent=ad)
    results = _install(co, inst, "0.1.0+bbb2222")
    assert failed
    assert results[0].ok is False
    assert (ad / "Ironledger_Capture" / "old.txt").read_text() == "old"
    assert _build_line(ad / "Ironledger_Capture" / "Ironledger_Capture.toc") == [
        "## X-Ironledger-Build: 0.1.0+aaa1111"]


def test_install_failed_target_writes_no_manifest(tmp_path, monkeypatch):
    """D5: a target whose install failed gets no manifest (a fresh one has none after)."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    fail_on_dest(monkeypatch, "Ironledger_Professions", parent=addons_dir(inst))
    results = _install(co, inst)
    assert results[0].ok is False
    assert not (addons_dir(inst) / MANIFEST).exists()


def test_install_one_bad_target_does_not_block_the_good_one(tmp_path):
    """R2: a failure during one target's install (a read-only AddOns) is that target's
    ok=False; the other target still installs; the CLI exits 1."""
    _skip_as_root()
    a = _a()
    co = make_checkout(tmp_path / "co")
    good = make_install(tmp_path / "good", GAME)
    bad = make_install(tmp_path / "bad", GAME)
    before = snapshot_tree(bad)
    with read_only(addons_dir(bad)):
        results = a.install_addons(co, [a.Target(good, GAME), a.Target(bad, GAME)], B)
        assert [r.ok for r in results] == [True, False]
        assert results[0].addons == ADDONS and _ironledger_entries(good) == list(ADDONS)
        assert results[1].error
        assert snapshot_tree(bad) == before
        rc = a.main(["install"], cfg=installs_cfg((good, GAME), (bad, GAME)), checkout=co,
                    revision=fake_revision(), now=fixed_now())
        assert rc == 1
        assert snapshot_tree(bad) == before


def test_install_into_readonly_addons_folder_reports_failure_others_continue(tmp_path):
    """R2, R13: a read-only AddOns (listed first) fails with an error naming its install, its
    existing entries unchanged; the writable target after it installs; the CLI exits 1."""
    _skip_as_root()
    a = _a()
    co = make_checkout(tmp_path / "co")
    ro = make_install(tmp_path / "ro", GAME, stale=("Ironledger_Capture",))
    rw = make_install(tmp_path / "rw", GAME)
    before = snapshot_tree(ro)
    with read_only(addons_dir(ro)):
        results = a.install_addons(co, [a.Target(ro, GAME), a.Target(rw, GAME)], B)
        assert [r.ok for r in results] == [False, True]
        assert results[0].error and str(ro) in results[0].error
        assert snapshot_tree(ro) == before
        assert _ironledger_entries(rw) == list(ADDONS)
        rc = a.main(["install"], cfg=installs_cfg((ro, GAME), (rw, GAME)), checkout=co,
                    revision=fake_revision(), now=fixed_now())
        assert rc == 1


def test_swap_replaces_a_link_without_following_it(tmp_path):
    """D5: a copy install over a link replaces the link with a real folder and writes nothing
    through it into the checkout."""
    co = make_checkout(tmp_path / "co", extra_files={"Ironledger_Walk/HostSteps.lua": "-- steps"})
    inst = make_install(tmp_path, GAME)
    os.symlink(co / "addons" / "Ironledger_Walk", addons_dir(inst) / "Ironledger_Walk")
    before = snapshot_tree(co / "addons")
    _install(co, inst)
    walk = addons_dir(inst) / "Ironledger_Walk"
    assert walk.is_dir() and not walk.is_symlink()
    assert snapshot_tree(co / "addons") == before
    assert (co / "addons" / "Ironledger_Walk" / "HostSteps.lua").is_file()


# ---- generated files (D5 carry, D6) -----------------------------------------------------------

def test_generated_files_are_carried_across_a_reinstall(tmp_path):
    """D5: the installed RouteData.lua and HostSteps.lua (a zero-byte one too) survive a
    reinstall byte for byte, and are never part of the build."""
    co = make_checkout(tmp_path / "co", extra_files={
        "Ironledger_Professions/RouteData.lua": "-- checkout route",
        "Ironledger_Walk/HostSteps.lua": "-- checkout steps"})
    inst = make_install(tmp_path, GAME)
    _install(co, inst, "0.1.0+aaa1111")
    ad = addons_dir(inst)
    (ad / "Ironledger_Professions" / "RouteData.lua").write_text("-- game route")
    (ad / "Ironledger_Walk" / "HostSteps.lua").write_bytes(b"")
    _install(co, inst, "0.1.0+bbb2222")
    assert (ad / "Ironledger_Professions" / "RouteData.lua").read_text() == "-- game route"
    assert (ad / "Ironledger_Walk" / "HostSteps.lua").is_file()
    assert (ad / "Ironledger_Walk" / "HostSteps.lua").read_bytes() == b""
    built = co / "build" / "addons"
    assert not (built / "Ironledger_Professions" / "RouteData.lua").exists()
    assert not (built / "Ironledger_Walk" / "HostSteps.lua").exists()
    assert (built / "Ironledger_Walk" / "Ironledger_Walk.toc").is_file()


def test_first_copy_install_takes_generated_files_from_checkout_when_game_has_none(tmp_path):
    """D6, R8: the installed copy wins; the checkout's fills a gap; with neither, no file is
    invented. The checkout's own files are left as they are."""
    a = _a()
    co = make_checkout(tmp_path / "co", extra_files={
        "Ironledger_Professions/RouteData.lua": "CHECKOUT",
        "Ironledger_Walk/HostSteps.lua": "CHECKOUT-W"})
    one = make_install(tmp_path / "one", GAME)
    (addons_dir(one) / "Ironledger_Professions").mkdir()
    (addons_dir(one) / "Ironledger_Professions" / "RouteData.lua").write_text("GAME")
    two = make_install(tmp_path / "two", GAME)
    results = a.install_addons(co, [a.Target(one, GAME), a.Target(two, GAME)], B)
    assert [r.ok for r in results] == [True, True]
    assert (addons_dir(one) / "Ironledger_Professions" / "RouteData.lua").read_text() == "GAME"
    assert (addons_dir(one) / "Ironledger_Walk" / "HostSteps.lua").read_text() == "CHECKOUT-W"
    assert (addons_dir(two) / "Ironledger_Professions" / "RouteData.lua").read_text() == "CHECKOUT"
    assert (addons_dir(two) / "Ironledger_Walk" / "HostSteps.lua").read_text() == "CHECKOUT-W"
    assert (co / "addons" / "Ironledger_Professions" / "RouteData.lua").read_text() == "CHECKOUT"
    assert (co / "addons" / "Ironledger_Walk" / "HostSteps.lua").read_text() == "CHECKOUT-W"
    assert not (co / "build" / "addons" / "Ironledger_Professions" / "RouteData.lua").exists()
    assert not (co / "build" / "addons" / "Ironledger_Walk" / "HostSteps.lua").exists()

    bare = make_checkout(tmp_path / "bare")
    three = make_install(tmp_path / "three", GAME)
    _install(bare, three)
    assert not (addons_dir(three) / "Ironledger_Professions" / "RouteData.lua").exists()
    assert not (addons_dir(three) / "Ironledger_Walk" / "HostSteps.lua").exists()


def test_carry_from_old_link_install_uses_the_checkout_folder_content(tmp_path):
    """R8: after a link install, the file the ingest wrote through the link (into the
    checkout) is carried into the copy, as a regular file."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst, link=True)
    (co / "addons" / "Ironledger_Professions" / "RouteData.lua").write_text("-- ingest wrote this")
    _install(co, inst)
    route = addons_dir(inst) / "Ironledger_Professions" / "RouteData.lua"
    assert route.read_text() == "-- ingest wrote this"
    assert not route.is_symlink() and not route.parent.is_symlink()


def test_generated_file_is_not_deleted_by_a_failed_swap(tmp_path, monkeypatch):
    """D5: a failed swap of Ironledger_Professions keeps its RouteData.lua."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst, "0.1.0+aaa1111")
    route = addons_dir(inst) / "Ironledger_Professions" / "RouteData.lua"
    route.write_text("-- game route")
    fail_on_dest(monkeypatch, "Ironledger_Professions", parent=addons_dir(inst))
    results = _install(co, inst, "0.1.0+bbb2222")
    assert results[0].ok is False
    assert route.read_text() == "-- game route"


def test_only_the_two_generated_files_are_carried(tmp_path):
    """R8: only each addon's own generated file is carried; other files the game folder held
    in an installed addon, and another addon's generated name, are not."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst, "0.1.0+aaa1111")
    walk = addons_dir(inst) / "Ironledger_Walk"
    (walk / "HostSteps.lua").write_text("H")
    (walk / "junk.txt").write_text("J")
    (walk / "RouteData.lua").write_text("stray")
    _install(co, inst, "0.1.0+bbb2222")
    assert (walk / "HostSteps.lua").read_text() == "H"
    assert not (walk / "junk.txt").exists()
    assert not (walk / "RouteData.lua").exists()


def test_generated_carry_from_dangling_old_link_does_not_crash(tmp_path):
    """R8: a dangling old link carries nothing and does not crash; the checkout's file fills
    the gap."""
    co = make_checkout(tmp_path / "co", extra_files={"Ironledger_Professions/RouteData.lua": "C"})
    inst = make_install(tmp_path, GAME)
    os.symlink(tmp_path / "missing", addons_dir(inst) / "Ironledger_Professions")
    results = _install(co, inst)
    assert results[0].ok is True
    assert (addons_dir(inst) / "Ironledger_Professions" / "RouteData.lua").read_text() == "C"


# ---- link install (D7) ------------------------------------------------------------------------

def test_link_mode_makes_absolute_links_and_manifest_mode_link(tmp_path):
    """D7, R9: --link makes each addon an absolute link to the checkout's folder, records
    mode link with the build id, builds nothing, stamps no checkout toc, retires stale entries
    and leaves third-party addons alone."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path / "wow", GAME, third_party=("Questie",), stale=("Ironledger_Old",))
    ad = addons_dir(inst)
    questie = snapshot_tree(ad / "Questie")
    rc = a.main(["install", "--link", "--install", str(inst)], cfg=installs_cfg((inst, GAME)),
                checkout=co, revision=fake_revision(), now=fixed_now())
    assert rc == 0
    for name in ADDONS:
        target = os.readlink(ad / name)
        assert os.path.isabs(target)
        assert target == str(co.resolve() / "addons" / name)
        assert os.path.isdir(ad / name)
    assert _manifest(inst) == {"build": B, "mode": "link", "checkout": str(co.resolve()),
                               "installed_at": NOON, "addons": list(ADDONS)}
    assert snapshot_tree(ad / "Questie") == questie
    assert not os.path.lexists(ad / "Ironledger_Old")
    for name in ADDONS:
        assert _build_line(co / "addons" / name / f"{name}.toc") == []
    assert not (co / "build" / "addons").exists()


def test_link_after_checkout_move_repairs_every_link(tmp_path):
    """D7, D8: after the checkout moves every link is broken; a link install from the new
    place repairs all of them and records the new checkout."""
    a = _a()
    old = make_checkout(tmp_path / "old" / "co")
    inst = make_install(tmp_path / "wow", GAME)
    target = a.Target(inst, GAME)
    a.install_addons(old, [target], B, link=True)
    (tmp_path / "new").mkdir()
    new = tmp_path / "new" / "co"
    shutil.move(str(old), str(new))
    before = a.status_of(new, target, B)
    assert before.broken_links == ADDONS
    assert before.ok is False
    a.install_addons(new, [target], B, link=True)
    for name in ADDONS:
        assert os.readlink(addons_dir(inst) / name).startswith(str(new.resolve() / "addons"))
    assert _manifest(inst)["checkout"] == str(new.resolve())
    after = a.status_of(new, target, B)
    assert after.broken_links == ()
    assert after.ok is True


def test_link_install_does_not_leave_old_copy_directories_behind(tmp_path):
    """D7: a link install over a copy install leaves only the links: no staging entry, no
    copied folder."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst)
    _install(co, inst, link=True)
    for name in ADDONS:
        assert (addons_dir(inst) / name).is_symlink()
    assert _staging(inst) == []
    assert _ironledger_entries(inst) == list(ADDONS)


def test_copy_after_link_never_writes_through_the_old_link(tmp_path):
    """D5: a copy install over a link install changes nothing in the checkout's addons/."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst, link=True)
    before = snapshot_tree(co / "addons")
    _install(co, inst)
    assert snapshot_tree(co / "addons") == before
    for name in ADDONS:
        assert (addons_dir(inst) / name).is_dir() and not (addons_dir(inst) / name).is_symlink()
    assert _manifest(inst)["mode"] == "copy"


def test_link_after_copy_replaces_dirs_with_absolute_links_and_keeps_game_generated_files_safe(tmp_path):
    """D7, R8: a link install over a copy replaces each folder with an absolute link; a
    generated file only the installed copy held is first copied into the checkout's folder."""
    co = make_checkout(tmp_path / "co")
    inst = make_install(tmp_path, GAME)
    _install(co, inst)
    (addons_dir(inst) / "Ironledger_Professions" / "RouteData.lua").write_text("GAME")
    _install(co, inst, link=True)
    for name in ADDONS:
        assert (addons_dir(inst) / name).is_symlink()
        assert os.readlink(addons_dir(inst) / name) == str(co.resolve() / "addons" / name)
    assert (co / "addons" / "Ironledger_Professions" / "RouteData.lua").read_text() == "GAME"
    assert _manifest(inst)["mode"] == "link"


def test_paths_with_spaces_and_non_ascii(tmp_path):
    """D5, D7: a checkout and an install whose paths hold spaces and non-ASCII letters
    install and report sound in both modes."""
    a = _a()
    co = make_checkout(tmp_path / "My Repo é")
    inst = make_install(tmp_path / "Wow Ünï", "_forever_")
    target = a.Target(inst, GAME)
    for link in (False, True):
        results = a.install_addons(co, [target], B, link=link)
        assert results[0].ok is True, results[0].error
        assert _manifest(inst)["checkout"] == str(co.resolve())
        assert a.status_of(co, target, B).ok is True
