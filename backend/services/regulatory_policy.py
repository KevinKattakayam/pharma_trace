"""Versioned packaging-field policy selection; no current law is bundled here."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from services.regulatory_snapshot import trusted_url


@dataclass(frozen=True)
class Policy:
    identifier: str
    version: str
    jurisdiction: str
    official_url: str
    source_revision: str
    effective_on: date
    superseded_on: date | None
    product_categories: tuple[str, ...]
    required_fields: tuple[str, ...]
    review_status: str
    publication_status: str
    dataset: str

    @classmethod
    def from_dict(cls, data: dict) -> "Policy":
        trusted_url(data["official_url"])
        if not data.get("identifier") or not data.get("source_revision") or len(data["source_revision"]) > 80:
            raise ValueError("policy requires an identified source revision")
        allowed_fields = {"batch", "expiry", "manufactured", "manufacturer", "product_name", "strength", "dosage_form"}
        fields = tuple(data.get("required_fields", ()))
        if not fields or not set(fields) <= allowed_fields:
            raise ValueError("unsupported required packaging field")
        effective = date.fromisoformat(data["effective_on"])
        superseded = date.fromisoformat(data["superseded_on"]) if data.get("superseded_on") else None
        if superseded and superseded <= effective:
            raise ValueError("policy supersession must follow its effective date")
        if not data.get("product_categories") or len(data["product_categories"]) > 20:
            raise ValueError("policy categories must be bounded and explicit")
        return cls(identifier=data["identifier"], version=data["version"], jurisdiction=data["jurisdiction"],
                   official_url=data["official_url"], source_revision=data["source_revision"],
                   effective_on=effective, superseded_on=superseded,
                   product_categories=tuple(data["product_categories"]), required_fields=fields,
                   review_status=data["review_status"], publication_status=data["publication_status"],
                   dataset=data.get("dataset", "unknown"))


def select_policy(policies: list[Policy], *, jurisdiction: str, category: str | None,
                  on_date: date, allow_synthetic: bool = False) -> tuple[str, Policy | None]:
    if not category:
        return "applicability_unknown", None
    eligible = [p for p in policies if p.jurisdiction == jurisdiction and category in p.product_categories
                and (allow_synthetic or p.dataset == "regulator")
                and p.review_status == "reviewed" and p.publication_status == "published"
                and p.effective_on <= on_date and (p.superseded_on is None or on_date < p.superseded_on)]
    eligible.sort(key=lambda p: (p.effective_on, p.version), reverse=True)
    if len(eligible) > 1 and eligible[0].effective_on == eligible[1].effective_on:
        return "ambiguous_policy", None
    return ("applicable", eligible[0]) if eligible else ("unavailable", None)


def load_policies(path: Path) -> list[Policy]:
    if not path.is_file():
        return []
    if path.suffix in {".sqlite", ".db"}:
        from services.regulatory_snapshot import published_policies
        raw = published_policies(path)
    else:
        from config import get_settings
        if get_settings().is_strict:
            raise ValueError("production policy bundles must use the reviewed revision store")
        raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or len(raw) > 1000:
        raise ValueError("policy bundle must be a bounded list")
    return [Policy.from_dict(item) for item in raw]
