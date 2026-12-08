"""Tests for the business rules in invoicebot.validator."""

import json
from pathlib import Path

import pytest

from invoicebot.models import ExtractedDocument
from invoicebot.validator import ReasonCode, reasons_for_review

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def invoice() -> dict:
    """The agreed good invoice, loaded fresh for each test."""
    return json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))


def reasons(data: dict) -> list[ReasonCode]:
    """Check the data against the model first, as the pipeline will, then apply the rules."""
    return reasons_for_review(ExtractedDocument.model_validate_json(json.dumps(data)))


def test_good_invoice_passes(invoice: dict) -> None:
    assert reasons(invoice) == []


def test_flyer_is_not_an_invoice() -> None:
    assert reasons({"document_type": "OTHER"}) == [ReasonCode.NOT_AN_INVOICE]
