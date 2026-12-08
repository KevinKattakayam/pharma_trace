"""Validate a bounded offline bundle against an operator trust file and explicit time.

Usage: python -m scripts.validate_offline_bundle bundle.json trust.json YYYY-MM-DDTHH:MM:SS+00:00
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from services.offline_bundle import MAX_BUNDLE_BYTES, validate_bundle


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    bundle_path, trust_path = map(Path, sys.argv[1:3])
    if bundle_path.stat().st_size > MAX_BUNDLE_BYTES + 100_000:
        print(json.dumps({"state": "invalid", "reason": "oversized"}))
        return 1
    try:
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        trusted = json.loads(trust_path.read_text(encoding="utf-8"))
        when = datetime.fromisoformat(sys.argv[3].replace("Z", "+00:00"))
        if when.tzinfo is None:
            raise ValueError("reference time must include an offset")
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        print(json.dumps({"state": "invalid_input", "reason": type(exc).__name__}))
        return 1
    result = validate_bundle(bundle, trusted_keys=trusted, now=when)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["state"] == "valid_scoped" else 1


if __name__ == "__main__":
    raise SystemExit(main())
