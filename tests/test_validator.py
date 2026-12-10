"""Tests for the business rules in invoicebot.validator."""

import json
from datetime import date
from pathlib import Path

import pytest

from invoicebot.dedupe import business_key
from invoicebot.models import ExtractedDocument
from invoicebot.validator import ReasonCode, reasons_for_review

FIXTURES = Path(__file__).parent / "fixtures"

# A fixed "today", so the tests give the same answer on any day.
TODAY = date(2026, 12, 7)


@pytest.fixture
def invoice() -> dict:
    """The agreed good invoice, loaded fresh for each test."""
    return json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))


@pytest.fixture
def credit_note() -> dict:
    """A credit note whose negative amounts add up, like sample 12."""
    return {
        "document_type": "CREDIT_NOTE",
        "document_number": "CN-2026-00012",
        "document_date": "2026-11-25",
        "supplier_name": "Cape Freight Carriers (Pty) Ltd",
        "client_name": "Highveld Retail Group",
        "currency": "ZAR",
        "subtotal": -2282.43,
        "tax_total": -342.36,
        "grand_total": -2624.79,
        "lines": [
            {"line_number": 1, "description": "Credit: fuel surcharge charged twice",
             "quantity": 1, "unit_price": -2282.43, "line_total": -2282.43},
        ],
    }


@pytest.fixture
def po(invoice: dict) -> dict:
    """The good invoice turned into a PO, so its buyer is Highveld Retail Group."""
    return invoice | {"document_type": "PO", "document_number": "PO-88231", "po_number": None}


def reasons(data: dict) -> list[ReasonCode]:
    """Check the data against the model first, as the pipeline will, then apply the rules."""
    return reasons_for_review(ExtractedDocument.model_validate_json(json.dumps(data)), TODAY)


def test_good_invoice_passes(invoice: dict) -> None:
    assert reasons(invoice) == []


def test_flyer_is_not_an_invoice() -> None:
    assert reasons({"document_type": "OTHER"}) == [ReasonCode.NOT_AN_INVOICE]


@pytest.mark.parametrize(
    "value", [None, "", "   ", "--/--"], ids=["null", "empty", "only-spaces", "only-punctuation"]
)
def test_document_without_a_number_needs_review(invoice: dict, value: object) -> None:
    invoice["document_number"] = value

    assert reasons(invoice) == [ReasonCode.MISSING_DOCUMENT_NUMBER]


@pytest.mark.parametrize(
    "value", [None, "", "   ", "(Pty) Ltd"], ids=["null", "empty", "only-spaces", "only-legal-words"]
)
def test_document_without_a_supplier_needs_review(invoice: dict, value: object) -> None:
    invoice["supplier_name"] = value

    assert reasons(invoice) == [ReasonCode.MISSING_SUPPLIER]


def test_every_problem_is_reported(invoice: dict) -> None:
    invoice["document_number"] = None
    invoice["supplier_name"] = None

    assert reasons(invoice) == [ReasonCode.MISSING_DOCUMENT_NUMBER, ReasonCode.MISSING_SUPPLIER]


def test_good_po_passes(po: dict) -> None:
    assert reasons(po) == []


@pytest.mark.parametrize("value", [None, "(Pty) Ltd"], ids=["no-buyer", "only-legal-words"])
def test_po_without_a_buyer_needs_review(po: dict, value: str | None) -> None:
    po["client_name"] = value

    assert reasons(po) == [ReasonCode.MISSING_CLIENT]


def test_invoice_without_a_client_passes(invoice: dict) -> None:
    invoice["client_name"] = None  # only a PO's duplicate check uses the buyer

    assert reasons(invoice) == []


@pytest.mark.parametrize(
    ("document_type", "field", "value"),
    [
        pytest.param("INVOICE", "supplier_name", "(Pty) Ltd", id="supplier-is-only-legal-words"),
        pytest.param("INVOICE", "document_number", "--/--", id="number-is-only-punctuation"),
        pytest.param("PO", "client_name", None, id="po-without-a-buyer"),
    ],
)
def test_documents_the_duplicate_check_cant_key_never_pass(
    invoice: dict, document_type: str, field: str, value: str | None
) -> None:
    invoice["document_type"] = document_type
    invoice[field] = value
    document = ExtractedDocument.model_validate_json(json.dumps(invoice))

    assert business_key(document) is None  # so it couldn't get a record ID or be checked for copies
    assert reasons_for_review(document, TODAY) != []


@pytest.mark.parametrize(
    ("document_date", "due_date"),
    [
        pytest.param(None, "2026-11-13", id="no-document-date"),
        pytest.param("2026-12-08", "2026-12-31", id="document-date-tomorrow"),
        pytest.param("2026-10-14", "2026-10-13", id="due-before-document-date"),
    ],
)
def test_bad_dates_need_review(invoice: dict, document_date: str | None, due_date: str | None) -> None:
    invoice["document_date"] = document_date
    invoice["due_date"] = due_date

    assert reasons(invoice) == [ReasonCode.INVALID_DATE]


@pytest.mark.parametrize(
    ("document_date", "due_date"),
    [
        pytest.param("2026-12-07", "2027-01-06", id="dated-today"),
        pytest.param("2026-10-14", "2026-12-25", id="due-date-in-the-future"),
        pytest.param("2026-10-14", "2026-10-14", id="due-the-same-day"),
        pytest.param("2026-10-14", None, id="no-due-date"),
    ],
)
def test_good_dates_pass(invoice: dict, document_date: str, due_date: str | None) -> None:
    invoice["document_date"] = document_date
    invoice["due_date"] = due_date

    assert reasons(invoice) == []


def test_document_without_a_currency_needs_review(invoice: dict) -> None:
    invoice["currency"] = None

    assert reasons(invoice) == [ReasonCode.INVALID_CURRENCY]


def test_document_without_lines_needs_review(invoice: dict) -> None:
    invoice["lines"] = []

    assert reasons(invoice) == [ReasonCode.NO_LINE_ITEMS]


@pytest.mark.parametrize("total", ["subtotal", "tax_total", "grand_total"])
def test_missing_totals_need_review(invoice: dict, total: str) -> None:
    invoice[total] = None  # what the AI returns when the amount isn't printed

    assert reasons(invoice) == [ReasonCode.MISSING_TOTALS]


def test_printed_zero_tax_passes(invoice: dict) -> None:
    invoice["tax_total"] = 0.00
    invoice["grand_total"] = 31400.00  # the subtotal, with no tax added

    assert reasons(invoice) == []


def test_empty_invoice_lists_everything_missing() -> None:
    assert reasons({"document_type": "INVOICE"}) == [
        ReasonCode.MISSING_DOCUMENT_NUMBER,
        ReasonCode.MISSING_SUPPLIER,
        ReasonCode.INVALID_DATE,
        ReasonCode.INVALID_CURRENCY,
        ReasonCode.NO_LINE_ITEMS,
        ReasonCode.MISSING_TOTALS,
    ]


def test_wrong_grand_total_needs_review(invoice: dict) -> None:
    invoice["grand_total"] = 36310.00  # 31,400 + 4,710 is really 36,110

    assert reasons(invoice) == [ReasonCode.TOTAL_MISMATCH]


@pytest.mark.parametrize(
    ("grand_total", "expected"),
    [
        pytest.param(36110.02, [], id="two-cents-off-passes"),
        pytest.param(36110.03, [ReasonCode.TOTAL_MISMATCH], id="three-cents-off-fails"),
    ],
)
def test_totals_may_be_two_cents_off(invoice: dict, grand_total: float, expected: list) -> None:
    invoice["grand_total"] = grand_total

    assert reasons(invoice) == expected


def test_wrong_line_total_needs_review(invoice: dict) -> None:
    invoice["lines"][0]["unit_price"] = 14400.00  # 2 x 14,400 is 28,800, but the line says 29,000

    assert reasons(invoice) == [ReasonCode.LINE_TOTAL_MISMATCH]


def test_wrong_subtotal_needs_review(invoice: dict) -> None:
    invoice["subtotal"] = 31500.00  # the lines add up to 31,400
    invoice["grand_total"] = 36210.00  # so that subtotal + tax still equals the grand total

    assert reasons(invoice) == [ReasonCode.SUBTOTAL_MISMATCH]


def test_discount_is_taken_off_the_line(invoice: dict) -> None:
    line = invoice["lines"][0]
    line["line_discount"] = 1000.00
    line["line_total"] = 28000.00  # 2 x 14,500 - 1,000
    invoice["subtotal"] = 30400.00  # 28,000 + 2,400
    invoice["grand_total"] = 35110.00  # 30,400 + 4,710

    assert reasons(invoice) == []


def test_credit_note_with_negative_amounts_adds_up(credit_note: dict) -> None:
    assert reasons(credit_note) == []


def test_credit_note_may_show_a_negative_quantity(credit_note: dict) -> None:
    line = credit_note["lines"][0]
    line["quantity"] = -1
    line["unit_price"] = 2282.43  # -1 x 2,282.43 is still -2,282.43

    assert reasons(credit_note) == []


def test_credit_note_with_a_positive_total_needs_review(invoice: dict) -> None:
    invoice["document_type"] = "CREDIT_NOTE"  # the good invoice's amounts are all positive

    assert reasons(invoice) == [ReasonCode.INVALID_SIGN]


@pytest.mark.parametrize("document_type", ["INVOICE", "PO"])
def test_negative_invoice_or_po_needs_review(credit_note: dict, document_type: str) -> None:
    credit_note["document_type"] = document_type  # the credit note's amounts are all negative

    assert reasons(credit_note) == [ReasonCode.INVALID_SIGN]


@pytest.mark.parametrize("document_type", ["INVOICE", "PO", "CREDIT_NOTE"])
def test_zero_total_is_allowed_on_every_document(document_type: str) -> None:
    found = reasons({"document_type": document_type, "grand_total": 0})

    assert ReasonCode.INVALID_SIGN not in found  # the other missing details don't matter here
