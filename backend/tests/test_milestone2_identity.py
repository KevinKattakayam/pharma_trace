from services.batch_alerts import AlertIndex, RegulatorAlert
from services.pharma_identity import Product, normalize_strength, resolve
from services.regulatory_snapshot import add_drafts, published_alerts, review_row, stage, transition


def test_strength_and_form_are_hard_identity_boundaries():
    assert normalize_strength("0.5 g") == normalize_strength("500 mg")
    candidates = [
        Product("a", "Medicine", "ingredient", "500 mg", "tablet"),
        Product("b", "Medicine", "ingredient", "1000 mg", "tablet"),
        Product("c", "Medicine", "ingredient", "500 mg", "injection"),
    ]
    result = resolve(Product("", "Medicine", "ingredient", "500 mg", "tablet"), candidates)
    assert result.status == "resolved"
    assert [c.product.identifier for c in result.candidates] == ["a"]


def test_ambiguous_name_abstains():
    candidates = [Product("a", "Medicine", strength="500 mg"), Product("b", "Medicine", strength="1000 mg")]
    assert resolve(Product("", "Medicine"), candidates).status == "ambiguous"


def test_batch_collision_does_not_create_exact_alert():
    index = AlertIndex([RegulatorAlert("B1", "Other Medicine", "nsq", "2025-01")]).build()
    result = index.match("B1", "Medicine")
    assert result["status"] == "review"
    assert result["integrity_flags"] == []


def test_snapshot_deduplicates_and_requires_independent_approval(tmp_path):
    path = tmp_path / "snapshots.sqlite"
    record = stage(path, source_id="cdsco:alert", source_url="https://cdsco.gov.in/alert.pdf",
                   content=b"document bytes", parser_version="1")
    assert stage(path, source_id="cdsco:alert", source_url="https://cdsco.gov.in/alert.pdf",
                 content=b"document bytes", parser_version="1") == record
    revised = stage(path, source_id="cdsco:alert", source_url="https://cdsco.gov.in/alert.pdf",
                    content=b"corrected bytes", parser_version="1")
    assert revised["previous_revision"] == record["revision"]
    add_drafts(path, record["revision"], [{"batch_number": "B1", "product_name": "Medicine",
        "category": "nsq", "alert_month": "2025-01", "source_url": "https://cdsco.gov.in/alert.pdf"}])
    transition(path, record["revision"], "EXTRACTED_DRAFT", "extractor", role="extractor")
    review_row(path, record["revision"], 1, {"batch_number": "B1", "product_name": "Medicine",
        "category": "nsq", "alert_month": "2025-01", "source_url": "https://cdsco.gov.in/alert.pdf"}, "reviewer", role="reviewer")
    transition(path, record["revision"], "REVIEW_REQUIRED", "reviewer", role="reviewer")
    import pytest
    with pytest.raises(ValueError):
        transition(path, record["revision"], "APPROVED", "reviewer", role="approver")
    transition(path, record["revision"], "APPROVED", "approver", role="approver")
    assert transition(path, record["revision"], "PUBLISHED", "publisher", role="publisher")["status"] == "PUBLISHED"
    assert published_alerts(path)[0]["source_revision"] == record["revision"]
