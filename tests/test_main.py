
"""Tests for the InvoiceBot application orchestration in main.py."""

import pytest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import invoicebot.main as main


# TEST SETUP:
# This helper creates a controlled test environment.
# It allows us to test main.py without connecting to real Gmail,
# calling Gemini, or writing actual invoice records.
def run_pipeline(
    monkeypatch,
    *,
    attachments=None,
    dry_run=False,
    duplicate=None,
    extracted_text="Invoice text",
    execute=True,
    limit=5,
):

    # FAKE REGISTRY:
    # Simulates the duplicate registry without using the real database.
    # It also tracks any invoice entries added during the test.
    class FakeRegistry:
        def __init__(self):
            self.entries = []
            self.added = []

        def match_email(self, message_id, part_id):
            # Return None because this test attachment has not
            # already been processed in this email.
            return None

        def match_file(self, pdf_sha256):
            # Return the supplied duplicate value.
            # This simulates finding the same PDF file hash
            # in a previously processed email.
            return duplicate

        def match_business_key(self, document_key):
            # No business-key duplicate is simulated in these tests.
            return None

        def add(self, entry):
            # Keep track of entries added by the pipeline.
            self.added.append(entry)

    # FAKE GMAIL CLIENT:
    # Simulates Gmail operations without accessing a real account.
    class FakeGmail:
        def __init__(self):
            # Mock records any Gmail label changes made by main.py.
            self.apply_label = Mock()

            # Simulate downloading an attachment.
            # No real PDF download takes place.
            self.download_attachment = Mock(
                return_value=Path("invoice.pdf")
            )

        def authenticate(self):
            # Simulate successful Gmail authentication.
            pass

        def get_or_create_labels(self):
            # Return fake Gmail label IDs for the tests.
            return {
                "processed": "LABEL_PROCESSED",
                "duplicate": "LABEL_DUPLICATE",
                "no_pdf": "LABEL_NO_PDF",
                "needs_review": "LABEL_NEEDS_REVIEW",
            }

        def get_unread_emails(self, max_results):
            self.requested_max_results = max_results
            # Simulate Gmail returning one unread email.
            return [
                {
                    "id": "message-1",
                    "payload": {},
                }
            ]

        def get_email_subject(self, email):
            # Return a predictable email subject for logging.
            return "Test invoice"

        def find_pdf_attachments(self, payload):
            # Return the attachments supplied by the individual test.
            # If none are supplied, return an empty list.
            return attachments or []

    # CREATE FAKE SERVICES:
    # These objects replace the real Gmail client and registry.
    gmail = FakeGmail()
    registry = FakeRegistry()

    # MOCK APPLICATION DEPENDENCIES:
    # monkeypatch temporarily replaces real functions and classes
    # with fake versions for the duration of each test.
    monkeypatch.setattr(
        main,
        "parse_arguments",
        lambda: SimpleNamespace(dry_run=dry_run, limit=limit),
    )
    monkeypatch.setattr(main, "setup_logger", Mock())
    monkeypatch.setattr(main, "GmailClient", lambda: gmail)
    monkeypatch.setattr(main, "Registry", lambda: registry)

    # MOCK PDF AND AI EXTRACTION:
    # These functions return predictable results instead of
    # reading a real PDF or making an AI API request.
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

    # MOCK VALIDATION:
    # Return an empty list to simulate a document that passes validation.
    monkeypatch.setattr(
        main,
        "reasons_for_review",
        lambda *args, **kwargs: [],
    )

    # MOCK BUSINESS KEY:
    # Return a fixed business key so the test does not need
    # to generate a real key from extracted invoice information.
    monkeypatch.setattr(
        main,
        "business_key",
        lambda document: "test-business-key",
    )

    # MOCK FILE HASHING AND ROW CREATION:
    # Return predictable values instead of calculating a real file hash
    # or building actual invoice output rows.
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

    # MOCK OUTPUT OPERATIONS:
    # Prevent the tests from creating real CSV, duplicate or review records.
    # The write_rows mock also allows us to check whether CSV writing occurred.
    write_rows = Mock(return_value=1)
    monkeypatch.setattr(main, "write_invoice_lines", write_rows)
    monkeypatch.setattr(main, "log_duplicate", Mock())
    monkeypatch.setattr(main, "queue_for_review", Mock())

    # RUN THE PIPELINE:
    # Execute the actual main.py function using the mocked dependencies.
    if execute:
          main.main()

    # Return the mocks so each test can check what happened.
    return gmail, registry, write_rows


# TEST 1: NO PDF ATTACHMENTS
# EXPECTED:
# An email without PDF attachments should receive the NoPDF label.
# It must remain unread and should not produce invoice output records.
def test_email_without_pdf_gets_no_pdf_label(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[],
    )

    # Confirm that the NoPDF label was applied.
    # mark_as_read=False means the email remains unread.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_NO_PDF",
        mark_as_read=False,
    )

    # No invoice rows should be written.
    write_rows.assert_not_called()

    # No registry entry should be added.
    assert registry.added == []


# TEST 2: DUPLICATE PDF ATTACHMENT
# EXPECTED:
# A PDF with a file hash that already exists in the registry
# should receive the Duplicate label and should not be saved again.
def test_duplicate_email_gets_duplicate_label(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "duplicate.pdf",
                "part_id": "part-1",
            }
        ],

        # Simulate finding this PDF's file hash in the registry.
        # match_email() still returns None, so the pipeline reaches
        # the file-hash duplicate check.
        duplicate=object(),
    )

    # Confirm that the Duplicate label was applied.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_DUPLICATE",
        mark_as_read=True,
    )

    # A duplicate invoice must not be written to the CSV.
    write_rows.assert_not_called()

    # A duplicate must not be added as a new registry entry.
    assert registry.added == []


# TEST 3: DOCUMENT REQUIRING MANUAL REVIEW
# EXPECTED:
# A PDF with no extractable text should be sent for manual review.
# The email should receive the NeedsReview label and remain unread.
def test_document_requiring_review_gets_review_label(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "unreadable.pdf",
                "part_id": "part-1",
            }
        ],

        # An empty string simulates a PDF from which no text was extracted.
        extracted_text="",
    )

    # Confirm that the NeedsReview label was applied.
    # The email remains unread for manual investigation.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_NEEDS_REVIEW",
        mark_as_read=False,
    )

    # No invoice rows should be written.
    write_rows.assert_not_called()

    # No successful registry entry should be added.
    assert registry.added == []


# TEST 4: SUCCESSFULLY PROCESSED INVOICE
# EXPECTED:
# A valid invoice should be written to the CSV output,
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

    # Confirm that the Processed label was applied.
    # The email can be marked as read after successful processing.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_PROCESSED",
        mark_as_read=True,
    )

    # Confirm that the CSV writer was called.
    write_rows.assert_called_once()

    # Confirm that the successfully processed invoice was added
    # to the duplicate registry.
    assert len(registry.added) == 1


# TEST 5: DRY RUN
# EXPECTED:
# The pipeline should process the email for testing purposes
# without writing invoice records or changing Gmail labels.
def test_dry_run_does_not_apply_gmail_labels_or_write_records(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "invoice.pdf",
                "part_id": "part-1",
            }
        ],

        # Enable dry-run mode for this test.
        dry_run=True,
    )

    # Gmail must not be modified during a dry run.
    gmail.apply_label.assert_not_called()

    # No CSV output should be written.
    write_rows.assert_not_called()

    # The permanent registry should not be updated.
    assert registry.added == []


# TEST 6: CSV WRITE FAILURE
# EXPECTED:
# If writing invoice records to the CSV fails, the attachment
# should be sent for manual review. The registry must not update,
# and the email must remain unread.
def test_csv_write_failure_sends_email_for_review(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {
                "filename": "invoice.pdf",
                "part_id": "part-1",
            }
        ],
        execute=False,
    )

    # Simulate a CSV writing failure.
    write_rows.side_effect = OSError("CSV write failed")

    # Run the pipeline. main.py should catch the failure.
    main.main()

    # Confirm that the CSV writer was called.
    write_rows.assert_called_once()

    # Confirm that the failed attachment was sent to the review queue.
    main.queue_for_review.assert_called_once()

    # The registry must not be updated.
    assert registry.added == []

    # The email must receive NeedsReview and remain unread.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_NEEDS_REVIEW",
        mark_as_read=False,
    )
# TEST 7: COMMAND-LINE LIMIT
def test_pipeline_respects_command_line_email_limit(monkeypatch):
    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        limit=3,
        attachments=[],
        dry_run=True,
    )

    assert gmail.requested_max_results == 3


# TEST 8: CONFIGURED MAXIMUM EMAIL LIMIT
def test_pipeline_respects_configured_maximum_email_limit(monkeypatch):
    monkeypatch.setattr(main, "MAX_EMAILS_PER_RUN", 10)

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        limit=20,
        attachments=[],
        dry_run=True,
    )

    assert gmail.requested_max_results == 10

# TEST 9: DEFAULT EMAIL LIMIT
def test_default_email_limit_is_50(monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["invoicebot"],
    )

    args = main.parse_arguments()

    assert args.limit == 50
    assert args.dry_run is False


# TEST 10: MULTIPLE VALID PDF ATTACHMENTS
# EXPECTED:
# Both invoices should be processed separately.
# The email should receive the Processed label.

def test_email_with_two_valid_pdfs_gets_processed_label(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {"filename": "invoice1.pdf", "part_id": "part-1"},
            {"filename": "invoice2.pdf", "part_id": "part-2"},
        ],
        execute=False,
    )

    # Give each PDF a unique hash and business key.
    monkeypatch.setattr(
        main,
        "file_hash",
        Mock(side_effect=["a" * 64, "b" * 64]),
    )
    monkeypatch.setattr(
        main,
        "business_key",
        Mock(side_effect=["invoice-key-1", "invoice-key-2"]),
    )

    # Run the pipeline.
    main.main()

    # Both invoices should be written.
    assert write_rows.call_count == 2

    # Both invoices should be added to the registry.
    assert len(registry.added) == 2

    # The email should receive one Processed label.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_PROCESSED",
        mark_as_read=True,
    )

# TEST 11: MULTIPLE ATTACHMENTS WITH MIXED OUTCOMES
# EXPECTED:
# One invoice is processed successfully.
# The other PDF requires manual review.
# The entire email receives NeedsReview and remains unread.

def test_email_with_valid_and_unreadable_pdfs_gets_review_label(monkeypatch):

    gmail, registry, write_rows = run_pipeline(
        monkeypatch,
        attachments=[
            {"filename": "valid_invoice.pdf", "part_id": "part-1"},
            {"filename": "unreadable_invoice.pdf", "part_id": "part-2"},
        ],
        execute=False,
    )

    gmail.download_attachment.side_effect = (
        lambda message_id, attachment, download_dir:
        Path(attachment["filename"])
    )

    # Give each PDF a unique hash and business key.
    monkeypatch.setattr(
        main,
        "file_hash",
        Mock(side_effect=["a" * 64, "b" * 64]),
    )
    monkeypatch.setattr(
        main,
        "business_key",
        Mock(return_value="valid-invoice-key"),
    )

    # Return valid text for the first PDF and empty text for the second.
    monkeypatch.setattr(
        main,
        "extract_text_from_pdf",
        lambda pdf_path, **kwargs: {
            "text": (
                "Valid invoice text"
                if pdf_path.name == "valid_invoice.pdf"
                else ""
            ),
            "ocr_pages_processed": 0,
        },
    )

    # Run the pipeline.
    main.main()

    # Only the valid invoice should be written.
    assert write_rows.call_count == 1

    # Only the valid invoice should be added to the registry.
    assert len(registry.added) == 1

    # The entire email must receive NeedsReview and remain unread.
    gmail.apply_label.assert_called_once_with(
        "message-1",
        "LABEL_NEEDS_REVIEW",
        mark_as_read=False,
    )
