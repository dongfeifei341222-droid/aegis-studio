from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

import pytest

from backend.exports_policy import CleanupDecision, apply_cleanup, plan_cleanup


def stamp(path: Path, when: datetime):
    timestamp = when.timestamp()
    os.utime(path, (timestamp, timestamp))


def test_prune_dry_run_and_apply_protects_recent_unknown_and_symlink(tmp_path):
    now = datetime(2026, 10, 12, tzinfo=timezone.utc)
    old_step = tmp_path / "0123456789ab.step"
    old_temp = tmp_path / ".0123456789ab.partial-01234567.tmp.stl"
    old_partial = tmp_path / "0123456789ab.partial.step"
    recent = tmp_path / "abcdefabcdef.stl"
    unknown = tmp_path / "user-design.json"
    for path in (old_step, old_temp, old_partial, recent, unknown):
        path.write_bytes(b"data")
    stamp(old_step, now - timedelta(days=8))
    stamp(old_temp, now - timedelta(days=9))
    stamp(old_partial, now - timedelta(days=10))
    stamp(recent, now - timedelta(days=1))
    stamp(unknown, now - timedelta(days=30))
    outside = tmp_path.parent / f"outside-{tmp_path.name}.step"
    outside.write_bytes(b"user-owned-data")
    symlink = tmp_path / "fedcbafedcba.step"
    try:
        symlink.symlink_to(outside)
    except (OSError, NotImplementedError):
        symlink = None

    decisions = plan_cleanup(tmp_path, now=now, retention_days=7)
    actions = {decision.path.name: decision.action for decision in decisions}
    assert actions[old_step.name] == "delete"
    assert actions[old_temp.name] == "delete"
    assert actions[old_partial.name] == "delete"
    assert actions[recent.name] == "keep_recent"
    assert actions[unknown.name] == "protected_unknown"
    if symlink:
        assert actions[symlink.name] == "protected_symlink"
    assert old_step.exists() and old_temp.exists()  # dry-run did not mutate
    removed = apply_cleanup(tmp_path, decisions)
    assert set(path.name for path in removed) == {old_step.name, old_temp.name, old_partial.name}
    assert not old_step.exists() and not old_temp.exists()
    assert recent.exists() and unknown.exists()
    if symlink:
        assert symlink.is_symlink() and symlink.exists()
    assert outside.read_bytes() == b"user-owned-data"


def test_prune_rejects_symlink_export_directory(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks unavailable on this Windows account")
    with pytest.raises(ValueError, match="real directory"):
        plan_cleanup(alias)


def test_prune_refuses_invalid_retention(tmp_path):
    with pytest.raises(ValueError, match="at least 1"):
        plan_cleanup(tmp_path, retention_days=0)


def test_prune_rejects_forged_external_decision(tmp_path):
    allowed = tmp_path / "exports"
    allowed.mkdir()
    outside = tmp_path / "0123456789ab.step"
    outside.write_bytes(b"user-owned-data")
    assert apply_cleanup(allowed, [CleanupDecision(outside, "delete", 100)]) == []
    assert outside.read_bytes() == b"user-owned-data"


def test_prune_symlink_guard_is_exercised_without_windows_privilege(tmp_path, monkeypatch):
    """The guard remains tested even when Windows disallows real symlinks."""
    protected = tmp_path / "0123456789ab.step"
    protected.write_bytes(b"never-unlink")
    original_is_symlink = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == protected or original_is_symlink(path))
    assert plan_cleanup(tmp_path)[0].action == "protected_symlink"
    assert apply_cleanup(tmp_path, [CleanupDecision(protected, "delete", 30)]) == []
    assert protected.read_bytes() == b"never-unlink"


def test_prune_junction_directory_guard_without_windows_privilege(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "is_junction", lambda path: path == tmp_path)
    with pytest.raises(ValueError, match="real directory"):
        plan_cleanup(tmp_path)
    with pytest.raises(ValueError, match="real directory"):
        apply_cleanup(tmp_path, [])

