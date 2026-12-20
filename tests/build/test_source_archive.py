"""Specs (#92, the operator's design B of 2026-12-20): a release, and the dev build, attach the
repository's source archive beside the player zip, for the repositories that pin this one (today
`ironledger`, PLAT-0005 D2.2) to download instead of cloning. The zip is unchanged (PLAT-0023 D2).

  git_archive(checkout, run=subprocess.run) -> bytes
      `git archive --format=tar.gz --prefix=ironledger-addons/ HEAD` of the checkout, with git's
      built-in gzip pinned (`tar.tar.gz.command=git archive gzip`), so no local setting changes the
      bytes and a rebuild of a commit gives the same ones.
  source_archive(checkout, dest, *, archive=git_archive) -> Path
      those bytes into `dest`, and `<dest>.sha256` beside it as `sha256sum` writes it, as the zip's is.
  main(["build", "--src", FILE], archive=...)
      also writes the source archive of the checkout into FILE.

`ironledger_addons.build` is imported inside each test, so a missing feature reds each test, never
the collection. Hermetic: the archive is injected and git never runs; the workflow and `.gitattributes`
specs read this checkout's own files.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib
import io
import re
import subprocess
import tarfile
from pathlib import Path

from tests.build_fixtures import fake_revision, make_checkout

REPO = Path(__file__).resolve().parents[2]
PREFIX = "ironledger-addons/"


def _a():
    return importlib.import_module("ironledger_addons.build")


def _tar(files: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    """A small tar.gz as git archive writes one: every member under `ironledger-addons/`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as t:
        for name, body in files.items():
            info = tarfile.TarInfo(PREFIX + name)
            info.size, info.mtime = len(body), 1_700_000_000
            t.addfile(info, io.BytesIO(body))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(PREFIX + name)
            info.type, info.linkname, info.mtime = tarfile.SYMTYPE, target, 1_700_000_000
            t.addfile(info)
    return gzip.compress(buf.getvalue(), mtime=0)


TAR = _tar({"addons/Libs/LibStub/LibStub.lua": b"-- stub\n",
            "tests/wow_addon_harness.py": b"# harness\n",
            "data/professions/guides/cooking/guide.json": b"{}\n"},
           {"addons/Ironledger_Capture/Libs": "../Libs"})


# ---- the archive ------------------------------------------------------------------------------

def test_the_archive_is_what_git_wrote(tmp_path):
    a = _a()
    dest = a.source_archive(tmp_path, tmp_path / "dist" / "ironledger-addons-0.4.0-src.tar.gz",
                            archive=lambda checkout: TAR)
    assert dest == tmp_path / "dist" / "ironledger-addons-0.4.0-src.tar.gz"
    assert dest.read_bytes() == TAR


def test_the_tar_comes_from_the_checkout_it_is_given(tmp_path):
    a = _a()
    seen = []
    a.source_archive(tmp_path / "co", tmp_path / "s.tar.gz",
                     archive=lambda checkout: seen.append(checkout) or TAR)
    assert seen == [tmp_path / "co"]


def test_the_sha256_sits_beside_it_as_the_zips_does(tmp_path):
    """The same `<hex>  <name>` line `sha256sum` writes, and the zip's `.sha256` carries."""
    a = _a()
    dest = a.source_archive(tmp_path, tmp_path / "ironledger-addons-0.4.0-src.tar.gz",
                            archive=lambda c: TAR)
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    assert (tmp_path / "ironledger-addons-0.4.0-src.tar.gz.sha256").read_text(encoding="utf-8") \
        == f"{digest}  ironledger-addons-0.4.0-src.tar.gz\n"


def test_an_archive_already_there_is_replaced(tmp_path):
    a = _a()
    dest = tmp_path / "s.tar.gz"
    dest.write_bytes(b"old")
    a.source_archive(tmp_path, dest, archive=lambda c: TAR)
    assert dest.read_bytes() == TAR


def test_the_symlinks_are_kept(tmp_path):
    """`Libs` stays a link in the archive, as in the repository: the harness resolves it."""
    a = _a()
    dest = a.source_archive(tmp_path, tmp_path / "s.tar.gz", archive=lambda c: TAR)
    with tarfile.open(dest) as t:
        link = t.getmember(PREFIX + "addons/Ironledger_Capture/Libs")
    assert link.issym() and link.linkname == "../Libs"


# ---- the tar git writes -----------------------------------------------------------------------

def test_git_archive_archives_head_under_the_prefix_with_the_builtin_gzip(tmp_path):
    """The platform's format: `git archive --format=tar.gz --prefix=ironledger-addons/` of the
    commit, gzipped by git's own compressor whatever the local config says, so two builds of a
    commit give the same bytes."""
    a = _a()
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=TAR, stderr=b"")

    assert a.git_archive(tmp_path, run=run) == TAR
    assert calls == [["git", "-C", str(tmp_path), "-c", "tar.tar.gz.command=git archive gzip",
                      "archive", "--format=tar.gz", "--prefix=ironledger-addons/", "HEAD"]]


def test_a_failed_git_archive_is_a_refusal_and_writes_nothing(tmp_path):
    a = _a()

    def run(argv, **kwargs):
        raise subprocess.CalledProcessError(128, argv, output=b"", stderr=b"fatal: not a git repository")

    try:
        a.source_archive(tmp_path, tmp_path / "s.tar.gz", archive=lambda c: a.git_archive(c, run=run))
    except a.PackagingError as e:
        assert "not a git repository" in str(e)
    else:
        raise AssertionError("no refusal")
    assert not (tmp_path / "s.tar.gz").exists()
    assert not (tmp_path / "s.tar.gz.sha256").exists()


# ---- the command ------------------------------------------------------------------------------

def test_build_src_writes_the_source_archive(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    seen = []
    dest = tmp_path / "dist" / "ironledger-addons-0.4.0-src.tar.gz"
    assert a.main(["build", "--version", "0.4.0", "--src", str(dest)], checkout=co,
                  revision=fake_revision(), archive=lambda c: seen.append(c) or TAR) == 0
    assert seen == [co]
    assert dest.read_bytes() == TAR
    assert Path(str(dest) + ".sha256").is_file()
    assert (co / "build" / "addons" / "Ironledger_Capture").is_dir()   # the build still runs


def test_build_without_src_archives_nothing(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")

    def no_archive(checkout):
        raise AssertionError("archived without --src")

    assert a.main(["build"], checkout=co, revision=fake_revision(), archive=no_archive) == 0
    assert not list(tmp_path.rglob("*.tar.gz"))


def test_src_with_no_file_is_a_usage_error(tmp_path):
    a = _a()
    co = make_checkout(tmp_path / "co")
    try:
        rc = a.main(["build", "--src"], checkout=co, revision=fake_revision(),
                    archive=lambda c: TAR)
    except SystemExit as e:
        rc = e.code
    assert rc == 2
    assert not (co / "build").exists()


# ---- CI and the repository --------------------------------------------------------------------

def _job(workflow: str, job: str) -> str:
    """The text of one job of a workflow: from its `  <job>:` line to the next job's."""
    m = re.search(rf"^  {job}:\n(.*?)(?=^  \S|\Z)", workflow, re.M | re.S)
    assert m, job
    return m.group(1)


def test_the_release_and_the_dev_build_attach_the_source_archive():
    """Both jobs that attach the zip build the source archive beside it and attach it with its
    `.sha256`, under the name the shared jobs download, `ironledger-addons-<V>-src.tar.gz`."""
    workflow = (REPO / ".forgejo" / "workflows" / "test.yml").read_text(encoding="utf-8")
    for job in ("attach", "prerelease"):
        text = _job(workflow, job)
        assert '--src "dist/ironledger-addons-$VERSION-src.tar.gz"' in text, job
        assert "dist/ironledger-addons-*-src.tar.gz\n" in text, job
        assert "dist/ironledger-addons-*-src.tar.gz.sha256\n" in text, job
        assert "dist/Ironledger-addons-*.zip\n" in text, job          # the zip is unchanged
        assert "dist/Ironledger-addons-*.zip.sha256\n" in text, job


def test_no_gitattributes_leaves_anything_out_of_the_archive():
    """`export-ignore` would drop a path from `git archive`, and `export-subst` rewrite one, so no
    `.gitattributes` in the repository carries either: what a pin reads is all there."""
    for path in REPO.rglob(".gitattributes"):
        if ".git" in path.relative_to(REPO).parts[:-1]:
            continue
        text = path.read_text(encoding="utf-8")
        assert "export-ignore" not in text and "export-subst" not in text, path


def test_what_a_pin_reads_is_in_the_repository():
    """The paths `ironledger` reads from the archive (PLAT-0005 D2.2) are where it reads them."""
    for rel in ("addons", "tests/wow_addon_harness.py", "tests/suite_defaults.py",
                "tests/client_profiles/measurements", "data/professions/guides"):
        assert (REPO / rel).exists(), rel
    for addon in ("Ironledger_Capture", "Ironledger_Professions", "Ironledger_Walk"):
        assert (REPO / "addons" / addon / "Libs").is_symlink(), addon
