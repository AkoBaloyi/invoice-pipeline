"""Tests for the pydantic models in invoicebot.models."""

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from invoicebot.models import (
    DocumentType,
    ExtractedDocument,
    ExtractionMethod,
    InvoiceLineRow,
)

FIXTURES = Path(__file__).parent / "fixtures"

# Marker for set_value(): remove the field instead of changing it.
MISSING = object()

BRIEF_COLUMNS = [
    "record_id", "document_type", "document_number", "po_number", "document_date",
    "due_date", "supplier_name", "supplier_tax_id", "supplier_address", "client_name",
    "client_address", "line_number", "item_code", "description", "quantity",
    "unit_of_measure", "unit_price", "line_discount", "line_tax_rate", "line_total",
    "currency", "subtotal", "tax_total", "grand_total", "shipment_ref",
    "source_email_id", "source_filename", "file_sha256", "extraction_method",
    "confidence", "processed_at",
]


@pytest.fixture
def valid_invoice() -> dict:
    """The JSON contract agreed with Mandisa, loaded fresh for each test."""
    return json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))


def set_value(data: dict, path: tuple, value: object) -> None:
    """Change one value inside nested dicts and lists, or remove it with MISSING."""
    *parents, last = path
    for key in parents:
        data = data[key]
    if value is MISSING:
        del data[last]
    else:
        data[last] = value


def validate(data: dict) -> ExtractedDocument:
    """Validate the way the AI extractor will: from JSON text."""
    return ExtractedDocument.model_validate_json(json.dumps(data))


# --- ExtractedDocument: what the AI returns ---


def test_valid_invoice_passes(valid_invoice: dict) -> None:
    document = validate(valid_invoice)

    assert document.document_type is DocumentType.INVOICE
    assert document.document_date == date(2026, 10, 14)
    assert document.grand_total == Decimal("36110.00")
    assert len(document.lines) == 2
    assert document.lines[1].item_code is None


def test_money_is_exact(valid_invoice: dict) -> None:
    # With floats, 0.1 + 0.2 gives 0.30000000000000004.
    valid_invoice["subtotal"] = 0.1
    valid_invoice["tax_total"] = 0.2

    document = validate(valid_invoice)

    assert document.subtotal + document.tax_total == Decimal("0.3")


def test_other_document_needs_only_its_type() -> None:
    document = validate({"document_type": "OTHER"})

    assert document.document_type is DocumentType.OTHER
    assert document.document_number is None
    assert document.lines == []


def test_credit_note_allows_negative_amounts(valid_invoice: dict) -> None:
    valid_invoice["document_type"] = "CREDIT_NOTE"
    set_value(valid_invoice, ("lines", 0, "unit_price"), -14500.00)
    set_value(valid_invoice, ("lines", 0, "line_total"), -29000.00)

    document = validate(valid_invoice)

    assert document.lines[0].line_total == Decimal("-29000.00")


def test_text_and_dates_are_trimmed(valid_invoice: dict) -> None:
    valid_invoice["document_number"] = "  INV-2026-00418 "
    valid_invoice["document_date"] = " 2026-10-14 "

    document = validate(valid_invoice)

    assert document.document_number == "INV-2026-00418"
    assert document.document_date == date(2026, 10, 14)


@pytest.mark.parametrize("code", ["ZAR", "EUR", "USD"])
def test_real_currency_codes_pass(valid_invoice: dict, code: str) -> None:
    valid_invoice["currency"] = code

    assert validate(valid_invoice).currency == code


def test_currency_can_be_empty(valid_invoice: dict) -> None:
    valid_invoice["currency"] = None

    assert validate(valid_invoice).currency is None


@pytest.mark.parametrize("rate", [0, 100])
def test_tax_rate_limits_are_allowed(valid_invoice: dict, rate: int) -> None:
    set_value(valid_invoice, ("lines", 0, "line_tax_rate"), rate)

    document = validate(valid_invoice)

    assert document.lines[0].line_tax_rate == Decimal(rate)


@pytest.mark.parametrize(
    ("path", "bad_value"),
    [
        pytest.param(("lines", 1, "quantity"), "two", id="text-where-number-should-be"),
        pytest.param(("lines", 0, "line_total"), MISSING, id="missing-line-total"),
        pytest.param(("subtotal",), "31.400,00", id="comma-decimal"),
        pytest.param(("document_type",), "invoice", id="lowercase-type"),
        pytest.param(("document_type",), MISSING, id="missing-type"),
        pytest.param(("document_date",), "14/10/2026", id="date-not-iso"),
        pytest.param(("document_date",), "1760400000", id="date-as-timestamp"),
        pytest.param(("due_date",), "2026-02-30", id="impossible-date"),
        pytest.param(("document_number",), 418, id="number-where-text-should-be"),
        pytest.param(("confidence",), 1.5, id="confidence-above-1"),
        pytest.param(("lines", 0, "line_tax_rate"), -1, id="negative-tax-rate"),
        pytest.param(("lines", 0, "line_tax_rate"), 150, id="tax-rate-above-100"),
        pytest.param(("currency",), "RAND", id="currency-written-as-a-word"),
        pytest.param(("currency",), "R", id="currency-symbol"),
        pytest.param(("currency",), "XYZ", id="currency-made-up"),
        pytest.param(("currency",), "zar", id="currency-lowercase"),
        pytest.param(("lines", 0, "line_number"), "1", id="number-sent-as-text"),
        pytest.param(("lines", 0, "line_number"), 0, id="line-number-zero"),
        pytest.param(("lines", 0, "description"), "   ", id="blank-description"),
        pytest.param(("po_numbr",), "PO-88231", id="misspelled-field"),
    ],
)
def test_bad_ai_output_is_rejected(valid_invoice: dict, path: tuple, bad_value: object) -> None:
    set_value(valid_invoice, path, bad_value)

    with pytest.raises(ValidationError) as error:
        validate(valid_invoice)

    assert [problem["loc"] for problem in error.value.errors()] == [path]


def test_reply_wrapped_in_a_code_fence_is_rejected(valid_invoice: dict) -> None:
    reply = "```json\n" + json.dumps(valid_invoice) + "\n```"

    with pytest.raises(ValidationError):
        ExtractedDocument.model_validate_json(reply)


# --- InvoiceLineRow: one row of invoice_lines.csv ---


def row_fields(valid_invoice: dict, changes: dict | None = None) -> dict:
    """Build valid InvoiceLineRow arguments the way the CSV writer will."""
    document = validate(valid_invoice)
    fields = {
        **document.model_dump(exclude={"lines"}),
        **document.lines[0].model_dump(),
        "record_id": "a3f9c1-001",
        "source_email_id": "18c2f0a1b2c3d4e5",
        "source_filename": "inv-2026-00418.pdf",
        "file_sha256": hashlib.sha256(b"synthetic test pdf").hexdigest(),
        "extraction_method": ExtractionMethod.TEXT,
        "processed_at": datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc),
    }
    return fields | (changes or {})


def test_row_columns_match_the_brief() -> None:
    assert list(InvoiceLineRow.model_fields) == BRIEF_COLUMNS


def test_row_builds_from_a_validated_document(valid_invoice: dict) -> None:
    row = InvoiceLineRow(**row_fields(valid_invoice))

    assert row.document_number == "INV-2026-00418"
    assert row.line_total == Decimal("29000.00")


def test_row_writes_amounts_like_the_brief(valid_invoice: dict) -> None:
    written = InvoiceLineRow(**row_fields(valid_invoice)).model_dump(mode="json")

    amounts = ["unit_price", "line_discount", "line_total", "subtotal", "tax_total", "grand_total"]
    assert [written[field] for field in amounts] == [
        "14500.00", "0.00", "29000.00", "31400.00", "4710.00", "36110.00",
    ]
    assert written["quantity"] == "2"  # not money, so it's written as it is


@pytest.mark.parametrize(
    ("amount", "written"),
    [
        pytest.param(Decimal("2400"), "2400.00", id="whole-number"),
        pytest.param(Decimal("12.5"), "12.50", id="one-decimal"),
        pytest.param(Decimal("21.345"), "21.345", id="three-decimals-not-rounded"),
        pytest.param(Decimal("14500.000"), "14500.00", id="extra-zeros"),
        pytest.param(Decimal("-1500.5"), "-1500.50", id="credit-note"),
        pytest.param(Decimal("0"), "0.00", id="zero"),
        pytest.param(Decimal("0.0000001"), "0.0000001", id="tiny-amount-not-1E-7"),
    ],
)
def test_amounts_get_at_least_two_decimals(valid_invoice: dict, amount: Decimal, written: str) -> None:
    row = InvoiceLineRow(**row_fields(valid_invoice, {"unit_price": amount}))

    assert row.model_dump(mode="json")["unit_price"] == written
    assert row.unit_price == amount  # only the text changes, never the value


def test_a_missing_discount_stays_empty(valid_invoice: dict) -> None:
    row = InvoiceLineRow(**row_fields(valid_invoice, {"line_discount": None}))

    assert row.model_dump(mode="json")["line_discount"] is None  # an empty cell, never a made-up 0.00


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        pytest.param("document_type", DocumentType.OTHER, id="other-document"),
        pytest.param("document_number", None, id="no-document-number"),
        pytest.param("supplier_name", None, id="no-supplier"),
        pytest.param("line_total", 29000.0, id="float-money"),
        pytest.param("line_tax_rate", Decimal("150"), id="tax-rate-above-100"),
        pytest.param("currency", "RAND", id="currency-not-a-code"),
        pytest.param("currency", None, id="no-currency"),
        pytest.param("file_sha256", "abc123", id="short-hash"),
        pytest.param("processed_at", datetime(2026, 12, 1, 9, 0), id="naive-timestamp"),
    ],
)
def test_bad_row_is_rejected(valid_invoice: dict, field: str, bad_value: object) -> None:
    with pytest.raises(ValidationError) as error:
        InvoiceLineRow(**row_fields(valid_invoice, {field: bad_value}))

    assert [problem["loc"] for problem in error.value.errors()] == [(field,)]


@pytest.mark.parametrize(
    "field",
    ["document_number", "document_date", "supplier_name", "currency", "subtotal", "tax_total", "grand_total"],
)
def test_document_missing_csv_details_cannot_become_a_row(valid_invoice: dict, field: str) -> None:
    del valid_invoice[field]
    validate(valid_invoice)  # The AI is allowed to leave this field out...

    with pytest.raises(ValidationError) as error:  # ...but a CSV row can't be built without it.
        InvoiceLineRow(**row_fields(valid_invoice))

    assert [problem["loc"] for problem in error.value.errors()] == [(field,)]
