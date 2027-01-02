"""CLI for the pre-push review-fix gate: review-fix [--repo PATH] [--max-rounds N]."""

import argparse
import logging
import os
import sys
from pathlib import Path

from review_watch.reviewfix import MAX_ROUNDS, GateError, run_gate


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="review-fix",
        description="Sync the default branch, review the diff locally, fix findings, "
        "and write the push-gate attestation.",
    )
    parser.add_argument("--repo", default=".", help="repository path (default: cwd)")
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=MAX_ROUNDS,
        help=f"review-fix iterations before escalating (default: {MAX_ROUNDS})",
    )
    parser.add_argument("--dry-run", action="store_true", help="inspect and report only")
    parser.add_argument(
        "--no-escalate",
        action="store_true",
        help="disable the context-rich escalation round after --max-rounds",
    )
    parser.add_argument(
        "--merge-roles",
        action="store_true",
        default=os.getenv("REVIEW_FIX_MERGE_ROLES") == "1",
        help="one session per round reviews then fixes; next round re-verifies",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("REVIEW_FIX_MODEL") or os.getenv("DEVIN_MODEL"),
        help="model for review and fix sessions (env: REVIEW_FIX_MODEL or DEVIN_MODEL)",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="review-fix: %(message)s",
    )
    try:
        return run_gate(
            Path(args.repo),
            max_rounds=args.max_rounds,
            dry_run=args.dry_run,
            model=args.model,
            escalate=not args.no_escalate,
            merge_roles=args.merge_roles,
        )
    except GateError as e:
        print(f"review-fix: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
