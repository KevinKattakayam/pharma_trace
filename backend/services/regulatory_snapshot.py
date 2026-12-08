"""Offline regulatory artifact revisions and guarded publication workflow.

No public mutation route calls this module. Actor roles must come from a trusted
operator context, never from document contents or a verification request.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

TRUSTED_HOSTS = {"cdsco.gov.in", "www.cdsco.gov.in", "who.int", "www.who.int", "fda.gov", "www.fda.gov"}
TRANSITIONS = {"FETCHED": {"EXTRACTED_DRAFT", "FAILED"}, "EXTRACTED_DRAFT": {"REVIEW_REQUIRED", "FAILED"},
               "REVIEW_REQUIRED": {"APPROVED", "REJECTED", "FAILED"}, "APPROVED": {"PUBLISHED", "CORRECTED", "REJECTED"},
               "PUBLISHED": {"SUPERSEDED", "CORRECTED"}}
ROLES = {"EXTRACTED_DRAFT": "extractor", "REVIEW_REQUIRED": "reviewer", "APPROVED": "approver",
         "PUBLISHED": "publisher", "SUPERSEDED": "publisher", "CORRECTED": "publisher",
         "REJECTED": "approver", "FAILED": "extractor"}


def trusted_url(source_url: str) -> None:
    url = urlparse(source_url)
    if url.scheme != "https" or url.hostname not in TRUSTED_HOSTS or url.username or url.password or url.port not in (None, 443):
        raise ValueError("source must be an HTTPS official regulator URL")


@contextmanager
def _connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS source_revisions (
            revision TEXT PRIMARY KEY, source_id TEXT NOT NULL, source_url TEXT NOT NULL,
            previous_revision TEXT REFERENCES source_revisions(revision),
            content_hash TEXT NOT NULL, artifact BLOB NOT NULL, retrieved_at TEXT NOT NULL,
            publication_date TEXT, parser_version TEXT NOT NULL, status TEXT NOT NULL,
            reviewed_by TEXT, approved_by TEXT, UNIQUE(source_id, content_hash));
        CREATE INDEX IF NOT EXISTS source_revisions_current ON source_revisions(source_id,status);
        CREATE INDEX IF NOT EXISTS source_revisions_discovery ON source_revisions(retrieved_at DESC,revision DESC);
        CREATE TABLE IF NOT EXISTS extracted_alerts (
            revision TEXT NOT NULL REFERENCES source_revisions(revision), row_number INTEGER NOT NULL,
            record_json TEXT NOT NULL, PRIMARY KEY(revision,row_number));
        CREATE TABLE IF NOT EXISTS source_actions (
            id INTEGER PRIMARY KEY, revision TEXT NOT NULL REFERENCES source_revisions(revision),
            state TEXT NOT NULL, actor TEXT NOT NULL, role TEXT NOT NULL, acted_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS draft_corrections (
            id INTEGER PRIMARY KEY, revision TEXT NOT NULL REFERENCES source_revisions(revision),
            row_number INTEGER NOT NULL, original_json TEXT NOT NULL, corrected_json TEXT NOT NULL,
            actor TEXT NOT NULL, corrected_at TEXT NOT NULL);
    """)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _record(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys() if key != "artifact"}


def stage(path: Path, *, source_id: str, source_url: str, content: bytes,
          parser_version: str, publication_date: str | None = None,
          actor: str | None = None) -> dict:
    trusted_url(source_url)
    if not source_id or len(source_id) > 60 or not parser_version or len(parser_version) > 80:
        raise ValueError("invalid source identity or parser version")
    if publication_date:
        date.fromisoformat(publication_date)
    if not content or len(content) > 20_000_000:
        raise ValueError("source artifact must contain 1 to 20 MB")
    digest = hashlib.sha256(content).hexdigest()
    revision = f"{source_id}:{digest[:16]}"
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM source_revisions WHERE source_id=? AND content_hash=?", (source_id, digest)).fetchone()
        if existing:
            return _record(existing)
        previous = conn.execute("SELECT revision FROM source_revisions WHERE source_id=? ORDER BY rowid DESC LIMIT 1", (source_id,)).fetchone()
        conn.execute("""INSERT INTO source_revisions
            (revision,source_id,source_url,previous_revision,content_hash,artifact,retrieved_at,publication_date,parser_version,status)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (revision, source_id, source_url, previous[0] if previous else None,
            digest, content, datetime.now(timezone.utc).isoformat(), publication_date, parser_version, "FETCHED"))
        if actor:
            conn.execute("INSERT INTO source_actions(revision,state,actor,role,acted_at) VALUES (?,?,?,?,?)",
                         (revision, "FETCHED", actor, "importer", datetime.now(timezone.utc).isoformat()))
        return _record(conn.execute("SELECT * FROM source_revisions WHERE revision=?", (revision,)).fetchone())


def add_drafts(path: Path, revision: str, rows: list[dict]) -> int:
    if len(rows) > 5000:
        raise ValueError("too many extracted rows")
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = conn.execute("SELECT status FROM source_revisions WHERE revision=?", (revision,)).fetchone()
        if not state or state[0] not in {"FETCHED", "EXTRACTED_DRAFT"}:
            raise ValueError("revision is not open for draft extraction")
        for number, row in enumerate(rows, 1):
            payload = json.dumps(row, ensure_ascii=False)
            if len(payload.encode()) > 16_000:
                raise ValueError("extracted row exceeds size limit")
            existing = conn.execute("SELECT record_json FROM extracted_alerts WHERE revision=? AND row_number=?", (revision, number)).fetchone()
            if existing:
                if existing[0] != payload:
                    raise ValueError("conflicting extraction retry")
                continue
            conn.execute("INSERT INTO extracted_alerts(revision,row_number,record_json) VALUES (?,?,?)", (revision, number, payload))
        return len(rows)


def review_row(path: Path, revision: str, row_number: int, replacement: dict, actor: str, *, role: str) -> None:
    """Record a human correction without losing the original extraction."""
    if role != "reviewer" or not actor:
        raise ValueError("reviewer role required")
    from services.batch_alerts import RegulatorAlert
    from services.regulatory_policy import Policy
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        source = conn.execute("SELECT status,source_url FROM source_revisions WHERE revision=?", (revision,)).fetchone()
        prior = conn.execute("SELECT record_json FROM extracted_alerts WHERE revision=? AND row_number=?", (revision, row_number)).fetchone()
        if not source or source["status"] != "EXTRACTED_DRAFT" or not prior:
            raise ValueError("draft row not reviewable")
        original = json.loads(prior["record_json"])
        kind = replacement.get("record_kind", "alert")
        if kind != original.get("record_kind", "alert"):
            raise ValueError("record kind cannot change during review")
        if str(original.get("dataset", "regulator")).casefold() in {"sample", "synthetic"} and str(replacement.get("dataset", "")).casefold() == "regulator":
            raise ValueError("sample provenance cannot be promoted")
        source_key = "official_url" if kind == "policy" else "source_url"
        if replacement.get(source_key) != source["source_url"] or str(replacement.get("review_notes", "")).upper().startswith("CHECK"):
            raise ValueError("source mismatch or unresolved review note")
        replacement = {**replacement, "reviewed_by": actor, "reviewed_at": datetime.now(timezone.utc).date().isoformat()}
        if kind == "policy":
            replacement.update(source_revision=revision, review_status="reviewed", publication_status="draft")
            Policy.from_dict(replacement)
        elif kind == "alert":
            RegulatorAlert.from_dict(replacement)
        else:
            raise ValueError("unknown regulatory record kind")
        payload = json.dumps(replacement, ensure_ascii=False)
        if len(payload.encode()) > 16_000:
            raise ValueError("reviewed row exceeds size limit")
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO draft_corrections(revision,row_number,original_json,corrected_json,actor,corrected_at) VALUES (?,?,?,?,?,?)",
                     (revision, row_number, prior[0], payload, actor, now))
        conn.execute("UPDATE extracted_alerts SET record_json=? WHERE revision=? AND row_number=?", (payload, revision, row_number))


def transition(path: Path, revision: str, state: str, actor: str, *, role: str) -> dict:
    if not actor or role != ROLES.get(state):
        raise ValueError("transition role is not authorized")
    with _connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        record = conn.execute("SELECT * FROM source_revisions WHERE revision=?", (revision,)).fetchone()
        if record is None or state not in TRANSITIONS.get(record["status"], set()):
            raise ValueError("transition not allowed")
        if state == "REVIEW_REQUIRED":
            drafts = conn.execute("SELECT record_json FROM extracted_alerts WHERE revision=?", (revision,)).fetchall()
            reviewed_rows = conn.execute("SELECT COUNT(DISTINCT row_number) FROM draft_corrections WHERE revision=? AND actor=?",
                                         (revision, actor)).fetchone()[0]
            if not drafts or reviewed_rows != len(drafts) or any(json.loads(row[0]).get("reviewed_by") != actor for row in drafts):
                raise ValueError("all rows require review by the reviewer")
        if state == "APPROVED":
            importer = conn.execute("SELECT 1 FROM source_actions WHERE revision=? AND state='FETCHED' AND actor=?",
                                    (revision, actor)).fetchone()
            if not record["reviewed_by"] or actor == record["reviewed_by"] or importer:
                raise ValueError("independent approval required")
        if state == "PUBLISHED":
            if not record["approved_by"] or not conn.execute("SELECT 1 FROM extracted_alerts WHERE revision=?", (revision,)).fetchone():
                raise ValueError("approved extracted records required")
            previous_published = conn.execute("SELECT revision FROM source_revisions WHERE source_id=? AND status='PUBLISHED' AND revision<>?",
                                              (record["source_id"], revision)).fetchall()
            conn.execute("UPDATE source_revisions SET status='SUPERSEDED' WHERE source_id=? AND status='PUBLISHED' AND revision<>?", (record["source_id"], revision))
            for old in previous_published:
                conn.execute("INSERT INTO source_actions(revision,state,actor,role,acted_at) VALUES (?,?,?,?,?)",
                             (old["revision"], "SUPERSEDED", actor, role, datetime.now(timezone.utc).isoformat()))
        reviewed = actor if state == "REVIEW_REQUIRED" else record["reviewed_by"]
        approved = actor if state == "APPROVED" else record["approved_by"]
        conn.execute("UPDATE source_revisions SET status=?,reviewed_by=?,approved_by=? WHERE revision=?", (state, reviewed, approved, revision))
        conn.execute("INSERT INTO source_actions(revision,state,actor,role,acted_at) VALUES (?,?,?,?,?)",
                     (revision, state, actor, role, datetime.now(timezone.utc).isoformat()))
        return _record(conn.execute("SELECT * FROM source_revisions WHERE revision=?", (revision,)).fetchone())


def published_alerts(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with _connect(path) as conn:
        rows = conn.execute("""SELECT a.record_json,r.revision,r.source_url,r.source_id,r.publication_date FROM extracted_alerts a
            JOIN source_revisions r ON r.revision=a.revision WHERE r.status='PUBLISHED'
            ORDER BY r.source_id,a.row_number LIMIT 5000""").fetchall()
    alerts = []
    for row in rows:
        record = json.loads(row["record_json"])
        if (record.get("record_kind", "alert") != "alert"
                or str(record.get("dataset", "regulator")).casefold() != "regulator"
                or row["source_id"].casefold().startswith(("sample:", "synthetic:"))):
            continue
        record.update(source_id=row["source_id"], source_revision=row["revision"], source_url=row["source_url"],
                      publication_date=row["publication_date"], review_status="reviewed", publication_status="published")
        alerts.append(record)
    return alerts


def published_revision_alerts(path: Path, revisions: list[str]) -> list[dict]:
    """Read reviewed records from specific historical published revisions.

    A superseded revision remains replayable when it had a PUBLISHED action;
    draft, rejected and never-published revisions are excluded.
    """
    if not path.is_file() or len(revisions) > 16 or any(not isinstance(r, str) or len(r) > 100 for r in revisions):
        return []
    alerts: list[dict] = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        for revision in sorted(set(revisions)):
            if len(alerts) >= 5000:
                break
            rows = conn.execute("""SELECT a.record_json,r.source_id,r.source_url,r.publication_date
                FROM extracted_alerts a JOIN source_revisions r ON r.revision=a.revision
                WHERE r.revision=? AND EXISTS (
                    SELECT 1 FROM source_actions act WHERE act.revision=r.revision AND act.state='PUBLISHED')
                ORDER BY a.row_number LIMIT ?""", (revision, 5000 - len(alerts))).fetchall()
            for row in rows:
                record = json.loads(row["record_json"])
                if (record.get("record_kind", "alert") != "alert"
                        or str(record.get("dataset", "regulator")).casefold() != "regulator"
                        or row["source_id"].casefold().startswith(("sample:", "synthetic:"))
                        or not record.get("reviewed_by")):
                    continue
                record.update(source_id=row["source_id"], source_revision=revision,
                              source_url=row["source_url"], publication_date=row["publication_date"],
                              review_status="reviewed", publication_status="published")
                alerts.append(record)
    return alerts


def published_policies(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with _connect(path) as conn:
        rows = conn.execute("""SELECT a.record_json,r.revision,r.source_url,r.source_id FROM extracted_alerts a
            JOIN source_revisions r ON r.revision=a.revision WHERE r.status='PUBLISHED'
            ORDER BY r.source_id,a.row_number LIMIT 1000""").fetchall()
    policies = []
    for row in rows:
        record = json.loads(row["record_json"])
        if (record.get("record_kind") != "policy" or record.get("dataset") != "regulator"
                or row["source_id"].casefold().startswith(("sample:", "synthetic:"))):
            continue
        record.update(source_id=row["source_id"], source_revision=row["revision"], official_url=row["source_url"],
                      review_status="reviewed", publication_status="published")
        policies.append(record)
    return policies


def draft_rows(path: Path, revision: str) -> list[dict]:
    with _connect(path) as conn:
        rows = conn.execute("SELECT row_number,record_json FROM extracted_alerts WHERE revision=? ORDER BY row_number LIMIT 5000", (revision,)).fetchall()
    return [{"row_number": row["row_number"], **json.loads(row["record_json"])} for row in rows]


def discover_revisions(path: Path, *, limit: int = 20, offset: int = 0,
                       source_id: str | None = None, status: str | None = None) -> dict:
    """Bounded review inventory without source bytes or individual draft details."""
    if not 1 <= limit <= 50 or not 0 <= offset <= 100_000:
        raise ValueError("invalid discovery page")
    if source_id is not None and (not source_id or len(source_id) > 60):
        raise ValueError("invalid source filter")
    if status is not None and status not in {*TRANSITIONS, "SUPERSEDED", "CORRECTED", "REJECTED", "FAILED"}:
        raise ValueError("invalid source status")
    with _connect(path) as conn:
        rows = conn.execute("""SELECT r.revision,r.source_id,r.source_url,r.previous_revision,
                r.content_hash,r.retrieved_at,r.publication_date,r.parser_version,r.status,
                r.reviewed_by,r.approved_by,
                (SELECT COUNT(*) FROM extracted_alerts a WHERE a.revision=r.revision) AS draft_count,
                (SELECT COUNT(DISTINCT c.row_number) FROM draft_corrections c
                    WHERE c.revision=r.revision) AS reviewed_count,
                (SELECT MIN(json_extract(a.record_json,'$.alert_month')) FROM extracted_alerts a
                    WHERE a.revision=r.revision) AS first_reporting_month,
                (SELECT MAX(json_extract(a.record_json,'$.alert_month')) FROM extracted_alerts a
                    WHERE a.revision=r.revision) AS last_reporting_month
                FROM source_revisions r
                WHERE (? IS NULL OR r.source_id=?) AND (? IS NULL OR r.status=?)
                ORDER BY r.retrieved_at DESC,r.revision DESC LIMIT ? OFFSET ?""",
                (source_id, source_id, status, status, limit + 1, offset)).fetchall()
    return {"revisions": [{**dict(row), "record_count": row["draft_count"],
                           "draft_count": max(0, row["draft_count"] - row["reviewed_count"]),
                           "coverage_state": "unestablished",
                           "coverage_limitation": "Document presence does not establish complete or current regulatory coverage."}
                          for row in rows[:limit]],
            "has_more": len(rows) > limit, "next_offset": offset + limit if len(rows) > limit else None}


def action_history(path: Path, revision: str) -> list[dict]:
    with _connect(path) as conn:
        rows = conn.execute("SELECT state,actor,role,acted_at FROM source_actions WHERE revision=? ORDER BY id", (revision,)).fetchall()
    return [dict(row) for row in rows]
