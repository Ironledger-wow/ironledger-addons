"""Test infrastructure for PLAT-0012: a fake checkout and a fake revision, for the specs of
`ironledger-addons build` (`tests/build/`). Everything is built under the caller's `tmp_path`:
nothing here writes the real `addons/` or runs git. Nothing here imports `ironledger_addons`, so a
missing feature reds each test, never the collection.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable

ADDONS = ("Ironledger_Capture", "Ironledger_Loadouts", "Ironledger_Market", "Ironledger_Professions")
SHARED_LIBSTUB = "-- stub"
MARKET_LIBSTUB = "-- own"


def toc_text(name: str, toc_version: str = "4.16.0") -> str:
    """The `.toc` body `make_checkout` writes for addon `name`."""
    return f"## Interface: 16001\n## Title: {name}\n## Version: {toc_version}\n\n{name}.lua\n"


def make_checkout(root: Path, *, addons=("Ironledger_Capture", "Ironledger_Loadouts",
                                         "Ironledger_Professions", "Ironledger_Market"),
                  libs_link=("Ironledger_Capture", "Ironledger_Loadouts"),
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


def fake_revision(version: str = "0.1.0", commit: str | None = "abc1234",
                  dirty: bool = False) -> Callable[[Path], tuple]:
    """A `revision(checkout)` seam that never runs git."""
    return lambda checkout: (version, commit, dirty)
