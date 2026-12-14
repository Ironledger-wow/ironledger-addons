"""The suite's shared setup: hermetic, so no spec reads the host's game folders or its
`installs.toml` (PLAT-0012 D2)."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def no_host_installs(tmp_path, monkeypatch):
    """`WOW_INSTALL_ROOT` at a missing folder and `XDG_CONFIG_HOME` at an empty one, so a declared
    install never resolves to the host's game and `installs.toml` is never the host's."""
    monkeypatch.setenv("WOW_INSTALL_ROOT", str(tmp_path / "nonexistent_wow_root"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
