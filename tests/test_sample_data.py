"""Checks that the committed sample PDFs and answer keys test what they claim to."""

import csv
import hashlib
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pdfplumber
import pytest

from invoicebot.models import ExtractedDocument

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "sample_data"
EXPECTED = ROOT / "tests" / "expected_outputs"
TOLERANCE = Decimal("0.02")

ORIGINAL = "sample_01_invoice_layout_a.pdf"
EXACT_COPY = "sample_09_exact_duplicate_of_01.pdf"
RE_EXPORT = "sample_10_reexported_duplicate_of_01.pdf"
SAME_NUMBER = "sample_11_same_number_other_supplier.pdf"
CREDIT_NOTE = "sample_12_credit_note.pdf"
FLYER = "sample_13_marketing_flyer.pdf"
WRONG_TOTAL = "sample_14_wrong_total.pdf"
EURO_INVOICE = "sample_15_foreign_currency_eur.pdf"

HEADER_FIELDS = [
    "document_type", "document_number", "po_number", "document_date", "due_date",
    "supplier_name", "supplier_tax_id", "supplier_address", "client_name",
    "client_address", "currency", "subtotal", "tax_total", "grand_total",
    "shipment_ref", "confidence",
]
LINE_FIELDS = [
    "item_code", "description", "quantity", "unit_of_measure", "unit_price",
    "line_discount", "line_tax_rate", "line_total",
]

# The Gmail label and read state the brief requires for each result.
GMAIL_OUTCOME = {
    "PROCESSED": ("InvoiceBot/Processed", "yes"),
    "DUPLICATE": ("InvoiceBot/Duplicate", "yes"),
    "NEEDS_REVIEW": ("InvoiceBot/NeedsReview", "no"),
}


def read_csv(name: str) -> list[dict]:
    with (EXPECTED / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def group_by_file(rows: list[dict]) -> dict[str, list[dict]]:
    """Collect the answer-key rows (one per line item) under their sample file."""
    documents = defaultdict(list)
    for row in rows:
        documents[row["sample_file"]].append(row)
    return dict(documents)


ANSWER_KEY = group_by_file(read_csv("expected_outcomes_role_b.csv"))
ROUTING = {route["sample_file"]: route for route in read_csv("expected_routing.csv")}
WITH_LINES = sorted(name for name, rows in ANSWER_KEY.items() if rows[0]["line_number"])


def sha256(name: str) -> str:
    return hashlib.sha256((SAMPLES / name).read_bytes()).hexdigest()


def pdf_text(name: str) -> str:
    with pdfplumber.open(SAMPLES / name) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def business_key(sample_file: str) -> tuple[str, str, str]:
    """Supplier, number and type. Raw values are enough here; the real dedupe will also normalise."""
    header = ANSWER_KEY[sample_file][0]
    return header["supplier_name"], header["document_number"], header["document_type"]


def without_file_name(rows: list[dict]) -> list[dict]:
    return [{key: value for key, value in row.items() if key != "sample_file"} for row in rows]


def to_ai_json(rows: list[dict]) -> str:
    """Rebuild, from one document's answer-key rows, the JSON the AI should return."""
    document = {field: rows[0][field] or None for field in HEADER_FIELDS}
    document["lines"] = [
        {"line_number": int(row["line_number"]), **{field: row[field] or None for field in LINE_FIELDS}}
        for row in rows
        if row["line_number"]
    ]
    return json.dumps(document)


def test_every_sample_has_an_answer_key_and_a_route() -> None:
    pdf_files = sorted(path.name for path in SAMPLES.glob("*.pdf"))

    assert pdf_files == sorted(ANSWER_KEY)
    assert pdf_files == sorted(ROUTING)


@pytest.mark.parametrize("sample_file", sorted(ROUTING))
def test_route_follows_the_brief(sample_file: str) -> None:
    route = ROUTING[sample_file]

    assert (route["gmail_label"], route["email_read"]) == GMAIL_OUTCOME[route["expected_result"]]
    assert bool(route["reason_code"]) == (route["expected_result"] == "NEEDS_REVIEW")
    assert bool(route["duplicate_of"]) == (route["expected_result"] == "DUPLICATE")


@pytest.mark.parametrize("sample_file", sorted(ANSWER_KEY))
def test_only_other_documents_go_to_review_as_not_an_invoice(sample_file: str) -> None:
    is_other = ANSWER_KEY[sample_file][0]["document_type"] == "OTHER"

    assert (ROUTING[sample_file]["reason_code"] == "NOT_AN_INVOICE") == is_other


def test_duplicates_point_to_the_original_and_the_layer_that_catches_them() -> None:
    assert (ROUTING[EXACT_COPY]["duplicate_layer"], ROUTING[EXACT_COPY]["duplicate_of"]) == ("FILE_HASH", ORIGINAL)
    assert (ROUTING[RE_EXPORT]["duplicate_layer"], ROUTING[RE_EXPORT]["duplicate_of"]) == ("BUSINESS_KEY", ORIGINAL)


def test_no_other_samples_share_a_file_hash_or_business_key() -> None:
    kept = [name for name, route in ROUTING.items() if route["expected_result"] != "DUPLICATE"]
    hashes = [sha256(name) for name in kept]
    keys = [business_key(name) for name in kept if ANSWER_KEY[name][0]["document_type"] != "OTHER"]

    assert len(set(hashes)) == len(hashes)
    assert len(set(keys)) == len(keys)


@pytest.mark.parametrize("sample_file", sorted(ANSWER_KEY))
def test_answer_key_matches_the_ai_contract(sample_file: str) -> None:
    ExtractedDocument.model_validate_json(to_ai_json(ANSWER_KEY[sample_file]))


@pytest.mark.parametrize("sample_file", WITH_LINES)
def test_totals_add_up_unless_the_sample_is_meant_to_fail(sample_file: str) -> None:
    rows = ANSWER_KEY[sample_file]
    subtotal, tax_total, grand_total = (
        Decimal(rows[0][field]) for field in ("subtotal", "tax_total", "grand_total")
    )

    for row in rows:  # Rule 3: quantity x unit price - discount = line total.
        discount = Decimal(row["line_discount"] or 0)  # blank when no discount is printed
        expected = Decimal(row["quantity"]) * Decimal(row["unit_price"]) - discount
        assert abs(expected - Decimal(row["line_total"])) <= TOLERANCE

    # Rule 4: the line totals add up to the subtotal.
    assert abs(sum(Decimal(row["line_total"]) for row in rows) - subtotal) <= TOLERANCE

    # Rule 5 must hold for every sample except the one built to fail it.
    totals_add_up = abs(subtotal + tax_total - grand_total) <= TOLERANCE
    assert totals_add_up == (ROUTING[sample_file]["reason_code"] != "TOTAL_MISMATCH")


def test_exact_duplicate_is_a_byte_for_byte_copy() -> None:
    assert sha256(EXACT_COPY) == sha256(ORIGINAL)


def test_re_export_is_a_new_file_with_the_same_invoice() -> None:
    assert sha256(RE_EXPORT) != sha256(ORIGINAL)
    assert without_file_name(ANSWER_KEY[RE_EXPORT]) == without_file_name(ANSWER_KEY[ORIGINAL])


def test_same_number_comes_from_a_different_supplier() -> None:
    original = ANSWER_KEY[ORIGINAL][0]
    other = ANSWER_KEY[SAME_NUMBER][0]

    assert other["document_number"] == original["document_number"]
    assert other["supplier_name"] != original["supplier_name"]


def test_credit_note_amounts_are_negative() -> None:
    header = ANSWER_KEY[CREDIT_NOTE][0]

    assert header["document_type"] == "CREDIT_NOTE"
    assert Decimal(header["grand_total"]) < 0


def test_flyer_has_no_invoice_details() -> None:
    rows = ANSWER_KEY[FLYER]

    assert len(rows) == 1
    assert rows[0]["document_type"] == "OTHER"
    assert rows[0]["document_number"] == ""
    assert rows[0]["line_number"] == ""


def test_wrong_total_sample_prints_the_wrong_total() -> None:
    text = pdf_text(WRONG_TOTAL)

    assert "Subtotal: ZAR 8,500.00" in text
    assert "VAT (15%): ZAR 1,275.00" in text
    assert "TOTAL: ZAR 9,975.00" in text  # 8,500.00 + 1,275.00 is really 9,775.00


def test_euro_invoice_prints_comma_decimals() -> None:
    text = pdf_text(EURO_INVOICE)

    assert "TOTAL: EUR 3.515,05" in text
    assert ANSWER_KEY[EURO_INVOICE][0]["grand_total"] == "3515.05"
