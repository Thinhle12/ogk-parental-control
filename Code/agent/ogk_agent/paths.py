"""Filesystem locations. Computed on access so ``OGK_DATA_DIR`` can change at run time (tests)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

DEFAULT_DATA_DIR = r"C:\ProgramData\OGK"


def data_dir() -> Path:
    return Path(os.environ.get("OGK_DATA_DIR", DEFAULT_DATA_DIR))


def install_dir() -> Path:
    """Directory of the running executable; only meaningful when packaged (frozen)."""
    return Path(sys.executable).parent


def __getattr__(name: str) -> Path:
    if name == "DATA_DIR":
        return data_dir()
    if name == "DB_DIR":
        return data_dir() / "db"
    if name == "DB_PATH":
        return data_dir() / "db" / "agent.db"
    if name == "PINNED_CERT":
        return data_dir() / "pinned_server.pem"
    if name == "LOG_DIR":
        return data_dir() / "logs"
    if name == "INSTALL_DIR":
        return install_dir()
    if name == "HELPER_EXE":
        return install_dir() / "ogk-helper.exe"
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
