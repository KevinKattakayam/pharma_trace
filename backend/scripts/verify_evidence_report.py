"""Independently verify a portable report without application or database access.

Usage: python -m scripts.verify_evidence_report report.json trust.json
The trust file maps key identifiers to base64-encoded Ed25519 public keys.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from services.portable_report import MAX_REPORT_BYTES, verify_report


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    path, trust_path = map(Path, sys.argv[1:])
    if path.stat().st_size > MAX_REPORT_BYTES + 100_000:
        print(json.dumps({"status": "invalid_report", "reason": "oversized"}))
        return 1
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        trusted = json.loads(trust_path.read_text(encoding="utf-8"))
        if not isinstance(trusted, dict) or len(trusted) > 100:
            raise ValueError("invalid trust store")
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        print(json.dumps({"status": "invalid_input", "reason": type(exc).__name__}))
        return 1
    result = verify_report(report, trusted_keys=trusted)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "valid_trusted_signature" else 1


if __name__ == "__main__":
    raise SystemExit(main())
