"""Build the first-party addons and install them into each game install (Ironledger ADR 0735,
PLAT-0012).

`ironledger-addons install` builds every `addons/Ironledger_<Job>/` into `build/addons/` (links
resolved to real files, `*.md` left out, one `## X-Ironledger-Build` line in each root `.toc`) and
swaps each built addon whole into `<install>/Interface/AddOns`, then writes the install manifest
`.ironledger-install.json` there. `--link` makes each addon an absolute link to the checkout
instead, for development. `ironledger-addons status` reports what is installed and whether it is
sound.

The installer owns every `Interface/AddOns` entry whose name starts with `Ironledger_` (ADR 0716):
it replaces those it installs and removes the rest. It never touches `WTF/`, SavedVariables or
any other addon. The generated files (`RouteData.lua`, `HostSteps.lua`, written by the ingest
into the installed addon, D6) are carried from the old installed folder into the new one, or
taken from the checkout when the game folder has none.

Every filesystem move goes through `os` / `shutil` module attributes (`os.rename(...)`,
`shutil.copytree(...)`), so a spec can make one of them fail.

The game folders come from `~/.config/ironledger-addons/installs.toml` (PLAT-0012 D2), one
`[[installs]]` entry each with a `product` and a `path`; `$WOW_INSTALL_ROOT/<product>` stands in
for a path when that variable is set. `ironledger-addons build` builds alone, optionally into a zip,
for a release (D4). Nothing here imports `ironledger`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


TOC_KEY = "X-Ironledger-Build"
DEV_KEY = "X-Ironledger-Dev"     # ADR 0008 D1: `## X-Ironledger-Dev: true` marks a dev-only addon
MANIFEST_NAME = ".ironledger-install.json"
PREFIX = "Ironledger_"
GENERATED = {"Ironledger_Professions": ("RouteData.lua",), "Ironledger_Walk": ("HostSteps.lua",)}
UNKNOWN_COMMIT = "unknown"
MODES = ("copy", "link")
_MANIFEST_KEYS = {"build", "mode", "checkout", "installed_at", "addons"}
# The Forever products these addons are built for: what an undeclared `--install` folder's
# `.flavor.info` must name. `ironledger`'s `client_products.json` is the ingest's registry of them.
FOREVER_PRODUCTS = frozenset({"wowf"})
# This checkout: the package lives at its root, installed editable (PLAT-0012 D1).
CHECKOUT = Path(__file__).resolve().parent.parent
EXAMPLE = '[[installs]]\nproduct = "wowf"\npath = "/path/to/World of Warcraft/_forever_"'


class PackagingError(Exception):
    """A refusal: the message names the offending path, addon or product."""


# ---- the build id -----------------------------------------------------------------------------

def build_id(version: str, commit: str | None, dirty: bool) -> str:
    """`<version>+<commit>` (PLAT-0012 D3), `.dirty` added when `addons/` holds uncommitted
    changes, and `<version>+unknown` when no commit is known (dirty is then meaningless)."""
    if not commit:
        return f"{version}+{UNKNOWN_COMMIT}"
    return f"{version}+{commit}" + (".dirty" if dirty else "")


def _has_commit(build: str) -> bool:
    return not build.endswith(f"+{UNKNOWN_COMMIT}")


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
        at_root = src == root
        if at_root and name in GENERATED.get(addon, ()):
            continue
        if at_root and path.suffix.lower() == ".toc":
            (dst / name).write_bytes(stamp_toc(path.read_bytes(), build))
        else:
            shutil.copy2(path, dst / name)


def build_addons(checkout: Path, build: str, out: Path | None = None, *,
                 release: bool = False) -> Path:
    """Build every addon of `checkout` into `out` (default `build/addons/`), rebuilt from scratch:
    links resolved, `*.md` and the generated files left out, each root `.toc` stamped with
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
    `dest` there was. Returns `dest`."""
    built, dest = Path(built), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(built.rglob("*")):
            z.write(path, path.relative_to(built).as_posix())
    return dest


# ---- targets ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    path: Path
    product: str


def config_path() -> Path:
    """`installs.toml`, under `$XDG_CONFIG_HOME` or `~/.config` (PLAT-0012 D2)."""
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "ironledger-addons" / "installs.toml"


def load_config(path: Path | None = None) -> dict:
    """The parsed `installs.toml`, or `{}` when there is none; a file that cannot be read is a
    PackagingError naming it."""
    path = Path(path) if path is not None else config_path()
    if not path.is_file():
        return {}
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PackagingError(f"{path} cannot be read: {e}") from e
    for entry in cfg.get("installs") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("product"), str) \
                or not isinstance(entry.get("path"), str):
            raise PackagingError(f"{path}: each [[installs]] entry needs a product and a path")
    return cfg


def resolved_install(entry: dict) -> Path:
    """The folder one `[[installs]]` entry names: `$WOW_INSTALL_ROOT/<product>` when that variable
    is set, else its `path` as written, `~` expanded."""
    root = os.environ.get("WOW_INSTALL_ROOT")
    if root:
        return Path(root) / entry["product"]
    return Path(entry["path"]).expanduser()


def flavor_info_product(flavor_path: Path) -> str:
    """The product a `.flavor.info` names (Ironledger ADR 0320 D7: its second line), or "" when
    it has no second line. The caller checks that the file is there."""
    lines = flavor_path.read_text().splitlines()
    return lines[1].strip() if len(lines) > 1 else ""


def flavor_error(install: Path, product: str) -> str | None:
    """None when `install`'s `.flavor.info` names `product`; else an error naming both. `install`
    is assumed to exist (the caller checks that first)."""
    flavor_path = install / ".flavor.info"
    if not flavor_path.exists():
        return (f"{product}: install {install} exists but has no .flavor.info "
                f"(is the addon/client actually there?)")
    actual = flavor_info_product(flavor_path)
    if actual != product:
        return (f"{product}: declared product {product!r} but the install's own "
                f".flavor.info says {actual!r}")
    return None


def _flavor_product(install: Path) -> str | None:
    flavor = install / ".flavor.info"
    return flavor_info_product(flavor) if flavor.is_file() else None


def resolve_targets(cfg: dict, install: Path | None = None) -> list[Target]:
    """Without `install`, one target per declared `[[installs]]` entry (`WOW_INSTALL_ROOT`
    included), in declared order, without repeats. With it, exactly that folder: its product is
    the declared entry's that resolves to it, else its own `.flavor.info`'s when that is a Forever
    product; otherwise it is refused."""
    entries = (cfg or {}).get("installs") or []
    if install is None:
        if not entries:
            raise PackagingError(f"no game folder is declared in {config_path()} and no --install "
                                 f"was given; declare one as\n{EXAMPLE}")
        targets: list[Target] = []
        for entry in entries:
            target = Target(resolved_install(entry), entry["product"])
            if target.path not in [t.path for t in targets]:
                targets.append(target)
        return targets
    install = Path(install)
    for entry in entries:
        if resolved_install(entry).resolve() == install.resolve():
            return [Target(install, entry["product"])]
    product = _flavor_product(install)
    if product is None:
        raise PackagingError(f"{install} is not a declared install and has no .flavor.info")
    if product not in FOREVER_PRODUCTS:
        raise PackagingError(f"{install} is not a declared install and its .flavor.info names "
                             f"{product!r}, which is not a Forever product")
    return [Target(install, product)]


def _refusal(target: Target) -> str | None:
    """Why `target` cannot be installed into or checked, or None."""
    if not target.path.is_dir():
        return f"{target.path}: the install folder does not exist"
    return flavor_error(target.path, target.product)


# ---- the install ------------------------------------------------------------------------------

@dataclass(frozen=True)
class InstallResult:
    target: Target
    ok: bool
    error: str | None
    addons: tuple[str, ...]


def _addons_dir(install: Path) -> Path:
    return Path(install) / "Interface" / "AddOns"


def _remove(path: Path) -> None:
    """Remove an entry: a link or a file is unlinked (a link's target is never touched), a folder
    removed whole."""
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
    else:
        shutil.rmtree(path)


def _utc_stamp(now: Callable[[], datetime]) -> str:
    return now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_manifest(addons_dir: Path, manifest: dict) -> None:
    final = addons_dir / MANIFEST_NAME
    tmp = addons_dir / (MANIFEST_NAME + ".tmp")
    try:
        tmp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, final)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def _carry_source(old: Path, checkout_addon: Path, filename: str) -> Path | None:
    """The generated file a new copy of the addon carries: the installed one (read through a
    link when the old entry is one) wins, the checkout's fills a gap, else none."""
    for candidate in (old / filename, checkout_addon / filename):
        if os.path.isfile(candidate):
            return candidate
    return None


def _stage(name: str, ad: Path, checkout: Path, built: Path | None, staged: Path) -> None:
    """Put the new entry for addon `name` at `staged`, beside its destination."""
    old = ad / name
    checkout_addon = checkout / "addons" / name
    if built is None:
        # Link mode: a generated file only the old installed copy holds moves into the checkout
        # folder first, where the link will show it (R8).
        if os.path.isdir(old) and not os.path.islink(old):
            for filename in GENERATED.get(name, ()):
                if os.path.isfile(old / filename) and not os.path.lexists(checkout_addon / filename):
                    shutil.copy2(old / filename, checkout_addon / filename)
        os.symlink(str(checkout_addon), staged)
        return
    shutil.copytree(built / name, staged)
    for filename in GENERATED.get(name, ()):
        source = _carry_source(old, checkout_addon, filename)
        if source is not None:
            shutil.copy2(source, staged / filename)


def _swap(name: str, ad: Path, staged: Path) -> None:
    """Swap `staged` in as `ad/name`: the old entry is moved aside, the new one renamed into
    place and the old one deleted. When the new one cannot be placed the old one is moved back."""
    dest = ad / name
    aside = ad / f".{name}.old"
    had_old = os.path.lexists(dest)
    if had_old:
        os.rename(dest, aside)
    try:
        os.rename(staged, dest)
    except BaseException:
        if had_old:
            os.rename(aside, dest)
        raise
    if had_old:
        _remove(aside)


def _install_into(checkout: Path, target: Target, names: list[str], built: Path | None,
                  build: str, now: Callable[[], datetime]) -> None:
    ad = _addons_dir(target.path)
    ad.mkdir(parents=True, exist_ok=True)
    for entry in os.listdir(ad):
        if entry.startswith("." + PREFIX):
            _remove(ad / entry)
    for name in names:
        staged = ad / f".{name}.new"
        try:
            _stage(name, ad, checkout, built, staged)
            _swap(name, ad, staged)
        except OSError as e:
            if os.path.lexists(staged):
                try:
                    _remove(staged)
                except OSError:
                    pass
            raise PackagingError(f"{name}: {e}") from e
    for entry in os.listdir(ad):
        if entry.startswith(PREFIX) and entry not in names:
            _remove(ad / entry)
    _write_manifest(ad, {"build": build, "mode": "link" if built is None else "copy",
                         "checkout": str(checkout), "installed_at": _utc_stamp(now),
                         "addons": list(names)})


def install_addons(checkout: Path, targets: list[Target], build: str, *, link: bool = False,
                   now: Callable[[], datetime] | None = None) -> list[InstallResult]:
    """Install the checkout's addons into each target. Every refusal (no addon, a target that is
    missing or not the declared Forever product, a broken link in the checkout) is raised before
    anything in any game folder changes. A failure while installing one target is that target's
    result (its old addons and manifest stay); the other targets still install."""
    checkout = Path(checkout).resolve()
    now = now or (lambda: datetime.now(timezone.utc))
    names = _require_addons(checkout)
    for target in targets:
        refusal = _refusal(target)
        if refusal is not None:
            raise PackagingError(refusal)
    built = None if link else build_addons(checkout, build)
    results: list[InstallResult] = []
    for target in targets:
        try:
            _install_into(checkout, target, names, built, build, now)
        except (OSError, PackagingError) as e:
            results.append(InstallResult(target, False, f"{target.path}: {e}", ()))
        else:
            results.append(InstallResult(target, True, None, tuple(names)))
    return results


# ---- status -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class StatusReport:
    target: Target
    manifest: dict | None
    installed: tuple[str, ...]
    missing: tuple[str, ...]
    broken_links: tuple[str, ...]
    unmanaged: tuple[str, ...]
    stale: bool
    error: str | None
    ok: bool


def _read_manifest(path: Path) -> dict:
    """The manifest at `path`, or PackagingError saying why it cannot be trusted."""
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PackagingError(f"{path}: the install manifest cannot be read ({e})") from e
    if not isinstance(manifest, dict) or set(manifest) != _MANIFEST_KEYS:
        raise PackagingError(f"{path}: the install manifest does not hold the expected keys")
    if not all(isinstance(manifest[k], str) for k in ("build", "mode", "checkout", "installed_at")) \
            or manifest["mode"] not in MODES:
        raise PackagingError(f"{path}: the install manifest holds a malformed value")
    addons = manifest["addons"]
    if not isinstance(addons, list) or not all(
            isinstance(n, str) and n.startswith(PREFIX) and "/" not in n and "\\" not in n
            and ".." not in n for n in addons):
        raise PackagingError(f"{path}: the install manifest names an addon that is not an "
                             f"Ironledger_ folder")
    return manifest


def _entry_state(path: Path) -> str:
    if os.path.islink(path):
        return "installed" if os.path.exists(path) else "broken"
    return "installed" if os.path.isdir(path) else "missing"


def status_of(checkout: Path, target: Target, build: str) -> StatusReport:
    """What is installed in `target` and whether it is sound. Reads only."""
    def report(manifest=None, installed=(), missing=(), broken=(), unmanaged=(), stale=False,
               error=None) -> StatusReport:
        return StatusReport(target, manifest, tuple(installed), tuple(missing), tuple(broken),
                            tuple(unmanaged), stale, error,
                            error is None and not missing and not broken)

    refusal = _refusal(target)
    if refusal is not None:
        return report(error=refusal)
    ad = _addons_dir(target.path)
    manifest_path = ad / MANIFEST_NAME
    if os.path.lexists(manifest_path):
        try:
            manifest = _read_manifest(manifest_path)
        except PackagingError as e:
            return report(error=str(e))
        states = {name: _entry_state(ad / name) for name in manifest["addons"]}
        return report(manifest,
                      [n for n, s in states.items() if s == "installed"],
                      [n for n, s in states.items() if s == "missing"],
                      [n for n, s in states.items() if s == "broken"],
                      stale=manifest["build"] != build and _has_commit(build))
    if not ad.is_dir():
        return report()
    entries = sorted(n for n in os.listdir(ad) if n.startswith(PREFIX))
    return report(broken=[n for n in entries if _entry_state(ad / n) == "broken"],
                  unmanaged=entries)


# ---- the command ------------------------------------------------------------------------------

def _print_status(r: StatusReport, build: str) -> None:
    print(f"{r.target.path} ({r.target.product}):")
    if r.manifest is not None:
        m = r.manifest
        print(f"  build {m['build']}, mode {m['mode']}, from {m['checkout']}, "
              f"installed {m['installed_at']}")
        if r.stale:
            print(f"  the installed build {m['build']} is older than the checkout's {build}")
        for name in m["addons"]:
            state = ("missing" if name in r.missing else
                     "broken link" if name in r.broken_links else "present")
            print(f"  {name}: {state}")
    elif r.unmanaged:
        print("  no install manifest; these entries were not installed by this command:")
        for name in r.unmanaged:
            print(f"  {name}" + (": broken link" if name in r.broken_links else ""))
    else:
        print("  no Ironledger_ addon installed")


def main(argv: list[str] | None = None, *, cfg: dict | None = None,
         checkout: Path | None = None,
         revision: Callable[[Path], tuple[str, str | None, bool]] | None = None,
         now: Callable[[], datetime] | None = None) -> int:
    """`ironledger-addons install [--install PATH] [--link]`, `status [--install PATH]` and
    `build [--version VERSION] [--zip FILE]`.
    Exit 0 when all is well, 1 on a refusal, a failed target or an unsound install, 2 on a usage
    error."""
    parser = argparse.ArgumentParser(
        prog="ironledger-addons",
        description="Build the Ironledger addons and install them into the game.")
    sub = parser.add_subparsers(dest="command", required=True)
    install_p = sub.add_parser("install", help="Install the addons into each declared install.")
    install_p.add_argument("--install", type=Path, metavar="PATH",
                           help="Install into this game folder only.")
    install_p.add_argument("--link", action="store_true",
                           help="Link each addon to the checkout instead of copying (development).")
    status_p = sub.add_parser("status", help="Report what is installed, and whether it is sound.")
    status_p.add_argument("--install", type=Path, metavar="PATH",
                          help="Check this game folder only.")
    build_p = sub.add_parser("build", help="Build the addons into build/addons, for a release "
                                           "(dev-only addons left out).")
    build_p.add_argument("--version", metavar="VERSION",
                         help="The release's version, without its v (default: the newest tag).")
    build_p.add_argument("--zip", type=Path, metavar="FILE", help="Also zip the build into FILE.")
    args = parser.parse_args(argv)

    checkout = Path(checkout) if checkout is not None else CHECKOUT
    revision = revision or _git_revision
    version, commit, dirty = revision(checkout)
    if args.command == "build" and args.version:
        version = args.version
    build = build_id(version, commit, dirty)
    try:
        if args.command == "build":
            built = build_addons(checkout, build, release=True)
            print(f"{built}: built {', '.join(release_addons(checkout))} (build {build})")
            if args.zip is not None:
                print(f"{zip_addons(built, args.zip)}: zipped")
            return 0
        cfg = cfg if cfg is not None else load_config()
        targets = resolve_targets(cfg, args.install)
        if args.command == "status":
            rc = 0
            for target in targets:
                report = status_of(checkout, target, build)
                if report.error is not None:
                    print(f"ironledger-addons: {report.error}", file=sys.stderr)
                else:
                    _print_status(report, build)
                if not report.ok:
                    rc = 1
            return rc
        results = install_addons(checkout, targets, build, link=args.link, now=now)
    except PackagingError as e:
        print(f"ironledger-addons: {e}", file=sys.stderr)
        return 1
    mode = "link" if args.link else "copy"
    for r in results:
        if r.ok:
            print(f"{r.target.path}: installed {', '.join(r.addons)} ({mode}, build {build})")
        else:
            print(f"ironledger-addons: {r.target.path}: failed: {r.error}", file=sys.stderr)
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
