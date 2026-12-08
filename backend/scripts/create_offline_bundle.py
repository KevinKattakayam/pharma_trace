"""Create a bounded offline bundle from eligible published local regulator revisions."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from services.offline_bundle import create_from_published_store


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True, help="reviewed local regulatory revision SQLite store")
    parser.add_argument("--bundle-id", required=True)
    parser.add_argument("--sequence", type=int, required=True)
    parser.add_argument("--created-at", required=True, help="ISO timestamp with offset")
    parser.add_argument("--expires-at", required=True, help="ISO timestamp with offset")
    parser.add_argument("--jurisdiction", required=True)
    parser.add_argument("--coverage-json", type=Path, required=True,
                        help="explicit reviewed coverage attestations, or an empty JSON array")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.coverage_json.stat().st_size > 100_000:
        raise ValueError("coverage attestations exceed size limit")
    coverage = json.loads(args.coverage_json.read_text(encoding="utf-8"))
    if not isinstance(coverage, list):
        raise ValueError("coverage must be a JSON list")
    bundle = create_from_published_store(source_store=args.store, bundle_id=args.bundle_id,
        sequence=args.sequence, created_at=args.created_at, expires_at=args.expires_at,
        jurisdiction=args.jurisdiction, coverage=coverage,
        signing_key_b64=os.getenv("PHARMATRACE_REPORT_SIGNING_KEY_B64"),
        key_id=os.getenv("PHARMATRACE_REPORT_KEY_ID"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"bundle_id": args.bundle_id, "records": len(bundle["content"]["records"]),
                      "policies": len(bundle["content"]["policies"]),
                      "signed": bundle["signature"] is not None, "content_digest": bundle["content_digest"]}))


if __name__ == "__main__":
    main()
