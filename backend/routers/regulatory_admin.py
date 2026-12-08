"""Authenticated local regulatory review API; actors come only from verified JWTs."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from config import get_settings
from dependencies import require_role
from models.schemas import CurrentUser
from scripts.ingest_regulatory_document import MAX_BYTES, ingest_content
from services.regulatory_snapshot import (
    action_history,
    add_drafts,
    discover_revisions,
    draft_rows,
    review_row,
    stage,
    transition,
)

router = APIRouter(prefix="/regulatory/admin", tags=["regulatory review"])


class Drafts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[dict] = Field(min_length=1, max_length=5000)


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replacement: dict


def _store() -> Path:
    configured = get_settings().regulatory_store_path
    if not configured:
        raise HTTPException(status_code=503, detail="Regulatory review store is not configured")
    return Path(configured)


def _run(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/sources")
async def ingest_source(request: Request, source_id: str = Query(min_length=1, max_length=60),
                        source_url: str = Query(max_length=2048),
                        document_type: Literal["alert_pdf", "alert_csv", "policy_pdf"] = "alert_pdf",
                        month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
                        publication_date: str | None = None,
                        user: CurrentUser = Depends(require_role("admin"))):
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="Regulatory artifact exceeds 20 MB")
    if document_type == "policy_pdf":
        if not content.startswith(b"%PDF-"):
            raise HTTPException(status_code=422, detail="PDF signature missing")
        return await asyncio.to_thread(_run, stage, _store(), source_id=source_id,
            source_url=source_url, content=bytes(content), parser_version="manual_policy_draft_v1",
            publication_date=publication_date, actor=user.user_id)
    return await asyncio.to_thread(_run, ingest_content, store=_store(), source_id=source_id,
        source_url=source_url, content=bytes(content), kind=".pdf" if document_type == "alert_pdf" else ".csv",
        month=month, publication_date=publication_date, actor=user.user_id)


@router.post("/sources/{revision}/drafts")
async def create_drafts(revision: str, body: Drafts, user: CurrentUser = Depends(require_role("admin"))):
    store = _store()
    count = await asyncio.to_thread(_run, add_drafts, store, revision, body.rows)
    await asyncio.to_thread(_run, transition, store, revision, "EXTRACTED_DRAFT", user.user_id, role="extractor")
    return {"revision": revision, "drafts": count, "status": "EXTRACTED_DRAFT"}


@router.get("/sources")
async def source_inventory(limit: int = Query(default=20, ge=1, le=50),
                           offset: int = Query(default=0, ge=0, le=100_000),
                           source_id: str | None = Query(default=None, max_length=60),
                           status: str | None = Query(default=None, max_length=32),
                           user: CurrentUser = Depends(require_role("regulator"))):
    return await asyncio.to_thread(_run, discover_revisions, _store(), limit=limit,
                                   offset=offset, source_id=source_id, status=status)


@router.get("/sources/{revision}")
async def get_source(revision: str, user: CurrentUser = Depends(require_role("regulator"))):
    store = _store()
    rows, actions = await asyncio.gather(asyncio.to_thread(draft_rows, store, revision),
                                         asyncio.to_thread(action_history, store, revision))
    return {"revision": revision, "rows": rows, "actions": actions}


@router.patch("/sources/{revision}/drafts/{row_number}")
async def correct_row(revision: str, row_number: int, body: Correction,
                      user: CurrentUser = Depends(require_role("regulator"))):
    await asyncio.to_thread(_run, review_row, _store(), revision, row_number, body.replacement,
                            user.user_id, role="reviewer")
    return {"revision": revision, "row_number": row_number, "reviewed_by": user.user_id}


@router.post("/sources/{revision}/{action}")
async def source_action(revision: str, action: Literal["submit", "approve", "publish", "reject", "supersede"],
                        user: CurrentUser = Depends(require_role("regulator"))):
    mapping = {"submit": ("REVIEW_REQUIRED", "reviewer"), "approve": ("APPROVED", "approver"),
               "publish": ("PUBLISHED", "publisher"), "reject": ("REJECTED", "approver"),
               "supersede": ("SUPERSEDED", "publisher")}
    state, role = mapping[action]
    if role != "reviewer" and user.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator approval required")
    if action == "approve":
        actions = await asyncio.to_thread(action_history, _store(), revision)
        if not any(entry["state"] == "FETCHED" and entry["role"] == "importer" for entry in actions):
            raise HTTPException(status_code=409, detail="Source import actor is unknown; approval requires provenance review")
    return await asyncio.to_thread(_run, transition, _store(), revision, state, user.user_id, role=role)
