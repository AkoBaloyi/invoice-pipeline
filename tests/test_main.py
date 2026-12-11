
"""Tests for the InvoiceBot application orchestration in main.py."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import invoicebot.main as main


# TEST SETUP:
# This helper prepares a controlled test environment so that main.py
# can be tested without connecting to real Gmail, calling Gemini,
# or writing actual invoice records.
def run_pipeline(
    monkeypatch,
    *,
    attachments=None,
    dry_run=False,
    duplicate=None,
    extracted_text="Invoice text",
):

    # EXPECTED: The fake registry should simulate duplicate checks
    # and keep track of invoices added during the pipeline run.
    class FakeRegistry:
        def __init__(self):
            self.entries = []
            self.added = []

        def match_email(self, message_id, part_id):
            return duplicate

        def match_file(self, pdf_sha256):
            return None

        def match_business_key(self, document_key):
            return None

        def add(self, entry):
            self.added.append(entry)

    # EXPECTED: The fake Gmail client should simulate authentication,
    # unread email retrieval, attachment detection and label handling
    # without making changes to the actual Gmail account.
    class FakeGmail:
        def __init__(self):
            self.apply_label = Mock()
            self.download_attachment = Mock(
                return_value=Path("invoice.pdf")
            )

        def authenticate(self):
            pass

        def get_or_create_labels(self):
            return {
                "processed": "LABEL_PROCESSED",
                "duplicate": "LABEL_DUPLICATE",
                "no_pdf": "LABEL_NO_PDF",
                "needs_review": "LABEL_NEEDS_REVIEW",
            }

        def get_unread_emails(self, max_results):
            return [
                {
                    "id": "message-1",
                    "payload": {},
                }
            ]

        def get_email_subject(self, email):
            return "Test invoice"

        def find_pdf_attachments(self, payload):
            return attachments or []

    # EXPECTED: Create the fake services that will be used
    # instead of the real Gmail client and duplicate registry.
    gmail = FakeGmail()
    registry = FakeRegistry()

    # EXPECTED: Replace the real application dependencies with
    # controlled test versions so each test can focus on one outcome.
    monkeypatch.setattr(
        main,
        "parse_arguments",
        lambda: SimpleNamespace(dry_run=dry_run, limit=5),
    )
    monkeypatch.setattr(main, "setup_logger", Mock())
    monkeypatch.setattr(main, "GmailClient", lambda: gmail)
    monkeypatch.setattr(main, "Registry", lambda: registry)

    # EXPECTED: Simulate PDF text extraction and AI extraction
    # so the tests do not need real PDF files or an AI API call.
    monkeypatch.setattr(
        main,
        "extract_text_from_pdf",
        lambda *args, **kwargs: {
            "text": extracted_text,
            "ocr_pages_processed": 0,
        },
    )
    monkeypatch.setattr(
        main,
        "extract_invoice_data",
        lambda *args, **kwargs: object(),
    )

    # EXPECTED: Simulate successful validation and business-key
    # generation so the tests can focus on pipeline routing decisions.
    monkeypatch.setattr(
        main,
        "reasons_for_review",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        main,
        "business_key",
        lambda document: "test-business-key",
    )

    # EXPECTED: Return a predictable file hash and invoice row
    # instead of performing actual file hashing and CSV preparation.
    monkeypatch.setattr(
        main,
        "file_hash",
        lambda path: "a" * 64,
    )
    monkeypatch.setattr(
        main,
        "build_rows",
        lambda *args, **kwargs: ["test-row"],
    )

    # EXPECTED: Track CSV writing and prevent actual duplicate
    # or review records from being written during the tests.
    write_rows = Mock(return_value=1)
    monkeypatch.setattr(main, "write_invoice_lines", write_rows)
    monkeypatch.setattr(main, "log_duplicate", Mock())
    monkeypatch.setattr(main, "queue_for_review", Mock())

    # EXPECTED: Execute the real main.py orchestration using
    # the mocked dependencies and return them for verification.
    main.main()

    return gmail, registry, write_rows


# TEST 1: NO PDF ATTACHMENTS
# EXPECTED: An email without PDF attachments should receive
# the NoPDF label and should not produce invoice output records.
def test_email_without_pdf_gets_no_pdf_label(monkeypatch):
    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[],
    )

    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_NO_PDF",
        mark_as_read=False,
    )
    write_rows.assert_not_called()
    assert registry.added == []


# TEST 2: DUPLICATE ATTACHMENT
# EXPECTED: An attachment already found in the registry should
# be treated as a duplicate, labelled Duplicate and not saved again.
def test_duplicate_email_gets_duplicate_label(monkeypatch):
    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "duplicate.pdf",
                "part_id": "part-1",
            }
        ],
        duplicate=object(),
    )

    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_DUPLICATE",
        mark_as_read=True,
    )
    write_rows.assert_not_called()
    assert registry.added == []


# TEST 3: DOCUMENT REQUIRING MANUAL REVIEW
# EXPECTED: A PDF with no extractable text should be sent
# for manual review, labelled NeedsReview and left unread.
def test_document_requiring_review_gets_review_label(monkeypatch):
    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "unreadable.pdf",
                "part_id": "part-1",
            }
        ],
        extracted_text="",
    )

    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_NEEDS_REVIEW",
        mark_as_read=False,
    )
    write_rows.assert_not_called()
    assert registry.added == []


# TEST 4: SUCCESSFULLY PROCESSED INVOICE
# EXPECTED: A valid invoice should be written to the CSV output,
# added to the duplicate registry and labelled Processed.
def test_successfully_processed_email_gets_processed_label(monkeypatch):
    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "invoice.pdf",
                "part_id": "part-1",
            }
        ],
    )

    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_PROCESSED",
        mark_as_read=True,
    )
    write_rows.assert_called_once()
    assert len(registry.added) == 1


# TEST 5: DRY-RUN MODE
# EXPECTED: The pipeline should simulate processing without
# applying Gmail labels, writing invoice records or updating the registry.
def test_dry_run_does_not_modify_gmail_or_save_records(monkeypatch):
    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "invoice.pdf",
                "part_id": "part-1",
            }
        ],
        dry_run=True,
    )

    gmail.apply_label.assert_not_called()
    write_rows.assert_not_called()
    assert registry.added == []
