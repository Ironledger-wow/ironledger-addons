"""Test infrastructure for Ironledger ADR 0735 and PLAT-0012: a fake checkout, fake game installs
and fault seams, for the specs of `ironledger-addons` (`tests/install/`).
Everything is built under the caller's `tmp_path`: nothing here reads `installs.toml`, writes the
real `addons/`, touches a real game folder or runs git. Nothing here imports
`ironledger_addons`, so a missing feature reds each test, never the collection.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable

from tests.suite_defaults import GAME

ADDONS = ("Ironledger_Capture", "Ironledger_Market", "Ironledger_Professions", "Ironledger_Walk")
SHARED_LIBSTUB = "-- stub"
MARKET_LIBSTUB = "-- own"


def toc_text(name: str, toc_version: str = "4.16.0") -> str:
    """The `.toc` body `make_checkout` writes for addon `name`."""
    return f"## Interface: 16001\n## Title: {name}\n## Version: {toc_version}\n\n{name}.lua\n"


def make_checkout(root: Path, *, addons=("Ironledger_Capture", "Ironledger_Walk",
                                         "Ironledger_Professions", "Ironledger_Market"),
                  libs_link=("Ironledger_Capture", "Ironledger_Walk"),
                  extra_files: dict[str, str | bytes] | None = None,
                  toc_version: str = "4.16.0") -> Path:
    """A checkout at `root`: `addons/Libs/LibStub/LibStub.lua` (the shared library), and per addon
    `<N>/<N>.toc`, `<N>/<N>.lua` and `<N>/README.md`. Each name in `libs_link` gets the relative
    link `<N>/Libs -> ../Libs`; `Ironledger_Market` (when present) gets a real `Libs/` with its own
    `LibStub.lua` instead. `extra_files` keys are paths relative to `root/addons`. Returns `root`."""
    root = Path(root)
    base = root / "addons"
    (base / "Libs" / "LibStub").mkdir(parents=True, exist_ok=True)
    (base / "Libs" / "LibStub" / "LibStub.lua").write_text(SHARED_LIBSTUB)
    for name in addons:
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.toc").write_text(toc_text(name, toc_version))
        (folder / f"{name}.lua").write_text(f"-- {name}\n")
        (folder / "README.md").write_text(f"# {name}\n")
        if name in libs_link:
            os.symlink("../Libs", folder / "Libs")
        elif name == "Ironledger_Market":
            (folder / "Libs" / "LibStub").mkdir(parents=True)
            (folder / "Libs" / "LibStub" / "LibStub.lua").write_text(MARKET_LIBSTUB)
    for rel, body in (extra_files or {}).items():
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body)
    return root


def make_install(root: Path, name: str, *, product: str | None = GAME,
                 third_party=("Questie", "Bagnon"), stale=(), addons_dir: bool = True) -> Path:
    """A game install at `root/name`: `.flavor.info` whose second line is `product` (omitted when
    `product` is None), `WTF/Account/ACCT/SavedVariables/Ironledger_Capture.lua`, and (when
    `addons_dir`) `Interface/AddOns/<each third_party>/<each>.toc` plus each `stale` name as a
    folder holding `old.txt`. Returns the install root."""
    inst = Path(root) / name
    inst.mkdir(parents=True, exist_ok=True)
    if product is not None:
        (inst / ".flavor.info").write_text(f"x\n{product}\n")
    sv = inst / "WTF" / "Account" / "ACCT" / "SavedVariables"
    sv.mkdir(parents=True, exist_ok=True)
    (sv / "Ironledger_Capture.lua").write_text("SV")
    if addons_dir:
        addons = inst / "Interface" / "AddOns"
        addons.mkdir(parents=True, exist_ok=True)
        for tp in third_party:
            (addons / tp).mkdir(exist_ok=True)
            (addons / tp / f"{tp}.toc").write_text(f"## Title: {tp}\n")
        for old in stale:
            (addons / old).mkdir(exist_ok=True)
            (addons / old / "old.txt").write_text("old")
    return inst


def addons_dir(install: Path) -> Path:
    return Path(install) / "Interface" / "AddOns"


def snapshot_tree(root: Path) -> dict[str, tuple]:
    """Every entry under `root`, walked WITHOUT following links: posix relpath ->
    ('file', sha256) | ('dir',) | ('link', readlink text). `{}` when `root` does not exist."""
    root = Path(root)
    out: dict[str, tuple] = {}
    if not os.path.lexists(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_dir():
                out[rel] = ("dir",)
            else:
                out[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
    return out


_TWO_PATH = (("os", "rename"), ("os", "replace"), ("shutil", "move"),
             ("shutil", "copytree"), ("shutil", "copy2"))


def fail_on_dest(monkeypatch, dest_name: str | None = None, exc: BaseException | None = None, *,
                 src_name: str | None = None, parent: Path | None = None,
                 times: int | None = 1) -> list:
    """Make the filesystem calls the installer swaps with fail for one entry (ADR 0735 R14).

    Patches `os.rename`, `os.replace`, `shutil.move`, `shutil.copytree`, `shutil.copy2` and
    `shutil.rmtree` on the `os` / `shutil` modules. A call fails with `exc` (default
    `OSError('boom')`) when its destination basename equals `dest_name` (for `rmtree`, its one
    path), or, given `src_name`, when its source basename equals that. `parent`, when given, also
    requires the destination's parent folder to be that folder (so the build into
    `build/addons/<N>` is not hit). The first `times` matching calls fail (None: every one), so an
    installer can still move the old entry back. Every other call goes to the real function.
    Returns the list of the calls that were made to fail."""
    exc = exc if exc is not None else OSError("boom")
    failed: list = []
    want_parent = os.path.realpath(parent) if parent is not None else None

    def matches(src, dst) -> bool:
        if dest_name is not None:
            if dst is None or os.path.basename(os.fspath(dst).rstrip("/")) != dest_name:
                return False
        if src_name is not None:
            if src is None or os.path.basename(os.fspath(src).rstrip("/")) != src_name:
                return False
        if want_parent is not None:
            target = dst if dst is not None else src
            if os.path.realpath(os.path.dirname(os.fspath(target).rstrip("/"))) != want_parent:
                return False
        return True

    def fire(name, src, dst) -> bool:
        if times is not None and len(failed) >= times:
            return False
        if not matches(src, dst):
            return False
        failed.append((name, os.fspath(src) if src is not None else None,
                       os.fspath(dst) if dst is not None else None))
        return True

    for modname, fname in _TWO_PATH:
        mod = os if modname == "os" else shutil
        real = getattr(mod, fname)

        def wrapper(src, dst, *a, _real=real, _name=f"{modname}.{fname}", **k):
            if fire(_name, src, dst):
                raise exc
            return _real(src, dst, *a, **k)

        monkeypatch.setattr(mod, fname, wrapper)

    real_rmtree = shutil.rmtree

    def rmtree(path, *a, **k):
        if fire("shutil.rmtree", path, path):
            raise exc
        return real_rmtree(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    return failed


def installs_cfg(*installs: tuple[Path, str]) -> dict:
    """A loaded `installs.toml` declaring one `[[installs]]` entry per `(install, product)`."""
    return {"installs": [{"product": product, "path": str(path)} for path, product in installs]}


def fixed_now(iso: str = "2026-12-09T12:00:00+00:00") -> Callable[[], datetime]:
    """A zero-argument clock returning that aware UTC time."""
    moment = datetime.fromisoformat(iso)
    return lambda: moment


def fake_revision(version: str = "0.1.0", commit: str | None = "abc1234",
                  dirty: bool = False) -> Callable[[Path], tuple]:
    """A `revision(checkout)` seam that never runs git."""
    return lambda checkout: (version, commit, dirty)


@contextlib.contextmanager
def read_only(path: Path):
    """`path` (a folder) at mode 0o555 for the block, its mode restored afterwards (ADR 0735 R13:
    a real chmod; callers skip when running as root, where it denies nothing)."""
    path = Path(path)
    mode = path.stat().st_mode & 0o7777
    path.chmod(0o555)
    try:
        yield path
    finally:
        path.chmod(mode)
