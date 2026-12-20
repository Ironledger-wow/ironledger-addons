"""Build the first-party addons for a release (PLAT-0012 D4, PLAT-0023).

`ironledger-addons build` builds every `addons/Ironledger_<Job>/` into `build/addons/`: links
resolved to real files, `*.md` left out, one `## X-Ironledger-Build` line in each root `.toc`, and
the dev-only addons left out (ADR 0008); `--dev` keeps them, for the dev build CI publishes from the
release pull request (PLAT-0019, PLAT-0023 D5). With `--zip FILE` it also zips them, each addon folder at
the zip's root and nothing else, and writes `FILE.sha256` beside it as `sha256sum` does (PLAT-0023
D2). The desktop app is the one installer (PLAT-0023 D1): it downloads that zip, checks it against
the `.sha256` and swaps the addons in; a checkout is linked in by its Developer mode (D6). With
`--src FILE` it also writes the repository's source archive, `git archive --format=tar.gz
--prefix=ironledger-addons/` of HEAD, and `FILE.sha256` beside it: a release attaches it beside the
zip for the repositories that pin this one to download (#92). Nothing here imports `ironledger`.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Callable


TOC_KEY = "X-Ironledger-Build"
DEV_KEY = "X-Ironledger-Dev"     # ADR 0008 D1: `## X-Ironledger-Dev: true` marks a dev-only addon
PREFIX = "Ironledger_"
UNKNOWN_COMMIT = "unknown"
SOURCE_PREFIX = "ironledger-addons/"   # every path of the source archive sits under it (#92)
# This checkout: the package lives at its root, installed editable (PLAT-0012 D1).
CHECKOUT = Path(__file__).resolve().parent.parent


class PackagingError(Exception):
    """A refusal: the message names the offending path or addon."""


# ---- the build id -----------------------------------------------------------------------------

def build_id(version: str, commit: str | None, dirty: bool) -> str:
    """`<version>+<commit>` (PLAT-0012 D3), `.dirty` added when `addons/` holds uncommitted
    changes, and `<version>+unknown` when no commit is known (dirty is then meaningless)."""
    if not commit:
        return f"{version}+{UNKNOWN_COMMIT}"
    return f"{version}+{commit}" + (".dirty" if dirty else "")


def _version_key(tag: str) -> tuple[int, ...] | None:
    parts = tag.removeprefix("v").split(".")
    if not tag.startswith("v") or len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def newest_version(tags: list[str]) -> str:
    """The highest `v<major>.<minor>.<patch>` of `tags`, without its `v`; `0.0.0` when none is
    (the rule the release job uses to find a commit's version)."""
    keyed = [(k, t) for t in tags if (k := _version_key(t.strip())) is not None]
    return max(keyed)[1].removeprefix("v") if keyed else "0.0.0"


def revision(checkout: Path) -> tuple[str, str | None, bool]:
    """(the newest version tag reachable from HEAD, without its `v`, or `0.0.0`; the first 8 hex
    of HEAD's commit, or None; whether `addons/` holds uncommitted changes), read from git.
    Never raises."""
    version, commit, dirty = "0.0.0", None, False

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True,
                              check=True).stdout
    try:
        commit = git("rev-parse", "HEAD").strip()[:8] or None
        version = newest_version(git("tag", "--merged", "HEAD", "--list", "v*").splitlines())
        dirty = bool(git("status", "--porcelain", "--", "addons").strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return version, commit, dirty


_git_revision = revision    # `main` takes a `revision` seam of the same name


# ---- discovery and the build ------------------------------------------------------------------

def discover_addons(checkout: Path) -> list[str]:
    """The addons of `checkout`, sorted: each `addons/Ironledger_<Job>/` holding
    `Ironledger_<Job>.toc`. `addons/Libs` is a library folder, not an addon."""
    base = Path(checkout) / "addons"
    if not base.is_dir():
        raise PackagingError(f"no addons folder at {base}")
    return sorted(name for name in os.listdir(base)
                  if name.startswith(PREFIX) and (base / name).is_dir()
                  and (base / name / f"{name}.toc").is_file())


def is_dev_only(checkout: Path, name: str) -> bool:
    """ADR 0008 D1: the addon's root `.toc` carries the header line `## X-Ironledger-Dev: true`."""
    toc = Path(checkout) / "addons" / name / f"{name}.toc"
    want = f"## {DEV_KEY}: true"
    text = toc.read_bytes().decode("utf-8", "replace").lstrip("\ufeff")
    return any(line.strip() == want for line in text.splitlines())


def release_addons(checkout: Path) -> list[str]:
    """The addons a release holds: every addon but the dev-only ones (ADR 0008 D2)."""
    return [n for n in discover_addons(checkout) if not is_dev_only(checkout, n)]


def _require_addons(checkout: Path) -> list[str]:
    names = discover_addons(checkout)
    if not names:
        raise PackagingError(f"no Ironledger_ addon in {Path(checkout) / 'addons'}")
    return names


def stamp_toc(data: bytes, build: str) -> bytes:
    """`data` (a `.toc`, as bytes) with exactly one `## X-Ironledger-Build: <build>` line, right
    after its leading `##` header lines; any earlier build line is dropped, and every other byte
    (BOM, newline style, encoding) is kept."""
    nl = b"\r\n" if b"\r\n" in data else b"\n"
    key = f"## {TOC_KEY}:".encode()
    bom = b"\xef\xbb\xbf"

    def content(i: int, line: bytes) -> bytes:
        return line[len(bom):] if i == 0 and line.startswith(bom) else line

    lines = [ln for i, ln in enumerate(data.splitlines(keepends=True))
             if not content(i, ln).startswith(key)]
    # A dropped first line may have carried the BOM; keep it on the new first line.
    if data.startswith(bom) and lines and not lines[0].startswith(bom):
        lines[0] = bom + lines[0]
    headers = 0
    for i, line in enumerate(lines):
        if not content(i, line).startswith(b"##"):
            break
        headers = i + 1
    if headers and not lines[headers - 1].endswith((b"\n", b"\r")):
        lines[headers - 1] += nl
    stamp = f"## {TOC_KEY}: {build}".encode() + nl
    if headers == 0 and lines and lines[0].startswith(bom):
        lines[0] = lines[0][len(bom):]
        stamp = bom + stamp
    lines.insert(headers, stamp)
    return b"".join(lines)


def _copy_resolved(src: Path, dst: Path, addon: str, root: Path, ancestors: frozenset[str],
                   build: str) -> None:
    """Copy the folder `src` to `dst`, every link resolved to real files: a dangling link or a
    link cycle is a PackagingError naming the addon and the link."""
    dst.mkdir(parents=True)
    for name in sorted(os.listdir(src)):
        path = src / name
        rel = path.relative_to(root) if path.is_relative_to(root) else path
        if os.path.islink(path) and not os.path.exists(path):
            raise PackagingError(f"{addon}: the link {rel} points at {os.readlink(path)}, "
                                 f"which does not exist")
        if path.is_dir():
            real = os.path.realpath(path)
            if real in ancestors:
                raise PackagingError(f"{addon}: the link {rel} makes a cycle")
            _copy_resolved(path, dst / name, addon, root, ancestors | {real}, build)
            continue
        if path.suffix.lower() == ".md":
            continue
        if src == root and path.suffix.lower() == ".toc":
            (dst / name).write_bytes(stamp_toc(path.read_bytes(), build))
        else:
            shutil.copy2(path, dst / name)


def build_addons(checkout: Path, build: str, out: Path | None = None, *,
                 release: bool = False) -> Path:
    """Build every addon of `checkout` into `out` (default `build/addons/`), rebuilt from scratch:
    links resolved, `*.md` left out, each root `.toc` stamped with
    `build`. With `release`, the dev-only addons are left out (ADR 0008 D2). Never writes under
    the checkout's `addons/`. Returns `out`."""
    checkout = Path(checkout)
    out = Path(out) if out is not None else checkout / "build" / "addons"
    names = _require_addons(checkout)
    if release:
        names = [n for n in names if not is_dev_only(checkout, n)]
    if os.path.lexists(out):
        _remove(out)
    out.mkdir(parents=True)
    for name in names:
        root = checkout / "addons" / name
        _copy_resolved(root, out / name, name, root, frozenset({os.path.realpath(root)}), build)
    return out


def zip_addons(built: Path, dest: Path) -> Path:
    """Zip the built addons at `built` into `dest` (PLAT-0012 D4): each `Ironledger_<Job>/` at the
    zip's root, so a player unzips it into `Interface/AddOns`. Entries are sorted, and replace any
    `dest` there was. Writes `<dest>.sha256` beside it, one line `<hex>  <name>` as `sha256sum`
    writes it (PLAT-0023 D2). Returns `dest`."""
    built, dest = Path(built), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(built.rglob("*")):
            z.write(path, path.relative_to(built).as_posix())
    write_checksum(dest)
    return dest


def git_archive(checkout: Path, run: Callable = subprocess.run) -> bytes:
    """The source archive of `checkout`'s HEAD: `git archive --format=tar.gz
    --prefix=ironledger-addons/ HEAD`, gzipped by git's built-in compressor whatever the local
    config says, so two builds of a commit give the same bytes. Symlinks stay links, and nothing
    is left out: the repository has no `export-ignore`. Raises PackagingError when git fails."""
    argv = ["git", "-C", str(checkout), "-c", "tar.tar.gz.command=git archive gzip",
            "archive", "--format=tar.gz", f"--prefix={SOURCE_PREFIX}", "HEAD"]
    try:
        return run(argv, capture_output=True, check=True).stdout
    except subprocess.CalledProcessError as e:
        raise PackagingError(f"git archive failed: {(e.stderr or b'').decode(errors='replace').strip()}")
    except OSError as e:
        raise PackagingError(f"git archive failed: {e}")


def source_archive(checkout: Path, dest: Path, *,
                   archive: Callable[[Path], bytes] = git_archive) -> Path:
    """Write the source archive of `checkout` (`archive(checkout)`, by default `git_archive`) into
    `dest`, replacing any there was, and `<dest>.sha256` beside it as the zip's is. A release
    attaches both for the repositories that pin this one (#92). Returns `dest`."""
    data = archive(Path(checkout))
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    write_checksum(dest)
    return dest


def checksum_path(dest: Path) -> Path:
    """Where the SHA-256 of the file `dest` is written: `<dest>.sha256`."""
    return Path(dest).with_name(Path(dest).name + ".sha256")


def write_checksum(dest: Path) -> Path:
    """Write `<dest>.sha256`: one line `<hex>  <name>`, as `sha256sum` writes it. Returns its path."""
    path = checksum_path(dest)
    path.write_text(f"{sha256_of(dest)}  {Path(dest).name}\n", encoding="utf-8")
    return path


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _remove(path: Path) -> None:
    """Remove an entry: a link or a file is unlinked (a link's target is never touched), a folder
    removed whole."""
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
    else:
        shutil.rmtree(path)


# ---- the command ------------------------------------------------------------------------------

def main(argv: list[str] | None = None, *, checkout: Path | None = None,
         revision: Callable[[Path], tuple[str, str | None, bool]] | None = None,
         archive: Callable[[Path], bytes] | None = None) -> int:
    """`ironledger-addons build [--dev] [--version VERSION] [--zip FILE] [--src FILE]`.
    Exit 0 when built, 1 on a refusal, 2 on a usage error."""
    parser = argparse.ArgumentParser(
        prog="ironledger-addons",
        description="Build the Ironledger addons for a release; the desktop app installs them.")
    sub = parser.add_subparsers(dest="command", required=True)
    build_p = sub.add_parser("build", help="Build the addons into build/addons, for a release "
                                           "(dev-only addons left out unless --dev).")
    build_p.add_argument("--dev", action="store_true",
                         help="A dev build: keep the dev-only addons (PLAT-0023 D5).")
    build_p.add_argument("--version", metavar="VERSION",
                         help="The release's version, without its v (default: the newest tag).")
    build_p.add_argument("--zip", type=Path, metavar="FILE",
                         help="Also zip the build into FILE, its SHA-256 into FILE.sha256.")
    build_p.add_argument("--src", type=Path, metavar="FILE",
                         help="Also write the source archive of HEAD into FILE, its SHA-256 into "
                              "FILE.sha256.")
    args = parser.parse_args(argv)

    checkout = Path(checkout) if checkout is not None else CHECKOUT
    version, commit, dirty = (revision or _git_revision)(checkout)
    build = build_id(args.version or version, commit, dirty)
    try:
        built = build_addons(checkout, build, release=not args.dev)
        names = discover_addons(checkout) if args.dev else release_addons(checkout)
        print(f"{built}: built {', '.join(names)} (build {build})")
        if args.zip is not None:
            dest = zip_addons(built, args.zip)
            print(f"{dest}: zipped, its SHA-256 in {checksum_path(dest)}")
        if args.src is not None:
            src = source_archive(checkout, args.src, archive=archive or git_archive)
            print(f"{src}: the source archive, its SHA-256 in {checksum_path(src)}")
    except PackagingError as e:
        print(f"ironledger-addons: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
