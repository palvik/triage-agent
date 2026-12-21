"""Show how the failures of a case are grouped.

Usage (from triage-agent/):
    python -m triage.cli cases/8939df930
    python -m triage.cli cases/8939df930 --results results-full --frames 2
    python -m triage.cli cases/fec249424 --json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from triage.diff import parse_diff
from triage.grouping import DEFAULT_FRAMES, group_by_signature, group_failures
from triage.junit import parse_reports


def main(argv: list[str] | None = None) -> int:
    """Print the failure groups of a case (no LLM): pass 1 by signature, then the hunk merge."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("case", type=Path, help="case folder with change.diff and results/")
    ap.add_argument("--results", default="results", help="results subfolder (default: results)")
    ap.add_argument("--frames", type=int, default=DEFAULT_FRAMES, help="WireMock frames in the signature")
    ap.add_argument("--no-merge", action="store_true", help="pass 1 only (no hunk merge)")
    ap.add_argument("--json", action="store_true", help="print groups as JSON")
    args = ap.parse_args(argv)

    run = parse_reports(args.case / args.results)
    diff_path = args.case / "change.diff"
    hunks = parse_diff(diff_path.read_text(encoding="utf-8")) if diff_path.exists() else []
    pass1 = group_by_signature(run.failed, args.frames)
    groups = pass1 if args.no_merge else group_failures(run.failed, hunks, args.frames)

    if args.json:
        out = [
            {
                "id": g.id,
                "signatures": g.signatures,
                "hunks": g.hunks,
                "tests": [f.test_id for f in g.failures],
            }
            for g in groups
        ]
        print(json.dumps(out, indent=2))
        return 0

    print(
        f"{args.case.name}: {run.tests} tests, {len(run.failed)} failed, {len(hunks)} diff hunks"
        f" -> {len(pass1)} signature groups -> {len(groups)} groups"
    )
    for g in groups:
        print(f"\n[{g.id}] {g.size} failure(s)")
        for sig in g.signatures:
            print(f"  signature: {sig}")
        for h in g.hunks:
            print(f"  hunk:      {h}")
        if not g.hunks:
            print("  hunk:      - (no frame inside the diff)")
        for f in g.failures:
            print(f"  test:      {f.test_id}  [{f.type}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
