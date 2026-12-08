"""Turn a downloaded CDSCO monthly alert PDF into a DRAFT csv for human review.

CDSCO changes the table layout month to month, and PDF text extraction can merge or misplace cells.
This tool therefore NEVER produces loadable data: the draft has empty `reviewed_by`/`reviewed_at`
and per-row `review_notes` flagging anything uncertain. A person must compare every row with the
PDF, fill in the reviewer columns, set the correct category, and clear the CHECK notes. Only then will
scripts/import_regulator_alerts.py accept it.

    pip install pdfplumber
    python -m scripts.cdsco_pdf_to_draft_csv alert.pdf --month 2026-08 \\
        --source-url https://cdsco.gov.in/.../alert.pdf --out draft_2026_08.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

FIELDS = ["source_number", "batch_number", "product_name", "category", "alert_month", "manufacturing_date",
          "expiry_date", "manufacturer", "reason", "reporting_lab", "source_url", "source_page", "source_pages",
          "original_fields_json", "original_text", "reviewed_by", "reviewed_at", "review_notes"]
HEADER_HINTS = {
    "product_name": ("name of drug", "drug name", "product", "name of the drug"),
    "batch_number": ("batch",),
    "manufacturer": ("manufactured by", "mfd by", "manufacturer", "mfg by"),
    "reason": ("reason",),
    "reporting_lab": ("drawn by", "laboratory", "lab"),
}
_BATCH_IN_CELL = re.compile(r"B\.?\s*No\.?\s*[:\-]?\s*([A-Za-z0-9/\-]+)", re.I)
_MFR_IN_CELL = re.compile(r"Mfd\.?\s*by\s*[:\-]?\s*(.+)", re.I | re.S)


def clean(cell: object) -> str:
    return re.sub(r"\s+", " ", str(cell or "")).strip()


def map_header(row: list[object]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for i, cell in enumerate(row):
        text = clean(cell).lower()
        for field, hints in HEADER_HINTS.items():  # one field per header cell; earlier fields take priority
            if field not in mapping and any(h in text for h in hints):
                mapping[field] = i
                break
    return mapping


def cell_for(cells: list[str], mapping: dict[str, int], field: str) -> str:
    i = mapping.get(field)
    return cells[i] if i is not None and i < len(cells) else ""


def guess_category(text: str) -> str:
    t = text.lower()
    if "spurious" in t:
        return "spurious"
    if "misbrand" in t:
        return "misbranded"
    if "adulterat" in t:
        return "adulterated"
    return "nsq"


def _numbered_state_nsq(pdf, month: str, source_url: str) -> tuple[list[dict[str, str]], dict]:
    """Join numbered eight-column CDSCO state-lab rows across page breaks."""
    rows: list[dict[str, str]] = []
    stats = {"pages": len(pdf.pages), "tables": 0, "skipped": 0, "continuations": 0, "errors": []}
    current: dict | None = None
    raw_fields: list[str] = []
    original_parts: list[str] = []
    pages: list[int] = []

    def flush() -> None:
        if current is None:
            return
        cells = [clean(value) for value in raw_fields]
        number = int(current["source_number"])
        notes = ["verify every field against the PDF"]
        if len(pages) > 1:
            notes.append("row continues across source pages")
        for field, value in (("product", cells[1]), ("batch", cells[2]), ("manufacturing date", cells[3]),
                             ("expiry date", cells[4]), ("manufacturer", cells[5]), ("NSQ result", cells[6]),
                             ("state laboratory", cells[7])):
            if not value:
                notes.append(f"missing {field}")
        original_text = "\n".join(original_parts)
        if len(original_text) > 8000:
            notes.append("original row text exceeds draft limit; inspect PDF")
        rows.append({"source_number": str(number), "product_name": cells[1], "batch_number": cells[2],
                     "manufacturing_date": cells[3], "expiry_date": cells[4], "manufacturer": cells[5],
                     "reason": cells[6], "reporting_lab": cells[7], "category": "nsq", "alert_month": month,
                     "source_url": source_url, "source_page": str(pages[0]),
                     "source_pages": ",".join(map(str, pages)), "original_fields_json": json.dumps(raw_fields, ensure_ascii=False),
                     "original_text": original_text[:8000], "reviewed_by": "", "reviewed_at": "",
                     "review_notes": "CHECK: " + "; ".join(notes)})

    for page_number, page in enumerate(pdf.pages, 1):
        for table in page.extract_tables():
            stats["tables"] += 1
            for raw in table:
                if not raw or len(raw) != 8 or not any(clean(cell) for cell in raw):
                    stats["skipped"] += 1
                    continue
                first = clean(raw[0])
                if re.fullmatch(r"(?:S\.?\s*No\.?|No\.?)", first, re.I):
                    continue
                serial = re.fullmatch(r"(\d+)\.?", first)
                if serial:
                    flush()
                    current = {"source_number": serial.group(1)}
                    raw_fields = [str(cell or "") for cell in raw]
                    original_parts = [" | ".join(raw_fields)]
                    pages = [page_number]
                    if len(rows) >= 5000:
                        raise ValueError("document exceeds 5000 extracted-row limit")
                elif first:
                    stats["errors"].append(f"unrecognized first column on page {page_number}: {first[:60]}")
                    stats["skipped"] += 1
                elif current is None:
                    stats["errors"].append(f"orphan continuation on page {page_number}")
                    stats["skipped"] += 1
                else:
                    continuation = [str(cell or "") for cell in raw]
                    raw_fields = [left + ("\n" if left and right else "") + right
                                  for left, right in zip(raw_fields, continuation, strict=True)]
                    original_parts.append(" | ".join(continuation))
                    if page_number not in pages:
                        pages.append(page_number)
                    stats["continuations"] += 1
    flush()
    numbers = [int(row["source_number"]) for row in rows]
    if numbers != list(range(1, len(numbers) + 1)):
        stats["errors"].append("numbered source entries are missing, duplicated or out of order")
    stats["numbered"] = len(rows)
    return rows, stats


def extract_rows(pdf_path: Path, month: str, source_url: str) -> tuple[list[dict[str, str]], dict[str, int]]:
    import pdfplumber

    rows: list[dict[str, str]] = []
    stats = {"pages": 0, "tables": 0, "skipped": 0}
    mapping: dict[str, int] = {}
    with pdfplumber.open(pdf_path) as pdf:
        if len(pdf.pages) > 100:
            raise ValueError("document exceeds 100-page extraction limit")
        first_tables = pdf.pages[0].extract_tables() if pdf.pages else []
        if first_tables and first_tables[0] and len(first_tables[0][0]) == 8:
            header = [clean(cell).lower() for cell in first_tables[0][0]]
            if "product" in header[1] and "batch" in header[2] and "expiry" in header[4]:
                return _numbered_state_nsq(pdf, month, source_url)
        for page in pdf.pages:
            stats["pages"] += 1
            for table in page.extract_tables():
                stats["tables"] += 1
                for raw in table:
                    if not raw or not any(clean(c) for c in raw):
                        continue
                    header = map_header(raw)
                    if "product_name" in header and ("batch_number" in header or "reason" in header):
                        mapping = header  # a header row (repeated on each page)
                        continue
                    if not mapping:
                        stats["skipped"] += 1
                        continue
                    cells = [clean(c) for c in raw]
                    product, batch, mfr = (cell_for(cells, mapping, f) for f in ("product_name", "batch_number", "manufacturer"))
                    notes: list[str] = []
                    if not batch:  # older layout: batch/mfg/exp/manufacturer share the product cell
                        m = _BATCH_IN_CELL.search(str(raw[mapping["product_name"]] or ""))
                        if m:
                            batch = m.group(1)
                            notes.append("batch taken from a combined cell")
                    if not mfr:
                        m2 = _MFR_IN_CELL.search(str(raw[mapping["product_name"]] or ""))
                        if m2:
                            mfr = clean(m2.group(1))
                    if not product or not batch:
                        notes.append("missing product or batch; inspect source row")
                    if re.fullmatch(r"\d+\.?", product):
                        notes.append("product looks like a serial number: columns may be shifted")
                    reason = cell_for(cells, mapping, "reason")
                    rows.append({
                        "batch_number": batch, "product_name": product, "category": guess_category(" ".join(cells)),
                        "alert_month": month, "manufacturer": mfr, "reason": reason, "reporting_lab": cell_for(cells, mapping, "reporting_lab"),
                        "source_url": source_url, "reviewed_by": "", "reviewed_at": "",
                        "source_page": str(stats["pages"]), "original_text": " | ".join(cells)[:8000],
                        "review_notes": "CHECK: " + "; ".join(["verify every field against the PDF", *notes]),
                    })
                    if len(rows) > 5000:
                        raise ValueError("document exceeds 5000 extracted-row limit")
    return rows, stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--month", required=True, help="alert month, YYYY-MM")
    ap.add_argument("--source-url", required=True, help="https link of the CDSCO publication")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if not re.fullmatch(r"\d{4}-\d{2}", a.month):
        print("--month must be YYYY-MM", file=sys.stderr)
        return 2
    rows, stats = extract_rows(a.pdf, a.month, a.source_url)
    with a.out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{stats['pages']} pages, {stats['tables']} tables -> {len(rows)} draft rows ({stats['skipped']} table rows skipped).")
    print("DRAFT ONLY. Compare EVERY row with the PDF, set the category, fill reviewed_by/reviewed_at, clear the CHECK notes.")
    if not rows:
        print("No rows recognised: this month's layout is probably different. Enter the rows by hand from the PDF.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
