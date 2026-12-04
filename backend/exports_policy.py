"""Explicit, safe cleanup policy for server-generated exchange files.

The service never calls this module automatically.  Operators run
``scripts/prune_exports.py`` manually; dry-run is the default.  The policy is
deliberately conservative: only server-issued 12-hex build IDs and the
temporary files created by the exporter can ever be candidates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Iterable


DEFAULT_EXPORT_DIR = Path(__file__).resolve().parent / "exports"
BUILD_FILE = re.compile(r"^[0-9a-f]{12}\.(?:step|stl)$")
TEMP_FILE = re.compile(r"^\.[0-9a-f]{12}(?:\.partial)?-[0-9a-f]{8}\.tmp\.(?:step|stl)$")
PARTIAL_FILE = re.compile(r"^[0-9a-f]{12}\.partial\.(?:step|stl)$")


def server_filename(name: str) -> bool:
    return any(pattern.fullmatch(name) for pattern in (BUILD_FILE, TEMP_FILE, PARTIAL_FILE))


@dataclass(frozen=True)
class CleanupDecision:
    path: Path
    action: str  # delete, keep_recent, protected_unknown, protected_symlink
    age_days: float | None = None


def _utc_mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)


def classify(path: Path, *, now: datetime, retention_days: int = 7) -> CleanupDecision:
    """Classify one direct child without following symlinks."""
    if path.is_symlink() or path.is_junction():
        return CleanupDecision(path, "protected_symlink")
    if not path.is_file():
        return CleanupDecision(path, "protected_unknown")
    if not server_filename(path.name):
        return CleanupDecision(path, "protected_unknown")
    age = max(0.0, (now - _utc_mtime(path)).total_seconds() / 86400.0)
    return CleanupDecision(path, "delete" if age >= retention_days else "keep_recent", age)


def plan_cleanup(export_dir: str | Path, *, now: datetime | None = None,
                 retention_days: int = 7) -> list[CleanupDecision]:
    """Return a deterministic direct-child cleanup plan; never mutates files."""
    directory = Path(export_dir)
    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    if not directory.exists() or not directory.is_dir() or directory.is_symlink() or directory.is_junction():
        raise ValueError("export_dir must be a real directory")
    instant = now or datetime.now(timezone.utc)
    return [classify(path, now=instant, retention_days=retention_days)
            for path in sorted(directory.iterdir(), key=lambda item: item.name)]


def apply_cleanup(export_dir: str | Path, decisions: Iterable[CleanupDecision]) -> list[Path]:
    """Delete only regular files previously classified as ``delete``.

    Symlinks and unknown names are always protected, even if a caller passes a
    manually constructed decision.  A second `is_symlink` check closes the
    race between planning and deletion as far as this local utility can.
    """
    directory = Path(export_dir)
    if not directory.is_dir() or directory.is_symlink() or directory.is_junction():
        raise ValueError("export_dir must be a real directory")
    trusted_root = directory.resolve(strict=True)
    removed: list[Path] = []
    for decision in decisions:
        path = decision.path
        if decision.action != "delete" or path.is_symlink() or path.is_junction() or not path.is_file():
            continue
        # A forged plan must not widen the operator-approved output folder.
        if path.resolve(strict=True).parent != trusted_root:
            continue
        if not server_filename(path.name):
            continue
        path.unlink()
        removed.append(path)
    return removed

