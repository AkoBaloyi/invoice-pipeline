"""Tests for the business rules in invoicebot.validator."""

import json
from datetime import date
from pathlib import Path

import pytest

from invoicebot.models import ExtractedDocument
from invoicebot.validator import ReasonCode, reasons_for_review

FIXTURES = Path(__file__).parent / "fixtures"

# A fixed "today", so the tests give the same answer on any day.
TODAY = date(2026, 12, 7)


@pytest.fixture
def invoice() -> dict:
    """The agreed good invoice, loaded fresh for each test."""
    return json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))


def reasons(data: dict) -> list[ReasonCode]:
    """Check the data against the model first, as the pipeline will, then apply the rules."""
    return reasons_for_review(ExtractedDocument.model_validate_json(json.dumps(data)), TODAY)


def test_good_invoice_passes(invoice: dict) -> None:
    assert reasons(invoice) == []


def test_flyer_is_not_an_invoice() -> None:
    assert reasons({"document_type": "OTHER"}) == [ReasonCode.NOT_AN_INVOICE]


@pytest.mark.parametrize("value", [None, "", "   "], ids=["null", "empty", "only-spaces"])
def test_document_without_a_number_needs_review(invoice: dict, value: object) -> None:
    invoice["document_number"] = value

    assert reasons(invoice) == [ReasonCode.MISSING_DOCUMENT_NUMBER]


@pytest.mark.parametrize("value", [None, "", "   "], ids=["null", "empty", "only-spaces"])
def test_document_without_a_supplier_needs_review(invoice: dict, value: object) -> None:
    invoice["supplier_name"] = value

    assert reasons(invoice) == [ReasonCode.MISSING_SUPPLIER]


def test_every_problem_is_reported(invoice: dict) -> None:
    invoice["document_number"] = None
    invoice["supplier_name"] = None

    assert reasons(invoice) == [ReasonCode.MISSING_DOCUMENT_NUMBER, ReasonCode.MISSING_SUPPLIER]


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
