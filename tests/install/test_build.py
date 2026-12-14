"""Specs (Ironledger ADR 0735 D1, D3, D4): the build id, addon discovery and the build into
`build/addons/`.

  build_id(version, commit, dirty) -> str             pure; '+unknown' when there is no commit
  discover_addons(checkout) -> list[str]             addons/Ironledger_<Job>/ holding its own toc
  build_addons(checkout, build, out=None) -> Path    links resolved, *.md dropped, generated files
                                                     dropped, one '## X-Ironledger-Build' toc line

`ironledger_addons.install` is
imported inside each test, so a missing feature reds each test, never the collection.
Hermetic: every checkout and install is built under tmp_path; git never runs.
"""
from __future__ import annotations

import hashlib
import importlib
import os
import time

import pytest

from tests.install_fixtures import (ADDONS, MARKET_LIBSTUB, SHARED_LIBSTUB,
                                                     addons_dir, make_checkout, make_install,
                                                     snapshot_tree, toc_text)
from tests.suite_defaults import GAME

B = "0.1.0+abc1234"
LINE = "## X-Ironledger-Build: "


def _a():
    return importlib.import_module("ironledger_addons.install")


def _build_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith(LINE.rstrip(" "))]


def _all_paths(root):
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            yield os.path.join(dirpath, name)


# ---- build_id ---------------------------------------------------------------------------------

def test_build_line_is_pure_and_exact():
    """D4: '<version>+<short commit>', '.dirty' when addons/ holds uncommitted changes, and
    '+unknown' (never 'None') when there is no commit (R1), dirty ignored then."""
    a = _a()
    assert a.build_id("0.1.0", "abc1234", False) == "0.1.0+abc1234"
    assert a.build_id("0.1.0", "abc1234", True) == "0.1.0+abc1234.dirty"
    assert a.build_id("1.2.3", "0000000", False) == "1.2.3+0000000"
    assert a.build_id("0.1.0", None, False) == "0.1.0+unknown"
    assert a.build_id("0.1.0", None, True) == "0.1.0+unknown"
    assert a.build_id("0.1.0", "", False) == "0.1.0+unknown"
    assert "None" not in a.build_id("0.1.0", None, True)


# ---- discover_addons --------------------------------------------------------------------------

def test_discover_addons_excludes_libs_and_non_addons(tmp_path):
    """D3: an addon is addons/Ironledger_<Job>/ holding Ironledger_<Job>.toc; Libs, a toc of
    another name, an empty folder, a third-party folder, a plain file and a lower-case lookalike
    are not."""
    co = make_checkout(tmp_path / "co", addons=("Ironledger_Walk", "Ironledger_Capture"))
    base = co / "addons"
    (base / "Ironledger_Broken").mkdir()
    (base / "Ironledger_Broken" / "Other.toc").write_text("## Title: x\n")
    (base / "Ironledger_Empty").mkdir()
    (base / "Third").mkdir()
    (base / "Third" / "Third.toc").write_text("## Title: Third\n")
    (base / "Ironledger_File").write_text("not a folder")
    (base / "ironledger_lower").mkdir()
    (base / "ironledger_lower" / "ironledger_lower.toc").write_text("## Title: l\n")
    assert _a().discover_addons(co) == ["Ironledger_Capture", "Ironledger_Walk"]


def test_discover_addons_missing_addons_dir_raises(tmp_path):
    """R3: a checkout with no addons/ is refused, naming the folder."""
    a = _a()
    co = tmp_path / "co"
    co.mkdir()
    with pytest.raises(a.PackagingError) as e:
        a.discover_addons(co)
    assert str(co / "addons") in str(e.value)


# ---- build_addons -----------------------------------------------------------------------------

def test_build_resolves_links_drops_md_and_adds_exactly_one_toc_line(tmp_path):
    """D4: each addon is built with its Libs link resolved to real files (the Market keeps
    its own copy), no *.md file, no link anywhere, and the toc gains exactly one build line
    right after its header lines, every other line as it was."""
    co = make_checkout(tmp_path / "co")
    out = _a().build_addons(co, B, tmp_path / "build")
    assert out == tmp_path / "build"
    assert sorted(p.name for p in out.iterdir()) == list(ADDONS)
    for name in ("Ironledger_Capture", "Ironledger_Walk"):
        libs = out / name / "Libs"
        assert not libs.is_symlink() and libs.is_dir()
        assert (libs / "LibStub" / "LibStub.lua").read_bytes() == (
            co / "addons" / "Libs" / "LibStub" / "LibStub.lua").read_bytes()
        assert (libs / "LibStub" / "LibStub.lua").read_text() == SHARED_LIBSTUB
    assert (out / "Ironledger_Market" / "Libs" / "LibStub" / "LibStub.lua").read_text() == MARKET_LIBSTUB
    for p in _all_paths(out):
        assert not os.path.islink(p), p
        assert not p.endswith(".md"), p
    for name in ADDONS:
        text = (out / name / f"{name}.toc").read_text()
        assert text == (f"## Interface: 16001\n## Title: {name}\n## Version: 4.16.0\n"
                        f"## X-Ironledger-Build: {B}\n\n{name}.lua\n")
        assert _build_lines(text) == [f"{LINE}{B}"]
        assert text.count("## Version: 4.16.0") == 1


def test_build_does_not_modify_the_checkout(tmp_path):
    """D4: the build never writes under addons/ (tocs unstamped, links still links), lands
    in build/addons/ by default, and is rebuilt from scratch: a stale built addon and a stale
    file in a built addon are gone (R16)."""
    co = make_checkout(tmp_path / "co")
    before = snapshot_tree(co / "addons")
    stale = co / "build" / "addons"
    (stale / "Ironledger_Gone").mkdir(parents=True)
    (stale / "Ironledger_Gone" / "x.lua").write_text("x")
    (stale / "Ironledger_Walk").mkdir(parents=True)
    (stale / "Ironledger_Walk" / "stale.txt").write_text("s")
    out = _a().build_addons(co, B)
    assert out == co / "build" / "addons"
    assert snapshot_tree(co / "addons") == before
    assert os.readlink(co / "addons" / "Ironledger_Capture" / "Libs") == "../Libs"
    assert _build_lines((co / "addons" / "Ironledger_Walk" / "Ironledger_Walk.toc").read_text()) == []
    assert not (out / "Ironledger_Gone").exists()
    assert not (out / "Ironledger_Walk" / "stale.txt").exists()
    assert (out / "Ironledger_Walk" / "Ironledger_Walk.toc").is_file()


def test_build_twice_is_idempotent_and_does_not_stack_toc_lines(tmp_path):
    """D4, R16: a second build replaces the first: one build line (the new one), a file added
    in the checkout appears, a file deleted from it is gone; a toc that already carries a build
    line has it replaced, never duplicated."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    build = tmp_path / "build"
    a.build_addons(co, "0.1.0+aaa1111", build)
    walk = co / "addons" / "Ironledger_Walk"
    (walk / "Extra.lua").write_text("-- extra")
    (walk / "Ironledger_Walk.lua").unlink()
    cap_toc = co / "addons" / "Ironledger_Capture" / "Ironledger_Capture.toc"
    cap_toc.write_text("## Interface: 16001\n## X-Ironledger-Build: 0.0.1+old\n"
                       "## Title: Ironledger_Capture\n## Version: 4.16.0\n\nIronledger_Capture.lua\n")
    a.build_addons(co, "0.1.0+bbb2222", build)
    assert _build_lines((build / "Ironledger_Walk" / "Ironledger_Walk.toc").read_text()) == [
        f"{LINE}0.1.0+bbb2222"]
    assert (build / "Ironledger_Walk" / "Extra.lua").is_file()
    assert not (build / "Ironledger_Walk" / "Ironledger_Walk.lua").exists()
    cap = (build / "Ironledger_Capture" / "Ironledger_Capture.toc").read_text()
    assert _build_lines(cap) == [f"{LINE}0.1.0+bbb2222"]
    assert [ln for ln in cap.splitlines() if not ln.startswith("## X-Ironledger-Build")] == [
        "## Interface: 16001", "## Title: Ironledger_Capture", "## Version: 4.16.0", "",
        "Ironledger_Capture.lua"]


def test_build_fails_before_touching_any_install_when_a_link_is_broken(tmp_path):
    """D4, R4: a dangling Libs link in the checkout fails the whole install with an error
    naming the addon and the link, before anything in the game folder changes."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    libs = co / "addons" / "Ironledger_Walk" / "Libs"
    libs.unlink()
    os.symlink("../NoSuchLibs", libs)
    inst = make_install(tmp_path / "wow", GAME, stale=("Ironledger_Capture",))
    before = snapshot_tree(inst)
    with pytest.raises(a.PackagingError) as e:
        a.install_addons(co, [a.Target(inst, GAME)], B)
    assert "Ironledger_Walk" in str(e.value) and "Libs" in str(e.value)
    assert snapshot_tree(inst) == before
    assert not (addons_dir(inst) / ".ironledger-install.json").exists()


def test_build_drops_md_files_at_any_depth_keeps_lookalikes(tmp_path):
    """D4: *.md is dropped at any depth (also inside a linked library); a name that merely
    contains 'md' is kept."""
    co = make_checkout(tmp_path / "co")
    walk = co / "addons" / "Ironledger_Walk"
    (walk / "docs").mkdir()
    (walk / "docs" / "NOTES.md").write_text("n")
    (co / "addons" / "Libs" / "LibStub" / "README.md").write_text("r")
    for keep in ("notes.mdx", "readme.md.bak", "md", "Walks.lua"):
        (walk / keep).write_text(keep)
    out = _a().build_addons(co, B, tmp_path / "build")
    assert [p for p in _all_paths(out) if p.endswith(".md")] == []
    for keep in ("notes.mdx", "readme.md.bak", "md", "Walks.lua"):
        assert (out / "Ironledger_Walk" / keep).is_file(), keep
    assert (out / "Ironledger_Walk" / "Libs" / "LibStub" / "LibStub.lua").is_file()


def test_drops_uppercase_md(tmp_path):
    """R15: the *.md drop is case-insensitive."""
    co = make_checkout(tmp_path / "co")
    walk = co / "addons" / "Ironledger_Walk"
    (walk / "README.md").unlink()
    (walk / "README.MD").write_text("upper")
    (walk / "docs").mkdir()
    (walk / "docs" / "Guide.Md").write_text("mixed")
    out = _a().build_addons(co, B, tmp_path / "build")
    assert not (out / "Ironledger_Walk" / "README.MD").exists()
    assert not (out / "Ironledger_Walk" / "docs" / "Guide.Md").exists()
    assert (out / "Ironledger_Walk" / "Ironledger_Walk.lua").is_file()


def test_build_symlink_cycle_raises_not_hangs(tmp_path):
    """R4: a link cycle in an addon is a PackagingError naming the addon, promptly."""
    a = _a()
    co = make_checkout(tmp_path / "co")
    libs = co / "addons" / "Ironledger_Walk" / "Libs"
    libs.unlink()
    os.symlink(".", libs)
    start = time.monotonic()
    with pytest.raises(a.PackagingError) as e:
        a.build_addons(co, "x", tmp_path / "build")
    assert "Ironledger_Walk" in str(e.value)
    assert time.monotonic() - start < 5


def test_build_toc_crlf_no_trailing_newline_bom_latin1_survive(tmp_path):
    """D4: the toc is handled as bytes: CRLF stays CRLF (the added line too), a toc with no
    final newline gets the line on a line of its own, a BOM and a non-UTF-8 byte survive."""
    co = make_checkout(tmp_path / "co")
    base = co / "addons"
    (base / "Ironledger_Capture" / "Ironledger_Capture.toc").write_bytes(
        b"## Interface: 16001\r\n## Title: Ironledger_Capture\r\n## Version: 4.16.0\r\n\r\n"
        b"Ironledger_Capture.lua\r\n")
    (base / "Ironledger_Walk" / "Ironledger_Walk.toc").write_bytes(
        b"## Interface: 16001\n## Title: Ironledger_Walk\n## Version: 4.16.0\n\nIronledger_Walk.lua")
    (base / "Ironledger_Professions" / "Ironledger_Professions.toc").write_bytes(
        b"\xef\xbb\xbf## Interface: 16001\n## Title: Ironledger_Professions\n## Notes: caf\xe9\n"
        b"## Version: 4.16.0\n\nIronledger_Professions.lua\n")
    out = _a().build_addons(co, B, tmp_path / "build")
    line = f"## X-Ironledger-Build: {B}".encode()
    assert (out / "Ironledger_Capture" / "Ironledger_Capture.toc").read_bytes() == (
        b"## Interface: 16001\r\n## Title: Ironledger_Capture\r\n## Version: 4.16.0\r\n"
        + line + b"\r\n\r\nIronledger_Capture.lua\r\n")
    assert (out / "Ironledger_Walk" / "Ironledger_Walk.toc").read_bytes() == (
        b"## Interface: 16001\n## Title: Ironledger_Walk\n## Version: 4.16.0\n"
        + line + b"\n\nIronledger_Walk.lua")
    assert (out / "Ironledger_Professions" / "Ironledger_Professions.toc").read_bytes() == (
        b"\xef\xbb\xbf## Interface: 16001\n## Title: Ironledger_Professions\n## Notes: caf\xe9\n"
        b"## Version: 4.16.0\n" + line + b"\n\nIronledger_Professions.lua\n")


def test_build_toc_every_toc_in_addon_root_gets_the_line(tmp_path):
    """R5: every *.toc directly in the addon root gets the line; a nested library toc does
    not."""
    co = make_checkout(tmp_path / "co")
    (co / "addons" / "Ironledger_Walk" / "Ironledger_Walk_Mainline.toc").write_text(
        toc_text("Ironledger_Walk"))
    (co / "addons" / "Libs" / "LibStub" / "LibStub.toc").write_text("## Title: LibStub\n\nLibStub.lua\n")
    out = _a().build_addons(co, B, tmp_path / "build")
    walk = out / "Ironledger_Walk"
    assert _build_lines((walk / "Ironledger_Walk.toc").read_text()) == [f"{LINE}{B}"]
    assert _build_lines((walk / "Ironledger_Walk_Mainline.toc").read_text()) == [f"{LINE}{B}"]
    assert _build_lines((walk / "Libs" / "LibStub" / "LibStub.toc").read_text()) == []


def test_build_binary_and_zero_byte_files_preserved(tmp_path):
    """D4: a zero-byte file, a binary file and a non-UTF-8 Lua file are copied byte for
    byte."""
    co = make_checkout(tmp_path / "co")
    walk = co / "addons" / "Ironledger_Walk"
    files = {"empty.lua": b"", "blob.tga": bytes(range(256)), "Walks.lua": b"-- caf\xe9 \xff\n"}
    for name, body in files.items():
        (walk / name).write_bytes(body)
    out = _a().build_addons(co, B, tmp_path / "build")
    for name, body in files.items():
        built = (out / "Ironledger_Walk" / name).read_bytes()
        assert hashlib.sha256(built).hexdigest() == hashlib.sha256(body).hexdigest(), name


def test_build_excludes_generated_gitignored_files_includes_committed_bonus_suffix(tmp_path):
    """D4: RouteData.lua and HostSteps.lua are not part of the build; the committed
    BonusSuffix.lua and CurrencyCatalog.lua (PLAT-0014 D2) ship like any other file."""
    co = make_checkout(tmp_path / "co", extra_files={
        "Ironledger_Professions/RouteData.lua": "-- route",
        "Ironledger_Walk/HostSteps.lua": "-- steps",
        "Ironledger_Market/BonusSuffix.lua": "-- bonus",
        "Ironledger_Capture/CurrencyCatalog.lua": "-- catalog"})
    out = _a().build_addons(co, B, tmp_path / "build")
    assert not (out / "Ironledger_Professions" / "RouteData.lua").exists()
    assert not (out / "Ironledger_Walk" / "HostSteps.lua").exists()
    assert (out / "Ironledger_Market" / "BonusSuffix.lua").read_text() == "-- bonus"
    assert (out / "Ironledger_Capture" / "CurrencyCatalog.lua").read_text() == "-- catalog"
