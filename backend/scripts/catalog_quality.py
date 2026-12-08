"""Read-only quality inventory for the bundled CDSCO approvals and brand mappings."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from services.reference_catalog import CATALOG_PATH


def known(value: object) -> bool:
    return bool(value and str(value).strip().casefold() not in {"unknown", "n/a", "not available", "none"})


def report(path: Path = CATALOG_PATH) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        approvals = [dict(row) for row in conn.execute("SELECT cdsco_code,generic_name,manufacturer,approval_date FROM indian_drugs")]
        brands = [dict(row) for row in conn.execute("SELECT brand_name,generic_name,manufacturer FROM brand_mappings")]
        metadata = dict(conn.execute("SELECT key,value FROM metadata"))
    codes = Counter(row["cdsco_code"] for row in approvals if known(row["cdsco_code"]))
    names: dict[str, set[str]] = defaultdict(set)
    for row in approvals:
        if known(row["generic_name"]):
            names[row["generic_name"].strip().casefold()].add((row["manufacturer"] or "").strip().casefold())
    generic_counts = Counter(row["generic_name"].strip().casefold() for row in approvals if known(row["generic_name"]))
    return {
        "catalog": str(path), "bundle_sha256": digest, "source_revision": None,
        "jurisdiction": "IN (bundled candidate data; market-registration authority unverified)",
        "review_status": "unreviewed", "freshness": "unknown",
        "metadata_last_updated": metadata.get("last_updated"),
        "approval_rows": len(approvals), "brand_mapping_rows": len(brands),
        "approval_fields_present": {
            "local_identifier": sum(known(row["cdsco_code"]) for row in approvals),
            "generic_name": sum(known(row["generic_name"]) for row in approvals),
            "manufacturer": sum(known(row["manufacturer"]) for row in approvals),
            "approval_date_text": sum(known(row["approval_date"]) for row in approvals),
            "strength": 0, "dosage_form": 0, "release_form": 0,
        },
        "brand_fields_present": {
            "brand_name": sum(known(row["brand_name"]) for row in brands),
            "generic_name": sum(known(row["generic_name"]) for row in brands),
            "manufacturer": sum(known(row["manufacturer"]) for row in brands),
            "strength": 0, "dosage_form": 0, "release_form": 0,
        },
        "duplicate_local_identifiers": sum(count - 1 for count in codes.values() if count > 1),
        "repeated_generic_name_groups": sum(count > 1 for count in generic_counts.values()),
        "repeated_name_multiple_manufacturers": sum(len(manufacturers - {"", "unknown"}) > 1 for manufacturers in names.values()),
        "limitations": ["Bundle hash is a local file version, not an official source revision.",
                        "Repeated generic names may represent legitimate approvals; counts are review leads.",
                        "No strength or dosage-form columns exist in this bundled catalog."],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=CATALOG_PATH)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = json.dumps(report(args.db), indent=2, ensure_ascii=False) + "\n"
    if args.out:
        args.out.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
