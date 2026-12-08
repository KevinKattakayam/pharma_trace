"""Optional checks against the user-supplied CDSCO state-lab PDF.

These checks validate extraction structure, not independent regulatory review.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from scripts.cdsco_pdf_to_draft_csv import extract_rows
from scripts.ingest_regulatory_document import ingest
from services.batch_alerts import load_index
from services.regulatory_snapshot import published_alerts

PDF = Path(__file__).resolve().parents[2] / "STATE NSQ MAY-2025.pdf"
OFFICIAL_URL = "https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadAlertsFiles/STATE%20NSQ%20MAY-2025.pdf"
pytestmark = pytest.mark.skipif(not PDF.is_file(), reason="user-supplied regulator artifact unavailable")


def test_numbered_entries_and_source_field_anomalies():
    rows, stats = extract_rows(PDF, "2025-05", OFFICIAL_URL)
    assert len(rows) == 128 and [r["source_number"] for r in rows] == [str(n) for n in range(1, 129)]
    assert stats["continuations"] == 10 and not stats["errors"]
    assert all(r["source_page"] and len(json.loads(r["original_fields_json"])) == 8 for r in rows)
    assert rows[56]["expiry_date"] == ""  # source entry 57 has an empty expiry cell
    assert all(rows[n - 1]["batch_number"] == "TST2301" for n in range(101, 106))
    assert len({rows[n - 1]["product_name"] for n in range(101, 106)}) == 5
    assert rows[51]["batch_number"] == rows[57]["batch_number"] == "HT2406181"
    assert all(not r["reviewed_by"] and r["review_notes"].startswith("CHECK:") for r in rows)


def test_supplied_artifact_is_staged_idempotently_without_publication(tmp_path):
    store = tmp_path / "review.sqlite"
    kwargs = dict(store=store, source_id="cdsco:state-nsq:2025-05", source_url=OFFICIAL_URL,
                  local_file=PDF, month="2025-05", actor="test_importer")
    first = ingest(**kwargs)
    again = ingest(**kwargs)
    assert first["status"] == "EXTRACTED_DRAFT" and first["drafts"] == 128
    assert again["reused"] is True and again["revision"] == first["revision"]
    with sqlite3.connect(store) as conn:
        revision = conn.execute("SELECT content_hash,artifact,status,reviewed_by,approved_by FROM source_revisions").fetchone()
        assert revision[0] == hashlib.sha256(PDF.read_bytes()).hexdigest()
        assert revision[1] == PDF.read_bytes()
        assert revision[2:] == ("EXTRACTED_DRAFT", None, None)
        assert conn.execute("SELECT COUNT(*) FROM extracted_alerts").fetchone()[0] == 128
    assert published_alerts(store) == []


def test_source_derived_shared_batches_remain_review_only():
    rows, _ = extract_rows(PDF, "2025-05", OFFICIAL_URL)
    # Engineering probe only: drafts are never passed to production's published_alerts query.
    drafts = [{**row, "review_status": "unreviewed", "publication_status": "draft"} for row in rows]
    index = load_index(records=drafts)
    for product, batch in ((rows[100]["product_name"], "TST2301"),
                           ("Unrelated medicine", "TST2301"),
                           (rows[51]["product_name"], "HT2406181")):
        result = index.match(batch, product_name=product)
        assert result["status"] == "review"
        assert result["matches"] and not any(match["eligible"] for match in result["matches"])
    assert index.coverage()["complete"] is False and index.coverage()["current"] is False
