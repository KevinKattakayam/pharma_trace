"""Deterministic product identity matching with conservative abstention."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Iterable

from rapidfuzz import fuzz

RESOLVER_VERSION = "pharma-identity-2026-12-08"


def normalize_text(value: str | None) -> str:
    return " ".join(re.findall(r"[\w]+", (value or "").casefold()))


def normalize_ingredients(value: str | None) -> tuple[str, ...]:
    """Combination order is immaterial; ingredient membership is not."""
    return tuple(sorted(normalize_text(part) for part in re.split(r"\s*(?:\+|/)\s*", value or "") if normalize_text(part)))


def normalize_strength(value: str | None) -> str:
    text = (value or "").strip().casefold().replace("μ", "u").replace("µ", "u")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mcg|ug|mg|g)(?:\s*/\s*(\d+(?:\.\d+)?)?\s*(ml|l))?", text)
    if not match:
        return text
    amount, unit = float(match[1]), match[2]
    mg = amount / 1000 if unit in {"mcg", "ug"} else amount * 1000 if unit == "g" else amount
    if match[4]:
        volume = float(match[3] or 1) * (1000 if match[4] == "l" else 1)
        return f"{mg / volume:g} mg/ml"
    return f"{mg:g} mg"


@dataclass(frozen=True)
class Product:
    identifier: str
    name: str
    ingredient: str = ""
    strength: str = ""
    dosage_form: str = ""
    release_form: str = ""
    manufacturer: str = ""
    jurisdiction: str = "unknown"
    source: str = "unknown"
    ingredient_strengths: tuple[tuple[str, str], ...] = ()
    bundle_version: str | None = None
    review_status: str = "unknown"
    freshness: str = "unknown"


@dataclass(frozen=True)
class Candidate:
    product: Product
    score: int
    matched: tuple[str, ...]
    missing: tuple[str, ...]


@dataclass(frozen=True)
class Resolution:
    status: str
    candidates: tuple[Candidate, ...]
    reason: str


def resolve(query: Product, products: Iterable[Product], *, limit: int = 5) -> Resolution:
    """Rank compatible candidates. Score describes field agreement, never authenticity."""
    candidates: list[Candidate] = []
    for product in products:
        matched = []
        missing = []
        if query.ingredient_strengths and product.ingredient_strengths:
            left_components = sorted((normalize_text(name), normalize_strength(strength)) for name, strength in query.ingredient_strengths)
            right_components = sorted((normalize_text(name), normalize_strength(strength)) for name, strength in product.ingredient_strengths)
            if left_components != right_components:
                continue
            matched.append("ingredient_strengths")
        for field in ("ingredient", "strength", "dosage_form", "release_form", "manufacturer"):
            left, right = getattr(query, field), getattr(product, field)
            if not left or not right:
                missing.append(field)
                continue
            a = normalize_strength(left) if field == "strength" else normalize_ingredients(left) if field == "ingredient" else normalize_text(left)
            b = normalize_strength(right) if field == "strength" else normalize_ingredients(right) if field == "ingredient" else normalize_text(right)
            if a != b:
                break
            matched.append(field)
        else:
            if query.identifier and product.identifier and query.identifier != product.identifier:
                continue
            exact_id = bool(query.identifier and product.identifier == query.identifier)
            name_similarity = fuzz.ratio(normalize_text(query.name), normalize_text(product.name)) if query.name else 0
            if not exact_id and name_similarity < 70 and len(matched) < 2:
                continue
            score = (100 if exact_id else int(name_similarity)) + 5 * len(matched)
            candidates.append(Candidate(product, score, tuple(matched), tuple(missing)))
    candidates.sort(key=lambda c: (-c.score, c.product.identifier, c.product.name))
    candidates = candidates[:max(1, min(limit, 20))]
    if not candidates:
        return Resolution("unresolved", (), "No compatible reference record")
    best = candidates[0]
    runner_up = candidates[1] if len(candidates) > 1 else None
    sufficiently_identified = bool(query.identifier and best.product.identifier == query.identifier) or (
        bool(query.name and query.ingredient and query.strength and query.dosage_form)
        and best.score >= 105
    )
    if sufficiently_identified and (runner_up is None or best.score - runner_up.score >= 15):
        return Resolution("resolved", tuple(candidates), "Distinct compatible reference record")
    return Resolution("ambiguous", tuple(candidates), "Identity needs distinguishing information")


def resolve_observed(captured: dict, reference: dict | None, *, catalog: Iterable[Product] = ()) -> dict:
    """Compare observed claims with consulted and catalog records; abstain on ambiguity."""
    catalog = list(catalog)[:20]
    if not reference and not catalog:
        return {"status": "ambiguous" if captured.get("brand_name") or captured.get("generic_name") else "unresolved",
                "candidates": [], "reason": "No reference record available to confirm the captured identity"}
    query = Product(
        identifier=str(captured.get("identifier") or ""),
        name=str(captured.get("brand_name") or captured.get("generic_name") or ""),
        ingredient=str(captured.get("generic_name") or ""),
        strength=str(captured.get("strength") or ""),
        dosage_form=str(captured.get("dosage_form") or ""),
        release_form=str(captured.get("release_form") or ""),
        manufacturer=str(captured.get("manufacturer") or ""),
    )
    products = catalog
    if reference:
        products.append(Product(
            identifier=str(reference.get("ndc") or reference.get("cdsco_code") or ""),
            name=str(reference.get("brand_name") or reference.get("generic_name") or ""),
            ingredient=str(reference.get("generic_name") or ""),
            strength=str(reference.get("strength") or ""),
            dosage_form=str(reference.get("dosage_form") or ""),
            release_form=str(reference.get("release_form") or ""),
            manufacturer=str(reference.get("manufacturer") or ""),
            jurisdiction=str(reference.get("jurisdiction") or "unknown"),
            source=str(reference.get("source") or "unknown"),
        ))
    result = resolve(query, products)
    status, reason = result.status, result.reason
    if status == "resolved" and result.candidates[0].product.source.endswith("_unreviewed"):
        status, reason = "ambiguous", "Catalog candidate is unreviewed and requires confirmation"
    return {"status": status, "reason": reason,
            "candidates": [{"product": asdict(candidate.product), "score": candidate.score,
                            "matched": list(candidate.matched), "missing": list(candidate.missing)}
                           for candidate in result.candidates]}
