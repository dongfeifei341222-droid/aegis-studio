"""Manually prune expired server exports; dry-run unless --apply is supplied."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.exports_policy import DEFAULT_EXPORT_DIR, apply_cleanup, plan_cleanup


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retention-days", type=int, default=7)
    parser.add_argument("--apply", action="store_true", help="delete eligible expired files")
    parser.add_argument("--verbose", action="store_true", help="also list recent protected files")
    args = parser.parse_args()
    # No path override: the production CLI only maintains fixed EXPORT_DIR.
    # Unit tests exercise this policy in isolated temporary directories.
    directory = DEFAULT_EXPORT_DIR
    decisions = plan_cleanup(directory, now=datetime.now(timezone.utc), retention_days=args.retention_days)
    for decision in decisions:
        if decision.action == "keep_recent" and not args.verbose:
            continue
        age = "n/a" if decision.age_days is None else f"{decision.age_days:.2f}d"
        print(f"{decision.action}\t{age}\t{decision.path.name}")
    if args.apply:
        removed = apply_cleanup(directory, decisions)
        print(f"removed={len(removed)} directory={directory}")
    else:
        eligible = sum(decision.action == "delete" for decision in decisions)
        print(f"dry-run; eligible={eligible}; use --apply only after reviewing the list")
    print("counts=" + str(dict(Counter(item.action for item in decisions))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

