"""Bounded, signed JSON offline bundles with explicit coverage and atomic activation."""
from __future__ import annotations

import base64
import fcntl
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from services.portable_report import canonical_bytes, digest

BUNDLE_VERSION = "pt-offline-bundle-1"
MAX_BUNDLE_BYTES = 2_000_000
MAX_RECORDS = 1000


def _aware(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("bundle timestamps require an offset")
    return timestamp.astimezone(timezone.utc)


def _eligible(record: dict) -> bool:
    from services.regulatory_snapshot import trusted_url

    source_id = str(record.get("source_id") or "")
    try:
        trusted_url(record["source_url"])
    except (KeyError, ValueError, TypeError):
        return False
    return (not source_id.casefold().startswith(("sample:", "synthetic:"))
            and record.get("review_status") == "reviewed" and record.get("publication_status") == "published"
            and record.get("dataset") == "regulator" and not record.get("superseded")
            and record.get("source_revision") and source_id)


def _eligible_policy(policy: dict) -> bool:
    from services.regulatory_snapshot import trusted_url

    try:
        trusted_url(policy["official_url"])
    except (KeyError, ValueError, TypeError):
        return False
    return (not str(policy.get("source_id") or "").casefold().startswith(("sample:", "synthetic:"))
            and policy.get("review_status") == "reviewed" and policy.get("publication_status") == "published"
            and policy.get("dataset") == "regulator" and policy.get("source_revision")
            and policy.get("official_url") and policy.get("version"))


def _reviewed_scope(item: dict) -> bool:
    return (item.get("reviewed") is True and item.get("complete") is True and item.get("current") is True
            and item.get("dataset") == "regulator" and item.get("source_id") and item.get("source_revision")
            and item.get("jurisdiction") and item.get("scope") and item.get("source_as_of")
            and item.get("reviewed_coverage") is True)


def create_bundle(*, bundle_id: str, sequence: int, created_at: str, expires_at: str,
                  jurisdiction: str, coverage: list[dict], records: list[dict],
                  references: list[dict] | None = None, policies: list[dict] | None = None,
                  signing_key_b64: str | None = None,
                  key_id: str | None = None) -> dict:
    if not bundle_id or len(bundle_id) > 100 or sequence < 1 or len(records) > MAX_RECORDS:
        raise ValueError("invalid bundle identity or record count")
    if not jurisdiction or len(jurisdiction) > 30 or len(coverage) > 50:
        raise ValueError("invalid jurisdiction or coverage")
    if _aware(expires_at) <= _aware(created_at):
        raise ValueError("bundle expiry must follow creation")
    if any(not _eligible(item) for item in records):
        raise ValueError("draft, sample, synthetic or superseded records cannot enter an authoritative bundle")
    if len(references or []) > MAX_RECORDS:
        raise ValueError("too many candidate references")
    if len(policies or []) > 100 or any(not _eligible_policy(item) for item in (policies or [])):
        raise ValueError("unreviewed or unsupported policy cannot enter bundle")
    # Candidate references are leads only, even when carried for lookup.
    references = [{**item, "authority": "candidate_only"} for item in (references or [])]
    content = {"schema_version": BUNDLE_VERSION, "bundle_id": bundle_id, "sequence": sequence,
               "created_at": created_at, "expires_at": expires_at, "jurisdiction": jurisdiction,
               "coverage": coverage, "records": records, "candidate_references": references,
               "policies": policies or []}
    if len(canonical_bytes(content)) > MAX_BUNDLE_BYTES:
        raise ValueError("bundle exceeds size limit")
    content_digest = digest(content)
    signature = None
    if signing_key_b64 and key_id:
        key = base64.b64decode(signing_key_b64, validate=True)
        if len(key) != 32 or not key_id.isascii() or len(key_id) > 80:
            raise ValueError("invalid Ed25519 signing configuration")
        private = Ed25519PrivateKey.from_private_bytes(key)
        signed = {"domain": BUNDLE_VERSION, "bundle_id": bundle_id, "sequence": sequence,
                  "content_digest": content_digest, "key_id": key_id}
        signature = {"algorithm": "Ed25519", "key_id": key_id,
                     "public_key_b64": base64.b64encode(private.public_key().public_bytes(
                         Encoding.Raw, PublicFormat.Raw)).decode(),
                     "value_b64": base64.b64encode(private.sign(canonical_bytes(signed))).decode()}
    return {"format": BUNDLE_VERSION, "content": content, "content_digest": content_digest,
            "signature": signature}


def validate_bundle(bundle: dict, *, trusted_keys: dict[str, str],
                    now: datetime | None, allow_unsigned_dev: bool = False) -> dict:
    if not isinstance(bundle, dict) or bundle.get("format") != BUNDLE_VERSION:
        return {"state": "incompatible"}
    try:
        content = bundle["content"]
        if content.get("schema_version") != BUNDLE_VERSION or len(canonical_bytes(content)) > MAX_BUNDLE_BYTES:
            return {"state": "incompatible"}
        if len(content["records"]) > MAX_RECORDS or len(content.get("candidate_references", [])) > MAX_RECORDS or len(content.get("policies", [])) > 100:
            return {"state": "invalid"}
        if any(not _eligible(item) for item in content["records"]) or any(not _eligible_policy(item) for item in content.get("policies", [])):
            return {"state": "invalid", "reason": "ineligible record"}
        if digest(content) != bundle["content_digest"]:
            return {"state": "invalid", "reason": "digest mismatch"}
        signature = bundle.get("signature")
        if signature:
            if signature.get("algorithm") != "Ed25519":
                return {"state": "incompatible", "reason": "unsupported signature"}
            key_bytes = base64.b64decode(signature["public_key_b64"], validate=True)
            signed = {"domain": BUNDLE_VERSION, "bundle_id": content["bundle_id"],
                      "sequence": content["sequence"], "content_digest": bundle["content_digest"],
                      "key_id": signature["key_id"]}
            Ed25519PublicKey.from_public_bytes(key_bytes).verify(
                base64.b64decode(signature["value_b64"], validate=True), canonical_bytes(signed))
            if trusted_keys.get(signature["key_id"]) != signature["public_key_b64"]:
                return {"state": "untrusted_signer"}
        elif not allow_unsigned_dev:
            return {"state": "unsigned"}
        created = _aware(content["created_at"])
        expiry = _aware(content["expires_at"])
        if expiry <= created:
            return {"state": "invalid", "reason": "invalid time window"}
        if now is None:
            return {"state": "freshness_unknown", "coverage": content["coverage"]}
        if now.tzinfo is None:
            return {"state": "clock_uncertain", "coverage": content["coverage"]}
        now = now.astimezone(timezone.utc)
        if now < created:
            return {"state": "clock_uncertain", "coverage": content["coverage"]}
        if now >= expiry:
            return {"state": "expired", "coverage": content["coverage"]}
        if not content["coverage"] or any(not _reviewed_scope(item) for item in content["coverage"]):
            return {"state": "partially_covered", "coverage": content["coverage"]}
        return {"state": "valid_scoped", "coverage": content["coverage"]}
    except (KeyError, TypeError, ValueError, InvalidSignature, OverflowError, RecursionError):
        return {"state": "invalid"}


def lookup_alerts(bundle: dict, *, product_id: str, batch: str,
                  trusted_keys: dict[str, str], now: datetime | None) -> dict:
    state = validate_bundle(bundle, trusted_keys=trusted_keys, now=now)
    if state["state"] not in {"valid_scoped", "partially_covered", "expired", "freshness_unknown", "clock_uncertain"}:
        return {"matches": [], "bundle_state": state["state"], "interpretation": "bundle_unusable"}
    content = bundle["content"]
    matches = [record for record in content["records"] if record.get("product_id") == product_id
               and record.get("batch") == batch and _eligible(record)]
    return {"matches": matches, "checked_scope": content["coverage"], "bundle_state": state["state"],
            "interpretation": "historical_exact_match_in_bundle_scope" if matches and state["state"] != "valid_scoped"
                else "exact_match_in_current_bundle_scope" if matches else
                "no_match_in_reviewed_scope_only" if state["state"] == "valid_scoped" else "no_current_negative_conclusion"}


class BundleStore:
    """One active JSON bundle, one retained predecessor; no archive extraction."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.active = directory / "active.json"
        self.previous = directory / "previous.json"

    def read_active(self) -> dict | None:
        if not self.active.exists():
            return None
        if self.active.stat().st_size > MAX_BUNDLE_BYTES + 100_000:
            raise ValueError("stored bundle exceeds size limit")
        return json.loads(self.active.read_text(encoding="utf-8"))

    def activate(self, bundle: dict, *, trusted_keys: dict[str, str], now: datetime,
                 allow_unsigned_dev: bool = False) -> dict:
        from config import get_settings
        if allow_unsigned_dev and get_settings().is_strict:
            raise ValueError("unsigned bundles cannot be activated in strict mode")
        state = validate_bundle(bundle, trusted_keys=trusted_keys, now=now, allow_unsigned_dev=allow_unsigned_dev)
        if state["state"] not in {"valid_scoped", "partially_covered", "freshness_unknown"}:
            raise ValueError(f"bundle activation rejected: {state['state']}")
        raw = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > MAX_BUNDLE_BYTES + 100_000:
            raise ValueError("bundle exceeds storage limit")
        lock_path = self.directory / ".activation.lock"
        with lock_path.open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = self.read_active()
            if current:
                old = current["content"]
                new = bundle["content"]
                if new["sequence"] < old["sequence"] or (new["sequence"] == old["sequence"] and
                    new["bundle_id"] != old["bundle_id"]):
                    raise ValueError("older or conflicting bundle cannot replace active bundle")
                if new["sequence"] == old["sequence"] and bundle["content_digest"] == current["content_digest"]:
                    return {"status": "already_active", "bundle_id": new["bundle_id"]}
                if new["sequence"] == old["sequence"]:
                    raise ValueError("same sequence has different content")
            fd, name = tempfile.mkstemp(prefix=".bundle-", dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(raw)
                    output.flush()
                    os.fsync(output.fileno())
                if current:
                    old_tmp = self.directory / ".previous-next"
                    old_tmp.write_bytes(self.active.read_bytes())
                    os.replace(old_tmp, self.previous)
                os.replace(name, self.active)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            return {"status": "activated", "bundle_id": bundle["content"]["bundle_id"],
                    "freshness": state["state"]}


def create_from_published_store(*, source_store: Path, bundle_id: str, sequence: int,
                                created_at: str, expires_at: str, jurisdiction: str,
                                coverage: list[dict], signing_key_b64: str | None,
                                key_id: str | None) -> dict:
    """Export actual eligible published revisions; never invent coverage or IDs."""
    from services.regulatory_snapshot import published_alerts, published_policies

    alerts = published_alerts(source_store)
    policies = published_policies(source_store)
    return create_bundle(bundle_id=bundle_id, sequence=sequence, created_at=created_at,
        expires_at=expires_at, jurisdiction=jurisdiction, coverage=coverage, records=alerts,
        policies=policies, signing_key_b64=signing_key_b64, key_id=key_id)
