"""Owner-scoped replay, lineage, portable reports and bounded offline bundles."""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from config import get_settings
from dependencies import require_current_user
from models.exceptions import DatabaseReadError
from models.schemas import CurrentUser, StrictRequestModel
from services.evidence_store import read_child, read_run
from services.offline_bundle import MAX_BUNDLE_BYTES, BundleStore, validate_bundle
from services.portable_report import MAX_REPORT_BYTES, export_report, verify_report
from services.supabase import get_supabase
from services.verification_replay import (
    MAX_LINEAGE,
    compare_decisions,
    configured_regulatory_store,
    counterfactual,
    current_reassessment,
    current_source_reassessment,
    historical_replay,
)

router = APIRouter(prefix="/investigation", tags=["investigation"])
RUN_ID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


def _history_cursor(stamp: str, run_id: str, user: CurrentUser) -> str:
    payload = json.dumps({"v": 1, "t": stamp, "id": run_id, "u": user.user_id,
                          "c": user.clinic_id}, sort_keys=True, separators=(",", ":")).encode()
    signature = hmac.new(get_settings().jwt_secret.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode().rstrip("=")


def _parse_history_cursor(value: str, user: CurrentUser) -> tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        payload, signature = raw[:-32], raw[-32:]
        expected = hmac.new(get_settings().jwt_secret.encode(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("signature")
        data = json.loads(payload)
        stamp, run_id = data["t"], data["id"]
        parsed = datetime.fromisoformat(stamp)
        if (data["v"] != 1 or data["u"] != user.user_id or data["c"] != user.clinic_id
                or not isinstance(stamp, str) or len(stamp) > 40 or parsed.tzinfo is None
                or not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id)):
            raise ValueError("scope")
        return stamp, run_id
    except (ValueError, KeyError, TypeError, UnicodeDecodeError, binascii.Error):
        raise HTTPException(status_code=400, detail="Invalid history cursor") from None


@router.get("/actor")
async def actor(user: CurrentUser = Depends(require_current_user)):
    """Expose only the verified role needed for frontend capability presentation."""
    return {"role": user.role}


class HypotheticalEdit(StrictRequestModel):
    evidence_id: str = Field(min_length=1, max_length=100)
    normalized_value: str = Field(max_length=2048)


class CounterfactualRequest(StrictRequestModel):
    edits: list[HypotheticalEdit] = Field(min_length=1, max_length=16)
    as_of: date


async def _owned(run_id: str, user: CurrentUser) -> dict:
    if not RUN_ID.fullmatch(run_id):
        raise HTTPException(status_code=400, detail="Invalid verification reference")
    try:
        row = await read_run(run_id, user_id=user.user_id, clinic_id=user.clinic_id)
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
    if row is None:
        raise HTTPException(status_code=404, detail="Evidence run not found")
    return row


def _bundle_store() -> BundleStore:
    configured = os.getenv("PHARMATRACE_BUNDLE_DIR")
    if not configured:
        raise HTTPException(status_code=503, detail="Offline bundle storage is not configured")
    try:
        return BundleStore(Path(configured))
    except OSError:
        raise HTTPException(status_code=503, detail="Offline bundle storage is unavailable") from None


def _trusted() -> dict[str, str]:
    try:
        value = json.loads(os.getenv("PHARMATRACE_REPORT_TRUSTED_KEYS_JSON", "{}"))
        if not isinstance(value, dict) or len(value) > 100:
            raise ValueError("invalid trust store")
        return value
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=503, detail="Signing trust store is unavailable") from None


@router.get("/history")
async def history(limit: int = Query(default=20, ge=1, le=50),
                  cursor: str | None = Query(default=None, max_length=1024),
                  user: CurrentUser = Depends(require_current_user)):
    before = _parse_history_cursor(cursor, user) if cursor else None
    try:
        rows = await get_supabase().evidence_page(user_id=user.user_id, clinic_id=user.clinic_id,
                                                  limit=limit + 1, before=before)
    except (DatabaseReadError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
    owned = rows[:limit]
    next_cursor = _history_cursor(owned[-1]["created_at"], owned[-1]["id"], user) if len(rows) > limit else None
    return {"runs": [{"id": row["id"], "parent_run_id": row.get("parent_run_id"),
                      "created_at": row.get("created_at"), "assessment": row.get("assessment"),
                      "policy_version": row.get("policy_version")} for row in owned],
            "next_cursor": next_cursor, "has_more": next_cursor is not None}


@router.get("/runs/{run_id}/lineage")
async def lineage(run_id: str, user: CurrentUser = Depends(require_current_user)):
    row = await _owned(run_id, user)
    ancestors = [row]
    seen = {row["id"]}
    while ancestors[-1].get("parent_run_id"):
        if len(ancestors) >= MAX_LINEAGE:
            raise HTTPException(status_code=409, detail="Evidence lineage exceeds limit")
        parent_id = ancestors[-1]["parent_run_id"]
        if parent_id in seen:
            raise HTTPException(status_code=409, detail="Evidence lineage cycle")
        parent = await _owned(parent_id, user)
        seen.add(parent_id)
        ancestors.append(parent)
    ancestors.reverse()
    current = row
    while len(seen) < MAX_LINEAGE:
        try:
            child = await read_child(current["id"], user_id=user.user_id, clinic_id=user.clinic_id)
        except (DatabaseReadError, sqlite3.Error):
            raise HTTPException(status_code=503, detail="Evidence storage unavailable") from None
        if child is None:
            break
        if child["id"] in seen or child.get("parent_run_id") != current["id"]:
            raise HTTPException(status_code=409, detail="Inconsistent evidence lineage")
        seen.add(child["id"])
        ancestors.append(child)
        current = child
    summaries = [{"id": item["id"], "parent_run_id": item.get("parent_run_id"),
                  "assessment": item.get("assessment"), "policy_version": item.get("policy_version"),
                  "created_at": item.get("created_at")} for item in ancestors]
    return {"requested_run_id": run_id, "head_run_id": current["id"], "runs": summaries,
            "comparisons": [compare_decisions(a, b) for a, b in zip(ancestors, ancestors[1:], strict=False)],
            "truncated": len(seen) >= MAX_LINEAGE}


@router.get("/runs/{run_id}/replay")
async def replay(run_id: str, user: CurrentUser = Depends(require_current_user)):
    return await asyncio.to_thread(historical_replay, await _owned(run_id, user))


@router.get("/runs/{run_id}/reassess")
async def reassess(run_id: str, as_of: date,
                   include_sources: bool = False,
                   source_revision: str | None = Query(default=None, max_length=100),
                   user: CurrentUser = Depends(require_current_user)):
    row = await _owned(run_id, user)
    if not include_sources and source_revision is None:
        return current_reassessment(row, as_of=as_of)
    try:
        return await current_source_reassessment(row, as_of=as_of,
            regulatory_store=configured_regulatory_store(), source_revision=source_revision)
    except (OSError, sqlite3.Error, ValueError):
        raise HTTPException(status_code=503, detail="Regulatory source storage unavailable") from None


@router.get("/runs/{run_id}/compare/{other_id}")
async def compare(run_id: str, other_id: str, user: CurrentUser = Depends(require_current_user)):
    return compare_decisions(await _owned(run_id, user), await _owned(other_id, user))


@router.post("/runs/{run_id}/counterfactual")
async def hypothetical(run_id: str, body: CounterfactualRequest,
                       user: CurrentUser = Depends(require_current_user)):
    try:
        return counterfactual(await _owned(run_id, user), edits=[item.model_dump() for item in body.edits], as_of=body.as_of)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/runs/{run_id}/report")
async def report(run_id: str, user: CurrentUser = Depends(require_current_user)):
    try:
        return export_report(await _owned(run_id, user))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/reports/verify")
async def verify_portable(request: Request, user: CurrentUser = Depends(require_current_user)):
    raw = await request.body()
    if len(raw) > MAX_REPORT_BYTES + 100_000:
        raise HTTPException(status_code=413, detail="Report is too large")
    try:
        report = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise HTTPException(status_code=422, detail="Malformed report") from None
    return verify_report(report, trusted_keys=_trusted())


@router.get("/bundles/manifest")
async def bundle_manifest(user: CurrentUser = Depends(require_current_user)):
    try:
        bundle = _bundle_store().read_active()
    except (OSError, ValueError):
        raise HTTPException(status_code=503, detail="Offline bundle storage is unavailable") from None
    if bundle is None:
        return {"state": "missing"}
    state = validate_bundle(bundle, trusted_keys=_trusted(), now=datetime.now(timezone.utc))
    return {"state": state["state"], "bundle_id": bundle["content"]["bundle_id"],
            "sequence": bundle["content"]["sequence"], "coverage": bundle["content"]["coverage"],
            "expires_at": bundle["content"]["expires_at"], "content_digest": bundle["content_digest"]}


@router.get("/bundles/active")
async def active_bundle(user: CurrentUser = Depends(require_current_user)):
    try:
        bundle = _bundle_store().read_active()
    except (OSError, ValueError):
        raise HTTPException(status_code=503, detail="Offline bundle storage is unavailable") from None
    if bundle is None:
        raise HTTPException(status_code=404, detail="No active bundle")
    state = validate_bundle(bundle, trusted_keys=_trusted(), now=datetime.now(timezone.utc))
    if state["state"] not in {"valid_scoped", "partially_covered", "expired", "freshness_unknown", "clock_uncertain"}:
        raise HTTPException(status_code=409, detail="Active bundle failed integrity or compatibility validation")
    return {"state": state["state"], "bundle": bundle}


@router.post("/bundles/activate")
async def activate_bundle(request: Request, user: CurrentUser = Depends(require_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")
    raw = await request.body()
    if len(raw) > MAX_BUNDLE_BYTES + 100_000:
        raise HTTPException(status_code=413, detail="Bundle is too large")
    try:
        bundle = json.loads(raw)
        return _bundle_store().activate(bundle, trusted_keys=_trusted(), now=datetime.now(timezone.utc))
    except (ValueError, UnicodeDecodeError, KeyError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError:
        raise HTTPException(status_code=503, detail="Offline bundle storage is unavailable") from None
