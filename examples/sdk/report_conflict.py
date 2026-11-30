"""Read the latest conflict diagnostics and a bounded DCS log excerpt."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from example_support import REPO_ROOT
from moosebridge.conflict_diagnostics import summarize_conflict_log


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, default=REPO_ROOT / "logs" / "conflict.jsonl")
    parser.add_argument("--run-id", help="Select a retained run instead of the latest one.")
    parser.add_argument("--dcs-log", type=Path, help="Override automatic DCS profile selection.")
    args = parser.parse_args()
    try:
        report = summarize_conflict_log(args.log, run_id=args.run_id, dcs_log=args.dcs_log)
    except (OSError, ValueError) as exc:
        print(f"Cannot read conflict diagnostics: {exc}")
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
