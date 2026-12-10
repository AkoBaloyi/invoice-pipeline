"""Tests for the output files in invoicebot.csv_writer."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from invoicebot.csv_writer import build_rows, make_record_id
from invoicebot.dedupe import RegistryEntry, business_key
from invoicebot.models import ExtractedDocument, ExtractionMethod, InvoiceLineRow

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def invoice() -> dict:
    """The agreed good invoice, loaded fresh for each test."""
    return json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))


def checked(data: dict) -> ExtractedDocument:
    """Check the data against the model first, as the pipeline will."""
    return ExtractedDocument.model_validate_json(json.dumps(data))


def entry_for(document: ExtractedDocument) -> RegistryEntry:
    """What the pipeline knows about the document's email and file."""
    return RegistryEntry(
        message_id="18c2f0a1b2c3d4e5",
        part_id="1",
        source_filename="inv-2026-00418.pdf",
        file_sha256="a" * 64,
        business_key=business_key(document),
        processed_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
    )


def rows_for(data: dict) -> list[InvoiceLineRow]:
    """Build the rows for some test data."""
    document = checked(data)
    return build_rows(document, entry_for(document), ExtractionMethod.TEXT)


def test_one_row_per_line(invoice: dict) -> None:
    rows = rows_for(invoice)

    assert [row.description for row in rows] == ["20ft container, Durban to Johannesburg", "Fuel surcharge"]


@pytest.mark.parametrize("index", [0, 1], ids=["first-line", "second-line"])
def test_every_column_comes_from_the_right_place(invoice: dict, index: int) -> None:
    document = checked(invoice)
    row = build_rows(document, entry_for(document), ExtractionMethod.OCR)[index]

    assert row.model_dump() == (
        document.model_dump(exclude={"lines"})  # the header, the same on every row
        | document.lines[index].model_dump()  # this row's own line
        | {
            "record_id": row.record_id,  # checked in the tests below
            "source_email_id": "18c2f0a1b2c3d4e5",
            "source_filename": "inv-2026-00418.pdf",
            "file_sha256": "a" * 64,
            "extraction_method": ExtractionMethod.OCR,
            "processed_at": datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        }
    )


def test_record_id_is_part_of_the_keys_sha256_then_the_place() -> None:
    # The published SHA-256 answer for "abc" starts with ba7816bf8f01.
    assert make_record_id("abc", 7) == "ba7816bf8f01-007"


def test_record_ids_have_the_brief_shape(invoice: dict) -> None:
    ids = [row.record_id for row in rows_for(invoice)]

    assert all(re.fullmatch(r"[0-9a-f]{12}-\d{3}", record_id) for record_id in ids)
    assert [record_id[-3:] for record_id in ids] == ["001", "002"]


def test_rows_of_one_document_share_the_hash(invoice: dict) -> None:
    first, second = (row.record_id for row in rows_for(invoice))

    assert first[:12] == second[:12]


def test_the_same_document_gets_the_same_ids_on_every_run(invoice: dict) -> None:
    assert [row.record_id for row in rows_for(invoice)] == [row.record_id for row in rows_for(invoice)]


def test_another_document_gets_other_ids(invoice: dict) -> None:
    original = rows_for(invoice)[0].record_id
    invoice["supplier_name"] = "Karoo Logistics Group"  # same number, other supplier, like sample 11

    assert rows_for(invoice)[0].record_id != original


def test_lines_with_the_same_printed_number_get_different_ids(invoice: dict) -> None:
    for line in invoice["lines"]:
        line["line_number"] = 1  # some suppliers start again at 1 on every page

    first, second = (row.record_id for row in rows_for(invoice))

    assert first != second


def test_no_rows_without_a_business_key(invoice: dict) -> None:
    document = checked(invoice)
    keyless = replace(entry_for(document), business_key=None)

    with pytest.raises(ValueError, match="business key"):
        build_rows(document, keyless, ExtractionMethod.TEXT)


def test_a_document_missing_csv_details_cannot_become_rows(invoice: dict) -> None:
    invoice["currency"] = None  # the validator sends this to review, and the row model refuses it too

    with pytest.raises(ValidationError):
        rows_for(invoice)
