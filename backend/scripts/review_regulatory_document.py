"""Offline operator review of staged regulator alerts.

This CLI is for an access-controlled local store, not a remotely authenticated
administration API. Configure OS file permissions and distinct operator accounts.
"""
from __future__ import annotations

import argparse
import json
import os
import pwd
from pathlib import Path

from services.regulatory_snapshot import action_history, draft_rows, review_row, transition


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--revision", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show")
    review = sub.add_parser("review-row")
    review.add_argument("--row", type=int, required=True)
    review.add_argument("--corrected-json", type=Path, required=True)
    for command in ("submit", "approve", "publish", "supersede"):
        sub.add_parser(command)
    args = parser.parse_args()
    actor = pwd.getpwuid(os.getuid()).pw_name
    if args.command == "show":
        print(json.dumps({"rows": draft_rows(args.store, args.revision),
                          "actions": action_history(args.store, args.revision)}, indent=2))
    elif args.command == "review-row":
        replacement = json.loads(args.corrected_json.read_text(encoding="utf-8"))
        review_row(args.store, args.revision, args.row, replacement, actor, role="reviewer")
    else:
        state, role = {"submit": ("REVIEW_REQUIRED", "reviewer"),
                       "approve": ("APPROVED", "approver"),
                       "publish": ("PUBLISHED", "publisher"),
                       "supersede": ("SUPERSEDED", "publisher")}[args.command]
        transition(args.store, args.revision, state, actor, role=role)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
