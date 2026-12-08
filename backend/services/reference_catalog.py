"""Bounded candidate retrieval from the bundled, incomplete Indian reference catalog.

The bundled approvals and brand mappings are leads for identity resolution. They
do not establish current Indian market registration or regulatory coverage.
"""
from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz

from services.pharma_identity import Product, normalize_text

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "cdsco_registry.db"


def _manufacturer(value: str | None) -> str:
    return "" if not value or value.strip().casefold() in {"unknown", "n/a", "not available"} else value.strip()


@lru_cache(maxsize=4)
def _bundle_version(path: str, size: int, mtime_ns: int) -> str:
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return f"bundled_sha256:{digest}"


def _retrieve(path: Path, *, identifier: str, name: str, ingredient: str, limit: int) -> list[Product]:
    if not path.is_file():
        return []
    limit = max(1, min(limit, 20))
    tokens = normalize_text(name or ingredient).split()
    prefix = tokens[0][:3] if tokens and len(tokens[0]) >= 3 else ""
    if not identifier and not prefix:
        return []
    found: dict[str, Product] = {}
    stat = path.stat()
    bundle_version = _bundle_version(str(path), stat.st_size, stat.st_mtime_ns)
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2) as conn:
        conn.row_factory = sqlite3.Row
        if identifier:
            rows = conn.execute("SELECT cdsco_code, generic_name, manufacturer FROM indian_drugs WHERE cdsco_code = ? LIMIT 1", (identifier,))
            for row in rows:
                found[row["cdsco_code"]] = Product(row["cdsco_code"], row["generic_name"], row["generic_name"], manufacturer=_manufacturer(row["manufacturer"]), jurisdiction="IN", source="bundled_cdsco_approvals_unreviewed", bundle_version=bundle_version, review_status="unreviewed")
        if prefix:
            # The first token is a bounded indexable prefix, then the resolver checks
            # the full pharmaceutical fields. No unbounded fuzzy corpus scan.
            rows = conn.execute("SELECT cdsco_code, generic_name, manufacturer FROM indian_drugs WHERE generic_name LIKE ? LIMIT ?", (prefix + "%", limit * 20))
            for row in rows:
                found[row["cdsco_code"]] = Product(row["cdsco_code"], row["generic_name"], row["generic_name"], manufacturer=_manufacturer(row["manufacturer"]), jurisdiction="IN", source="bundled_cdsco_approvals_unreviewed", bundle_version=bundle_version, review_status="unreviewed")
            rows = conn.execute("SELECT brand_name, generic_name, manufacturer FROM brand_mappings WHERE brand_name LIKE ? LIMIT ?", (prefix + "%", limit * 10))
            for row in rows:
                key = "brand:" + row["brand_name"].casefold()
                found[key] = Product(key, row["brand_name"], row["generic_name"], manufacturer=_manufacturer(row["manufacturer"]), jurisdiction="IN", source="bundled_brand_mapping_unreviewed", bundle_version=bundle_version, review_status="unreviewed")
    target = normalize_text(name or ingredient)
    ordered = sorted(found.values(), key=lambda p: (-fuzz.ratio(target, normalize_text(p.name)), p.identifier, p.name))
    return ordered[:limit]


async def retrieve_candidates(*, identifier: str = "", name: str = "", ingredient: str = "", limit: int = 12, path: Path = CATALOG_PATH) -> list[Product]:
    return await asyncio.to_thread(_retrieve, path, identifier=identifier[:80], name=name[:160], ingredient=ingredient[:160], limit=limit)
