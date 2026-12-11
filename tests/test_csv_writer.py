"""Tests for the output files in invoicebot.csv_writer."""

import csv
import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from invoicebot.csv_writer import (
    DUPLICATES_LOG_PATH,
    INVOICE_LINES_PATH,
    REVIEW_QUEUE_PATH,
    build_rows,
    log_duplicate,
    make_record_id,
    queue_for_review,
    write_invoice_lines,
)
from invoicebot.dedupe import Duplicate, DuplicateLayer, RegistryEntry, business_key
from invoicebot.models import ExtractedDocument, ExtractionMethod, InvoiceLineRow
from invoicebot.validator import ReasonCode, reasons_for_review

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


@pytest.fixture
def lines_path(tmp_path: Path) -> Path:
    """Where the CSV goes, inside a folder that doesn't exist yet."""
    return tmp_path / "output" / "invoice_lines.csv"


def read_lines(path: Path) -> list[dict[str, str]]:
    """The CSV's rows, the way the next run will read them."""
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def test_csv_is_in_the_project_output_folder() -> None:
    project_folder = Path(__file__).resolve().parents[1]

    assert INVOICE_LINES_PATH == project_folder / "output" / "invoice_lines.csv"


def test_first_run_writes_the_header_and_every_row(invoice: dict, lines_path: Path) -> None:
    added = write_invoice_lines(rows_for(invoice), lines_path)

    lines = lines_path.read_text(encoding="utf-8").splitlines()
    assert added == 2
    assert lines[0] == ",".join(InvoiceLineRow.model_fields)  # the brief's 31 columns, in order
    assert len(lines) == 3


def test_values_are_written_as_plain_text(invoice: dict, lines_path: Path) -> None:
    write_invoice_lines(rows_for(invoice), lines_path)
    first, second = read_lines(lines_path)

    assert first["document_type"] == "INVOICE"
    assert first["document_date"] == "2026-10-14"
    assert Decimal(first["line_total"]) == Decimal("29000.00")
    assert first["processed_at"] == "2026-12-10T09:00:00Z"
    assert second["item_code"] == ""  # empty in the data, so an empty cell


def test_second_run_adds_nothing_and_the_file_stays_identical(invoice: dict, lines_path: Path) -> None:
    write_invoice_lines(rows_for(invoice), lines_path)
    first_run = lines_path.read_bytes()
    # The same invoice, read again a day later
    later = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    again = [row.model_copy(update={"processed_at": later}) for row in rows_for(invoice)]

    assert write_invoice_lines(again, lines_path) == 0
    assert lines_path.read_bytes() == first_run


def test_a_new_document_goes_below_the_first(invoice: dict, lines_path: Path) -> None:
    write_invoice_lines(rows_for(invoice), lines_path)
    invoice["supplier_name"] = "Karoo Logistics Group"  # another document, like sample 11

    assert write_invoice_lines(rows_for(invoice), lines_path) == 2
    assert [row["supplier_name"] for row in read_lines(lines_path)] == [
        "Cape Freight Carriers (Pty) Ltd",
        "Cape Freight Carriers (Pty) Ltd",
        "Karoo Logistics Group",
        "Karoo Logistics Group",
    ]


def test_the_same_row_twice_in_one_run_is_written_once(invoice: dict, lines_path: Path) -> None:
    rows = rows_for(invoice)

    assert write_invoice_lines(rows + rows, lines_path) == 2
    assert len(read_lines(lines_path)) == 2


def test_an_empty_file_still_gets_a_header(invoice: dict, lines_path: Path) -> None:
    lines_path.parent.mkdir(parents=True)
    lines_path.write_text("", encoding="utf-8")  # like a file left behind by a crash

    write_invoice_lines(rows_for(invoice), lines_path)

    assert lines_path.read_text(encoding="utf-8").splitlines()[0] == ",".join(InvoiceLineRow.model_fields)


def test_a_run_with_no_clean_documents_still_makes_the_file(lines_path: Path) -> None:
    assert write_invoice_lines([], lines_path) == 0
    assert lines_path.read_text(encoding="utf-8").splitlines() == [",".join(InvoiceLineRow.model_fields)]


@pytest.mark.parametrize(
    "header",
    [
        pytest.param("record_id,supplier_name,line_total", id="fewer-columns"),
        pytest.param(",".join(reversed(InvoiceLineRow.model_fields)), id="same-columns-other-order"),
    ],
)
def test_a_file_with_other_columns_is_left_alone(invoice: dict, lines_path: Path, header: str) -> None:
    lines_path.parent.mkdir(parents=True)
    lines_path.write_text(header + "\n", encoding="utf-8")  # like a file from an older version

    with pytest.raises(ValueError, match="different columns"):
        write_invoice_lines(rows_for(invoice), lines_path)

    assert lines_path.read_text(encoding="utf-8") == header + "\n"


LOGGED_AT = datetime(2026, 12, 10, 9, 5, tzinfo=UTC)


@pytest.fixture
def log_path(tmp_path: Path) -> Path:
    """Where the duplicates log goes, inside a folder that doesn't exist yet."""
    return tmp_path / "output" / "duplicates_log.csv"


@pytest.fixture
def copy_of_sample_1() -> Duplicate:
    """What the registry says about sample 9: a copy of sample 1, found by the file check."""
    original = RegistryEntry(
        message_id="email-1",
        part_id="1",
        source_filename="sample_01_invoice_layout_a.pdf",
        file_sha256="a" * 64,
        business_key="capefreightcarriers|inv20261|INVOICE",
        processed_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
    )
    return Duplicate(DuplicateLayer.FILE_HASH, original)


def log_sample_9(
    duplicate: Duplicate, path: Path, part_id: str = "1", logged_at: datetime = LOGGED_AT
) -> bool:
    """Log sample 9 as a copy, the way main.py will."""
    filename = "sample_09_exact_duplicate_of_01.pdf"
    return log_duplicate(duplicate, "email-9", part_id, filename, logged_at, path)


def test_duplicates_log_is_in_the_project_output_folder() -> None:
    project_folder = Path(__file__).resolve().parents[1]

    assert DUPLICATES_LOG_PATH == project_folder / "output" / "duplicates_log.csv"


def test_a_copy_is_logged_with_why_and_which_original(
    copy_of_sample_1: Duplicate, log_path: Path
) -> None:
    assert log_sample_9(copy_of_sample_1, log_path)

    assert read_lines(log_path) == [{
        "logged_at": "2026-12-10T09:05:00+00:00",
        "message_id": "email-9",
        "part_id": "1",
        "source_filename": "sample_09_exact_duplicate_of_01.pdf",
        "duplicate_layer": "FILE_HASH",
        "duplicate_of": "sample_01_invoice_layout_a.pdf",
        "duplicate_of_message_id": "email-1",
    }]


@pytest.mark.parametrize("layer", list(DuplicateLayer))
def test_each_layer_is_written_by_name(
    copy_of_sample_1: Duplicate, log_path: Path, layer: DuplicateLayer
) -> None:
    log_sample_9(replace(copy_of_sample_1, layer=layer), log_path)

    assert read_lines(log_path)[0]["duplicate_layer"] == layer.value


def test_the_same_copy_seen_again_is_not_logged_twice(copy_of_sample_1: Duplicate, log_path: Path) -> None:
    log_sample_9(copy_of_sample_1, log_path)
    first_run = log_path.read_bytes()
    the_next_day = datetime(2026, 12, 11, 9, 5, tzinfo=UTC)

    assert not log_sample_9(copy_of_sample_1, log_path, logged_at=the_next_day)
    assert log_path.read_bytes() == first_run


def test_another_copy_in_the_same_email_is_logged_too(copy_of_sample_1: Duplicate, log_path: Path) -> None:
    log_sample_9(copy_of_sample_1, log_path)

    assert log_sample_9(copy_of_sample_1, log_path, part_id="2")
    assert len(read_lines(log_path)) == 2


@pytest.fixture
def queue_path(tmp_path: Path) -> Path:
    """Where the review queue goes, inside a folder that doesn't exist yet."""
    return tmp_path / "output" / "review_queue.csv"


def queue_sample_14(
    reasons: list[str],
    path: Path,
    document: ExtractedDocument | None = None,
    part_id: str = "1",
    logged_at: datetime = LOGGED_AT,
) -> bool:
    """Send sample 14 to the review queue, the way main.py will."""
    filename = "sample_14_wrong_total.pdf"
    return queue_for_review(reasons, "email-14", part_id, filename, logged_at, document, path)


def test_review_queue_is_in_the_project_output_folder() -> None:
    project_folder = Path(__file__).resolve().parents[1]

    assert REVIEW_QUEUE_PATH == project_folder / "output" / "review_queue.csv"


def test_a_document_is_queued_with_its_reasons_and_details(invoice: dict, queue_path: Path) -> None:
    invoice["grand_total"] = 36310.00  # a wrong total, like sample 14
    document = checked(invoice)

    assert queue_sample_14(reasons_for_review(document, date(2026, 12, 10)), queue_path, document)
    assert read_lines(queue_path) == [{
        "logged_at": "2026-12-10T09:05:00+00:00",
        "message_id": "email-14",
        "part_id": "1",
        "source_filename": "sample_14_wrong_total.pdf",
        "reason_codes": "TOTAL_MISMATCH",
        "document_type": "INVOICE",
        "document_number": "INV-2026-00418",
        "supplier_name": "Cape Freight Carriers (Pty) Ltd",
    }]


def test_every_reason_is_written_in_order(queue_path: Path) -> None:
    queue_sample_14([ReasonCode.MISSING_SUPPLIER, ReasonCode.INVALID_DATE], queue_path)

    assert read_lines(queue_path)[0]["reason_codes"] == "MISSING_SUPPLIER;INVALID_DATE"


def test_a_pdf_that_couldnt_be_read_is_queued_without_details(queue_path: Path) -> None:
    queue_sample_14(["OCR_FAILED"], queue_path)  # no document, because the AI never saw it

    row = read_lines(queue_path)[0]
    assert row["reason_codes"] == "OCR_FAILED"
    assert (row["document_type"], row["document_number"], row["supplier_name"]) == ("", "", "")


def test_the_same_attachment_seen_again_is_not_queued_twice(queue_path: Path) -> None:
    queue_sample_14([ReasonCode.TOTAL_MISMATCH], queue_path)
    first_run = queue_path.read_bytes()
    the_next_day = datetime(2026, 12, 11, 9, 5, tzinfo=UTC)

    assert not queue_sample_14([ReasonCode.TOTAL_MISMATCH], queue_path, logged_at=the_next_day)
    assert queue_path.read_bytes() == first_run


def test_another_attachment_in_the_same_email_is_queued_too(queue_path: Path) -> None:
    queue_sample_14([ReasonCode.TOTAL_MISMATCH], queue_path)

    assert queue_sample_14([ReasonCode.NOT_AN_INVOICE], queue_path, part_id="2")
    assert len(read_lines(queue_path)) == 2


def test_nothing_is_queued_without_a_reason(queue_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one reason"):
        queue_sample_14([], queue_path)

    assert not queue_path.exists()
