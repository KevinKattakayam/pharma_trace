"""Stage an official regulatory PDF/CSV in a local review store. Never publishes.

Example: python -m scripts.ingest_regulatory_document --file alert.pdf
  --source-url https://cdsco.gov.in/path/alert.pdf --source-id cdsco:2026-08
  --month 2026-08 --store /tmp/regulatory.sqlite
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import pwd
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from scripts.cdsco_pdf_to_draft_csv import extract_rows
from services.regulatory_snapshot import add_drafts, stage, transition, trusted_url

MAX_BYTES = 20_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("redirects are not allowed for regulator artifacts")


def acquire(*, local_file: Path | None, source_url: str) -> tuple[bytes, str]:
    trusted_url(source_url)
    if local_file:
        if local_file.stat().st_size > MAX_BYTES:
            raise ValueError("artifact exceeds 20 MB")
        content = local_file.read_bytes()
        kind = local_file.suffix.lower()
    else:
        request = urllib.request.Request(source_url, headers={"User-Agent": "PharmaTrace-regulatory-review/1"})
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=12) as response:
            if response.status != 200:
                raise ValueError(f"official source returned HTTP {response.status}")
            mime = response.headers.get_content_type()
            if mime not in {"application/pdf", "text/csv", "application/csv", "application/octet-stream"}:
                raise ValueError(f"unsupported content type: {mime}")
            content = response.read(MAX_BYTES + 1)
            kind = ".pdf" if mime == "application/pdf" or (mime == "application/octet-stream" and source_url.lower().endswith(".pdf")) else ".csv"
    if not content or len(content) > MAX_BYTES:
        raise ValueError("artifact must contain 1 to 20 MB")
    if kind == ".pdf" and not content.startswith(b"%PDF-"):
        raise ValueError("PDF signature missing")
    if kind == ".csv":
        content.decode("utf-8-sig")
    if kind not in {".pdf", ".csv"}:
        raise ValueError("only PDF and CSV are supported")
    return content, kind


def ingest(*, store: Path, source_id: str, source_url: str, local_file: Path | None,
           month: str | None, publication_date: str | None = None,
           actor: str | None = None) -> dict:
    content, kind = acquire(local_file=local_file, source_url=source_url)
    return ingest_content(store=store, source_id=source_id, source_url=source_url,
                          content=content, kind=kind, month=month, publication_date=publication_date,
                          actor=actor)


def ingest_content(*, store: Path, source_id: str, source_url: str, content: bytes,
                   kind: str, month: str | None, publication_date: str | None = None,
                   actor: str | None = None) -> dict:
    if kind not in {".pdf", ".csv"}:
        raise ValueError("only PDF and CSV are supported")
    if not content or len(content) > MAX_BYTES or (kind == ".pdf" and not content.startswith(b"%PDF-")):
        raise ValueError("invalid or oversized regulatory artifact")
    snapshot = stage(store, source_id=source_id, source_url=source_url, content=content,
                     parser_version="cdsco_tables_v3" if kind == ".pdf" else "review_csv_v1",
                     publication_date=publication_date, actor=actor)
    if snapshot["status"] != "FETCHED":
        return {"revision": snapshot["revision"], "status": snapshot["status"], "reused": True}
    try:
        if kind == ".pdf":
            if not month:
                raise ValueError("--month is required for PDF extraction")
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "source.pdf"
                path.write_bytes(content)
                rows, stats = extract_rows(path, month, source_url)
        else:
            rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
            stats = {"rows": len(rows)}
            for row in rows:
                row.setdefault("review_notes", "CHECK: compare all fields with the official source")
        add_drafts(store, snapshot["revision"], rows)
        transition(store, snapshot["revision"], "EXTRACTED_DRAFT", actor or "local_importer", role="extractor")
    except Exception:
        transition(store, snapshot["revision"], "FAILED", actor or "local_importer", role="extractor")
        raise
    return {"revision": snapshot["revision"], "status": "EXTRACTED_DRAFT", "drafts": len(rows), "extraction": stats}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path)
    source.add_argument("--fetch", action="store_true")
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--month")
    parser.add_argument("--publication-date")
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(ingest(store=args.store, source_id=args.source_id, source_url=args.source_url,
                     local_file=args.file, month=args.month, publication_date=args.publication_date,
                     actor=pwd.getpwuid(os.getuid()).pw_name))
    except (OSError, ValueError, UnicodeError, urllib.error.URLError) as exc:
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
