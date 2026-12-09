"""Tests for the duplicate check in invoicebot.dedupe."""

import json
from pathlib import Path

import pytest

from invoicebot.dedupe import business_key, normalise_name, normalise_number
from invoicebot.models import ExtractedDocument

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def invoice() -> dict:
    """The agreed good invoice, loaded fresh for each test."""
    return json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))


@pytest.fixture
def po(invoice: dict) -> dict:
    """The good invoice turned into a PO, so its buyer is Highveld Retail Group."""
    return invoice | {"document_type": "PO", "document_number": "PO-88231", "po_number": None}


def key(data: dict) -> str | None:
    """Check the data against the model first, as the pipeline will, then build its key."""
    return business_key(ExtractedDocument.model_validate_json(json.dumps(data)))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Cape Freight Carriers (Pty) Ltd", "capefreightcarriers"),
        ("CAPE FREIGHT CARRIERS", "capefreightcarriers"),
        ("Cape Freight Carriers Limited", "capefreightcarriers"),
        ("Acme Inc.", "acme"),
        ("Incline Logistics", "inclinelogistics"),  # "inc" only goes when it's a whole word
    ],
)
def test_names_are_normalised(name: str, expected: str) -> None:
    assert normalise_name(name) == expected


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("INV-2026-00418", "inv2026418"),
        ("inv 2026 418", "inv2026418"),
        ("INV00418", "inv418"),
        ("PO/2026/0007", "po20267"),
        ("INV-2026-100", "inv2026100"),  # zeros at the end of a number stay
    ],
)
def test_numbers_are_normalised(number: str, expected: str) -> None:
    assert normalise_number(number) == expected


def test_key_is_issuer_number_and_type(invoice: dict) -> None:
    assert key(invoice) == "capefreightcarriers|inv2026418|INVOICE"


def test_same_invoice_written_differently_has_the_same_key(invoice: dict) -> None:
    original = key(invoice)
    invoice["supplier_name"] = "CAPE FREIGHT CARRIERS LTD"
    invoice["document_number"] = "INV 2026 418"

    assert key(invoice) == original


def test_same_number_from_another_supplier_is_a_different_document(invoice: dict) -> None:
    original = key(invoice)
    invoice["supplier_name"] = "Karoo Logistics Group"  # like sample 11

    assert key(invoice) != original


def test_credit_note_with_the_same_number_is_a_different_document(invoice: dict) -> None:
    original = key(invoice)
    invoice["document_type"] = "CREDIT_NOTE"

    assert key(invoice) != original


def test_po_reference_is_not_part_of_an_invoices_key(invoice: dict) -> None:
    original = key(invoice)
    invoice["po_number"] = "PO-99999"

    assert key(invoice) == original


def test_two_pos_from_the_same_buyer_with_the_same_number_match(po: dict) -> None:
    original = key(po)
    po["supplier_name"] = "Karoo Logistics Group"

    assert key(po) == original


def test_pos_from_different_buyers_with_the_same_number_differ(po: dict) -> None:
    original = key(po)
    po["client_name"] = "Durban Retail Group"

    assert key(po) != original


@pytest.mark.parametrize("field", ["supplier_name", "document_number"])
def test_no_key_without_a_supplier_or_number(invoice: dict, field: str) -> None:
    invoice[field] = None

    assert key(invoice) is None


def test_no_key_for_a_po_without_a_buyer(po: dict) -> None:
    po["client_name"] = None

    assert key(po) is None
