"""Filesystem path helpers compatible with both source mode and PyInstaller `--onefile`."""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """Return the external directory where user-editable files (`config.json`, `rules.md`, `app.log`) live.

    - In PyInstaller `--onefile` mode: directory containing `D2R-ClownRadar.exe`.
    - In source mode: repository root directory.
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_bundle_dir() -> Path:
    """Return the read-only resource directory bundled inside PyInstaller (`_MEIPASS`) or repo root."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent.parent


def get_config_path(base_dir: Path | None = None) -> Path:
    return (base_dir or get_app_dir()) / "config.json"


def get_rules_path(base_dir: Path | None = None) -> Path:
    return (base_dir or get_app_dir()) / "rules.md"


def get_log_path(base_dir: Path | None = None) -> Path:
    return (base_dir or get_app_dir()) / "app.log"


def get_stats_db_path(base_dir: Path | None = None) -> Path:
    return (base_dir or get_app_dir()) / "stats.db"
