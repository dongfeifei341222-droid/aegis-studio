"""Separate read-only application assets from writable desktop user data."""
from pathlib import Path
import os
import sys


def asset_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def data_root() -> Path:
    configured = os.environ.get("AEGIS_DATA_DIR")
    if configured:
        target = Path(configured)
        if not target.is_absolute():
            raise ValueError("AEGIS_DATA_DIR must be absolute")
        return target
    if getattr(sys, "frozen", False):
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()/"AppData"/"Local")))/"AegisStudio"
    return asset_root()/"backend"


def config_path() -> Path:
    return data_root()/".env" if getattr(sys, "frozen", False) else asset_root()/".env"
