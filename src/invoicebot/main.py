
"""Application entry point for the InvoiceBot pipeline."""

import argparse
from datetime import date, datetime, timezone

from invoicebot.config import PROJECT_ROOT, MAX_EMAILS_PER_RUN
from invoicebot.logger import setup_logger
from invoicebot.gmail_client import GmailClient
from invoicebot.dedupe import (
    Registry,
    RegistryEntry,
    file_hash,
    business_key,
)
from invoicebot.pdf_reader import extract_text_from_pdf
from invoicebot.ai_extractor import extract_invoice_data
from invoicebot.validator import reasons_for_review
from invoicebot.models import ExtractionMethod
from invoicebot.csv_writer import (
    build_rows,
    write_invoice_lines,
    log_duplicate,
    queue_for_review,
)


DOWNLOAD_DIR = PROJECT_ROOT / "data" / "attachments"


def parse_arguments():
    """Read and validate command-line options."""

    parser = argparse.ArgumentParser(
        description="Run the InvoiceBot processing pipeline."
    )

    # Dry-run allows testing without saving output records
    # or making changes to Gmail.
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Process emails without saving outputs or modifying Gmail.",
    )

    # Limit controls how many unread emails are processed in one run.
    # The default maximum is configured in config.py.
    parser.add_argument(
        "--limit",
        type=int,
        default=MAX_EMAILS_PER_RUN,
        help=f"Maximum number of emails to process (default: {MAX_EMAILS_PER_RUN}).",
    )

    args = parser.parse_args()

    # Prevent invalid limits.
    if args.limit < 1:
        parser.error("--limit must be at least 1.")

    return args


def main() -> None:

    # Read the command-line options.
    args = parse_arguments()
    dry_run = args.dry_run

    # Initialise central logging.
    logger = setup_logger()
    logger.info("Starting InvoiceBot.")

    if dry_run:
        logger.info(
            "DRY RUN enabled. Output records and Gmail changes will be skipped."
        )

    try:
        # Connect to Gmail.
        gmail = GmailClient()
        gmail.authenticate()
        logger.info("Gmail connection established.")

        # Skip Gmail label setup during a dry run because no labels
        # will be created or applied.
        if dry_run:
            label_ids = {}
            logger.info("DRY RUN: Skipping Gmail label setup.")
        else:
            # Retrieve or create the Gmail outcome labels.
            label_ids = gmail.get_or_create_labels()
            logger.info("Gmail labels are ready.")

        # Load the duplicate registry once.
        registry = Registry()

        # Track items processed during this run, including dry runs.
        seen_email_parts = set()
        seen_file_hashes = set()
        seen_business_keys = set()

        logger.info(
            "Loaded duplicate registry with %d entries.",
            len(registry.entries),
        )

        # Retrieve unread emails, respecting both the command-line limit
        # and the maximum allowed limit configured in config.py.
        emails = gmail.get_unread_emails(
            max_results=min(args.limit, MAX_EMAILS_PER_RUN)
        )

        logger.info("Found %d unread emails.", len(emails))

        # Inspect and process each email.
        for email in emails:
            message_id = email.get("id")
            subject = gmail.get_email_subject(email)
            payload = email.get("payload", {})

            logger.info("Checking email: %s", subject)
            logger.info("Email ID: %s", message_id)

            attachments = gmail.find_pdf_attachments(payload)

            if not attachments:
                logger.info(
                    "No PDF attachments found for email: %s",
                    subject,
                )

                # Keep emails without PDFs unread.
                if not dry_run:
                    gmail.apply_label(
                        message_id,
                        label_ids["no_pdf"],
                        mark_as_read=False,
                    )

                continue

            logger.info(
                "Found %d PDF attachment(s) in email: %s",
                len(attachments),
                subject,
            )

            # Track the outcome of every PDF in this email.
            attachment_results = []

            for attachment in attachments:
                filename = attachment["filename"]

                # Use the Gmail part ID where available.
                # Fall back to the filename if it is unavailable.
                part_id = str(
                    attachment.get("part_id")
                    or filename
                    or attachment.get("attachment_id")
                )

                logger.info(
                    "PDF attachment identified: %s",
                    filename,
                )

                try:
                    # Check whether this email attachment was processed before.
                    existing_entry = registry.match_email(message_id, part_id)
                    email_part = (message_id, part_id)

                    if existing_entry or email_part in seen_email_parts:
                        # Treat an already processed attachment as processed,
                        # not as a new duplicate.
                        attachment_results.append("processed")

                        logger.info(
                            "Attachment was already processed: %s",
                            filename,
                        )
                        continue

                    # Download the PDF attachment.
                    pdf_path = gmail.download_attachment(
                        message_id,
                        attachment,
                        DOWNLOAD_DIR,
                    )

                    # Calculate the PDF's SHA-256 hash.
                    pdf_sha256 = file_hash(pdf_path)

                    # Check whether the same PDF was received previously.
                    duplicate = (
                        registry.match_file(pdf_sha256)
                        or (
                            pdf_sha256
                            if pdf_sha256 in seen_file_hashes
                            else None
                        )
                    )

                    if duplicate:
                        # Only write duplicate records during a normal run.
                        if not dry_run:
                            log_duplicate(
                                duplicate,
                                message_id,
                                part_id,
                                filename,
                                datetime.now(timezone.utc),
                            )

                        attachment_results.append("duplicate")
                        logger.info(
                            "Duplicate PDF detected: %s",
                            filename,
                        )
                        continue

                    # Extract text from the PDF, using OCR where necessary.
                    pdf_result = extract_text_from_pdf(
                        pdf_path,
                        use_ocr=True,
                    )

                    extracted_text = pdf_result.get("text", "")

                    if not extracted_text.strip():
                        # Only save the review record during a normal run.
                        if not dry_run:
                            queue_for_review(
                                ["PDF_TEXT_EMPTY"],
                                message_id,
                                part_id,
                                filename,
                                datetime.now(timezone.utc),
                            )

                        attachment_results.append("review")
                        logger.warning(
                            "No text could be extracted: %s",
                            filename,
                        )
                        continue

                    # Extract structured invoice information using AI.
                    document = extract_invoice_data(
                        extracted_text,
                        pdf_path=pdf_path,
                    )

                    logger.info(
                        "AI extraction completed for: %s",
                        filename,
                    )

                    # Validate the extracted document.
                    reasons = reasons_for_review(document, date.today())

                    if reasons:
                        # Only save the review record during a normal run.
                        if not dry_run:
                            queue_for_review(
                                [reason.value for reason in reasons],
                                message_id,
                                part_id,
                                filename,
                                datetime.now(timezone.utc),
                                document=document,
                            )

                        attachment_results.append("review")
                        logger.warning(
                            "Document requires manual review: %s",
                            filename,
                        )
                        continue

                    # Generate the business key and check for duplicates.
                    document_key = business_key(document)

                    if document_key is None:
                        # Only save the review record during a normal run.
                        if not dry_run:
                            queue_for_review(
                                ["MISSING_BUSINESS_KEY"],
                                message_id,
                                part_id,
                                filename,
                                datetime.now(timezone.utc),
                                document=document,
                            )

                        attachment_results.append("review")
                        logger.warning(
                            "Could not generate a business key: %s",
                            filename,
                        )
                        continue

                    duplicate = (
                        registry.match_business_key(document_key)
                        or (
                            document_key
                            if document_key in seen_business_keys
                            else None
                        )
                    )

                    if duplicate:
                        # Only write duplicate records during a normal run.
                        if not dry_run:
                            log_duplicate(
                                duplicate,
                                message_id,
                                part_id,
                                filename,
                                datetime.now(timezone.utc),
                            )

                        attachment_results.append("duplicate")
                        logger.info(
                            "Business-key duplicate detected: %s",
                            filename,
                        )
                        continue

                    # Determine the extraction method.
                    if pdf_result.get("ocr_pages_processed"):
                        extraction_method = ExtractionMethod.OCR_AI
                    else:
                        extraction_method = ExtractionMethod.TEXT

                    processed_at = datetime.now(timezone.utc)

                    # Prepare the registry entry.
                    entry = RegistryEntry(
                        message_id=message_id,
                        part_id=part_id,
                        source_filename=filename,
                        file_sha256=pdf_sha256,
                        business_key=document_key,
                        processed_at=processed_at,
                    )

                    # Build the invoice line rows.
                    rows = build_rows(
                        document,
                        entry,
                        extraction_method,
                    )

                    # Save invoice rows and update the registry only
                    # during a normal run.
                    if not dry_run:
                        if not rows:
                            raise RuntimeError(
                                f"No invoice rows were generated for {filename}."
                            )

                        rows_added = write_invoice_lines(rows)

                        # Update the registry after the CSV writer completes.
                        # This also handles rows that were already saved previously.
                        registry.add(entry)

                        logger.info(
                            "Successfully processed and saved %s (%s new invoice rows).",
                            filename,
                            rows_added,
                        )
                    else:
                        logger.info(
                            "DRY RUN: Invoice was processed but not saved: %s",
                            filename,
                        )

                    # Remember successful processing during this run,
                    # including when dry-run is enabled.
                    seen_email_parts.add((message_id, part_id))
                    seen_file_hashes.add(pdf_sha256)
                    seen_business_keys.add(document_key)

                    attachment_results.append("processed")

                except Exception:
                    logger.exception(
                        "Failed to process attachment: %s",
                        filename,
                    )

                    # Record unexpected processing failures for manual review.
                    if not dry_run:
                        try:
                            queue_for_review(
                                ["EXTRACTION_FAILED"],
                                message_id,
                                part_id,
                                filename,
                                datetime.now(timezone.utc),
                            )
                        except Exception:
                            logger.exception(
                                "Could not save the review record for: %s",
                                filename,
                            )

                    attachment_results.append("review")

            # Apply one outcome label to the entire email.
            if "review" in attachment_results:
                outcome = "needs_review"

            elif all(
                result == "duplicate"
                for result in attachment_results
            ):
                outcome = "duplicate"

            else:
                outcome = "processed"

            # Only apply Gmail labels during a normal run.
            # Emails requiring manual review must remain unread.
            if not dry_run:
                gmail.apply_label(
                    message_id,
                    label_ids[outcome],
                    mark_as_read=(outcome != "needs_review"),
                )
            else:
                logger.info(
                    "DRY RUN: Would apply the '%s' label to this email.",
                    outcome,
                )

            logger.info(
                "Email processing completed: %s | Outcome: %s",
                subject,
                outcome,
            )

        logger.info("Email and attachment processing completed.")

    except Exception:
        logger.exception("InvoiceBot encountered an application error.")
        raise


if __name__ == "__main__":
    main()
