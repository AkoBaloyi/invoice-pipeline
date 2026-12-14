"""Tests for the duplicate check in invoicebot.dedupe."""

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from invoicebot.dedupe import (
    REGISTRY_COLUMNS,
    REGISTRY_PATH,
    Duplicate,
    DuplicateLayer,
    Registry,
    RegistryEntry,
    business_key,
    file_hash,
    normalise_name,
    normalise_number,
)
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


def test_file_hash_is_the_sha256_of_the_bytes(tmp_path: Path) -> None:
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"abc")

    # The published SHA-256 answer for "abc"
    assert file_hash(pdf) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_a_renamed_copy_has_the_same_hash(tmp_path: Path) -> None:
    original = tmp_path / "invoice.pdf"
    copy = tmp_path / "Fwd invoice (1).pdf"  # like sample 9, sent again under another name
    original.write_bytes(b"%PDF-1.4 the same bytes")
    copy.write_bytes(b"%PDF-1.4 the same bytes")

    assert file_hash(copy) == file_hash(original)


def test_one_changed_byte_gives_a_different_hash(tmp_path: Path) -> None:
    original = tmp_path / "invoice.pdf"
    changed = tmp_path / "invoice_v2.pdf"
    original.write_bytes(b"%PDF-1.4 total 100")
    changed.write_bytes(b"%PDF-1.4 total 101")

    assert file_hash(changed) != file_hash(original)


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
        ("INV_2026_00418", "inv2026418"),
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


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("supplier_name", "(Pty) Ltd"),  # only legal words
        ("document_number", "--/--"),  # only punctuation
    ],
)
def test_no_key_when_nothing_is_left_after_cleaning(invoice: dict, field: str, value: str) -> None:
    invoice[field] = value

    assert key(invoice) is None


@pytest.fixture
def registry_path(tmp_path: Path) -> Path:
    """Where the registry goes, inside folders that don't exist yet."""
    return tmp_path / "data" / "state" / "processed_registry.csv"


@pytest.fixture
def entry() -> RegistryEntry:
    """Sample 1, saved on an earlier run."""
    return RegistryEntry(
        message_id="email-1",
        part_id="1",
        source_filename="sample_01_invoice_layout_a.pdf",
        file_sha256="a" * 64,
        business_key="capefreightcarriers|inv20261|INVOICE",
        processed_at=datetime(2026, 12, 9, 10, 30, tzinfo=UTC),
    )


def test_registry_is_in_the_project_folder_wherever_the_pipeline_starts() -> None:
    project_folder = Path(__file__).resolve().parents[1]

    assert REGISTRY_PATH == project_folder / "data" / "state" / "processed_registry.csv"


def test_new_registry_is_empty_and_makes_no_file(registry_path: Path) -> None:
    assert Registry(registry_path).entries == []
    assert not registry_path.exists()


def test_added_entry_is_remembered_straight_away(registry_path: Path, entry: RegistryEntry) -> None:
    registry = Registry(registry_path)
    registry.add(entry)

    assert registry.entries == [entry]


def test_added_entry_is_still_there_on_the_next_run(registry_path: Path, entry: RegistryEntry) -> None:
    Registry(registry_path).add(entry)

    assert Registry(registry_path).entries == [entry]


def test_each_run_adds_to_the_file(registry_path: Path, entry: RegistryEntry) -> None:
    second = replace(entry, message_id="email-2", source_filename="sample_02_invoice_layout_b.pdf")
    Registry(registry_path).add(entry)
    Registry(registry_path).add(second)

    assert Registry(registry_path).entries == [entry, second]


def test_file_has_one_header_and_one_row_per_document(registry_path: Path, entry: RegistryEntry) -> None:
    Registry(registry_path).add(entry)
    Registry(registry_path).add(replace(entry, message_id="email-2"))

    lines = registry_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "message_id,part_id,source_filename,file_sha256,business_key,processed_at"
    assert len(lines) == 3


def test_an_empty_registry_file_still_gets_a_header(registry_path: Path, entry: RegistryEntry) -> None:
    registry_path.parent.mkdir(parents=True)
    registry_path.write_text("", encoding="utf-8")  # like a file left behind by a crash

    Registry(registry_path).add(entry)

    assert registry_path.read_text(encoding="utf-8").splitlines()[0] == ",".join(REGISTRY_COLUMNS)
    assert Registry(registry_path).entries == [entry]  # the next run still remembers it


def test_missing_business_key_comes_back_as_none(registry_path: Path, entry: RegistryEntry) -> None:
    keyless = replace(entry, business_key=None)  # like a PO with no buyer printed
    Registry(registry_path).add(keyless)

    assert Registry(registry_path).entries == [keyless]


@pytest.fixture
def registry(registry_path: Path, entry: RegistryEntry) -> Registry:
    """A registry where sample 1 was saved earlier in this run."""
    registry = Registry(registry_path)
    registry.add(entry)
    return registry


def test_layer_names_are_the_ones_the_duplicates_log_uses() -> None:
    assert [str(layer) for layer in DuplicateLayer] == ["MESSAGE_ID", "FILE_HASH", "BUSINESS_KEY"]


def test_same_pdf_from_the_same_email_is_found(registry: Registry, entry: RegistryEntry) -> None:
    found = registry.match_email("email-1", "1")

    assert found == Duplicate(DuplicateLayer.MESSAGE_ID, entry)


def test_same_email_is_logged_as_already_saved_not_as_a_copy(
    registry: Registry, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    registry.match_email("email-1", "1")  # main.py counts this as already processed

    assert caplog.messages == ["sample_01_invoice_layout_a.pdf was already saved from this email."]


@pytest.mark.parametrize(
    ("check", "value", "message"),
    [
        pytest.param("match_file", "a" * 64,
                     "Copy of sample_01_invoice_layout_a.pdf found by FILE_HASH.", id="file-hash"),
        pytest.param("match_business_key", "capefreightcarriers|inv20261|INVOICE",
                     "Copy of sample_01_invoice_layout_a.pdf found by BUSINESS_KEY.", id="business-key"),
    ],
)
def test_real_copies_are_logged_once_as_copies(
    registry: Registry, caplog: pytest.LogCaptureFixture, check: str, value: str, message: str
) -> None:
    caplog.set_level(logging.INFO)

    getattr(registry, check)(value)  # e.g. registry.match_file("aaa...")

    assert caplog.messages == [message]  # exactly one message, so nothing is logged twice


def test_another_pdf_in_the_same_email_is_new(registry: Registry) -> None:
    # Even if both PDFs are called invoice.pdf
    assert registry.match_email("email-1", "2") is None


def test_same_part_in_another_email_is_new(registry: Registry) -> None:
    # Part IDs start again in every email, so "1" on its own proves nothing.
    assert registry.match_email("email-2", "1") is None


def test_same_file_in_another_email_is_found(registry: Registry, entry: RegistryEntry) -> None:
    found = registry.match_file("a" * 64)  # like sample 9, an exact copy of sample 1

    assert found == Duplicate(DuplicateLayer.FILE_HASH, entry)


def test_a_different_file_is_new(registry: Registry) -> None:
    assert registry.match_file("b" * 64) is None


def test_same_invoice_as_a_different_file_is_found(registry: Registry, entry: RegistryEntry) -> None:
    found = registry.match_business_key("capefreightcarriers|inv20261|INVOICE")  # like sample 10

    assert found == Duplicate(DuplicateLayer.BUSINESS_KEY, entry)


def test_same_number_from_another_supplier_is_new(registry: Registry) -> None:
    assert registry.match_business_key("karoologisticsgroup|inv20261|INVOICE") is None  # like sample 11


def test_documents_without_a_key_never_match(registry_path: Path, entry: RegistryEntry) -> None:
    registry = Registry(registry_path)
    registry.add(replace(entry, business_key=None))

    assert registry.match_business_key(None) is None


def test_copy_is_still_found_on_the_next_run(registry_path: Path, entry: RegistryEntry) -> None:
    Registry(registry_path).add(entry)
    next_run = Registry(registry_path)

    assert next_run.match_file("a" * 64) == Duplicate(DuplicateLayer.FILE_HASH, entry)
