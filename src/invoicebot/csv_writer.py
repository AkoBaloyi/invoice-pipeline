"""Write the pipeline's three output files."""

import csv
import hashlib
import logging
from datetime import datetime
from pathlib import Path

from invoicebot.config import PROJECT_ROOT
from invoicebot.dedupe import Duplicate, RegistryEntry
from invoicebot.models import ExtractedDocument, ExtractionMethod, InvoiceLineRow

# Moji's setup_logger() in logger.py sends these messages to logs/pipeline.log and the terminal.
logger = logging.getLogger(__name__)

# The brief's output files. output/ is in .gitignore.
INVOICE_LINES_PATH = PROJECT_ROOT / "output" / "invoice_lines.csv"
INVOICE_LINES_COLUMNS = list(InvoiceLineRow.model_fields)  # the brief's 31 columns, in its order
DUPLICATES_LOG_PATH = PROJECT_ROOT / "output" / "duplicates_log.csv"
DUPLICATES_LOG_COLUMNS = [
    "logged_at", "message_id", "part_id", "source_filename",
    "duplicate_layer", "duplicate_of", "duplicate_of_message_id",
]
REVIEW_QUEUE_PATH = PROJECT_ROOT / "output" / "review_queue.csv"
REVIEW_QUEUE_COLUMNS = [
    "logged_at", "message_id", "part_id", "source_filename",
    "reason_codes", "document_type", "document_number", "supplier_name",
]


def make_record_id(business_key: str, position: int) -> str:
    """Row ID like "a3f9c1d2e4b5-001": part of the business key's hash, then the line's place."""
    # 12 characters, not the brief example's 6, so two invoices are very unlikely to share one.
    digest = hashlib.sha256(business_key.encode("utf-8")).hexdigest()
    return f"{digest[:12]}-{position:03d}"


def build_rows(
    document: ExtractedDocument, entry: RegistryEntry, method: ExtractionMethod
) -> list[InvoiceLineRow]:
    """One row per line of a document that passed the validator, with the header on every row."""
    if entry.business_key is None:
        raise ValueError("A document needs a business key before it can become CSV rows.")
    header = document.model_dump(exclude={"lines"})
    pipeline_details = {
        "source_email_id": entry.message_id,
        "source_filename": entry.source_filename,
        "file_sha256": entry.file_sha256,
        "extraction_method": method,
        "processed_at": entry.processed_at,
    }
    # The line's place on the document, not its printed number, which can restart on every page.
    return [
        InvoiceLineRow(
            record_id=make_record_id(entry.business_key, position),
            **header,
            **line.model_dump(),
            **pipeline_details,
        )
        for position, line in enumerate(document.lines, start=1)
    ]


def _saved_keys(path: Path, key_columns: list[str]) -> set[tuple[str, ...]]:
    """The keys of the rows already in a file, so they aren't written twice."""
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as file:
        return {tuple(row[column] for column in key_columns) for row in csv.DictReader(file)}


def _check_header(path: Path, columns: list[str]) -> None:
    """Stop if a file's header isn't these columns in this order, so no row lands in the wrong column."""
    with path.open(newline="", encoding="utf-8") as file:
        header = next(csv.reader(file), [])
    if header != columns:
        message = f"{path.name} has different columns, so no rows were added to it."
        logger.error(message)  # a person has to fix the file, so it goes in the log
        raise ValueError(message)


def _append_new_rows(
    path: Path, columns: list[str], key_columns: list[str], rows: list[dict[str, str]]
) -> int:
    """Add rows to a CSV, skipping any whose key is already there. Returns how many were added."""
    is_new_file = not path.exists() or path.stat().st_size == 0  # an empty file still needs a header
    if not is_new_file:
        _check_header(path, columns)
    saved = _saved_keys(path, key_columns)
    path.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        if is_new_file:
            writer.writeheader()
        for row in rows:
            key = tuple(row[column] for column in key_columns)
            if key in saved:
                continue
            writer.writerow(row)
            saved.add(key)
            added += 1
    return added


def write_invoice_lines(rows: list[InvoiceLineRow], path: Path = INVOICE_LINES_PATH) -> int:
    """Add rows to the CSV and return how many were new. A row already in the file is skipped."""
    # Skipping by record ID means a second run adds nothing, even if a crash stopped the last
    # run after its rows were written but before the registry heard about them.
    as_text = [row.model_dump(mode="json") for row in rows]  # dates, amounts and types as plain text
    added = _append_new_rows(path, INVOICE_LINES_COLUMNS, ["record_id"], as_text)
    logger.info("Added %d of %d rows to %s.", added, len(rows), path.name)
    return added


def log_duplicate(
    duplicate: Duplicate,
    message_id: str,
    part_id: str,
    source_filename: str,
    logged_at: datetime,
    path: Path = DUPLICATES_LOG_PATH,
) -> bool:
    """Write down a skipped copy and the original it matched. False means it was logged before."""
    row = {
        "logged_at": logged_at.isoformat(),
        "message_id": message_id,
        "part_id": part_id,
        "source_filename": source_filename,
        "duplicate_layer": str(duplicate.layer),
        "duplicate_of": duplicate.original.source_filename,
        "duplicate_of_message_id": duplicate.original.message_id,
    }
    # One row per attachment, so a later run that sees the same copy again doesn't add a row.
    added = _append_new_rows(path, DUPLICATES_LOG_COLUMNS, ["message_id", "part_id"], [row]) == 1
    if added:
        logger.info("Wrote %s to %s, as a copy of %s.", source_filename, path.name, row["duplicate_of"])
    return added


def queue_for_review(
    reasons: list[str],
    message_id: str,
    part_id: str,
    source_filename: str,
    logged_at: datetime,
    document: ExtractedDocument | None = None,
    path: Path = REVIEW_QUEUE_PATH,
) -> bool:
    """Add an attachment a person needs to check, with every reason. False means it was queued before."""
    if not reasons:
        raise ValueError("An attachment only goes to the review queue with at least one reason.")
    # What the AI read, to help a person find the document. Empty if the PDF couldn't be read.
    details = {"document_type": "", "document_number": "", "supplier_name": ""}
    if document is not None:
        details = {
            "document_type": str(document.document_type),
            "document_number": document.document_number or "",
            "supplier_name": document.supplier_name or "",
        }
    row = {
        "logged_at": logged_at.isoformat(),
        "message_id": message_id,
        "part_id": part_id,
        "source_filename": source_filename,
        "reason_codes": ";".join(reasons),  # in the validator's order, e.g. "MISSING_SUPPLIER;INVALID_DATE"
        **details,
    }
    added = _append_new_rows(path, REVIEW_QUEUE_COLUMNS, ["message_id", "part_id"], [row]) == 1
    if added:
        logger.info("Wrote %s to %s: %s.", source_filename, path.name, row["reason_codes"])
    return added
