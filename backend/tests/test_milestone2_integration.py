"""Offline engineering regressions; all regulatory records here are synthetic fixtures."""
import asyncio
import json
import sqlite3
from datetime import date

import pytest

from eval.identity_comparative import run as benchmark_run
from scripts.catalog_quality import report as catalog_report
from scripts.ingest_regulatory_document import acquire, ingest
from services.batch_alerts import get_index, load_index
from services.pharma_identity import Product, normalize_ingredients, normalize_strength, resolve, resolve_observed
from services.reference_catalog import retrieve_candidates
from services.regulatory_policy import Policy, select_policy
from services.regulatory_snapshot import add_drafts, published_alerts, review_row, stage, transition


def test_bundled_catalog_is_bounded_and_provenance_is_explicit():
    candidates = asyncio.run(retrieve_candidates(name="Paraetamol", limit=12))
    assert len(candidates) <= 12
    assert all(c.source.endswith("_unreviewed") and c.jurisdiction == "IN" for c in candidates)


def test_catalog_retrieves_multiple_candidates_from_disposable_corpus(tmp_path):
    path = tmp_path / "catalog.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE indian_drugs(cdsco_code TEXT,generic_name TEXT,manufacturer TEXT);
            CREATE TABLE brand_mappings(brand_name TEXT,generic_name TEXT,manufacturer TEXT);
            INSERT INTO indian_drugs VALUES ('A','Paracetamol 500 mg','M1'),('B','Paracetamol 1000 mg','M2');""")
    products = asyncio.run(retrieve_candidates(name="Paracetamol", limit=5, path=path))
    assert {p.identifier for p in products} == {"A", "B"}
    result = resolve_observed({"brand_name": "Paracetamol"}, None, catalog=products)
    assert result["status"] == "ambiguous" and len(result["candidates"]) == 2


def test_catalog_unknown_manufacturer_is_missing_not_conflicting(tmp_path):
    path = tmp_path / "catalog.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE indian_drugs(cdsco_code TEXT,generic_name TEXT,manufacturer TEXT,approval_date TEXT);
            CREATE TABLE brand_mappings(brand_name TEXT,generic_name TEXT,manufacturer TEXT);
            CREATE TABLE metadata(key TEXT,value TEXT);
            INSERT INTO indian_drugs VALUES ('A','Medicine','Unknown',NULL),('B','Medicine','Unknown',NULL);""")
    products = asyncio.run(retrieve_candidates(name="Medicine", path=path))
    assert len(products) == 2 and all(p.manufacturer == "" and p.review_status == "unreviewed" for p in products)
    assert resolve_observed({"brand_name": "Medicine", "manufacturer": "M1"}, None, catalog=products)["status"] == "ambiguous"
    quality = catalog_report(path)
    assert quality["approval_fields_present"]["manufacturer"] == 0
    assert quality["repeated_generic_name_groups"] == 1


def test_pharmaceutical_units_combinations_and_concentrations():
    assert normalize_strength("0.5 g") == normalize_strength("500 mg")
    assert normalize_strength("5 mg") != normalize_strength("5 mg/mL")
    assert normalize_ingredients("A + B") == normalize_ingredients("B + A")
    products = [Product("A", "Combo", "A + B", ingredient_strengths=(("A", "5 mg"), ("B", "10 mg"))),
                Product("B", "Combo", "A + B", ingredient_strengths=(("A", "10 mg"), ("B", "5 mg")))]
    query = Product("", "Combo", "B + A", ingredient_strengths=(("B", "10 mg"), ("A", "5 mg")))
    assert [c.product.identifier for c in resolve(query, products).candidates] == ["A"]


def _draft(source_url, *, batch="B1", manufacturer="M1", dataset="regulator"):
    return {"batch_number": batch, "product_name": "Medicine 500 mg", "manufacturer": manufacturer,
            "manufacturer_confirmed": True, "category": "nsq", "alert_month": "2025-01",
            "source_url": source_url, "dataset": dataset}


def _publish(store, revision, url, *, actor="reviewer", dataset="regulator"):
    row = _draft(url, dataset=dataset)
    add_drafts(store, revision, [row])
    transition(store, revision, "EXTRACTED_DRAFT", "extractor", role="extractor")
    with pytest.raises(ValueError):
        transition(store, revision, "PUBLISHED", "reader", role="user")
    review_row(store, revision, 1, row, actor, role="reviewer")
    transition(store, revision, "REVIEW_REQUIRED", actor, role="reviewer")
    with pytest.raises(ValueError):
        transition(store, revision, "APPROVED", actor, role="approver")
    transition(store, revision, "APPROVED", "approver", role="approver")
    transition(store, revision, "PUBLISHED", "publisher", role="publisher")


def test_local_ingest_publication_supersession_and_matching(tmp_path):
    url = "https://cdsco.gov.in/alert.csv"
    store = tmp_path / "regulator.sqlite"
    source = tmp_path / "alert.csv"
    source.write_text("batch_number,product_name,manufacturer,category,alert_month,source_url\nB1,Medicine 500 mg,M1,nsq,2025-01," + url + "\n")
    first = ingest(store=store, source_id="cdsco:test_fixture", source_url=url, local_file=source, month=None)
    assert first["drafts"] == 1 and published_alerts(store) == []
    assert ingest(store=store, source_id="cdsco:test_fixture", source_url=url, local_file=source, month=None)["reused"]
    _publish_existing = _draft(url)
    review_row(store, first["revision"], 1, _publish_existing, "reviewer", role="reviewer")
    transition(store, first["revision"], "REVIEW_REQUIRED", "reviewer", role="reviewer")
    transition(store, first["revision"], "APPROVED", "approver", role="approver")
    transition(store, first["revision"], "PUBLISHED", "publisher", role="publisher")
    assert len(published_alerts(store)) == 1
    index = load_index(store)
    assert index.match("B1", "Medicine 500 mg", manufacturer="M1")["status"] == "match"
    assert index.match("B1", "Different medicine", manufacturer="M1")["status"] == "review"
    assert index.match("B1", "Medicine 500 mg", manufacturer="Other")["status"] == "review"
    assert index.coverage()["complete"] is False and index.coverage()["current"] is False
    source.write_text(source.read_text() + "B2,Other medicine,M2,nsq,2025-01," + url + "\n")
    second = ingest(store=store, source_id="cdsco:test_fixture", source_url=url, local_file=source, month=None)
    assert second["revision"] != first["revision"]
    assert len(published_alerts(store)) == 1  # prior publication remains until a reviewed revision replaces it
    load_index(records=[])


def test_sample_publication_is_never_served(tmp_path):
    url = "https://cdsco.gov.in/sample.csv"
    store = tmp_path / "sample.sqlite"
    revision = stage(store, source_id="synthetic:sample", source_url=url, content=b"fixture", parser_version="test")["revision"]
    _publish(store, revision, url, dataset="SAMPLE")
    assert published_alerts(store) == []


def test_published_revision_reloads_and_supersedes_previous(tmp_path, monkeypatch):
    from config import get_settings

    url = "https://cdsco.gov.in/revision.csv"
    store = tmp_path / "regulatory.sqlite"
    first = stage(store, source_id="cdsco:revisions", source_url=url, content=b"first", parser_version="test")
    _publish(store, first["revision"], url)
    monkeypatch.setattr(get_settings(), "batch_alerts_data_path", str(store))
    assert get_index().match("B1", "Medicine 500 mg", manufacturer="M1")["status"] == "match"
    second = stage(store, source_id="cdsco:revisions", source_url=url, content=b"second", parser_version="test")
    add_drafts(store, second["revision"], [_draft(url, batch="B2")])
    transition(store, second["revision"], "EXTRACTED_DRAFT", "extractor", role="extractor")
    review_row(store, second["revision"], 1, _draft(url, batch="B2"), "reviewer", role="reviewer")
    transition(store, second["revision"], "REVIEW_REQUIRED", "reviewer", role="reviewer")
    transition(store, second["revision"], "APPROVED", "approver", role="approver")
    transition(store, second["revision"], "PUBLISHED", "publisher", role="publisher")
    assert get_index().match("B1", "Medicine 500 mg", manufacturer="M1")["status"] == "no_match"
    assert get_index().match("B2", "Medicine 500 mg", manufacturer="M1")["status"] == "match"


def test_acquisition_blocks_untrusted_url_and_malformed_pdf(tmp_path):
    pdf = tmp_path / "bad.pdf"
    pdf.write_bytes(b"not a PDF")
    with pytest.raises(ValueError):
        acquire(local_file=pdf, source_url="https://internal.invalid/alert.pdf")
    with pytest.raises(ValueError):
        acquire(local_file=pdf, source_url="https://cdsco.gov.in/alert.pdf")


def test_versioned_policy_boundary_and_unknown_applicability():
    base = {"identifier": "SYNTHETIC-H2", "version": "test-1", "jurisdiction": "IN",
            "official_url": "https://cdsco.gov.in/synthetic-policy.pdf", "source_revision": "synthetic:test-1",
            "effective_on": "2025-01-01", "superseded_on": "2026-01-01",
            "product_categories": ["synthetic_category"], "required_fields": ["batch"],
            "review_status": "reviewed", "publication_status": "published", "dataset": "synthetic"}
    policy = Policy.from_dict(base)
    assert select_policy([policy], jurisdiction="IN", category="synthetic_category", on_date=date(2025, 1, 1))[0] == "unavailable"
    assert select_policy([policy], jurisdiction="IN", category="synthetic_category", on_date=date(2025, 1, 1), allow_synthetic=True)[0] == "applicable"
    assert select_policy([policy], jurisdiction="IN", category="synthetic_category", on_date=date(2026, 1, 1), allow_synthetic=True)[0] == "unavailable"
    assert select_policy([policy], jurisdiction="IN", category=None, on_date=date(2025, 1, 1))[0] == "applicability_unknown"


def test_barcode_route_shows_multiple_unreviewed_candidates_without_confirming(client, offline_externals, monkeypatch):
    from routers import verify

    async def candidates(**kwargs):
        return [Product("A", "Alpha", "ingredient", "500 mg", "tablet", source="bundled_cdsco_approvals_unreviewed"),
                Product("B", "Alpha", "ingredient", "1000 mg", "tablet", source="bundled_cdsco_approvals_unreviewed")]

    monkeypatch.setattr(verify, "retrieve_candidates", candidates)
    response = client.post("/api/v1/verify/barcode", json={"barcode": "12345-6789-01", "printed": {"brand_name": "Alpha"}})
    assert response.status_code == 200
    result = response.json()
    assert result["identity_resolution"]["status"] == "ambiguous"
    assert len(result["identity_resolution"]["candidates"]) == 2
    assert result["assessment"]["identity"] == "ambiguous"
    assert result["assessment"]["physical_authenticity"] == "not_established"


def test_image_route_keeps_unreviewed_candidate_ambiguous(client, offline_externals, monkeypatch, valid_image_base64):
    from routers import verify

    async def image(*args):
        return {"available": True, "analysis": {"possible_drug": "Alpha"}}

    async def candidates(**kwargs):
        return [Product("A", "Alpha", "ingredient", "500 mg", "tablet", source="bundled_cdsco_approvals_unreviewed")]

    monkeypatch.setattr(verify, "analyze_pill_image", image)
    monkeypatch.setattr(verify, "retrieve_candidates", candidates)
    response = client.post("/api/v1/verify/image", json={"image": valid_image_base64, "allow_external_vision": True})
    assert response.status_code == 200
    result = response.json()
    assert result["assessment"]["identity"] == "ambiguous"
    assert result["assessment"]["physical_authenticity"] == "not_established"


def test_frozen_synthetic_comparison_reports_errors_and_coverage():
    outcome = benchmark_run()
    assert outcome["case_count"] == 18
    for system in outcome["systems"].values():
        assert "false_automatic_merges" in system and "automatic_resolution_rate" in system
    assert outcome["systems"]["P1"]["false_automatic_merges"] == 0


def test_reviewed_policy_missing_field_cites_policy_observation(client, offline_externals, monkeypatch, tmp_path):
    from conftest import auth

    from config import get_settings

    policy_path = tmp_path / "synthetic_policy.json"
    policy_path.write_text(json.dumps([{
        "identifier": "TEST-RULE", "version": "test-1", "jurisdiction": "IN",
        "official_url": "https://cdsco.gov.in/test-policy.pdf", "source_revision": "fixture-revision",
        "effective_on": "2020-01-01", "product_categories": ["test_category"],
        "required_fields": ["batch"], "review_status": "reviewed",
        "publication_status": "published", "dataset": "regulator",
    }]))
    monkeypatch.setattr(get_settings(), "regulatory_policy_path", str(policy_path))
    offline_externals["cdsco_drug"] = {"brand_name": "Test", "generic_name": "Test",
                                      "source": "fixture", "regulatory_category": "test_category"}
    headers = auth("alice")
    result = client.post("/api/v1/verify/barcode", headers=headers, json={"barcode": "12345-6789-01"}).json()
    missing = [f for f in result["evidence_decision"]["findings"] if f["rule_id"] == "required_field_missing"]
    assert missing and missing[0]["evidence_ids"]
    evidence = client.get(f"/api/v1/verify/evidence/{result['verification_id']}", headers=headers).json()
    assert any(item["source_revision"] == "fixture-revision" for item in evidence["observations"])
    assert set(missing[0]["evidence_ids"]) <= {item["evidence_id"] for item in evidence["observations"]}
    assert result["assessment"]["physical_authenticity"] == "not_established"
